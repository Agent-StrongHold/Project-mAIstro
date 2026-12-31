"""Container chat dispatch selects each requested tool after policy (#3126).

These cases call the container boundary directly so the changed dispatch
lines stay covered even when only the core suite is measured. A missing
auth context, a Sentinel refusal, repaired arguments, and an existing
answer are each visible in the returned chat result.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from maistro.container import create_container
from maistro.security._types import AuthContext
from maistro.types.config import AgentConfig


def _result(content: str = "", calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    message: dict[str, Any] = {"content": content}
    if calls is not None:
        message["tool_calls"] = calls
    return {"choices": [{"message": message, "finish_reason": "stop"}]}


@pytest.fixture
async def container() -> Any:
    built = await create_container(AgentConfig(router_api_key="test-key"))
    built.sentinel._permission_table["memory_search"] = frozenset({"user"})
    return built


@pytest.mark.asyncio
async def test_dispatch_leaves_an_answer_with_no_tool_calls_unchanged(container: Any) -> None:
    answered = _result("plain answer")
    assert await container._dispatch_chat_tools(answered, AuthContext(user_id="alice")) is answered


@pytest.mark.asyncio
async def test_dispatch_refuses_tool_calls_without_an_authenticated_caller(container: Any) -> None:
    answered = _result("ask", [{"name": "memory_search", "arguments": {}}])
    result = await container._dispatch_chat_tools(answered, SimpleNamespace(user_id="alice"))
    content = result["choices"][0]["message"]["content"]
    assert "authenticated caller" in content
    assert result["choices"][0]["finish_reason"] == "stop"


@pytest.mark.asyncio
async def test_dispatch_runs_a_registered_tool_and_keeps_the_prior_answer(container: Any) -> None:
    async def memory(
        args: dict[str, Any], principal: str, credential: str | None
    ) -> dict[str, Any]:
        return {"entries": [args.get("q")], "principal": principal, "credential": credential}

    container.chat_tools.register_handler("memory_search", memory)
    answered = _result(
        "prior",
        [{"function": {"name": "memory_search", "arguments": {"q": "kept"}}}],
    )
    result = await container._dispatch_chat_tools(
        answered, AuthContext(user_id="alice", roles=frozenset({"user"}))
    )
    content = result["choices"][0]["message"]["content"]
    assert content.startswith("prior\n")
    assert "kept" in content
    assert "alice" in content


@pytest.mark.asyncio
async def test_dispatch_uses_repaired_arguments_and_refuses_a_denied_tool(container: Any) -> None:
    seen: list[dict[str, Any]] = []

    async def memory(
        args: dict[str, Any], principal: str, credential: str | None
    ) -> dict[str, Any]:
        seen.append(dict(args))
        return {"ok": True}

    container.chat_tools.register_handler("memory_search", memory)

    async def repair(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(allowed=True, repaired_data={"q": "repaired"})

    container.sentinel.pre_call = repair  # type: ignore[method-assign]
    repaired = await container._dispatch_chat_tools(
        _result(calls=[{"name": "memory_search", "arguments": {"q": "raw"}}]),
        AuthContext(user_id="alice", roles=frozenset({"user"})),
    )
    assert seen == [{"q": "repaired"}]
    assert "ok" in repaired["choices"][0]["message"]["content"]

    async def deny(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(allowed=False, repaired_data=None)

    container.sentinel.pre_call = deny  # type: ignore[method-assign]
    denied = await container._dispatch_chat_tools(
        _result(calls=[{"name": "memory_search", "arguments": {}}]),
        AuthContext(user_id="alice", roles=frozenset({"user"})),
    )
    assert "permission denied" in denied["choices"][0]["message"]["content"]
    assert seen == [{"q": "repaired"}]
