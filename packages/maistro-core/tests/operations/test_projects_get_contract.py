"""projects.get enforces validation, authorization, and idempotency in process (#3378)."""

from __future__ import annotations

import pytest

from maistro.operations import OperationCall, execute_operation, reset_idempotency
from maistro.projects.scope import ProjectNotFound, ProjectScopeDenied
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import (
    InMemoryWorkspaceStore,
    WorkspaceAuthorizationDenied,
    WorkspaceRole,
)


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


async def test_member_lists_children_and_reads_the_root(stores) -> None:
    workspaces, projects = stores
    workspace_id, child_id = await _project(workspaces, projects)
    root = await projects.root_for_workspace(workspace_id)
    children = await execute_operation(
        OperationCall(
            name="projects.children",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": root.project_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    found = await execute_operation(
        OperationCall(
            name="projects.root",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    assert children.status == 200
    assert [item["project_id"] for item in children.body["children"]] == [child_id]
    assert found.status == 200
    assert found.body["project_id"] == root.project_id


async def test_root_and_children_hide_a_foreign_workspace(stores) -> None:
    workspaces, projects = stores
    workspace_id, _child_id = await _project(workspaces, projects)
    root = await projects.root_for_workspace(workspace_id)
    children = await execute_operation(
        OperationCall(
            name="projects.children",
            version="1",
            principal_id="mallory",
            payload={"workspace_id": workspace_id, "project_id": root.project_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    found = await execute_operation(
        OperationCall(
            name="projects.root",
            version="1",
            principal_id="mallory",
            payload={"workspace_id": workspace_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    assert children.status == 404
    assert children.body == {"detail": "Workspace not found"}
    assert found.status == 404
    assert found.body == {"detail": "Workspace not found"}


async def test_root_refuses_a_blank_workspace_and_a_missing_principal(stores) -> None:
    workspaces, projects = stores
    blank = await execute_operation(
        OperationCall(name="projects.root", version="1", principal_id="alice", payload={}),
        workspace_store=workspaces,
        project_store=projects,
    )
    anonymous = await execute_operation(
        OperationCall(
            name="projects.root",
            version="1",
            principal_id=None,
            payload={"workspace_id": "workspace"},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    assert blank.status == 422
    assert blank.body == {"detail": "workspace_id is required"}
    assert anonymous.status == 401
    assert anonymous.body == {"detail": "Not authenticated"}


async def test_root_and_children_hide_a_store_refusal(
    stores, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspaces, projects = stores
    workspace_id, _child_id = await _project(workspaces, projects)
    root = await projects.root_for_workspace(workspace_id)

    async def _refuse_root(*_args: object, **_kwargs: object) -> object:
        raise ProjectScopeDenied("hidden")

    async def _refuse_children(*_args: object, **_kwargs: object) -> object:
        raise ProjectScopeDenied("hidden")

    async def _missing_root(*_args: object, **_kwargs: object) -> object:
        raise ProjectNotFound("missing")

    monkeypatch.setattr(projects, "list_children", _refuse_children)
    children = await execute_operation(
        OperationCall(
            name="projects.children",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": root.project_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    monkeypatch.setattr(projects, "root_for_workspace", _refuse_root)
    refused = await execute_operation(
        OperationCall(
            name="projects.root",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    monkeypatch.setattr(projects, "root_for_workspace", _missing_root)
    missing = await execute_operation(
        OperationCall(
            name="projects.root",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    assert children.status == 404
    assert children.body == {"detail": "Project not found"}
    assert refused.status == 404
    assert refused.body == {"detail": "Project not found"}
    assert missing.status == 404
    assert missing.body == {"detail": "Project not found"}


async def test_owner_lists_memberships_and_a_contributor_is_refused(stores) -> None:
    workspaces, projects = stores
    workspace_id, _child_id = await _project(workspaces, projects)
    root = await projects.root_for_workspace(workspace_id)
    await workspaces.set_membership(workspace_id, user_id="bob", role=WorkspaceRole.CONTRIBUTOR)
    payload = {"workspace_id": workspace_id, "project_id": root.project_id}
    listed = await execute_operation(
        OperationCall(
            name="projects.memberships", version="1", principal_id="alice", payload=payload
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    refused = await execute_operation(
        OperationCall(
            name="projects.memberships", version="1", principal_id="bob", payload=payload
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    hidden = await execute_operation(
        OperationCall(
            name="projects.memberships", version="1", principal_id="mallory", payload=payload
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    blank = await execute_operation(
        OperationCall(
            name="projects.memberships",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    anonymous = await execute_operation(
        OperationCall(name="projects.memberships", version="1", principal_id=None, payload=payload),
        workspace_store=workspaces,
        project_store=projects,
    )
    assert listed.status == 200
    assert "memberships" in listed.body
    assert refused.status == 403
    assert refused.body == {"detail": "Workspace owner permission required"}
    assert hidden.status == 404
    assert hidden.body == {"detail": "Workspace not found"}
    assert blank.status == 422
    assert anonymous.status == 401


async def test_memberships_hide_a_missing_project_and_a_store_refusal(
    stores, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspaces, projects = stores
    workspace_id, _child_id = await _project(workspaces, projects)
    missing = await execute_operation(
        OperationCall(
            name="projects.memberships",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": "missing"},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )

    async def _refuse(*_args: object, **_kwargs: object) -> object:
        raise ProjectScopeDenied("hidden")

    root = await projects.root_for_workspace(workspace_id)
    monkeypatch.setattr(projects, "get", _refuse)
    refused_get = await execute_operation(
        OperationCall(
            name="projects.memberships",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": root.project_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    monkeypatch.undo()
    monkeypatch.setattr(projects, "memberships_for", _refuse)
    refused_list = await execute_operation(
        OperationCall(
            name="projects.memberships",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace_id, "project_id": root.project_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    assert missing.status == 404
    assert refused_get.status == 404
    assert refused_list.status == 404
    assert refused_list.body == {"detail": "Project not found"}


async def test_workspace_get_matches_membership_and_hides_an_outsider(stores) -> None:
    workspaces, projects = stores
    workspace = await workspaces.create(creator_user_id="alice", name="Alpha")
    found = await execute_operation(
        OperationCall(
            name="workspaces.get",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace.workspace_id},
        ),
        workspace_store=workspaces,
        project_store=projects,
    )
    hidden = await execute_operation(
        OperationCall(
            name="workspaces.get",
            version="1",
            principal_id="mallory",
            payload={"workspace_id": workspace.workspace_id},
        ),
        workspace_store=workspaces,
    )
    missing = await execute_operation(
        OperationCall(
            name="workspaces.get",
            version="1",
            principal_id="alice",
            payload={"workspace_id": "missing"},
        ),
        workspace_store=workspaces,
    )
    blank = await execute_operation(
        OperationCall(name="workspaces.get", version="1", principal_id="alice", payload={}),
        workspace_store=workspaces,
    )
    unstored = [
        await execute_operation(
            OperationCall(
                name=name,
                version="1",
                principal_id="alice",
                payload={"workspace_id": workspace.workspace_id, "project_id": "project"},
            ),
            workspace_store=workspaces,
        )
        for name in (
            "projects.get",
            "projects.children",
            "projects.root",
            "projects.memberships",
        )
    ]
    assert found.status == 200
    assert found.body["name"] == "Alpha"
    assert hidden.status == 404
    assert hidden.body == {"detail": "Workspace not found"}
    assert missing.status == 404
    assert blank.status == 422
    assert [result.status for result in unstored] == [503, 503, 503, 503]


async def test_workspace_get_hides_a_store_refusal(stores, monkeypatch: pytest.MonkeyPatch) -> None:
    workspaces, _projects = stores
    workspace = await workspaces.create(creator_user_id="alice", name="Alpha")

    async def _refuse(*_args: object, **_kwargs: object) -> object:
        raise WorkspaceAuthorizationDenied()

    async def _missing(*_args: object, **_kwargs: object) -> object:
        return None

    call = OperationCall(
        name="workspaces.get",
        version="1",
        principal_id="alice",
        payload={"workspace_id": workspace.workspace_id},
    )
    monkeypatch.setattr(workspaces, "get", _refuse)
    refused = await execute_operation(call, workspace_store=workspaces)
    monkeypatch.setattr(workspaces, "get", _missing)
    missing = await execute_operation(call, workspace_store=workspaces)
    assert refused.status == 404
    assert missing.status == 404
    assert refused.body == {"detail": "Workspace not found"}


async def test_workspace_list_returns_only_the_callers_workspaces(stores) -> None:
    workspaces, _projects = stores
    owned = await workspaces.create(creator_user_id="alice", name="Alpha")
    await workspaces.create(creator_user_id="mallory", name="Other")
    listed = await execute_operation(
        OperationCall(name="workspaces.list", version="1", principal_id="alice", payload={}),
        workspace_store=workspaces,
    )
    anonymous = await execute_operation(
        OperationCall(name="workspaces.list", version="1", principal_id=None, payload={}),
        workspace_store=workspaces,
    )
    assert listed.status == 200
    assert [item["workspace_id"] for item in listed.body["workspaces"]] == [owned.workspace_id]
    assert anonymous.status == 401


async def test_workspace_members_lists_for_a_member_and_hides_an_outsider(stores) -> None:
    workspaces, _projects = stores
    workspace = await workspaces.create(creator_user_id="alice", name="Alpha")
    listed = await execute_operation(
        OperationCall(
            name="workspaces.members",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace.workspace_id},
        ),
        workspace_store=workspaces,
    )
    hidden = await execute_operation(
        OperationCall(
            name="workspaces.members",
            version="1",
            principal_id="mallory",
            payload={"workspace_id": workspace.workspace_id},
        ),
        workspace_store=workspaces,
    )
    blank = await execute_operation(
        OperationCall(name="workspaces.members", version="1", principal_id="alice", payload={}),
        workspace_store=workspaces,
    )
    assert listed.status == 200
    assert [item["user_id"] for item in listed.body["members"]] == ["alice"]
    assert hidden.status == 404
    assert hidden.body == {"detail": "Workspace not found"}
    assert blank.status == 422


async def test_workspace_members_hides_a_store_refusal(
    stores, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspaces, _projects = stores
    workspace = await workspaces.create(creator_user_id="alice", name="Alpha")

    async def _refuse(*_args: object, **_kwargs: object) -> object:
        raise WorkspaceAuthorizationDenied()

    monkeypatch.setattr(workspaces, "list_memberships", _refuse)
    refused = await execute_operation(
        OperationCall(
            name="workspaces.members",
            version="1",
            principal_id="alice",
            payload={"workspace_id": workspace.workspace_id},
        ),
        workspace_store=workspaces,
    )
    assert refused.status == 404
    assert refused.body == {"detail": "Workspace not found"}
