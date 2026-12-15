"""Evaluator authority is explicit and correlated to the scored Run."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from services import engine, eval_judge, governed_model

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import binding_scope_policy, new_in_memory_effect_context
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_GATEWAY_CREDENTIAL_PROVIDER,
    GatewayEndpoint,
)
from maistro.credentials.types import CredentialRecord
from maistro.providers.registry import InMemoryProviderRegistry
from maistro.providers.router import CostAwareRouter
from maistro.providers.types import ModelMetadata


@pytest.fixture
def authority(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    effects = new_in_memory_effect_context(policy_evaluator=binding_scope_policy)
    effects.credentials.add(
        workspace_id="w",
        project_id="p",
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key="key",
        ),
    )

    class Runs:
        async def get_run(self, run_id: str) -> Any:
            return SimpleNamespace(run_id=run_id, workspace_id="w", project_id="p")

    container = SimpleNamespace(
        config=SimpleNamespace(evaluator_binding="judge"),
        run_store=Runs(),
        capability_effects=effects,
    )
    monkeypatch.setattr(
        engine,
        "get_engine",
        lambda: SimpleNamespace(agent_port=SimpleNamespace(container=container)),
    )
    registry = InMemoryProviderRegistry(
        models=[
            ModelMetadata(
                name="model",
                provider="test",
                cost_per_1k_input=0,
                cost_per_1k_output=0,
                latency_p50_ms=1,
            )
        ]
    )
    runtime = governed_model.GovernedModelRuntime(
        effects=effects,
        registry=registry,
        router=CostAwareRouter(registry),
        endpoint=GatewayEndpoint(base_url="http://gateway", api_key="key"),
    )
    monkeypatch.setattr(governed_model, "_runtime", lambda: runtime)

    async def execute(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"choices": [{"message": {"content": '{"score":90,"rationale":"ok"}'}}]}

    monkeypatch.setattr("maistro.capabilities.model_chat.execute_model_chat", execute)
    return container, effects


@pytest.mark.asyncio
async def test_eval_judge_records_run_scoped_invocation(authority: tuple[Any, Any]) -> None:
    _container, effects = authority
    await effects.bindings.put(
        Binding(
            binding_id="judge",
            workspace_id="w",
            project_id="p",
            capability="model.chat",
            provider_name="model",
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        )
    )
    result = await eval_judge.score_run(
        SimpleNamespace(run_id="projection", dag_id="dag", node_records=[]),
        persist=False,
        canonical_run_id="canonical",
        workspace_id="w",
        actor_id="actor",
    )
    assert result["status"] == "ok"
    rows = await effects.invocation_store.list_effect(
        run_id="canonical",
        node_run_id=None,
        binding_id="judge",
        effect_key="eval-judge",
    )
    assert len(rows) == 1
    assert (rows[0].scope_kind, rows[0].run_id, rows[0].workspace_id, rows[0].project_id) == (
        "run",
        "canonical",
        "w",
        "p",
    )
    assert rows[0].actor_id == "actor"
    assert rows[0].node_run_id is None and rows[0].attempt_id is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("unset", "no evaluator binding configured"),
        ("missing", "not registered"),
        ("node", "restricted to Node"),
        ("workspace", "belongs to Workspace"),
        ("missing_run", "requires canonical_run_id and workspace_id"),
        ("missing_workspace", "requires canonical_run_id and workspace_id"),
    ],
)
async def test_eval_judge_missing_authority_refuses_without_recording(
    authority: tuple[Any, Any], case: str, expected: str
) -> None:
    container, effects = authority
    if case == "unset":
        container.config.evaluator_binding = ""
    if case in {"node", "workspace"}:
        await effects.bindings.put(
            Binding(
                binding_id="judge",
                workspace_id="other" if case == "workspace" else "w",
                project_id="p",
                node_id="node" if case == "node" else "",
                capability="model.chat",
            )
        )
    result = await eval_judge.score_run(
        SimpleNamespace(run_id="projection", dag_id="dag", node_records=[]),
        persist=False,
        canonical_run_id="" if case == "missing_run" else "canonical",
        workspace_id="" if case == "missing_workspace" else "w",
        actor_id="actor",
    )
    assert result["status"] == "error"
    assert expected in result["detail"]
    assert (
        await effects.invocation_store.list_effect(
            run_id="canonical",
            node_run_id=None,
            binding_id="judge",
            effect_key="eval-judge",
        )
        == []
    )


@pytest.mark.asyncio
async def test_singleflight_never_joins_another_run_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    seen: list[tuple[str, str, str]] = []

    async def call(*, messages: Any, run_id: str, workspace_id: str, actor_id: str) -> str:
        seen.append((run_id, workspace_id, actor_id))
        await asyncio.sleep(0)
        return '{"score":90,"rationale":"ok"}'

    monkeypatch.setattr(eval_judge, "_governed_judge_call", call)
    record = SimpleNamespace(run_id="same-projection", dag_id="dag", node_records=[])
    first, second = await asyncio.gather(
        eval_judge.score_run(record, canonical_run_id="r1", workspace_id="w1", actor_id="a1"),
        eval_judge.score_run(record, canonical_run_id="r2", workspace_id="w2", actor_id="a2"),
    )
    assert first["status"] == second["status"] == "ok"
    assert set(seen) == {("r1", "w1", "a1"), ("r2", "w2", "a2")}


@pytest.mark.asyncio
async def test_missing_canonical_scope_does_not_persist_verdict() -> None:
    import stores

    record = SimpleNamespace(run_id="scope-missing-record", dag_id="dag", node_records=[])
    result = await eval_judge.score_run(record)
    assert result["status"] == "error"
    assert "requires canonical_run_id and workspace_id" in result["detail"]
    assert record.run_id not in stores.eval_verdicts


@pytest.mark.asyncio
async def test_eval_judge_refuses_unavailable_runtime_wrong_workspace_and_malformed_body(
    authority: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    container, effects = authority
    await effects.bindings.put(
        Binding(
            binding_id="judge",
            workspace_id="w",
            project_id="p",
            capability="model.chat",
            provider_name="model",
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        )
    )
    record = SimpleNamespace(run_id="projection-err", dag_id="dag", node_records=[])

    # Missing canonical Run in run_store.
    class MissingRuns:
        async def get_run(self, _run_id: str) -> Any:
            return None

    orig_runs = container.run_store
    container.run_store = MissingRuns()
    missing_res = await eval_judge.score_run(
        record, persist=False, canonical_run_id="canonical", workspace_id="w", actor_id="actor"
    )
    assert "canonical scored Run not found" in missing_res["detail"]

    # Run belongs to another Workspace.
    class WrongWsRuns:
        async def get_run(self, run_id: str) -> Any:
            return SimpleNamespace(run_id=run_id, workspace_id="other-ws", project_id="p")

    container.run_store = WrongWsRuns()
    wrong_ws_res = await eval_judge.score_run(
        record, persist=False, canonical_run_id="canonical", workspace_id="w", actor_id="actor"
    )
    assert "different Workspace" in wrong_ws_res["detail"]
    container.run_store = orig_runs

    # Malformed gateway response body (missing choices) and non-text content.
    async def bad_shape(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"choices": []}

    monkeypatch.setattr("maistro.capabilities.model_chat.execute_model_chat", bad_shape)
    bad_shape_res = await eval_judge.score_run(
        record, persist=False, canonical_run_id="c-bad-shape", workspace_id="w", actor_id="actor"
    )
    assert bad_shape_res["status"] == "error"

    async def non_text(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"choices": [{"message": {"content": 123}}]}

    monkeypatch.setattr("maistro.capabilities.model_chat.execute_model_chat", non_text)
    non_text_res = await eval_judge.score_run(
        record, persist=False, canonical_run_id="c-non-text", workspace_id="w", actor_id="actor"
    )
    assert non_text_res["status"] == "error"

    # Unavailable embedded container.
    monkeypatch.setattr(
        engine,
        "get_engine",
        lambda: SimpleNamespace(agent_port=SimpleNamespace(container=None)),
    )
    no_container_res = await eval_judge.score_run(
        record, persist=False, canonical_run_id="canonical", workspace_id="w", actor_id="actor"
    )
    assert "canonical evaluator runtime unavailable" in no_container_res["detail"]
