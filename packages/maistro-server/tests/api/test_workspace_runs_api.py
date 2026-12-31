"""Workspace Run inspection stays on the canonical Run store and never starts work."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro.graph.definitions import Graph, Node
from maistro.graph.durable_runs import CanonicalDurableRunStore, InMemoryGraphContinuationStore
from maistro.graph.durable_runs.time_travel import StateHistoryIntegrityError
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import GraphExecutionState
from maistro.identity import Principal
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.chat_execution import ATTEMPT_AGENT_KEY, CHAT_EXECUTOR_ID
from maistro.runs.fence import FenceDecision, FenceDecisionKind, FenceRedirectTarget
from maistro.runs.lineage import RunEvidenceBundle
from maistro.runs.model import Attempt, EvalMethod, RunEvalScore
from maistro.runs.scoped_reads import RunNotVisible, ScopedRunReader
from maistro.runs.store import InMemoryRunStore, RunNotFound
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro_server.api import workspace_runs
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
    runs = InMemoryRunStore(project_store=projects, workspace_store=workspaces)
    graph_runs = CanonicalDurableRunStore(runs, InMemoryGraphContinuationStore())
    app = FastAPI()
    app.state.container = SimpleNamespace(
        run_reader=ScopedRunReader(runs, workspaces, projects),
        run_store=runs,
        graph_run_store=graph_runs,
    )
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(workspaces)
    client = TestClient(app)
    try:
        yield SimpleNamespace(
            app=app,
            client=client,
            workspaces=workspaces,
            projects=projects,
            runs=runs,
            graph_runs=graph_runs,
        )
    finally:
        client.close()
        app.dependency_overrides.clear()
        workspace_api.configure_workspace_store(None)


async def _workspace(api: SimpleNamespace, owner: str, name: str) -> tuple[str, str]:
    workspace = await api.workspaces.create(creator_user_id=owner, name=name)
    await api.workspaces.set_membership(
        workspace.workspace_id, user_id="member", role=WorkspaceRole.MEMBER
    )
    root = await api.projects.root_for_workspace(workspace.workspace_id)
    return workspace.workspace_id, root.project_id


async def _run(
    api: SimpleNamespace,
    workspace_id: str,
    project_id: str,
    *,
    name: str,
    node_id: str = "start",
) -> str:
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name=name,
        nodes=[Node(node_id=node_id, node_type="passthrough")],
    )
    run = await api.runs.create_run(graph, actor_principal_id="owner")
    return run.run_id


def test_production_server_mounts_workspace_run_inspection() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/workspaces/{workspace_id}/runs" in paths
    assert "/workspaces/{workspace_id}/runs/{run_id}" in paths
    assert "/workspaces/{workspace_id}/runs/{run_id}/node-runs" in paths
    assert "/workspaces/{workspace_id}/runs/retention" in paths
    assert "/workspaces/{workspace_id}/runs/{run_id}/events" in paths
    assert "/workspaces/{workspace_id}/runs/{run_id}/evidence" in paths
    assert "/workspaces/{workspace_id}/runs/{run_id}/time-travel" in paths
    assert "/workspaces/{workspace_id}/runs/{run_id}/time-travel/{sequence}" in paths
    assert "/workspaces/{workspace_id}/runs/{run_id}/time-travel/{sequence}/fork" in paths
    assert "/v1/workspaces/{workspace_id}/runs" in paths


async def test_a_member_lists_and_opens_workspace_runs_without_starting_work(
    api: SimpleNamespace,
) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    other_id, other_project = await _workspace(api, "owner", "Beta")
    first = await _run(api, workspace_id, project_id, name="First")
    await _run(api, other_id, other_project, name="Other")
    _as_user(api.app, "member")

    listed = api.client.get(f"/workspaces/{workspace_id}/runs")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [item["run_id"] for item in body] == [first]
    assert body[0]["workspace_id"] == workspace_id
    assert body[0]["status"] == "created"
    assert "cancel" not in body[0]
    assert "retry" not in body[0]

    opened = api.client.get(f"/workspaces/{workspace_id}/runs/{first}")
    assert opened.status_code == 200, opened.text
    detail = opened.json()
    assert detail["run_id"] == first
    assert detail["project_id"] == project_id
    assert detail["graph_id"]
    assert "cancel" not in detail


async def test_a_stranger_cannot_list_or_open_workspace_runs(api: SimpleNamespace) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _run(api, workspace_id, project_id, name="Hidden")
    _as_user(api.app, "stranger")

    listed = api.client.get(f"/workspaces/{workspace_id}/runs")
    assert listed.status_code == 404
    assert listed.json()["detail"] == "Workspace not found"

    opened = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}")
    assert opened.status_code == 404
    assert opened.json()["detail"] == "Workspace not found"


async def test_a_missing_or_foreign_run_is_run_not_found(api: SimpleNamespace) -> None:
    workspace_id, _project_id = await _workspace(api, "owner", "Alpha")
    other_id, other_project = await _workspace(api, "owner", "Beta")
    foreign = await _run(api, other_id, other_project, name="Foreign")
    _as_user(api.app, "member")

    missing = api.client.get(f"/workspaces/{workspace_id}/runs/missing-run")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Run not found"

    crossed = api.client.get(f"/workspaces/{workspace_id}/runs/{foreign}")
    assert crossed.status_code == 404
    assert crossed.json()["detail"] == "Run not found"


async def test_run_list_pages_and_a_missing_reader_is_unavailable(api: SimpleNamespace) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    older = await _run(api, workspace_id, project_id, name="Older")
    newer = await _run(api, workspace_id, project_id, name="Newer")
    _as_user(api.app, "member")

    page = api.client.get(f"/workspaces/{workspace_id}/runs", params={"limit": 1, "offset": 0})
    assert page.status_code == 200, page.text
    assert [item["run_id"] for item in page.json()] == [newer]

    rest = api.client.get(f"/workspaces/{workspace_id}/runs", params={"limit": 1, "offset": 1})
    assert rest.status_code == 200, rest.text
    assert [item["run_id"] for item in rest.json()] == [older]

    api.app.state.container.run_reader = None
    missing = api.client.get(f"/workspaces/{workspace_id}/runs")
    assert missing.status_code == 503
    assert missing.json()["detail"] == "No Run store is configured"


async def test_a_member_reads_node_runs_for_a_visible_run(api: SimpleNamespace) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _run(api, workspace_id, project_id, name="Nodes", node_id="start")
    node_run = await api.runs.create_node_run(run_id, node_id="start")
    _as_user(api.app, "member")

    listed = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/node-runs")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [item["node_run_id"] for item in body] == [node_run.node_run_id]
    assert body[0]["node_id"] == "start"
    assert body[0]["status"] == "created"
    assert "result" not in body[0]
    assert "error" not in body[0]


async def test_node_runs_of_a_foreign_run_stay_run_not_found(api: SimpleNamespace) -> None:
    workspace_id, _project_id = await _workspace(api, "owner", "Alpha")
    other_id, other_project = await _workspace(api, "owner", "Beta")
    foreign = await _run(api, other_id, other_project, name="Foreign")
    _as_user(api.app, "member")

    listed = api.client.get(f"/workspaces/{workspace_id}/runs/{foreign}/node-runs")
    assert listed.status_code == 404
    assert listed.json()["detail"] == "Run not found"


async def test_a_missing_container_leaves_run_inspection_unavailable(api: SimpleNamespace) -> None:
    workspace_id, _project_id = await _workspace(api, "owner", "Alpha")
    _as_user(api.app, "member")
    del api.app.state.container
    missing = api.client.get(f"/workspaces/{workspace_id}/runs")
    assert missing.status_code == 503
    assert missing.json()["detail"] == "No Run store is configured"


async def test_a_run_list_refusal_after_membership_stays_workspace_not_found(
    api: SimpleNamespace,
) -> None:
    workspace_id, _project_id = await _workspace(api, "owner", "Alpha")

    class _RefusingReader:
        async def list_recent_runs(self, *args: object, **kwargs: object) -> list[object]:
            raise RunNotVisible

    _as_user(api.app, "member")
    api.app.state.container = SimpleNamespace(run_reader=_RefusingReader())
    refused = api.client.get(f"/workspaces/{workspace_id}/runs")
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Workspace not found"


async def test_a_node_run_refusal_after_the_run_lookup_stays_run_not_found(
    api: SimpleNamespace,
) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _run(api, workspace_id, project_id, name="Nodes")
    inner = api.app.state.container.run_reader

    class _RevokedBeforeNodeRuns:
        async def get_run(self, run_id: str, *, principal_id: str) -> object:
            return await inner.get_run(run_id, principal_id=principal_id)

        async def list_node_runs(self, run_id: str, *, principal_id: str) -> list[object]:
            raise RunNotVisible

    _as_user(api.app, "member")
    api.app.state.container = SimpleNamespace(run_reader=_RevokedBeforeNodeRuns())
    listed = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/node-runs")
    assert listed.status_code == 404
    assert listed.json()["detail"] == "Run not found"


async def test_an_attempt_refusal_after_the_node_run_list_stays_run_not_found(
    api: SimpleNamespace,
) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _run(api, workspace_id, project_id, name="Nodes")
    await api.runs.create_node_run(run_id, node_id="start")
    inner = api.app.state.container.run_reader

    class _RevokedBeforeAttempts:
        async def get_run(self, run_id: str, *, principal_id: str) -> object:
            return await inner.get_run(run_id, principal_id=principal_id)

        async def list_node_runs(self, run_id: str, *, principal_id: str) -> list[object]:
            return await inner.list_node_runs(run_id, principal_id=principal_id)

        async def list_attempts(
            self, run_id: str, node_run_id: str, *, principal_id: str
        ) -> list[object]:
            raise RunNotVisible

    _as_user(api.app, "member")
    api.app.state.container = SimpleNamespace(run_reader=_RevokedBeforeAttempts())
    listed = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/node-runs")
    assert listed.status_code == 404
    assert listed.json()["detail"] == "Run not found"


async def test_a_chat_attempt_names_the_dispatched_agent(api: SimpleNamespace) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _run(api, workspace_id, project_id, name="Chat")
    node_run = await api.runs.create_node_run(run_id, node_id="start")
    inner = api.app.state.container.run_reader

    class _ChatAttempt:
        async def get_run(self, run_id: str, *, principal_id: str) -> object:
            return await inner.get_run(run_id, principal_id=principal_id)

        async def list_node_runs(self, run_id: str, *, principal_id: str) -> list[object]:
            return await inner.list_node_runs(run_id, principal_id=principal_id)

        async def list_attempts(
            self, run_id: str, node_run_id: str, *, principal_id: str
        ) -> list[Attempt]:
            return [
                Attempt(
                    node_run_id=node_run.node_run_id,
                    ordinal=1,
                    executor_id=CHAT_EXECUTOR_ID,
                    result={ATTEMPT_AGENT_KEY: "writer"},
                )
            ]

    _as_user(api.app, "member")
    api.app.state.container = SimpleNamespace(run_reader=_ChatAttempt())
    listed = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/node-runs")
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["attempts"][0]["agent"] == "writer"
    assert "result" not in listed.json()[0]["attempts"][0]


async def _durable_run(
    api: SimpleNamespace,
    workspace_id: str,
    project_id: str,
    *,
    name: str,
    blackboard: dict[str, object] | None = None,
) -> str:
    run_id = await _run(api, workspace_id, project_id, name=name)
    run = await api.runs.get_run(run_id)
    assert run is not None
    await api.graph_runs.create(
        DurableRunRecord(
            run=run,
            graph_state=GraphExecutionState(
                run_id=run_id,
                active_node_ids=("start",),
                blackboard_snapshot=blackboard or {},
            ),
        )
    )
    return run_id


async def test_retention_is_not_read_as_a_run_id(api: SimpleNamespace) -> None:
    workspace_id, _project_id = await _workspace(api, "owner", "Alpha")
    _as_user(api.app, "member")

    bounds = api.client.get(f"/workspaces/{workspace_id}/runs/retention")
    assert bounds.status_code == 200, bounds.text
    body = bounds.json()
    assert body["durable"] is False
    assert body["survives_restart"] is False
    assert body["list_limit"] == 100
    assert body["chat_retention_seconds"] == 7 * 24 * 60 * 60
    assert body["undated_runs_kept"] is True
    assert body["in_memory_run_limit"] == 10_000


async def test_a_durable_store_reports_that_runs_survive_restart(api: SimpleNamespace) -> None:
    workspace_id, _project_id = await _workspace(api, "owner", "Alpha")
    api.app.state.container.run_reader.run_store = object()
    _as_user(api.app, "member")
    bounds = api.client.get(f"/workspaces/{workspace_id}/runs/retention")
    assert bounds.status_code == 200, bounds.text
    assert bounds.json()["durable"] is True
    assert bounds.json()["survives_restart"] is True
    assert bounds.json()["in_memory_run_limit"] is None


async def test_retention_without_a_run_store_is_unavailable(api: SimpleNamespace) -> None:
    workspace_id, _project_id = await _workspace(api, "owner", "Alpha")
    api.app.state.container.run_reader = SimpleNamespace()
    _as_user(api.app, "member")
    missing = api.client.get(f"/workspaces/{workspace_id}/runs/retention")
    assert missing.status_code == 503
    assert missing.json()["detail"] == "No Run store is configured"


async def test_a_stranger_cannot_read_retention(api: SimpleNamespace) -> None:
    workspace_id, _project_id = await _workspace(api, "owner", "Alpha")
    _as_user(api.app, "stranger")
    refused = api.client.get(f"/workspaces/{workspace_id}/runs/retention")
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Workspace not found"


async def test_a_member_reads_evidence_without_inventing_cost(api: SimpleNamespace) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _run(api, workspace_id, project_id, name="Evidence")
    _as_user(api.app, "member")

    evidence = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/evidence")
    assert evidence.status_code == 200, evidence.text
    body = evidence.json()
    assert body["run_id"] == run_id
    assert body["workspace_id"] == workspace_id
    assert body["total_cost_usd"] == "UNKNOWN"
    assert body["attempt_count"] == 0


async def test_evidence_of_a_foreign_run_stays_run_not_found(api: SimpleNamespace) -> None:
    workspace_id, _project_id = await _workspace(api, "owner", "Alpha")
    other_id, other_project = await _workspace(api, "owner", "Beta")
    foreign = await _run(api, other_id, other_project, name="Foreign")
    _as_user(api.app, "member")
    refused = api.client.get(f"/workspaces/{workspace_id}/runs/{foreign}/evidence")
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Run not found"


async def test_events_and_time_travel_read_the_durable_timeline(api: SimpleNamespace) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _durable_run(
        api,
        workspace_id,
        project_id,
        name="History",
        blackboard={
            "artifact::pic": {"artifact_id": "pic-1"},
            "artifact::note": "plain",
            "other": "ignored",
        },
    )
    bare = await _run(api, workspace_id, project_id, name="Bare")
    _as_user(api.app, "member")

    events = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/events")
    assert events.status_code == 200, events.text
    assert events.json()["latest_sequence"] == 1
    assert events.json()["events"][0]["sequence"] == 1

    empty = api.client.get(f"/workspaces/{workspace_id}/runs/{bare}/events")
    assert empty.status_code == 200, empty.text
    assert empty.json()["events"] == []
    assert empty.json()["cause"] == "no durable Graph continuation recorded for this Run"

    bare_timeline = api.client.get(f"/workspaces/{workspace_id}/runs/{bare}/time-travel")
    assert bare_timeline.status_code == 200, bare_timeline.text
    assert bare_timeline.json()["sequences"] == []
    assert bare_timeline.json()["cause"] == "no durable Graph continuation recorded for this Run"

    timeline = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/time-travel")
    assert timeline.status_code == 200, timeline.text
    assert timeline.json()["latest_sequence"] == 1
    assert timeline.json()["fork"] is None

    inspected = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/time-travel/1")
    assert inspected.status_code == 200, inspected.text
    body = inspected.json()
    assert body["sequence"] == 1
    refs = {item["key"]: item for item in body["artifact_refs"]}
    assert refs["artifact::pic"]["artifact_id"] == "pic-1"
    assert refs["artifact::note"]["artifact_id"] is None
    assert refs["artifact::note"]["record"] == "plain"
    assert body["scores"] == []

    missing = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/time-travel/9")
    assert missing.status_code == 404
    assert "positions 1..1 exist" in missing.json()["detail"]

    absent = api.client.get(f"/workspaces/{workspace_id}/runs/{bare}/time-travel/1")
    assert absent.status_code == 404
    assert absent.json()["detail"] == "no durable Graph timeline for run"


async def test_time_travel_projects_scores_recorded_by_that_epoch(api: SimpleNamespace) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _run(api, workspace_id, project_id, name="Scored")
    node_run = await api.runs.create_node_run(run_id, node_id="start")
    attempt = await api.runs.create_attempt(node_run.node_run_id)
    await api.runs.record_eval_score(
        RunEvalScore(
            run_id=run_id,
            node_run_id=node_run.node_run_id,
            attempt_id=attempt.attempt_id,
            goal_id="goal-1",
            goal_revision=1,
            rubric_id="rubric-1",
            rubric_revision=1,
            dimension_id="quality",
            raw_score=0.8,
            passed=True,
            method=EvalMethod.DETERMINISTIC,
        )
    )
    run = await api.runs.get_run(run_id)
    assert run is not None
    await api.graph_runs.create(
        DurableRunRecord(
            run=run,
            graph_state=GraphExecutionState(run_id=run_id, active_node_ids=("start",)),
        )
    )
    _as_user(api.app, "member")
    inspected = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/time-travel/1")
    assert inspected.status_code == 200, inspected.text
    body = inspected.json()
    assert body["scores"][0]["dimension_id"] == "quality"
    assert body["eval_identity"]["goal_id"] == "goal-1"


async def test_a_missing_graph_store_leaves_history_unavailable(api: SimpleNamespace) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _run(api, workspace_id, project_id, name="History")
    api.app.state.container.graph_run_store = None
    _as_user(api.app, "member")
    missing = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/events")
    assert missing.status_code == 503
    assert missing.json()["detail"] == "No durable Graph store is configured"


async def test_tampered_history_fails_closed(api: SimpleNamespace) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _durable_run(api, workspace_id, project_id, name="Tampered")

    async def _refuse(run_id: str, sequence: int) -> object:
        raise StateHistoryIntegrityError("timeline hash mismatch")

    api.app.state.container.graph_run_store.load_state = _refuse
    _as_user(api.app, "member")
    refused = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/time-travel/1")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "timeline hash mismatch"


async def test_the_owner_forks_a_sequence_and_a_member_cannot(api: SimpleNamespace) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _durable_run(api, workspace_id, project_id, name="Fork")
    source = await api.runs.get_run(run_id)
    assert source is not None

    _as_user(api.app, "member")
    refused = api.client.post(
        f"/workspaces/{workspace_id}/runs/{run_id}/time-travel/1/fork",
        json={"reason": "try a different branch"},
    )
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Run not found"

    _as_user(api.app, "owner")
    blank = api.client.post(
        f"/workspaces/{workspace_id}/runs/{run_id}/time-travel/1/fork",
        json={"reason": "   "},
    )
    assert blank.status_code == 422

    forked = api.client.post(
        f"/workspaces/{workspace_id}/runs/{run_id}/time-travel/1/fork",
        json={"reason": "try a different branch"},
    )
    assert forked.status_code == 200, forked.text
    body = forked.json()
    assert body["parent_run_id"] == run_id
    assert body["status"] == "queued"
    assert body["reason"] == "try a different branch"
    assert body["child_run_id"] != run_id

    unchanged = await api.runs.get_run(run_id)
    assert unchanged is not None
    assert unchanged.status == source.status
    child = await api.runs.get_run(body["child_run_id"])
    assert child is not None
    assert child.parent_run_id == run_id

    child_timeline = api.client.get(
        f"/workspaces/{workspace_id}/runs/{body['child_run_id']}/time-travel"
    )
    assert child_timeline.status_code == 200, child_timeline.text
    assert child_timeline.json()["fork"]["parent_run_id"] == run_id


async def test_forking_a_run_without_history_is_not_found(api: SimpleNamespace) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _run(api, workspace_id, project_id, name="Bare")
    _as_user(api.app, "owner")
    refused = api.client.post(
        f"/workspaces/{workspace_id}/runs/{run_id}/time-travel/1/fork",
        json={"reason": "try a different branch"},
    )
    assert refused.status_code == 404
    assert refused.json()["detail"] == "no durable Graph timeline for run"


async def test_time_travel_projects_park_and_redirect_fence_decisions(
    api: SimpleNamespace,
) -> None:
    from datetime import UTC, datetime

    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _run(api, workspace_id, project_id, name="Fenced")
    run = await api.runs.get_run(run_id)
    assert run is not None
    decided = datetime.now(UTC)
    await api.graph_runs.create(
        DurableRunRecord(
            run=run,
            graph_state=GraphExecutionState(
                run_id=run_id,
                active_node_ids=("start",),
                metadata={
                    "fence_decisions": [
                        FenceDecision(
                            run_id=run_id,
                            node_id="start",
                            node_run_id="nr-1",
                            decision=FenceDecisionKind.PARK,
                            goal_id="goal-1",
                            goal_revision=1,
                            rubric_id="rubric-1",
                            rubric_revision=1,
                            decided_by="owner",
                            decided_at=decided,
                        ).model_dump(mode="json"),
                        FenceDecision(
                            run_id=run_id,
                            node_id="start",
                            node_run_id="nr-1",
                            decision=FenceDecisionKind.REDIRECT,
                            redirect_target=FenceRedirectTarget.GOAL,
                            goal_id="goal-1",
                            goal_revision=1,
                            rubric_id="rubric-1",
                            rubric_revision=1,
                            new_goal_revision=2,
                            new_rubric_revision=1,
                            new_brief_version=1,
                            decided_by="owner",
                            decided_at=decided,
                        ).model_dump(mode="json"),
                    ]
                },
            ),
        )
    )
    _as_user(api.app, "member")
    timeline = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/time-travel")
    assert timeline.status_code == 200, timeline.text
    decisions = timeline.json()["fence_decisions"]
    assert [item["decision"] for item in decisions] == ["park", "redirect"]
    assert decisions[0]["redirect_target"] is None
    assert decisions[1]["redirect_target"] == "goal"


async def test_evidence_refusals_stay_run_not_found(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    run_id = await _run(api, workspace_id, project_id, name="Evidence")
    _as_user(api.app, "member")

    async def _missing(store: object, run_id: str) -> object:
        raise RunNotFound(run_id)

    monkeypatch.setattr("maistro_server.api.workspace_runs.export_run_evidence_bundle", _missing)
    missing = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/evidence")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Run not found"

    async def _foreign(store: object, exported_id: str) -> RunEvidenceBundle:
        return RunEvidenceBundle(
            run_id=exported_id,
            workspace_id="other-workspace",
            project_id=project_id,
            status="created",
            graph_id="graph",
            graph_content_hash="hash",
            node_run_count=0,
            attempt_count=0,
            complete=True,
            missing=(),
            total_cost_usd="UNKNOWN",
            cost_records=(),
            verification_reports=(),
            attempt_retros=(),
            eval_scores=(),
            rubric_bindings=(),
            node_runs=(),
            summary_md="",
        )

    monkeypatch.setattr("maistro_server.api.workspace_runs.export_run_evidence_bundle", _foreign)
    crossed = api.client.get(f"/workspaces/{workspace_id}/runs/{run_id}/evidence")
    assert crossed.status_code == 404
    assert crossed.json()["detail"] == "Run not found"


def test_history_helpers_fail_closed_on_unreadable_shapes() -> None:
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    assert workspace_runs._container(request) is None
    assert workspace_runs._fork_fact("not-a-mapping") is None
    assert workspace_runs._artifact_refs("not-a-mapping") == []
    try:
        workspace_runs._history_error(RuntimeError("boom"))
    except RuntimeError as exc:
        assert str(exc) == "boom"
    else:
        raise AssertionError("unexpected history errors must stay unexpected")


async def test_inspection_reads_a_recorded_goal_binding(api: SimpleNamespace) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="Goal",
        nodes=[Node(node_id="start", node_type="passthrough")],
    )
    run = await api.runs.create_run(
        graph,
        actor_principal_id="owner",
        provenance={"goal_id": "goal-1", "goal_revision": "3"},
    )
    await api.graph_runs.create(
        DurableRunRecord(
            run=run,
            graph_state=GraphExecutionState(run_id=run.run_id, active_node_ids=("start",)),
        )
    )
    _as_user(api.app, "member")
    inspected = api.client.get(f"/workspaces/{workspace_id}/runs/{run.run_id}/time-travel/1")
    assert inspected.status_code == 200, inspected.text
    assert inspected.json()["goal_context"] == {"goal_id": "goal-1", "goal_revision": "3"}
