"""Canonical durable Graph execution through physical Attempts.

Traversal semantics stay in :mod:`maistro.graph.durable_runs.executor`. This
module owns the execution firewall: every frontier NodeRun is physically
executed by ``AttemptExecutionService -> ExecutionRuntime`` before the proven
Graph folding/routing helpers advance logical state.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

from maistro.capabilities.invocation import bind_logical_effect_scope
from maistro.graph.definitions import Graph
from maistro.graph.execution_state import GraphExecutionState
from maistro.graph.nodes.base import (
    PAUSE_RESUME_CONDITIONS,
    RESUME_ON_ANSWER,
    RESUME_ON_ELAPSED,
    NodeContext,
    NodeResult,
    ReplaySemantics,
)
from maistro.graph.policies import declared_dag_max_cycles, declared_node_timeout_s
from maistro.observability.correlation import bind_execution_context
from maistro.runs.execution import AttemptExecutionService, ExecutionLeaseLapsed
from maistro.runs.lifecycle import (
    ORPHANED_ATTEMPT_ERROR,
    lease_is_expired,
    transition_path,
    transition_run,
)
from maistro.runs.model import Attempt, AttemptStatus, NodeRun, Run, RunStatus
from maistro.runs.reconciliation import AttemptLifecycleReconciler, CancellationCause
from maistro.runs.recovery_events import RecoveryDispositionEvent, RecoveryEventSink
from maistro.runs.store import RunIntegrityError, RunStore
from maistro.runtime import (
    ExecutionRuntime,
    PythonExecutionRuntime,
    RuntimeDeadlineExceeded,
)
from maistro.tasks.recovery import (
    DEFAULT_CODE_REGISTRY_VERSION,
    DEFAULT_MAX_RECOVERY_ATTEMPTS,
    DEFAULT_RECIPE_VERSION,
    RECOVERY_ATTEMPTS_KEY,
    RESUME_STATE_KEY,
    RecoveryQuarantined,
    RecoveryRefused,
    decide_crash_recovery,
)

from . import executor as traversal
from .authoritative_fold import fold_authoritative_frontier
from .execution_store import DurableRunExecutionStore
from .failure import sanitize_failure_message
from .launch import require_admitted_launch_state
from .protocol import DurableRunStore, RecoveryInfrastructureError
from .spine import mirror_lifecycle
from .types import RECOVERY_CLAIM_UNTIL_KEY, DurableRunRecord

if TYPE_CHECKING:
    from maistro.runs.store_boundary import RunStoreBoundary
    from maistro.workspaces.agent_delegation.capability import CapabilityProof

_RESUME_DISPOSITION_SOURCE = "maistro.graph.durable_runs.attempt_executor"

NodeResolver = traversal.NodeResolver

GRAPH_ATTEMPT_LEASE_TTL = timedelta(seconds=30)
GRAPH_RECOVERY_CLAIM_TTL = timedelta(seconds=60)


class LiveAttemptOwned(RunIntegrityError):
    """A different worker still owns live physical work for this Graph Run."""


async def _validated_admitted_run(
    graph: Graph,
    *,
    run_store: RunStore,
    run_id: str,
) -> Run:
    """Return the admitted canonical Run without starting it.

    Checkpoint 1 is the durable bootstrap claim. Moving the Run to RUNNING
    before that row exists recreates the exact admission-to-continuation crash
    window recovery is meant to close.
    """
    admitted = await run_store.get_run(run_id)
    if admitted is None:
        raise RunIntegrityError(
            f"pinned run_id {run_id!r} is not on the canonical spine; "
            "durable graph execution consumes an admitted Run"
        )
    if admitted.graph.content_hash != graph.content_hash:
        raise RunIntegrityError(
            f"pinned Run {run_id!r} was admitted for a different Graph; "
            "the supplied Graph does not match the admitted snapshot"
        )
    if admitted.workspace_id != graph.workspace_id or admitted.project_id != graph.project_id:
        raise RunIntegrityError(
            f"pinned Run {run_id!r} is scoped to "
            f"{admitted.workspace_id!r}/{admitted.project_id!r}, not "
            f"{graph.workspace_id!r}/{graph.project_id!r}"
        )
    if admitted.status is not RunStatus.QUEUED:
        raise RunIntegrityError(
            f"pinned Run {run_id!r} must still be queued before its first "
            f"durable Graph checkpoint, not {admitted.status.value!r}"
        )
    return admitted


#: Default ceiling on walk steps (frontiers), preserved for every caller that
#: does not derive its own bound from its graph's own admitted shape.
DEFAULT_MAX_STEPS = 256


async def run_durable_graph(
    graph: Graph,
    *,
    store: DurableRunStore,
    node_resolver: NodeResolver,
    inputs: dict[str, Any] | None = None,
    actor_principal_id: str | None = None,
    run_id: str | None = None,
    runtime: ExecutionRuntime | None = None,
    parent_run_id: str | None = None,
    parent_node_run_id: str | None = None,
    provenance: Mapping[str, Any] | None = None,
    blackboard_metadata: Mapping[str, Any] | None = None,
    run_store: RunStore | None = None,
    run_boundary: RunStoreBoundary | None = None,
    capability_proof: CapabilityProof | None = None,
    events: RecoveryEventSink | None = None,
    max_steps: int = DEFAULT_MAX_STEPS,
) -> DurableRunRecord:
    """Start a durable Graph whose physical node work crosses the Attempt firewall.

    Against a canonical ``run_store``, any non-empty launch inputs or blackboard
    metadata must already be snapshotted on the admitted Run. That makes a
    process loss after admission but before checkpoint 1 reconstruct the same
    work rather than silently substituting empty launch state.

    ``max_steps`` bounds how many frontiers (not node dispatches) the walk may
    take before it is terminalized as ``StepBudgetExhausted`` (see
    ``executor._finish_walk``); it defaults to the generic ceiling every
    caller historically got. A caller whose own admitted graph is wider or
    deeper than that -- and whose own domain policy already bounds total
    work some other way -- should derive and pass a bound sufficient for its
    own graph instead of silently truncating a walk its own policy allows.
    """
    if run_store is not None:
        run = await _validated_admitted_run(
            graph,
            run_store=run_store,
            run_id=traversal._require_admitted(run_id),
        )
        require_admitted_launch_state(
            run,
            inputs=inputs,
            blackboard_metadata=blackboard_metadata,
        )
    else:
        run = traversal._new_run(
            graph,
            run_id=run_id,
            actor_principal_id=actor_principal_id,
            parent_run_id=parent_run_id,
            parent_node_run_id=parent_node_run_id,
            provenance=provenance,
        )
    state = GraphExecutionState(
        run_id=run.run_id,
        active_node_ids=(traversal._entry_node(graph),),
        blackboard_snapshot={
            "task_objective": graph.name,
            "metadata": dict(blackboard_metadata or {}),
            "node_annotations": {},
        },
        metadata={"initial_inputs": dict(inputs or {}), "hitl_answers": {}},
    )
    record = DurableRunRecord(run=run, graph_state=state, version=1)
    await store.create(record)

    if run_store is not None:
        return await resume_durable_graph(
            run.run_id,
            store=store,
            node_resolver=node_resolver,
            runtime=runtime,
            run_store=run_store,
            run_boundary=run_boundary,
            capability_proof=capability_proof,
            events=events,
            max_steps=max_steps,
        )
    return await _walk(
        record,
        store=store,
        node_resolver=node_resolver,
        runtime=runtime or PythonExecutionRuntime(),
        run_store=None,
        max_steps=max_steps,
    )


async def _reconcile_before_resume(run_id: str, store: DurableRunStore) -> None:
    """Repair a known cross-store split before reading resume eligibility."""
    # `DurableRunStore` duck-types the repair affordance: legacy stores predate
    # targeted reconcile and expose only the bounded sweep, if either. getattr
    # cannot express that shape to a type checker, so each probe is narrowed
    # with the signature it is immediately invoked under.
    reconcile_run = cast(
        "Callable[[str], Awaitable[None]] | None",
        getattr(store, "reconcile_run", None),
    )
    if reconcile_run is not None:
        await reconcile_run(run_id)
        return
    reconcile_persistence = cast(
        "Callable[..., Awaitable[None]] | None",
        getattr(store, "reconcile_persistence", None),
    )
    if reconcile_persistence is not None:
        await reconcile_persistence(limit=1)


async def _enforce_resumption_authority(
    record: DurableRunRecord,
    run_boundary: RunStoreBoundary | None,
    capability_proof: CapabilityProof | None = None,
) -> None:
    """Refuse resuming a delegated Workshop Agent Run without live authority (#2882).

    A revoked (or absent) grant refuses. Without a proof the runtime continues
    the Run under the capability chain recorded at admission while that chain
    is still valid (ADR-121426-c8e1), so due-resume and recovery need no agent
    key.
    """
    from maistro.workspaces.agent_delegation.model import (
        GRANT_PROVENANCE_KEY,
        AgentAuthorityRefused,
    )

    if GRANT_PROVENANCE_KEY not in record.run.provenance:
        return
    if run_boundary is None:
        raise AgentAuthorityRefused(
            "no agent authority",
            "resuming a delegated Workshop Agent Run requires a RunStoreBoundary",
        )
    await run_boundary.require_run_resumption(record.run.run_id, capability_proof=capability_proof)


async def resume_durable_graph(
    run_id: str,
    *,
    store: DurableRunStore,
    node_resolver: NodeResolver,
    runtime: ExecutionRuntime | None = None,
    run_store: RunStore | None = None,
    run_boundary: RunStoreBoundary | None = None,
    capability_proof: CapabilityProof | None = None,
    events: RecoveryEventSink | None = None,
    max_steps: int = DEFAULT_MAX_STEPS,
    now: datetime | None = None,
    crash_recovery: bool = False,
    recipe_version: str = DEFAULT_RECIPE_VERSION,
    code_registry_version: str = DEFAULT_CODE_REGISTRY_VERSION,
    max_recovery_attempts: int = DEFAULT_MAX_RECOVERY_ATTEMPTS,
) -> DurableRunRecord:
    """Claim and resume persisted Graph work through canonical physical evidence.

    ``capability_proof`` optionally re-presents the acting Workshop Agent's
    signed capability chain for a delegated Run (#2882, ADR-121426-c8e1).
    Without it the resumption check uses the chain recorded at admission.

    ``now`` is the calling tick's moment: a recovery claim is live or expired
    by the same clock the due scan used, not by this process's wall clock
    (a fixed/simulated tick clock must keep judging claims it lists). Direct
    resumes omit it and judge by the wall clock.
    """
    # A direct resume can be the first process to observe a crash between the
    # continuation write and its canonical lifecycle mirror. Repair that
    # narrow split before interpreting the spine's status.
    await _reconcile_before_resume(run_id, store)
    record = await store.get(run_id)
    if record is None:
        raise KeyError(f"no such run: {run_id!r}")
    if record.run.status is RunStatus.PAUSED:
        raise ValueError("HITL run must receive an answer before resume")
    if record.run.status not in {
        RunStatus.QUEUED,
        RunStatus.RUNNING,
        RunStatus.WAITING,
    }:
        raise ValueError(f"cannot resume run in status {record.run.status!r}")
    await _enforce_resumption_authority(record, run_boundary, capability_proof)

    # A claim is persisted before canonical WAITING/QUEUED is reactivated.
    # Its marker distinguishes that window from an ordinary future timer.
    # Keep the RUNNING predicate for older claims without the marker. Stealing
    # it here (the due scan only saw the pre-claim listing) would bump the
    # continuation version under the live worker, so its terminal write is
    # refused as a version regression and the Run is left stranded RUNNING
    # until the stolen claim itself expires. The refusal also precedes
    # orphaned-Attempt reconciliation, which a non-owner must not run against
    # work a live claim still owns. The claim TTL -- not a competing tick --
    # owns the hand-on: an expired claim has ``resume_at <= now`` and stays
    # stealable below, by the same moment the due scan used.
    claim_now = now if now is not None else datetime.now(UTC)
    if (
        record.resume_at is not None
        and record.resume_at > claim_now
        and (
            record.run.status is RunStatus.RUNNING
            or record.graph_state.metadata.get(RECOVERY_CLAIM_UNTIL_KEY)
            == record.resume_at.isoformat()
        )
    ):
        raise LiveAttemptOwned(
            f"cannot resume run {record.run_id!r}: a recovery claim held by "
            f"another worker does not expire until {record.resume_at.isoformat()}"
        )

    spine = await traversal._canonical_spine(record, run_store)
    # The fence runs after the canonical spine is reachable. A store outage
    # must abort the tick without counting a recovery attempt.
    return await _resume_claimed_graph(
        record,
        store=store,
        node_resolver=node_resolver,
        runtime=runtime,
        spine=spine,
        events=events,
        max_steps=max_steps,
        claim_now=claim_now,
        crash_recovery=crash_recovery,
        recipe_version=recipe_version,
        code_registry_version=code_registry_version,
        max_recovery_attempts=max_recovery_attempts,
    )


async def _resume_claimed_graph(
    record: DurableRunRecord,
    *,
    store: DurableRunStore,
    node_resolver: NodeResolver,
    runtime: ExecutionRuntime | None,
    spine: RunStore | None,
    events: RecoveryEventSink | None,
    max_steps: int,
    claim_now: datetime,
    crash_recovery: bool,
    recipe_version: str,
    code_registry_version: str,
    max_recovery_attempts: int,
) -> DurableRunRecord:
    """Admit crash recovery, claim the Run, and walk it."""
    resume_state: dict[str, Any] | None = None
    # Lease refusal stays read-only, including the crash-recovery admission
    # checkpoint. A live worker still owns the previous continuation version.
    _require_no_live_attempts(record, now=datetime.now(UTC))
    if crash_recovery:
        record, resume_state = await _admit_crash_recovery(
            record,
            store=store,
            events=events,
            recipe_version=recipe_version,
            code_registry_version=code_registry_version,
            max_recovery_attempts=max_recovery_attempts,
        )

    claim_until = claim_now + GRAPH_RECOVERY_CLAIM_TTL
    claim_state = traversal._replace_state(
        record.graph_state,
        metadata={
            **record.graph_state.metadata,
            RECOVERY_CLAIM_UNTIL_KEY: claim_until.isoformat(),
        },
    )
    record = await traversal._checkpoint(
        record,
        store=store,
        resume_at=claim_until,
        graph_state=claim_state,
    )

    record = await _reconcile_orphaned_attempts(record, store=store, run_store=spine, events=events)
    record = await _reactivate_for_walk(record, spine)

    walked = await _walk(
        record,
        store=store,
        node_resolver=node_resolver,
        runtime=runtime or PythonExecutionRuntime(),
        run_store=spine,
        max_steps=max_steps,
    )
    if resume_state is None:
        return walked
    return await _persist_resume_state(walked, store=store, resume_state=resume_state)


async def _emit_recovery_decision(
    events: RecoveryEventSink | None,
    *,
    run_id: str,
    disposition: str,
    error: str | None,
    decision_key: str,
) -> None:
    if events is None:
        return
    await events.emit(
        RecoveryDispositionEvent(
            run_id=run_id,
            node_run_id="",
            attempt_id="",
            attempt_status="",
            node_run_status="",
            cancellation_cause="",
            disposition=disposition,
            error=error,
            source="maistro.tasks.recovery",
            decision_key=decision_key,
        )
    )


async def _admit_crash_recovery(
    record: DurableRunRecord,
    *,
    store: DurableRunStore,
    events: RecoveryEventSink | None,
    recipe_version: str,
    code_registry_version: str,
    max_recovery_attempts: int,
) -> tuple[DurableRunRecord, dict[str, Any]]:
    """Apply the SPEC-256 fence before a crash-recovery walk continues."""
    metadata = dict(record.graph_state.metadata)
    try:
        decision = decide_crash_recovery(
            provenance=record.run.provenance,
            metadata=metadata,
            current_recipe_version=recipe_version,
            current_code_registry_version=code_registry_version,
            max_recovery_attempts=max_recovery_attempts,
        )
    except RecoveryRefused as exc:
        await _emit_recovery_decision(
            events,
            run_id=record.run_id,
            disposition="refused",
            error=str(exc),
            decision_key=str(exc),
        )
        raise
    except RecoveryQuarantined as exc:
        await _emit_recovery_decision(
            events,
            run_id=record.run_id,
            disposition="quarantined",
            error=str(exc),
            decision_key=str(exc),
        )
        raise
    metadata[RECOVERY_ATTEMPTS_KEY] = decision.recovery_attempts
    metadata[RESUME_STATE_KEY] = decision.resume_state
    updated = await traversal._checkpoint(
        record,
        store=store,
        graph_state=traversal._replace_state(record.graph_state, metadata=metadata),
    )
    await _emit_recovery_decision(
        events,
        run_id=record.run_id,
        disposition="resumed",
        error=None,
        decision_key=str(decision.recovery_attempts),
    )
    return updated, decision.resume_state


async def _persist_resume_state(
    record: DurableRunRecord,
    *,
    store: DurableRunStore,
    resume_state: dict[str, Any],
) -> DurableRunRecord:
    """Keep the fold recovery reported, even if the walk rewrote metadata."""
    current = record.graph_state.metadata.get(RESUME_STATE_KEY)
    if current == resume_state:
        return record
    metadata = dict(record.graph_state.metadata)
    metadata[RESUME_STATE_KEY] = resume_state
    return await traversal._checkpoint(
        record,
        store=store,
        graph_state=traversal._replace_state(record.graph_state, metadata=metadata),
    )


async def _reactivate_for_walk(
    record: DurableRunRecord,
    spine: RunStore | None,
) -> DurableRunRecord:
    """Mirror a resumable WAITING/QUEUED record onto RUNNING before the walk.

    A canonical spine receives the full transition path hop by hop (each
    transition audited on the lifecycle mirror); without one the durable
    record moves directly. Records already RUNNING -- including one resumed
    straight from a stolen-but-expired claim -- pass through untouched.
    """
    run = record.run
    if run.status not in {RunStatus.WAITING, RunStatus.QUEUED}:
        return record
    stepped: Run | None = None
    if spine is not None:
        canonical = await spine.get_run(run.run_id)
        if canonical is not None:
            for step in transition_path(canonical.status, RunStatus.RUNNING):
                canonical = await spine.transition_run(run.run_id, step)
            stepped = canonical
    if stepped is None:
        return traversal._replace_record(
            record,
            run=transition_run(run, RunStatus.RUNNING),
        )
    return traversal._replace_record(record, run=stepped)


def _require_no_live_attempts(record: DurableRunRecord, *, now: datetime) -> None:
    """Refuse known live physical ownership without changing a checkpoint."""
    for attempt in record.attempts:
        if attempt.status not in {AttemptStatus.CREATED, AttemptStatus.RUNNING}:
            continue
        lease = attempt.execution_lease
        if lease is not None and not lease_is_expired(attempt, now):
            raise LiveAttemptOwned(
                f"cannot resume run {record.run_id!r}: Attempt "
                f"{attempt.attempt_id!r} holds a live execution lease "
                f"(holder {lease.holder!r}); a demonstrably live worker owns "
                "this work"
            )


async def _reconcile_orphaned_attempts(
    record: DurableRunRecord,
    *,
    store: DurableRunStore,
    run_store: RunStore | None = None,
    events: RecoveryEventSink | None = None,
) -> DurableRunRecord:
    """Terminalize process-lost active Attempts and reconcile their NodeRuns.

    Leased death proof stays on ``reclaim_expired_attempts``; leaseless active
    rows use the dedicated ``recover_orphaned_attempt`` writer (#2417 / #232
    P3b). Already-CANCELLED+RECOVERED rows are replayed through the reconciler
    so a stale continuation projection still parks before retry decisions.
    """
    execution_store = DurableRunExecutionStore(store, run_id=record.run_id, run_store=run_store)
    lifecycle = AttemptLifecycleReconciler(
        execution_store,
        events=events,
        source=_RESUME_DISPOSITION_SOURCE,
    )
    now = datetime.now(UTC)
    _require_no_live_attempts(record, now=now)

    reclaimed = await execution_store.reclaim_expired_attempts(now=now)
    for attempt in reclaimed:
        await lifecycle.reconcile(attempt, cancellation=CancellationCause.RECOVERED)

    for attempt in record.attempts:
        if attempt.status not in {AttemptStatus.CREATED, AttemptStatus.RUNNING}:
            continue
        if attempt.execution_lease is not None:
            # Live leases were refused above; expired leases are the reclaim path.
            continue
        # Dedicated leaseless orphan writer stamps CANCELLED+RECOVERED;
        # generic transition_attempt must not carry RECOVERED (#2417 / #232 P3b,
        # disposition wire P4b). Canonical RunStore stays the write authority.
        terminal = await execution_store.recover_orphaned_attempt(
            attempt.attempt_id,
            owning_run_id=record.run_id,
            error=ORPHANED_ATTEMPT_ERROR,
        )
        await lifecycle.reconcile(terminal, cancellation=CancellationCause.RECOVERED)

    latest = await store.get(record.run_id)
    if latest is None:
        raise KeyError(f"no such run: {record.run_id!r}")

    for attempt in _recovered_attempts_to_replay(latest):
        await lifecycle.reconcile(attempt, cancellation=CancellationCause.RECOVERED)

    parked = await store.get(record.run_id)
    if parked is None:
        raise KeyError(f"no such run: {record.run_id!r}")
    return parked


def _recovered_attempts_to_replay(record: DurableRunRecord) -> tuple[Attempt, ...]:
    """Current CANCELLED+RECOVERED Attempts whose NodeRun still needs parking.

    Superseded recovered rows must not re-park a NodeRun that has already
    advanced (retry / HITL answer → QUEUED); ``_park_node_run`` rejects that
    as integrity failure.
    """
    node_runs_by_id = {node_run.node_run_id: node_run for node_run in record.node_runs}
    current_by_node_run: dict[str, Attempt] = {}
    for attempt in record.attempts:
        existing = current_by_node_run.get(attempt.node_run_id)
        if existing is None or attempt.ordinal > existing.ordinal:
            current_by_node_run[attempt.node_run_id] = attempt
    replay: list[Attempt] = []
    for attempt in current_by_node_run.values():
        if (
            attempt.status is not AttemptStatus.CANCELLED
            or attempt.cancellation_cause is not CancellationCause.RECOVERED
        ):
            continue
        node_run = node_runs_by_id.get(attempt.node_run_id)
        if node_run is None or node_run.status is not RunStatus.RUNNING:
            continue
        replay.append(attempt)
    return tuple(replay)


def _replay_refused(node_id: str, attempt: Attempt, semantics: ReplaySemantics) -> NodeResult:
    """The durable refusal evidence for re-dispatching non-retryable work.

    Returned as the fresh recovery Attempt's own result, so the physical record
    carries why nothing ran: the prior Attempt's outcome is unknown and the
    node's executable contract forbids a second physical try (#1194). The fold
    fails the Run with this code, putting the ambiguity in front of a person —
    the explicit new-work path — instead of silently repeating the effect.
    """
    return NodeResult(
        success=False,
        status="failed",
        error_code="ReplayRefused",
        error_message=(
            f"node {node_id!r} declares {semantics.value} replay semantics and its "
            f"prior Attempt {attempt.attempt_id!r} never completed; its physical "
            "effect may already have happened, so this recovery did not re-execute "
            "it — reconcile the effect externally and re-submit explicit new work"
        ),
    )


def _requires_continuation_redispatch(
    record: DurableRunRecord,
    node_id: str,
    result: NodeResult,
) -> bool:
    """Whether accepted pause evidence now requires a fresh physical try."""
    if result.status != "paused":
        return False

    reason = str((result.metadata or {}).get("paused_reason") or "")
    resume_condition = PAUSE_RESUME_CONDITIONS.get(reason)
    if resume_condition == RESUME_ON_ANSWER:
        return node_id in record.hitl_answers
    if resume_condition == RESUME_ON_ELAPSED:
        return result.resume_at is not None and result.resume_at <= datetime.now(UTC)
    # Pre-taxonomy durable records and compatibility nodes could carry only a
    # timestamp. Preserve their historical timer semantics without treating a
    # known answer-gated reason as elapsed-resumable.
    if not reason:
        return result.resume_at is not None and result.resume_at <= datetime.now(UTC)
    return False


async def _walk(
    record: DurableRunRecord,
    *,
    store: DurableRunStore,
    node_resolver: NodeResolver,
    runtime: ExecutionRuntime,
    max_steps: int = DEFAULT_MAX_STEPS,
    run_store: RunStore | None = None,
) -> DurableRunRecord:
    """Execute persisted frontiers through Attempts, then fold Graph semantics."""
    graph = record.run.graph.materialize()
    spine = await traversal._canonical_spine(record, run_store)
    execution_store = DurableRunExecutionStore(store, run_id=record.run_id, run_store=spine)
    execution_service = AttemptExecutionService(
        store=execution_store,
        runtime=runtime,
        lease_ttl=GRAPH_ATTEMPT_LEASE_TTL,
    )
    steps = 0

    with bind_execution_context(
        run_id=record.run_id,
        workspace_id=record.run.workspace_id,
        project_id=record.run.project_id,
    ):
        return await _walk_until_settled(
            record,
            graph=graph,
            store=store,
            node_resolver=node_resolver,
            execution_service=execution_service,
            execution_store=execution_store,
            spine=spine,
            max_steps=max_steps,
            steps=steps,
            cycle_budget=declared_dag_max_cycles(graph.metadata),
        )


def _completed_frontiers(record: DurableRunRecord) -> int:
    """Completed frontier waves already spent under the declared cycle budget.

    The budget reads ``graph_state.cycle`` — the durable wave counter the walk
    already checkpoints — so the bound survives a resume without a second
    counter to keep honest.
    """
    return record.graph_state.cycle


async def _walk_until_settled(
    record: DurableRunRecord,
    *,
    graph: Graph,
    store: DurableRunStore,
    node_resolver: NodeResolver,
    execution_service: AttemptExecutionService,
    execution_store: DurableRunExecutionStore,
    spine: RunStore | None,
    max_steps: int,
    steps: int,
    cycle_budget: int | None = None,
) -> DurableRunRecord:
    """Walk frontiers until the Run settles or a declared budget is spent.

    ``cycle_budget`` is the graph's *declared* ``max_cycles``, resolved through
    the bounded policy (`maistro.graph.policies`): the number of traversal
    frontiers (waves) this walk may execute — the incumbent ``GraphConfig``
    cycle semantics, now actually enforced. The check reads the persisted
    ``graph_state.cycle``, so the budget is durable across resumes, and it
    cannot weaken the step floor: ``max_steps`` is enforced in the very same
    loop and can only bind earlier. An undeclared budget (``None``) leaves
    every existing graph bounded exactly as before. Exhaustion fails the Run
    with the budget named — the same fail-closed posture as the step budget
    (#243): a truncation must never read as success.
    """
    while record.graph_state.active_node_ids and steps < max_steps:
        if cycle_budget is not None and _completed_frontiers(record) >= cycle_budget:
            return await traversal._mark_failed(
                record,
                error_code="CycleBudgetExhausted",
                error_message=(
                    f"run exceeded max_cycles={cycle_budget} after "
                    f"{_completed_frontiers(record)} completed frontier(s) with frontier "
                    f"{record.graph_state.active_node_ids!r} still pending; the graph "
                    "owes work its declared cycle budget does not cover"
                ),
                store=store,
            )
        steps += 1
        record = await _walk_frontier(
            record,
            graph=graph,
            store=store,
            node_resolver=node_resolver,
            execution_service=execution_service,
            execution_store=execution_store,
            run_store=spine,
        )
        await mirror_lifecycle(record, run_store=spine)
        if record.run.status is not RunStatus.RUNNING:
            return record
        # A physical terminal write can fail after runtime execution returned.
        # Do not immediately redispatch or mark the graph failed while the
        # leased Attempt is still active; the bounded recovery claim will
        # either observe its terminal evidence or reclaim it after expiry.
        if _frontier_has_active_attempt(record):
            return record

    record = await traversal._finish_walk(
        record,
        store=store,
        max_steps=max_steps,
    )
    await mirror_lifecycle(record, run_store=spine)
    return record


async def _walk_frontier(
    record: DurableRunRecord,
    *,
    graph: Graph,
    store: DurableRunStore,
    node_resolver: NodeResolver,
    execution_service: AttemptExecutionService,
    execution_store: DurableRunExecutionStore,
    run_store: RunStore | None = None,
) -> DurableRunRecord:
    frontier = record.graph_state.active_node_ids
    unknown = next(
        (node_id for node_id in frontier if traversal._node_spec(graph, node_id) is None),
        None,
    )
    if unknown is not None:
        return await traversal._mark_failed(
            record,
            error_code="UnknownNode",
            error_message=f"node_id={unknown!r} not present in Graph",
            store=store,
        )

    record, node_runs = await traversal._ensure_frontier_node_runs(
        record,
        frontier,
        store=store,
        run_store=run_store,
    )
    try:
        items = await _execute_frontier(
            record,
            graph,
            frontier,
            node_runs,
            node_resolver=node_resolver,
            execution_service=execution_service,
            execution_store=execution_store,
        )
    except asyncio.CancelledError:
        await asyncio.shield(
            _persist_cancelled_run(record.run_id, store=store, run_store=run_store)
        )
        raise
    except (RecoveryInfrastructureError, ExecutionLeaseLapsed):
        # A classified store/session failure or proven lease lapse is not a
        # node failure: reloading the record or terminalizing the Run would
        # either hit a broken store or overwrite recovery-owned lifecycle state.
        raise
    except RuntimeDeadlineExceeded as exc:
        # The canonical ExecutionRuntime deadline the node's declared policy
        # asked for expired. The Attempt row already carries TIMED_OUT plus its
        # deadline_at; the Run names the same fact so "why did this stop" is
        # answerable from the Run alone.
        latest = await _reload_record(record.run_id, store=store, cause=exc)
        return await traversal._mark_failed(
            latest,
            error_code="AttemptDeadlineExceeded",
            error_message=str(exc),
            store=store,
        )
    except Exception as exc:
        latest = await _reload_record(record.run_id, store=store, cause=exc)
        if _frontier_has_active_attempt(latest):
            return latest
        return await traversal._mark_failed(
            latest,
            error_code="PhysicalExecutionError",
            error_message=sanitize_failure_message(str(exc) or type(exc).__name__),
            store=store,
        )

    latest = await _reload_record(record.run_id, store=store)
    return await fold_authoritative_frontier(
        latest,
        graph,
        items,
        store=store,
    )


def _frontier_has_active_attempt(record: DurableRunRecord) -> bool:
    """Whether a persisted active Attempt still owns unfinished frontier work."""
    active_ids = {
        node_run.node_run_id
        for node_run in record.node_runs
        if node_run.status is RunStatus.RUNNING
    }
    return any(
        attempt.node_run_id in active_ids
        and attempt.status in {AttemptStatus.CREATED, AttemptStatus.RUNNING}
        for attempt in record.attempts
    )


async def _reload_record(
    run_id: str,
    *,
    store: DurableRunStore,
    cause: BaseException | None = None,
) -> DurableRunRecord:
    latest = await store.get(run_id)
    if latest is None:
        if cause is None:
            raise KeyError(f"no such run: {run_id!r}")
        raise KeyError(f"no such run: {run_id!r}") from cause
    return latest


async def _persist_cancelled_run(
    run_id: str,
    *,
    store: DurableRunStore,
    run_store: RunStore | None = None,
) -> DurableRunRecord:
    latest = await store.get(run_id)
    if latest is None:
        raise KeyError(f"no such run: {run_id!r}")
    latest = traversal._settle_open_node_runs(latest, RunStatus.CANCELLED)
    run = traversal._running_run(latest.run)
    if run.status is RunStatus.RUNNING:
        run = transition_run(
            run,
            RunStatus.CANCELLED,
            error="durable Graph execution cancelled",
        )
    state = traversal._replace_state(
        latest.graph_state,
        active_node_ids=(),
    )
    cancelled = await traversal._checkpoint(
        latest,
        store=store,
        run=run,
        graph_state=state,
        resume_at=None,
    )
    await mirror_lifecycle(cancelled, run_store=run_store)
    return cancelled


def _node_replay_semantics(node: Any) -> ReplaySemantics:
    """The node's executable replay contract, read once per frontier visit."""
    return ReplaySemantics(getattr(node, "replay_semantics", ReplaySemantics.NON_RETRYABLE))


def _node_logical_effect_key(node: Any, inputs: dict[str, Any], ctx: NodeContext) -> str | None:
    """The node's stable logical effect key, derived before any physical work.

    Keyed effects reconcile retries through the Invocation claim whose identity
    this key names; a node that exposes no key leaves ``None`` in place, and
    the fold fails closed on any EFFECT_KEY revisit (#1194).
    """
    key_builder = getattr(node, "logical_effect_key", None)
    if not callable(key_builder):
        return None
    input_schema = getattr(node, "input_schema", None)
    key_inputs = input_schema.model_validate(inputs) if input_schema is not None else inputs
    # The callable comes off a duck-typed node; BaseNode's protocol
    # (``(inputs, ctx) -> str | None``) is the contract this cast restates, so
    # pyright can verify the assignment without pinning ``node`` to a class.
    key: str | None = cast("str | None", key_builder(key_inputs, ctx))
    return key


async def _execute_frontier(
    record: DurableRunRecord,
    graph: Graph,
    frontier: tuple[str, ...],
    node_runs: tuple[NodeRun, ...],
    *,
    node_resolver: NodeResolver,
    execution_service: AttemptExecutionService,
    execution_store: DurableRunExecutionStore,
) -> tuple[Any, ...]:
    """Execute/recover one complete frontier concurrently through canonical Attempts."""
    prepared: list[tuple[str, Any, NodeRun, NodeContext, Any, dict[str, Any]]] = []
    for node_id, node_run in zip(frontier, node_runs, strict=True):
        spec = traversal._node_spec(graph, node_id)
        assert spec is not None
        ctx = traversal._build_ctx(record, node_id, spec)
        node = node_resolver(node_id, graph)
        inputs = traversal._resolve_inputs(graph, record, node_run, spec)
        prepared.append((node_id, spec, node_run, ctx, node, inputs))

    async def execute_one(
        node_id: str,
        spec: Any,
        node_run: NodeRun,
        ctx: NodeContext,
        node: Any,
        inputs: dict[str, Any],
    ) -> Any:
        prior_completion_accepted = False
        logical_effect_key = _node_logical_effect_key(node, inputs, ctx)
        attempts = await execution_store.list_attempts(node_run.node_run_id)
        semantics = _node_replay_semantics(node)
        if attempts and attempts[-1].status is AttemptStatus.COMPLETED:
            persisted_result = NodeResult.model_validate(attempts[-1].result)
            prior_completion_accepted = _requires_continuation_redispatch(
                record,
                node_id,
                persisted_result,
            )
            if not prior_completion_accepted:
                return traversal._FrontierItem(
                    node_id,
                    spec,
                    node_run,
                    ctx,
                    persisted_result,
                    ReplaySemantics(
                        getattr(node, "replay_semantics", ReplaySemantics.NON_RETRYABLE)
                    ),
                    logical_effect_key,
                )

        # A prior Attempt that never completed means this NodeRun's work was
        # dispatched before and its outcome is unknown — the orphan-recovery
        # re-dispatch of a process loss, or a failed try this walk is re-entering.
        # The executable replay contract decides what may happen next (#1194):
        # retryable semantics may run again (EFFECT_KEY reconciles through its
        # claim, IDEMPOTENT/PURE by contract), but NON_RETRYABLE work must not
        # re-execute on an ambiguous physical effect. Recovery still follows
        # ADR-082826-08f0's canonical row — the orphaned Attempt is cancelled
        # with RECOVERED and a fresh chronological Attempt is dispatched — but
        # that fresh Attempt records the refusal as its own durable evidence
        # instead of invoking the node body, and the fold's exhausted-failure
        # rule (which already consumes this same contract) fails the Run. The
        # reconciliation with the ADR is deliberate: the table governs the
        # physical lifecycle (never strand, never steal live work, never rewrite
        # history); the replay contract governs whether the *effect* may repeat.
        interrupted = bool(attempts) and attempts[-1].status is not AttemptStatus.COMPLETED

        raw_result: NodeResult | None = None
        executing_attempt_id: str | None = None

        async def executor(work_item: Any, execution_context: Any) -> NodeResult:
            nonlocal raw_result
            if interrupted and not semantics.retryable:
                raw_result = _replay_refused(node_id, attempts[-1], semantics)
                return raw_result
            # Nested capability Invocations inherit this stable scope when
            # their node omits an explicit one. Without the binding, their
            # default per-NodeRun scope turns each graph retry into a fresh
            # external effect despite this node's EFFECT_KEY contract (#1194).
            with bind_logical_effect_scope(logical_effect_key):
                result: NodeResult = await node.run(work_item, execution_context)
            raw_result = result
            return result

        def context_for_attempt(attempt: Attempt, base: Any) -> NodeContext:
            nonlocal executing_attempt_id
            if not isinstance(base, NodeContext):
                raise TypeError("durable Graph execution requires NodeContext")
            executing_attempt_id = attempt.attempt_id
            return base.model_copy(
                update={
                    "node_run_id": node_run.node_run_id,
                    "attempt_id": attempt.attempt_id,
                }
            )

        try:
            await execution_service.execute(
                node_run.node_run_id,
                inputs,
                ctx,
                executor=executor,
                executor_id=str(getattr(node, "kind", None) or spec.node_type or node_id),
                # The node's declared timeout policy, resolved through the bounded
                # envelope, becomes the canonical ExecutionRuntime deadline for
                # this Attempt: `deadline_at` is persisted before launch and
                # expiry terminalizes the Attempt TIMED_OUT. Undeclared nodes keep
                # today's no-deadline behavior. This is what makes a product
                # runner's own transport timeout unable to extend work past the
                # canonical policy — the runtime owns the enforcement (#1184).
                timeout_s=declared_node_timeout_s(spec.policies),
                reconcile_logical=False,
                context_factory=context_for_attempt,
                prior_completion_accepted=prior_completion_accepted,
            )
        except Exception as exc:
            raw_result = await _resolve_committed_result(
                execution_store, executing_attempt_id, cause=exc
            )
        return traversal._FrontierItem(
            node_id,
            spec,
            node_run,
            ctx,
            _require_node_result(raw_result, node_id),
            semantics,
            logical_effect_key,
        )

    return tuple(
        await asyncio.gather(
            *(
                execute_one(node_id, spec, node_run, ctx, node, inputs)
                for node_id, spec, node_run, ctx, node, inputs in prepared
            )
        )
    )


def _require_node_result(result: NodeResult | None, node_id: str) -> NodeResult:
    if result is None:
        raise RuntimeError(f"node {node_id!r} completed without a NodeResult")
    return result


async def _resolve_committed_result(
    execution_store: DurableRunExecutionStore,
    attempt_id: str | None,
    *,
    cause: Exception,
) -> NodeResult:
    """Resolve lost acknowledgement only from this launched Attempt's evidence.

    Never retry the write, use the uncommitted in-process result, or adopt an
    older accepted completion after a failed continuation redispatch. A
    classified infrastructure failure must reach the recovery boundary without
    another read through the broken store.
    """
    if isinstance(cause, (RecoveryInfrastructureError, ExecutionLeaseLapsed)) or attempt_id is None:
        raise cause
    persisted = await execution_store.get_attempt(attempt_id)
    if persisted is None or persisted.status is not AttemptStatus.COMPLETED:
        raise cause
    return NodeResult.model_validate(persisted.result)


__all__ = [
    "DEFAULT_MAX_STEPS",
    "GRAPH_ATTEMPT_LEASE_TTL",
    "GRAPH_RECOVERY_CLAIM_TTL",
    "LiveAttemptOwned",
    "NodeResolver",
    "resume_durable_graph",
    "run_durable_graph",
]
