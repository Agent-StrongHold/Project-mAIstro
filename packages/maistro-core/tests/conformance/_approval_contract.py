"""The durable ApprovalStore contract, as runnable checks (#892).

Same discipline as ``_invocation_contract.py``: one behavior-level contract,
written once against :class:`maistro.capabilities.approval_store.ApprovalStore`
and run unchanged against its three production implementations. The contract
encodes what the protocol and its consumers document:

- an approval request is persisted pending, then resolved exactly once by a
  named verified principal (#329 / ADR-090726-9a4e: the actor is never
  defaulted, because a decision nobody can attribute cannot be audited);
- creation is idempotent by effect identity — the second request for the
  same (run, node_run, binding, effect) is answered with the first row, so
  one human decision governs one effect;
- a terminal decision is immutable: re-resolution returns the first
  disposition regardless of who asks or how they vote;
- absence is explicit (``None`` from ``get``, ``KeyError`` from ``resolve``).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from maistro.capabilities.approval_store import (
    ApprovalStatus,
    DurableApproval,
    approval_policy_violation,
)
from maistro.capabilities.authority import (
    ApprovalEvidence,
    approval_evidence_authority,
    approval_signing_secret,
    sign_approval_authority,
)
from maistro.capabilities.slots.approval import ApprovalRequest

from ._invocation_contract import ConformanceViolation


def _request(ns: str, request_id: str, effect_key: str) -> ApprovalRequest:
    return ApprovalRequest(
        action="external_write",
        params={"path": f"/tmp/{ns}/{effect_key}", "request_digest": ""},
        tier="trusted",
        requester="conformance",
        rationale="one controlled write",
        request_id=request_id,
    )


def _approval(
    ns: str, request_id: str, effect_key: str, node_run_id: str = "node-run-1", **terms: Any
) -> DurableApproval:
    return DurableApproval(
        request=_request(ns, request_id, effect_key),
        workspace_id=f"ws-{ns}",
        project_id=f"project-{ns}",
        run_id=f"run-{ns}",
        node_run_id=node_run_id,
        attempt_id="attempt-1",
        binding_id=f"binding-{ns}",
        effect_key=effect_key,
        **terms,
    )


def _signature(approval: DurableApproval, *, principal: str, assurance: str) -> str:
    """Mint an assurance claim the way the step-up ceremony seam does."""

    evidence = ApprovalEvidence(
        principal=principal,
        assurance=assurance,
        request_id=approval.request.request_id,
        request_digest=approval.request_digest,
        evidence_id=f"assertion-{assurance}",
    )
    return sign_approval_authority(approval_evidence_authority(evidence), approval_signing_secret())


def _fail(text: str) -> ConformanceViolation:
    return ConformanceViolation(text)


async def pending_approvals_round_trip(store: Any, leg: Any) -> None:
    """create → get returns the same pending record, digest-bound and detached."""
    ns = uuid.uuid4().hex
    approval = _approval(ns, f"req-{ns}", "gate:write")
    await store.create(approval)
    got = await store.get(f"req-{ns}")
    if got is None:
        raise _fail("get() returned None for an approval create() just accepted")
    if got.status is not ApprovalStatus.PENDING:
        raise _fail(f"a fresh approval must be pending, got {got.status!r}")
    if got.actor or got.resolved_at is not None:
        raise _fail("a pending approval must name no actor and no resolution time")
    if got.request_digest != approval.request_digest:
        raise _fail(
            "readback lost the request digest binding: "
            f"{got.request_digest!r} != {approval.request_digest!r}"
        )
    for field in (
        "workspace_id",
        "project_id",
        "run_id",
        "node_run_id",
        "binding_id",
        "effect_key",
    ):
        if getattr(got, field) != getattr(approval, field):
            raise _fail(f"readback {field} drifted from the stored approval")
    # A readback is a copy: mutating it must not corrupt the stored record.
    got.request.params["path"] = "/mutated"
    again = await store.get(f"req-{ns}")
    if again is None or again.request.params["path"] == "/mutated":
        raise _fail("mutating a readback changed the stored approval")


async def missing_approvals_are_absent_not_errors(store: Any, leg: Any) -> None:
    """get() of a missing id is None; resolve() of a missing id is KeyError."""
    ns = uuid.uuid4().hex
    if await store.get(f"req-{ns}-absent") is not None:
        raise _fail("get() invented an approval for an id that was never stored")
    try:
        await store.resolve(f"req-{ns}-absent", approved=True, actor="conformance")
    except KeyError:
        return
    raise _fail("resolve() of a missing approval did not raise KeyError")


async def create_is_idempotent_by_effect_identity(store: Any, leg: Any) -> None:
    """The second request for one effect is answered with the first row."""
    ns = uuid.uuid4().hex
    first = await store.create(_approval(ns, f"req-{ns}-first", "gate:write"))
    second = await store.create(_approval(ns, f"req-{ns}-second", "gate:write"))
    if second.request.request_id != first.request.request_id:
        raise _fail(
            "create() for an effect that already has a pending approval minted "
            f"{second.request.request_id!r} instead of returning "
            f"{first.request.request_id!r}"
        )
    if await store.get(f"req-{ns}-second") is not None:
        raise _fail("the refused duplicate request was persisted anyway")


async def create_refuses_a_duplicate_request_id(store: Any, leg: Any) -> None:
    """A request_id is a primary key: a second create with it is refused.

    The refusal *type* is deliberately not pinned: the in-memory reference
    raises ``ValueError`` while the durable twins leak their drivers'
    constraint errors (``sqlite3.IntegrityError`` /
    ``asyncpg.UniqueViolationError``) — finding F5. Until an owner picks the
    canonical mapping, the portable property is "refuses".
    """
    ns = uuid.uuid4().hex
    await store.create(_approval(ns, f"req-{ns}", "gate:write"))
    try:
        await store.create(_approval(ns, f"req-{ns}", "gate:other", node_run_id="node-run-9"))
    except Exception:
        return
    raise _fail("create() silently accepted a duplicate request_id")


async def resolve_requires_a_verified_actor(store: Any, leg: Any) -> None:
    """A decision that cannot be attributed to a principal must not settle."""
    ns = uuid.uuid4().hex
    approval = _approval(ns, f"req-{ns}", "gate:write")
    await store.create(approval)
    for actor in ("", "   ", "\t"):
        try:
            await store.resolve(f"req-{ns}", approved=True, actor=actor)
        except ValueError:
            continue
        raise _fail(f"resolve() accepted the unattributable actor {actor!r}")
    if (await store.get(f"req-{ns}")).status is not ApprovalStatus.PENDING:
        raise _fail("a refused resolution changed the pending approval")


async def resolve_is_idempotent_and_first_decision_wins(store: Any, leg: Any) -> None:
    """One effect, one decision: later calls return the first disposition."""
    ns = uuid.uuid4().hex
    await store.create(_approval(ns, f"req-{ns}", "gate:write"))
    first = await store.resolve(f"req-{ns}", approved=True, actor="alice")
    if first.status is not ApprovalStatus.APPROVED or first.actor != "alice":
        raise _fail(f"the first resolution landed as {first.status}/{first.actor!r}")
    if first.resolved_at is None:
        raise _fail("a resolved approval must carry resolved_at")
    second = await store.resolve(f"req-{ns}", approved=False, actor="mallory")
    if second.status is not ApprovalStatus.APPROVED or second.actor != "alice":
        raise _fail(f"re-resolution overwrote the first decision: {second.status}/{second.actor!r}")


async def a_resolved_approval_survives_a_restart(store: Any, leg: Any) -> None:
    """The decision that releases a worker must outlive the worker."""
    ns = uuid.uuid4().hex
    await store.create(_approval(ns, f"req-{ns}", "gate:write"))
    first = await store.resolve(f"req-{ns}", approved=True, actor="alice")
    readback = await (await leg.restart()).get(f"req-{ns}")
    if readback is None:
        raise _fail("the resolved approval vanished across a restart")
    if readback.status is not first.status or readback.actor != first.actor:
        raise _fail(f"the decision drifted across a restart: {readback.status}/{readback.actor!r}")
    if readback.resolved_at is None:
        raise _fail("resolved_at was lost across a restart")


async def resolve_refuses_an_unmet_assurance_floor(store: Any, leg: Any) -> None:
    """A floor recorded on the request is enforced by the store, not by the UI.

    #2712: an approval that could never authorize the effect must not settle, so
    every backend refuses the same three shapes — no claim, a claim below the
    floor, and a claim whose signature does not verify.
    """

    ns = uuid.uuid4().hex
    await store.create(_approval(ns, f"req-{ns}", "gate:write", required_assurance="webauthn"))
    for kwargs in (
        {},
        {"assurance": "password", "evidence_id": "a", "evidence_signature": "b"},
        {
            "assurance": "webauthn",
            "evidence_id": "assertion-webauthn",
            "evidence_signature": "forged",
        },
    ):
        try:
            await store.resolve(f"req-{ns}", approved=True, actor="alice", **kwargs)
        except ValueError:
            continue
        raise _fail(f"resolve() accepted {kwargs!r} against a 'webauthn' floor")
    if (await store.get(f"req-{ns}")).status is not ApprovalStatus.PENDING:
        raise _fail("a refused resolution changed the pending approval")


async def verified_assurance_evidence_round_trips(store: Any, leg: Any) -> None:
    """A signed claim is persisted verbatim and survives the backend's own store."""

    ns = uuid.uuid4().hex
    approval = await store.create(
        _approval(ns, f"req-{ns}", "gate:write", required_assurance="webauthn")
    )
    resolved = await store.resolve(
        f"req-{ns}",
        approved=True,
        actor="alice",
        assurance="webauthn",
        evidence_id="assertion-webauthn",
        evidence_signature=_signature(approval, principal="alice", assurance="webauthn"),
    )
    if resolved.assurance != "webauthn" or resolved.evidence_id != "assertion-webauthn":
        raise _fail("the verified assurance claim was not recorded")
    readback = await (await leg.restart()).get(f"req-{ns}")
    if readback is None:
        raise _fail("the approval vanished across a restart")
    if readback.evidence_signature != resolved.evidence_signature:
        raise _fail("the assurance signature drifted across the store")
    if readback.required_assurance != "webauthn":
        raise _fail("the policy floor was lost across the store")


async def a_distinct_approver_demand_survives_the_store_and_binds_an_unknown_executor(
    store: Any, leg: Any
) -> None:
    """Separation of duties is enforced from the *persisted* demand (#2712 AC-1/AC-4).

    The resume gate can only refuse on a demand it can read back. If a backend
    dropped ``require_distinct_approver`` the gate would see ``False`` and release
    an effect its own policy forbade, so each store must round-trip the flag and
    the canonical gate must then refuse an unattributed spend of it while still
    honoring a named, distinct executor.
    """

    ns = uuid.uuid4().hex
    await store.create(_approval(ns, f"req-{ns}", "gate:write", require_distinct_approver=True))
    resolved = await store.resolve(f"req-{ns}", approved=True, actor="alice")
    if not resolved.require_distinct_approver:
        raise _fail("resolve() dropped the distinct-approver demand")

    readback = await (await leg.restart()).get(f"req-{ns}")
    if readback is None:
        raise _fail("the approval vanished across a restart")
    if not readback.require_distinct_approver:
        raise _fail("the distinct-approver demand was lost across the store")

    unattributed = approval_policy_violation(
        readback, request_digest=readback.request_digest, invoking_actor=""
    )
    if unattributed is None or "no attributable executing principal" not in unattributed:
        raise _fail(f"an unattributed executor spent a distinct-approver demand: {unattributed!r}")
    if (
        approval_policy_violation(
            readback, request_digest=readback.request_digest, invoking_actor="alice"
        )
        is None
    ):
        raise _fail("the approver was allowed to execute its own approval")
    if (
        approval_policy_violation(
            readback, request_digest=readback.request_digest, invoking_actor="agent-1"
        )
        is not None
    ):
        raise _fail("a named distinct executor was refused for a demand it satisfies")


async def a_requester_cannot_approve_its_own_effect(store: Any, leg: Any) -> None:
    """Separation of duties is a store invariant, not a route's courtesy."""

    ns = uuid.uuid4().hex
    await store.create(_approval(ns, f"req-{ns}", "gate:write"))
    try:
        await store.resolve(f"req-{ns}", approved=True, actor="conformance")
    except ValueError:
        return
    raise _fail("resolve() let the requester settle its own approval")


async def revocation_withdraws_and_survives(store: Any, leg: Any) -> None:
    """revoke() withdraws without settling, names its author, and persists.

    #2712 AC-2: the resume gate can only honor a revocation the backends actually
    record, so an anonymous withdrawal, a invented one, and a lost one are each a
    contract violation.
    """

    ns = uuid.uuid4().hex
    await store.create(_approval(ns, f"req-{ns}", "gate:write"))
    for blank in ("", "   "):
        try:
            await store.revoke(f"req-{ns}", actor=blank)
        except ValueError:
            continue
        raise _fail(f"revoke() accepted the unattributable actor {blank!r}")
    try:
        await store.revoke(f"req-{ns}-missing", actor="operator-1")
    except KeyError:
        pass
    else:
        raise _fail("revoke() of a missing approval did not raise KeyError")

    revoked = await store.revoke(f"req-{ns}", actor="operator-1")
    if revoked.revoked_at is None or revoked.revoked_by != "operator-1":
        raise _fail("revoke() did not record the withdrawal")
    if revoked.status is not ApprovalStatus.PENDING or revoked.actor:
        raise _fail("revoking a pending request settled it")
    again = await store.revoke(f"req-{ns}", actor="operator-2")
    if again.revoked_by != "operator-1" or again.revoked_at != revoked.revoked_at:
        raise _fail("a second revocation overwrote the first")
    readback = await (await leg.restart()).get(f"req-{ns}")
    if readback is None or readback.revoked_by != "operator-1":
        raise _fail("the revocation did not survive a restart")


async def history_lists_settled_decisions_newest_first(store: Any, leg: Any) -> None:
    """history() is one Workspace's settled decisions, newest resolution first.

    Pending rows are not history, another Workspace's decisions never leak in,
    a revoked decision stays visible with its withdrawal, the read is bounded,
    and a blank Workspace is refused rather than read as "every Workspace".
    """

    ns = uuid.uuid4().hex
    other = uuid.uuid4().hex
    for index in range(4):
        await store.create(_approval(ns, f"req-{ns}-{index}", f"gate:write-{index}"))
    await store.create(_approval(other, f"req-{other}", "gate:write"))
    await store.resolve(f"req-{ns}-0", approved=True, actor="alice")
    await store.resolve(f"req-{ns}-1", approved=False, actor="alice")
    await store.resolve(f"req-{ns}-2", approved=True, actor="alice")
    await store.revoke(f"req-{ns}-2", actor="alice")
    await store.resolve(f"req-{other}", approved=True, actor="alice")

    history = await store.history(workspace_id=f"ws-{ns}")
    ids = [row.request.request_id for row in history]
    if f"req-{ns}-3" in ids:
        raise _fail("history() listed a pending approval")
    if f"req-{other}" in ids:
        raise _fail("history() leaked another Workspace's decision")
    if sorted(ids) != sorted([f"req-{ns}-0", f"req-{ns}-1", f"req-{ns}-2"]):
        raise _fail(f"history() returned the wrong decisions: {ids!r}")
    moments = [row.resolved_at for row in history]
    if any(moment is None for moment in moments) or moments != sorted(moments, reverse=True):
        raise _fail("history() is not ordered newest resolution first")
    revoked = next(row for row in history if row.request.request_id == f"req-{ns}-2")
    if revoked.revoked_at is None or revoked.revoked_by != "alice":
        raise _fail("history() dropped a decision's withdrawal")
    if len(await store.history(workspace_id=f"ws-{ns}", limit=2)) != 2:
        raise _fail("history() ignored its limit")
    for blank in ("", "   "):
        try:
            await store.history(workspace_id=blank)
        except ValueError:
            continue
        raise _fail(f"history() accepted the unscoped Workspace {blank!r}")


APPROVAL_CHECKS: dict[str, Callable[[Any, Any], Awaitable[None]]] = {
    check.__name__: check
    for check in (
        pending_approvals_round_trip,
        missing_approvals_are_absent_not_errors,
        create_is_idempotent_by_effect_identity,
        create_refuses_a_duplicate_request_id,
        resolve_requires_a_verified_actor,
        resolve_is_idempotent_and_first_decision_wins,
        a_resolved_approval_survives_a_restart,
        resolve_refuses_an_unmet_assurance_floor,
        verified_assurance_evidence_round_trips,
        a_requester_cannot_approve_its_own_effect,
        revocation_withdraws_and_survives,
        a_distinct_approver_demand_survives_the_store_and_binds_an_unknown_executor,
        history_lists_settled_decisions_newest_first,
    )
}

__all__ = ["APPROVAL_CHECKS", "ConformanceViolation", *APPROVAL_CHECKS.keys()]
