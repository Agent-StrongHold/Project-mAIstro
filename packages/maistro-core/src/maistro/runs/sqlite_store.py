"""SQLite persistence for the canonical Run -> NodeRun -> Attempt spine."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from maistro.graph.definitions import Graph
from maistro.observability.metrics import (
    OldestUnit,
    publish_retention_table_health,
    retention_health_probe_due,
    sqlite_table_sample,
)
from maistro.projects.scope_store import ProjectScopeStore
from maistro.runs.access import RunAuthorization, admission_identity_fields
from maistro.runs.admission_membership import admission_principal_id, require_insert_membership
from maistro.runs.concurrency import (
    ACTIVE_ROOT_STATUS_VALUES,
    RunConcurrencyLimits,
)
from maistro.runs.evidence_json import json_of, model_of_json
from maistro.runs.lifecycle import (
    InvalidLifecycleTransition,
    check_completion_is_earned,
    compensate_unlaunched_attempt,
    lease_is_expired,
    reclaim_attempt,
    recover_orphaned_attempt,
    refuse_completion_under_terminal_run,
    refuse_lease_renewal_under_cancelled_run,
    renew_attempt_lease,
    renewed_lease,
    settle_open_node_run,
    transition_attempt,
    transition_node_run,
    transition_run,
)
from maistro.runs.model import (
    TERMINAL_RUN_STATUSES,
    AcceptedNodeOutcome,
    Attempt,
    AttemptStatus,
    CancellationCause,
    ExecutionLease,
    GraphSnapshot,
    NodeRun,
    Run,
    RunEvalScore,
    RunStatus,
)
from maistro.runs.recovered_disposition import (
    materialize_recovered_disposition_plan,
    plan_recovered_attempt_disposition,
)
from maistro.runs.retention_scope import (
    RetentionScope,
    WorkspaceRetentionScope,
)
from maistro.runs.sources import SCHEDULED_FOR_KEY, TASK_QUEUE_SOURCE, occurrence_key
from maistro.runs.store import (
    DEFAULT_PURGE_BATCH,
    DEFAULT_RECLAIM_BATCH,
    ActiveAttemptExists,
    AttemptNotFound,
    DuplicateOccurrence,
    NodeRunNotFound,
    PurgeOutcome,
    RunEffectClaim,
    RunIntegrityError,
    RunNotFound,
    StaleExecutionFence,
    admit_in_state,
    is_purgeable,
    matches_chat_admission_snapshot,
    outcome_embeds_attempt,
    repaired_accepted_outcome,
    require_repairable_attempt,
    validate_accepted_outcome_against_attempt,
    validate_child_scope,
    validate_effect_claim_parent,
    validate_eval_score_spine,
)
from maistro.runs.store_boundary import RunStoreBoundary, require_admitted_actor
from maistro.sqlite_schema import (
    connection_transaction_lock,
    execute_schema_script,
    serialized_schema_upgrade,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    import aiosqlite

    from maistro.workspaces.store import WorkspaceStore

_TERMINAL_STATUS_VALUES = sorted(status.value for status in TERMINAL_RUN_STATUSES)


def _placeholders(count: int) -> str:
    """`count` SQL parameter marks, comma-separated.

    The one thing this repo interpolates into SQL, and the reason bandit's B608
    findings on the statements below are marked rather than fixed: the returned
    text is `?,?,?`, derived from a length and never from a value. Every datum
    still travels in the parameter tuple, so there is no vector to close — the
    alternative bandit would prefer (a fixed number of marks) cannot express
    `IN` over a variable-length list at all.

    `sqlite_learnings.py` marks the identical pattern the same way.
    """
    return ",".join("?" * count)


#: Held as templates rather than built inline so the interpolation sits on one
#: line that can carry its `# nosec`, and so the SQL itself is readable next to
#: the schema above rather than buried in a call. The Workspace predicate is
#: two whole statements rather than a spliced fragment (#1175): which scope a
#: sweep may see is the load-bearing difference between them, and a reader
#: should see two queries, not one query with a maybe-clause.
_PURGE_CANDIDATES_WORKSPACE_SQL = """SELECT run_id, payload FROM canonical_runs r
    WHERE r.status IN ({statuses})
      AND json_extract(r.payload, '$.retention_expires_at') IS NOT NULL
      AND r.workspace_id = ?
      AND NOT EXISTS (
          SELECT 1 FROM canonical_runs c WHERE c.parent_run_id = r.run_id
      )
      AND NOT EXISTS (
          SELECT 1 FROM canonical_node_runs n
          JOIN canonical_runs c2 ON c2.parent_node_run_id = n.node_run_id
          WHERE n.run_id = r.run_id
      )
    ORDER BY json_extract(r.payload, '$.retention_expires_at')
    LIMIT ?"""

#: Opened by `create_run` before a root Run's insert, so an active-ceiling
#: refusal undoes that row alone (#1182).
_ROOT_ADMISSION_SAVEPOINT = "canonical_root_run_admission"


_PURGE_CANDIDATES_GLOBAL_SQL = """SELECT run_id, payload FROM canonical_runs r
    WHERE r.status IN ({statuses})
      AND json_extract(r.payload, '$.retention_expires_at') IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM canonical_runs c WHERE c.parent_run_id = r.run_id
      )
      AND NOT EXISTS (
          SELECT 1 FROM canonical_node_runs n
          JOIN canonical_runs c2 ON c2.parent_node_run_id = n.node_run_id
          WHERE n.run_id = r.run_id
      )
    ORDER BY json_extract(r.payload, '$.retention_expires_at')
    LIMIT ?"""

#: Dependent tables a purge must account for, beyond the spine (#1175).
#:
#: Split by disposition, not by accident:
#:
#: - *_PURGE_TABLES hold a Run's owned resumable state — the Graph
#:   continuation (migration 021). The reference is logical — no foreign key —
#:   so deleting the Run row alone would leave it dangling silently, and a
#:   recovery scan would pick the orphan up and try to resume a Run whose
#:   identity no longer exists. Deleted with the Run.
#:
#: - *_RETAINED_TABLES is append-only provenance — the canonical Event log
#:   (migration 030). Its `run_id` names what an event was about; deleting or
#:   rewriting it would destroy the audit record of work whose deletion is
#:   itself an auditable act. Kept and left uncounted: the residue stays
#:   inspectable in the log itself. (Task receipts and session turns are
#:   attribution history of the same class, owned by other modules' stores;
#:   they are out of this transaction's boundary and the inventory in
#:   `retention_scope` records their disposition.)
#:
#: Both lists are tolerated absent: a store wired without the Event log or
#: the continuation table cannot have orphaned rows in a table that does not
#: exist.
_PURGE_DEPENDENT_TABLES = ("graph_continuations",)
_RETAINED_REFERENCE_TABLES = ("canonical_event_log",)


_DELETE_ATTEMPTS_SQL = (
    "DELETE FROM canonical_attempts WHERE node_run_id IN ("
    "SELECT node_run_id FROM canonical_node_runs "
    "WHERE run_id IN (SELECT value FROM json_each(?)))"
)

_DELETE_NODE_RUNS_SQL = (
    "DELETE FROM canonical_node_runs WHERE run_id IN (SELECT value FROM json_each(?))"
)

_DELETE_RUNS_SQL = "DELETE FROM canonical_runs WHERE run_id IN (SELECT value FROM json_each(?))"

_DELETE_EVAL_SCORES_SQL = (
    "DELETE FROM canonical_run_eval_scores WHERE run_id IN (SELECT value FROM json_each(?))"
)

#: The purge's dependent-evidence statements, and the spine deletes reworked
#: the same way (#1175). A variable-length `IN` list is the one thing `?`
#: parameters cannot express; the purge ships each id list as ONE json array
#: parameter and lets `json_each` — the same JSON1 machinery the occurrence
#: index already relies on — open it. Every statement below is literal SQL
#: with a single bound parameter: nothing interpolates, so there is nothing
#: to nosec and no marks to keep in step with the batch size.
_PURGE_NODE_RUN_IDS_SQL = (
    "SELECT node_run_id FROM canonical_node_runs WHERE run_id IN (SELECT value FROM json_each(?))"
)

_PURGE_COUNT_ATTEMPTS_SQL = (
    "SELECT COUNT(*) FROM canonical_attempts WHERE node_run_id IN (SELECT value FROM json_each(?))"
)

#: Dependent evidence beyond the spine, keyed by table:
#:
#: - graph_continuations holds a Run's owned resumable state (migration 021).
#:   The reference is logical — no foreign key — so deleting the Run row alone
#:   would leave it dangling silently, and a recovery scan would pick the
#:   orphan up and try to resume a Run whose identity no longer exists.
#:   Deleted with the Run.
#:
#: - canonical_event_log is append-only provenance (migration 030). Its
#:   `run_id` names what an event was about; deleting or rewriting it would
#:   destroy the audit record of work whose deletion is itself an auditable
#:   act. Kept and left uncounted: the residue stays inspectable in the log
#:   itself. (Task receipts and session turns are attribution history of
#:   the same class, owned by other modules' stores; they are outside this
#:   transaction's boundary.)
#:
#: A table that was never wired cannot hold an orphaned row, so each statement
#: runs only when `_dependent_table_exists` says its table is there.
_PURGE_DEPENDENT_SQL = {
    "graph_continuations": (
        "DELETE FROM graph_continuations WHERE run_id IN (SELECT value FROM json_each(?))"
    ),
}

#: The spine tables this store's purge governs, with each table's oldest-record
#: expression and unit, for the post-purge health probe (#325). The Run,
#: NodeRun and Attempt models serialize `created_at` inside the payload, the
#: eval scores carry a real `scored_at` column, and the graph continuation
#: denormalizes `created_at` (migration 021) — ISO-8601 text in every case, so
#: `MIN` orders the same way the datetimes do.
_TABLE_HEALTH_TABLES: tuple[tuple[str, str, OldestUnit], ...] = (
    ("canonical_runs", "json_extract(payload, '$.created_at')", "iso"),
    ("canonical_node_runs", "json_extract(payload, '$.created_at')", "iso"),
    ("canonical_attempts", "json_extract(payload, '$.created_at')", "iso"),
    ("canonical_run_eval_scores", "scored_at", "iso"),
    ("graph_continuations", "created_at", "iso"),
)

_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS canonical_runs (
    run_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    parent_run_id TEXT,
    parent_node_run_id TEXT,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    FOREIGN KEY (parent_run_id) REFERENCES canonical_runs(run_id),
    FOREIGN KEY (parent_node_run_id) REFERENCES canonical_node_runs(node_run_id)
);

-- Recovery enumerates the bounded live prefix from this index, matching the
-- PostgreSQL `ix_canonical_runs_live` partial index. The ordering expressions
-- follow `status` so `list_by_status` walks the index in `(created_at,
-- run_id)` order instead of building a temporary B-tree over the whole live
-- population on every recovery tick.
CREATE INDEX IF NOT EXISTS idx_canonical_runs_status
    ON canonical_runs(status, json_extract(payload, '$.created_at'), run_id);
CREATE INDEX IF NOT EXISTS idx_canonical_runs_workspace_project
    ON canonical_runs(workspace_id, project_id);
CREATE INDEX IF NOT EXISTS idx_canonical_runs_parent
    ON canonical_runs(parent_run_id);

-- One canonical Run claims each logical effect. The effect key is the stable
-- identity used by retries and remote receivers; the partial predicate keeps
-- ordinary Runs that have no effect key out of the index.
CREATE UNIQUE INDEX IF NOT EXISTS idx_canonical_runs_effect
    ON canonical_runs(json_extract(payload, '$.provenance.effect_key'))
    WHERE json_extract(payload, '$.provenance.effect_key') IS NOT NULL;

-- One Run per schedule firing (#220). The unique index *is* the claim: two
-- tickers evaluating the same due window both reach the insert, and the
-- database refuses the second rather than a convention in the caller.
--
-- Expression index over the payload rather than columns, because these two
-- fields belong to the schedule admitter and every other admitter would carry
-- them as NULL. `json_extract` is deterministic, which is what SQLite requires
-- of an indexed expression.
--
-- Partial on `schedule_id IS NOT NULL`: only scheduled Runs claim an
-- occurrence, and without the predicate every task and chat Run would collide
-- on `(NULL, NULL)`.
--
-- This is an in-place schema migration as well as the fresh schema definition.
-- `CREATE INDEX IF NOT EXISTS` does not replace the pre-034 index on an
-- existing SQLite file, so a legacy file would keep claiming by
-- `scheduled_for` and allow a retried manual fire to create another Run.
DROP INDEX IF EXISTS idx_canonical_runs_occurrence;
CREATE UNIQUE INDEX idx_canonical_runs_occurrence
    ON canonical_runs(
        json_extract(payload, '$.provenance.schedule_id'),
        COALESCE(
            'manual:' || json_extract(payload, '$.provenance.schedule_fire_id'),
            json_extract(payload, '$.provenance.scheduled_for')
        )
    )
    WHERE json_extract(payload, '$.provenance.schedule_id') IS NOT NULL
      AND COALESCE(
            json_extract(payload, '$.provenance.schedule_fire_id'),
            json_extract(payload, '$.provenance.scheduled_for')
          ) IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_canonical_runs_delegation_key
    ON canonical_runs(json_extract(payload, '$.provenance.delegation_key'))
    WHERE json_extract(payload, '$.provenance.delegation_key') IS NOT NULL;

-- One Run per Canvas job admission (#1055 review, migration 039). Canvas
-- computes a deterministic `canvas_job_id` for an idempotency-key retry
-- before admitting, so the same shape as the two indexes above: the unique
-- index is the claim, and two workers racing the same key meet one insert.
--
-- Scoped to `admission_source = 'canvas_generation'` too, not the field
-- alone: `canvas_job_id` is not an exclusively Canvas-owned name at this
-- layer, and an unrelated Run that happens to carry the same string in its
-- own provenance must not be able to block a real Canvas admission.
CREATE UNIQUE INDEX IF NOT EXISTS idx_canonical_runs_canvas_job
    ON canonical_runs(json_extract(payload, '$.provenance.canvas_job_id'))
    WHERE json_extract(payload, '$.provenance.canvas_job_id') IS NOT NULL
      AND json_extract(payload, '$.provenance.admission_source') = 'canvas_generation';

CREATE TABLE IF NOT EXISTS canonical_node_runs (
    node_run_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES canonical_runs(run_id) ON DELETE RESTRICT,
    UNIQUE (run_id, ordinal)
);

CREATE INDEX IF NOT EXISTS idx_canonical_node_runs_run
    ON canonical_node_runs(run_id, ordinal);

CREATE TABLE IF NOT EXISTS canonical_attempts (
    attempt_id TEXT PRIMARY KEY,
    node_run_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    FOREIGN KEY (node_run_id) REFERENCES canonical_node_runs(node_run_id) ON DELETE RESTRICT,
    UNIQUE (node_run_id, ordinal)
);

CREATE INDEX IF NOT EXISTS idx_canonical_attempts_node_run
    ON canonical_attempts(node_run_id, ordinal);
CREATE UNIQUE INDEX IF NOT EXISTS idx_canonical_attempts_one_active
    ON canonical_attempts(node_run_id)
    WHERE status IN ('created', 'running');

-- One scored rubric dimension per row, append-only, on the Run that produced
-- the scored artifact (M7-A3). Eval is Run evidence, not a sidecar: every row
-- names the Run, the NodeRun whose work it scores, and the Attempt whose
-- evidence it scored, and the foreign keys keep those three on one spine --
-- an eval record cannot outlive, or hang off, a spine row that is gone.
-- `scored_at` is a column because listing a Run's eval evidence orders by it.
CREATE TABLE IF NOT EXISTS canonical_run_eval_scores (
    eval_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    node_run_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    scored_at TEXT NOT NULL,
    payload TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES canonical_runs(run_id) ON DELETE RESTRICT,
    FOREIGN KEY (node_run_id) REFERENCES canonical_node_runs(node_run_id) ON DELETE RESTRICT,
    FOREIGN KEY (attempt_id) REFERENCES canonical_attempts(attempt_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_canonical_run_eval_scores_run
    ON canonical_run_eval_scores(run_id, scored_at);
"""

#: The active root Runs the admission ceilings count (#1182), as literals
#: rather than bound parameters: SQLite uses a partial index only when it can
#: prove the query's WHERE implies the index's, and it cannot see through a
#: parameter. Built from the enum values, which are constants.
_ACTIVE_ROOT_PREDICATE = "parent_run_id IS NULL AND status IN ({})".format(
    ", ".join(f"'{value}'" for value in ACTIVE_ROOT_STATUS_VALUES)
)

#: Partial, so each admission reads the few live roots rather than every Run
#: the table still holds, however old the database gets.
_SCHEMA += f"""
CREATE INDEX IF NOT EXISTS idx_canonical_runs_active_root_workspace
    ON canonical_runs(workspace_id)
    WHERE {_ACTIVE_ROOT_PREDICATE};
CREATE INDEX IF NOT EXISTS idx_canonical_runs_active_root_principal
    ON canonical_runs(json_extract(payload, '$.actor_principal_id'))
    WHERE {_ACTIVE_ROOT_PREDICATE};
"""

#: Active root Runs in one Workspace, for one principal, and system-wide
#: (#1182). The principal ceiling spans Workspaces, so its count has no
#: Workspace predicate; the system ceiling spans both, so its count has no
#: predicate at all beyond the active-root one.
_ACTIVE_ROOT_COUNTS_SQL = f"""SELECT
    (SELECT COUNT(*) FROM canonical_runs
      WHERE {_ACTIVE_ROOT_PREDICATE} AND workspace_id = ?),
    (SELECT COUNT(*) FROM canonical_runs
      WHERE {_ACTIVE_ROOT_PREDICATE}
        AND json_extract(payload, '$.actor_principal_id') = ?),
    (SELECT COUNT(*) FROM canonical_runs
      WHERE {_ACTIVE_ROOT_PREDICATE})"""  # nosec B608


_PAYLOAD_TABLES = frozenset(
    {
        ("canonical_runs", "run_id"),
        ("canonical_node_runs", "node_run_id"),
        ("canonical_attempts", "attempt_id"),
    }
)


def _checked_table(table: str, identity_column: str) -> tuple[str, str]:
    """Refuse any table/column pair not on the canonical list.

    The UPDATE below interpolates both, so this is what keeps that from being
    an injection point rather than a formatting convenience.
    """
    if (table, identity_column) not in _PAYLOAD_TABLES:
        raise ValueError("unsupported canonical execution table")
    return table, identity_column


class SqliteRunStore:
    """Durable reference store for canonical execution identity and lifecycle."""

    def __init__(
        self,
        conn: aiosqlite.Connection,
        *,
        project_store: ProjectScopeStore,
        workspace_store: WorkspaceStore | None = None,
        concurrency_limits: RunConcurrencyLimits | None = None,
    ) -> None:
        self._conn = conn
        self._project_store = project_store
        self._workspace_store = workspace_store
        self._concurrency_limits = concurrency_limits or RunConcurrencyLimits.configured()
        # One connection, and now more than one caller: the task runner drives
        # four workers against this store (#143), and `create_attempt` opens an
        # explicit BEGIN IMMEDIATE. Two of those interleaving on one aiosqlite
        # connection raises "cannot start a transaction within a transaction",
        # and every other mutation here is a read-then-write whose two halves
        # must not be split by another caller's commit. The connection is
        # serial anyway — one thread — so serializing the *operations* costs
        # nothing and is what makes those pairs atomic rather than merely
        # usually atomic.
        #
        # Taken inside each mutating method rather than by a decorator: a
        # decorator's declared return type is `Coroutine`, which pyright does
        # not accept where the `RunStore` protocol asks for the `CoroutineType`
        # a plain `async def` produces — so the store silently stopped
        # satisfying its own protocol. Keyed by the connection rather than
        # minted per store (#38): the Project scope store on this same
        # connection takes the identical lock for its `delete` ownership
        # check, so a `create_run` committing between that check and the
        # Project's DELETE -- the M1-A2 review's orphaned-Run interleaving --
        # has no window left to commit through.
        self._write_lock = connection_transaction_lock(conn)
        # Staged payload updates, applied and committed together by
        # `_flush`. Only ever non-empty inside one `_write_lock` holder.
        self._pending: list[tuple[tuple[str, str], str, str, str]] = []

    def bind_workspace_store(self, workspace_store: WorkspaceStore | None) -> None:
        """Attach the Workspace authority Run admission rechecks (#3343)."""
        self._workspace_store = workspace_store

    def _run_boundary(self) -> RunStoreBoundary:
        if self._workspace_store is None:
            from maistro.runs.scoped_reads import RunNotVisible

            raise RunNotVisible
        return RunStoreBoundary(self, self._workspace_store, self._project_store)

    async def ensure_schema(self) -> None:
        # Match the projects/workspaces stores: enable foreign keys before the
        # serialized upgrade opens its transaction. SQLite ignores changes to
        # the foreign_keys pragma inside an open transaction, so the copy in
        # _SCHEMA would otherwise be a silent no-op on a fresh connection.
        await self._conn.execute("PRAGMA foreign_keys = ON")
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _SCHEMA)

    async def create_run(
        self,
        graph: Graph,
        *,
        parent_run_id: str | None = None,
        parent_node_run_id: str | None = None,
        allow_cross_project: bool = False,
        persona_id: str | None = None,
        actor_principal_id: str | None = None,
        authorization: RunAuthorization | None = None,
        provenance: dict[str, Any] | None = None,
        retention_expires_at: datetime | None = None,
        initial_status: RunStatus = RunStatus.CREATED,
        goal_id: str | None = None,
        goal_revision: int | None = None,
    ) -> Run:
        identities = admission_identity_fields(
            graph,
            authorization=authorization,
            legacy_actor_principal_id=actor_principal_id,
        )
        async with self._write_lock:
            # The write transaction opens *before* the scope validation read,
            # not at the first INSERT -- #1147's rule, applied to the Run side
            # of #38's delete race. `BEGIN IMMEDIATE` takes SQLite's write lock
            # first, so a second process's Project delete either completes
            # before this validation reads -- and this Run is refused for a
            # Project that no longer exists -- or waits until after this
            # commit, when the delete's own ownership check refuses it. Either
            # order leaves the Run and the Project agreeing with each other.
            # A sibling store's already-open transaction on this shared
            # connection is joined rather than replaced (#1182): its writes are
            # neither committed nor rolled back here, and the transaction it
            # holds open is itself the cross-process fence this BEGIN would
            # otherwise take.
            sibling_transaction_open = self._conn.in_transaction
            if not sibling_transaction_open:
                await self._conn.execute("BEGIN IMMEDIATE")
            try:
                await self._validate_graph_scope(graph)
                await self._validate_new_run_links(
                    graph,
                    parent_run_id=parent_run_id,
                    parent_node_run_id=parent_node_run_id,
                    allow_cross_project=allow_cross_project,
                    child_provenance=provenance,
                )
                run = Run(
                    workspace_id=graph.workspace_id,
                    project_id=graph.project_id,
                    graph=GraphSnapshot.from_graph(graph.model_copy(deep=True)),
                    parent_run_id=parent_run_id,
                    parent_node_run_id=parent_node_run_id,
                    persona_id=persona_id,
                    actor_principal_id=identities["actor_principal_id"],
                    initiating_principal_id=identities["initiating_principal_id"],
                    acting_principal_id=identities["acting_principal_id"],
                    provenance=dict(provenance or {}),
                    retention_expires_at=retention_expires_at,
                    goal_id=goal_id,
                    goal_revision=goal_revision,
                )
                # Before the insert, not after it: one commit, so there is no
                # window in which a process death leaves a CREATED Run whose
                # provenance names a receipt that was already queued.
                run = admit_in_state(run, initial_status)
                await require_insert_membership(
                    self._workspace_store,
                    self._conn,
                    workspace_id=run.workspace_id,
                    principal_id=admission_principal_id(run),
                )
                # A root may be refused by the active ceiling after its insert
                # (#1182). The savepoint lets that refusal undo exactly this row:
                # nested inside a sibling store's open transaction it leaves that
                # transaction open and uncommitted, and on its own it opens (and on
                # release ends) a transaction of its own. The commit below settles
                # it either way, so a child Run, never refused, is unaffected.
                await self._conn.execute(f"SAVEPOINT {_ROOT_ADMISSION_SAVEPOINT}")
                try:
                    await self._conn.execute(
                        """INSERT INTO canonical_runs
                           (run_id, workspace_id, project_id, parent_run_id,
                            parent_node_run_id, status, payload)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (
                            run.run_id,
                            run.workspace_id,
                            run.project_id,
                            run.parent_run_id,
                            run.parent_node_run_id,
                            run.status.value,
                            json_of(run),
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    # A delegation-key conflict re-raises into
                    # `_reserve_child`'s adopt-the-winner recovery, which must
                    # not inherit the loser's open write transaction either --
                    # the recovery's next write (or its uncertain-transport
                    # pause) would otherwise hold the database write lock
                    # indefinitely. The boundary below rolls back before any of
                    # these raises.
                    occurrence = occurrence_key(run.provenance)
                    if occurrence is None or "idx_canonical_runs_occurrence" not in str(exc):
                        raise
                    raise DuplicateOccurrence(*occurrence) from exc
                await self._admit_root(run, connection=self._conn)
                if not sibling_transaction_open:
                    await self._conn.commit()
                return run
            except BaseException:
                # Rolled back before raising, whatever the conflict: this path
                # opened the transaction, and leaving it for the next caller to
                # inherit would make an unrelated write commit inside this one.
                # A sibling store's open transaction is left exactly as it was
                # found (#1182) -- its ceiling-refusal savepoint was already
                # released above, and its writes are not ours to discard.
                if not sibling_transaction_open:
                    await self._conn.rollback()
                raise

    async def _admit_root(self, run: Run, *, connection: aiosqlite.Connection) -> None:
        """Hold a just-inserted root Run to the active ceilings (#1182).

        Counted after the insert, under `_write_lock`, so a duplicate
        occurrence is refused as a duplicate rather than as backpressure. Every
        statement runs on the `connection` its caller supplies -- `create_run`
        passes its own, so admission behaves exactly as before -- and a
        refusal, or any failure to count, rolls back to the savepoint
        `create_run` opened before the insert on that same connection, never
        the whole transaction and never a commit: the connection is shared
        with sibling stores, and either would discard or commit their
        unfinished writes along with this one. No `BEGIN IMMEDIATE` for the
        same reason -- the SQLite tier is one process, and `_write_lock` is
        what serializes its admissions.
        """
        if run.parent_run_id is not None:
            return
        principal = run.actor_principal_id or None
        try:
            cursor = await connection.execute(
                _ACTIVE_ROOT_COUNTS_SQL,
                (run.workspace_id, principal),
            )
            row = await cursor.fetchone()
            assert row is not None  # nosec B101 - a scalar SELECT always yields a row
            self._concurrency_limits.check(
                workspace_active=int(row[0]) - 1,
                principal_active=int(row[1]) - 1 if principal is not None else None,
                system_active=int(row[2]) - 1,
            )
        except BaseException:
            # A refusal, or a count that could not be read: either way the row
            # is not admitted, and a savepoint left open would let the next
            # writer's commit persist it.
            await connection.execute(f"ROLLBACK TO SAVEPOINT {_ROOT_ADMISSION_SAVEPOINT}")
            await connection.execute(f"RELEASE SAVEPOINT {_ROOT_ADMISSION_SAVEPOINT}")
            raise

    async def list_recent_runs(
        self, workspace_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[Run]:
        if limit <= 0 or offset < 0:
            raise ValueError("limit must be positive and offset non-negative")
        async with self._conn.execute(
            """SELECT payload FROM canonical_runs WHERE workspace_id = ?
               ORDER BY json_extract(payload, '$.created_at') DESC, run_id DESC
               LIMIT ? OFFSET ?""",
            (workspace_id, limit, offset),
        ) as cursor:
            rows = await cursor.fetchall()
        return [model_of_json(Run, row[0]) for row in rows]

    async def get_run(self, run_id: str, *, principal_id: str | None = None) -> Run | None:
        row = await self._fetchone(
            "SELECT payload FROM canonical_runs WHERE run_id = ?",
            (run_id,),
        )
        if row is None:
            return None
        if principal_id is not None:
            await self._run_boundary().require_run(run_id, principal_id=principal_id)
        return model_of_json(Run, row[0])

    async def find_run_by_task_receipt(self, task_id: str) -> Run | None:
        # Same expression-index pattern as the schedule-occurrence claim above:
        # the task admitter's provenance lives inside the payload JSON, and
        # json_extract reads it without every admitter owning columns.
        row = await self._fetchone(
            """
            SELECT payload FROM canonical_runs
            WHERE json_extract(payload, '$.provenance.task_id') = ?
            LIMIT 1
            """,
            (task_id,),
        )
        if row is None:
            return None
        return model_of_json(Run, row[0])

    async def _effect_claim_parent(
        self,
        graph: Graph,
        *,
        parent_run_id: str | None,
        parent_node_run_id: str | None,
        allow_cross_project: bool,
    ) -> None:
        """Load and validate optional parent evidence for an effect-keyed Run."""
        parent = await self._require_run(parent_run_id) if parent_run_id else None
        parent_node_run = (
            await self._require_node_run(parent_node_run_id)
            if parent is not None and parent_node_run_id is not None
            else None
        )
        validate_effect_claim_parent(
            parent,
            parent_node_run,
            parent_run_id=parent_run_id,
            parent_node_run_id=parent_node_run_id,
            workspace_id=graph.workspace_id,
            project_id=graph.project_id,
            allow_cross_project=allow_cross_project,
        )

    async def claim_run_by_effect(
        self,
        graph: Graph,
        *,
        effect_key: str,
        parent_run_id: str | None = None,
        parent_node_run_id: str | None = None,
        allow_cross_project: bool = False,
        persona_id: str | None = None,
        actor_principal_id: str | None = None,
        provenance: dict[str, Any] | None = None,
        retention_expires_at: datetime | None = None,
        initial_status: RunStatus = RunStatus.CREATED,
    ) -> RunEffectClaim:
        """Atomically insert or recover one logical effect."""
        if not effect_key:
            raise ValueError("effect_key must be non-empty")
        async with self._write_lock:
            await self._validate_graph_scope(graph)
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = await self._fetchone(
                    """SELECT payload FROM canonical_runs
                       WHERE json_extract(payload, '$.provenance.effect_key') = ?
                       LIMIT 1""",
                    (effect_key,),
                )
                if row is not None:
                    await self._conn.commit()
                    return RunEffectClaim(model_of_json(Run, row[0]), False)
                await self._effect_claim_parent(
                    graph,
                    parent_run_id=parent_run_id,
                    parent_node_run_id=parent_node_run_id,
                    allow_cross_project=allow_cross_project,
                )
                run = admit_in_state(
                    Run(
                        workspace_id=graph.workspace_id,
                        project_id=graph.project_id,
                        graph=GraphSnapshot.from_graph(graph.model_copy(deep=True)),
                        parent_run_id=parent_run_id,
                        parent_node_run_id=parent_node_run_id,
                        persona_id=persona_id,
                        actor_principal_id=require_admitted_actor(actor_principal_id),
                        provenance={**dict(provenance or {}), "effect_key": effect_key},
                        retention_expires_at=retention_expires_at,
                    ),
                    initial_status,
                )
                await require_insert_membership(
                    self._workspace_store,
                    self._conn,
                    workspace_id=run.workspace_id,
                    principal_id=admission_principal_id(run),
                )
                await self._conn.execute(
                    """INSERT INTO canonical_runs
                       (run_id, workspace_id, project_id, parent_run_id,
                        parent_node_run_id, status, payload)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        run.run_id,
                        run.workspace_id,
                        run.project_id,
                        run.parent_run_id,
                        run.parent_node_run_id,
                        run.status.value,
                        json_of(run),
                    ),
                )
                await self._conn.commit()
                return RunEffectClaim(run, True)
            except sqlite3.IntegrityError as exc:
                await self._conn.rollback()
                if "idx_canonical_runs_effect" not in str(exc):
                    raise
                existing = await self.find_run_by_effect(effect_key)
                if existing is None:
                    raise
                return RunEffectClaim(existing, False)
            except BaseException:
                await self._conn.rollback()
                raise

    async def find_run_by_effect(self, effect_key: str) -> Run | None:
        row = await self._fetchone(
            """SELECT payload FROM canonical_runs
               WHERE json_extract(payload, '$.provenance.effect_key') = ?
               LIMIT 1""",
            (effect_key,),
        )
        return model_of_json(Run, row[0]) if row is not None else None

    async def find_occurrence_run(
        self,
        provenance: Mapping[str, Any] | None,
    ) -> Run | None:
        occurrence = occurrence_key(dict(provenance or {}))
        if occurrence is None:
            return None
        schedule_id, token = occurrence
        # The same expression the unique claim index is built on, so a Run the
        # index refuses is a Run this read finds (#1120).
        row = await self._fetchone(
            """SELECT payload FROM canonical_runs
                WHERE json_extract(payload, '$.provenance.schedule_id') = ?
                  AND COALESCE(
                        'manual:' || json_extract(payload, '$.provenance.schedule_fire_id'),
                        json_extract(payload, '$.provenance.scheduled_for')
                      ) = ?""",
            (schedule_id, token),
        )
        return model_of_json(Run, row[0]) if row is not None else None

    async def get_run_for_occurrence(self, schedule_id: str, scheduled_for: str) -> Run | None:
        """Resolve the unique occurrence claim without scanning Run payloads."""
        row = await self._fetchone(
            """SELECT payload FROM canonical_runs
               WHERE json_extract(payload, '$.provenance.schedule_id') = ?
                 AND json_extract(payload, '$.provenance.scheduled_for') = ?
               LIMIT 1""",
            (schedule_id, scheduled_for),
        )
        return model_of_json(Run, row[0]) if row is not None else None

    async def get_runs_for_occurrences(
        self, schedule_id: str, scheduled_fors: Sequence[str]
    ) -> dict[str, Run]:
        """The batched twin of `get_run_for_occurrence`, one query for many.

        `scheduled_fors` travels as a single JSON-array parameter, matched
        through `json_each` — the pattern the bulk deletes above already use
        — rather than one placeholder per occurrence, which would need
        chunking once the list grows past SQLite's parameter limit.
        """
        if not scheduled_fors:
            return {}
        cursor = await self._conn.execute(
            """SELECT payload FROM canonical_runs
               WHERE json_extract(payload, '$.provenance.schedule_id') = ?
                 AND json_extract(payload, '$.provenance.scheduled_for')
                     IN (SELECT value FROM json_each(?))""",
            (schedule_id, json.dumps(list(scheduled_fors))),
        )
        rows = await cursor.fetchall()
        found: dict[str, Run] = {}
        for row in rows:
            run = model_of_json(Run, row[0])
            found[run.provenance[SCHEDULED_FOR_KEY]] = run
        return found

    async def find_delegation_run(self, delegation_key: str) -> Run | None:
        row = await self._fetchone(
            """SELECT payload FROM canonical_runs
               WHERE json_extract(payload, '$.provenance.delegation_key') = ?""",
            (delegation_key,),
        )
        return model_of_json(Run, row[0]) if row is not None else None

    async def find_run_by_task_id(
        self,
        task_id: str,
        *,
        admission_source: str | None = TASK_QUEUE_SOURCE,
    ) -> Run | None:
        # The SQLite expression twin of the PostgreSQL provenance query, the
        # same way `find_run_by_effect` is spelled twice.
        row = await self._fetchone(
            """SELECT payload FROM canonical_runs
               WHERE json_extract(payload, '$.provenance.task_id') = ?
                 AND (? IS NULL
                      OR json_extract(payload, '$.provenance.admission_source') = ?)
               LIMIT 1""",
            (task_id, admission_source, admission_source),
        )
        return model_of_json(Run, row[0]) if row is not None else None

    async def attach_delegation_receipt(
        self, run_id: str, task_id: str, *, target_agent: str | None = None
    ) -> Run:
        async with self._write_lock:
            run = await self._require_run(run_id)
            existing = str(run.provenance.get("a2a_task_id") or "")
            if existing and existing != task_id:
                raise RunIntegrityError("delegation receipt conflicts with canonical receipt")
            provenance = dict(run.provenance)
            provenance["a2a_task_id"] = task_id
            if target_agent:
                provenance["target_agent"] = target_agent
            updated = run.model_copy(update={"provenance": provenance})
            await self._update_payload(
                "canonical_runs", "run_id", run_id, updated.status.value, json_of(updated)
            )
            return updated

    async def claim_delegation_transport_attempt(self, run_id: str) -> bool:
        """Persist the transport boundary claim before making the call.

        The claim is a compare-and-set, not a read followed by an update. The
        per-connection write lock protects callers sharing this store instance,
        while the conditional UPDATE is the inter-replica fence: two SQLite
        connections can otherwise both read the unclaimed payload before either
        commits.
        """
        async with self._write_lock:
            await self._require_run(run_id)
            cursor = await self._conn.execute(
                """UPDATE canonical_runs
                   SET payload = json_set(
                       payload, '$.provenance.transport_attempted', json('true')
                   )
                   WHERE run_id = ?
                     AND COALESCE(
                         json_extract(payload, '$.provenance.transport_attempted'), 0
                     ) <> 1""",
                (run_id,),
            )
            await self._conn.commit()
            return cursor.rowcount == 1

    async def list_by_status(
        self,
        status: RunStatus,
        *,
        limit: int = 100,
        offset: int = 0,
        project_id: str | None = None,
        workspace_id: str | None = None,
        admission_source: str | None = None,
        after: tuple[str, str] | None = None,
    ) -> list[Run]:
        """Runs currently in ``status``, oldest first (#251).

        Mirrored from `DurableRunStore.list_by_status` so the two stores stop
        diverging on query surface; oldest-first so a bounded consumer tick
        drains a backlog fairly.

        A caller that needs to see *every* row eventually, rather than only the
        oldest page, passes ``offset`` and walks it: the resume tick does, because
        its filter is applied after the query and a standing prefix of ineligible
        rows would otherwise hide everything behind it forever (#666 review).
        """
        if limit <= 0:
            raise ValueError("limit must be positive")
        if offset < 0:
            raise ValueError("offset must not be negative")
        sql = "SELECT payload FROM canonical_runs WHERE status = ?"
        params: list[object] = [status.value]
        if project_id is not None:
            sql += " AND project_id = ?"
            params.append(project_id)
        if workspace_id is not None:
            sql += " AND workspace_id = ?"
            params.append(workspace_id)
        if admission_source is not None:
            sql += " AND json_extract(payload, '$.provenance.admission_source') = ?"
            params.append(admission_source)
        if after is not None:
            sql += " AND (json_extract(payload, '$.created_at'), run_id) > (?, ?)"
            params.extend(after)
        sql += " ORDER BY json_extract(payload, '$.created_at'), run_id LIMIT ? OFFSET ?"
        params.append(limit)
        params.append(offset)
        cursor = await self._conn.execute(sql, tuple(params))  # nosec B608
        rows = await cursor.fetchall()
        return [model_of_json(Run, row[0]) for row in rows]

    async def delete_run(self, run_id: str, *, force: bool = False) -> bool:
        """Forget one terminal Run and everything hanging off it.

        The schema declares ``ON DELETE RESTRICT`` between the three tables, so
        the children are removed first and explicitly rather than relying on a
        cascade the schema deliberately does not grant. One transaction, so a
        crash mid-sweep cannot leave NodeRuns whose Run is gone.

        A Run with child Runs is refused rather than deleted. Those children
        hold `parent_run_id`/`parent_node_run_id` foreign keys into exactly the
        rows this would remove: SQLite would fail the constraint partway
        through, and the in-memory store would silently leave the children
        pointing at ids that no longer resolve. Refusing is the one answer both
        can give truthfully.
        """
        run = await self.get_run(run_id)
        if run is None:
            return False
        if run.status not in TERMINAL_RUN_STATUSES and not force:
            raise RunIntegrityError(
                f"cannot delete Run {run_id!r} in non-terminal status {run.status.value!r}"
            )
        children = await self._fetchone(
            "SELECT COUNT(*) FROM canonical_runs WHERE parent_run_id = ?",
            (run_id,),
        )
        if children is not None and int(children[0]) > 0:
            raise RunIntegrityError(
                f"cannot delete Run {run_id!r} while {int(children[0])} child Run(s) reference "
                "it; delete the descendants first"
            )
        await self._conn.execute(
            """DELETE FROM canonical_run_eval_scores WHERE run_id IN
               (SELECT value FROM json_each(?))""",
            (json.dumps([run_id]),),
        )
        await self._conn.execute(
            """DELETE FROM canonical_attempts WHERE node_run_id IN
               (SELECT node_run_id FROM canonical_node_runs WHERE run_id = ?)""",
            (run_id,),
        )
        await self._conn.execute("DELETE FROM canonical_node_runs WHERE run_id = ?", (run_id,))
        await self._conn.execute("DELETE FROM canonical_runs WHERE run_id = ?", (run_id,))
        await self._conn.commit()
        return True

    async def record_eval_score(self, eval_score: RunEvalScore) -> RunEvalScore:
        """Append one scored rubric dimension to the Run's durable evidence (M7-A3).

        Refuses anything that is not one connected spine triple — Run, NodeRun,
        Attempt — so an eval record can never dangle beside the execution that
        produced it. Append-only: a duplicate eval_id is an integrity error and
        a prior record is never rewritten, which is what keeps a failed eval
        queryable after the retry that supersedes it.
        """
        async with self._write_lock:
            existing = await self._fetchone(
                "SELECT 1 FROM canonical_run_eval_scores WHERE eval_id = ?",
                (eval_score.eval_id,),
            )
            if existing is not None:
                raise RunIntegrityError(f"eval score {eval_score.eval_id!r} is already recorded")
            run = await self._require_run(eval_score.run_id)
            node_run = await self._require_node_run(eval_score.node_run_id)
            attempt = await self._require_attempt(eval_score.attempt_id)
            validate_eval_score_spine(run=run, node_run=node_run, attempt=attempt)
            await self._conn.execute(
                """INSERT INTO canonical_run_eval_scores
                   (eval_id, run_id, node_run_id, attempt_id, scored_at, payload)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    eval_score.eval_id,
                    eval_score.run_id,
                    eval_score.node_run_id,
                    eval_score.attempt_id,
                    eval_score.scored_at.isoformat(),
                    json_of(eval_score),
                ),
            )
            await self._conn.commit()
        return eval_score.model_copy(deep=True)

    async def list_eval_scores(self, run_id: str) -> list[RunEvalScore]:
        await self._require_run(run_id)
        cursor = await self._conn.execute(
            "SELECT payload FROM canonical_run_eval_scores WHERE run_id = ? "
            "ORDER BY scored_at, eval_id",
            (run_id,),
        )
        return [model_of_json(RunEvalScore, row[0]) for row in await cursor.fetchall()]

    async def get_eval_score(self, eval_id: str) -> RunEvalScore | None:
        row = await self._fetchone(
            "SELECT payload FROM canonical_run_eval_scores WHERE eval_id = ?",
            (eval_id,),
        )
        return model_of_json(RunEvalScore, row[0]) if row is not None else None

    async def has_runs_in_project(self, project_id: str) -> bool:
        """Whether any Run is filed in this Project.

        Consulted by `SqliteProjectScopeStore.delete()` so a Project cannot be
        deleted out from under its Run history.
        """
        row = await self._fetchone(
            "SELECT 1 FROM canonical_runs WHERE project_id = ? LIMIT 1",
            (project_id,),
        )
        return row is not None

    async def non_terminal_run_stats(self) -> tuple[int, datetime | None]:
        """How many Runs are non-terminal, and when the oldest one was created.

        The recovery tick's visibility (#462/#338). A status filter plus one
        payload timestamp — ISO-8601 strings in one format order the same way
        the datetimes do, so MIN needs no materialization.
        """
        placeholders = _placeholders(len(_TERMINAL_STATUS_VALUES))
        row = await self._fetchone(
            "SELECT COUNT(*), MIN(json_extract(payload, '$.created_at')) "
            f"FROM canonical_runs WHERE status NOT IN ({placeholders})",
            tuple(_TERMINAL_STATUS_VALUES),
        )
        assert row is not None  # nosec B101 - COUNT(*) always yields a row
        count = int(row[0])
        oldest = datetime.fromisoformat(row[1]) if row[1] else None
        return count, oldest

    async def _purge_candidates(self, scope: RetentionScope, limit: int) -> list[tuple[str, Run]]:
        """Terminal Runs carrying a deadline, inside ``scope``, descended from by nobody.

        Ordered by deadline, so the caller can stop at the first unexpired one
        rather than parsing the whole batch. `json_extract` is only used to
        *narrow* and *order*; the comparison against the cutoff happens in
        Python against a parsed datetime, because comparing ISO-8601 strings
        lexically is only correct while every one of them carries the same UTC
        offset — true today, and not something to make load-bearing.
        """
        if isinstance(scope, WorkspaceRetentionScope):
            template = _PURGE_CANDIDATES_WORKSPACE_SQL
            params: tuple[object, ...] = (*_TERMINAL_STATUS_VALUES, scope.workspace_id)
        else:
            template = _PURGE_CANDIDATES_GLOBAL_SQL
            params = tuple(_TERMINAL_STATUS_VALUES)
        cursor = await self._conn.execute(
            template.format(  # nosec B608 — `{}` takes only `?`s, never data
                statuses=_placeholders(len(_TERMINAL_STATUS_VALUES))
            ),
            (*params, limit),
        )
        return [(row[0], Run.model_validate_json(row[1])) for row in await cursor.fetchall()]

    async def _dependent_table_exists(self, table: str) -> bool:
        """Whether a dependent-evidence table exists on this connection.

        The spine's own tables are guaranteed — this store created them. The
        dependent tables belong to other stores that may never have been wired
        beside this one, and a table that does not exist cannot hold an
        orphaned row, so absence is a zero rather than an error.
        """
        cursor = await self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        )
        return await cursor.fetchone() is not None

    async def _collect_purge_doomed(
        self, scope: RetentionScope, cutoff: datetime, limit: int
    ) -> list[tuple[str, Run]]:
        """In-order candidates whose newest expiry is at or before ``cutoff``.

        One more candidate than the batch, so the caller's outcome can say
        whether the scope drained or the batch ran out.
        """
        doomed: list[tuple[str, Run]] = []
        for run_id, run in await self._purge_candidates(scope, limit + 1):
            if not is_purgeable(run, cutoff):
                break
            doomed.append((run_id, run))
        return doomed

    async def _count_purge_spine(self, run_id_param: str) -> tuple[int, int]:
        """NodeRuns that die with the selected Runs, and their Attempts."""
        node_run_rows = await self._conn.execute(
            _PURGE_NODE_RUN_IDS_SQL,
            (run_id_param,),
        )
        node_run_ids = [row[0] for row in await node_run_rows.fetchall()]
        attempt_row = await self._conn.execute(
            _PURGE_COUNT_ATTEMPTS_SQL,
            (json.dumps(node_run_ids),),
        )
        attempt_count = (await attempt_row.fetchone() or [0])[0]
        return len(node_run_ids), int(attempt_count)

    async def _purge_dependent_tables(self, run_id_param: str) -> int:
        """Delete dependent evidence in the same transaction; count what went."""
        continuations = 0
        for table, sql in _PURGE_DEPENDENT_SQL.items():
            if not await self._dependent_table_exists(table):
                continue
            cursor = await self._conn.execute(sql, (run_id_param,))
            continuations += max(cursor.rowcount, 0)
        return continuations

    async def _publish_table_health(self) -> None:
        """Publish stored-volume gauges for the spine this store owns (#325).

        Rows, bytes and the oldest retained record, per run_purge table —
        the level that shows a policy leaking before its backlog age does.
        Throttled per store by the publisher, so a per-admission sweep costs
        at most one probe per interval no matter how chatty the Workspaces.
        """
        if not retention_health_probe_due("runs:sqlite"):
            return
        samples = []
        for table, oldest_expr, unit in _TABLE_HEALTH_TABLES:
            sample = await sqlite_table_sample(self._conn, table, oldest_expr, oldest_unit=unit)
            if sample is not None:
                samples.append(sample)
        publish_retention_table_health("runs:sqlite", "sqlite", samples, min_interval_s=0.0)

    async def purge_expired_runs(
        self,
        scope: RetentionScope,
        *,
        now: datetime | None = None,
        limit: int = DEFAULT_PURGE_BATCH,
    ) -> PurgeOutcome:
        """Delete up to ``limit`` expired terminal Runs inside ``scope``.

        Deletes in the order the foreign keys require — Attempts, NodeRuns,
        Runs — under the same write lock every other mutation takes, so a
        concurrent transition cannot land on a Run this sweep is removing,
        and two sweeps divide the candidates instead of double-counting.
        The dependent table with no foreign key — the Graph continuation —
        is deleted in the same transaction. The append-only Event log and the
        schedule provenance are left untouched: nothing reads a count of them,
        so the outcome stopped carrying one.
        """
        if limit <= 0:
            raise ValueError("limit must be positive")
        cutoff = now if now is not None else datetime.now(UTC)
        outcome: PurgeOutcome | None = None
        async with self._write_lock:
            doomed = await self._collect_purge_doomed(scope, cutoff, limit)
            if not doomed:
                outcome = PurgeOutcome(scope=scope)
            else:
                purged = doomed[:limit]
                # One json array parameter per statement: the id lists never
                # travel as interpolated SQL (see the statement constants above).
                run_id_param = json.dumps([run_id for run_id, _run in purged])
                node_runs, attempts = await self._count_purge_spine(run_id_param)
                # Dependent evidence beyond the spine, in the same transaction:
                # owned resumable state deleted, retained provenance counted.
                continuations = await self._purge_dependent_tables(run_id_param)
                # Eval evidence is spine-attached (FK on run_id), so it dies with
                # the Run tree, in the same transaction and before the rows it
                # names (M7-A3).
                await self._conn.execute(_DELETE_EVAL_SCORES_SQL, (run_id_param,))
                await self._conn.execute(_DELETE_ATTEMPTS_SQL, (run_id_param,))
                await self._conn.execute(_DELETE_NODE_RUNS_SQL, (run_id_param,))
                await self._conn.execute(_DELETE_RUNS_SQL, (run_id_param,))
                await self._conn.commit()
                outcome = PurgeOutcome(
                    scope=scope,
                    runs=len(purged),
                    node_runs=node_runs,
                    attempts=attempts,
                    continuations=continuations,
                    backlog_remaining=len(doomed) > limit,
                )
        # Outside the write lock: the probe is read-only housekeeping and must
        # not extend the lock hold a transition may be waiting on. A quiet
        # table publishes too — zero deletions is exactly when the stored
        # level is the only health signal there is.
        await self._publish_table_health()
        return outcome

    async def cancel_unstarted_chat_run(self, expected: Run, *, error: str) -> bool:
        async with self._write_lock:
            current, snapshot = await self._require_run_snapshot(expected.run_id)
            if not matches_chat_admission_snapshot(current, expected):
                return False
            updated = transition_run(current, RunStatus.CANCELLED, error=error)
            # One SQL statement owns the decision: other stores share this
            # connection, so a Python lock or BEGIN across awaits cannot
            # establish exclusive transaction ownership. No new rollback
            # may erase an unrelated sibling's pending write.
            cursor = await self._conn.execute(
                """UPDATE canonical_runs SET status = ?, payload = ?
                   WHERE run_id = ? AND payload = ?
                     AND NOT EXISTS (
                         SELECT 1 FROM canonical_node_runs WHERE run_id = ?
                     )""",
                (
                    updated.status.value,
                    json_of(updated),
                    expected.run_id,
                    snapshot,
                    expected.run_id,
                ),
            )
            await self._conn.commit()
            return cursor.rowcount == 1

    async def transition_run(
        self,
        run_id: str,
        target: RunStatus,
        *,
        at: datetime | None = None,
        result: object | None = None,
        error: str | None = None,
        principal_id: str | None = None,
    ) -> Run:
        if principal_id is not None:
            await self._run_boundary().require_run(run_id, principal_id=principal_id)
        async with self._write_lock:
            run, snapshot = await self._require_run_snapshot(run_id)
            if target is RunStatus.COMPLETED:
                children = await self._fetchone(
                    "SELECT COUNT(*) FROM canonical_runs "
                    "WHERE parent_run_id = ? AND status NOT IN "
                    f"({_placeholders(len(_TERMINAL_STATUS_VALUES))})",
                    (run_id, *_TERMINAL_STATUS_VALUES),
                )
                if children is not None and int(children[0]):
                    raise RunIntegrityError(
                        f"Run cannot complete while {int(children[0])} "
                        "child Run(s) are non-terminal"
                    )
            check_completion_is_earned(target, await self._node_runs_of(run_id))
            updated = transition_run(run, target, at=at, result=result, error=error)
            settled: list[NodeRun] = []
            if target in TERMINAL_RUN_STATUSES:
                settled = [
                    settle_open_node_run(node_run, target, at=at)
                    for node_run in await self._open_node_runs(run_id)
                ]
            # Keep the existing cascade's single final commit; this guard
            # changes the parent write, not the cascade's isolation contract.
            # Sibling stores share this connection and can commit between
            # our reads and write. Only the exact persisted snapshot grants
            # this transition permission; a concurrent cancellation wins.
            cursor = await self._conn.execute(
                """UPDATE canonical_runs SET status = ?, payload = ?
                   WHERE run_id = ? AND payload = ?""",
                (updated.status.value, json_of(updated), run_id, snapshot),
            )
            if cursor.rowcount != 1:
                await self._conn.commit()
                raise InvalidLifecycleTransition("Run changed before lifecycle transition")
            for node_run in settled:
                self._stage_payload(
                    "canonical_node_runs",
                    "node_run_id",
                    node_run.node_run_id,
                    node_run.status.value,
                    json_of(node_run),
                )
            await self._flush()
            return updated

    async def _open_node_runs(self, run_id: str) -> list[NodeRun]:
        """Every non-terminal NodeRun under this Run, in ordinal order."""
        cursor = await self._conn.execute(
            "SELECT payload FROM canonical_node_runs WHERE run_id = ? "  # nosec B608
            f"AND status NOT IN ({_placeholders(len(_TERMINAL_STATUS_VALUES))}) ORDER BY ordinal",
            (run_id, *_TERMINAL_STATUS_VALUES),
        )
        rows = await cursor.fetchall()
        return [model_of_json(NodeRun, row[0]) for row in rows]

    async def create_node_run(
        self,
        run_id: str,
        *,
        node_id: str,
        provenance: dict[str, Any] | None = None,
    ) -> NodeRun:
        async with self._write_lock:
            run, snapshot = await self._require_run_snapshot(run_id)
            if run.status in TERMINAL_RUN_STATUSES:
                raise RunIntegrityError("cannot create NodeRun under a terminal Run")
            graph = run.graph.materialize()
            if not any(node.node_id == node_id for node in graph.nodes):
                raise RunIntegrityError(
                    f"node_id {node_id!r} is not present in the Run Graph snapshot",
                )
            row = await self._fetchone(
                "SELECT COALESCE(MAX(ordinal), 0) FROM canonical_node_runs WHERE run_id = ?",
                (run_id,),
            )
            ordinal = int(row[0]) + 1 if row is not None else 1
            node_run = NodeRun(
                run_id=run_id,
                node_id=node_id,
                ordinal=ordinal,
                provenance=dict(provenance or {}),
            )
            # Validate the same nonterminal parent at the physical insert,
            # even if a sibling commit releases an intervening transaction.
            cursor = await self._conn.execute(
                """INSERT INTO canonical_node_runs
                   (node_run_id, run_id, node_id, ordinal, status, payload)
                   SELECT ?, ?, ?, ?, ?, ?
                   WHERE EXISTS (
                       SELECT 1 FROM canonical_runs WHERE run_id = ? AND payload = ?
                   )""",
                (
                    node_run.node_run_id,
                    node_run.run_id,
                    node_run.node_id,
                    node_run.ordinal,
                    node_run.status.value,
                    json_of(node_run),
                    run_id,
                    snapshot,
                ),
            )
            await self._conn.commit()
            if cursor.rowcount != 1:
                raise RunIntegrityError("Run changed before NodeRun creation")
            return node_run

    async def get_node_run(
        self, node_run_id: str, *, principal_id: str | None = None
    ) -> NodeRun | None:
        row = await self._fetchone(
            "SELECT payload FROM canonical_node_runs WHERE node_run_id = ?",
            (node_run_id,),
        )
        if row is None:
            return None
        if principal_id is not None:
            await self._run_boundary().require_node_run(node_run_id, principal_id=principal_id)
        return model_of_json(NodeRun, row[0])

    async def _node_runs_of(self, run_id: str) -> list[NodeRun]:
        """Every NodeRun under a Run, without re-checking the Run exists.

        `list_node_runs` is the public read and calls `_require_run`; this runs
        inside `transition_run`, which has already required it.
        """
        cursor = await self._conn.execute(
            "SELECT payload FROM canonical_node_runs WHERE run_id = ?", (run_id,)
        )
        return [model_of_json(NodeRun, row[0]) for row in await cursor.fetchall()]

    async def list_node_runs(self, run_id: str) -> list[NodeRun]:
        await self._require_run(run_id)
        cursor = await self._conn.execute(
            "SELECT payload FROM canonical_node_runs WHERE run_id = ? ORDER BY ordinal",
            (run_id,),
        )
        rows = await cursor.fetchall()
        return [model_of_json(NodeRun, row[0]) for row in rows]

    async def record_node_run_provenance(
        self, node_run_id: str, *, patch: dict[str, Any]
    ) -> NodeRun:
        """Merge ``patch`` into a NodeRun's provenance (top-level keys)."""
        async with self._write_lock:
            node_run = await self._require_node_run(node_run_id)
            await self._refuse_under_terminal_run(node_run)
            updated = node_run.model_copy(update={"provenance": {**node_run.provenance, **patch}})
            await self._update_payload(
                "canonical_node_runs",
                "node_run_id",
                node_run_id,
                updated.status.value,
                json_of(updated),
            )
            return updated

    async def transition_node_run(
        self,
        node_run_id: str,
        target: RunStatus,
        *,
        at: datetime | None = None,
        result: object | None = None,
        error: str | None = None,
        accepted_outcome: AcceptedNodeOutcome | None = None,
        expected_current_attempt_id: str | None = None,
    ) -> NodeRun:
        async with self._write_lock:
            node_run = await self._require_node_run(node_run_id)
            await self._refuse_under_terminal_run(node_run)
            if expected_current_attempt_id is not None:
                cursor = await self._conn.execute(
                    """SELECT attempt_id FROM canonical_attempts
                       WHERE node_run_id = ? ORDER BY ordinal DESC LIMIT 1""",
                    (node_run_id,),
                )
                row = await cursor.fetchone()
                current_attempt_id = row[0] if row is not None else None
                if (
                    current_attempt_id is not None
                    and current_attempt_id != expected_current_attempt_id
                ):
                    raise RunIntegrityError(
                        f"Attempt {expected_current_attempt_id!r} was superseded by "
                        f"{current_attempt_id!r}"
                    )
            if accepted_outcome is not None:
                if accepted_outcome.node_run_id != node_run_id:
                    raise RunIntegrityError("accepted outcome belongs to a different NodeRun")
                attempt = await self._require_attempt(accepted_outcome.attempt_result.attempt_id)
                validate_accepted_outcome_against_attempt(accepted_outcome, attempt)
            updated = transition_node_run(
                node_run,
                target,
                at=at,
                result=result,
                error=error,
                accepted_outcome=accepted_outcome,
            )
            await self._update_payload(
                "canonical_node_runs",
                "node_run_id",
                node_run_id,
                updated.status.value,
                json_of(updated),
            )
            return updated

    async def create_attempt(
        self,
        node_run_id: str,
        *,
        runtime_id: str = "python",
        executor_id: str = "",
        deadline_at: datetime | None = None,
        resume_checkpoint_id: str | None = None,
        lease_holder: str | None = None,
        lease_ttl: timedelta | None = None,
    ) -> Attempt:
        async with self._write_lock:
            node_run = await self._require_node_run(node_run_id)
            if node_run.status in TERMINAL_RUN_STATUSES:
                raise RunIntegrityError("cannot create Attempt under a terminal NodeRun")
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                active = await self._fetchone(
                    """SELECT attempt_id FROM canonical_attempts
                       WHERE node_run_id = ? AND status IN ('created', 'running')
                       LIMIT 1""",
                    (node_run_id,),
                )
                if active is not None:
                    raise ActiveAttemptExists(
                        f"NodeRun {node_run_id!r} already has an active Attempt",
                    )
                row = await self._fetchone(
                    """SELECT COALESCE(MAX(ordinal), 0) FROM canonical_attempts
                       WHERE node_run_id = ?""",
                    (node_run_id,),
                )
                ordinal = int(row[0]) + 1 if row is not None else 1
                attempt = Attempt(
                    node_run_id=node_run_id,
                    ordinal=ordinal,
                    runtime_id=runtime_id,
                    executor_id=executor_id,
                    deadline_at=deadline_at,
                    resume_checkpoint_id=resume_checkpoint_id,
                )
                if lease_holder is not None:
                    lease = ExecutionLease(
                        node_run_id=node_run_id,
                        attempt_id=attempt.attempt_id,
                        lease_epoch=ordinal,
                        holder=lease_holder,
                    )
                    if lease_ttl is not None:
                        lease = renewed_lease(lease, at=lease.issued_at, ttl=lease_ttl)
                    attempt = Attempt.model_validate(
                        {**attempt.model_dump(mode="python"), "execution_lease": lease}
                    )
                await self._conn.execute(
                    """INSERT INTO canonical_attempts
                       (attempt_id, node_run_id, ordinal, status, payload)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        attempt.attempt_id,
                        attempt.node_run_id,
                        attempt.ordinal,
                        attempt.status.value,
                        json_of(attempt),
                    ),
                )
                await self._conn.commit()
                return attempt
            except ActiveAttemptExists:
                await self._conn.rollback()
                raise
            except sqlite3.IntegrityError as exc:
                await self._conn.rollback()
                active = await self._fetchone(
                    """SELECT attempt_id FROM canonical_attempts
                       WHERE node_run_id = ? AND status IN ('created', 'running')
                       LIMIT 1""",
                    (node_run_id,),
                )
                if active is not None:
                    raise ActiveAttemptExists(
                        f"NodeRun {node_run_id!r} already has an active Attempt",
                    ) from exc
                raise RunIntegrityError("Attempt persistence integrity failure") from exc
            except Exception:
                await self._conn.rollback()
                raise

    async def renew_lease(
        self,
        attempt_id: str,
        *,
        fencing_token: str,
        ttl: timedelta,
        at: datetime | None = None,
    ) -> Attempt:
        """Prove the holder is still alive, and push its expiry out by ``ttl``."""
        async with self._write_lock:
            attempt = await self._require_attempt(attempt_id)
            node_run = await self.get_node_run(attempt.node_run_id)
            run = await self.get_run(node_run.run_id) if node_run is not None else None
            refuse_lease_renewal_under_cancelled_run(
                attempt_id, None if run is None else run.status.value
            )
            renewed = renew_attempt_lease(attempt, fencing_token=fencing_token, ttl=ttl, at=at)
            await self._update_payload(
                "canonical_attempts",
                "attempt_id",
                attempt_id,
                renewed.status.value,
                json_of(renewed),
            )
            return renewed

    async def reclaim_expired_attempts(
        self,
        *,
        now: datetime | None = None,
        limit: int = DEFAULT_RECLAIM_BATCH,
    ) -> list[Attempt]:
        """Terminalize Attempts whose holder stopped renewing.

        Filters in Python rather than SQL: SQLite has no native timestamp type,
        so comparing the lease expiry lexically inside `json_extract` is only
        correct while every stored value carries the same UTC offset — true
        today, and not something to make load-bearing. The candidate set is
        already narrowed to non-terminal Attempts by the status predicate,
        which is the part that matters for cost.

        Selection outside the write lock is only a candidate list. Each row is
        re-read and re-validated inside ``_write_lock`` so a renewal (or other
        terminalizer) that won between nominating and writing is skipped —
        batch returns only newly written rows (#2358 / #232 P2b+P2c).
        """
        moment = now if now is not None else datetime.now(UTC)
        cursor = await self._conn.execute(
            """SELECT payload FROM canonical_attempts
               WHERE status IN ('created', 'running')"""
        )
        candidates = [model_of_json(Attempt, row[0]) for row in await cursor.fetchall()]
        doomed = sorted(
            (a for a in candidates if lease_is_expired(a, moment)),
            key=lambda a: (a.execution_lease.expires_at, a.attempt_id),  # type: ignore[union-attr]
        )
        reclaimed: list[Attempt] = []
        async with self._write_lock:
            for nominee in doomed[:limit]:
                current = await self.get_attempt(nominee.attempt_id)
                if current is None or not lease_is_expired(current, moment):
                    continue
                settled = reclaim_attempt(current, at=moment)
                await self._update_payload(
                    "canonical_attempts",
                    "attempt_id",
                    nominee.attempt_id,
                    settled.status.value,
                    json_of(settled),
                )
                reclaimed.append(settled)
        return reclaimed

    async def reclaim_expired_attempt(
        self,
        attempt_id: str,
        *,
        now: datetime | None = None,
    ) -> Attempt | None:
        """Settle one Attempt by id when its finite lease has lapsed."""
        moment = now if now is not None else datetime.now(UTC)
        async with self._write_lock:
            attempt = await self._require_attempt(attempt_id)
            if not lease_is_expired(attempt, moment):
                return None
            settled = reclaim_attempt(attempt, at=moment)
            await self._update_payload(
                "canonical_attempts",
                "attempt_id",
                attempt_id,
                settled.status.value,
                json_of(settled),
            )
            return settled

    async def compensate_unlaunched_attempt(
        self,
        attempt_id: str,
        *,
        fencing_token: str,
        at: datetime | None = None,
        result: object | None = None,
        error: str | None = None,
    ) -> Attempt:
        """Settle the executor's own CREATED prelaunch failure."""
        async with self._write_lock:
            attempt = await self._require_attempt(attempt_id)
            self._validate_fence(attempt, fencing_token)
            settled = compensate_unlaunched_attempt(attempt, at=at, result=result, error=error)
            await self._update_payload(
                "canonical_attempts",
                "attempt_id",
                attempt_id,
                settled.status.value,
                json_of(settled),
            )
            return settled

    async def apply_recovered_attempt_disposition(
        self,
        attempt_id: str,
        *,
        at: datetime | None = None,
    ) -> tuple[NodeRun, Run]:
        """Park NodeRun/Run for one already-persisted RECOVERED Attempt (#232 P4a)."""
        async with self._write_lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                attempt = await self._require_attempt(attempt_id)
                node_run = await self._require_node_run(attempt.node_run_id)
                run = await self._require_run(node_run.run_id)
                cursor = await self._conn.execute(
                    """SELECT payload FROM canonical_node_runs
                       WHERE run_id = ? ORDER BY node_run_id""",
                    (run.run_id,),
                )
                all_node_runs = [model_of_json(NodeRun, row[0]) for row in await cursor.fetchall()]
                attempts_by_node_run: dict[str, list[Attempt]] = {}
                for nr in all_node_runs:
                    attempt_cursor = await self._conn.execute(
                        """SELECT payload FROM canonical_attempts
                           WHERE node_run_id = ? ORDER BY ordinal""",
                        (nr.node_run_id,),
                    )
                    attempts_by_node_run[nr.node_run_id] = [
                        model_of_json(Attempt, row[0]) for row in await attempt_cursor.fetchall()
                    ]
                plan = plan_recovered_attempt_disposition(
                    attempt=attempt,
                    run=run,
                    node_run=node_run,
                    all_node_runs=all_node_runs,
                    attempts_by_node_run=attempts_by_node_run,
                )
                settled_node, settled_run = materialize_recovered_disposition_plan(
                    plan, run=run, node_run=node_run, attempt=attempt, at=at
                )
                if plan.park_node_run:
                    self._stage_payload(
                        "canonical_node_runs",
                        "node_run_id",
                        settled_node.node_run_id,
                        settled_node.status.value,
                        json_of(settled_node),
                    )
                if plan.park_run:
                    self._stage_payload(
                        "canonical_runs",
                        "run_id",
                        settled_run.run_id,
                        settled_run.status.value,
                        json_of(settled_run),
                    )
                pending, self._pending = self._pending, []
                for (table, identity_column), identity, status, payload in pending:
                    await self._conn.execute(
                        f"UPDATE {table} SET status = ?, payload = ? WHERE {identity_column} = ?",  # nosec B608
                        (status, payload, identity),
                    )
                await self._conn.commit()
            except BaseException:
                # CancelledError inherits BaseException, not Exception: leaving
                # BEGIN IMMEDIATE open after the write lock releases poisons
                # the shared connection for every later writer (#2424 Codex).
                self._pending.clear()
                await self._conn.rollback()
                raise
            return settled_node, settled_run

    async def recover_orphaned_attempt(
        self,
        attempt_id: str,
        *,
        owning_run_id: str,
        at: datetime | None = None,
        error: str | None = None,
    ) -> Attempt:
        """Settle a leaseless active Attempt under explicit owning-record resume."""
        async with self._write_lock:
            attempt = await self._require_attempt(attempt_id)
            node_run = await self._require_node_run(attempt.node_run_id)
            if node_run.run_id != owning_run_id:
                raise RunIntegrityError(
                    f"Attempt {attempt_id!r} belongs to Run {node_run.run_id!r}, "
                    f"not owning_run_id={owning_run_id!r}"
                )
            settled = recover_orphaned_attempt(attempt, at=at, error=error)
            await self._update_payload(
                "canonical_attempts",
                "attempt_id",
                attempt_id,
                settled.status.value,
                json_of(settled),
            )
            return settled

    async def get_attempt(
        self, attempt_id: str, *, principal_id: str | None = None
    ) -> Attempt | None:
        row = await self._fetchone(
            "SELECT payload FROM canonical_attempts WHERE attempt_id = ?",
            (attempt_id,),
        )
        if row is None:
            return None
        if principal_id is not None:
            await self._run_boundary().require_attempt(attempt_id, principal_id=principal_id)
        return model_of_json(Attempt, row[0])

    async def list_attempts(self, node_run_id: str) -> list[Attempt]:
        await self._require_node_run(node_run_id)
        cursor = await self._conn.execute(
            """SELECT payload FROM canonical_attempts
               WHERE node_run_id = ? ORDER BY ordinal""",
            (node_run_id,),
        )
        rows = await cursor.fetchall()
        return [model_of_json(Attempt, row[0]) for row in rows]

    async def transition_attempt(
        self,
        attempt_id: str,
        target: AttemptStatus,
        *,
        at: datetime | None = None,
        result: object | None = None,
        error: str | None = None,
        metrics: dict[str, object] | None = None,
        fencing_token: str | None = None,
        cancellation_cause: CancellationCause | None = None,
    ) -> Attempt:
        async with self._write_lock:
            attempt = await self._require_attempt(attempt_id)
            self._validate_fence(attempt, fencing_token)
            updated = transition_attempt(
                attempt,
                target,
                at=at,
                result=result,
                error=error,
                metrics=metrics,
                cancellation_cause=cancellation_cause,
            )
            if target is AttemptStatus.COMPLETED:
                # Same lock `transition_run` holds, so a cancellation either
                # committed before the parent read below (refused) or waits
                # until this write commits (#1335). The fence the executor
                # reads cannot close that window; this one does.
                node_run = await self._require_node_run(attempt.node_run_id)
                run = await self._require_run(node_run.run_id)
                refuse_completion_under_terminal_run(run.status, attempt_id)
            await self._update_payload(
                "canonical_attempts",
                "attempt_id",
                attempt_id,
                updated.status.value,
                json_of(updated),
            )
            return updated

    async def repair_attempt_result(self, attempt_id: str, *, result: object) -> Attempt:
        """Rewrite one terminal Attempt's recorded result, carrying its NodeRun.

        The twin of `InMemoryRunStore.repair_attempt_result`; see the protocol
        for why both copies move in one operation (ADR-083026-14c3).

        Both payloads are *staged* and committed by a single `_flush`, rather
        than written with `_update_payload`, which commits each one as it goes
        (Codex, #690). Two commits are two chances to stop between them, and
        stopping there is precisely the state this method exists to prevent: an
        Attempt carrying the recovered output beside an accepted outcome still
        embedding the empty one, which `validate_accepted_outcome_against_attempt`
        then refuses. The write lock does not close that -- it serializes
        writers, and readers do not take it, so a concurrent reader could
        observe the half-repaired spine even without a crash.
        """
        async with self._write_lock:
            attempt = await self._require_attempt(attempt_id)
            require_repairable_attempt(attempt)
            updated = attempt.model_copy(update={"result": result})
            self._stage_payload(
                "canonical_attempts",
                "attempt_id",
                attempt_id,
                updated.status.value,
                json_of(updated),
            )
            node_run = await self.get_node_run(attempt.node_run_id)
            if node_run is not None and outcome_embeds_attempt(node_run, attempt_id):
                assert node_run.accepted_outcome is not None  # narrowed above
                repaired = node_run.model_copy(
                    update={
                        "accepted_outcome": repaired_accepted_outcome(
                            node_run.accepted_outcome, updated
                        )
                    }
                )
                self._stage_payload(
                    "canonical_node_runs",
                    "node_run_id",
                    node_run.node_run_id,
                    repaired.status.value,
                    json_of(repaired),
                )
            await self._flush()
            return updated

    @staticmethod
    def _validate_fence(attempt: Attempt, fencing_token: str | None) -> None:
        lease = attempt.execution_lease
        if lease is not None and fencing_token != lease.fencing_token:
            raise StaleExecutionFence(
                f"Attempt {attempt.attempt_id!r} update rejected by execution fence"
            )

    async def _validate_graph_scope(self, graph: Graph) -> None:
        project = await self._project_store.get(graph.project_id)
        if project is None:
            raise RunIntegrityError(
                f"Graph Project {graph.project_id!r} does not exist in canonical Project scope",
            )
        if project.workspace_id != graph.workspace_id:
            raise RunIntegrityError("Graph Project does not belong to the Graph Workspace")

    async def _validate_new_run_links(
        self,
        graph: Graph,
        *,
        parent_run_id: str | None,
        parent_node_run_id: str | None,
        allow_cross_project: bool,
        child_provenance: dict[str, Any] | None,
    ) -> None:
        """Refuse a child Run whose parent links disagree with its scope.

        Extracted from `create_run` unchanged. It runs inside the caller's
        write transaction, so the parent rows it reads cannot change before
        the INSERT that depends on them commits (#38's delete race).
        """

        if parent_node_run_id is not None and parent_run_id is None:
            raise RunIntegrityError("parent_node_run_id requires parent_run_id")
        if parent_run_id is not None:
            parent = await self._require_run(parent_run_id)
            validate_child_scope(
                parent,
                workspace_id=graph.workspace_id,
                project_id=graph.project_id,
                allow_cross_project=allow_cross_project,
                child_provenance=child_provenance,
            )
            if parent_node_run_id is not None:
                parent_node_run = await self._require_node_run(parent_node_run_id)
                if parent_node_run.run_id != parent_run_id:
                    raise RunIntegrityError(
                        "parent_node_run_id does not belong to parent_run_id",
                    )

    async def _require_run_snapshot(self, run_id: str) -> tuple[Run, str]:
        """Read a Run and its exact stored bytes for a conditional SQL write.

        Re-serializing the model would add defaults to historical payloads or
        change their formatting, falsely rejecting an unchanged row.
        """
        row = await self._fetchone("SELECT payload FROM canonical_runs WHERE run_id = ?", (run_id,))
        if row is None:
            raise RunNotFound(run_id)
        return model_of_json(Run, row[0]), str(row[0])

    async def _require_run(self, run_id: str) -> Run:
        run = await self.get_run(run_id)
        if run is None:
            raise RunNotFound(run_id)
        return run

    async def _require_node_run(self, node_run_id: str) -> NodeRun:
        node_run = await self.get_node_run(node_run_id)
        if node_run is None:
            raise NodeRunNotFound(node_run_id)
        return node_run

    async def _require_attempt(self, attempt_id: str) -> Attempt:
        attempt = await self.get_attempt(attempt_id)
        if attempt is None:
            raise AttemptNotFound(attempt_id)
        return attempt

    async def _fetchone(self, query: str, params: tuple[object, ...]) -> Any | None:
        cursor = await self._conn.execute(query, params)
        return await cursor.fetchone()

    async def _refuse_under_terminal_run(self, node_run: NodeRun) -> None:
        """Refuse to move a NodeRun whose Run has already finished.

        `create_node_run` has always refused under a terminal Run; without the
        same rule here a reconciliation that lands late rewrites the history of
        a closed Run, and can undo the very cascade that settled it.
        """
        # A completed row without accepted evidence predates AcceptedNodeOutcome.
        # Let it reach transition_node_run's migration validator even after the
        # parent closed; that validator permits only a matching evidence install
        # and preserves all lifecycle fields.
        if node_run.status is RunStatus.COMPLETED and node_run.accepted_outcome is None:
            return
        row = await self._fetchone(
            "SELECT status FROM canonical_runs WHERE run_id = ?",
            (node_run.run_id,),
        )
        if row is None or row[0] not in _TERMINAL_STATUS_VALUES:
            return
        raise RunIntegrityError(
            f"cannot transition NodeRun {node_run.node_run_id!r}: "
            f"Run {node_run.run_id!r} is terminal ({row[0]})"
        )

    def _stage_payload(
        self,
        table: str,
        identity_column: str,
        identity: str,
        status: str,
        payload: str,
    ) -> None:
        """Queue one payload update for the next :meth:`_flush`."""
        self._pending.append((_checked_table(table, identity_column), identity, status, payload))

    async def _flush(self) -> None:
        """Apply every staged update and commit once."""
        pending, self._pending = self._pending, []
        for (table, identity_column), identity, status, payload in pending:
            await self._conn.execute(
                f"UPDATE {table} SET status = ?, payload = ? WHERE {identity_column} = ?",  # nosec B608
                (status, payload, identity),
            )
        await self._conn.commit()

    async def _update_payload(
        self,
        table: str,
        identity_column: str,
        identity: str,
        status: str,
        payload: str,
    ) -> None:
        self._stage_payload(table, identity_column, identity, status, payload)
        await self._flush()


__all__ = ["SqliteRunStore"]
