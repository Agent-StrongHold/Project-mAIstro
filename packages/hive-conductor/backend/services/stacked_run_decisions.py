"""Stacked dependent-Run decisions on the single #2828 decision stream (#2885).

Dependent canonical Runs (linked by canonical ``Run.parent_run_id`` edges — e.g.
Evolution generation chains from #2870) present as ONE decision in Workspace
Attention (#1049) and settle through #2828's single durable decision stream
(:class:`maistro.fleet_comms.decision_stream.DecisionStreamRegistry` backed by
:class:`maistro.fleet_comms.decision_store.SqliteDecisionStreamStore`).

No second decision stream, no second Run lifecycle, and no new SQLite tables
are created:
- Dependency order comes exclusively from canonical ``Run.parent_run_id`` edges.
- Every node approval/denial is recorded in #2828's durable decision stream
  (``decision_stream_records`` / ``decision_stream_audit``), scoped by
  Workspace in ``kind`` so Workspaces never bleed into each other.
- Every decision (including every cascade-denied descendant) emits a canonical
  :class:`maistro.events.envelope.EventEnvelope` through the Container's
  :class:`maistro.events.publisher.CanonicalEventPublisher` with exact
  ``run_id`` correlation and ``causation_id`` linking cascade denials back to
  the triggering denial event.
- Rejections compose corrective feedback through #2828's
  :meth:`maistro.fleet_comms.layer.FleetComms.corrective_result`, which the
  Workspace Agent consumes on its next turn.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from config import get_settings

from maistro.events.envelope import EventEnvelope
from maistro.events.publisher import CanonicalEventPublisher
from maistro.fleet_comms.decision_store import SqliteDecisionStreamStore
from maistro.fleet_comms.decision_stream import (
    DECISION_RECORDED,
    DecisionAuditEvent,
    DecisionRecord,
    DecisionStreamRegistry,
)
from maistro.fleet_comms.layer import FleetComms
from maistro.runs.model import Run, RunStatus
from services.dag_run_store import MAX_RUNS

logger = logging.getLogger("hive.stacked_run_decisions")

#: Attention ``source_kind`` for a stacked dependent-Run decision card.
STACKED_RUN_SOURCE_KIND = "stacked_run_decision"

#: Prefix for #2828 decision-stream ``kind`` keys scoped to one Workspace.
STACKED_RUN_KIND_PREFIX = "stacked_run:"

#: Canonical event types emitted with exact Run correlation.
EVENT_RUN_DECISION_APPROVED = "run.decision.approved"
EVENT_RUN_DECISION_DENIED = "run.decision.denied"
EVENT_RUN_DECISION_CASCADE_DENIED = "run.decision.cascade_denied"

_CASCADE_REASON_RE = re.compile(r"^Cascade-denied because ancestor Run ([^\s:]+) was denied:")

#: Process-level cache of durable FleetComms instances keyed by resolved SQLite path.
_comms_cache: dict[Path, FleetComms] = {}
_db_path_override: Path | None = None

StackAction = Literal["approve_all", "approve_prefix", "approve_node", "deny"]


class StackDecisionError(ValueError):
    """Base error for invalid stacked dependent-Run decision transitions."""


class StackNotFoundError(LookupError):
    """The requested Run stack or target Run does not exist in this Workspace."""


class ParentUndecidedError(StackDecisionError):
    """Refused: a node cannot be approved while any ancestor is undecided."""


class AncestorDeniedError(StackDecisionError):
    """Refused: a node cannot be approved because an ancestor was denied."""


class AlreadyDecidedError(StackDecisionError):
    """Refused: first decision wins; an existing decision cannot be overwritten."""


class CanonicalEventSpineUnavailable(RuntimeError):
    """Canonical Event publisher is unavailable; cannot emit correlated events."""


@dataclass(frozen=True)
class StackedRunNodeView:
    """One canonical Run inside a dependent-Run stack, in dependency order."""

    run_id: str
    parent_run_id: str | None
    workspace_id: str
    project_id: str
    depth: int
    order: int
    run_status: str
    revision: str
    decision_status: Literal["pending", "approved", "denied"]
    decision_id: str | None
    decided_at: str | None
    decided_by: str | None
    reason: str | None
    cascade_from_run_id: str | None
    corrective_result: str | None
    can_approve: bool
    can_deny: bool
    blocked_by_run_id: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "parent_run_id": self.parent_run_id,
            "workspace_id": self.workspace_id,
            "project_id": self.project_id,
            "depth": self.depth,
            "order": self.order,
            "run_status": self.run_status,
            "revision": self.revision,
            "decision_status": self.decision_status,
            "decision_id": self.decision_id,
            "decided_at": self.decided_at,
            "decided_by": self.decided_by,
            "reason": self.reason,
            "cascade_from_run_id": self.cascade_from_run_id,
            "corrective_result": self.corrective_result,
            "can_approve": self.can_approve,
            "can_deny": self.can_deny,
            "blocked_by_run_id": self.blocked_by_run_id,
        }


@dataclass(frozen=True)
class RunStackView:
    """One dependent-Run stack projected as a single Attention decision."""

    stack_id: str
    workspace_id: str
    root_run_id: str
    nodes: tuple[StackedRunNodeView, ...]
    pending_count: int
    approved_count: int
    denied_count: int
    can_approve_all: bool
    overall_status: Literal["pending", "partially_approved", "approved", "denied"]
    decision_history: tuple[dict[str, Any], ...]
    corrections: tuple[dict[str, str], ...]

    @property
    def has_pending(self) -> bool:
        return self.pending_count > 0

    @property
    def run_ids(self) -> frozenset[str]:
        return frozenset(node.run_id for node in self.nodes)

    def to_evidence(self) -> dict[str, Any]:
        return {
            "stack_id": self.stack_id,
            "root_run_id": self.root_run_id,
            "overall_status": self.overall_status,
            "pending_count": self.pending_count,
            "approved_count": self.approved_count,
            "denied_count": self.denied_count,
            "can_approve_all": self.can_approve_all,
            "decide_href": f"/v1/workspaces/{self.workspace_id}/attention/stacks/{self.root_run_id}/decide",
            "nodes": [node.to_dict() for node in self.nodes],
            "decision_history": list(self.decision_history),
            "corrections": list(self.corrections),
        }


@dataclass(frozen=True)
class StackDecisionOutcome:
    """Result of executing one stacked-Run decision operation."""

    action: StackAction
    stack: RunStackView
    affected_run_ids: tuple[str, ...]
    cascade_denied_run_ids: tuple[str, ...]
    already_decided: bool
    events: tuple[dict[str, Any], ...]
    corrections: tuple[dict[str, str], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "action": self.action,
            "stack_id": self.stack.stack_id,
            "root_run_id": self.stack.root_run_id,
            "overall_status": self.stack.overall_status,
            "already_decided": self.already_decided,
            "affected_run_ids": list(self.affected_run_ids),
            "cascade_denied_run_ids": list(self.cascade_denied_run_ids),
            "events": list(self.events),
            "corrections": list(self.corrections),
            "stack": self.stack.to_evidence(),
        }


def stream_kind_for_workspace(workspace_id: str) -> str:
    """Stable #2828 decision-stream kind scoped to one Workspace."""
    return f"{STACKED_RUN_KIND_PREFIX}{workspace_id}"


def _default_decision_db_path() -> Path:
    if _db_path_override is not None:
        return _db_path_override
    return Path(get_settings().conductor_data_dir).expanduser() / "decision_stream.db"


def set_decision_db_path_override(path: Path | None) -> None:
    """Override the durable decision-stream SQLite path (for tests / isolation)."""
    global _db_path_override
    _db_path_override = path
    _comms_cache.clear()


def reset_decision_comms_cache() -> None:
    """Drop in-process handles so the next access re-opens the durable SQLite file."""
    _comms_cache.clear()


def get_decision_comms(db_path: Path | None = None) -> FleetComms:
    """Return the durable #2828 FleetComms decision stream for this Conductor."""
    target = (db_path if db_path is not None else _default_decision_db_path()).resolve()
    cached = _comms_cache.get(target)
    if cached is not None:
        return cached
    target.parent.mkdir(parents=True, exist_ok=True)
    store = SqliteDecisionStreamStore(target)
    registry = DecisionStreamRegistry(store=store)
    comms = FleetComms(decision_stream=registry)
    _comms_cache[target] = comms
    return comms


def _canonical_event_publisher() -> CanonicalEventPublisher | None:
    """Resolve the Container's canonical EventPublisher when wired."""
    try:
        from services.engine import get_engine

        container = getattr(get_engine()._agent_port, "container", None)
    except Exception:
        return None
    publisher = getattr(container, "canonical_event_publisher", None)
    if isinstance(publisher, CanonicalEventPublisher):
        return publisher
    return None


def _run_revision(run: Run) -> str:
    """Artifact revision binding for #2828: the Run's immutable Graph snapshot hash."""
    return str(run.graph.content_hash)


def _cascade_source_from_reason(reason: str) -> str | None:
    match = _CASCADE_REASON_RE.match(reason)
    return match.group(1) if match else None


async def list_workspace_runs(user_id: str, workspace_id: str) -> list[Run]:
    """Read canonical Runs in one Workspace from the canonical RunStore / graph store."""
    by_id: dict[str, Run] = {}
    try:
        from services.engine import get_engine

        reader = get_engine().run_reader
        if reader is not None:
            for run in await reader.list_recent_runs(
                workspace_id, principal_id=user_id, limit=MAX_RUNS
            ):
                if run.workspace_id == workspace_id:
                    by_id[run.run_id] = run
    except Exception:
        logger.debug("scoped run reader unavailable for stacked runs", exc_info=True)

    try:
        from services.dag_agents import CanonicalGraphUnavailable, get_run_store

        graph_store = get_run_store()
    except (CanonicalGraphUnavailable, Exception):
        return list(by_id.values())

    for status in RunStatus:
        try:
            records = await graph_store.list_by_status(
                status, limit=MAX_RUNS, workspace_id=workspace_id
            )
        except Exception:
            continue
        for record in records:
            run = getattr(record, "run", None)
            if isinstance(run, Run) and run.workspace_id == workspace_id:
                by_id.setdefault(run.run_id, run)
    return list(by_id.values())


def _connected_components(runs_by_id: Mapping[str, Run]) -> list[list[Run]]:
    """Group Runs connected by canonical ``parent_run_id`` edges (size >= 2)."""
    undirected: dict[str, set[str]] = {rid: set() for rid in runs_by_id}
    for run in runs_by_id.values():
        parent_id = run.parent_run_id
        if parent_id and parent_id in runs_by_id:
            undirected[run.run_id].add(parent_id)
            undirected[parent_id].add(run.run_id)

    visited: set[str] = set()
    components: list[list[Run]] = []
    for rid in sorted(runs_by_id):
        if rid in visited or not undirected[rid]:
            continue
        queue: deque[str] = deque([rid])
        comp_ids: list[str] = []
        visited.add(rid)
        while queue:
            current = queue.popleft()
            comp_ids.append(current)
            for neighbor in sorted(undirected[current]):
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append(neighbor)
        if len(comp_ids) >= 2:
            components.append([runs_by_id[item] for item in comp_ids])
    return components


def _order_component(component: Sequence[Run]) -> list[tuple[Run, int]]:
    """Topologically order one dependent-Run component with depth from root."""
    by_id = {run.run_id: run for run in component}
    children: dict[str, list[str]] = {rid: [] for rid in by_id}
    roots: list[str] = []
    for run in component:
        if run.parent_run_id and run.parent_run_id in by_id:
            children[run.parent_run_id].append(run.run_id)
        else:
            roots.append(run.run_id)

    def _sort_key(rid: str) -> tuple[datetime, str]:
        return (by_id[rid].created_at, rid)

    roots.sort(key=_sort_key)
    for child_list in children.values():
        child_list.sort(key=_sort_key)

    ordered: list[tuple[Run, int]] = []
    seen: set[str] = set()
    queue: deque[tuple[str, int]] = deque((rid, 0) for rid in roots)
    while queue:
        rid, depth = queue.popleft()
        if rid in seen:
            continue
        seen.add(rid)
        ordered.append((by_id[rid], depth))
        for child_id in children[rid]:
            queue.append((child_id, depth + 1))

    # Defensive fallback if malformed data ever contained a disconnected cycle.
    for rid in sorted(by_id, key=_sort_key):
        if rid not in seen:
            ordered.append((by_id[rid], 0))
    return ordered


def _ancestors_of(run_id: str, parent_map: Mapping[str, str | None]) -> list[str]:
    """Return ancestors from root down to immediate parent (excluding ``run_id``)."""
    chain: list[str] = []
    seen: set[str] = {run_id}
    current = parent_map.get(run_id)
    while current is not None and current in parent_map and current not in seen:
        seen.add(current)
        chain.append(current)
        current = parent_map.get(current)
    chain.reverse()
    return chain


def _descendants_of(
    run_id: str, ordered_ids: Sequence[str], parent_map: Mapping[str, str | None]
) -> list[str]:
    """Return all descendants of ``run_id`` in topological parent-before-child order."""
    children: dict[str, list[str]] = {rid: [] for rid in ordered_ids}
    for rid in ordered_ids:
        parent = parent_map.get(rid)
        if parent is not None and parent in children:
            children[parent].append(rid)

    result: list[str] = []
    queue: deque[str] = deque(children.get(run_id, ()))
    seen: set[str] = {run_id}
    while queue:
        cid = queue.popleft()
        if cid in seen:
            continue
        seen.add(cid)
        result.append(cid)
        for grand in children.get(cid, ()):
            queue.append(grand)
    return result


def _decision_status_of(
    comms: FleetComms, *, kind: str, run_id: str, revision: str
) -> tuple[Literal["pending", "approved", "denied"], DecisionRecord | None]:
    record = comms.decision_stream.get_decision(kind, run_id, revision)
    if record is None:
        return "pending", None
    if record.outcome == "rejected":
        return "denied", record
    if comms.decision_stream.approval_applies(kind, run_id, revision):
        return "approved", record
    return "pending", record


def _stack_audit_history(
    events: Sequence[DecisionAuditEvent], *, kind: str, run_ids: frozenset[str]
) -> tuple[dict[str, Any], ...]:
    history: list[dict[str, Any]] = []
    for event in events:
        if event.kind != kind or event.subject not in run_ids:
            continue
        history.append(
            {
                "event_id": event.event_id,
                "event_type": event.event_type,
                "run_id": event.subject,
                "revision": event.revision,
                "decision_id": event.decision_id,
                "detail": event.detail,
                "at": event.at,
            }
        )
    return tuple(history)


def _overall_status(
    pending_count: int, approved_count: int, denied_count: int
) -> Literal["pending", "partially_approved", "approved", "denied"]:
    if pending_count == 0 and denied_count == 0 and approved_count > 0:
        return "approved"
    if pending_count == 0 and denied_count > 0:
        return "denied"
    if approved_count > 0 and pending_count > 0:
        return "partially_approved"
    return "pending"


def _build_single_stack(
    component: Sequence[Run],
    *,
    workspace_id: str,
    comms: FleetComms,
    audit_events: Sequence[DecisionAuditEvent],
) -> RunStackView:
    ordered = _order_component(component)
    ordered_ids = [run.run_id for run, _ in ordered]
    parent_map = {
        run.run_id: (run.parent_run_id if run.parent_run_id in set(ordered_ids) else None)
        for run, _ in ordered
    }
    kind = stream_kind_for_workspace(workspace_id)
    statuses: dict[str, Literal["pending", "approved", "denied"]] = {}
    records: dict[str, DecisionRecord | None] = {}
    for run, _ in ordered:
        status, record = _decision_status_of(
            comms, kind=kind, run_id=run.run_id, revision=_run_revision(run)
        )
        statuses[run.run_id] = status
        records[run.run_id] = record

    nodes: list[StackedRunNodeView] = []
    corrections: list[dict[str, str]] = []
    for order_idx, (run, depth) in enumerate(ordered, start=1):
        revision = _run_revision(run)
        status = statuses[run.run_id]
        record = records[run.run_id]
        ancestors = _ancestors_of(run.run_id, parent_map)
        blocking_ancestor = next((aid for aid in ancestors if statuses[aid] != "approved"), None)
        can_approve = status == "pending" and blocking_ancestor is None
        can_deny = status == "pending"
        correction = (
            comms.corrective_result(kind, run.run_id, revision) if status == "denied" else None
        )
        if correction is not None:
            corrections.append(
                {
                    "run_id": run.run_id,
                    "revision": revision,
                    "corrective_result": correction,
                }
            )
        reason = record.reason if record is not None else None
        cascade_from = _cascade_source_from_reason(reason) if reason else None
        nodes.append(
            StackedRunNodeView(
                run_id=run.run_id,
                parent_run_id=parent_map[run.run_id],
                workspace_id=run.workspace_id,
                project_id=run.project_id,
                depth=depth,
                order=order_idx,
                run_status=run.status.value,
                revision=revision,
                decision_status=status,
                decision_id=record.decision_id if record is not None else None,
                decided_at=record.decided_at if record is not None else None,
                decided_by=record.stream_id.lane if record is not None else None,
                reason=reason,
                cascade_from_run_id=cascade_from,
                corrective_result=correction,
                can_approve=can_approve,
                can_deny=can_deny,
                blocked_by_run_id=blocking_ancestor if status == "pending" else None,
            )
        )

    pending_count = sum(1 for n in nodes if n.decision_status == "pending")
    approved_count = sum(1 for n in nodes if n.decision_status == "approved")
    denied_count = sum(1 for n in nodes if n.decision_status == "denied")
    pending_blocked_by_denied = any(
        n.decision_status == "pending"
        and any(statuses[aid] == "denied" for aid in _ancestors_of(n.run_id, parent_map))
        for n in nodes
    )
    root_run_id = nodes[0].run_id
    history = _stack_audit_history(audit_events, kind=kind, run_ids=frozenset(ordered_ids))
    return RunStackView(
        stack_id=root_run_id,
        workspace_id=workspace_id,
        root_run_id=root_run_id,
        nodes=tuple(nodes),
        pending_count=pending_count,
        approved_count=approved_count,
        denied_count=denied_count,
        can_approve_all=pending_count > 0 and not pending_blocked_by_denied,
        overall_status=_overall_status(pending_count, approved_count, denied_count),
        decision_history=history,
        corrections=tuple(corrections),
    )


def build_run_stacks(
    runs: Sequence[Run],
    *,
    workspace_id: str,
    comms: FleetComms | None = None,
) -> list[RunStackView]:
    """Project canonical dependent-Run stacks for one Workspace."""
    scoped = {run.run_id: run for run in runs if run.workspace_id == workspace_id}
    components = _connected_components(scoped)
    if not components:
        return []
    active_comms = comms if comms is not None else get_decision_comms()
    audit_events = active_comms.decision_audit()
    stacks = [
        _build_single_stack(
            component, workspace_id=workspace_id, comms=active_comms, audit_events=audit_events
        )
        for component in components
    ]
    stacks.sort(key=lambda stack: stack.root_run_id)
    return stacks


async def list_workspace_run_stacks(
    user_id: str,
    workspace_id: str,
    *,
    comms: FleetComms | None = None,
) -> list[RunStackView]:
    """List all canonical dependent-Run stacks in one Workspace."""
    runs = await list_workspace_runs(user_id, workspace_id)
    return build_run_stacks(runs, workspace_id=workspace_id, comms=comms)


async def get_workspace_run_stack(
    user_id: str,
    workspace_id: str,
    root_run_id: str,
    *,
    comms: FleetComms | None = None,
) -> RunStackView:
    """Return one dependent-Run stack by its root Run id (or any member Run id)."""
    stacks = await list_workspace_run_stacks(user_id, workspace_id, comms=comms)
    for stack in stacks:
        if stack.root_run_id == root_run_id or root_run_id in stack.run_ids:
            return stack
    raise StackNotFoundError(
        f"Stacked dependent-Run chain {root_run_id!r} not found in workspace {workspace_id!r}"
    )


def _node_by_id(stack: RunStackView, run_id: str) -> StackedRunNodeView:
    for node in stack.nodes:
        if node.run_id == run_id:
            return node
    raise StackNotFoundError(f"Run {run_id!r} is not part of stack {stack.root_run_id!r}")


def _parent_map(stack: RunStackView) -> dict[str, str | None]:
    return {node.run_id: node.parent_run_id for node in stack.nodes}


def _validate_node_ancestors(
    node: StackedRunNodeView,
    *,
    nodes_map: Mapping[str, StackedRunNodeView],
    parents: Mapping[str, str | None],
    approved_or_planned: set[str],
) -> None:
    if node.decision_status == "denied":
        raise AlreadyDecidedError(f"Run {node.run_id} was already denied and cannot be approved")
    for aid in _ancestors_of(node.run_id, parents):
        anc = nodes_map[aid]
        if anc.decision_status == "denied":
            raise AncestorDeniedError(
                f"Run {node.run_id} cannot be approved because ancestor Run {aid} was denied"
            )
        if aid not in approved_or_planned:
            raise ParentUndecidedError(
                f"Run {node.run_id} cannot be approved while parent/ancestor Run {aid} is undecided"
            )


def _select_explicit_prefix_targets(
    stack: RunStackView, run_ids: Sequence[str]
) -> list[StackedRunNodeView]:
    nodes_map = {node.run_id: node for node in stack.nodes}
    parents = _parent_map(stack)
    wanted: set[str] = set()
    for rid in run_ids:
        if rid not in nodes_map:
            raise StackNotFoundError(f"Run {rid!r} is not part of stack {stack.root_run_id!r}")
        wanted.add(rid)
    ordered_chosen = [node for node in stack.nodes if node.run_id in wanted]
    approved_or_planned: set[str] = {
        node.run_id for node in stack.nodes if node.decision_status == "approved"
    }
    for node in ordered_chosen:
        _validate_node_ancestors(
            node, nodes_map=nodes_map, parents=parents, approved_or_planned=approved_or_planned
        )
        approved_or_planned.add(node.run_id)
    return ordered_chosen


def _select_prefix_targets(
    stack: RunStackView,
    *,
    target_run_id: str | None,
    run_ids: Sequence[str] | None,
) -> list[StackedRunNodeView]:
    if run_ids:
        return _select_explicit_prefix_targets(stack, run_ids)
    if not target_run_id:
        raise StackDecisionError("approve_prefix requires target_run_id or run_ids")
    _node_by_id(stack, target_run_id)
    nodes_map = {node.run_id: node for node in stack.nodes}
    chain_ids = [*_ancestors_of(target_run_id, _parent_map(stack)), target_run_id]
    for rid in chain_ids:
        if nodes_map[rid].decision_status == "denied":
            raise AncestorDeniedError(
                f"Cannot approve prefix through {target_run_id}: Run {rid} was already denied"
            )
    return [nodes_map[rid] for rid in chain_ids]


def _select_single_node_target(
    stack: RunStackView, target_run_id: str | None
) -> list[StackedRunNodeView]:
    if not target_run_id:
        raise StackDecisionError("approve_node requires target_run_id")
    node = _node_by_id(stack, target_run_id)
    nodes_map = {item.run_id: item for item in stack.nodes}
    approved = {item.run_id for item in stack.nodes if item.decision_status == "approved"}
    _validate_node_ancestors(
        node, nodes_map=nodes_map, parents=_parent_map(stack), approved_or_planned=approved
    )
    return [node]


def _select_approval_targets(
    stack: RunStackView,
    *,
    action: Literal["approve_all", "approve_prefix", "approve_node"],
    target_run_id: str | None,
    run_ids: Sequence[str] | None,
) -> list[StackedRunNodeView]:
    if action == "approve_all":
        if not stack.has_pending:
            if stack.denied_count > 0:
                raise AlreadyDecidedError(
                    f"Stack {stack.root_run_id} already has denied Runs and cannot be approved"
                )
            return []
        if not stack.can_approve_all:
            raise AncestorDeniedError(
                f"Stack {stack.root_run_id} has pending Runs under a denied ancestor"
            )
        return [node for node in stack.nodes if node.decision_status == "pending"]
    if action == "approve_prefix":
        return _select_prefix_targets(stack, target_run_id=target_run_id, run_ids=run_ids)
    return _select_single_node_target(stack, target_run_id)


def _decision_event_id(decision_id: str) -> str:
    """The canonical event id for one decision record's stacked-decision event.

    Deriving the id from the durable ``decision_id`` — minted by #2828's
    decision stream, not by this projection — is the reconciliation contract
    ADR-081226-7248 requires when a state transition and its event persistence
    cannot be one transaction: the #2828 decide commit and the canonical append
    are two separate durable writes, so the durable decision stream acts as the
    outbox and every emission (first attempt or reconciled retry) is made with
    the SAME id. The canonical store's event-id dedupe then decides whether
    anything is written: a decision committed before a transient spine outage
    can never permanently lack its event, because the retry re-emits and the
    store either inserts or returns the already-durable event. No second event
    store, sequence authority, or execution authority is involved.
    """
    return f"stkdec-{decision_id}"


def _decision_event_type(record: DecisionRecord, *, cascade: bool) -> str:
    """Pick the event type from the record's durable outcome, not the request."""
    if record.outcome == "approved":
        return EVENT_RUN_DECISION_APPROVED
    return EVENT_RUN_DECISION_CASCADE_DENIED if cascade else EVENT_RUN_DECISION_DENIED


async def _emit_decision_event(
    publisher: CanonicalEventPublisher,
    *,
    record: DecisionRecord,
    node: StackedRunNodeView,
    stack_root_run_id: str,
    cascade: bool,
    causation_id: str = "",
    cascade_from_run_id: str | None = None,
    correction: str | None = None,
) -> dict[str, Any]:
    """Emit the canonical event FOR one durable decision record.

    The envelope is built from the record (outcome, reason, deciding lane,
    decision_id, revision) — never from the current request's intent — so a
    reconciled emission after ``already_decided`` describes the decision that
    actually won, whoever made it. A failed append raises
    :class:`CanonicalEventSpineUnavailable`: the decision stays committed (the
    decision stream is the outbox) and any retry of the same action reconciles
    the missing event idempotently.
    """
    payload: dict[str, Any] = {
        "decision_id": record.decision_id,
        "stack_root_run_id": stack_root_run_id,
        "run_id": node.run_id,
        "parent_run_id": node.parent_run_id,
        "revision": record.approved_revision,
        "outcome": record.outcome,
        "reason": record.reason,
    }
    if cascade_from_run_id is not None:
        payload["cascade_from_run_id"] = cascade_from_run_id
    if correction is not None:
        payload["correction"] = correction
    envelope = EventEnvelope(
        type=_decision_event_type(record, cascade=cascade),
        event_id=_decision_event_id(record.decision_id),
        workspace_id=node.workspace_id,
        project_id=node.project_id,
        run_id=node.run_id,
        actor_id=record.stream_id.lane,
        correlation_id=stack_root_run_id,
        causation_id=causation_id,
        source="attention.stacked_decision",
        payload=payload,
    )
    try:
        persisted = await publisher.emit(envelope)
    except CanonicalEventSpineUnavailable:
        raise
    except Exception as exc:
        raise CanonicalEventSpineUnavailable(
            f"canonical event spine did not accept stacked decision event "
            f"{envelope.event_id} for Run {node.run_id}: {exc}"
        ) from exc
    return {
        "event_id": persisted.event_id,
        "sequence": persisted.sequence,
        "type": persisted.type,
        "run_id": persisted.run_id,
        "causation_id": persisted.causation_id,
        "correlation_id": persisted.correlation_id,
    }


_STACK_DECISION_LOCKS: dict[tuple[str, str], asyncio.Lock] = {}


def _stack_decision_lock(workspace_id: str, root_run_id: str) -> asyncio.Lock:
    """Serialize stack decisions per (workspace, root) so concurrent requests
    cannot interleave validation and mutation of the same stack (#2885).

    Targets are selected from a snapshot and each canonical emission yields to
    the event loop; first-decision-wins in the #2828 store keeps the stream
    correct regardless, but without this lock a concurrent action could decide
    nodes between an in-flight action's snapshot and its writes — splitting the
    affected set, emitting interleaved event orders, and rebuilding the outcome
    stack across another action's decisions.
    """

    key = (workspace_id, root_run_id)
    lock = _STACK_DECISION_LOCKS.get(key)
    if lock is None:
        lock = _STACK_DECISION_LOCKS.setdefault(key, asyncio.Lock())
    return lock


async def _reconcile_stack_decided_events(
    *,
    stack: RunStackView,
    kind: str,
    comms: FleetComms,
    publisher: CanonicalEventPublisher,
    events: list[dict[str, Any]],
) -> None:
    """Heal every decided stack node whose canonical event is missing.

    ADR-081226-7248's outbox rule: where a state transition (#2828 decide
    commit) and its event persistence (canonical append) cannot be one
    transaction, the durable decision stream is the outbox and every
    decision's canonical event id is derived from its durable decision_id
    (see :func:`_decision_event_id`). Re-emitting each decided node's event
    idempotently therefore converges the stack: a committed decision can
    never permanently lack its event, no matter which attempt or outage
    recorded it — and no event can claim a decision that never committed.
    Present events are deduped by the canonical store (no duplicates, no
    rewrites). Runs BEFORE the caller's own decides so healed history is
    ordered before this action's new events.
    """
    nodes_map = {node.run_id: node for node in stack.nodes}
    for node in stack.nodes:
        if node.decision_status == "pending":
            continue
        record = comms.decision_stream.get_decision(kind, node.run_id, node.revision)
        if record is None:
            continue
        cascade_from: str | None = None
        causation_id = ""
        correction: str | None = None
        if record.outcome == "rejected":
            cascade_from = _cascade_source_from_reason(record.reason)
            if cascade_from is not None:
                ancestor = nodes_map.get(cascade_from)
                if ancestor is not None:
                    ancestor_record = comms.decision_stream.get_decision(
                        kind, cascade_from, ancestor.revision
                    )
                    if ancestor_record is not None:
                        causation_id = _decision_event_id(ancestor_record.decision_id)
            correction = comms.corrective_result(kind, node.run_id, node.revision)
        events.append(
            await _emit_decision_event(
                publisher,
                record=record,
                node=node,
                stack_root_run_id=stack.root_run_id,
                cascade=cascade_from is not None,
                causation_id=causation_id,
                cascade_from_run_id=cascade_from,
                correction=correction,
            )
        )


async def decide_stacked_runs(
    *,
    user_id: str,
    workspace_id: str,
    root_run_id: str,
    action: StackAction,
    actor_id: str,
    target_run_id: str | None = None,
    run_ids: Sequence[str] | None = None,
    reason: str = "",
    now: datetime | None = None,
    runs: Sequence[Run] | None = None,
    comms: FleetComms | None = None,
    event_publisher: CanonicalEventPublisher | None = None,
) -> StackDecisionOutcome:
    """Apply approve_all / approve_prefix / approve_node / deny on one stack."""
    async with _stack_decision_lock(workspace_id, root_run_id):
        return await _decide_stacked_runs_locked(
            user_id=user_id,
            workspace_id=workspace_id,
            root_run_id=root_run_id,
            action=action,
            actor_id=actor_id,
            target_run_id=target_run_id,
            run_ids=run_ids,
            reason=reason,
            now=now,
            runs=runs,
            comms=comms,
            event_publisher=event_publisher,
        )


async def _decide_stacked_runs_locked(
    *,
    user_id: str,
    workspace_id: str,
    root_run_id: str,
    action: StackAction,
    actor_id: str,
    target_run_id: str | None = None,
    run_ids: Sequence[str] | None = None,
    reason: str = "",
    now: datetime | None = None,
    runs: Sequence[Run] | None = None,
    comms: FleetComms | None = None,
    event_publisher: CanonicalEventPublisher | None = None,
) -> StackDecisionOutcome:
    """Apply the decision with the stack lock already held."""
    active_comms = comms if comms is not None else get_decision_comms()
    source_runs = (
        list(runs) if runs is not None else await list_workspace_runs(user_id, workspace_id)
    )
    stacks = build_run_stacks(source_runs, workspace_id=workspace_id, comms=active_comms)
    stack = next(
        (s for s in stacks if s.root_run_id == root_run_id or root_run_id in s.run_ids),
        None,
    )
    if stack is None:
        raise StackNotFoundError(
            f"Stacked dependent-Run chain {root_run_id!r} not found in workspace {workspace_id!r}"
        )

    publisher = event_publisher if event_publisher is not None else _canonical_event_publisher()
    at_iso = (now if now is not None else datetime.now(UTC)).isoformat()
    kind = stream_kind_for_workspace(workspace_id)

    if action == "deny":
        return await _apply_deny(
            stack=stack,
            source_runs=source_runs,
            target_run_id=target_run_id,
            reason=reason,
            actor_id=actor_id,
            at_iso=at_iso,
            kind=kind,
            comms=active_comms,
            publisher=publisher,
        )

    return await _apply_approve(
        action=action,
        stack=stack,
        source_runs=source_runs,
        target_run_id=target_run_id,
        run_ids=run_ids,
        reason=reason,
        actor_id=actor_id,
        at_iso=at_iso,
        kind=kind,
        comms=active_comms,
        publisher=publisher,
    )


async def _apply_approve(
    *,
    action: Literal["approve_all", "approve_prefix", "approve_node"],
    stack: RunStackView,
    source_runs: Sequence[Run],
    target_run_id: str | None,
    run_ids: Sequence[str] | None,
    reason: str,
    actor_id: str,
    at_iso: str,
    kind: str,
    comms: FleetComms,
    publisher: CanonicalEventPublisher | None,
) -> StackDecisionOutcome:
    targets = _select_approval_targets(
        stack, action=action, target_run_id=target_run_id, run_ids=run_ids
    )
    approval_reason = reason.strip() or f"Approved via {action}"
    affected: list[str] = []
    events: list[dict[str, Any]] = []
    all_already_decided = True

    # Heal any decided node whose canonical event is missing before this
    # action's own decides (ADR-081226-7248 outbox reconciliation): retries
    # and stacked actions converge the whole stack, including nodes this
    # action's target selection no longer contains.
    if publisher is not None:
        await _reconcile_stack_decided_events(
            stack=stack, kind=kind, comms=comms, publisher=publisher, events=events
        )

    for node in targets:
        result = comms.decide(
            lane=actor_id,
            kind=kind,
            subject=node.run_id,
            revision=node.revision,
            outcome="approved",
            reason=approval_reason,
            at=at_iso,
        )
        if result.already_decided:
            # First decision wins; its canonical event was already reconciled
            # by the stack-wide pass above (echo records are never re-decided).
            continue
        all_already_decided = False
        affected.append(node.run_id)
        if publisher is not None:
            events.append(
                await _emit_decision_event(
                    publisher,
                    record=result.record,
                    node=node,
                    stack_root_run_id=stack.root_run_id,
                    cascade=False,
                )
            )

    updated = next(
        s
        for s in build_run_stacks(source_runs, workspace_id=stack.workspace_id, comms=comms)
        if s.root_run_id == stack.root_run_id
    )
    return StackDecisionOutcome(
        action=action,
        stack=updated,
        affected_run_ids=tuple(affected),
        cascade_denied_run_ids=(),
        already_decided=all_already_decided,
        events=tuple(events),
        corrections=updated.corrections,
    )


async def _apply_cascade_denial(
    *,
    descendant_ids: Sequence[str],
    nodes_map: Mapping[str, StackedRunNodeView],
    stack: RunStackView,
    target: StackedRunNodeView,
    cascade_reason: str,
    actor_id: str,
    at_iso: str,
    kind: str,
    comms: FleetComms,
    publisher: CanonicalEventPublisher,
    causation_event_id: str,
    affected: list[str],
    cascaded: list[str],
    events: list[dict[str, Any]],
    corrections: list[dict[str, str]],
) -> None:
    """Deny every non-approved descendant of ``target``, downward only.

    Each descendant is decided on #2828's stream (first decision wins), its
    correction is composed, and its canonical ``cascade_denied`` event is
    written with ``causation_event_id`` — the direct denial event's
    deterministic id — so the cascade correlation holds in every attempt.
    """
    for desc_id in descendant_ids:
        desc_node = nodes_map[desc_id]
        if desc_node.decision_status == "approved":
            continue
        desc_result = comms.decide(
            lane=actor_id,
            kind=kind,
            subject=desc_node.run_id,
            revision=desc_node.revision,
            outcome="rejected",
            reason=cascade_reason,
            at=at_iso,
        )
        desc_correction = comms.corrective_result(kind, desc_node.run_id, desc_node.revision)
        if desc_correction is not None:
            corrections.append(
                {
                    "run_id": desc_node.run_id,
                    "revision": desc_node.revision,
                    "corrective_result": desc_correction,
                }
            )
        if not desc_result.already_decided:
            affected.append(desc_node.run_id)
            cascaded.append(desc_node.run_id)
            events.append(
                await _emit_decision_event(
                    publisher,
                    record=desc_result.record,
                    node=desc_node,
                    stack_root_run_id=stack.root_run_id,
                    cascade=True,
                    causation_id=causation_event_id,
                    cascade_from_run_id=target.run_id,
                    correction=desc_correction,
                )
            )


async def _apply_deny(
    *,
    stack: RunStackView,
    source_runs: Sequence[Run],
    target_run_id: str | None,
    reason: str,
    actor_id: str,
    at_iso: str,
    kind: str,
    comms: FleetComms,
    publisher: CanonicalEventPublisher | None,
) -> StackDecisionOutcome:
    if not target_run_id:
        raise StackDecisionError("deny requires target_run_id")
    target = _node_by_id(stack, target_run_id)
    if target.decision_status == "approved":
        raise AlreadyDecidedError(
            f"Run {target.run_id} was already approved; first decision wins and cannot be denied"
        )
    if publisher is None:
        raise CanonicalEventSpineUnavailable(
            "canonical event publisher is required to record denial cascade events"
        )

    deny_reason = reason.strip() or "Denied by operator"
    nodes_map = {node.run_id: node for node in stack.nodes}
    ordered_ids = [node.run_id for node in stack.nodes]
    descendant_ids = _descendants_of(target.run_id, ordered_ids, _parent_map(stack))

    affected: list[str] = []
    cascaded: list[str] = []
    events: list[dict[str, Any]] = []
    corrections: list[dict[str, str]] = []

    # Heal any decided node whose canonical event is missing before this
    # denial's own decides (ADR-081226-7248 outbox reconciliation) — including
    # a direct denial committed by an earlier attempt whose emission hit a
    # transient spine outage.
    await _reconcile_stack_decided_events(
        stack=stack, kind=kind, comms=comms, publisher=publisher, events=events
    )

    direct_result = comms.decide(
        lane=actor_id,
        kind=kind,
        subject=target.run_id,
        revision=target.revision,
        outcome="rejected",
        reason=deny_reason,
        at=at_iso,
    )
    direct_correction = comms.corrective_result(kind, target.run_id, target.revision)
    if direct_correction is not None:
        corrections.append(
            {
                "run_id": target.run_id,
                "revision": target.revision,
                "corrective_result": direct_correction,
            }
        )

    # Causation is derived from the durable decision record, not from whether
    # the direct emission succeeded: the direct event's canonical id is
    # deterministic (see _decision_event_id), so every cascade event written
    # in ANY attempt carries the exact direct event id, even when the direct
    # event itself only lands on a later reconciling retry.
    causation_event_id = _decision_event_id(direct_result.record.decision_id)
    if not direct_result.already_decided:
        affected.append(target.run_id)
        events.append(
            await _emit_decision_event(
                publisher,
                record=direct_result.record,
                node=target,
                stack_root_run_id=stack.root_run_id,
                cascade=False,
                correction=direct_correction,
            )
        )

    cascade_reason = (
        f"Cascade-denied because ancestor Run {target.run_id} was denied: {deny_reason}"
    )
    await _apply_cascade_denial(
        descendant_ids=descendant_ids,
        nodes_map=nodes_map,
        stack=stack,
        target=target,
        cascade_reason=cascade_reason,
        actor_id=actor_id,
        at_iso=at_iso,
        kind=kind,
        comms=comms,
        publisher=publisher,
        causation_event_id=causation_event_id,
        affected=affected,
        cascaded=cascaded,
        events=events,
        corrections=corrections,
    )

    updated = next(
        s
        for s in build_run_stacks(source_runs, workspace_id=stack.workspace_id, comms=comms)
        if s.root_run_id == stack.root_run_id
    )
    return StackDecisionOutcome(
        action="deny",
        stack=updated,
        affected_run_ids=tuple(affected),
        cascade_denied_run_ids=tuple(cascaded),
        already_decided=not affected,
        events=tuple(events),
        corrections=tuple(corrections),
    )


def workspace_agent_corrections(
    workspace_id: str, *, comms: FleetComms | None = None
) -> list[dict[str, str]]:
    """Collect active #2828 rejection corrections for a Workspace's Agent turn.

    Reads directly from #2828's durable decision-stream audit trail and composes
    each correction through :meth:`FleetComms.corrective_result` — never from a
    second store and strictly scoped to ``workspace_id``.
    """
    if not workspace_id or not workspace_id.strip():
        return []
    active_comms = comms if comms is not None else get_decision_comms()
    kind = stream_kind_for_workspace(workspace_id)
    latest_by_subject: dict[str, tuple[str, str]] = {}
    for event in active_comms.decision_audit():
        if event.event_type == DECISION_RECORDED and event.kind == kind:
            latest_by_subject[event.subject] = (event.subject, event.revision)

    out: list[dict[str, str]] = []
    for run_id, revision in latest_by_subject.values():
        reason = active_comms.decision_stream.get_rejection_reason(kind, run_id, revision)
        if reason is None:
            continue
        correction = active_comms.corrective_result(kind, run_id, revision)
        if correction is not None:
            out.append(
                {
                    "run_id": run_id,
                    "revision": revision,
                    "reason": reason,
                    "corrective_result": correction,
                }
            )
    return out
