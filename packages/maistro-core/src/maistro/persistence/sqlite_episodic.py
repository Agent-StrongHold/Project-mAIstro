"""SQLite episodic memory store — the homelab twin of `PgEpisodicStore`.

Same protocols, same row mapping (`episodic_rows`), same scope rule compiled
from `maistro.memory.scopes`. What differs is only what the driver requires:
`?` markers instead of `$n`, text for JSON and timestamps, and a `CREATE TABLE`
of its own because `alembic/versions/` describes the PostgreSQL schema
(ADR-083026-a322).

W1 (#3231): the twin is held to the PostgreSQL store's re-key rule for rule
— ownership gate on write (AC-52), `access_predicate` in every scoped read
(AC-28), `FALSE` for an unresolved context — so a homelab deployment and a
multi-tenant one cannot disagree about who may read a memory.
"""

from __future__ import annotations

import itertools
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.memory.episodic.ranking import rank
from maistro.memory.episodic.tiers import clamp_weight
from maistro.memory.episodic.tiers import reinforce as _reinforce
from maistro.memory.episodic.tiers import tick_decay as _tick_decay
from maistro.memory.exposure import Actor, MemoryExposureMode, require_write_authority
from maistro.memory.scopes import MemoryAccess, access_predicate
from maistro.observability.correlation import observed_provenance
from maistro.persistence.episodic_rows import (
    COLUMNS,
    RETRIEVAL_CANDIDATE_CAP,
    from_row,
    to_row,
)
from maistro.sqlite_schema import serialized_schema_upgrade
from maistro.types.memory import (
    REINFORCE_DELTA,
    DecaySweep,
    EpisodicMemory,
    MemoryOwnerRequired,
    MemoryProvenance,
)

if TYPE_CHECKING:
    import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS episodic_memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id TEXT NOT NULL UNIQUE,
    tier TEXT NOT NULL DEFAULT 'observation',
    content TEXT NOT NULL DEFAULT '',
    weight REAL NOT NULL DEFAULT 0.3,
    org_id TEXT NOT NULL DEFAULT '',
    team_id TEXT NOT NULL DEFAULT '',
    agent_id TEXT,
    user_id TEXT,
    scope TEXT NOT NULL DEFAULT 'global',
    project_id TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    context TEXT NOT NULL DEFAULT '{}',
    reinforcement_count INTEGER NOT NULL DEFAULT 0,
    contradiction_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT '',
    last_accessed_at TEXT NOT NULL DEFAULT '',
    deleted INTEGER NOT NULL DEFAULT 0,
    decay_rate REAL NOT NULL DEFAULT 0.01,
    shared INTEGER NOT NULL DEFAULT 0,
    flagged_for_review INTEGER NOT NULL DEFAULT 0,
    run_id TEXT,
    node_run_id TEXT,
    attempt_id TEXT,
    provenance TEXT
)
"""

_SELECT = f"SELECT {', '.join(COLUMNS)} FROM episodic_memories"

#: The upsert, written out rather than assembled from `COLUMNS`.
#:
#: Bandit's B608 fires on any SQL built by string formatting and this repo runs
#: it at a strict zero baseline, so the choice is a literal statement or a
#: `# nosec` on an injection warning. A literal is the better answer: it is
#: greppable, and `test_the_insert_matches_the_column_list` fails if it ever
#: drifts from `COLUMNS`, which is the only property the assembled version
#: actually bought.
_UPSERT = """INSERT INTO episodic_memories (
    memory_id, tier, content, weight, org_id, team_id, agent_id, user_id,
    scope, project_id, source, context, reinforcement_count,
    contradiction_count, created_at, last_accessed_at, deleted, decay_rate,
    shared, flagged_for_review, run_id, node_run_id, attempt_id, provenance
) VALUES (
    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
) ON CONFLICT (memory_id) DO UPDATE SET
    tier = excluded.tier, content = excluded.content,
    weight = excluded.weight, org_id = excluded.org_id,
    team_id = excluded.team_id, agent_id = excluded.agent_id,
    user_id = excluded.user_id, scope = excluded.scope,
    project_id = excluded.project_id, source = excluded.source,
    context = excluded.context,
    reinforcement_count = excluded.reinforcement_count,
    contradiction_count = excluded.contradiction_count,
    created_at = excluded.created_at,
    last_accessed_at = excluded.last_accessed_at,
    deleted = excluded.deleted, decay_rate = excluded.decay_rate,
    shared = excluded.shared,
    flagged_for_review = excluded.flagged_for_review,
    run_id = excluded.run_id, node_run_id = excluded.node_run_id,
    attempt_id = excluded.attempt_id, provenance = excluded.provenance
"""


def _require_owner(memory: EpisodicMemory) -> str:
    """The record's authoritative owner, or a fail-closed refusal (AC-52)."""
    owner = (memory.agent_id or "").strip()
    if not owner:
        raise MemoryOwnerRequired(
            "an episodic memory must carry an authoritative agent owner "
            "(agent_id); a write without one is refused, not defaulted"
        )
    return owner


def _mapped(cursor: Any, row: Any) -> dict[str, Any]:
    """One row as a name-keyed mapping, so `from_row` can read it.

    Built from `cursor.description` rather than by setting
    `Connection.row_factory`: the connection belongs to the caller, and a store
    that reconfigures it changes how every other store sharing it reads.
    """
    return dict(zip([column[0] for column in cursor.description], row, strict=True))


class SqliteEpisodicStore:
    """SQLite-backed episodic store: `EpisodicStore` + `DecayableEpisodicStore`.

    Same ADR-057 write-authority gate and the same W1 ownership gate (AC-52) as
    the PostgreSQL twin: no declared mode refuses every write;
    ``SYSTEM_MANAGED`` denies agent-actor writes and a record without an
    authoritative ``agent_id`` is refused — both before any SQL runs.
    """

    def __init__(
        self, conn: aiosqlite.Connection, exposure_mode: MemoryExposureMode | None = None
    ) -> None:
        self._conn = conn
        self._exposure_mode = exposure_mode

    async def ensure_schema(self) -> None:
        """Create the table, and upgrade one created before the record's fields.

        SQLite has no `ADD COLUMN IF NOT EXISTS`, so the column list is
        inspected first — the same shape `SqliteLearningStore.ensure_schema`
        uses, and for the same reason: `ALTER TABLE ... ADD COLUMN` with a
        constant default is metadata-only, so this is cheap.

        W1 (#3231) adds `provenance` and re-keys `scope` in place by the
        migration-084 rule — the SQLite spelling of the backfill
        `PgEpisodicStore.ensure_schema` runs: a non-empty `project_id` means
        `project`, anything else `global`; rows already carrying a legal
        ownership scope are left alone. Provenance backfills from the legacy
        `user_id` column, or, for rows with neither user nor agent, the
        `"unowned"` marker. `agent_id` is never assigned here — fail closed,
        do not guess; `claim_unowned` is the operator's path.
        """
        async with serialized_schema_upgrade(self._conn):
            await self._conn.execute(_SCHEMA)
            cursor = await self._conn.execute("PRAGMA table_info(episodic_memories)")
            present = {row[1] for row in await cursor.fetchall()}
            for column, ddl in (
                ("project_id", "TEXT NOT NULL DEFAULT ''"),
                ("decay_rate", "REAL NOT NULL DEFAULT 0.01"),
                ("shared", "INTEGER NOT NULL DEFAULT 0"),
                ("flagged_for_review", "INTEGER NOT NULL DEFAULT 0"),
                # Nullable, matching the PostgreSQL column and migration 026's
                # shape for the other record kinds: an empty-string default would
                # make every pre-#64 row claim a Run with an empty id (#64).
                ("run_id", "TEXT"),
                ("node_run_id", "TEXT"),
                ("attempt_id", "TEXT"),
                # W1: the ownership provenance, JSON text like `context`, and
                # nullable for the same reason the producer columns are — an
                # empty-string default would read as a record that cites no
                # one, which is a claim a pre-re-key row has not made.
                ("provenance", "TEXT"),
            ):
                if column not in present:
                    await self._conn.execute(
                        f"ALTER TABLE episodic_memories ADD COLUMN {column} {ddl}"
                    )
            # The migration-084 re-key, in place. Idempotent: each UPDATE's
            # WHERE excludes rows it has already placed.
            await self._conn.execute(
                "UPDATE episodic_memories"
                " SET scope = CASE WHEN project_id IS NOT NULL AND project_id != ''"
                " THEN 'project' ELSE 'global' END"
                " WHERE scope NOT IN ('global', 'project', 'system')"
                " OR (scope = 'global' AND project_id IS NOT NULL AND project_id != '')"
                " OR (scope = 'project' AND (project_id IS NULL OR project_id = ''))"
            )
            # Provenance backfills from the legacy `user_id` column, one row
            # at a time — SQLite has no jsonb_build_object, so the value is
            # built in Python and bound. Idempotent: NULL-only.
            cursor = await self._conn.execute(
                "SELECT memory_id, user_id FROM episodic_memories"
                " WHERE provenance IS NULL AND user_id IS NOT NULL AND user_id != ''"
            )
            for memory_id, user_id in await cursor.fetchall():
                await self._conn.execute(
                    "UPDATE episodic_memories SET provenance = ? WHERE memory_id = ?",
                    (json.dumps({"contributors": [user_id], "evidence_refs": []}), memory_id),
                )
            await self._conn.execute(
                "UPDATE episodic_memories"
                " SET provenance = ?"
                " WHERE provenance IS NULL AND (user_id IS NULL OR user_id = '')"
                " AND (agent_id IS NULL OR agent_id = '')",
                (json.dumps({"contributors": [], "evidence_refs": [], "marker": "unowned"}),),
            )
            agent_table = await self._conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'persistent_agents'"
            )
            if await agent_table.fetchone() is not None:
                await self._conn.execute(
                    "UPDATE episodic_memories SET agent_id = ("
                    " SELECT pa.agent_id FROM persistent_agents pa"
                    " WHERE pa.owner_type = 'user' AND pa.owner_id = episodic_memories.user_id"
                    ") WHERE (agent_id IS NULL OR agent_id = '')"
                    " AND user_id IS NOT NULL AND user_id != ''"
                    " AND EXISTS (SELECT 1 FROM persistent_agents pa"
                    " WHERE pa.owner_type = 'user' AND pa.owner_id = episodic_memories.user_id)"
                )
            await self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_episodic_scope_weight "
                "ON episodic_memories (agent_id, scope, weight DESC)"
            )
            await self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_episodic_memories_run_id ON episodic_memories (run_id)"
            )

    async def store(self, memory: EpisodicMemory, *, actor: Actor = Actor.AGENT) -> str:
        """Store a memory, naming the execution that produced it.

        Upsert, as in PostgreSQL. The producer is resolved before the write by
        the same rule every provenance-bearing store uses: caller first,
        ambient context second, none stored as NULL (#64).

        The write-authority gate is the first statement (ADR-057): a denial
        executes no SQL and commits nothing. The ownership gate is the second
        (AC-52): a memory without an authoritative `agent_id` owner is
        refused — never assigned one by guesswork.
        """
        require_write_authority(self._exposure_mode, "write", actor, subject=type(self).__name__)
        _require_owner(memory)
        provenance = observed_provenance(
            run_id=memory.run_id,
            node_run_id=memory.node_run_id,
            attempt_id=memory.attempt_id,
        )
        memory.run_id = provenance.run_id
        memory.node_run_id = provenance.node_run_id
        memory.attempt_id = provenance.attempt_id
        await self._conn.execute(_UPSERT, to_row(memory, text_timestamps=True))
        await self._conn.commit()
        return memory.memory_id

    async def _fetch(self, sql: str, params: tuple[Any, ...]) -> list[EpisodicMemory]:
        cursor = await self._conn.execute(sql, params)
        rows = await cursor.fetchall()
        return [from_row(_mapped(cursor, row)) for row in rows]

    async def retrieve(
        self,
        query: str,
        *,
        access: MemoryAccess | None = None,
        limit: int = 5,
    ) -> list[EpisodicMemory]:
        """Rank the memories inside `access` against `query`.

        Scope first (§4.2): `access_predicate` — the SQL spelling of
        `matches_scope`, owner AND scope — is in the WHERE clause *before*
        `rank` runs, so semantic relevance cannot expand access (AC-28). An
        absent or unresolved access context returns nothing: there is no
        unscoped read, and no widened query.
        """
        if access is None or not access.resolved:
            return []
        predicate, params = access_predicate(access, itertools.repeat("?"))
        candidates = await self._fetch(
            f"{_SELECT} WHERE deleted = 0 AND {predicate}"  # pi-lens-ignore: python-sql-injection -- _SELECT is this module's constant; predicate is access_predicate's own literals; all values bound
            " ORDER BY weight DESC, memory_id LIMIT ?",
            (*params, RETRIEVAL_CANDIDATE_CAP),
        )
        return rank(query, candidates, k=limit)

    async def reinforce(self, memory_id: str, delta: float = REINFORCE_DELTA) -> None:
        """Raise a memory's weight, clamped to its tier ceiling.

        `BEGIN IMMEDIATE` before the read. SQLite serializes writers, but a
        deferred transaction takes its write lock at the first *write*, so two
        connections can both read the old count and both write `count + 1` —
        the lost feedback event `PgEpisodicStore.reinforce` locks against
        (Codex, #710). Taking the lock up front makes the second connection
        wait instead of reading a snapshot it is about to invalidate.
        """
        await self._conn.execute("BEGIN IMMEDIATE")
        try:
            found = await self._fetch(f"{_SELECT} WHERE memory_id = ?", (memory_id,))
            if found:
                updated = _reinforce(found[0], delta)
                await self._conn.execute(
                    "UPDATE episodic_memories SET weight = ?, reinforcement_count = ?"
                    " WHERE memory_id = ?",
                    (updated.weight, updated.reinforcement_count, memory_id),
                )
        except BaseException:
            await self._conn.rollback()
            raise
        await self._conn.commit()

    async def apply_decay(self, *, now: datetime | None = None) -> DecaySweep:
        """Decay every live memory once, reporting what the sweep touched."""
        moment = now or datetime.now(UTC)
        scanned = decayed = at_floor = 0
        # The whole sweep under one write lock, taken before the read: reading
        # the live set and writing it back afterwards would discard every
        # reinforcement made in between. The PostgreSQL store takes the same
        # lock per row; one lock for the sweep here, because SQLite has no row
        # locks and a single writer is its model anyway (Codex, #710).
        await self._conn.execute("BEGIN IMMEDIATE")
        try:
            for memory in await self._fetch(f"{_SELECT} WHERE deleted = 0", ()):
                floor = clamp_weight(memory.tier, float("-inf"))
                swept = _tick_decay(memory, now=moment)
                await self._conn.execute(
                    "UPDATE episodic_memories SET weight = ?, last_accessed_at = ?"
                    " WHERE memory_id = ?",
                    (swept.weight, swept.last_accessed_at.isoformat(), memory.memory_id),
                )
                scanned += 1
                decayed += swept.weight != memory.weight
                at_floor += swept.weight <= floor
        except BaseException:
            await self._conn.rollback()
            raise
        await self._conn.commit()
        return DecaySweep(scanned=scanned, decayed=decayed, at_floor=at_floor)

    async def list_by_scope(
        self,
        *,
        access: MemoryAccess | None = None,
        min_weight: float = 0.0,
        limit: int = 50,
    ) -> list[EpisodicMemory]:
        """The memories inside `access` at or above `min_weight`, heaviest first.

        There is no unscoped read: an absent or unresolved access context
        compiles to `FALSE` — `_scoped_list_query` is total, so the module
        function a test can inspect says the same thing the short-circuit in
        `retrieve` does. `min_weight` is a ranking bound inside the scope,
        never a widening.
        """
        if access is None or not access.resolved:
            return []
        sql, params = _scoped_list_query(
            access=access,
            min_weight=min_weight,
            limit=limit,
        )
        return await self._fetch(sql, tuple(params))

    async def list_owned(
        self, agent_id: str, *, min_weight: float = 0.0, limit: int = 1000
    ) -> list[EpisodicMemory]:
        """Every live memory this agent owns, across all of its scopes.

        The owner-wide read (the retrieval-side twin of ``claim_unowned``) and
        the one legitimate way to read an agent's whole memory set: its global
        rows plus every project's. Authorized by naming the owner — the same
        rule ``claim_unowned`` uses — not by an access context, because this
        fills a derived artifact (spec §4.4) rather than answering a
        retrieval; per-read scope is still applied on top by ``recall``. A
        blank agent id returns nothing.
        """
        owner = (agent_id or "").strip()
        if not owner:
            return []
        return await self._fetch(
            f"{_SELECT} WHERE deleted = 0 AND agent_id = ? AND weight >= ?"  # pi-lens-ignore: python-sql-injection -- _SELECT is this module's constant; every value is bound
            " ORDER BY weight DESC, memory_id LIMIT ?",
            (owner, min_weight, limit),
        )

    async def claim_unowned(
        self, agent_id: str, *, project_id: str | None = None, limit: int = 1000
    ) -> int:
        """Maintenance: give unowned rows an authoritative owner.

        The durable twin of the in-memory store's method, and the row-level
        answer to migration 084's "rows with neither user nor agent are left
        with `agent_id = NULL`": a maintenance operator (or an app that just
        minted the user's personal agent via `ensure_personal_agent`) claims
        them, and the claim writes through the same `to_row` mapping the
        ordinary write path uses. Authorization is the caller's
        responsibility — this is a maintenance path, not a read path. Blank
        agent ids are refused. Returns how many rows were claimed.
        """
        owner = (agent_id or "").strip()
        if not owner:
            raise MemoryOwnerRequired("claiming unowned memories requires the claiming agent id")
        await self._conn.execute("BEGIN IMMEDIATE")
        try:
            if project_id is None:
                rows = await self._fetch(
                    f"{_SELECT} WHERE (agent_id IS NULL OR agent_id = '')"  # pi-lens-ignore: python-sql-injection -- _SELECT is this module's constant; the only dynamic value is the LIMIT, bound as ?
                    " ORDER BY memory_id LIMIT ?",
                    (limit,),
                )
            else:
                rows = await self._fetch(
                    f"{_SELECT} WHERE (agent_id IS NULL OR agent_id = '')"  # pi-lens-ignore: python-sql-injection -- _SELECT is this module's constant; every value is bound
                    " AND scope = 'project' AND project_id = ? ORDER BY memory_id LIMIT ?",
                    (project_id, limit),
                )
            claimed = 0
            for record in rows:
                cursor = await self._conn.execute(
                    "UPDATE episodic_memories SET agent_id = ?"
                    " WHERE memory_id = ? AND (agent_id IS NULL OR agent_id = '')",
                    (owner, record.memory_id),
                )
                claimed += cursor.rowcount
        except BaseException:
            await self._conn.rollback()
            raise
        await self._conn.commit()
        return claimed

    async def delete_contributions(self, principal_id: str) -> int:
        """Remove one principal's attribution from every row citing them.

        The §4.5 data-subject path this slice can decide without the retention
        policy: `provenance.contributors` is what makes a contribution
        addressable, so removing the principal from it is "contributions gone,
        records intact" — team knowledge survives where policy retains it.
        Deleting or anonymizing the *content* of contributed records awaits
        the retention policy (spec §4.5 leaves retention a property of the
        record) and is deliberately not guessed here. Blank principals are
        refused. Returns how many rows were touched.

        SQLite has no JSON containment operator, so the candidate set is the
        legacy `user_id` column plus a text prefilter on the provenance JSON
        — `_provenance_json` always writes `sort_keys=True` with the
        contributors array first, so a principal cited anywhere in it appears
        as a quoted string in the text. The exact membership check is then
        made in Python on the parsed record, as the PostgreSQL twin does; the
        prefilter only bounds the scan, never decides.
        """
        principal = (principal_id or "").strip()
        if not principal:
            raise ValueError("principal id must not be blank")
        await self._conn.execute("BEGIN IMMEDIATE")
        try:
            cited = json.dumps(principal)
            rows = await self._fetch(
                f"{_SELECT} WHERE user_id = ? OR provenance LIKE ?"  # pi-lens-ignore: python-sql-injection -- _SELECT is this module's constant; both values are bound parameters
                " ORDER BY memory_id",
                (principal, f"%{cited}%"),
            )
            touched = 0
            for record in rows:
                if principal in record.provenance.contributors:
                    record.provenance = MemoryProvenance(
                        contributors=[c for c in record.provenance.contributors if c != principal],
                        evidence_refs=list(record.provenance.evidence_refs),
                    )
                    touched += 1
                # `user_id = ?` selects legacy rows whose stored provenance
                # does not cite the principal; from_row already derived
                # contributors from that column, so the rewrite below is to
                # the normalized shape, not a deletion.
                record.user_id = (
                    record.provenance.contributors[0] if record.provenance.contributors else None
                )
                await self._conn.execute(_UPSERT, to_row(record, text_timestamps=True))
        except BaseException:
            await self._conn.rollback()
            raise
        await self._conn.commit()
        return touched

    async def produced_by(self, run_id: str, *, org_id: str = "") -> list[EpisodicMemory]:
        """The memories this Run stored, newest first.

        Same rule as the PostgreSQL original and `SqliteLearningStore`
        (#709): a blank `run_id` returns nothing, and `org_id` is a predicate
        in the WHERE rather than a post-filter (#64).
        """
        if not run_id:
            return []
        return await self._fetch(
            f"{_SELECT} WHERE run_id = ? AND org_id = ? AND deleted = 0"
            " ORDER BY created_at DESC, memory_id",
            (run_id, org_id),
        )


def _scoped_list_query(
    *,
    access: MemoryAccess | None,
    min_weight: float,
    limit: int,
) -> tuple[str, list[Any]]:
    """The SQL `list_by_scope` runs, built in one place — the PG twin's shape.

    `access_predicate` is `matches_scope` compiled, and an unresolved context
    compiles to `FALSE`, so the function is total: a caller that forgets the
    short-circuit still cannot widen the query. The `?` marker is the only
    difference from `_scoped_list_query` in `pg_episodic`.
    """
    markers = itertools.repeat("?")
    params: list[Any] = []
    clauses = ["deleted = 0"]
    predicate, scope_params = access_predicate(access, markers)
    clauses.append(predicate)
    params.extend(scope_params)
    params.append(min_weight)
    clauses.append(f"weight >= {next(markers)}")
    params.append(limit)
    return (
        f"{_SELECT} WHERE {' AND '.join(clauses)}"  # pi-lens-ignore: python-sql-injection -- _SELECT is this module's constant; clauses are this function's literals plus access_predicate's compiled predicate; every value is bound
        f" ORDER BY weight DESC, memory_id LIMIT {next(markers)}",
        params,
    )
