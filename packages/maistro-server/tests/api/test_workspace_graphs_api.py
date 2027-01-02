"""Workspace graph authoring writes candidate template versions and activates through promotion."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from maistro.events.envelope import InMemoryEventStore
from maistro.graph.templates import InMemoryGraphTemplateStore
from maistro.identity import Principal
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro_server.api import graphs as graphs_api
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.route_table import iter_effective_routes
from maistro_server.main import app as server_app


def _as_user(app: FastAPI, user_id: str) -> None:
    principal = Principal(user_id=user_id, roles=frozenset({"user"}))
    app.dependency_overrides[verify_api_key] = lambda: principal


@pytest.fixture
async def api() -> AsyncIterator[SimpleNamespace]:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    templates = InMemoryGraphTemplateStore()
    events = InMemoryEventStore()
    app = FastAPI()
    app.state.container = SimpleNamespace(template_store=templates, event_store=events)
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(workspaces)
    client = TestClient(app)
    try:
        yield SimpleNamespace(
            app=app,
            client=client,
            workspaces=workspaces,
            templates=templates,
            events=events,
        )
    finally:
        client.close()
        app.dependency_overrides.clear()
        workspace_api.configure_workspace_store(None)


async def _workspace(api: SimpleNamespace, owner: str = "owner") -> str:
    workspace = await api.workspaces.create(creator_user_id=owner, name="Alpha")
    await api.workspaces.set_membership(
        workspace.workspace_id, user_id="member", role=WorkspaceRole.MEMBER
    )
    await api.workspaces.set_membership(
        workspace.workspace_id, user_id="contributor", role=WorkspaceRole.CONTRIBUTOR
    )
    return workspace.workspace_id


def _node(node_id: str, name: str) -> dict[str, str]:
    return {"node_id": node_id, "node_type": "agent", "name": name}


def test_production_server_mounts_workspace_graph_authoring() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/workspaces/{workspace_id}/graphs" in paths
    assert "/workspaces/{workspace_id}/graphs/{template_id}" in paths
    assert "/v1/workspaces/{workspace_id}/graphs/{template_id}/versions/{version}/activate" in paths


async def test_a_contributor_authors_a_candidate_and_a_member_can_open_it(
    api: SimpleNamespace,
) -> None:
    workspace_id = await _workspace(api)
    _as_user(api.app, "member")
    refused = api.client.post(
        f"/workspaces/{workspace_id}/graphs",
        json={"name": "Daily status", "nodes": [_node("n1", "collect")]},
    )
    assert refused.status_code == 403

    _as_user(api.app, "contributor")
    created = api.client.post(
        f"/workspaces/{workspace_id}/graphs",
        json={
            "name": "Daily status",
            "description": "Collect then summarize",
            "nodes": [_node("n1", "collect")],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["lifecycle"] == "candidate"
    assert body["version"] == 1
    assert body["workspace_id"] == workspace_id
    template_id = body["template_id"]

    _as_user(api.app, "member")
    listed = api.client.get(f"/workspaces/{workspace_id}/graphs")
    assert listed.status_code == 200, listed.text
    assert [item["template_id"] for item in listed.json()] == [template_id]
    opened = api.client.get(f"/workspaces/{workspace_id}/graphs/{template_id}")
    assert opened.status_code == 200, opened.text
    assert opened.json()["nodes"][0]["node_id"] == "n1"
    assert opened.json()["lifecycle"] == "candidate"


async def test_node_and_edge_edits_write_a_new_candidate_and_keep_the_prior_version(
    api: SimpleNamespace,
) -> None:
    workspace_id = await _workspace(api)
    _as_user(api.app, "contributor")
    created = api.client.post(
        f"/workspaces/{workspace_id}/graphs",
        json={"name": "Daily status", "nodes": [_node("n1", "collect")]},
    )
    template_id = created.json()["template_id"]

    added = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/nodes",
        json=_node("n2", "summarize"),
    )
    assert added.status_code == 200, added.text
    assert added.json()["version"] == 2
    assert {node["node_id"] for node in added.json()["nodes"]} == {"n1", "n2"}

    edged = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/edges",
        json={"edge_id": "e1", "from_node": "n1", "to_node": "n2"},
    )
    assert edged.status_code == 200, edged.text
    assert edged.json()["version"] == 3
    assert edged.json()["edges"][0]["edge_id"] == "e1"

    removed_edge = api.client.delete(f"/workspaces/{workspace_id}/graphs/{template_id}/edges/e1")
    assert removed_edge.status_code == 200, removed_edge.text
    assert removed_edge.json()["version"] == 4
    assert removed_edge.json()["edges"] == []

    removed_node = api.client.delete(f"/workspaces/{workspace_id}/graphs/{template_id}/nodes/n2")
    assert removed_node.status_code == 200, removed_node.text
    assert removed_node.json()["version"] == 5
    assert [node["node_id"] for node in removed_node.json()["nodes"]] == ["n1"]

    prior = api.client.get(
        f"/workspaces/{workspace_id}/graphs/{template_id}", params={"version": 1}
    )
    assert prior.status_code == 200, prior.text
    assert prior.json()["version"] == 1
    assert [node["node_id"] for node in prior.json()["nodes"]] == ["n1"]
    stored = await api.templates.get(template_id, version=3)
    assert stored is not None
    assert stored.edges[0].edge_id == "e1"


async def test_only_the_owner_activates_a_candidate_and_delete_keeps_the_version(
    api: SimpleNamespace,
) -> None:
    workspace_id = await _workspace(api)
    _as_user(api.app, "contributor")
    created = api.client.post(
        f"/workspaces/{workspace_id}/graphs",
        json={"name": "Daily status", "nodes": [_node("n1", "collect")]},
    )
    template_id = created.json()["template_id"]

    denied = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/versions/1/activate",
        json={"reason": "ready"},
    )
    assert denied.status_code == 403

    _as_user(api.app, "owner")
    activated = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/versions/1/activate",
        json={"reason": "ready for the Workspace"},
    )
    assert activated.status_code == 200, activated.text
    assert activated.json()["lifecycle"] == "active"
    stored = await api.templates.get(template_id)
    assert stored is not None
    assert stored.lifecycle == "active"

    deleted = api.client.delete(f"/workspaces/{workspace_id}/graphs/{template_id}")
    assert deleted.status_code == 409
    assert "immutable" in deleted.json()["detail"]
    still = await api.templates.get(template_id, version=1)
    assert still is not None
    assert still.lifecycle == "active"


async def test_graph_reads_hide_foreign_and_missing_templates(api: SimpleNamespace) -> None:
    workspace_id = await _workspace(api)
    other = await api.workspaces.create(creator_user_id="other", name="Beta")
    _as_user(api.app, "other")
    foreign = api.client.post(
        f"/workspaces/{other.workspace_id}/graphs",
        json={"name": "Foreign", "nodes": [_node("n1", "collect")]},
    )
    assert foreign.status_code == 201, foreign.text
    foreign_id = foreign.json()["template_id"]

    _as_user(api.app, "stranger")
    hidden = api.client.get(f"/workspaces/{workspace_id}/graphs")
    assert hidden.status_code == 404
    assert hidden.json()["detail"] == "Workspace not found"

    _as_user(api.app, "member")
    missing = api.client.get(f"/workspaces/{workspace_id}/graphs/missing-graph")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Graph not found"
    crossed = api.client.get(f"/workspaces/{workspace_id}/graphs/{foreign_id}")
    assert crossed.status_code == 404
    assert crossed.json()["detail"] == "Graph not found"


async def test_graph_authoring_refuses_bad_edits_and_missing_stores(
    api: SimpleNamespace,
) -> None:
    workspace_id = await _workspace(api)
    _as_user(api.app, "contributor")
    created = api.client.post(
        f"/workspaces/{workspace_id}/graphs",
        json={"name": "Daily status", "nodes": [_node("n1", "collect")]},
    )
    template_id = created.json()["template_id"]

    updated = api.client.put(
        f"/workspaces/{workspace_id}/graphs/{template_id}",
        json={
            "name": "Daily summary",
            "description": "Renamed",
            "nodes": [_node("n1", "collect")],
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2
    assert updated.json()["name"] == "Daily summary"
    prior = await api.templates.get(template_id, version=1)
    assert prior is not None
    assert prior.name == "Daily status"

    duplicate = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/nodes",
        json=_node("n1", "collect"),
    )
    assert duplicate.status_code == 409
    missing_node = api.client.delete(
        f"/workspaces/{workspace_id}/graphs/{template_id}/nodes/absent"
    )
    assert missing_node.status_code == 404
    bad_edge = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/edges",
        json={"edge_id": "e1", "from_node": "n1", "to_node": "absent"},
    )
    assert bad_edge.status_code == 422
    api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/nodes",
        json=_node("n2", "summarize"),
    )
    edged = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/edges",
        json={"edge_id": "e1", "from_node": "n1", "to_node": "n2"},
    )
    assert edged.status_code == 200, edged.text
    duplicate_edge = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/edges",
        json={"edge_id": "e1", "from_node": "n1", "to_node": "n2"},
    )
    assert duplicate_edge.status_code == 409
    missing_edge = api.client.delete(
        f"/workspaces/{workspace_id}/graphs/{template_id}/edges/absent"
    )
    assert missing_edge.status_code == 404
    missing_version = api.client.get(
        f"/workspaces/{workspace_id}/graphs/{template_id}", params={"version": 99}
    )
    assert missing_version.status_code == 404

    _as_user(api.app, "owner")
    activated = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/versions/2/activate",
        json={"reason": "ready"},
    )
    assert activated.status_code == 200, activated.text
    again = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/versions/2/activate",
        json={"reason": "ready"},
    )
    assert again.status_code == 409

    api.app.state.container = SimpleNamespace()
    missing_store = api.client.get(f"/workspaces/{workspace_id}/graphs")
    assert missing_store.status_code == 503

    api.app.state.container = SimpleNamespace(template_store=api.templates)
    missing_events = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/versions/2/activate",
        json={"reason": "ready"},
    )
    assert missing_events.status_code == 503

    api.app.state.container = SimpleNamespace(template_store=api.templates, event_store=api.events)
    invalid = api.client.post(
        f"/workspaces/{workspace_id}/graphs",
        json={
            "name": "Broken",
            "nodes": [_node("n1", "collect")],
            "edges": [{"edge_id": "e1", "from_node": "n1", "to_node": "absent"}],
        },
    )
    assert invalid.status_code == 422

    del api.app.state.container
    missing_container = api.client.get(f"/workspaces/{workspace_id}/graphs")
    assert missing_container.status_code == 503


async def test_bulk_writes_refuse_duplicate_node_ids(api: SimpleNamespace) -> None:
    workspace_id = await _workspace(api)
    _as_user(api.app, "contributor")
    created = api.client.post(
        f"/workspaces/{workspace_id}/graphs",
        json={
            "name": "Broken",
            "nodes": [_node("n1", "collect"), _node("n1", "again")],
        },
    )
    assert created.status_code == 422
    assert "unique" in created.json()["detail"]

    stored = api.client.post(
        f"/workspaces/{workspace_id}/graphs",
        json={"name": "Daily status", "nodes": [_node("n1", "collect")]},
    )
    template_id = stored.json()["template_id"]
    replaced = api.client.put(
        f"/workspaces/{workspace_id}/graphs/{template_id}",
        json={
            "name": "Daily status",
            "nodes": [_node("n1", "collect"), _node("n1", "again")],
        },
    )
    assert replaced.status_code == 422
    assert "unique" in replaced.json()["detail"]
    versions = await api.templates.versions(template_id)
    assert versions == [1]


async def test_a_stale_edit_base_does_not_drop_the_newer_candidate(
    api: SimpleNamespace,
) -> None:
    workspace_id = await _workspace(api)
    _as_user(api.app, "contributor")
    created = api.client.post(
        f"/workspaces/{workspace_id}/graphs",
        json={"name": "Daily status", "nodes": [_node("n1", "collect")]},
    )
    template_id = created.json()["template_id"]
    current = await api.templates.get(template_id, version=1)
    assert current is not None

    first = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/nodes",
        json=_node("n2", "summarize"),
    )
    assert first.status_code == 200, first.text
    assert first.json()["version"] == 2

    with pytest.raises(HTTPException) as refused:
        await graphs_api._next_candidate(
            api.templates,
            current,
            nodes=[*current.nodes],
            name="Stale rewrite",
        )
    assert refused.value.status_code == 409
    latest = await api.templates.get(template_id, version=2)
    assert latest is not None
    assert latest.version == 2
    assert {node.node_id for node in latest.nodes} == {"n1", "n2"}
    assert await api.templates.versions(template_id) == [1, 2]


async def test_hook_templates_stay_on_the_hook_authoring_path(api: SimpleNamespace) -> None:
    from maistro.graph.definitions import GraphTemplate, Node
    from maistro.graph.hooks import hook_template_id

    workspace_id = await _workspace(api)
    template_id = hook_template_id(workspace_id, "canvas.export")
    await api.templates.put(
        GraphTemplate(
            template_id=template_id,
            workspace_id=workspace_id,
            name="canvas.export",
            nodes=[Node(node_id="n1", node_type="agent", name="export")],
            lifecycle="active",
        )
    )

    _as_user(api.app, "member")
    listed = api.client.get(f"/workspaces/{workspace_id}/graphs")
    assert listed.status_code == 200, listed.text
    assert template_id in {item["template_id"] for item in listed.json()}

    _as_user(api.app, "contributor")
    replaced = api.client.put(
        f"/workspaces/{workspace_id}/graphs/{template_id}",
        json={"name": "canvas.export", "nodes": []},
    )
    assert replaced.status_code in {404, 409}
    added = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/nodes",
        json=_node("n2", "extra"),
    )
    assert added.status_code in {404, 409}

    _as_user(api.app, "owner")
    activated = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/versions/1/activate",
        json={"reason": "ready"},
    )
    assert activated.status_code in {404, 409}
    stored = await api.templates.get(template_id, version=1)
    assert stored is not None
    assert stored.lifecycle == "active"
    assert [node.node_id for node in stored.nodes] == ["n1"]
    assert await api.templates.versions(template_id) == [1]

    with pytest.raises(HTTPException) as refused:
        graphs_api._refuse_hook_template(template_id)
    assert refused.value.status_code == 409


async def test_removing_the_entry_node_clears_the_dangling_reference(
    api: SimpleNamespace,
) -> None:
    from maistro.graph.definitions import GraphTemplate, Node

    workspace_id = await _workspace(api)
    await api.templates.put(
        GraphTemplate(
            template_id="imported",
            workspace_id=workspace_id,
            name="Imported",
            nodes=[
                Node(node_id="start", node_type="agent", name="start"),
                Node(node_id="next", node_type="agent", name="next"),
            ],
            metadata={"entry_node": "start", "entry": "start"},
            lifecycle="candidate",
        )
    )
    _as_user(api.app, "contributor")
    removed = api.client.delete(f"/workspaces/{workspace_id}/graphs/imported/nodes/start")
    assert removed.status_code == 200, removed.text
    assert "entry_node" not in removed.json()["metadata"]
    assert "entry" not in removed.json()["metadata"]
    assert [node["node_id"] for node in removed.json()["nodes"]] == ["next"]

    _as_user(api.app, "owner")
    activated = api.client.post(
        f"/workspaces/{workspace_id}/graphs/imported/versions/{removed.json()['version']}/activate",
        json={"reason": "ready"},
    )
    assert activated.status_code == 200, activated.text
    stored = await api.templates.get("imported", version=removed.json()["version"])
    assert stored is not None
    graph = stored.instantiate(project_id="project")
    assert graph.metadata.get("entry_node") in {None, "next"} or "entry_node" not in graph.metadata


async def test_a_whitespace_activation_reason_is_a_validation_error(
    api: SimpleNamespace,
) -> None:
    workspace_id = await _workspace(api)
    _as_user(api.app, "contributor")
    created = api.client.post(
        f"/workspaces/{workspace_id}/graphs",
        json={"name": "Daily status", "nodes": [_node("n1", "collect")]},
    )
    template_id = created.json()["template_id"]
    _as_user(api.app, "owner")
    refused = api.client.post(
        f"/workspaces/{workspace_id}/graphs/{template_id}/versions/1/activate",
        json={"reason": "   "},
    )
    assert refused.status_code == 422
    stored = await api.templates.get(template_id, version=1)
    assert stored is not None
    assert stored.lifecycle == "candidate"
