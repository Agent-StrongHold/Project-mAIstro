"""PostgreSQL episodic memory store (ADR-083026-a322).

`episodic_memories` existed from migration 001 and no Python outside `alembic/`
named it: the only `EpisodicStore` was a list on the heap, wired even under a
`postgresql://` URL. This is the reader and the writer.

Two properties are deliberate and each has a test.

**The scope filter runs in the database.** The predicate comes from
`maistro.memory.scopes.scope_predicate`, compiled from the same filter list
`matches_scope` decides on, so a durable read applies the cross-org rules rather
than fetching every row and letting Python sort it out (#188's property, for the
reason #622 gives: one rule, not a second spelling).

**The decay formula stays in Python.** `apply_decay` reads the live rows,
applies `tick_decay` -- the function the in-memory store applies -- and writes
each back. An `UPDATE` restating the arithmetic would drift from a formula that
reads each row's own `decay_rate` and `last_accessed_at`.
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
from maistro.types.memory import (
    REINFORCE_DELTA,
    DecaySweep,
    EpisodicMemory,
    MemoryOwnerRequired,
    MemoryProvenance,
)

if TYPE_CHECKING:
    import asyncpg

_SELECT = f"SELECT {', '.join(COLUMNS)} FROM episodic_memories"

#: The upsert, written out rather than assembled from `COLUMNS`.
#:
#: `$12::text::jsonb` is `context`: bound as text and cast by the server, so
#: the write does not depend on the connection carrying the JSON codecs
#: `get_pool` registers -- a caller-supplied pool need not (Codex, #710).
#: See `episodic_rows.to_row` for why the text is not passed uncast.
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
    $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::text::jsonb, $13,
    $14, $15, $16, $17, $18, $19, $20, $21, $22, $23, $24::text::jsonb
) ON CONFLICT (memory_id) DO UPDATE SET
    tier = EXCLUDED.tier, content = EXCLUDED.content,
    weight = EXCLUDED.weight, org_id = EXCLUDED.org_id,
    team_id = EXCLUDED.team_id, agent_id = EXCLUDED.agent_id,
    user_id = EXCLUDED.user_id, scope = EXCLUDED.scope,
    project_id = EXCLUDED.project_id, source = EXCLUDED.source,
    context = EXCLUDED.context,
    reinforcement_count = EXCLUDED.reinforcement_count,
    contradiction_count = EXCLUDED.contradiction_count,
    created_at = EXCLUDED.created_at,
    last_accessed_at = EXCLUDED.last_accessed_at,
    deleted = EXCLUDED.deleted, decay_rate = EXCLUDED.decay_rate,
    shared = EXCLUDED.shared,
    flagged_for_review = EXCLUDED.flagged_for_review,
    run_id = EXCLUDED.run_id, node_run_id = EXCLUDED.node_run_id,
    attempt_id = EXCLUDED.attempt_id, provenance = EXCLUDED.provenance
"""


def _placeholders(start: int) -> Any:
    """`$n` markers from `start` upward, for `access_predicate`."""
    return (f"${index}" for index in itertools.count(start))


def _require_owner(memory: EpisodicMemory) -> str:
    """The record's authoritative owner, or a fail-closed refusal (AC-52)."""
    owner = (memory.agent_id or "").strip()
    if not owner:
        raise MemoryOwnerRequired(
            "an episodic memory must carry an authoritative agent owner "
            "(agent_id); a write without one is refused, not defaulted"
        )
    return owner


async def _ownership_rekey(conn: Any) -> None:
    """Re-key existing rows to the ownership shape, idempotently.

    The belt-and-braces twin of migration 084's data pass (the migration is
    the canonical path and additionally *mints* personal agents for the
    users legacy rows cite; this routine never mints — no UserStore to
    validate an owner against, and an unvalidated owner is an owner the row
    must not claim). Every statement is guarded so a database already
    migrated is a no-op:

    - `scope` re-keys by the migration rule: non-empty `project_id` means
      `project`, anything else `global`. Rows already carrying a legal
      ownership scope (`global`/`project`/`system`) are left alone.
    - `provenance` backfills from the legacy `user_id` column, or, for rows
      with neither user nor agent, the `"unowned"` marker — contributor-less
      and invisible to scoped reads until `claim_unowned` assigns an owner.
    - `agent_id` is assigned only where the user's personal agent *already
      exists* (skipped entirely when the table does not). Rows whose user
      never got an agent stay NULL: fail closed, do not guess.
    """
    await conn.execute(
        "UPDATE episodic_memories"
        " SET scope = CASE WHEN project_id IS NOT NULL AND project_id != ''"
        " THEN 'project' ELSE 'global' END"
        " WHERE scope NOT IN ('global', 'project', 'system')"
        " OR (scope = 'global' AND project_id IS NOT NULL AND project_id != '')"
        " OR (scope = 'project' AND (project_id IS NULL OR project_id = ''))"
    )
    await conn.execute(
        "UPDATE episodic_memories"
        " SET provenance = jsonb_build_object('contributors', jsonb_build_array(user_id),"
        " 'evidence_refs', '[]'::jsonb)"
        " WHERE provenance IS NULL AND user_id IS NOT NULL AND user_id != ''"
    )
    await conn.execute(
        "UPDATE episodic_memories"
        " SET provenance = jsonb_build_object('contributors', '[]'::jsonb,"
        " 'evidence_refs', '[]'::jsonb, 'marker', 'unowned')"
        " WHERE provenance IS NULL AND (user_id IS NULL OR user_id = '')"
        " AND (agent_id IS NULL OR agent_id = '')"
    )
    agents = await conn.fetchval("SELECT to_regclass('public.persistent_agents')")
    if agents is not None:
        await conn.execute(
            "UPDATE episodic_memories e SET agent_id = pa.agent_id"
            " FROM persistent_agents pa"
            " WHERE (e.agent_id IS NULL OR e.agent_id = '')"
            " AND e.user_id IS NOT NULL AND e.user_id != ''"
            " AND pa.owner_type = 'user' AND pa.owner_id = e.user_id"
        )


class PgEpisodicStore:
    """PostgreSQL-backed episodic store: `EpisodicStore` + `DecayableEpisodicStore`.

    The ADR-057 write-authority gate sits at `store`: no declared mode refuses
    every write; ``SYSTEM_MANAGED`` denies agent-actor writes before any SQL.
    Decay and reinforcement are ADR-080 dynamics, orthogonal to exposure mode
    per SPEC-062126-5d56, and stay ungated.
    """

    def __init__(self, pool: asyncpg.Pool, exposure_mode: MemoryExposureMode | None = None) -> None:
        self._pool = pool
        self._exposure_mode = exposure_mode

    async def ensure_schema(self) -> None:
        """Belt-and-braces for a database migrated before the columns.

        ALTER-only, no CREATE TABLE: `alembic/versions/` owns this table, and
        `PgLearningStore.ensure_schema` records why a store that creates its own
        is how the schema drifts from the migrations. The columns here are ones
        the record carries, so a database a revision behind loses them silently
        rather than failing -- which is worse than a cheap idempotent ALTER at
        startup.

        W1 (#3231) adds the ownership shape: the `provenance` JSONB column, the
        `agent_id` index the scoped reads filter through, and `_ownership_rekey`
        -- the guarded data pass that brings pre-re-key rows into the shape so
        the durable reads and the in-memory rule agree. Migration 084 is the
        canonical path; this is the safety net for a database a revision
        behind.
        """
        async with self._pool.acquire() as conn:
            for column, ddl in (
                ("project_id", "TEXT NOT NULL DEFAULT ''"),
                ("decay_rate", "DOUBLE PRECISION NOT NULL DEFAULT 0.01"),
                ("shared", "BOOLEAN NOT NULL DEFAULT FALSE"),
                ("flagged_for_review", "BOOLEAN NOT NULL DEFAULT FALSE"),
                # Nullable, the shape migration 026 gave learnings, outcomes
                # and design_outputs: `NOT NULL DEFAULT ''` would make every
                # pre-#64 row claim a Run whose id is the empty string (#64).
                ("run_id", "TEXT"),
                ("node_run_id", "TEXT"),
                ("attempt_id", "TEXT"),
                # The ownership provenance (W1 #3231): nullable because the
                # re-key below fills it for every pre-existing row, and every
                # new write carries it.
                ("provenance", "JSONB"),
            ):
                await conn.execute(
                    f"ALTER TABLE episodic_memories ADD COLUMN IF NOT EXISTS {column} {ddl}"  # pi-lens-ignore: python-sql-injection -- column names from the module's own tuple; no caller input
                )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_episodic_memories_agent_id"
                " ON episodic_memories (agent_id)"
            )
            await _ownership_rekey(conn)

    async def store(self, memory: EpisodicMemory, *, actor: Actor = Actor.AGENT) -> str:
        """Store a memory, naming the execution that produced it. Returns its
        `memory_id`.

        An upsert, because `memory_id` is `UNIQUE` on the table and a second
        `store` of the same id would otherwise raise. `InMemoryEpisodicStore`
        appends and would hold two; one row per id is the durable answer, and
        the id is the record's identity in every other method here.

        The producer is resolved before the write: what the caller named beats
        the ambient context, and a write with no execution in scope stores NULL
        rather than an id-shaped empty string (#64).

        The write-authority gate is the first statement (ADR-057): a denial
        executes no SQL. The ownership gate is the second (AC-52): a memory
        without an authoritative `agent_id` owner is refused — never assigned
        one by guesswork.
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
        async with self._pool.acquire() as conn:
            await conn.execute(
                _UPSERT, *to_row(memory, text_timestamps=False)
            )  # pi-lens-ignore: python-sql-injection -- static module literal; every value is a bound parameter
        return memory.memory_id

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
        `rank` runs, so semantic relevance cannot expand access (AC-28). The
        scope filter is the database's work, for the reason #622 gives: one
        rule, not a post-filter. An absent or unresolved access context
        returns nothing — there is no unscoped read, and no widened query.
        """
        if access is None or not access.resolved:
            return []
        predicate, params = access_predicate(access, _placeholders(1))
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"{_SELECT} WHERE deleted = FALSE AND {predicate}"  # pi-lens-ignore: python-sql-injection -- _SELECT is this module's constant; predicate is access_predicate's own literals; all values bound
                f" ORDER BY weight DESC, memory_id LIMIT ${len(params) + 1}",
                *params,
                RETRIEVAL_CANDIDATE_CAP,
            )
        # The same `rank` the in-memory store calls. #622 collapsed four
        # spellings of ADR-080 part D into this function; a SQL restatement
        # would be the fifth.
        return rank(query, [from_row(row) for row in rows], k=limit)

    async def reinforce(self, memory_id: str, delta: float = REINFORCE_DELTA) -> None:
        """Raise a memory's weight, clamped to its tier ceiling.

        Read and write in one transaction, over a row it has locked. The point
        of a durable store is that replicas share it, so two workers
        reinforcing the same memory is the ordinary case — and an unlocked
        read-modify-write there has both compute `count + 1` from one snapshot
        and one feedback event disappear (Codex, #710). A concurrent decay
        sweep would overwrite the new weight the same way; it takes the same
        lock.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                f"{_SELECT} WHERE memory_id = $1 FOR UPDATE", memory_id
            )  # pi-lens-ignore: python-sql-injection -- _SELECT is this module's constant; memory_id is bound
            if row is None:
                return
            updated = _reinforce(from_row(row), delta)
            await conn.execute(
                "UPDATE episodic_memories SET weight = $1, reinforcement_count = $2"
                " WHERE memory_id = $3",
                updated.weight,
                updated.reinforcement_count,
                memory_id,
            )

    async def apply_decay(self, *, now: datetime | None = None) -> DecaySweep:
        """Decay every live memory once, reporting what the sweep touched."""
        moment = now or datetime.now(UTC)
        scanned = decayed = at_floor = 0
        async with self._pool.acquire() as conn:
            ids = [
                record["memory_id"]
                for record in await conn.fetch(
                    "SELECT memory_id FROM episodic_memories WHERE deleted = FALSE"
                )
            ]
            for memory_id in ids:
                # One transaction per memory, over a row this one has locked —
                # `reinforce`'s lock from the other side. A sweep that read
                # every row up front and wrote them all back would discard
                # every reinforcement made in between. Per row rather than one
                # long transaction, so a sweep does not hold the whole live set
                # locked (Codex, #710).
                async with conn.transaction():
                    row = await conn.fetchrow(
                        f"{_SELECT} WHERE memory_id = $1 AND deleted = FALSE FOR UPDATE",
                        memory_id,
                    )
                    if row is None:
                        continue
                    memory = from_row(row)
                    floor = clamp_weight(memory.tier, float("-inf"))
                    swept = _tick_decay(memory, now=moment)
                    await conn.execute(
                        "UPDATE episodic_memories SET weight = $1, last_accessed_at = $2"
                        " WHERE memory_id = $3",
                        swept.weight,
                        swept.last_accessed_at,
                        memory.memory_id,
                    )
                scanned += 1
                decayed += swept.weight != memory.weight
                at_floor += swept.weight <= floor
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
        function a test can `EXPLAIN` says the same thing the short-circuit
        in `retrieve` does. `min_weight` is a ranking bound inside the scope,
        never a widening.
        """
        if access is None or not access.resolved:
            return []
        sql, params = _scoped_list_query(
            access=access,
            min_weight=min_weight,
            limit=limit,
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
        return [from_row(row) for row in rows]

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
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"{_SELECT} WHERE deleted = FALSE AND agent_id = $1 AND weight >= $2"  # pi-lens-ignore: python-sql-injection -- _SELECT is this module's constant; every value is bound
                " ORDER BY weight DESC, memory_id LIMIT $3",
                owner,
                min_weight,
                limit,
            )
        return [from_row(row) for row in rows]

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
        async with self._pool.acquire() as conn, conn.transaction():
            if project_id is None:
                rows = await conn.fetch(
                    f"{_SELECT} WHERE (agent_id IS NULL OR agent_id = '')"  # pi-lens-ignore: python-sql-injection -- _SELECT is this module's constant; the only dynamic value is the LIMIT, bound as $1
                    " ORDER BY memory_id LIMIT $1 FOR UPDATE",
                    limit,
                )
            else:
                rows = await conn.fetch(
                    f"{_SELECT} WHERE (agent_id IS NULL OR agent_id = '')"  # pi-lens-ignore: python-sql-injection -- _SELECT is this module's constant; every value is bound
                    " AND scope = 'project' AND project_id = $2 ORDER BY memory_id LIMIT $1"
                    " FOR UPDATE",
                    limit,
                    project_id,
                )
            claimed = 0
            for row in rows:
                record = from_row(row)
                record.agent_id = owner
                status = await conn.execute(
                    "UPDATE episodic_memories SET agent_id = $1"
                    " WHERE memory_id = $2 AND (agent_id IS NULL OR agent_id = '')",
                    owner,
                    record.memory_id,
                )
                if status.endswith("1"):
                    claimed += 1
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

        Candidate rows are found by JSONB containment on the contributors
        array plus the legacy `user_id` column (pre-re-key rows whose only
        citation is that column), then each rewrite goes through
        `from_row`/`to_row` so the mapping is the one spelling.
        """
        principal = (principal_id or "").strip()
        if not principal:
            raise ValueError("principal id must not be blank")
        cited = json.dumps({"contributors": [principal]})
        async with self._pool.acquire() as conn, conn.transaction():
            rows = await conn.fetch(
                f"{_SELECT} WHERE user_id = $1 OR provenance @> $2::jsonb"  # pi-lens-ignore: python-sql-injection -- _SELECT is this module's constant; both values are bound parameters
                " ORDER BY memory_id",
                principal,
                cited,
            )
            touched = 0
            for row in rows:
                record = from_row(row)
                if principal not in record.provenance.contributors:
                    # `user_id = $1` selects legacy rows whose stored provenance
                    # does not cite the principal; from_row already derived
                    # contributors from that column, so this is a rewrite to
                    # the normalized shape, not a deletion.
                    pass
                else:
                    contributors = [c for c in record.provenance.contributors if c != principal]
                    record.provenance = MemoryProvenance(
                        contributors=contributors,
                        evidence_refs=list(record.provenance.evidence_refs),
                    )
                    touched += 1
                record.user_id = (
                    record.provenance.contributors[0] if record.provenance.contributors else None
                )
                await conn.execute(
                    _UPSERT, *to_row(record, text_timestamps=False)
                )  # pi-lens-ignore: python-sql-injection -- static module literal; every value is a bound parameter
            return touched

    async def produced_by(self, run_id: str, *, org_id: str = "") -> list[EpisodicMemory]:
        """The memories this Run stored, newest first.

        Same rule as `PgLearningStore.produced_by` (#709): a blank `run_id`
        returns nothing rather than every unattributed memory, and `org_id` is
        a predicate in the WHERE clause, so the Run's name cannot widen what a
        caller can read (#64, building on #844's scope rule).
        """
        if not run_id:
            return []
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"{_SELECT} WHERE run_id = $1 AND org_id = $2 AND deleted = FALSE"
                " ORDER BY created_at DESC, memory_id",
                run_id,
                org_id,
            )
        return [from_row(row) for row in rows]


def _scoped_list_query(
    *,
    access: MemoryAccess | None,
    min_weight: float,
    limit: int,
) -> tuple[str, list[Any]]:
    """The SQL `list_by_scope` runs, built in one place.

    A module function so a test can `EXPLAIN` the query that actually runs
    rather than a hand-copied one: what AC-4 is about -- that the scope filter
    is the server's work -- is only visible in the plan. The predicate is
    `access_predicate` — owner AND scope, the same rule `matches_scope`
    decides in Python — and an unresolved context compiles to `FALSE`, so the
    function is total: a caller that forgets the short-circuit still cannot
    widen the query.
    """
    markers = _placeholders(1)
    params: list[Any] = []
    clauses = ["deleted = FALSE"]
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
