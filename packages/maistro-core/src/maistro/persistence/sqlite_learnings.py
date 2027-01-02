"""SQLite-backed learning store (homelab/single-instance deployments)."""

from __future__ import annotations

import itertools
import json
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
from maistro.observability.correlation import ExecutionProvenance, observed_provenance
from maistro.persistence.learning_contract import (
    LEARNING_GENERATED_FIELDS,
    LEARNING_PERSISTED_FIELDS,
)
from maistro.persistence.learning_scope import learning_scope_predicate
from maistro.sqlite_schema import serialized_schema_upgrade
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
    import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS learnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'general',
    trigger_keys TEXT NOT NULL DEFAULT '[]',
    learning TEXT NOT NULL DEFAULT '',
    tool_name TEXT NOT NULL DEFAULT '',
    source_query TEXT NOT NULL DEFAULT '',
    agent_id TEXT NOT NULL DEFAULT '',
    user_id TEXT,
    org_id TEXT NOT NULL DEFAULT '',
    team_id TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL DEFAULT 'agent',
    hit_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    rca_category TEXT,
    rca_prevention TEXT NOT NULL DEFAULT '',
    success_after_use INTEGER NOT NULL DEFAULT 0,
    failure_after_use INTEGER NOT NULL DEFAULT 0,
    run_id TEXT,
    node_run_id TEXT,
    attempt_id TEXT,
    epistemic_type TEXT NOT NULL DEFAULT 'empirical',
    works_when TEXT NOT NULL DEFAULT '[]',
    avoid_in TEXT NOT NULL DEFAULT '[]',
    confidence REAL,
    evidence_run_ids TEXT NOT NULL DEFAULT '[]',
    evaluation_ids TEXT NOT NULL DEFAULT '[]',
    applicability TEXT NOT NULL DEFAULT '{}',
    reinforcement_count INTEGER NOT NULL DEFAULT 0,
    contradiction_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT,
    last_confirmed_at TEXT,
    stage TEXT NOT NULL DEFAULT 'memory',
    validated_by TEXT NOT NULL DEFAULT '',
    validated_at TEXT,
    validated_evaluator_version TEXT NOT NULL DEFAULT '',
    validation_run_ids TEXT NOT NULL DEFAULT '[]',
    validation_content_hash TEXT NOT NULL DEFAULT '',
    supersedes INTEGER,
    superseded_by INTEGER,
    promoted_by TEXT NOT NULL DEFAULT ''
)
"""

#: Append-only ladder audit trail (ADR-103). One row per accepted transition;
#: nothing ever updates or deletes from it. `org_id` is copied from the row at
#: transition time so the audit read can scope exactly like every other read.
_STAGE_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS learning_stage_transitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    learning_id INTEGER NOT NULL,
    org_id TEXT NOT NULL DEFAULT '',
    from_stage TEXT NOT NULL,
    to_stage TEXT NOT NULL,
    actor TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
)
"""

#: One module-level DDL table for every column an older file may lack, in the
#: order the in-place upgrade adds them. One literal rather than several named
#: collections because the retention-reference inventory's AST scan resolves a
#: formatted `ALTER TABLE` only from a loop over a module-level dict literal
#: (`.items()` shape) — an f-string whose parts it cannot resolve statically
#: fails the suite rather than being assumed run_id-free. The commented groups
#: keep the history each collection used to carry.
_UPGRADE_COLUMNS = {
    # Legacy scope columns (pre-team/source_query files), no default: existing
    # rows have unknown scope and must not be silently fabricated.
    "source_query": "TEXT",
    "team_id": "TEXT",
    # Producer columns (#709), nullable for the same reason migration 026 makes
    # them nullable in PostgreSQL: a row written with no execution in scope
    # names none, and '' would name a Run whose id is empty.
    "run_id": "TEXT",
    "node_run_id": "TEXT",
    "attempt_id": "TEXT",
    # Applicability, confidence and epistemic columns (M4-B3 + the pipeline
    # epistemics ADR-100126-8c2d). Defaults mirror the dataclass: a pre-epistemics
    # row lands as the local empirical learning it implicitly was. `confidence`
    # alone stays nullable: an unmeasured row is stored as NULL, and the decode
    # maps a legacy NULL to the default — it must never read back as measured,
    # and promotion blocks it at the floor either way.
    "epistemic_type": "TEXT NOT NULL DEFAULT 'empirical'",
    "works_when": "TEXT NOT NULL DEFAULT '[]'",
    "avoid_in": "TEXT NOT NULL DEFAULT '[]'",
    "confidence": "REAL",
    "evidence_run_ids": "TEXT NOT NULL DEFAULT '[]'",
    "evaluation_ids": "TEXT NOT NULL DEFAULT '[]'",
    "applicability": "TEXT NOT NULL DEFAULT '{}'",
    "reinforcement_count": "INTEGER NOT NULL DEFAULT 0",
    "contradiction_count": "INTEGER NOT NULL DEFAULT 0",
    "created_at": "TEXT",
    "last_confirmed_at": "TEXT",
    # M4-B1 (ADR-103): the stage columns default to the bottom rung with blank
    # actors. Pre-ladder rows keep `memory` and never gain a fabricated
    # validation or promotion claim; the ledger starts empty and records only
    # transitions that actually happened.
    "stage": "TEXT NOT NULL DEFAULT 'memory'",
    "validated_by": "TEXT NOT NULL DEFAULT ''",
    "validated_at": "TEXT",
    # The Gauntlet's audit trail beyond the ladder's own columns (M4-B2):
    # defaults, because a pre-Gauntlet row's lack of validation is a known
    # fact, not a missing one.
    "validated_evaluator_version": "TEXT NOT NULL DEFAULT ''",
    "validation_run_ids": "TEXT NOT NULL DEFAULT '[]'",
    "validation_content_hash": "TEXT NOT NULL DEFAULT ''",
    "supersedes": "INTEGER",
    "superseded_by": "INTEGER",
    "promoted_by": "TEXT NOT NULL DEFAULT ''",
}

# Kept next to the SQL so the conformance test can detect a new Learning field
# that is not represented by both persistence twins.
_SQLITE_PERSISTED_FIELDS = LEARNING_PERSISTED_FIELDS
_SQLITE_GENERATED_FIELDS = LEARNING_GENERATED_FIELDS
_SQLITE_INSERT_FIELDS = (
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
    "validated_evaluator_version",
    "validation_run_ids",
    "validation_content_hash",
    "promoted_by",
    "supersedes",
    "superseded_by",
)


async def _add_missing_columns(
    conn: aiosqlite.Connection,
    columns: set[str],
) -> None:
    """Add every declared upgrade column an older file does not have yet.

    SQLite has no `ADD COLUMN IF NOT EXISTS`, so the `PRAGMA table_info`
    column set is passed in and only the missing columns are added. The DDL
    loop reads `_UPGRADE_COLUMNS` directly — a module-level dict literal — so
    the retention-reference inventory's AST scan can resolve the formatted
    `ALTER TABLE` statement statically.
    """
    for column, column_type in _UPGRADE_COLUMNS.items():
        if column not in columns:
            await conn.execute(f"ALTER TABLE learnings ADD COLUMN {column} {column_type}")


class SqliteLearningStore:
    """SQLite-backed learning store implementing the same protocol as PgLearningStore.

    Same ADR-057 write-authority gate as the PostgreSQL twin: no declared mode
    refuses every mutation; ``SYSTEM_MANAGED`` denies agent-actor writes and
    promotions before any SQL runs.
    """

    def __init__(
        self, conn: aiosqlite.Connection, exposure_mode: MemoryExposureMode | None = None
    ) -> None:
        self._conn = conn
        self._exposure_mode = exposure_mode

    async def ensure_schema(self) -> None:
        """Create the learnings table, and upgrade one created before its columns.

        `org_id`, `team_id` and `source_query` were in the `Learning` dataclass
        long before the SQLite twin stored all of them, so a database created by
        an earlier version needs an in-place upgrade. SQLite has no
        `ADD COLUMN IF NOT EXISTS`, so the column list is inspected first.
        The late fields are added without a default: existing rows have unknown
        scope or provenance and must not be silently fabricated.
        """
        async with serialized_schema_upgrade(self._conn):
            await self._conn.execute(_SCHEMA)
            cursor = await self._conn.execute("PRAGMA table_info(learnings)")
            columns = {row[1] for row in await cursor.fetchall()}
            if "org_id" not in columns:
                await self._conn.execute(
                    "ALTER TABLE learnings ADD COLUMN org_id TEXT NOT NULL DEFAULT ''"
                )
            await _add_missing_columns(self._conn, columns)
            await self._conn.execute(_STAGE_HISTORY_SCHEMA)
            await self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_learnings_run_id ON learnings (run_id)"
            )
            await self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_learnings_scope ON learnings (org_id, agent_id, status)"
            )
            await self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_learnings_scope_axes "
                "ON learnings (org_id, team_id, user_id, agent_id, status)"
            )

    async def store(self, learning: Learning, *, actor: Actor = Actor.AGENT) -> int:
        """Store a learning, naming the execution that produced it.

        Resolved before the dedup probe for the same reason as the PostgreSQL
        original: the deduplicating branch returns early (#709). The probe
        receives the resolved record so a learning relying on the ambient
        `bind_execution_context` still contributes its Run to the surviving
        row's evidence when it dedupes. The write-authority gate precedes
        both (ADR-057): a denial executes no SQL.
        """
        require_write_authority(self._exposure_mode, "write", actor, subject=type(self).__name__)
        provenance = observed_provenance(
            run_id=learning.run_id,
            node_run_id=learning.node_run_id,
            attempt_id=learning.attempt_id,
        )
        dedup_id = await self._bump_dedup_hit(learning, provenance)
        if dedup_id is not None:
            return dedup_id

        insert_cursor = await self._conn.execute(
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
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                       ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                learning.category,
                json.dumps(list(learning.trigger_keys)),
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
                *provenance.as_columns(),
                learning.epistemic_type,
                json.dumps(list(learning.works_when)),
                json.dumps(list(learning.avoid_in)),
                learning.confidence,
                json.dumps(list(learning.evidence_run_ids)),
                json.dumps(list(learning.evaluation_ids)),
                json.dumps(learning.applicability),
                learning.reinforcement_count,
                learning.contradiction_count,
                _utc_text(learning.created_at),
                _utc_text(learning.last_confirmed_at)
                if learning.last_confirmed_at is not None
                else None,
                learning.stage,
                learning.validated_by,
                _utc_text(learning.validated_at) if learning.validated_at is not None else None,
                learning.validated_evaluator_version,
                json.dumps(list(learning.validation_run_ids)),
                learning.validation_content_hash,
                learning.promoted_by,
                learning.supersedes,
                learning.superseded_by,
            ),
        )
        await self._conn.commit()
        return insert_cursor.lastrowid or 0

    async def _bump_dedup_hit(
        self,
        learning: Learning,
        provenance: ExecutionProvenance,
    ) -> int | None:
        """Return the id of the same-scope active row this learning dedupes into.

        The probe half of `store`: tool name, org, team, user, agent and
        `active` status must all match. The probe is scoped like the
        PostgreSQL twin's — without `org_id` here, storing a learning for org A
        could match org B's row, bump B's hit_count and return B's id to A — a
        cross-scope write and an id leak, not merely a missed insert. A match
        has its `hit_count` bumped here, where the row is in hand, so `store`
        stays a straight probe-then-insert.
        """
        cursor = await self._conn.execute(
            "SELECT id, trigger_keys, works_when, avoid_in, confidence, "
            "evidence_run_ids, evaluation_ids FROM learnings "
            "WHERE tool_name = ? AND org_id = ? AND team_id IS ? "
            "AND user_id IS ? AND agent_id IS ? AND status = 'active'",
            (
                learning.tool_name,
                learning.org_id or "",
                learning.team_id or "",
                learning.user_id,
                learning.agent_id or "",
            ),
        )
        existing = await cursor.fetchall()
        new_keys = set(learning.trigger_keys)
        for row in existing:
            existing_keys = set(json.loads(row[1]))
            if new_keys and existing_keys:
                overlap = len(new_keys & existing_keys) / len(new_keys)
                if overlap >= 0.5:
                    # Dedup consolidates: what the row says may be replaced by
                    # the reworded claim, but what it rests on unions (M4-B3).
                    # The merge runs on a throwaway Learning built from the row
                    # so `evidence.merge_applicability` stays the one rule, then
                    # only the merged columns are written back.
                    prior = Learning(
                        works_when=json.loads(row[2]),
                        avoid_in=json.loads(row[3]),
                        confidence=row[4],
                        evidence_run_ids=json.loads(row[5]),
                        evaluation_ids=json.loads(row[6]),
                    )
                    # The merge folds `incoming.run_id` into the evidence
                    # list, so it must see the ids `store` resolved, not the
                    # blank fields of a learning that leaned on the ambient
                    # context — otherwise a deduplicated write silently drops
                    # the very execution the consolidation should retain.
                    incoming = replace(
                        learning,
                        run_id=provenance.run_id,
                        node_run_id=provenance.node_run_id,
                        attempt_id=provenance.attempt_id,
                    )
                    merge_applicability(prior, incoming)
                    await self._conn.execute(
                        "UPDATE learnings SET works_when = ?, avoid_in = ?, confidence = ?, "
                        "evidence_run_ids = ?, evaluation_ids = ? WHERE id = ?",
                        (
                            json.dumps(prior.works_when),
                            json.dumps(prior.avoid_in),
                            prior.confidence,
                            json.dumps(prior.evidence_run_ids),
                            json.dumps(prior.evaluation_ids),
                            row[0],
                        ),
                    )
                    await self._conn.execute(
                        "UPDATE learnings SET hit_count = hit_count + 1 WHERE id = ?",
                        (row[0],),
                    )
                    await self._conn.commit()
                    return int(row[0])
        return None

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

        The org predicate is always exact, including for an empty `org_id`, so
        an unscoped caller cannot read another org's instruction. Optional
        team, user and agent predicates are also exact and are applied in SQL
        before keyword scoring. This matters because a learning is an
        instruction interpolated into the agent's *system* prompt, not a datum.

        The predicate is shared with `InMemoryLearningStore`; keeping one
        visibility rule prevents the backends from drifting again.
        """
        scope_sql, scope_params = learning_scope_predicate(
            org_id=org_id,
            team_id=team_id,
            user_id=user_id,
            agent_id=agent_id,
            placeholders=itertools.repeat("?"),
        )
        query = f"SELECT * FROM learnings WHERE status = 'active' AND {scope_sql}"
        cursor = await self._conn.execute(query, scope_params)
        columns = [d[0] for d in cursor.description]
        rows = await cursor.fetchall()

        text_lower = user_text.lower()
        scored: list[tuple[float, Learning]] = []
        for raw in rows:
            row = dict(zip(columns, raw, strict=True))
            keys: list[str] = json.loads(row["trigger_keys"])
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
        placeholders = ",".join("?" for _ in learning_ids)
        await self._conn.execute(
            f"UPDATE learnings SET hit_count = hit_count + 1 WHERE id IN ({placeholders})",  # nosec B608
            learning_ids,
        )
        await self._conn.commit()

    async def produced_by(self, run_id: str, *, org_id: str = "") -> list[Learning]:
        """Return the learnings this Run produced, newest first.

        Same rule as the PostgreSQL original, including that a blank `run_id`
        returns nothing rather than every unattributed row (#709).
        """
        if not run_id:
            return []
        cursor = await self._conn.execute(
            "SELECT * FROM learnings WHERE run_id = ? AND org_id = ? ORDER BY id DESC",
            (run_id, org_id),
        )
        # `cursor.description`, not a row factory: `aiosqlite` is a
        # `TYPE_CHECKING`-only import here, and setting `row_factory` on the
        # shared connection would change what every other method on it returns.
        names = [column[0] for column in cursor.description]
        rows = await cursor.fetchall()
        return [_row_to_learning(dict(zip(names, row, strict=True))) for row in rows]

    async def mark_outcome(
        self, learning_ids: list[int], success: bool, *, org_id: str = ""
    ) -> None:
        """Increment success/failure counters per id, and re-measure confidence.

        The confidence expression is the SQL restatement of
        `evidence.outcome_confidence`: once an outcome exists, confidence IS
        the success ratio. A NULL that survives here is a row that has never
        been measured — exactly the fact promotion treats as a blocker (M4-B3).
        """
        if not learning_ids:
            return
        placeholders = ",".join("?" for _ in learning_ids)
        column = "success_after_use" if success else "failure_after_use"
        # Scoped like find_relevant: a caller may only move counters on rows it
        # could have been served. Unscoped, an id from another org would be
        # accepted and written, so a guessed id was a cross-scope write.
        await self._conn.execute(
            f"UPDATE learnings SET {column} = {column} + 1, "  # nosec B608
            # SET expressions see the pre-update row in both SQLite and
            # PostgreSQL, so the ratio is written in terms of (old value +
            # this outcome) explicitly rather than assuming the increment
            # landed first.
            "confidence = (success_after_use + CAST(? AS REAL)) / "
            "(success_after_use + failure_after_use + 1) "
            f"WHERE id IN ({placeholders}) AND org_id = ?",  # nosec B608
            [1 if success else 0, *learning_ids, org_id],
        )
        await self._conn.commit()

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
        cursor = await self._conn.execute(
            """SELECT * FROM learnings
               WHERE success_after_use + failure_after_use >= ?
                 AND failure_after_use > success_after_use
               ORDER BY id DESC""",
            (min_uses,),
        )
        columns = [d[0] for d in cursor.description]
        rows = await cursor.fetchall()
        return [_row_to_learning(dict(zip(columns, row, strict=True))) for row in rows]

    async def mark_anti_pattern(
        self, learning_id: int, confidence_floor: float, *, org_id: str = ""
    ) -> bool:
        """Reclassify one row as ``anti_pattern`` at least at the floor (#121).

        The durable write half of ``list_ineffective``: the reads return
        detached copies, so a reclassification the promoter decided on a copy
        must be written back or it evaporates. Org is an exact boundary, like
        ``mark_outcome`` -- a guessed id from another scope updates nothing.
        """
        cursor = await self._conn.execute(
            """UPDATE learnings
               SET epistemic_type = 'anti_pattern',
                   confidence = MAX(confidence, ?)
               WHERE id = ? AND org_id = ?""",
            (confidence_floor, learning_id, org_id),
        )
        await self._conn.commit()
        return cursor.rowcount > 0

    async def check_auto_promotions(
        self,
        threshold: int = 5,
        org_id: str = "",
        *,
        min_confidence: float = DEFAULT_MIN_PROMOTION_CONFIDENCE,
        actor: Actor = Actor.AGENT,
    ) -> list[Learning]:
        """Promote learnings at threshold that also carry validation evidence.

        Candidates are filtered through the shared `promotion_blockers` verdict
        rather than a second SQL predicate: the rule lives in one place, and a
        learning missing evidence stays `active` however often it is hit
        (M4-B3).

        The ADR-057 ``promote`` authority: agent-actor promotions are denied
        under ``SYSTEM_MANAGED`` before the UPDATE runs.
        """
        require_write_authority(self._exposure_mode, "promote", actor, subject=type(self).__name__)
        cursor = await self._conn.execute(
            "SELECT * FROM learnings WHERE status = 'active' AND hit_count >= ? AND org_id = ?",
            (threshold, org_id),
        )
        columns = [d[0] for d in cursor.description]
        rows = await cursor.fetchall()
        candidates = [_row_to_learning(dict(zip(columns, r, strict=True))) for r in rows]
        promoted_rows = [
            lr for lr in candidates if not promotion_blockers(lr, min_confidence=min_confidence)
        ]
        if not promoted_rows:
            return []
        ids = [lr.id for lr in promoted_rows if lr.id is not None]
        placeholders = ",".join("?" for _ in ids)
        await self._conn.execute(
            f"UPDATE learnings SET status = 'promoted' WHERE id IN ({placeholders})",  # nosec B608
            ids,
        )
        await self._conn.commit()
        # The candidates were mapped before the UPDATE; the returned objects
        # must report the state the rows now hold.
        for lr in promoted_rows:
            lr.status = "promoted"
        return promoted_rows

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

        The per-candidate promotion seam the Gauntlet path needs (M4-B2): the
        store must be able to promote exactly one learning with the verdict's
        provenance — the exact evaluation Runs, the evaluator version, the
        frozen-content hash — because an independent validator decides per
        candidate. Only an `active`, in-scope row flips; anything else
        returns None untouched, and a rejected candidate's row (its evidence,
        its anti-learning) is never modified here.

        The ladder (ADR-103) is honoured atomically: a promoted row is written
        as a repertoire row in the same statement, and the commit instant is
        the validation instant (the Gauntlet's acceptance *is* the
        transition).

        ADR-057: the ``promote`` authority — an agent-authority call under
        ``SYSTEM_MANAGED`` is denied before the UPDATE runs.
        """
        require_write_authority(
            self._exposure_mode, "promote", authority, subject=type(self).__name__
        )
        cursor = await self._conn.execute(
            """UPDATE learnings
               SET status = 'promoted', stage = 'repertoire',
                   validated_by = ?,
                   validated_evaluator_version = ?, validated_at = ?,
                   validation_run_ids = ?, validation_content_hash = ?
               WHERE id = ? AND org_id = ? AND status = 'active'""",
            (
                validated_by,
                evaluator_version,
                _utc_text(validated_at or datetime.now(UTC)),
                json.dumps(list(validation_run_ids)),
                validation_content_hash,
                learning_id,
                org_id,
            ),
        )
        if cursor.rowcount != 1:
            await self._conn.commit()
            return None
        await self._conn.commit()
        select_cursor = await self._conn.execute(
            "SELECT * FROM learnings WHERE id = ?",
            (learning_id,),
        )
        columns = [d[0] for d in select_cursor.description]
        row = await select_cursor.fetchone()
        if row is None:
            return None
        return _row_to_learning(dict(zip(columns, row, strict=True)))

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
            placeholders=itertools.repeat("?"),
        )
        query = f"SELECT * FROM learnings WHERE status = 'promoted' AND {scope_sql}"
        params: list[Any] = scope_params
        if task_type:
            query += " AND category = ?"
            params.append(task_type)
        cursor = await self._conn.execute(query, params)
        columns = [d[0] for d in cursor.description]
        rows = await cursor.fetchall()
        return [_row_to_learning(dict(zip(columns, r, strict=True))) for r in rows]

    async def list_all(self, org_id: str = "", limit: int = 200) -> list[Learning]:
        """List all learnings (admin endpoint)."""
        cursor = await self._conn.execute(
            "SELECT * FROM learnings WHERE org_id = ? ORDER BY id DESC LIMIT ?",
            (org_id, limit),
        )
        columns = [d[0] for d in cursor.description]
        rows = await cursor.fetchall()
        return [_row_to_learning(dict(zip(columns, r, strict=True))) for r in rows]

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

        The guarded UPDATE (`AND stage = <expected from>`) makes a concurrent
        double-transition fail loudly instead of applying twice, and the
        ledger row is written in the same transaction as the row update, so a
        crash between them can produce neither a moved row without a record
        nor a record without a moved row. Both writes commit together or not
        at all — that is what makes the transition *durable* (ADR-103).

        ADR-057: the gate is the first statement — a denied or undeclared
        call touches neither the row nor the ledger. `authority` is the
        ADR-057 principal (default agent), distinct from the ADR-103
        attribution string in `actor`.
        """
        require_write_authority(
            self._exposure_mode, "write", authority, subject=type(self).__name__
        )
        row = await self._scoped_row(learning_id, org_id=org_id)
        current = LearningStage(row.get("stage") or "memory")
        candidate = _row_to_learning(row)
        updated, transition = plan_advance(candidate, to_stage=to_stage, actor=actor, reason=reason)
        cursor = await self._conn.execute(
            "UPDATE learnings SET stage = ?, validated_by = ?, promoted_by = ?, "
            "status = ? WHERE id = ? AND stage = ? AND org_id = ?",
            (
                updated.stage,
                updated.validated_by,
                updated.promoted_by,
                updated.status,
                learning_id,
                current,
                row.get("org_id") or "",
            ),
        )
        if cursor.rowcount == 0:
            # The row moved underneath us between the read and the guarded
            # UPDATE — a concurrent transition won this rung first. Raise
            # rather than half-apply: the ledger INSERT below never runs, so
            # the audit trail never records a transition the row does not
            # carry (ADR-103 rule 3; same contract as PgLearningStore's
            # `UPDATE 0`). The failed UPDATE matched no rows, so no rollback
            # is needed — the shared connection's in-flight writer is untouched.
            raise InvalidStageTransition(
                f"learning #{learning_id} left stage {candidate.stage} "
                "before the transition committed"
            )
        await self._conn.execute(
            "INSERT INTO learning_stage_transitions "
            "(learning_id, org_id, from_stage, to_stage, actor, reason) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                learning_id,
                transition.org_id,
                transition.from_stage,
                transition.to_stage,
                transition.actor,
                transition.reason,
            ),
        )
        await self._conn.commit()
        return updated

    async def stage_history(self, learning_id: int, *, org_id: str = "") -> list[StageTransition]:
        """The durable audit trail for one learning, oldest first."""
        await self._scoped_row(learning_id, org_id=org_id)
        cursor = await self._conn.execute(
            "SELECT learning_id, org_id, from_stage, to_stage, actor, reason "
            "FROM learning_stage_transitions WHERE learning_id = ? ORDER BY id",
            (learning_id,),
        )
        return [
            StageTransition(
                learning_id=int(raw[0]),
                org_id=str(raw[1] or ""),
                from_stage=LearningStage(raw[2]),
                to_stage=LearningStage(raw[3]),
                actor=str(raw[4] or ""),
                reason=str(raw[5] or ""),
            )
            for raw in await cursor.fetchall()
        ]

    # ── M4-B lifecycle (ADR-100126-8c2d, #120): the row-level pipeline rules ──
    # The rules live in `maistro.memory.learnings.lifecycle` as pure functions;
    # this twin reads the row, applies the same function the in-memory store
    # applies, and writes the moved fields back. Keeping the formula in Python
    # (the decision the episodic twin made for its decay) means a confidence
    # change here is by construction the same change the in-memory store makes.

    async def get(self, learning_id: int, *, org_id: str = "") -> Learning | None:
        """Point read by id, or None.

        A blank ``org_id`` means "no org filter", not "only orgless rows": a
        read by identity is not a scope query — the same rule the in-memory
        twin's `get` states. Scope-filtered reads stay with `find_relevant`.
        """
        if org_id:
            cursor = await self._conn.execute(
                "SELECT * FROM learnings WHERE id = ? AND org_id = ?",
                (learning_id, org_id),
            )
        else:
            cursor = await self._conn.execute(
                "SELECT * FROM learnings WHERE id = ?",
                (learning_id,),
            )
        row = await cursor.fetchone()
        if row is None:
            return None
        columns = [d[0] for d in cursor.description]
        return _row_to_learning(dict(zip(columns, row, strict=True)))

    async def reinforce(
        self, learning_id: int, delta: float = REINFORCE_DELTA, *, org_id: str = ""
    ) -> Learning | None:
        """Reinforce one durable row: a later Run confirmed it helped (#120).

        The move is `learning_lifecycle.reinforce` — reinforcement count, a
        confidence rise clamped at 1.0, and the `last_confirmed_at` stamp that
        anchors decay, so a Run-confirmed learning stops decaying from its
        birth instant. Scoped like the point read: an unknown id or an
        other-org id is a None, not a write.

        A row whose `confidence` column is NULL has never been measured, and
        it stays unmeasured: the counters and the confirmation stamp still
        move, but the confidence is left NULL — writing a value would
        fabricate a measurement the row never earned (the same refusal decay
        makes for unmeasured rows). The returned copy agrees: its confidence
        is None exactly when the row's is.
        """
        cursor = await self._conn.execute(
            "SELECT * FROM learnings WHERE id = ? AND (? = '' OR org_id = ?)",
            (learning_id, org_id, org_id),
        )
        raw = await cursor.fetchone()
        if raw is None:
            return None
        columns = [d[0] for d in cursor.description]
        row = dict(zip(columns, raw, strict=True))
        learning = _row_to_learning(row)
        unmeasured = row.get("confidence") is None
        learning_lifecycle.reinforce(learning, delta)
        if unmeasured:
            learning.confidence = None
        await self._conn.execute(
            "UPDATE learnings SET reinforcement_count = ?, last_confirmed_at = ?, "
            "confidence = ? WHERE id = ? AND org_id = ?",
            (
                learning.reinforcement_count,
                _utc_text(learning.last_confirmed_at)
                if learning.last_confirmed_at is not None
                else None,
                learning.confidence,
                learning_id,
                learning.org_id or "",
            ),
        )
        await self._conn.commit()
        return learning

    async def contradict(
        self, learning_id: int, delta: float = CONTRADICT_DELTA, *, org_id: str = ""
    ) -> Learning | None:
        """Contradict one durable row: a later Run showed it wrong (#120).

        `learning_lifecycle.contradict` lowers confidence toward the
        epistemic floor — an anti-pattern never decays below
        ``ANTI_PATTERN_CONFIDENCE_FLOOR`` — and records the contradiction
        count a Gauntlet weighs against reinforcements. Scoped like the
        point read; unmeasured rows keep their NULL confidence for the same
        reason `reinforce` gives.
        """
        cursor = await self._conn.execute(
            "SELECT * FROM learnings WHERE id = ? AND (? = '' OR org_id = ?)",
            (learning_id, org_id, org_id),
        )
        raw = await cursor.fetchone()
        if raw is None:
            return None
        columns = [d[0] for d in cursor.description]
        row = dict(zip(columns, raw, strict=True))
        learning = _row_to_learning(row)
        unmeasured = row.get("confidence") is None
        learning_lifecycle.contradict(learning, delta)
        if unmeasured:
            learning.confidence = None
        await self._conn.execute(
            "UPDATE learnings SET contradiction_count = ?, "
            "confidence = ? WHERE id = ? AND org_id = ?",
            (
                learning.contradiction_count,
                learning.confidence,
                learning_id,
                learning.org_id or "",
            ),
        )
        await self._conn.commit()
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
        old_row = await self._conn.execute(
            "SELECT * FROM learnings WHERE id = ? AND (? = '' OR org_id = ?)",
            (old_id, org_id, org_id),
        )
        raw = await old_row.fetchone()
        if raw is None:
            raise KeyError(f"no learning #{old_id} visible in this scope")
        columns = [d[0] for d in old_row.description]
        old = _row_to_learning(dict(zip(columns, raw, strict=True)))
        await self._conn.execute(
            "UPDATE learnings SET status = 'superseded' WHERE id = ?",
            (old_id,),
        )
        new_id = await self.store(replacement, actor=actor)
        survivor = await self.get(new_id)
        if survivor is None:  # pragma: no cover - store() just returned this id
            raise RuntimeError(f"store returned id {new_id} that cannot be read back")
        learning_lifecycle.supersede(old, survivor)
        await self._conn.execute(
            "UPDATE learnings SET supersedes = ? WHERE id = ?",
            (old_id, new_id),
        )
        await self._conn.execute(
            "UPDATE learnings SET superseded_by = ? WHERE id = ?",
            (new_id, old_id),
        )
        await self._conn.commit()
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
        """
        moment = now or datetime.now(UTC)
        cursor = await self._conn.execute(
            "SELECT * FROM learnings WHERE confidence IS NOT NULL "
            "AND status NOT IN ('superseded', 'consolidated')"
        )
        columns = [d[0] for d in cursor.description]
        rows = await cursor.fetchall()
        decayed = 0
        for raw in rows:
            learning = _row_to_learning(dict(zip(columns, raw, strict=True)))
            before = learning.confidence
            assert before is not None  # the WHERE clause filtered NULL out
            learning_lifecycle.decay(learning, now=moment, half_life_days=half_life_days)
            if learning.confidence is not None and learning.confidence < before:
                assert learning.id is not None
                await self._conn.execute(
                    "UPDATE learnings SET confidence = ? WHERE id = ?",
                    (learning.confidence, learning.id),
                )
                decayed += 1
        await self._conn.commit()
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
            clauses.append("org_id = ?")
            params.append(org_id)
        if tool_name is not None:
            clauses.append("tool_name = ?")
            params.append(tool_name)
        cursor = await self._conn.execute(
            f"SELECT * FROM learnings WHERE {' AND '.join(clauses)} ORDER BY id",  # nosec B608
            params,
        )
        columns = [d[0] for d in cursor.description]
        pool = [
            _row_to_learning(dict(zip(columns, r, strict=True))) for r in await cursor.fetchall()
        ]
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
        for survivor in survivors:
            if survivor.id not in merged_survivor_ids:
                continue
            assert survivor.id is not None
            await self._conn.execute(
                "UPDATE learnings SET trigger_keys = ?, hit_count = ?, "
                "success_after_use = ?, failure_after_use = ?, "
                "reinforcement_count = ?, contradiction_count = ?, confidence = ? "
                "WHERE id = ?",
                (
                    json.dumps(survivor.trigger_keys),
                    survivor.hit_count,
                    survivor.success_after_use,
                    survivor.failure_after_use,
                    survivor.reinforcement_count,
                    survivor.contradiction_count,
                    survivor.confidence,
                    survivor.id,
                ),
            )
        for lr in absorbed:
            assert lr.id is not None
            await self._conn.execute(
                "UPDATE learnings SET status = 'consolidated', superseded_by = ? WHERE id = ?",
                (lr.superseded_by, lr.id),
            )
        await self._conn.commit()
        return survivors

    async def _scoped_row(self, learning_id: int, *, org_id: str) -> dict[str, Any]:
        """The one learning row this id names, visible to this org scope.

        Same write-visibility rule as `mark_outcome`: a caller may only move
        state on rows it could have been served. An unknown id and an
        other-org id raise identically, so a guessed id leaks nothing.
        """
        cursor = await self._conn.execute(
            "SELECT * FROM learnings WHERE id = ? AND org_id = ?",
            (learning_id, org_id),
        )
        row = await cursor.fetchone()
        if row is None:
            raise KeyError(f"no learning #{learning_id} visible in this scope")
        columns = [d[0] for d in cursor.description]
        return dict(zip(columns, row, strict=True))


def _text(row: dict[str, Any], name: str) -> str:
    """Read a nullable text column as the empty string the dataclass expects.

    A nullable column and a non-optional field: a row with no producer reads
    back as a `Learning` naming none, which is the same fact in the shape the
    caller expects (#709).
    """
    return str(row.get(name) or "")


def _json_list(row: dict[str, Any], name: str) -> list[str]:
    """Read a JSON-array text column, tolerating legacy NULLs and junk."""
    raw = row.get(name)
    if not raw:
        return []
    try:
        decoded = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if isinstance(decoded, list):
        return [str(item) for item in decoded]
    return []


def _provenance_fields(row: dict[str, Any]) -> dict[str, Any]:
    """The identity, category, and provenance columns of a learnings row."""
    return {
        "id": row["id"],
        "category": row.get("category") or "",
        "trigger_keys": json.loads(row.get("trigger_keys") or "[]"),
        "learning": row["learning"],
        "tool_name": row.get("tool_name") or "",
        "source_query": _text(row, "source_query"),
        "agent_id": row.get("agent_id") or None,
        "user_id": row.get("user_id"),
        "org_id": row.get("org_id") or "",
        "team_id": _text(row, "team_id"),
        "scope": MemoryScope(row.get("scope") or "agent"),
        "hit_count": row.get("hit_count", 0),
        "status": row.get("status") or "active",
        "rca_category": row.get("rca_category"),
        "rca_prevention": row.get("rca_prevention") or "",
        "run_id": _text(row, "run_id"),
        "node_run_id": _text(row, "node_run_id"),
        "attempt_id": _text(row, "attempt_id"),
        "success_after_use": row.get("success_after_use", 0),
        "failure_after_use": row.get("failure_after_use", 0),
    }


def _lifecycle_fields(row: dict[str, Any]) -> dict[str, Any]:
    """The ladder + lifecycle + epistemics columns (ADR-103, ADR-100126-8c2d, M4-B3).

    Defaults mirror the dataclass so a pre-M4B row reads back as the local
    empirical learning on the bottom rung that it was, not as something the
    system never claimed. Applicability and provenance (M4-B3) decode with the
    same tolerance as every other column: consolidation and rewording must
    never lose the evidence a claim rests on because one column held junk.
    """
    return {
        "stage": LearningStage(row.get("stage") or "memory"),
        "epistemic_type": EpistemicType(row.get("epistemic_type") or "empirical"),
        "confidence": (
            float(row["confidence"])
            if row.get("confidence") is not None
            else DEFAULT_LEARNING_CONFIDENCE
        ),
        "works_when": _json_list(row, "works_when"),
        "avoid_in": _json_list(row, "avoid_in"),
        "evidence_run_ids": _json_list(row, "evidence_run_ids"),
        "evaluation_ids": _json_list(row, "evaluation_ids"),
        "applicability": _load_applicability(row.get("applicability")),
        "reinforcement_count": row.get("reinforcement_count") or 0,
        "contradiction_count": row.get("contradiction_count") or 0,
        "created_at": _load_moment(row.get("created_at")) or datetime.now(UTC),
        "last_confirmed_at": _load_moment(row.get("last_confirmed_at")),
        "validated_by": _text(row, "validated_by"),
        "validated_at": _load_moment(row.get("validated_at")),
        # The Gauntlet's provenance (M4-B2): blank/None/empty is the honest
        # "never validated".
        "validated_evaluator_version": _text(row, "validated_evaluator_version"),
        "validation_run_ids": _json_list(row, "validation_run_ids"),
        "validation_content_hash": _text(row, "validation_content_hash"),
        "promoted_by": _text(row, "promoted_by"),
        "supersedes": row.get("supersedes"),
        "superseded_by": row.get("superseded_by"),
    }


def _row_to_learning(row: dict[str, Any]) -> Learning:
    return Learning(**_provenance_fields(row), **_lifecycle_fields(row))


def _utc_text(moment: datetime) -> str:
    """An instant as text that sorts in instant order (see sqlite_outcomes)."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC).isoformat()
    return moment.astimezone(UTC).isoformat()


def _load_moment(raw: object) -> datetime | None:
    """Decode an instant column; NULL or unparseable text names no instant."""
    if not raw or not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _load_applicability(raw: object) -> dict[str, list[str]]:
    """Decode `applicability`, tolerating NULL or malformed text like `trigger_keys`."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return {str(k): [str(v) for v in values] for k, values in raw.items()}
    if isinstance(raw, str):
        try:
            decoded = json.loads(raw)
        except ValueError:
            return {}
        if isinstance(decoded, dict):
            return {str(k): [str(v) for v in values] for k, values in decoded.items()}
    return {}
