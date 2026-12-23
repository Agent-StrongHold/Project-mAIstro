"""PostgreSQL learning store."""

from __future__ import annotations

import itertools
import json
import logging
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.memory.exposure import Actor, MemoryExposureMode, require_write_authority
from maistro.memory.learnings import lifecycle as learning_lifecycle
from maistro.memory.learnings.evidence import (
    DEFAULT_MIN_PROMOTION_CONFIDENCE,
    merge_applicability,
    promotion_blockers,
)
from maistro.memory.learnings.lifecycle import (
    InvalidStageTransition,
    StageTransition,
    plan_advance,
)
from maistro.memory.vectors import EMBEDDING_DIMENSIONS, to_pgvector_literal
from maistro.observability.correlation import ExecutionProvenance, observed_provenance
from maistro.persistence.learning_contract import (
    LEARNING_GENERATED_FIELDS,
    LEARNING_PERSISTED_FIELDS,
)
from maistro.persistence.learning_scope import learning_scope_predicate
from maistro.types.memory import (
    CONTRADICT_DELTA,
    DEFAULT_LEARNING_CONFIDENCE,
    EPISTEMIC_BONUS,
    REINFORCE_DELTA,
    EpistemicType,
    Learning,
    LearningStage,
    MemoryScope,
)

if TYPE_CHECKING:
    import asyncpg
    import asyncpg.pool

logger = logging.getLogger("maistro.persistence.learnings")

#: pgvector's filtered-recall mode for HNSW. Named so the reason for
#: `relaxed_order` over `strict_order` sits with the value rather than only
#: in the query that uses it.
_ITERATIVE_SCAN = "relaxed_order"

# Kept next to the INSERT contract so the conformance test can detect a new
# Learning field that is not represented by both persistence twins.
_PG_PERSISTED_FIELDS = LEARNING_PERSISTED_FIELDS
_PG_GENERATED_FIELDS = LEARNING_GENERATED_FIELDS
_PG_INSERT_FIELDS = (
    "category",
    "trigger_keys",
    "learning",
    "tool_name",
    "source_query",
    "agent_id",
    "user_id",
    "org_id",
    "team_id",
    "scope",
    "hit_count",
    "status",
    "rca_category",
    "rca_prevention",
    "success_after_use",
    "failure_after_use",
    "run_id",
    "node_run_id",
    "attempt_id",
    "epistemic_type",
    "works_when",
    "avoid_in",
    "confidence",
    "evidence_run_ids",
    "evaluation_ids",
    "applicability",
    "reinforcement_count",
    "contradiction_count",
    "created_at",
    "last_confirmed_at",
    "stage",
    "validated_by",
    "validated_at",
    # The Gauntlet's audit trail beyond the ladder's own columns (M4-B2).
    "validated_evaluator_version",
    "validation_run_ids",
    "validation_content_hash",
    "promoted_by",
    "supersedes",
    "superseded_by",
)

#: The belt-and-braces upgrade adds these in `ensure_schema`, mirroring what
#: the applicability/lifecycle migrations declare. `confidence` stays nullable
#: on disk — an unmeasured row is stored as NULL — while the decode maps a
#: pre-lifecycle NULL to the dataclass default, so a legacy row reads back as
#: the local empirical learning at default confidence it implicitly was
#: (never as measured, and promotion still blocks it at the floor).
_EPISTEMIC_COLUMNS = (
    ("epistemic_type", "TEXT NOT NULL DEFAULT 'empirical'"),
    ("works_when", "JSONB NOT NULL DEFAULT '[]'::jsonb"),
    ("avoid_in", "JSONB NOT NULL DEFAULT '[]'::jsonb"),
    ("confidence", "DOUBLE PRECISION"),
    ("evidence_run_ids", "JSONB NOT NULL DEFAULT '[]'::jsonb"),
    ("evaluation_ids", "JSONB NOT NULL DEFAULT '[]'::jsonb"),
    ("applicability", "JSONB NOT NULL DEFAULT '{}'::jsonb"),
    ("reinforcement_count", "INTEGER NOT NULL DEFAULT 0"),
    ("contradiction_count", "INTEGER NOT NULL DEFAULT 0"),
    ("last_confirmed_at", "TIMESTAMPTZ"),
    ("validated_at", "TIMESTAMPTZ"),
    ("validated_evaluator_version", "TEXT NOT NULL DEFAULT ''"),
    ("validation_run_ids", "JSONB NOT NULL DEFAULT '[]'::jsonb"),
    ("validation_content_hash", "TEXT NOT NULL DEFAULT ''"),
    ("supersedes", "BIGINT"),
    ("superseded_by", "BIGINT"),
)


def similarity_query(
    *, scoped_to_agent: bool, scoped_to_user: bool = False, scoped_to_team: bool = False
) -> str:
    """The SQL `find_similar` runs, built in one place.

    A module function rather than an inline string so a test can `EXPLAIN` the
    real query. The property #188 is about -- that PostgreSQL applies the scope
    filter, rather than Python applying it after an unscoped fetch -- is only
    visible in the plan, and a plan check against a hand-copied query proves
    nothing about the query that actually runs.

    The agent clause keeps the widening both SQL twins shipped: a learning
    with `agent_id = ''` is the org-wide shared pool an agent-scoped read
    still sees. `team_id`/`user_id` are exact — an empty value there means
    "not recorded", which must not republish unknown-provenance rows to every
    team or user in the org. See `persistence.learning_scope` for the shared
    rule.
    """
    clauses = [
        "status = 'active'",
        "org_id = $2",
        "embedding IS NOT NULL",
    ]
    next_placeholder = 3
    for enabled, column in (
        (scoped_to_team, "team_id"),
        (scoped_to_user, "user_id"),
        (scoped_to_agent, "agent_id"),
    ):
        if enabled:
            if column == "agent_id":
                clauses.append(f"({column} = ${next_placeholder} OR {column} = '')")
            else:
                clauses.append(f"{column} = ${next_placeholder}")
            next_placeholder += 1
    return (
        "SELECT * FROM learnings WHERE "
        + " AND ".join(clauses)
        + f" ORDER BY embedding <=> $1::vector LIMIT ${next_placeholder}"
    )


#: Fence for the belt-and-braces schema DDL below, in the style of
#: `events.pg_stores._SCHEMA_LOCK_KEY` ("mais") and
#: `persistence.pg_audit._SCHEMA_LOCK_KEY` ("mau"). `CREATE INDEX IF NOT EXISTS`'s
#: existence check and the insert into `pg_class` are not atomic across
#: processes: two replicas booting against the same database can both pass the
#: check and one dies with a duplicate key on `pg_class_relname_nsp_index`
#: (observed live on pgvector/pg18 during the #860 two-replica concurrent boot).
#: Taking a transaction-scoped advisory lock first makes the check-then-create
#: sequence a critical section, so the loser waits and then sees the index
#: already present. Key is distinct from every other advisory user in the repo:
#: "mael" = 0x6D61656C.
_SCHEMA_LOCK_KEY = 0x6D61_656C  # "mael"


class PgLearningStore:
    """PostgreSQL-backed learning store.

    Write authority (ADR-057): constructed without an ``exposure_mode`` the
    store refuses every write and promotion with ``MemoryUndeclaredModeError``;
    with ``SYSTEM_MANAGED``, agent-actor writes and promotions raise
    ``MemoryWriteDenied``. The gate is the first statement of each mutating
    method, so a refusal executes no SQL and leaves no partial state.
    """

    def __init__(self, pool: asyncpg.Pool, exposure_mode: MemoryExposureMode | None = None) -> None:
        self._pool = pool
        self._exposure_mode = exposure_mode

    async def ensure_schema(self) -> None:
        """Add the `org_id` column and its index if they are missing.

        ALTER-only, with no CREATE TABLE, because the table has an owner:
        `alembic/versions/` defines `learnings` and every column this class
        reads. (An earlier version of this docstring said nothing in the
        repository defined the table. That was already wrong when written —
        migration 001 creates it — and acting on it is part of how the schema
        drifted from the stores until #122 ran the two against each other.)

        What remains here is a belt-and-braces upgrade for a database migrated
        before `org_id` existed: idempotent, cheap, and safe to run at startup.
        Failing loudly on a missing scope column is the right direction for a
        filter whose absence is a cross-scope read — but the migration is what
        should be relied on, not this.

        The whole upgrade runs inside one transaction guarded by a
        transaction-scoped advisory lock: concurrently booting replicas
        serialize here instead of racing `CREATE INDEX IF NOT EXISTS`'s
        non-atomic check-then-create into a duplicate-key crash (#860 F7).
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _SCHEMA_LOCK_KEY)
            await conn.execute(
                "ALTER TABLE learnings ADD COLUMN IF NOT EXISTS org_id TEXT NOT NULL DEFAULT ''"
            )
            for column, column_type in _EPISTEMIC_COLUMNS:
                await conn.execute(
                    f"ALTER TABLE learnings ADD COLUMN IF NOT EXISTS {column} {column_type}"
                )
            # M4-B1 (ADR-103): stage columns, same belt-and-braces upgrade
            # posture as org_id. Pre-ladder rows land on the bottom rung with
            # blank actors — the truth about rows nothing validated.
            await conn.execute(
                "ALTER TABLE learnings ADD COLUMN IF NOT EXISTS "
                "stage TEXT NOT NULL DEFAULT 'memory'"
            )
            await conn.execute(
                "ALTER TABLE learnings ADD COLUMN IF NOT EXISTS "
                "validated_by TEXT NOT NULL DEFAULT ''"
            )
            await conn.execute(
                "ALTER TABLE learnings ADD COLUMN IF NOT EXISTS "
                "promoted_by TEXT NOT NULL DEFAULT ''"
            )
            # The append-only ladder audit trail. Created here as well as in
            # migration 048 for the same reason the scope index is: startup
            # may run against a database migrated before the ladder existed.
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS learning_stage_transitions (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    learning_id BIGINT NOT NULL,
                    org_id TEXT NOT NULL DEFAULT '',
                    from_stage TEXT NOT NULL,
                    to_stage TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_learning_stage_transitions_learning "
                "ON learning_stage_transitions (learning_id, id)"
            )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_learnings_scope "
                "ON learnings (org_id, agent_id, status)"
            )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_learnings_scope_axes "
                "ON learnings (org_id, team_id, user_id, agent_id, status)"
            )

    async def store(self, learning: Learning, *, actor: Actor = Actor.AGENT) -> int:
        """Store a learning, naming the execution that produced it.

        Resolved before the dedup read, not after: the deduplicating branch
        returns early, and a provenance read that only happens on the insert
        path would be a second place for the rule to live (#709). The resolved
        record (not just the insert) carries it: a learning that relies on the
        ambient `bind_execution_context` for its ids must still contribute the
        current Run to the surviving row's evidence when it dedupes.

        The write-authority gate precedes even the provenance read (ADR-057): a
        denied agent write executes no SQL.
        """
        require_write_authority(self._exposure_mode, "write", actor, subject=type(self).__name__)
        provenance = observed_provenance(
            run_id=learning.run_id,
            node_run_id=learning.node_run_id,
            attempt_id=learning.attempt_id,
        )
        async with self._pool.acquire() as conn:
            return await self._dedup_or_insert(conn, learning, provenance)

    async def _dedup_or_insert(
        self,
        conn: asyncpg.pool.PoolConnectionProxy,
        learning: Learning,
        provenance: ExecutionProvenance,
    ) -> int:
        """Run the dedup probe then insert on an existing connection/transaction.

        Shared by `store` and `supersede` so a superseding write can join the
        retirement, replacement and lineage updates into one transaction: any
        failure rolls the whole supersession back, leaving the original row
        active instead of retired with no replacement.
        """
        dedup_id = await self._bump_dedup_hit(conn, learning, provenance)
        if dedup_id is not None:
            return dedup_id

        row = await conn.fetchrow(
            # source_query, team_id and hit_count are written, not
            # omitted: all three are columns the read paths select, and a
            # column the writer skips is a column that always reads back as
            # its default. `hit_count` is usually 0 on a new learning, but
            # a caller that supplies one — a re-import, a merge — must get
            # it back, and `find_relevant` orders by it. The lifecycle
            # fields (ADR-100126-8c2d) are written for the same reason: a restart
            # must not demote a validated learning back to a local belief.
            """INSERT INTO learnings
               (category, trigger_keys, learning, tool_name, source_query,
                agent_id, user_id, org_id, team_id, scope, hit_count, status,
                rca_category, rca_prevention,
                success_after_use, failure_after_use,
                run_id, node_run_id, attempt_id,
                epistemic_type, works_when, avoid_in, confidence,
                evidence_run_ids, evaluation_ids,
                applicability, reinforcement_count, contradiction_count,
                created_at, last_confirmed_at,
                stage, validated_by, validated_at,
                validated_evaluator_version, validation_run_ids,
                validation_content_hash, promoted_by,
                supersedes, superseded_by)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12,
                       $13, $14, $15, $16, $17, $18, $19, $20, $21, $22,
                       $23, $24, $25, $26, $27, $28, $29, $30, $31, $32,
                       $33, $34, $35, $36, $37, $38, $39)
               RETURNING id""",
            learning.category,
            _dump_keys(learning.trigger_keys),
            learning.learning,
            learning.tool_name,
            learning.source_query,
            learning.agent_id or "",
            learning.user_id,
            learning.org_id or "",
            learning.team_id or "",
            learning.scope,
            learning.hit_count,
            learning.status,
            learning.rca_category,
            learning.rca_prevention,
            learning.success_after_use,
            learning.failure_after_use,
            # `as_columns` owns the "blank means absent" rule for every
            # store that writes it (#709).
            *provenance.as_columns(),
            learning.epistemic_type,
            _dump_keys(learning.works_when),
            _dump_keys(learning.avoid_in),
            learning.confidence,
            _dump_keys(learning.evidence_run_ids),
            _dump_keys(learning.evaluation_ids),
            json.dumps(learning.applicability),
            learning.reinforcement_count,
            learning.contradiction_count,
            learning.created_at,
            learning.last_confirmed_at,
            learning.stage,
            learning.validated_by,
            learning.validated_at,
            learning.validated_evaluator_version,
            _dump_keys(learning.validation_run_ids),
            learning.validation_content_hash,
            learning.promoted_by,
            learning.supersedes,
            learning.superseded_by,
        )
        return int(row["id"]) if row else 0

    async def _bump_dedup_hit(
        self,
        conn: asyncpg.pool.PoolConnectionProxy,
        learning: Learning,
        provenance: ExecutionProvenance,
    ) -> int | None:
        """Return the id of the same-scope active row this learning dedupes into.

        The probe half of `store`: tool name, org, team, user, agent and
        `active` status must all match (scoped so storing for org A cannot bump
        org B's hit_count or hand back B's id), and at least half of the new
        trigger keys must already be present. A match has its `hit_count`
        bumped here — where the row is in hand — so `store` stays a straight
        probe-then-insert.
        """
        existing = await conn.fetch(
            """SELECT id, trigger_keys, works_when, avoid_in, confidence,
                      evidence_run_ids, evaluation_ids FROM learnings
               WHERE tool_name = $1 AND org_id = $2
                 AND team_id = $3 AND user_id IS NOT DISTINCT FROM $4
                 AND agent_id = $5 AND status = 'active'""",
            learning.tool_name,
            learning.org_id or "",
            learning.team_id or "",
            learning.user_id,
            learning.agent_id or "",
        )
        new_keys = set(learning.trigger_keys)
        for row in existing:
            existing_keys = set(_load_keys(row["trigger_keys"]))
            if new_keys and existing_keys:
                overlap = len(new_keys & existing_keys) / len(new_keys)
                if overlap >= 0.5:
                    # Dedup consolidates: the reworded claim replaces the text,
                    # never the evidence or applicability beneath it (M4-B3).
                    # `merge_applicability` stays the one rule; a throwaway
                    # Learning carries the row's current values through it.
                    prior = Learning(
                        works_when=_load_keys(row["works_when"]),
                        avoid_in=_load_keys(row["avoid_in"]),
                        confidence=row["confidence"],
                        evidence_run_ids=_load_keys(row["evidence_run_ids"]),
                        evaluation_ids=_load_keys(row["evaluation_ids"]),
                    )
                    # The merge folds `incoming.run_id` into the evidence list,
                    # so it must see the ids `store` resolved, not the blank
                    # fields of a learning that leaned on the ambient context
                    # — otherwise a deduplicated write silently drops the
                    # very execution the consolidation should retain.
                    incoming = replace(
                        learning,
                        run_id=provenance.run_id,
                        node_run_id=provenance.node_run_id,
                        attempt_id=provenance.attempt_id,
                    )
                    merge_applicability(prior, incoming)
                    await conn.execute(
                        """UPDATE learnings SET works_when = $1, avoid_in = $2,
                           confidence = $3, evidence_run_ids = $4,
                           evaluation_ids = $5 WHERE id = $6""",
                        _dump_keys(prior.works_when),
                        _dump_keys(prior.avoid_in),
                        prior.confidence,
                        _dump_keys(prior.evidence_run_ids),
                        _dump_keys(prior.evaluation_ids),
                        row["id"],
                    )
                    await conn.execute(
                        "UPDATE learnings SET hit_count = hit_count + 1 WHERE id = $1",
                        row["id"],
                    )
                    return int(row["id"])
        return None

    async def text_of(self, learning_id: int) -> str:
        """The learning text as it is actually stored.

        `store` deduplicates, so the id it returns may belong to a row whose
        text differs from the one just submitted. A caller that embeds the
        submitted text would stamp the surviving row with a vector describing
        content it does not hold. Reading the row back is the only way to know
        what the vector should describe.
        """
        async with self._pool.acquire() as conn:
            text = await conn.fetchval("SELECT learning FROM learnings WHERE id = $1", learning_id)
        return str(text) if text else ""

    async def set_embedding(self, learning_id: int, vector: list[float]) -> None:
        """Attach an embedding to a stored learning.

        The producer half of #188. `HybridLearningStore` kept vectors in a
        process-local `dict[int, list[float]]`, so every restart threw away
        every embedding and re-embedded on next read -- which is why the column
        is the point and not an optimisation.

        Refuses a vector the schema cannot store rather than letting PostgreSQL
        raise on the cast: the error here names the learning and both widths.
        """
        if len(vector) != EMBEDDING_DIMENSIONS:
            msg = (
                f"learning {learning_id} was given a {len(vector)}-dimension embedding, "
                f"but the column is vector({EMBEDDING_DIMENSIONS}) (ADR-082326-8194)"
            )
            raise ValueError(msg)

        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE learnings SET embedding = $1::vector WHERE id = $2",
                to_pgvector_literal(vector),
                learning_id,
            )

    async def find_similar(
        self,
        query_embedding: list[float],
        *,
        org_id: str = "",
        agent_id: str | None = None,
        user_id: str | None = None,
        team_id: str | None = None,
        max_results: int = 10,
    ) -> list[Learning]:
        """Scope-filtered, similarity-ranked learnings, in one query.

        This is the whole point of putting the vector on the row (#188). The
        scope predicate is in the `WHERE` clause, so PostgreSQL applies it
        *before* returning rows -- not afterwards in Python, which is both
        slower and a scope-leak surface, because a filter that runs after the
        fetch is one a caller can forget to run.

        Ordering is by `<=>`, pgvector's cosine distance, matching
        `memory/learnings/embeddings.py::cosine_similarity` and the
        `vector_cosine_ops` index migration 007 builds. An L2-ordered query
        against a cosine index still returns rows; it just scans instead of
        using the index, which is the kind of regression only a plan check
        catches.

        `embedding IS NOT NULL` is not an optimisation: a row with no vector has
        no distance to the query, and pgvector sorts NULLs last rather than
        excluding them, so without it an unembedded corpus returns `max_results`
        arbitrary rows that look ranked.
        """
        if len(query_embedding) != EMBEDDING_DIMENSIONS:
            msg = (
                f"query embedding is {len(query_embedding)}-dimensional, but the column "
                f"is vector({EMBEDDING_DIMENSIONS}) (ADR-082326-8194)"
            )
            raise ValueError(msg)

        params: list[Any] = [to_pgvector_literal(query_embedding), org_id]
        if team_id:
            params.append(team_id)
        if user_id:
            params.append(user_id)
        if agent_id:
            params.append(agent_id)
        query = similarity_query(
            scoped_to_team=bool(team_id),
            scoped_to_user=bool(user_id),
            scoped_to_agent=bool(agent_id),
        )
        params.append(max_results)

        # HNSW searches approximately and *then* applies the scope predicate, so
        # on a large multi-org table the candidate set can be dominated by other
        # scopes and this query returns too few rows -- or none -- while
        # matching in-scope vectors exist. A small corpus never shows it,
        # because the planner picks a sequential scan and the filter is exact.
        #
        # `iterative_scan` (pgvector 0.8+) makes the index keep fetching until
        # the filtered result set is full. `relaxed_order` rather than
        # `strict_order`: strict re-sorts every batch to guarantee global
        # distance order and costs more for a ranking that is already
        # approximate. `SET LOCAL` inside the transaction, so nothing outside it
        # inherits the setting.
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(f"SET LOCAL hnsw.iterative_scan = {_ITERATIVE_SCAN}")
            rows = await conn.fetch(query, *params)

        return [_row_to_learning(row) for row in rows]

    async def find_relevant(
        self,
        user_text: str,
        *,
        agent_id: str | None = None,
        user_id: str | None = None,
        team_id: str | None = None,
        org_id: str = "",
        max_results: int = 10,
    ) -> list[Learning]:
        """Find relevant learnings by keyword match within the requested scope.

        The org predicate is always exact, including for an empty `org_id`,
        and optional team, user and agent predicates are exact as well. All
        predicates run in PostgreSQL before keyword scoring: these results are
        interpolated into the agent's system prompt, so scope filtering is an
        authorization boundary rather than a presentation filter.
        """
        scope_sql, scope_params = learning_scope_predicate(
            org_id=org_id,
            team_id=team_id,
            user_id=user_id,
            agent_id=agent_id,
            placeholders=(f"${n}" for n in itertools.count(1)),
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT * FROM learnings WHERE status = 'active' AND {scope_sql}",
                *scope_params,
            )

        text_lower = user_text.lower()
        scored: list[tuple[float, Learning]] = []
        for row in rows:
            # `_load_keys`, not the raw column. asyncpg hands JSONB back as
            # text, so iterating it scored one *character* at a time: a
            # learning keyed ["timeout"] matched the query "cat" on the shared
            # letter `t`, and since almost every key shares a letter with
            # almost every query, nearly every learning scored above zero and
            # was injected into the agent's system prompt. The annotation said
            # list[str] and the value was a str, which is why it type-checked.
            keys = _load_keys(row["trigger_keys"])
            score: float = sum(1 for k in keys if k.lower() in text_lower)
            if score > 0:
                # Same tie-break as the in-memory twin: the epistemic bonus
                # reorders keyword ties, never overrides relevance (M4-B3).
                score += EPISTEMIC_BONUS.get(_row_to_learning(row).epistemic_type, 0.0)
                scored.append((score, _row_to_learning(row)))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [lr for _, lr in scored[:max_results]]

    async def mark_used(self, learning_ids: list[int]) -> None:
        """Increment hit_count for given IDs."""
        if not learning_ids:
            return
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE learnings SET hit_count = hit_count + 1 WHERE id = ANY($1::int[])",
                learning_ids,
            )

    async def produced_by(self, run_id: str, *, org_id: str = "") -> list[Learning]:
        """Return the learnings this Run produced, newest first.

        An empty `run_id` returns nothing rather than every row whose producer
        is NULL. "Which learnings did no execution produce" is a legitimate
        question, but it is a different one, and answering it from the same
        call means a caller with an unresolved id silently gets the wrong set.
        """
        if not run_id:
            return []
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT * FROM learnings
                   WHERE run_id = $1 AND org_id = $2
                   ORDER BY id DESC""",
                run_id,
                org_id,
            )
        return [_row_to_learning(row) for row in rows]

    async def mark_outcome(
        self, learning_ids: list[int], success: bool, *, org_id: str = ""
    ) -> None:
        """Increment success/failure counters per id, and re-measure confidence.

        The confidence expression is the SQL restatement of
        `evidence.outcome_confidence` — once an outcome exists, confidence IS
        the success ratio; a surviving NULL is a row never measured, which is
        exactly the fact promotion treats as a blocker (M4-B3).
        """
        if not learning_ids:
            return
        async with self._pool.acquire() as conn:
            # Scoped like find_relevant: only rows this caller could have been
            # served may have their counters moved. Ids are integers, so an
            # unscoped update accepted a guessed id from any scope.
            column = "success_after_use" if success else "failure_after_use"
            await conn.execute(
                f"UPDATE learnings SET {column} = {column} + 1, "  # nosec B608
                # SET expressions see the pre-update row in PostgreSQL, so the
                # ratio is written in terms of (old value + this outcome)
                # explicitly rather than assuming the increment landed first.
                "confidence = (success_after_use + $3::int)::float / "
                "(success_after_use + failure_after_use + 1) "
                "WHERE id = ANY($1::int[]) AND org_id = $2",
                learning_ids,
                org_id,
                1 if success else 0,
            )

    async def list_ineffective(self, min_uses: int) -> list[Learning]:
        """Learnings whose failures outnumber successes over enough outcomes (#121).

        The read that turns losses into retained anti-pattern knowledge.
        Read-only, and deliberately the same predicate the in-memory store
        applies -- ``total >= min_uses`` recorded outcomes and strictly more
        failures than successes -- so no caller can tell the backends apart
        by getting a different answer. Converting what this names into
        anti-patterns is the caller's decision (the read-only
        ``IneffectiveLearningSource`` contract).
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT * FROM learnings
                   WHERE success_after_use + failure_after_use >= $1
                     AND failure_after_use > success_after_use
                   ORDER BY id DESC""",
                min_uses,
            )
        return [_row_to_learning(row) for row in rows]

    async def mark_anti_pattern(
        self, learning_id: int, confidence_floor: float, *, org_id: str = ""
    ) -> bool:
        """Reclassify one row as ``anti_pattern`` at least at the floor (#121).

        The durable write half of ``list_ineffective``: the reads return
        detached copies, so a reclassification the promoter decided on a copy
        must be written back or it evaporates. Org is an exact boundary, like
        ``mark_outcome`` -- a guessed id from another scope updates nothing.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """UPDATE learnings
                   SET epistemic_type = 'anti_pattern',
                       confidence = GREATEST(confidence, $2)
                   WHERE id = $1 AND org_id = $3
                   RETURNING id""",
                learning_id,
                confidence_floor,
                org_id,
            )
            return row is not None

    async def check_auto_promotions(
        self,
        threshold: int = 5,
        org_id: str = "",
        *,
        min_confidence: float = DEFAULT_MIN_PROMOTION_CONFIDENCE,
        actor: Actor = Actor.AGENT,
    ) -> list[Learning]:
        """Promote learnings at threshold that also carry validation evidence.

        The evidence verdict is the shared `promotion_blockers`, not a second
        SQL predicate — one rule for all three backends. A learning missing
        source Run/evaluation ids or measured confidence stays `active`
        however often it is hit (M4-B3).

        A promotion is also the ADR-057 ``promote`` authority: under
        ``SYSTEM_MANAGED`` it is admin-only, so an agent-actor call is denied
        before the UPDATE runs (SPEC-062126-6a31, open question 5).
        """
        require_write_authority(self._exposure_mode, "promote", actor, subject=type(self).__name__)
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM learnings "
                "WHERE status = 'active' AND hit_count >= $1 AND org_id = $2",
                threshold,
                org_id,
            )
            candidates = [_row_to_learning(r) for r in rows]
            promoted = [
                lr for lr in candidates if not promotion_blockers(lr, min_confidence=min_confidence)
            ]
            if not promoted:
                return []
            return await self._claim_promoted(conn, promoted)

    async def promote_learning(
        self,
        learning_id: int,
        *,
        org_id: str = "",
        validated_by: str = "",
        evaluator_version: str = "",
        validated_at: datetime | None = None,
        validation_run_ids: Sequence[str] = (),
        validation_content_hash: str = "",
        authority: Actor = Actor.AGENT,
    ) -> Learning | None:
        """Flip one active learning to promoted, writing its validation provenance.

        The per-candidate promotion seam the Gauntlet path needs (M4-B2):
        `check_auto_promotions` promotes every threshold-crossing row that
        passes the shared evidence verdict, but an independent validator
        decides per candidate after running its own trials, so the store must
        be able to promote exactly one, writing the verdict's provenance: the
        exact evaluation Runs, the evaluator version, and the frozen-content
        hash. Only an `active`, in-scope row flips — an already-promoted,
        already-rejected or out-of-scope row returns None rather than being
        touched, and a rejected candidate's row (its evidence, its
        anti-learning) is never modified here. Scoped like `mark_outcome`:
        an unscoped caller must not promote another org's id.

        The ladder (ADR-103) is honoured atomically: a promoted row is written
        as a repertoire row in the same statement, and the commit instant is
        the validation instant (the Gauntlet's acceptance *is* the
        transition).

        ADR-057: this is the ``promote`` authority, like
        `check_auto_promotions` — an agent-authority call under
        ``SYSTEM_MANAGED`` is denied before the UPDATE runs.
        """
        require_write_authority(
            self._exposure_mode, "promote", authority, subject=type(self).__name__
        )
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """UPDATE learnings
                   SET status = 'promoted', stage = 'repertoire',
                       validated_by = $2,
                       validated_evaluator_version = $3, validated_at = $4,
                       validation_run_ids = $5, validation_content_hash = $6
                   WHERE id = $1 AND org_id = $7 AND status = 'active'
                   RETURNING *""",
                learning_id,
                validated_by,
                evaluator_version,
                validated_at or datetime.now(UTC),
                _dump_keys(list(validation_run_ids)),
                validation_content_hash,
                org_id,
            )
        return _row_to_learning(row) if row else None

    async def _claim_promoted(
        self,
        conn: asyncpg.pool.PoolConnectionProxy,
        promoted: list[Learning],
    ) -> list[Learning]:
        """Flip the promoted rows durably and report the ones this caller won.

        Atomic claim: flip only rows still `active` and take RETURNING as the
        truth for what this caller promoted. Two workers racing here can both
        select the same candidate before either UPDATE; an unconditional WHERE
        let both succeed, so both callers reported a fresh promotion and the
        skill mutation ran twice.
        """
        ids = [lr.id for lr in promoted if lr.id is not None]
        claimed = await conn.fetch(
            "UPDATE learnings SET status = 'promoted' "
            "WHERE id = ANY($1::int[]) AND status = 'active' RETURNING id",
            ids,
        )
        claimed_ids = {r["id"] for r in claimed}
        # The candidates were mapped before the UPDATE; the returned objects
        # must report the state the rows now hold.
        for lr in promoted:
            lr.status = "promoted"
        return [lr for lr in promoted if lr.id in claimed_ids]

    async def get_promoted(
        self,
        task_type: str | None = None,
        org_id: str = "",
        *,
        team_id: str | None = None,
        user_id: str | None = None,
        agent_id: str | None = None,
    ) -> list[Learning]:
        """Get promoted learnings within the requested scope."""
        scope_sql, scope_params = learning_scope_predicate(
            org_id=org_id,
            team_id=team_id,
            user_id=user_id,
            agent_id=agent_id,
            placeholders=(f"${n}" for n in itertools.count(1)),
        )
        query = f"SELECT * FROM learnings WHERE status = 'promoted' AND {scope_sql}"
        params: list[Any] = scope_params
        if task_type:
            query += f" AND category = ${len(params) + 1}"
            params.append(task_type)
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(query, *params)
            return [_row_to_learning(r) for r in rows]

    async def list_all(self, org_id: str = "", limit: int = 200) -> list[Learning]:
        """List all learnings (admin endpoint)."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM learnings WHERE org_id = $1 ORDER BY id DESC LIMIT $2",
                org_id,
                limit,
            )
            return [_row_to_learning(r) for r in rows]

    async def advance_stage(
        self,
        learning_id: int,
        *,
        to_stage: LearningStage,
        actor: str,
        reason: str = "",
        org_id: str = "",
        authority: Actor = Actor.AGENT,
    ) -> Learning:
        """Move a learning one rung up the ladder, durably and auditably.

        One transaction does both writes: the guarded row UPDATE (`AND
        stage = $from` makes a concurrent double-transition fail loudly
        rather than apply twice) and the append-only ledger row. A crash
        between them can produce neither a moved row without a record nor a
        record without a moved row — that is what makes the transition
        durable (ADR-103).

        ADR-057: the gate is the first statement, before the transaction —
        a denied or undeclared call opens no transaction and writes no row.
        `authority` is the ADR-057 principal (default agent), distinct from
        the ADR-103 attribution string in `actor`.
        """
        require_write_authority(
            self._exposure_mode, "write", authority, subject=type(self).__name__
        )
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT * FROM learnings WHERE id = $1 AND org_id = $2",
                learning_id,
                org_id,
            )
            if row is None:
                raise KeyError(f"no learning #{learning_id} visible in this scope")
            candidate = _row_to_learning(row)
            updated, transition = plan_advance(
                candidate, to_stage=to_stage, actor=actor, reason=reason
            )
            result = await conn.execute(
                "UPDATE learnings SET stage = $2, validated_by = $3, "
                "promoted_by = $4, status = $5 "
                "WHERE id = $1 AND stage = $6 AND org_id = $7",
                learning_id,
                updated.stage,
                updated.validated_by,
                updated.promoted_by,
                updated.status,
                candidate.stage,
                org_id,
            )
            if result == "UPDATE 0":
                # The row moved underneath us between the SELECT and the
                # UPDATE. Raise rather than half-apply: the ledger must never
                # record a transition the row does not carry.
                raise InvalidStageTransition(
                    f"learning #{learning_id} left stage {candidate.stage} "
                    "before the transition committed"
                )
            await conn.execute(
                "INSERT INTO learning_stage_transitions "
                "(learning_id, org_id, from_stage, to_stage, actor, reason) "
                "VALUES ($1, $2, $3, $4, $5, $6)",
                learning_id,
                transition.org_id,
                transition.from_stage,
                transition.to_stage,
                transition.actor,
                transition.reason,
            )
        return updated

    async def stage_history(self, learning_id: int, *, org_id: str = "") -> list[StageTransition]:
        """The durable audit trail for one learning, oldest first."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT 1 FROM learnings WHERE id = $1 AND org_id = $2",
                learning_id,
                org_id,
            )
            if row is None:
                raise KeyError(f"no learning #{learning_id} visible in this scope")
            rows = await conn.fetch(
                "SELECT learning_id, org_id, from_stage, to_stage, actor, reason "
                "FROM learning_stage_transitions WHERE learning_id = $1 ORDER BY id",
                learning_id,
            )
        return [
            StageTransition(
                learning_id=int(raw["learning_id"]),
                org_id=str(raw["org_id"] or ""),
                from_stage=LearningStage(raw["from_stage"]),
                to_stage=LearningStage(raw["to_stage"]),
                actor=str(raw["actor"] or ""),
                reason=str(raw["reason"] or ""),
            )
            for raw in rows
        ]

    # ── M4-B lifecycle (ADR-100126-8c2d, #120): the row-level pipeline rules ──
    # The rules live in `maistro.memory.learnings.lifecycle` as pure functions;
    # this twin reads the row, applies the same function the in-memory and
    # SQLite twins apply, and writes the moved fields back. Keeping the formula
    # in Python (the decision the episodic twin made for its decay) means a
    # confidence change here is by construction the same change the other
    # twins make.

    async def get(self, learning_id: int, *, org_id: str = "") -> Learning | None:
        """Point read by id, or None.

        A blank ``org_id`` means "no org filter", not "only orgless rows": a
        read by identity is not a scope query — the same rule the in-memory
        twin's `get` states. Scope-filtered reads stay with `find_relevant`.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM learnings WHERE id = $1 AND ($2 = '' OR org_id = $2)",
                learning_id,
                org_id,
            )
        return None if row is None else _row_to_learning(row)

    async def reinforce(
        self, learning_id: int, delta: float = REINFORCE_DELTA, *, org_id: str = ""
    ) -> Learning | None:
        """Reinforce one durable row: a later Run confirmed it helped (#120).

        The move is `learning_lifecycle.reinforce` — reinforcement count, a
        confidence rise clamped at 1.0, and the `last_confirmed_at` stamp that
        anchors decay, so a Run-confirmed learning stops decaying from its
        birth instant. One locked transaction per row, over a row this method
        has locked — the same shape the episodic twin's `reinforce` uses —
        so a concurrent reinforcement or an `apply_decay` sweep cannot lose
        one of the two moves. Scoped like the point read: an unknown id or an
        other-org id is a None, not a write.

        A row whose `confidence` column is NULL has never been measured, and
        it stays unmeasured: the counters and the confirmation stamp still
        move, but the confidence is left NULL — writing a value would
        fabricate a measurement the row never earned (the same refusal decay
        makes for unmeasured rows). The returned copy agrees: its confidence
        is None exactly when the row's is.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT * FROM learnings WHERE id = $1 AND ($2 = '' OR org_id = $2) FOR UPDATE",
                learning_id,
                org_id,
            )
            if row is None:
                return None
            learning = _row_to_learning(row)
            unmeasured = row.get("confidence") is None
            learning_lifecycle.reinforce(learning, delta)
            if unmeasured:
                learning.confidence = None
            await conn.execute(
                "UPDATE learnings SET reinforcement_count = $2, "
                "last_confirmed_at = $3, confidence = $4 WHERE id = $1",
                learning_id,
                learning.reinforcement_count,
                learning.last_confirmed_at,
                learning.confidence,
            )
            return learning

    async def contradict(
        self, learning_id: int, delta: float = CONTRADICT_DELTA, *, org_id: str = ""
    ) -> Learning | None:
        """Contradict one durable row: a later Run showed it wrong (#120).

        `learning_lifecycle.contradict` lowers confidence toward the
        epistemic floor — an anti-pattern never decays below
        ``ANTI_PATTERN_CONFIDENCE_FLOOR`` — and records the contradiction
        count a Gauntlet weighs against reinforcements. One locked
        transaction per row, like `reinforce`; scoped like the point read;
        unmeasured rows keep their NULL confidence for the same reason.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT * FROM learnings WHERE id = $1 AND ($2 = '' OR org_id = $2) FOR UPDATE",
                learning_id,
                org_id,
            )
            if row is None:
                return None
            learning = _row_to_learning(row)
            unmeasured = row.get("confidence") is None
            learning_lifecycle.contradict(learning, delta)
            if unmeasured:
                learning.confidence = None
            await conn.execute(
                "UPDATE learnings SET contradiction_count = $2, confidence = $3 WHERE id = $1",
                learning_id,
                learning.contradiction_count,
                learning.confidence,
            )
            return learning

    async def supersede(
        self,
        old_id: int,
        replacement: Learning,
        *,
        org_id: str = "",
        actor: Actor = Actor.AGENT,
    ) -> int:
        """Retire ``old_id`` in favour of ``replacement``, keeping both rows (#120).

        The old row is retired **before** the replacement is stored so the
        dedup probe -- which only folds into ``active`` rows -- cannot merge
        the replacement into the very row it replaces. Raises ``KeyError``
        when the old id is not in scope: a silent no-op would leave both rows
        active and the lineage unrecorded. The old row is resolved by point
        read (`get`), so a blank ``org_id`` names any org's row — the same
        rule the in-memory twin follows; callers that mean one org pass it.

        ADR-057: superseding restructures the claim set, so the caller needs
        write authority — the gate is the first statement, and a denied call
        retires nothing and stores nothing.
        """
        require_write_authority(self._exposure_mode, "write", actor, subject=type(self).__name__)
        provenance = observed_provenance(
            run_id=replacement.run_id,
            node_run_id=replacement.node_run_id,
            attempt_id=replacement.attempt_id,
        )
        async with self._pool.acquire() as conn:
            # One transaction for the whole supersession (#120): retirement,
            # replacement storage/dedup and both lineage updates commit or
            # roll back together. Retiring the old row inside the transaction
            # still precedes the dedup probe, so the probe (which folds into
            # `active` rows only) cannot merge the replacement into the very
            # row it replaces; a failure leaves the original row active.
            async with conn.transaction():
                row = await conn.fetchrow(
                    "SELECT * FROM learnings WHERE id = $1 AND ($2 = '' OR org_id = $2) FOR UPDATE",
                    old_id,
                    org_id,
                )
                if row is None:
                    raise KeyError(f"no learning #{old_id} visible in this scope")
                await conn.execute(
                    "UPDATE learnings SET status = 'superseded' WHERE id = $1",
                    old_id,
                )
                new_id = await self._dedup_or_insert(conn, replacement, provenance)
                survivor = await conn.fetchrow("SELECT * FROM learnings WHERE id = $1", new_id)
            if survivor is None:  # pragma: no cover - store() just returned this id
                raise RuntimeError(f"store returned id {new_id} that cannot be read back")
            new_learning = _row_to_learning(survivor)
            old_learning = _row_to_learning(row)
            learning_lifecycle.supersede(old_learning, new_learning)
            await conn.execute(
                "UPDATE learnings SET supersedes = $2 WHERE id = $1",
                new_id,
                old_id,
            )
            await conn.execute(
                "UPDATE learnings SET superseded_by = $2 WHERE id = $1",
                old_id,
                new_id,
            )
        return new_id

    async def apply_decay(
        self,
        *,
        now: datetime | None = None,
        half_life_days: float | None = None,
    ) -> int:
        """One sweep of time-based confidence decay over live rows (#120).

        Terminal rows (superseded/consolidated) are historical record and do
        not decay, and rows with a NULL confidence have nothing to decay —
        the same two skips the in-memory sweep makes. Returns the count of
        rows whose confidence actually moved.

        One transaction per row, over a row this sweep has locked — a sweep
        that read every row up front and wrote them all back would discard
        every reinforcement made in between, exactly the failure the
        episodic twin's sweep was shaped to avoid.
        """
        moment = now or datetime.now(UTC)
        decayed = 0
        async with self._pool.acquire() as conn:
            ids = [
                record["id"]
                for record in await conn.fetch(
                    "SELECT id FROM learnings WHERE confidence IS NOT NULL "
                    "AND status NOT IN ('superseded', 'consolidated')"
                )
            ]
            for learning_id in ids:
                async with conn.transaction():
                    row = await conn.fetchrow(
                        "SELECT * FROM learnings "
                        "WHERE id = $1 AND confidence IS NOT NULL FOR UPDATE",
                        learning_id,
                    )
                    if row is None:
                        continue
                    learning = _row_to_learning(row)
                    before = learning.confidence
                    assert before is not None  # the WHERE clause filtered NULL out
                    learning_lifecycle.decay(learning, now=moment, half_life_days=half_life_days)
                    if learning.confidence is not None and learning.confidence < before:
                        assert learning.id is not None
                        await conn.execute(
                            "UPDATE learnings SET confidence = $2 WHERE id = $1",
                            learning.id,
                            learning.confidence,
                        )
                        decayed += 1
        return decayed

    async def consolidate(
        self,
        *,
        org_id: str = "",
        tool_name: str | None = None,
        actor: Actor = Actor.AGENT,
    ) -> list[Learning]:
        """Merge near-duplicate active learnings, folding their evidence (#120).

        Admin-operation scoping, like ``list_all``: a blank ``org_id`` sweeps
        every org. Duplicates share the tool and scope axes and overlap at
        least half of their trigger keys (the same rule ``store`` dedup uses);
        the earliest row survives and absorbs the rest. Returns the survivors.

        ADR-057: consolidation retires rows, so it is a write — under
        ``SYSTEM_MANAGED`` an agent-actor call is denied before any row is
        absorbed, and an undeclared mode fails closed.
        """
        require_write_authority(self._exposure_mode, "write", actor, subject=type(self).__name__)
        clauses = ["status = 'active'"]
        params: list[Any] = []
        if org_id:
            clauses.append(f"org_id = ${len(params) + 1}")  # nosec B608
            params.append(org_id)
        if tool_name is not None:
            clauses.append(f"tool_name = ${len(params) + 1}")  # nosec B608
            params.append(tool_name)
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT * FROM learnings WHERE {' AND '.join(clauses)} ORDER BY id",  # nosec B608
                *params,
            )
            pool = [_row_to_learning(row) for row in rows]
            survivors: list[Learning] = []
            absorbed: list[Learning] = []
            merged_survivor_ids: set[int] = set()
            for lr in pool:
                anchor = next(
                    (
                        s
                        for s in survivors
                        if s.tool_name == lr.tool_name
                        and s.org_id == lr.org_id
                        and s.team_id == lr.team_id
                        and s.user_id == lr.user_id
                        and s.agent_id == lr.agent_id
                        and learning_lifecycle.trigger_key_overlap(s.trigger_keys, lr.trigger_keys)
                        >= 0.5
                    ),
                    None,
                )
                if anchor is None or anchor.id is None:
                    survivors.append(lr)
                else:
                    learning_lifecycle.absorb(anchor, lr)
                    absorbed.append(lr)
                    merged_survivor_ids.add(anchor.id)
            async with conn.transaction():
                for survivor in survivors:
                    if survivor.id not in merged_survivor_ids:
                        continue
                    assert survivor.id is not None
                    await conn.execute(
                        "UPDATE learnings SET trigger_keys = $2, hit_count = $3, "
                        "success_after_use = $4, failure_after_use = $5, "
                        "reinforcement_count = $6, contradiction_count = $7, "
                        "confidence = $8 WHERE id = $1",
                        survivor.id,
                        _dump_keys(survivor.trigger_keys),
                        survivor.hit_count,
                        survivor.success_after_use,
                        survivor.failure_after_use,
                        survivor.reinforcement_count,
                        survivor.contradiction_count,
                        survivor.confidence,
                    )
                for lr in absorbed:
                    assert lr.id is not None
                    await conn.execute(
                        "UPDATE learnings SET status = 'consolidated', "
                        "superseded_by = $2 WHERE id = $1",
                        lr.id,
                        lr.superseded_by,
                    )
        return survivors


def _dump_keys(keys: list[str]) -> str:
    """Encode `trigger_keys` for the JSONB column migration 001 declares.

    asyncpg's default JSONB codec is `str` in both directions -- it does not
    serialise Python objects. Passing a `list` raised, and reading a row back
    with `list(row["trigger_keys"])` split the raw JSON *text* into single
    characters, so a stored `["timeout", "retry"]` came back as
    `['[', '"', 't', 'i', ...]`. The write half failed loudly and the read half
    corrupted silently.

    The conversion lives here rather than in a pool-level `set_type_codec`
    because a store whose correctness depends on how someone else constructed
    the pool is the same class of hidden coupling that produced #122. This one
    is right however it is wired.
    """
    return json.dumps(list(keys))


def _load_keys(raw: object) -> list[str]:
    """Decode `trigger_keys`, tolerating a pool that *does* register a codec.

    Returns `[]` for NULL or for text that is not a JSON array of strings,
    rather than raising: a malformed row should cost that one learning, not
    every query that happens to touch it.
    """
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(k) for k in raw]
    if isinstance(raw, str | bytes | bytearray):
        try:
            decoded = json.loads(raw)
        except (ValueError, TypeError):
            return []
        if isinstance(decoded, list):
            return [str(k) for k in decoded]
    return []


def _provenance_fields(row: asyncpg.Record) -> dict[str, Any]:
    """The identity, category, and provenance columns of a learnings row."""
    return {
        "id": row["id"],
        "category": row.get("category") or "",
        "trigger_keys": _load_keys(row.get("trigger_keys")),
        "learning": row["learning"],
        "tool_name": row.get("tool_name", ""),
        # Preserve both the provenance query and team scope on reads; they are
        # part of the Learning contract, not write-only SQL columns.
        "source_query": row.get("source_query", ""),
        "agent_id": row.get("agent_id") or None,
        "user_id": row.get("user_id"),
        "org_id": row.get("org_id") or "",
        "team_id": row.get("team_id") or "",
        "scope": MemoryScope(row.get("scope") or "agent"),
        "hit_count": row.get("hit_count", 0),
        "status": row.get("status", "active"),
        "rca_category": row.get("rca_category"),
        "rca_prevention": row.get("rca_prevention", ""),
        "success_after_use": row.get("success_after_use", 0),
        "failure_after_use": row.get("failure_after_use", 0),
        # `or ""` because the columns are nullable and the dataclass fields are
        # not: a row with no producer comes back as a Learning naming none,
        # which is the same fact in the shape the caller expects (#709).
        "run_id": row.get("run_id") or "",
        "node_run_id": row.get("node_run_id") or "",
        "attempt_id": row.get("attempt_id") or "",
    }


def _confidence_field(row: asyncpg.Record) -> float:
    """Measured confidence, or the dataclass default for pre-M4-B3 rows."""
    value = row.get("confidence")
    return float(value) if value is not None else DEFAULT_LEARNING_CONFIDENCE


def _lifecycle_fields(row: asyncpg.Record) -> dict[str, Any]:
    """The ladder + lifecycle + epistemics columns (ADR-103, ADR-100126-8c2d, M4-B3).

    Defaults mirror the dataclass so a row written before the applicability
    and lifecycle migrations reads back as the local empirical learning on
    the bottom rung that it was, not as something the system never claimed.
    """
    return {
        "stage": LearningStage(row.get("stage") or "memory"),
        "epistemic_type": EpistemicType(row.get("epistemic_type") or "empirical"),
        "confidence": _confidence_field(row),
        "works_when": _load_keys(row.get("works_when")),
        "avoid_in": _load_keys(row.get("avoid_in")),
        "evidence_run_ids": _load_keys(row.get("evidence_run_ids")),
        "evaluation_ids": _load_keys(row.get("evaluation_ids")),
        "applicability": _load_applicability(row.get("applicability")),
        "reinforcement_count": row.get("reinforcement_count") or 0,
        "contradiction_count": row.get("contradiction_count") or 0,
        "created_at": row.get("created_at") or datetime.now(UTC),
        "last_confirmed_at": row.get("last_confirmed_at"),
        "validated_by": row.get("validated_by") or "",
        "validated_at": row.get("validated_at"),
        # The Gauntlet's provenance (M4-B2): blank/None/empty is the honest
        # "never validated".
        "validated_evaluator_version": row.get("validated_evaluator_version") or "",
        "validation_run_ids": _load_keys(row.get("validation_run_ids")),
        "validation_content_hash": row.get("validation_content_hash") or "",
        "promoted_by": row.get("promoted_by") or "",
        "supersedes": row.get("supersedes"),
        "superseded_by": row.get("superseded_by"),
    }


def _row_to_learning(row: asyncpg.Record) -> Learning:
    return Learning(**_provenance_fields(row), **_lifecycle_fields(row))


def _load_applicability(raw: object) -> dict[str, list[str]]:
    """Decode `applicability`, tolerating NULL or malformed text like `_load_keys`."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return {str(k): [str(v) for v in values] for k, values in raw.items()}
    if isinstance(raw, str | bytes | bytearray):
        try:
            decoded = json.loads(raw)
        except (ValueError, TypeError):
            return {}
        if isinstance(decoded, dict):
            return {str(k): [str(v) for v in values] for k, values in decoded.items()}
    return {}
