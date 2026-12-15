"""Undo v0: revoking a granted approval before its effect executes.

Consumption is the linearization point between a withdrawal and the governed
effect: both run under the same store lock, so exactly one of them wins. A
revoke that wins stops the effect; a revoke that loses is refused rather than
recorded as if it could still stop anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import aiosqlite
import pytest

from maistro.capabilities.approval_store import (
    ApprovalAlreadyConsumed,
    ApprovalStatus,
    DurableApproval,
    InMemoryApprovalStore,
    SqliteApprovalStore,
    approval_request_digest,
)
from maistro.capabilities.binding import Binding, ResolvedCapabilityProvider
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


def _approval(request_id: str = "apr-1") -> DurableApproval:
    return DurableApproval(
        request=ApprovalRequest(
            request_id=request_id,
            action="invoke:external_write",
            params={"request": {"value": 1}},
            tier="policy",
            requester="node-run-1",
        ),
        workspace_id="ws-1",
        project_id="project-1",
        run_id="run-1",
        node_run_id="node-run-1",
        attempt_id="attempt-1",
        binding_id="binding-1",
        effect_key="write:1",
        request_digest=approval_request_digest({"value": 1}),
    )


class _Harness:
    def __init__(self, approvals: Any, *, on_approved_policy: Any = None) -> None:
        self.approvals = approvals
        self.events = InMemoryEventStore()
        self.calls = 0
        self._on_approved_policy = on_approved_policy

        async def policy(
            _binding: Binding, _request: Any, context: InvocationPolicyContext
        ) -> PolicyVerdict:
            if context.approved:
                if self._on_approved_policy is not None:
                    await self._on_approved_policy()
                return PolicyVerdict(Decision.ALLOW, reason="approved", rule="human-review")
            return PolicyVerdict(Decision.REQUIRE_APPROVAL, reason="ask", rule="human-review")

        self.service = GovernedInvocationExecutionService(
            invocation_service=InvocationExecutionService(store=InMemoryInvocationStore()),
            event_store=self.events,
            policy_evaluator=policy,
            approval_store=approvals,
        )

    async def execute(self, _provider: ResolvedCapabilityProvider, request: Any) -> dict[str, Any]:
        self.calls += 1
        return {"committed": request}

    async def invoke(self, attempt_id: str) -> Any:
        return await self.service.invoke(
            binding=_binding(),
            run_id="run-1",
            node_run_id="node-run-1",
            attempt_id=attempt_id,
            effect_key="ticket:create:1",
            request={"title": "one"},
            resolver=_resolver,
            executor=self.execute,
        )

    async def park_and_approve(self) -> str:
        with pytest.raises(InvocationApprovalPending) as pending:
            await self.invoke("attempt-1")
        request_id = pending.value.request_id
        await self.approvals.resolve(request_id, approved=True, actor="alice")
        return request_id


@pytest.mark.asyncio
async def test_revoke_after_approval_before_execution_stops_the_effect() -> None:
    harness = _Harness(InMemoryApprovalStore())
    request_id = await harness.park_and_approve()

    revoked = await harness.approvals.revoke(request_id, actor="alice")
    assert revoked.revoked_by == "alice"
    assert revoked.consumed_at is None

    with pytest.raises(InvocationDenied, match="revoked"):
        await harness.invoke("attempt-2")
    assert harness.calls == 0
    types = [event.type for event in await harness.events.list_stream("workspace:ws-1")]
    assert "capability.invocation.approval_satisfied" not in types


@pytest.mark.asyncio
async def test_revoke_racing_the_resume_window_still_stops_the_effect() -> None:
    """A revoke landing after the first gate but before the claim still wins."""

    approvals = InMemoryApprovalStore()
    request_ids: list[str] = []

    async def revoke_mid_resume() -> None:
        await approvals.revoke(request_ids[0], actor="bob")

    harness = _Harness(approvals, on_approved_policy=revoke_mid_resume)
    request_ids.append(await harness.park_and_approve())

    with pytest.raises(InvocationDenied, match="revoked by 'bob'"):
        await harness.invoke("attempt-2")
    assert harness.calls == 0
    settled = await approvals.get(request_ids[0])
    assert settled is not None and settled.consumed_at is None


@pytest.mark.asyncio
async def test_revoke_after_the_effect_claimed_the_approval_is_refused() -> None:
    harness = _Harness(InMemoryApprovalStore())
    request_id = await harness.park_and_approve()

    await harness.invoke("attempt-2")
    assert harness.calls == 1
    claimed = await harness.approvals.get(request_id)
    assert claimed is not None and claimed.consumed_at is not None

    with pytest.raises(ApprovalAlreadyConsumed):
        await harness.approvals.revoke(request_id, actor="alice")
    after = await harness.approvals.get(request_id)
    assert after is not None and after.revoked_at is None


@pytest.mark.asyncio
async def test_retried_attempt_reclaims_idempotently() -> None:
    harness = _Harness(InMemoryApprovalStore())
    request_id = await harness.park_and_approve()
    await harness.invoke("attempt-2")
    first = await harness.approvals.get(request_id)
    again = await harness.approvals.consume(request_id)
    assert first is not None and again.consumed_at == first.consumed_at


@pytest.mark.asyncio
async def test_consume_leaves_pending_denied_and_revoked_rows_unclaimed() -> None:
    approvals = InMemoryApprovalStore()
    await approvals.create(_approval("pending"))
    assert (await approvals.consume("pending")).consumed_at is None

    await approvals.create(_approval("denied").model_copy(update={"effect_key": "write:2"}))
    await approvals.resolve("denied", approved=False, actor="alice")
    denied = await approvals.consume("denied")
    assert denied.status is ApprovalStatus.DENIED and denied.consumed_at is None

    await approvals.create(_approval("revoked").model_copy(update={"effect_key": "write:3"}))
    await approvals.resolve("revoked", approved=True, actor="alice")
    await approvals.revoke("revoked", actor="alice")
    assert (await approvals.consume("revoked")).consumed_at is None


def test_only_an_approved_decision_can_carry_consumed_at() -> None:
    from datetime import UTC, datetime

    with pytest.raises(ValueError, match="only an approved decision"):
        DurableApproval.model_validate(
            {**_approval().model_dump(), "consumed_at": datetime.now(UTC)}
        )


@pytest.mark.asyncio
async def test_sqlite_revoke_and_consume_are_mutually_exclusive(tmp_path) -> None:
    async with aiosqlite.connect(tmp_path / "approvals.db") as conn:
        store = SqliteApprovalStore(conn)
        await store.ensure_schema()
        await store.create(_approval("a"))
        await store.resolve("a", approved=True, actor="alice")
        claimed = await store.consume("a")
        assert claimed.consumed_at is not None
        with pytest.raises(ApprovalAlreadyConsumed):
            await store.revoke("a", actor="alice")

        await store.create(_approval("b").model_copy(update={"effect_key": "write:2"}))
        await store.resolve("b", approved=True, actor="alice")
        await store.revoke("b", actor="alice")
        unclaimed = await store.consume("b")
        assert unclaimed.revoked_at is not None and unclaimed.consumed_at is None
