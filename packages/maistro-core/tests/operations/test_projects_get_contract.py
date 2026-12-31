"""projects.get enforces validation, authorization, and idempotency in process (#3378)."""

from __future__ import annotations

import pytest

from maistro.operations import OperationCall, execute_operation, reset_idempotency
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole


@pytest.fixture
def stores() -> tuple[InMemoryWorkspaceStore, InMemoryProjectScopeStore]:
    reset_idempotency()
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    return workspaces, projects


async def _project(
    workspaces: InMemoryWorkspaceStore, projects: InMemoryProjectScopeStore
) -> tuple[str, str]:
    workspace = await workspaces.create(creator_user_id="alice", name="Alpha")
    root = await projects.root_for_workspace(workspace.workspace_id)
    child = await projects.create(
        workspace_id=workspace.workspace_id,
        parent_project_id=root.project_id,
        name="Delivery",
    )
    return workspace.workspace_id, child.project_id


async def test_member_reads_the_project(stores) -> None:
    workspaces, projects = stores
    workspace_id, project_id = await _project(workspaces, projects)
    result = await execute_operation(
        OperationCall(
            name="projects.get",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": project_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    assert result.status == 200
    assert result.body["project_id"] == project_id
    assert result.body["name"] == "Delivery"


async def test_outsider_and_blank_principal_are_refused(stores) -> None:
    workspaces, projects = stores
    workspace_id, project_id = await _project(workspaces, projects)
    outsider = await execute_operation(
        OperationCall(
            name="projects.get",
            version="1",
            principal_id="mallory",
            payload={"workspace_id": workspace_id, "project_id": project_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    blank = await execute_operation(
        OperationCall(
            name="projects.get",
            version="1",
            principal_id="",
            payload={"workspace_id": workspace_id, "project_id": project_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    assert outsider.status == 404
    assert outsider.body == {"detail": "Workspace not found"}
    assert blank.status == 401


async def test_blank_id_unknown_version_and_idempotency_conflict(stores) -> None:
    workspaces, projects = stores
    workspace_id, project_id = await _project(workspaces, projects)
    blank = await execute_operation(
        OperationCall(
            name="projects.get",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": " "},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    unknown = await execute_operation(
        OperationCall(
            name="projects.get",
            version="2",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": project_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    first = OperationCall(
        name="projects.get",
        version="1",
        principal_id="alice",
        payload={"workspace_id": workspace_id, "project_id": project_id},
        idempotency_key="read",
    )
    accepted = await execute_operation(first, workspace_store=workspaces, project_store=projects)
    replay = await execute_operation(first, workspace_store=workspaces, project_store=projects)
    conflict = await execute_operation(
        OperationCall(
            name="projects.get",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": "other"},
            idempotency_key="read",
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    assert blank.status == 422
    assert unknown.status == 422
    assert accepted.status == 200
    assert replay.body == accepted.body
    assert conflict.status == 409


async def test_missing_and_foreign_workspace_projects_are_hidden(stores) -> None:
    workspaces, projects = stores
    workspace_id, _project_id = await _project(workspaces, projects)
    other = await workspaces.create(creator_user_id="bob", name="Beta")
    foreign = await projects.root_for_workspace(other.workspace_id)
    missing = await execute_operation(
        OperationCall(
            name="projects.get",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": "missing"},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    crossed = await execute_operation(
        OperationCall(
            name="projects.get",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": foreign.project_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    assert missing.status == 404
    assert missing.body == {"detail": "Project not found"}
    assert crossed.status == 404
    assert crossed.body == {"detail": "Project not found"}


async def test_idempotent_replay_rechecks_membership(stores) -> None:
    workspaces, projects = stores
    workspace_id, project_id = await _project(workspaces, projects)
    await workspaces.set_membership(workspace_id, user_id="bob", role=WorkspaceRole.CONTRIBUTOR)
    call = OperationCall(
        name="projects.get",
        version="1",
        principal_id="bob",
        payload={"workspace_id": workspace_id, "project_id": project_id},
        idempotency_key="bob-read",
    )
    accepted = await execute_operation(call, workspace_store=workspaces, project_store=projects)
    await workspaces.remove_membership(workspace_id, user_id="bob")
    replay = await execute_operation(call, workspace_store=workspaces, project_store=projects)
    assert accepted.status == 200
    assert replay.status == 404
    assert replay.body == {"detail": "Workspace not found"}


async def test_idempotency_records_stay_bounded(stores, monkeypatch: pytest.MonkeyPatch) -> None:
    from maistro.operations import contract

    monkeypatch.setattr(contract, "IDEMPOTENCY_LIMIT", 2)
    workspaces, projects = stores
    workspace_id, project_id = await _project(workspaces, projects)
    for index in range(3):
        result = await execute_operation(
            OperationCall(
                name="projects.get",
                version="1",
                principal_id="alice",
                payload={"workspace_id": workspace_id, "project_id": project_id},
                idempotency_key=f"key-{index}",
            ),
            workspace_store=workspaces,
            project_store=projects,
        )
        assert result.status == 200
    conflict = await execute_operation(
        OperationCall(
            name="projects.get",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": "other"},
            idempotency_key="key-0",
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    assert conflict.status == 404
    assert len(contract._idempotency) <= 2
