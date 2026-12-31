"""`DurableRunStore` reimplemented over the canonical spine (#44).

The interface survives; the second system of record does not. A
`DurableRunRecord` handed to this store is split: Run, NodeRuns and Attempts
are written back to `RunStore`, which already holds them because the executor
obtained their identities there, and the Graph continuation is persisted beside
them. A record read back is assembled from those two halves, so there is one
answer to "what is this Run doing" rather than two that can disagree
(ADR-082826-d9f5).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, cast

from maistro.runs.aggregation import terminal_run_payload
from maistro.runs.fence import FenceRedirectTarget
from maistro.runs.lifecycle import (
    InvalidLifecycleTransition,
    has_live_execution_lease,
    settle_open_node_run,
    transition_node_run,
    transition_run,
)
from maistro.runs.model import (
    TERMINAL_RUN_STATUSES,
    Attempt,
    NodeRun,
    Run,
    RunStatus,
)
from maistro.runs.recovery_events import RecoveryDispositionEvent, RecoveryEventSink
from maistro.runs.store import RunCursor, RunIntegrityError, RunStore, run_cursor_key

from .continuation import GraphContinuation, GraphContinuationStore, GraphStateEpoch
from .fair_scan import (
    DEFAULT_MAX_INSPECTED,
    DEFAULT_PAGE_SIZE,
    ScanContinuation,
    ScanPage,
    cursor_time,
    fair_page_scan,
)
from .hitl import (
    HitlAuthorization,
    earliest_hitl_deadline,
    record_has_hitl_pause,
    require_hitl_authorization,
    settlement_time,
)
from .spine import mirror_lifecycle
from .stores import (
    _replace_state,
    accept_record,
    answer_record,
    external_result_record,
    park_record,
    reassign_hitl_record,
    redirect_record,
    settle_hitl_record,
)
from .time_travel import (
    GraphStateLoad,
    UnknownGraphRunError,
    fork_provenance,
    forked_child_state,
    load_state,
    state_epoch_appended,
)
from .types import RECOVERY_CLAIM_UNTIL_KEY, DurableRunRecord

_RECOVERY_VISIBLE_STATUSES = frozenset({RunStatus.WAITING, RunStatus.PAUSED, RunStatus.RUNNING})
_GRAPH_TERMINAL_STATUSES = frozenset({RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED})
#: How long a Run's spine must have been quiet before a terminal continuation
#: over it is treated as crash residue rather than a walker mid-mirror. The
#: same span as a Graph recovery claim: past it, no live walker is assumed.
TERMINAL_SETTLE_QUIET_PERIOD = timedelta(seconds=60)
#: How many times `list_hitl_due` widens its candidate page when the indexed
#: prefix is occupied by projections the canonical Run disqualifies. Six
#: doublings read at most 64x the requested work before giving up on a tick.
_CANDIDATE_PAGES = 6

logger = logging.getLogger(__name__)


def _matching_hitl_settlement(
    continuation: GraphContinuation,
    target: RunStatus,
) -> tuple[str, Mapping[str, Any]] | None:
    settlements_raw = continuation.graph_state.metadata.get("hitl_settlements", {})
    settlements = settlements_raw if isinstance(settlements_raw, Mapping) else {}
    matching = [
        (str(node_id), settlement)
        for node_id, settlement in settlements.items()
        if isinstance(settlement, Mapping) and settlement.get("outcome") == target.value
    ]
    return matching[0] if len(matching) == 1 else None


def _settlement_moment(
    continuation: GraphContinuation,
    decided_at: object,
) -> datetime | None:
    if not isinstance(decided_at, str):
        return None
    try:
        return settlement_time(datetime.fromisoformat(decided_at))
    except (TypeError, ValueError):
        logger.warning(
            "cannot reconcile terminal HITL continuation %s: invalid decided_at",
            continuation.run_id,
        )
        return None


def _settlement_reason(
    node_id: str,
    target: RunStatus,
    pause: object,
) -> str:
    if target is not RunStatus.TIMED_OUT:
        return f"human input for node {node_id!r} was cancelled"
    if not isinstance(pause, Mapping):
        return f"human input for node {node_id!r} timed out"
    deadline = pause.get("resume_at")
    detail = f" at {deadline}" if isinstance(deadline, str) else ""
    return f"human input for node {node_id!r} timed out{detail}"


def _terminal_hitl_evidence(
    continuation: GraphContinuation,
    target: RunStatus,
) -> tuple[str, str, datetime, str] | None:
    matching = _matching_hitl_settlement(continuation, target)
    if matching is None:
        return None
    node_id, settlement = matching
    node_run_id = settlement.get("node_run_id")
    if not isinstance(node_run_id, str):
        return None
    moment = _settlement_moment(continuation, settlement.get("decided_at"))
    if moment is None:
        return None
    reason = _settlement_reason(node_id, target, settlement.get("pause"))
    return node_id, node_run_id, moment, reason


def _terminal_hitl_node_runs(
    node_runs: tuple[NodeRun, ...],
    *,
    node_run_id: str,
    target: RunStatus,
    moment: datetime,
    reason: str,
) -> tuple[NodeRun, ...] | None:
    repaired = list(node_runs)
    for index, node_run in enumerate(repaired):
        if node_run.status in TERMINAL_RUN_STATUSES:
            if node_run.node_run_id == node_run_id and node_run.status is not target:
                return None
            continue
        if node_run.node_run_id == node_run_id:
            repaired[index] = transition_node_run(
                node_run,
                target,
                at=moment,
                error=reason,
            )
        else:
            repaired[index] = settle_open_node_run(node_run, target, at=moment)
    return tuple(repaired)


def _answered_hitl_evidence(
    continuation: GraphContinuation,
) -> dict[str, datetime]:
    """Read accepted answer timestamps for restart repair.

    Answer records are written into the continuation before its lifecycle is
    mirrored to the canonical spine. Only the store-authored timestamp counts;
    malformed or caller-only metadata is ignored rather than used to revive a
    contradictory Run.
    """
    answers_raw = continuation.graph_state.metadata.get("hitl_answers", {})
    answers = answers_raw if isinstance(answers_raw, Mapping) else {}
    evidence: dict[str, datetime] = {}
    for node_id, answer in answers.items():
        if not isinstance(answer, Mapping):
            continue
        answered_at = answer.get("answered_at")
        if not isinstance(answered_at, str):
            continue
        try:
            moment = datetime.fromisoformat(answered_at)
        except ValueError:
            continue
        if moment.tzinfo is not None:
            evidence[str(node_id)] = moment
    return evidence


def _requeue_answered_nodes(
    record: DurableRunRecord,
    evidence: Mapping[str, datetime],
) -> DurableRunRecord | None:
    """Draft the repair that requeues answered nodes still held paused.

    Returns the repaired record, or None when no covered node can move:
    either none of the evidenced nodes exists on the record, or every one of
    them has already settled. The Run re-queues at the newest accepted answer
    so no node is asked to resume before the moment its own answer was
    accepted.

    Both parked shapes an accepted answer can interrupt are re-queued: a
    human pause parks the NodeRun ``PAUSED``, and a machine wait (harness,
    Jira subtasks) parks it ``WAITING``. The external-result seam records its
    completions through the same answer evidence, so the mirror it lost to a
    crash is rebuilt the same way.
    """
    matching = [node for node in record.node_runs if node.node_id in evidence]
    if not matching or all(node.status in TERMINAL_RUN_STATUSES for node in matching):
        return None
    node_runs = list(record.node_runs)
    for index, node_run in enumerate(node_runs):
        if (
            node_run.status in {RunStatus.PAUSED, RunStatus.WAITING}
            and node_run.node_id in evidence
        ):
            node_runs[index] = transition_node_run(
                node_run,
                RunStatus.QUEUED,
                at=evidence[node_run.node_id],
            )
    return record.model_copy(
        update={
            "run": transition_run(record.run, RunStatus.QUEUED, at=max(evidence.values())),
            "node_runs": tuple(node_runs),
        }
    )


class CanonicalDurableRunStore:
    """Persist and assemble durable graph runs over `RunStore` + continuations."""

    def __init__(
        self,
        run_store: RunStore,
        continuations: GraphContinuationStore,
        *,
        terminal_settle_quiet_period: timedelta = TERMINAL_SETTLE_QUIET_PERIOD,
        events: RecoveryEventSink | None = None,
    ) -> None:
        self._run_store = run_store
        self._continuations = continuations
        self._terminal_quiet_period = terminal_settle_quiet_period
        self._events = events
        self._lock = asyncio.Lock()
        self._running_scan: ScanContinuation[RunCursor] = ScanContinuation()
        # Canonical PAUSED Runs are transient by construction, but a Run may
        # stay parked for a long time; the sweep pages past it like RUNNING.
        self._paused_scan: ScanContinuation[RunCursor] = ScanContinuation()
        self._continuation_scans: dict[RunStatus, ScanContinuation[RunCursor]] = {
            status: ScanContinuation() for status in RunStatus
        }
        # run_id -> (continuation version, when this instance first saw it
        # terminal over a RUNNING Run). See `_reconcile_terminal_graph`.
        self._terminal_first_seen: dict[str, tuple[int, datetime]] = {}

    async def create(self, record: DurableRunRecord) -> DurableRunRecord:
        if await self._run_store.get_run(record.run_id) is None:
            raise RunIntegrityError(
                f"Run {record.run_id!r} is not on the canonical spine; durable graph "
                "execution must obtain its Run from RunStore before checkpointing"
            )
        await self._continuations.create(
            state_epoch_appended(
                GraphContinuation.of(record),
                previous=None,
                graph_snapshot_hash=record.run.graph.content_hash,
            )
        )
        await mirror_lifecycle(record, run_store=self._run_store)
        return await self._require(record.run_id)

    async def get(self, run_id: str) -> DurableRunRecord | None:
        continuation = await self._continuations.get(run_id)
        if continuation is None:
            return None
        run = await self._run_store.get_run(run_id)
        if run is None:
            raise RunIntegrityError(
                f"graph continuation {run_id!r} has no canonical Run; "
                "run persistence was purged without reconciling Graph continuation state"
            )
        node_runs = await self._run_store.list_node_runs(run_id)
        attempts = await self._attempts_for(node_runs)
        return DurableRunRecord(
            run=run,
            graph_state=continuation.graph_state,
            node_runs=tuple(node_runs),
            attempts=attempts,
            traversal_checkpoints=continuation.traversal_checkpoints,
            traversal_commits=continuation.traversal_commits,
            resume_at=continuation.resume_at,
            version=continuation.version,
        )

    async def update(self, record: DurableRunRecord) -> DurableRunRecord:
        async with self._lock:
            await self._continuations.update(
                state_epoch_appended(
                    GraphContinuation.of(record),
                    previous=await self._continuations.get(record.run_id),
                    graph_snapshot_hash=record.run.graph.content_hash,
                )
            )
            await mirror_lifecycle(record, run_store=self._run_store)
            return await self._require(record.run_id)

    async def load_state(self, run_id: str, sequence: int) -> GraphStateLoad:
        """Read the durable Graph state at event position ``sequence`` (#1612).

        Observation only: no provider call, no tool dispatch, no lease claim,
        no store write. Deterministic -- the same persisted timeline yields the
        same result, and pruned or tampered evidence fails closed.
        """
        return await load_state(
            run_id=run_id,
            sequence=sequence,
            continuations=self._continuations,
            run_store=self._run_store,
        )

    async def state_timeline(self, run_id: str) -> tuple[GraphStateEpoch, ...]:
        """The recorded event positions of one Run, oldest first (#1615 read seam).

        Observation only, like :meth:`load_state`: no provider call, no tool
        dispatch, no lease claim, no store write. The epochs are the durable
        timeline the Design Studio time-travel surface keys its rows by; each
        position names the same state forever because unchanged content never
        extends an epoch. A Run the continuation store does not hold fails
        closed with :class:`UnknownGraphRunError` rather than an empty history
        that would read as "a Run with no events".
        """
        continuation = await self._continuations.get(run_id)
        if continuation is None:
            raise UnknownGraphRunError(f"no durable Graph continuation for run {run_id!r}")
        return continuation.state_timeline

    async def fork_from_state(
        self,
        run_id: str,
        sequence: int,
        reason: str,
        *,
        actor_principal_id: str | None = None,
    ) -> DurableRunRecord:
        """Fork a child Run from the state at event position ``sequence`` (#1612).

        The fork always creates a child Run -- never a new Attempt on the
        source, which is reserved for recovery and HITL resume -- and it never
        writes the source Run: its history, settled or live, stays exactly as
        it is. The child is admitted QUEUED with the fork fact in its
        provenance and a continuation whose first timeline epoch is the
        historical state, all before this call returns; the fork itself starts
        no work. New effects begin when the queued-graph consumer resumes the
        child through the ordinary durable executor, under the canonical
        Attempt/Invocation firewall.

        On PostgreSQL the child Run and its continuation commit together, so a
        crash cannot leave a partial child. Other stores discard the child when
        the continuation write fails. A child left QUEUED without a
        continuation is rebuilt from the parent timeline the fork fact names.
        """
        if not reason.strip():
            raise ValueError("a fork requires a non-blank reason")
        snapshot = await self.load_state(run_id, sequence)
        parent = await self._run_store.get_run(run_id)
        if parent is None:  # pragma: no cover - load_state already verified this
            raise UnknownGraphRunError(f"run {run_id!r} is not on the canonical spine")
        scores = await self._run_store.list_eval_scores(run_id)
        latest_eval = (
            {
                key: getattr(max(scores, key=lambda item: (item.scored_at, item.eval_id)), key)
                for key in ("goal_id", "goal_revision", "rubric_id", "rubric_revision")
            }
            if scores
            else None
        )
        from maistro.runs.sources import ADMISSION_SOURCE, DURABLE_GRAPH_FORK_SOURCE

        provenance = fork_provenance(
            parent=parent,
            source_sequence=snapshot.sequence,
            source_state_hash=snapshot.state_hash,
            reason=reason,
            latest_eval=latest_eval,
            forked_at=datetime.now(UTC),
        )
        provenance[ADMISSION_SOURCE] = DURABLE_GRAPH_FORK_SOURCE
        return await self._admit_forked_child(
            parent=parent,
            snapshot_state=snapshot.graph_state,
            provenance=provenance,
            actor_principal_id=actor_principal_id or parent.actor_principal_id,
        )

    async def _admit_forked_child(
        self,
        *,
        parent: Run,
        snapshot_state: Any,
        provenance: dict[str, Any],
        actor_principal_id: str | None,
    ) -> DurableRunRecord:
        """Write the child Run and its first continuation as one admission."""
        atomic = await self._admit_forked_child_atomically(
            parent=parent,
            snapshot_state=snapshot_state,
            provenance=provenance,
            actor_principal_id=actor_principal_id,
        )
        if atomic is not None:
            return atomic
        child = await self._run_store.create_run(
            parent.graph.materialize(),
            parent_run_id=parent.run_id,
            actor_principal_id=actor_principal_id,
            provenance=provenance,
            initial_status=RunStatus.QUEUED,
        )
        try:
            return await self.create(
                DurableRunRecord(
                    run=child,
                    graph_state=forked_child_state(snapshot_state, child_run_id=child.run_id),
                    version=1,
                )
            )
        except Exception:
            existing = await self.get(child.run_id)
            if existing is not None:
                return existing
            await self._discard_partial_fork(child.run_id)
            raise

    async def _admit_forked_child_atomically(
        self,
        *,
        parent: Run,
        snapshot_state: Any,
        provenance: dict[str, Any],
        actor_principal_id: str | None,
    ) -> DurableRunRecord | None:
        """Commit the child Run and continuation together when both stores share a pool."""
        prepare_run = getattr(self._run_store, "prepare_run", None)
        insert_prepared_run = getattr(self._run_store, "insert_prepared_run", None)
        create_on = getattr(self._continuations, "create_on", None)
        pool = getattr(self._run_store, "_pool", None)
        if (
            not callable(prepare_run)
            or not callable(insert_prepared_run)
            or not callable(create_on)
            or pool is None
            or pool is not getattr(self._continuations, "_pool", None)
        ):
            return None
        assert pool is not None
        prepare = cast(Callable[..., Awaitable[Run]], prepare_run)
        insert = cast(Callable[..., Awaitable[None]], insert_prepared_run)
        create = cast(Callable[..., Awaitable[object]], create_on)
        child = await prepare(
            parent.graph.materialize(),
            parent_run_id=parent.run_id,
            actor_principal_id=actor_principal_id,
            provenance=provenance,
            initial_status=RunStatus.QUEUED,
        )
        record = DurableRunRecord(
            run=child,
            graph_state=forked_child_state(snapshot_state, child_run_id=child.run_id),
            version=1,
        )
        continuation = state_epoch_appended(
            GraphContinuation.of(record),
            previous=None,
            graph_snapshot_hash=child.graph.content_hash,
        )
        async with pool.acquire() as conn, conn.transaction():
            await insert(conn, child)
            await create(conn, continuation)
        await mirror_lifecycle(record, run_store=self._run_store)
        return await self._require(child.run_id)

    async def _discard_partial_fork(self, run_id: str) -> None:
        """Remove a child whose continuation write failed, so the fork leaves nothing."""
        delete_continuation = getattr(self._continuations, "delete", None)
        if callable(delete_continuation):
            delete = cast(Callable[[str], Awaitable[object]], delete_continuation)
            await delete(run_id)
        try:
            await self._run_store.delete_run(run_id, force=True)
        except Exception:
            logger.exception("fork_partial_child_discard_failed", extra={"run_id": run_id})
            raise

    async def reconcile_run(self, run_id: str) -> bool:
        """Repair one known Run without depending on scan ordering."""
        return await self._reconcile_run(run_id, datetime.now(UTC))

    async def reconcile_persistence(
        self,
        *,
        limit: int = 100,
        now: datetime | None = None,
    ) -> int:
        """Boundedly repair cross-store crash residue and purge true orphans.

        ``now`` is the tick's evaluation time, so the time-dependent repairs
        (an elapsed resume claim, a quiet spine) agree with the due scan that
        follows them; it defaults to the wall clock.
        """
        if limit <= 0:
            return 0

        moment = now if now is not None else datetime.now(UTC)
        seen: set[str] = set()
        changed = await self._reconcile_running_page(limit, seen, moment)
        swept = len(seen)
        # Terminal settlement residue first, and from the side that shrinks. A
        # crash between the continuation write and the spine mirror leaves the
        # canonical Run PAUSED while its continuation is already CANCELLED or
        # TIMED_OUT. The per-status scan below reads a bounded prefix, and the
        # COMPLETED bucket in front of those statuses only ever grows, so such
        # residue behind a full prefix would never be reached.
        changed += await self._reconcile_paused_page(limit - (len(seen) - swept), seen, moment)
        for status in RunStatus:
            remaining = limit - (len(seen) - swept)
            if remaining <= 0:
                break
            # A repaired terminal Run leaves the RUNNING scan. A failed
            # Event append must still be retried even behind a terminal
            # prefix longer than one tick's budget.
            continuations = await fair_page_scan(
                fetch_page=partial(self._reconciliation_page, status),
                cursor_of=self._continuation_cursor,
                eligible=lambda row: row.run_id not in seen,
                limit=remaining,
                page_size=remaining,
                max_inspected=remaining,
                continuation=self._continuation_scans[status],
            )
            changed += await self._reconcile_unseen(
                (row.run_id for row in continuations), seen, moment
            )
        return changed

    @staticmethod
    def _continuation_cursor(continuation: GraphContinuation) -> RunCursor:
        created_at = cursor_time(continuation.created_at) if continuation.created_at else ""
        return created_at, continuation.run_id

    async def _reconciliation_page(
        self, status: RunStatus, cursor: RunCursor | None, size: int
    ) -> ScanPage[GraphContinuation, RunCursor]:
        # Legacy/orphan continuations can lack created_at. Such a row has no
        # portable keyset position (PostgreSQL cannot parse the empty sentinel).
        # It is reconciled/purged this tick; restart discovery rather than pass
        # a fabricated timestamp to the store on the following tick.
        after = cursor if cursor is not None and cursor[0] else None
        ids = await self._continuations.list_run_ids_by_status(status, limit=size, after=after)
        rows = [await self._continuations.get(run_id) for run_id in ids]
        present = [row for row in rows if row is not None]
        return ScanPage(
            items=present,
            resume_after=self._continuation_cursor(present[-1]) if present else cursor,
            inspected=len(ids),
            exhausted=len(ids) < size or any(row.created_at is None for row in present),
        )

    async def _reconcile_unseen(
        self, run_ids: Iterable[str], seen: set[str], moment: datetime
    ) -> int:
        """Reconcile each Run not already visited this tick; count the repairs."""
        changed = 0
        for run_id in run_ids:
            if run_id in seen:
                continue
            seen.add(run_id)
            if await self._reconcile_isolated(run_id, moment):
                changed += 1
        return changed

    async def _reconcile_running_page(self, limit: int, seen: set[str], moment: datetime) -> int:
        """Reconcile one cursor-advancing page of canonical RUNNING Runs.

        A crash between the continuation write and the spine mirror strands a
        RUNNING Run under a terminal or QUEUED continuation, neither of which
        the due index sees. The continuation-status buckets the loop below
        reads only grow, so the canonical RUNNING set -- transient by
        construction -- is where such a Run is reliably found. The cursor
        outlives the call, so non-Graph RUNNING Runs ahead of it are paged
        past on later ticks rather than re-read forever.
        """

        async def page(cursor: RunCursor | None, size: int) -> list[Run]:
            return await self._run_store.list_by_status(RunStatus.RUNNING, limit=size, after=cursor)

        runs = await fair_page_scan(
            fetch_page=page,
            cursor_of=run_cursor_key,
            eligible=lambda _run: True,
            limit=limit,
            page_size=limit,
            max_inspected=limit,
            continuation=self._running_scan,
        )
        return await self._reconcile_unseen((run.run_id for run in runs), seen, moment)

    async def _reconcile_paused_page(self, limit: int, seen: set[str], moment: datetime) -> int:
        """Reconcile one cursor-advancing page of canonical PAUSED Runs.

        A parked Run can outstay any single tick's budget, so a from-the-top
        scan would re-offer the same prefix every tick and starve the
        continuation-status buckets behind it -- the failed-Event retry
        discovery the loop after this one exists for. The cursor outlives the
        call, so persistent parked Runs rotate their turn with everything
        else, exactly like the RUNNING page above.
        """

        async def page(cursor: RunCursor | None, size: int) -> list[Run]:
            return await self._run_store.list_by_status(RunStatus.PAUSED, limit=size, after=cursor)

        paused = await fair_page_scan(
            fetch_page=page,
            cursor_of=run_cursor_key,
            eligible=lambda _run: True,
            limit=limit,
            page_size=limit,
            max_inspected=limit,
            continuation=self._paused_scan,
        )
        return await self._reconcile_unseen((run.run_id for run in paused), seen, moment)

    async def _reconcile_isolated(self, run_id: str, moment: datetime) -> bool:
        """Reconcile one Run without letting its lifecycle refusal stop the sweep.

        The sweep runs at the head of every due and queued tick, so a refusal
        raised by one Run's repair would otherwise abort recovery for all of
        them on every tick. Store failures still propagate (#1143).
        """
        try:
            return await self._reconcile_run(run_id, moment)
        except InvalidLifecycleTransition as exc:
            logger.warning("cannot reconcile Graph Run %s: %s", run_id, exc)
            return False

    async def _reconcile_run(self, run_id: str, moment: datetime) -> bool:
        """Repair one run's cross-store residue; report whether state changed."""
        continuation = await self._continuations.get(run_id)
        if continuation is None:
            return False
        canonical = await self._run_store.get_run(run_id)
        if canonical is None:
            # No canonical Run means a true orphan: purge the continuation.
            # Logged rather than deleted silently, because a Run purge that
            # outran this reconciliation must remain inspectable evidence
            # (#62), not a continuation that quietly stopped existing.
            logger.warning(
                "purging orphaned Graph continuation %s (status=%s version=%d): "
                "its canonical Run was purged or never persisted",
                run_id,
                continuation.status.value,
                continuation.version,
            )
            return await self._continuations.delete(run_id)
        await self._announce_terminal_recovery(continuation, canonical)
        if await self._reconcile_terminal_spine(continuation, canonical):
            return True
        if await self._reconcile_answered_hitl(continuation, canonical):
            return True
        if await self._reconcile_terminal_hitl(continuation, canonical):
            return True
        if await self._reconcile_terminal_graph(continuation, canonical, moment):
            return True
        if await self._reconcile_stalled_active_frontier(continuation, canonical, moment):
            return True
        if await self._reconcile_unstarted_claim(continuation, canonical, moment):
            return True
        return await self._reconcile_parked_graph(continuation, canonical)

    async def _reconcile_terminal_spine(
        self,
        continuation: GraphContinuation,
        canonical: Run,
    ) -> bool:
        """Repair a stale continuation projection from settled canonical history.

        A terminal Run is the lifecycle authority. Its continuation cannot
        remain recovery-visible and thereby offer already-settled traversal to
        a later resume or due scan. This changes only the continuation lookup
        projection; its graph history remains intact. Optimistic concurrency
        lets a concurrent writer win, after which the next tick rereads the
        actual canonical terminal state.
        """
        if canonical.status not in TERMINAL_RUN_STATUSES or continuation.status is canonical.status:
            return False
        repaired = continuation.model_copy(
            update={"status": canonical.status, "version": continuation.version + 1}
        )
        try:
            await self._continuations.update(repaired)
        except ValueError:
            return False
        return True

    async def _reconcile_parked_graph(
        self, continuation: GraphContinuation, canonical: Run
    ) -> bool:
        """Mirror a durable park, excluding a claim's pre-activation projection."""
        if canonical.status is not RunStatus.RUNNING or continuation.status not in {
            RunStatus.WAITING,
            RunStatus.PAUSED,
        }:
            return False
        # A claim retains the prior WAITING index until the owner's next
        # checkpoint. Real parking clears its marker. Even after expiry this
        # is a claim projection, so leave takeover to the due scan rather
        # than moving the canonical lifecycle backwards under a walker.
        if (
            continuation.resume_at is not None
            and continuation.graph_state.metadata.get(RECOVERY_CLAIM_UNTIL_KEY)
            == continuation.resume_at.isoformat()
        ):
            return False
        await self._run_store.transition_run(continuation.run_id, continuation.status)
        return True

    async def _reconcile_answered_hitl(
        self,
        continuation: GraphContinuation,
        canonical: Run,
    ) -> bool:
        """Repair an answer accepted between continuation and spine writes.

        Both parked shapes are covered: a human answer strands the canonical
        Run ``PAUSED``, and an external result (harness or remote completion
        recorded through the same answer evidence) strands it ``WAITING``.
        Answer evidence only exists after an accepted answer, and an accepted
        answer is what advanced the continuation to QUEUED -- the due index
        never lists QUEUED continuations and the queued tick pages the spine,
        so no live claim or walker can hold the Run in this state.
        """
        if continuation.status is not RunStatus.QUEUED or canonical.status not in {
            RunStatus.PAUSED,
            RunStatus.WAITING,
        }:
            return False
        evidence = _answered_hitl_evidence(continuation)
        if not evidence:
            return False
        record = await self.get(continuation.run_id)
        if record is None:
            return False
        repaired = _requeue_answered_nodes(record, evidence)
        if repaired is None:
            return False
        await mirror_lifecycle(repaired, run_store=self._run_store)
        return True

    async def _reconcile_terminal_hitl(
        self,
        continuation: GraphContinuation,
        canonical: Run,
    ) -> bool:
        """Finish a HITL lifecycle mirror interrupted after graph persistence.

        The continuation is written before the canonical spine so a crash
        leaves durable settlement evidence rather than an answerable pause.
        Rebuild the intended NodeRun projection from that evidence and let the
        normal lifecycle mirror walk the remaining canonical transitions.
        """
        target = continuation.status
        if target not in {RunStatus.CANCELLED, RunStatus.TIMED_OUT}:
            return False
        if canonical.status in TERMINAL_RUN_STATUSES:
            return False
        evidence = _terminal_hitl_evidence(continuation, target)
        if evidence is None:
            return False
        node_id, node_run_id, moment, reason = evidence

        record = await self.get(continuation.run_id)
        if record is None:
            return False
        if not self._has_terminal_hitl_node(record, node_id, node_run_id):
            logger.warning(
                "cannot reconcile terminal HITL continuation %s: node run %s is missing",
                continuation.run_id,
                node_run_id,
            )
            return False
        node_runs = _terminal_hitl_node_runs(
            record.node_runs,
            node_run_id=node_run_id,
            target=target,
            moment=moment,
            reason=reason,
        )
        if node_runs is None:
            logger.warning(
                "cannot reconcile terminal HITL continuation %s: node run %s disagrees",
                continuation.run_id,
                node_run_id,
            )
            return False

        desired_run = transition_run(record.run, target, at=moment, error=reason)
        desired = record.model_copy(update={"run": desired_run, "node_runs": node_runs})
        return await self._repair_terminal_checkpoint(
            desired, continuation, canonical, "terminal_hitl"
        )

    async def _reconcile_terminal_graph(
        self,
        continuation: GraphContinuation,
        canonical: Run,
        moment: datetime,
    ) -> bool:
        """Settle a Run whose Graph continuation was persisted terminal first.

        The terminal record itself was lost with the crash; what survives is
        its status and whatever NodeRun evidence was mirrored before it. Only
        a COMPLETED result is re-derived from that evidence: `_mark_completed`
        is the one path that completes a Run, and it derives the result the
        same way. A FAILED or CANCELLED Run may have been terminalized for a
        Run-level cause (a halt, an exhausted step budget, a cancellation)
        that was written only on the Run, while its open NodeRuns got cascade
        errors -- and `mirror_lifecycle` writes those NodeRuns before the Run.
        So its error says the original was not persisted rather than passing
        a NodeRun's error off as the Run's. Open NodeRuns are settled by the
        spine's own terminal cascade.
        """
        target = continuation.status
        run_id = canonical.run_id
        if target not in _GRAPH_TERMINAL_STATUSES or canonical.status is not RunStatus.RUNNING:
            self._terminal_first_seen.pop(run_id, None)
            return False
        if target is RunStatus.CANCELLED and _matching_hitl_settlement(continuation, target):
            return False
        record = await self.get(run_id)
        if record is None or not self._spine_is_quiet(record, moment):
            return False
        if not self._continuation_ahead_of_spine(
            record, continuation
        ) and not self._terminal_long_observed(continuation, moment):
            return False
        if target is RunStatus.COMPLETED:
            result, error = terminal_run_payload(record.node_runs, target)
        else:
            result = None
            error = (
                f"Graph continuation settled {target.value} before canonical settlement; "
                "original error not persisted"
            )
        desired_run = transition_run(record.run, target, result=result, error=error)
        desired = record.model_copy(update={"run": desired_run})
        settled = await self._repair_terminal_checkpoint(
            desired, continuation, canonical, "terminal_graph"
        )
        self._terminal_first_seen.pop(run_id, None)
        return settled

    async def _repair_terminal_checkpoint(
        self,
        desired: DurableRunRecord,
        continuation: GraphContinuation,
        canonical: Run,
        disposition: str,
    ) -> bool:
        """Share the intent -> lifecycle commit -> publish protocol for both mirrors."""
        if not await self._prepare_terminal_recovery(continuation, canonical, disposition):
            return False
        settled = await self._mirror_terminal_hitl(
            desired, continuation.run_id, continuation.status
        )
        await self._announce_repaired_run(continuation.run_id)
        return settled

    async def _prepare_terminal_recovery(
        self, continuation: GraphContinuation, canonical: Run, disposition: str
    ) -> bool:
        """Persist publication intent before repairing the spine (ADR-7248).

        The continuation already owns the durable terminal evidence. Keep the
        intent beside it, not in a competing lifecycle/event store. Replay
        verifies canonical settlement before emitting; the canonical sink's
        stable event identity deduplicates a crash after append. No sink keeps
        the historical recovery behavior and writes no publication metadata.
        """
        if self._events is None:
            return True
        metadata = dict(continuation.graph_state.metadata)
        if "terminal_recovery_event" in metadata:
            return True
        metadata["terminal_recovery_event"] = {
            "status": continuation.status.value,
            "disposition": f"graph_{disposition}:v{continuation.version}",
        }
        prepared = continuation.model_copy(
            update={
                "graph_state": _replace_state(continuation.graph_state, metadata=metadata),
                "version": continuation.version + 1,
            }
        )
        try:
            await self._continuations.update(
                state_epoch_appended(
                    prepared,
                    previous=continuation,
                    graph_snapshot_hash=canonical.graph.content_hash,
                )
            )
        except ValueError:
            # A concurrent checkpoint owns the newer version; reread next tick.
            return False
        return True

    async def _announce_repaired_run(self, run_id: str) -> None:
        continuation = await self._continuations.get(run_id)
        canonical = await self._run_store.get_run(run_id)
        if continuation is not None and canonical is not None:
            await self._announce_terminal_recovery(continuation, canonical)

    async def _announce_terminal_recovery(
        self, continuation: GraphContinuation, canonical: Run
    ) -> None:
        intent = continuation.graph_state.metadata.get("terminal_recovery_event")
        if self._events is None or not isinstance(intent, Mapping):
            return
        if (
            canonical.status not in TERMINAL_RUN_STATUSES
            or intent.get("status") != canonical.status.value
        ):
            return
        disposition = intent.get("disposition")
        if not isinstance(disposition, str):
            return
        # This is a Run/checkpoint repair, not a physical Attempt disposition.
        # Empty optional correlation fields are honest: no synthetic identities.
        await self._events.emit(
            RecoveryDispositionEvent(
                run_id=canonical.run_id,
                node_run_id="",
                attempt_id="",
                attempt_status="",
                node_run_status="",
                cancellation_cause="",
                disposition=disposition,
                error=None,
                source="maistro.graph.durable_runs.canonical_store",
            )
        )

    @staticmethod
    def _continuation_ahead_of_spine(
        record: DurableRunRecord,
        continuation: GraphContinuation,
    ) -> bool:
        """Whether the continuation settled while open NodeRuns remain on the spine."""
        if continuation.status not in _GRAPH_TERMINAL_STATUSES:
            return False
        if record.run.status in TERMINAL_RUN_STATUSES:
            return False
        return any(node_run.status not in TERMINAL_RUN_STATUSES for node_run in record.node_runs)

    async def _reconcile_stalled_active_frontier(
        self,
        continuation: GraphContinuation,
        canonical: Run,
        moment: datetime,
    ) -> bool:
        """Re-queue graph work after a frontier NodeRun landed without its checkpoint."""
        if (
            continuation.status is not RunStatus.RUNNING
            or canonical.status is not RunStatus.RUNNING
        ):
            return False
        if continuation.resume_at is not None:
            return False
        record = await self.get(continuation.run_id)
        if record is None or not self._has_stalled_active_frontier(record, moment):
            return False
        visible = continuation.model_copy(
            update={"resume_at": moment, "version": continuation.version + 1}
        )
        try:
            await self._continuations.update(visible)
        except ValueError:
            return False
        return True

    def _has_stalled_active_frontier(self, record: DurableRunRecord, moment: datetime) -> bool:
        """Whether active NodeRuns exist with no live Attempt holding them.

        An empty active frontier is not by itself evidence of a stall: a live
        walker that has committed its final empty-frontier checkpoint sits in
        exactly this state while it writes its terminal Run checkpoint (#1861).
        Claiming that continuation would advance the version under the walker
        and kill its final checkpoint with a version regression, so the empty
        frontier is claimed only once the spine has been quiet for the
        terminal-settle period -- the same span past which no live walker is
        assumed anywhere else in this store. A walker that really died in that
        window is recovered on the first tick after the period; a live one
        never spends that long between two adjacent writes.
        """
        active_node_runs = [
            node_run
            for node_run in record.node_runs
            if node_run.status in {RunStatus.CREATED, RunStatus.QUEUED, RunStatus.RUNNING}
        ]
        if not active_node_runs:
            return self._spine_is_quiet(record, moment)
        for node_run in active_node_runs:
            attempts = [
                attempt
                for attempt in record.attempts
                if attempt.node_run_id == node_run.node_run_id
            ]
            if not attempts:
                return True
            if has_live_execution_lease(attempts, moment):
                return False
        return True

    def _terminal_long_observed(self, continuation: GraphContinuation, moment: datetime) -> bool:
        """Whether this terminal continuation version has been seen for the quiet period.

        The continuation carries no write time, and the spine's timestamps can
        be older than the quiet period for a walker that has only just written
        it -- a node that ran past the period and then raised leaves nothing on
        the spine newer than its Attempt's start. The first sighting of a
        version is no earlier than its write, so a version seen unchanged for
        the whole period has outlived any walker between that write and its
        mirror. A restarted replica waits the period again; that only delays.
        """
        run_id = continuation.run_id
        seen = self._terminal_first_seen.get(run_id)
        if seen is None or seen[0] != continuation.version:
            seen = (continuation.version, moment)
            self._terminal_first_seen[run_id] = seen
        return moment - seen[1] >= self._terminal_quiet_period

    def _spine_is_quiet(self, record: DurableRunRecord, moment: datetime) -> bool:
        """Whether nothing on the Run's spine moved within the quiet period.

        A walker writes its terminal continuation and mirrors it moments
        later; settling in between would overwrite the error it is about to
        mirror and cascade the NodeRun it is about to fail.
        """
        moments = [record.run.updated_at]
        moments.extend(node_run.updated_at for node_run in record.node_runs)
        moments.extend(
            attempt.finished_at or attempt.started_at or attempt.created_at
            for attempt in record.attempts
        )
        return moment - max(moments) >= self._terminal_quiet_period

    async def _reconcile_unstarted_claim(
        self,
        continuation: GraphContinuation,
        canonical: Run,
        moment: datetime,
    ) -> bool:
        """Make an expired resume claim visible to the due index again.

        The resume claim is checkpointed while the continuation still reads
        QUEUED, and only then is the spine stepped to RUNNING. A crash between
        the two leaves a claim the due index never lists, because it excludes
        QUEUED continuations. Once the claim has elapsed no walker holds it,
        so the continuation is rewritten to mirror RUNNING under the same
        claim, and the next due tick resumes it. A live claim is left alone.
        """
        if continuation.status is not RunStatus.QUEUED or canonical.status is not RunStatus.RUNNING:
            return False
        if continuation.resume_at is None or continuation.resume_at > moment:
            return False
        visible = continuation.model_copy(
            update={"status": RunStatus.RUNNING, "version": continuation.version + 1}
        )
        try:
            await self._continuations.update(visible)
        except ValueError:
            # Another writer advanced the continuation first; it owns the Run.
            return False
        return True

    @staticmethod
    def _has_terminal_hitl_node(
        record: DurableRunRecord,
        node_id: str,
        node_run_id: str,
    ) -> bool:
        return any(
            node.node_run_id == node_run_id and node.node_id == node_id for node in record.node_runs
        )

    async def _mirror_terminal_hitl(
        self,
        desired: DurableRunRecord,
        run_id: str,
        target: RunStatus,
    ) -> bool:
        try:
            await mirror_lifecycle(desired, run_store=self._run_store)
        except InvalidLifecycleTransition:
            # Two ticks can both pass the non-terminal check above; the one
            # that mirrors second finds the Run already at `target` and its
            # terminal hop refused. That is the same repair, already done.
            current = await self._run_store.get_run(run_id)
            if current is not None and current.status is target:
                return False
            raise
        return True

    async def list_by_status(
        self,
        status: RunStatus,
        *,
        limit: int = 100,
        project_id: str | None = None,
        workspace_id: str | None = None,
        after: tuple[str, str] | None = None,
    ) -> list[DurableRunRecord]:
        if workspace_id is None:
            run_ids = await self._continuations.list_run_ids_by_status(
                status,
                limit=limit,
                project_id=project_id,
                after=after,
            )
        else:
            # Continuations carry project scope, while Workspace scope belongs
            # to the canonical Run. Query the spine first so the page limit is
            # applied after the caller's Workspace boundary, not before it.
            runs = await self._run_store.list_by_status(
                status,
                limit=limit,
                project_id=project_id,
                workspace_id=workspace_id,
                after=after,
            )
            run_ids = [run.run_id for run in runs]
        records = await self._assemble_all(run_ids)
        return [record for record in records if record.run.status is status]

    async def scan_status_page(
        self,
        status: RunStatus,
        *,
        limit: int = 100,
        after: tuple[str, str] | None = None,
    ) -> ScanPage[DurableRunRecord, tuple[str, str]]:
        """Page status discovery from the authoritative spine, not its projection.

        A continuation-status index may still hold an old row after a crash.
        Reading canonical Run positions first keeps that stale row from hiding
        later work when assembly yields nothing eligible.
        """
        if limit <= 0:
            return ScanPage(items=[], resume_after=after, inspected=0)
        runs = await self._run_store.list_by_status(status, limit=limit, after=after)
        records = await self._assemble_all([run.run_id for run in runs])
        return ScanPage(
            items=[record for record in records if record.run.status is status],
            resume_after=run_cursor_key(runs[-1]) if runs else after,
            inspected=len(runs),
            exhausted=not runs,
        )

    async def list_hitl_paused(
        self,
        *,
        limit: int = 100,
        project_id: str | None = None,
        workspace_id: str | None = None,
        after: tuple[str, str] | None = None,
        max_inspected: int = DEFAULT_MAX_INSPECTED,
    ) -> ScanPage[DurableRunRecord, tuple[str, str]]:
        """Paused Runs holding a human pause, oldest-created-first (#1109).

        Pages the pause-kind projection so human eligibility is decided before
        the limit: a prefix of machine-only PAUSED Runs, however long, costs
        this query nothing. The index is a projection, so each candidate is
        still revalidated below against the assembled canonical record — a
        stale row whose Run has moved on contributes no item and costs only
        its place in the page.

        ``workspace_id`` is canonical Run scope (#1240). The continuation
        index cannot carry it, so — like staleness — it filters the read
        after assembly, which is why this returns a :class:`ScanPage` and
        keeps walking index pages past the rows it drops, up to
        ``max_inspected``: a page that assembles to nothing eligible is
        progress through the projection, not the end of it, and ``exhausted``
        is set only when the projection itself ran out. A Workspace-wide walk
        (no ``project_id``) over a large multi-tenant store can still spend
        ``max_inspected`` on foreign rows before reaching its own — callers
        should pass ``project_id`` (a Project belongs to exactly one
        Workspace) so the keyset itself runs over eligible rows only.
        """
        if limit <= 0 or max_inspected <= 0:
            return ScanPage(items=[], resume_after=after, inspected=0)
        items: list[DurableRunRecord] = []
        cursor = after
        inspected = 0
        while len(items) < limit and inspected < max_inspected:
            # Minimum rows per projection read, so a small item target does
            # not force one round trip per ineligible row.
            requested = min(
                max(limit, DEFAULT_PAGE_SIZE),
                max_inspected - inspected,
            )
            run_ids = await self._continuations.list_hitl_paused_run_ids(
                limit=requested,
                project_id=project_id,
                after=cursor,
            )
            if not run_ids:
                return ScanPage(
                    items=items,
                    resume_after=cursor,
                    inspected=inspected,
                    exhausted=True,
                )
            for run_id in run_ids:
                inspected += 1
                candidate = await self._hitl_paused_candidate(run_id, workspace_id)
                if candidate is None:
                    # Deleted between the index read and this read: there is
                    # no row left to page past, the same disposition
                    # `scan_due_page` gives its own vanished candidates.
                    continue
                cursor, record = candidate
                if record is None:
                    continue
                items.append(record)
                if len(items) >= limit:
                    break
        return ScanPage(items=items, resume_after=cursor, inspected=inspected)

    async def _hitl_paused_candidate(
        self,
        run_id: str,
        workspace_id: str | None,
    ) -> tuple[tuple[str, str], DurableRunRecord | None] | None:
        """One projection row's keyset position, and its record if eligible.

        The record is not ``None`` only when the assembled canonical Run
        still agrees with the projection: PAUSED, carrying a human pause,
        and inside the caller's Workspace when one is given (#1109, #1240).
        ``None`` means the row contributes no position: its Run was deleted
        between the index read and this read, the same disposition
        ``scan_due_page`` gives its own vanished candidates.
        """
        record = await self.get(run_id)
        if record is None:
            return None
        position = (cursor_time(record.run.created_at), record.run_id)
        if (
            record.run.status is RunStatus.PAUSED
            and record_has_hitl_pause(record)
            and (workspace_id is None or record.run.workspace_id == workspace_id)
        ):
            return position, record
        return position, None

    async def list_due(
        self,
        *,
        now: datetime,
        limit: int = 100,
        after: tuple[str, str] | None = None,
    ) -> list[DurableRunRecord]:
        run_ids = await self._continuations.list_due_run_ids(now=now, limit=limit, after=after)
        records = await self._assemble_all(run_ids)
        return [
            record
            for record in records
            if record.run.status in _RECOVERY_VISIBLE_STATUSES
            and record.resume_at is not None
            and record.resume_at <= now
        ][:limit]

    async def scan_due_page(
        self,
        *,
        now: datetime,
        limit: int = 100,
        after: tuple[str, str] | None = None,
        max_inspected: int = DEFAULT_MAX_INSPECTED,
    ) -> ScanPage[DurableRunRecord, tuple[str, str]]:
        """Page the due index, reporting progress apart from what is due.

        ``list_due`` cannot answer a fair scan honestly. It reads a page of
        due-index ids, assembles them, and drops the ones whose canonical Run
        has since gone terminal -- so a page of stale ids comes back empty
        while having moved through the index, and an empty list is also what
        the end of the index looks like. A scan that reads the two as the same
        thing resets to the top on every tick and never gets past a stale
        prefix longer than one page (the starvation #1098/#1127 describe,
        one layer down from where they describe it).

        This returns both facts. It keeps walking index pages past ids that
        assemble into Runs no longer due, up to ``max_inspected`` rows, and
        reports where it got to whether or not anything was eligible.
        ``exhausted`` is set only when the index itself ran out, which is the
        one case where restarting from the top is right.
        """
        if limit <= 0 or max_inspected <= 0:
            return ScanPage(items=[], resume_after=after, inspected=0)

        due: list[DurableRunRecord] = []
        cursor = after
        inspected = 0
        while len(due) < limit and inspected < max_inspected:
            run_ids = await self._continuations.list_due_run_ids(
                now=now, limit=min(limit, max_inspected - inspected), after=cursor
            )
            if not run_ids:
                return ScanPage(items=due, resume_after=cursor, inspected=inspected, exhausted=True)
            for run_id in run_ids:
                inspected += 1
                candidate = await self._due_candidate(run_id, now)
                if candidate is None:
                    continue
                cursor, record = candidate
                if record is not None:
                    due.append(record)
                    if len(due) >= limit:
                        break
        return ScanPage(items=due, resume_after=cursor, inspected=inspected)

    async def _due_candidate(
        self, run_id: str, now: datetime
    ) -> tuple[tuple[str, str], DurableRunRecord | None] | None:
        """One index row's keyset position, and its record if it is still due.

        ``None`` means the row contributes no position: its continuation was
        deleted between the index read and this read, so there is no row left
        to page past. The rows after it in the same page still place the walk,
        so this costs position only when such a row is last in its page, and
        only until the next tick re-reads it.
        """
        record = await self.get(run_id)
        if record is None or record.resume_at is None:
            return None
        position = (cursor_time(record.resume_at), record.run_id)
        if record.run.status in _RECOVERY_VISIBLE_STATUSES and record.resume_at <= now:
            return position, record
        return position, None

    async def list_hitl_due(
        self,
        *,
        authorization: HitlAuthorization,
        now: datetime,
        limit: int = 100,
    ) -> list[DurableRunRecord]:
        """Elapsed human pauses the canonical Run agrees are paused.

        The deadline index is a continuation projection; the canonical Run is
        the authority. A continuation parked PAUSED before its Run was mirrored
        (a crash between the two writes) sits at the head of the index with a
        due deadline and is disqualified here on every tick -- so it is
        repaired in place through the same reconciliation the startup sweep
        runs, and the page is widened past any candidate that still does not
        qualify, rather than re-reading one permanent prefix forever.
        """
        require_hitl_authorization(authorization)
        if limit <= 0:
            return []
        requested = limit
        due: list[DurableRunRecord] = []
        for _ in range(_CANDIDATE_PAGES):
            run_ids = await self._continuations.list_hitl_due_run_ids(now=now, limit=requested)
            due = []
            for record in await self._assemble_all(run_ids):
                workspace_id = record.run.workspace_id
                if workspace_id not in authorization.workspace_ids:
                    continue
                if not await authorization.permits(
                    workspace_id,
                    consume_evidence=False,
                ):
                    continue
                candidate = await self._reconcile_hitl_due_candidate(record, now)
                if candidate is not None:
                    due.append(candidate)
            if len(due) >= limit or len(run_ids) < requested:
                break
            requested *= 2
        return due[:limit]

    async def _reconcile_hitl_due_candidate(
        self,
        record: DurableRunRecord,
        now: datetime,
    ) -> DurableRunRecord | None:
        if record.run.status is not RunStatus.PAUSED:
            repaired = await self._reconcile_run(record.run_id, now)
            if repaired:
                refreshed = await self.get(record.run_id)
                if refreshed is not None:
                    record = refreshed
        if record.run.status is not RunStatus.PAUSED:
            return None
        deadline = earliest_hitl_deadline(record)
        if deadline is None or deadline > now:
            return None
        return record

    async def list_for_project(
        self,
        project_id: str,
        *,
        limit: int = 25,
    ) -> list[DurableRunRecord]:
        run_ids = await self._continuations.list_run_ids_for_project(
            project_id,
            limit=limit,
        )
        return await self._assemble_all(run_ids)

    async def submit_hitl_answer(
        self,
        run_id: str,
        node_id: str,
        answer: dict[str, Any],
        *,
        authorization: HitlAuthorization,
        at: datetime | None = None,
        workspace_id: str | None = None,
    ) -> DurableRunRecord:
        """Persist an answer and queue only valid verdicts for resume.

        The rule stays where it already was: `answer_record` decides which
        paused NodeRun the answer belongs to, what the remaining pause
        metadata is, and when the Run becomes runnable again. Only where the
        result lands has changed.
        """
        return await self._mutate_hitl(
            run_id,
            lambda current: answer_record(current, node_id, answer, at=at),
            workspace_id=workspace_id,
            authorization=authorization,
        )

    async def submit_external_result(
        self,
        run_id: str,
        node_id: str,
        result: dict[str, Any],
        *,
        at: datetime | None = None,
    ) -> DurableRunRecord:
        """Persist a remote/harness completion and queue the parent Graph."""
        async with self._lock:
            current = await self.get(run_id)
            if current is None:
                raise KeyError(f"no such run: {run_id!r}")
            updated = external_result_record(current, node_id, result, at=at)
            if updated.version == current.version:
                return current
            await self._continuations.update(
                state_epoch_appended(
                    GraphContinuation.of(updated),
                    previous=await self._continuations.get(run_id),
                    graph_snapshot_hash=updated.run.graph.content_hash,
                )
            )
            await mirror_lifecycle(updated, run_store=self._run_store)
            return await self._require(run_id)

    async def timeout_hitl(
        self,
        run_id: str,
        node_id: str,
        *,
        authorization: HitlAuthorization,
        at: datetime | None = None,
        workspace_id: str | None = None,
    ) -> DurableRunRecord:
        """Persist an elapsed HITL deadline and mirror its terminal lifecycle."""
        return await self._mutate_hitl(
            run_id,
            lambda current: settle_hitl_record(current, node_id, "timed_out", at=at),
            workspace_id=workspace_id,
            authorization=authorization,
        )

    async def cancel_hitl(
        self,
        run_id: str,
        node_id: str,
        *,
        authorization: HitlAuthorization,
        at: datetime | None = None,
        workspace_id: str | None = None,
    ) -> DurableRunRecord:
        """Persist explicit HITL cancellation and mirror its terminal lifecycle."""
        return await self._mutate_hitl(
            run_id,
            lambda current: settle_hitl_record(current, node_id, "cancelled", at=at),
            workspace_id=workspace_id,
            authorization=authorization,
        )

    async def park_hitl(
        self,
        run_id: str,
        node_id: str,
        *,
        authorization: HitlAuthorization,
        at: datetime | None = None,
        workspace_id: str | None = None,
        note: str = "",
    ) -> DurableRunRecord:
        """Record a park decision on a waiting fence; the Run stays waiting."""
        return await self._mutate_hitl(
            run_id,
            lambda current: park_record(
                current,
                node_id,
                decided_by=authorization.effective_principal,
                note=note,
                at=at,
            ),
            workspace_id=workspace_id,
            authorization=authorization,
        )

    async def reassign_hitl(
        self,
        run_id: str,
        node_id: str,
        *,
        reviewer_id: str,
        authorization: HitlAuthorization,
        at: datetime | None = None,
        workspace_id: str | None = None,
    ) -> DurableRunRecord:
        """Rebind a live human pause to a new reviewer; stale binding revoked."""
        return await self._mutate_hitl(
            run_id,
            lambda current: reassign_hitl_record(
                current,
                node_id,
                reviewer_id=reviewer_id,
                decided_by=authorization.effective_principal,
                at=at,
            ),
            workspace_id=workspace_id,
            authorization=authorization,
        )

    async def redirect_hitl(
        self,
        run_id: str,
        node_id: str,
        *,
        target: str,
        authorization: HitlAuthorization,
        at: datetime | None = None,
        workspace_id: str | None = None,
        new_goal_revision: int | None = None,
        new_rubric_revision: int | None = None,
        new_brief_version: int | None = None,
    ) -> DurableRunRecord:
        """Record a targeted redirect and resolve the waiting fence toward it."""
        return await self._mutate_hitl(
            run_id,
            lambda current: redirect_record(
                current,
                node_id,
                target=FenceRedirectTarget(target),
                decided_by=authorization.effective_principal,
                new_goal_revision=new_goal_revision,
                new_rubric_revision=new_rubric_revision,
                new_brief_version=new_brief_version,
                at=at,
            ),
            workspace_id=workspace_id,
            authorization=authorization,
        )

    async def accept_hitl(
        self,
        run_id: str,
        node_id: str,
        *,
        gate_passed: bool,
        authorization: HitlAuthorization,
        at: datetime | None = None,
        workspace_id: str | None = None,
        failing_dimensions: tuple[str, ...] = (),
        rationale: str = "",
    ) -> DurableRunRecord:
        """Record an accept; a failing gate carries recorded rationale."""
        return await self._mutate_hitl(
            run_id,
            lambda current: accept_record(
                current,
                node_id,
                decided_by=authorization.effective_principal,
                gate_passed=gate_passed,
                failing_dimensions=failing_dimensions,
                rationale=rationale,
                at=at,
            ),
            workspace_id=workspace_id,
            authorization=authorization,
        )

    async def _mutate_hitl(
        self,
        run_id: str,
        mutate: Callable[[DurableRunRecord], DurableRunRecord],
        authorization: HitlAuthorization,
        workspace_id: str | None = None,
    ) -> DurableRunRecord:
        require_hitl_authorization(authorization)
        async with authorization.hold_membership_mutation(), self._lock:
            current = await self.get(run_id)
            if current is None:
                raise KeyError(f"no such run: {run_id!r}")
            if workspace_id is not None and current.run.workspace_id != workspace_id:
                raise KeyError(f"run {run_id!r} is outside the requested Workspace")
            if not await authorization.permits(
                current.run.workspace_id,
                consume_evidence=True,
            ):
                raise KeyError(f"run {run_id!r} is outside the authorized Workspace")
            updated = mutate(current)
            await self._continuations.update(
                state_epoch_appended(
                    GraphContinuation.of(updated),
                    previous=await self._continuations.get(run_id),
                    graph_snapshot_hash=updated.run.graph.content_hash,
                )
            )
            await mirror_lifecycle(updated, run_store=self._run_store)
            return await self._require(run_id)

    async def _attempts_for(self, node_runs: list[NodeRun]) -> tuple[Attempt, ...]:
        attempts: list[Attempt] = []
        for node_run in node_runs:
            attempts.extend(await self._run_store.list_attempts(node_run.node_run_id))
        return tuple(attempts)

    async def _assemble_all(self, run_ids: list[str]) -> list[DurableRunRecord]:
        records = [await self.get(run_id) for run_id in run_ids]
        return [record for record in records if record is not None]

    async def _require(self, run_id: str) -> DurableRunRecord:
        record = await self.get(run_id)
        if record is None:
            raise KeyError(f"no such run: {run_id!r}")
        return record


__all__ = ["CanonicalDurableRunStore"]
