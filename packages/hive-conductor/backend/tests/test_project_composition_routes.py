"""Composition runtime routes (#2554) — authorization, controls, honest data.

Driven against the app like every other route suite, over the real canonical
Workspace authority and the real canonical Project scope tree (the
`chat_run_spine` container owns both, per ADR-092326-97c4). What these pin:

- fail-closed authorization on both hosts: anonymous 401, non-member 404 (no
  existence oracle), viewer member 403 on writes, and a project that is not
  the caller's in *this* Workspace is the same 404 a missing one is;
- the granular controls over HTTP: add / configure / move / resize / pin /
  remove, each revision-checked, each refusing out-of-contract payloads with
  422 and stale revisions with 409 carrying the stored layout;
- the Agent's project-scope compose path honors the same pinned-space
  boundary the Home route serves;
- widget data for bound instances comes from the named canonical readers —
  ok for a visible resource, denied for a missing/foreign one, unsupported
  for an unbound instance — never a fabricated row.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
import stores
from fastapi.testclient import TestClient
from main import app
from services import home_layouts, home_projections

pytestmark = pytest.mark.usefixtures("chat_run_spine")


@pytest.fixture(autouse=True)
def _clean_home_state():
    for store in (home_layouts.layout_store, home_projections.dismissal_store):
        for key in list(store.keys()):
            store.pop(key, None)
    yield
    for store in (home_layouts.layout_store, home_projections.dismissal_store):
        for key in list(store.keys()):
            store.pop(key, None)


@pytest.fixture
def anon() -> TestClient:
    return TestClient(app)


def _create_workspace(admin_client: TestClient, name: str) -> str:
    r = admin_client.post("/v1/workspaces", json={"persona_template_id": "pm_fleet", "name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _add_member(admin_client: TestClient, workspace_id: str, user_id: str, role: str) -> None:
    r = admin_client.post(
        f"/v1/workspaces/{workspace_id}/members", json={"user_id": user_id, "role": role}
    )
    assert r.status_code == 200, r.text


def _create_project(workspace_id: str, name: str) -> str:
    """A child Project in the canonical scope tree (#38) — the same store the
    routes authorize against, through the engine's one container."""
    from services.engine import get_engine

    store = get_engine().project_scope_store
    assert store is not None, "the canonical project scope store must be wired for these tests"

    async def _make() -> str:
        root = await store.create_root(workspace_id)
        child = await store.create(
            workspace_id=workspace_id, parent_project_id=root.project_id, name=name
        )
        return child.project_id

    return asyncio.run(_make())


def _composition_path(workspace_id: str, project_id: str) -> str:
    return f"/v1/workspaces/{workspace_id}/projects/{project_id}/composition"


def _add_card(
    client: TestClient,
    workspace_id: str,
    project_id: str,
    *,
    module: str = "backlog-card",
    resource_id: str | None = None,
    config: dict[str, Any] | None = None,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"module": module}
    if resource_id is not None:
        body["resourceType"] = "backlog_item"
        body["resourceId"] = resource_id
    if config is not None:
        body["config"] = config
    if expected_revision is not None:
        body["expectedRevision"] = expected_revision
    r = client.post(f"{_composition_path(workspace_id, project_id)}/regions", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _create_backlog_item(client: TestClient, workspace_id: str, title: str) -> str:
    r = client.post(
        "/v1/backlog", json={"title": title, "workspace_id": workspace_id, "source": "user request"}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------------------------------------------------------------------------
# Fail-closed authorization
# ---------------------------------------------------------------------------


def test_anonymous_callers_get_401(admin_client: TestClient, anon: TestClient) -> None:
    ws = _create_workspace(admin_client, "Composition auth WS")
    project = _create_project(ws, "Auth project")
    base = _composition_path(ws, project)
    assert anon.get(base).status_code == 401
    assert anon.put(base, json={"regions": []}).status_code == 401
    assert anon.post(f"{base}/regions", json={"module": "note"}).status_code == 401
    assert anon.get(f"/v1/workspaces/{ws}/composition/modules").status_code == 401
    assert anon.get(f"{base}/widget-data/whatever").status_code == 401


def test_a_non_member_gets_the_missing_workspace_answer(admin_client, authed_client) -> None:
    ws = _create_workspace(admin_client, "Composition non-member WS")
    project = _create_project(ws, "Non-member project")
    base = _composition_path(ws, project)
    assert authed_client.get(base).status_code == 404
    assert authed_client.post(f"{base}/regions", json={"module": "note"}).status_code == 404
    ghost = "ws-that-does-not-exist"
    assert authed_client.get(_composition_path(ghost, project)).status_code == 404


def test_a_viewer_member_reads_but_cannot_write(admin_client, authed_client) -> None:
    ws = _create_workspace(admin_client, "Composition viewer WS")
    _add_member(admin_client, ws, "user", "viewer")
    project = _create_project(ws, "Viewer project")
    base = _composition_path(ws, project)

    assert authed_client.get(base).status_code == 200
    assert authed_client.get(f"/v1/workspaces/{ws}/composition/modules").status_code == 200
    assert authed_client.put(base, json={"regions": []}).status_code == 403
    assert authed_client.post(f"{base}/regions", json={"module": "note"}).status_code == 403
    assert authed_client.post(f"{base}/adaptive/compose", json={"regions": []}).status_code == 403


def test_a_project_from_another_workspace_is_the_missing_project_answer(admin_client) -> None:
    """The canonical tree is the authority: a project id is only a project of
    *this* Workspace for *this* caller — anything else is 404, never a
    composition keyed to somebody else's scope."""
    ws_a = _create_workspace(admin_client, "Composition owner WS")
    ws_b = _create_workspace(admin_client, "Composition other WS")
    foreign = _create_project(ws_a, "Foreign project")

    r = admin_client.get(_composition_path(ws_b, foreign))
    assert r.status_code == 404
    r = admin_client.post(f"{_composition_path(ws_b, foreign)}/regions", json={"module": "note"})
    assert r.status_code == 404
    r = admin_client.get(_composition_path(ws_a, "project-does-not-exist"))
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# The controls over HTTP
# ---------------------------------------------------------------------------


def test_an_unsaved_project_is_offered_the_default_without_storing_it(
    admin_client, authed_client
) -> None:
    ws = _create_workspace(admin_client, "Composition default WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Default project")

    body = authed_client.get(_composition_path(ws, project)).json()
    assert body["revision"] == 0
    assert body["regions"]
    assert all(region["pinned"] is False for region in body["regions"])
    # Offered, not persisted.
    assert (
        home_layouts.load_scope(
            home_layouts.CompositionScope(host="project", workspace_id=ws, project_id=project)
        ).revision
        == 0
    )


def test_add_configure_move_resize_pin_remove_over_http(admin_client, authed_client) -> None:
    """One editor drives every durable control through the API, each write
    revision-checked, each read-back from the durable row."""
    ws = _create_workspace(admin_client, "Composition controls WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Controls project")
    item = _create_backlog_item(authed_client, ws, "Composed item")

    # Start from an explicitly emptied composition so the assertions below
    # read only the instances this test adds.
    r = authed_client.put(_composition_path(ws, project), json={"regions": []})
    assert r.status_code == 200, r.text

    # Add — instance id minted, module identity persisted.
    added = _add_card(
        authed_client, ws, project, resource_id=item, config={"show_dependencies": True}
    )
    assert added["ok"] is True
    region = added["regions"][-1]
    assert region["id"].startswith("wi-")
    assert region["module"] == "backlog-card"
    assert region["module_version"] == "1.0.0"
    assert region["config"] == {"show_dependencies": True}
    revision = added["revision"]

    # Configure.
    r = authed_client.post(
        f"{_composition_path(ws, project)}/regions/{region['id']}/configure",
        json={"config": {"show_dependencies": False}, "expectedRevision": revision},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    revision = body["revision"]
    assert body["regions"][-1]["config"] == {"show_dependencies": False}

    # Add a second, then move the first ahead of it (reorder).
    second = _add_card(authed_client, ws, project, expected_revision=revision)
    revision = second["revision"]
    r = authed_client.post(
        f"{_composition_path(ws, project)}/regions/{region['id']}/move",
        json={"position": 0, "expectedRevision": revision},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    revision = body["revision"]
    cards = [x for x in body["regions"] if x["module"] == "backlog-card"]
    assert next(x["id"] for x in cards) == region["id"]
    assert [x["position"] for x in body["regions"]] == list(range(len(body["regions"])))

    # Resize.
    r = authed_client.post(
        f"{_composition_path(ws, project)}/regions/{region['id']}/resize",
        json={"size": "2", "expectedRevision": revision},
    )
    assert r.status_code == 200, r.text
    revision = r.json()["revision"]
    assert r.json()["regions"][-1]["size"] == "2" or any(
        x["id"] == region["id"] and x["size"] == "2" for x in r.json()["regions"]
    )

    # Pin — presentation only, resource untouched.
    r = authed_client.post(
        f"{_composition_path(ws, project)}/regions/{region['id']}/pin",
        json={"pinned": True, "expectedRevision": revision},
    )
    assert r.status_code == 200, r.text
    revision = r.json()["revision"]
    assert r.json()["region"]["pinned"] is True
    assert r.json()["region"]["resource_id"] == item
    assert stores.backlog_items[item].title == "Composed item"  # nothing forked

    # Remove the second card.
    second_id = second["regions"][-1]["id"]
    r = authed_client.delete(
        f"{_composition_path(ws, project)}/regions/{second_id}?expectedRevision={revision}"
    )
    assert r.status_code == 200, r.text
    final = authed_client.get(_composition_path(ws, project)).json()
    assert [x["id"] for x in final["regions"]] == [region["id"]]
    assert [x["position"] for x in final["regions"]] == [0]
    assert stores.backlog_items[item].title == "Composed item"  # still nothing forked


def test_a_stale_revision_gets_409_carrying_the_stored_composition(admin_client) -> None:
    ws = _create_workspace(admin_client, "Composition conflict WS")
    project = _create_project(ws, "Conflict project")
    first = admin_client.put(_composition_path(ws, project), json={"regions": []})
    assert first.status_code == 200

    r = admin_client.post(
        f"{_composition_path(ws, project)}/regions",
        json={"module": "note", "expectedRevision": 0},
    )
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["revision"] == 1  # what the row actually is now


def test_out_of_contract_payloads_get_422(admin_client, authed_client) -> None:
    ws = _create_workspace(admin_client, "Composition hostile WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Hostile project")
    base = _composition_path(ws, project)

    # Unknown module.
    r = authed_client.post(f"{base}/regions", json={"module": "link-card-grid"})
    assert r.status_code == 422
    # Closed config schema: a dispatch-shaped key has nowhere to land.
    r = authed_client.post(
        f"{base}/regions",
        json={"module": "goal-card", "config": {"url": "http://attacker.example"}},
    )
    assert r.status_code == 422
    # A binding outside the module's closed resource-type set.
    r = authed_client.post(
        f"{base}/regions",
        json={"module": "goal-card", "resourceType": "run", "resourceId": "run-1"},
    )
    assert r.status_code == 422
    # Unknown resize value.
    added = _add_card(authed_client, ws, project)
    region_id = added["regions"][-1]["id"]
    r = authed_client.post(f"{base}/regions/{region_id}/resize", json={"size": "fullscreen"})
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# The Agent boundary on the Project host
# ---------------------------------------------------------------------------


def test_the_agent_cannot_compose_pinned_project_regions(admin_client) -> None:
    ws = _create_workspace(admin_client, "Composition agent WS")
    project = _create_project(ws, "Agent project")
    item = _create_backlog_item(admin_client, ws, "Pinned item")
    added = _add_card(admin_client, ws, project, resource_id=item)
    region_id = added["regions"][-1]["id"]
    r = admin_client.post(
        f"{_composition_path(ws, project)}/regions/{region_id}/pin",
        json={"pinned": True, "expectedRevision": added["revision"]},
    )
    assert r.status_code == 200

    # A compose payload rewriting the pinned instance is refused with 403.
    r = admin_client.post(
        f"{_composition_path(ws, project)}/adaptive/compose",
        json={"regions": [{"id": region_id, "kind": "backlog", "pinned": False}]},
    )
    assert r.status_code == 403
    # A pinned-up compose payload is refused the same way.
    r = admin_client.post(
        f"{_composition_path(ws, project)}/adaptive/compose",
        json={"regions": [{"id": "sneaky", "kind": "runs", "pinned": True}]},
    )
    assert r.status_code == 403
    # The pinned instance survived both refusals, and an empty compose is a
    # legal no-op over pinned space.
    r = admin_client.post(
        f"{_composition_path(ws, project)}/adaptive/compose", json={"regions": []}
    )
    assert r.status_code == 200
    body = r.json()
    assert [x["id"] for x in body["regions"]] == [region_id]
    assert body["regions"][0]["pinned"] is True


# ---------------------------------------------------------------------------
# Bound widget data and the module catalog
# ---------------------------------------------------------------------------


def test_widget_data_answers_from_canonical_reads_only(admin_client, authed_client) -> None:
    ws = _create_workspace(admin_client, "Composition widget WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Widget project")
    item = _create_backlog_item(authed_client, ws, "Widget item")

    visible = _add_card(authed_client, ws, project, resource_id=item)
    visible_id = visible["regions"][-1]["id"]
    foreign = _add_card(authed_client, ws, project, resource_id="item-not-there")
    foreign_id = foreign["regions"][-1]["id"]
    unbound = _add_card(authed_client, ws, project, module="note")
    unbound_id = unbound["regions"][-1]["id"]
    base = _composition_path(ws, project)

    r = authed_client.get(f"{base}/widget-data/{visible_id}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert body["data"]["item"]["id"] == item

    # Missing or foreign answers identically: denied, never fabricated.
    r = authed_client.get(f"{base}/widget-data/{foreign_id}")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "denied"
    assert body["data"] is None

    # An instance that binds nothing says so honestly.
    r = authed_client.get(f"{base}/widget-data/{unbound_id}")
    assert r.json()["status"] == "unsupported"

    # An id that is not an instance of *this* composition is 404.
    r = authed_client.get(f"{base}/widget-data/wi-not-in-this-composition")
    assert r.status_code == 404

    # The binding came from the stored row: the answer names the composition's
    # own binding, and the route takes no resource pair from the caller.
    answer = authed_client.get(f"{base}/widget-data/{visible_id}").json()
    assert answer["resource_id"] == item
    assert answer["instance_id"] == visible_id


def test_home_widget_data_and_home_granular_controls(admin_client, authed_client) -> None:
    """The Home host has the same granular controls and widget-data read."""
    ws = _create_workspace(admin_client, "Composition home controls WS")
    _add_member(admin_client, ws, "user", "editor")
    item = _create_backlog_item(authed_client, ws, "Home widget item")

    r = authed_client.post(
        f"/v1/workspaces/{ws}/home/regions",
        json={
            "module": "backlog-card",
            "resourceType": "backlog_item",
            "resourceId": item,
        },
    )
    assert r.status_code == 200, r.text
    added = r.json()
    region = added["regions"][-1]
    assert region["id"].startswith("wi-")
    revision = added["revision"]

    r = authed_client.get(f"/v1/workspaces/{ws}/home/widget-data/{region['id']}")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["data"]["item"]["id"] == item

    r = authed_client.post(
        f"/v1/workspaces/{ws}/home/regions/{region['id']}/configure",
        json={"config": {"show_dependencies": True}, "expectedRevision": revision},
    )
    assert r.status_code == 200, r.text
    assert r.json()["regions"][-1]["config"] == {"show_dependencies": True}

    r = authed_client.delete(
        f"/v1/workspaces/{ws}/home/regions/{region['id']}?expectedRevision={r.json()['revision']}"
    )
    assert r.status_code == 200, r.text
    remaining = r.json()["regions"]
    assert all(x["id"] != region["id"] for x in remaining)


def test_two_projects_hold_independent_compositions_over_http(admin_client) -> None:
    ws = _create_workspace(admin_client, "Composition two projects WS")
    alpha = _create_project(ws, "Alpha")
    beta = _create_project(ws, "Beta")
    item_a = _create_backlog_item(admin_client, ws, "Alpha item")
    item_b = _create_backlog_item(admin_client, ws, "Beta item")

    added_a = _add_card(admin_client, ws, alpha, resource_id=item_a)
    added_b = _add_card(admin_client, ws, beta, resource_id=item_b)

    body_a = admin_client.get(_composition_path(ws, alpha)).json()
    body_b = admin_client.get(_composition_path(ws, beta)).json()
    card_a = next(x for x in body_a["regions"] if x["module"] == "backlog-card")
    card_b = next(x for x in body_b["regions"] if x["module"] == "backlog-card")
    assert card_a["resource_id"] == item_a
    assert card_b["resource_id"] == item_b
    assert card_a["id"] != card_b["id"]
    assert added_a["revision"] == added_b["revision"]  # independent rows, both at 1


def test_the_module_catalog_lists_identity_not_dispatch(admin_client, authed_client) -> None:
    ws = _create_workspace(admin_client, "Composition catalog WS")
    _add_member(admin_client, ws, "user", "editor")
    r = authed_client.get(f"/v1/workspaces/{ws}/composition/modules")
    assert r.status_code == 200
    modules = {m["module_id"]: m for m in r.json()["modules"]}
    assert "goal-card" in modules and "note" in modules
    goal_card = modules["goal-card"]
    assert goal_card["version"] == "1.0.0"
    assert goal_card["resource_types"] == ["goal"]
    schema = goal_card["config_schema"]
    assert schema["additionalProperties"] is False
    assert set(schema.get("properties", {}).keys()) <= {"show_runs"}
    # No catalog entry offers anything a client could dispatch to.
    for entry in modules.values():
        assert "url" not in entry and "endpoint" not in entry and "actions" not in entry
