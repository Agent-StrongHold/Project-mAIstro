"""Interaction assurance and exact-payload approval policy (#2712, epic #2703 A3).

The canonical governed Invocation seam already refused an approval whose stored
digest differed from the live request. That is one of five things a server has to
prove before a settled human decision releases an irreversible effect, and it was
the only one it checked: nothing bounded how long a decision stays good, nothing
proved the approver was a different principal from the requester, nothing
distinguished "authenticated by Entra" from "proved presence over this payload",
and nothing honored a withdrawal.

These tests pin the completed policy at the two seams that own it:

- ``maistro.capabilities.approval_store`` — the durable record and the door that
  settles it, so a decision that could never authorize the effect is refused when
  it is made rather than eight hours later;
- ``maistro.capabilities.governed_invocation`` — the resume gate in front of the
  provider call, which re-reads the record against live policy and live state.

The threat model is the issue's: a federated login alone is identity, not
presence; a default email reply is not an authorization; and whoever holds a
valid assertion for one payload cannot spend it on another. Positive cases are
included deliberately — a floor that also refused a genuine step-up approval
would be a defect, not a control.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from maistro.capabilities.approval_store import (
    APPROVAL_DECISION_WINDOW,
    MAX_APPROVAL_DECISION_WINDOW,
    ApprovalPolicyViolation,
    ApprovalStatus,
    DurableApproval,
    InMemoryApprovalStore,
    approval_policy_violation,
    approval_request_digest,
)
from maistro.capabilities.authority import (
    ApprovalEvidence,
    approval_evidence_authority,
    approval_signing_secret,
    assurance_satisfies,
    parse_assurance,
    sign_approval_authority,
    verify_approval_evidence,
)
from maistro.capabilities.binding import Binding
from maistro.capabilities.governed_invocation import (
    GovernedInvocationExecutionService,
    InvocationApprovalPending,
    InvocationDenied,
    InvocationPolicyContext,
)
from maistro.capabilities.invocation import InMemoryInvocationStore, InvocationExecutionService
from maistro.capabilities.slots.approval import ApprovalRequest
from maistro.events.envelope import InMemoryEventStore
from maistro.policy.types import Decision, PolicyVerdict

_SECRET = "test-approval-signing-secret"


@pytest.fixture(autouse=True)
def _pinned_signing_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the deployment key so evidence minted here verifies there.

    ``approval_signing_secret`` otherwise falls back to an ephemeral per-process
    key; setting the variable keeps the mint/verify pair deterministic without
    hard-coding the value the seam reads.
    """

    monkeypatch.setenv("CONDUCTOR_APPROVAL_SIGNING_SECRET", _SECRET)


# --------------------------------------------------------------------------
# scaffolding
# --------------------------------------------------------------------------


def _binding() -> Binding:
    return Binding(
        binding_id="binding-1",
        workspace_id="ws-1",
        project_id="project-1",
        node_id="node-1",
        capability="external_write",
        policy_refs=("policy-1",),
    )


@dataclass(frozen=True)
class _Provider:
    """A resolved provider shaped the way the Invocation authority expects."""

    name: str = "provider-a"
    slot: str = "external_write"
    trust_tier: str = "trusted"


async def _resolver(_binding: Binding) -> _Provider:
    return _Provider()


def _recording_executor(calls: list[Any]):
    async def _executor(_provider: Any, request: Any) -> dict[str, Any]:
        calls.append(request)
        return {"committed": request}

    return _executor


def _verdict(**terms: Any) -> PolicyVerdict:
    return PolicyVerdict(
        Decision.REQUIRE_APPROVAL,
        reason="irreversible write requires a human",
        rule="assurance.floor",
        **terms,
    )


def _service(
    *,
    approvals: InMemoryApprovalStore,
    events: InMemoryEventStore,
    verdict: PolicyVerdict,
) -> GovernedInvocationExecutionService:
    """One governed service whose policy always answers ``verdict``.

    The approved re-evaluation returns ALLOW with the same rule, which is exactly
    the production shape of ``infra.approval_gated_action``'s policy: a settled
    decision satisfies the gate, and policy keeps its veto over everything else.
    """

    async def policy(
        _binding: Binding,
        _request: Any,
        context: InvocationPolicyContext,
    ) -> PolicyVerdict:
        if context.approved:
            return PolicyVerdict(Decision.ALLOW, reason=verdict.reason, rule=verdict.rule)
        return verdict

    return GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=events,
        policy_evaluator=policy,
        approval_store=approvals,
    )


def _mint(approval: DurableApproval, *, principal: str, assurance: str, material: str) -> str:
    """Sign an assurance claim exactly as the step-up ceremony seam would."""

    evidence = ApprovalEvidence(
        principal=principal,
        assurance=assurance,
        request_id=approval.request.request_id,
        request_digest=approval.request_digest,
        evidence_id=f"assertion-{assurance}",
    )
    return sign_approval_authority(approval_evidence_authority(evidence), material)


def _request(**params: Any) -> ApprovalRequest:
    return ApprovalRequest(
        action="invoke:external_write",
        params=params or {"request": {"value": 1}},
        tier="policy",
        requester="node-run-1",
    )


def _record(**overrides: Any) -> DurableApproval:
    base: dict[str, Any] = {
        "request": _request(),
        "workspace_id": "ws-1",
        "project_id": "project-1",
        "run_id": "run-1",
        "node_run_id": "node-run-1",
        "attempt_id": "attempt-1",
        "binding_id": "binding-1",
        "effect_key": "write:1",
        "request_digest": approval_request_digest({"value": 1}),
    }
    return DurableApproval(**{**base, **overrides})


async def _park(
    service: GovernedInvocationExecutionService,
    approvals: InMemoryApprovalStore,
    *,
    request: Any,
) -> DurableApproval:
    """Drive one admission to its parked approval and hand back the record."""

    with pytest.raises(InvocationApprovalPending) as pending:
        await service.invoke(
            binding=_binding(),
            run_id="run-1",
            node_run_id="node-run-1",
            attempt_id="attempt-1",
            effect_key="write:1",
            request=request,
            resolver=_resolver,
            executor=_recording_executor([]),
        )
    stored = await approvals.get(pending.value.request_id)
    assert stored is not None
    return stored


async def _settle_step_up(
    approvals: InMemoryApprovalStore, approval: DurableApproval, *, assurance: str = "webauthn"
) -> DurableApproval:
    """Resolve through the door with a genuine signed claim at ``assurance``."""

    return await approvals.resolve(
        approval.request.request_id,
        approved=True,
        actor="alice",
        assurance=assurance,
        evidence_id=f"assertion-{assurance}",
        evidence_signature=_mint(
            approval, principal="alice", assurance=assurance, material=approval_signing_secret()
        ),
    )


async def _resume(
    service: GovernedInvocationExecutionService,
    *,
    request: Any,
    calls: list[Any],
    actor_id: str = "agent-1",
    attempt_id: str = "attempt-2",
) -> Any:
    return await service.invoke(
        binding=_binding(),
        run_id="run-1",
        node_run_id="node-run-1",
        attempt_id=attempt_id,
        effect_key="write:1",
        request=request,
        resolver=_resolver,
        executor=_recording_executor(calls),
        actor_id=actor_id,
    )


# --------------------------------------------------------------------------
# AC-3: weak and unknown assurance claims are not assurance
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "claim",
    ["", "   ", "email", "email-reply", "mfa+sms", "PASSWORD!", "oidc", "step-up", "true"],
)
def test_an_unknown_claim_is_not_an_assurance_level(claim: str) -> None:
    """Only the four ranked classes parse. An email reply is not a tier."""

    assert parse_assurance(claim) is None


@pytest.mark.parametrize("claim", [None, 7, ["mfa"], object()])
def test_a_non_string_claim_is_not_an_assurance_level(claim: Any) -> None:
    assert parse_assurance(claim) is None


def test_case_and_padding_are_normalized_but_not_reinterpreted() -> None:
    """Convenience is limited to spelling: `WebAuthn ` is the WEBAUTHN tier, and
    nothing else is coerced into a tier it does not name."""

    assert parse_assurance(" WebAuthn ") is not None
    assert parse_assurance("webauthn+step_up") is None


@pytest.mark.parametrize(
    ("claim", "floor", "satisfied"),
    [
        ("webauthn", "webauthn", True),
        # A presence assertion is strictly stronger than a plain MFA session.
        ("webauthn", "mfa", True),
        ("mfa", "mfa", True),
        ("mfa", "otp", True),
        # Entra/Google login alone proves identity, not presence: it is the
        # weakest class here and clears no step-up floor (#2712 scope).
        ("password", "mfa", False),
        ("password", "webauthn", False),
        # A second factor that is not bound to the payload is not presence.
        ("otp", "webauthn", False),
        ("mfa", "webauthn", False),
        # Unknown on either side fails closed.
        ("email", "webauthn", False),
        ("webauthn", "email", False),
        ("", "mfa", False),
        (None, "mfa", False),
        ("webauthn", None, False),
    ],
)
def test_assurance_is_an_ordered_floor_not_an_equality_check(
    claim: Any, floor: Any, satisfied: bool
) -> None:
    assert assurance_satisfies(claim, floor) is satisfied


def test_evidence_without_a_deployment_key_is_unverifiable() -> None:
    """An unconfigured signing seam reports why rather than approving.

    The process-local fallback key still verifies within a process; an empty
    secret is the "no authority available" case and refuses.
    """

    evidence = ApprovalEvidence(
        principal="alice",
        assurance="webauthn",
        request_id="req-1",
        request_digest="digest-1",
        evidence_id="assertion-1",
        signature="x" * 64,
    )

    assert verify_approval_evidence(evidence, "") == (False, "approval_signing_unavailable")
    assert verify_approval_evidence(replace(evidence, signature=""), _SECRET) == (
        False,
        "unsigned_evidence",
    )
    assert verify_approval_evidence(replace(evidence, principal=" "), _SECRET) == (
        False,
        "unattributed_evidence",
    )
    assert verify_approval_evidence(replace(evidence, request_digest=""), _SECRET) == (
        False,
        "unbound_evidence",
    )
    # Same bindings, different payload digest: the scope the signature covers.
    assert verify_approval_evidence(replace(evidence, request_digest="other"), _SECRET) == (
        False,
        "signature_mismatch",
    )


def test_a_half_recorded_assurance_claim_is_refused_by_the_model() -> None:
    """A level with no evidence id, or an id with no signature, proves nothing."""

    with pytest.raises(ValidationError, match="evidence requires a level"):
        _record(
            status=ApprovalStatus.APPROVED,
            actor="alice",
            resolved_at=datetime.now(UTC),
            assurance="webauthn",
        )
    with pytest.raises(ValidationError, match="evidence requires a level"):
        _record(
            status=ApprovalStatus.APPROVED,
            actor="alice",
            resolved_at=datetime.now(UTC),
            evidence_id="assertion-1",
        )


@pytest.mark.parametrize("floor", ["email", "reply-accepted", "mfa+webauthn"])
def test_an_unrankable_policy_floor_is_refused_by_the_model(floor: str) -> None:
    """A floor nobody can rank would be silently unsatisfiable. It is rejected at
    the record boundary instead of being decided by whoever reads the row."""

    with pytest.raises(ValidationError, match="required_assurance must name a known"):
        _record(required_assurance=floor)


def test_an_anonymous_revocation_is_refused_by_the_model() -> None:
    """A withdrawal nobody signed is unfalsifiable, so it is not a withdrawal."""

    with pytest.raises(ValidationError, match="revocation requires both"):
        _record(revoked_at=datetime.now(UTC))
    with pytest.raises(ValidationError, match="revocation requires both"):
        _record(revoked_by="operator-1")


# --------------------------------------------------------------------------
# AC-1: the server records what policy demanded, at admission
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_admission_records_the_policy_floor_window_and_duties() -> None:
    """The verdict's demands land on the durable approval, not on the caller."""

    approvals = InMemoryApprovalStore()
    events = InMemoryEventStore()
    service = _service(
        approvals=approvals,
        events=events,
        verdict=_verdict(
            required_assurance="webauthn",
            require_distinct_approver=True,
            approval_window_seconds=600,
        ),
    )

    approval = await _park(service, approvals, request={"value": 1})

    assert approval.required_assurance == "webauthn"
    assert approval.require_distinct_approver is True
    assert approval.status is ApprovalStatus.PENDING
    assert approval.expires_at is not None
    assert approval.expires_at <= approval.created_at + APPROVAL_DECISION_WINDOW
    assert approval.decision_window_ends_at == approval.expires_at
    # The ask names its own floor, so a reviewer sees what a decision must prove.
    assert approval.request.params["required_assurance"] == "webauthn"
    assert approval.request.params["require_distinct_approver"] is True

    required = [
        event
        for event in await events.list_stream("workspace:ws-1")
        if event.type == "capability.invocation.approval_required"
    ]
    assert len(required) == 1
    assert required[0].payload["required_assurance"] == "webauthn"


@pytest.mark.asyncio
async def test_an_approval_window_can_be_shortened_never_extended() -> None:
    """A policy asking for a year gets the ceiling: freshness is a floor, not a
    suggestion an eager verdict can dissolve."""

    approvals = InMemoryApprovalStore()
    service = _service(
        approvals=approvals,
        events=InMemoryEventStore(),
        verdict=_verdict(required_assurance="mfa", approval_window_seconds=86_400 * 400),
    )

    approval = await _park(service, approvals, request={"value": 1})

    assert approval.expires_at is not None
    assert approval.expires_at <= approval.created_at + MAX_APPROVAL_DECISION_WINDOW


@pytest.mark.asyncio
async def test_an_unrankable_policy_floor_denies_instead_of_parking_forever() -> None:
    """`required_assurance="email"` can never be met, so the effect is refused
    outright rather than parked on an approval no answer could settle."""

    approvals = InMemoryApprovalStore()
    calls: list[Any] = []
    service = _service(
        approvals=approvals,
        events=InMemoryEventStore(),
        verdict=_verdict(required_assurance="email"),
    )

    with pytest.raises(InvocationDenied, match="unknown assurance level"):
        await service.invoke(
            binding=_binding(),
            run_id="run-1",
            node_run_id="node-run-1",
            attempt_id="attempt-1",
            effect_key="write:1",
            request={"value": 1},
            resolver=_resolver,
            executor=_recording_executor(calls),
        )

    assert calls == []
    assert (
        await approvals.find_effect(
            run_id="run-1",
            node_run_id="node-run-1",
            binding_id="binding-1",
            effect_key="write:1",
        )
        is None
    )


# --------------------------------------------------------------------------
# AC-3 / AC-4: the door refuses decisions that could never authorize
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_unauthenticated_reply_cannot_settle_a_step_up_request() -> None:
    """No claim at all: the "default email reply" and "the UI clicked approve"
    shapes. The store refuses, and the row stays pending."""

    approvals = InMemoryApprovalStore()
    approval = await _park(
        _service(
            approvals=approvals,
            events=InMemoryEventStore(),
            verdict=_verdict(required_assurance="webauthn"),
        ),
        approvals,
        request={"value": 1},
    )

    with pytest.raises(ApprovalPolicyViolation, match="requires 'webauthn' assurance"):
        await approvals.resolve(approval.request.request_id, approved=True, actor="alice")

    still_pending = await approvals.get(approval.request.request_id)
    assert still_pending is not None
    assert still_pending.status is ApprovalStatus.PENDING
    assert still_pending.actor == ""


@pytest.mark.asyncio
async def test_a_federated_login_alone_is_insufficient_assurance() -> None:
    """`password` is what an Entra/Google session proves without step-up: a real
    level, honestly signed, and still below a presence floor."""

    approvals = InMemoryApprovalStore()
    approval = await _park(
        _service(
            approvals=approvals,
            events=InMemoryEventStore(),
            verdict=_verdict(required_assurance="webauthn"),
        ),
        approvals,
        request={"value": 1},
    )

    with pytest.raises(ApprovalPolicyViolation, match="below the required 'webauthn' floor"):
        await approvals.resolve(
            approval.request.request_id,
            approved=True,
            actor="alice",
            assurance="password",
            evidence_id="assertion-password",
            evidence_signature=_mint(
                approval, principal="alice", assurance="password", material=_SECRET
            ),
        )

    still_pending = await approvals.get(approval.request.request_id)
    assert still_pending is not None and still_pending.status is ApprovalStatus.PENDING


@pytest.mark.asyncio
async def test_an_invented_assurance_tier_is_not_a_level() -> None:
    """A caller cannot mint a tier ("email") and have the server rank it."""

    approvals = InMemoryApprovalStore()
    approval = await _park(
        _service(
            approvals=approvals,
            events=InMemoryEventStore(),
            verdict=_verdict(required_assurance="webauthn"),
        ),
        approvals,
        request={"value": 1},
    )

    with pytest.raises(ApprovalPolicyViolation, match="unknown approval assurance level"):
        await approvals.resolve(
            approval.request.request_id,
            approved=True,
            actor="alice",
            assurance="email",
            evidence_id="reply-1",
            evidence_signature="not-a-signature",
        )


@pytest.mark.asyncio
async def test_a_partial_assurance_claim_is_refused() -> None:
    """A level without its authenticator id and signature is a self-report."""

    approvals = InMemoryApprovalStore()
    approval = await _park(
        _service(approvals=approvals, events=InMemoryEventStore(), verdict=_verdict()),
        approvals,
        request={"value": 1},
    )

    with pytest.raises(ApprovalPolicyViolation, match="requires a level, an evidence id"):
        await approvals.resolve(
            approval.request.request_id, approved=True, actor="alice", assurance="webauthn"
        )


@pytest.mark.asyncio
async def test_evidence_signed_under_another_key_cannot_settle() -> None:
    """Forged evidence is refused: the shape is right and the math is not."""

    approvals = InMemoryApprovalStore()
    approval = await _park(
        _service(
            approvals=approvals,
            events=InMemoryEventStore(),
            verdict=_verdict(required_assurance="webauthn"),
        ),
        approvals,
        request={"value": 1},
    )

    with pytest.raises(ApprovalPolicyViolation, match="not verifiable: signature_mismatch"):
        await approvals.resolve(
            approval.request.request_id,
            approved=True,
            actor="alice",
            assurance="webauthn",
            evidence_id="assertion-webauthn",
            evidence_signature=_mint(
                approval, principal="alice", assurance="webauthn", material="another-deployment-key"
            ),
        )


@pytest.mark.asyncio
async def test_evidence_minted_for_another_principal_cannot_be_used() -> None:
    """Wrong actor, concretely: the assertion names alice, the resolver claims bob."""

    approvals = InMemoryApprovalStore()
    approval = await _park(
        _service(
            approvals=approvals,
            events=InMemoryEventStore(),
            verdict=_verdict(required_assurance="webauthn"),
        ),
        approvals,
        request={"value": 1},
    )

    with pytest.raises(ApprovalPolicyViolation, match="not verifiable: signature_mismatch"):
        await approvals.resolve(
            approval.request.request_id,
            approved=True,
            actor="bob",
            assurance="webauthn",
            evidence_id="assertion-webauthn",
            evidence_signature=_mint(
                approval, principal="alice", assurance="webauthn", material=_SECRET
            ),
        )


@pytest.mark.asyncio
async def test_evidence_minted_for_another_payload_digest_cannot_be_used() -> None:
    """The replay half: the principal is right, but the assertion was signed over
    a different request digest, so it does not authorize this one."""

    approvals = InMemoryApprovalStore()
    approval = await _park(
        _service(
            approvals=approvals,
            events=InMemoryEventStore(),
            verdict=_verdict(required_assurance="webauthn"),
        ),
        approvals,
        request={"value": 1},
    )
    foreign = approval.model_copy(
        update={"request_digest": approval_request_digest({"value": 999})}
    )

    with pytest.raises(ApprovalPolicyViolation, match="not verifiable: signature_mismatch"):
        await approvals.resolve(
            approval.request.request_id,
            approved=True,
            actor="alice",
            assurance="webauthn",
            evidence_id="assertion-webauthn",
            evidence_signature=_mint(
                foreign, principal="alice", assurance="webauthn", material=_SECRET
            ),
        )


@pytest.mark.asyncio
async def test_the_requester_cannot_approve_its_own_effect() -> None:
    """Separation of duties at the door: node-run-1 asked, so node-run-1 cannot
    answer — an agent settling its own approval gate is not a human decision."""

    approvals = InMemoryApprovalStore()
    approval = await _park(
        _service(approvals=approvals, events=InMemoryEventStore(), verdict=_verdict()),
        approvals,
        request={"value": 1},
    )

    with pytest.raises(ApprovalPolicyViolation, match="separation of duties"):
        await approvals.resolve(approval.request.request_id, approved=True, actor="node-run-1")


@pytest.mark.asyncio
async def test_a_verified_step_up_decision_settles_and_persists() -> None:
    """Positive control: the door is not simply refusing everything."""

    approvals = InMemoryApprovalStore()
    approval = await _park(
        _service(
            approvals=approvals,
            events=InMemoryEventStore(),
            verdict=_verdict(required_assurance="webauthn"),
        ),
        approvals,
        request={"value": 1},
    )

    resolved = await _settle_step_up(approvals, approval)

    assert resolved.status is ApprovalStatus.APPROVED
    assert resolved.assurance == "webauthn"
    assert resolved.evidence_id == "assertion-webauthn"
    assert (
        approval_policy_violation(
            resolved, request_digest=approval.request_digest, invoking_actor="agent-1"
        )
        is None
    )
    # The claim round-trips through the store, and a readback is a copy.
    reloaded = await approvals.get(approval.request.request_id)
    assert reloaded is not None
    assert reloaded.assurance == "webauthn"
    assert reloaded.evidence_signature == resolved.evidence_signature


# --------------------------------------------------------------------------
# AC-1 / AC-2 / AC-4: the resume gate in front of the provider
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_exact_payload_with_step_up_assurance_releases_the_effect() -> None:
    approvals = InMemoryApprovalStore()
    events = InMemoryEventStore()
    calls: list[Any] = []
    service = _service(
        approvals=approvals,
        events=events,
        verdict=_verdict(required_assurance="webauthn", require_distinct_approver=True),
    )
    approval = await _park(service, approvals, request={"value": 1})
    await _settle_step_up(approvals, approval)

    invocation = await _resume(service, request={"value": 1}, calls=calls)

    assert invocation is not None
    assert calls == [{"value": 1}]
    satisfied = [
        event
        for event in await events.list_stream("workspace:ws-1")
        if event.type == "capability.invocation.approval_satisfied"
    ]
    assert len(satisfied) == 1
    # The audit record states the floor and the level that cleared it.
    assert satisfied[0].payload["required_assurance"] == "webauthn"
    assert satisfied[0].payload["assurance"] == "webauthn"
    assert satisfied[0].payload["evidence_id"] == "assertion-webauthn"


@pytest.mark.asyncio
async def test_a_changed_payload_cannot_be_approved_by_the_parked_decision() -> None:
    """The digest the human signed is the digest the effect must have."""

    approvals = InMemoryApprovalStore()
    calls: list[Any] = []
    service = _service(
        approvals=approvals,
        events=InMemoryEventStore(),
        verdict=_verdict(required_assurance="webauthn"),
    )
    approval = await _park(service, approvals, request={"value": 1})
    await _settle_step_up(approvals, approval)

    with pytest.raises(InvocationDenied, match="does not match the current request"):
        await _resume(service, request={"value": 2}, calls=calls)

    assert calls == []


@pytest.mark.asyncio
async def test_a_raised_policy_floor_binds_the_next_spend() -> None:
    """Insufficient assurance cannot approve, even for a decision that was valid
    when it was made: the gate judges the stricter of the recorded floor and the
    live one, so tightening a policy is not defeated by an older row."""

    approvals = InMemoryApprovalStore()
    events = InMemoryEventStore()
    admitted = _service(
        approvals=approvals,
        events=events,
        verdict=_verdict(required_assurance="mfa"),
    )
    approval = await _park(admitted, approvals, request={"value": 1})
    await _settle_step_up(approvals, approval, assurance="mfa")

    # The same policy still honors it: an mfa decision clears an mfa floor.
    calls: list[Any] = []
    assert (await _resume(admitted, request={"value": 1}, calls=calls)) is not None
    assert calls == [{"value": 1}]

    # A floor raised to presence afterwards is not satisfied by that row.
    stepped_up = _service(
        approvals=approvals,
        events=events,
        verdict=_verdict(required_assurance="webauthn"),
    )
    refused: list[Any] = []
    with pytest.raises(InvocationDenied, match="carries 'mfa' assurance where policy requires"):
        await _resume(stepped_up, request={"value": 1}, calls=refused)
    assert refused == []


@pytest.mark.asyncio
async def test_a_raised_distinct_approver_demand_binds_the_next_spend() -> None:
    """Separation of duties, raised-demand half: a distinct-approver demand the
    policy starts making after a decision was admitted binds the next spend of
    that decision, exactly as a raised assurance floor does — an approval
    admitted under a laxer policy must not survive a stricter one. The live
    verdict's demand reaches the spend gate, not just the admission path."""

    approvals = InMemoryApprovalStore()
    events = InMemoryEventStore()
    calls: list[Any] = []
    admitted = _service(approvals=approvals, events=events, verdict=_verdict())
    approval = await _park(admitted, approvals, request={"value": 1})
    await approvals.resolve(approval.request.request_id, approved=True, actor="alice")

    # The same lax policy still honors it: neither side demanded a distinct
    # approver, so any attributed executor releases the effect.
    assert (await _resume(admitted, request={"value": 1}, calls=calls)) is not None
    assert calls == [{"value": 1}]

    # A demand raised afterwards binds the next spend: the approver can no
    # longer double as the executor, though a genuinely distinct one still can.
    tightened = _service(
        approvals=approvals,
        events=events,
        verdict=_verdict(require_distinct_approver=True),
    )
    refused: list[Any] = []
    with pytest.raises(InvocationDenied, match="distinct approver is required"):
        await _resume(tightened, request={"value": 1}, calls=refused, actor_id="alice")
    assert refused == []

    released: list[Any] = []
    invocation = await _resume(tightened, request={"value": 1}, calls=released, actor_id="agent-2")
    assert invocation is not None
    assert released == [{"value": 1}]


@pytest.mark.asyncio
async def test_an_elapsed_decision_window_cannot_release_the_effect() -> None:
    """Freshness is checked at spend time: outside its window a decision is no
    longer anybody's authorization, however well it was signed."""

    approvals = InMemoryApprovalStore()
    calls: list[Any] = []
    service = _service(
        approvals=approvals,
        events=InMemoryEventStore(),
        # A zero-length window: the decision is stale the instant it is recorded.
        verdict=_verdict(required_assurance="webauthn", approval_window_seconds=0),
    )
    approval = await _park(service, approvals, request={"value": 1})
    await _settle_step_up(approvals, approval)

    with pytest.raises(InvocationDenied, match="has passed its decision window"):
        await _resume(service, request={"value": 1}, calls=calls)

    assert calls == []


@pytest.mark.asyncio
async def test_a_late_answer_is_measured_from_the_answer_not_the_ask() -> None:
    """Freshness is a property of the decision, so its clock starts when the
    decision was made: an approval answered after its admission window still
    authorizes, for exactly the window policy set — not forever."""

    approvals = InMemoryApprovalStore()
    admitted = datetime.now(UTC) - timedelta(hours=30)
    stale_ask = _record(
        created_at=admitted,
        expires_at=admitted + timedelta(hours=24),
    )
    await approvals.create(stale_ask)

    resolved = await approvals.resolve(stale_ask.request.request_id, approved=True, actor="alice")

    assert resolved.expires_at is not None
    assert resolved.resolved_at is not None
    assert resolved.expires_at > resolved.resolved_at
    assert approval_policy_violation(resolved, request_digest=resolved.request_digest) is None
    # The window is the recorded length, re-based on the answer: 24h from the
    # decision, not 24h from an ask the human answered 30 hours ago.
    assert resolved.expires_at - resolved.resolved_at == timedelta(hours=24)


@pytest.mark.asyncio
async def test_a_shortened_window_survives_the_decision() -> None:
    """A policy that asked for ten minutes is not quietly upgraded to a day when
    the human finally answers."""

    approvals = InMemoryApprovalStore()
    admitted = datetime.now(UTC) - timedelta(minutes=5)
    await approvals.create(
        _record(
            created_at=admitted,
            expires_at=admitted + timedelta(seconds=600),
            required_assurance="",
        )
    )
    pending = await approvals.find_effect(
        run_id="run-1",
        node_run_id="node-run-1",
        binding_id="binding-1",
        effect_key="write:1",
    )
    assert pending is not None

    resolved = await approvals.resolve(pending.request.request_id, approved=True, actor="alice")

    assert resolved.expires_at is not None and resolved.resolved_at is not None
    assert resolved.expires_at - resolved.resolved_at == timedelta(seconds=600)


def test_a_recorded_window_is_clamped_not_ignored() -> None:
    """An admission that wrote a year-long deadline keeps a week at most."""

    inflated = _record(
        created_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(days=400),
    )

    assert inflated.decision_window == MAX_APPROVAL_DECISION_WINDOW


@pytest.mark.asyncio
async def test_a_revoked_approval_cannot_release_the_effect() -> None:
    """Withdrawal wins over settlement, and revoking does not erase who decided."""

    approvals = InMemoryApprovalStore()
    calls: list[Any] = []
    service = _service(
        approvals=approvals,
        events=InMemoryEventStore(),
        verdict=_verdict(required_assurance="webauthn"),
    )
    approval = await _park(service, approvals, request={"value": 1})
    await _settle_step_up(approvals, approval)

    revoked = await approvals.revoke(approval.request.request_id, actor="alice")
    assert revoked.revoked_by == "alice"
    assert revoked.actor == "alice"
    assert revoked.status is ApprovalStatus.APPROVED

    with pytest.raises(InvocationDenied, match="was revoked by 'alice'"):
        await _resume(service, request={"value": 1}, calls=calls)

    assert calls == []
    # Idempotent: a second withdrawal moves neither the clock nor the attribution.
    again = await approvals.revoke(approval.request.request_id, actor="operator-2")
    assert again.revoked_by == "alice"
    assert again.revoked_at == revoked.revoked_at


@pytest.mark.asyncio
async def test_revoking_a_pending_request_withdraws_it_without_settling_it() -> None:
    """Revocation is not a hidden approve: the decision fields stay empty."""

    approvals = InMemoryApprovalStore()
    approval = await _park(
        _service(approvals=approvals, events=InMemoryEventStore(), verdict=_verdict()),
        approvals,
        request={"value": 1},
    )

    revoked = await approvals.revoke(approval.request.request_id, actor="operator-1")

    assert revoked.status is ApprovalStatus.PENDING
    assert revoked.actor == "" and revoked.resolved_at is None
    assert revoked.revoked_by == "operator-1"
    # A withdrawn request still cannot be answered afterwards by the gate.
    assert (
        approval_policy_violation(
            revoked.model_copy(
                update={
                    "status": ApprovalStatus.APPROVED,
                    "actor": "alice",
                    "resolved_at": datetime.now(UTC),
                }
            ),
            request_digest=revoked.request_digest,
        )
        == "was revoked by 'operator-1'"
    )


@pytest.mark.asyncio
async def test_a_revocation_names_a_principal_or_does_not_happen() -> None:
    approvals = InMemoryApprovalStore()
    approval = await _park(
        _service(approvals=approvals, events=InMemoryEventStore(), verdict=_verdict()),
        approvals,
        request={"value": 1},
    )

    for blank in ("", "   ", "\t"):
        with pytest.raises(ValueError, match="non-empty verified principal"):
            await approvals.revoke(approval.request.request_id, actor=blank)
    with pytest.raises(KeyError):
        await approvals.revoke("never-issued", actor="operator-1")


@pytest.mark.asyncio
async def test_the_executing_principal_cannot_approve_when_policy_says_otherwise() -> None:
    """Separation of duties, spend-side half: when policy demands a distinct
    approver, the principal running the effect cannot be the one that approved it.
    The same decision releases the effect for a different executor."""

    approvals = InMemoryApprovalStore()
    events = InMemoryEventStore()
    calls: list[Any] = []
    service = _service(
        approvals=approvals,
        events=events,
        verdict=_verdict(require_distinct_approver=True),
    )
    approval = await _park(service, approvals, request={"value": 1})
    await approvals.resolve(approval.request.request_id, approved=True, actor="alice")

    with pytest.raises(InvocationDenied, match="distinct approver is required"):
        await _resume(service, request={"value": 1}, calls=calls, actor_id="alice")
    assert calls == []

    invocation = await _resume(service, request={"value": 1}, calls=calls, actor_id="agent-1")
    assert invocation is not None
    assert calls == [{"value": 1}]


@pytest.mark.asyncio
async def test_a_parked_approval_is_not_a_decision() -> None:
    """Nothing was signed, so nothing is spent: the wait is re-parked for the
    same request id rather than released or duplicated."""

    approvals = InMemoryApprovalStore()
    calls: list[Any] = []
    service = _service(
        approvals=approvals,
        events=InMemoryEventStore(),
        verdict=_verdict(required_assurance="webauthn"),
    )
    approval = await _park(service, approvals, request={"value": 1})

    with pytest.raises(InvocationApprovalPending) as again:
        await _resume(service, request={"value": 1}, calls=calls)

    assert again.value.request_id == approval.request.request_id
    assert calls == []


def test_an_unbound_or_mismatched_digest_authorizes_nothing() -> None:
    """No digest to compare is not a match: the gate refuses both an empty live
    digest and one that simply belongs to another effect."""

    approval = _record(
        status=ApprovalStatus.APPROVED,
        actor="alice",
        resolved_at=datetime.now(UTC),
    )

    assert approval_policy_violation(approval, request_digest="") == (
        "does not match the current request"
    )
    assert approval_policy_violation(approval, request_digest="other-digest") == (
        "does not match the current request"
    )


def test_a_naive_expiry_is_read_as_utc_not_as_forever() -> None:
    """A legacy row whose offset was lost still expires, and the check does not
    raise on the naive/aware comparison."""

    expired = _record(
        status=ApprovalStatus.APPROVED,
        actor="alice",
        resolved_at=datetime(2020, 1, 1, tzinfo=UTC),
        expires_at=datetime(2020, 1, 1),
    )

    assert approval_policy_violation(expired, request_digest=expired.request_digest) == (
        "has passed its decision window"
    )


def test_an_aging_approval_default_expires_without_being_told_to() -> None:
    """A record admitted with no explicit deadline is not immortal: the canonical
    window is measured from admission (#329's durable-storage warning)."""

    old = _record(
        created_at=datetime.now(UTC) - APPROVAL_DECISION_WINDOW - timedelta(minutes=1),
        status=ApprovalStatus.APPROVED,
        actor="alice",
        resolved_at=datetime.now(UTC) - APPROVAL_DECISION_WINDOW,
    )
    recent = _record(
        created_at=datetime.now(UTC) - timedelta(minutes=5),
        status=ApprovalStatus.APPROVED,
        actor="alice",
        resolved_at=datetime.now(UTC) - timedelta(minutes=5),
    )

    assert approval_policy_violation(old, request_digest=old.request_digest) == (
        "has passed its decision window"
    )
    assert approval_policy_violation(recent, request_digest=recent.request_digest) is None


# --------------------------------------------------------------------------
# AC-1 / AC-3 / AC-4: a distinct-approver demand survives an unknown executor
# --------------------------------------------------------------------------


@pytest.mark.parametrize("unattributed", ["", "   ", "\t"])
def test_a_distinct_approver_demand_is_not_satisfied_by_an_unknown_executor(
    unattributed: str,
) -> None:
    """Separation of duties is unprovable without a named executor (#2712 AC-3).

    ``invoking_actor`` defaults to ``""``, and the check that consumed it compared
    ``approver == invoking_actor.strip()`` — so an empty actor matched nothing and
    the demand silently vanished for exactly the callers that never stated who was
    executing. A policy demand cannot be discharged by declining to say who the
    executor was: an unknown is a refusal, not a pass.
    """

    approval = _record(
        status=ApprovalStatus.APPROVED,
        actor="alice",
        resolved_at=datetime.now(UTC),
        require_distinct_approver=True,
    )

    assert approval_policy_violation(
        approval,
        request_digest=approval.request_digest,
        invoking_actor=unattributed,
    ) == (
        "requires a distinct approver but the effect was invoked with no attributable "
        "executing principal (separation of duties is unproven)"
    )
    # The refusal is about attribution, not about this row being unsound: named
    # and distinct still releases, and the approver named still refuses.
    assert (
        approval_policy_violation(
            approval, request_digest=approval.request_digest, invoking_actor="agent-1"
        )
        is None
    )
    assert approval_policy_violation(
        approval, request_digest=approval.request_digest, invoking_actor="alice"
    ) == ("was decided by the executing principal 'alice' (a distinct approver is required)")


@pytest.mark.asyncio
async def test_a_resume_that_names_no_principal_denies_a_distinct_approver_effect() -> None:
    """The bypass closed at the production seam, not only in the helper.

    ``CanvasExporter.export_canvas`` and the self-repair ``infra_action`` seam
    reach ``invoke`` without an ``actor_id``. Their policy can demand a distinct
    approver, and the effect used to be released on that silence — the caller
    withholds one string and the control is gone. Denied here also means no
    provider call, so a refusal cannot half-execute.
    """

    approvals = InMemoryApprovalStore()
    calls: list[Any] = []
    service = _service(
        approvals=approvals,
        events=InMemoryEventStore(),
        verdict=_verdict(require_distinct_approver=True),
    )
    approval = await _park(service, approvals, request={"value": 1})
    await approvals.resolve(approval.request.request_id, approved=True, actor="alice")

    with pytest.raises(InvocationDenied, match="no attributable executing principal"):
        await _resume(service, request={"value": 1}, calls=calls, actor_id="")
    assert calls == []


@pytest.mark.asyncio
async def test_an_unattributed_resume_still_releases_where_no_distinct_approver_is_demanded() -> (
    None
):
    """Positive control: the refusal is scoped to the demand, not a blanket veto.

    A caller with no principal is normal for an autonomous effect whose policy
    asked only for a human decision. Refusing those too would have traded a
    fail-open for an availability outage, which is not what AC-3 asks for.
    """

    approvals = InMemoryApprovalStore()
    calls: list[Any] = []
    service = _service(
        approvals=approvals,
        events=InMemoryEventStore(),
        verdict=_verdict(required_assurance="webauthn"),
    )
    approval = await _park(service, approvals, request={"value": 1})
    await _settle_step_up(approvals, approval)

    invocation = await _resume(service, request={"value": 1}, calls=calls, actor_id="")

    assert invocation is not None
    assert calls == [{"value": 1}]
