"""Workspace graph-run comparison reads canonical Attempts (H-55)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from maistro.container import create_container
from maistro.graph.definitions import Graph, Node
from maistro.identity import Principal
from maistro.runs.model import AttemptStatus
from maistro.types import AgentConfig
from maistro.workspaces import WorkspaceRole
from maistro_server.api import runs as runs_api
from maistro_server.api import workspace_run_compare as compare_api
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.route_table import iter_effective_routes
from maistro_server.main import app as server_app

pytestmark = pytest.mark.contract("behavioral")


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
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(container.workspace_store)
    runs_api.configure_run_store(container.run_store)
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
            runs_api.configure_run_store(None)
            await container.aclose()


async def _run(api: SimpleNamespace, *, name: str = "Compare") -> Any:
    project = await api.container.project_scope_store.root_for_workspace(api.workspace_id)
    graph = Graph(
        workspace_id=api.workspace_id,
        project_id=project.project_id,
        name=name,
        nodes=[Node(node_id="write", node_type="transform.alias_keys")],
    )
    return await api.container.run_store.create_run(graph, actor_principal_id="member")


async def _attempt(
    api: SimpleNamespace,
    run: Any,
    *,
    metrics: dict[str, Any] | None = None,
    status: AttemptStatus = AttemptStatus.COMPLETED,
    result: Any = None,
) -> Any:
    node_run = await api.container.run_store.create_node_run(run.run_id, node_id="write")
    attempt = await api.container.run_store.create_attempt(node_run.node_run_id)
    await api.container.run_store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)
    return await api.container.run_store.transition_attempt(
        attempt.attempt_id,
        status,
        result=result,
        error="failed" if status is AttemptStatus.FAILED else None,
        metrics=metrics,
    )


def test_production_server_mounts_workspace_run_compare() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/workspaces/{workspace_id}/run-compare" in paths
    assert "/workspaces/{workspace_id}/run-compare/group-fields" in paths
    assert "/v1/workspaces/{workspace_id}/run-compare" in paths


async def test_group_fields_and_empty_compare(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    fields = await api.client.get(f"/workspaces/{api.workspace_id}/run-compare/group-fields")
    assert fields.status_code == 200
    assert fields.json() == ["model_used", "node_kind", "node_id"]
    empty = await api.client.get(f"/workspaces/{api.workspace_id}/run-compare")
    assert empty.status_code == 200
    body = empty.json()
    assert body["variants"] == []
    assert body["winner"] == ""


async def test_faster_measured_model_ranks_ahead(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    run = await _run(api)
    await _attempt(api, run, metrics={"model_used": "slow", "latency_ms": 400})
    await _attempt(api, run, metrics={"model_used": "fast", "latency_ms": 40})
    body = (await api.client.get(f"/workspaces/{api.workspace_id}/run-compare")).json()
    assert body["winner"] == "fast"
    assert [row["label"] for row in body["variants"]] == ["fast", "slow"]
    assert all(row["feedback_measured"] is False for row in body["variants"])


async def test_unmeasured_latency_cannot_win(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    run = await _run(api)
    silent = await _attempt(api, run, metrics={"model_used": "silent"})
    await _attempt(api, run, metrics={"model_used": "timed", "latency_ms": 80})
    stored = api.container.run_store._attempts[silent.attempt_id]
    api.container.run_store._attempts[silent.attempt_id] = stored.model_copy(
        update={"started_at": None, "finished_at": None}
    )
    body = (await api.client.get(f"/workspaces/{api.workspace_id}/run-compare")).json()
    silent = next(row for row in body["variants"] if row["label"] == "silent")
    timed = next(row for row in body["variants"] if row["label"] == "timed")
    assert silent["latency_measured"] is False
    assert silent["p95_latency_ms"] is None
    assert timed["latency_measured"] is True
    # Missing latency used to score as 0ms and win. Equal success keeps the
    # unmeasured bucket from beating the timed one.
    assert silent["composite_score"] <= timed["composite_score"]
    assert body["winner"] != "silent"


async def test_group_by_node_kind_and_unknown_field(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    run = await _run(api)
    await _attempt(api, run, metrics={"model_used": "fast", "latency_ms": 20})
    grouped = await api.client.get(
        f"/workspaces/{api.workspace_id}/run-compare",
        params={"group_by": "node_kind"},
    )
    assert grouped.status_code == 200
    assert grouped.json()["variants"][0]["label"] == "transform.alias_keys"
    refused = await api.client.get(
        f"/workspaces/{api.workspace_id}/run-compare",
        params={"group_by": "edge_weight"},
    )
    assert refused.status_code == 400


async def test_outsider_and_missing_workspace_look_the_same(api: SimpleNamespace) -> None:
    _as_user(api.app, "stranger")
    hidden = await api.client.get(f"/workspaces/{api.workspace_id}/run-compare")
    missing = await api.client.get("/workspaces/missing-workspace/run-compare")
    assert hidden.status_code == 404
    assert missing.status_code == 404


async def test_graph_filter_and_window_drop_other_runs(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    first = await _run(api, name="One")
    second = await _run(api, name="Two")
    kept = await _attempt(api, first, metrics={"model_used": "kept", "latency_ms": 10})
    await _attempt(api, second, metrics={"model_used": "other", "latency_ms": 10})
    filtered = await api.client.get(
        f"/workspaces/{api.workspace_id}/run-compare",
        params={"graph_id": first.graph.graph_id},
    )
    labels = [row["label"] for row in filtered.json()["variants"]]
    assert labels == ["kept"]

    stale = await _attempt(api, first, metrics={"model_used": "old", "latency_ms": 10})
    past = datetime.now(UTC) - timedelta(days=3)
    stored = api.container.run_store._attempts[stale.attempt_id]
    api.container.run_store._attempts[stale.attempt_id] = stored.model_copy(
        update={"created_at": past, "finished_at": past}
    )
    windowed = await api.client.get(
        f"/workspaces/{api.workspace_id}/run-compare",
        params={"graph_id": first.graph.graph_id, "window_seconds": 3600},
    )
    window_labels = [row["label"] for row in windowed.json()["variants"]]
    assert window_labels == ["kept"]
    assert kept.attempt_id != stale.attempt_id


async def test_failed_attempt_lowers_success_and_result_names_the_model(
    api: SimpleNamespace,
) -> None:
    _as_user(api.app, "member")
    run = await _run(api)
    await _attempt(
        api,
        run,
        status=AttemptStatus.FAILED,
        result={"model_used": "from-result"},
        metrics={"latency_ms": 30},
    )
    await _attempt(
        api,
        run,
        metrics={"model_used": "from-result", "latency_ms": 30},
    )
    body = (await api.client.get(f"/workspaces/{api.workspace_id}/run-compare")).json()
    row = next(item for item in body["variants"] if item["label"] == "from-result")
    assert row["count"] == 2
    assert row["succeeded"] == 1
    assert row["success_rate"] == 0.5


async def test_timestamp_and_payload_latency_count_as_measured(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    run = await _run(api)
    await _attempt(api, run, metrics={"model_used": "clocked"})
    await _attempt(
        api,
        run,
        result={"model_used": "payload", "latency_ms": 15},
    )
    node_run = await api.container.run_store.create_node_run(run.run_id, node_id="write")
    pending = await api.container.run_store.create_attempt(node_run.node_run_id)
    body = (await api.client.get(f"/workspaces/{api.workspace_id}/run-compare")).json()
    labels = {row["label"] for row in body["variants"]}
    assert labels == {"clocked", "payload"}
    assert all(row["latency_measured"] is True for row in body["variants"])
    assert pending.status is AttemptStatus.CREATED


async def test_node_id_group_and_unconfigured_run_store(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    run = await _run(api)
    await _attempt(api, run, metrics={"latency_ms": 12})
    grouped = await api.client.get(
        f"/workspaces/{api.workspace_id}/run-compare",
        params={"group_by": "node_id"},
    )
    assert grouped.json()["variants"][0]["label"] == "write"
    runs_api.configure_run_store(None)
    missing = await api.client.get(f"/workspaces/{api.workspace_id}/run-compare")
    assert missing.status_code == 503
    runs_api.configure_run_store(api.container.run_store)


async def test_logical_node_failure_is_not_a_success(api: SimpleNamespace) -> None:
    from maistro.graph.nodes.base import NodeResult

    _as_user(api.app, "member")
    run = await _run(api)
    await _attempt(
        api,
        run,
        result=NodeResult(
            success=False,
            status="failed",
            error_code="RuntimeError",
            latency_ms=12,
            output={"model_used": "logical"},
        ),
    )
    await _attempt(api, run, metrics={"model_used": "logical", "latency_ms": 12})
    body = (await api.client.get(f"/workspaces/{api.workspace_id}/run-compare")).json()
    row = next(item for item in body["variants"] if item["label"] == "logical")
    assert row["count"] == 2
    assert row["succeeded"] == 1
    assert row["success_rate"] == 0.5


async def test_model_used_under_node_output_groups_the_bucket(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    run = await _run(api)
    await _attempt(
        api,
        run,
        result={
            "success": True,
            "status": "completed",
            "latency_ms": 18,
            "output": {"summary": "ok", "model_used": "nested-model"},
        },
    )
    body = (await api.client.get(f"/workspaces/{api.workspace_id}/run-compare")).json()
    assert [row["label"] for row in body["variants"]] == ["nested-model"]


async def test_graph_filter_pages_past_newer_other_graphs(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(compare_api, "SCAN_LIMIT", 1)
    _as_user(api.app, "member")
    kept = await _run(api, name="Kept")
    await _attempt(api, kept, metrics={"model_used": "kept", "latency_ms": 10})
    newer = await _run(api, name="Other")
    await _attempt(api, newer, metrics={"model_used": "other", "latency_ms": 10})
    filtered = await api.client.get(
        f"/workspaces/{api.workspace_id}/run-compare",
        params={"graph_id": kept.graph.graph_id},
    )
    assert [row["label"] for row in filtered.json()["variants"]] == ["kept"]
