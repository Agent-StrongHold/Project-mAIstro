"""Project-scoped interaction management projection (#2722 A9).

An **interaction** is one durable human pause on a waiting NodeRun — the only
canonical "waiting on a person" state in the system. This module projects that
state (pending, answered, cancelled, timed out) plus its management evidence
(delivery status, reviewer binding, reminders) for the contextual
``core.interactions`` Workspace module and the Attention feed. It owns no
lifecycle:

- **Same canonical state as the graph inspector.** Pending interactions are
  the canonical ``pending_hitl_records`` walk the HITL door and Attention
  already answer; answered/cancelled/timed-out interactions are read from the
  Run's own durable evidence (``hitl_answers``, ``hitl_settlements``). An
  external response settles through the HITL answer door, and this projection
  moves with it because it derives everything at read time — there is no
  second interaction store and no second resolution authority.
- **Delivery is derived, never recorded here.** A pause whose metadata carries
  a ``delivery`` block (written by the delivery path, #2703 A5) discloses that
  block's status; every other interaction honestly reports ``not_stated``.
  Writing delivery facts here would fork the delivery ledger.
- **Reminders are evidence, not lifecycle.** ``record_reminder`` persists that
  a reminder was requested, deduplicated within a bounded window so repeated
  requests stay one logical reminder (idempotent by construction). It never
  touches the pause, the deadline, or the Run, and it refuses to record a
  reminder for an interaction that is no longer pending — canonical state is
  re-read at write time, not trusted from the request.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import stores
from routes.hitl import PendingHumanWork, _pending_items

from maistro.graph.durable_runs import (
    MAX_PENDING_SCAN_RECORDS,
    HitlAuthorization,
    pending_hitl_records,
)
from maistro.graph.durable_runs.hitl import hitl_deadline, settlement_time
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import thaw_json_value
from maistro.runs.model import RunStatus
from services.hitl_authorization import HITL_INSPECT, authorize_project
from services.model_store import JsonStore
from services.workspace_authority import hitl_membership_mutation_lock, is_member

REMINDERS_STORE = "interaction_reminders"
reminder_store: JsonStore = stores.register_json_store(JsonStore(REMINDERS_STORE))

#: Repeated reminder requests inside this window collapse into one logical
#: reminder (``occurrences`` counts the requests, the generation does not
#: move). Outside the window a reminder is genuinely new and re-sends.
REMINDER_DEDUPE_WINDOW = timedelta(minutes=15)

#: Items one response returns. The pending walk shares the `/v1/hitl/pending`
#: ceiling; the resolved segment reads the same recent-Runs window the graph
#: inspector shows, so neither half of the page can grow without bound.
_MAX_INTERACTIONS = 200
_MAX_RESOLVED_RUNS = 100

INTERACTION_STATES = ("pending", "answered", "cancelled", "timed_out")

_DELIVERY_STATUS_KEYS = ("status", "state", "outcome")


def _pause_metadata_of(record: DurableRunRecord, node_id: str) -> dict[str, Any]:
    pauses = record.graph_state.metadata.get("pauses")
    if not isinstance(pauses, Mapping):
        return {}
    pause = pauses.get(node_id)
    if not isinstance(pause, Mapping):
        return {}
    metadata = pause.get("metadata")
    # Durable state freezes nested mappings; thaw to ordinary JSON containers
    # so the disclosed payload is serializable and never aliases frozen state.
    return dict(thaw_json_value(metadata)) if isinstance(metadata, Mapping) else {}


def _reviewer_binding(pause_metadata: Mapping[str, Any]) -> dict[str, Any] | None:
    """The canonical reviewer binding of one pause, or None when unbound."""
    reviewer = pause_metadata.get("reviewer_id")
    if not (isinstance(reviewer, str) and reviewer.strip()):
        return None
    binding: dict[str, Any] = {"reviewer_id": reviewer.strip()}
    for key in (
        "reviewer_binding_epoch",
        "reviewer_reassigned_from",
        "reviewer_assigned_by",
        "reviewer_assigned_at",
    ):
        if pause_metadata.get(key) is not None:
            binding[key] = pause_metadata[key]
    return binding


def _delivery_of(pause_metadata: Mapping[str, Any]) -> dict[str, Any] | None:
    """The delivery block the pause carries, or None when it states nothing.

    The block is the delivery path's own durable fact (#2703 A5). This
    projection never invents channel, address, or attempt evidence, and it
    redacts nothing it did not read: whatever the canonical pause carries is
    what the manager sees.

    Durable state freezes nested mappings (`GraphExecutionState`), and callers
    that shallow-copy pause metadata — Attention reads `pending.payload` —
    hand the nested block through as an immutable mapping. Accepting any
    `Mapping` (not only a concrete `dict`) is what keeps a carried delivery
    block disclosed instead of silently dropped.
    """
    delivery = pause_metadata.get("delivery")
    return dict(delivery) if isinstance(delivery, Mapping) else None


def _delivery_status(delivery: dict[str, Any] | None) -> str:
    if delivery is None:
        return "not_stated"
    for key in _DELIVERY_STATUS_KEYS:
        value = delivery.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "recorded"


def _reminder_key(workspace_id: str, run_id: str, node_id: str) -> str:
    return f"{workspace_id}:{run_id}:{node_id}"


def reminders_of(workspace_id: str, run_id: str, node_id: str) -> dict[str, Any] | None:
    """The reminder evidence for one interaction, or None when never reminded."""
    record = reminder_store.get(_reminder_key(workspace_id, run_id, node_id))
    if not isinstance(record, dict) or "generation" not in record:
        return None
    return {
        "generation": record.get("generation"),
        "occurrences": record.get("occurrences"),
        "first_at": record.get("first_at"),
        "last_at": record.get("last_at"),
    }


async def _pending_interactions(
    user_id: str, workspace_id: str, project_ids: Sequence[str]
) -> tuple[list[dict[str, Any]], DurableRunRecord | None]:
    """Pending interactions walked exactly like `/v1/hitl/pending` (#1109).

    Returns the items and the canonical store, so callers that need further
    reads reuse one resolution. The authorization is the HITL walk's own:
    Workspace membership bounds every read and each item-carrying record is
    revalidated against live membership inside the walk.

    ``project_ids`` is the caller's *authorized* Project set, resolved from
    canonical Workspace + Project state before any store query — a selector,
    never a grant (#1110). One bounded walk per authorized Project composes
    the page, the same scope-at-a-time shape the HITL door applies; an empty
    set walks nothing, so a member with `dags.write` but no `hitl.inspect`
    grant on any Project discloses nothing.
    """
    from services.dag_agents import CanonicalGraphUnavailable, get_run_store

    try:
        store = get_run_store()
    except CanonicalGraphUnavailable:
        return [], None

    authorization = HitlAuthorization(
        effective_principal=user_id,
        workspace_ids=frozenset({workspace_id}),
        membership_check=is_member,
        membership_mutation_lock=hitl_membership_mutation_lock(),
    )
    items: list[dict[str, Any]] = []
    for project_id in project_ids:
        scan = await pending_hitl_records(
            store,
            authorization=authorization,
            workspace_id=workspace_id,
            project_id=project_id,
            limit=MAX_PENDING_SCAN_RECORDS,
        )
        for record in scan.records:
            for pending in _pending_items(record):
                items.append(_pending_item(record, pending))
        if len(items) >= _MAX_INTERACTIONS:
            break
    return items, store


def _pending_item(record: DurableRunRecord, pending: PendingHumanWork) -> dict[str, Any]:
    pause_metadata = _pause_metadata_of(record, pending.node_id)
    deadline = None
    try:
        deadline = hitl_deadline(record, pending.node_id, require_pause=False)
    except Exception:
        deadline = None
    delivery = _delivery_of(pause_metadata)
    interaction_id = f"{pending.run_id}/{pending.node_id}"
    return {
        "interaction_id": interaction_id,
        "run_id": pending.run_id,
        "node_id": pending.node_id,
        "workspace_id": record.run.workspace_id,
        "project_id": pending.project_id,
        "status": "pending",
        "paused_at": pending.paused_at,
        "deadline": deadline.isoformat() if deadline else None,
        "payload": dict(thaw_json_value(pending.payload))
        if isinstance(pending.payload, Mapping)
        else {},
        "recipient": _reviewer_binding(pause_metadata),
        "delivery": delivery,
        "delivery_status": _delivery_status(delivery),
        "answer_href": f"/v1/hitl/{pending.run_id}/{pending.node_id}/answer",
        "remind_href": (
            f"/v1/workspaces/{record.run.workspace_id}"
            f"/interactions/{pending.run_id}/{pending.node_id}/remind"
        ),
        "reassign_href": f"/v1/hitl/{pending.run_id}/{pending.node_id}/reassign",
        "cancel_href": f"/v1/hitl/{pending.run_id}/{pending.node_id}/cancel",
        "reminders": reminders_of(record.run.workspace_id, pending.run_id, pending.node_id),
    }


def _settled_item(
    record: DurableRunRecord, node_id: str, settlement: Mapping[str, Any]
) -> dict[str, Any]:
    """One cancelled/timed-out interaction, projected from durable settlement."""
    pause = settlement.get("pause")
    pause_metadata: dict[str, Any] = {}
    if isinstance(pause, Mapping):
        metadata = pause.get("metadata")
        if isinstance(metadata, Mapping):
            pause_metadata = dict(thaw_json_value(metadata))
    delivery = _delivery_of(pause_metadata)
    return {
        "interaction_id": f"{record.run_id}/{node_id}",
        "run_id": record.run_id,
        "node_id": node_id,
        "workspace_id": record.run.workspace_id,
        "project_id": record.run.project_id,
        "status": str(settlement.get("outcome") or "settled"),
        "paused_at": None,
        "settled_at": settlement.get("decided_at"),
        "deadline": None,
        "payload": pause_metadata,
        "recipient": _reviewer_binding(pause_metadata),
        "delivery": delivery,
        "delivery_status": _delivery_status(delivery),
        "answer": None,
        "answer_href": None,
        "remind_href": None,
        "reassign_href": None,
        "cancel_href": None,
        "reminders": reminders_of(record.run.workspace_id, record.run_id, node_id),
    }


def _answered_item(
    record: DurableRunRecord, node_id: str, answer: dict[str, Any]
) -> dict[str, Any]:
    """One answered interaction, projected from durable answer evidence.

    The response body the external responder (or workspace member) submitted
    is durable Run evidence; the ``_pause`` execution stamp inside it stays
    server-side, exactly as the answer door refuses it on the way in.
    """
    own_pause = answer.get("_pause")
    pause_metadata: dict[str, Any] = {}
    if isinstance(own_pause, Mapping):
        metadata = own_pause.get("metadata")
        if isinstance(metadata, Mapping):
            pause_metadata = dict(thaw_json_value(metadata))
    delivery = _delivery_of(pause_metadata)
    response = {key: thaw_json_value(value) for key, value in answer.items() if key != "_pause"}
    return {
        "interaction_id": f"{record.run_id}/{node_id}",
        "run_id": record.run_id,
        "node_id": node_id,
        "workspace_id": record.run.workspace_id,
        "project_id": record.run.project_id,
        "status": "answered",
        "paused_at": None,
        "settled_at": answer.get("answered_at"),
        "deadline": None,
        "payload": pause_metadata,
        "recipient": _reviewer_binding(pause_metadata),
        "delivery": delivery,
        "delivery_status": _delivery_status(delivery),
        "answer": response,
        "answer_href": None,
        "remind_href": None,
        "reassign_href": None,
        "cancel_href": None,
        "reminders": reminders_of(record.run.workspace_id, record.run_id, node_id),
    }


def _resolved_interactions(records: list[Any], workspace_id: str) -> list[dict[str, Any]]:
    """Project answered/cancelled/timed-out interactions from recent records.

    A node with a live human pause is pending, never resolved: the store
    keeps malformed verdict submissions (and plain fence answers) as audit
    evidence *on the still-live pause*, so answer evidence alone does not
    mean the interaction settled. The canonical pending predicate decides,
    exactly as it does for the pending half of the page — one interaction
    per pause, listed once.
    """
    items: list[dict[str, Any]] = []
    for record in records:
        if record.run.workspace_id != workspace_id:
            continue
        live_nodes = {pending.node_id for pending in _pending_items(record)}
        metadata = record.graph_state.metadata
        settlements = metadata.get("hitl_settlements")
        if isinstance(settlements, Mapping):
            for node_id, settlement in settlements.items():
                if isinstance(settlement, Mapping) and str(node_id) not in live_nodes:
                    items.append(
                        _settled_item(record, str(node_id), dict(thaw_json_value(settlement)))
                    )
        answers = record.hitl_answers
        for node_id, answer in answers.items():
            if str(node_id) in live_nodes:
                continue
            own_pause = answer.get("_pause")
            if isinstance(own_pause, Mapping) and own_pause.get("kind") == "hitl":
                items.append(_answered_item(record, str(node_id), dict(thaw_json_value(answer))))
    return items


async def _resolved_records(store: Any, project_id: str) -> list[Any]:
    """`list_for_project` with honest degradation to an empty window.

    A store without the recent-Runs projection contributes no resolved
    history; pending interactions still answer, exactly like Attention's
    unavailable-source posture.
    """
    list_for_project = getattr(store, "list_for_project", None)
    if list_for_project is None:
        return []
    try:
        return list(await list_for_project(project_id, limit=_MAX_RESOLVED_RUNS))
    except Exception:
        return []


async def list_interactions(
    user_id: str,
    workspace_id: str,
    project_id: str | None = None,
    *,
    include_resolved: bool = True,
    limit: int = 100,
    authorized_project_ids: Sequence[str] = (),
) -> dict[str, Any] | None:
    """The caller's interactions in one Workspace (optionally one Project).

    None means the caller is not a member — indistinguishable from a missing
    Workspace, the same fail-closed answer the HITL door gives. Pending first
    (soonest deadline first), then resolved history.

    With an explicit ``project_id`` the walk narrows to that one authorized
    Project (the route has already authorized the selector). Without one, the
    walk covers exactly ``authorized_project_ids`` — the Project set resolved
    from canonical state for this principal — never the whole Workspace, so
    omitting the selector cannot read past the per-Project disclosure
    boundary the HITL door enforces.
    """
    if not await is_member(user_id, workspace_id):
        return None
    scopes = [project_id] if project_id is not None else list(authorized_project_ids)
    pending, store = await _pending_interactions(user_id, workspace_id, scopes)
    items = pending
    if include_resolved and store is not None and project_id is not None:
        items.extend(
            _resolved_interactions(await _resolved_records(store, project_id), workspace_id)
        )
    bounded = max(1, min(limit, _MAX_INTERACTIONS))
    items.sort(
        key=lambda item: (
            0 if item["status"] == "pending" else 1,
            item.get("deadline") or "9999",
            item["interaction_id"],
        )
    )
    return {
        "workspace_id": workspace_id,
        "project_id": project_id,
        "items": items[:bounded],
        "counts_by_status": {
            status: sum(1 for item in items if item["status"] == status)
            for status in INTERACTION_STATES
            if any(item["status"] == status for item in items)
        },
        "pending_count": sum(1 for item in items if item["status"] == "pending"),
    }


async def _pending_interaction_or_none(
    store: Any, run_id: str, node_id: str, *, workspace_id: str
) -> tuple[DurableRunRecord, PendingHumanWork] | None:
    """The live human pause named by the request, or None for anything else.

    Re-reads canonical state at reminder time: an interaction that settled
    between the caller's view and this write has no pending work to remind
    about, and a foreign run id — including a Run living in another
    Workspace — simply names nothing. The path Workspace scopes the write;
    membership alone never reaches across it.
    """
    try:
        record = await store.get(run_id)
    except Exception:
        return None
    if record is None or record.run.status is not RunStatus.PAUSED:
        return None
    if record.run.workspace_id != workspace_id:
        return None
    for pending in _pending_items(record):
        if pending.node_id == node_id:
            return record, pending
    return None


async def record_reminder(
    workspace_id: str,
    project_id: str | None,
    run_id: str,
    node_id: str,
    *,
    actor: str,
    principal_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record one reminder request; repeated requests inside the window are
    the same logical reminder (idempotent).

    Refuses anything that is not a live human pause on the canonical store —
    a reminder for a settled or foreign interaction is a caller noticing stale
    state, and the refusal is the honest answer rather than invented delivery
    evidence. Delivery itself stays with the delivery path; this evidence
    never claims a message was sent.

    Project authority follows the pause, not the request: a caller-supplied
    ``project_id`` is only a selector and must name the pause's canonical
    Project (a mismatch is the same 404 as a missing target), and when
    ``principal_id`` is given without a selector the pause's own Project is
    authorized before any evidence is written — omitting the selector cannot
    skip the per-Project boundary the HITL door applies (#1110).
    """
    from services.dag_agents import CanonicalGraphUnavailable, get_run_store

    try:
        store = get_run_store()
    except CanonicalGraphUnavailable as exc:
        raise RuntimeError("canonical execution spine is required for reminders") from exc

    found = await _pending_interaction_or_none(store, run_id, node_id, workspace_id=workspace_id)
    if found is None:
        raise LookupError(f"no pending interaction {run_id}/{node_id}")
    record_run, _pending = found

    canonical_project = record_run.run.project_id
    if project_id is not None and project_id != canonical_project:
        raise LookupError(f"interaction {run_id}/{node_id} does not live in project {project_id!r}")
    if principal_id is not None and project_id is None:
        try:
            await authorize_project(
                principal_id=principal_id,
                workspace_id=workspace_id,
                project_id=canonical_project,
                permission=HITL_INSPECT,
            )
        except Exception as exc:
            # Missing, foreign, and unauthorized targets share one refusal so
            # this door cannot become an existence oracle.
            raise LookupError(
                f"no remindable interaction {run_id}/{node_id} for this caller"
            ) from exc

    moment = settlement_time(now or datetime.now(UTC))
    key = _reminder_key(workspace_id, run_id, node_id)
    prior = reminder_store.get(key)
    prior = prior if isinstance(prior, dict) else None

    if prior is not None:
        last_at = _parse_or_none(prior.get("last_at"))
        if (
            last_at is not None
            and moment - last_at < REMINDER_DEDUPE_WINDOW
            and prior.get("project_id") == (project_id or record_run.run.project_id)
        ):
            updated = {
                **prior,
                "occurrences": int(prior.get("occurrences") or 1) + 1,
                "last_at": moment.isoformat(),
                "deduplicated": True,
            }
            reminder_store[key] = updated
            return updated

    record = {
        "workspace_id": workspace_id,
        # The canonical Project of the pause's Run — recorded from the store,
        # never from the caller's selector.
        "project_id": project_id or record_run.run.project_id,
        "run_id": run_id,
        "node_id": node_id,
        "run_workspace_id": record_run.run.workspace_id,
        "generation": int((prior or {}).get("generation") or 0) + 1,
        "occurrences": 1,
        "first_at": (prior or {}).get("first_at") or moment.isoformat(),
        "last_at": moment.isoformat(),
        "reminded_by": actor,
        "deduplicated": False,
    }
    reminder_store[key] = record
    return record


def _parse_or_none(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)
