"""Workspace graph starts admit a canonical Run and execute the active template."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from maistro.container import create_container
from maistro.graph.definitions import GraphTemplate, Node
from maistro.graph.nodes.base import NodeCompositionError
from maistro.identity import Principal
from maistro.projects.scope import ProjectNotFound
from maistro.runs.concurrency import RunConcurrencyExceeded
from maistro.runs.store import RunIntegrityError
from maistro.types import AgentConfig
from maistro.workspaces import WorkspaceAuthorizationDenied, WorkspaceRole
from maistro_server.api import workspace_graph_runs
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.route_table import iter_effective_routes
from maistro_server.main import app as server_app


def _as_user(app: FastAPI, user_id: str) -> None:
    principal = Principal(user_id=user_id, roles=frozenset({"user"}))
    app.dependency_overrides[verify_api_key] = lambda: principal


@pytest.fixture
async def api() -> AsyncIterator[SimpleNamespace]:
    container = await create_container(AgentConfig(router_api_key="k"))
    workspace = await container.workspace_store.create(creator_user_id="owner", name="Alpha")
    await container.workspace_store.set_membership(
        workspace.workspace_id, user_id="member", role=WorkspaceRole.MEMBER, principal_id="owner"
    )
    other = await container.workspace_store.create(creator_user_id="owner", name="Beta")
    app = FastAPI()
    app.state.container = container
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(container.workspace_store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        try:
            yield SimpleNamespace(
                app=app,
                client=client,
                container=container,
                workspace_id=workspace.workspace_id,
                other_id=other.workspace_id,
            )
        finally:
            app.dependency_overrides.clear()
            workspace_api.configure_workspace_store(None)
            await container.aclose()


async def _template(
    api: SimpleNamespace,
    workspace_id: str,
    *,
    name: str,
    lifecycle: str = "active",
    champion: bool = False,
    nodes: list[Node] | None = None,
) -> GraphTemplate:
    stored = GraphTemplate(
        workspace_id=workspace_id,
        name=name,
        lifecycle=lifecycle,  # type: ignore[arg-type]
        nodes=nodes
        if nodes is not None
        else [Node(node_id="rename", node_type="transform.alias_keys")],
        metadata={"champion": True} if champion else {},
    )
    return await api.container.template_store.put(stored)


def test_production_server_mounts_workspace_graph_starts() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/workspaces/{workspace_id}/graph-runs" in paths
    assert "/workspaces/{workspace_id}/champion-runs" in paths
    assert "/v1/workspaces/{workspace_id}/graph-runs" in paths
    assert "/v1/workspaces/{workspace_id}/champion-runs" in paths


async def test_a_member_starts_the_active_graph_as_a_canonical_run(api: SimpleNamespace) -> None:
    template = await _template(api, api.workspace_id, name="Rename")
    _as_user(api.app, "member")

    started = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id, "inputs": {"title": "Launch"}},
    )
    assert started.status_code == 200, started.text
    body = started.json()
    assert started.headers["x-maistro-run-id"] == body["run_id"]
    assert body["status"] == "completed"
    assert body["template_id"] == template.template_id
    assert body["template_version"] == template.version
    assert body["champion"] is False
    assert body["output"]["title"] == "Launch"
    run = await api.container.run_store.get_run(body["run_id"])
    assert run is not None
    assert run.actor_principal_id == "member"
    assert run.workspace_id == api.workspace_id
    assert run.provenance["graph_template_id"] == template.template_id


async def test_a_stranger_cannot_start_a_graph(api: SimpleNamespace) -> None:
    template = await _template(api, api.workspace_id, name="Rename")
    _as_user(api.app, "stranger")

    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Workspace not found"


async def test_a_candidate_version_does_not_run(api: SimpleNamespace) -> None:
    template = await _template(api, api.workspace_id, name="Draft", lifecycle="candidate")
    _as_user(api.app, "member")

    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id, "version": template.version},
    )
    assert refused.status_code == 404
    assert "not active" in refused.json()["detail"]


async def test_a_graph_from_another_workspace_is_not_found(api: SimpleNamespace) -> None:
    foreign = await _template(api, api.other_id, name="Other")
    _as_user(api.app, "member")

    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": foreign.template_id},
    )
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Graph not found"


async def test_a_foreign_graph_does_not_reveal_versions_or_lifecycle(
    api: SimpleNamespace,
) -> None:
    foreign = await _template(api, api.other_id, name="Other")
    candidate = await _template(api, api.other_id, name="Draft", lifecycle="candidate")
    _as_user(api.app, "member")

    missing_version = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": foreign.template_id, "version": 99},
    )
    foreign_candidate = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": candidate.template_id, "version": candidate.version},
    )
    assert missing_version.status_code == 404
    assert foreign_candidate.status_code == 404
    assert missing_version.json()["detail"] == "Graph not found"
    assert foreign_candidate.json()["detail"] == "Graph not found"
    assert "registered versions" not in missing_version.text
    assert "candidate" not in foreign_candidate.text


async def test_a_valid_entry_node_starts_the_graph(api: SimpleNamespace) -> None:
    stored = GraphTemplate(
        workspace_id=api.workspace_id,
        name="Named entry",
        nodes=[Node(node_id="rename", node_type="transform.alias_keys")],
        metadata={"entry_node": "rename"},
    )
    template = await api.container.template_store.put(stored)
    _as_user(api.app, "member")

    started = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id, "inputs": {"title": "Launch"}},
    )
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "completed"


async def test_an_invalid_entry_node_is_refused_before_admission(api: SimpleNamespace) -> None:
    stored = GraphTemplate(
        workspace_id=api.workspace_id,
        name="Broken entry",
        nodes=[Node(node_id="rename", node_type="transform.alias_keys")],
        metadata={"entry_node": "missing"},
    )
    template = await api.container.template_store.put(stored)
    _as_user(api.app, "member")
    before = await api.container.run_store.list_recent_runs(workspace_id=api.workspace_id)

    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    after = await api.container.run_store.list_recent_runs(workspace_id=api.workspace_id)
    assert refused.status_code == 422
    assert "does not exist" in refused.json()["detail"]
    assert [run.run_id for run in after] == [run.run_id for run in before]


async def test_an_unknown_graph_is_not_found(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": "missing-graph"},
    )
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Graph not found"


async def test_the_champion_start_runs_the_marked_active_graph(api: SimpleNamespace) -> None:
    await _template(api, api.workspace_id, name="Ordinary")
    champion = await _template(api, api.workspace_id, name="Best", champion=True)
    _as_user(api.app, "member")

    started = await api.client.post(
        f"/workspaces/{api.workspace_id}/champion-runs",
        json={"inputs": {"score": 9}},
    )
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["champion"] is True
    assert body["template_id"] == champion.template_id
    assert body["status"] == "completed"
    assert body["output"]["score"] == 9
    run = await api.container.run_store.get_run(body["run_id"])
    assert run is not None
    assert run.provenance["champion"] is True


async def test_a_workspace_without_a_champion_refuses_the_champion_start(
    api: SimpleNamespace,
) -> None:
    await _template(api, api.workspace_id, name="Ordinary")
    _as_user(api.app, "member")

    refused = await api.client.post(f"/workspaces/{api.workspace_id}/champion-runs", json={})
    assert refused.status_code == 404
    assert refused.json()["detail"] == "no champion graph"


async def test_two_champion_graphs_refuse_rather_than_picking_one(api: SimpleNamespace) -> None:
    await _template(api, api.workspace_id, name="First", champion=True)
    await _template(api, api.workspace_id, name="Second", champion=True)
    _as_user(api.app, "member")

    refused = await api.client.post(f"/workspaces/{api.workspace_id}/champion-runs", json={})
    assert refused.status_code == 409
    assert "more than one champion" in refused.json()["detail"]


async def test_a_project_from_another_workspace_is_not_found(api: SimpleNamespace) -> None:
    template = await _template(api, api.workspace_id, name="Rename")
    foreign = await api.container.project_scope_store.root_for_workspace(api.other_id)
    _as_user(api.app, "member")

    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id, "project_id": foreign.project_id},
    )
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Project not found"


async def test_an_unknown_node_kind_is_refused_before_admission(api: SimpleNamespace) -> None:
    template = await _template(
        api,
        api.workspace_id,
        name="Broken",
        nodes=[Node(node_id="bad", node_type="not.a.kind")],
    )
    _as_user(api.app, "member")
    before = await api.container.run_store.list_recent_runs(workspace_id=api.workspace_id)

    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert refused.status_code == 422
    after = await api.container.run_store.list_recent_runs(workspace_id=api.workspace_id)
    assert len(after) == len(before)


async def test_an_empty_graph_is_refused(api: SimpleNamespace) -> None:
    template = await _template(api, api.workspace_id, name="Empty", nodes=[])
    _as_user(api.app, "member")

    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert refused.status_code == 422
    assert refused.json()["detail"] == "Graph has no nodes"


async def test_missing_execution_stores_refuse_the_start(api: SimpleNamespace) -> None:
    template = await _template(api, api.workspace_id, name="Rename")
    api.app.state.container = SimpleNamespace(
        template_store=api.container.template_store,
        run_store=None,
        graph_run_store=None,
        project_scope_store=api.container.project_scope_store,
        workspace_store=api.container.workspace_store,
    )
    _as_user(api.app, "member")

    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert refused.status_code == 503
    assert refused.json()["detail"] == "No Run store is configured"


async def test_concurrency_backpressure_is_a_retryable_refusal(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    template = await _template(api, api.workspace_id, name="Rename")

    async def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise RunConcurrencyExceeded("principal", 8, 8)

    monkeypatch.setattr(
        "maistro_server.api.workspace_graph_runs.RunStoreBoundary.create_run",
        refuse,
    )
    _as_user(api.app, "member")

    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert refused.status_code == 429
    assert "retry shortly" in refused.json()["detail"]


async def test_a_named_project_in_the_workspace_starts_the_graph(api: SimpleNamespace) -> None:
    template = await _template(api, api.workspace_id, name="Rename")
    root = await api.container.project_scope_store.root_for_workspace(api.workspace_id)
    _as_user(api.app, "member")

    started = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id, "project_id": root.project_id},
    )
    assert started.status_code == 200, started.text
    assert started.json()["project_id"] == root.project_id


async def test_an_unversioned_candidate_has_no_active_graph(api: SimpleNamespace) -> None:
    template = await _template(api, api.workspace_id, name="Draft", lifecycle="candidate")
    _as_user(api.app, "member")

    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert refused.status_code == 404
    assert "no active version" in refused.json()["detail"]


async def test_a_later_active_version_replaces_an_older_champion(api: SimpleNamespace) -> None:
    first = await _template(api, api.workspace_id, name="Best", champion=True)
    successor = first.model_copy(
        update={"version": 2, "lifecycle": "active", "metadata": {}, "name": "Best"}
    )
    await api.container.template_store.put(successor)
    _as_user(api.app, "member")

    refused = await api.client.post(f"/workspaces/{api.workspace_id}/champion-runs", json={})
    assert refused.status_code == 404
    assert refused.json()["detail"] == "no champion graph"


async def test_a_candidate_marked_champion_does_not_run(api: SimpleNamespace) -> None:
    await _template(api, api.workspace_id, name="Draft", lifecycle="candidate", champion=True)
    _as_user(api.app, "member")

    refused = await api.client.post(f"/workspaces/{api.workspace_id}/champion-runs", json={})
    assert refused.status_code == 404
    assert refused.json()["detail"] == "no champion graph"


async def test_missing_container_and_template_store_refuse_the_start(
    api: SimpleNamespace,
) -> None:
    template = await _template(api, api.workspace_id, name="Rename")
    _as_user(api.app, "member")
    api.app.state.container = None
    missing = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert missing.status_code == 503
    assert missing.json()["detail"] == "No runtime container is configured"

    api.app.state.container = SimpleNamespace(template_store=None)
    no_templates = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert no_templates.status_code == 503
    assert no_templates.json()["detail"] == "No Graph template store is configured"


async def test_missing_graph_project_and_workspace_stores_refuse_the_start(
    api: SimpleNamespace,
) -> None:
    template = await _template(api, api.workspace_id, name="Rename")
    _as_user(api.app, "member")
    base = {
        "template_store": api.container.template_store,
        "run_store": api.container.run_store,
        "graph_run_store": api.container.graph_run_store,
        "project_scope_store": api.container.project_scope_store,
        "workspace_store": api.container.workspace_store,
        "node_resolver": api.container.node_resolver,
    }
    for field, detail in (
        ("graph_run_store", "No durable Graph store is configured"),
        ("project_scope_store", "No Project store is configured"),
        ("workspace_store", "No Workspace store is configured"),
    ):
        api.app.state.container = SimpleNamespace(**{**base, field: None})
        refused = await api.client.post(
            f"/workspaces/{api.workspace_id}/graph-runs",
            json={"template_id": template.template_id},
        )
        assert refused.status_code == 503, field
        assert refused.json()["detail"] == detail


async def test_a_container_without_a_resolver_still_starts_a_transform_graph(
    api: SimpleNamespace,
) -> None:
    template = await _template(api, api.workspace_id, name="Rename")
    api.app.state.container = SimpleNamespace(
        template_store=api.container.template_store,
        run_store=api.container.run_store,
        graph_run_store=api.container.graph_run_store,
        project_scope_store=api.container.project_scope_store,
        workspace_store=api.container.workspace_store,
    )
    _as_user(api.app, "member")

    started = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id, "inputs": {"ok": True}},
    )
    assert started.status_code == 200, started.text
    assert started.json()["output"]["ok"] is True


async def test_a_missing_root_project_is_not_found(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    template = await _template(api, api.workspace_id, name="Rename")

    async def missing(_workspace_id: str) -> Any:
        raise ProjectNotFound(_workspace_id)

    monkeypatch.setattr(api.container.project_scope_store, "root_for_workspace", missing)
    _as_user(api.app, "member")

    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Project not found"


async def test_admission_and_composition_refusals_keep_their_http_answers(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    template = await _template(api, api.workspace_id, name="Rename")
    _as_user(api.app, "member")

    async def denied(*_args: Any, **_kwargs: Any) -> Any:
        raise WorkspaceAuthorizationDenied()

    monkeypatch.setattr(
        "maistro_server.api.workspace_graph_runs.RunStoreBoundary.create_run",
        denied,
    )
    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert refused.status_code == 404

    async def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise RunIntegrityError("launch snapshot mismatch")

    monkeypatch.setattr(
        "maistro_server.api.workspace_graph_runs.RunStoreBoundary.create_run",
        broken,
    )
    invalid = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"] == "launch snapshot mismatch"

    def unresolved(_node_id: str, _graph: Any) -> Any:
        raise NodeCompositionError("agent.synth_dag", missing=("graph_run_store",))

    api.app.state.container = SimpleNamespace(
        template_store=api.container.template_store,
        run_store=api.container.run_store,
        graph_run_store=api.container.graph_run_store,
        project_scope_store=api.container.project_scope_store,
        workspace_store=api.container.workspace_store,
        node_resolver=lambda: unresolved,
    )
    unavailable = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert unavailable.status_code == 503


async def test_a_completed_non_object_result_has_no_output(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    template = await _template(api, api.workspace_id, name="Rename")

    async def settled(*_args: Any, **kwargs: Any) -> Any:
        run = await api.container.run_store.get_run(kwargs["run_id"])
        assert run is not None
        return SimpleNamespace(
            run_id=run.run_id,
            run=SimpleNamespace(
                status=run.status.__class__("completed"),
                result="plain",
                error=None,
                project_id=run.project_id,
            ),
        )

    monkeypatch.setattr(workspace_graph_runs, "run_durable_graph", settled)
    _as_user(api.app, "member")

    started = await api.client.post(
        f"/workspaces/{api.workspace_id}/graph-runs",
        json={"template_id": template.template_id},
    )
    assert started.status_code == 200, started.text
    assert started.json()["output"] is None


async def test_champion_selection_keeps_the_newest_active_version(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    older = await _template(api, api.workspace_id, name="Best", champion=True)
    newer = older.model_copy(
        update={"version": 2, "lifecycle": "active", "metadata": {"champion": True}}
    )
    await api.container.template_store.put(newer)

    async def newest_first(_workspace_id: str) -> list[GraphTemplate]:
        return [newer, older]

    monkeypatch.setattr(api.container.template_store, "list_for_workspace", newest_first)
    _as_user(api.app, "member")

    started = await api.client.post(f"/workspaces/{api.workspace_id}/champion-runs", json={})
    assert started.status_code == 200, started.text
    assert started.json()["template_version"] == 2


def test_an_empty_node_lookup_error_still_names_the_refusal() -> None:
    with pytest.raises(HTTPException) as caught, workspace_graph_runs._refusals():
        raise KeyError()
    assert caught.value.status_code == 422
    assert caught.value.detail == "unknown graph node"


async def test_owned_lookup_hides_a_template_filed_in_another_workspace() -> None:
    foreign = GraphTemplate(
        workspace_id="other",
        name="Other",
        nodes=[Node(node_id="rename", node_type="transform.alias_keys")],
    )

    class Store:
        async def list_for_workspace(self, workspace_id: str) -> list[GraphTemplate]:
            return [foreign.model_copy(update={"workspace_id": workspace_id})]

        async def get(self, template_id: str, *, version: int | None = None) -> GraphTemplate:
            return foreign

        async def versions(self, template_id: str) -> list[int]:
            return [1]

    with pytest.raises(HTTPException) as refused:
        await workspace_graph_runs._owned_template(
            Store(), "alpha", foreign.template_id, version=None
        )
    assert refused.value.status_code == 404
    assert refused.value.detail == "Graph not found"
