"""Workspace activity log: "What happened, and who decided" (undo v0).

A read-time projection, never a store. Two canonical owners feed it:

- the Workspace's canonical event stream (``workspace:{id}`` in the Container's
  EventStore): policy decisions, approval asks, approval spends, revocations,
  invocation terminals and stacked-Run decisions; and
- the durable ApprovalStore, read for each approval ask in the window, so a
  human's approve/deny is shown with who made it and whether it can still be
  withdrawn.

Presentation law: the actor kind comes from a fixed table keyed by event type
(``ACTOR_BY_EVENT``), not guessed per event; an unknown type is ``system``.
Every entry carries its server-computed age.

Undo is offered only where it is real. The single real affordance today is
**Revoke** on an approval that was granted and whose effect has not claimed it
yet (``DurableApproval.consumed_at`` is unset); the revoke and the claim are
linearized in the store, so the button can lose a race but can never lie.
Everything else says ``logged`` -- "Logged, cannot be undone" -- because no
compensator runs anywhere in the system. The ``partial`` outcome token exists
in the design vocabulary but nothing can produce it yet, so nothing does.
Standing approvals have no store in this tree, so no reversal is offered.
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any, Literal

from maistro.capabilities.approval_store import ApprovalStatus, DurableApproval

logger = logging.getLogger("hive.activity_log")

ActorKind = Literal["human", "agent", "gate", "system"]
UndoToken = Literal["ok", "partial", "logged"]

#: How many of the newest stream events one read projects.
DEFAULT_ACTIVITY_LIMIT = 100
MAX_ACTIVITY_LIMIT = 300

#: Fixed actor table. The four actor colours ("who decided this"): a person,
#: an agent acting inside a Run, a policy gate, or the platform itself.
ACTOR_BY_EVENT: Mapping[str, ActorKind] = {
    "capability.invocation.policy_decision": "gate",
    "capability.invocation.approval_required": "gate",
    "capability.invocation.approval_satisfied": "human",
    "capability.invocation.approval_revoked": "human",
    "capability.invocation.completed": "agent",
    "capability.invocation.failed": "agent",
    "capability.invocation.unknown": "agent",
    "run.decision.approved": "human",
    "run.decision.denied": "human",
    "run.decision.cascade_denied": "system",
}

EVENT_APPROVAL_REQUIRED = "capability.invocation.approval_required"
EVENT_APPROVAL_REVOKED = "capability.invocation.approval_revoked"

LOGGED_LABEL = "Logged, cannot be undone"


def _logged() -> dict[str, Any]:
    return {"available": False, "token": "logged", "label": LOGGED_LABEL, "action": None}


def revoke_href(request_id: str) -> str:
    return f"/v1/hitl/approvals/{request_id}/revoke"


def approval_undo(approval: DurableApproval) -> dict[str, Any]:
    """The honest undo state of one human approval decision."""

    if approval.revoked_at is not None:
        return {
            "available": False,
            "token": "ok",
            "label": f"Revoked by {approval.revoked_by} before it ran",
            "action": None,
        }
    if approval.status is ApprovalStatus.APPROVED and approval.consumed_at is None:
        return {
            "available": True,
            "token": "ok",
            "label": "Revoke",
            "action": {"method": "POST", "href": revoke_href(approval.request.request_id)},
        }
    return _logged()


def _age_seconds(at: datetime, now: datetime) -> int:
    return max(0, int((now - at).total_seconds()))


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _event_action(event_type: str, payload: Mapping[str, Any]) -> str:
    capability = _text(payload.get("capability")) or "an effect"
    if event_type == "capability.invocation.policy_decision":
        decision = _text(payload.get("decision")) or "decision not recorded"
        return f"Policy {decision.replace('_', ' ')} for {capability}"
    if event_type == EVENT_APPROVAL_REQUIRED:
        return f"Asked for approval to run {capability}"
    if event_type == "capability.invocation.approval_satisfied":
        return f"Approved effect released: {capability}"
    if event_type == EVENT_APPROVAL_REVOKED:
        return f"Revoked approval for {capability}"
    if event_type.startswith("capability.invocation."):
        status = event_type.rsplit(".", 1)[-1]
        return f"Ran {capability}: {status}"
    if event_type.startswith("run.decision."):
        return event_type.removeprefix("run.decision.").replace("_", " ").capitalize() + " Run"
    return event_type


def _event_actor_name(event: Any, kind: ActorKind) -> str:
    payload = event.payload if isinstance(event.payload, Mapping) else {}
    if kind == "human":
        return (
            _text(payload.get("actor"))
            or _text(payload.get("revoked_by"))
            or _text(event.actor_id)
            or "Actor not recorded"
        )
    if kind == "gate":
        return _text(payload.get("rule")) or "policy"
    return _text(event.actor_id) or _text(event.source) or "system"


def project_event(event: Any, *, now: datetime) -> dict[str, Any]:
    """One canonical event as an activity entry. Undo is always ``logged``."""

    kind: ActorKind = ACTOR_BY_EVENT.get(event.type, "system")
    payload = event.payload if isinstance(event.payload, Mapping) else {}
    at = datetime.fromtimestamp(float(event.timestamp), tz=UTC)
    return {
        "id": f"event:{event.event_id}",
        "source": "event",
        "type": event.type,
        "actor": {"kind": kind, "name": _event_actor_name(event, kind)},
        "action": _event_action(event.type, payload),
        "at": at.isoformat(),
        "age_seconds": _age_seconds(at, now),
        "run_id": event.run_id or None,
        "project_id": event.project_id or None,
        "undo": _logged(),
    }


def project_approval_decision(
    approval: DurableApproval, *, capability: str, now: datetime
) -> dict[str, Any] | None:
    """A human's approve/deny as an entry, or ``None`` while still pending."""

    if approval.status is ApprovalStatus.PENDING or approval.resolved_at is None:
        return None
    at = _aware(approval.resolved_at)
    verb = "Approved" if approval.status is ApprovalStatus.APPROVED else "Denied"
    return {
        "id": f"approval:{approval.request.request_id}",
        "source": "approval",
        "type": f"approval.{approval.status.value}",
        "actor": {"kind": "human", "name": approval.actor or "Actor not recorded"},
        "action": f"{verb} {capability or 'an effect'}",
        "at": at.isoformat(),
        "age_seconds": _age_seconds(at, now),
        "run_id": approval.run_id,
        "project_id": approval.project_id,
        "request_id": approval.request.request_id,
        "executed": approval.consumed_at is not None,
        "undo": approval_undo(approval),
    }


def build_activity(
    events: Iterable[Any],
    approvals: Mapping[str, DurableApproval],
    *,
    visible_project_ids: set[str],
    now: datetime,
) -> list[dict[str, Any]]:
    """Pure projection: visible events plus approval decisions, newest first.

    Events without a Project, or in a Project the caller may not inspect, are
    dropped (fail closed) rather than disclosed at Workspace scope.
    """

    entries: list[dict[str, Any]] = []
    capability_of: dict[str, str] = {}
    for event in events:
        if not event.project_id or event.project_id not in visible_project_ids:
            continue
        entries.append(project_event(event, now=now))
        if event.type == EVENT_APPROVAL_REQUIRED:
            request_id = _text(event.payload.get("request_id"))
            if request_id:
                capability_of[request_id] = _text(event.payload.get("capability"))
    for request_id, capability in capability_of.items():
        approval = approvals.get(request_id)
        if approval is None or approval.project_id not in visible_project_ids:
            continue
        entry = project_approval_decision(approval, capability=capability, now=now)
        if entry is not None:
            entries.append(entry)
    entries.sort(key=lambda entry: (entry["at"], entry["id"]), reverse=True)
    return entries


def _capability_effects() -> Any | None:
    from services.engine import get_engine

    engine = get_engine()
    container = getattr(getattr(engine, "_agent_port", None), "container", None)
    return getattr(container, "capability_effects", None)


async def _tail_events(event_store: Any, stream_id: str, *, limit: int) -> list[Any]:
    """The newest ``limit`` events of one stream, in ascending order."""

    after = 0
    watermark = getattr(event_store, "stream_watermark", None)
    if callable(watermark):
        after = max(0, int(await watermark(stream_id)) - limit)
    tail: deque[Any] = deque(maxlen=limit)
    while True:
        page = await event_store.list_stream(stream_id, after_sequence=after, limit=100)
        tail.extend(page)
        if len(page) < 100:
            return list(tail)
        after = page[-1].sequence


async def workspace_activity(
    user_id: str,
    workspace_id: str,
    *,
    now: datetime,
    limit: int = DEFAULT_ACTIVITY_LIMIT,
) -> dict[str, Any] | None:
    """The caller's activity log for one Workspace, or ``None`` if not a member."""

    from services.hitl_authorization import authorized_project_ids
    from services.workspace_authority import is_member

    if not await is_member(user_id, workspace_id):
        return None
    limit = max(1, min(int(limit), MAX_ACTIVITY_LIMIT))
    effects = _capability_effects()
    event_store = getattr(effects, "event_store", None)
    approval_store = getattr(effects, "approval_store", None)
    body: dict[str, Any] = {
        "workspace_id": workspace_id,
        "generated_at": now.isoformat(),
        "entries": [],
        "events_available": event_store is not None,
        "approvals_available": approval_store is not None,
        "compensators": "none",
    }
    if event_store is None:
        return body
    visible = set(await authorized_project_ids(principal_id=user_id, workspace_id=workspace_id))
    try:
        events = await _tail_events(event_store, f"workspace:{workspace_id}", limit=limit)
    except Exception:
        logger.warning("activity log event read failed", exc_info=True)
        body["events_available"] = False
        return body
    approvals: dict[str, DurableApproval] = {}
    if approval_store is not None:
        for event in events:
            if event.type != EVENT_APPROVAL_REQUIRED or event.project_id not in visible:
                continue
            request_id = _text(event.payload.get("request_id"))
            if not request_id or request_id in approvals:
                continue
            try:
                approval = await approval_store.get(request_id)
            except Exception:
                logger.warning("activity log approval read failed", exc_info=True)
                body["approvals_available"] = False
                break
            if approval is not None:
                approvals[request_id] = approval
    body["entries"] = build_activity(events, approvals, visible_project_ids=visible, now=now)
    return body


__all__ = [
    "ACTOR_BY_EVENT",
    "EVENT_APPROVAL_REVOKED",
    "LOGGED_LABEL",
    "approval_undo",
    "build_activity",
    "project_approval_decision",
    "project_event",
    "revoke_href",
    "workspace_activity",
]
