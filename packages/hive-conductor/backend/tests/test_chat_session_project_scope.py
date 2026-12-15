"""Chat sessions and the Project scope (#2556) — one durable session, isolated turns.

Quick chat and full conversation are the same session row (#1822); #2556 adds
the Project dimension without forking it:

- the session records the Project its latest turns ran in, but only a Project
  its owner can actually compose — a foreign Project leaves the prior scope
  untouched;
- the turn's Project binding is fixed at admission (`_chat_project_id`), so a
  Project switch mid-stream cannot retroactively reattribute the in-flight
  turn: its late frames carry the Project it was admitted under, and its tool
  calls compose that Project, not the one just selected;
- stream frames carry that binding so a client that switched Projects can
  identify — and drop — late frames.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from models.schemas import ChatCompletionRequest
from services import conversation_sessions, project_composition, workspace_authority


@pytest.fixture(autouse=True)
def _clean_state():
    project_composition.reset_for_tests()
    conversation_sessions.reset_for_tests()
    yield
    project_composition.reset_for_tests()
    conversation_sessions.reset_for_tests()


@pytest.fixture()
def scoped_canonical(monkeypatch: pytest.MonkeyPatch) -> None:
    """Wire the canonical fallback pair the way the container would."""
    from maistro.projects.scope_store import InMemoryProjectScopeStore
    from maistro.workspaces import InMemoryWorkspaceStore

    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    monkeypatch.setattr(workspace_authority, "_fallback_store", workspaces)


def _workspace(name: str, owner: str = "owner-1") -> str:
    """A Workspace through the Hive authority — presentation included, so
    `visible_view` (what session membership checks read) answers."""
    import asyncio

    view = asyncio.run(
        workspace_authority.create_workspace(
            creator_user_id=owner,
            name=name,
            persona_template_id="pm_fleet",
            checklist=[],
            theme_id="dark",
            voice_tone_override=None,
        )
    )
    return view.id


def _root_project(workspace_id: str) -> str:
    import asyncio

    store = workspace_authority.canonical_store_for_tests().project_store
    return asyncio.run(store.create_root(workspace_id)).project_id


def _session(user_id: str, workspace_id: str) -> str:
    import asyncio

    return asyncio.run(
        conversation_sessions.create(user_id, workspace_id, "Project chat")
    ).session_id


def _set_scope(user_id: str, session_id: str, workspace_id: str, project_id: str) -> bool:
    import asyncio

    return asyncio.run(
        conversation_sessions.set_project_scope(user_id, session_id, workspace_id, project_id)
    )


def test_quick_chat_and_full_conversation_share_one_session(scoped_canonical: None) -> None:
    """One session row serves both surfaces; the Project scope travels with it."""
    ws = _workspace("chat-ws")
    root = _root_project(ws)
    session = _session("owner-1", ws)

    # Quick chat names the session; so does the full conversation. Same row.
    assert _set_scope("owner-1", session, ws, root) is True
    record, _history = asyncio.run(conversation_sessions.get("owner-1", session))
    assert record.project_id == root
    assert record.workspace_id == ws


def test_set_scope_refuses_a_foreign_project_and_keeps_the_prior_scope(
    scoped_canonical: None,
) -> None:
    ws_a = _workspace("ws-a")
    ws_b = _workspace("ws-b", owner="owner-2")
    root_a = _root_project(ws_a)
    foreign = _root_project(ws_b)
    session = _session("owner-1", ws_a)

    assert _set_scope("owner-1", session, ws_a, root_a) is True
    # Foreign Project, wrong-Workspace Project, and a missing Project all fail
    # closed — and none of them disturb the recorded scope.
    for bad in (foreign, "no-such-project"):
        assert _set_scope("owner-1", session, ws_a, bad) is False
    record, _history = asyncio.run(conversation_sessions.get("owner-1", session))
    assert record.project_id == root_a


def test_switching_project_updates_the_session_scope(scoped_canonical: None) -> None:
    import asyncio

    projects = workspace_authority.canonical_store_for_tests().project_store
    ws = _workspace("switch-ws")
    root = _root_project(ws)
    child = asyncio.run(
        projects.create(workspace_id=ws, parent_project_id=root, name="child")
    ).project_id
    session = _session("owner-1", ws)

    assert _set_scope("owner-1", session, ws, root) is True
    assert _set_scope("owner-1", session, ws, child) is True
    record, _history = asyncio.run(conversation_sessions.get("owner-1", session))
    assert record.project_id == child


def test_a_session_written_before_the_field_keeps_loading(scoped_canonical: None) -> None:
    """Rows persisted before `project_id` existed must still load: the field
    is optional with a None default, never a migration cliff."""
    ws = _workspace("legacy-ws")
    session = _session("owner-1", ws)
    raw = dict(conversation_sessions.session_meta_store[session])
    raw.pop("project_id", None)
    conversation_sessions.session_meta_store[session] = raw

    record, _history = asyncio.run(conversation_sessions.get("owner-1", session))
    assert record.project_id is None


# ---------------------------------------------------------------------------
# Turn binding and frame isolation
# ---------------------------------------------------------------------------


def _request(extra: dict[str, Any]) -> ChatCompletionRequest:
    return ChatCompletionRequest.model_validate(
        {"messages": [{"role": "user", "content": "hi"}], **extra}
    )


def test_the_turn_binding_reads_the_request_and_only_a_clean_id() -> None:
    from routes.chat import _turn_project_id

    assert _turn_project_id(_request({"project_id": "proj-1"})) == "proj-1"
    assert _turn_project_id(_request({})) is None
    # A mangled id — whitespace, wrong type, namespace collision — binds
    # nothing rather than binding something surprising.
    assert _turn_project_id(_request({"project_id": "  "})) is None
    assert _turn_project_id(_request({"project_id": 42})) is None
    assert _turn_project_id(_request({"project_id": "ws:proj"})) is None


def test_done_frames_carry_the_turns_project_binding() -> None:
    from routes.chat import _done_event_data

    without = _done_event_data("done", "run-1", None)
    assert without == {"type": "done", "content": "done", "run_id": "run-1"}
    with_project = _done_event_data("done", "run-1", "proj-1")
    assert with_project["project_id"] == "proj-1"


def test_a_turn_bound_to_project_a_never_touches_project_b(
    monkeypatch: pytest.MonkeyPatch, scoped_canonical: None
) -> None:
    """Project switch mid-stream, server side: the in-flight turn was bound to
    A at admission; even after the session's scope moved to B, its tool calls
    compose A and B's composition is untouched — and the frame it eventually
    emits identifies itself as A's, so the client on B can drop it."""
    import asyncio

    from services import chat_completion

    projects = workspace_authority.canonical_store_for_tests().project_store
    ws = _workspace("iso-ws")
    project_a = _root_project(ws)
    project_b = asyncio.run(
        projects.create(workspace_id=ws, parent_project_id=project_a, name="b")
    ).project_id
    session = _session("owner-1", ws)

    # The turn starts under Project A.
    monkeypatch.setattr(chat_completion, "_chat_workspace_id", chat_completion._chat_workspace_id)
    chat_completion._chat_workspace_id.set(ws)
    chat_completion._chat_project_id.set(project_a)
    late = asyncio.run(
        chat_completion._tool_compose_project_adaptive(
            {
                "regions": [
                    {
                        "id": "a-widget",
                        "kind": "goals",
                        "module": "goal-list",
                        "position": 0,
                        "reason": "test pick",
                    }
                ]
            },
            "owner-1",
            None,
        )
    )
    assert late["composed"] is True
    assert late["project_id"] == project_a

    # The client switches the session to Project B while the turn is running.
    assert _set_scope("owner-1", session, ws, project_b) is True

    # The late turn's writes still landed on A — and only on A.
    assert [r.id for r in project_composition.load(ws, project_a).layout.regions] == ["a-widget"]
    assert project_composition.load(ws, project_b).layout.regions == []
    # Its eventual stream frame names A, so the UI on B can drop it.
    from routes.chat import _done_event_data, _turn_project_id

    frame = _done_event_data(
        "answer", "run-1", _turn_project_id(_request({"project_id": project_a}))
    )
    assert frame["project_id"] == project_a


def test_get_session_workspace_answers_the_row_and_none_for_a_missing_id(
    scoped_canonical: None,
) -> None:
    """The read-only seam `routes.chat` consults before recording Project
    scope: the Workspace of the session's own durable row, or None when the
    id names no row — never a guess from another session."""
    ws = _workspace("gw-ws")
    session = _session("owner-1", ws)
    assert conversation_sessions.get_session_workspace(session) == ws
    assert conversation_sessions.get_session_workspace("no-such-session") is None
