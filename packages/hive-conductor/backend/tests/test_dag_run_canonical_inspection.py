"""Canonical Run inspection provenance, reader-failure semantics, and cancel audit (#1036).

Covers the remaining M1-C5 acceptance criteria on top of the existing scope,
lifecycle, and mutation-gate suites:

- Explicit `status_authority` / `noncanonical` / `read_only` provenance on
  every list and detail response so historical projection-only rows, missing
  canonical Runs, cross-Workspace links, and transient reader failures can
  never be mistaken for verified live canonical execution truth.
- Fail-closed HTTP 503 when the wired canonical reader raises an operational
  error on canonical-only detail, SSE, or cancel lookups (never a misleading
  404).
- Audit trail coverage on `POST /v1/dag-runs/{id}/cancel` (recorded on
  authorized canonical cancel, never on refused 404/503 attempts) plus
  already-terminal `completion_won` and repeat-cancel idempotency.
- Real durable SQLite restart/reopen proof for WAITING -> resumed COMPLETED
  with no irreversible intermediate `finished_at`.
- Live WebSocket projection writer (`LiveRunProjection.record_result`)
  coverage across all five nonterminal statuses, all four terminal statuses,
  and malformed/missing status refusal.
- Frontend typed-client & non-optimistic cancel contract check.
"""

from __future__ import annotations

import logging
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import aiosqlite
import pytest
from fastapi import HTTPException

from maistro.graph import Graph, Node
from maistro.identity import Principal
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
from maistro.runs import (
    AttemptStatus,
    InMemoryRunStore,
    RunExecutionService,
    RunStatus,
    SqliteRunStore,
)
from maistro.runs.model import TERMINAL_RUN_STATUSES
from maistro.runs.scoped_reads import ScopedRunReader
from maistro.runtime import PythonExecutionRuntime
from maistro.workspaces import WorkspaceRole
from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) in sys.path:
    sys.path.remove(str(_BACKEND))
sys.path.insert(0, str(_BACKEND))

_FRONTEND_SRC = Path(__file__).resolve().parents[2] / "frontend" / "src"

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("integration")]

_USER = "canonical-1036-user"
_PEER = "canonical-1036-peer"
_OUTSIDER = "canonical-1036-outsider"
_OTHER_OWNER = "canonical-1036-other-owner"

_NONTERMINAL = tuple(s for s in RunStatus if s not in TERMINAL_RUN_STATUSES)
_TERMINAL = tuple(sorted(TERMINAL_RUN_STATUSES, key=lambda s: s.value))


class _ScopedRequest:
    """Minimal request carrying `state.principal` for direct route invocation."""

    def __init__(self, user_id: str) -> None:
        self.state = SimpleNamespace(principal=Principal(user_id=user_id, username=user_id))


class _Records(dict):
    """JsonStore-shaped durable backing dict for DagRunStore reopen proofs."""

    def initialize(self) -> None:
        pass


async def _workspace(name: str, creator: str = _USER) -> Any:
    from services.workspace_authority import create_workspace

    return await create_workspace(
        creator_user_id=creator,
        name=name,
        persona_template_id="pm_fleet",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )


def _point_engine(monkeypatch: pytest.MonkeyPatch, store: Any, reader: Any) -> None:
    import services.engine as engine_mod

    monkeypatch.setattr(
        engine_mod, "_singleton", SimpleNamespace(run_store=store, run_reader=reader)
    )


async def _create_run_in_workspace(
    store: Any,
    projects: Any,
    workspace_id: str,
    *,
    initiator: str = _USER,
    name: str = "canonical-1036",
) -> Any:
    root = await projects.root_for_workspace(workspace_id)
    project = await projects.create(
        workspace_id=workspace_id,
        parent_project_id=root.project_id,
        name=name,
    )
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project.project_id,
        name=name,
        nodes=[Node(node_id="step-1", node_type="agent", name="Step 1")],
    )
    return await store.create_run(graph, actor_principal_id=initiator)


async def test_canonical_only_run_reports_canonical_authority_and_node_attempt_timestamps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A projectionless canonical Run surfaces full Run->NodeRun->Attempt evidence
    with canonical authority and real attempt timestamps."""
    from routes.dag_runs import get_run as get_run_route
    from routes.dag_runs import list_runs as list_runs_route
    from services.workspace_authority import canonical_store_for_tests

    view = await _workspace("Canonical Only Evidence")
    workspaces = canonical_store_for_tests()
    projects = workspaces.project_store
    store = InMemoryRunStore(project_store=projects)
    service = RunExecutionService(store=store, runtime=PythonExecutionRuntime())

    run = await _create_run_in_workspace(store, projects, view.id)

    async def executor(work_item: Any, _context: Any) -> dict[str, Any]:
        return {"output": work_item}

    node_run, attempt = await service.execute_node(
        run.run_id,
        "step-1",
        "payload",
        {"run_id": run.run_id},
        executor=executor,
        executor_id="canonical-worker",
    )
    assert node_run.status is RunStatus.COMPLETED
    assert attempt.status is AttemptStatus.COMPLETED

    reader = ScopedRunReader(store, workspaces, projects)
    _point_engine(monkeypatch, store, reader)

    detail = await get_run_route(run.run_id, _ScopedRequest(_USER))
    assert detail["id"] == run.run_id
    assert detail["canonical_run_id"] == run.run_id
    assert detail["status"] == "completed"
    # Canonical rows carry no noncanonical markers (matches locked #463 golden shape).
    assert "noncanonical" not in detail
    assert "status_authority" not in detail
    assert "read_only" not in detail
    assert detail["events"] == []
    assert len(detail["node_runs"]) == 1
    nr = detail["node_runs"][0]
    assert nr["node_run_id"] == node_run.node_run_id
    assert nr["status"] == "completed"
    assert isinstance(nr["started_at"], float)
    assert isinstance(nr["finished_at"], float)
    assert len(nr["attempts"]) == 1
    att = nr["attempts"][0]
    assert att["attempt_id"] == attempt.attempt_id
    assert att["status"] == "completed"
    assert isinstance(att["started_at"], float)
    assert isinstance(att["finished_at"], float)

    listed = {row["id"]: row for row in await list_runs_route(_ScopedRequest(_USER), limit=50)}
    assert "noncanonical" not in listed[run.run_id]
    assert "status_authority" not in listed[run.run_id]
    assert "read_only" not in listed[run.run_id]


async def test_historical_uncorrelated_and_standalone_rows_are_marked_projection_only_read_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Uncorrelated rows and standalone bridge-less reads are explicitly labelled
    noncanonical read-only and grant zero cancel authority."""
    from routes.dag_runs import cancel_run as cancel_route
    from routes.dag_runs import get_run as get_run_route
    from routes.dag_runs import list_runs as list_runs_route
    from services.dag_run_store import get_dag_run_store
    from services.workspace_authority import canonical_store_for_tests

    view = await _workspace("Historical Projection Only")
    workspaces = canonical_store_for_tests()
    projects = workspaces.project_store
    store = InMemoryRunStore(project_store=projects)
    reader = ScopedRunReader(store, workspaces, projects)

    dag_store = get_dag_run_store()
    await dag_store.start_run(
        run_id="hist-uncorrelated-1036",
        user_id=_USER,
        workspace_id=view.id,
        canonical_run_id="",
    )
    await dag_store.finish_run("hist-uncorrelated-1036", status="completed")

    # With healthy wired reader: uncorrelated row is marked projection_only + read_only.
    _point_engine(monkeypatch, store, reader)
    detail = await get_run_route("hist-uncorrelated-1036", _ScopedRequest(_USER))
    assert detail["status"] == "completed"
    assert detail["noncanonical"] is True
    assert detail["status_authority"] == "projection_only"
    assert detail["read_only"] is True
    assert "node_runs" not in detail

    listed = {row["id"]: row for row in await list_runs_route(_ScopedRequest(_USER), limit=50)}
    assert listed["hist-uncorrelated-1036"]["status_authority"] == "projection_only"
    assert listed["hist-uncorrelated-1036"]["noncanonical"] is True
    assert listed["hist-uncorrelated-1036"]["read_only"] is True

    with pytest.raises(HTTPException) as no_canonical:
        await cancel_route("hist-uncorrelated-1036", _ScopedRequest(_USER))
    assert no_canonical.value.status_code == 404

    # Standalone bridge-less deployment: still marked projection_only + read_only; cancel 503.
    _point_engine(monkeypatch, None, None)
    standalone = await get_run_route("hist-uncorrelated-1036", _ScopedRequest(_USER))
    assert standalone["noncanonical"] is True
    assert standalone["status_authority"] == "projection_only"
    assert standalone["read_only"] is True

    with pytest.raises(HTTPException) as no_spine:
        await cancel_route("hist-uncorrelated-1036", _ScopedRequest(_USER))
    assert no_spine.value.status_code == 503


async def test_missing_canonical_run_is_marked_canonical_absent_never_verified_live(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A projection row claiming a canonical_run_id the healthy spine cannot find
    is labelled canonical_absent (noncanonical, read_only) and refuses cancel."""
    from routes.dag_runs import cancel_run as cancel_route
    from routes.dag_runs import get_run as get_run_route
    from routes.dag_runs import list_runs as list_runs_route
    from services.dag_run_store import get_dag_run_store
    from services.workspace_authority import canonical_store_for_tests

    view = await _workspace("Canonical Absent")
    workspaces = canonical_store_for_tests()
    projects = workspaces.project_store
    store = InMemoryRunStore(project_store=projects)
    reader = ScopedRunReader(store, workspaces, projects)
    _point_engine(monkeypatch, store, reader)

    dag_store = get_dag_run_store()
    await dag_store.start_run(
        run_id="row-missing-canon-1036",
        user_id=_USER,
        workspace_id=view.id,
        canonical_run_id="canonical-absent-1036",
    )
    await dag_store.finish_run("row-missing-canon-1036", status="completed")

    detail = await get_run_route("row-missing-canon-1036", _ScopedRequest(_USER))
    assert detail["status"] == "completed"
    assert detail["noncanonical"] is True
    assert detail["status_authority"] == "canonical_absent"
    assert detail["read_only"] is True

    listed = {row["id"]: row for row in await list_runs_route(_ScopedRequest(_USER), limit=50)}
    assert listed["row-missing-canon-1036"]["status_authority"] == "canonical_absent"
    assert listed["row-missing-canon-1036"]["noncanonical"] is True

    with pytest.raises(HTTPException) as refused:
        await cancel_route("row-missing-canon-1036", _ScopedRequest(_USER))
    assert refused.value.status_code == 404


async def test_cross_workspace_link_is_marked_cross_workspace_link_and_refuses_overlay_and_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A projection row in Workspace X linked to a live canonical Run in Workspace Y
    is explicitly flagged cross_workspace_link, omits Y's lifecycle/evidence, and refuses cancel."""
    from routes.dag_runs import cancel_run as cancel_route
    from routes.dag_runs import get_run as get_run_route
    from routes.dag_runs import list_runs as list_runs_route
    from services.dag_run_store import get_dag_run_store
    from services.workspace_authority import canonical_store_for_tests

    ws_x = await _workspace("Cross Link X", _USER)
    ws_y = await _workspace("Cross Link Y", _OTHER_OWNER)
    workspaces = canonical_store_for_tests()
    await workspaces.set_membership(ws_y.id, user_id=_USER, role=WorkspaceRole.MEMBER)
    projects = workspaces.project_store
    store = InMemoryRunStore(project_store=projects)
    run_y = await _create_run_in_workspace(store, projects, ws_y.id, initiator=_OTHER_OWNER)
    await store.transition_run(run_y.run_id, RunStatus.CANCELLED, error="y cancelled")

    reader = ScopedRunReader(store, workspaces, projects)
    _point_engine(monkeypatch, store, reader)

    dag_store = get_dag_run_store()
    await dag_store.start_run(
        run_id="row-cross-link-1036",
        user_id=_USER,
        workspace_id=ws_x.id,
        canonical_run_id=run_y.run_id,
    )

    detail = await get_run_route("row-cross-link-1036", _ScopedRequest(_USER))
    assert detail["status"] == "running"  # Y's cancelled status MUST NOT overlay X's row
    assert detail["noncanonical"] is True
    assert detail["status_authority"] == "cross_workspace_link"
    assert detail["read_only"] is True
    assert "node_runs" not in detail

    listed = {row["id"]: row for row in await list_runs_route(_ScopedRequest(_USER), limit=50)}
    assert listed["row-cross-link-1036"]["status_authority"] == "cross_workspace_link"
    assert listed["row-cross-link-1036"]["noncanonical"] is True

    with pytest.raises(HTTPException) as refused:
        await cancel_route("row-cross-link-1036", _ScopedRequest(_USER))
    assert refused.value.status_code == 404


async def test_transient_reader_failure_fails_closed_503_for_canonical_only_and_marks_projection_stale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the wired canonical reader raises an operational error:
    - canonical-only detail / SSE / cancel fail closed with sanitized 503 (never 404);
    - projection rows in list & detail are explicitly labelled reader_unavailable (read_only)."""
    from routes.dag_runs import cancel_run as cancel_route
    from routes.dag_runs import get_run as get_run_route
    from routes.dag_runs import list_runs as list_runs_route
    from routes.dag_runs import stream_run_events
    from services.dag_run_store import get_dag_run_store

    view = await _workspace("Reader Down")
    dag_store = get_dag_run_store()
    await dag_store.start_run(
        run_id="row-reader-down-1036",
        user_id=_USER,
        workspace_id=view.id,
        canonical_run_id="canon-reader-down-1036",
    )
    await dag_store.finish_run("row-reader-down-1036", status="completed")

    class _DownReader:
        async def get_runs(self, _run_ids: Any, *, principal_id: str) -> dict[str, Any]:
            raise ConnectionError("postgres pool exhausted")

        async def list_recent_runs(
            self, _workspace_id: str, *, principal_id: str, limit: int = 25
        ) -> list[Any]:
            raise ConnectionError("postgres pool exhausted")

    empty_store = InMemoryRunStore(project_store=InMemoryProjectScopeStore())
    _point_engine(monkeypatch, empty_store, _DownReader())

    # Canonical-only lookups fail closed with sanitized 503 (no stack/DSN leakage).
    for call in (
        lambda: get_run_route("no-projection-row-1036", _ScopedRequest(_USER)),
        lambda: stream_run_events("no-projection-row-1036", _ScopedRequest(_USER)),
        lambda: cancel_route("no-projection-row-1036", _ScopedRequest(_USER)),
    ):
        with pytest.raises(HTTPException) as excinfo:
            await call()
        assert excinfo.value.status_code == 503
        assert excinfo.value.detail == "canonical execution spine unavailable"

    # Existing projection row is NEVER served as verified canonical truth while reader is down.
    detail = await get_run_route("row-reader-down-1036", _ScopedRequest(_USER))
    assert detail["noncanonical"] is True
    assert detail["status_authority"] == "reader_unavailable"
    assert detail["read_only"] is True
    assert "node_runs" not in detail

    listed = {row["id"]: row for row in await list_runs_route(_ScopedRequest(_USER), limit=50)}
    assert listed["row-reader-down-1036"]["status_authority"] == "reader_unavailable"
    assert listed["row-reader-down-1036"]["noncanonical"] is True
    assert listed["row-reader-down-1036"]["read_only"] is True


async def test_cancel_records_audit_entry_on_success_and_writes_zero_audit_on_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Authorized cancel logs a structured `dag_run_cancel` audit row; refused
    peer/outsider attempts log zero cancel audit rows and leave canonical state intact."""
    import stores
    from routes.dag_runs import cancel_run as cancel_route
    from services.workspace_authority import canonical_store_for_tests

    view = await _workspace("Cancel Audit Coverage")
    workspaces = canonical_store_for_tests()
    await workspaces.set_membership(view.id, user_id=_PEER, role=WorkspaceRole.MEMBER)
    projects = workspaces.project_store
    store = InMemoryRunStore(project_store=projects)
    run = await _create_run_in_workspace(store, projects, view.id, initiator=_USER)
    reader = ScopedRunReader(store, workspaces, projects)
    _point_engine(monkeypatch, store, reader)

    def _cancel_audit_entries() -> list[dict[str, Any]]:
        return [
            entry
            for entry in stores.audit_log.values()
            if entry.get("action") == "dag_run_cancel" and entry.get("target") == run.run_id
        ]

    # Peer member & outsider refused with 404 — zero audit entries written.
    for caller in (_PEER, _OUTSIDER):
        with pytest.raises(HTTPException) as refused:
            await cancel_route(run.run_id, _ScopedRequest(caller))
        assert refused.value.status_code == 404
    assert _cancel_audit_entries() == []
    assert (await store.get_run(run.run_id)).status is RunStatus.CREATED

    # Initiator succeeds — exact audit trail written.
    receipt = await cancel_route(run.run_id, _ScopedRequest(_USER))
    assert receipt["run_id"] == run.run_id
    assert receipt["status"] == "cancelled"
    assert receipt["cancelled"] is True
    assert receipt["stop_confirmed"] is True

    entries = _cancel_audit_entries()
    assert len(entries) == 1
    assert entries[0]["actor"] == _USER
    assert entries[0]["target"] == run.run_id
    assert entries[0]["detail"]["workspace_id"] == view.id
    assert entries[0]["detail"]["status"] == "cancelled"
    assert entries[0]["detail"]["cancelled"] is True
    assert entries[0]["detail"]["stop_confirmed"] is True
    assert entries[0]["detail"]["disposition"] == "stop_confirmed"


async def test_cancel_already_completed_run_reports_completion_won_and_preserves_winner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancelling an already-terminal COMPLETED Run reports `completion_won` and
    never overwrites the canonical winner; repeat cancel on CANCELLED stays idempotent."""
    from routes.dag_runs import cancel_run as cancel_route
    from services.workspace_authority import canonical_store_for_tests

    view = await _workspace("Cancel Terminal State")
    workspaces = canonical_store_for_tests()
    projects = workspaces.project_store
    store = InMemoryRunStore(project_store=projects)
    reader = ScopedRunReader(store, workspaces, projects)
    _point_engine(monkeypatch, store, reader)

    completed_run = await _create_run_in_workspace(store, projects, view.id, name="done")
    await store.transition_run(completed_run.run_id, RunStatus.QUEUED)
    await store.transition_run(completed_run.run_id, RunStatus.RUNNING)
    await store.transition_run(completed_run.run_id, RunStatus.COMPLETED, result={"winner": "done"})

    receipt = await cancel_route(completed_run.run_id, _ScopedRequest(_USER))
    assert receipt["run_id"] == completed_run.run_id
    assert receipt["status"] == "completed"
    assert receipt["cancelled"] is False
    assert receipt["disposition"] == "completion_won"
    assert (await store.get_run(completed_run.run_id)).status is RunStatus.COMPLETED

    # Repeat cancel on an already-CANCELLED Run stays idempotent.
    cancelled_run = await _create_run_in_workspace(store, projects, view.id, name="repeat")
    first = await cancel_route(cancelled_run.run_id, _ScopedRequest(_USER))
    second = await cancel_route(cancelled_run.run_id, _ScopedRequest(_USER))
    assert first["status"] == second["status"] == "cancelled"
    assert first["cancelled"] is True and second["cancelled"] is True


async def test_durable_sqlite_restart_waiting_then_resumed_completed_never_freezes_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Durable restart/reopen proof (#1036):
    1. Canonical Run transitions to WAITING and is projected via `_record_run_projection`.
    2. Both SQLite RunStore and DagRunStore close and reopen fresh.
    3. Canonical Run resumes WAITING -> RUNNING -> COMPLETED with canonical `finished_at`.
    4. Conductor list & detail observe COMPLETED + canonical `finished_at` + canonical authority."""
    from routes.dags import _record_run_projection
    from services import workspace_authority
    from services.dag_run_inspection import list_visible_runs, visible_run_detail
    from services.dag_run_store import configure_dag_run_store

    db_path = tmp_path / "canonical-restart-1036.db"
    records = _Records()
    finished_at = datetime(2026, 12, 10, 14, 30, 0, tzinfo=UTC)

    async def _open_spine() -> tuple[Any, ScopedRunReader, SqliteWorkspaceStore]:
        conn = await aiosqlite.connect(db_path)
        projects = SqliteProjectScopeStore(conn)
        await projects.ensure_schema()
        workspaces = SqliteWorkspaceStore(conn, project_store=projects)
        await workspaces.ensure_schema()
        runs = SqliteRunStore(conn, project_store=projects)
        await runs.ensure_schema()
        return conn, ScopedRunReader(runs, workspaces, projects), workspaces

    # Process 1: admit Run, park WAITING, record projection.
    conn1, reader1, ws_store1 = await _open_spine()
    try:
        ws = await ws_store1.create(creator_user_id=_USER, name="Durable Restart 1036")
        root = await ws_store1.project_store.root_for_workspace(ws.workspace_id)
        graph = Graph(
            workspace_id=ws.workspace_id,
            project_id=root.project_id,
            name="durable-waiting",
            nodes=[Node(node_id="n1", node_type="agent")],
        )
        run = await reader1.run_store.create_run(graph, actor_principal_id=_USER)
        await reader1.run_store.transition_run(run.run_id, RunStatus.QUEUED)
        await reader1.run_store.transition_run(run.run_id, RunStatus.RUNNING)
        await reader1.run_store.transition_run(run.run_id, RunStatus.WAITING)

        store1 = configure_dag_run_store(records)
        await _record_run_projection(
            dag_id="dag-restart-1036",
            user_id=_USER,
            result={
                "run_id": run.run_id,
                "status": "waiting",
                "workspace_id": ws.workspace_id,
                "project_id": root.project_id,
                "node_results": {},
            },
        )
        raw_waiting = store1.get_run(run.run_id)
        assert raw_waiting is not None
        assert raw_waiting["status"] == "waiting"
        assert raw_waiting["finished_at"] is None
        run_id = run.run_id
        ws_id = ws.workspace_id
    finally:
        await conn1.close()

    # Process 2: fresh SQLite connection + fresh DagRunStore rehydrated from `records`.
    conn2, reader2, _ws_store2 = await _open_spine()
    try:
        configure_dag_run_store(records)
        _point_engine(monkeypatch, reader2.run_store, reader2)

        async def _views_for_user(uid: str) -> list[Any]:
            if uid != _USER:
                return []
            return [SimpleNamespace(id=ws_id)]

        monkeypatch.setattr(workspace_authority, "list_views_for_user", _views_for_user)
        import services.dag_run_inspection as inspection_mod

        monkeypatch.setattr(inspection_mod, "list_views_for_user", _views_for_user)

        # Resume canonical Run WAITING -> RUNNING -> COMPLETED.
        await reader2.run_store.transition_run(run_id, RunStatus.RUNNING)
        await reader2.run_store.transition_run(
            run_id,
            RunStatus.COMPLETED,
            at=finished_at,
            result={"recovered": True},
        )

        detail = await visible_run_detail(_USER, run_id)
        assert detail is not None
        assert detail["status"] == "completed"
        assert detail["finished_at"] == finished_at.timestamp()
        assert detail["result"] == {"recovered": True}
        assert "noncanonical" not in detail
        assert "read_only" not in detail

        listed = {row["id"]: row for row in await list_visible_runs(_USER, limit=25)}
        assert listed[run_id]["status"] == "completed"
        assert listed[run_id]["finished_at"] == finished_at.timestamp()
        assert "noncanonical" not in listed[run_id]
        assert "read_only" not in listed[run_id]
    finally:
        await conn2.close()


async def test_live_ws_projection_writer_preserves_all_nonterminals_finishes_terminals_and_rejects_malformed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """`LiveRunProjection.record_result` enforces the #1036 terminality contract:
    all 5 nonterminals keep exact status & null finished_at across reopen,
    all 4 terminals finish, and missing/unknown status logs & mutates nothing."""
    from services.dag_execution_scope import DagExecutionScope
    from services.dag_run_live import LiveRunProjection
    from services.dag_run_store import configure_dag_run_store

    records = _Records()
    store = configure_dag_run_store(records)
    scope = DagExecutionScope(workspace_id="ws-live", project_id="proj-live", user_id=_USER)

    for status in _NONTERMINAL:
        rid = f"ws-nonterm-{status.value}"
        recorder = LiveRunProjection(dag_id="dag-ws", scope=scope)
        await recorder.record_result({"run_id": rid, "status": status.value})
        row = store.get_run(rid)
        assert row is not None
        assert row["status"] == status.value
        assert row["finished_at"] is None

    # Reopen projection store: all 5 nonterminals survive with exact status & null finished_at.
    reopened = configure_dag_run_store(records)
    reopened.reload()
    for status in _NONTERMINAL:
        row = reopened.get_run(f"ws-nonterm-{status.value}")
        assert row is not None
        assert row["status"] == status.value
        assert row["finished_at"] is None

    for status in _TERMINAL:
        rid = f"ws-term-{status.value}"
        recorder = LiveRunProjection(dag_id="dag-ws", scope=scope)
        await recorder.record_result({"run_id": rid, "status": status.value})
        row = reopened.get_run(rid)
        assert row is not None
        assert row["status"] == status.value
        assert row["finished_at"] is not None

    with caplog.at_level(logging.WARNING, logger="hive.dag_run_live"):
        for bad_id, bad_status in (
            ("ws-bad-missing", None),
            ("ws-bad-empty", ""),
            ("ws-bad-unknown", "almost-done"),
        ):
            recorder = LiveRunProjection(dag_id="dag-ws", scope=scope)
            payload: dict[str, Any] = {"run_id": bad_id}
            if bad_status is not None:
                payload["status"] = bad_status
            await recorder.record_result(payload)
            assert reopened.get_run(bad_id) is None

    assert any("dag_run_live_projection_result" in rec.message for rec in caplog.records)


def test_dag_runs_frontend_uses_typed_client_and_never_optimistically_mutates_status() -> None:
    """Contract guard for DagRuns.tsx + lib/dagRuns.ts (#1036):
    - zero raw fetch() in DagRuns.tsx or lib/dagRuns.ts (typed apiGet/apiPost only);
    - CancelRunResponse imported from generated OpenAPI types;
    - UI never optimistically writes `status: "cancelled"` before re-reading the seam."""
    page_source = (_FRONTEND_SRC / "pages" / "DagRuns.tsx").read_text(encoding="utf-8")
    lib_source = (_FRONTEND_SRC / "lib" / "dagRuns.ts").read_text(encoding="utf-8")

    assert not re.search(r"\bfetch\s*\(", page_source)
    assert not re.search(r"\bfetch\s*\(", lib_source)
    assert 'components["schemas"]["CancelRunResponse"]' in lib_source
    assert "apiPost<CancelRunReceipt>" in lib_source
    assert "cancelDagRun(" in page_source
    assert "getDagRunDetail(" in page_source
    assert "describeStatusAuthority(" in page_source
    assert "describeCancelReceipt(" in page_source
    assert 'status: "cancelled"' not in page_source
