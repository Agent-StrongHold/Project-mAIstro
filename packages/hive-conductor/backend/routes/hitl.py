"""The door onto pending and settling human work (#244, #737).

The HITL loop is complete in the library and had no entry point. Four node
kinds pause, the durable executor maps a human pause onto `RunStatus.PAUSED`
tied to Run *and* NodeRun, and `DurableRunStore.submit_hitl_answer` validates
and applies an answer — but nothing outside tests ever called it, and nothing
could ask "what is waiting on a human?" across Runs. A human could neither
discover they were blocking a Run nor unblock it.

This module is the door and nothing else. It transitions nothing itself: the
store stays the only lifecycle authority (#48's fifth criterion), and every
refusal here is one the store already raises, translated into a status code
rather than re-decided.

It lives in hive-conductor rather than maistro-server for a forced reason,
not a preference: nothing wires a `DurableRunStore` outside this package.
`services/dag_agents.py` holds the only one in the system, so this is where
the pending work actually is. When that store converges onto the canonical
spine (#44 / ADR-082826-d9f5), this module keeps working unchanged — it is
written against the `DurableRunStore` interface, which that convergence
preserves. The route refuses the standalone compatibility store rather than
letting a human decision disappear on restart.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from middleware.auth import resolve_principal
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from services import interaction_invitations as invitations
from services.authorization import principal_has_permission
from services.hitl_authorization import (
    HITL_ANSWER,
    HITL_CANCEL,
    HITL_INSPECT,
    HitlAuthorizationDenied,
    authorize_project,
    authorized_project_ids,
)
from services.request_principal import request_principal, require_actor_id, require_principal
from services.tenant_branding import resolve_branding_policy
from services.workspace_authority import (
    hitl_membership_mutation_lock,
    is_member,
    list_workspace_ids_for_user,
)

from maistro.branding import (
    BrandingPolicyError,
    DecisionAuthority,
    TenantBrandingPolicy,
    project_restricted_surface,
)
from maistro.capabilities.approval_store import ApprovalStatus, DurableApproval
from maistro.graph.durable_runs import (
    HitlAuthorization,
    HitlDeadlineElapsed,
    expire_hitl_pauses,
    pending_hitl_node_ids,
    pending_hitl_records,
)
from maistro.graph.durable_runs.stores import require_answerable_fence
from maistro.graph.nodes.base import PAUSE_AWAITING_HUMAN_ANSWER, PAUSE_AWAITING_HUMAN_APPROVAL
from maistro.identity import Principal
from maistro.interactions import (
    ExternalSurfaceError,
    render_surface_page,
    surface_from_pause,
    surface_response_headers,
)
from maistro.runs.model import RunStatus
from routes.agents import ScanBudgetExceeded, scan_config
from routes.audit import log_audit

router = APIRouter(tags=["hitl"])
logger = logging.getLogger("hive.hitl")

#: A responder must not be able to name the execution state of the node it is
#: answering, so the store stamps the real pause under this key *after* the
#: caller's own keys. Rejected on the way in as well, so a forged value never
#: reaches the scan budget or the store.
_RESERVED_ANSWER_KEY = "_pause"

#: Control fields for the durable-approval bridge (#55 / #1192). Not graph
#: payload — stripped before ``submit_hitl_answer`` so a stale UI cannot stamp
#: execution state through them.
_APPROVAL_CONTROL_KEYS = frozenset({"expected_approval_request_id"})

#: Applied to every response that carries a usable invitation token (#2713):
#: a one-time credential must never be cached by a shared proxy or leaked
#: onward through a ``Referer`` header.
_ONE_TIME_CREDENTIAL_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Referrer-Policy": "no-referrer",
}


class PendingHumanWork(BaseModel):
    """One node waiting on a person."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    node_id: str
    project_id: str
    #: The payload the node paused carrying — its question, draft, or review
    #: subject. Rendering a queue without it would show that something is
    #: blocked while hiding what is being asked.
    payload: dict[str, Any] = Field(default_factory=dict)
    paused_at: str | None = None


class HumanAnswer(BaseModel):
    """Answer body for a paused node.

    Ordinary human pauses accept free-form extras. Capability-approval pauses
    (``awaiting_human_approval``) additionally require a strict boolean
    ``approved`` and ``expected_approval_request_id`` matching the
    server-stamped pause receipt (#55 / #1192).
    """

    model_config = ConfigDict(extra="allow")

    approved: StrictBool | None = None
    expected_approval_request_id: str | None = None


class HumanReassignment(BaseModel):
    """Rebind one pending interaction to a new reviewer (#2722 A9).

    The reviewer is a principal id, not an address: the pause's binding is
    what the durable answer door enforces. Delivery addressing for external
    recipients is derived canonical evidence, never supplied here, so a
    caller cannot teach the host to egress anywhere through a reassignment.
    """

    model_config = ConfigDict(extra="forbid")

    reviewer_id: str = Field(min_length=1, max_length=256)
    note: str | None = Field(default=None, max_length=512)


class InvitationIssueRequest(BaseModel):
    """Who a one-time interaction invitation is issued to (#2713).

    ``provider``/``subject`` name the recipient's *verified* stable identity
    (an Entra tenant / Google issuer provider and its immutable subject), not
    an email address. ``delivery_contact`` is where A5 delivers the link; it
    is never consulted for authorization.
    """

    model_config = ConfigDict(extra="forbid")

    provider: str = Field(min_length=1, max_length=64)
    subject: str = Field(min_length=1, max_length=512)
    delivery_contact: str | None = Field(default=None, max_length=320)
    ttl_seconds: int | None = None


def _store() -> Any:
    """The canonical graph store holding pending human work.

    A standalone Conductor can still execute legacy non-HITL DAGs through its
    compatibility store, but it must not offer a second HITL execution
    authority. A missing canonical spine is an unavailable capability, not an
    empty pending queue.
    """
    from services.dag_agents import get_canonical_run_store

    try:
        return get_canonical_run_store()
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="canonical execution spine is required for human work",
        ) from exc


def _request_user_id(request: Request) -> str:
    return require_actor_id(request)


def _node_pause(record: Any, node_id: str) -> Mapping[str, Any] | None:
    pauses = record.graph_state.metadata.get("pauses")
    if not isinstance(pauses, Mapping):
        return None
    pause = pauses.get(node_id)
    return pause if isinstance(pause, Mapping) else None


def _node_pause_metadata(record: Any, node_id: str) -> Mapping[str, Any] | None:
    pause = _node_pause(record, node_id)
    if pause is None:
        return None
    metadata = pause.get("metadata")
    return metadata if isinstance(metadata, Mapping) else None


def _intended_reviewer(record: Any, node_id: str) -> str | None:
    """Read an optional reviewer binding from canonical pause metadata.

    Existing human nodes intentionally allow any authorized reviewer. When a
    graph records an exact reviewer/approver, mutation must be bound to that
    principal rather than treating Project authority as a blanket approval.
    """
    metadata = _node_pause_metadata(record, node_id)
    if metadata is None:
        return None
    for key in (
        "reviewer_id",
        "reviewer_principal_id",
        "approver_id",
        "approver_principal_id",
    ):
        if key in metadata:
            value = metadata[key]
            return value.strip() if isinstance(value, str) and value.strip() else ""
    return None


def _is_durable_approval_pause(record: Any, node_id: str) -> bool:
    """True when the pending pause is a governed capability-approval wait."""
    metadata = _node_pause_metadata(record, node_id)
    if metadata is None:
        return False
    reason = metadata.get("paused_reason")
    request_id = metadata.get("approval_request_id")
    return (
        reason == PAUSE_AWAITING_HUMAN_APPROVAL
        and isinstance(request_id, str)
        and bool(request_id.strip())
    )


def _approval_store() -> Any:
    """The Container-selected DurableApproval store (#1362 / #55).

    Missing composition is unavailable capability — never invent a second
    approval inbox or fall through to the provider Approval slot.
    """
    from services.engine import get_engine

    engine = get_engine()
    container = getattr(getattr(engine, "_agent_port", None), "container", None)
    effects = getattr(container, "capability_effects", None)
    store = getattr(effects, "approval_store", None) if effects is not None else None
    if store is None:
        raise HTTPException(
            status_code=503,
            detail="durable ApprovalStore is required for capability-approval answers",
        )
    return store


def _require_approver_authority(request: Request) -> str:
    """Admin or elevated ``approvals.resolve`` — intersects with HITL scope."""
    principal = require_principal(request)
    if principal.is_admin or principal_has_permission(principal, "approvals.resolve"):
        return principal.actor_id()
    log_audit(
        "hitl_approval_resolve_refused",
        _session_principal(request),
        target="approvals.resolve",
        detail={"refusal_reason": "approver_not_authorized"},
        severity="warning",
    )
    raise HTTPException(
        status_code=403, detail="Approver is not authorized for durable approval resolution"
    )


def _paused_node_run(record: Any, node_id: str) -> Any:
    matches = [
        node_run
        for node_run in record.node_runs
        if node_run.node_id == node_id and node_run.status is RunStatus.PAUSED
    ]
    if len(matches) != 1:
        raise HTTPException(status_code=409, detail="node is not awaiting a human answer")
    return matches[0]


def _approval_mismatch(detail: str) -> HTTPException:
    return HTTPException(status_code=409, detail=detail)


def _require_approval_matches_pause(
    approval: DurableApproval,
    *,
    record: Any,
    node_id: str,
    expected_request_id: str,
) -> None:
    """Refuse mismatched DurableApproval evidence before resolve or queue."""
    metadata = _node_pause_metadata(record, node_id) or {}
    pause_request_id = str(metadata.get("approval_request_id") or "").strip()
    node_run = _paused_node_run(record, node_id)

    checks: list[tuple[bool, str]] = [
        (
            expected_request_id == pause_request_id,
            "expected_approval_request_id does not match the current pause receipt",
        ),
        (
            approval.request.request_id == pause_request_id,
            "approval request does not match pause receipt",
        ),
        (approval.run_id == record.run.run_id, "approval run_id does not match paused Run"),
        (
            approval.node_run_id == node_run.node_run_id,
            "approval node_run_id does not match pause",
        ),
        # Binding workspace/project may be synthetic (self-repair effect
        # Binding uses ``default``/``default`` while the Run is admitted into
        # hive_default_workspace + Root Project — #2423 Codex P1). Run +
        # NodeRun identity already binds the approval to this pause; caller
        # Project authorization is enforced separately against the Run.
    ]
    pause_effect_key = str(metadata.get("effect_key") or "").strip()
    if pause_effect_key:
        checks.append(
            (approval.effect_key == pause_effect_key, "approval effect_key does not match pause")
        )
    pause_digest = str(metadata.get("request_digest") or "").strip()
    if pause_digest:
        checks.append(
            (
                approval.request_digest == pause_digest,
                "approval request_digest does not match pause",
            )
        )
    pause_binding = metadata.get("binding_id")
    if isinstance(pause_binding, str) and pause_binding.strip():
        checks.append(
            (
                approval.binding_id == pause_binding.strip(),
                "approval binding_id does not match pause",
            )
        )
    for ok, detail in checks:
        if not ok:
            raise _approval_mismatch(detail)


def _require_answerable_before_approval_resolve(record: Any, node_id: str) -> None:
    """Refuse elapsed/unanswerable pauses before ApprovalStore.resolve (#2423)."""
    try:
        require_answerable_fence(record, node_id)
    except HitlDeadlineElapsed as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _resolve_durable_approval_for_answer(
    request: Request,
    *,
    record: Any,
    node_id: str,
    body: HumanAnswer,
) -> None:
    """Settle DurableApproval before queueing the Graph answer (#55 / #1192).

    Ordering is resolve-then-``submit_hitl_answer`` so a still-PAUSED Run never
    starts physical work from a missing approval decision. Ordinary human
    pauses skip this path entirely.
    """
    if not _is_durable_approval_pause(record, node_id):
        return

    if body.approved is None:
        raise HTTPException(
            status_code=422,
            detail="capability-approval answers require a strict boolean 'approved'",
        )
    expected = (body.expected_approval_request_id or "").strip()
    if not expected:
        raise HTTPException(
            status_code=422,
            detail="capability-approval answers require expected_approval_request_id",
        )

    # Stale-UI precondition before any store mutation: expected id must equal
    # the current server-stamped pause receipt (#1192).
    pause_request_id = str(
        (_node_pause_metadata(record, node_id) or {}).get("approval_request_id") or ""
    ).strip()
    if expected != pause_request_id:
        raise HTTPException(
            status_code=409,
            detail="expected_approval_request_id does not match the current pause receipt",
        )

    actor = _require_approver_authority(request)
    # Re-check live Project/HITL scope at the mutation boundary (intersection
    # with approver authority — neither grant bypasses the other).
    await _require_project_access(
        request,
        workspace_id=record.run.workspace_id,
        project_id=record.run.project_id,
        permission=HITL_ANSWER,
        record=record,
        node_id=node_id,
    )

    approvals = _approval_store()
    try:
        loaded = await approvals.get(expected)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="ApprovalStore unavailable") from exc
    if loaded is None:
        raise HTTPException(status_code=404, detail="approval request not found")

    _require_approval_matches_pause(
        loaded, record=record, node_id=node_id, expected_request_id=expected
    )
    _require_answerable_before_approval_resolve(record, node_id)

    try:
        resolved = await approvals.resolve(expected, approved=bool(body.approved), actor=actor)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="approval request not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    # First-writer-wins: a contrary durable decision must not queue the
    # caller's new verdict (#1192).
    wanted = ApprovalStatus.APPROVED if body.approved else ApprovalStatus.DENIED
    if resolved.status is not wanted:
        raise HTTPException(
            status_code=409,
            detail="approval already resolved with a contrary decision",
        )


async def _require_project_access(
    request: Request,
    *,
    workspace_id: str,
    project_id: str,
    permission: str,
    record: Any | None = None,
    node_id: str | None = None,
) -> None:
    try:
        await authorize_project(
            principal_id=_request_user_id(request),
            workspace_id=workspace_id,
            project_id=project_id,
            permission=permission,
        )
    except HitlAuthorizationDenied as exc:
        # The Run and Project are deliberately indistinguishable from a missing
        # target. The audit entry below records only the target class, never the
        # paused payload or the authorization reason.
        log_audit(
            "hitl_authorization_denied",
            _session_principal(request),
            target=project_id,
            detail={"target_class": "project", "permission": permission},
            severity="warning",
        )
        raise HTTPException(status_code=404, detail="run not found") from exc

    if record is not None and node_id is not None:
        intended = _intended_reviewer(record, node_id)
        if intended is not None and intended != _request_user_id(request):
            log_audit(
                "hitl_authorization_denied",
                _session_principal(request),
                target=project_id,
                detail={"target_class": "node_run", "permission": permission},
                severity="warning",
            )
            raise HTTPException(status_code=404, detail="run not found")


async def _require_workspace_access(request: Request, workspace_id: str) -> None:
    if not await is_member(_request_user_id(request), workspace_id):
        # Do not confirm that an out-of-scope Run exists. This matches the
        # scoped DAG inspection door: missing and unauthorized ids are one
        # answer, while membership remains the canonical authorization check.
        raise HTTPException(status_code=404, detail="run not found")


async def _authorized_record(request: Request, run_id: str) -> Any:
    """Resolve canonical execution state before authorizing or disclosing it."""
    record = await _store().get(run_id)
    if record is None:
        raise HTTPException(status_code=404, detail="run not found")
    await _require_workspace_access(request, record.run.workspace_id)
    return record


def _hitl_authorization(request: Request, workspace_ids: set[str]) -> HitlAuthorization:
    """Carry live canonical membership into the durable mutation boundary.

    This is the one place request-derived evidence is manufactured: the
    principal comes from the verified session (`_request_user_id` reads the
    auth middleware's stamp), the membership check is the workspace
    authority's own, and the mutation lock is the same one membership
    revocation takes. The store revalidates all of it inside its write, and
    the pending listing revalidates it per disclosed record — the snapshot of
    Workspace ids this authorization carries is a candidate page, never the
    disclosure decision.
    """
    return HitlAuthorization(
        effective_principal=_request_user_id(request),
        workspace_ids=frozenset(workspace_ids),
        membership_check=is_member,
        membership_mutation_lock=hitl_membership_mutation_lock(),
    )


def _session_principal(request: Request) -> str:
    """The verified session principal behind this request, never "system".

    AuthMiddleware stamps ``request.state.principal`` for every authenticated
    ``/v1/`` request after resolving the live session; reading that back keeps
    one resolver and one revocation check (ADR-077) per request. The fallback
    re-resolves from the cookie in case a caller reaches the handler without
    the middleware's stamp. A request that still has no principal is recorded
    as *unauthenticated* rather than as the system: an audit trail that names
    a principal who was never verified overclaims in exactly the way the
    crypto-bound approval record (#329 / ADR-090726-9a4e) exists to prevent —
    a human decision must name a verified human, not a convenient default.
    """
    principal = request_principal(request)
    if principal is not None:
        return principal.audit_label()
    user = resolve_principal(request.cookies, request.headers.get("Authorization"))
    if user is None:
        return "unauthenticated"
    return Principal.from_legacy_dict(user).audit_label()


def _pending_items(record: Any) -> list[PendingHumanWork]:
    """The human pauses on one record, or none when it waits on a machine.

    Selection is the canonical predicate (`pending_hitl_node_ids`): a durable
    human pause on a PAUSED NodeRun, per node — a Run can wait on a person at
    several nodes, and a queue keyed by Run would hide every pause after the
    first. This maps the surviving nodes onto the disclosed shape; the
    projected row that nominated the record never discloses by itself.
    """
    pauses = record.graph_state.metadata.get("pauses")
    # `Mapping`, not `dict`: `GraphExecutionState` freezes its metadata, so the
    # values that come back are immutable mappings rather than the dicts they
    # went in as. `_answer_record` in the store reads them the same way.
    if not isinstance(pauses, Mapping):
        return []
    items: list[PendingHumanWork] = []
    for node_id in pending_hitl_node_ids(record):
        pause = pauses[node_id]
        metadata = pause.get("metadata") if isinstance(pause, Mapping) else None
        items.append(
            PendingHumanWork(
                run_id=record.run.run_id,
                node_id=node_id,
                project_id=record.run.project_id,
                payload=dict(metadata) if isinstance(metadata, Mapping) else {},
                paused_at=str(pause["paused_at"]) if pause.get("paused_at") else None,
            )
        )
    return items


def _decision_authority(record: Any, node_id: str) -> DecisionAuthority | None:
    """The principal the *record* says holds this decision, if any.

    Read from canonical pause metadata, never from the payload being projected:
    the surface states who decides because the server resolved it, and a node
    that writes `approver_display_name` into its own pause is answered by AC-3
    (that claim is dropped, and this block stays whatever the record says).
    An unbound pause claims no authority at all, which is the honest answer.
    """
    reviewer = _intended_reviewer(record, node_id)
    if not reviewer:
        return None
    try:
        return DecisionAuthority(principal_id=reviewer)
    except BrandingPolicyError:
        # A canonical record naming an unprintable principal: state nothing
        # rather than render something unverifiable.
        return None


async def disclose_pending_items(
    record: Any,
    *,
    policies: dict[str, TenantBrandingPolicy],
    principal: str,
) -> list[PendingHumanWork]:
    """The pending items of one record as a restricted surface (#2716).

    This is the door's own enforcement point: canonical pause state is mapped
    onto the human-facing shape and then projected through the tenant's
    branding policy, so promotion cannot be shown on a surface someone
    decides on and no payload content can state who the tenant or the
    approver is. Refusals are audited, and the resolution itself is never
    withheld -- a payload that fails the projection comes back scrubbed, not
    empty and not an error, because gating a transaction on branding would be
    the failure the epic names (#2704).
    """
    workspace_id = record.run.workspace_id
    policy = policies.get(workspace_id)
    if policy is None:
        policy = await resolve_branding_policy(workspace_id)
        policies[workspace_id] = policy
    items: list[PendingHumanWork] = []
    for item in _pending_items(record):
        authority = _decision_authority(record, item.node_id)
        surface = project_restricted_surface(policy, item.payload, authority=authority)
        if surface.violations:
            log_audit(
                "hitl_restricted_surface_scrubbed",
                principal,
                target=f"{item.run_id}/{item.node_id}",
                detail={
                    "violations": [
                        {"path": v.path, "key": v.key, "code": v.code.value}
                        for v in surface.violations
                    ]
                },
                severity="warning",
            )
        items.append(item.model_copy(update={"payload": surface.payload}))
    return items


async def _collect_pending_items_for_scope(
    store: Any,
    authorization: HitlAuthorization,
    *,
    workspace_id: str,
    project_id: str,
    items: list[PendingHumanWork],
    bounded_limit: int,
    policies: dict[str, TenantBrandingPolicy],
    principal: str,
) -> None:
    """Walk one authorized Workspace/Project scope into ``items``.

    The walk is the canonical `pending_hitl_records` contract (#1109): the
    store's pause-kind projection decides human eligibility before the limit,
    so a prefix of machine-only PAUSED Runs, however long, never occupies a
    page that a human pause behind it needs, and no repeated request rereads
    the same ineligible prefix. This side only maps the surviving records onto
    the disclosed shape — the authorization recheck ran per item-carrying
    record inside the walk, immediately before inclusion (#364).
    """
    scan = await pending_hitl_records(
        store,
        authorization=authorization,
        workspace_id=workspace_id,
        project_id=project_id,
        limit=bounded_limit - len(items),
    )
    for record in scan.records:
        items.extend(await disclose_pending_items(record, policies=policies, principal=principal))


@router.get("/pending")
async def list_pending_human_work(
    request: Request, limit: int = 50, project_id: str | None = None
) -> list[PendingHumanWork]:
    """Everything waiting on a person, without knowing a run_id in advance.

    That last clause is the point: `GET /v1/runs/{run_id}/node-runs` already
    answers "what is this Run doing", and answers nothing for a person who
    does not yet know which Run is blocked on them.

    `limit` bounds *pending items* returned (#1109), and human eligibility is
    decided by the store's pause-kind projection *before* that limit: the
    query only ever reads PAUSED Runs whose durable frontier declares a human
    pause, so machine-only pauses and pauses outside `project_id` cannot
    occupy a page that real human work behind them needs — there is no
    prefix, eligible or otherwise, that a repeated request rereads forever.
    What remains is bounded by the same contract as `expire_hitl_pauses`
    (#1056): each scope walk stops at `bounded_limit` items,
    `MAX_PENDING_SCAN_RECORDS` projected rows, or the end of the projection.
    """
    user_id = _request_user_id(request)

    # The canonical spine is resolved before any authorization-derived empty
    # answer: a degraded spine is an unavailable capability, not an empty
    # pending queue, so the fail-closed 503 must not depend on the caller's
    # Workspace set. Resolving the handle touches no data — disclosure below
    # is still bounded by Workspace membership and Project authority.
    store = _store()

    # Workspace membership is the canonical visibility boundary for Run data,
    # not the coarse `dags.write` route permission. Resolve every Workspace the
    # principal may see; selecting one default Workspace would hide legitimate
    # work, while omitting this filter leaks every tenant's paused payload.
    allowed_workspace_ids = set(await list_workspace_ids_for_user(user_id))
    if not allowed_workspace_ids:
        log_audit(
            "hitl_authorization_denied",
            _session_principal(request),
            target=project_id or "pending",
            detail={"target_class": "pending", "permission": HITL_INSPECT},
            severity="warning",
        )
        return []

    bounded_limit = max(1, min(limit, 200))
    items: list[PendingHumanWork] = []
    # Three bounds compose here, and none subsumes another. Workspace
    # membership is the security boundary for Run data and is applied by the
    # store, before its page limit, so another tenant's backlog cannot hide
    # this caller's pending work (#1240); the pause-kind projection behind
    # `list_hitl_paused` is what makes human eligibility queryable before the
    # limit, so a long machine-only prefix cannot hide real human work within
    # it (#1109); and Project authority is resolved from canonical Workspace +
    # Project state before any store query, so a client-supplied `project_id`
    # only ever narrows within the authorized set — a selector, never a grant
    # (#1110).
    # The resolved Workspace-id set is a candidate page, not the disclosure
    # decision: a membership revoked after `list_workspace_ids_for_user` but
    # before a record's payload is read must not receive that payload, so each
    # item-carrying record is revalidated against live canonical membership —
    # the same discovery-mode predicate `list_hitl_due` applies for the expiry
    # path, not a second, weaker check written here.
    authorization = _hitl_authorization(request, allowed_workspace_ids)
    policies: dict[str, TenantBrandingPolicy] = {}
    principal = _session_principal(request)
    for workspace_id in sorted(allowed_workspace_ids):
        permitted_project_ids = await authorized_project_ids(
            principal_id=user_id,
            workspace_id=workspace_id,
            project_id=project_id,
        )
        if project_id is not None and not permitted_project_ids:
            log_audit(
                "hitl_authorization_denied",
                _session_principal(request),
                target=project_id,
                detail={"target_class": "project", "permission": HITL_INSPECT},
                severity="warning",
            )
        for authorized_project_id in permitted_project_ids:
            await _collect_pending_items_for_scope(
                store,
                authorization,
                workspace_id=workspace_id,
                project_id=authorized_project_id,
                items=items,
                bounded_limit=bounded_limit,
                policies=policies,
                principal=principal,
            )
            if len(items) >= bounded_limit:
                break
        if len(items) >= bounded_limit:
            break
    return items[:bounded_limit]


@router.get("/{run_id}/{node_id}")
async def inspect_human_work(run_id: str, node_id: str, request: Request) -> PendingHumanWork:
    """Inspect one pending node only after canonical scope authorization."""
    record = await _authorized_record(request, run_id)
    await _require_project_access(
        request,
        workspace_id=record.run.workspace_id,
        project_id=record.run.project_id,
        permission=HITL_INSPECT,
    )
    for item in await disclose_pending_items(
        record, policies={}, principal=_session_principal(request)
    ):
        if item.node_id == node_id:
            return item
    # Missing, foreign, terminal, and non-HITL nodes share one refusal so this
    # detail door cannot become an existence oracle.
    raise HTTPException(status_code=404, detail="run not found")


#: The pause reason assumed when a durable human pause predates the reason field
#: (the compatibility shape `_paused_record` fixtures use). It is a projection
#: default only: `answer_human_work` never reads it, so nothing is settled
#: differently because of it.
_DEFAULT_HUMAN_PAUSE_REASON = PAUSE_AWAITING_HUMAN_ANSWER


def _pause_deadline(record: Any, node_id: str) -> datetime | None:
    """The canonical response deadline of one pause, if it carries one.

    Read from the pause the store wrote — never from the request. The surface
    states the deadline so a person can see what the graph already knows; the
    store remains the only thing that expires anything (#244/#737).
    """
    pause = _node_pause(record, node_id)
    raw = pause.get("resume_at") if isinstance(pause, Mapping) else None
    if not isinstance(raw, str):
        return None
    try:
        deadline = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return deadline.astimezone(UTC) if deadline.tzinfo is not None else None


def _external_surface(
    record: Any, *, request: Request, run_id: str, node_id: str, payload: dict[str, Any]
) -> Any:
    """Project one canonical pause into a renderable external surface.

    The pause payload came from a graph, so it goes through the schema-driven
    surface's fail-closed parser: a pause whose payload cannot be rendered is
    refused here rather than rendered under a weaker contract.
    """
    metadata = _node_pause_metadata(record, node_id) or {}
    reason = metadata.get("paused_reason")
    paused_reason = (
        reason if isinstance(reason, str) and reason.strip() else _DEFAULT_HUMAN_PAUSE_REASON
    )
    try:
        return surface_from_pause(
            run_id=run_id,
            node_id=node_id,
            paused_reason=paused_reason,
            payload=payload,
            expires_at=_pause_deadline(record, node_id),
        )
    except ExternalSurfaceError as exc:
        # The refusal names the violated bound in the audit trail, so an operator
        # can find out why a graph's pause will not render, and not in the
        # response, which would echo graph-authored text to a caller that has not
        # been shown the pause at all.
        log_audit(
            "hitl_surface_refused",
            _session_principal(request),
            target=run_id,
            detail={"node_id": node_id, "reason": str(exc)[:200]},
            severity="warning",
        )
        raise HTTPException(
            status_code=409,
            detail="pending human work cannot be rendered as an external surface",
        ) from exc


@router.get("/{run_id}/{node_id}/surface", include_in_schema=False)
async def render_external_interaction_surface(
    run_id: str, node_id: str, request: Request
) -> HTMLResponse:
    """One pending pause, rendered as a schema-driven interaction surface (#2720).

    Read-only by construction: it projects canonical state and changes nothing.
    The form it renders posts to `answer_human_work` below — the same governed
    door the product's own UI uses, re-authorized there against live canonical
    membership. So the surface cannot widen what its visitor may do: an approval,
    a clarification, a review, or an artifact submission all settle through the
    one seam, and the page itself carries no scripts, no remote origins, and no
    navigation or account affordance.

    ``include_in_schema`` is off because this is an HTML document rather than a
    typed JSON API: the frontend's generated client describes the API it calls,
    and this surface is served to a host outside that client.

    One boundary is stated rather than assumed. The seam this form names is the
    product's JSON answer contract, so a script-free browser submission of this
    exact page is refused (422) rather than settled: the door that carries an
    external visitor's form body to that seam is #2719's scoped gateway, whose
    acceptance criteria name the CSRF defenses a cookie-authenticated form door
    requires. `packages/hive-conductor/backend/tests/test_hitl_external_surface.py`
    pins that refusal, so this route can never quietly become a tokenless second
    settlement path.
    """
    record = await _authorized_record(request, run_id)
    await _require_project_access(
        request,
        workspace_id=record.run.workspace_id,
        project_id=record.run.project_id,
        permission=HITL_INSPECT,
    )
    item = next((entry for entry in _pending_items(record) if entry.node_id == node_id), None)
    if item is None:
        # The same refusal as the detail door: this route must not become an
        # oracle for whether a node exists, is terminal, or waits on a machine.
        raise HTTPException(status_code=404, detail="run not found")
    surface = _external_surface(
        record, request=request, run_id=run_id, node_id=node_id, payload=item.payload
    )
    if surface.is_expired(datetime.now(UTC)):
        # The store owns expiry and the canonical tick settles it (#1056);
        # this door only declines to render a page whose deadline has already
        # passed, so a stale invitation cannot keep offering an answer that the
        # graph will no longer accept.
        raise HTTPException(status_code=410, detail="the response deadline has elapsed")
    log_audit(
        "hitl_surface_rendered",
        _session_principal(request),
        target=run_id,
        detail={
            "node_id": node_id,
            "kind": surface.kind,
            "surface_sha256": surface.source_sha256[:16],
        },
    )
    return HTMLResponse(
        render_surface_page(surface, form_action=f"/v1/hitl/{run_id}/{node_id}/answer"),
        headers=surface_response_headers(),
    )


@router.post("/expire")
async def expire_human_work(request: Request, limit: int = 100) -> dict[str, Any]:
    """Run one bounded expiry tick against the caller's control scopes.

    The expiry tick is still lifecycle work owned by the durable store, but an
    HTTP caller is not a scheduler with global authority. Its effective
    principal is resolved here; Workspace membership bounds the Workspaces it
    may ever touch while Project-level `hitl.cancel` authority narrows what
    this tick may settle (#1110), and the canonical store revalidates live
    membership before any settlement is requested.
    """
    user_id = _request_user_id(request)
    workspace_ids = set(await list_workspace_ids_for_user(user_id))
    authorized_projects: set[str] = set()
    for workspace_id in sorted(workspace_ids):
        authorized_projects.update(
            await authorized_project_ids(
                principal_id=user_id,
                workspace_id=workspace_id,
                permission=HITL_CANCEL,
            )
        )

    if not authorized_projects:
        log_audit(
            "hitl_authorization_denied",
            _session_principal(request),
            target="expire",
            detail={"target_class": "expiry", "permission": HITL_CANCEL},
            severity="warning",
        )
        return {"expired": 0, "run_ids": []}

    authorization = _hitl_authorization(request, workspace_ids)
    store = _store()
    expired = await expire_hitl_pauses(
        store,
        limit=max(1, min(limit, 200)),
        authorization=authorization,
        project_ids=authorized_projects,
    )
    run_ids = [record.run_id for record in expired]
    if run_ids:
        log_audit("hitl_expire", _session_principal(request), detail={"run_ids": run_ids})
    return {"expired": len(run_ids), "run_ids": run_ids}


@router.post("/{run_id}/{node_id}/reassign")
async def reassign_human_work(
    run_id: str, node_id: str, body: HumanReassignment, request: Request
) -> dict[str, Any]:
    """Rebind one pending interaction to a new reviewer (#2722 A9).

    The store is the only revocation authority: the rebinding replaces the
    pause's ``reviewer_id`` in the same durable write, so the previous
    reviewer's access is stale the moment this returns — the answer door
    reads the same canonical metadata and refuses them. The intended-reviewer
    gate is deliberately not applied here: reassignment exists to move the
    binding away from whoever holds it (an unavailable reviewer cannot be a
    precondition for removing their binding), so the caller needs the same
    Project mutation authority a cancellation takes, and the store revalidates
    live membership inside the write.
    """
    reviewer_id = body.reviewer_id.strip()
    if not reviewer_id:
        raise HTTPException(status_code=422, detail="reviewer_id must not be blank")
    store = _store()
    record = await _authorized_record(request, run_id)
    await _require_project_access(
        request,
        workspace_id=record.run.workspace_id,
        project_id=record.run.project_id,
        permission=HITL_CANCEL,
    )
    if not any(item.node_id == node_id for item in _pending_items(record)):
        # Reassignment manages a live wait; a settled or non-human node has no
        # binding to move, and a missing/foreign Run shares this door's one
        # 404 answer, so 409 names only the settled/machine-pause case.
        raise HTTPException(status_code=409, detail="node is not awaiting a human answer")

    try:
        updated = await store.reassign_hitl(
            run_id,
            node_id,
            reviewer_id=reviewer_id,
            authorization=_hitl_authorization(request, {record.run.workspace_id}),
            workspace_id=record.run.workspace_id,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="run not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    log_audit(
        "hitl_reassign",
        _session_principal(request),
        target=run_id,
        detail={"node_id": node_id, "note": (body.note or None)},
    )
    return {
        "run_id": run_id,
        "node_id": node_id,
        "reviewer_id": reviewer_id,
        "run_status": updated.run.status.value,
        "still_pending": [item.node_id for item in _pending_items(updated)],
    }


@router.post("/{run_id}/{node_id}/cancel")
async def cancel_human_work(run_id: str, node_id: str, request: Request) -> dict[str, Any]:
    """Request canonical cancellation of one durable human pause."""
    store = _store()
    record = await _authorized_record(request, run_id)
    await _require_project_access(
        request,
        workspace_id=record.run.workspace_id,
        project_id=record.run.project_id,
        permission=HITL_CANCEL,
        record=record,
        node_id=node_id,
    )
    try:
        updated = await store.cancel_hitl(
            run_id,
            node_id,
            workspace_id=record.run.workspace_id,
            authorization=_hitl_authorization(request, {record.run.workspace_id}),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="run not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    log_audit(
        "hitl_cancel", _session_principal(request), target=run_id, detail={"node_id": node_id}
    )
    return {
        "run_id": run_id,
        "node_id": node_id,
        "run_status": updated.run.status.value,
    }


@router.post("/{run_id}/{node_id}/answer")
async def answer_human_work(
    run_id: str, node_id: str, body: HumanAnswer, request: Request
) -> dict[str, Any]:
    """Answer one paused node, resuming its Run.

    The store performs the validation and the state change; this maps its three
    refusals onto distinct statuses. The pre-read exists to *choose the status*,
    not to re-decide the answer — the store is called regardless and its verdict
    is final, so a race between the read and the call surfaces as its error
    rather than as a wrong code.

    Capability-approval pauses additionally settle the selected DurableApproval
    before the Graph answer is queued (#55 / #1192): resolve, then
    ``submit_hitl_answer``. Ordinary human pauses are unchanged.
    """
    store = _store()
    # Resolve and authorize the canonical target before validating or scanning
    # answer content, so an unauthorized identifier cannot reach any answer
    # handling branch.
    record = await _authorized_record(request, run_id)
    await _require_project_access(
        request,
        workspace_id=record.run.workspace_id,
        project_id=record.run.project_id,
        permission=HITL_ANSWER,
        record=record,
        node_id=node_id,
    )
    answer = body.model_dump()
    if _RESERVED_ANSWER_KEY in answer:
        # Refused rather than silently overwritten: a responder naming the
        # pause it is answering is claiming the execution state of the node
        # that was waiting on it.
        raise HTTPException(
            status_code=422, detail=f"{_RESERVED_ANSWER_KEY!r} is reserved for execution state"
        )

    if record.run.status is not RunStatus.PAUSED:
        raise HTTPException(
            status_code=409, detail=f"run is {record.run.status.value}, not paused on human input"
        )
    if not any(item.node_id == node_id for item in _pending_items(record)):
        raise HTTPException(status_code=409, detail="node is not awaiting a human answer")

    # Untrusted input crossing into a Run's state, which later nodes read
    # (CLAUDE.md decision 6). Scanned with the same detector the harness and
    # the Agent Builder use rather than a second, weaker check written here.
    try:
        verdict = await scan_config(answer)
    except ScanBudgetExceeded as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    if verdict["status"] != "clean":
        # Findings include scanner paths derived from attacker-controlled keys;
        # retain only bounded metadata so a blocked answer cannot write secrets
        # into the audit trail or echo them in the refusal response.
        finding_count = len(verdict["findings"])
        log_audit(
            "hitl_answer_blocked",
            _session_principal(request),
            target=run_id,
            detail={
                "target_class": "run",
                "node_id": node_id,
                "finding_count": finding_count,
            },
        )
        raise HTTPException(
            status_code=422,
            detail={"error": "answer failed security scan", "finding_count": finding_count},
        )

    # Durable approval first — never queue a Graph answer that would resume
    # governed work without the ApprovalStore decision (#55 / #1192).
    await _resolve_durable_approval_for_answer(request, record=record, node_id=node_id, body=body)
    for key in _APPROVAL_CONTROL_KEYS:
        answer.pop(key, None)

    try:
        updated = await store.submit_hitl_answer(
            run_id,
            node_id,
            answer,
            workspace_id=record.run.workspace_id,
            authorization=_hitl_authorization(request, {record.run.workspace_id}),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="run not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    # The audit record names the verified principal who answered, not "system"
    # (#329 / ADR-090726-9a4e): this write settles a human decision, so its
    # evidence must say which human.
    log_audit(
        "hitl_answer", _session_principal(request), target=run_id, detail={"node_id": node_id}
    )
    return {
        "run_id": run_id,
        "node_id": node_id,
        "run_status": updated.run.status.value,
        "still_pending": [item.node_id for item in _pending_items(updated)],
    }


@router.post("/approvals/{request_id}/revoke")
async def revoke_durable_approval(request_id: str, request: Request) -> dict[str, Any]:
    """Undo v0: withdraw a granted approval whose effect has not claimed it yet.

    The store linearizes this against the governed effect's claim
    (``ApprovalStore.consume``): a revoke that wins stops the effect at its
    resume gate; one that loses is refused with 409 and ``undo: logged``,
    because nothing compensates an effect that already ran. Authority is the
    same intersection that settles a decision: approver authority plus live
    Project access to the Run the approval belongs to.
    """
    from maistro.capabilities.approval_store import ApprovalAlreadyConsumed

    actor = _require_approver_authority(request)
    approvals = _approval_store()
    try:
        loaded = await approvals.get(request_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="ApprovalStore unavailable") from exc
    if loaded is None:
        raise HTTPException(status_code=404, detail="approval request not found")
    record = await _authorized_record(request, loaded.run_id)
    await _require_project_access(
        request,
        workspace_id=record.run.workspace_id,
        project_id=record.run.project_id,
        permission=HITL_ANSWER,
    )
    if loaded.revoked_at is not None:
        return _revocation_body(loaded, newly_revoked=False)
    if loaded.status is not ApprovalStatus.APPROVED:
        raise HTTPException(
            status_code=409,
            detail={
                "error": f"approval is {loaded.status.value}; only a granted approval is revoked",
                "undo": "logged",
            },
        )
    try:
        revoked = await approvals.revoke(request_id, actor=actor)
    except ApprovalAlreadyConsumed as exc:
        raise HTTPException(
            status_code=409,
            detail={"error": str(exc), "undo": "logged", "label": "Logged, cannot be undone"},
        ) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="approval request not found") from exc
    if revoked.revoked_by != actor:
        # Idempotent replay of someone else's earlier withdrawal: report it as is.
        return _revocation_body(revoked, newly_revoked=False)
    await _emit_approval_revoked(revoked, run=record.run)
    log_audit(
        "hitl_approval_revoked",
        actor,
        target=request_id,
        detail={"run_id": revoked.run_id, "node_run_id": revoked.node_run_id},
    )
    return _revocation_body(revoked, newly_revoked=True)


def _revocation_body(approval: DurableApproval, *, newly_revoked: bool) -> dict[str, Any]:
    return {
        "request_id": approval.request.request_id,
        "run_id": approval.run_id,
        "revoked_at": approval.revoked_at.isoformat() if approval.revoked_at else None,
        "revoked_by": approval.revoked_by,
        "newly_revoked": newly_revoked,
        "undo": "ok",
    }


async def _emit_approval_revoked(approval: DurableApproval, *, run: Any) -> None:
    """Record the withdrawal on the canonical Workspace stream, best effort.

    The ApprovalStore row is the authority; this event is what the activity log
    shows. A missing or failing event store must not turn a revoke that already
    took effect into an error the user would retry. The event is scoped to the
    Run's Workspace/Project, not the Binding's (which may be synthetic, #2423).
    """
    from services.engine import get_engine

    from maistro.events.envelope import EventEnvelope

    container = getattr(getattr(get_engine(), "_agent_port", None), "container", None)
    events = getattr(getattr(container, "capability_effects", None), "event_store", None)
    if events is None:
        return
    capability = approval.request.action.removeprefix("invoke:")
    try:
        await events.append(
            EventEnvelope(
                type="capability.invocation.approval_revoked",
                workspace_id=run.workspace_id,
                project_id=run.project_id,
                run_id=approval.run_id,
                node_run_id=approval.node_run_id,
                correlation_id=approval.run_id,
                source="hive.hitl",
                actor_id=approval.revoked_by,
                payload={
                    "request_id": approval.request.request_id,
                    "binding_id": approval.binding_id,
                    "capability": capability,
                    "effect_key": approval.effect_key,
                    "revoked_by": approval.revoked_by,
                },
            )
        )
    except Exception:
        logger.warning("approval_revoked event not recorded", exc_info=True)


# --- One-time external interaction invitations (#2713, epic #2703 A4) -------
#
# The invitee's own door (preview/redeem) lives in `routes/interaction_access`
# because it must be reachable by a verified external principal that holds no
# `dags.write`. Everything here is the *issuer's* side: an operator with the
# authority to answer this node decides who may answer it, and can revoke or
# reissue that delegation. Invitation state is its own one-namespace ledger;
# settling the NodeRun still happens only through `submit_hitl_answer` above.


async def _authorized_pause_record(
    request: Request,
    run_id: str,
    node_id: str,
    *,
    permission: str = HITL_ANSWER,
) -> Any:
    """Canonical record plus live Project/HITL authority for one pause."""
    record = await _authorized_record(request, run_id)
    await _require_project_access(
        request,
        workspace_id=record.run.workspace_id,
        project_id=record.run.project_id,
        permission=permission,
        record=record,
        node_id=node_id,
    )
    return record


def _require_pending_pause(record: Any, node_id: str) -> None:
    """Refuse to invite anyone to a node that is not waiting on a human.

    An invitation to nothing would be a token that only looks like access, and
    the canonical predicate (`_pending_items`) is the same one the answer door
    uses — not a second interpretation of "waiting".
    """
    if not any(item.node_id == node_id for item in _pending_items(record)):
        raise HTTPException(status_code=409, detail="node is not awaiting a human answer")


def _recipient(body: InvitationIssueRequest) -> Any:
    """The invitation's binding target.

    `InvitationIssueRequest` bounds provider/subject exactly as
    `RecipientIdentity` does, so this construction cannot fail; a malformed
    identity is refused by request validation with a 422 before it gets here.
    """
    return invitations.RecipientIdentity(provider=body.provider, subject=body.subject)


@router.get("/invitations")
async def list_interaction_invitations(
    request: Request, run_id: str, limit: int = 100
) -> list[dict[str, Any]]:
    """Invitations issued for one Run, narrowed to a scope the caller holds.

    `run_id` is required: an instance-wide listing would be a cross-tenant
    disclosure surface, and there is no product question it answers. Metadata
    only — never a token, digest, or paused payload.
    """
    record = await _authorized_record(request, run_id)
    await _require_project_access(
        request,
        workspace_id=record.run.workspace_id,
        project_id=record.run.project_id,
        permission=HITL_INSPECT,
    )
    bounded = max(1, min(limit, 200))
    views = invitations.list_invitations(run_id=record.run.run_id)[:bounded]
    return [
        {
            "invitation_id": view.invitation_id,
            "run_id": view.run_id,
            "node_id": view.node_id,
            "status": view.status,
            "issued_at": view.issued_at.isoformat(),
            "expires_at": view.expires_at.isoformat(),
            "issued_by": view.issued_by,
            "recipient": {"provider": view.recipient.provider, "subject": view.recipient.subject},
        }
        for view in views
    ]


@router.post("/{run_id}/{node_id}/invitations")
async def issue_interaction_invitation(
    run_id: str,
    node_id: str,
    body: InvitationIssueRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """Issue one single-use invitation for the pause this caller may answer.

    Requires `HITL_ANSWER` over the Run's Project (and the pause's intended
    reviewer, when one is stamped): delegating an answer to an external person
    is exactly as authority-bearing as answering it here. The token is
    returned in this response only, and this response is `no-store` /
    `no-referrer`.
    """
    record = await _authorized_pause_record(request, run_id, node_id)
    _require_pending_pause(record, node_id)
    try:
        issued = await invitations.issue_invitation(
            _store(),
            run_id=run_id,
            node_id=node_id,
            recipient=_recipient(body),
            issued_by=_request_user_id(request),
            delivery_contact=body.delivery_contact,
            ttl_seconds=body.ttl_seconds,
        )
    except invitations.InvitationUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except invitations.InvitationStateConflict as exc:
        raise HTTPException(status_code=503, detail="invitation could not be persisted") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    log_audit(
        "interaction_invitation_issued",
        _session_principal(request),
        target=run_id,
        detail={"node_id": node_id, "invitation_id": issued.invitation_id},
    )
    response.headers.update(_ONE_TIME_CREDENTIAL_HEADERS)
    return {
        "invitation_id": issued.invitation_id,
        "token": issued.token,
        "run_id": issued.run_id,
        "node_id": issued.node_id,
        "issued_at": issued.issued_at.isoformat(),
        "expires_at": issued.expires_at.isoformat(),
        "request_version": issued.request_version,
    }


async def _authorized_invitation(request: Request, invitation_id: str) -> Any:
    """Resolve an invitation and authorize its issuer-scope Run for mutation."""
    try:
        invitation = invitations.resolve_invitation(invitation_id)
    except invitations.InvitationUnavailable as exc:
        raise HTTPException(status_code=404, detail="invitation not found") from exc
    await _authorized_pause_record(request, invitation.run_id, invitation.node_id)
    return invitation


@router.post("/invitations/{invitation_id}/revoke")
async def revoke_interaction_invitation(invitation_id: str, request: Request) -> dict[str, Any]:
    """Revoke one outstanding invitation. Idempotent; never re-stamps the end."""
    invitation = await _authorized_invitation(request, invitation_id)
    try:
        marker = invitations.revoke_invitation(
            invitation.invitation_id,
            revoked_by=_request_user_id(request),
        )
    except invitations.InvitationUnavailable as exc:
        raise HTTPException(status_code=404, detail="invitation not found") from exc
    except invitations.InvitationStateConflict as exc:
        raise HTTPException(status_code=503, detail="invitation could not be persisted") from exc
    log_audit(
        "interaction_invitation_revoked",
        _session_principal(request),
        target=invitation.run_id,
        detail={"node_id": invitation.node_id, "invitation_id": marker.invitation_id},
    )
    return {
        "invitation_id": marker.invitation_id,
        "revoked_at": marker.revoked_at.isoformat(),
        "reason": marker.reason,
    }


@router.post("/invitations/{invitation_id}/reissue")
async def reissue_interaction_invitation(
    invitation_id: str,
    request: Request,
    response: Response,
    ttl_seconds: int | None = None,
) -> dict[str, Any]:
    """Revoke the named invitation and return its successor's one-time token."""
    invitation = await _authorized_invitation(request, invitation_id)
    try:
        issued = await invitations.reissue_invitation(
            _store(),
            invitation.invitation_id,
            issued_by=_request_user_id(request),
            ttl_seconds=ttl_seconds,
        )
    except invitations.InvitationUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except invitations.InvitationStateConflict as exc:
        raise HTTPException(status_code=503, detail="invitation could not be persisted") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    log_audit(
        "interaction_invitation_reissued",
        _session_principal(request),
        target=invitation.run_id,
        detail={
            "node_id": invitation.node_id,
            "invitation_id": issued.invitation_id,
            "reissued_from": invitation.invitation_id,
        },
    )
    response.headers.update(_ONE_TIME_CREDENTIAL_HEADERS)
    return {
        "invitation_id": issued.invitation_id,
        "token": issued.token,
        "run_id": issued.run_id,
        "node_id": issued.node_id,
        "issued_at": issued.issued_at.isoformat(),
        "expires_at": issued.expires_at.isoformat(),
        "request_version": issued.request_version,
        "reissued_from": invitation.invitation_id,
    }
