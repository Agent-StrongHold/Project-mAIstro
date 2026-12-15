"""D3: backlog origin is stamped by the server, never taken from a client.

- an HTTP create stamps ``human`` with the session's principal, and a
  client-supplied ``origin`` is ignored on create and refused on edit;
- an item stored before origin existed loads as ``unknown`` (not guessed
  from the free-text ``source``);
- the Workspace Agent's ``add_goal_todo`` tool writes through the same
  service, stamped ``agent`` with the Workspace Agent's id, and is governed
  as a mutation by the chat gate.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import stores
from models.backlog import BacklogItem


@pytest.fixture(autouse=True)
def _clear_backlog():
    for key in list(stores.backlog_items.keys()):
        stores.backlog_items.pop(key, None)
    yield
    for key in list(stores.backlog_items.keys()):
        stores.backlog_items.pop(key, None)


def test_http_create_stamps_human_origin_and_ignores_client_origin(authed_client) -> None:
    r = authed_client.post(
        "/v1/backlog",
        json={
            "title": "Write the release notes",
            "source": "agent said so",
            "origin": {"kind": "agent", "principal_id": "spoofed-agent"},
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["origin"]["kind"] == "human"
    assert body["origin"]["principal_id"] == body["owner_id"]
    assert body["origin"]["principal_id"] != "spoofed-agent"
    # The free-text source is kept, and is not origin.
    assert body["source"] == "agent said so"


def test_origin_is_not_editable(authed_client) -> None:
    created = authed_client.post("/v1/backlog", json={"title": "Edit me"}).json()
    r = authed_client.patch(
        f"/v1/backlog/{created['id']}",
        json={"expected_version": 1, "changes": {"origin": {"kind": "agent"}}},
    )
    assert r.status_code == 422
    assert "origin" in r.json()["detail"]
    detail = authed_client.get(f"/v1/backlog/{created['id']}").json()
    assert detail["item"]["origin"]["kind"] == "human"


def test_decomposed_children_carry_the_deciding_humans_origin(authed_client) -> None:
    parent = authed_client.post("/v1/backlog", json={"title": "Umbrella"}).json()
    r = authed_client.post(
        f"/v1/backlog/{parent['id']}/decompose",
        json={"expected_version": 1, "children": [{"title": "part one"}]},
    )
    assert r.status_code == 200, r.text
    child = r.json()["children"][0]
    assert child["origin"] == {
        "kind": "human",
        "principal_id": parent["owner_id"],
        "on_behalf_of": None,
    }


def test_legacy_items_load_as_unknown_origin() -> None:
    """A row persisted before origin existed is shown as unknown, not guessed."""
    now = datetime.now(UTC).isoformat()
    legacy = BacklogItem.model_validate(
        {
            "id": "legacy-1",
            "title": "Old work",
            "source": "agent",  # free text must not become origin
            "owner_id": "someone",
            "created_at": now,
            "updated_at": now,
        }
    )
    assert legacy.origin.kind == "unknown"
    assert legacy.origin.principal_id is None
    assert legacy.model_dump(mode="json")["origin"]["kind"] == "unknown"


def test_service_create_without_origin_is_unknown() -> None:
    import asyncio

    from services import backlog as backlog_svc

    item = asyncio.run(backlog_svc.create_item("u-1", title="Scripted"))
    assert item.origin.kind == "unknown"


# ---------------------------------------------------------------------------
# The agent write path
# ---------------------------------------------------------------------------


def _bind_agent_turn(monkeypatch, *, role: str = "editor", goal_known: bool = True):
    from services import chat_completion, goal_inspection, workspace_agent, workspace_authority

    async def _visible(user_id, workspace_id):
        return SimpleNamespace(id=workspace_id)

    async def _role(user_id, workspace_id):
        return role

    async def _agent(workspace_id):
        return SimpleNamespace(id=f"agent-{workspace_id}")

    async def _goal_view(user_id, goal_id, *, workspace_id=None):
        return {"goal_id": goal_id} if goal_known else None

    monkeypatch.setattr(workspace_authority, "visible_view", _visible)
    monkeypatch.setattr(workspace_authority, "member_role", _role)
    monkeypatch.setattr(workspace_agent, "resolve_workspace_agent", _agent)
    monkeypatch.setattr(goal_inspection, "goal_view", _goal_view)
    token = chat_completion._chat_workspace_id.set("ws-1")
    return chat_completion, token


async def test_agent_todo_is_stamped_agent_origin(monkeypatch) -> None:
    chat_completion, token = _bind_agent_turn(monkeypatch)
    try:
        result = await chat_completion._tool_add_goal_todo(
            {"goal_id": "goal-1", "title": "Draft the outline", "origin": "human"},
            "user-1",
            None,
        )
    finally:
        chat_completion._chat_workspace_id.reset(token)
    assert result["created"] is True, result
    item = stores.backlog_items[result["item_id"]]
    assert item.origin.kind == "agent"
    assert item.origin.principal_id == "agent-ws-1"
    assert item.origin.on_behalf_of == "user-1"
    assert item.goal_id == "goal-1"
    assert item.workspace_id == "ws-1"
    assert item.owner_id == "user-1"


async def test_agent_todo_refuses_unknown_goal_and_viewers(monkeypatch) -> None:
    chat_completion, token = _bind_agent_turn(monkeypatch, goal_known=False)
    try:
        missing = await chat_completion._tool_add_goal_todo(
            {"goal_id": "nope", "title": "x"}, "user-1", None
        )
    finally:
        chat_completion._chat_workspace_id.reset(token)
    assert missing == {"created": False, "error": "goal not found in this Workspace"}

    chat_completion, token = _bind_agent_turn(monkeypatch, role="viewer")
    try:
        viewer = await chat_completion._tool_add_goal_todo(
            {"goal_id": "goal-1", "title": "x"}, "user-1", None
        )
    finally:
        chat_completion._chat_workspace_id.reset(token)
    assert viewer["created"] is False
    assert len(stores.backlog_items) == 0


async def test_agent_todo_needs_a_workspace_turn() -> None:
    from services import chat_completion

    token = chat_completion._chat_workspace_id.set(None)
    try:
        result = await chat_completion._tool_add_goal_todo(
            {"goal_id": "g", "title": "x"}, "user-1", None
        )
    finally:
        chat_completion._chat_workspace_id.reset(token)
    assert result["created"] is False


def test_agent_write_tools_are_governed_mutations() -> None:
    from services import chat_completion, chat_gate

    names = {tool["function"]["name"] for tool in chat_completion.PM_TOOLS}
    for tool in ("add_goal_todo", "propose_goal"):
        assert tool in names
        assert tool in chat_completion._TOOL_HANDLERS
        assert chat_gate.tool_effect(tool) == chat_gate.TOOL_EFFECT_MUTATE
        refused = chat_gate.gate_tool_dispatch(tool, "user-1")
        assert refused is not None
        assert refused.reason == "approval_required"
