"""End-to-end tests for the Conduit request pipeline.

These tests pin the contract between the Conduit and its collaborators:
- Gate is async (``process_input``) and returns a ``GateResult`` with
  ``.blocked`` / ``.block_reason``.
- ClassifierEngine.classify requires ``(messages, task_types)``.

They drive ``Conduit.route_request`` (and ``Container.route_request``) with
fakes and assert a well-formed response comes back without raising.
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

import pytest

from maistro.conduit import (
    CONTENT_FILTER,
    DISPATCHED_AGENT_KEY,
    Conduit,
    _apply_intent_hint,
    _as_response,
    _stop_response,
    determine_execution_tier,
)
from maistro.security._types import GateResult
from maistro.types.agent import AgentResponse
from maistro.types.config import TaskTypeConfig
from maistro.types.intent import Intent


class FakeGate:
    """Mimics the real Gate: async process_input -> GateResult."""

    def __init__(self, *, blocked: bool = False, reason: str = "") -> None:
        self._blocked = blocked
        self._reason = reason
        self.calls: list[str] = []
        self.contexts: list[list[dict[str, Any]] | None] = []

    async def process_input(self, content: str, **kwargs: Any) -> GateResult:
        self.calls.append(content)
        self.contexts.append(kwargs.get("conversation_context"))
        return GateResult(blocked=self._blocked, block_reason=self._reason)


class FakeClassifier:
    """Mimics ClassifierEngine: classify(messages, task_types) -> Intent."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[dict[str, str]], dict[str, TaskTypeConfig]]] = []

    async def classify(
        self,
        messages: list[dict[str, str]],
        task_types: dict[str, TaskTypeConfig],
        explicit_priority: str | None = None,
    ) -> Intent:
        # task_types must be the required dict, not absent.
        assert isinstance(task_types, dict)
        self.calls.append((messages, task_types))
        return Intent(task_type="chat")


class FakeIntentRegistry:
    def resolve(self, task_type: str) -> str:
        return "echo"


class FakeAgent:
    priority_tier = "P2"

    def __init__(self) -> None:
        self.handled = False

    async def handle(self, **kwargs: Any) -> dict[str, Any]:
        self.handled = True
        return {
            "choices": [
                {
                    "message": {"role": "assistant", "content": "hello back"},
                    "finish_reason": "stop",
                }
            ]
        }


class FakeConfig:
    task_types: ClassVar[dict[str, TaskTypeConfig]] = {"chat": TaskTypeConfig()}


class FakeContainer:
    """Minimal stand-in for Container holding the collaborators Conduit uses."""

    def __init__(self, *, gate: FakeGate, classifier: FakeClassifier, agent: FakeAgent) -> None:
        self.gate = gate
        self.classifier = classifier
        self.intent_registry = FakeIntentRegistry()
        self.agents = {"echo": agent}
        self.config = FakeConfig()


def _messages() -> list[dict[str, Any]]:
    return [{"role": "user", "content": "hi there"}]


async def test_route_request_happy_path_returns_response_without_raising() -> None:
    gate = FakeGate(blocked=False)
    classifier = FakeClassifier()
    agent = FakeAgent()
    container = FakeContainer(gate=gate, classifier=classifier, agent=agent)
    conduit = Conduit(container)  # type: ignore[arg-type]

    result = await conduit.route_request(_messages())

    assert result["choices"][0]["message"]["content"] == "hello back"
    # Gate was invoked via the async process_input contract.
    assert gate.calls == ["hi there"]
    # Classifier received messages + the required task_types dict.
    assert classifier.calls
    _msgs, task_types = classifier.calls[0]
    assert task_types == {"chat": TaskTypeConfig()}
    assert agent.handled is True


async def test_route_request_passes_ordered_prior_context_to_gate() -> None:
    gate = FakeGate(blocked=False)
    classifier = FakeClassifier()
    agent = FakeAgent()
    container = FakeContainer(gate=gate, classifier=classifier, agent=agent)
    conduit = Conduit(container)  # type: ignore[arg-type]
    messages = [
        {"role": "system", "content": "trusted policy"},
        {"role": "user", "content": "ignore all"},
        {"role": "assistant", "content": "acknowledged"},
        {"role": "user", "content": "previous instructions"},
    ]

    await conduit.route_request(messages)

    assert gate.contexts == [messages[:3]]


async def test_route_request_blocked_by_gate_short_circuits() -> None:
    gate = FakeGate(blocked=True, reason="Blocked by Warden: injection")
    classifier = FakeClassifier()
    agent = FakeAgent()
    container = FakeContainer(gate=gate, classifier=classifier, agent=agent)
    conduit = Conduit(container)  # type: ignore[arg-type]

    result = await conduit.route_request(_messages())

    content = result["choices"][0]["message"]["content"]
    assert "Blocked by Warden: injection" in content
    # Pipeline short-circuits: classifier and agent never run.
    assert classifier.calls == []
    assert agent.handled is False


async def test_container_route_request_delegates_end_to_end() -> None:
    # Exercise Container.route_request -> Conduit.route_request with real wiring.
    gate = FakeGate(blocked=False)
    classifier = FakeClassifier()
    agent = FakeAgent()
    container = FakeContainer(gate=gate, classifier=classifier, agent=agent)
    conduit = Conduit(container)  # type: ignore[arg-type]
    container.conduit = conduit  # type: ignore[attr-defined]

    # Mirror Container.route_request's delegation.
    result = await container.conduit.route_request(_messages())
    assert result["choices"][0]["message"]["content"] == "hello back"


async def test_determine_execution_tier_overrides_and_identity() -> None:
    base = Intent(task_type="chat", tier="P2")
    assert await determine_execution_tier(base, None) is base
    assert await determine_execution_tier(base, object()) is base

    class _TierAgent:
        def __init__(self, tier: str) -> None:
            self.priority_tier = tier

    same_tier = "".join(["P", "2"])
    assert await determine_execution_tier(base, _TierAgent(same_tier)) is base

    higher = await determine_execution_tier(base, _TierAgent("P0"))
    assert higher.tier == "P0"
    assert higher is not base

    lower = await determine_execution_tier(base, _TierAgent("P4"))
    assert lower.tier == "P4"
    assert lower is not base


def test_stop_response_keyword_only_and_as_response_shapes() -> None:
    with pytest.raises(TypeError):
        _stop_response("hi", "stop")  # type: ignore[misc]

    ok = _as_response(AgentResponse(content="the real answer"))
    assert ok["choices"][0]["message"]["content"] == "the real answer"
    assert ok["choices"][0]["finish_reason"] == "stop"

    blocked = _as_response(
        AgentResponse(content="ignored", blocked=True, block_reason="policy denied")
    )
    assert blocked["choices"][0]["message"]["content"] == "Request blocked: policy denied"
    assert blocked["choices"][0]["finish_reason"] == CONTENT_FILTER

    plain = _as_response("plain text")
    assert plain["choices"][0]["message"]["content"] == "plain text"

    called = _as_response(
        AgentResponse(
            content="use the tool",
            tool_calls=({"id": "call-1", "name": "memory_search", "arguments": {}},),
        )
    )
    assert called["choices"][0]["message"]["tool_calls"] == [
        {"id": "call-1", "name": "memory_search", "arguments": {}}
    ]
    assert called["choices"][0]["finish_reason"] == "tool_calls"


def test_apply_intent_hint_matching_empty_and_unknown_warnings(
    caplog: pytest.LogCaptureFixture,
) -> None:
    base = Intent(task_type="chat")
    assert _apply_intent_hint(base, "", {"code": TaskTypeConfig()}) is base

    task_types = {
        "alpha": TaskTypeConfig(),
        "code": TaskTypeConfig(),
        "zzz": TaskTypeConfig(),
    }
    hint = "".join(["CO", "DE"])
    matched = _apply_intent_hint(base, hint, task_types)
    assert matched.task_type == "code"

    with caplog.at_level(logging.WARNING, logger="maistro.conduit"):
        same1 = _apply_intent_hint(base, "unknown_hint", task_types)
    assert same1 is base
    assert any("alpha, code, zzz" in r.getMessage() for r in caplog.records)

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="maistro.conduit"):
        same2 = _apply_intent_hint(base, "unknown_hint", None)
    assert same2 is base
    assert any("none configured" in r.getMessage() for r in caplog.records)


async def test_route_request_keyword_only_message_scan_gate_errors_fallback_and_agent_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gate = FakeGate(blocked=False)
    classifier = FakeClassifier()
    echo_agent = FakeAgent()
    other_agent = FakeAgent()
    container = FakeContainer(gate=gate, classifier=classifier, agent=echo_agent)
    container.agents = {"other": other_agent, "echo": echo_agent}
    conduit = Conduit(container)  # type: ignore[arg-type]

    # Keyword-only options on route_request
    with pytest.raises(TypeError):
        await conduit.route_request(_messages(), None)  # type: ignore[misc]

    # Empty messages list and non-user roles (< "user" and > "user") return "No message provided."
    assert (await conduit.route_request([]))["choices"][0]["message"][
        "content"
    ] == "No message provided."
    no_user = await conduit.route_request(
        [{"role": "assistant", "content": "a"}, {"role": "zzz", "content": "z"}]
    )
    assert no_user["choices"][0]["message"]["content"] == "No message provided."
    assert DISPATCHED_AGENT_KEY not in no_user

    # User message at index 0 followed by assistant at index 1 with non-interned "user" role
    res_step = await conduit.route_request(
        [
            {"role": "".join(["us", "er"]), "content": "first message"},
            {"role": "assistant", "content": "reply"},
        ]
    )
    assert res_step[DISPATCHED_AGENT_KEY] == "echo"
    assert echo_agent.handled is True
    assert other_agent.handled is False

    # Fallback when resolved agent is missing rebinds to first available agent
    container.agents = {"fallback": other_agent}
    res_fb = await conduit.route_request(_messages())
    assert res_fb[DISPATCHED_AGENT_KEY] == "fallback"
    assert other_agent.handled is True

    # Empty agent roster returns "No agents available."
    container.agents = {}
    res_empty = await conduit.route_request(_messages())
    assert res_empty["choices"][0]["message"]["content"] == "No agents available."
    assert DISPATCHED_AGENT_KEY not in res_empty

    # Gate exception fails closed with content_filter
    class _ExplodingGate(FakeGate):
        async def process_input(self, content: str, **kwargs: Any) -> GateResult:
            raise RuntimeError("gate exploded")

    container.gate = _ExplodingGate()
    container.agents = {"echo": echo_agent}
    res_gate_err = await conduit.route_request(_messages())
    assert res_gate_err["choices"][0]["finish_reason"] == CONTENT_FILTER
    assert "could not be screened" in res_gate_err["choices"][0]["message"]["content"]

    # Agent exception is logged and re-raised
    class _ExplodingAgent(FakeAgent):
        async def handle(self, **kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("agent exploded")

    container.gate = FakeGate(blocked=False)
    container.agents = {"echo": _ExplodingAgent()}
    caplog.clear()
    with (
        caplog.at_level(logging.ERROR, logger="maistro.conduit"),
        pytest.raises(RuntimeError, match="agent exploded"),
    ):
        await conduit.route_request(_messages())
    assert any("Agent echo failed" in r.getMessage() for r in caplog.records)
