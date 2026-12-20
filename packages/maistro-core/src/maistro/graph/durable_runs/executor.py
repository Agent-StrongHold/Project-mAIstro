"""Graph-domain traversal helpers and compatibility execution entry points.

Run owns universal lifecycle. GraphExecutionState owns traversal facts. Physical
work and logical acceptance belong to ``attempt_executor`` and
``authoritative_fold``; the historical entry points below delegate to them.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from maistro.graph.compaction import ContextCompactor
from maistro.graph.conditions import MISSING, evaluate_predicate
from maistro.graph.definitions import Graph
from maistro.graph.definitions import Node as GraphNode
from maistro.graph.execution_state import (
    GraphEdgeDecision,
    GraphExecutionState,
    thaw_json_value,
)
from maistro.graph.nodes.base import (
    HUMAN_PAUSE_REASONS,
    RESUMED_PAUSE_KEY,
    TIMER_RESUMABLE_PAUSE_REASONS,
    BaseNode,
    NodeContext,
    NodeResult,
    ReplaySemantics,
)
from maistro.graph.scout import run_scout
from maistro.graph.steering import SteeringQueue
from maistro.graph.verification.escalation import (
    ESCALATED_MODEL_CONTEXT_KEY,
    LADDER_START_CONTEXT_KEY,
    escalation_from_policy,
)
from maistro.runs.aggregation import derive_run_terminal_status, terminal_run_payload
from maistro.runs.lifecycle import (
    settle_open_node_run,
    transition_node_run,
    transition_path,
    transition_run,
)
from maistro.runs.model import (
    TERMINAL_RUN_STATUSES,
    GraphSnapshot,
    NodeRun,
    Run,
    RunStatus,
)
from maistro.runs.store import RunIntegrityError, RunStore

from .failure import sanitize_failure_message
from .protocol import DurableRunStore
from .spine import mirror_lifecycle
from .types import RECOVERY_CLAIM_UNTIL_KEY, DurableRunRecord

if TYPE_CHECKING:
    from maistro.runs.store_boundary import RunStoreBoundary

NodeResolver = Callable[[str, Graph], BaseNode[Any, Any]]

#: Ceiling on a node's declared retry budget (#548). See `_visit_budget`.
MAX_NODE_VISITS = 8

_DEPTH_INCREMENTING_KINDS = frozenset({"agent.synth_dag", "agent.spawn_harness"})
_PREDICATE_NAMESPACE_ALIASES = {
    "plan": "plan",
    "planner": "plan",
    "code": "code",
    "coder": "code",
    "review": "review",
    "reviewer": "review",
}

#: Durable traversal owns these CONNECT helpers (#2314). Compaction/steering
#: run in :func:`_prepare_traversal_blackboard`; scout stays import-reachable
#: here so a later NodeContext-injected LLM can call the same ``run_scout``
#: the pre-durable GraphRun path used, without a second scout module.
_DURABLE_TRAVERSAL_HELPERS = (ContextCompactor, SteeringQueue, run_scout)


@dataclass(frozen=True)
class _FrontierItem:
    """Bind one active frontier node to its canonical NodeRun and replay contract."""

    node_id: str
    spec: GraphNode
    node_run: NodeRun
    ctx: NodeContext
    result: NodeResult
    replay_semantics: ReplaySemantics = ReplaySemantics.NON_RETRYABLE
    effect_key: str | None = None


def _replace_state(
    state: GraphExecutionState,
    **updates: object,
) -> GraphExecutionState:
    """Return a GraphExecutionState with only the requested fields replaced."""
    values = state.model_dump(mode="json")
    values.update({key: thaw_json_value(value) for key, value in updates.items()})
    return GraphExecutionState.model_validate(values)


def _replace_record(
    record: DurableRunRecord,
    **updates: object,
) -> DurableRunRecord:
    """Return a durable record with selected canonical state replaced."""
    values = record.model_dump(mode="json")
    values.update({key: thaw_json_value(value) for key, value in updates.items()})
    return DurableRunRecord.model_validate(values)


async def _checkpoint(
    record: DurableRunRecord,
    *,
    store: DurableRunStore,
    **updates: object,
) -> DurableRunRecord:
    """Persist the durable record and return the stored optimistic version."""
    return await store.update(_replace_record(record, version=record.version + 1, **updates))


def _require_admitted(run_id: str | None) -> str:
    """Refuse to bootstrap a Run the caller did not admit.

    `run_store` without a `run_id` used to mean "create one here". It cannot:
    the create and the first traversal checkpoint are two writes to two stores,
    and a crash between them leaves a canonical Run RUNNING that no durable
    record can resume and no sweep will notice. Admission is where Run identity
    is created, in one durable operation, and #251's consumer tick is what
    picks up the QUEUED Run it leaves behind.
    """
    if run_id is None:
        raise RunIntegrityError(
            "durable graph execution against the canonical RunStore requires an "
            "admitted run_id; admission owns Run identity"
        )
    return run_id


async def _canonical_spine(
    record: DurableRunRecord,
    run_store: RunStore | None,
) -> RunStore | None:
    """Return the canonical store only when it actually holds this Run.

    Resolved once, at the top of a walk, rather than re-asked at each site.
    A record persisted before the convergence carries a Run the canonical
    store never saw, so minting its NodeRuns there would attach them to
    nothing; taking the pre-convergence path for it is what lets old records
    keep running instead of failing on resume.
    """
    if run_store is None:
        return None
    return run_store if await run_store.get_run(record.run_id) is not None else None


async def _adoptable_node_run(
    known: frozenset[str],
    node_id: str,
    *,
    record: DurableRunRecord,
    run_store: RunStore,
) -> NodeRun | None:
    """Find a canonical NodeRun this record lost before it could checkpoint.

    The canonical create and the traversal checkpoint are two writes to two
    stores. A crash between them leaves a NodeRun the spine holds and the
    aggregate does not, and minting a second one for the same visit would make
    the Run describe physical work twice. Adoption is what makes the retry
    idempotent: the identity already exists, so the record takes it rather than
    replacing it.
    """
    orphans = [
        node_run
        for node_run in await run_store.list_node_runs(record.run_id)
        if node_run.node_run_id not in known
        and node_run.node_id == node_id
        and node_run.status not in TERMINAL_RUN_STATUSES
    ]
    return orphans[-1] if orphans else None


async def _new_node_run(
    record: DurableRunRecord,
    node_id: str,
    *,
    ordinal: int,
    run_store: RunStore | None,
    known: frozenset[str] = frozenset(),
) -> NodeRun:
    """Obtain a frontier NodeRun, from the canonical store when there is one.

    The second of #44's three construction sites (ADR-082826-d9f5). The store
    allocates the ordinal from the NodeRuns it already holds for the Run, which
    is the same count the record keeps, so the aggregate's "consecutive in
    persistence order" invariant holds either way -- with a `run_store` every
    NodeRun of the Run is minted there, so the two counts cannot drift.
    """
    if run_store is None:
        node_run = NodeRun(run_id=record.run_id, node_id=node_id, ordinal=ordinal)
        node_run = transition_node_run(node_run, RunStatus.QUEUED)
        return transition_node_run(node_run, RunStatus.RUNNING)
    adopted = await _adoptable_node_run(known, node_id, record=record, run_store=run_store)
    canonical = (
        adopted
        if adopted is not None
        else await run_store.create_node_run(record.run_id, node_id=node_id)
    )
    for step in transition_path(canonical.status, RunStatus.RUNNING):
        canonical = await run_store.transition_node_run(canonical.node_run_id, step)
    return canonical


def _new_run(
    graph: Graph,
    *,
    run_id: str | None,
    actor_principal_id: str | None,
    parent_run_id: str | None = None,
    parent_node_run_id: str | None = None,
    provenance: Mapping[str, Any] | None = None,
) -> Run:
    """Mint the canonical Run in memory for a graph launch.

    The pre-convergence path, kept for callers with no canonical store wired
    (`run_store=None`). `provenance` is merged over the executor's own marker
    rather than replacing it, so a caller records *why* the Run exists without
    erasing *how* it ran. `executor` stays first so a caller cannot
    accidentally reassign it -- a Run that claims a different executor than the
    one that walked it would make the field worse than absent.
    """
    values: dict[str, object] = {
        "workspace_id": graph.workspace_id,
        "project_id": graph.project_id,
        "graph": GraphSnapshot.from_graph(graph.model_copy(deep=True)),
        "actor_principal_id": actor_principal_id,
        "parent_run_id": parent_run_id,
        "parent_node_run_id": parent_node_run_id,
        "provenance": {**dict(provenance or {}), "executor": "durable_graph"},
    }
    if run_id is not None:
        values["run_id"] = run_id
    run = Run.model_validate(values)
    run = transition_run(run, RunStatus.QUEUED)
    return transition_run(run, RunStatus.RUNNING)


async def run_durable_graph(
    graph: Graph,
    *,
    store: DurableRunStore,
    node_resolver: NodeResolver,
    inputs: dict[str, Any] | None = None,
    actor_principal_id: str | None = None,
    run_id: str | None = None,
    parent_run_id: str | None = None,
    parent_node_run_id: str | None = None,
    provenance: Mapping[str, Any] | None = None,
    blackboard_metadata: Mapping[str, Any] | None = None,
    run_store: RunStore | None = None,
    run_boundary: RunStoreBoundary | None = None,
    max_steps: int = 256,
) -> DurableRunRecord:
    """Compatibility entry point delegating physical work to canonical Attempts.

    Graph-domain helpers remain in this module. Starting a Run must use the same
    admission, checkpoint, Attempt and accepted-outcome contract as the public
    durable executor, including when imported through this historical module.
    """
    from .attempt_executor import run_durable_graph as execute

    return await execute(
        graph,
        store=store,
        node_resolver=node_resolver,
        inputs=inputs,
        actor_principal_id=actor_principal_id,
        run_id=run_id,
        parent_run_id=parent_run_id,
        parent_node_run_id=parent_node_run_id,
        provenance=provenance,
        blackboard_metadata=blackboard_metadata,
        run_store=run_store,
        run_boundary=run_boundary,
        max_steps=max_steps,
    )


async def resume_durable_graph(
    run_id: str,
    *,
    store: DurableRunStore,
    node_resolver: NodeResolver,
    run_store: RunStore | None = None,
    run_boundary: RunStoreBoundary | None = None,
    max_steps: int = 256,
    now: datetime | None = None,
) -> DurableRunRecord:
    """Resume through canonical Attempt recovery, never a second physical walker."""
    from .attempt_executor import resume_durable_graph as resume

    return await resume(
        run_id,
        store=store,
        node_resolver=node_resolver,
        run_store=run_store,
        run_boundary=run_boundary,
        max_steps=max_steps,
        now=now,
    )


def _route_completed_items(
    record: DurableRunRecord,
    graph: Graph,
    completed: tuple[_FrontierItem, ...],
) -> tuple[tuple[str, ...], tuple[GraphEdgeDecision, ...]]:
    """Collect deterministic successor targets and immutable edge decisions."""
    targets: list[str] = []
    decisions: list[GraphEdgeDecision] = []
    for item in completed:
        item_targets, item_decisions = _next_nodes(
            graph,
            item.node_id,
            item.node_run.node_run_id,
            item.result,
            record,
        )
        targets.extend(item_targets)
        decisions.extend(item_decisions)
    return _dedupe(targets), tuple(decisions)


def _blackboard_halt_reason(record: DurableRunRecord) -> str | None:
    """Return the graph halt reason encoded in the current blackboard, if any."""
    metadata = record.graph_state.blackboard_snapshot.get("metadata", {})
    if not isinstance(metadata, Mapping) or not metadata.get("halt_requested"):
        return None
    return str(metadata.get("halt_reason") or "halt_requested")


def _deferred_frontier(record: DurableRunRecord) -> tuple[str, ...]:
    """Read the ordered deferred frontier from persisted graph state."""
    raw = record.graph_state.metadata.get("deferred_frontier", ())
    if not isinstance(raw, (tuple, list)):
        return ()
    return tuple(str(value) for value in raw)


def _deferred_fanins(record: DurableRunRecord) -> tuple[str, ...]:
    """Read deferred fan-in node identifiers from persisted graph state."""
    raw = record.graph_state.metadata.get("deferred_fanins", ())
    if not isinstance(raw, (tuple, list)):
        return ()
    return tuple(str(value) for value in raw)


def _latest_prior_node_run_ordinal(
    record: DurableRunRecord,
    node_id: str,
    *,
    before_ordinal: int | None = None,
) -> int:
    """Find the latest completed visit ordinal before the current frontier cycle."""
    return max(
        (
            node_run.ordinal
            for node_run in record.node_runs
            if node_run.node_id == node_id
            and (before_ordinal is None or node_run.ordinal < before_ordinal)
        ),
        default=0,
    )


def _selected_predecessor_decisions(
    record: DurableRunRecord,
    target_node_id: str,
    *,
    decisions: Iterable[GraphEdgeDecision] = (),
    before_ordinal: int | None = None,
) -> tuple[GraphEdgeDecision, ...]:
    """Select the latest routed predecessor decisions for one fan-in visit."""
    last_target_ordinal = _latest_prior_node_run_ordinal(
        record,
        target_node_id,
        before_ordinal=before_ordinal,
    )
    runs_by_id = {node_run.node_run_id: node_run for node_run in record.node_runs}
    latest_by_source: dict[str, tuple[int, GraphEdgeDecision]] = {}
    for decision in (*record.graph_state.edge_decisions, *tuple(decisions)):
        if not decision.selected or decision.target_node_id != target_node_id:
            continue
        source_run = runs_by_id.get(decision.source_node_run_id)
        if source_run is None or source_run.ordinal <= last_target_ordinal:
            continue
        current = latest_by_source.get(decision.source_node_id)
        if current is None or source_run.ordinal > current[0]:
            latest_by_source[decision.source_node_id] = (source_run.ordinal, decision)
    return tuple(
        decision for _, decision in sorted(latest_by_source.values(), key=lambda item: item[0])
    )


def _can_reach(graph: Graph, start_node_id: str, target_node_id: str) -> bool:
    """Return whether one graph node can structurally reach another node."""
    if start_node_id == target_node_id:
        return True
    seen = {start_node_id}
    frontier = [start_node_id]
    while frontier:
        current = frontier.pop()
        for edge in graph.edges:
            if edge.from_node != current or edge.to_node in seen:
                continue
            if edge.to_node == target_node_id:
                return True
            seen.add(edge.to_node)
            frontier.append(edge.to_node)
    return False


def _selected_predecessor_sources(
    record: DurableRunRecord,
    target_node_id: str,
    decisions: tuple[GraphEdgeDecision, ...],
) -> set[str]:
    """Return predecessor sources already selected for the target fan-in visit."""
    return {
        decision.source_node_id
        for decision in _selected_predecessor_decisions(
            record,
            target_node_id,
            decisions=decisions,
        )
    }


def _fanin_waits_for_live_branch(
    record: DurableRunRecord,
    graph: Graph,
    target: str,
    decisions: tuple[GraphEdgeDecision, ...],
    roots: tuple[str, ...],
) -> bool:
    """Return whether a fan-in must wait for a still-live predecessor branch."""
    incoming = _dedupe(edge.from_node for edge in graph.edges if edge.to_node == target)
    if len(incoming) <= 1:
        return False
    resolved = _selected_predecessor_sources(record, target, decisions)
    unresolved = tuple(node_id for node_id in incoming if node_id not in resolved)
    other_roots = tuple(node_id for node_id in roots if node_id != target)
    return any(
        any(_can_reach(graph, root, predecessor) for root in other_roots)
        for predecessor in unresolved
    )


def _partition_ready_targets(
    record: DurableRunRecord,
    graph: Graph,
    next_ids: tuple[str, ...],
    decisions: tuple[GraphEdgeDecision, ...],
    paused: tuple[_FrontierItem, ...],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Partition successor targets into executable and deferred fan-in frontiers."""
    candidates = _dedupe((*_deferred_frontier(record), *_deferred_fanins(record), *next_ids))
    # Live pauses are roots too (#2724 AC1): the fold that executes an
    # independent branch while a pause parks re-derives its candidates on a
    # record whose pausing visit is long gone, so a fan-in waiting on the
    # parked branch would otherwise read as ready and join without its
    # predecessor's output.
    roots = _dedupe(
        (
            *_deferred_frontier(record),
            *next_ids,
            *(item.node_id for item in paused),
            *_parked_frontier_members(record),
        )
    )
    ready: list[str] = []
    blocked: list[str] = []
    for target in candidates:
        target_list = (
            blocked
            if _fanin_waits_for_live_branch(record, graph, target, decisions, roots)
            else ready
        )
        target_list.append(target)
    return _dedupe(ready), _dedupe(blocked)


def _with_deferred_fanins(
    record: DurableRunRecord,
    node_ids: tuple[str, ...],
) -> DurableRunRecord:
    """Persist the deferred fan-in set without changing unrelated traversal state."""
    metadata = dict(record.graph_state.metadata)
    if node_ids:
        metadata["deferred_fanins"] = list(node_ids)
    else:
        metadata.pop("deferred_fanins", None)
    state = _replace_state(record.graph_state, metadata=metadata)
    return _replace_record(record, graph_state=state)


def _timer_resume_at(result: NodeResult) -> datetime | None:
    """Return a pause deadline only when elapsed time is allowed to re-enter it."""
    reason = str((result.metadata or {}).get("paused_reason") or "")
    if reason not in TIMER_RESUMABLE_PAUSE_REASONS:
        return None
    return result.resume_at


def _parked_frontier_members(record: DurableRunRecord) -> tuple[str, ...]:
    """Frontier members still parked on a durable pause entry (#2724 AC1).

    A member is parked when the latest NodeRun for its id is non-terminal
    ``PAUSED``/``WAITING`` *and* a pause entry for it persists in the graph
    state metadata — the same two facts the settlement verbs and
    ``pending_hitl_node_ids`` re-derive, so this predicate can never disagree
    with the doors that consume it. Entries whose NodeRun moved on (answered,
    terminal) are consumed history, not live pauses.
    """
    pauses_raw = record.graph_state.metadata.get("pauses")
    if not isinstance(pauses_raw, Mapping):
        return ()
    parked_status = {RunStatus.PAUSED, RunStatus.WAITING}
    latest: dict[str, tuple[int, RunStatus]] = {}
    for node_run in record.node_runs:
        current = latest.get(node_run.node_id)
        if current is None or node_run.ordinal >= current[0]:
            latest[node_run.node_id] = (node_run.ordinal, node_run.status)
    parked_ordinals = {node_id: item[1] for node_id, item in latest.items()}
    return tuple(
        str(node_id) for node_id in pauses_raw if parked_ordinals.get(str(node_id)) in parked_status
    )


def _timer_resume_deadline(pause: object) -> datetime | None:
    """The parsed tz-aware ``resume_at`` of one persisted pause entry, if wakeable.

    A deadline is wakeable only when the pause's reason is timer-resumable —
    the same rule ``_timer_resume_at`` applies to fold-time pauses — and the
    stored ``resume_at`` parses to an aware datetime; a naive timestamp can
    never be compared against an aware moment, so it parks forever.
    """
    if not isinstance(pause, Mapping):
        return None
    pause_metadata = pause.get("metadata")
    reason = ""
    if isinstance(pause_metadata, Mapping):
        reason = str(pause_metadata.get("paused_reason") or "")
    if reason not in TIMER_RESUMABLE_PAUSE_REASONS:
        return None
    raw = pause.get("resume_at")
    if not isinstance(raw, str):
        return None
    try:
        deadline = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return deadline if deadline.tzinfo is not None else None


def _parked_wakeup_at(record: DurableRunRecord, parked: tuple[str, ...]) -> datetime | None:
    """The earliest timer waker among parked members' pause entries.

    Only timer-resumable reasons contribute — the same rule ``_timer_resume_at``
    applies to fold-time pauses — so a HITL deadline parked beside a timer wait
    never turns the parked Run into a timer-resumable one.
    """
    pauses_raw = record.graph_state.metadata.get("pauses")
    if not isinstance(pauses_raw, Mapping):
        return None
    wakeups: list[datetime] = []
    for node_id in parked:
        deadline = _timer_resume_deadline(pauses_raw.get(node_id))
        if deadline is not None:
            wakeups.append(deadline)
    return min(wakeups) if wakeups else None


def _reparked_frontier_state(
    record: DurableRunRecord,
) -> tuple[GraphExecutionState, Run, datetime | None]:
    """Re-park on persisted pause entries once no executable successor remains.

    #2724 AC1: while a pause parks, ready independent successors execute in
    the same walk (``_paused_frontier_state(..., progress_ready=True)``), so
    the fold that exhausts them owes the Run a park even though the pausing
    frontier is long gone. The pause entries recorded when the walk parked are
    the durable source: the parked members return to ``active_node_ids`` (the
    membership every settlement verb re-derives), the run transitions to
    ``PAUSED`` when any live pause is human-owned, and the wakeup is the
    earliest timer-resumable deadline among the entries.
    """
    parked = _parked_frontier_members(record)
    metadata = dict(record.graph_state.metadata)
    metadata.pop(RECOVERY_CLAIM_UNTIL_KEY, None)
    metadata.pop("deferred_frontier", None)
    state = _replace_state(
        record.graph_state,
        active_node_ids=parked,
        metadata=metadata,
    )
    pauses_raw = metadata.get("pauses", {})
    human = any(
        isinstance(pauses_raw.get(node_id), Mapping) and pauses_raw[node_id].get("kind") == "hitl"
        for node_id in parked
    )
    return state, _parked_run(record, human), _parked_wakeup_at(record, parked)


def _timer_due_pause(record: DurableRunRecord, node_id: str, moment: datetime) -> bool:
    """Whether one parked member's pause is an elapsed poll timer.

    Only timer-resumable reasons re-enter their node on a walk (the poll
    contract re-reads the world; answer-gated reasons re-dispatch and may
    never repeat an effect), and only once the pause's own absolute
    ``resume_at`` has elapsed — a future wakeup is parked time, not due work.
    """
    pauses_raw = record.graph_state.metadata.get("pauses")
    if not isinstance(pauses_raw, Mapping):
        return False
    deadline = _timer_resume_deadline(pauses_raw.get(node_id))
    return deadline is not None and deadline <= moment


def _executable_frontier(
    record: DurableRunRecord,
    frontier: tuple[str, ...],
    *,
    now: datetime | None = None,
) -> tuple[str, ...]:
    """The frontier members a walk may dispatch now (#2724 AC1).

    A progressing-parked frontier holds parked members beside the ready
    successors the same walk executes: the pause entry is durable and the
    parked NodeRun stays ``PAUSED``/``WAITING`` until a settlement verb or an
    elapsed poll timer re-queues the work, so dispatching it again would
    either re-run a person-owed visit or trip the ``_ensure_frontier_node_runs``
    guard. Two parked members stay dispatchable, both by their own durable
    evidence: a pause whose reason is timer-resumable and whose ``resume_at``
    has elapsed (the poll re-entry the timer sweep walked in for), and any
    member a settlement verb already re-queued (its pause entry is consumed,
    so it is not parked here at all). Members without a NodeRun yet (fresh
    work) are never parked and stay dispatchable.
    """
    parked = _parked_frontier_members(record)
    if not parked:
        return frontier
    moment = now if now is not None else datetime.now(UTC)
    executable: list[str] = []
    for node_id in frontier:
        if node_id not in parked or _timer_due_pause(record, node_id, moment):
            executable.append(node_id)
    return tuple(executable)


def _paused_frontier_state(
    record: DurableRunRecord,
    paused: tuple[_FrontierItem, ...],
    next_ids: tuple[str, ...],
    decisions: tuple[GraphEdgeDecision, ...],
    *,
    progress_ready: bool = False,
) -> tuple[GraphExecutionState, Run, datetime | None]:
    """Build the parked-frontier record parts: paused members active, rest deferred.

    The parked state keeps only the paused members in ``active_node_ids``,
    persists their pause entries, and defers routed successors (plus any
    previously deferred work) until the pause settles. Run and wakeup are
    returned alongside so the advancing and pausing folds share one parked
    state contract.

    With ``progress_ready`` (#2724 AC1) ready routed successors are *not*
    deferred: an independent branch must finish while the human pause is
    unanswered, not only after settlement. They join ``active_node_ids`` so the
    same walk executes them, the run stays ``RUNNING`` — settlement refuses on
    a non-``PAUSED`` run, and the walk re-parks through
    ``_reparked_frontier_state`` the moment no executable successor remains —
    and ``resume_at`` is held back because a ``RUNNING`` run with a future
    timestamp would be misread by recovery as another worker's live claim.
    Only the pause-only fold passes the flag: the failure fold (#2721 AC3)
    keeps deferring retries and their routed successors behind the parked
    interaction, which is the behavior its own suite pins.
    """
    metadata = dict(record.graph_state.metadata)
    metadata.pop(RECOVERY_CLAIM_UNTIL_KEY, None)
    pause_entries = _merged_pause_entries(metadata, paused)
    metadata["pauses"] = pause_entries
    metadata["pause"] = pause_entries[paused[0].node_id]

    combined_next = _dedupe(next_ids)
    if progress_ready and combined_next:
        metadata.pop("deferred_frontier", None)
        state = _replace_state(
            record.graph_state,
            active_node_ids=(*_dedupe(item.node_id for item in paused), *combined_next),
            edge_decisions=(*record.graph_state.edge_decisions, *decisions),
            metadata=metadata,
        )
        # The walk stays active while ready work executes, so the persisted run
        # status must say RUNNING even when this fold reloaded a record whose
        # reactivation was never persisted (a skipped frontier member dispatches
        # no NodeRun checkpoint): _running_run is the canonical normalizer.
        return state, _running_run(record.run), None

    if combined_next:
        metadata["deferred_frontier"] = list(combined_next)
    else:
        metadata.pop("deferred_frontier", None)

    state = _replace_state(
        record.graph_state,
        active_node_ids=tuple(item.node_id for item in paused),
        edge_decisions=(*record.graph_state.edge_decisions, *decisions),
        metadata=metadata,
    )
    human = any(_is_human_pause(item.result) for item in paused)
    resume_at = _earliest_resume(_timer_resume_at(item.result) for item in paused)
    return state, _parked_run(record, human), resume_at


def _merged_pause_entries(
    metadata: Mapping[str, object],
    paused: tuple[_FrontierItem, ...],
) -> dict[str, object]:
    """Persisted pause entries merged under the frontier's fresh pause entries.

    Fresh entries win per node: a re-dispatched member's newest pause is the
    one the settlement verbs must re-derive membership from.
    """
    entries: dict[str, object] = {item.node_id: _pause_entry(item.result) for item in paused}
    existing = metadata.get("pauses", {})
    if isinstance(existing, Mapping):
        entries = {**dict(existing), **entries}
    return entries


def _parked_run(record: DurableRunRecord, human: bool) -> Run:
    """The parked run transition: PAUSED when a human owns a pause, WAITING otherwise.

    Identity re-park: a fold that reloaded a record whose reactivation was
    never persisted (its frontier dispatched nothing) re-parks onto the same
    status, and the persisted status is already the parked one — the lifecycle
    table has no self-transition, and none is owed.
    """
    target = RunStatus.PAUSED if human else RunStatus.WAITING
    if record.run.status is target:
        return record.run
    return transition_run(_running_run(record.run), target)


async def _checkpoint_paused_frontier(
    record: DurableRunRecord,
    paused: tuple[_FrontierItem, ...],
    next_ids: tuple[str, ...],
    decisions: tuple[GraphEdgeDecision, ...],
    *,
    store: DurableRunStore,
) -> DurableRunRecord:
    """Persist paused siblings together with successors deferred until resume."""
    state, run, resume_at = _paused_frontier_state(record, paused, next_ids, decisions)
    return await _checkpoint(
        record,
        store=store,
        run=run,
        graph_state=state,
        resume_at=resume_at,
    )


async def _checkpoint_next_frontier(
    record: DurableRunRecord,
    next_ids: tuple[str, ...],
    decisions: tuple[GraphEdgeDecision, ...],
    *,
    store: DurableRunStore,
) -> DurableRunRecord:
    """Persist the next executable frontier and advance the traversal cycle."""
    metadata = dict(record.graph_state.metadata)
    combined_next = _dedupe(next_ids)
    metadata.pop("pause", None)
    metadata.pop("pauses", None)
    metadata.pop("deferred_frontier", None)
    state = _replace_state(
        record.graph_state,
        active_node_ids=combined_next,
        cycle=record.graph_state.cycle + 1,
        edge_decisions=(*record.graph_state.edge_decisions, *decisions),
        metadata=metadata,
    )
    return await _checkpoint(
        record,
        store=store,
        graph_state=state,
        resume_at=None,
    )


def _visit_budget(spec: GraphNode) -> int:
    """How many times this node may be attempted, from its own policy.

    One by default, which is exactly today's behaviour: a graph that says
    nothing about retries gets none. It is a node policy rather than an
    executor setting because whether work is safe to repeat is a property of
    the work -- a node with an external side effect and a node calling a tool
    that can fail do not want the same answer, and one executor-wide number
    would have to be wrong for one of them.

    A non-positive or unparseable value is one try, not zero: refusing to run
    the node at all is a stranger reading of "retries" than declining to repeat
    it, and a typo in a policy must not silently skip work. The ceiling is not
    a tuning knob -- a graph asking for a thousand tries has a bug, and
    honouring it would turn one node into an unbounded loop inside a frontier
    nothing else can see past.
    """
    try:
        declared = int(spec.policies.get("max_attempts", 1))
    except (TypeError, ValueError):
        return 1
    return max(1, min(declared, MAX_NODE_VISITS))


def _may_revisit_after(prior_state: GraphExecutionState, item: _FrontierItem) -> bool:
    """Whether this failed node has a try left under its executable contract.

    A retry here is the node's **next visit** -- a new NodeRun, with its own
    Attempt -- not a second Attempt under the one that just completed. The
    distinction is the whole reason the Attempt firewall refuses to redispatch
    a completed Attempt: completion means the physical work ran, side effects
    and all. A node that ran and did not succeed is a *logical* failure, and
    asking for it again is asking for another visit.

    Transport failures never reach this decision. A 429 or a 5xx is the call
    not landing rather than the work failing, and `maistro.resilience`
    classifies and retries those beneath the Attempt, where repeating is safe
    because nothing was accomplished yet.
    """
    if not item.replay_semantics.retryable:
        return False
    # EFFECT_KEY is a contract, not a descriptive label: the node must have
    # supplied a concrete logical key at execution time. Missing keys fail
    # closed because the executor cannot prove replay safety on its own.
    if item.replay_semantics is ReplaySemantics.EFFECT_KEY and not item.effect_key:
        return False
    visits = prior_state.visit_counts.get(item.node_id, 0)
    return visits < _visit_budget(item.spec)


def first_exhausted_failure(
    prior_state: GraphExecutionState, failures: tuple[_FrontierItem, ...]
) -> _FrontierItem | None:
    """The failure with no visit left, if any -- the one that fails the Run.

    All or nothing, deliberately. One node in a frontier with no budget left
    fails the Run now rather than after its neighbours have spent theirs --
    the Run is going to fail either way, and the extra work would be spent on
    a result nobody will read.

    Shared by both folds rather than written twice. Two spellings of "may this
    node be tried again" is the shape of defect #44 exists to remove, at the
    scale of one rule: they would agree today and diverge on whichever budget
    question is asked next.
    """
    return next((item for item in failures if not _may_revisit_after(prior_state, item)), None)


async def _fold_failures(
    record: DurableRunRecord,
    failures: tuple[_FrontierItem, ...],
    *,
    store: DurableRunStore,
) -> DurableRunRecord:
    """Fail the Run, or send back the nodes whose own policy says try again."""
    exhausted = first_exhausted_failure(record.graph_state, failures)
    if exhausted is not None:
        return await _mark_failed(
            record,
            error_code=exhausted.result.error_code or "NodeFailure",
            error_message=exhausted.result.error_message or f"node {exhausted.node_id} failed",
            store=store,
        )
    return await _checkpoint_next_frontier(
        record,
        tuple(item.node_id for item in failures),
        (),
        store=store,
    )


def _dedupe(values: Iterable[str]) -> tuple[str, ...]:
    """Deduplicate node identifiers while preserving deterministic encounter order."""
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        node_id = str(value)
        if node_id not in seen:
            seen.add(node_id)
            result.append(node_id)
    return tuple(result)


def _is_human_pause(result: NodeResult) -> bool:
    """Return whether a node result represents a human-in-the-loop pause."""
    return str((result.metadata or {}).get("paused_reason") or "") in HUMAN_PAUSE_REASONS


def _pause_entry(result: NodeResult) -> dict[str, object]:
    """Build persisted pause metadata for one waiting frontier NodeRun."""
    return {
        "kind": "hitl" if _is_human_pause(result) else "wait",
        "metadata": dict(result.metadata or {}),
        "resume_at": result.resume_at.isoformat() if result.resume_at else None,
    }


def _earliest_resume(values: Iterable[datetime | None]) -> datetime | None:
    """Return the earliest resumable timestamp among paused frontier members."""
    present = [value for value in values if value is not None]
    return min(present) if present else None


async def _finish_walk(
    record: DurableRunRecord,
    *,
    store: DurableRunStore,
    max_steps: int,
) -> DurableRunRecord:
    """Terminalize graph traversal when no executable or deferred frontier remains."""
    if record.graph_state.active_node_ids:
        return await _mark_failed(
            record,
            error_code="StepBudgetExhausted",
            error_message=(
                f"run exceeded max_steps={max_steps} with frontier "
                f"{record.graph_state.active_node_ids!r} still pending; the graph may cycle"
            ),
            store=store,
        )
    return await _mark_completed(record, store=store)


def _entry_node(graph: Graph) -> str:
    """Resolve the canonical graph entry node identifier."""
    explicit = graph.metadata.get("entry_node") or graph.metadata.get("entry")
    if explicit:
        node_id = str(explicit)
        if _node_spec(graph, node_id) is None:
            raise ValueError(f"Graph entry node {node_id!r} does not exist")
        return node_id
    if not graph.nodes:
        raise ValueError("Graph has no nodes")
    incoming = {edge.to_node for edge in graph.edges}
    roots = [node.node_id for node in graph.nodes if node.node_id not in incoming]
    return roots[0] if roots else graph.nodes[0].node_id


def _node_spec(graph: Graph, node_id: str) -> GraphNode | None:
    """Resolve the immutable node specification for a graph node identifier."""
    return next((node for node in graph.nodes if node.node_id == node_id), None)


def _latest_nonterminal_node_run_index(
    record: DurableRunRecord,
    node_id: str,
) -> int | None:
    """Find the latest unfinished canonical NodeRun for a graph node."""
    for index in range(len(record.node_runs) - 1, -1, -1):
        node_run = record.node_runs[index]
        if node_run.node_id == node_id and node_run.status not in TERMINAL_RUN_STATUSES:
            return index
    return None


async def _ensure_frontier_node_runs(
    record: DurableRunRecord,
    frontier: tuple[str, ...],
    *,
    store: DurableRunStore,
    run_store: RunStore | None = None,
) -> tuple[DurableRunRecord, tuple[NodeRun, ...]]:
    """Resume or create one canonical running NodeRun per frontier member."""
    node_runs = list(record.node_runs)
    visit_counts = dict(record.graph_state.visit_counts)
    selected: list[NodeRun] = []
    changed = False

    for node_id in frontier:
        search_record = _replace_record(record, node_runs=tuple(node_runs))
        existing_index = _latest_nonterminal_node_run_index(search_record, node_id)
        if existing_index is not None:
            node_run = node_runs[existing_index]
            if node_run.status in {RunStatus.QUEUED, RunStatus.WAITING}:
                node_run = transition_node_run(node_run, RunStatus.RUNNING)
                node_runs[existing_index] = node_run
                changed = True
            elif node_run.status is RunStatus.PAUSED:
                raise ValueError("paused NodeRun must receive HITL input before execution")
            selected.append(node_run)
            continue

        node_run = await _new_node_run(
            record,
            node_id,
            ordinal=len(node_runs) + 1,
            run_store=run_store,
            known=frozenset(item.node_run_id for item in node_runs),
        )
        node_runs.append(node_run)
        selected.append(node_run)
        visit_counts[node_id] = visit_counts.get(node_id, 0) + 1
        changed = True

    if changed:
        state = _replace_state(record.graph_state, visit_counts=visit_counts)
        record = await _checkpoint(
            record,
            store=store,
            graph_state=state,
            node_runs=tuple(node_runs),
        )
    return record, tuple(selected)


def _value_at_path(value: object, path: str) -> object:
    """Resolve a dotted data path against nested mapping values."""
    for part in path.split("."):
        if isinstance(value, BaseModel):
            value = getattr(value, part, MISSING)
        elif isinstance(value, Mapping):
            value = value.get(part, MISSING)
        else:
            return MISSING
        if value is MISSING:
            return value
    return value


def _predicate_namespace(graph: Graph, node_id: str) -> str | None:
    """Build the predicate namespace exposed to conditional edge evaluation."""
    spec = _node_spec(graph, node_id)
    if spec is None:
        return None
    for value in (
        spec.metadata.get("role"),
        spec.metadata.get("agent_role"),
        spec.node_id,
        spec.node_type,
    ):
        token = str(value or "").lower().rsplit(".", 1)[-1]
        namespace = _PREDICATE_NAMESPACE_ALIASES.get(token)
        if namespace is not None:
            return namespace
    return None


def _completed_predicate_state(
    graph: Graph,
    record: DurableRunRecord | None,
) -> dict[str, object]:
    """Build predicate state from previously completed NodeRun outputs."""
    state: dict[str, object] = {}
    if record is None:
        return state
    for node_run in record.node_runs:
        if node_run.status is not RunStatus.COMPLETED or node_run.result is None:
            continue
        namespace = _predicate_namespace(graph, node_run.node_id)
        if namespace is not None:
            state[namespace] = node_run.result
    return state


def _merge_current_predicate_state(
    state: dict[str, object],
    graph: Graph,
    current_id: str,
    result: NodeResult,
) -> dict[str, object]:
    """Overlay current-frontier results onto prior predicate state."""
    output = result.output
    dumped = output.model_dump() if isinstance(output, BaseModel) else output
    if isinstance(dumped, Mapping):
        for slot in ("plan", "code", "review"):
            value = dumped.get(slot, MISSING)
            if value is not MISSING:
                state[slot] = value
    namespace = _predicate_namespace(graph, current_id)
    if namespace is not None and output is not None:
        state[namespace] = output
    return state


def _predicate_state(
    graph: Graph,
    current_id: str,
    result: NodeResult,
    record: DurableRunRecord | None,
) -> dict[str, object]:
    """Build the complete deterministic predicate state for edge routing."""
    return _merge_current_predicate_state(
        _completed_predicate_state(graph, record),
        graph,
        current_id,
        result,
    )


def _result_value(
    result: NodeResult,
    path: str,
    *,
    predicate_state: dict[str, object] | None = None,
) -> object:
    """Extract the value used by result-based edge conditions."""
    parts = path.split(".", 1)
    if len(parts) == 2 and predicate_state is not None:
        namespace, remainder = parts
        if namespace in predicate_state:
            return _value_at_path(predicate_state[namespace], remainder)
    return _value_at_path(result.output, path)


def _result_matches_condition(
    condition: str,
    result: NodeResult,
    *,
    predicate_state: dict[str, object] | None = None,
) -> bool:
    """Evaluate a result comparison condition against one node outcome."""
    return evaluate_predicate(
        condition,
        lambda path: _result_value(
            result,
            path,
            predicate_state=predicate_state,
        ),
    )


def _edge_parallel(edge: Any) -> bool:
    """Return whether an edge participates in parallel fan-out routing."""
    return bool(edge.metadata.get("parallel", False))


def _next_nodes(
    graph: Graph,
    current_id: str,
    source_node_run_id: str,
    result: NodeResult,
    record: DurableRunRecord | None = None,
) -> tuple[tuple[str, ...], tuple[GraphEdgeDecision, ...]]:
    """Select first eligible sequential edge plus every eligible parallel edge."""
    predicate_state = _predicate_state(graph, current_id, result, record)
    decisions: list[GraphEdgeDecision] = []
    targets: list[str] = []
    sequential_selected = False
    cycle = record.graph_state.cycle if record is not None else 0

    for edge in graph.edges:
        if edge.from_node != current_id:
            continue
        eligible = edge.condition is None or _result_matches_condition(
            edge.condition,
            result,
            predicate_state=predicate_state,
        )
        parallel = _edge_parallel(edge)
        selected = eligible and (parallel or not sequential_selected)
        if selected:
            targets.append(edge.to_node)
            if not parallel:
                sequential_selected = True
        decisions.append(
            GraphEdgeDecision(
                edge_id=edge.edge_id,
                source_node_id=current_id,
                source_node_run_id=source_node_run_id,
                target_node_id=edge.to_node,
                selected=selected,
                cycle=cycle,
                condition=edge.condition,
            )
        )
    return _dedupe(targets), tuple(decisions)


def _next_node(
    graph: Graph,
    current_id: str,
    source_node_run_id: str,
    result: NodeResult,
    record: DurableRunRecord | None = None,
) -> tuple[str | None, tuple[GraphEdgeDecision, ...]]:
    """Return the first selected sequential successor for compatibility callers."""
    targets, decisions = _next_nodes(
        graph,
        current_id,
        source_node_run_id,
        result,
        record,
    )
    return (targets[0] if targets else None), decisions


def _initial_inputs(record: DurableRunRecord) -> dict[str, Any]:
    """Return the immutable launch inputs recorded for the graph run."""
    value = record.graph_state.metadata.get("initial_inputs", {})
    return dict(value) if isinstance(value, Mapping) else {}


def _resolve_inputs(
    graph: Graph,
    record: DurableRunRecord,
    current: NodeRun,
    spec: GraphNode,
) -> dict[str, Any]:
    """Merge selected immediate-predecessor outputs for deterministic fan-in."""
    static_inputs = {**spec.parameters, **spec.inputs}
    if record.graph_state.cycle == 0:
        return {**static_inputs, **_initial_inputs(record)}

    source_run_ids = [
        decision.source_node_run_id
        for decision in _selected_predecessor_decisions(
            record,
            current.node_id,
            before_ordinal=current.ordinal,
        )
    ]
    results_by_id = {node_run.node_run_id: node_run.result for node_run in record.node_runs}
    upstream: dict[str, Any] = {}
    for source_run_id in source_run_ids:
        output = results_by_id.get(source_run_id)
        if isinstance(output, Mapping):
            upstream.update(dict(output))
    if source_run_ids:
        return {**static_inputs, **upstream}
    return {**static_inputs, **_initial_inputs(record)}


def _merge_changed_mapping(
    base: Mapping[str, Any],
    current: Mapping[str, Any],
    merged: dict[str, Any],
) -> None:
    """Merge only mapping values changed by a completed frontier member."""
    for key in set(base) | set(current):
        if key not in current:
            if key in base:
                merged.pop(key, None)
        elif key not in base or current[key] != base[key]:
            merged[key] = current[key]


def _merge_frontier_blackboards(
    record: DurableRunRecord,
    items: tuple[_FrontierItem, ...],
) -> DurableRunRecord:
    """Merge sibling blackboard deltas in deterministic frontier order."""
    base_snapshot = dict(record.graph_state.blackboard_snapshot)
    base_metadata = dict(base_snapshot.get("metadata") or {})
    base_annotations = dict(base_snapshot.get("node_annotations") or {})
    metadata = dict(base_metadata)
    annotations = dict(base_annotations)

    for item in items:
        blackboard = item.ctx.blackboard
        if blackboard is None:
            continue
        current_metadata = dict(getattr(blackboard, "metadata", {}) or {})
        current_annotations = dict(getattr(blackboard, "node_annotations", {}) or {})
        _merge_changed_mapping(base_metadata, current_metadata, metadata)
        _merge_changed_mapping(base_annotations, current_annotations, annotations)

    snapshot = dict(base_snapshot)
    snapshot["metadata"] = metadata
    snapshot["node_annotations"] = annotations
    return _replace_record(
        record,
        graph_state=_replace_state(
            record.graph_state,
            blackboard_snapshot=snapshot,
        ),
    )


def _actually_spawned(kind: str, result: NodeResult) -> bool:
    """Return whether a node result represents a synthetic spawn that was dispatched."""
    # A synth node that dispatched nothing fails without spending a level; one
    # whose dispatched child failed also fails (#1193), but the child ran, so
    # its NodeResult metadata still records the spawn.
    if kind == "agent.synth_dag":
        return bool(getattr(result.output, "dispatched", False)) or bool(
            result.metadata.get("dispatched")
        )
    return True


def _maybe_increment_synth_depth(
    record: DurableRunRecord,
    spec: GraphNode,
    result: NodeResult,
) -> DurableRunRecord:
    """Increment synthesis depth only when the node actually spawned work."""
    if spec.node_type not in _DEPTH_INCREMENTING_KINDS or not _actually_spawned(
        spec.node_type,
        result,
    ):
        return record
    snapshot = dict(record.graph_state.blackboard_snapshot)
    metadata = dict(snapshot.get("metadata") or {})
    metadata["synth_depth"] = int(metadata.get("synth_depth", 0)) + 1
    snapshot["metadata"] = metadata
    state = _replace_state(record.graph_state, blackboard_snapshot=snapshot)
    return _replace_record(record, graph_state=state)


def _detach_json_mapping(value: Mapping[str, Any]) -> dict[str, Any]:
    """Ordinary, independently mutable JSON containers for frozen graph state."""
    thawed = thaw_json_value(value)
    return dict(thawed) if isinstance(thawed, Mapping) else {}


def _current_pause_carry(record: DurableRunRecord, node_id: str) -> dict[str, Any] | None:
    """Carry this node's own current persisted pause entry, or None when absent.

    Selection reads only ``graph_state.metadata['pauses'][node_id]`` — never the
    singleton ``metadata['pause']`` (which names whichever frontier member
    checkpointed first, i.e. often a sibling) and never another node's entry.
    A current entry outranks any answered pause stamped under
    ``hitl_answers[node_id]['_pause']``: the answer belongs to an older visit,
    so a newer elapsed pause on the same node must not be replaced by it.

    Absence of the pauses key is absence. A present entry that is not a JSON
    object — including ``None`` — is corrupt evidence and raises rather than
    silently borrowing a stale answer or a sibling's pause. Metadata detaches
    through the public ``thaw_json_value`` so the node receives containers it
    may mutate without touching the frozen record; the wrapper ``resume_at``
    is stamped last and therefore wins any same-name inner value.
    """
    state_metadata = record.graph_state.metadata
    if "pauses" not in state_metadata:
        return None
    pauses = state_metadata["pauses"]
    if not isinstance(pauses, Mapping):
        raise ValueError(
            f"run {record.run_id!r} graph state pauses must be a JSON object, "
            f"got {type(pauses).__name__}"
        )
    if node_id not in pauses:
        return None
    entry = pauses[node_id]
    if not isinstance(entry, Mapping):
        raise ValueError(
            f"run {record.run_id!r} node {node_id!r} has a corrupt persisted "
            f"pause entry: expected a JSON object, got {type(entry).__name__}"
        )
    if "metadata" in entry:
        pause_metadata = entry["metadata"]
        if not isinstance(pause_metadata, Mapping):
            raise ValueError(
                f"run {record.run_id!r} node {node_id!r} persisted pause "
                f"metadata must be a JSON object, got {type(pause_metadata).__name__}"
            )
        carried = _detach_json_mapping(pause_metadata)
    else:
        carried = {}
    carried["resume_at"] = entry.get("resume_at")
    return carried


def _answered_pause_carry(answered: Mapping[str, Any]) -> dict[str, Any] | None:
    """Carry the server-stamped ``_pause`` of an answered HITL visit.

    The pre-existing fallback for records whose node has no current pause
    entry: the executor copies the pause payload the durable answer seam
    stamped (see ``stores.answer_record``), preserving current answer
    behavior, with the same detached JSON copying as the current-entry path.
    """
    pause = answered.get("_pause")
    if not isinstance(pause, Mapping):
        return None
    pause_metadata = pause.get("metadata")
    carried = _detach_json_mapping(pause_metadata) if isinstance(pause_metadata, Mapping) else {}
    carried["resume_at"] = pause.get("resume_at")
    return carried


def _supervision_context(
    metadata: dict[str, Any],
    record: DurableRunRecord,
    node_id: str,
    spec: GraphNode,
) -> None:
    """Surface verification-supervision decisions in the node's context.

    Two channels (epic M4-I):

    - *Escalation*: when supervision withheld a prior visit for missing its
      quality floor, the re-visit must run the ladder rung the executor
      chose — the node honors it or ignores it, but it must be able to see
      the decision. The *first* visit under a declared ladder is seeded with
      the cheapest rung, so cheap-first starts the ladder rather than the
      node's ambient default model: with the start seeded, "no supervision
      state yet" provably means the cheapest rung ran, which is exactly the
      premise the escalation fold escalates from. The seed rides its own
      key — it is the ladder's beginning, not a supervision decision — so a
      node's stronger first-visit rules (the vision alias an image
      observation demands) still outrank it, while a supervision
      escalation stays final.
    - *Pause carry*: a resumed visit re-enters the node with the metadata
      its pause checkpointed, so the resume continues the same logical work.
    """
    escalation = record.graph_state.metadata.get("escalations", {}).get(node_id)
    if isinstance(escalation, Mapping) and escalation.get("model"):
        metadata[ESCALATED_MODEL_CONTEXT_KEY] = str(escalation["model"])
    else:
        declared = escalation_from_policy(spec.policies)
        if declared is not None:
            metadata[LADDER_START_CONTEXT_KEY] = declared[0].cheapest
    carried = _current_pause_carry(record, node_id)
    if carried is None:
        answered = record.hitl_answers.get(node_id)
        carried = _answered_pause_carry(answered) if isinstance(answered, Mapping) else None
    if carried is not None:
        metadata[RESUMED_PAUSE_KEY] = carried


def _drain_steering_queue(metadata: dict[str, Any]) -> None:
    """Move parked ``_steering_queue`` entries onto ``_steering`` for this visit."""
    raw_queue = metadata.pop("_steering_queue", None)
    if not isinstance(raw_queue, list) or not raw_queue:
        return
    queue = SteeringQueue()
    for entry in raw_queue:
        if isinstance(entry, str) and entry:
            queue.steer(entry)
    drained = queue.drain()
    if drained:
        metadata["_steering"] = drained


def _prepare_traversal_blackboard(snapshot: Mapping[str, Any]) -> Any:
    """Hydrate the durable blackboard and apply CONNECT traversal helpers (#2314).

    Steering guidance parked under ``metadata['_steering_queue']`` is drained
    into ``metadata['_steering']`` for the visit. :class:`ContextCompactor` and
    :func:`run_scout` stay process-reachable on this path, but we do **not**
    auto-compact every visit — ``_simple_compact`` stringifies large metadata
    values and would erase creative-graph ``shared_context`` dicts (#775).
    """
    from maistro.graph.types import GraphBlackboard

    metadata = dict(snapshot.get("metadata") or {})
    _drain_steering_queue(metadata)
    blackboard = GraphBlackboard(
        task_objective=str(snapshot.get("task_objective") or ""),
        workspace=str(snapshot.get("workspace") or ""),
        metadata=metadata,
        node_annotations=dict(snapshot.get("node_annotations") or {}),
    )
    # Keep ContextCompactor on this import edge without compacting the live
    # snapshot. ``should_compact`` → ``model_dump_json`` raises on
    # ``mappingproxy`` metadata in durable snapshots; probing a fresh empty
    # board avoids that while still marking ``should_compact`` used.
    # Auto-compact would also stringify large dict metadata and erase
    # creative-graph ``shared_context``.
    _ = ContextCompactor().should_compact(
        GraphBlackboard(task_objective="", workspace="", metadata={}, node_annotations={})
    )
    assert _DURABLE_TRAVERSAL_HELPERS[0] is ContextCompactor
    assert _DURABLE_TRAVERSAL_HELPERS[-1] is run_scout
    return blackboard


def _build_ctx(record: DurableRunRecord, node_id: str, spec: GraphNode) -> NodeContext:
    """Build the runtime execution context for one canonical NodeRun."""
    snapshot = record.graph_state.blackboard_snapshot
    try:
        blackboard = _prepare_traversal_blackboard(snapshot)
    except Exception:
        blackboard = None
    try:
        synth_depth = dict(snapshot.get("metadata") or {}).get("synth_depth", 0)
    except (TypeError, ValueError):
        synth_depth = 0
    metadata: dict[str, Any] = {
        "hitl_answers": dict(record.hitl_answers),
        "synth_depth": synth_depth,
    }
    _supervision_context(metadata, record, node_id, spec)
    return NodeContext(
        run_id=record.run_id,
        dag_id=record.run.graph.graph_id,
        node_id=node_id,
        user_id=record.run.accounting_principal_id,
        workspace_id=record.run.workspace_id,
        project_id=record.run.project_id,
        blackboard=blackboard,
        metadata=metadata,
    )


def _replace_node_run(
    record: DurableRunRecord,
    updated: NodeRun,
) -> DurableRunRecord:
    """Return a NodeRun with selected lifecycle or result fields replaced."""
    node_runs = list(record.node_runs)
    for index, node_run in enumerate(node_runs):
        if node_run.node_run_id == updated.node_run_id:
            node_runs[index] = updated
            return _replace_record(record, node_runs=tuple(node_runs))
    raise KeyError(updated.node_run_id)


def _result_output(result: NodeResult) -> object | None:
    """Normalize a node execution result into its persisted output mapping."""
    output = result.output
    if isinstance(output, BaseModel):
        return output.model_dump(mode="json")
    return output


def _clear_pause_metadata(state: GraphExecutionState) -> GraphExecutionState:
    """Remove pause metadata after the corresponding frontier has resumed."""
    metadata = dict(state.metadata)
    metadata.pop("pause", None)
    metadata.pop("pauses", None)
    return _replace_state(state, metadata=metadata)


async def _mark_completed(
    record: DurableRunRecord,
    *,
    store: DurableRunStore,
) -> DurableRunRecord:
    """Terminalize a successful NodeRun and persist its normalized output."""
    work_owed = bool(
        record.graph_state.active_node_ids or _deferred_frontier(record) or _deferred_fanins(record)
    )
    target = derive_run_terminal_status(record.node_runs, work_owed=work_owed)
    if target is None:
        raise ValueError("cannot terminalize a Graph Run while logical frontier work is owed")
    result, error = terminal_run_payload(record.node_runs, target)
    run = transition_run(record.run, target, result=result, error=error)
    state = _replace_state(record.graph_state, active_node_ids=())
    return await _checkpoint(
        record,
        store=store,
        run=run,
        graph_state=state,
        resume_at=None,
    )


def _running_run(run: Run) -> Run:
    """Return the parent Run in its canonical running lifecycle state."""
    if run.status is RunStatus.RUNNING:
        return run
    if run.status is RunStatus.PAUSED:
        run = transition_run(run, RunStatus.QUEUED)
    if run.status is RunStatus.CREATED:
        run = transition_run(run, RunStatus.QUEUED)
    if run.status in {RunStatus.QUEUED, RunStatus.WAITING}:
        return transition_run(run, RunStatus.RUNNING)
    return run


def _settle_open_node_runs(
    record: DurableRunRecord,
    run_target: RunStatus,
) -> DurableRunRecord:
    """Settle every open NodeRun because the parent Run is terminalizing.

    The *rule* — what an open node settles to, and what its error says — is
    `settle_open_node_run`'s, shared with the canonical stores
    (ADR-082426-a47f). Only the walk is local, because a durable Graph run
    holds its NodeRuns in one checkpointed record rather than as rows.

    ``run_target`` is passed rather than assumed. This used to write "cancelled
    because the durable run failed" on both paths, so a *cancelled* Run's nodes
    claimed it had failed.
    """
    node_runs = list(record.node_runs)
    changed = False
    for index, node_run in enumerate(node_runs):
        if node_run.status in TERMINAL_RUN_STATUSES:
            continue
        node_runs[index] = settle_open_node_run(node_run, run_target)
        changed = True
    if not changed:
        return record
    return _replace_record(record, node_runs=tuple(node_runs))


async def _mark_failed(
    record: DurableRunRecord,
    *,
    error_code: str,
    error_message: str,
    store: DurableRunStore,
    run_store: RunStore | None = None,
) -> DurableRunRecord:
    """Terminalize the parent Run and reconcile unfinished NodeRuns after failure.

    Mirrors here rather than at the call site because this is a terminal exit
    the walk does not come back from: a Run left RUNNING on the spine because
    its graph failed is work nothing will ever recover, since recovery only
    looks at what the store says is still open.
    """
    record = _settle_open_node_runs(record, RunStatus.FAILED)
    run = _running_run(record.run)
    error = f"{error_code}: {sanitize_failure_message(error_message)}"[:512]
    if run.status is not RunStatus.RUNNING:
        raise ValueError(f"cannot fail run in status {run.status!r}")
    run = transition_run(run, RunStatus.FAILED, error=error)
    state = _replace_state(record.graph_state, active_node_ids=())
    failed = await _checkpoint(
        record,
        store=store,
        run=run,
        graph_state=state,
    )
    await mirror_lifecycle(failed, run_store=run_store)
    return failed


__all__ = ["NodeResolver", "resume_durable_graph", "run_durable_graph"]
