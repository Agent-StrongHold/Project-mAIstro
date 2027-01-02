"""Workspace node metrics are a read of canonical Attempt records."""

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
from maistro.runs.model import Attempt, AttemptStatus
from maistro.types import AgentConfig
from maistro.workspaces import WorkspaceRole
from maistro_server.api import workspace_run_metrics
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


async def _run(
    api: SimpleNamespace, *, workspace_id: str | None = None, name: str = "Metrics"
) -> Any:
    workspace_id = workspace_id or api.workspace_id
    project = await api.container.project_scope_store.root_for_workspace(workspace_id)
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project.project_id,
        name=name,
        nodes=[Node(node_id="write", node_type="transform.alias_keys")],
    )
    return await api.container.run_store.create_run(graph, actor_principal_id="member")


async def _attempt(
    api: SimpleNamespace,
    run: Any,
    *,
    result: Any = None,
    metrics: dict[str, Any] | None = None,
    status: AttemptStatus = AttemptStatus.COMPLETED,
) -> Any:
    node_run = await api.container.run_store.create_node_run(run.run_id, node_id="write")
    attempt = await api.container.run_store.create_attempt(node_run.node_run_id)
    await api.container.run_store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)
    if status is AttemptStatus.RUNNING:
        return await api.container.run_store.get_attempt(attempt.attempt_id)
    return await api.container.run_store.transition_attempt(
        attempt.attempt_id,
        status,
        result=result,
        error="failed" if status is AttemptStatus.FAILED else None,
        metrics=metrics,
    )


def test_production_server_mounts_workspace_run_metrics() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/workspaces/{workspace_id}/run-metrics" in paths
    assert "/workspaces/{workspace_id}/run-metrics/observations" in paths
    assert "/workspaces/{workspace_id}/run-metrics/retention" in paths
    assert "/v1/workspaces/{workspace_id}/run-metrics" in paths


async def test_retention_describes_the_canonical_read(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    response = await api.client.get(f"/workspaces/{api.workspace_id}/run-metrics/retention")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "canonical Attempt records"
    assert body["unmeasured"] == "absent, never coerced to zero"
    assert body["scan_limit"] == 100


async def test_an_empty_window_reports_unmeasured_aggregates(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    response = await api.client.get(f"/workspaces/{api.workspace_id}/run-metrics")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 0
    assert body["latency_ms_p50"] is None
    assert body["tokens_in_total"] is None
    assert body["cost_usd_total"] is None


async def test_measured_attempts_aggregate_without_inventing_zeros(api: SimpleNamespace) -> None:
    run = await _run(api)
    await _attempt(
        api,
        run,
        result={"latency_ms": 40, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0},
        metrics={
            "latency_ms": 40,
            "tokens_in": 12,
            "tokens_out": 8,
            "cost_usd": 0.25,
            "model": "m",
        },
    )
    await _attempt(api, run, result={"ok": True, "latency_ms": True})
    await _attempt(
        api,
        run,
        result={
            "model_used": "payload-model",
            "tokens_in": 4,
            "tokens_out": 2,
            "cost_usd": 0.1,
            "latency_ms": 15,
        },
    )
    _as_user(api.app, "member")

    aggregate = await api.client.get(f"/workspaces/{api.workspace_id}/run-metrics")
    assert aggregate.status_code == 200, aggregate.text
    body = aggregate.json()
    assert body["count"] == 3
    assert body["succeeded"] == 3
    assert body["latency_ms_measured"] == 3
    assert body["tokens_measured"] == 2
    assert body["tokens_in_total"] == 16
    assert body["cost_usd_total"] == 0.35

    observations = await api.client.get(f"/workspaces/{api.workspace_id}/run-metrics/observations")
    rows = observations.json()
    measured = next(row for row in rows if row["tokens_in"] == 12)
    unmeasured = next(row for row in rows if row["tokens_in"] is None)
    assert measured["cost_usd"] == 0.25
    assert unmeasured["tokens_out"] is None
    assert unmeasured["cost_usd"] is None
    assert unmeasured["latency_ms"] is not None


async def test_filters_and_a_foreign_workspace_stay_apart(api: SimpleNamespace) -> None:
    run = await _run(api)
    await _attempt(api, run, metrics={"latency_ms": 10})
    other = await _run(api, workspace_id=api.other_id, name="Other")
    await _attempt(api, other, metrics={"latency_ms": 99})
    _as_user(api.app, "member")

    matched = await api.client.get(
        f"/workspaces/{api.workspace_id}/run-metrics",
        params={
            "node_kind": "transform.alias_keys",
            "node_id": "write",
            "dag_id": run.graph.graph_id,
        },
    )
    assert matched.json()["count"] == 1
    missed = await api.client.get(
        f"/workspaces/{api.workspace_id}/run-metrics",
        params={"node_kind": "other.kind"},
    )
    assert missed.json()["count"] == 0
    project = await api.container.project_scope_store.root_for_workspace(api.workspace_id)
    by_project = await api.client.get(
        f"/workspaces/{api.workspace_id}/run-metrics",
        params={"project_id": project.project_id},
    )
    assert by_project.json()["count"] == 1
    foreign = await api.client.get(
        f"/workspaces/{api.workspace_id}/run-metrics",
        params={"project_id": "missing-project"},
    )
    assert foreign.json()["count"] == 0


async def test_a_stranger_cannot_read_metrics(api: SimpleNamespace) -> None:
    _as_user(api.app, "stranger")
    for path in ("", "/observations", "/retention"):
        response = await api.client.get(f"/workspaces/{api.workspace_id}/run-metrics{path}")
        assert response.status_code == 404
        assert response.json()["detail"] == "Workspace not found"


async def test_a_running_attempt_is_not_an_observation(api: SimpleNamespace) -> None:
    run = await _run(api)
    await _attempt(api, run, status=AttemptStatus.RUNNING)
    _as_user(api.app, "member")
    response = await api.client.get(f"/workspaces/{api.workspace_id}/run-metrics")
    assert response.json()["count"] == 0


async def test_a_failed_attempt_counts_as_failed(api: SimpleNamespace) -> None:
    run = await _run(api)
    await _attempt(api, run, status=AttemptStatus.FAILED, metrics={"latency_ms": 5})
    _as_user(api.app, "member")
    body = (await api.client.get(f"/workspaces/{api.workspace_id}/run-metrics")).json()
    assert body["failed"] == 1
    assert body["succeeded"] == 0


async def test_observations_honor_the_limit(api: SimpleNamespace) -> None:
    older = await _run(api, name="Older")
    await _attempt(api, older, metrics={"latency_ms": 1})
    newer = await _run(api, name="Newer")
    await _attempt(api, newer, metrics={"latency_ms": 2})
    _as_user(api.app, "member")
    rows = (
        await api.client.get(
            f"/workspaces/{api.workspace_id}/run-metrics/observations",
            params={"limit": 1},
        )
    ).json()
    assert len(rows) == 1
    assert rows[0]["run_id"] == newer.run_id


async def test_missing_runtime_stores_are_unavailable(api: SimpleNamespace) -> None:
    _as_user(api.app, "member")
    api.app.state.container = None
    missing = await api.client.get(f"/workspaces/{api.workspace_id}/run-metrics")
    assert missing.status_code == 503
    api.app.state.container = SimpleNamespace(run_store=None)
    no_runs = await api.client.get(f"/workspaces/{api.workspace_id}/run-metrics/observations")
    assert no_runs.status_code == 503
    workspace_api.configure_workspace_store(None)
    no_workspace = await api.client.get(f"/workspaces/{api.workspace_id}/run-metrics/retention")
    assert no_workspace.status_code == 503


def test_helpers_leave_unmeasured_fields_absent() -> None:
    class Dump:
        def model_dump(self) -> list[str]:
            return ["nope"]

    attempt = Attempt(node_run_id="n", ordinal=1, result=Dump(), metrics={"tokens_in": True})
    assert workspace_run_metrics._payload(attempt) == {}
    attempt = attempt.model_copy(update={"metrics": "bad"})  # type: ignore[arg-type]
    assert workspace_run_metrics._metrics(attempt) == {}
    assert workspace_run_metrics._optional_int({"tokens_in": True}, "tokens_in") is None
    assert workspace_run_metrics._optional_float({"cost_usd": True}, "cost_usd") is None
    assert workspace_run_metrics._percentile([], 50) is None
    assert workspace_run_metrics._percentile([7], 50) == 7
    assert workspace_run_metrics._percentile([10, 20, 30], 50) == 20
    assert workspace_run_metrics._window(1) == 60
    assert workspace_run_metrics._window(10**9) == workspace_run_metrics.MAX_WINDOW_SECONDS


def test_latency_falls_back_to_attempt_timestamps() -> None:
    started = datetime.now(UTC) - timedelta(milliseconds=25)
    finished = datetime.now(UTC)
    attempt = Attempt(
        node_run_id="n",
        ordinal=1,
        status=AttemptStatus.COMPLETED,
        started_at=started,
        finished_at=finished,
        result={"ok": True},
    )
    latency = workspace_run_metrics._latency_ms(attempt, {"ok": True}, {})
    assert latency is not None
    assert latency >= 0
    bare = Attempt(node_run_id="n", ordinal=1, result=None)
    assert workspace_run_metrics._latency_ms(bare, {}, {}) is None
    recorded = workspace_run_metrics._latency_ms(bare, {"latency_ms": 9}, {})
    assert recorded == 9


def test_window_matching_accepts_a_naive_timestamp() -> None:
    row = {
        "_recorded": datetime.now().replace(tzinfo=None),
        "node_kind": "k",
        "node_id": "n",
        "project_id": "p",
        "dag_id": "d",
    }
    assert workspace_run_metrics._matches(
        row,
        node_kind="",
        node_id="",
        project_id="",
        dag_id="",
        cutoff=datetime.now(UTC) - timedelta(hours=1),
    )
    old = dict(row)
    old["_recorded"] = datetime.now(UTC) - timedelta(days=2)
    assert not workspace_run_metrics._matches(
        old,
        node_kind="",
        node_id="",
        project_id="",
        dag_id="",
        cutoff=datetime.now(UTC) - timedelta(hours=1),
    )
    assert not workspace_run_metrics._matches(
        row,
        node_kind="other",
        node_id="",
        project_id="",
        dag_id="",
        cutoff=datetime.now(UTC) - timedelta(hours=1),
    )
    assert not workspace_run_metrics._matches(
        row,
        node_kind="",
        node_id="other",
        project_id="",
        dag_id="",
        cutoff=datetime.now(UTC) - timedelta(hours=1),
    )
    assert not workspace_run_metrics._matches(
        row,
        node_kind="",
        node_id="",
        project_id="",
        dag_id="other",
        cutoff=datetime.now(UTC) - timedelta(hours=1),
    )


def test_model_and_payload_tokens_need_a_model() -> None:
    assert workspace_run_metrics._model_used({"model_used": "  gpt "}, {}) == "gpt"
    assert workspace_run_metrics._model_used({}, {"model": "local"}) == "local"
    assert workspace_run_metrics._model_used({"model_used": "  "}, {}) == ""
    assert (
        workspace_run_metrics._optional_int({"input_tokens": 3}, "tokens_in", "input_tokens") == 3
    )
    assert workspace_run_metrics._optional_float({"cost": 1}, "cost_usd", "cost") == 1.0
    assert (
        workspace_run_metrics._node_kind(
            SimpleNamespace(graph=SimpleNamespace(materialize=lambda: SimpleNamespace(nodes=[]))),
            "missing",
        )
        == ""
    )


async def test_llm_tokens_read_from_the_node_output_envelope(api: SimpleNamespace) -> None:
    """A persisted NodeResult envelope keeps measured usage inside ``output``."""
    run = await _run(api)
    await _attempt(
        api,
        run,
        result={
            "success": True,
            "status": "completed",
            "latency_ms": 120,
            "output": {
                "summary": "ok",
                "model_used": "wrapped-model",
                "tokens_in": 30,
                "tokens_out": 20,
            },
        },
    )
    await _attempt(
        api,
        run,
        result={
            "success": True,
            "status": "completed",
            "latency_ms": 90,
            "output": {"summary": "unmeasured", "model_used": "wrapped-model"},
        },
    )
    _as_user(api.app, "member")

    aggregate = await api.client.get(f"/workspaces/{api.workspace_id}/run-metrics")
    assert aggregate.status_code == 200, aggregate.text
    body = aggregate.json()
    assert body["count"] == 2
    assert body["tokens_measured"] == 1
    assert body["tokens_in_total"] == 30
    assert body["tokens_out_total"] == 20

    observations = await api.client.get(f"/workspaces/{api.workspace_id}/run-metrics/observations")
    rows = observations.json()
    measured = next(row for row in rows if row["tokens_in"] == 30)
    assert measured["model_used"] == "wrapped-model"
    unmeasured = next(row for row in rows if row["tokens_in"] is None)
    assert unmeasured["tokens_out"] is None
    assert unmeasured["cost_usd"] is None


def test_evidence_unwraps_node_output_without_default_zeros() -> None:
    evidence = workspace_run_metrics._evidence(
        {"success": True, "output": {"model_used": "m", "tokens_in": 0, "tokens_out": 7}}
    )
    assert evidence["model_used"] == "m"
    assert evidence["tokens_out"] == 7
    assert "tokens_in" not in evidence
