"""Stores for canonical durable graph checkpoints."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from maistro.graph.execution_state import GraphExecutionState, thaw_json_value
from maistro.graph.nodes.base import (
    PAUSE_AWAITING_HARNESS,
    PAUSE_AWAITING_REMOTE_DELEGATION,
)
from maistro.runs.fence import (
    FenceDecision,
    FenceDecisionKind,
    FenceNotWaitingError,
    FenceRedirectTarget,
    build_fence_decision,
)
from maistro.runs.lifecycle import settle_open_node_run, transition_node_run, transition_run
from maistro.runs.model import TERMINAL_RUN_STATUSES, NodeRun, Run, RunStatus
from maistro.sqlite_schema import (
    execute_schema_script_sync,
    serialized_schema_upgrade_sync,
)

from .fair_scan import DEFAULT_MAX_INSPECTED, ScanPage, cursor_time
from .hitl import (
    CLEANUP_HITL_REASON,
    CLEANUP_WORKER_ID,
    HITL_EXPIRY_ANNOUNCEMENT_KEY,
    HitlAuthorization,
    HitlDeadlineElapsed,
    HitlDeadlinePending,
    earliest_hitl_deadline,
    hitl_authorization_covers,
    hitl_deadline,
    hitl_pause,
    record_has_hitl_pause,
    require_hitl_authorization,
    require_user_hitl_decision,
    settlement_time,
)
from .types import DurableRunRecord

_VERDICT_NODE_TYPES = frozenset(
    {
        "human.approve_draft",
        "human.delegate_to_role",
        "human.review_and_edit",
    }
)

_FENCE_NODE_TYPE = "human.fence_decision"


def _in_scope(
    record: DurableRunRecord,
    *,
    status: RunStatus,
    project_id: str | None,
    workspace_id: str | None,
) -> bool:
    """Whether one record satisfies the soft scope axes a listing was given."""
    if record.run.status is not status:
        return False
    if project_id is not None and record.run.project_id != project_id:
        return False
    return workspace_id is None or record.run.workspace_id == workspace_id


def _paused_hitl_records(
    records: Iterable[DurableRunRecord],
    *,
    project_id: str | None,
    workspace_id: str | None,
) -> list[DurableRunRecord]:
    """PAUSED records whose durable frontier holds a human pause (#1109).

    The shared eligibility filter behind ``list_hitl_paused``: scope axes
    through :func:`_in_scope`, pause-kind through the projection's own
    authority (`record_has_hitl_pause`), so the query never bounds a generic
    PAUSED prefix.
    """
    return [
        record
        for record in records
        if _in_scope(
            record,
            status=RunStatus.PAUSED,
            project_id=project_id,
            workspace_id=workspace_id,
        )
        and record_has_hitl_pause(record)
    ]


def _created_cursor(record: DurableRunRecord) -> tuple[str, str]:
    """The ``(created_at, run_id)`` keyset position of one record."""
    return (cursor_time(record.run.created_at), record.run_id)


def _clone(record: DurableRunRecord) -> DurableRunRecord:
    return DurableRunRecord.model_validate_json(record.model_dump_json())


def _graph_node(record: DurableRunRecord, node_id: str) -> Any:
    """The graph snapshot's node for ``node_id``, or ``None`` if absent."""
    return next(
        (
            candidate
            for candidate in record.run.graph.materialize().nodes
            if candidate.node_id == node_id
        ),
        None,
    )


def _is_malformed_verdict_answer(
    record: DurableRunRecord,
    node_id: str,
    answer: Mapping[str, Any],
) -> bool:
    """Keep malformed verdict submissions on the durable HITL pause.

    The graph snapshot identifies the three verdict nodes without making the
    store guess that every human answer has a ``verdict`` field. The node
    remains the authority for interpreting the answer; this only prevents an
    invalid submission from making a paused Run runnable.
    """
    node = _graph_node(record, node_id)
    if node is None or node.node_type not in _VERDICT_NODE_TYPES:
        return False
    verdict = answer.get("verdict")
    return not isinstance(verdict, str) or not verdict.strip()


def _is_unsettled_fence_answer(record: DurableRunRecord, node_id: str) -> bool:
    """A plain answer arrived for a waiting fence NodeRun.

    The fence's three verbs settle through ``park_hitl`` / ``redirect_hitl``
    / ``accept_hitl`` — the store, not the answerer, says what was decided.
    ``submit_hitl_answer`` copies caller-supplied keys verbatim, so an answer
    that names its own ``decision`` is a forged verdict claim, not recorded
    evidence: consuming the fence on it would bypass the eval-derived gate,
    the override rationale, and the append-only decision ledger.
    """
    node = _graph_node(record, node_id)
    return node is not None and node.node_type == _FENCE_NODE_TYPE


def _replace_state(
    state: GraphExecutionState,
    **updates: object,
) -> GraphExecutionState:
    values = state.model_dump(mode="json")
    values.update({key: thaw_json_value(value) for key, value in updates.items()})
    return GraphExecutionState.model_validate(values)


def _replace_record(record: DurableRunRecord, **updates: object) -> DurableRunRecord:
    values = record.model_dump(mode="json")
    values.update({key: thaw_json_value(value) for key, value in updates.items()})
    return DurableRunRecord.model_validate(values)


def _paused_node_run_index(record: DurableRunRecord, node_id: str) -> int:
    for index in range(len(record.node_runs) - 1, -1, -1):
        node_run = record.node_runs[index]
        if node_run.node_id == node_id and node_run.status is RunStatus.PAUSED:
            return index
    raise ValueError(f"run {record.run_id!r} has no paused NodeRun for node {node_id!r}")


def _earliest_wakeup(
    metadata: Mapping[str, Any],
    active_node_ids: tuple[str, ...],
) -> datetime | None:
    """Project the next timer/deadline waker after one pause is answered."""
    pauses_raw = metadata.get("pauses", {})
    pauses = pauses_raw if isinstance(pauses_raw, Mapping) else {}
    deadlines: list[datetime] = []
    for active_id in active_node_ids:
        pause = pauses.get(active_id)
        if not isinstance(pause, Mapping):
            continue
        pause_metadata = pause.get("metadata")
        if not isinstance(pause_metadata, Mapping):
            continue
        raw_deadline = pause.get("resume_at")
        if not isinstance(raw_deadline, str):
            continue
        try:
            deadline = datetime.fromisoformat(raw_deadline)
        except ValueError:
            continue
        if deadline.tzinfo is not None:
            deadlines.append(deadline)
    return min(deadlines) if deadlines else None


def _pause_metadata_after_answer(
    record: DurableRunRecord,
    metadata: dict[str, Any],
    node_id: str,
) -> dict[str, Any]:
    pauses_raw = metadata.get("pauses", {})
    pauses = dict(pauses_raw) if isinstance(pauses_raw, Mapping) else {}
    pauses.pop(node_id, None)
    if not pauses:
        metadata.pop("pauses", None)
        metadata.pop("pause", None)
        return metadata

    metadata["pauses"] = pauses
    first_node_id = next(
        active_id for active_id in record.graph_state.active_node_ids if active_id in pauses
    )
    metadata["pause"] = pauses[first_node_id]
    return metadata


def _answerable_moment(
    record: DurableRunRecord,
    node_id: str,
    at: datetime | None,
) -> datetime:
    """Validate that the record accepts a human answer, and stamp its clock.

    Every refusal here is the durable rule itself, shared by every store
    backend: not paused, off the active frontier, an explicit non-HITL pause,
    or an already-elapsed deadline. Returning the normalized moment keeps the
    answer stamping and the deadline comparison on one clock.
    """
    if record.run.status is not RunStatus.PAUSED:
        raise ValueError(f"run {record.run_id!r} not paused on HITL (status={record.run.status})")
    if node_id not in record.graph_state.active_node_ids:
        raise ValueError(
            f"run {record.run_id!r} waiting on frontier "
            f"{record.graph_state.active_node_ids!r}, not {node_id!r}"
        )
    pauses_raw = record.graph_state.metadata.get("pauses", {})
    pause = pauses_raw.get(node_id) if isinstance(pauses_raw, Mapping) else None
    # Legacy records may lack a pause projection, but an explicit non-HITL
    # pause is never answerable through the human-decision seam.
    if isinstance(pause, Mapping) and pause.get("kind") != "hitl":
        raise ValueError(f"run {record.run_id!r} node {node_id!r} is not awaiting human input")
    # One pause, one logical resolution (#2721). The canonical settlement
    # writes the continuation first and mirrors the spine second; across
    # replicas a second answerer can read that window with the pause already
    # consumed but the spine still PAUSED. Without a pause entry the legacy
    # compatibility path below would accept -- and overwrite -- the committed
    # answer. An answer already persisted for this node with no pause left is
    # settled evidence, not a legacy record: refuse it and let the reconcile
    # sweep repair the interrupted mirror. A malformed submission keeps its
    # pause, so a corrected answer still settles; a re-paused later visit
    # writes a fresh pause entry and is answerable again.
    if not isinstance(pause, Mapping) and node_id in record.hitl_answers:
        raise ValueError(
            f"run {record.run_id!r} node {node_id!r} already has a durable answer; "
            "the pause is settled"
        )
    moment = settlement_time(at)
    deadline = hitl_deadline(record, node_id, require_pause=False)
    if deadline is not None and deadline <= moment:
        raise HitlDeadlineElapsed(
            f"run {record.run_id!r} HITL deadline elapsed for node {node_id!r} "
            f"at {deadline.isoformat()}"
        )
    return moment


def require_answerable_fence(
    record: DurableRunRecord,
    node_id: str,
    at: datetime | None = None,
) -> None:
    """Apply every durable fence-eligibility rule without settling.

    Redirects mint revisions through their canonical owners *before* the
    durable write, so the composition layer calls this first: a denied
    caller, an elapsed deadline, or a node that is not a waiting HITL fence
    must not be able to publish Goal/Rubric revisions it could never bind.
    The canonical mutation re-runs the identical checks under the store lock;
    this is the pre-mint pass that keeps a rejected redirect from having
    already mutated canonical state.
    """
    _answerable_moment(record, node_id, at)
    _paused_node_run_index(record, node_id)


def answer_record(
    record: DurableRunRecord,
    node_id: str,
    answer: dict[str, Any],
    *,
    at: datetime | None = None,
) -> DurableRunRecord:
    moment = _answerable_moment(record, node_id, at)
    paused_index = _paused_node_run_index(record, node_id)
    # The pause payload the *node* wrote is the only server-side fact in a
    # resume, and `_pause_metadata_after_answer` is about to delete it. Stamp it
    # onto the answer first, after the caller's keys so a submitted `_pause`
    # cannot displace it.
    #
    # `agent.delegate_remote` is why this exists: it paused carrying the child
    # Run's id, and on resume could only read the answer, so the canonical
    # execution identity either vanished or was whatever the responder claimed.
    # A node that needs to know which execution it paused on must not have to
    # ask the party it was waiting for.
    pauses_before = record.graph_state.metadata.get("pauses", {})
    own_pause = pauses_before.get(node_id) if isinstance(pauses_before, Mapping) else None
    answered: dict[str, Any] = {**answer, "answered_at": moment.isoformat()}
    if isinstance(own_pause, Mapping):
        answered["_pause"] = dict(own_pause)
    metadata = dict(record.graph_state.metadata)
    answers = dict(record.hitl_answers)
    answers[node_id] = answered
    metadata["hitl_answers"] = answers
    if _is_malformed_verdict_answer(record, node_id, answer) or _is_unsettled_fence_answer(
        record, node_id
    ):
        # Persist the malformed submission for audit, but do not consume the
        # pause or queue the Run. A later expiry tick must still see PAUSED and
        # the original absolute deadline. A fence submission rides the same
        # rule: whatever keys it carries, only the settlement methods may
        # write a verdict, and the node re-checks their stamp on resume.
        graph_state = _replace_state(record.graph_state, metadata=metadata)
        return _replace_record(
            record,
            graph_state=graph_state,
            resume_at=record.resume_at,
            version=record.version + 1,
        )

    metadata = _pause_metadata_after_answer(record, metadata, node_id)

    node_runs = list(record.node_runs)
    node_runs[paused_index] = transition_node_run(
        node_runs[paused_index],
        RunStatus.QUEUED,
        at=moment,
    )
    remaining_paused = any(node_run.status is RunStatus.PAUSED for node_run in node_runs)
    run = (
        record.run if remaining_paused else transition_run(record.run, RunStatus.QUEUED, at=moment)
    )
    graph_state = _replace_state(record.graph_state, metadata=metadata)
    return _replace_record(
        record,
        run=run,
        graph_state=graph_state,
        node_runs=tuple(node_runs),
        resume_at=record.resume_at if remaining_paused else None,
        version=record.version + 1,
    )


def _replay_external_result(
    record: DurableRunRecord,
    node_id: str,
    result: dict[str, Any],
) -> DurableRunRecord | None:
    """Return the record unchanged for an at-least-once redelivery, else None.

    Completion delivery is at-least-once. Replay the same payload without
    advancing the checkpoint again; a conflicting payload is a protocol
    error rather than permission to overwrite an accepted result.
    """
    existing = record.hitl_answers.get(node_id)
    if existing is None:
        return None
    accepted = {
        key: value for key, value in existing.items() if key not in {"answered_at", "_pause"}
    }
    if accepted == result:
        return record
    raise ValueError(f"run {record.run_id!r} already has a different result for {node_id!r}")


def _external_wake_pause(
    record: DurableRunRecord,
    node_id: str,
) -> Mapping[str, Any]:
    """The durable pause entry a node's external completion may settle."""
    if record.run.status not in {RunStatus.WAITING, RunStatus.PAUSED}:
        raise ValueError(f"run {record.run_id!r} is not parked for an external result")
    if node_id not in record.graph_state.active_node_ids:
        raise ValueError(
            f"run {record.run_id!r} waiting on frontier "
            f"{record.graph_state.active_node_ids!r}, not {node_id!r}"
        )
    pauses_raw = record.graph_state.metadata.get("pauses", {})
    pauses = pauses_raw if isinstance(pauses_raw, Mapping) else {}
    pause = pauses.get(node_id)
    if not isinstance(pause, Mapping):
        raise ValueError(f"run {record.run_id!r} has no durable pause for node {node_id!r}")
    pause_metadata = pause.get("metadata")
    if not isinstance(pause_metadata, Mapping):
        raise ValueError(f"run {record.run_id!r} node {node_id!r} has malformed pause metadata")
    reason = str(pause_metadata.get("paused_reason") or "")
    if reason not in {PAUSE_AWAITING_REMOTE_DELEGATION, PAUSE_AWAITING_HARNESS}:
        raise ValueError(f"run {record.run_id!r} node {node_id!r} is not externally woken")
    return pause


def _require_external_receipt(pause: Mapping[str, Any], result: Mapping[str, Any]) -> None:
    """Only the receipt persisted by this parked dispatch may wake it.

    Routing ids identify a destination, not proof that this completion belongs
    to its current dispatch. Legacy pauses without a receipt fail closed and
    remain available to their timer/cancellation path.
    """
    metadata = pause["metadata"]
    key = (
        "task_id" if metadata["paused_reason"] == PAUSE_AWAITING_REMOTE_DELEGATION else "handle_id"
    )
    expected = metadata.get(key)
    if not isinstance(expected, str) or not expected or result.get(key) != expected:
        raise ValueError(f"external result receipt does not match the persisted {key}")


def _woken_node_run_index(record: DurableRunRecord, node_id: str) -> int:
    """The parked NodeRun an external completion re-queues, or ``-1``."""
    if record.run.status is RunStatus.PAUSED:
        return _paused_node_run_index(record, node_id)
    return next(
        (
            index
            for index in range(len(record.node_runs) - 1, -1, -1)
            if record.node_runs[index].node_id == node_id
            and record.node_runs[index].status in {RunStatus.WAITING, RunStatus.PAUSED}
        ),
        -1,
    )


def external_result_record(
    record: DurableRunRecord,
    node_id: str,
    result: dict[str, Any],
    *,
    at: datetime | None = None,
) -> DurableRunRecord:
    """Wake a system-owned answer-gated pause from a completion event.

    Remote and harness dispatches park ``WAITING`` rather than ``PAUSED``.
    Reusing the HITL-only answer door left those Runs with no legal writer, so
    a child completion or a deadline could never reach the canonical Graph.
    This seam accepts only the pause reason persisted by the node and carries
    the server-authored pause metadata into the resumed Attempt.
    """
    replayed = _replay_external_result(record, node_id, result)
    if replayed is not None:
        return replayed
    pause = _external_wake_pause(record, node_id)
    index = _woken_node_run_index(record, node_id)
    if index < 0:
        raise ValueError(f"run {record.run_id!r} has no parked NodeRun for node {node_id!r}")
    _require_external_receipt(pause, result)
    moment = settlement_time(at)
    answered = {**result, "answered_at": moment.isoformat(), "_pause": dict(pause)}
    metadata = dict(record.graph_state.metadata)
    answers = dict(record.hitl_answers)
    answers[node_id] = answered
    metadata["hitl_answers"] = answers
    metadata = _pause_metadata_after_answer(record, metadata, node_id)
    node_runs = list(record.node_runs)
    node_runs[index] = transition_node_run(node_runs[index], RunStatus.QUEUED, at=moment)
    remaining_node_ids = tuple(
        active_id for active_id in record.graph_state.active_node_ids if active_id != node_id
    )
    remaining_parked = any(
        node_run.node_id in remaining_node_ids
        and node_run.status in {RunStatus.WAITING, RunStatus.PAUSED}
        for node_run in node_runs
    )
    remaining_resume_at = _earliest_wakeup(metadata, remaining_node_ids)
    run = (
        record.run if remaining_parked else transition_run(record.run, RunStatus.QUEUED, at=moment)
    )
    return _replace_record(
        record,
        run=run,
        graph_state=_replace_state(record.graph_state, metadata=metadata),
        node_runs=tuple(node_runs),
        resume_at=remaining_resume_at if remaining_parked else None,
        version=record.version + 1,
    )


def _hitl_settlement_reason(
    node_id: str,
    *,
    target: RunStatus,
    deadline: datetime | None,
    reason: str | None,
) -> str:
    if reason:
        return reason
    if target is RunStatus.TIMED_OUT:
        assert deadline is not None
        return f"human input for node {node_id!r} timed out at {deadline.isoformat()}"
    return f"human input for node {node_id!r} was cancelled"


def _hitl_settlement_metadata(
    record: DurableRunRecord,
    *,
    node_id: str,
    outcome: Literal["timed_out", "cancelled"],
    moment: datetime,
    pause: Mapping[str, Any],
    node_run_id: str,
    decided_by: str | None,
    reason: str,
) -> dict[str, Any]:
    metadata = dict(record.graph_state.metadata)
    settlements_raw = metadata.get("hitl_settlements", {})
    settlements = dict(settlements_raw) if isinstance(settlements_raw, Mapping) else {}
    settlements[node_id] = {
        "outcome": outcome,
        "decided_at": moment.isoformat(),
        "node_id": node_id,
        "node_run_id": node_run_id,
        "pause": pause,
        "decided_by": decided_by or "",
        "reason": reason,
    }
    metadata["hitl_settlements"] = settlements
    if decided_by == CLEANUP_WORKER_ID and outcome == "timed_out":
        metadata[HITL_EXPIRY_ANNOUNCEMENT_KEY] = {
            "status": "pending",
            "node_id": node_id,
            "worker": CLEANUP_WORKER_ID,
            "reason": reason,
        }
    metadata.pop("pauses", None)
    metadata.pop("pause", None)
    metadata.pop("deferred_frontier", None)
    metadata.pop("deferred_fanins", None)
    return metadata


def settle_hitl_record(
    record: DurableRunRecord,
    node_id: str,
    outcome: Literal["timed_out", "cancelled"],
    *,
    at: datetime | None = None,
    decided_by: str | None = None,
    reason: str | None = None,
) -> DurableRunRecord:
    """Apply the one canonical terminal decision for a durable human pause."""
    if record.run.status is not RunStatus.PAUSED:
        raise ValueError(f"run {record.run_id!r} not paused on HITL (status={record.run.status})")
    if node_id not in record.graph_state.active_node_ids:
        raise ValueError(
            f"run {record.run_id!r} waiting on frontier "
            f"{record.graph_state.active_node_ids!r}, not {node_id!r}"
        )

    paused_index = _paused_node_run_index(record, node_id)
    pause = hitl_pause(record, node_id)
    moment = settlement_time(at)
    deadline = hitl_deadline(record, node_id)
    if outcome == "timed_out" and (deadline is None or deadline > moment):
        detail = (
            "has no deadline" if deadline is None else f"is pending until {deadline.isoformat()}"
        )
        raise HitlDeadlinePending(
            f"run {record.run_id!r} HITL deadline for node {node_id!r} {detail}"
        )

    # Once the durable deadline is reached, cancellation cannot outrun timeout
    # merely because the expiry tick has not observed the record yet.
    settled_outcome: Literal["timed_out", "cancelled"] = outcome
    if deadline is not None and deadline <= moment:
        settled_outcome = "timed_out"
    target = RunStatus.TIMED_OUT if settled_outcome == "timed_out" else RunStatus.CANCELLED

    settlement_reason = _hitl_settlement_reason(
        node_id, target=target, deadline=deadline, reason=reason
    )

    node_runs = list(record.node_runs)
    node_runs[paused_index] = transition_node_run(
        node_runs[paused_index],
        target,
        at=moment,
        error=settlement_reason,
    )
    for index, node_run in enumerate(node_runs):
        if index == paused_index or node_run.status in TERMINAL_RUN_STATUSES:
            continue
        node_runs[index] = settle_open_node_run(node_run, target, at=moment)

    metadata = _hitl_settlement_metadata(
        record,
        node_id=node_id,
        outcome=settled_outcome,
        moment=moment,
        pause=pause,
        node_run_id=node_runs[paused_index].node_run_id,
        decided_by=decided_by,
        reason=settlement_reason,
    )

    graph_state = _replace_state(
        record.graph_state,
        active_node_ids=(),
        metadata=metadata,
    )
    run = transition_run(record.run, target, at=moment, error=settlement_reason)
    return _replace_record(
        record,
        run=run,
        graph_state=graph_state,
        node_runs=tuple(node_runs),
        resume_at=None,
        version=record.version + 1,
    )


def _fence_decision_metadata(record: DurableRunRecord) -> list[Mapping[str, Any]]:
    """The append-only ``fence_decisions`` list from durable state.

    The graph state freezes sequences, so persisted decisions read back as a
    tuple of mappings, not a list.
    """
    raw = record.graph_state.metadata.get("fence_decisions", [])
    if isinstance(raw, (list, tuple)):
        return [entry for entry in raw if isinstance(entry, Mapping)]
    return []


def fence_decisions_of(record: DurableRunRecord) -> tuple[FenceDecision, ...]:  # noqa: V103 — read-side projection of the decision ledger; test-consumed now, decision surfaces consume it downstream (#774/#775)
    """Every fence decision recorded on the Run, oldest first.

    Decisions are immutable-by-history: this is a projection of durable
    evidence, never of product or UI state.
    """
    decisions: list[FenceDecision] = []
    for entry in _fence_decision_metadata(record):
        try:
            decisions.append(FenceDecision.model_validate(dict(entry)))
        except ValueError:
            continue
    return tuple(decisions)


_LOOP_BINDING_KEYS = ("goal_id", "goal_revision", "rubric_id", "rubric_revision", "brief_version")
_LOOP_BINDING_REQUIRED_KEYS = ("goal_id", "goal_revision", "rubric_id", "rubric_revision")


def _binding_missing_keys(binding: Mapping[str, Any], keys: tuple[str, ...]) -> list[str]:
    return [key for key in keys if key not in binding]


def fence_binding(record: DurableRunRecord) -> dict[str, Any]:
    """The Goal/Rubric/brief revisions this Run currently consumes.

    A redirect moves the binding, so the current revisions live in the
    durable graph state (``loop_binding``, written by :func:`redirect_record`)
    — the graph execution state survives canonical re-projection, while the
    spine Run's launch provenance stays exactly as admitted (#1572: the Run
    keeps the revisions it launched against). A Run with neither a redirect
    binding nor launch provenance was not launched as a loop Run and cannot
    take a fence decision that cites or mints revisions.
    """
    metadata = record.graph_state.metadata
    loop_binding = metadata.get("loop_binding") if isinstance(metadata, Mapping) else None
    if isinstance(loop_binding, Mapping):
        missing = _binding_missing_keys(loop_binding, _LOOP_BINDING_REQUIRED_KEYS)
        if missing:
            raise FenceNotWaitingError(
                f"run {record.run_id!r} has a malformed loop binding (missing {missing}); "
                "a fence decision requires the Goal/Rubric revisions the Run consumes"
            )
        return {key: loop_binding[key] for key in _LOOP_BINDING_KEYS if key in loop_binding}
    provenance = record.run.provenance
    missing = _binding_missing_keys(provenance, _LOOP_BINDING_REQUIRED_KEYS)
    if missing:
        raise FenceNotWaitingError(
            f"run {record.run_id!r} has no loop binding in provenance (missing {missing}); "
            "a fence decision requires the Goal/Rubric revisions the Run consumes"
        )
    return dict(provenance)


def _append_fence_decision(
    metadata: dict[str, Any],
    decision: FenceDecision,
) -> None:
    decisions = metadata.get("fence_decisions")
    if not isinstance(decisions, (list, tuple)):
        decisions = ()
    metadata["fence_decisions"] = [*decisions, decision.model_dump(mode="json")]


def _consume_fence_pause(
    record: DurableRunRecord,
    node_id: str,
    paused_index: int,
    metadata: dict[str, Any],
    moment: datetime,
    answer: dict[str, Any],
) -> tuple[list[NodeRun], Run, GraphExecutionState]:
    """Resolve one waiting fence NodeRun toward the new graph eligibility.

    Shared by redirect and accept: the pause entry is consumed exactly like an
    answer's, the NodeRun returns to QUEUED (the walker — not this write —
    completes it and routes successors on resume), and the decision rides the
    node's ``hitl_answers`` payload so the resuming node sees what was decided.
    """
    pauses_before = record.graph_state.metadata.get("pauses", {})
    own_pause = pauses_before.get(node_id) if isinstance(pauses_before, Mapping) else None
    answered: dict[str, Any] = {
        **answer,
        "answered_at": moment.isoformat(),
        "fence_decision": True,
    }
    if isinstance(own_pause, Mapping):
        answered["_pause"] = dict(own_pause)
    answers = dict(record.hitl_answers)
    answers[node_id] = answered
    metadata["hitl_answers"] = answers
    metadata = _pause_metadata_after_answer(record, metadata, node_id)

    node_runs = list(record.node_runs)
    node_runs[paused_index] = transition_node_run(
        node_runs[paused_index],
        RunStatus.QUEUED,
        at=moment,
    )
    remaining_paused = any(node_run.status is RunStatus.PAUSED for node_run in node_runs)
    run = (
        record.run if remaining_paused else transition_run(record.run, RunStatus.QUEUED, at=moment)
    )
    graph_state = _replace_state(record.graph_state, metadata=metadata)
    return node_runs, run, graph_state


def park_record(
    record: DurableRunRecord,
    node_id: str,
    *,
    decided_by: str,
    note: str = "",
    at: datetime | None = None,
) -> DurableRunRecord:
    """Record a park decision on a waiting fence and keep the Run waiting.

    Park writes only the decision record: the human pause, the frontier, the
    Goal/Rubric binding, eval evidence, and artifacts are all untouched, so a
    later answer (or redirect/accept) resumes the same Run from the same
    waiting NodeRun. The #737 deadline stays authoritative — park neither
    extends it nor defuses the expiry tick.
    """
    moment = _answerable_moment(record, node_id, at)
    paused_index = _paused_node_run_index(record, node_id)
    binding = fence_binding(record)
    decision = build_fence_decision(
        run_id=record.run_id,
        node_id=node_id,
        node_run_id=record.node_runs[paused_index].node_run_id,
        decision=FenceDecisionKind.PARK,
        goal_id=str(binding["goal_id"]),
        goal_revision=int(binding["goal_revision"]),
        rubric_id=str(binding["rubric_id"]),
        rubric_revision=int(binding["rubric_revision"]),
        decided_by=decided_by,
        decided_at=moment,
        rationale=note,
    )
    metadata = dict(record.graph_state.metadata)
    _append_fence_decision(metadata, decision)
    graph_state = _replace_state(record.graph_state, metadata=metadata)
    return _replace_record(record, graph_state=graph_state, version=record.version + 1)


REVIEWER_BINDING_KEY = "reviewer_id"
#: Monotonic generation of the pause's reviewer binding. Anything minted for
#: the previous generation — a direct reviewer binding today, an invitation
#: link or delivery address once the external-interaction contract (#2703 A1-A8)
#: lands — must treat a higher epoch as evidence that its own access was
#: revoked by reassignment.
REVIEWER_BINDING_EPOCH_KEY = "reviewer_binding_epoch"
REVIEWER_REASSIGNED_FROM_KEY = "reviewer_reassigned_from"
REVIEWER_ASSIGNED_BY_KEY = "reviewer_assigned_by"
REVIEWER_ASSIGNED_AT_KEY = "reviewer_assigned_at"


def _reviewer_binding(pause_metadata: Mapping[str, Any]) -> str | None:
    """The reviewer the pause is currently bound to, or None when unbound."""
    raw = pause_metadata.get(REVIEWER_BINDING_KEY)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def reassign_hitl_record(
    record: DurableRunRecord,
    node_id: str,
    *,
    reviewer_id: str,
    decided_by: str,
    at: datetime | None = None,
) -> DurableRunRecord:
    """Rebind one live human pause to a new reviewer; nothing else moves.

    Reassignment is an interaction-management act (#2722) over the canonical
    pause state: it rewrites *who may answer* and revokes what the previous
    binding could reach, while the pause, its deadline, the frontier, and the
    Run's execution state stay exactly as they were. The durable answer door
    already enforces the pause's ``reviewer_id`` metadata, so rebinding it
    here is the one canonical way a stale reviewer loses authority — there is
    no second revocation path to race it.

    Refusals are the answerable rule itself (not paused, off the frontier,
    non-HITL pause, elapsed deadline) plus a blank or unchanged reviewer.
    A deadline that has not elapsed stays authoritative: reassignment neither
    extends it nor defuses the expiry tick.
    """
    if not isinstance(reviewer_id, str) or not reviewer_id.strip():
        raise ValueError("reassignment requires a non-blank reviewer_id")
    moment = _answerable_moment(record, node_id, at)
    pauses = dict(record.graph_state.metadata.get("pauses", {}))
    pause = pauses.get(node_id)
    if not isinstance(pause, Mapping):
        # Same posture as the answer door: a record without a pause projection
        # is legacy execution state this management seam must not invent.
        raise ValueError(f"run {record.run_id!r} node {node_id!r} has no durable pause to rebind")
    pause_metadata = pause.get("metadata")
    pause_metadata = dict(pause_metadata) if isinstance(pause_metadata, Mapping) else {}
    previous = _reviewer_binding(pause_metadata)
    candidate = reviewer_id.strip()
    if previous == candidate:
        raise ValueError(
            f"run {record.run_id!r} node {node_id!r} is already bound to reviewer {candidate!r}; "
            "a reassignment reassigns nothing"
        )
    epoch = pause_metadata.get(REVIEWER_BINDING_EPOCH_KEY)
    next_epoch = int(epoch) + 1 if isinstance(epoch, int) and epoch >= 1 else 1
    pause_metadata[REVIEWER_BINDING_KEY] = candidate
    pause_metadata[REVIEWER_BINDING_EPOCH_KEY] = next_epoch
    pause_metadata[REVIEWER_ASSIGNED_BY_KEY] = decided_by
    pause_metadata[REVIEWER_ASSIGNED_AT_KEY] = moment.isoformat()
    if previous is not None:
        pause_metadata[REVIEWER_REASSIGNED_FROM_KEY] = previous
    else:
        pause_metadata.pop(REVIEWER_REASSIGNED_FROM_KEY, None)
    pauses[node_id] = {**pause, "metadata": pause_metadata}
    metadata = dict(record.graph_state.metadata)
    metadata["pauses"] = pauses
    graph_state = _replace_state(record.graph_state, metadata=metadata)
    return _replace_record(record, graph_state=graph_state, version=record.version + 1)


def redirect_record(
    record: DurableRunRecord,
    node_id: str,
    *,
    target: FenceRedirectTarget,
    decided_by: str,
    new_goal_revision: int | None = None,
    new_rubric_revision: int | None = None,
    new_brief_version: int | None = None,
    at: datetime | None = None,
) -> DurableRunRecord:
    """Record a redirect and resolve the waiting fence toward the new revisions.

    The caller supplies the revisions already minted through their canonical
    owners (Goal lineage port, ``RubricStore``, the brief surface); this write
    validates that exactly the target's revisions moved, records the decision,
    and — only for newly eligible work — updates the Run's binding. Prior
    eval scores, NodeRuns, Attempts, and decisions keep the revisions they
    consumed: history is not rewritten.
    """
    moment = _answerable_moment(record, node_id, at)
    paused_index = _paused_node_run_index(record, node_id)
    binding = fence_binding(record)
    decision = build_fence_decision(
        run_id=record.run_id,
        node_id=node_id,
        node_run_id=record.node_runs[paused_index].node_run_id,
        decision=FenceDecisionKind.REDIRECT,
        redirect_target=target,
        goal_id=str(binding["goal_id"]),
        goal_revision=int(binding["goal_revision"]),
        rubric_id=str(binding["rubric_id"]),
        rubric_revision=int(binding["rubric_revision"]),
        new_goal_revision=new_goal_revision,
        new_rubric_revision=new_rubric_revision,
        new_brief_version=new_brief_version,
        decided_by=decided_by,
        decided_at=moment,
    )

    metadata = dict(record.graph_state.metadata)
    _append_fence_decision(metadata, decision)
    # The loop's current binding moves with the redirect, in the durable
    # graph state — the surface that survives canonical re-projection (the
    # spine Run keeps the revisions it launched against, #1572).
    metadata["loop_binding"] = {
        **{key: binding[key] for key in _LOOP_BINDING_KEYS if key in binding},
        **{
            key: value
            for key, value in (
                ("goal_revision", new_goal_revision),
                ("rubric_revision", new_rubric_revision),
                ("brief_version", new_brief_version),
            )
            if value is not None
        },
    }
    node_runs, run, graph_state = _consume_fence_pause(
        record,
        node_id,
        paused_index,
        metadata,
        moment,
        answer={
            "decision": FenceDecisionKind.REDIRECT.value,
            "redirect_target": target.value,
            "new_goal_revision": new_goal_revision,
            "new_rubric_revision": new_rubric_revision,
            "new_brief_version": new_brief_version,
        },
    )
    provenance = dict(record.run.provenance)
    if new_goal_revision is not None:
        provenance["goal_revision"] = new_goal_revision
    if new_rubric_revision is not None:
        provenance["rubric_revision"] = new_rubric_revision
    if new_brief_version is not None:
        provenance["brief_version"] = new_brief_version
    run = run.model_copy(update={"provenance": provenance, "updated_at": moment})
    return _replace_record(
        record,
        run=run,
        graph_state=graph_state,
        node_runs=tuple(node_runs),
        resume_at=record.resume_at
        if any(node_run.status is RunStatus.PAUSED for node_run in node_runs)
        else None,
        version=record.version + 1,
    )


def accept_record(
    record: DurableRunRecord,
    node_id: str,
    *,
    decided_by: str,
    gate_passed: bool,
    failing_dimensions: tuple[str, ...] = (),
    rationale: str = "",
    at: datetime | None = None,
) -> DurableRunRecord:
    """Record an accept and resolve the waiting fence so downstream may proceed.

    ``gate_passed`` and ``failing_dimensions`` are the Run's persisted eval
    evidence, derived by the caller from eval records — never asserted UI
    state. A failing gate accept carries a non-empty ``rationale`` (validated
    by :class:`FenceDecision` itself, so no caller can bypass it) and grants
    no Capability: the accept is a scoring verdict, and Capability/Binding
    still govern every external effect.
    """
    moment = _answerable_moment(record, node_id, at)
    paused_index = _paused_node_run_index(record, node_id)
    binding = fence_binding(record)
    decision = build_fence_decision(
        run_id=record.run_id,
        node_id=node_id,
        node_run_id=record.node_runs[paused_index].node_run_id,
        decision=FenceDecisionKind.ACCEPT,
        goal_id=str(binding["goal_id"]),
        goal_revision=int(binding["goal_revision"]),
        rubric_id=str(binding["rubric_id"]),
        rubric_revision=int(binding["rubric_revision"]),
        gate_passed=gate_passed,
        failing_dimensions=failing_dimensions,
        rationale=rationale,
        decided_by=decided_by,
        decided_at=moment,
    )
    metadata = dict(record.graph_state.metadata)
    _append_fence_decision(metadata, decision)
    node_runs, run, graph_state = _consume_fence_pause(
        record,
        node_id,
        paused_index,
        metadata,
        moment,
        answer={
            "decision": FenceDecisionKind.ACCEPT.value,
            "gate_passed": gate_passed,
            "failing_dimensions": list(failing_dimensions),
            "rationale": rationale,
        },
    )
    return _replace_record(
        record,
        run=run,
        graph_state=graph_state,
        node_runs=tuple(node_runs),
        resume_at=record.resume_at
        if any(node_run.status is RunStatus.PAUSED for node_run in node_runs)
        else None,
        version=record.version + 1,
    )


class InMemoryDurableRunStore:
    """In-process optimistic-concurrency checkpoint store."""

    def __init__(self) -> None:
        self._rows: dict[str, DurableRunRecord] = {}
        self._lock = asyncio.Lock()

    async def create(self, record: DurableRunRecord) -> DurableRunRecord:
        async with self._lock:
            if record.run_id in self._rows:
                raise ValueError(f"run_id collision: {record.run_id!r}")
            self._rows[record.run_id] = _clone(record)
            return _clone(self._rows[record.run_id])

    async def get(self, run_id: str) -> DurableRunRecord | None:
        record = self._rows.get(run_id)
        return _clone(record) if record is not None else None

    async def update(self, record: DurableRunRecord) -> DurableRunRecord:
        async with self._lock:
            existing = self._rows.get(record.run_id)
            if existing is None:
                raise KeyError(f"no such run: {record.run_id!r}")
            if record.version <= existing.version:
                raise ValueError(
                    f"version regression: stored={existing.version} incoming={record.version}"
                )
            self._rows[record.run_id] = _clone(record)
            return _clone(self._rows[record.run_id])

    async def list_by_status(
        self,
        status: RunStatus,
        *,
        limit: int = 100,
        project_id: str | None = None,
        workspace_id: str | None = None,
        after: tuple[str, str] | None = None,
    ) -> list[DurableRunRecord]:
        matching = sorted(
            (
                record
                for record in self._rows.values()
                if _in_scope(
                    record, status=status, project_id=project_id, workspace_id=workspace_id
                )
            ),
            key=_created_cursor,
        )
        if after is not None:
            matching = [record for record in matching if _created_cursor(record) > after]
        return [_clone(record) for record in matching[:limit]]

    async def list_hitl_due(
        self,
        *,
        authorization: HitlAuthorization | None = None,
        now: datetime,
        limit: int = 100,
    ) -> list[DurableRunRecord]:
        authorization = require_hitl_authorization(authorization)
        if limit <= 0:
            return []
        rows = [
            record
            for record in self._rows.values()
            if record.run.status is RunStatus.PAUSED
            and (deadline := earliest_hitl_deadline(record)) is not None
            and deadline <= now
        ]
        rows.sort(
            key=lambda record: (
                earliest_hitl_deadline(record),
                record.run.created_at,
                record.run_id,
            )
        )
        visible: list[DurableRunRecord] = []
        for record in rows:
            if not hitl_authorization_covers(authorization, record.run.workspace_id):
                continue
            if not await authorization.permits(record.run.workspace_id, consume_evidence=False):
                continue
            visible.append(_clone(record))
            if len(visible) >= limit:
                break
        return visible

    async def list_hitl_paused(
        self,
        *,
        limit: int = 100,
        project_id: str | None = None,
        workspace_id: str | None = None,
        after: tuple[str, str] | None = None,
        max_inspected: int = DEFAULT_MAX_INSPECTED,
    ) -> ScanPage[DurableRunRecord, tuple[str, str]]:
        del max_inspected
        if limit <= 0:
            return ScanPage(items=[], resume_after=after, inspected=0)
        matching = _paused_hitl_records(
            self._rows.values(), project_id=project_id, workspace_id=workspace_id
        )
        matching.sort(key=_created_cursor)
        if after is not None:
            matching = [record for record in matching if _created_cursor(record) > after]
        page = [_clone(record) for record in matching[:limit]]
        return ScanPage(
            items=page,
            resume_after=_created_cursor(page[-1]) if page else after,
            inspected=len(page),
            exhausted=len(matching) <= limit,
        )

    async def list_for_project(self, project_id: str, *, limit: int = 25) -> list[DurableRunRecord]:
        runs = [record for record in self._rows.values() if record.run.project_id == project_id]
        runs.sort(key=lambda record: record.run.created_at, reverse=True)
        return [_clone(record) for record in runs[:limit]]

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
        require_user_hitl_decision(authorization, verb="answer")
        return await self._mutate_authorized_hitl(
            run_id,
            lambda current: answer_record(current, node_id, answer, at=at),
            authorization=authorization,
            workspace_id=workspace_id,
        )

    async def submit_external_result(
        self,
        run_id: str,
        node_id: str,
        result: dict[str, Any],
        *,
        at: datetime | None = None,
    ) -> DurableRunRecord:
        async with self._lock:
            record = self._rows.get(run_id)
            if record is None:
                raise KeyError(f"no such run: {run_id!r}")
            updated = external_result_record(record, node_id, result, at=at)
            self._rows[run_id] = updated
            return _clone(updated)

    async def timeout_hitl(
        self,
        run_id: str,
        node_id: str,
        *,
        authorization: HitlAuthorization,
        at: datetime | None = None,
        workspace_id: str | None = None,
    ) -> DurableRunRecord:
        reason = CLEANUP_HITL_REASON if authorization.system_scope else None
        return await self._mutate_authorized_hitl(
            run_id,
            lambda current: settle_hitl_record(
                current,
                node_id,
                "timed_out",
                at=at,
                decided_by=authorization.effective_principal,
                reason=reason,
            ),
            authorization=authorization,
            workspace_id=workspace_id,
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
        require_user_hitl_decision(authorization, verb="cancel")
        return await self._mutate_authorized_hitl(
            run_id,
            lambda current: settle_hitl_record(
                current,
                node_id,
                "cancelled",
                at=at,
                decided_by=authorization.effective_principal,
            ),
            authorization=authorization,
            workspace_id=workspace_id,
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
        require_user_hitl_decision(authorization, verb="park")
        return await self._mutate_authorized_hitl(
            run_id,
            lambda current: park_record(
                current, node_id, decided_by=authorization.effective_principal, note=note, at=at
            ),
            authorization=authorization,
            workspace_id=workspace_id,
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
        require_user_hitl_decision(authorization, verb="reassign")
        return await self._mutate_authorized_hitl(
            run_id,
            lambda current: reassign_hitl_record(
                current,
                node_id,
                reviewer_id=reviewer_id,
                decided_by=authorization.effective_principal,
                at=at,
            ),
            authorization=authorization,
            workspace_id=workspace_id,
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
        require_user_hitl_decision(authorization, verb="redirect")
        return await self._mutate_authorized_hitl(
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
            authorization=authorization,
            workspace_id=workspace_id,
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
        require_user_hitl_decision(authorization, verb="accept")
        return await self._mutate_authorized_hitl(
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
            authorization=authorization,
            workspace_id=workspace_id,
        )

    async def _mutate_authorized_hitl(
        self,
        run_id: str,
        mutate: Callable[[DurableRunRecord], DurableRunRecord],
        *,
        authorization: HitlAuthorization,
        workspace_id: str | None,
    ) -> DurableRunRecord:
        """Authorize one HITL decision, then apply it under the store lock.

        The object decision and the durable write share one critical section
        with the caller's membership-revocation lock, so a Workspace revoked
        between the live check and the write cannot settle a pause.
        """
        require_hitl_authorization(authorization)
        async with authorization.hold_membership_mutation(), self._lock:
            record = self._rows.get(run_id)
            if record is None:
                raise KeyError(f"no such run: {run_id!r}")
            if workspace_id is not None and record.run.workspace_id != workspace_id:
                raise KeyError(f"run {run_id!r} is outside the requested Workspace")
            if not await authorization.permits(
                record.run.workspace_id,
                consume_evidence=True,
            ):
                raise KeyError(f"run {run_id!r} is outside the authorized Workspace")
            updated = mutate(record)
            self._rows[run_id] = updated
            return _clone(updated)


_SCHEMA_SQL = """\
CREATE TABLE IF NOT EXISTS durable_graph_runs (
    run_id          TEXT PRIMARY KEY,
    status          TEXT NOT NULL,
    active_node_id  TEXT,
    project_id      TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    resume_at       TEXT,
    hitl_deadline_at TEXT,
    version         INTEGER NOT NULL DEFAULT 0,
    record_json     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_durable_graph_runs_status
    ON durable_graph_runs(status);
CREATE INDEX IF NOT EXISTS idx_durable_graph_runs_project
    ON durable_graph_runs(project_id);
CREATE INDEX IF NOT EXISTS idx_durable_graph_runs_resume_at
    ON durable_graph_runs(resume_at);
"""

_LEGACY_TABLE = "durable_runs"


def _legacy_row_count(conn: sqlite3.Connection) -> int:
    """Return legacy durable row count without assuming the legacy column schema."""
    table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (_LEGACY_TABLE,),
    ).fetchone()
    if table is None:
        return 0
    row = conn.execute("SELECT COUNT(*) AS count FROM durable_runs").fetchone()
    return int(row["count"] if isinstance(row, sqlite3.Row) else row[0])


def _reject_unmigrated_legacy_rows(conn: sqlite3.Connection) -> None:
    """Refuse to hide legacy records that cannot be scope-migrated safely."""
    count = _legacy_row_count(conn)
    if count == 0:
        return
    raise RuntimeError(
        "legacy durable_runs contains "
        f"{count} persisted run(s) from the pre-canonical schema; automatic migration is unsafe "
        "because those records do not carry workspace_id. Migrate or explicitly archive the "
        "legacy rows before opening the canonical durable graph store."
    )


def _backfill_hitl_deadlines(conn: sqlite3.Connection) -> None:
    """Restore the lookup projection for rows written before the index."""
    rows = conn.execute(
        """SELECT run_id, record_json FROM durable_graph_runs
            WHERE status = ? AND hitl_deadline_at IS NULL""",
        (RunStatus.PAUSED.value,),
    ).fetchall()
    for row in rows:
        record = DurableRunRecord.model_validate_json(row["record_json"])
        deadline = earliest_hitl_deadline(record)
        if deadline is not None:
            conn.execute(
                "UPDATE durable_graph_runs SET hitl_deadline_at = ? WHERE run_id = ?",
                (deadline.isoformat(), row["run_id"]),
            )


def _backfill_hitl_pauses(conn: sqlite3.Connection) -> None:
    """Restore the pause-kind projection for rows written before it (#1109)."""
    rows = conn.execute(
        """SELECT run_id, record_json FROM durable_graph_runs
            WHERE status = ? AND has_hitl_pause IS NULL""",
        (RunStatus.PAUSED.value,),
    ).fetchall()
    for row in rows:
        record = DurableRunRecord.model_validate_json(row["record_json"])
        conn.execute(
            "UPDATE durable_graph_runs SET has_hitl_pause = ? WHERE run_id = ?",
            (int(record_has_hitl_pause(record)), row["run_id"]),
        )


class SqliteDurableRunStore:
    """SQLite-backed canonical durable graph checkpoint store.

    The pre-canonical store used ``durable_runs`` records that had Project but
    no Workspace ownership. Those rows cannot be projected into canonical Run
    state without inventing scope, so construction fails closed while any are
    present instead of silently starting an apparently empty replacement table.
    """

    def __init__(self, db_path: str | Path) -> None:
        self._path = str(db_path)
        self._lock = asyncio.Lock()
        with self._connect() as conn, serialized_schema_upgrade_sync(conn):
            _reject_unmigrated_legacy_rows(conn)
            execute_schema_script_sync(conn, _SCHEMA_SQL)
            columns = conn.execute("PRAGMA table_info(durable_graph_runs)").fetchall()
            if not any(row[1] == "hitl_deadline_at" for row in columns):
                conn.execute("ALTER TABLE durable_graph_runs ADD COLUMN hitl_deadline_at TEXT")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_durable_graph_runs_hitl_deadline "
                "ON durable_graph_runs(status, hitl_deadline_at)"
            )
            if not any(row[1] == "has_hitl_pause" for row in columns):
                conn.execute("ALTER TABLE durable_graph_runs ADD COLUMN has_hitl_pause INTEGER")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_durable_graph_runs_hitl_paused "
                "ON durable_graph_runs(status, has_hitl_pause, created_at, run_id)"
            )
            _backfill_hitl_deadlines(conn)
            _backfill_hitl_pauses(conn)
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _to_row(record: DurableRunRecord) -> dict[str, Any]:
        hitl_deadline = earliest_hitl_deadline(record)
        return {
            "run_id": record.run_id,
            "status": record.run.status.value,
            "active_node_id": record.active_node_id,
            "project_id": record.run.project_id,
            "created_at": record.run.created_at.isoformat(),
            "resume_at": record.resume_at.isoformat() if record.resume_at else None,
            "hitl_deadline_at": hitl_deadline.isoformat() if hitl_deadline else None,
            "has_hitl_pause": int(record_has_hitl_pause(record)),
            "version": record.version,
            "record_json": record.model_dump_json(),
        }

    @staticmethod
    def _from_row(row: sqlite3.Row) -> DurableRunRecord:
        return DurableRunRecord.model_validate_json(row["record_json"])

    async def create(self, record: DurableRunRecord) -> DurableRunRecord:
        async with self._lock:
            try:
                return await asyncio.to_thread(_create_sync, self, record)
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"run_id collision: {record.run_id!r}") from exc

    async def get(self, run_id: str) -> DurableRunRecord | None:
        return await asyncio.to_thread(_get_sync, self, run_id)

    async def update(self, record: DurableRunRecord) -> DurableRunRecord:
        async with self._lock:
            return await asyncio.to_thread(_update_sync, self, record)

    async def list_by_status(
        self,
        status: RunStatus,
        *,
        limit: int = 100,
        project_id: str | None = None,
        workspace_id: str | None = None,
        after: tuple[str, str] | None = None,
    ) -> list[DurableRunRecord]:
        return await asyncio.to_thread(
            _list_by_status_sync,
            self,
            status,
            limit,
            project_id,
            workspace_id,
            after,
        )

    async def list_hitl_due(
        self,
        *,
        authorization: HitlAuthorization | None = None,
        now: datetime,
        limit: int = 100,
    ) -> list[DurableRunRecord]:
        authorization = require_hitl_authorization(authorization)
        if limit <= 0:
            return []
        requested = limit
        visible: list[DurableRunRecord] = []
        seen: set[str] = set()
        while True:
            rows = await asyncio.to_thread(_list_hitl_due_sync, self, now, requested)
            for record in rows:
                if record.run_id in seen:
                    continue
                seen.add(record.run_id)
                if hitl_authorization_covers(
                    authorization, record.run.workspace_id
                ) and await authorization.permits(
                    record.run.workspace_id,
                    consume_evidence=False,
                ):
                    visible.append(record)
                    if len(visible) >= limit:
                        return visible[:limit]
            if len(rows) < requested:
                return visible
            requested *= 2

    async def list_hitl_paused(
        self,
        *,
        limit: int = 100,
        project_id: str | None = None,
        workspace_id: str | None = None,
        after: tuple[str, str] | None = None,
        max_inspected: int = DEFAULT_MAX_INSPECTED,
    ) -> ScanPage[DurableRunRecord, tuple[str, str]]:
        del max_inspected
        if limit <= 0:
            return ScanPage(items=[], resume_after=after, inspected=0)
        records, exhausted = await asyncio.to_thread(
            _list_hitl_paused_sync,
            self,
            limit,
            project_id,
            workspace_id,
            after,
        )
        return ScanPage(
            items=records,
            resume_after=_created_cursor(records[-1]) if records else after,
            inspected=len(records),
            exhausted=exhausted,
        )

    async def list_for_project(self, project_id: str, *, limit: int = 25) -> list[DurableRunRecord]:
        return await asyncio.to_thread(
            _list_for_project_sync,
            self,
            project_id,
            limit,
        )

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
        require_user_hitl_decision(authorization, verb="answer")
        return await self._mutate_authorized_hitl(
            run_id,
            lambda current: answer_record(current, node_id, answer, at=at),
            authorization=authorization,
            workspace_id=workspace_id,
        )

    async def submit_external_result(
        self,
        run_id: str,
        node_id: str,
        result: dict[str, Any],
        *,
        at: datetime | None = None,
    ) -> DurableRunRecord:
        async with self._lock:
            return await asyncio.to_thread(
                _mutate_external_sync,
                self,
                run_id,
                lambda current: external_result_record(current, node_id, result, at=at),
            )

    async def timeout_hitl(
        self,
        run_id: str,
        node_id: str,
        *,
        authorization: HitlAuthorization,
        at: datetime | None = None,
        workspace_id: str | None = None,
    ) -> DurableRunRecord:
        reason = CLEANUP_HITL_REASON if authorization.system_scope else None
        return await self._mutate_authorized_hitl(
            run_id,
            lambda current: settle_hitl_record(
                current,
                node_id,
                "timed_out",
                at=at,
                decided_by=authorization.effective_principal,
                reason=reason,
            ),
            authorization=authorization,
            workspace_id=workspace_id,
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
        require_user_hitl_decision(authorization, verb="cancel")
        return await self._mutate_authorized_hitl(
            run_id,
            lambda current: settle_hitl_record(
                current,
                node_id,
                "cancelled",
                at=at,
                decided_by=authorization.effective_principal,
            ),
            authorization=authorization,
            workspace_id=workspace_id,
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
        require_user_hitl_decision(authorization, verb="park")
        return await self._mutate_authorized_hitl(
            run_id,
            lambda current: park_record(
                current,
                node_id,
                decided_by=authorization.effective_principal,
                note=note,
                at=at,
            ),
            authorization=authorization,
            workspace_id=workspace_id,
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
        require_user_hitl_decision(authorization, verb="reassign")
        return await self._mutate_authorized_hitl(
            run_id,
            lambda current: reassign_hitl_record(
                current,
                node_id,
                reviewer_id=reviewer_id,
                decided_by=authorization.effective_principal,
                at=at,
            ),
            authorization=authorization,
            workspace_id=workspace_id,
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
        require_user_hitl_decision(authorization, verb="redirect")
        return await self._mutate_authorized_hitl(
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
            authorization=authorization,
            workspace_id=workspace_id,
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
        require_user_hitl_decision(authorization, verb="accept")
        return await self._mutate_authorized_hitl(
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
            authorization=authorization,
            workspace_id=workspace_id,
        )

    async def _mutate_authorized_hitl(
        self,
        run_id: str,
        mutate: Callable[[DurableRunRecord], DurableRunRecord],
        *,
        authorization: HitlAuthorization,
        workspace_id: str | None,
    ) -> DurableRunRecord:
        require_hitl_authorization(authorization)
        # The authorization decision runs inside the SQLite write transaction,
        # after its canonical Run read and before its versioned write. A
        # pre-read check leaves a revocation-to-write interval in which a
        # caller can settle a formerly visible pause.
        loop = asyncio.get_running_loop()
        async with authorization.hold_membership_mutation(), self._lock:
            return await asyncio.to_thread(
                _mutate_hitl_sync,
                self,
                run_id,
                mutate,
                workspace_id,
                authorization,
                loop,
            )


def _create_sync(
    store: SqliteDurableRunStore,
    record: DurableRunRecord,
) -> DurableRunRecord:
    row = store._to_row(record)
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO durable_graph_runs(
                run_id, status, active_node_id, project_id, created_at,
                resume_at, hitl_deadline_at, has_hitl_pause, version, record_json
            ) VALUES (
                :run_id, :status, :active_node_id, :project_id, :created_at,
                :resume_at, :hitl_deadline_at, :has_hitl_pause, :version, :record_json
            )
            """,
            row,
        )
        conn.commit()
    return _clone(record)


def _get_sync(
    store: SqliteDurableRunStore,
    run_id: str,
) -> DurableRunRecord | None:
    with store._connect() as conn:
        row = conn.execute(
            "SELECT * FROM durable_graph_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    return store._from_row(row) if row else None


def _update_sync(
    store: SqliteDurableRunStore,
    record: DurableRunRecord,
) -> DurableRunRecord:
    row = store._to_row(record)
    with store._connect() as conn:
        cursor = conn.execute(
            """
            UPDATE durable_graph_runs
               SET status = :status,
                   active_node_id = :active_node_id,
                   project_id = :project_id,
                   created_at = :created_at,
                   resume_at = :resume_at,
                   hitl_deadline_at = :hitl_deadline_at,
                   has_hitl_pause = :has_hitl_pause,
                   version = :version,
                   record_json = :record_json
             WHERE run_id = :run_id
               AND version < :version
            """,
            row,
        )
        if cursor.rowcount == 0:
            existing = conn.execute(
                "SELECT version FROM durable_graph_runs WHERE run_id = ?",
                (record.run_id,),
            ).fetchone()
            conn.commit()
            if existing is None:
                raise KeyError(f"no such run: {record.run_id!r}")
            raise ValueError(
                f"version regression: stored={existing['version']} incoming={record.version}"
            )
        conn.commit()
    return _clone(record)


def _mutate_hitl_sync(
    store: SqliteDurableRunStore,
    run_id: str,
    mutate: Callable[[DurableRunRecord], DurableRunRecord],
    workspace_id: str | None,
    authorization: HitlAuthorization,
    loop: asyncio.AbstractEventLoop,
) -> DurableRunRecord:
    """Authorize and serialize one HITL decision in one write transaction.

    The membership authority is asynchronous, whereas SQLite work runs in a
    worker thread. ``run_coroutine_threadsafe`` lets the worker retain its
    ``BEGIN IMMEDIATE`` transaction while the request loop resolves live
    membership/delegation evidence. The Run cannot be changed between that
    object decision and the subsequent versioned write.
    """
    with store._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        persisted = conn.execute(
            "SELECT * FROM durable_graph_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if persisted is None:
            raise KeyError(f"no such run: {run_id!r}")

        current = store._from_row(persisted)
        if workspace_id is not None and current.run.workspace_id != workspace_id:
            raise KeyError(f"run {run_id!r} is outside the requested Workspace")
        permitted = asyncio.run_coroutine_threadsafe(
            authorization.permits(current.run.workspace_id, consume_evidence=True),
            loop,
        ).result()
        if not permitted:
            raise KeyError(f"run {run_id!r} is outside the authorized Workspace")
        updated = mutate(current)
        row = {**store._to_row(updated), "expected_version": current.version}
        cursor = conn.execute(
            """
            UPDATE durable_graph_runs
               SET status = :status,
                   active_node_id = :active_node_id,
                   project_id = :project_id,
                   created_at = :created_at,
                   resume_at = :resume_at,
                   hitl_deadline_at = :hitl_deadline_at,
                   version = :version,
                   record_json = :record_json
             WHERE run_id = :run_id
               AND version = :expected_version
            """,
            row,
        )
        if cursor.rowcount != 1:
            raise ValueError(f"concurrent HITL decision for run {run_id!r}")
    return _clone(updated)


def _mutate_external_sync(
    store: SqliteDurableRunStore,
    run_id: str,
    mutate: Callable[[DurableRunRecord], DurableRunRecord],
) -> DurableRunRecord:
    """Apply one system-waker result under the store's versioned write.

    An external result is delivered by machinery, not by an authorized
    person, so there is no HITL membership hop: the canonical Run read and
    the versioned write share one transaction, and a concurrent decision
    still loses by expected_version.
    """
    with store._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        persisted = conn.execute(
            "SELECT * FROM durable_graph_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if persisted is None:
            raise KeyError(f"no such run: {run_id!r}")
        current = store._from_row(persisted)
        updated = mutate(current)
        row = {**store._to_row(updated), "expected_version": current.version}
        cursor = conn.execute(
            """
            UPDATE durable_graph_runs
               SET status = :status,
                   active_node_id = :active_node_id,
                   project_id = :project_id,
                   created_at = :created_at,
                   resume_at = :resume_at,
                   hitl_deadline_at = :hitl_deadline_at,
                   version = :version,
                   record_json = :record_json
             WHERE run_id = :run_id
               AND version = :expected_version
            """,
            row,
        )
        if cursor.rowcount != 1:
            raise ValueError(f"concurrent decision for run {run_id!r}")
    return _clone(updated)


def _list_by_status_sync(
    store: SqliteDurableRunStore,
    status: RunStatus,
    limit: int,
    project_id: str | None,
    workspace_id: str | None,
    after: tuple[str, str] | None = None,
) -> list[DurableRunRecord]:
    # Oldest-first (#1056, #1109): a bounded fair scan pages this with an
    # advancing `(created_at, run_id)` cursor, which requires one stable
    # ordering direction to mean forward progress.
    query = "SELECT * FROM durable_graph_runs WHERE status = ?"
    params: list[Any] = [status.value]
    if project_id is not None:
        query += " AND project_id = ?"
        params.append(project_id)
    if workspace_id is not None:
        # Workspace scope is Run scope (#1240): it lives on the canonical
        # record, not in a column, so it is read from `record_json`. Filtering
        # on a bare column would 500 every scoped listing on this backend —
        # `no such column: workspace_id` — and the regression test pins both
        # the boundary and the restart-safe schema.
        query += " AND json_extract(record_json, '$.run.workspace_id') = ?"
        params.append(workspace_id)
    if after is not None:
        query += " AND (created_at, run_id) > (?, ?)"
        params.extend(after)
    # Oldest-created-first, which the keyset cursor above depends on.
    query += " ORDER BY created_at ASC, run_id ASC LIMIT ?"
    params.append(limit)
    with store._connect() as conn:
        rows = conn.execute(query, params).fetchall()
    return [store._from_row(row) for row in rows]


def _list_hitl_due_sync(
    store: SqliteDurableRunStore,
    now: datetime,
    limit: int,
) -> list[DurableRunRecord]:
    with store._connect() as conn:
        rows = conn.execute(
            """SELECT * FROM durable_graph_runs
                WHERE status = ?
                  AND hitl_deadline_at IS NOT NULL
                  AND hitl_deadline_at <= ?
             ORDER BY hitl_deadline_at ASC, run_id ASC
                LIMIT ?""",
            (RunStatus.PAUSED.value, now.isoformat(), limit),
        ).fetchall()
    return [store._from_row(row) for row in rows]


def _list_hitl_paused_sync(
    store: SqliteDurableRunStore,
    limit: int,
    project_id: str | None,
    workspace_id: str | None,
    after: tuple[str, str] | None,
) -> tuple[list[DurableRunRecord], bool]:
    query = "SELECT * FROM durable_graph_runs WHERE status = ? AND has_hitl_pause = 1"
    params: list[Any] = [RunStatus.PAUSED.value]
    if project_id is not None:
        query += " AND project_id = ?"
        params.append(project_id)
    if workspace_id is not None:
        query += " AND json_extract(record_json, '$.run.workspace_id') = ?"
        params.append(workspace_id)
    if after is not None:
        query += " AND (created_at, run_id) > (?, ?)"
        params.extend(after)
    query += " ORDER BY created_at ASC, run_id ASC LIMIT ?"
    params.append(limit + 1)
    with store._connect() as conn:
        rows = conn.execute(query, params).fetchall()
    return [store._from_row(row) for row in rows[:limit]], len(rows) <= limit


def _list_for_project_sync(
    store: SqliteDurableRunStore,
    project_id: str,
    limit: int,
) -> list[DurableRunRecord]:
    with store._connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM durable_graph_runs
             WHERE project_id = ?
             ORDER BY created_at DESC
             LIMIT ?
            """,
            (project_id, limit),
        ).fetchall()
    return [store._from_row(row) for row in rows]


__all__ = ["InMemoryDurableRunStore", "SqliteDurableRunStore"]
