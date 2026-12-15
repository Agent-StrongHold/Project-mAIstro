"""#1037: conversation-only Hive chat and voice turns run as canonical chat Runs.

Driven through the shipped routes on a real embedded Container (in-memory
stores) bound where the bridge binds it. The model is faked only at its HTTP
boundary: `build_llm_port` builds the real `HttpOpenAIProtocolLLM`, and the
socket underneath it is an `httpx.MockTransport`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from services import chat_runs, default_workspace, workspace_agent, workspace_authority

from maistro.capabilities.invocation import InvocationStatus
from maistro.container import Container, create_container
from maistro.graph import Graph, Node
from maistro.http import override_transport
from maistro.identity import Principal
from maistro.runs.chat_admission import ChatRunAdmitter
from maistro.runs.chat_execution import ChatAttemptExecutor, ChatDispatchUnrecorded
from maistro.runs.concurrency import RunConcurrencyLimits
from maistro.runs.execution import ExecutionLeaseLapsed
from maistro.runs.lifecycle import transition_path
from maistro.runs.model import AttemptStatus, RunStatus
from maistro.runs.store import RunIntegrityError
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
    yield built
    chat_runs.reset_for_tests()
    default_workspace.reset_for_tests()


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
        if request.url.path.endswith("/responses"):
            return httpx.Response(
                200,
                json={
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": self._content}],
                        }
                    ]
                },
            )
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


def _evidence(container: Container, run_id: str) -> tuple[Any, list[Any], list[Any]]:
    async def _read() -> tuple[Any, list[Any], list[Any]]:
        run = await container.run_store.get_run(run_id)
        node_runs = await container.run_store.list_node_runs(run_id)
        attempts = [
            a for nr in node_runs for a in await container.run_store.list_attempts(nr.node_run_id)
        ]
        return run, node_runs, attempts

    return _run(_read())


def _runs_in(container: Container, workspace_id: str) -> list[Any]:
    async def _read() -> list[Any]:
        return [
            run
            for status in RunStatus
            for run in await container.run_store.list_by_status(status, workspace_id=workspace_id)
        ]

    return _run(_read())


def _invocations_for(container: Container, run_id: str) -> list[Any]:
    """Every canonical Invocation persisted under one Run.

    The compatibility client derives each call's effect identity from the
    live correlation, so the Run id is the one stable handle a reader has —
    the same handle the acceptance join (criterion 8) is defined over. This
    reads the ledger; it seeds and mocks nothing.
    """
    store = container.capability_effects.invocation_store
    return sorted(
        (item for item in list(store._items.values()) if item.run_id == run_id),
        key=lambda item: item.invocation_id,
    )


def _complete(client: Any, **extra: Any) -> Any:
    return client.post(
        "/v1/chat/complete",
        json={"messages": [{"role": "user", "content": "hi"}], "model": "m", **extra},
    )


def _stream(client: Any, **extra: Any) -> list[dict[str, Any]]:
    with client.stream(
        "POST",
        "/v1/chat/stream",
        json={"messages": [{"role": "user", "content": "hi"}], "model": "m", **extra},
    ) as r:
        assert r.status_code == 200
        body = "".join(r.iter_text())
    return [
        json.loads(line[len("data: ") :]) for line in body.splitlines() if line.startswith("data: ")
    ]


@pytest.mark.contract("behavioral")
def test_repeated_complete_turns_share_the_workspace_agent_under_distinct_runs(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    ws = _workspace()

    first = _complete(authed_client, workspace_id=ws)
    second = _complete(authed_client, workspace_id=ws)

    assert first.status_code == second.status_code == 200
    assert first.json()["choices"][0]["message"]["content"] == "hello"
    run_ids = [first.json()["run_id"], second.json()["run_id"]]
    assert len(set(run_ids)) == 2
    agent_id = _run(workspace_agent.resolve_workspace_agent(ws)).id
    assert agent_id == f"workspace-agent:{ws}"
    for run_id in run_ids:
        run, node_runs, attempts = _evidence(container, run_id)
        assert run.status is RunStatus.COMPLETED
        assert run.workspace_id == ws
        assert run.actor_principal_id == USER
        assert run.result["answer"] == "hello"
        assert len(node_runs) == 1
        assert len(attempts) == 1
        assert attempts[0].status is AttemptStatus.COMPLETED
        assert attempts[0].result["agent"] == agent_id
    assert first.json()["agent"] == agent_id


@pytest.mark.contract("behavioral")
def test_a_completed_turns_invocation_joins_the_runs_authenticated_actor(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    """#1084 acceptance: the same request joins actor, Run and Invocation.

    The turn's governed Invocation must be correlated to the Run it was
    admitted under and carry the actor that admission authenticated — read
    from the persisted Run, never from request text. Before the fix the
    Invocation recorded an empty actor while its Run carried the principal.
    """
    ws = _workspace()

    r = _complete(authed_client, workspace_id=ws)

    assert r.status_code == 200
    run, _node_runs, _attempts = _evidence(container, r.json()["run_id"])
    assert run.actor_principal_id == USER
    invocations = _invocations_for(container, run.run_id)
    assert len(invocations) == 1
    (invocation,) = invocations
    assert invocation.run_id == run.run_id
    assert invocation.node_run_id
    assert invocation.attempt_id
    assert invocation.actor_id == run.actor_principal_id
    assert invocation.status is InvocationStatus.COMPLETED


@pytest.mark.contract("behavioral")
def test_no_tool_is_offered_or_called_inside_the_run(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    tool = {"type": "function", "function": {"name": "shell", "parameters": {}}}

    r = _complete(authed_client, tools=[tool], tools_scope="anything")

    assert r.status_code == 200
    assert gateway.requests
    assert all("tools" not in sent for sent in gateway.requests)
    _run_obj, node_runs, attempts = _evidence(container, r.json()["run_id"])
    assert len(node_runs) == 1 and len(attempts) == 1


@pytest.mark.contract("behavioral")
def test_turn_without_workspace_lands_in_the_callers_default_workspace(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    r = _complete(authed_client)

    assert r.status_code == 200
    default = _run(default_workspace.resolve_default_workspace(USER))
    run, _node_runs, attempts = _evidence(container, r.json()["run_id"])
    assert run.workspace_id == default.id
    assert attempts[0].result["agent"] == f"workspace-agent:{default.id}"


@pytest.mark.contract("behavioral")
def test_named_workspace_the_caller_is_not_a_member_of_files_nothing_there(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    foreign = _workspace(owner="someone-else")

    r = _complete(authed_client, workspace_id=foreign)

    assert r.status_code == 200
    assert _runs_in(container, foreign) == []
    default = _run(default_workspace.resolve_default_workspace(USER))
    run, _node_runs, attempts = _evidence(container, r.json()["run_id"])
    assert run.workspace_id == default.id
    assert attempts[0].result["agent"] == f"workspace-agent:{default.id}"


@pytest.mark.contract("behavioral")
def test_session_id_is_provenance_not_a_second_run_identity(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    ws = _workspace()
    sid = authed_client.post("/v1/chat/sessions", json={"title": "t", "workspace_id": ws}).json()[
        "id"
    ]

    first = _complete(authed_client, workspace_id=ws, session_id=sid)
    second = _complete(authed_client, workspace_id=ws, session_id=sid)

    run_ids = {first.json()["run_id"], second.json()["run_id"]}
    assert len(run_ids) == 2
    assert sid not in run_ids
    for run_id in run_ids:
        run, _node_runs, _attempts = _evidence(container, run_id)
        assert run.provenance["session_id"] == sid


@pytest.mark.contract("behavioral")
def test_a_session_id_the_caller_does_not_own_is_refused_before_the_model(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    """#1822 AC-5: foreign session id on complete/stream matches missing (404)."""
    from services import conversation_sessions

    foreign_ws = _workspace(owner="someone-else", name="foreign")
    foreign = _run(conversation_sessions.create("someone-else", foreign_ws, "t")).session_id

    r = _complete(authed_client, session_id=foreign)

    assert r.status_code == 404
    assert r.json()["detail"] == "session not found"
    assert gateway.requests == []
    _run(conversation_sessions.delete("someone-else", foreign))


@pytest.mark.contract("behavioral")
def test_unknown_session_id_on_complete_matches_foreign_refusal(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    _workspace()
    r = _complete(authed_client, session_id="00000000-0000-4000-8000-000000000000")

    assert r.status_code == 404
    assert r.json()["detail"] == "session not found"
    assert gateway.requests == []


@pytest.mark.contract("behavioral")
def test_wrong_workspace_session_id_on_complete_is_refused(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    from services import conversation_sessions

    ws_a = _workspace(name="A")
    ws_b = _workspace(name="B")
    sid = _run(conversation_sessions.create(USER, ws_a, "t")).session_id

    r = _complete(authed_client, session_id=sid, workspace_id=ws_b)

    assert r.status_code == 404
    assert r.json()["detail"] == "session not found"
    assert gateway.requests == []
    _run(conversation_sessions.delete(USER, sid))


@pytest.mark.contract("behavioral")
def test_http_refusal_inside_admit_keeps_status_not_503(
    container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#1822: HTTPException after container lookup must not become admission 503.

    Foreign-session refusals raise before the try; this covers the in-try
    handler that releases the dispatch shield and re-raises unchanged.
    """
    from fastapi import HTTPException

    async def _refuse(_user_id: str, _workspace_id: Any) -> str:
        raise HTTPException(status_code=403, detail="workspace membership required")

    monkeypatch.setattr(chat_runs, "_turn_workspace", _refuse)

    async def _turn() -> None:
        with pytest.raises(HTTPException) as refused:
            await chat_runs.admit_turn(  # type: ignore[arg-type]
                _principal(), [{"role": "user", "content": "hi"}]
            )
        assert refused.value.status_code == 403
        assert refused.value.detail == "workspace membership required"

    _run(_turn())


@pytest.mark.contract("behavioral")
def test_stream_turn_returns_its_run_id_and_completes_the_run(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    ws = _workspace()

    events = _stream(authed_client, workspace_id=ws)

    (done,) = [e for e in events if e.get("type") == "done"]
    assert done["content"] == "hello"
    run, node_runs, attempts = _evidence(container, done["run_id"])
    assert run.status is RunStatus.COMPLETED
    assert len(node_runs) == 1 and len(attempts) == 1
    assert attempts[0].result["agent"] == f"workspace-agent:{ws}"


@pytest.mark.contract("behavioral")
def test_model_failure_on_stream_fails_the_run_and_reports_an_error(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    gateway._status = 500

    events = _stream(authed_client)

    (done,) = [e for e in events if e.get("type") == "done"]
    assert done["content"].startswith("Error:")
    run, _node_runs, attempts = _evidence(container, done["run_id"])
    assert run.status is RunStatus.FAILED
    assert run.result is None
    assert [a.status for a in attempts] == [AttemptStatus.FAILED]


@pytest.mark.contract("behavioral")
def test_model_failure_on_complete_fails_the_run(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    ws = _workspace()
    gateway._status = 500

    with pytest.raises(httpx.HTTPStatusError):
        _complete(authed_client, workspace_id=ws)

    (run,) = _runs_in(container, ws)
    assert run.status is RunStatus.FAILED
    _run_obj, _node_runs, attempts = _evidence(container, run.run_id)
    assert [a.status for a in attempts] == [AttemptStatus.FAILED]


@pytest.mark.contract("behavioral")
@pytest.mark.parametrize("route", ["/v1/chat/complete", "/v1/chat/stream", "/v1/voice/intent"])
def test_admission_failure_refuses_with_retryable_503_before_the_model(
    authed_client: Any,
    container: Container,
    gateway: _Gateway,
    monkeypatch: pytest.MonkeyPatch,
    route: str,
) -> None:
    async def _refuse(self: ChatRunAdmitter, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("run store down")

    monkeypatch.setattr(ChatRunAdmitter, "admit", _refuse)
    body: dict[str, Any] = (
        {"text": "hi"}
        if route.endswith("intent")
        else {"messages": [{"role": "user", "content": "hi"}], "model": "m"}
    )

    r = authed_client.post(route, json=body)

    assert r.status_code == 503
    assert r.headers["Retry-After"]
    assert gateway.requests == []


@pytest.mark.contract("behavioral")
def test_no_run_store_refuses_with_retryable_503(
    authed_client: Any, gateway: _Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    from adapters.maistro_core import StubAgentPort
    from services.engine import get_engine

    monkeypatch.setattr(get_engine(), "_agent_port", StubAgentPort())

    r = _complete(authed_client)

    assert r.status_code == 503
    assert r.headers["Retry-After"]
    assert gateway.requests == []


@pytest.mark.contract("behavioral")
def test_voice_intent_turn_runs_under_the_default_workspace_agent(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    r = authed_client.post("/v1/voice/intent", json={"text": "hi", "room": "kitchen"})

    assert r.status_code == 200
    assert r.json()["reply"] == "hello"
    run, node_runs, attempts = _evidence(container, r.json()["run_id"])
    default = _run(default_workspace.resolve_default_workspace(USER))
    assert run.status is RunStatus.COMPLETED
    assert run.workspace_id == default.id
    assert len(node_runs) == 1 and len(attempts) == 1
    assert attempts[0].result["agent"] == f"workspace-agent:{default.id}"
    assert all("tools" not in sent for sent in gateway.requests)
    # The voice turn's Invocation joins the same authenticated actor (#1084).
    (invocation,) = _invocations_for(container, run.run_id)
    assert invocation.actor_id == run.actor_principal_id == USER
    assert invocation.status is InvocationStatus.COMPLETED


@pytest.mark.contract("behavioral")
def test_an_answer_the_spine_could_not_record_is_returned_once_with_the_run_left_open(
    authed_client: Any, container: Container, gateway: _Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#1108: never a second model call, never a success-shaped terminal Run."""
    real_execute = ChatAttemptExecutor.execute

    async def _answered_then_unrecorded(
        self: ChatAttemptExecutor, run_id: str, messages: Any, dispatch: Any
    ) -> dict[str, Any]:
        response = await dispatch()
        raise ChatDispatchUnrecorded(run_id, response=response)

    monkeypatch.setattr(ChatAttemptExecutor, "execute", _answered_then_unrecorded)

    r = _complete(authed_client)

    monkeypatch.setattr(ChatAttemptExecutor, "execute", real_execute)
    assert r.status_code == 200
    assert r.json()["choices"][0]["message"]["content"] == "hello"
    assert len(gateway.requests) == 1
    run, _node_runs, _attempts = _evidence(container, r.json()["run_id"])
    assert run.status is RunStatus.RUNNING


def _principal() -> Any:
    return SimpleNamespace(state=SimpleNamespace(principal=Principal(user_id=USER)))


@pytest.mark.contract("behavioral")
def test_a_cancelled_model_call_cancels_the_run(container: Container) -> None:
    async def _cancelled() -> dict[str, Any]:
        raise asyncio.CancelledError

    async def _turn() -> str:
        messages = [{"role": "user", "content": "hi"}]
        turn = await chat_runs.admit_turn(_principal(), messages)  # type: ignore[arg-type]
        with pytest.raises(asyncio.CancelledError):
            await chat_runs.execute_turn(turn, messages, _cancelled)
        return turn.run.run_id

    run, _node_runs, _attempts = _evidence(container, _run(_turn()))
    assert run.status is RunStatus.CANCELLED


@pytest.mark.contract("behavioral")
def test_a_lease_lapse_stop_travels_typed_and_leaves_the_runs_truth_to_recovery(
    container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#2678 at the Hive door: a heartbeat lease-lapse stop must neither
    terminalize the Run nor arrive as an ordinary failure.

    `execute_turn`'s generic nets close the Run -- CANCELLED via the
    dispatch's cancellation, FAILED via the ordinary-exception handler --
    and either outcome terminalizes work recovery must own: the Attempt
    stays active on its lapsed lease for the reclaimer, which settles it
    CANCELLED + RECOVERED (ADR-082526-b36a). The typed stop must travel out
    of `execute_turn` with the Run exactly as the heartbeat left it, so
    reconciliation can project the truth (#849).
    """

    async def _stopped_at_the_bound(
        self: ChatAttemptExecutor, run_id: str, messages: Any, dispatch: Any
    ) -> dict[str, Any]:
        raise ExecutionLeaseLapsed(run_id, 3)

    monkeypatch.setattr(ChatAttemptExecutor, "execute", _stopped_at_the_bound)

    async def _never_dispatched() -> dict[str, Any]:
        raise AssertionError("no model call may follow a lease-lapse stop")

    async def _turn() -> str:
        messages = [{"role": "user", "content": "hi"}]
        turn = await chat_runs.admit_turn(_principal(), messages)  # type: ignore[arg-type]
        with pytest.raises(ExecutionLeaseLapsed):
            await chat_runs.execute_turn(turn, messages, _never_dispatched)
        return turn.run.run_id

    run, _node_runs, _attempts = _evidence(container, _run(_turn()))
    assert run.status is RunStatus.RUNNING, (
        "the Run must stay open on its lapsed lease: closing it here would "
        "terminalize the work its reclaimer owns"
    )


@pytest.mark.contract("behavioral")
def test_a_cancellation_mid_admission_leaves_no_queued_run(
    container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_transition = container.run_store.transition_run

    async def _cancel_at_running(run_id: str, status: RunStatus, **kwargs: Any) -> Any:
        if status is RunStatus.RUNNING:
            raise asyncio.CancelledError
        return await real_transition(run_id, status, **kwargs)

    monkeypatch.setattr(container.run_store, "transition_run", _cancel_at_running)

    async def _turn() -> None:
        with pytest.raises(asyncio.CancelledError):
            await chat_runs.admit_turn(_principal(), [{"role": "user", "content": "hi"}])  # type: ignore[arg-type]

    _run(_turn())
    monkeypatch.setattr(container.run_store, "transition_run", real_transition)
    default = _run(default_workspace.resolve_default_workspace(USER))
    (run,) = _runs_in(container, default.id)
    assert run.status is RunStatus.CANCELLED


@pytest.mark.contract("behavioral")
def test_a_stream_whose_body_never_runs_cancels_its_run(
    container: Container, gateway: _Gateway
) -> None:
    from models.schemas import ChatCompletionRequest
    from routes import chat

    async def _disconnected_before_first_byte() -> str:
        req = ChatCompletionRequest(messages=[{"role": "user", "content": "hi"}], model="m")
        response = await chat.stream_complete(req, _principal())  # type: ignore[arg-type]

        async def _receive() -> dict[str, Any]:
            return {"type": "http.disconnect"}

        async def _send(message: dict[str, Any]) -> None:
            raise OSError("client gone")

        scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
        with contextlib.suppress(Exception):
            await response(scope, _receive, _send)
        return response.body_iterator  # type: ignore[no-any-return]

    _run(_disconnected_before_first_byte())
    default = _run(default_workspace.resolve_default_workspace(USER))
    (run,) = _runs_in(container, default.id)
    assert run.status is RunStatus.CANCELLED
    assert gateway.requests == []


@pytest.mark.contract("behavioral")
def test_a_spine_refusal_before_the_model_is_a_retryable_503(
    authed_client: Any, container: Container, gateway: _Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _refused(self: ChatAttemptExecutor, run_id: str, *args: Any) -> Any:
        raise RunIntegrityError(f"Run {run_id!r} does not exist")

    monkeypatch.setattr(ChatAttemptExecutor, "execute", _refused)
    ws = _workspace()

    r = _complete(authed_client, workspace_id=ws)

    assert r.status_code == 503
    assert r.headers["Retry-After"]
    assert gateway.requests == []
    (run,) = _runs_in(container, ws)
    assert run.status is RunStatus.CANCELLED


@pytest.mark.contract("behavioral")
def test_a_member_workspace_without_a_view_falls_back_to_the_default(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    ws = _workspace()
    workspace_authority.presentation_store().pop(ws)

    r = _complete(authed_client, workspace_id=ws)

    assert r.status_code == 200
    default = _run(default_workspace.resolve_default_workspace(USER))
    run, _node_runs, _attempts = _evidence(container, r.json()["run_id"])
    assert run.workspace_id == default.id
    assert _runs_in(container, ws) == []


def _answer() -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": "hello"}}]}


def _seed_active_roots(container: Container, workspace_id: str, principals: list[str]) -> list[str]:
    """Admit active root Runs until the canonical store's ceiling is full.

    The seeds go through the store's own `create_run` -- the one canonical
    limiter (#1182) -- so the tested submission is refused by the real
    configured ceiling, not by a stubbed admitter. QUEUED is an active
    status that holds a slot.
    """

    async def _seed() -> list[str]:
        root = await container.project_scope_store.create_root(workspace_id)
        graph = Graph(
            workspace_id=workspace_id,
            project_id=root.project_id,
            name="seeded active root",
            nodes=[Node(node_id="seed-node", node_type="agent")],
        )
        ids = []
        for principal in principals:
            run = await container.run_store.create_run(
                graph,
                actor_principal_id=principal,
                initial_status=RunStatus.QUEUED,
            )
            ids.append(run.run_id)
        return ids

    return _run(_seed())


def _snapshot(container: Container, workspace_id: str) -> dict[str, RunStatus]:
    return {run.run_id: run.status for run in _runs_in(container, workspace_id)}


@pytest.mark.contract("behavioral")
@pytest.mark.parametrize(
    ("route", "scope"),
    [
        (route, scope)
        for route in ("/v1/chat/complete", "/v1/chat/stream", "/v1/voice/intent")
        for scope in ("principal", "workspace")
    ],
)
def test_chat_capacity_refusal_returns_429_before_model_or_stream(
    authed_client: Any,
    container: Container,
    gateway: _Gateway,
    route: str,
    scope: str,
) -> None:
    """#1182: a full canonical admission ceiling is backpressure, answered 429.

    Complete, stream, and voice sit on the one shared `admit_turn` admission
    service, so all three carry the same refusal -- before the model is called
    and, for the stream, before any SSE response starts. The seeds saturate
    the actual configured store: the caller's own principal for the principal
    scope, other principals in the turn's Workspace (the caller's default one
    for voice, which selects no Workspace) for the Workspace scope.
    """
    limits = RunConcurrencyLimits.configured()
    if route.endswith("intent"):
        target = _run(default_workspace.resolve_default_workspace(USER)).id
        submit: Any = lambda: authed_client.post(route, json={"text": "hi"})  # noqa: E731
    else:
        target = _workspace()

        def submit() -> Any:
            return authed_client.post(
                route,
                json={
                    "messages": [{"role": "user", "content": "hi"}],
                    "model": "m",
                    "workspace_id": target,
                },
            )

    if scope == "principal":
        principals = [USER] * limits.per_principal
    else:
        principals = [f"seed-principal-{n}" for n in range(limits.per_workspace)]
    seed_ids = _seed_active_roots(container, target, principals)
    before = _snapshot(container, target)
    assert set(before) == set(seed_ids), "the seeds must be the saturated state"

    r = submit()

    assert r.status_code == 429
    assert r.headers["Retry-After"] == chat_runs.RETRY_AFTER_SECONDS
    assert r.json()["detail"] == f"too many active runs for this {scope}; retry shortly"
    if route.endswith("stream"):
        # Refused before the streaming response exists: a plain JSON error,
        # never a 200 event-stream start frame.
        assert r.headers["content-type"].startswith("application/json")
    assert gateway.requests == []

    after = _snapshot(container, target)
    assert after == before, "a refusal must not create or move canonical Runs"
    for run_id in before:
        _run_obj, node_runs, attempts = _evidence(container, run_id)
        assert node_runs == [] and attempts == []
    admitter = chat_runs._admitters[target]
    assert admitter._dispatch_pending == set(), "the shield outlived a refused admission"


@pytest.mark.contract("behavioral")
def test_a_turn_is_admitted_again_once_capacity_returns(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    ws = _workspace()
    limits = RunConcurrencyLimits.configured()
    seed_ids = _seed_active_roots(container, ws, [USER] * limits.per_principal)

    assert _complete(authed_client, workspace_id=ws).status_code == 429

    async def _settle_seeds() -> None:
        for run_id in seed_ids:
            run = await container.run_store.get_run(run_id)
            assert run is not None
            for step in transition_path(run.status, RunStatus.COMPLETED):
                await container.run_store.transition_run(run_id, step)

    _run(_settle_seeds())

    answered = _complete(authed_client, workspace_id=ws)

    assert answered.status_code == 200
    run, node_runs, attempts = _evidence(container, answered.json()["run_id"])
    assert run.status is RunStatus.COMPLETED
    assert run.workspace_id == ws
    assert run.actor_principal_id == USER
    assert len(node_runs) == 1 and len(attempts) == 1
    assert attempts[0].result["agent"] == f"workspace-agent:{ws}"


@pytest.mark.contract("behavioral")
def test_hive_window_forgets_completed_turns_without_a_later_admission(
    container: Container,
) -> None:
    """The Workspace admitter's own window is swept when the turn ends (#131).

    `Container._close_chat_run` sweeps a different admitter. Without a sweep
    on this one, a final burst stays past `max_retained` until the next admit.
    """

    async def _turns() -> tuple[ChatRunAdmitter, list[str]]:
        messages = [{"role": "user", "content": "hi"}]

        async def _ok() -> dict[str, Any]:
            return _answer()

        ids: list[str] = []
        turn = await chat_runs.admit_turn(_principal(), messages)  # type: ignore[arg-type]
        admitter = next(iter(chat_runs._admitters.values()))
        admitter._max_retained = 2
        await chat_runs.execute_turn(turn, messages, _ok)
        ids.append(turn.run.run_id)
        for _ in range(2):
            turn = await chat_runs.admit_turn(_principal(), messages)  # type: ignore[arg-type]
            await chat_runs.execute_turn(turn, messages, _ok)
            ids.append(turn.run.run_id)
        return admitter, ids

    admitter, ids = _run(_turns())
    assert admitter.retained <= 2
    oldest = _run(container.run_store.get_run(ids[0]))
    assert oldest is None
    assert _run(container.run_store.get_run(ids[-1])) is not None


@pytest.mark.contract("behavioral")
def test_a_running_hive_turn_is_not_swept_before_its_attempt(
    container: Container,
) -> None:
    async def _turns() -> str:
        messages = [{"role": "user", "content": "hi"}]
        live = await chat_runs.admit_turn(_principal(), messages)  # type: ignore[arg-type]
        admitter = next(iter(chat_runs._admitters.values()))
        admitter._max_retained = 1

        async def _ok() -> dict[str, Any]:
            return _answer()

        nxt = await chat_runs.admit_turn(_principal(), messages)  # type: ignore[arg-type]
        await chat_runs.execute_turn(nxt, messages, _ok)
        return live.run.run_id

    live_id = _run(_turns())
    live = _run(container.run_store.get_run(live_id))
    assert live is not None
    assert live.status is RunStatus.RUNNING


@pytest.mark.contract("behavioral")
def test_hive_admission_records_the_request_id(container: Container) -> None:
    from maistro.runs.chat_admission import REQUEST_ID_KEY

    principal = SimpleNamespace(
        state=SimpleNamespace(principal=Principal(user_id=USER), request_id="req-hive-1")
    )

    async def _turn() -> str:
        turn = await chat_runs.admit_turn(  # type: ignore[arg-type]
            principal, [{"role": "user", "content": "hi"}]
        )
        return turn.run.run_id

    run, _node_runs, _attempts = _evidence(container, _run(_turn()))
    assert run.provenance[REQUEST_ID_KEY] == "req-hive-1"


@pytest.mark.contract("behavioral")
def test_a_failed_move_to_running_releases_the_dispatch_shield(
    container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shield is set while QUEUED, so a failure after that must clear it.

    Otherwise the Run is cancelled but stays exempt from its Workspace's
    retention sweep for the life of the process -- the one way the shield
    added here could leak.
    """
    real_transition = container.run_store.transition_run

    async def _fail_at_running(run_id: str, status: RunStatus, **kwargs: Any) -> Any:
        if status is RunStatus.RUNNING:
            raise RuntimeError("store unavailable at RUNNING")
        return await real_transition(run_id, status, **kwargs)

    monkeypatch.setattr(container.run_store, "transition_run", _fail_at_running)

    async def _turn() -> None:
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as refused:
            await chat_runs.admit_turn(_principal(), [{"role": "user", "content": "hi"}])  # type: ignore[arg-type]
        assert refused.value.status_code == 503

    _run(_turn())
    monkeypatch.setattr(container.run_store, "transition_run", real_transition)

    (admitter,) = chat_runs._admitters.values()
    assert admitter._dispatch_pending == set(), "the shield outlived a refused admission"
    default = _run(default_workspace.resolve_default_workspace(USER))
    (run,) = _runs_in(container, default.id)
    assert run.status is RunStatus.CANCELLED


class _RecordingAdmitter:
    """Just the two calls `_settle_window` makes, each able to fail."""

    def __init__(self, *, release_fails: bool = False, sweep_fails: bool = False) -> None:
        self.calls: list[str] = []
        self._release_fails = release_fails
        self._sweep_fails = sweep_fails

    def release_dispatch_pending(self, run_id: str) -> None:
        self.calls.append(f"release:{run_id}")
        if self._release_fails:
            raise RuntimeError("shield release failed")

    async def sweep(self) -> int:
        self.calls.append("sweep")
        if self._sweep_fails:
            raise RuntimeError("sweep failed")
        return 0


@pytest.mark.contract("behavioral")
def test_settling_a_turn_still_sweeps_when_the_shield_release_fails() -> None:
    """A failed release must not skip the sweep: the sweep is the retention
    bound this change exists to restore, and it is independent of the shield."""
    admitter = _RecordingAdmitter(release_fails=True)
    run = SimpleNamespace(run_id="run-1")

    _run(chat_runs._settle_window(admitter, run))  # type: ignore[arg-type]

    assert admitter.calls == ["release:run-1", "sweep"]


@pytest.mark.contract("behavioral")
def test_settling_a_turn_never_turns_a_failed_sweep_into_a_failed_answer() -> None:
    """`_settle_window` runs in `execute_turn`'s `finally`. If a sweep failure
    escaped it, a turn the model already answered would surface as an error --
    retention housekeeping deciding the user's result."""
    admitter = _RecordingAdmitter(sweep_fails=True)
    run = SimpleNamespace(run_id="run-1")

    _run(chat_runs._settle_window(admitter, run))  # type: ignore[arg-type]

    assert admitter.calls == ["release:run-1", "sweep"]


@pytest.mark.contract("behavioral")
def test_a_turn_past_admission_without_gateway_config_fails_closed(
    authed_client: Any, container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#1084 gap 2: a missing gateway configuration must never answer a turn.

    `build_llm_port` used to fall back to a success-shaped stub port once a
    turn was already admitted, so the Run completed on a fabricated answer
    with zero model effects. The door now fails closed: retryable 503, the
    admitted Run closes failed, and nothing resembling a model answer ships.
    """
    from config import Settings
    from services import chat_completion as chat_completion_service

    monkeypatch.delenv("LITELLM_API_BASE", raising=False)
    monkeypatch.delenv("LITELLM_PROXY_URL", raising=False)
    monkeypatch.delenv("LITELLM_API_KEY", raising=False)
    monkeypatch.delenv("LITELLM_PROXY_KEY", raising=False)
    unconfigured = Settings(litellm_api_base=None, litellm_api_key=None)
    monkeypatch.setattr(chat_completion_service, "get_settings", lambda: unconfigured)

    ws = _workspace()
    response = _complete(authed_client, workspace_id=ws)

    assert response.status_code == 503
    assert response.headers.get("retry-after") == "5"
    assert "(stub)" not in response.text
    # The turn was admitted, so its Run exists -- terminalized failed, never
    # completed on stub content.
    runs = _runs_in(container, ws)
    assert len(runs) == 1
    assert runs[0].status is RunStatus.FAILED
    assert not str(runs[0].result or "").strip() or "(stub)" not in str(runs[0].result)


@pytest.mark.asyncio
async def test_persist_conversation_turn_skips_non_string_model_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-str assistant content must not call SessionStore (coverage #1822)."""
    calls: list[object] = []

    async def _append(*_a: object, **_k: object) -> None:
        calls.append(1)

    monkeypatch.setattr(
        "services.chat_runs.conversation_sessions.append_turn",
        _append,
    )
    turn = chat_runs.AdmittedTurn(
        run=SimpleNamespace(run_id="run-ns"),
        agent_id="agent-1",
        container=None,
        admitter=SimpleNamespace(),  # type: ignore[arg-type]
        session_id="sess-1",
    )
    await chat_runs._persist_conversation_turn(
        turn,
        [{"role": "user", "content": "hi"}],
        {"choices": [{"message": {"content": None}}]},
    )
    assert calls == []


@pytest.mark.asyncio
async def test_persist_conversation_turn_swallows_append_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transcript append failure must not undo an already-answered Run."""

    async def _boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("session store unavailable")

    monkeypatch.setattr(
        "services.chat_runs.conversation_sessions.append_turn",
        _boom,
    )
    turn = chat_runs.AdmittedTurn(
        run=SimpleNamespace(run_id="run-fail"),
        agent_id="agent-1",
        container=None,
        admitter=SimpleNamespace(),  # type: ignore[arg-type]
        session_id="sess-1",
    )
    await chat_runs._persist_conversation_turn(
        turn,
        [{"role": "user", "content": "hi"}],
        {"choices": [{"message": {"content": "ok"}}]},
    )


@pytest.mark.contract("behavioral")
def test_client_turn_id_normalizes_and_rejects_invalid() -> None:
    """#1822 AC-4: nonempty ≤128 client turn keys survive; blanks/long/non-str do not."""
    assert chat_runs._client_turn_id(None) is None
    assert chat_runs._client_turn_id(12) is None
    assert chat_runs._client_turn_id("") is None
    assert chat_runs._client_turn_id("   ") is None
    assert chat_runs._client_turn_id("x" * 129) is None
    assert chat_runs._client_turn_id("  turn-abc  ") == "turn-abc"
    assert chat_runs._client_turn_id("x" * 128) == "x" * 128


@pytest.mark.contract("behavioral")
def test_admit_turn_records_client_turn_id(container: Container) -> None:
    """admit_turn keeps a normalized client turn_id on the AdmittedTurn."""

    async def _turn() -> str | None:
        turn = await chat_runs.admit_turn(  # type: ignore[arg-type]
            _principal(),
            [{"role": "user", "content": "hi"}],
            turn_id="  client-turn-1  ",
        )
        return turn.client_turn_id

    assert _run(_turn()) == "client-turn-1"


# --------------------------------------------------------------------------- #
# Agent bar: typed client context (view, route, panels, selection) is
# validated strictly, recorded on the Run, echoed as a `context` frame, and
# never put in the model prompt.
# --------------------------------------------------------------------------- #

_CTX = {
    "view": "home",
    "route": "/home",
    "visible_panels": ["attention", "goals", "attention"],
    "selection": {"kind": "goal", "id": "g-1", "label": "Ship v1"},
}


def _stream_ctx(client: Any, **extra: Any) -> tuple[int, list[dict[str, Any]]]:
    with client.stream(
        "POST",
        "/v1/chat/stream",
        json={"messages": [{"role": "user", "content": "hi"}], "model": "m", **extra},
    ) as r:
        status = r.status_code
        body = "".join(r.iter_text())
    if status != 200:
        return status, []
    return status, [
        json.loads(line[len("data: ") :]) for line in body.splitlines() if line.startswith("data: ")
    ]


@pytest.mark.contract("behavioral")
def test_stream_records_context_on_the_run_echoes_it_and_keeps_it_out_of_the_prompt(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    ws = _workspace()
    status, events = _stream_ctx(authed_client, workspace_id=ws, client_context=_CTX)
    assert status == 200

    types = [e.get("type") for e in events]
    assert types == ["context", "done"]  # echoed before the answer
    ctx_frame, done = events
    assert ctx_frame["run_id"] == done["run_id"]
    assert ctx_frame["in_prompt"] is False
    assert ctx_frame["context"] == {
        "view": "home",
        "route": "/home",
        "visible_panels": ["attention", "goals"],
        "selection": {"kind": "goal", "id": "g-1", "label": "Ship v1"},
    }
    # No authorized Project scope was recorded, so none is claimed.
    assert "project_id" not in ctx_frame["context"]

    run, _node_runs, _attempts = _evidence(container, done["run_id"])
    assert run.provenance["client_context"]["view"] == "home"
    assert run.provenance["client_context"]["visible_panels"] == ["attention", "goals"]

    # Not injected into the model prompt: no request to the gateway mentions it.
    sent = json.dumps(gateway.requests)
    assert "client_context" not in sent
    assert "Ship v1" not in sent and "visible_panels" not in sent


@pytest.mark.contract("behavioral")
def test_invalid_context_is_refused_with_field_names_not_values(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    ws = _workspace()
    r = authed_client.post(
        "/v1/chat/stream",
        json={
            "messages": [{"role": "user", "content": "hi"}],
            "model": "m",
            "workspace_id": ws,
            "client_context": {**_CTX, "secret_extra": "do-not-echo"},
        },
    )
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["error"] == "invalid client_context"
    assert detail["fields"] == ["secret_extra"]
    assert "do-not-echo" not in r.text
    assert gateway.requests == []  # refused before the model


@pytest.mark.contract("behavioral")
def test_turn_without_context_has_no_context_frame(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    ws = _workspace()
    status, events = _stream_ctx(authed_client, workspace_id=ws)
    assert status == 200
    assert [e.get("type") for e in events] == ["done"]
    run, _n, _a = _evidence(container, events[0]["run_id"])
    assert "client_context" not in run.provenance


@pytest.mark.contract("behavioral")
def test_context_echo_lists_the_project_only_when_its_scope_was_recorded(
    authed_client: Any, container: Container, gateway: _Gateway
) -> None:
    ws = _workspace()
    store = workspace_authority.canonical_store_for_tests().project_store

    async def _root() -> str:
        found = await store.root_for_workspace(ws)
        return (found or await store.create_root(ws)).project_id

    root = _run(_root())
    sid = authed_client.post("/v1/chat/sessions", json={"title": "t", "workspace_id": ws}).json()[
        "id"
    ]

    _status, events = _stream_ctx(
        authed_client, workspace_id=ws, session_id=sid, project_id=root, client_context=_CTX
    )
    ctx_frame = next(e for e in events if e.get("type") == "context")
    assert ctx_frame["context"]["project_id"] == root

    _status, events = _stream_ctx(
        authed_client,
        workspace_id=ws,
        session_id=sid,
        project_id="no-such-project",
        client_context=_CTX,
    )
    ctx_frame = next(e for e in events if e.get("type") == "context")
    assert "project_id" not in ctx_frame["context"]
