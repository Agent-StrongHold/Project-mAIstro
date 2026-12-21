"""Stronger policy attaches to the production effect authority, not a new executor."""

from __future__ import annotations

from typing import Any

import aiosqlite
import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import CapabilityEffectContext, binding_scope_policy
from maistro.capabilities.governed_invocation import InvocationDenied, InvocationPolicyContext
from maistro.capabilities.invocation import InvocationStatus
from maistro.container import _wire_capability_effects
from maistro.policy.types import Decision, PolicyVerdict


@pytest.mark.asyncio
@pytest.mark.parametrize("policy_outage", [False, True], ids=["deny", "outage"])
async def test_stronger_policy_preserves_durable_effect_authority(
    tmp_path: Any, policy_outage: bool
) -> None:
    db_path = tmp_path / "effects.db"
    binding = Binding(
        binding_id="binding-1",
        workspace_id="workspace-1",
        project_id="project-1",
        capability="test.effect",
        provider_name="provider-1",
    )
    evaluations: list[InvocationPolicyContext] = []
    calls: list[str] = []

    async def stricter_policy(
        received: Binding, request: Any, context: InvocationPolicyContext
    ) -> PolicyVerdict:
        assert received == binding
        assert request == {"value": 1}
        evaluations.append(context)
        if policy_outage:
            raise RuntimeError("security policy unavailable")
        return PolicyVerdict(Decision.DENY, reason="M2 attachment test", rule="test.m2")

    class Provider:
        name = "provider-1"
        slot = "test.effect"
        trust_tier = "trusted"

    async def resolve(_binding: Binding) -> Any:
        calls.append("resolve")
        return Provider()

    async def execute(_provider: Any, request: Any) -> Any:
        calls.append("dispatch")
        return {"result": request}

    async def invoke(context: CapabilityEffectContext, attempt: str) -> Any:
        return await context.invocations.invoke(
            binding=binding,
            run_id="run-1",
            node_run_id="node-run-1",
            attempt_id=attempt,
            effect_key="effect-1",
            request={"value": 1},
            actor_id="principal-1",
            resolver=resolve,
            executor=execute,
        )

    async def wire(connection: aiosqlite.Connection) -> CapabilityEffectContext:
        return await _wire_capability_effects(
            pg_pool=None,
            db_pool=connection,
            database_url=f"sqlite:///{db_path}",
            capability_bindings=[binding],
        )

    async with aiosqlite.connect(db_path) as connection:
        base = await wire(connection)
        attached = base.with_policy_evaluator(stricter_policy)
        # The real composition root accepts the strengthened context unchanged.
        assert (
            await _wire_capability_effects(
                pg_pool=None, db_pool=connection, effect_context=attached
            )
            is attached
        )
        for field in (
            "bindings",
            "invocation_store",
            "event_store",
            "approval_store",
            "quota",
            "usage_log",
            "credentials",
        ):
            assert getattr(attached, field) is getattr(base, field)

        with pytest.raises(InvocationDenied):
            await invoke(attached, "attempt-denied")
        assert calls == []  # Even Provider selection must not happen on refusal.
        assert (
            await base.invocation_store.list_effect(
                run_id="run-1",
                node_run_id="node-run-1",
                binding_id=binding.binding_id,
                effect_key="effect-1",
            )
            == []
        )

        # An allowing attachment must also use the original durable ledger.
        completed = await invoke(base.with_policy_evaluator(binding_scope_policy), "attempt-1")
        assert completed.status == InvocationStatus.COMPLETED
        assert completed.actor_id == "principal-1"
        assert completed.binding.provider_name == "provider-1"
        assert (completed.workspace_id, completed.project_id) == ("workspace-1", "project-1")
        # Current policy is checked even when a successful result is cached.
        with pytest.raises(InvocationDenied):
            await invoke(attached, "attempt-revoked")
        assert [evaluation.attempt_id for evaluation in evaluations] == [
            "attempt-denied",
            "attempt-revoked",
        ]
        assert all(
            (evaluation.run_id, evaluation.node_run_id, evaluation.effect_key)
            == ("run-1", "node-run-1", "effect-1")
            for evaluation in evaluations
        )
        assert calls == ["resolve", "dispatch"]
        before_restart = await base.event_store.list_stream("workspace:workspace-1")
        denied_events = [
            event
            for event in before_restart
            if event.type == "capability.invocation.policy_decision"
            and event.payload["decision"] == Decision.DENY.value
        ]
        assert len(denied_events) == 2
        assert {event.attempt_id for event in denied_events} == {
            "attempt-denied",
            "attempt-revoked",
        }
        terminal = [
            event for event in before_restart if event.type == "capability.invocation.completed"
        ]
        assert len(terminal) == 1
        assert terminal[0].invocation_id == completed.invocation_id
        assert terminal[0].causation_id in {event.event_id for event in before_restart}

    # Reopen actual durable stores: retries and attached policy share that history.
    async with aiosqlite.connect(db_path) as connection:
        reopened = await wire(connection)
        assert await reopened.event_store.list_stream("workspace:workspace-1") == before_restart
        with pytest.raises(InvocationDenied):
            await invoke(reopened.with_policy_evaluator(stricter_policy), "attempt-restart-denied")
        replay = await invoke(reopened, "attempt-restart")
        assert replay.invocation_id == completed.invocation_id
        assert replay.attempt_id == "attempt-1"
        assert calls == ["resolve", "dispatch"]
        history = await reopened.invocation_store.list_effect(
            run_id="run-1",
            node_run_id="node-run-1",
            binding_id=binding.binding_id,
            effect_key="effect-1",
        )
        assert len(history) == 1
