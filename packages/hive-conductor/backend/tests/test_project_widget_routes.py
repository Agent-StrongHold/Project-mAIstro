"""Project composition routes (#2556) — authorization, parity, honest failures.

Driven against the app like every other route suite, over the real canonical
Workspace/Project authority and the real durable stores. What these pin:

- fail-closed authorization: anonymous 401, non-member 404, missing Project
  and foreign-Workspace Project are the same 404 (no existence oracle), and
  a viewer member reads but cannot write;
- the layout contract over HTTP: empty-when-untouched, revision-checked saves
  (409 carrying the stored revision to retry against), pin as a
  presentation-only operation, honest 422/403/503 mapping for the service's
  refusals;
- parity: the same adaptive composition lands in the same durable row through
  the HTTP route and through the Workspace Agent's chat tool — no UI-only
  authority, and no browser automation for the Agent.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient
from main import app
from services import project_composition, workspace_authority


@pytest.fixture(autouse=True)
def _clean_project_state():
    project_composition.reset_for_tests()
    yield
    project_composition.reset_for_tests()


@pytest.fixture
def anon() -> TestClient:
    return TestClient(app)


def _create_workspace(admin_client: TestClient, name: str = "Project WS") -> str:
    r = admin_client.post("/v1/workspaces", json={"persona_template_id": "pm_fleet", "name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _add_member(admin_client: TestClient, workspace_id: str, user_id: str, role: str) -> None:
    r = admin_client.post(
        f"/v1/workspaces/{workspace_id}/members", json={"user_id": user_id, "role": role}
    )
    assert r.status_code == 200, r.text


def _root_project(workspace_id: str) -> str:
    """The canonical Root Project for the Workspace, created the way the
    product provisions it (the Project store paired with the authority)."""
    store = workspace_authority.canonical_store_for_tests().project_store
    import asyncio

    return asyncio.run(store.create_root(workspace_id)).project_id


def _composition_url(workspace_id: str, project_id: str) -> str:
    return f"/v1/workspaces/{workspace_id}/projects/{project_id}/composition"


# ---------------------------------------------------------------------------
# Fail-closed authorization
# ---------------------------------------------------------------------------


def test_anonymous_callers_get_401(admin_client: TestClient, anon: TestClient) -> None:
    ws = _create_workspace(admin_client)
    project = _root_project(ws)
    url = _composition_url(ws, project)
    assert anon.get(url).status_code == 401
    assert anon.put(url, json={"regions": []}).status_code == 401
    assert anon.post(f"{url}/adaptive", json={"regions": []}).status_code == 401
    assert (
        anon.post(
            f"{url}/preferences", json={"module": "goal-list", "preference": "less"}
        ).status_code
        == 401
    )
    assert anon.get(f"{url}/context").status_code == 401


def test_non_member_missing_project_and_foreign_project_are_the_same_404(
    admin_client, authed_client
) -> None:
    """No existence oracle: stranger, missing id, and another Workspace's
    Project look identical."""
    ws = _create_workspace(admin_client)
    _root_project(ws)
    other_ws = _create_workspace(admin_client, "Other WS")
    other_project = _root_project(other_ws)
    ghost = "proj-that-does-not-exist"

    for target in (ghost, other_project):
        assert authed_client.get(_composition_url(ws, target)).status_code == 404
        assert (
            authed_client.put(_composition_url(ws, target), json={"regions": []}).status_code == 404
        )
    # And the Workspace itself, when the caller is not a member.
    admin_ws = _create_workspace(admin_client, "Admin Only WS")
    admin_project = _root_project(admin_ws)
    assert authed_client.get(_composition_url(admin_ws, admin_project)).status_code == 404


def test_a_viewer_member_reads_but_cannot_write(admin_client, authed_client) -> None:
    ws = _create_workspace(admin_client)
    _add_member(admin_client, ws, "user", "viewer")
    project = _root_project(ws)
    url = _composition_url(ws, project)

    assert authed_client.get(url).status_code == 200
    assert authed_client.get(f"{url}/context").status_code == 200
    r = authed_client.put(url, json={"regions": []})
    assert r.status_code == 403
    r = authed_client.post(f"{url}/adaptive", json={"regions": []})
    assert r.status_code == 403
    r = authed_client.post(f"{url}/preferences", json={"module": "goal-list", "preference": "more"})
    assert r.status_code == 403
    r = authed_client.post(f"{url}/regions/whatever/pin", json={"pinned": True})
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# The composition contract over HTTP
# ---------------------------------------------------------------------------


def test_an_untouched_project_is_offered_empty_without_storing_it(
    admin_client, authed_client
) -> None:
    ws = _create_workspace(admin_client)
    _add_member(admin_client, ws, "user", "editor")
    project = _root_project(ws)

    r = authed_client.get(_composition_url(ws, project))
    assert r.status_code == 200
    body = r.json()
    assert body["revision"] == 0
    assert body["regions"] == []
    # The manifest travels with the composition, so a client can render
    # "what could be here" without a second authority.
    assert {m["module_id"] for m in body["modules"]} == set(project_composition.PROJECT_MODULES)
    assert project_composition.load(ws, project).revision == 0


def test_save_is_revision_checked_and_conflict_reports_the_stored_state(
    admin_client, authed_client
) -> None:
    ws = _create_workspace(admin_client)
    _add_member(admin_client, ws, "user", "editor")
    project = _root_project(ws)
    url = _composition_url(ws, project)

    regions = [
        {"id": "goals-widget", "kind": "goals", "module": "goal-list", "position": 0},
        {"id": "board-widget", "kind": "backlog", "module": "backlog-list", "position": 1},
    ]
    r = authed_client.put(url, json={"regions": regions})
    assert r.status_code == 200, r.text
    revision = r.json()["revision"]

    stale = authed_client.put(
        url, json={"regions": [{"id": "other", "kind": "runs"}], "expectedRevision": revision - 1}
    )
    assert stale.status_code == 409
    detail = stale.json()["detail"]
    assert detail["revision"] == revision

    retry = authed_client.put(
        url,
        json={
            "regions": [{"id": "other", "kind": "runs", "module": "run-list"}],
            "expectedRevision": revision,
        },
    )
    assert retry.status_code == 200
    assert retry.json()["revision"] == revision + 1


def test_unknown_module_is_a_422_not_a_silent_save(admin_client, authed_client) -> None:
    ws = _create_workspace(admin_client)
    _add_member(admin_client, ws, "user", "editor")
    project = _root_project(ws)
    r = authed_client.put(
        _composition_url(ws, project),
        json={"regions": [{"id": "w", "kind": "goals", "module": "definitely-not-shipped"}]},
    )
    assert r.status_code == 422


def test_pin_is_presentation_only_and_the_agent_sees_it(admin_client, authed_client) -> None:
    ws = _create_workspace(admin_client)
    _add_member(admin_client, ws, "user", "editor")
    project = _root_project(ws)
    url = _composition_url(ws, project)

    r = authed_client.put(
        url,
        json={"regions": [{"id": "w1", "kind": "goals", "module": "goal-list"}]},
    )
    revision = r.json()["revision"]
    pinned = authed_client.post(
        f"{url}/regions/w1/pin", json={"pinned": True, "expectedRevision": revision}
    )
    assert pinned.status_code == 200
    assert pinned.json()["region"]["pinned"] is True

    # The pinned region is now Agent-immutable — same store, same rule.
    r = authed_client.post(
        f"{url}/adaptive",
        json={"regions": [{"id": "w1", "kind": "goals"}], "expectedRevision": revision + 1},
    )
    assert r.status_code == 403
    assert "pinned" in r.json()["detail"]


def test_preferences_route_records_and_validates(admin_client, authed_client) -> None:
    ws = _create_workspace(admin_client)
    _add_member(admin_client, ws, "user", "editor")
    project = _root_project(ws)
    url = _composition_url(ws, project)

    r = authed_client.post(
        f"{url}/preferences",
        json={"module": "backlog-list", "preference": "less", "reason": "not this workflow"},
    )
    assert r.status_code == 200
    assert r.json()["count"] == 1

    stored = project_composition.module_preferences(ws, project)
    assert stored["backlog-list"]["preference"] == "less"
    assert stored["backlog-list"]["reason"] == "not this workflow"

    r = authed_client.post(
        f"{url}/preferences", json={"module": "backlog-list", "preference": "ban"}
    )
    assert r.status_code == 422
    r = authed_client.post(f"{url}/preferences", json={"module": "ghost", "preference": "less"})
    assert r.status_code == 422


def test_context_endpoint_returns_this_project_only(admin_client, authed_client) -> None:
    ws = _create_workspace(admin_client)
    _add_member(admin_client, ws, "user", "editor")
    project = _root_project(ws)
    other_url = _composition_url(ws, _root_project(ws))
    # A second Project in the same Workspace with its own state.
    store = workspace_authority.canonical_store_for_tests().project_store
    sibling = asyncio.run(
        store.create(workspace_id=ws, parent_project_id=project, name="sibling")
    ).project_id

    authed_client.put(
        other_url, json={"regions": [{"id": "root-w", "kind": "goals", "module": "goal-list"}]}
    )
    authed_client.put(
        _composition_url(ws, sibling),
        json={"regions": [{"id": "sibling-w", "kind": "design", "module": "design-surface"}]},
    )
    authed_client.post(
        f"{other_url}/preferences", json={"module": "goal-list", "preference": "more"}
    )

    r = authed_client.get(f"{_composition_url(ws, project)}/context")
    assert r.status_code == 200
    context: dict[str, Any] = r.json()
    assert context["project_id"] == project
    assert context["is_root"] is True
    assert {r_["id"] for r_ in context["regions"]} == {"root-w"}
    assert "goal-list" in context["preferences"]
    assert "design-surface" not in context["preferences"]
    assert context["can_write"] is True


# ---------------------------------------------------------------------------
# Parity: route and chat tool land in the same durable row
# ---------------------------------------------------------------------------


def test_route_compose_and_tool_compose_are_one_authority(
    admin_client, authed_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services import chat_completion

    ws = _create_workspace(admin_client)
    _add_member(admin_client, ws, "user", "editor")
    project = _root_project(ws)

    # The route's write: two regions, one of which the user then pins.
    r = authed_client.post(
        f"{_composition_url(ws, project)}/adaptive",
        json={
            "regions": [
                {
                    "id": "approvals-widget",
                    "kind": "runs",
                    "module": "run-card",
                    "position": 0,
                    "reason": "a Run is paused awaiting settlement",
                },
                {
                    "id": "runs-widget",
                    "kind": "runs",
                    "module": "run-list",
                    "position": 1,
                    "reason": "recent Runs on this Project",
                },
            ]
        },
    )
    assert r.status_code == 200, r.text
    revision = r.json()["revision"]

    # The user pins the approvals widget: the Agent must leave it alone.
    r = authed_client.post(
        f"{_composition_url(ws, project)}/regions/approvals-widget/pin",
        json={"pinned": True, "expectedRevision": revision},
    )
    assert r.status_code == 200, r.text

    # The Agent's write through chat, bound to the same turn context.
    monkeypatch.setattr(chat_completion, "_chat_workspace_id", chat_completion._chat_workspace_id)
    chat_completion._chat_workspace_id.set(ws)
    chat_completion._chat_project_id.set(project)
    result = asyncio.run(
        chat_completion._tool_compose_project_adaptive(
            {
                "regions": [
                    {
                        "id": "creative-widget",
                        "kind": "design",
                        "module": "design-surface",
                        "position": 1,
                        "reason": "creative work is active on this Project",
                    }
                ]
            },
            "user",
            None,
        )
    )
    assert result["composed"] is True, result
    assert result["revision"] == revision + 2

    stored = project_composition.load(ws, project)
    by_id = {region.id: region for region in stored.layout.regions}
    # The user's pinned widget survived the Agent's compose untouched.
    assert by_id["approvals-widget"].pinned is True
    assert by_id["approvals-widget"].module == "run-card"
    # And the Agent's widget landed in the unpinned space of the same row.
    assert by_id["creative-widget"].module == "design-surface"


def test_malformed_region_is_a_422_not_a_500(admin_client, authed_client) -> None:
    """An impossible layout is the caller's error: Pydantic refuses are 422.

    `HomeRegionBody` carries the shape fields as plain strings, so `kind`,
    region id, module and resource_type shapes are enforced when the route
    converts to `HomeRegion`/`HomeLayout`. Every refusal below happens after
    authorization and must surface as client validation, never a 500.
    """
    workspace_id = _create_workspace(admin_client)
    _add_member(admin_client, workspace_id, "user", "editor")
    project_id = _root_project(workspace_id)
    url = _composition_url(workspace_id, project_id)
    for regions in (
        [{"id": "r1", "kind": "unknown"}],
        [{"id": "bad id!", "kind": "note"}],
        [{"id": "r1", "kind": "note", "module": "Bad_Module"}],
        [{"id": "r1", "kind": "goals", "resource_type": "not-a-type"}],
        [{"id": "dup", "kind": "note"}, {"id": "dup", "kind": "note"}],
        [{"id": f"r{i}", "kind": "note"} for i in range(49)],
    ):
        r = authed_client.put(url, json={"regions": regions})
        assert r.status_code == 422, (regions, r.status_code, r.text)
    r = authed_client.post(f"{url}/adaptive", json={"regions": [{"id": "r1", "kind": "unknown"}]})
    assert r.status_code == 422
