"""A configured gateway alone never authorizes DAG model egress."""

from typing import Any

import pytest
from services import graph_runner, legacy_dag_node


@pytest.mark.asyncio
async def test_legacy_node_refuses_raw_builder_without_governed_authority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LITELLM_API_BASE", "http://gateway")

    def unexpected(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("raw transport must never be called")

    monkeypatch.setattr(legacy_dag_node, "_build_llm_call", unexpected)
    results: dict[str, dict[str, Any]] = {}
    await legacy_dag_node._run_llm_node(
        {"id": "n", "role": "worker"}, "n", {"n": set()}, results, "task"
    )
    assert results["n"]["success"] is False
    assert "governed model authority unavailable" in results["n"]["response"]


@pytest.mark.asyncio
async def test_graph_runner_does_not_pass_raw_builder(monkeypatch: pytest.MonkeyPatch) -> None:
    observed: dict[str, Any] = {}

    async def fake_execute(dag: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        observed.update(kwargs)
        return {"status": "completed"}

    monkeypatch.setattr(graph_runner, "_canonical_execute_dag", fake_execute)
    await graph_runner.execute_dag({})
    assert observed["llm_builder"] is legacy_dag_node.refuse_ungoverned_llm
