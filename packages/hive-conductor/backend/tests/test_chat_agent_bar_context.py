"""Agent bar slice: sources on tool results and typed client context.

(A) `web_search` / `browse_url` results carry structured citations; the
streaming tool_result frame now passes a bounded subset of the already
gate-scanned result through, and never for a result the gate withheld.

(B) The dock sends a typed `client_context` (view, route, visible panels,
optional selection ref). The route validates it strictly (422 on unknown keys
or oversized values, never a silent drop), records it on the Run's
provenance, does NOT put it in the model prompt, and echoes a `context` frame
listing what it received. The route-level tests live beside the Run
admission suite (`test_chat_run_admission.py`), which owns those fixtures.
"""

from __future__ import annotations

from typing import Any

import pytest
from models.schemas import ChatClientContext, ChatCompletionRequest
from pydantic import ValidationError
from services import chat_completion
from services.chat_completion import _frame_citations, run_chat_completion_streaming
from services.chat_gate import GateDecision

# --------------------------------------------------------------------------- #
# (A) citations
# --------------------------------------------------------------------------- #


def test_web_search_citations_are_bounded_and_http_only() -> None:
    result = {
        "query": "q",
        "summary": "s",
        "citations": [
            {"title": "  A   page ", "url": "https://a.example/x", "snippet": "one " * 200},
            {"title": "dup", "url": "https://a.example/x", "snippet": ""},
            {"title": "js", "url": "javascript:alert(1)", "snippet": ""},
            {"title": "creds", "url": "https://user:pw@b.example/", "snippet": ""},
            "not-a-dict",
            *({"title": f"t{i}", "url": f"https://c.example/{i}"} for i in range(20)),
        ],
    }
    out = _frame_citations("web_search", result)
    assert len(out) == 8
    assert out[0]["title"] == "A page"
    assert out[0]["url"] == "https://a.example/x"
    assert len(out[0]["snippet"]) <= 280
    urls = [c["url"] for c in out]
    assert len(set(urls)) == len(urls)
    assert not any(u.startswith("javascript:") or "@" in u for u in urls)


def test_browse_url_cites_the_page_it_fetched() -> None:
    out = _frame_citations(
        "browse_url", {"url": "https://d.example/a", "title": "Doc", "text": "body"}
    )
    assert out == [{"title": "Doc", "url": "https://d.example/a", "snippet": ""}]


def test_no_citations_for_errors_blocked_results_or_other_tools() -> None:
    cited = {"citations": [{"title": "x", "url": "https://e.example"}]}
    assert _frame_citations("web_search", {**cited, "blocked": True}) == []
    assert _frame_citations("web_search", {**cited, "error": "boom"}) == []
    assert _frame_citations("check_blockers", cited) == []
    assert _frame_citations("web_search", "nope") == []


class _FakeLLM:
    def __init__(self, turns: list[list[dict[str, Any]]]) -> None:
        self._turns = [list(t) for t in turns]

    async def complete(self, req: ChatCompletionRequest) -> dict[str, Any]:
        return {"choices": [{"message": {"role": "assistant", "content": ""}}]}

    async def stream(self, req: ChatCompletionRequest):
        for c in self._turns.pop(0) if self._turns else []:
            yield c


def _search_turns() -> list[list[dict[str, Any]]]:
    call = {
        "index": 0,
        "id": "call_1",
        "function": {"name": "web_search", "arguments": '{"query": "q"}'},
    }
    return [
        [
            {"choices": [{"delta": {"tool_calls": [call]}, "finish_reason": None}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        ],
        [{"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}],
    ]


async def _search_stream_events(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    monkeypatch.setattr(chat_completion, "_build_system_prompt", lambda uid: "SYS")

    async def fake_exec(tool_name: str, args: dict[str, Any], user_id: str) -> dict[str, Any]:
        return {
            "query": "q",
            "summary": "s",
            "citations": [{"title": "Src", "url": "https://src.example/p", "snippet": "sn"}],
        }

    monkeypatch.setattr(chat_completion, "_execute_tool", fake_exec)
    monkeypatch.setattr(chat_completion, "build_llm_port", lambda: _FakeLLM(_search_turns()))
    req = ChatCompletionRequest(messages=[{"role": "user", "content": "find"}], model="m")
    return [e async for e in run_chat_completion_streaming(req, user_id="")]


async def test_tool_result_frame_carries_gate_passed_citations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = await _search_stream_events(monkeypatch)
    (frame,) = [e for e in events if e["type"] == "tool_result"]
    assert frame["citations"] == [{"title": "Src", "url": "https://src.example/p", "snippet": "sn"}]


async def test_withheld_result_frame_carries_no_citations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_gate = chat_completion.gate_untrusted

    async def gate(payload: object, **kwargs: Any) -> GateDecision:
        if kwargs.get("boundary") == "tool_result":
            return GateDecision(allowed=False, reason="injection", boundary="tool_result")
        return await real_gate(payload, **kwargs)

    monkeypatch.setattr(chat_completion, "gate_untrusted", gate)
    events = await _search_stream_events(monkeypatch)
    (frame,) = [e for e in events if e["type"] == "tool_result"]
    assert "citations" not in frame
    assert frame["summary"] == "Result withheld by security gate"


# --------------------------------------------------------------------------- #
# (B) typed client context
# --------------------------------------------------------------------------- #

_CTX = {
    "view": "home",
    "route": "/home",
    "visible_panels": ["attention", "goals", "attention"],
    "selection": {"kind": "goal", "id": "g-1", "label": "Ship v1"},
}


def test_client_context_model_is_strict_and_bounded() -> None:
    ctx = ChatClientContext.model_validate(_CTX)
    assert ctx.visible_panels == ["attention", "goals"]  # de-duplicated, order kept
    bad = [
        {**_CTX, "surprise": 1},  # unknown key — not silently dropped
        {**_CTX, "view": "Home Page"},
        {**_CTX, "route": "https://evil.example/"},
        {**_CTX, "route": "/home?x=1"},
        {**_CTX, "visible_panels": [f"p{i}" for i in range(13)]},
        {**_CTX, "visible_panels": ["Not A Slug"]},
        {**_CTX, "selection": {"kind": "goal", "id": "g", "content": "body"}},
        {**_CTX, "selection": {"kind": "goal", "id": "x" * 129}},
        {**_CTX, "view": 3},
    ]
    for raw in bad:
        with pytest.raises(ValidationError):
            ChatClientContext.model_validate(raw)
