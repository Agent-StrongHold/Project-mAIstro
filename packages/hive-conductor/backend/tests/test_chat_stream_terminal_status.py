"""#3144: the shipped chat stream's terminal status is truthful and replayable from the canonical Run.

Driven through the shipped routes on a real embedded Container with the
in-memory Run store — the same harness `test_chat_run_admission.py` uses; no
PostgreSQL leg of this file exists yet (the hive conftest pins `memory://` and
no CI producer offers the suite a database). The model is faked only at its
HTTP boundary: `build_llm_port` builds the real `HttpOpenAIProtocolLLM`, and
the socket underneath it is an `httpx.MockTransport`.

The contract under test: a stream's final `done` frame carries a typed
`status` derived from the canonical Run's terminal state, correlated to the
exact Run/turn. A provider failure, a cancellation, or a transport EOF alone
is never a successful assistant turn, and a reconnect never admits a second
Run for a turn that is still in flight.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from services import chat_runs, conversation_sessions, default_workspace, workspace_authority

from maistro.container import Container, create_container
from maistro.http import override_transport
from maistro.identity import Principal
from maistro.runs.model import RunStatus
from maistro.types import AgentConfig

USER = "user"


@pytest.fixture
def container(monkeypatch: pytest.MonkeyPatch) -> Iterator[Container]:
    from services.engine import get_engine

    built = asyncio.run(
        create_container(
            AgentConfig(
                router_api_key="test-key",
                database_url="memory://",
                litellm_url="https://gateway.invalid",
                litellm_key="test-gateway-key",
            )
        )
    )
    monkeypatch.setattr(get_engine(), "_agent_port", SimpleNamespace(container=built))
    chat_runs.reset_for_tests()
    default_workspace.reset_for_tests()
    conversation_sessions.reset_for_tests()
    yield built
    chat_runs.reset_for_tests()
    default_workspace.reset_for_tests()
    conversation_sessions.reset_for_tests()


class _Gateway:
    """The model gateway's socket: records every request, answers or fails."""

    def __init__(self, *, content: str = "hello", status: int = 200) -> None:
        self.requests: list[dict[str, Any]] = []
        self._content = content
        self._status = status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content or b"{}"))
        if self._status != 200:
            return httpx.Response(self._status, json={"error": "upstream"})
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": self._content}}]}
        )


@pytest.fixture
def gateway(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Gateway]:
    monkeypatch.setenv("LITELLM_API_BASE", "https://gateway.invalid")
    monkeypatch.setenv("LITELLM_PROXY_KEY", "k")
    fake = _Gateway()
    with override_transport(httpx.MockTransport(fake)):
        yield fake


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def _principal() -> Any:
    return SimpleNamespace(state=SimpleNamespace(principal=Principal(user_id=USER)))


def _workspace(owner: str = USER, name: str = "Ops") -> str:
    view = _run(
        workspace_authority.create_workspace(
            creator_user_id=owner,
            name=name,
            persona_template_id="personal",
            checklist=[],
            theme_id="default",
            voice_tone_override=None,
        )
    )
    return view.id


def _root_project(container: Container, workspace_id: str) -> str:
    async def _create() -> str:
        root = await container.project_scope_store.create_root(workspace_id)
        return str(root.project_id)

    return _run(_create())


def _runs_in(container: Container, workspace_id: str) -> list[Any]:
    async def _read() -> list[Any]:
        return [
            run
            for status in RunStatus
            for run in await container.run_store.list_by_status(status, workspace_id=workspace_id)
        ]

    return _run(_read())


def _stream_req(**extra: Any) -> Any:
    from models.schemas import ChatCompletionRequest

    return ChatCompletionRequest(messages=[{"role": "user", "content": "hi"}], model="m", **extra)


async def _collect_stream(response: Any) -> list[dict[str, Any]]:
    """Read a StreamingResponse's body and decode every SSE data frame."""
    frames: list[dict[str, Any]] = []
    async for chunk in response.body_iterator:
        text = chunk.decode("utf-8") if isinstance(chunk, (bytes, bytearray)) else str(chunk)
        for line in text.splitlines():
            if line.startswith("data: "):
                frames.append(json.loads(line[len("data: ") :]))
    return frames


def _terminal(frames: list[dict[str, Any]]) -> dict[str, Any]:
    """The one terminal `done` frame of a stream, or a clear failure."""
    done = [f for f in frames if f.get("type") == "done"]
    assert len(done) == 1, f"expected exactly one terminal frame, got {done!r}"
    return done[0]


def _session(workspace_id: str) -> Any:
    return _run(conversation_sessions.create(USER, workspace_id, "t"))


# --------------------------------------------------------------------------- #
# Typed terminal frames
# --------------------------------------------------------------------------- #


@pytest.mark.contract("behavioral")
def test_success_stream_emits_completed_terminal_frame_correlated_to_its_run(
    container: Container, gateway: _Gateway
) -> None:
    from routes import chat

    ws = _workspace()

    async def _turn() -> list[dict[str, Any]]:
        response = await chat.stream_complete(
            _stream_req(turn_id="turn-ok", workspace_id=ws), _principal()
        )
        return await _collect_stream(response)

    frames = _run(_turn())

    terminal = _terminal(frames)
    assert terminal["status"] == "completed", f"success must say completed: {terminal!r}"
    assert terminal["content"] == "hello"
    assert terminal["turn_id"] == "turn-ok"
    run_id = terminal["run_id"]
    run = _run(container.run_store.get_run(run_id))
    assert run is not None and run.status is RunStatus.COMPLETED
    receipt = chat._lookup_turn_receipt(USER, "turn-ok")
    assert receipt is not None and receipt["status"] == "completed"
    assert receipt["run_id"] == run_id


@pytest.mark.contract("behavioral")
def test_provider_failure_emits_failed_terminal_frame_without_a_fabricated_answer(
    container: Container, gateway: _Gateway
) -> None:
    from routes import chat

    gateway._status = 500

    async def _turn() -> list[dict[str, Any]]:
        response = await chat.stream_complete(_stream_req(turn_id="turn-fail"), _principal())
        return await _collect_stream(response)

    frames = _run(_turn())

    terminal = _terminal(frames)
    assert terminal["status"] == "failed", f"provider failure must say failed: {terminal!r}"
    assert terminal.get("error"), "the typed failure must name its category"
    assert not terminal.get("content"), (
        "a failed turn must not ship error text as assistant content "
        "(catch-to-success or error-as-answer is the regression this pins)"
    )
    run_id = terminal["run_id"]
    run = _run(container.run_store.get_run(run_id))
    assert run is not None and run.status is RunStatus.FAILED
    receipt = chat._lookup_turn_receipt(USER, "turn-fail")
    assert receipt is not None and receipt["status"] == "failed"
    assert receipt["content"] is None


@pytest.mark.contract("behavioral")
def test_provider_failure_leaves_no_successful_transcript_turn(
    container: Container, gateway: _Gateway
) -> None:
    """The error text is `content` nowhere — not a transcript assistant turn."""
    from routes import chat

    ws = _workspace()
    session = _session(ws)

    async def _turn() -> list[dict[str, Any]]:
        response = await chat.stream_complete(
            _stream_req(turn_id="turn-fail-2", workspace_id=ws, session_id=session.session_id),
            _principal(),
        )
        return await _collect_stream(response)

    gateway._status = 500
    frames = _run(_turn())

    assert _terminal(frames)["status"] == "failed"
    refreshed = _run(conversation_sessions.get(USER, session.session_id))
    assert refreshed is not None
    record, history = refreshed
    assistant = [m for m in history if m.get("role") == "assistant"]
    assert assistant == [], f"a failed turn must not enter the transcript: {assistant!r}"
    assert record.session_id == session.session_id


# --------------------------------------------------------------------------- #
# Disconnect, cancellation, reconnect
# --------------------------------------------------------------------------- #


@pytest.mark.contract("behavioral")
def test_disconnect_before_the_terminal_frame_cancels_the_turn_and_reports_it(
    container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A transport EOF alone is never success: the Run records the truth."""
    from routes import chat

    entered = asyncio.Event()
    disconnect = asyncio.Event()

    class _BlockingGateway:
        def __init__(self) -> None:
            self.requests: list[dict[str, Any]] = []

        async def __call__(self, request: httpx.Request) -> httpx.Response:
            self.requests.append(json.loads(request.content or b"{}"))
            entered.set()
            await disconnect.wait()
            return httpx.Response(
                200, json={"choices": [{"message": {"role": "assistant", "content": "late"}}]}
            )

    async def _turn() -> list[dict[str, Any]]:
        with override_transport(httpx.MockTransport(_BlockingGateway())):
            monkeypatch.setenv("LITELLM_API_BASE", "https://gateway.invalid")
            monkeypatch.setenv("LITELLM_PROXY_KEY", "k")
            response = await chat.stream_complete(_stream_req(turn_id="turn-disc"), _principal())

            async def _receive() -> dict[str, Any]:
                # The client hangs up while the provider is still mid-answer:
                # disconnect before the terminal frame.
                await disconnect.wait()
                return {"type": "http.disconnect"}

            sent: list[dict[str, Any]] = []

            async def _send(message: dict[str, Any]) -> None:
                sent.append(message)

            scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
            with contextlib.suppress(Exception, asyncio.TimeoutError):
                await asyncio.wait_for(response(scope, _receive, _send), timeout=5)
            return sent

    default = _run(default_workspace.resolve_default_workspace(USER))
    sent = _run(_turn())
    (run,) = _runs_in(container, default.id)
    assert run.status is RunStatus.CANCELLED, (
        f"a disconnected turn is not a successful turn: {run.status}"
    )
    receipt = chat._lookup_turn_receipt(USER, "turn-disc")
    assert receipt is not None and receipt["status"] == "cancelled"
    bodies = [m.get("body", b"") for m in sent if m.get("type") == "http.response.body"]
    joined = b"".join(b if isinstance(b, bytes) else str(b).encode() for b in bodies)
    assert b'"completed"' not in joined, f"no success may survive a disconnect: {joined!r}"


@pytest.mark.contract("behavioral")
def test_in_flight_reconnect_resolves_the_same_run_and_never_admits_a_second(
    container: Container, gateway: _Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reconnect resolves the same durable Run, not a new attempt by default."""
    from routes import chat

    real_execute = chat.execute_turn
    release = asyncio.Event()

    async def _blocked(turn: Any, messages: Any, call: Any) -> dict[str, Any]:
        await release.wait()
        return await real_execute(turn, messages, call)

    monkeypatch.setattr(chat, "execute_turn", _blocked)

    async def _turn() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        first = await chat.stream_complete(_stream_req(turn_id="turn-retry"), _principal())
        first_task = asyncio.create_task(_collect_stream(first))
        # Let the first stream reach its blocked execution.
        for _ in range(50):
            await asyncio.sleep(0)
        # The reconnect: same actor, same turn_id, while the first is in flight.
        # Bounded: a server that hangs a reconnect instead of resolving it is
        # the defect under test, and a hung test proves nothing.
        try:
            second = await asyncio.wait_for(
                chat.stream_complete(_stream_req(turn_id="turn-retry"), _principal()),
                timeout=3,
            )
            second_frames = await asyncio.wait_for(_collect_stream(second), timeout=3)
        except TimeoutError:
            release.set()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(first_task, timeout=5)
            raise AssertionError("the reconnect hung instead of resolving the same Run") from None
        release.set()
        return await asyncio.wait_for(first_task, timeout=5), second_frames

    default = _run(default_workspace.resolve_default_workspace(USER))
    first_frames, second_frames = _run(_turn())

    runs = _runs_in(container, default.id)
    assert len(runs) == 1, f"a reconnect must not admit a second Run: {[r.run_id for r in runs]}"
    reconnect = _terminal(second_frames)
    assert reconnect["status"] == "pending", (
        f"an in-flight reconnect must say pending, not success: {reconnect!r}"
    )
    assert reconnect.get("run_id") == runs[0].run_id
    final = _terminal(first_frames)
    assert final["status"] == "completed"
    assert final["run_id"] == runs[0].run_id
    receipt = chat._lookup_turn_receipt(USER, "turn-retry")
    assert receipt is not None and receipt["status"] == "completed"


@pytest.mark.contract("behavioral")
def test_completed_turn_replays_its_own_terminal_frame_not_a_new_attempt(
    container: Container, gateway: _Gateway
) -> None:
    """Duplicate terminal: the replay is the same Run's truth, deduplicated."""
    from routes import chat

    ws = _workspace()
    session = _session(ws)

    async def _turn() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        req = _stream_req(turn_id="turn-twice", workspace_id=ws, session_id=session.session_id)
        first = await _collect_stream(await chat.stream_complete(req, _principal()))
        second = await _collect_stream(await chat.stream_complete(req, _principal()))
        return first, second

    first_frames, second_frames = _run(_turn())

    runs = _runs_in(container, ws)
    assert len(runs) == 1, f"a replay must not admit a second Run: {[r.run_id for r in runs]}"
    replay = _terminal(second_frames)
    assert replay["status"] == "completed"
    assert replay.get("deduplicated") is True
    assert replay["run_id"] == _terminal(first_frames)["run_id"] == runs[0].run_id
    assert gateway.requests, "the first attempt really did call the model"
    assert len(gateway.requests) == 1, "a replay must never re-call the model"
    refreshed = _run(conversation_sessions.get(USER, session.session_id))
    assert refreshed is not None
    _record, history = refreshed
    assistant = [m for m in history if m.get("role") == "assistant"]
    assert len(assistant) == 1, f"the replay must not duplicate the transcript: {assistant!r}"


# --------------------------------------------------------------------------- #
# Canonical truth on the status endpoint
# --------------------------------------------------------------------------- #


@pytest.mark.contract("behavioral")
def test_turn_status_reports_the_canonical_run_not_just_the_ring(
    container: Container, gateway: _Gateway, authed_client: Any
) -> None:
    from routes import chat

    ws = _workspace()

    async def _fail_turn() -> str:
        response = await chat.stream_complete(
            _stream_req(turn_id="turn-canonical", workspace_id=ws), _principal()
        )
        return str(_terminal(await _collect_stream(response))["run_id"])

    gateway._status = 500
    run_id = _run(_fail_turn())

    r = authed_client.get("/v1/chat/turns/turn-canonical")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "failed"
    assert body["run_id"] == run_id
    run = _run(container.run_store.get_run(run_id))
    assert run is not None and run.status is RunStatus.FAILED


@pytest.mark.contract("behavioral")
def test_turn_status_of_an_unknown_turn_is_still_404(authed_client: Any) -> None:
    r = authed_client.get(f"/v1/chat/turns/{uuid.uuid4()}")
    assert r.status_code == 404


class _CannedRunStore:
    """A Run store whose `get_run` answers with one canned status, or nothing."""

    def __init__(self, status: RunStatus | None) -> None:
        self._status = status

    async def get_run(self, run_id: str) -> Any:
        return None if self._status is None else SimpleNamespace(status=self._status)


@pytest.mark.contract("behavioral")
def test_turn_status_of_a_run_the_retention_window_swept_keeps_the_recorded_word(
    container: Container, authed_client: Any
) -> None:
    """The receipt ring outlives the Run row: a swept Run is not re-derived.

    The store's silence over a missing row is read as neither success nor a
    fresh attempt — the receipt's own recorded status stands in, so a turn that
    failed stays failed and one that completed stays completed.
    """
    from routes import chat

    swept = str(uuid.uuid4())
    assert _run(container.run_store.get_run(swept)) is None, "the fixture must name a forgotten Run"
    chat._record_turn_receipt(USER, "turn-swept-failed", status="failed", run_id=swept)
    chat._record_turn_receipt(USER, "turn-swept-completed", status="completed", run_id=swept)

    failed = authed_client.get("/v1/chat/turns/turn-swept-failed")
    completed = authed_client.get("/v1/chat/turns/turn-swept-completed")

    assert failed.status_code == 200 and completed.status_code == 200
    assert failed.json()["status"] == "failed", (
        f"a swept failed Run must not read as success: {failed.json()!r}"
    )
    assert completed.json()["status"] == "completed"
    assert {failed.json()["run_id"], completed.json()["run_id"]} == {swept}


@pytest.mark.contract("behavioral")
def test_turn_status_read_failure_never_promotes_a_failed_turn_to_success(
    container: Container, gateway: _Gateway, authed_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Run store that cannot answer is not a success: the receipt's word stands."""
    from routes import chat

    async def _fail_turn() -> str:
        response = await chat.stream_complete(_stream_req(turn_id="turn-read-fail"), _principal())
        return str(_terminal(await _collect_stream(response))["run_id"])

    gateway._status = 500
    run_id = _run(_fail_turn())
    assert _run(container.run_store.get_run(run_id)).status is RunStatus.FAILED

    async def _unreachable(run_id: str) -> Any:
        raise ConnectionError("run store unavailable")

    monkeypatch.setattr(container.run_store, "get_run", _unreachable)

    r = authed_client.get("/v1/chat/turns/turn-read-fail")

    assert r.status_code == 200
    assert r.json()["status"] == "failed", (
        f"an unreadable Run store must not turn a failed turn into a success: {r.json()!r}"
    )
    assert r.json()["run_id"] == run_id


@pytest.mark.contract("behavioral")
def test_canonical_turn_status_maps_every_run_state_onto_exactly_one_turn_status() -> None:
    """The projection is total, and exactly one Run state is a successful turn."""
    expected = {
        RunStatus.COMPLETED: chat_runs.TURN_COMPLETED,
        RunStatus.CANCELLED: chat_runs.TURN_CANCELLED,
        RunStatus.FAILED: chat_runs.TURN_FAILED,
        RunStatus.TIMED_OUT: chat_runs.TURN_FAILED,
        RunStatus.CREATED: chat_runs.TURN_PENDING,
        RunStatus.QUEUED: chat_runs.TURN_PENDING,
        RunStatus.RUNNING: chat_runs.TURN_PENDING,
        RunStatus.WAITING: chat_runs.TURN_PENDING,
        RunStatus.PAUSED: chat_runs.TURN_PENDING,
    }
    assert set(expected) == set(RunStatus), (
        "a new Run state must be classified here, not fall through"
    )

    projected = {
        status: _run(
            chat_runs.canonical_turn_status(
                SimpleNamespace(run_store=_CannedRunStore(status)), "run-1", "fallback"
            )
        )
        for status in RunStatus
    }

    assert projected == expected
    assert set(projected.values()) == {
        chat_runs.TURN_COMPLETED,
        chat_runs.TURN_FAILED,
        chat_runs.TURN_CANCELLED,
        chat_runs.TURN_PENDING,
    }
    successes = [
        status
        for status, turn_status in projected.items()
        if turn_status == chat_runs.TURN_COMPLETED
    ]
    assert successes == [RunStatus.COMPLETED], "only a completed Run is a successful turn"
    assert "fallback" not in projected.values(), (
        "a store that answers is never overridden by the fallback"
    )


@pytest.mark.contract("behavioral")
def test_canonical_turn_status_without_a_run_to_read_returns_the_callers_word() -> None:
    """No Run id, no Run store, or no container at all: the caller's recorded word.

    The guards never invent a status — not success, not failure — they hand
    back exactly the observation the caller recorded, whatever it was.
    """
    for recorded in ("completed", "failed", "cancelled", "pending"):
        without_run_id = _run(
            chat_runs.canonical_turn_status(
                SimpleNamespace(run_store=_CannedRunStore(RunStatus.COMPLETED)), "", recorded
            )
        )
        without_run_store = _run(
            chat_runs.canonical_turn_status(SimpleNamespace(), "run-1", recorded)
        )
        without_container = _run(chat_runs.canonical_turn_status(None, "run-1", recorded))
        assert [without_run_id, without_run_store, without_container] == [recorded] * 3, (
            f"a missing Run to read must hand back {recorded!r} unchanged"
        )


# --------------------------------------------------------------------------- #
# Project binding is fixed before the stream (stale Project event half)
# --------------------------------------------------------------------------- #


@pytest.mark.contract("behavioral")
def test_terminal_frame_and_receipt_carry_the_binding_fixed_before_the_stream(
    container: Container, gateway: _Gateway
) -> None:
    from routes import chat

    ws = _workspace()
    project = _root_project(container, ws)

    async def _turn() -> list[dict[str, Any]]:
        response = await chat.stream_complete(
            _stream_req(turn_id="turn-proj", workspace_id=ws, project_id=project), _principal()
        )
        return await _collect_stream(response)

    frames = _run(_turn())

    terminal = _terminal(frames)
    assert terminal.get("project_id") == project, (
        f"the terminal frame must carry the binding fixed at admission: {terminal!r}"
    )
    receipt = chat._lookup_turn_receipt(USER, "turn-proj")
    assert receipt is not None and receipt.get("project_id") == project
