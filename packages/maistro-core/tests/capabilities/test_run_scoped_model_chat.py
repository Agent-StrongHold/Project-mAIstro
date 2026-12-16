"""Run-scoped model calls preserve policy, actor and effect identity."""

from typing import Any

import pytest

from maistro.capabilities.approval_store import InMemoryApprovalStore
from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import binding_scope_policy, new_in_memory_effect_context
from maistro.capabilities.governed_invocation import (
    GovernedInvocationExecutionService,
    InvocationApprovalRequired,
)
from maistro.capabilities.invocation import InMemoryInvocationStore, InvocationExecutionService
from maistro.capabilities.model_binding_bootstrap import bootstrap_model_bindings
from maistro.capabilities.model_chat import ModelChatEgress, _model_effect_scope
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_GATEWAY_CREDENTIAL_PROVIDER,
    GatewayEndpoint,
    ModelChatRequest,
)
from maistro.credentials.types import CredentialRecord
from maistro.events.envelope import InMemoryEventStore
from maistro.observability.correlation import (
    bind_execution_context,
    bind_run_scoped,
    current_execution_context,
)
from maistro.policy.types import Decision, PolicyVerdict
from maistro.providers.registry import InMemoryProviderRegistry
from maistro.providers.router import CostAwareRouter
from maistro.types.config import AgentConfig


def _binding() -> Binding:
    return Binding(
        binding_id="binding-1",
        workspace_id="ws1",
        project_id="p1",
        capability="model.chat",
        credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
    )


@pytest.mark.asyncio
async def test_approval_refusal_is_audited_without_effect_or_approval() -> None:
    invocations = InMemoryInvocationStore()
    approvals = InMemoryApprovalStore()
    events = InMemoryEventStore()
    resolved = False

    async def policy(*args: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.REQUIRE_APPROVAL, reason="ask", rule="policy-1")

    async def resolver(binding: Binding) -> Any:
        nonlocal resolved
        resolved = True
        raise AssertionError("policy must run before provider resolution")

    async def executor(provider: Any, request: Any) -> Any:
        raise AssertionError("provider must not be called")

    service = GovernedInvocationExecutionService(
        invocation_service=InvocationExecutionService(store=invocations),
        event_store=events,
        policy_evaluator=policy,
        approval_store=approvals,
    )
    with pytest.raises(InvocationApprovalRequired, match="policy-1"):
        await service.invoke(
            binding=_binding(),
            run_id="run-1",
            node_run_id=None,
            attempt_id=None,
            scope_kind="run",
            effect_key="judge",
            request={},
            resolver=resolver,
            executor=executor,
        )
    assert not resolved
    assert not invocations._items
    assert not approvals._items
    recorded = await events.list_stream("workspace:ws1")
    assert len(recorded) == 1
    assert recorded[0].payload["decision"] == "require_approval"
    assert recorded[0].payload["binding_id"] == "binding-1"
    assert recorded[0].payload["rule"] == "policy-1"


@pytest.mark.asyncio
async def test_run_scoped_model_call_records_effect_and_replays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effects = new_in_memory_effect_context(policy_evaluator=binding_scope_policy)
    effects.credentials.add(
        workspace_id="ws1",
        project_id="p1",
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key="key",
        ),
    )
    registry = InMemoryProviderRegistry()

    async def execute(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"choices": [{"message": {"content": "hi"}}]}

    monkeypatch.setattr("maistro.capabilities.model_chat.execute_model_chat", execute)
    egress = ModelChatEgress(
        effects,
        registry=registry,
        router=CostAwareRouter(registry),
        endpoint=GatewayEndpoint(base_url="http://gateway", api_key="key"),
    )
    request = ModelChatRequest(model="fast-model", messages=[{"role": "user", "content": "x"}])
    with bind_run_scoped(run_id="run-1", workspace_id="ws1", project_id="p1", actor_id="actor"):
        result = await egress.complete(
            binding=_binding(), run_id="run-1", effect_key="judge", request=request
        )
        replay = await egress.complete(
            binding=_binding(), run_id="run-1", effect_key="judge", request=request
        )
        with pytest.raises(ValueError, match="cannot carry"):
            await egress.complete(
                binding=_binding(),
                run_id="run-1",
                node_run_id="fake",
                effect_key="bad",
                request=request,
            )
    assert result.invocation_id == replay.invocation_id
    invocation = await effects.invocation_store.get(result.invocation_id)
    assert invocation is not None
    assert (
        invocation.scope_kind,
        invocation.run_id,
        invocation.node_run_id,
        invocation.attempt_id,
    ) == ("run", "run-1", None, None)
    assert invocation.actor_id == "actor"
    assert invocation.effect_scope == "run:run-1:judge"


def test_binder_refuses_node_and_restores_outer_context() -> None:
    with bind_execution_context(run_id="outer", node_run_id="node", attempt_id="attempt"):
        with bind_run_scoped(run_id="scored", workspace_id="ws1", project_id="p1"):
            assert current_execution_context().node_run_id == ""
            with (
                pytest.raises(ValueError, match="cannot bind"),
                bind_execution_context(node_run_id="fake"),
            ):
                pass
        assert current_execution_context().node_run_id == "node"


@pytest.mark.asyncio
async def test_run_scoped_guards_and_missing_evaluator_bootstrap_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:

    # bind_run_scoped requires non-empty run_id and workspace_id.
    with (
        pytest.raises(ValueError, match="require run_id and workspace_id"),
        bind_run_scoped(run_id="", workspace_id="ws1", project_id="p1"),
    ):
        pass

    # bind_execution_context inside bind_run_scoped cannot replace bound identifiers.
    with bind_run_scoped(run_id="r1", workspace_id="ws1", project_id="p1", actor_id="a1"):
        with bind_execution_context(run_id="r1"):
            assert current_execution_context().run_id == "r1"
        with (
            pytest.raises(ValueError, match="cannot replace run_id"),
            bind_execution_context(run_id="r2"),
        ):
            pass

        # _model_effect_scope rejects scope mismatch and actor mismatch.
        with pytest.raises(ValueError, match="does not match the bound scope"):
            _model_effect_scope(_binding(), "other-run", None, None, "a1")
        with pytest.raises(ValueError, match="does not match the bound actor"):
            _model_effect_scope(_binding(), "r1", None, None, "other-actor")

    # Outside run scope, node-scoped model calls require node_run_id and attempt_id.
    with pytest.raises(ValueError, match="requires node_run_id and attempt_id"):
        _model_effect_scope(_binding(), "r1", "", "", "a1")

    # Bootstrapping with a configured but unregistered evaluator_binding logs a warning,
    # whereas a registered evaluator_binding or blank setting emits no warning.
    effects = new_in_memory_effect_context(policy_evaluator=binding_scope_policy)
    cfg = AgentConfig(router_api_key="k", evaluator_binding="unregistered-judge")
    with caplog.at_level("WARNING"):
        await bootstrap_model_bindings(cfg, effects)
    assert "evaluator_binding_not_registered_at_boot" in caplog.text
    await effects.bindings.put(_binding())
    await bootstrap_model_bindings(
        AgentConfig(router_api_key="k", evaluator_binding="binding-1"), effects
    )
    await bootstrap_model_bindings(AgentConfig(router_api_key="k"), effects)
