"""Workspace cancel, hunk apply, and feedback stay on the canonical Run."""

from __future__ import annotations

import subprocess
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from maistro.container import create_container
from maistro.graph.definitions import Graph, Node
from maistro.identity import Principal
from maistro.runs.model import RunStatus
from maistro.runs.sources import ADMISSION_SOURCE
from maistro.tasks.admission import TASK_ID_KEY, TASK_QUEUE_SOURCE
from maistro.tasks.models import TaskResponse, TaskStatus
from maistro.types import AgentConfig
from maistro.workspaces import WorkspaceRole
from maistro_server.api import workspace_run_controls
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.route_table import iter_effective_routes
from maistro_server.main import app as server_app

FILE_HEADER = "--- a/note.txt\n+++ b/note.txt\n"
HUNK = "@@ -1 +1 @@\n-hello\n+hello world\n"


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
    await container.workspace_store.set_membership(
        workspace.workspace_id,
        user_id="contributor",
        role=WorkspaceRole.CONTRIBUTOR,
        principal_id="owner",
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
    api: SimpleNamespace,
    *,
    workspace_id: str | None = None,
    actor: str = "member",
    provenance: dict[str, Any] | None = None,
    status: RunStatus = RunStatus.QUEUED,
) -> Any:
    workspace_id = workspace_id or api.workspace_id
    project = await api.container.project_scope_store.root_for_workspace(workspace_id)
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project.project_id,
        name="Controls",
        nodes=[Node(node_id="write", node_type="transform.alias_keys")],
    )
    return await api.container.run_store.create_run(
        graph,
        actor_principal_id=actor,
        provenance=provenance,
        initial_status=status,
    )


def _init_worktree(root: Path) -> Path:
    root.mkdir()
    (root / "note.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    return root


def test_production_server_mounts_workspace_run_controls() -> None:
    paths = {route.path for route in iter_effective_routes(server_app.routes)}
    assert "/workspaces/{workspace_id}/runs/{run_id}/cancel" in paths
    assert "/workspaces/{workspace_id}/runs/{run_id}/hunks/apply" in paths
    assert "/workspaces/{workspace_id}/runs/{run_id}/feedback" in paths
    assert "/workspaces/{workspace_id}/runs/{run_id}/nodes/{node_id}/feedback" in paths
    assert "/v1/workspaces/{workspace_id}/runs/{run_id}/cancel" in paths


async def test_the_initiator_cancels_a_visible_run(api: SimpleNamespace) -> None:
    run = await _run(api)
    node_run = await api.container.run_store.create_node_run(run.run_id, node_id="write")
    await api.container.run_store.create_attempt(node_run.node_run_id)
    _as_user(api.app, "member")

    cancelled = await api.client.post(f"/workspaces/{api.workspace_id}/runs/{run.run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()
    assert body["run_id"] == run.run_id
    assert body["status"] == "cancelled"
    assert body["fenced"] is True
    assert body["attempts"]
    stored = await api.container.run_store.get_run(run.run_id)
    assert stored is not None
    assert stored.status is RunStatus.CANCELLED


async def test_an_owner_cancels_another_members_run(api: SimpleNamespace) -> None:
    run = await _run(api, actor="member")
    _as_user(api.app, "owner")

    cancelled = await api.client.post(f"/workspaces/{api.workspace_id}/runs/{run.run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text


async def test_a_peer_member_cannot_cancel_another_members_run(api: SimpleNamespace) -> None:
    run = await _run(api, actor="owner")
    _as_user(api.app, "member")

    refused = await api.client.post(f"/workspaces/{api.workspace_id}/runs/{run.run_id}/cancel")
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Run not found"
    stored = await api.container.run_store.get_run(run.run_id)
    assert stored is not None
    assert stored.status is RunStatus.QUEUED


async def test_a_stranger_cannot_see_or_cancel_a_run(api: SimpleNamespace) -> None:
    run = await _run(api)
    _as_user(api.app, "stranger")

    refused = await api.client.post(f"/workspaces/{api.workspace_id}/runs/{run.run_id}/cancel")
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Workspace not found"


async def test_cancel_hides_a_foreign_or_missing_run(api: SimpleNamespace) -> None:
    foreign = await _run(api, workspace_id=api.other_id, actor="owner")
    _as_user(api.app, "member")

    missing = await api.client.post(f"/workspaces/{api.workspace_id}/runs/missing-run/cancel")
    foreign_answer = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{foreign.run_id}/cancel"
    )
    assert missing.status_code == 404
    assert foreign_answer.status_code == 404
    assert missing.json()["detail"] == "Run not found"
    assert foreign_answer.json()["detail"] == "Run not found"


async def test_cancel_settles_a_matching_task_receipt(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = await _run(
        api,
        provenance={ADMISSION_SOURCE: TASK_QUEUE_SOURCE, TASK_ID_KEY: "task-1"},
    )
    settled: list[str] = []

    class _Queue:
        def get(self, task_id: str) -> TaskResponse:
            return TaskResponse(
                task_id=task_id,
                status=TaskStatus.QUEUED,
                description="cancel me",
                workspace=api.workspace_id,
                tier=1,
                run_id=run.run_id,
                created_at=datetime.now(UTC),
            )

        async def update_status(self, task_id: str, status: TaskStatus) -> None:
            assert status is TaskStatus.CANCELLED
            settled.append(task_id)

        def settle_terminal_receipt(self, task_id: str, *, run: Any) -> None:
            settled.append(run.run_id)

    monkeypatch.setattr(workspace_run_controls, "get_task_queue", lambda: _Queue())
    _as_user(api.app, "member")

    cancelled = await api.client.post(f"/workspaces/{api.workspace_id}/runs/{run.run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert settled == ["task-1", run.run_id]


async def test_cancel_leaves_a_mismatched_or_missing_task_receipt(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing_id = await _run(api, provenance={ADMISSION_SOURCE: TASK_QUEUE_SOURCE})
    blank_id = await _run(api, provenance={ADMISSION_SOURCE: TASK_QUEUE_SOURCE, TASK_ID_KEY: ""})
    other_run = await _run(
        api, provenance={ADMISSION_SOURCE: TASK_QUEUE_SOURCE, TASK_ID_KEY: "task-2"}
    )
    absent = await _run(
        api, provenance={ADMISSION_SOURCE: TASK_QUEUE_SOURCE, TASK_ID_KEY: "task-3"}
    )

    class _Queue:
        def get(self, task_id: str) -> TaskResponse | None:
            if task_id == "task-3":
                return None
            return TaskResponse(
                task_id=task_id,
                status=TaskStatus.QUEUED,
                description="other",
                workspace=api.workspace_id,
                tier=1,
                run_id="someone-else",
                created_at=datetime.now(UTC),
            )

        async def update_status(self, task_id: str, status: TaskStatus) -> None:
            raise AssertionError("mismatched receipts must not settle")

        def settle_terminal_receipt(self, task_id: str, *, run: Any) -> None:
            raise AssertionError("mismatched receipts must not settle")

    monkeypatch.setattr(workspace_run_controls, "get_task_queue", lambda: _Queue())
    _as_user(api.app, "member")
    for run in (missing_id, blank_id, other_run, absent):
        cancelled = await api.client.post(
            f"/workspaces/{api.workspace_id}/runs/{run.run_id}/cancel"
        )
        assert cancelled.status_code == 200, cancelled.text


async def test_cancel_reports_a_run_that_disappears_during_the_fence(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = await _run(api)

    async def _missing(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError("gone")

    monkeypatch.setattr(workspace_run_controls.RunExecutionService, "cancel_run_receipt", _missing)
    _as_user(api.app, "member")
    refused = await api.client.post(f"/workspaces/{api.workspace_id}/runs/{run.run_id}/cancel")
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Run not found"


async def test_a_contributor_applies_confirmed_hunks(api: SimpleNamespace, tmp_path: Path) -> None:
    worktree = _init_worktree(tmp_path / "tree")
    run = await _run(api, actor="contributor", provenance={"worktree_root": str(worktree)})
    _as_user(api.app, "contributor")

    applied = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/hunks/apply",
        json={
            "file_header": FILE_HEADER,
            "hunks": [{"index": 0, "text": HUNK}],
            "decisions": {"0": "accepted"},
            "confirmed": True,
        },
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["applied"] is True
    assert body["applied_indices"] == [0]
    assert (worktree / "note.txt").read_text(encoding="utf-8") == "hello world\n"


async def test_an_edit_decision_applies_the_supplied_hunk(
    api: SimpleNamespace, tmp_path: Path
) -> None:
    worktree = _init_worktree(tmp_path / "tree")
    run = await _run(
        api,
        actor="owner",
        provenance={"worktree": str(worktree), "workspace_path": str(worktree)},
    )
    _as_user(api.app, "owner")

    applied = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/hunks/apply",
        json={
            "file_header": FILE_HEADER,
            "hunks": [{"index": 0, "text": HUNK.rstrip("\n")}],
            "decisions": {0: "edit"},
            "confirmed": True,
            "worktree_root": str(worktree),
        },
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["edited_indices"] == [0]


async def test_a_member_cannot_apply_hunks(api: SimpleNamespace, tmp_path: Path) -> None:
    worktree = _init_worktree(tmp_path / "tree")
    run = await _run(api, provenance={"worktree_root": str(worktree)})
    _as_user(api.app, "member")

    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/hunks/apply",
        json={
            "file_header": FILE_HEADER,
            "hunks": [{"index": 0, "text": HUNK}],
            "decisions": {"0": "accept"},
            "confirmed": True,
        },
    )
    assert refused.status_code == 403
    assert (worktree / "note.txt").read_text(encoding="utf-8") == "hello\n"


async def test_hunk_apply_requires_confirmation_and_an_authorized_worktree(
    api: SimpleNamespace, tmp_path: Path
) -> None:
    worktree = _init_worktree(tmp_path / "tree")
    other = _init_worktree(tmp_path / "other")
    authorized = await _run(api, actor="contributor", provenance={"worktree_root": str(worktree)})
    bare = await _run(api, actor="contributor")
    _as_user(api.app, "contributor")
    payload = {
        "file_header": FILE_HEADER,
        "hunks": [{"index": 0, "text": HUNK}],
        "decisions": {"0": "accept"},
        "confirmed": False,
    }
    unconfirmed = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{authorized.run_id}/hunks/apply",
        json=payload,
    )
    assert unconfirmed.status_code == 409

    payload["confirmed"] = True
    missing_tree = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{bare.run_id}/hunks/apply",
        json=payload,
    )
    assert missing_tree.status_code == 409

    payload["worktree_root"] = str(other)
    foreign_tree = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{authorized.run_id}/hunks/apply",
        json=payload,
    )
    assert foreign_tree.status_code == 403

    payload["worktree_root"] = "   "
    blank_tree = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{authorized.run_id}/hunks/apply",
        json=payload,
    )
    assert blank_tree.status_code == 400


async def test_hunk_apply_refuses_unsafe_headers_and_empty_selections(
    api: SimpleNamespace, tmp_path: Path
) -> None:
    worktree = _init_worktree(tmp_path / "tree")
    run = await _run(api, actor="contributor", provenance={"worktree_root": str(worktree)})
    _as_user(api.app, "contributor")
    base = {
        "hunks": [{"index": 0, "text": HUNK}],
        "decisions": {"0": "accept"},
        "confirmed": True,
    }
    for header in (
        "--- a/../secret\n+++ b/../secret\n",
        "--- /etc/passwd\n+++ /etc/passwd\n",
        "--- a/note.txt\x00\n+++ b/note.txt\n",
    ):
        refused = await api.client.post(
            f"/workspaces/{api.workspace_id}/runs/{run.run_id}/hunks/apply",
            json={**base, "file_header": header},
        )
        assert refused.status_code == 400, header

    unknown = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/hunks/apply",
        json={**base, "file_header": FILE_HEADER, "decisions": {"3": "accept"}},
    )
    assert unknown.status_code == 400

    rejected = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/hunks/apply",
        json={**base, "file_header": FILE_HEADER, "decisions": {"0": "reject"}},
    )
    assert rejected.status_code == 400
    assert (worktree / "note.txt").read_text(encoding="utf-8") == "hello\n"


async def test_hunk_apply_maps_patch_failures(
    api: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worktree = _init_worktree(tmp_path / "tree")
    run = await _run(api, actor="contributor", provenance={"worktree_root": str(worktree)})
    _as_user(api.app, "contributor")
    payload = {
        "file_header": FILE_HEADER,
        "hunks": [{"index": 0, "text": "@@ -1 +1 @@\n-missing\n+gone\n"}],
        "decisions": {"0": "accept"},
        "confirmed": True,
    }
    failed = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/hunks/apply",
        json=payload,
    )
    assert failed.status_code == 409

    def _value_error(*_args: Any, **_kwargs: Any) -> None:
        raise ValueError("no hunks selected")

    monkeypatch.setattr(workspace_run_controls, "apply_selected_hunks", _value_error)
    invalid = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/hunks/apply",
        json={**payload, "hunks": [{"index": 0, "text": HUNK}]},
    )
    assert invalid.status_code == 400

    def _permission(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("human confirmation required for hunk apply")

    monkeypatch.setattr(workspace_run_controls, "apply_selected_hunks", _permission)
    denied = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/hunks/apply",
        json={**payload, "hunks": [{"index": 0, "text": HUNK}]},
    )
    assert denied.status_code == 409


async def test_a_member_records_run_and_node_feedback(api: SimpleNamespace) -> None:
    run = await _run(api)
    node_run = await api.container.run_store.create_node_run(run.run_id, node_id="write")
    attempt = await api.container.run_store.create_attempt(node_run.node_run_id)
    _as_user(api.app, "member")

    run_feedback = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/feedback",
        json={"thumb": "up", "comment": "clear", "project_id": run.project_id},
    )
    assert run_feedback.status_code == 200, run_feedback.text
    assert run_feedback.json()["recorded"] is True
    assert run_feedback.json()["node_id"] == ""

    node_feedback = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/nodes/write/feedback",
        json={"thumb": "down", "comment": "wrong", "dag_id": "g", "task_type": "review"},
    )
    assert node_feedback.status_code == 200, node_feedback.text
    assert node_feedback.json()["node_id"] == "write"
    thumbs = await api.container.outcome_store.list_thumbs(project_id=run.project_id)
    assert {item.thumb for item in thumbs} == {"up", "down"}
    node_row = next(item for item in thumbs if item.node_id == "write")
    assert node_row.run_id == run.run_id
    assert node_row.node_run_id == node_run.node_run_id
    assert node_row.attempt_id == attempt.attempt_id


async def test_feedback_keeps_the_callers_organization(api: SimpleNamespace) -> None:
    run = await _run(api)
    principal = Principal(user_id="member", roles=frozenset({"user"}), org_id="acme")
    api.app.dependency_overrides[verify_api_key] = lambda: principal

    recorded = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/feedback",
        json={"thumb": "down", "comment": "scoped"},
    )
    assert recorded.status_code == 200, recorded.text
    scoped = await api.container.outcome_store.list_outcomes(
        org_id="acme", project_id=run.project_id
    )
    assert len(scoped) == 1
    assert scoped[0].org_id == "acme"
    assert scoped[0].thumb == "down"


async def test_an_unreadable_run_is_not_found(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maistro.runs.store import ArchivedPayloadUnavailable

    run = await _run(api)
    _as_user(api.app, "member")

    async def _unreadable(run_id: str, **_kwargs: Any) -> Any:
        raise ArchivedPayloadUnavailable(run_id, "archive/key")

    monkeypatch.setattr(api.container.run_store, "get_run", _unreadable)
    refused = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/feedback",
        json={"thumb": "up"},
    )
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Run not found"


async def test_node_feedback_without_an_attempt_still_records(api: SimpleNamespace) -> None:
    run = await _run(api)
    await api.container.run_store.create_node_run(run.run_id, node_id="write")
    _as_user(api.app, "member")

    recorded = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/nodes/write/feedback",
        json={"thumb": "up"},
    )
    assert recorded.status_code == 200, recorded.text
    thumbs = await api.container.outcome_store.list_thumbs(project_id=run.project_id)
    assert thumbs[0].attempt_id == ""


async def test_feedback_refuses_a_foreign_project_or_unknown_node(
    api: SimpleNamespace,
) -> None:
    run = await _run(api)
    _as_user(api.app, "member")

    mismatched = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/feedback",
        json={"thumb": "up", "project_id": "other-project"},
    )
    assert mismatched.status_code == 403

    unknown = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/nodes/missing/feedback",
        json={"thumb": "up"},
    )
    assert unknown.status_code == 404

    stranger = await api.client.post(
        f"/workspaces/{api.other_id}/runs/{run.run_id}/feedback",
        json={"thumb": "up"},
    )
    assert stranger.status_code == 404


async def test_missing_stores_fail_closed(api: SimpleNamespace) -> None:
    run = await _run(api)
    _as_user(api.app, "member")
    api.app.state.container = None
    missing_container = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/cancel"
    )
    assert missing_container.status_code == 503

    api.app.state.container = api.container
    api.container.run_store = None
    missing_runs = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/feedback",
        json={"thumb": "up"},
    )
    assert missing_runs.status_code == 503


async def test_cancel_and_feedback_need_their_own_stores(api: SimpleNamespace) -> None:
    run = await _run(api)
    _as_user(api.app, "owner")
    workspace_store = api.container.workspace_store
    project_store = api.container.project_scope_store
    outcome_store = api.container.outcome_store

    api.container.workspace_store = None
    missing_workspace = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/cancel"
    )
    assert missing_workspace.status_code == 503
    api.container.workspace_store = workspace_store

    api.container.project_scope_store = None
    missing_project = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/cancel"
    )
    assert missing_project.status_code == 503
    api.container.project_scope_store = project_store

    api.container.outcome_store = None
    missing_outcomes = await api.client.post(
        f"/workspaces/{api.workspace_id}/runs/{run.run_id}/feedback",
        json={"thumb": "up"},
    )
    assert missing_outcomes.status_code == 503
    api.container.outcome_store = outcome_store


def test_header_and_worktree_helpers_fail_closed(tmp_path: Path) -> None:
    workspace_run_controls._validate_file_header_safe(
        "diff --git a/note.txt b/note.txt\nindex 111..222\n--- /dev/null\n+++ b/note.txt\n"
    )
    with pytest.raises(HTTPException) as blank:
        workspace_run_controls._resolve_worktree(SimpleNamespace(provenance={}), "  ")
    assert blank.value.status_code == 400

    missing_dir = tmp_path / "gone"
    roots = workspace_run_controls._authorized_worktree_roots(
        SimpleNamespace(
            provenance={
                "worktree_root": str(missing_dir),
                "worktree": 12,
                "workspace_path": "",
            }
        )
    )
    assert roots == []

    with pytest.raises(HTTPException) as empty_project:
        workspace_run_controls._project_id(
            SimpleNamespace(project_id=""),
            workspace_run_controls.FeedbackBody(thumb="up"),
        )
    assert empty_project.value.status_code == 403


async def test_node_identity_requires_a_node_id(api: SimpleNamespace) -> None:
    with pytest.raises(HTTPException) as missing:
        await workspace_run_controls._node_identity(api.container.run_store, "run", "")
    assert missing.value.status_code == 400
