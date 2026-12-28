"""#2886 / ADR-122826-b452 — effects without node identity park no approval; approvals stay node-shaped.

A governed capability effect that requires approval must never be parked as a
durable request when it carries no NodeRun/Attempt identity (a run-scoped,
unattended caller such as a post-run evaluator acting on a Run): minting one
would fabricate a requester and leave a request no one can legitimately answer.
The refusal is honest — the policy decision is audited, nothing durable is
written, and the provider is never reached. The control case proves the guard
is identity-triggered: a node-bound caller still mints exactly one durable
approval whose requester is its own NodeRun.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from maistro.capabilities.approval_store import InMemoryApprovalStore
from maistro.capabilities.binding import Binding
from maistro.capabilities.governed_invocation import (
    GovernedInvocationExecutionService,
    InvocationApprovalPending,
    InvocationApprovalRequired,
    InvocationPolicyContext,
)
from maistro.capabilities.invocation import InMemoryInvocationStore, InvocationExecutionService
from maistro.capabilities.slots.approval import ApprovalRequest
from maistro.events.envelope import InMemoryEventStore
from maistro.policy.types import Decision, PolicyVerdict

# ADR-032 contract axis: this suite is behavioral evidence for the
# fail-closed approval boundary ADR-122826-b452 keeps for identity-less effects.
pytestmark = pytest.mark.contract("behavioral")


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
        policy_refs=("human-review",),
    )


async def _resolver(_binding: Binding) -> _Provider:
    return _Provider()


async def _must_not_execute(_provider: _Provider, _request: Any) -> None:
    raise AssertionError("approval-gated effect must not reach provider")


async def _approval_policy(
    _binding: Binding,
    _request: Any,
    context: InvocationPolicyContext,
) -> PolicyVerdict:
    if context.approved:
        return PolicyVerdict(Decision.ALLOW, reason="human approval applied", rule="human-review")
    return PolicyVerdict(
        Decision.REQUIRE_APPROVAL,
        reason="human approval required",
        rule="human-review",
    )


def _service(
    invocation_store: InMemoryInvocationStore,
    event_store: InMemoryEventStore,
) -> tuple[GovernedInvocationExecutionService, InMemoryApprovalStore]:
    approvals = InMemoryApprovalStore()
    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=invocation_store),
        event_store=event_store,
        policy_evaluator=_approval_policy,
        approval_store=approvals,
    )
    return service, approvals


@pytest.mark.asyncio
async def test_require_approval_without_node_identity_is_refused_and_mints_no_approval() -> None:
    invocation_store = InMemoryInvocationStore()
    event_store = InMemoryEventStore()
    service, approvals = _service(invocation_store, event_store)

    with pytest.raises(InvocationApprovalRequired, match="no NodeRun/Attempt identity"):
        await service.invoke(
            binding=_binding(),
            run_id="run-9",
            node_run_id="",
            attempt_id="",
            effect_key="write:9",
            request={"value": 9},
            resolver=_resolver,
            executor=_must_not_execute,
        )

    # No durable approval exists at all — nothing was parked for an unattended
    # caller to fabricate or for a later implementation to auto-resolve.
    assert approvals._items == {}
    assert (
        await approvals.find_effect(
            run_id="run-9",
            node_run_id="",
            binding_id="binding-1",
            effect_key="write:9",
        )
        is None
    )


@pytest.mark.asyncio
async def test_refused_unattended_effect_writes_no_invocation_but_audits_the_decision() -> None:
    invocation_store = InMemoryInvocationStore()
    event_store = InMemoryEventStore()
    service, _approvals = _service(invocation_store, event_store)

    with pytest.raises(InvocationApprovalRequired, match="unattended"):
        await service.invoke(
            binding=_binding(),
            run_id="run-9",
            node_run_id="",
            attempt_id="",
            effect_key="write:9",
            request={"value": 9},
            resolver=_resolver,
            executor=_must_not_execute,
        )

    # No Invocation row: the refused effect never resolved a Binding onto the
    # canonical effect ledger (the cross-node audit read sees nothing).
    assert (
        await invocation_store.list_effect(
            run_id="run-9",
            node_run_id=None,
            binding_id="binding-1",
            effect_key="write:9",
        )
        == []
    )

    # The honest part of the refusal is durable: the policy decision event
    # records the verdict and the requested binding.
    events = await event_store.list_stream("workspace:ws-1")
    assert events[0].type == "capability.invocation.policy_decision"
    assert events[0].payload["decision"] == "require_approval"
    assert events[0].payload["binding_id"] == "binding-1"
    assert events[0].payload["rule"] == "human-review"


@pytest.mark.asyncio
async def test_node_bound_effect_still_mints_exactly_one_node_shaped_approval() -> None:
    invocation_store = InMemoryInvocationStore()
    event_store = InMemoryEventStore()
    service, approvals = _service(invocation_store, event_store)

    with pytest.raises(InvocationApprovalPending):
        await service.invoke(
            binding=_binding(),
            run_id="run-1",
            node_run_id="node-run-1",
            attempt_id="attempt-1",
            effect_key="write:1",
            request={"value": 1},
            resolver=_resolver,
            executor=_must_not_execute,
        )

    # The guard is identity-triggered, not a blanket ban: the node-bound path
    # parks exactly one durable approval, shaped by the decision — subject
    # names the NodeRun/Attempt that will consume it, requester is the
    # requesting NodeRun, never a blank identity.
    assert len(approvals._items) == 1
    (approval,) = approvals._items.values()
    assert approval.node_run_id == "node-run-1"
    assert approval.attempt_id == "attempt-1"
    assert approval.request.requester == "node-run-1"
    assert isinstance(approval.request, ApprovalRequest)


@pytest.mark.asyncio
async def test_whitespace_node_identity_is_refused_like_a_missing_one() -> None:
    invocation_store = InMemoryInvocationStore()
    event_store = InMemoryEventStore()
    service, approvals = _service(invocation_store, event_store)

    with pytest.raises(InvocationApprovalRequired, match="no NodeRun/Attempt identity"):
        await service.invoke(
            binding=_binding(),
            run_id="run-9",
            node_run_id="   ",
            attempt_id="attempt-9",
            effect_key="write:9",
            request={"value": 9},
            resolver=_resolver,
            executor=_must_not_execute,
        )

    assert approvals._items == {}
    assert (
        await invocation_store.list_effect(
            run_id="run-9",
            node_run_id=None,
            binding_id="binding-1",
            effect_key="write:9",
        )
        == []
    )
