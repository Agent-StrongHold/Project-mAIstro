"""Workspace Goal reads stay on the canonical Goal store and never control Runs."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro.goals.authorization import ScopedGoalStore
from maistro.goals.model import GoalRevisionDraft
from maistro.goals.store import InMemoryGoalStore
from maistro.identity import Principal
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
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
    goals = InMemoryGoalStore()
    app = FastAPI()
    app.state.container = SimpleNamespace(
        goal_reader=ScopedGoalStore(goals, workspaces),
        goal_store=goals,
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
            goals=goals,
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


async def _goal(
    api: SimpleNamespace,
    workspace_id: str,
    project_id: str,
    *,
    desired_state: str,
    goal_id: str,
) -> None:
    await api.goals.create_goal(
        workspace_id=workspace_id,
        project_id=project_id,
        agent_id="agent-7",
        goal_id=goal_id,
        draft=GoalRevisionDraft(
            desired_state=desired_state,
            success_conditions=("review approved",),
            stop_conditions=("two failed verifications",),
            author="owner",
        ),
    )


def test_production_server_mounts_workspace_goal_reads() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/workspaces/{workspace_id}/goals" in paths
    assert "/workspaces/{workspace_id}/goals/{goal_id}" in paths
    assert "/v1/workspaces/{workspace_id}/goals" in paths


async def test_a_member_lists_and_opens_workspace_goals_without_run_controls(
    api: SimpleNamespace,
) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    other_id, other_project = await _workspace(api, "owner", "Beta")
    await _goal(
        api,
        workspace_id,
        project_id,
        desired_state="Ship the release notes",
        goal_id="goal-alpha",
    )
    await _goal(
        api,
        other_id,
        other_project,
        desired_state="A goal in another Workspace",
        goal_id="goal-beta",
    )
    _as_user(api.app, "member")

    listed = api.client.get(f"/workspaces/{workspace_id}/goals")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [item["goal_id"] for item in body] == ["goal-alpha"]
    assert body[0]["desired_state"] == "Ship the release notes"
    assert body[0]["status"] == "active"
    assert "run_id" not in body[0]
    assert "runs" not in body[0]

    opened = api.client.get(f"/workspaces/{workspace_id}/goals/goal-alpha")
    assert opened.status_code == 200, opened.text
    detail = opened.json()
    assert detail["goal_id"] == "goal-alpha"
    assert detail["project_id"] == project_id
    assert detail["success_conditions"] == ["review approved"]
    assert detail["stop_conditions"] == ["two failed verifications"]
    assert "run_id" not in detail

    stored = await api.goals.get_goal("goal-alpha")
    assert stored is not None
    assert stored.status == "active"


async def test_goal_reads_hide_foreign_missing_and_cross_workspace_ids(
    api: SimpleNamespace,
) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    other_id, other_project = await _workspace(api, "other", "Beta")
    await _goal(
        api,
        workspace_id,
        project_id,
        desired_state="Visible goal",
        goal_id="goal-alpha",
    )
    await _goal(
        api,
        other_id,
        other_project,
        desired_state="Foreign goal",
        goal_id="goal-beta",
    )

    _as_user(api.app, "stranger")
    hidden_list = api.client.get(f"/workspaces/{workspace_id}/goals")
    assert hidden_list.status_code == 404
    assert hidden_list.json()["detail"] == "Workspace not found"
    hidden_get = api.client.get(f"/workspaces/{workspace_id}/goals/goal-alpha")
    assert hidden_get.status_code == 404
    assert hidden_get.json()["detail"] == "Workspace not found"

    _as_user(api.app, "member")
    missing = api.client.get(f"/workspaces/{workspace_id}/goals/missing-goal")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Goal not found"
    crossed = api.client.get(f"/workspaces/{workspace_id}/goals/goal-beta")
    assert crossed.status_code == 404
    assert crossed.json()["detail"] == "Goal not found"
    assert crossed.json()["detail"] == missing.json()["detail"]


async def test_goal_reads_fail_closed_without_a_store_and_honor_pagination(
    api: SimpleNamespace,
) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    await _goal(
        api,
        workspace_id,
        project_id,
        desired_state="First goal",
        goal_id="goal-one",
    )
    await _goal(
        api,
        workspace_id,
        project_id,
        desired_state="Second goal",
        goal_id="goal-two",
    )
    _as_user(api.app, "member")

    page = api.client.get(f"/workspaces/{workspace_id}/goals", params={"limit": 1, "offset": 1})
    assert page.status_code == 200, page.text
    assert len(page.json()) == 1
    assert page.json()[0]["goal_id"] in {"goal-one", "goal-two"}

    api.app.state.container = SimpleNamespace()
    missing_store = api.client.get(f"/workspaces/{workspace_id}/goals")
    assert missing_store.status_code == 503
    assert missing_store.json()["detail"] == "No Goal store is configured"


async def test_goal_reads_follow_the_current_revision_and_hide_a_broken_chain(
    api: SimpleNamespace,
) -> None:
    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    await _goal(
        api,
        workspace_id,
        project_id,
        desired_state="First draft",
        goal_id="goal-revised",
    )
    await api.goals.append_revision(
        "goal-revised",
        GoalRevisionDraft(
            desired_state="Current draft",
            success_conditions=("review approved",),
            stop_conditions=("two failed verifications",),
            author="owner",
        ),
        expected_revision=1,
    )
    _as_user(api.app, "member")
    opened = api.client.get(f"/workspaces/{workspace_id}/goals/goal-revised")
    assert opened.status_code == 200, opened.text
    assert opened.json()["desired_state"] == "Current draft"
    assert opened.json()["current_revision"] == 2

    class _BrokenChain:
        def __init__(self, inner: ScopedGoalStore) -> None:
            self._inner = inner

        async def list_goals(self, *args: object, **kwargs: object) -> list[object]:
            return await self._inner.list_goals(*args, **kwargs)

        async def get_goal(self, goal_id: str, *, principal_id: str) -> object:
            return await self._inner.get_goal(goal_id, principal_id=principal_id)

        async def list_goal_revisions(self, goal_id: str, *, principal_id: str) -> list[object]:
            return []

    api.app.state.container = SimpleNamespace(
        goal_reader=_BrokenChain(api.app.state.container.goal_reader)
    )
    broken = api.client.get(f"/workspaces/{workspace_id}/goals/goal-revised")
    assert broken.status_code == 404
    assert broken.json()["detail"] == "Goal not found"


async def test_a_goal_list_refusal_after_membership_stays_workspace_not_found(
    api: SimpleNamespace,
) -> None:
    from maistro.goals.authorization import GoalNotVisible

    workspace_id, _project_id = await _workspace(api, "owner", "Alpha")

    class _RefusingReader:
        async def list_goals(self, *args: object, **kwargs: object) -> list[object]:
            raise GoalNotVisible

    _as_user(api.app, "member")
    api.app.state.container = SimpleNamespace(goal_reader=_RefusingReader())
    refused = api.client.get(f"/workspaces/{workspace_id}/goals")
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Workspace not found"


async def test_a_revision_refusal_after_the_goal_lookup_stays_goal_not_found(
    api: SimpleNamespace,
) -> None:
    from maistro.goals.authorization import GoalNotVisible

    workspace_id, project_id = await _workspace(api, "owner", "Alpha")
    await _goal(
        api,
        workspace_id,
        project_id,
        desired_state="Visible goal",
        goal_id="goal-alpha",
    )
    inner = api.app.state.container.goal_reader

    class _RevokedBeforeRevision:
        async def list_goals(self, *args: object, **kwargs: object) -> list[object]:
            return await inner.list_goals(*args, **kwargs)

        async def get_goal(self, goal_id: str, *, principal_id: str) -> object:
            return await inner.get_goal(goal_id, principal_id=principal_id)

        async def list_goal_revisions(self, goal_id: str, *, principal_id: str) -> list[object]:
            raise GoalNotVisible

    _as_user(api.app, "member")
    api.app.state.container = SimpleNamespace(goal_reader=_RevokedBeforeRevision())
    listed = api.client.get(f"/workspaces/{workspace_id}/goals")
    assert listed.status_code == 404
    assert listed.json()["detail"] == "Goal not found"
    opened = api.client.get(f"/workspaces/{workspace_id}/goals/goal-alpha")
    assert opened.status_code == 404
    assert opened.json()["detail"] == "Goal not found"
