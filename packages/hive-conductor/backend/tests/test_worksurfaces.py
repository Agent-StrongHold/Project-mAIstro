"""Named worksurface views (#2806 AC1) and personal layouts (D1).

What these pin:

- a new host is seeded with the Home / Know / Do / Make presets; a host with
  an existing flat layout migrates to exactly one default view holding that
  layout, untouched, and legacy flat readers keep working;
- the seed-vs-migrate decision is made once: a later flat save cannot make
  the presets disappear;
- views have stable ids, titles, order and per-view regions + revisions;
  add / rename / reorder / delete work and are revision-checked;
- writes land in the caller's personal layer: another member keeps seeing
  the baseline, and the shared flat row is untouched until a publish;
- the Agent's adaptive compose targets the requesting user's personal layer
  and keeps the pinned-region rule;
- publish is gated (workspaces.write through the middleware) and replaces
  the baseline, including the default view's flat row.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient
from main import app
from services import home_layouts, home_projections, worksurfaces
from services.authorization import required_permission
from services.home_layouts import (
    CompositionScope,
    HomeLayout,
    HomeRegion,
    LayoutConflictError,
    LayoutError,
    PinnedRegionWriteError,
)


@pytest.fixture(autouse=True)
def _clean_state():
    stores_ = (home_layouts.layout_store, home_projections.dismissal_store, worksurfaces.view_store)
    for store in stores_:
        for key in list(store.keys()):
            store.pop(key, None)
    yield
    for store in stores_:
        for key in list(store.keys()):
            store.pop(key, None)


def _home(ws: str = "ws-views") -> CompositionScope:
    return CompositionScope(host="home", workspace_id=ws)


def _ids(snapshot: worksurfaces.ViewsSnapshot) -> list[str]:
    return [v.id for v in snapshot.views]


def _view(snapshot: worksurfaces.ViewsSnapshot, view_id: str) -> worksurfaces.MergedView:
    return next(v for v in snapshot.views if v.id == view_id)


# --- seeding and migration ---------------------------------------------------


def test_a_new_host_is_seeded_with_the_four_presets() -> None:
    snap = worksurfaces.list_views(_home(), "alice")
    assert _ids(snap) == ["home", "know", "do", "make"]
    assert [v.title for v in snap.views] == ["Home", "Know", "Do", "Make"]
    home = _view(snap, "home")
    assert home.is_default and home.layer == "baseline"
    # The default view is the host's existing default composition.
    assert [r.id for r in home.regions] == [r.id for r in home_layouts.default_layout().regions]
    assert {r.module for r in _view(snap, "do").regions} == {
        "goal-list",
        "backlog-list",
        "attention-inbox",
        "run-list",
    }
    # Know has no module of its own yet: a labelled note, not borrowed data.
    know = _view(snap, "know").regions
    assert [r.kind for r in know] == ["note"]
    assert "knowledge folder" in know[0].config["text"]
    # Seeding writes the catalog, never the flat layout.
    assert home_layouts.load("ws-views").revision == 0


def test_an_existing_flat_layout_migrates_to_one_default_view_without_loss() -> None:
    saved = HomeLayout(regions=[HomeRegion(id="mine", kind="runs", pinned=True)])
    home_layouts.save_layout("ws-legacy", saved)

    snap = worksurfaces.list_views(_home("ws-legacy"), "alice")
    assert _ids(snap) == ["home"]
    home = _view(snap, "home")
    assert [(r.id, r.pinned) for r in home.regions] == [("mine", True)]
    assert home.revision == 1
    # Legacy readers keep seeing the same row.
    assert [r.id for r in home_layouts.effective("ws-legacy").layout.regions] == ["mine"]


def test_bulk_migration_is_idempotent_and_covers_projects() -> None:
    home_layouts.save_layout("ws-a", HomeLayout(regions=[HomeRegion(id="a", kind="goals")]))
    project = CompositionScope(host="project", workspace_id="ws-a", project_id="p1")
    home_layouts.save_composition(project, HomeLayout(regions=[HomeRegion(id="p", kind="runs")]))

    assert worksurfaces.migrate_flat_layouts() == 2
    assert worksurfaces.migrate_flat_layouts() == 0
    assert _ids(worksurfaces.list_views(project, "alice")) == ["home"]


def test_a_later_flat_save_does_not_unseed_the_presets() -> None:
    worksurfaces.list_views(_home(), "alice")
    home_layouts.save_layout("ws-views", HomeLayout(regions=[HomeRegion(id="x", kind="goals")]))
    snap = worksurfaces.list_views(_home(), "alice")
    assert _ids(snap) == ["home", "know", "do", "make"]
    assert [r.id for r in _view(snap, "home").regions] == ["x"]


# --- view list operations ----------------------------------------------------


def test_add_rename_reorder_delete_are_personal_and_revision_checked() -> None:
    scope = _home()
    snap = worksurfaces.add_view(scope, "alice", title="  Write  ")
    added = snap.views[-1]
    assert added.title == "Write" and added.personal_only and added.id.startswith("wv-")

    snap = worksurfaces.rename_view(scope, "alice", "do", title="Tasks", expected_revision=1)
    assert _view(snap, "do").title == "Tasks"
    with pytest.raises(LayoutConflictError):
        worksurfaces.rename_view(scope, "alice", "do", title="Stale", expected_revision=1)

    order = [added.id, "make", "do", "know", "home"]
    snap = worksurfaces.reorder_views(scope, "alice", order)
    assert _ids(snap) == order
    with pytest.raises(LayoutError):
        worksurfaces.reorder_views(scope, "alice", ["home"])

    snap = worksurfaces.delete_view(scope, "alice", "know")
    assert "know" not in _ids(snap) and snap.hidden_view_ids == ["know"]
    snap = worksurfaces.delete_view(scope, "alice", added.id)
    assert added.id not in _ids(snap)
    with pytest.raises(LayoutError):
        worksurfaces.delete_view(scope, "alice", "home")

    # Bob never saw any of it: the baseline is untouched.
    assert _ids(worksurfaces.list_views(scope, "bob")) == ["home", "know", "do", "make"]

    # Reset restores a deleted baseline view for Alice.
    snap = worksurfaces.reset_view(scope, "alice", "know")
    assert "know" in _ids(snap)


def test_view_titles_are_validated() -> None:
    with pytest.raises(LayoutError):
        worksurfaces.add_view(_home(), "alice", title="   ")
    with pytest.raises(LayoutError):
        worksurfaces.add_view(_home(), "alice", title="x" * 65)


# --- region writes in a view -------------------------------------------------


def test_region_writes_land_in_the_callers_layer_only() -> None:
    scope = _home()
    snap = worksurfaces.add_view_region(
        scope, "alice", "home", module="note", config={"text": "hi"}
    )
    home = _view(snap, "home")
    assert home.layer == "personal"
    assert home.regions[-1].module == "note"
    assert home.revision == 1
    # The shared flat row and Bob's view are unchanged.
    assert home_layouts.load("ws-views").revision == 0
    assert _view(worksurfaces.list_views(scope, "bob"), "home").layer == "baseline"

    note_id = home.regions[-1].id
    snap = worksurfaces.region_control(
        scope, "alice", "home", note_id, "move", position=0, expected_revision=1
    )
    assert _view(snap, "home").regions[0].id == note_id
    snap = worksurfaces.region_control(scope, "alice", "home", note_id, "pin", pinned=True)
    assert _view(snap, "home").regions[0].pinned
    snap = worksurfaces.region_control(scope, "alice", "home", note_id, "resize", size="2")
    assert _view(snap, "home").regions[0].size == "2"
    snap = worksurfaces.region_control(
        scope, "alice", "home", note_id, "configure", config={"text": "edited"}
    )
    assert _view(snap, "home").regions[0].config["text"] == "edited"
    with pytest.raises(LayoutError):
        worksurfaces.region_control(scope, "alice", "home", note_id, "configure", config={"x": 1})
    with pytest.raises(LayoutConflictError):
        worksurfaces.region_control(scope, "alice", "home", note_id, "remove", expected_revision=1)
    snap = worksurfaces.region_control(scope, "alice", "home", note_id, "remove")
    assert note_id not in {r.id for r in _view(snap, "home").regions}


def test_unknown_modules_and_controls_are_refused() -> None:
    with pytest.raises(LayoutError):
        worksurfaces.add_view_region(_home(), "alice", "do", module="nope")
    with pytest.raises(LayoutError):
        worksurfaces.region_control(_home(), "alice", "do", "preset-do-goals", "explode")
    with pytest.raises(LayoutError):
        worksurfaces.add_view_region(_home(), "alice", "missing-view", module="note")


# --- Agent adaptive compose --------------------------------------------------


def test_agent_compose_targets_the_requesting_users_layer_and_keeps_pins() -> None:
    scope = _home()
    worksurfaces.region_control(scope, "alice", "do", "preset-do-goals", "pin", pinned=True)
    snap = worksurfaces.compose_adaptive_view(
        scope,
        "alice",
        "do",
        [HomeRegion(id="agent-runs", kind="runs", reason="failed runs need you")],
    )
    regions = {r.id: r for r in _view(snap, "do").regions}
    assert regions["preset-do-goals"].pinned
    assert regions["preset-do-goals"].position == 0
    assert set(regions) == {"preset-do-goals", "agent-runs"}
    # Bob's Do view still follows the baseline.
    assert len(_view(worksurfaces.list_views(scope, "bob"), "do").regions) == 4

    with pytest.raises(PinnedRegionWriteError):
        worksurfaces.compose_adaptive_view(
            scope, "alice", "do", [HomeRegion(id="preset-do-goals", kind="goals")]
        )
    with pytest.raises(PinnedRegionWriteError):
        worksurfaces.compose_adaptive_view(
            scope, "alice", "do", [HomeRegion(id="sneak", kind="runs", pinned=True)]
        )


# --- publish -----------------------------------------------------------------


def test_publish_promotes_the_callers_views_to_the_baseline() -> None:
    scope = _home()
    worksurfaces.add_view_region(scope, "alice", "home", module="note", config={"text": "shared"})
    worksurfaces.delete_view(scope, "alice", "make")
    worksurfaces.rename_view(scope, "alice", "do", title="Tasks")
    bob_before = worksurfaces.rename_view(scope, "bob", "know", title="Library")

    snap = worksurfaces.publish_views(scope, "alice", expected_revision=1)
    assert snap.baseline_revision == 2
    assert _ids(snap) == ["home", "know", "do"]
    assert all(v.layer == "baseline" for v in snap.views)
    # The default view's regions went to the flat row legacy readers use.
    flat = home_layouts.load("ws-views")
    assert flat.revision == 1
    assert flat.layout.regions[-1].config["text"] == "shared"

    bob = worksurfaces.list_views(scope, "bob")
    assert _ids(bob) == ["home", "know", "do"]
    assert _view(bob, "do").title == "Tasks"
    # Bob's own override still shadows the baseline.
    assert _view(bob, "know").title == "Library"
    assert bob.revision == bob_before.revision

    with pytest.raises(LayoutConflictError):
        worksurfaces.publish_views(scope, "alice", expected_revision=1)


def test_the_publish_path_is_gated_while_personal_writes_stay_member_scoped() -> None:
    assert required_permission("POST", "/v1/workspaces/w/home/views/publish") == "workspaces.write"
    assert (
        required_permission("POST", "/v1/workspaces/w/projects/p/composition/views/publish")
        == "workspaces.write"
    )
    assert required_permission("POST", "/v1/workspaces/w/home/views") is None
    assert required_permission("POST", "/v1/workspaces/w/home/views/do/rename") is None
    assert required_permission("PUT", "/v1/workspaces/w/home/views/do/regions") is None
    assert required_permission("PUT", "/v1/workspaces/w/home/layout") is None


# --- HTTP ---------------------------------------------------------------------


def _create_workspace(admin_client: TestClient, name: str = "Views WS") -> str:
    r = admin_client.post("/v1/workspaces", json={"persona_template_id": "pm_fleet", "name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _add_member(admin_client: TestClient, workspace_id: str, user_id: str, role: str) -> None:
    r = admin_client.post(
        f"/v1/workspaces/{workspace_id}/members", json={"user_id": user_id, "role": role}
    )
    assert r.status_code == 200, r.text


def test_home_views_over_http(admin_client: TestClient, authed_client: TestClient) -> None:
    anon = TestClient(app)
    ws = _create_workspace(admin_client)
    base = f"/v1/workspaces/{ws}/home/views"

    assert anon.get(base).status_code == 401
    assert authed_client.get(base).status_code == 404  # not a member yet

    _add_member(admin_client, ws, "user", "viewer")
    listed = authed_client.get(base)
    assert listed.status_code == 200, listed.text
    assert [v["id"] for v in listed.json()["views"]] == ["home", "know", "do", "make"]
    assert authed_client.post(base, json={"title": "Mine"}).status_code == 403

    _add_member(admin_client, ws, "user", "editor")
    added = authed_client.post(base, json={"title": "Write"})
    assert added.status_code == 200, added.text
    write_id = added.json()["views"][-1]["id"]
    assert added.json()["views"][-1]["personalOnly"] is True

    region = authed_client.post(f"{base}/{write_id}/regions", json={"module": "note"})
    assert region.status_code == 200, region.text
    view = region.json()["view"]
    region_id = view["regions"][0]["id"]
    resized = authed_client.post(
        f"{base}/{write_id}/regions/{region_id}/resize",
        json={"size": "2", "expectedRevision": view["revision"]},
    )
    assert resized.status_code == 200, resized.text
    stale = authed_client.post(
        f"{base}/{write_id}/regions/{region_id}/resize",
        json={"size": "1", "expectedRevision": view["revision"]},
    )
    assert stale.status_code == 409
    bad = authed_client.post(f"{base}/{write_id}/regions/{region_id}/explode", json={})
    assert bad.status_code == 422

    renamed = authed_client.post(f"{base}/do/rename", json={"title": "Tasks"})
    assert renamed.status_code == 200 and renamed.json()["view"]["title"] == "Tasks"
    assert authed_client.post(f"{base}/home/delete", json={}).status_code == 422

    compose = authed_client.post(
        f"{base}/do/adaptive/compose",
        json={"regions": [{"id": "agent-a", "kind": "runs", "reason": "because"}]},
    )
    assert compose.status_code == 200, compose.text

    # The admin (owner) still sees the untouched baseline.
    admin_view = admin_client.get(base).json()
    assert [v["id"] for v in admin_view["views"]] == ["home", "know", "do", "make"]
    assert next(v for v in admin_view["views"] if v["id"] == "do")["title"] == "Do"

    # An unelevated editor cannot publish; the owner (admin) can.
    assert authed_client.post(f"{base}/publish", json={}).status_code == 403
    published = admin_client.post(f"{base}/publish", json={"expectedRevision": 1})
    assert published.status_code == 200, published.text
    assert published.json()["baselineRevision"] == 2

    # The legacy flat endpoint still answers for the default view.
    assert authed_client.get(f"/v1/workspaces/{ws}/home/layout").status_code == 200


@pytest.mark.usefixtures("chat_run_spine")
def test_project_views_over_http(admin_client: TestClient, authed_client: TestClient) -> None:
    from services.engine import get_engine

    ws = _create_workspace(admin_client, "Project views WS")
    _add_member(admin_client, ws, "user", "editor")
    store = get_engine().project_scope_store
    assert store is not None

    async def _make() -> str:
        root = await store.create_root(ws)
        child = await store.create(workspace_id=ws, parent_project_id=root.project_id, name="P")
        return child.project_id

    project_id = asyncio.run(_make())
    base = f"/v1/workspaces/{ws}/projects/{project_id}/composition/views"
    listed = authed_client.get(base)
    assert listed.status_code == 200, listed.text
    body: dict[str, Any] = listed.json()
    assert [v["id"] for v in body["views"]] == ["home", "know", "do", "make"]
    # A project's default view starts empty, like the flat project default.
    assert body["views"][0]["regions"] == []

    assert (
        authed_client.get(f"/v1/workspaces/{ws}/projects/nope/composition/views").status_code == 404
    )
    moved = authed_client.post(
        f"{base}/order", json={"viewIds": ["do", "home", "know", "make"], "expectedRevision": 0}
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["views"][0]["id"] == "do"


def test_view_widget_data_reads_only_the_callers_view(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    ws = _create_workspace(admin_client, "Widget data WS")
    _add_member(admin_client, ws, "user", "editor")
    base = f"/v1/workspaces/{ws}/home/views"
    added = authed_client.post(f"{base}/know/regions", json={"module": "note"})
    assert added.status_code == 200, added.text
    instance = added.json()["view"]["regions"][-1]["id"]

    mine = authed_client.get(f"{base}/know/widget-data/{instance}")
    assert mine.status_code == 200, mine.text
    assert mine.json()["status"] == "unsupported"
    # The instance lives only in the editor's personal layer.
    assert admin_client.get(f"{base}/know/widget-data/{instance}").status_code == 404
    assert authed_client.get(f"{base}/do/widget-data/{instance}").status_code == 404
