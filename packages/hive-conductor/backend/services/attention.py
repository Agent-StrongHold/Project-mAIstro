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

Every item also carries the timestamps a surface needs to show how long it
has waited (``waiting_since``) and when it is due (``deadline``). Both are
copied from the owning source's own field -- a pause's ``paused_at``, a
failed Run's ``finished_at``, a message's ``created_at`` -- and are named in
``waiting_since_field`` / ``deadline_field``. A source with no such field
reports ``None``; nothing is substituted or estimated.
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
from services.action_tier import attention_display_tier, tier_counts
from services.dag_run_inspection import list_visible_runs
from services.dag_run_store import MAX_RUNS
from services.interactions import _delivery_of, _delivery_status, _reviewer_binding
from services.model_store import JsonStore
from services.optimizer import DECISION_PENDING, list_proposals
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
    #: Canonical start of the wait, verbatim from the source (never derived).
    waiting_since: str | None = None
    #: The source field ``waiting_since`` was read from, e.g. ``paused_at``.
    waiting_since_field: str | None = None
    #: Canonical due time shown to the user, verbatim from the source. Kept
    #: apart from ``deadline`` (which ranks) so showing a discovery's expiry
    #: does not reorder the page.
    due_at: str | None = None
    #: The source field ``due_at`` was read from, e.g. ``expires_at``.
    deadline_field: str | None = None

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


def _stamp(value: Any) -> str | None:
    """A source timestamp as the string the source holds, or None when absent."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _parse_stamp(value: str | None) -> datetime | None:
    """Parse an ISO stamp for comparison only; the wire keeps the source string."""
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)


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
    paused_at = _stamp(pending.paused_at)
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
    recipient = _reviewer_binding(pending.payload)
    if recipient is not None:
        evidence["recipient"] = recipient
    delivery = _delivery_of(pending.payload)
    if delivery is not None:
        evidence["delivery"] = delivery
        evidence["delivery_status"] = _delivery_status(delivery)
    return _Item(
        source_kind="hitl_node_run",
        source_id=f"{pending.run_id}/{pending.node_id}",
        workspace_id=record.run.workspace_id,
        attention_class="time_sensitive" if time_sensitive else "queued",
        reason=reason,
        evidence=evidence,
        answer_href=answer_href,
        deadline=deadline,
        waiting_since=paused_at,
        waiting_since_field="paused_at" if paused_at else None,
        due_at=deadline.isoformat() if deadline is not None else None,
        deadline_field="hitl_deadline" if deadline is not None else None,
    )


def _failed_item(summary: dict[str, Any]) -> _Item:
    run_id = str(summary.get("id") or "")
    error = summary.get("error")
    failed_at = _stamp(summary.get("finished_at"))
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
            "finished_at": summary.get("finished_at"),
        },
        waiting_since=failed_at,
        waiting_since_field="finished_at" if failed_at else None,
    )


async def _failed_runs(user_id: str, workspace_id: str) -> list[_Item]:
    runs = await list_visible_runs(user_id, limit=MAX_RUNS)
    return [
        _failed_item(summary)
        for summary in runs
        if summary.get("workspace_id") == workspace_id and summary.get("status") == "failed"
    ]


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
    created_at = _stamp(row.get("created_at"))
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
        waiting_since=created_at,
        waiting_since_field="created_at" if created_at else None,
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
    created_at = _stamp(row.get("created_at"))
    return _Item(
        source_kind="optimizer_proposal",
        source_id=proposal_id,
        workspace_id=workspace_id,
        attention_class="proactive",
        reason=reason,
        evidence=evidence,
        answer_href=None,
        waiting_since=created_at,
        waiting_since_field="created_at" if created_at else None,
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
    requested_at = _stamp(getattr(request, "requested_at", None))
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
        waiting_since=requested_at,
        waiting_since_field="requested_at" if requested_at else None,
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
    surfaced_at = _stamp(row.get("surfaced_at"))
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
        waiting_since=surfaced_at,
        waiting_since_field="surfaced_at" if surfaced_at else None,
        due_at=expires if deadline is not None else None,
        deadline_field="expires_at" if deadline is not None else None,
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


def _stack_waiting_since(run_ids: frozenset[str], paused_at: dict[str, str]) -> str | None:
    """The earliest member pause's own ``paused_at``; None when no member records one."""
    earliest: tuple[datetime, str] | None = None
    for rid in run_ids:
        raw = paused_at.get(rid)
        stamp = _parse_stamp(raw)
        if raw is None or stamp is None:
            continue
        if earliest is None or stamp < earliest[0]:
            earliest = (stamp, raw)
    return earliest[1] if earliest is not None else None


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
    hitl_paused_at: dict[str, str] = {
        item.source_id.split("/", 1)[0]: item.waiting_since
        for item in existing_items
        if item.source_kind == "hitl_node_run" and item.waiting_since
    }

    projected: list[_Item] = []
    covered_run_ids: set[str] = set()
    for stack in stacks:
        covered_run_ids.update(stack.run_ids)
        chain_label = " -> ".join(node.run_id for node in stack.nodes)
        is_time_sensitive, earliest_deadline = _stack_urgency(stack.run_ids, hitl_deadlines)
        waiting_since = _stack_waiting_since(stack.run_ids, hitl_paused_at)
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
                waiting_since=waiting_since,
                waiting_since_field="paused_at" if waiting_since else None,
                due_at=earliest_deadline.isoformat() if earliest_deadline else None,
                deadline_field="hitl_deadline" if earliest_deadline else None,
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


def _display_tier(item: _Item, now: datetime) -> dict[str, Any] | None:
    return attention_display_tier(item.source_kind, item.evidence, item.deadline, now=now)


def _public(item: _Item, rank: int, *, now: datetime) -> dict[str, Any]:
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
        # Wait-age grammar: canonical stamps only; None when the source has none.
        "waiting_since": item.waiting_since,
        "waiting_since_field": item.waiting_since_field,
        "deadline": item.due_at,
        "deadline_field": item.deadline_field,
        # Server-computed display tier (D4) + the inputs behind it; never agent-set.
        "display_tier": _display_tier(item, now),
    }


async def list_attention(
    user_id: str,
    workspace_id: str,
    *,
    now: datetime,
    horizon: timedelta = DEFAULT_TIME_SENSITIVE_HORIZON,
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
    items.extend(await _failed_runs(user_id, workspace_id))
    # MessageBoard + OptimizationInbox MERGE (#1049): same projection, no
    # second lifecycle store. Proactive/optimizer suggestions default to Waiting.
    items.extend(_message_items(workspace_id=workspace_id))
    items.extend(_optimizer_items(workspace_id=workspace_id))
    # Pending preferred pack promotions (#2829): proactive Waiting until the
    # recorded human decision arrives through the canonical evolution routes.
    items.extend(_pack_promotion_items(workspace_id=workspace_id))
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
        "items": [
            _public(item, rank, now=now) for rank, item in enumerate(items[:_MAX_ITEMS], start=1)
        ],
        "summary": _summary(
            items,
            truncated=truncated,
            hitl_unavailable=hitl_unavailable,
            dismissed_count=dismissed_count,
        ),
        # D4 display-tier counts over everything scanned (separate from the
        # class summary so tier stays a projection beside, not inside, ranking).
        "tier_summary": {"counts_by_tier": tier_counts(_display_tier(item, now) for item in items)},
    }
