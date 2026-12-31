"""Chat tool selection refuses a missing handler before any credential read (#3126).

The chat entrypoint selects one registered operation after policy. An unknown,
removed, or handler-less name is unavailable and never looks up a credential or
opens transport. An alias uses the target's policy. A supported call resolves
only the credential scope that operation declared.
"""

from __future__ import annotations

import pytest

from maistro.chat.tool_selection import (
    ChatToolDispatcher,
    ChatToolSpec,
    chat_tool_calls,
    chat_tool_request,
    default_chat_tool_dispatcher,
)


class _Credentials:
    def __init__(self) -> None:
        self.reads: list[tuple[str, str]] = []

    async def __call__(self, scope: str, principal: str) -> str | None:
        self.reads.append((scope, principal))
        return f"{scope}-secret"


class _Transport:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def __call__(self, name: str) -> None:
        self.calls.append(name)


def _dispatcher(credentials: _Credentials, transport: _Transport) -> ChatToolDispatcher:
    dispatcher = default_chat_tool_dispatcher(credentials=credentials)

    async def memory(
        args: dict[str, object], principal: str, credential: str | None
    ) -> dict[str, object]:
        assert credential is None
        await transport("memory_search")
        return {"entries": [], "principal": principal}

    async def workflow(
        args: dict[str, object], principal: str, credential: str | None
    ) -> dict[str, object]:
        assert credential is None
        await transport("run_workflow")
        return {"ran": True, "workflow_id": args.get("dag_id")}

    async def jira(
        args: dict[str, object], principal: str, credential: str | None
    ) -> dict[str, object]:
        await transport("jira")
        return {"credential": credential, "principal": principal}

    dispatcher.register_handler("memory_search", memory)
    dispatcher.register_handler("run_workflow", workflow)
    dispatcher.register_handler("poll_jira", jira)
    dispatcher.register_handler("get_issue", jira)
    return dispatcher


@pytest.mark.asyncio
async def test_unknown_tool_is_unavailable_without_credential_or_transport() -> None:
    credentials = _Credentials()
    transport = _Transport()
    dispatcher = _dispatcher(credentials, transport)

    result = await dispatcher.dispatch("not_a_tool", {}, principal="alice")

    assert result["blocked"] is True
    assert "unavailable" in str(result["error"])
    assert credentials.reads == []
    assert transport.calls == []


@pytest.mark.asyncio
async def test_removed_tool_is_unavailable_without_credential_or_transport() -> None:
    credentials = _Credentials()
    transport = _Transport()
    dispatcher = _dispatcher(credentials, transport)
    dispatcher.remove("memory_search")

    result = await dispatcher.dispatch("memory_search", {}, principal="alice")

    assert result["blocked"] is True
    assert "unavailable" in str(result["error"])
    assert credentials.reads == []
    assert transport.calls == []


@pytest.mark.asyncio
async def test_declared_tool_without_handler_is_unavailable_before_credentials() -> None:
    credentials = _Credentials()
    transport = _Transport()
    dispatcher = default_chat_tool_dispatcher(credentials=credentials)
    dispatcher.declare(ChatToolSpec(name="poll_jira", effect="network", credential_scope="jira"))

    result = await dispatcher.dispatch("poll_jira", {}, principal="alice")

    assert result["blocked"] is True
    assert "unavailable" in str(result["error"])
    assert credentials.reads == []
    assert transport.calls == []


@pytest.mark.asyncio
async def test_denied_network_tool_does_not_read_credentials() -> None:
    credentials = _Credentials()
    transport = _Transport()
    dispatcher = _dispatcher(credentials, transport)

    result = await dispatcher.dispatch("poll_jira", {}, principal="")

    assert result["blocked"] is True
    assert credentials.reads == []
    assert transport.calls == []


@pytest.mark.asyncio
async def test_memory_tool_runs_without_a_vendor_credential() -> None:
    credentials = _Credentials()
    transport = _Transport()
    dispatcher = _dispatcher(credentials, transport)

    result = await dispatcher.dispatch("memory_search", {}, principal="alice")

    assert result == {"entries": [], "principal": "alice"}
    assert credentials.reads == []
    assert transport.calls == ["memory_search"]


@pytest.mark.asyncio
async def test_workflow_requires_approval_before_transport() -> None:
    credentials = _Credentials()
    transport = _Transport()
    dispatcher = _dispatcher(credentials, transport)

    denied = await dispatcher.dispatch(
        "run_workflow", {"dag_id": "wf-1"}, principal="alice", approved=False
    )
    assert denied["blocked"] is True
    assert transport.calls == []
    assert credentials.reads == []

    approved = await dispatcher.dispatch(
        "run_workflow", {"dag_id": "wf-1"}, principal="alice", approved=True
    )
    assert approved == {"ran": True, "workflow_id": "wf-1"}
    assert transport.calls == ["run_workflow"]
    assert credentials.reads == []


@pytest.mark.asyncio
async def test_jira_alias_uses_the_target_policy_and_only_the_jira_credential() -> None:
    credentials = _Credentials()
    transport = _Transport()
    dispatcher = _dispatcher(credentials, transport)

    denied = await dispatcher.dispatch("fetch_program_state", {}, principal="")
    assert denied["blocked"] is True
    assert credentials.reads == []
    assert transport.calls == []

    for name in ("fetch_program_state", "poll_jira", "get_jira_issue", "get_issue"):
        result = await dispatcher.dispatch(name, {}, principal="alice")
        assert result["credential"] == "jira-secret"
        assert result["principal"] == "alice"

    assert credentials.reads == [("jira", "alice")] * 4
    assert transport.calls == ["jira"] * 4


@pytest.mark.asyncio
async def test_supported_call_does_not_read_an_unrelated_credential_scope() -> None:
    credentials = _Credentials()
    transport = _Transport()
    dispatcher = _dispatcher(credentials, transport)

    async def airtable(
        args: dict[str, object], principal: str, credential: str | None
    ) -> dict[str, object]:
        await transport("airtable")
        return {"credential": credential}

    dispatcher.declare(
        ChatToolSpec(name="airtable_query", effect="network", credential_scope="airtable")
    )
    dispatcher.register_handler("airtable_query", airtable)

    result = await dispatcher.dispatch("airtable_query", {}, principal="alice")

    assert result == {"credential": "airtable-secret"}
    assert credentials.reads == [("airtable", "alice")]
    assert transport.calls == ["airtable"]


def test_chat_tool_spec_rejects_a_blank_name_an_unknown_effect_and_a_blank_alias() -> None:
    with pytest.raises(ValueError, match="name is required"):
        ChatToolSpec(name="  ")
    with pytest.raises(ValueError, match="unknown effect"):
        ChatToolSpec(name="memory_search", effect="teleport")
    with pytest.raises(ValueError, match="alias target is required"):
        ChatToolSpec(name="fetch_program_state", alias_of="  ")


def test_alias_resolution_stops_on_a_cycle_and_on_an_empty_target() -> None:
    dispatcher = ChatToolDispatcher()
    dispatcher.declare(ChatToolSpec(name="loop_a", alias_of="loop_b"))
    dispatcher.declare(ChatToolSpec(name="loop_b", alias_of="loop_a"))
    assert dispatcher.resolve("loop_a") is None

    dispatcher.declare(ChatToolSpec(name="dangling", alias_of="missing"))
    assert dispatcher.resolve("dangling") is None


@pytest.mark.asyncio
async def test_default_credential_resolver_returns_no_secret() -> None:
    dispatcher = default_chat_tool_dispatcher()

    async def jira(
        args: dict[str, object], principal: str, credential: str | None
    ) -> dict[str, object]:
        return {"credential": credential, "principal": principal}

    dispatcher.register_handler("poll_jira", jira)
    result = await dispatcher.dispatch("poll_jira", {}, principal="alice")
    assert result == {"credential": None, "principal": "alice"}


def test_chat_tool_calls_ignores_a_result_that_is_not_a_tool_request() -> None:
    assert chat_tool_calls({}) == []
    assert chat_tool_calls({"choices": []}) == []
    assert chat_tool_calls({"choices": ["nope"]}) == []
    assert chat_tool_calls({"choices": [{"message": "nope"}]}) == []
    assert chat_tool_calls({"choices": [{"message": {"tool_calls": "nope"}}]}) == []
    assert chat_tool_calls(
        {"choices": [{"message": {"tool_calls": [{"name": "memory_search"}, "skip"]}}]}
    ) == [{"name": "memory_search"}]


def test_chat_tool_request_reads_function_arguments_and_rejects_bad_payloads() -> None:
    assert chat_tool_request(
        {"function": {"name": "memory_search", "arguments": '{"q": "kept"}'}}
    ) == ("memory_search", {"q": "kept"})
    assert chat_tool_request({"name": "memory_search", "arguments": {"q": "kept"}}) == (
        "memory_search",
        {"q": "kept"},
    )
    assert chat_tool_request({"function": {"name": "memory_search", "arguments": "{bad"}}) == (
        "memory_search",
        {},
    )
    assert chat_tool_request({"function": {"name": "memory_search", "arguments": "[1]"}}) == (
        "memory_search",
        {},
    )
    assert chat_tool_request({"function": {"name": "memory_search", "arguments": 3}}) == (
        "memory_search",
        {},
    )
    assert chat_tool_request({"function": {"arguments": {}}}) == ("", {})
