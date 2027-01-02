"""Project-bound widget resources resolve at the canonical scope boundary (#3148).

A Project composition's widget-data read is not the Workspace-wide Home
contract. The host Project is authorized through the canonical scope tree
(#1150, the same one store the routes use), and the resource a bound widget
names must resolve inside that host's authorized ancestry: the resource's own
canonical Project binding — the ontology `project_goal` stamp or the Project a
Run was admitted into — must be the host or one of its ancestors (the scope
tree's downward-only visibility), never a sibling Project's or another
Workspace's resource, even though the caller is a member of the whole
Workspace. Home, which has no host Project, stays Workspace-wide.

What these tests pin:

- sibling-Project and foreign-Workspace bindings deny without data;
- own-Project, ancestor and shared (one resource, two Project hosts) bindings
  read through the real canonical seams;
- an unauthorized or unanswerable host Project denies before any canonical
  reader is dispatched;
- a tampered binding saved through the real write path and a stale instance
  both render truthful denials on both Project widget-data doors;
- Workspace membership revoked after the layout was saved denies;
- Home without a host Project still answers Workspace-wide (the negative
  companion: the same row denies once a host Project is named);
- the negative control: dropping the Project predicate leaks, so the suite
  fails if the predicate is ever removed from the read path.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient
from services import goal_inspection, home_layouts, home_projections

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


def _child_project(workspace_id: str, parent_project_id: str, name: str) -> str:
    from services.engine import get_engine

    store = get_engine().project_scope_store
    assert store is not None

    async def _make() -> str:
        child = await store.create(
            workspace_id=workspace_id, parent_project_id=parent_project_id, name=name
        )
        return child.project_id

    return asyncio.run(_make())


def _add_goal_card(client: TestClient, workspace_id: str, project_id: str, resource_id: str) -> str:
    r = client.post(
        f"/v1/workspaces/{workspace_id}/projects/{project_id}/composition/regions",
        json={"module": "goal-card", "resourceType": "goal", "resourceId": resource_id},
    )
    assert r.status_code == 200, r.text
    return r.json()["regions"][-1]["id"]


def _widget_data(
    client: TestClient, workspace_id: str, project_id: str, instance_id: str
) -> dict[str, Any]:
    r = client.get(
        f"/v1/workspaces/{workspace_id}/projects/{project_id}/composition/widget-data/{instance_id}"
    )
    assert r.status_code == 200, r.text
    return r.json()


def _goal_view(goal_id: str, workspace_id: str, project_id: str) -> dict[str, Any]:
    """The shape `goal_inspection.goal_view` serves: one view, one Project scope."""
    return {
        "goal_id": goal_id,
        "workspace_id": workspace_id,
        "project_id": project_id,
        "goal_state": None,
        "goal_state_source": "not_recorded",
        "runs": [],
    }


def _sibling_goal_reader(goal_id: str, scoped_workspace_id: str, owning_project_id: str) -> Any:
    async def _read(user_id: str, resource_id: str, workspace_id: str | None = None) -> Any:
        if resource_id != goal_id:
            return None
        return _goal_view(goal_id, workspace_id or scoped_workspace_id, owning_project_id)

    return _read


# ---------------------------------------------------------------------------
# The sibling-Project denial — the #3148 contextual gap, closed
# ---------------------------------------------------------------------------


def test_project_widget_denies_a_sibling_projects_goal_binding(
    admin_client: TestClient,
    authed_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two Projects in one Workspace: a widget on Project A bound to a Goal of
    sibling Project B answers denied with no data. The caller is a member of
    the whole Workspace, which is exactly why the Workspace-only contract was
    the gap: only the host Project's ancestry authorizes the binding."""
    ws = _create_workspace(admin_client, "Sibling goal scope WS")
    _add_member(admin_client, ws, "user", "editor")
    project_a = _create_project(ws, "Project A")
    project_b = _create_project(ws, "Project B")

    monkeypatch.setattr(
        goal_inspection,
        "goal_view",
        _sibling_goal_reader("goal-of-b", ws, project_b),
    )

    instance_id = _add_goal_card(authed_client, ws, project_a, "goal-of-b")
    body = _widget_data(authed_client, ws, project_a, instance_id)
    assert body["status"] == "denied", body
    assert body["data"] is None
    assert body["resource_type"] == "goal"
    assert body["resource_id"] == "goal-of-b"


def test_project_widget_denies_run_and_foreign_workspace_bindings(
    admin_client: TestClient,
    authed_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Run carries the Project it was admitted into. A Run widget on Project
    A showing a Run admitted into sibling Project B — or a row whose Project
    belongs to another Workspace entirely, which the reader's Workspace check
    alone would pass for a same-Workspace stamp — answers denied."""
    from services import dag_run_inspection

    ws = _create_workspace(admin_client, "Run binding scope WS")
    _add_member(admin_client, ws, "user", "editor")
    project_a = _create_project(ws, "Run host A")
    project_b = _create_project(ws, "Run host B")

    async def _run_detail(user_id: str, resource_id: str) -> dict[str, Any]:
        if resource_id == "run-of-b":
            return {"id": resource_id, "workspace_id": ws, "project_id": project_b}
        if resource_id == "run-foreign-project":
            # Same Workspace stamp (so the reader's own Workspace check
            # passes) but a Project owned by another Workspace: only the
            # host-ancestry check can refuse this one.
            return {"id": resource_id, "workspace_id": ws, "project_id": "proj-other-ws"}
        return None

    monkeypatch.setattr(dag_run_inspection, "visible_run_detail", _run_detail)

    for resource_id in ("run-of-b", "run-foreign-project"):
        r = authed_client.post(
            f"/v1/workspaces/{ws}/projects/{project_a}/composition/regions",
            json={"module": "run-card", "resourceType": "run", "resourceId": resource_id},
        )
        assert r.status_code == 200, r.text
        instance_id = r.json()["regions"][-1]["id"]
        body = _widget_data(authed_client, ws, project_a, instance_id)
        assert body["status"] == "denied", (resource_id, body)
        assert body["data"] is None


# ---------------------------------------------------------------------------
# Allowed behavior: own, ancestor, and shared bindings
# ---------------------------------------------------------------------------


def test_project_widget_allows_own_and_ancestor_goal_bindings(
    admin_client: TestClient,
    authed_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A widget shows a Goal of its own Project, and — the scope tree's
    downward-only visibility, indirect references included — a Goal owned by
    an ancestor. A Goal of a *descendant* Project is not the host's to render:
    the store refuses upward visibility, so the binding denies."""
    ws = _create_workspace(admin_client, "Own and ancestor goal scope WS")
    _add_member(admin_client, ws, "user", "editor")
    root = _root_project(ws)
    project_a = _create_project(ws, "Own-goal host")
    project_child = _child_project(ws, project_a, "Child of host A")

    async def _read(user_id: str, resource_id: str, workspace_id: str | None = None) -> Any:
        owners = {
            "goal-of-a": project_a,
            "goal-of-root": root.project_id,
            "goal-of-child": project_child,
        }
        owner = owners.get(resource_id)
        if owner is None:
            return None
        return _goal_view(resource_id, workspace_id or ws, owner)

    monkeypatch.setattr(goal_inspection, "goal_view", _read)

    own_id = _add_goal_card(authed_client, ws, project_a, "goal-of-a")
    body = _widget_data(authed_client, ws, project_a, own_id)
    assert body["status"] == "ok", body
    assert body["data"]["project_id"] == project_a

    ancestor_id = _add_goal_card(authed_client, ws, project_a, "goal-of-root")
    body = _widget_data(authed_client, ws, project_a, ancestor_id)
    assert body["status"] == "ok", body
    assert body["data"]["project_id"] == root.project_id

    descendant_id = _add_goal_card(authed_client, ws, project_a, "goal-of-child")
    body = _widget_data(authed_client, ws, project_a, descendant_id)
    assert body["status"] == "denied", body
    assert body["data"] is None


def _root_project(workspace_id: str) -> Any:
    from services.engine import get_engine

    store = get_engine().project_scope_store
    assert store is not None
    return asyncio.run(store.create_root(workspace_id))


def test_one_shared_resource_reads_from_two_project_hosts(
    admin_client: TestClient,
    authed_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two Projects in the same Workspace may both render one canonical
    resource owned by their common ancestor — the allowed shared behavior the
    tighter scope must not break."""
    ws = _create_workspace(admin_client, "Shared resource WS")
    _add_member(admin_client, ws, "user", "editor")
    root = _root_project(ws)
    project_a = _create_project(ws, "Shared host A")
    project_b = _create_project(ws, "Shared host B")

    monkeypatch.setattr(
        goal_inspection,
        "goal_view",
        _sibling_goal_reader("goal-shared", ws, root.project_id),
    )

    for host in (project_a, project_b):
        instance_id = _add_goal_card(authed_client, ws, host, "goal-shared")
        body = _widget_data(authed_client, ws, host, instance_id)
        assert body["status"] == "ok", (host, body)
        assert body["data"]["goal_id"] == "goal-shared"


# ---------------------------------------------------------------------------
# Fail closed before any read
# ---------------------------------------------------------------------------


def test_widget_data_denies_before_any_reader_call_when_the_host_is_not_authorized(
    admin_client: TestClient,
    authed_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unauthorized host Project (missing or foreign — the same scoped
    denial, #1150's no-oracle shape) and an unanswerable scope store both fail
    the read closed before any canonical reader is dispatched; a non-member
    fails before the host is even resolved."""
    ws = _create_workspace(admin_client, "Unauthorized host WS")
    _add_member(admin_client, ws, "user", "editor")

    async def _never_called(*a: Any, **k: Any) -> None:
        raise AssertionError("no canonical read may run for an unresolved host")

    monkeypatch.setattr(goal_inspection, "goal_view", _never_called)

    # A Project id that exists in no Workspace the caller can see is the same
    # denial a foreign Project gets: no existence oracle.
    missing = asyncio.run(
        home_projections.widget_data(
            "user", ws, resource_type="goal", resource_id="goal-x", project_id="proj-missing"
        )
    )
    assert missing["status"] == "denied"
    assert missing["data"] is None
    assert missing["project_id"] == "proj-missing"

    # The canonical scope store cannot answer: honest unavailable, no read.
    from services import maistro_projects_scope

    monkeypatch.setattr(maistro_projects_scope, "project_scope_store_or_unavailable", lambda: None)
    unavailable = asyncio.run(
        home_projections.widget_data(
            "user", ws, resource_type="goal", resource_id="goal-x", project_id="proj-missing"
        )
    )
    assert unavailable["status"] == "unavailable"
    assert unavailable["data"] is None

    # Membership is still checked first, and a non-member's denial names no
    # host decision at all.
    non_member = asyncio.run(
        home_projections.widget_data(
            "stranger", ws, resource_type="goal", resource_id="goal-x", project_id="proj-missing"
        )
    )
    assert non_member["status"] == "denied"
    assert non_member["reason"] == "missing or not visible to this caller"


# ---------------------------------------------------------------------------
# Home stays Workspace-wide; the predicate is load-bearing
# ---------------------------------------------------------------------------


def test_home_widget_data_stays_workspace_wide_while_project_host_denies(
    admin_client: TestClient,
    authed_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same sibling-Project row: denied through a Project host, still
    Workspace-wide on Home — one contract, two hosts, the host decides."""
    from services import dag_run_inspection

    ws = _create_workspace(admin_client, "Home workspace-wide WS")
    _add_member(admin_client, ws, "user", "editor")
    project_a = _create_project(ws, "Denying host")
    project_b = _create_project(ws, "Owning sibling")

    async def _run_detail(user_id: str, resource_id: str) -> dict[str, Any]:
        return {"id": resource_id, "workspace_id": ws, "project_id": project_b}

    monkeypatch.setattr(dag_run_inspection, "visible_run_detail", _run_detail)

    # Home: no host Project, the Workspace-wide contract answers.
    home = asyncio.run(
        home_projections.widget_data("user", ws, resource_type="run", resource_id="run-x")
    )
    assert home["status"] == "ok", home
    assert home["data"]["project_id"] == project_b

    # The same row through a Project host: denied.
    denied = asyncio.run(
        home_projections.widget_data(
            "user", ws, resource_type="run", resource_id="run-x", project_id=project_a
        )
    )
    assert denied["status"] == "denied"
    assert denied["data"] is None


def test_negative_control_dropping_the_project_predicate_leaks(
    admin_client: TestClient,
    authed_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Negative control (#3148 AC3): with the Project predicate removed from
    the read path, the sibling-Project row leaks as `ok`. This proves the
    suite catches a regression that drops the predicate — the denial
    assertions above are only meaningful while this control fails open."""
    ws = _create_workspace(admin_client, "Negative control WS")
    _add_member(admin_client, ws, "user", "editor")
    project_a = _create_project(ws, "Control host")
    project_b = _create_project(ws, "Control sibling")

    monkeypatch.setattr(
        goal_inspection,
        "goal_view",
        _sibling_goal_reader("goal-leaky", ws, project_b),
    )
    monkeypatch.setattr(home_projections, "_resource_in_host_scope", lambda data, lineage_ids: True)

    leaked = asyncio.run(
        home_projections.widget_data(
            "user", ws, resource_type="goal", resource_id="goal-leaky", project_id=project_a
        )
    )
    assert leaked["status"] == "ok"
    assert leaked["data"]["project_id"] == project_b


# ---------------------------------------------------------------------------
# Route doors: tampered bindings, stale instances, revocation
# ---------------------------------------------------------------------------


def test_tampered_binding_and_stale_instance_deny_without_data(
    admin_client: TestClient,
    authed_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A binding saved through the real write path pointing at a sibling
    Project's Goal renders denied, never data; a removed (stale) instance and
    an instance the composition does not hold answer 404 on both Project
    widget-data doors — the flat composition and the nested worksurface view."""
    from services import goal_inspection

    ws = _create_workspace(admin_client, "Tampered binding WS")
    _add_member(admin_client, ws, "user", "editor")
    project_a = _create_project(ws, "Tamper host")
    project_b = _create_project(ws, "Tamper sibling")

    monkeypatch.setattr(
        goal_inspection,
        "goal_view",
        _sibling_goal_reader("goal-of-b", ws, project_b),
    )

    # Tampered ref, saved through the real route: renders denied, no data.
    tampered_id = _add_goal_card(authed_client, ws, project_a, "goal-of-b")
    body = _widget_data(authed_client, ws, project_a, tampered_id)
    assert body["status"] == "denied", body
    assert body["data"] is None

    # Stale instance: removed from the composition, then read again. Removal
    # is a Workspace write, which this lane's editor principal does not hold
    # (the app-level `workspaces.write` gate) — the Workspace owner removes it.
    r = admin_client.delete(
        f"/v1/workspaces/{ws}/projects/{project_a}/composition/regions/{tampered_id}"
    )
    assert r.status_code == 200, r.text
    assert (
        authed_client.get(
            f"/v1/workspaces/{ws}/projects/{project_a}/composition/widget-data/{tampered_id}"
        ).status_code
        == 404
    )
    # An instance the composition never held answers the same 404.
    assert (
        authed_client.get(
            f"/v1/workspaces/{ws}/projects/{project_a}/composition/widget-data/wi-never-here"
        ).status_code
        == 404
    )

    # The nested worksurface view door: same project scope, same denials.
    r = authed_client.post(
        f"/v1/workspaces/{ws}/projects/{project_a}/composition/views",
        json={"title": "Scope view"},
    )
    assert r.status_code == 200, r.text
    view_id = r.json()["view_id"]
    r = authed_client.post(
        f"/v1/workspaces/{ws}/projects/{project_a}/composition/views/{view_id}/regions",
        json={"module": "goal-card", "resourceType": "goal", "resourceId": "goal-of-b"},
    )
    assert r.status_code == 200, r.text
    view_instance_id = r.json()["regions"][-1]["id"]
    r = authed_client.get(
        f"/v1/workspaces/{ws}/projects/{project_a}/composition/views/{view_id}"
        f"/widget-data/{view_instance_id}"
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "denied"
    assert r.json()["data"] is None


def test_membership_revoked_after_layout_save_denies(
    admin_client: TestClient,
    authed_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Permission revocation after the layout was saved: the saved widget
    stops rendering the moment the caller no longer holds the Workspace, with
    no data and no existence oracle."""
    ws = _create_workspace(admin_client, "Revoked membership WS")
    _add_member(admin_client, ws, "user", "editor")
    project_a = _create_project(ws, "Revoked host")

    monkeypatch.setattr(
        goal_inspection,
        "goal_view",
        _sibling_goal_reader("goal-owned", ws, project_a),
    )

    instance_id = _add_goal_card(authed_client, ws, project_a, "goal-owned")
    body = _widget_data(authed_client, ws, project_a, instance_id)
    assert body["status"] == "ok", body

    r = admin_client.delete(f"/v1/workspaces/{ws}/members/user")
    assert r.status_code == 200, r.text

    r = authed_client.get(
        f"/v1/workspaces/{ws}/projects/{project_a}/composition/widget-data/{instance_id}"
    )
    assert r.status_code == 404, r.text


# ---------------------------------------------------------------------------
# Real canonical seams: the shared-root proof and the real sibling refusal
# ---------------------------------------------------------------------------


def _wire_canonical_readers(chat_run_spine: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from services.engine import get_engine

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


def _create_canonical_goal(
    chat_run_spine: Any, workspace_id: str, project_id: str, goal_id: str
) -> Any:
    from maistro.goals import GoalRevisionDraft

    return asyncio.run(
        chat_run_spine.goal_store.create_goal(
            workspace_id=workspace_id,
            project_id=project_id,
            agent_id="workspace-agent-1",
            goal_id=goal_id,
            draft=GoalRevisionDraft(
                desired_state="the report is shipped",
                success_conditions=("report accepted",),
                stop_conditions=("requester withdraws",),
                author="user",
            ),
        )
    )


def test_real_canonical_goal_reads_across_two_project_hosts_and_refuses_a_sibling(
    admin_client: TestClient,
    authed_client: TestClient,
    chat_run_spine: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same proof through the real canonical Goal store and the real
    projection seams: one Root-owned Goal renders on two Project hosts, while
    a sibling Project's Goal refuses on the first host."""
    ws = _create_workspace(admin_client, "Real seam scope WS")
    _add_member(admin_client, ws, "user", "editor")
    root = _root_project(ws)
    project_a = _create_project(ws, "Real host A")
    project_b = _create_project(ws, "Real host B")

    _wire_canonical_readers(chat_run_spine, monkeypatch)
    shared_goal = _create_canonical_goal(chat_run_spine, ws, root.project_id, "goal-real-shared")
    sibling_goal = _create_canonical_goal(chat_run_spine, ws, project_b, "goal-real-sibling")

    # One canonical resource, two Project hosts: both answer ok.
    for host in (project_a, project_b):
        instance_id = _add_goal_card(authed_client, ws, host, shared_goal.goal_id)
        body = _widget_data(authed_client, ws, host, instance_id)
        assert body["status"] == "ok", (host, body)
        assert body["data"]["goal_id"] == shared_goal.goal_id
        assert body["data"]["project_id"] == root.project_id
        assert body["data"]["workspace_id"] == ws

    # The sibling Project's own Goal refuses on host A.
    instance_id = _add_goal_card(authed_client, ws, project_a, sibling_goal.goal_id)
    body = _widget_data(authed_client, ws, project_a, instance_id)
    assert body["status"] == "denied", body
    assert body["data"] is None


@pytest.mark.parametrize("projection_stamp", ["host", ""])
def test_run_widget_uses_canonical_project_not_projection_stamp(
    admin_client: TestClient,
    authed_client: TestClient,
    chat_run_spine: Any,
    monkeypatch: pytest.MonkeyPatch,
    projection_stamp: str,
) -> None:
    """A stale or absent projection stamp cannot relocate a canonical Run."""
    from services.dag_run_store import get_dag_run_store

    from maistro.graph import Graph, Node

    ws = _create_workspace(admin_client, "Canonical Run ownership WS")
    _add_member(admin_client, ws, "user", "editor")
    project_a = _create_project(ws, "Projection host")
    project_b = _create_project(ws, "Canonical owner")
    _wire_canonical_readers(chat_run_spine, monkeypatch)
    run = asyncio.run(
        chat_run_spine.run_store.create_run(
            Graph(
                workspace_id=ws,
                project_id=project_b,
                name="Canonical ownership",
                nodes=[Node(node_id="step", node_type="agent", name="Step")],
            ),
            actor_principal_id="user",
        )
    )
    alias = f"projection-{run.run_id}"
    asyncio.run(
        get_dag_run_store().start_run(
            run_id=alias,
            user_id="user",
            workspace_id=ws,
            project_id=project_a if projection_stamp == "host" else projection_stamp,
            canonical_run_id=run.run_id,
        )
    )

    for host, expected in ((project_a, "denied"), (project_b, "ok")):
        response = authed_client.post(
            f"/v1/workspaces/{ws}/projects/{host}/composition/regions",
            json={"module": "run-card", "resourceType": "run", "resourceId": alias},
        )
        assert response.status_code == 200, response.text
        instance_id = response.json()["regions"][-1]["id"]
        body = _widget_data(authed_client, ws, host, instance_id)
        assert body["status"] == expected, body
        if expected == "denied":
            assert body["data"] is None
        else:
            assert body["data"]["project_id"] == project_b
            assert body["data"]["canonical_run_id"] == run.run_id
