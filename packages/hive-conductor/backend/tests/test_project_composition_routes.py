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
from services import home_layouts, home_projections, project_composition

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
    resource_type: str = "backlog_item",
    resource_id: str | None = None,
    config: dict[str, Any] | None = None,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"module": module}
    if resource_id is not None:
        body["resourceType"] = resource_type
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

    # An untouched Project is offered an empty composition plus the module
    # manifest — not Home's default six regions — and neither host has a
    # stored row for it (both views read the one `home_layouts` store).
    body = authed_client.get(_composition_path(ws, project)).json()
    assert body["revision"] == 0
    assert body["regions"] == []
    # Offered, not persisted: the one durable row is still absent.
    assert (
        home_layouts.load_scope(
            home_layouts.CompositionScope(host="project", workspace_id=ws, project_id=project)
        ).revision
        == 0
    )
    assert project_composition.load(ws, project).revision == 0


def test_add_configure_move_resize_pin_remove_over_http(admin_client, authed_client) -> None:
    """One editor drives every durable control through the API, each write
    revision-checked, each read-back from the durable row."""
    ws = _create_workspace(admin_client, "Composition controls WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Controls project")
    item = _create_backlog_item(authed_client, ws, "Composed item")

    # The full-save PUT and the granular controls below are two doors into
    # the one `home_layouts` row, so the PUT really does empty the
    # composition the granular add then extends.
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

    # Pin — presentation only, resource untouched. The HTTP pin door is the
    # Project composition route; it writes the same row the granular controls
    # just wrote, at the revision they returned.
    r = authed_client.post(
        f"{_composition_path(ws, project)}/regions/{region['id']}/pin",
        json={"pinned": True, "expectedRevision": revision},
    )
    assert r.status_code == 200, r.text
    revision = r.json()["revision"]
    pinned_region = r.json()["region"]
    assert pinned_region["id"] == region["id"]
    assert pinned_region["pinned"] is True
    assert pinned_region["resource_id"] == item
    assert stores.backlog_items[item].title == "Composed item"  # nothing forked

    # Remove the second card, then read the Project composition back through
    # the shared GET. Removal is a DELETE, which the per-member presentation
    # carve-out (#2667, develop's pinned posture) never defers — the app-level
    # `workspaces.write` capability is required, so the Workspace admin (who
    # holds it) performs this one call while the editor drove every other
    # control.
    second_id = second["regions"][-1]["id"]
    r = admin_client.delete(
        f"{_composition_path(ws, project)}/regions/{second_id}?expectedRevision={revision}"
    )
    assert r.status_code == 200, r.text
    revision = r.json()["revision"]
    final = authed_client.get(_composition_path(ws, project)).json()
    assert final["revision"] == revision
    # The GET reads the same durable row the controls wrote: the second card
    # is gone, the moved-and-pinned first card remains.
    instances = [x for x in final["regions"] if x["id"].startswith("wi-")]
    assert [x["id"] for x in instances] == [region["id"]]
    assert [x["position"] for x in instances] == [0]
    assert instances[0]["pinned"] is True
    assert stores.backlog_items[item].title == "Composed item"  # still nothing forked


def test_a_stale_revision_gets_409_carrying_the_stored_composition(admin_client) -> None:
    ws = _create_workspace(admin_client, "Composition conflict WS")
    project = _create_project(ws, "Conflict project")
    # The full-save PUT and the granular add are two doors into one row, so a
    # stale revision from either door conflicts against the same counter.
    first = admin_client.put(
        _composition_path(ws, project),
        json={"regions": [{"id": "note-1", "kind": "note"}]},
    )
    assert first.status_code == 200, first.text
    assert first.json()["revision"] == 1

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
    # The one HTTP pin door writes the same row the granular add just wrote.
    pinned = admin_client.post(
        f"{_composition_path(ws, project)}/regions/{region_id}/pin",
        json={"pinned": True, "expectedRevision": added["revision"]},
    )
    assert pinned.status_code == 200, pinned.text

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


def test_widget_data_denies_backlog_items_outside_the_requested_workspace(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    """`backlog.get_detail` checks visibility in the item's own Workspace, so
    a caller belonging to two Workspaces would otherwise read Workspace B's
    item through a widget bound in Workspace A (and a personal item through
    any widget). The reader constrains the answer to the requested Workspace,
    like the run reader does."""
    ws_a = _create_workspace(admin_client, "Widget scope A")
    ws_b = _create_workspace(admin_client, "Widget scope B")
    _add_member(admin_client, ws_a, "user", "editor")
    _add_member(admin_client, ws_b, "user", "editor")
    project_a = _create_project(ws_a, "Scope A project")

    other_ws_item = _create_backlog_item(authed_client, ws_b, "Workspace B item")
    r = authed_client.post("/v1/backlog", json={"title": "Personal item", "source": "user request"})
    assert r.status_code == 201, r.text
    personal_item = r.json()["id"]

    foreign_card = _add_card(authed_client, ws_a, project_a, resource_id=other_ws_item)
    personal_card = _add_card(authed_client, ws_a, project_a, resource_id=personal_item)
    base = _composition_path(ws_a, project_a)

    for instance_id in (foreign_card["regions"][-1]["id"], personal_card["regions"][-1]["id"]):
        r = authed_client.get(f"{base}/widget-data/{instance_id}")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "denied"
        assert body["data"] is None


def test_widget_data_drives_a_real_goal_and_run_through_the_canonical_seams(
    admin_client: TestClient,
    authed_client: TestClient,
    chat_run_spine: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Goal and Run widget readers answer from the canonical seams (#2554).

    A real Goal is created in the canonical Goal store the Container wires,
    and a real Run is admitted against it through the canonical admission
    binding (`Run.goal_id`/`goal_revision`). Bound `goal-card` and `run-card`
    instances then read their widget data through the same
    `home_projections.widget_data` dispatch the route serves — no fixture
    goal id, no fabricated row: the view carries the canonical Goal's own
    state and revision, and the admitted Run as its execution evidence.

    The spine fixture bridges only the write-side seams; the Goal/Run
    projections read through `run_reader`/`goal_reader`, so this test
    completes the bridge with the Container's own read seams — exactly the
    wiring `create_container` builds for production.
    """
    from types import SimpleNamespace

    from services.engine import get_engine

    from maistro.goals import GoalRevisionDraft
    from maistro.graph import Graph, Node
    from maistro.runs import RunStatus
    from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID, grant_workspace_membership

    ws = _create_workspace(admin_client, "Composition goal widget WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Goal widget project")

    spine = get_engine()._agent_port.container
    monkeypatch.setattr(
        get_engine(),
        "_agent_port",
        SimpleNamespace(
            container=SimpleNamespace(
                **vars(spine),
                run_reader=chat_run_spine.run_reader,
                goal_reader=chat_run_spine.goal_reader,
            )
        ),
    )

    asyncio.run(
        grant_workspace_membership(
            chat_run_spine.workspace_store, ws, DEFAULT_TEST_ACTOR_PRINCIPAL_ID
        )
    )
    root = asyncio.run(chat_run_spine.project_scope_store.root_for_workspace(ws))
    goal_id = "goal-composition-widget"
    goal = asyncio.run(
        chat_run_spine.goal_store.create_goal(
            workspace_id=ws,
            project_id=root.project_id,
            agent_id="workspace-agent-1",
            goal_id=goal_id,
            draft=GoalRevisionDraft(
                desired_state="the launch report is shipped",
                success_conditions=("report accepted by requester",),
                stop_conditions=("requester withdraws the request",),
                author="user",
            ),
        )
    )
    graph = Graph(
        workspace_id=ws,
        project_id=root.project_id,
        name="Goal composition work",
        nodes=[Node(node_id="n", node_type="agent")],
    )
    run = asyncio.run(
        chat_run_spine.run_store.create_run(
            graph,
            provenance={},
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            goal_id=goal_id,
            goal_revision=goal.current_revision,
        )
    )
    for step in (RunStatus.QUEUED, RunStatus.RUNNING):
        asyncio.run(chat_run_spine.run_store.transition_run(run.run_id, step))

    bound = _add_card(
        authed_client,
        ws,
        project,
        module="goal-card",
        resource_type="goal",
        resource_id=goal_id,
    )
    bound_id = bound["regions"][-1]["id"]
    missing = _add_card(
        authed_client,
        ws,
        project,
        module="goal-card",
        resource_type="goal",
        resource_id="goal-not-there",
    )
    missing_id = missing["regions"][-1]["id"]
    run_card = _add_card(
        authed_client,
        ws,
        project,
        module="run-card",
        resource_type="run",
        resource_id=run.run_id,
    )
    run_card_id = run_card["regions"][-1]["id"]
    base = _composition_path(ws, project)

    # The Goal widget's data is the Goal inspection view the canonical seam
    # serves: the recorded Goal state, the bound revision's desired state,
    # and the admitted Run as its execution evidence.
    r = authed_client.get(f"{base}/widget-data/{bound_id}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert body["resource_type"] == "goal"
    assert body["resource_id"] == goal_id
    assert body["data"]["goal_id"] == goal_id
    assert body["data"]["workspace_id"] == ws
    assert body["data"]["goal_state_source"] == "canonical_goal"
    assert body["data"]["desired_state"] == "the launch report is shipped"
    evidence = next(row for row in body["data"]["runs"] if row["run_id"] == run.run_id)
    assert evidence["status"] == "running"

    # The Run widget's data is the run detail the canonical seam serves, with
    # the immutable Goal binding carried from admission.
    r = authed_client.get(f"{base}/widget-data/{run_card_id}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert body["resource_type"] == "run"
    assert body["data"]["id"] == run.run_id
    assert body["data"]["status"] == "running"
    assert body["data"]["goal_context"] == {
        "goal_id": goal_id,
        "goal_revision": str(goal.current_revision),
    }

    # A bound id the canonical store does not own answers denied — the same
    # no-oracle refusal the backlog reader pins, never a fabricated row.
    r = authed_client.get(f"{base}/widget-data/{missing_id}")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "denied"
    assert body["data"] is None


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

    # Removal is a DELETE, which the per-member presentation carve-out
    # (#2667) never defers — the app-level `workspaces.write` capability is
    # required, so the admin performs this call.
    r = admin_client.delete(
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

    # The shared GET reads the same one store the granular add wrote.
    row_a = admin_client.get(_composition_path(ws, alpha)).json()
    row_b = admin_client.get(_composition_path(ws, beta)).json()
    card_a = next(x for x in row_a["regions"] if x["module"] == "backlog-card")
    card_b = next(x for x in row_b["regions"] if x["module"] == "backlog-card")
    assert card_a["resource_id"] == item_a
    assert card_b["resource_id"] == item_b
    assert card_a["id"] != card_b["id"]
    assert added_a["revision"] == added_b["revision"] == 1  # independent rows, both at 1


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


# ---------------------------------------------------------------------------
# Granular-control refusals: every door maps the service's refusals, none 500s
# ---------------------------------------------------------------------------


def _add_home_note(client: TestClient, workspace_id: str, text: str) -> dict[str, Any]:
    """A note instance binds no canonical resource, so it isolates the
    control under test from the canonical reads."""
    r = client.post(
        f"/v1/workspaces/{workspace_id}/home/regions",
        json={"module": "note", "config": {"text": text}},
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_home_move_and_resize_round_trip_over_http(admin_client, authed_client) -> None:
    """The Home host's move and resize controls are the same revision-checked
    writes the Project host serves: reordering is dense, sizes stay in the
    closed set, and every read-back is the durable row."""
    ws = _create_workspace(admin_client, "Composition home move WS")
    _add_member(admin_client, ws, "user", "editor")
    first = _add_home_note(authed_client, ws, "first")
    second = _add_home_note(authed_client, ws, "second")
    first_id = first["regions"][-1]["id"]
    second_id = second["regions"][-1]["id"]

    r = authed_client.post(
        f"/v1/workspaces/{ws}/home/regions/{first_id}/move",
        # The expected revision is the one the SECOND add returned: both
        # doors write the one row, so the row has moved since the first add.
        json={"position": 1, "expectedRevision": second["revision"]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    notes = [x for x in body["regions"] if x["module"] == "note"]
    # Move is insert-at-index: the first note lands at ordinal 1 (ahead of
    # every default but the first), the second keeps the tail.
    assert [x["id"] for x in notes] == [first_id, second_id]
    assert [x["position"] for x in notes] == [1, 7]
    assert [x["position"] for x in body["regions"]] == list(range(len(body["regions"])))

    r = authed_client.post(
        f"/v1/workspaces/{ws}/home/regions/{first_id}/resize",
        json={"size": "2", "expectedRevision": body["revision"]},
    )
    assert r.status_code == 200, r.text
    moved = next(x for x in r.json()["regions"] if x["id"] == first_id)
    assert moved["size"] == "2"


def test_home_granular_controls_refuse_out_of_contract_writes(admin_client, authed_client) -> None:
    """Every Home control refuses through the same mapping the routes declare:
    a stale revision is 409 carrying the stored state, anything the layout
    contract forbids is 422 — never a 500, and nothing is half-applied."""
    ws = _create_workspace(admin_client, "Composition home refusals WS")
    _add_member(admin_client, ws, "user", "editor")

    # Add: a stale revision is a conflict carrying the stored composition.
    r = authed_client.post(
        f"/v1/workspaces/{ws}/home/regions",
        json={"module": "note", "expectedRevision": 99},
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["revision"] == 0  # the never-saved default
    assert "regions" in r.json()["detail"]

    # Configure: an instance the composition does not hold is a 422 refusal.
    r = authed_client.post(
        f"/v1/workspaces/{ws}/home/regions/wi-nope/configure",
        json={"config": {"text": "x"}},
    )
    assert r.status_code == 422, r.text

    # Move: same refusal shape.
    r = authed_client.post(
        f"/v1/workspaces/{ws}/home/regions/wi-nope/move",
        json={"position": 0},
    )
    assert r.status_code == 422, r.text

    # Resize: an unknown size is refused inside the closed set.
    added = _add_home_note(authed_client, ws, "resize me")
    region_id = added["regions"][-1]["id"]
    r = authed_client.post(
        f"/v1/workspaces/{ws}/home/regions/{region_id}/resize",
        json={"size": "9", "expectedRevision": added["revision"]},
    )
    assert r.status_code == 422, r.text

    # Remove: a stale revision still refuses before anything is dropped.
    # Removal is a DELETE, which the per-member presentation carve-out
    # (#2667) never defers — the app-level `workspaces.write` capability is
    # required, so the admin performs this call.
    r = admin_client.delete(f"/v1/workspaces/{ws}/home/regions/{region_id}?expectedRevision=99")
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["revision"] == added["revision"]
    # Nothing was half-applied by any of the refused writes.
    final = authed_client.get(f"/v1/workspaces/{ws}/home/layout").json()
    assert [x["id"] for x in final["regions"] if x["module"] == "note"] == [region_id]


def test_project_granular_controls_refuse_out_of_contract_writes(
    admin_client, authed_client
) -> None:
    """The Project host's granular doors map the same refusals: unknown
    instances and out-of-contract payloads are 422, stale revisions 409."""
    ws = _create_workspace(admin_client, "Composition project refusals WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Refusals project")
    path = _composition_path(ws, project)

    r = authed_client.post(f"{path}/regions/wi-nope/configure", json={"config": {}})
    assert r.status_code == 422, r.text

    r = authed_client.post(f"{path}/regions/wi-nope/move", json={"position": 0})
    assert r.status_code == 422, r.text

    r = authed_client.post(f"{path}/regions/wi-nope/resize", json={"size": "9"})
    assert r.status_code == 422, r.text

    # An untouched Project sits at revision 0, so a stale remove is a 409
    # carrying that revision — and still stores nothing. DELETE is never
    # carved out (#2667): the admin holds the app-level capability.
    r = admin_client.delete(f"{path}/regions/wi-nope?expectedRevision=5")
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["revision"] == 0
    assert authed_client.get(path).json()["revision"] == 0  # nothing stored


def test_home_widget_data_404s_unknown_instances_and_reports_unbound_ones(
    admin_client, authed_client
) -> None:
    """The widget-data read is aimed only by stored instances: an unknown one
    is 404, and an instance that binds no canonical resource says so honestly
    instead of dispatching anywhere."""
    ws = _create_workspace(admin_client, "Composition widget data 404 WS")
    _add_member(admin_client, ws, "user", "editor")

    r = authed_client.get(f"/v1/workspaces/{ws}/home/widget-data/wi-nope")
    assert r.status_code == 404, r.text

    added = _add_home_note(authed_client, ws, "read me")
    note_id = added["regions"][-1]["id"]
    r = authed_client.get(f"/v1/workspaces/{ws}/home/widget-data/{note_id}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "unsupported"
    assert body["data"] is None
    assert "does not bind" in body["reason"]


def test_an_unavailable_project_scope_store_answers_503_and_a_denied_project_404(
    admin_client, authed_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Project-host authorization fails closed at both of its boundaries: an
    engine that has not finished booting answers 503 (honestly unavailable,
    never "projects are absent"), and a Project the canonical tree denies
    this caller is the same 404 a missing one is — no existence oracle."""
    import routes.composition as composition_routes

    from maistro.projects.scope import ProjectScopeDenied

    ws = _create_workspace(admin_client, "Composition unavailable store WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Unavailable store project")
    add_path = f"{_composition_path(ws, project)}/regions"

    monkeypatch.setattr(composition_routes, "project_scope_store_or_unavailable", lambda: None)
    r = authed_client.post(add_path, json={"module": "note"})
    assert r.status_code == 503, r.text
    assert "unavailable" in r.json()["detail"]

    class _DenyingStore:
        async def get(self, project_id: str, principal_id: str | None = None):
            raise ProjectScopeDenied("not visible to this principal")

    monkeypatch.setattr(
        composition_routes, "project_scope_store_or_unavailable", lambda: _DenyingStore()
    )
    r = authed_client.post(add_path, json={"module": "note"})
    assert r.status_code == 404, r.text
    assert r.json()["detail"] == "project not found"


def test_module_table_refusals_on_the_write_doors_map_to_422() -> None:
    """The write doors' shared refusal helper maps a module-table refusal
    (unknown module/config, raised directly by a granular control) to the
    same 422 contract the layout refusals get — the mapping is pinned apart
    from HTTP because the service currently wraps these into `LayoutError`
    itself; the helper is the door that keeps that true if a control ever
    raises one directly."""
    from routes.composition import _write_refuse
    from services.composition_modules import ConfigInvalid, ModuleUnavailable

    assert _write_refuse(ConfigInvalid("bad config"), "configuration").status_code == 422
    assert _write_refuse(ModuleUnavailable("not hosted"), "region").status_code == 422
    # Anything else falls through to the shared mapping, still 422-shaped.
    assert _write_refuse(home_layouts.LayoutError("no such region"), "move").status_code == 422


def test_widget_data_answers_honestly_when_the_canonical_read_refuses_or_fails(
    admin_client, authed_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bound-widget dispatch never fabricates: a missing or foreign run
    is `denied` (the no-oracle shape, like a missing backlog item), a reader
    refusing or raising maps to denied/unavailable, and membership is checked
    before any read."""

    async def _scenario() -> None:
        from services import dag_run_inspection

        ws = _create_workspace(admin_client, "Composition widget refusals WS")
        _add_member(admin_client, ws, "user", "editor")

        # Membership first: a non-member gets the same denied answer a missing
        # resource gets, and no reader is ever called.
        def _never_called(*a: Any, **k: Any) -> None:
            raise AssertionError("no canonical read may run for a non-member")

        monkeypatch.setattr(dag_run_inspection, "visible_run_detail", _never_called)
        denied = await home_projections.widget_data(
            "stranger", ws, resource_type="run", resource_id="run-1"
        )
        assert denied["status"] == "denied"

        # An unknown resource type names no reader and dispatches nowhere.
        unsupported = await home_projections.widget_data(
            "user", ws, resource_type="mood-ring", resource_id="x"
        )
        assert unsupported["status"] == "unsupported"
        assert "mood-ring" in unsupported["reason"]

        # A run the reader cannot see is denied — not an empty ok.
        async def _invisible(user_id: str, resource_id: str) -> None:
            return None

        monkeypatch.setattr(dag_run_inspection, "visible_run_detail", _invisible)
        missing = await home_projections.widget_data(
            "user", ws, resource_type="run", resource_id="run-gone"
        )
        assert missing["status"] == "denied"

        # A run visible in another Workspace is not this Workspace's widget data.
        async def _foreign(user_id: str, resource_id: str) -> dict[str, Any]:
            return {"run_id": resource_id, "workspace_id": "ws-other"}

        monkeypatch.setattr(dag_run_inspection, "visible_run_detail", _foreign)
        foreign = await home_projections.widget_data(
            "user", ws, resource_type="run", resource_id="run-foreign"
        )
        assert foreign["status"] == "denied"

        # A refusing reader answers denied without naming internals.
        async def _forbidden(user_id: str, resource_id: str) -> dict[str, Any]:
            raise PermissionError("beyond the caller's boundary")

        monkeypatch.setattr(dag_run_inspection, "visible_run_detail", _forbidden)
        refused = await home_projections.widget_data(
            "user", ws, resource_type="run", resource_id="run-x"
        )
        assert refused["status"] == "denied"

        async def _absent(user_id: str, resource_id: str) -> dict[str, Any]:
            raise LookupError("no such run")

        monkeypatch.setattr(dag_run_inspection, "visible_run_detail", _absent)
        lookup_gone = await home_projections.widget_data(
            "user", ws, resource_type="run", resource_id="run-y"
        )
        assert lookup_gone["status"] == "denied"

        # Any other failure is honestly unavailable, naming the exception kind.
        async def _broken(user_id: str, resource_id: str) -> dict[str, Any]:
            raise RuntimeError("the run store is down")

        monkeypatch.setattr(dag_run_inspection, "visible_run_detail", _broken)
        unavailable = await home_projections.widget_data(
            "user", ws, resource_type="run", resource_id="run-z"
        )
        assert unavailable["status"] == "unavailable"
        assert unavailable["reason"] == "RuntimeError while reading run"
        assert unavailable["data"] is None

    asyncio.run(_scenario())


def test_home_and_project_routes_persist_expanded_and_inspector_representations(
    admin_client, authed_client
) -> None:
    """#2555: expanded and inspector representations are advertised in the
    catalog, persist via add/configure on Home and Project hosts, and
    unsupported modes still fail closed with 422."""
    ws = _create_workspace(admin_client, "Widget Modes WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Widget Modes Project")

    catalog_resp = authed_client.get(f"/v1/workspaces/{ws}/composition/modules")
    assert catalog_resp.status_code == 200, catalog_resp.text
    modules = catalog_resp.json()["modules"]
    assert modules
    for mod in modules:
        assert mod["representations"] == ["compact", "expanded", "inspector"]

    # Home host: add expanded, switch to inspector, reject dialog.
    home_add = authed_client.post(
        f"/v1/workspaces/{ws}/home/regions",
        json={"module": "note", "representation": "expanded", "config": {"text": "draft"}},
    )
    assert home_add.status_code == 200, home_add.text
    home_region = home_add.json()["regions"][-1]
    assert home_region["representation"] == "expanded"

    home_cfg = authed_client.post(
        f"/v1/workspaces/{ws}/home/regions/{home_region['id']}/configure",
        json={
            "config": {"text": "inspected"},
            "representation": "inspector",
            "expectedRevision": home_add.json()["revision"],
        },
    )
    assert home_cfg.status_code == 200, home_cfg.text
    updated_home = next(r for r in home_cfg.json()["regions"] if r["id"] == home_region["id"])
    assert updated_home["representation"] == "inspector"
    assert updated_home["config"] == {"text": "inspected"}

    home_bad = authed_client.post(
        f"/v1/workspaces/{ws}/home/regions/{home_region['id']}/configure",
        json={
            "config": {"text": "bad"},
            "representation": "dialog",
            "expectedRevision": home_cfg.json()["revision"],
        },
    )
    assert home_bad.status_code == 422, home_bad.text

    # Project host: add inspector, preserve mode on config-only save, switch to compact.
    proj_base = _composition_path(ws, project)
    proj_add = authed_client.post(
        f"{proj_base}/regions",
        json={"module": "goal-list", "representation": "inspector"},
    )
    assert proj_add.status_code == 200, proj_add.text
    proj_region = proj_add.json()["regions"][-1]
    assert proj_region["representation"] == "inspector"

    proj_keep = authed_client.post(
        f"{proj_base}/regions/{proj_region['id']}/configure",
        json={
            "config": {"limit": 10, "only_active": True},
            "expectedRevision": proj_add.json()["revision"],
        },
    )
    assert proj_keep.status_code == 200, proj_keep.text
    assert proj_keep.json()["regions"][0]["representation"] == "inspector"

    proj_compact = authed_client.post(
        f"{proj_base}/regions/{proj_region['id']}/configure",
        json={
            "config": {"limit": 6, "only_active": False},
            "representation": "compact",
            "expectedRevision": proj_keep.json()["revision"],
        },
    )
    assert proj_compact.status_code == 200, proj_compact.text
    assert proj_compact.json()["regions"][0]["representation"] == "compact"
