"""Workspace Attention: a read-time projection over canonical sources (#1049).

Owner decision (2026-09-25, on #1049): Attention is computed on every read
from the owners that already hold the state — human-paused NodeRuns in the
durable run store, failed Runs behind the scoped Run-inspection door, unread
agent messages, and pending optimizer proposals. An item's ``answer_href``
points at the canonical HITL answer route when the source is a pause; other
owners keep their own settle doors (optimizer accept/reject, message read).

The one thing this module may persist is a **defer/dismiss preference**
(same shape as Home adaptive dismissals): evidence that the user asked not
to see a source id in this Workspace. That is not a second Attention store
and does not transition HITL/Run/message/proposal state.

Classification uses deterministic evidence only. A persisted HITL deadline
inside the horizon makes an item time-sensitive; every other human pause and
every failed Run is queued. Unread critical messages are severity; unread
warnings are queued; unread info and pending optimizer proposals enter as
proactive (Waiting). Age is never evidence on its own, so an item that has
merely waited a long time keeps the class it had on day one.
"""

from __future__ import annotations

import logging
import math
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import stores
from routes.hitl import PendingHumanWork, disclose_pending_items

from maistro.branding import TenantBrandingPolicy
from maistro.graph.durable_runs import (
    MAX_PENDING_SCAN_RECORDS,
    HitlAuthorization,
    HitlSettlementError,
    pending_hitl_records,
)
from maistro.graph.durable_runs.hitl import hitl_deadline, settlement_time
from maistro.graph.nodes.base import PAUSE_AWAITING_HUMAN_APPROVAL, PAUSE_AWAITING_HUMAN_REVIEW
from maistro.runs.model import AttemptStatus
from maistro.security.sentinel.approval_effects import requires_human_approval
from services import engine as engine_service
from services.dag_run_inspection import list_visible_runs
from services.dag_run_store import MAX_RUNS
from services.interactions import _delivery_of, _delivery_status, _reviewer_binding
from services.model_store import JsonStore
from services.optimizer import DECISION_PENDING, list_proposals
from services.workshop_events import detect_workspace_trunk_incidents
from services.workspace_authority import hitl_membership_mutation_lock, is_member

DISMISSALS_STORE = "attention_dismissals"
dismissal_store: JsonStore = stores.register_json_store(JsonStore(DISMISSALS_STORE))

logger = logging.getLogger("hive.attention")

#: Priority ladder (#1049), most important first:
#: severity > time_sensitive > blocking > queued > follow_up > proactive.
ATTENTION_CLASSES: tuple[str, ...] = (
    "severity",
    "time_sensitive",
    "blocking",
    "queued",
    "follow_up",
    "proactive",
)

#: Interruption vocabulary from the issue (blocking / popup / queued / waiting),
#: derived from the priority class so UI never invents ranking client-side.
INTERRUPTION_FOR_CLASS: dict[str, str] = {
    "severity": "blocking",
    "time_sensitive": "popup",
    "blocking": "blocking",
    "queued": "queued",
    "follow_up": "waiting",
    "proactive": "waiting",
}

#: How close a persisted deadline must be before it raises its item.
DEFAULT_TIME_SENSITIVE_HORIZON = timedelta(hours=24)

#: Maximum allowed worker heartbeat age before an active Run surfaces as stale.
DEFAULT_STALE_HEARTBEAT_THRESHOLD = timedelta(minutes=5)

_REPAIR_EXHAUSTION_MARKERS: tuple[str, ...] = (
    "repair budget exhausted",
    "gate failed after",
    "awaiting_human_review",
)
_REPAIR_EXHAUSTION_VERDICTS: frozenset[str] = frozenset({"BLOCKED", "NEEDS-DEEP-REVIEW"})

#: Optimizer proposals at or above this priority_score count as "valuable"
#: Waiting for the quality indicator (not an escalation by themselves).
_VALUABLE_PROPOSAL_SCORE = 0.5

#: Items one response returns, after ordering; the `/v1/hitl/pending` ceiling.
#: Applied only once everything scanned is classified and sorted, so a long
#: backlog of old pauses cannot push a near deadline out of the page.
_MAX_ITEMS = 200

_DECISION_REASONS = {
    PAUSE_AWAITING_HUMAN_APPROVAL: "approval",
    PAUSE_AWAITING_HUMAN_REVIEW: "review",
}

_MESSAGE_CLASS: dict[str, str] = {
    "critical": "severity",
    "warning": "queued",
    "info": "proactive",
}

#: Wired from ``main`` (already an importer of ``routes.messages``) so this
#: module never gains a retirement-ledger edge on the messages router/store.
_MessageRows = Callable[..., list[dict[str, Any]]]
_message_rows_provider: _MessageRows | None = None


async def _generation_stack_items(*, workspace_id: str) -> list[_Item]:
    """One pending stacked-generation decision → Needs-you (#2870, #2828).

    Evolution generations are dependent canonical Runs; while any node of the
    stack is undecided, Attention surfaces the whole stack as one queued
    decision carrying the chain evidence and the approve/deny hrefs. The
    decision itself is recorded through the canonical evolution routes against
    the shared decision stream -- Attention never terminalizes it, exactly
    like the pack-promotion items above. An evolution service that has not
    started (or holds no undecided stack) simply contributes no items.
    """
    try:
        from services.evolution import EvolutionServiceNotStarted, get_evolution_service

        service = get_evolution_service()
    except (EvolutionServiceNotStarted, ImportError):
        return []
    try:
        pending = await service.pending_generation_stack()
    except Exception:
        return []
    service_workspace = getattr(service, "workspace_id", None)
    if service_workspace is None or str(service_workspace) != workspace_id:
        # The pending stack belongs to the Evolution service's own workspace.
        # Projecting it into any other workspace would leak foreign Run IDs,
        # chain evidence, and decision hrefs to its members (#2870 review).
        return []
    if not pending:
        return []
    chain = [
        {
            "run_id": str(node.get("run_id") or ""),
            "parent_run_id": node.get("parent_run_id"),
            "cycle_number": node.get("cycle_number"),
            "status": str(node.get("status") or ""),
        }
        for node in pending
    ]
    first_id = str(pending[0].get("run_id") or "")
    gate_reason = str(pending[0].get("gate_reason") or "stacked generation pending approval")
    return [
        _Item(
            source_kind="evolve_generation_stack",
            source_id=f"evolve-generation-stack/{first_id}",
            workspace_id=workspace_id,
            attention_class="queued",
            reason=gate_reason,
            evidence={
                "class": "generation_stack",
                "pending": chain,
                "approves_href": "/v1/evolution/generations/approve-all",
                "approve_href": f"/v1/evolution/generations/{first_id}/approve",
                "reject_href": f"/v1/evolution/generations/{first_id}/reject",
            },
            answer_href=None,
        )
    ]


def set_message_rows_provider(provider: _MessageRows | None) -> None:
    """Install the canonical messages list callable (MessageBoard MERGE)."""
    global _message_rows_provider
    _message_rows_provider = provider


def _message_rows() -> list[dict[str, Any]]:
    if _message_rows_provider is None:
        return []
    return list(_message_rows_provider())


@dataclass(frozen=True)
class _Item:
    source_kind: str
    source_id: str
    workspace_id: str
    attention_class: str
    reason: str
    evidence: dict[str, Any] = field(default_factory=dict)
    answer_href: str | None = None
    deadline: datetime | None = None

    def sort_key(self) -> tuple[int, float, str]:
        return (
            ATTENTION_CLASSES.index(self.attention_class),
            self.deadline.timestamp() if self.deadline is not None else math.inf,
            self.source_id,
        )


async def _paused_records(
    user_id: str, workspace_id: str
) -> tuple[list[tuple[Any, PendingHumanWork]], bool, bool]:
    """Human pauses in one Workspace, walked the way `/v1/hitl/pending` walks them.

    The same canonical walk (`pending_hitl_records`, #1109): the store's
    pause-kind projection decides human eligibility before any page is cut,
    and each item-carrying record is revalidated against live membership
    before its payload is disclosed. Workspace-wide (no Project named), the
    continuation index cannot carry Workspace scope, so the store filters it
    from each assembled page and keeps paging — a page of another tenant's
    rows advances the walk instead of ending it, and this Workspace's work
    behind such pages is still reached within one request's inspection
    ceiling. What the second value reports is the one honest remaining cap:
    the record ceiling stopped the walk early, so a later read may find more.

    The third value is ``True`` when the canonical graph spine is not wired
    (standalone Conductor / e2e without a Container). HITL pauses cannot be
    read then — that is an unavailable source, not an empty queue — but
    failed-Run projections still answer, so Attention stays a 200 read
    rather than a 500 for a missing HITL owner.
    """
    from services.dag_agents import CanonicalGraphUnavailable, get_run_store

    try:
        store = get_run_store()
    except CanonicalGraphUnavailable:
        return [], False, True

    authorization = HitlAuthorization(
        effective_principal=user_id,
        workspace_ids=frozenset({workspace_id}),
        membership_check=is_member,
        membership_mutation_lock=hitl_membership_mutation_lock(),
    )
    scan = await pending_hitl_records(
        store,
        authorization=authorization,
        workspace_id=workspace_id,
        project_id=None,
        limit=MAX_PENDING_SCAN_RECORDS,
    )
    found: list[tuple[Any, PendingHumanWork]] = []
    # Attention discloses the pause payload (`_human_item` carries it as
    # evidence), so it is a restricted surface too and goes through the same
    # projection as `/v1/hitl/pending` -- one seam, one policy, no second
    # rendering path that a promotion could take (#2716).
    policies: dict[str, TenantBrandingPolicy] = {}
    for record in scan.records:
        for item in await disclose_pending_items(record, policies=policies, principal=user_id):
            found.append((record, item))
    return found, not scan.exhausted, False


def _deadline(record: Any, node_id: str) -> datetime | None:
    try:
        return hitl_deadline(record, node_id, require_pause=False)
    except HitlSettlementError:
        # A malformed persisted deadline is not evidence of urgency.
        return None


def _human_item(
    record: Any, pending: PendingHumanWork, *, now: datetime, horizon: timedelta
) -> _Item:
    paused_reason = str(pending.payload.get("paused_reason") or "")
    decision = _DECISION_REASONS.get(paused_reason)
    if decision is not None:
        base = f"Run {pending.run_id} is blocked awaiting your {decision} at node {pending.node_id}"
    else:
        base = f"Run {pending.run_id} is waiting on your answer at node {pending.node_id}"
    deadline = _deadline(record, pending.node_id)
    answer_href: str | None = f"/v1/hitl/{pending.run_id}/{pending.node_id}/answer"
    time_sensitive = False
    reason = base
    if deadline is not None and deadline <= now:
        # The store refuses answers at or after the deadline, so offering one
        # would point the user at a door that is already shut.
        reason = f"Answer deadline passed at {deadline.isoformat()}; awaiting expiry. {base}"
        answer_href = None
    elif deadline is not None and deadline - now <= horizon:
        time_sensitive = True
        reason = f"Answer due by {deadline.isoformat()}; {base}"
    # Interaction-management evidence (#2722): the pause's own metadata is the
    # only source. A reviewer binding or delivery block the canonical pause
    # carries is disclosed; anything else stays absent rather than invented,
    # so Attention keeps reporting exactly what the durable state says.
    evidence: dict[str, Any] = {
        "paused_reason": paused_reason or None,
        "deadline": deadline.isoformat() if deadline else None,
        "paused_at": pending.paused_at,
        "payload": pending.payload,
    }
    run_project_id = getattr(record.run, "project_id", None)
    if run_project_id:
        evidence["project_id"] = str(run_project_id)
    run_goal_id = getattr(record.run, "goal_id", None)
    if run_goal_id:
        evidence["goal_id"] = str(run_goal_id)
    recipient = _reviewer_binding(pending.payload)
    if recipient is not None:
        evidence["recipient"] = recipient
    delivery = _delivery_of(pending.payload)
    if delivery is not None:
        evidence["delivery"] = delivery
        evidence["delivery_status"] = _delivery_status(delivery)

    # Mandatory APPROVAL_REQUIRED_EFFECTS gate projection (SPEC-121626-52fd @AC-10):
    # non-bypassable effects elevate to blocking mandatory_effect_approval items
    # carrying the effect class and canonical HITL answer_href.
    raw_effect = str(
        pending.payload.get("effect_class") or pending.payload.get("mandatory_effect") or ""
    ).strip()
    if raw_effect and requires_human_approval(raw_effect):
        effect_class = raw_effect.lower()
        autonomy_mode = str(pending.payload.get("autonomy_mode") or "autonomous")
        evidence["actor"] = "gate"
        evidence["run_id"] = pending.run_id
        evidence["effect_class"] = effect_class
        evidence["mandatory_approval"] = True
        evidence["autonomy_mode"] = autonomy_mode
        evidence["actions"] = ["approve", "deny"]
        evidence["interruption"] = "blocking"
        return _Item(
            source_kind="mandatory_effect_approval",
            source_id=f"{pending.run_id}/{pending.node_id}",
            workspace_id=record.run.workspace_id,
            attention_class="blocking",
            reason=(
                f"Mandatory human approval required for effect '{effect_class}' "
                f"on run {pending.run_id} at node {pending.node_id}"
            ),
            evidence=evidence,
            answer_href=answer_href,
            deadline=deadline,
        )

    return _Item(
        source_kind="hitl_node_run",
        source_id=f"{pending.run_id}/{pending.node_id}",
        workspace_id=record.run.workspace_id,
        attention_class="time_sensitive" if time_sensitive else "queued",
        reason=reason,
        evidence=evidence,
        answer_href=answer_href,
        deadline=deadline,
    )


def _parse_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(float(value), tz=UTC)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    return None


def _is_repair_budget_exhausted(summary: dict[str, Any]) -> bool:
    if summary.get("repair_budget_exhausted") or summary.get("awaiting_human_review"):
        return True
    verdict = str(summary.get("verification_verdict") or "").strip()
    if verdict in _REPAIR_EXHAUSTION_VERDICTS:
        return True
    error_text = str(summary.get("error") or "").lower()
    return any(marker in error_text for marker in _REPAIR_EXHAUSTION_MARKERS)


def _repair_exhausted_item(summary: dict[str, Any]) -> _Item:
    run_id = str(summary.get("id") or "")
    error = summary.get("error")
    verdict = summary.get("verification_verdict")
    cycles_used = summary.get("repair_cycles_used")
    cycles_max = summary.get("repair_cycles_max")
    detail = str(error or verdict or "repair budget exhausted")
    return _Item(
        source_kind="builders_repair_exhausted",
        source_id=run_id,
        workspace_id=str(summary.get("workspace_id") or ""),
        attention_class="blocking",
        reason=f"Builders repair budget exhausted on run {run_id}: {detail}",
        evidence={
            "run_id": run_id,
            "dag_id": summary.get("dag_id") or None,
            "error": error,
            "verdict": verdict,
            "repair_cycles_used": cycles_used,
            "repair_cycles_max": cycles_max,
            "actions": ["grant_plus_one_cycle", "take_over", "cancel"],
            "cancel_href": f"/v1/dag-runs/{run_id}/cancel",
            "evidence_href": f"/v1/dag-runs/{run_id}/evidence",
            "interruption": "blocking",
        },
        answer_href=None,
    )


def _stale_heartbeat_item(
    *,
    run_id: str,
    workspace_id: str,
    attention_class: str,
    telemetry_state: str,
    reason: str,
    heartbeat_age_s: int | None,
    threshold: timedelta,
    attempt_id: str | None = None,
    dag_id: str | None = None,
) -> _Item:
    return _Item(
        source_kind="stale_worker_heartbeat",
        source_id=run_id,
        workspace_id=workspace_id,
        attention_class=attention_class,
        reason=reason,
        evidence={
            "run_id": run_id,
            "attempt_id": attempt_id,
            "dag_id": dag_id,
            "telemetry_state": telemetry_state,
            "heartbeat_age_s": heartbeat_age_s,
            "threshold_s": int(threshold.total_seconds()),
            "cancel_href": f"/v1/dag-runs/{run_id}/cancel",
            "evidence_href": f"/v1/dag-runs/{run_id}/evidence",
            "interruption": INTERRUPTION_FOR_CLASS[attention_class],
        },
        answer_href=None,
    )


def _inspect_running_attempt_lease(
    att: Any,
    *,
    run_id: str,
    workspace_id: str,
    dag_id: str | None,
    now: datetime,
    threshold: timedelta,
) -> _Item | None:
    lease = att.execution_lease
    if lease is None:
        return _stale_heartbeat_item(
            run_id=run_id,
            workspace_id=workspace_id,
            attention_class="severity",
            telemetry_state="missing",
            reason=f"Run {run_id} attempt {att.attempt_id} has no worker lease heartbeat telemetry",
            heartbeat_age_s=None,
            threshold=threshold,
            attempt_id=att.attempt_id,
            dag_id=dag_id,
        )
    metrics = att.metrics if isinstance(att.metrics, dict) else {}
    reported_hb = _parse_timestamp(metrics.get("last_heartbeat_at"))
    last_hb = reported_hb or lease.issued_at
    if lease.expires_at is not None and lease.expires_at <= now:
        age_s = max(0, int((now - last_hb).total_seconds()))
        return _stale_heartbeat_item(
            run_id=run_id,
            workspace_id=workspace_id,
            attention_class="severity",
            telemetry_state="lease_expired",
            reason=f"Run {run_id} worker lease expired on attempt {att.attempt_id}",
            heartbeat_age_s=age_s,
            threshold=threshold,
            attempt_id=att.attempt_id,
            dag_id=dag_id,
        )
    if reported_hb is None and lease.expires_at is not None:
        # Renewing a lease moves only ``expires_at``: ``issued_at`` stays the
        # moment the Attempt was first leased, so it is the Attempt's age, not
        # its heartbeat's. A finite lease that has not expired is itself the
        # proof that its holder renewed within the lease's lifetime, and a
        # worker that stops renewing is reported above as ``lease_expired``.
        # Without a reported heartbeat time there is nothing older to measure.
        return None
    if now - last_hb > threshold:
        age_s = max(0, int((now - last_hb).total_seconds()))
        return _stale_heartbeat_item(
            run_id=run_id,
            workspace_id=workspace_id,
            attention_class="blocking",
            telemetry_state="stale",
            reason=f"Run {run_id} worker heartbeat stale ({age_s}s > {int(threshold.total_seconds())}s)",
            heartbeat_age_s=age_s,
            threshold=threshold,
            attempt_id=att.attempt_id,
            dag_id=dag_id,
        )
    return None


async def _canonical_heartbeat_item(
    summary: dict[str, Any],
    *,
    now: datetime,
    threshold: timedelta,
) -> tuple[bool, _Item | None]:
    """Inspect canonical Attempt leases for one running Run.

    Returns ``(handled, item_or_none)``. ``handled=True`` with ``item=None``
    means canonical lease telemetry explicitly proved the worker is healthy.
    """
    try:
        store = getattr(engine_service.get_engine(), "run_store", None)
    except RuntimeError:
        return False, None
    if store is None:
        return False, None

    run_id = str(summary.get("id") or "")
    canonical_id = str(summary.get("canonical_run_id") or run_id)
    workspace_id = str(summary.get("workspace_id") or "")
    dag_id = summary.get("dag_id") or None
    node_runs = await store.list_node_runs(canonical_id)
    if not node_runs:
        return False, None

    attempts: list[Any] = []
    for nr in node_runs:
        attempts.extend(await store.list_attempts(nr.node_run_id))
    if not attempts:
        return False, None

    running_attempts = [att for att in attempts if att.status is AttemptStatus.RUNNING]
    if not running_attempts:
        return True, _stale_heartbeat_item(
            run_id=run_id,
            workspace_id=workspace_id,
            attention_class="severity",
            telemetry_state="exited_unreconciled",
            reason=f"Run {run_id} is marked running but all worker Attempts have exited unreconciled",
            heartbeat_age_s=None,
            threshold=threshold,
            dag_id=dag_id,
        )

    for att in running_attempts:
        issue = _inspect_running_attempt_lease(
            att,
            run_id=run_id,
            workspace_id=workspace_id,
            dag_id=dag_id,
            now=now,
            threshold=threshold,
        )
        if issue is not None:
            return True, issue
    return True, None


async def _running_heartbeat_item(
    summary: dict[str, Any],
    *,
    now: datetime,
    threshold: timedelta,
) -> _Item | None:
    """Evaluate liveness for one active Run; never treats missing telemetry as healthy."""
    handled, canonical_item = await _canonical_heartbeat_item(summary, now=now, threshold=threshold)
    if handled:
        return canonical_item

    run_id = str(summary.get("id") or "")
    workspace_id = str(summary.get("workspace_id") or "")
    dag_id = summary.get("dag_id") or None
    if summary.get("worker_exited") or summary.get("lease_expired"):
        return _stale_heartbeat_item(
            run_id=run_id,
            workspace_id=workspace_id,
            attention_class="severity",
            telemetry_state="exited_unreconciled",
            reason=f"Run {run_id} worker exited without reconciling Run lifecycle",
            heartbeat_age_s=None,
            threshold=threshold,
            dag_id=dag_id,
        )

    hb_ts = _parse_timestamp(
        summary.get("last_heartbeat_at")
        or summary.get("heartbeat_at")
        or summary.get("lease_renewed_at")
    )
    if hb_ts is None:
        return _stale_heartbeat_item(
            run_id=run_id,
            workspace_id=workspace_id,
            attention_class="blocking",
            telemetry_state="missing",
            reason=f"Run {run_id} is running with missing worker heartbeat telemetry",
            heartbeat_age_s=None,
            threshold=threshold,
            dag_id=dag_id,
        )

    if now - hb_ts > threshold:
        age_s = max(0, int((now - hb_ts).total_seconds()))
        return _stale_heartbeat_item(
            run_id=run_id,
            workspace_id=workspace_id,
            attention_class="blocking",
            telemetry_state="stale",
            reason=f"Run {run_id} worker heartbeat stale ({age_s}s > {int(threshold.total_seconds())}s)",
            heartbeat_age_s=age_s,
            threshold=threshold,
            dag_id=dag_id,
        )
    return None


def _failed_item(summary: dict[str, Any]) -> _Item:
    run_id = str(summary.get("id") or "")
    error = summary.get("error")
    failed_node_keys = sorted(
        str(node) for node, state in (summary.get("node_states") or {}).items() if state == "failed"
    )
    return _Item(
        source_kind="failed_run",
        source_id=run_id,
        workspace_id=str(summary.get("workspace_id") or ""),
        attention_class="queued",
        reason=f"Run {run_id} failed: {error}" if error else f"Run {run_id} failed",
        evidence={
            "error": error,
            "failed_node_keys": failed_node_keys,
            "dag_id": summary.get("dag_id") or None,
            "project_id": summary.get("project_id") or None,
            "finished_at": summary.get("finished_at"),
        },
    )


async def _trunk_incident_items(
    user_id: str,
    workspace_id: str,
    *,
    now: datetime,
) -> list[_Item]:
    """Collapse cross-lane CI failures / verified advisories into grouped Trunk Incident cards."""
    runs = [
        summary
        for summary in await list_visible_runs(user_id, limit=MAX_RUNS)
        if summary.get("workspace_id") == workspace_id
    ]
    if not runs:
        return []
    try:
        run_store = getattr(engine_service.get_engine(), "run_store", None)
    except RuntimeError:
        run_store = None
    incidents = await detect_workspace_trunk_incidents(runs, run_store=run_store, now=now)
    items: list[_Item] = []
    for inc in incidents:
        signature = str(inc["signature"])
        affected_run_ids = list(inc["affected_run_ids"])
        items.append(
            _Item(
                source_kind="ci_trunk_incident",
                source_id=signature,
                workspace_id=workspace_id,
                attention_class="severity",
                reason=str(inc["why"]),
                evidence={
                    "actor": "system",
                    "signature": signature,
                    "affected_run_ids": affected_run_ids,
                    "affected_lanes": list(inc["affected_lanes"]),
                    "lane_count": int(inc["lane_count"]),
                    "classification": str(inc["classification"]),
                    "is_dependency_advisory": bool(inc["is_dependency_advisory"]),
                    "why": str(inc["why"]),
                    "actions": list(inc["actions"]),
                    "interruption": "blocking",
                },
                answer_href=None,
            )
        )
    return items


async def _run_health_items(
    user_id: str,
    workspace_id: str,
    *,
    now: datetime,
    stale_heartbeat_threshold: timedelta,
) -> list[_Item]:
    runs = await list_visible_runs(user_id, limit=MAX_RUNS)
    items: list[_Item] = []
    for summary in runs:
        if summary.get("workspace_id") != workspace_id:
            continue
        status = str(summary.get("status") or "")
        pending_effect = str(summary.get("pending_effect_class") or "").strip()
        if pending_effect and requires_human_approval(pending_effect):
            run_id = str(summary.get("id") or "")
            node_id = str(summary.get("paused_node_id") or "approval_gate")
            items.append(
                _Item(
                    source_kind="mandatory_effect_approval",
                    source_id=f"{run_id}/{node_id}",
                    workspace_id=workspace_id,
                    attention_class="blocking",
                    reason=(
                        f"Mandatory human approval required for effect '{pending_effect.lower()}' "
                        f"on run {run_id}"
                    ),
                    evidence={
                        "actor": "gate",
                        "run_id": run_id,
                        "effect_class": pending_effect.lower(),
                        "mandatory_approval": True,
                        "autonomy_mode": str(summary.get("autonomy_mode") or "autonomous"),
                        "actions": ["approve", "deny"],
                        "interruption": "blocking",
                    },
                    answer_href=f"/v1/hitl/{run_id}/{node_id}/answer",
                )
            )
        if status == "failed":
            if _is_repair_budget_exhausted(summary):
                items.append(_repair_exhausted_item(summary))
            else:
                items.append(_failed_item(summary))
        elif status == "running":
            hb_item = await _running_heartbeat_item(
                summary,
                now=now,
                threshold=stale_heartbeat_threshold,
            )
            if hb_item is not None:
                items.append(hb_item)
    return items


def _message_item(row: dict[str, Any], *, workspace_id: str) -> _Item | None:
    """Unread agent message → Attention class (MessageBoard MERGE, #1049).

    Messages have no Workspace column today: they are intentionally
    user-global notifications projected into every Workspace the caller can
    read. Critical → severity (blocking interruption); warning → queued;
    info → proactive (Waiting). Read rows stay off the projection.
    """
    if row.get("read"):
        return None
    msg_id = str(row.get("id") or "")
    if not msg_id:
        return None
    priority = str(row.get("priority") or "info")
    attention_class = _MESSAGE_CLASS.get(priority, "proactive")
    subject = str(row.get("subject") or "(no subject)")
    from_agent = str(row.get("from_agent") or "agent")
    category = str(row.get("category") or "general")
    return _Item(
        source_kind="agent_message",
        source_id=msg_id,
        workspace_id=workspace_id,
        attention_class=attention_class,
        reason=f"Message from {from_agent}: {subject}",
        evidence={
            "from_agent": from_agent,
            "to": row.get("to"),
            "subject": subject,
            "body": row.get("body"),
            "priority": priority,
            "category": category,
            "created_at": row.get("created_at"),
            "synthetic": bool(row.get("synthetic")),
            "user_global": True,
            "interruption": INTERRUPTION_FOR_CLASS[attention_class],
        },
        answer_href=None,
    )


def _message_items(*, workspace_id: str) -> list[_Item]:
    # Provider is installed by main from routes.messages.list_messages so
    # Attention does not become a new importer of a retiring surface (#1046).
    items: list[_Item] = []
    for row in _message_rows():
        if not isinstance(row, dict):
            continue
        item = _message_item(row, workspace_id=workspace_id)
        if item is not None:
            items.append(item)
    return items


def _optimizer_item(row: dict[str, Any], *, workspace_id: str) -> _Item | None:
    """Pending optimizer proposal → proactive Waiting (OptimizationInbox MERGE).

    Only proposals whose ``workspace_id`` matches are projected, so one
    Workspace's suggestions never bleed into another. Accept/reject stay on
    the canonical optimizer routes — Attention does not terminalize them.
    """
    if str(row.get("decision") or "") != DECISION_PENDING:
        return None
    if str(row.get("workspace_id") or "") != workspace_id:
        return None
    proposal_id = str(row.get("id") or "")
    if not proposal_id:
        return None
    dag_id = str(row.get("dag_id") or "")
    kind = str(row.get("kind") or "proposal")
    rationale = str(row.get("rationale") or "").strip()
    score = float(row.get("priority_score") or 0.0)
    reason = (
        f"Optimizer suggests {kind} on DAG {dag_id}: {rationale}"
        if rationale
        else f"Optimizer suggests {kind} on DAG {dag_id}"
    )
    topology = row.get("topology_proposal")
    evidence: dict[str, Any] = {
        "dag_id": dag_id or None,
        "kind": kind,
        "field_path": row.get("field_path"),
        "rationale": rationale or None,
        "priority_score": score,
        "class": row.get("class"),
        "blocked_by_edit_lock": bool(row.get("blocked_by_edit_lock")),
        "interruption": "waiting",
        "accept_href": f"/v1/optimizer/proposals/{proposal_id}/accept",
        "reject_href": f"/v1/optimizer/proposals/{proposal_id}/reject",
    }
    # Preserve concrete mutation details so Accept can show from→to (ex-
    # OptimizationInbox). Do not invent a topology when the proposal has none.
    if isinstance(topology, dict):
        evidence["topology_proposal"] = {
            key: topology.get(key)
            for key in (
                "kind",
                "target_node_id",
                "from_value",
                "to_value",
                "expected_improvement",
            )
            if key in topology
        }
    return _Item(
        source_kind="optimizer_proposal",
        source_id=proposal_id,
        workspace_id=workspace_id,
        attention_class="proactive",
        reason=reason,
        evidence=evidence,
        answer_href=None,
    )


def _optimizer_items(*, workspace_id: str) -> list[_Item]:
    # Read through services.optimizer.list_proposals (already an allowed
    # importer of optimizer_proposals) so Attention does not gain a store edge.
    # Scope by Workspace *before* the 200 cap so another Workspace's newer
    # pending rows cannot hide this Workspace's proposals.
    items: list[_Item] = []
    for row in list_proposals(
        decision=DECISION_PENDING, workspace_id=workspace_id, limit=_MAX_ITEMS
    ):
        if not isinstance(row, dict):
            continue
        item = _optimizer_item(row, workspace_id=workspace_id)
        if item is not None:
            items.append(item)
    return items


def _pack_promotion_item(request: Any, *, workspace_id: str) -> _Item | None:
    """Pending preferred pack promotion → proactive Waiting (#2829).

    A ``preferred`` pack promotion needs a recorded human approval; Attention
    is the surface that names the request and carries the approve/reject
    hrefs. The decision itself is recorded through the canonical evolution
    routes — Attention does not terminalize it, exactly like the optimizer
    proposals above.
    """
    request_id = str(getattr(request, "request_id", "") or "")
    if not request_id:
        return None
    trial_id = str(getattr(request, "trial_id", "") or "")
    benchmark = str(getattr(request, "benchmark", "") or "")
    eval_hash = str(getattr(request, "eval_hash", "") or "")
    return _Item(
        source_kind="evolve_pack_promotion",
        source_id=request_id,
        workspace_id=workspace_id,
        attention_class="proactive",
        reason=(
            f"Evolve pack trial {trial_id} requests preferred promotion on "
            f"benchmark {benchmark}; human approval required"
        ),
        evidence={
            "trial_id": trial_id,
            "benchmark": benchmark,
            "eval_hash": eval_hash,
            "class": "preferred_promotion",
            "interruption": "waiting",
            "approve_href": f"/v1/evolution/pack-promotions/{request_id}/approve",
            "reject_href": f"/v1/evolution/pack-promotions/{request_id}/reject",
        },
        answer_href=None,
    )


def _pack_promotion_items(*, workspace_id: str) -> list[_Item]:
    # Read through services.evolution.get_evolution_service (already the
    # service seam) so Attention does not gain a store edge. An evolution
    # service that has not started (or runs the quarantined tournament) simply
    # contributes no items.
    try:
        from services.evolution import EvolutionServiceNotStarted, get_evolution_service

        service = get_evolution_service()
    except (EvolutionServiceNotStarted, ImportError):
        return []
    items: list[_Item] = []
    for request in service.pending_pack_approvals():
        item = _pack_promotion_item(request, workspace_id=workspace_id)
        if item is not None:
            items.append(item)
    return items


def _discovery_item(
    row: dict[str, Any], *, workspace_id: str, now: datetime, horizon: timedelta
) -> _Item | None:
    """Surfaced discovery item → proactive Waiting by default (#1051).

    Escalation follows the #1049 rule that time alone never promotes: the
    only class above proactive a discovery can hold is `time_sensitive`, and
    only when the item carries a source-declared expiry inside the horizon
    (e.g. a sale window). A discovery never reads as severity or blocking —
    ordinary proactive content waits.
    """
    fingerprint = str(row.get("fingerprint") or "")
    if not fingerprint:
        return None
    title = str(row.get("title") or "")[:120]
    explain = str(row.get("explain") or "").strip()
    reason = f"Discovered for you: {title}" + (f" — {explain}" if explain else "")
    deadline: datetime | None = None
    expires = str(row.get("expires_at") or "").strip()
    if expires:
        try:
            stamp = datetime.fromisoformat(expires.replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=UTC)
            deadline = stamp
        except ValueError:
            deadline = None
    attention_class = (
        "time_sensitive"
        if deadline is not None and datetime.now(UTC) < deadline <= now + horizon
        else "proactive"
    )
    return _Item(
        source_kind="discovery_item",
        source_id=fingerprint,
        workspace_id=workspace_id,
        attention_class=attention_class,
        reason=reason,
        evidence={
            "title": title,
            "url": str(row.get("url") or ""),
            "category": str(row.get("category") or ""),
            "explain": explain,
            "matched_topics": row.get("matched_topics") or [],
            "expires_at": expires or None,
            "relevance": row.get("relevance"),
            "novelty": row.get("novelty"),
            "confidence": row.get("confidence"),
            "curated_run_id": str(row.get("run_id") or ""),
            "strategy": str(row.get("strategy") or ""),
            "interruption": INTERRUPTION_FOR_CLASS[attention_class],
        },
        answer_href=None,
    )


async def _discovery_items(
    *, user_id: str, workspace_id: str, now: datetime, horizon: timedelta
) -> list[_Item]:
    """Surfaced discovery items in this Workspace, via the discovery service.

    The discovery service owns the items; this projection only reads. If the
    service cannot answer, discovery contributes nothing to the page rather
    than degrading Attention as a whole.
    """
    from services import discovery as discovery_service

    try:
        body = await discovery_service.surfaced_items(user_id, workspace_id)
    except Exception as exc:
        logger.warning("discovery attention source unavailable: %s", exc)
        return []
    if not isinstance(body, dict):
        return []
    items: list[_Item] = []
    for row in body.get("items", []):
        if isinstance(row, dict):
            item = _discovery_item(row, workspace_id=workspace_id, now=now, horizon=horizon)
            if item is not None:
                items.append(item)
    return items


def _stack_urgency(
    run_ids: frozenset[str],
    hitl_deadlines: dict[str, tuple[str, datetime | None]],
) -> tuple[bool, datetime | None]:
    """Preserve any collapsed member HITL pause's time-sensitivity and earliest deadline."""
    earliest_deadline: datetime | None = None
    is_time_sensitive = False
    for rid in run_ids:
        pair = hitl_deadlines.get(rid)
        if pair is None:
            continue
        cls_name, dl = pair
        if cls_name == "time_sensitive":
            is_time_sensitive = True
        if dl is not None and (earliest_deadline is None or dl < earliest_deadline):
            earliest_deadline = dl
    return is_time_sensitive, earliest_deadline


async def _stacked_run_items(
    *, user_id: str, workspace_id: str, existing_items: list[_Item]
) -> tuple[list[_Item], set[str]]:
    """Project canonical dependent-Run stacks as ONE Attention decision each (#2885)."""
    from services.stacked_run_decisions import (
        STACKED_RUN_SOURCE_KIND,
        list_workspace_run_stacks,
    )

    try:
        stacks = await list_workspace_run_stacks(user_id, workspace_id)
    except Exception as exc:
        logger.warning("stacked run attention source unavailable: %s", exc)
        return [], set()

    if not stacks:
        return [], set()

    hitl_deadlines: dict[str, tuple[str, datetime | None]] = {
        item.source_id.split("/", 1)[0]: (item.attention_class, item.deadline)
        for item in existing_items
        if item.source_kind == "hitl_node_run"
    }

    projected: list[_Item] = []
    covered_run_ids: set[str] = set()
    for stack in stacks:
        covered_run_ids.update(stack.run_ids)
        chain_label = " -> ".join(node.run_id for node in stack.nodes)
        is_time_sensitive, earliest_deadline = _stack_urgency(stack.run_ids, hitl_deadlines)
        if stack.has_pending:
            attention_class = "time_sensitive" if is_time_sensitive else "queued"
            reason = (
                f"Stacked dependent Runs ({len(stack.nodes)} runs, "
                f"{stack.pending_count} pending): {chain_label}"
            )
        else:
            attention_class = "follow_up"
            reason = f"Stacked dependent Runs ({stack.overall_status}): {chain_label}"
        projected.append(
            _Item(
                source_kind=STACKED_RUN_SOURCE_KIND,
                source_id=stack.root_run_id,
                workspace_id=workspace_id,
                attention_class=attention_class,
                reason=reason,
                evidence=stack.to_evidence(),
                answer_href=None,
                deadline=earliest_deadline,
            )
        )
    return projected, covered_run_ids


def _dismissal_key(workspace_id: str, source_kind: str, source_id: str) -> str:
    return f"{workspace_id}:{source_kind}:{source_id}"


def record_dismissal(
    workspace_id: str,
    source_kind: str,
    source_id: str,
    *,
    actor: str,
    action: str = "dismiss",
) -> dict[str, Any]:
    """Record defer/dismiss for one Attention source id (preference evidence).

    Does not settle HITL or change Run state. Keyed by Workspace + source so
    another Workspace's Attention is never filtered by this preference.
    """
    if not source_kind or not source_id:
        raise ValueError("an Attention dismissal names source_kind and source_id")
    if action not in {"dismiss", "defer"}:
        raise ValueError("action must be dismiss or defer")
    key = _dismissal_key(workspace_id, source_kind, source_id)
    now = datetime.now(UTC)
    prior = dismissal_store.get(key)
    prior_count = int(prior.get("count", 0)) if isinstance(prior, dict) else 0
    prior_first = prior.get("first_at") if isinstance(prior, dict) else None
    record = {
        "workspace_id": workspace_id,
        "source_kind": source_kind,
        "source_id": source_id,
        "action": action,
        "count": prior_count + 1,
        "first_at": prior_first or now.isoformat(),
        "last_at": now.isoformat(),
        "dismissed_by": actor,
    }
    dismissal_store[key] = record
    return record


def clear_dismissal(workspace_id: str, source_kind: str, source_id: str) -> bool:
    """Forget a defer/dismiss preference. Returns True when a row was removed."""
    key = _dismissal_key(workspace_id, source_kind, source_id)
    if key in dismissal_store:
        dismissal_store.pop(key)
        return True
    return False


def dismissed_source_ids(workspace_id: str) -> set[tuple[str, str]]:
    """``(source_kind, source_id)`` pairs hidden for this Workspace."""
    prefix = f"{workspace_id}:"
    out: set[tuple[str, str]] = set()
    for key, record in dismissal_store.items():
        if not key.startswith(prefix) or not isinstance(record, dict):
            continue
        kind = str(record.get("source_kind") or "")
        sid = str(record.get("source_id") or "")
        if kind and sid:
            out.add((kind, sid))
    return out


def _waiting_quality(items: list[_Item]) -> dict[str, Any]:
    """Compact Waiting indicator: count + unusually valuable ids (not a rank invent)."""
    waiting = [
        item for item in items if INTERRUPTION_FOR_CLASS.get(item.attention_class) == "waiting"
    ]
    valuable: list[str] = []
    for item in waiting:
        if item.source_kind == "optimizer_proposal":
            score = item.evidence.get("priority_score")
            if isinstance(score, (int, float)) and float(score) >= _VALUABLE_PROPOSAL_SCORE:
                valuable.append(item.source_id)
        elif item.attention_class == "follow_up":
            valuable.append(item.source_id)
    return {
        "count": len(waiting),
        "valuable_source_ids": valuable[:_MAX_ITEMS],
    }


def _summary(
    items: list[_Item],
    *,
    truncated: bool,
    hitl_unavailable: bool,
    dismissed_count: int,
) -> dict[str, Any]:
    counts = Counter(item.attention_class for item in items)
    interruptions = Counter(
        INTERRUPTION_FOR_CLASS[item.attention_class]
        for item in items
        if item.attention_class in INTERRUPTION_FOR_CLASS
    )
    return {
        "counts_by_class": {name: counts[name] for name in ATTENTION_CLASSES if counts[name]},
        "counts_by_interruption": {
            name: interruptions[name]
            for name in ("blocking", "popup", "queued", "waiting")
            if interruptions[name]
        },
        "highest_class": items[0].attention_class if items else None,
        "rising": [
            item.source_id
            for item in items[:_MAX_ITEMS]
            if item.attention_class == "time_sensitive"
        ],
        "waiting_quality": _waiting_quality(items),
        "truncated": truncated,
        # Honest source status: HITL pauses need the canonical graph spine.
        # When it is down, failed-Run items may still populate the page.
        "hitl_unavailable": hitl_unavailable,
        "dismissed_count": dismissed_count,
    }


def _public(item: _Item, rank: int) -> dict[str, Any]:
    return {
        "source_kind": item.source_kind,
        "source_id": item.source_id,
        "workspace_id": item.workspace_id,
        "attention_class": item.attention_class,
        "interruption": INTERRUPTION_FOR_CLASS.get(item.attention_class, "queued"),
        "rank": rank,
        "reason": item.reason,
        "evidence": item.evidence,
        "answer_href": item.answer_href,
    }


async def list_attention(
    user_id: str,
    workspace_id: str,
    *,
    now: datetime,
    horizon: timedelta = DEFAULT_TIME_SENSITIVE_HORIZON,
    stale_heartbeat_threshold: timedelta = DEFAULT_STALE_HEARTBEAT_THRESHOLD,
    include_dismissed: bool = False,
) -> dict[str, Any] | None:
    """The caller's Attention items in one Workspace, or None when not a member.

    None is also the answer for a Workspace that does not exist, so a caller
    cannot tell the two apart. Counts cover everything scanned; `rising`
    names only returned items. `truncated` means the result may be partial:
    the record ceiling stopped the walk, or `items` was cut to the page cap.
    Deferred/dismissed source ids are filtered unless ``include_dismissed``.
    """
    now = settlement_time(now)
    if not await is_member(user_id, workspace_id):
        return None
    paused, scan_capped, hitl_unavailable = await _paused_records(user_id, workspace_id)
    items = [_human_item(record, pending, now=now, horizon=horizon) for record, pending in paused]
    items.extend(
        await _run_health_items(
            user_id,
            workspace_id,
            now=now,
            stale_heartbeat_threshold=stale_heartbeat_threshold,
        )
    )
    items.extend(await _trunk_incident_items(user_id, workspace_id, now=now))
    # Deduplicate mandatory_effect_approval when both a durable HITL pause and
    # a run-summary projection surface the exact same run/node gate.
    seen_mandatory: set[str] = set()
    deduped_items: list[_Item] = []
    for item in items:
        if item.source_kind == "mandatory_effect_approval":
            if item.source_id in seen_mandatory:
                continue
            seen_mandatory.add(item.source_id)
        deduped_items.append(item)
    items = deduped_items
    # MessageBoard + OptimizationInbox MERGE (#1049): same projection, no
    # second lifecycle store. Proactive/optimizer suggestions default to Waiting.
    items.extend(_message_items(workspace_id=workspace_id))
    items.extend(_optimizer_items(workspace_id=workspace_id))
    # Pending preferred pack promotions (#2829): proactive Waiting until the
    # recorded human decision arrives through the canonical evolution routes.
    items.extend(_pack_promotion_items(workspace_id=workspace_id))
    # Stacked dependent generations (#2870): one pending stack is one
    # Needs-you decision (#2828), decided through the canonical routes.
    items.extend(await _generation_stack_items(workspace_id=workspace_id))
    # Curated discoveries (#1051): proactive Waiting by default; a discovery
    # may rise to time_sensitive only on source-declared expiry evidence.
    items.extend(
        await _discovery_items(user_id=user_id, workspace_id=workspace_id, now=now, horizon=horizon)
    )
    # Stacked dependent-Run decisions (#2885): present each parent_run_id chain
    # as ONE decision in Attention (collapsing individual member pauses so the
    # stack never fragments into a second stream or duplicate rows).
    stacked_items, stacked_run_ids = await _stacked_run_items(
        user_id=user_id, workspace_id=workspace_id, existing_items=items
    )
    if stacked_run_ids:
        items = [
            item
            for item in items
            if not (
                item.source_kind == "hitl_node_run"
                and item.source_id.split("/", 1)[0] in stacked_run_ids
            )
        ]
    items.extend(stacked_items)
    hidden = dismissed_source_ids(workspace_id)
    dismissed_count = 0
    if hidden and not include_dismissed:
        kept: list[_Item] = []
        for item in items:
            if (item.source_kind, item.source_id) in hidden:
                dismissed_count += 1
            else:
                kept.append(item)
        items = kept
    elif hidden:
        dismissed_count = sum(1 for item in items if (item.source_kind, item.source_id) in hidden)
    items.sort(key=_Item.sort_key)
    truncated = scan_capped or len(items) > _MAX_ITEMS
    return {
        "workspace_id": workspace_id,
        "items": [_public(item, rank) for rank, item in enumerate(items[:_MAX_ITEMS], start=1)],
        "summary": _summary(
            items,
            truncated=truncated,
            hitl_unavailable=hitl_unavailable,
            dismissed_count=dismissed_count,
        ),
    }
