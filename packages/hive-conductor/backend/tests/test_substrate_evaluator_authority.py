"""The substrate evaluator cannot escape its admitted execution context."""

from types import SimpleNamespace
from typing import Any

import pytest
from services import engine, legacy_dag_node, substrate_tools

from maistro.observability.correlation import bind_execution_context


@pytest.fixture
def rubric() -> dict[str, Any]:
    from stores import dags

    dags["authority-dag"] = {"name": "test", "eval_rubric": {"criteria": [{"name": "correctness"}]}}
    return {"dag_id": "authority-dag", "output": "answer"}


@pytest.mark.asyncio
async def test_evaluate_tool_uses_admitted_node_identity(
    rubric: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    class Calls:
        async def complete(self, **kwargs: Any) -> Any:
            seen.update(kwargs)
            return SimpleNamespace(body={"choices": [{"message": {"content": '{"total":91}'}}]})

    monkeypatch.setattr(
        engine,
        "get_engine",
        lambda: SimpleNamespace(agent_port=SimpleNamespace(admitted_calls=Calls())),
    )
    with bind_execution_context(run_id="r", node_run_id="n", attempt_id="a", actor_id="actor"):
        result = await substrate_tools.tool_evaluate_run(rubric, "actor")
    assert result["eval"]["total"] == 91
    assert seen["identity"] == ("r", "n", "a")
    assert seen["request"].model == ""
    assert seen["effect_key"].startswith("substrate-evaluate:authority-dag:")


@pytest.mark.asyncio
async def test_evaluate_tool_without_run_refuses(rubric: dict[str, Any]) -> None:
    result = await substrate_tools.tool_evaluate_run(rubric, "actor")
    assert "requires an admitted Run/NodeRun/Attempt" in result["error"]


@pytest.mark.asyncio
async def test_operator_diagnostic_is_explicit_and_named(
    rubric: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def raw(messages: Any) -> str:
        return '{"total":80}'

    monkeypatch.setattr(legacy_dag_node, "_build_llm_call", lambda: raw)
    result = await substrate_tools.tool_evaluate_run(rubric, "operator", diagnostic=True)
    assert result["diagnostic"] == "substrate-evaluate-run"
    assert result["eval"]["total"] == 80


@pytest.mark.asyncio
async def test_list_workflows_reads_json_store_items(rubric: dict[str, Any]) -> None:
    result = await substrate_tools.tool_list_workflows({}, "actor")
    assert any(item["id"] == rubric["dag_id"] for item in result["workflows"])


@pytest.mark.asyncio
async def test_evaluate_tool_refuses_diagnostic_in_run_missing_authority_and_bad_body(
    rubric: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    with bind_execution_context(run_id="r", node_run_id="n", attempt_id="a"):
        diag_res = await substrate_tools.tool_evaluate_run(rubric, "actor", diagnostic=True)
        assert "cannot run inside an execution" in diag_res["error"]

        monkeypatch.setattr(
            engine,
            "get_engine",
            lambda: SimpleNamespace(agent_port=SimpleNamespace(admitted_calls=None)),
        )
        no_auth = await substrate_tools.tool_evaluate_run(rubric, "actor")
        assert "no admitted model authority" in no_auth["error"]

        class BadShapeCalls:
            async def complete(self, **kwargs: Any) -> Any:
                return SimpleNamespace(body={"choices": []})

        monkeypatch.setattr(
            engine,
            "get_engine",
            lambda: SimpleNamespace(agent_port=SimpleNamespace(admitted_calls=BadShapeCalls())),
        )
        bad_shape = await substrate_tools.tool_evaluate_run(rubric, "actor")
        assert "returned no content" in bad_shape["error"]

        class NonTextCalls:
            async def complete(self, **kwargs: Any) -> Any:
                return SimpleNamespace(body={"choices": [{"message": {"content": 42}}]})

        monkeypatch.setattr(
            engine,
            "get_engine",
            lambda: SimpleNamespace(agent_port=SimpleNamespace(admitted_calls=NonTextCalls())),
        )
        non_text = await substrate_tools.tool_evaluate_run(rubric, "actor")
        assert "non-text content" in non_text["error"]
