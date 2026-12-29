"""Tests for the OpenAI-compatible /v1/chat/completions endpoint.

Evidence: Open WebUI talks to maistro-engine via the OpenAI chat-completions
contract. Both streaming (SSE) and non-streaming modes must translate
conductor errors (timeout, LLM provider error, generic exception) into the
correct HTTP status / SSE error event.

Every case here is a contract case, and every one of them survives #142
unchanged — the turn now reaches the conductor through
`Container.route_request` rather than by calling `run_task` directly, and the
status codes, the SSE error events and the response shapes are all the same.
Two mechanical changes were needed: a Container has to be installed for the
endpoint to route through, and `run_task` is patched where `ConductorAgent`
imports it rather than where this module used to.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from maistro.agents.types import ConductorOutput, LLMProviderError
from maistro.container import create_container
from maistro.runs.chat_execution import ATTEMPT_AGENT_KEY
from maistro.runs.chat_refusal import ChatTurnRefused
from maistro.runs.concurrency import RunConcurrencyExceeded
from maistro.runs.model import TERMINAL_RUN_STATUSES, AttemptStatus, RunStatus
from maistro.runs.store_boundary import RunStoreBoundary
from maistro.types.config import AgentConfig
from maistro_server.api import chat_completions as chat_api
from maistro_server.api import runs as runs_api
from maistro_server.api.chat_completions import (
    RUN_ID_HEADER,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatMessage,
    Choice,
    DeltaMessage,
    StreamChoice,
    Usage,
    _admit_turn,
    _answer,
    _answer_of,
    _auth_context,
    _close_if_open,
    _extract_user_message,
    _left_for_recovery,
    _route,
    _stream_conductor_response,
    _stream_turn,
    chat_completions,
)
from maistro_server.conductor_agent import CONDUCTOR_AGENT_NAME, ConductorAgent
from maistro_server.main import app

#: Where `ConductorAgent` looks the executor up, and therefore where a patch
#: has to land. Named once so a rename cannot leave a patch pointing at a
#: module that no longer calls it — which would silently run the real thing.
RUN_TASK = "maistro_server.conductor_agent.run_task"


@pytest.fixture(autouse=True)
async def _routed() -> Iterator[None]:
    """A Container for the endpoint to route through (#142).

    Autouse because it is now part of what "the endpoint exists" means: without
    one, every request here raises before reaching the behaviour under test.
    Real rather than faked — these are contract tests, and a fake pipeline
    would let the contract pass while the pipeline did not.
    """
    container = await create_container(AgentConfig(router_api_key="test-key"))
    container.agents = {CONDUCTOR_AGENT_NAME: ConductorAgent()}  # type: ignore[dict-item]
    chat_api.configure_container(container)
    runs_api.configure_run_store(container.run_store)
    # The configured Workspace and its "dev" owner membership come from
    # create_container itself now (#1152), so the boundary the routes answer
    # through has its membership rows without a test-side bootstrap.
    runs_api.configure_run_boundary(
        RunStoreBoundary(
            container.run_store, container.workspace_store, container.project_scope_store
        )
    )
    try:
        yield
    finally:
        chat_api.configure_container(None)
        runs_api.configure_run_store(None)
        runs_api.configure_run_boundary(None)


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _output(answer: str = "the answer") -> ConductorOutput:
    return ConductorOutput(final_answer=answer, success=True)


class TestExtractUserMessage:
    def test_extracts_last_user_message(self) -> None:
        req = ChatCompletionRequest(
            messages=[
                ChatMessage(role="system", content="be helpful"),
                ChatMessage(role="user", content="first"),
                ChatMessage(role="assistant", content="reply"),
                ChatMessage(role="user", content="second"),
            ]
        )
        assert _extract_user_message(req) == "second"

    def test_defaults_when_no_user_message(self) -> None:
        req = ChatCompletionRequest(messages=[ChatMessage(role="system", content="x")])
        assert _extract_user_message(req) == "No task specified"

    def test_skips_user_message_with_none_content(self) -> None:
        req = ChatCompletionRequest(
            messages=[
                ChatMessage(role="user", content="real"),
                ChatMessage(role="user", content=None),
            ]
        )
        assert _extract_user_message(req) == "real"


class TestNonStreamingChatCompletions:
    def test_returns_conductor_answer(self, client: TestClient) -> None:
        with patch(
            RUN_TASK,
            AsyncMock(return_value=_output("42")),
        ):
            response = client.post(
                "/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "what is the answer"}]},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["object"] == "chat.completion"
        assert data["choices"][0]["message"]["content"] == "42"
        assert data["choices"][0]["message"]["role"] == "assistant"
        assert data["choices"][0]["finish_reason"] == "stop"

    def test_falls_back_when_no_final_answer(self, client: TestClient) -> None:
        with patch(
            RUN_TASK,
            AsyncMock(return_value=ConductorOutput(final_answer="", success=True)),
        ):
            response = client.post(
                "/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "hi"}]},
            )
        assert response.status_code == 200
        assert response.json()["choices"][0]["message"]["content"] == "Task completed successfully."

    def test_timeout_returns_504(self, client: TestClient) -> None:
        with patch(
            RUN_TASK,
            AsyncMock(side_effect=TimeoutError()),
        ):
            response = client.post(
                "/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "hi"}]},
            )
        assert response.status_code == 504
        assert response.json()["error"]["message"] == "LLM call timed out"

    def test_llm_provider_error_returns_502(self, client: TestClient) -> None:
        with patch(
            RUN_TASK,
            AsyncMock(side_effect=LLMProviderError("upstream blew up")),
        ):
            response = client.post(
                "/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "hi"}]},
            )
        assert response.status_code == 502
        # Upstream detail must NOT be echoed to the client (June audit 3.5);
        # it belongs in the server log only.
        message = response.json()["error"]["message"]
        assert "upstream blew up" not in message
        assert message == "LLM provider error"

    def test_generic_exception_returns_500(self, client: TestClient) -> None:
        with patch(
            RUN_TASK,
            AsyncMock(side_effect=RuntimeError("kaboom")),
        ):
            response = client.post(
                "/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "hi"}]},
            )
        assert response.status_code == 500
        assert response.json()["error"]["message"] == "Internal server error"

    def test_model_field_echoed(self, client: TestClient) -> None:
        with patch(
            RUN_TASK,
            AsyncMock(return_value=_output("ok")),
        ):
            response = client.post(
                "/v1/chat/completions",
                json={
                    "model": "maistro-tier-3",
                    "messages": [{"role": "user", "content": "hi"}],
                },
            )
        assert response.json()["model"] == "maistro-tier-3"

    def test_completed_turn_is_visible_through_the_run_node_endpoint(
        self, client: TestClient
    ) -> None:
        """The public chat seam must leave evidence the public Run API can read."""
        with patch(
            RUN_TASK,
            AsyncMock(return_value=_output("recorded")),
        ):
            response = client.post(
                "/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "record this"}]},
            )

        assert response.status_code == 200
        run_id = response.json()["run_id"]
        node_runs = client.get(f"/v1/runs/{run_id}/node-runs")

        assert node_runs.status_code == 200
        body = node_runs.json()
        assert len(body) == 1
        assert body[0]["status"] == "completed"

    async def test_the_node_run_names_the_attempt_and_the_agent_that_ran(
        self, client: TestClient
    ) -> None:
        """ADR-082526-7f02: the Attempt answers which agent ran, so it must be readable."""
        with patch(RUN_TASK, AsyncMock(return_value=_output("recorded"))):
            response = client.post(
                "/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "record this"}]},
            )
        run_id = response.json()["run_id"]

        body = client.get(f"/v1/runs/{run_id}/node-runs").json()

        assert chat_api._container is not None
        store = chat_api._container.run_store
        (node_run,) = await store.list_node_runs(run_id)
        (stored,) = await store.list_attempts(node_run.node_run_id)
        (attempt,) = body[0]["attempts"]
        assert attempt["attempt_id"] == stored.attempt_id
        assert attempt["ordinal"] == 1
        assert attempt["status"] == "completed"
        assert attempt["executor_id"] == "conduit"
        assert attempt["started_at"] is not None
        assert attempt["finished_at"] is not None
        assert stored.result[ATTEMPT_AGENT_KEY] == CONDUCTOR_AGENT_NAME
        assert attempt["agent"] == CONDUCTOR_AGENT_NAME

    def test_a_failed_turns_attempt_is_visible_without_its_error_text(
        self, client: TestClient
    ) -> None:
        """The provider's message can carry its endpoint or key (chat_admission.py)."""
        with patch(RUN_TASK, AsyncMock(side_effect=LLMProviderError("https://secret-endpoint"))):
            response = client.post(
                "/v1/chat/completions",
                json={"stream": True, "messages": [{"role": "user", "content": "hi"}]},
            )
        run_id = response.headers[RUN_ID_HEADER]

        node_runs = client.get(f"/v1/runs/{run_id}/node-runs")

        (attempt,) = node_runs.json()[0]["attempts"]
        assert attempt["status"] == "failed"
        assert "error" not in attempt
        assert "result" not in attempt
        assert "secret-endpoint" not in node_runs.text


class TestAdmissionCompensation:
    def test_failed_pre_route_admission_does_not_strand_a_run(self, client: TestClient) -> None:
        """A vetoed lifecycle write refuses the turn and cancels the Run (#1108).

        Supersedes the best-effort contract this test used to assert: a turn
        whose admission cannot reach RUNNING is refused with a retryable 503
        and never dispatched, and the half-admitted Run is compensated to
        CANCELLED rather than stranded at CREATED/QUEUED.
        """
        container = chat_api._container
        assert container is not None
        inner = container.run_store

        class _VetoQueued:
            def __init__(self) -> None:
                self.veto = True

            def __getattr__(self, name):
                return getattr(inner, name)

            async def transition_run(self, run_id, target, **kwargs):
                if target is RunStatus.QUEUED and self.veto:
                    self.veto = False
                    raise RuntimeError("queue write failed")
                return await inner.transition_run(run_id, target, **kwargs)

        container.run_store = _VetoQueued()
        run_task = AsyncMock(return_value=_output("recovered"))
        with patch(RUN_TASK, run_task):
            response = client.post(
                "/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "hi"}]},
            )

        assert response.status_code == 503
        assert int(response.headers["Retry-After"]) > 0
        run_task.assert_not_awaited()
        statuses = [run.status for run in inner._runs.values()]
        assert statuses
        assert all(status in TERMINAL_RUN_STATUSES for status in statuses)
        assert RunStatus.CANCELLED in statuses


class TestStreamingChatCompletions:
    def _parse_sse(self, body: str) -> list[dict]:
        events = []
        for line in body.splitlines():
            if not line.startswith("data: "):
                continue
            payload = line[len("data: ") :]
            if payload == "[DONE]":
                events.append({"done": True})
                continue
            events.append(json.loads(payload))
        return events

    def test_streams_role_content_and_done(self, client: TestClient) -> None:
        with patch(
            RUN_TASK,
            AsyncMock(return_value=_output("hi there")),
        ):
            response = client.post(
                "/v1/chat/completions",
                json={
                    "stream": True,
                    "messages": [{"role": "user", "content": "say hi"}],
                },
            )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = self._parse_sse(response.text)

        # First event: role chunk.
        assert events[0]["choices"][0]["delta"]["role"] == "assistant"
        # Last two events: finish chunk then [DONE].
        assert events[-2]["choices"][0]["finish_reason"] == "stop"
        assert events[-1] == {"done": True}
        # Content chunks reconstruct the full answer.
        content = "".join(
            e["choices"][0]["delta"].get("content") or "" for e in events[1:-2] if "choices" in e
        )
        assert content == "hi there"

    def test_streaming_timeout_emits_error_event(self, client: TestClient) -> None:
        with patch(
            RUN_TASK,
            AsyncMock(side_effect=TimeoutError()),
        ):
            response = client.post(
                "/v1/chat/completions",
                json={"stream": True, "messages": [{"role": "user", "content": "hi"}]},
            )
        events = self._parse_sse(response.text)
        error_events = [e for e in events if "error" in e]
        assert len(error_events) == 1
        assert error_events[0]["error"]["type"] == "timeout"
        assert events[-1] == {"done": True}

    def test_streaming_llm_provider_error_emits_error_event(self, client: TestClient) -> None:
        with patch(
            RUN_TASK,
            AsyncMock(side_effect=LLMProviderError("nope")),
        ):
            response = client.post(
                "/v1/chat/completions",
                json={"stream": True, "messages": [{"role": "user", "content": "hi"}]},
            )
        events = self._parse_sse(response.text)
        error_events = [e for e in events if "error" in e]
        assert len(error_events) == 1
        assert error_events[0]["error"]["type"] == "upstream_error"

    def test_streaming_generic_exception_emits_internal_error_event(
        self, client: TestClient
    ) -> None:
        with patch(
            RUN_TASK,
            AsyncMock(side_effect=RuntimeError("boom")),
        ):
            response = client.post(
                "/v1/chat/completions",
                json={"stream": True, "messages": [{"role": "user", "content": "hi"}]},
            )
        events = self._parse_sse(response.text)
        error_events = [e for e in events if "error" in e]
        assert len(error_events) == 1
        assert error_events[0]["error"]["type"] == "internal_error"

    def test_streaming_chunks_long_answer(self, client: TestClient) -> None:
        long_answer = "x" * 45  # STREAM_CHUNK_SIZE is 20, so this spans 3 chunks.
        with patch(
            RUN_TASK,
            AsyncMock(return_value=_output(long_answer)),
        ):
            response = client.post(
                "/v1/chat/completions",
                json={"stream": True, "messages": [{"role": "user", "content": "hi"}]},
            )
        events = self._parse_sse(response.text)
        content_events = [
            e for e in events if "choices" in e and e["choices"][0]["delta"].get("content")
        ]
        assert len(content_events) == 3
        reconstructed = "".join(e["choices"][0]["delta"]["content"] for e in content_events)
        assert reconstructed == long_answer


async def _assert_chat_stream_and_error_logging_contracts(
    fake_run: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # _stream_conductor_response / _stream_turn with run=None vs run present (L423, L439, L440)
    closed_runs: list[object] = []

    async def _record_close(r: object) -> None:
        closed_runs.append(r)

    async def _ok_route(*_a: object, **_kw: object) -> tuple[str, str]:
        return ("hi", "stop")

    monkeypatch.setattr(chat_api, "_close_if_open", _record_close)
    monkeypatch.setattr(chat_api, "_route", _ok_route)
    req_simple = ChatCompletionRequest(messages=[ChatMessage(role="user", content="x" * 120)])
    chunks_no_run = [c async for c in _stream_conductor_response(req_simple, None, None)]
    assert closed_runs == []
    first_chunk_no_run = json.loads(chunks_no_run[0].removeprefix("data: ").strip())
    assert first_chunk_no_run["run_id"] is None
    assert len(first_chunk_no_run["id"]) == len("chatcmpl-") + 8

    chunks_with_run = [
        c
        async for c in _stream_conductor_response(req_simple, None, fake_run)  # type: ignore[arg-type]
    ]
    assert closed_runs == [fake_run]
    first_chunk_run = json.loads(chunks_with_run[0].removeprefix("data: ").strip())
    assert first_chunk_run["run_id"] == "r-close"

    # All 8 error logging paths record identifiers only, never message content.
    log_calls: list[tuple[str, str, dict[str, object]]] = []
    spy_logger = SimpleNamespace(
        error=lambda ev, **kw: log_calls.append(("error", ev, kw)),
        exception=lambda ev, **kw: log_calls.append(("exception", ev, kw)),
        warning=lambda ev, **kw: log_calls.append(("warning", ev, kw)),
    )
    monkeypatch.setattr(chat_api, "logger", spy_logger)

    errors: list[Exception] = [
        TimeoutError("t"),
        LLMProviderError("p"),
        ChatTurnRefused("refused"),
        RuntimeError("boom"),
    ]
    for err in errors:

        async def _fail_route(*_a: object, _err: Exception = err, **_kw: object) -> tuple[str, str]:
            raise _err

        monkeypatch.setattr(chat_api, "_route", _fail_route)
        log_calls.clear()
        _ = [c async for c in _stream_turn(req_simple, None, fake_run)]  # type: ignore[arg-type]
        assert len(log_calls) == 1
        assert "user_msg" not in log_calls[0][2]
        assert "x" * 20 not in str(log_calls[0][2])
        if isinstance(err, ChatTurnRefused):
            assert log_calls[0][2]["exc_info"] is True

        async def _admit_ok(*_a: object, **_kw: object) -> object:
            return fake_run

        monkeypatch.setattr(chat_api, "_admit_turn", _admit_ok)
        log_calls.clear()
        fake_http = SimpleNamespace(state=SimpleNamespace(request_id="req-1"))
        with pytest.raises(HTTPException):
            await chat_completions(req_simple, None, fake_http)  # type: ignore[arg-type]
        assert len(log_calls) == 1
        assert "user_msg" not in log_calls[0][2]
        assert "x" * 20 not in str(log_calls[0][2])
        if isinstance(err, ChatTurnRefused):
            assert log_calls[0][2]["exc_info"] is True


@pytest.mark.asyncio
async def test_chat_completions_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exact contracts for defaults, signatures, recovery guard, cleanup, and error logging."""
    # Model defaults & ID lengths (L125, L131-133, L137, L155)
    choice = Choice(message=ChatMessage(role="assistant", content="ok"))
    assert choice.index == 0
    usage = Usage()
    assert (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens) == (0, 0, 0)
    resp_model = ChatCompletionResponse(choices=[choice])
    assert len(resp_model.id) == len("chatcmpl-") + 8
    assert StreamChoice(delta=DeltaMessage()).index == 0

    # Keyword-only signatures (L215, L271, L403, L435, L554)
    kw = inspect.Parameter.KEYWORD_ONLY
    for fn in (_admit_turn, _route, _stream_conductor_response, _stream_turn):
        assert inspect.signature(fn).parameters["request_id"].kind is kw
    assert inspect.signature(_answer).parameters["finish_reason"].kind is kw

    # _extract_user_message (L176: non-interned "user" + role > "user")
    non_interned_user = "".join(["u", "s", "e", "r"])
    req_roles = ChatCompletionRequest(
        messages=[
            ChatMessage(role=non_interned_user, content="real-user"),
            ChatMessage(role="z_system", content="not-user"),
        ]
    )
    assert _extract_user_message(req_roles) == "real-user"

    # _auth_context (L192)
    assert _auth_context(None) is None
    auth_ctx = _auth_context(SimpleNamespace(user_id="u-1", roles=("member",)))  # type: ignore[arg-type]
    assert auth_ctx is not None
    assert auth_ctx.user_id == "u-1"

    # _admit_turn: dispatch_pending=True (L252) & RunConcurrencyExceeded -> 429 (L257)
    admit_kwargs: list[dict[str, object]] = []

    async def _fake_admit(*_a: object, **kwargs: object) -> object:
        admit_kwargs.append(dict(kwargs))
        return SimpleNamespace(run_id="r-admit")

    monkeypatch.setattr(chat_api, "_container", SimpleNamespace(_admit_chat_turn=_fake_admit))
    admitted = await _admit_turn(
        ChatCompletionRequest(messages=[ChatMessage(role="user", content="hi")]), None
    )
    assert admitted.run_id == "r-admit"
    assert admit_kwargs[0]["dispatch_pending"] is True

    async def _raise_concurrency(*_a: object, **_kw: object) -> object:
        raise RunConcurrencyExceeded(scope="user", limit=1, active=1)

    monkeypatch.setattr(
        chat_api, "_container", SimpleNamespace(_admit_chat_turn=_raise_concurrency)
    )
    with pytest.raises(HTTPException) as exc_429:
        await _admit_turn(
            ChatCompletionRequest(messages=[ChatMessage(role="user", content="hi")]), None
        )
    assert exc_429.value.status_code == 429

    # _answer_of (L307, L315)
    assert _answer_of(
        {
            "choices": [
                {"message": {"content": "first"}, "finish_reason": 123},
                {"message": {"content": "second"}, "finish_reason": "length"},
            ]
        }
    ) == ("first", "stop")
    assert _answer_of({"choices": []}) == ("", "stop")

    # _left_for_recovery (L354-361)
    class _FakeRunStore:
        def __init__(self, statuses: list[AttemptStatus]) -> None:
            self._statuses = statuses

        async def list_node_runs(self, _run_id: str) -> list[object]:
            return [SimpleNamespace(node_run_id="nr-1")]

        async def list_attempts(self, _nr_id: str) -> list[object]:
            return [SimpleNamespace(status=s) for s in self._statuses]

    assert await _left_for_recovery(_FakeRunStore([]), "r") is False  # type: ignore[arg-type]
    assert await _left_for_recovery(_FakeRunStore([AttemptStatus.FAILED]), "r") is False  # type: ignore[arg-type]
    assert await _left_for_recovery(_FakeRunStore([AttemptStatus.CANCELLED]), "r") is False  # type: ignore[arg-type]
    assert await _left_for_recovery(_FakeRunStore([AttemptStatus.TIMED_OUT]), "r") is False  # type: ignore[arg-type]
    assert await _left_for_recovery(_FakeRunStore([AttemptStatus.RUNNING]), "r") is True  # type: ignore[arg-type]
    assert await _left_for_recovery(_FakeRunStore([AttemptStatus.COMPLETED]), "r") is True  # type: ignore[arg-type]

    # _close_if_open (L375, L378, L395)
    fake_run = SimpleNamespace(run_id="r-close")
    monkeypatch.setattr(chat_api, "_container", None)
    await _close_if_open(fake_run)  # type: ignore[arg-type]

    released: list[object] = []
    monkeypatch.setattr(
        chat_api,
        "_container",
        SimpleNamespace(
            run_store=_FakeRunStore([AttemptStatus.COMPLETED]),
            _release_chat_dispatch=lambda r: released.append(r),
        ),
    )
    await _close_if_open(fake_run)  # type: ignore[arg-type]
    assert released == []

    logged_exc: list[str] = []

    class _BoomStore:
        async def list_node_runs(self, _run_id: str) -> list[object]:
            raise RuntimeError("store down")

    monkeypatch.setattr(chat_api, "_container", SimpleNamespace(run_store=_BoomStore()))
    monkeypatch.setattr(
        chat_api,
        "logger",
        SimpleNamespace(
            exception=lambda event, **_kw: logged_exc.append(event),
            error=lambda *_a, **_kw: None,
            warning=lambda *_a, **_kw: None,
        ),
    )
    await _close_if_open(fake_run)  # type: ignore[arg-type]
    assert logged_exc == ["chat_completions_abandoned_run_close_failed"]
    await _assert_chat_stream_and_error_logging_contracts(fake_run, monkeypatch)
