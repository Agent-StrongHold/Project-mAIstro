from __future__ import annotations

import asyncio
from dataclasses import FrozenInstanceError, dataclass
from datetime import UTC, datetime
from typing import Any

import pytest

from maistro.capabilities.approval_store import (
    DurableApproval,
    InMemoryApprovalStore,
    approval_request_digest,
)
from maistro.capabilities.binding import Binding
from maistro.capabilities.governed_invocation import (
    GovernedInvocationExecutionService,
    InvocationApprovalPending,
    InvocationApprovalRequired,
    InvocationDenied,
    InvocationPolicyContext,
)
from maistro.capabilities.invocation import (
    InMemoryInvocationStore,
    InvocationExecutionService,
    InvocationStatus,
    ReconciliationDisposition,
)
from maistro.capabilities.providers.extension_attribution import ExtensionAttribution
from maistro.capabilities.slots.approval import ApprovalRequest
from maistro.events.envelope import InMemoryEventStore
from maistro.policy.types import Decision, PolicyVerdict


@dataclass(frozen=True)
class _Provider:
    name: str = "provider-a"
    slot: str = "external_write"
    trust_tier: str = "trusted"


def _binding() -> Binding:
    return Binding(
        binding_id="binding-1",
        workspace_id="ws-1",
        project_id="project-1",
        node_id="node-1",
        capability="external_write",
        policy_refs=("policy-1",),
    )


async def _resolver(_binding: Binding) -> _Provider:
    return _Provider()


async def _executor(_provider: _Provider, request: Any) -> dict[str, Any]:
    return {"committed": request}


@pytest.mark.asyncio
async def test_denied_policy_records_event_and_never_calls_provider() -> None:
    invocation_store = InMemoryInvocationStore()
    event_store = InMemoryEventStore()
    called = False

    async def policy(
        _binding: Binding,
        _request: Any,
        _context: InvocationPolicyContext,
    ) -> PolicyVerdict:
        return PolicyVerdict(Decision.DENY, reason="scope denied", rule="workspace-write")

    async def executor(_provider: _Provider, _request: Any) -> None:
        nonlocal called
        called = True

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=invocation_store),
        event_store=event_store,
        policy_evaluator=policy,
    )

    with pytest.raises(InvocationDenied, match="scope denied"):
        await service.invoke(
            binding=_binding(),
            run_id="run-1",
            node_run_id="node-run-1",
            attempt_id="attempt-1",
            effect_key="write:1",
            request={"value": 1},
            resolver=_resolver,
            executor=executor,
        )

    assert called is False
    events = await event_store.list_stream("workspace:ws-1")
    assert len(events) == 1
    assert events[0].type == "capability.invocation.policy_decision"
    assert events[0].payload["decision"] == "deny"
    assert events[0].attempt_id == "attempt-1"


@pytest.mark.asyncio
async def test_policy_dependency_outage_fails_closed_and_is_audited() -> None:
    """A raised policy dependency denies, is audited, and admits nothing (#846).

    An unavailable policy authority is an outage, not an authorization. The
    governed seam must neither fall through to a provider call nor leak a
    permissive (AllowAllGate-shaped) default — and the refusal must still be
    recorded through the same audit stream.
    """

    invocation_store = InMemoryInvocationStore()
    event_store = InMemoryEventStore()
    resolved = False
    executed = False

    async def policy(
        _binding: Binding,
        _request: Any,
        _context: InvocationPolicyContext,
    ) -> PolicyVerdict:
        raise RuntimeError("policy store unreachable")

    async def resolver(_binding: Binding) -> _Provider:
        nonlocal resolved
        resolved = True
        return _Provider()

    async def executor(_provider: _Provider, _request: Any) -> None:
        nonlocal executed
        executed = True

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=invocation_store),
        event_store=event_store,
        policy_evaluator=policy,
    )

    with pytest.raises(InvocationDenied, match="policy unavailable"):
        await service.invoke(
            binding=_binding(),
            run_id="run-outage",
            node_run_id="node-run-outage",
            attempt_id="attempt-outage",
            effect_key="write:outage",
            request={"value": 1},
            resolver=resolver,
            executor=executor,
        )

    # No provider selection and no provider call: the outage removed authority.
    assert resolved is False
    assert executed is False
    events = await event_store.list_stream("workspace:ws-1")
    assert events and events[-1].type == "capability.invocation.policy_decision"
    assert events[-1].payload["decision"] == "deny"
    assert events[-1].payload["rule"] == "invocation.fail-closed"
    assert events[-1].attempt_id == "attempt-outage"


@pytest.mark.asyncio
async def test_approval_policy_blocks_before_provider_execution() -> None:
    event_store = InMemoryEventStore()

    async def policy(
        _binding: Binding,
        _request: Any,
        _context: InvocationPolicyContext,
    ) -> PolicyVerdict:
        return PolicyVerdict(
            Decision.REQUIRE_APPROVAL,
            reason="human approval required",
            rule="irreversible-write",
        )

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=event_store,
        policy_evaluator=policy,
    )

    with pytest.raises(InvocationApprovalRequired, match="human approval required"):
        await service.invoke(
            binding=_binding(),
            run_id="run-1",
            node_run_id="node-run-1",
            attempt_id="attempt-1",
            effect_key="write:2",
            request={"value": 2},
            resolver=_resolver,
            executor=_executor,
        )

    events = await event_store.list_stream("workspace:ws-1")
    assert events[0].payload["decision"] == "require_approval"


@pytest.mark.asyncio
async def test_allowed_invocation_emits_causal_completion_event_and_policy_context() -> None:
    event_store = InMemoryEventStore()
    seen_context: InvocationPolicyContext | None = None

    async def policy(
        _binding: Binding,
        _request: Any,
        context: InvocationPolicyContext,
    ) -> PolicyVerdict:
        nonlocal seen_context
        seen_context = context
        return PolicyVerdict(Decision.ALLOW, reason="within scope", rule="workspace-write")

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=event_store,
        policy_evaluator=policy,
    )

    invocation = await service.invoke(
        binding=_binding(),
        run_id="run-1",
        node_run_id="node-run-1",
        attempt_id="attempt-1",
        effect_key="write:3",
        request={"value": 3},
        resolver=_resolver,
        executor=_executor,
    )

    assert seen_context == InvocationPolicyContext(
        run_id="run-1",
        node_run_id="node-run-1",
        attempt_id="attempt-1",
        effect_key="write:3",
    )
    events = await event_store.list_stream("workspace:ws-1")
    assert [event.type for event in events] == [
        "capability.invocation.policy_decision",
        "capability.invocation.completed",
    ]
    assert events[1].causation_id == events[0].event_id
    assert events[1].invocation_id == invocation.invocation_id
    assert events[1].payload["provider_name"] == "provider-a"


@pytest.mark.asyncio
async def test_provider_exception_emits_causal_unknown_outcome_event() -> None:
    event_store = InMemoryEventStore()

    async def policy(
        _binding: Binding,
        _request: Any,
        _context: InvocationPolicyContext,
    ) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="within scope", rule="workspace-write")

    async def failing_executor(_provider: _Provider, _request: Any) -> None:
        raise RuntimeError("provider response lost")

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=event_store,
        policy_evaluator=policy,
    )

    with pytest.raises(RuntimeError, match="provider response lost"):
        await service.invoke(
            binding=_binding(),
            run_id="run-1",
            node_run_id="node-run-1",
            attempt_id="attempt-1",
            effect_key="write:unknown",
            request={"value": 4},
            resolver=_resolver,
            executor=failing_executor,
        )

    events = await event_store.list_stream("workspace:ws-1")
    assert [event.type for event in events] == [
        "capability.invocation.policy_decision",
        "capability.invocation.unknown",
    ]
    assert events[1].causation_id == events[0].event_id
    assert events[1].invocation_id
    assert events[1].payload["provider_name"] == "provider-a"
    assert events[1].payload["status"] == "unknown"
    assert events[1].payload["error"] == "provider response lost"


@pytest.mark.asyncio
async def test_provider_cancellation_emits_causal_unknown_outcome_event() -> None:
    event_store = InMemoryEventStore()

    async def policy(
        _binding: Binding,
        _request: Any,
        _context: InvocationPolicyContext,
    ) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="within scope", rule="workspace-write")

    async def cancelled_executor(_provider: _Provider, _request: Any) -> None:
        raise asyncio.CancelledError

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=event_store,
        policy_evaluator=policy,
    )

    with pytest.raises(asyncio.CancelledError):
        await service.invoke(
            binding=_binding(),
            run_id="run-1",
            node_run_id="node-run-1",
            attempt_id="attempt-1",
            effect_key="write:cancelled",
            request={"value": 4},
            resolver=_resolver,
            executor=cancelled_executor,
        )

    events = await event_store.list_stream("workspace:ws-1")
    assert [event.type for event in events] == [
        "capability.invocation.policy_decision",
        "capability.invocation.unknown",
    ]
    assert events[1].causation_id == events[0].event_id
    assert events[1].invocation_id
    assert events[1].payload["provider_name"] == "provider-a"
    assert events[1].payload["status"] == "unknown"
    assert (
        events[1].payload["error"] == "provider invocation cancelled with unknown external outcome"
    )


@pytest.mark.asyncio
async def test_deduplicated_completed_effect_emits_one_completion_event() -> None:
    event_store = InMemoryEventStore()
    provider_calls = 0

    async def policy(
        _binding: Binding,
        _request: Any,
        _context: InvocationPolicyContext,
    ) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="within scope", rule="workspace-write")

    async def executor(_provider: _Provider, request: Any) -> dict[str, Any]:
        nonlocal provider_calls
        provider_calls += 1
        return {"committed": request}

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=event_store,
        policy_evaluator=policy,
    )

    first = await service.invoke(
        binding=_binding(),
        run_id="run-1",
        node_run_id="node-run-1",
        attempt_id="attempt-1",
        effect_key="write:dedupe",
        request={"value": 5},
        resolver=_resolver,
        executor=executor,
    )
    second = await service.invoke(
        binding=_binding(),
        run_id="run-1",
        node_run_id="node-run-1",
        attempt_id="attempt-2",
        effect_key="write:dedupe",
        request={"value": 5},
        resolver=_resolver,
        executor=executor,
    )

    assert second.invocation_id == first.invocation_id
    assert provider_calls == 1
    events = await event_store.list_stream("workspace:ws-1")
    completion_events = [
        event for event in events if event.type == "capability.invocation.completed"
    ]
    assert len(completion_events) == 1
    assert completion_events[0].invocation_id == first.invocation_id


class _PlainStrEnum(str):
    """Plain str equal to a StrEnum member without sharing object identity."""

    @property
    def value(self) -> str:
        return str(self)


def _valid_attribution_payload() -> dict[str, str]:
    return ExtensionAttribution(
        extension_id="ext.demo",
        version="1.2.3",
        publisher="acme",
        package_sha256="a" * 64,
        manifest_sha256="b" * 64,
    ).to_payload()


@pytest.mark.asyncio
async def test_extension_provenance_attaches_valid_and_fails_soft_on_malformed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def allow(_b: Binding, _r: Any, _c: InvocationPolicyContext) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="ok", rule="r")

    # Valid extension attribution rides into terminal event provenance
    valid_events = InMemoryEventStore()
    valid_service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=valid_events,
        policy_evaluator=allow,
    )
    valid_binding = Binding(
        binding_id="b-ext-ok",
        workspace_id="ws-1",
        project_id="project-1",
        node_id="node-1",
        capability="external_write",
        config={"extension_attribution": _valid_attribution_payload()},
    )
    await valid_service.invoke(
        binding=valid_binding,
        run_id="run-ext",
        node_run_id="nr-ext",
        attempt_id="att-ext",
        effect_key="ext:ok",
        request={"x": 1},
        resolver=_resolver,
        executor=_executor,
    )
    terminal = (await valid_events.list_stream("workspace:ws-1"))[-1]
    assert terminal.provenance["extension"]["extension_id"] == "ext.demo"

    # Malformed attribution omits provenance with warning rather than failing invocation
    bad_events = InMemoryEventStore()
    bad_service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=bad_events,
        policy_evaluator=allow,
    )
    bad_binding = Binding(
        binding_id="b-ext-bad",
        workspace_id="ws-1",
        project_id="project-1",
        node_id="node-1",
        capability="external_write",
        config={"extension_attribution": {"format": "wrong"}},
    )
    with caplog.at_level("WARNING"):
        await bad_service.invoke(
            binding=bad_binding,
            run_id="run-bad",
            node_run_id="nr-bad",
            attempt_id="att-bad",
            effect_key="ext:bad",
            request={"x": 2},
            resolver=_resolver,
            executor=_executor,
        )
    bad_terminal = (await bad_events.list_stream("workspace:ws-1"))[-1]
    assert bad_terminal.provenance == {}
    assert "malformed extension attribution" in caplog.text


@pytest.mark.asyncio
async def test_durable_approval_lifecycle_digest_statuses_and_reevaluation() -> None:
    approvals = InMemoryApprovalStore()
    events = InMemoryEventStore()
    seen_contexts: list[InvocationPolicyContext] = []
    next_approved_verdict: list[PolicyVerdict] = [
        PolicyVerdict(Decision.ALLOW, reason="approved ok", rule="r")
    ]

    async def policy(_b: Binding, _r: Any, ctx: InvocationPolicyContext) -> PolicyVerdict:
        seen_contexts.append(ctx)
        if ctx.approved:
            return next_approved_verdict[0]
        return PolicyVerdict(Decision.REQUIRE_APPROVAL, reason="", rule="gate")

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
        event_store=events,
        policy_evaluator=policy,
        approval_store=approvals,
    )

    # First call creates pending approval with fallback message and effect_scope=node_run_id
    with pytest.raises(
        InvocationApprovalPending, match="capability invocation requires approval"
    ) as exc_info:
        await service.invoke(
            binding=_binding(),
            run_id="run-ap",
            node_run_id="nr-ap",
            attempt_id="att-1",
            effect_key="write:ap",
            request={"payload": "v1"},
            resolver=_resolver,
            executor=_executor,
        )
    req_id = exc_info.value.request_id
    stored = await approvals.find_effect(
        run_id="run-ap", node_run_id="nr-ap", binding_id="binding-1", effect_key="write:ap"
    )
    assert stored is not None
    assert stored.effect_scope == "nr-ap"

    # Second call while still PENDING reuses existing approval and emits fallback reason
    with pytest.raises(
        InvocationApprovalPending, match="capability invocation requires approval"
    ) as pending_again:
        await service.invoke(
            binding=_binding(),
            run_id="run-ap",
            node_run_id="nr-ap",
            attempt_id="att-2",
            effect_key="write:ap",
            request={"payload": "v1"},
            resolver=_resolver,
            executor=_executor,
        )
    assert pending_again.value.request_id == req_id

    # Digest mismatch both strictly less and strictly greater than stored digest are denied
    stored_digest = stored.request_digest
    lower_req = next(
        {"payload": f"probe-{i}"}
        for i in range(200)
        if approval_request_digest({"payload": f"probe-{i}"}) < stored_digest
    )
    higher_req = next(
        {"payload": f"probe-{i}"}
        for i in range(200)
        if approval_request_digest({"payload": f"probe-{i}"}) > stored_digest
    )
    for tampered_req in (lower_req, higher_req):
        with pytest.raises(InvocationDenied, match="does not match the current request"):
            await service.invoke(
                binding=_binding(),
                run_id="run-ap",
                node_run_id="nr-ap",
                attempt_id="att-tamper",
                effect_key="write:ap",
                request=tampered_req,
                resolver=_resolver,
                executor=_executor,
            )

    # Approve and verify re-evaluation passes approved=True and denies when re-eval != ALLOW
    await approvals.resolve(req_id, approved=True, actor="reviewer-1")

    # Re-eval returns DENY with empty reason -> fallback denial message
    next_approved_verdict[0] = PolicyVerdict(Decision.DENY, reason="", rule="changed")
    with pytest.raises(
        InvocationDenied, match="approved capability invocation was not accepted by policy"
    ):
        await service.invoke(
            binding=_binding(),
            run_id="run-ap",
            node_run_id="nr-ap",
            attempt_id="att-3",
            effect_key="write:ap",
            request={"payload": "v1"},
            resolver=_resolver,
            executor=_executor,
        )
    assert seen_contexts[-1].approved is True

    # Re-eval returns non-Decision str sorting < "allow" and plain str "allow" -> denied
    for weird in (_PlainStrEnum("0_below_allow"), _PlainStrEnum("allow")):
        next_approved_verdict[0] = PolicyVerdict(
            weird,  # type: ignore[arg-type]
            reason="non-enum",
            rule="strict",
        )
        with pytest.raises(InvocationDenied, match="non-enum"):
            await service.invoke(
                binding=_binding(),
                run_id="run-ap",
                node_run_id="nr-ap",
                attempt_id="att-weird",
                effect_key="write:ap",
                request={"payload": "v1"},
                resolver=_resolver,
                executor=_executor,
            )

    # Re-eval returns Decision.ALLOW -> satisfies approval and invokes provider
    next_approved_verdict[0] = PolicyVerdict(Decision.ALLOW, reason="ok", rule="r")
    inv = await service.invoke(
        binding=_binding(),
        run_id="run-ap",
        node_run_id="nr-ap",
        attempt_id="att-4",
        effect_key="write:ap",
        request={"payload": "v1"},
        resolver=_resolver,
        executor=_executor,
    )
    assert inv.status is InvocationStatus.COMPLETED
    ev_types = [e.type for e in await events.list_stream("workspace:ws-1")]
    assert "capability.invocation.approval_satisfied" in ev_types

    # Denied durable approval raises InvocationDenied
    with pytest.raises(InvocationApprovalPending) as deny_exc:
        await service.invoke(
            binding=_binding(),
            run_id="run-deny",
            node_run_id="nr-deny",
            attempt_id="att-d1",
            effect_key="write:deny",
            request={"payload": "d"},
            resolver=_resolver,
            executor=_executor,
        )
    await approvals.resolve(deny_exc.value.request_id, approved=False, actor="reviewer-1")
    with pytest.raises(InvocationDenied, match="was denied"):
        await service.invoke(
            binding=_binding(),
            run_id="run-deny",
            node_run_id="nr-deny",
            attempt_id="att-d2",
            effect_key="write:deny",
            request={"payload": "d"},
            resolver=_resolver,
            executor=_executor,
        )

    # Direct _enforce_approval(existing=None) looks up stored approval and handles it
    policy_ev = (await events.list_stream("workspace:ws-1"))[0]
    with pytest.raises(InvocationDenied, match="was denied"):
        await service._enforce_approval(
            binding=_binding(),
            run_id="run-deny",
            node_run_id="nr-deny",
            attempt_id="att-d3",
            effect_key="write:deny",
            request={"payload": "d"},
            verdict=PolicyVerdict(Decision.REQUIRE_APPROVAL, reason="r", rule="g"),
            policy_event=policy_ev,
            actor_id="",
            existing=None,
        )


@pytest.mark.asyncio
async def test_governed_invocation_identity_checks_reconciliation_and_kwonly_contracts() -> None:
    # Frozen dataclass and approved=False default
    ctx = InvocationPolicyContext("r", "nr", "att", "k")
    assert ctx.approved is False
    with pytest.raises(FrozenInstanceError):
        ctx.run_id = "other"  # type: ignore[misc]

    # Identity (is) vs equality (== / >=) on Decision and ApprovalStatus
    events = InMemoryEventStore()
    inv_store = InMemoryInvocationStore()
    decision_box: list[Any] = [_PlainStrEnum("deny")]

    async def custom_policy(_b: Binding, _r: Any, _c: InvocationPolicyContext) -> PolicyVerdict:
        return PolicyVerdict(decision_box[0], reason="custom", rule="r")

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=inv_store),
        event_store=events,
        policy_evaluator=custom_policy,
        approval_store=InMemoryApprovalStore(),
    )
    # Plain str "deny", "require_approval", and "zzz" (> "require_approval") are NOT Decision members
    for idx, raw_decision in enumerate(
        (_PlainStrEnum("deny"), _PlainStrEnum("require_approval"), _PlainStrEnum("zzz"))
    ):
        decision_box[0] = raw_decision
        res = await service.invoke(
            binding=_binding(),
            run_id=f"run-id-{idx}",
            node_run_id="nr-id",
            attempt_id="att-id",
            effect_key=f"id:{idx}",
            request={"i": idx},
            resolver=_resolver,
            executor=_executor,
        )
        assert res.status is InvocationStatus.COMPLETED

    # Plain str status on approval is treated as pending, not APPROVED or DENIED
    fake_policy_ev = (await events.list_stream("workspace:ws-1"))[0]
    for fake_status in (_PlainStrEnum("approved"), _PlainStrEnum("denied")):
        fake_approval = DurableApproval.model_construct(
            request=ApprovalRequest(
                action="invoke:external_write",
                params={},
                tier="policy",
                requester="nr-fake",
            ),
            workspace_id="ws-1",
            project_id="project-1",
            run_id="run-fake",
            node_run_id="nr-fake",
            attempt_id="att-fake",
            binding_id="binding-1",
            effect_key="fake:1",
            effect_scope="nr-fake",
            request_digest=approval_request_digest({"k": 1}),
            status=fake_status,  # type: ignore[arg-type]
        )
        with pytest.raises(InvocationApprovalPending):
            await service._handle_existing_approval(
                approval=fake_approval,
                request_digest=approval_request_digest({"k": 1}),
                required_assurance="",
                binding=_binding(),
                run_id="run-fake",
                node_run_id="nr-fake",
                attempt_id="att-fake",
                effect_key="fake:1",
                effect_scope=None,
                request={"k": 1},
                verdict=PolicyVerdict(Decision.REQUIRE_APPROVAL, reason="r", rule="g"),
                policy_event=fake_policy_ev,
                actor_id="",
            )

    # Resolver error before invocation persistence hits invocation is None guard cleanly
    async def allow(_b: Binding, _r: Any, _c: InvocationPolicyContext) -> PolicyVerdict:
        return PolicyVerdict(Decision.ALLOW, reason="ok", rule="r")

    allow_service = service.with_policy_evaluator(allow)

    async def broken_resolver(_b: Binding) -> _Provider:
        raise ValueError("no provider")

    with pytest.raises(ValueError, match="no provider"):
        await allow_service.invoke(
            binding=_binding(),
            run_id="run-no-inv",
            node_run_id="nr-no-inv",
            attempt_id="att-no-inv",
            effect_key="write:no-inv",
            request={"x": 0},
            resolver=broken_resolver,
            executor=_executor,
        )

    # Reconciliation: INDETERMINATE leaves UNKNOWN (no new terminal event), APPLIED emits completed
    async def failing_exec(_p: _Provider, _r: Any) -> None:
        raise RuntimeError("timeout")

    with pytest.raises(RuntimeError, match="timeout"):
        await allow_service.invoke(
            binding=_binding(),
            run_id="run-rec",
            node_run_id="nr-rec",
            attempt_id="att-rec",
            effect_key="write:rec",
            request={"r": 1},
            resolver=_resolver,
            executor=failing_exec,
        )
    unknown_inv = await allow_service.latest_effect(
        binding=_binding(), run_id="run-rec", node_run_id="nr-rec", effect_key="write:rec"
    )
    assert unknown_inv is not None and unknown_inv.status is InvocationStatus.UNKNOWN
    before_count = len(await events.list_stream("workspace:ws-1"))
    still_unknown = await allow_service.reconcile(
        unknown_inv.invocation_id,
        disposition=ReconciliationDisposition.INDETERMINATE,
        source="manual",
        actor="ops",
        reason="still checking",
        evidence={},
        workspace_id="ws-1",
        project_id="project-1",
    )
    assert still_unknown.status is InvocationStatus.UNKNOWN
    assert len(await events.list_stream("workspace:ws-1")) == before_count

    settled = await allow_service.reconcile(
        unknown_inv.invocation_id,
        disposition=ReconciliationDisposition.APPLIED,
        source="manual",
        actor="ops",
        reason="confirmed",
        evidence={"ok": True},
        workspace_id="ws-1",
        project_id="project-1",
        result={"done": True},
    )
    assert settled.status is InvocationStatus.COMPLETED
    assert (await events.list_stream("workspace:ws-1"))[
        -1
    ].type == "capability.invocation.completed"

    # @staticmethod works on both class and instance (raises ValueError on non-mismatch, not TypeError),
    # and rejects positional tool_name (TypeError rather than ValueError).
    with pytest.raises(ValueError, match="requires a mismatch"):
        GovernedInvocationExecutionService.expected_effect_mismatch_event(settled, tool_name="t1")
    with pytest.raises(ValueError, match="requires a mismatch"):
        allow_service.expected_effect_mismatch_event(settled, tool_name="t1")
    with pytest.raises(TypeError):
        allow_service.expected_effect_mismatch_event(settled, "t1")  # type: ignore[misc]

    # Keyword-only signature checks (kill *, -> /,)
    now = datetime.now(UTC)
    with pytest.raises(TypeError):
        GovernedInvocationExecutionService(  # type: ignore[misc]
            InvocationExecutionService(store=inv_store), events, allow
        )
    with pytest.raises(TypeError):
        await allow_service.latest_effect(_binding(), "r", "nr", "k")  # type: ignore[misc]
    with pytest.raises(TypeError):
        await allow_service.discover_ambiguous(now)  # type: ignore[misc]
    with pytest.raises(TypeError):
        await allow_service.reconcile(  # type: ignore[misc]
            settled.invocation_id,
            ReconciliationDisposition.APPLIED,
            "s",
            "a",
            "r",
            None,
            "ws-1",
            "project-1",
        )
    with pytest.raises(TypeError):
        await allow_service.reconcile_with_provider(  # type: ignore[misc]
            settled.invocation_id, object(), now
        )
    with pytest.raises(TypeError):
        await allow_service._append_policy_event(  # type: ignore[misc]
            _binding(), ctx, PolicyVerdict(Decision.ALLOW, reason="", rule="")
        )
    with pytest.raises(TypeError):
        await allow_service._find_approval(_binding(), "r", "nr", "k")  # type: ignore[misc]
    with pytest.raises(TypeError):
        await allow_service._handle_existing_approval(  # type: ignore[misc]
            fake_approval,
            "d",
            _binding(),
            "r",
            "nr",
            "a",
            "k",
            None,
            {},
            PolicyVerdict(Decision.ALLOW, reason="", rule=""),
            fake_policy_ev,
        )
    with pytest.raises(TypeError):
        await allow_service._emit_approval_required(  # type: ignore[misc]
            fake_approval,
            _binding(),
            "a",
            PolicyVerdict(Decision.ALLOW, reason="", rule=""),
            fake_policy_ev,
        )
    with pytest.raises(TypeError):
        await allow_service._append_latest_terminal_event(  # type: ignore[misc]
            _binding(), "r", "nr", "k", "c"
        )
    with pytest.raises(TypeError):
        await allow_service._append_terminal_event(settled, "c")  # type: ignore[misc]
