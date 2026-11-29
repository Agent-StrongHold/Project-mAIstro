"""Recurring enable/disable/max_runs admission is the same on every backend (#46).

`test_admission.py` pins these semantics on the in-memory stores only, and
`test_pg_admission.py` covers only the concurrent-claim race. The cursors a
tick leaves behind — `runs_so_far`, `last_run_id`, `last_fired_at`,
`next_due_at`, `enabled` — are written by three different `record_fire`
implementations, so the same scenario runs here against each, wired through
`wire_execution_spine` exactly as a deployment wires them, and must leave the
same cursor state.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from maistro.graph.definitions import GraphTemplate, Node
from maistro.runs.sources import canonical_occurrence_instant
from maistro.runs.store import RunStore
from maistro.runs.wiring import wire_execution_spine
from maistro.scheduling.admission import ScheduleAdmission, ScheduleRunAdmitter
from maistro.scheduling.engine import FireDecision
from maistro.scheduling.model import OverlapPolicy, Schedule
from maistro.scheduling.pg_store import PgScheduleStore
from maistro.scheduling.store import InMemoryScheduleStore, ScheduleStore, SqliteScheduleStore

STORE_FOR = {
    "memory": InMemoryScheduleStore,
    "sqlite": SqliteScheduleStore,
    "postgres": PgScheduleStore,
}
NOON = datetime(2026, 8, 21, 12, 0, tzinfo=UTC)
WORKSPACE = "issue-46-parity"
TEMPLATE_ID = "issue-46-template"
SCHEDULE_ID = "issue-46-schedule"


@dataclass
class Backend:
    admitter: ScheduleRunAdmitter
    runs: RunStore
    schedules: ScheduleStore
    project_id: str
    templates: Any


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def backend(
    request: pytest.FixtureRequest, tmp_path: Path, pg_pool: Any
) -> AsyncIterator[Backend]:
    conns: list[aiosqlite.Connection] = []
    conn: Any = None
    schedule_conn: Any = None
    pool: Any = None
    if request.param == "sqlite":
        # Two connections on one file, as `Container.schedule_conn` opens them.
        db = str(tmp_path / "parity.db")
        conn = await aiosqlite.connect(db)
        schedule_conn = await aiosqlite.connect(db)
        conns = [conn, schedule_conn]
    elif request.param == "postgres":
        if pg_pool is None:
            if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
                msg = "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty"
                raise RuntimeError(msg)
            pytest.skip("MAISTRO_TEST_PG_DSN is not set")
        pool = pg_pool
        # This conformance fixture owns its PostgreSQL workspace as well as
        # the schedule/run tables. The shared pool fixture intentionally does
        # not truncate canonical_workspaces; provision the deterministic
        # identity when absent and recreate its root after project-table
        # cleanup before wiring the execution spine.
        from maistro.projects.pg_scope_store import PgProjectScopeStore
        from maistro.workspaces.pg_store import PgWorkspaceStore

        project_store = PgProjectScopeStore(pool)
        workspace_store = PgWorkspaceStore(pool, project_store=project_store)
        if await workspace_store.get(WORKSPACE) is None:
            await workspace_store.create(
                creator_user_id="issue-46-parity-owner",
                name="Issue 46 parity",
                workspace_id=WORKSPACE,
            )
        await project_store.create_root(WORKSPACE)
    try:
        (
            projects,
            runs,
            _admitter,
            templates,
            schedules,
            _continuations,
        ) = await wire_execution_spine(
            conn, workspace_id=WORKSPACE, pg_pool=pool, schedule_conn=schedule_conn
        )
        # A spine that fell back to in-memory stores would pass every
        # assertion below while testing nothing durable.
        assert isinstance(schedules, STORE_FOR[request.param])
        root = await projects.root_for_workspace(WORKSPACE)
        project = await projects.create(
            workspace_id=WORKSPACE, parent_project_id=root.project_id, name="Parity"
        )
        await templates.put(
            GraphTemplate(
                template_id=TEMPLATE_ID,
                workspace_id=WORKSPACE,
                version=1,
                name="parity",
                nodes=[Node(node_id="n1", node_type="agent", name="a")],
            )
        )
        yield Backend(
            ScheduleRunAdmitter(runs, templates, schedules),
            runs,
            schedules,
            project.project_id,
            templates,
        )
    finally:
        for c in conns:
            await c.close()


async def _tick(backend: Backend, now: datetime) -> list[ScheduleAdmission]:
    """What the canonical tick does: admit whatever `due()` selects."""
    return [
        await backend.admitter.admit_due(schedule, now=now)
        for schedule in await backend.schedules.due(now=now)
    ]


async def _row(backend: Backend) -> dict[str, object]:
    """The cursor state, with `last_run_id` resolved to the occurrence it names.

    Run ids are minted per backend, so the id itself cannot match across them;
    the occurrence the pointer resolves to in that backend's own run store can.
    """
    stored = await backend.schedules.get(SCHEDULE_ID)
    assert stored is not None
    last_run_for: str | None = None
    if stored.last_run_id is not None:
        run = await backend.runs.get_run(stored.last_run_id)
        assert run is not None
        last_run_for = run.provenance["scheduled_for"]
    return {
        "enabled": stored.enabled,
        "runs_so_far": stored.runs_so_far,
        "last_run_for": last_run_for,
        "last_fired_at": stored.last_fired_at,
        "next_due_at": stored.next_due_at,
    }


async def _occurrence_run_ids(backend: Backend, *moments: datetime) -> list[str | None]:
    found = []
    for moment in moments:
        run = await backend.runs.get_run_for_occurrence(SCHEDULE_ID, moment.isoformat())
        found.append(run.run_id if run is not None else None)
    return found


async def test_enable_disable_and_max_runs_leave_identical_rows(backend: Backend) -> None:
    schedule = await backend.schedules.put(
        Schedule(
            schedule_id=SCHEDULE_ID,
            workspace_id=WORKSPACE,
            project_id=backend.project_id,
            name="hourly",
            cron="0 * * * *",
            graph_template_id=TEMPLATE_ID,
            actor_principal_id="test-actor-principal",
            max_runs=2,
            created_at=NOON - timedelta(days=30),
            last_fired_at=NOON - timedelta(hours=1),
        )
    )
    one_pm = NOON + timedelta(hours=1)

    [first] = await _tick(backend, NOON)
    assert len(first.run_ids) == 1 and first.disabled is False
    assert await _row(backend) == {
        "enabled": True,
        "runs_so_far": 1,
        "last_run_for": NOON.isoformat(),
        "last_fired_at": NOON,
        "next_due_at": one_pm,
    }

    # Disabling is a definition write: it must keep the cursors, and neither
    # `due()` nor the admitter handed the disabled row may fire it.
    stored = await backend.schedules.get(SCHEDULE_ID)
    assert stored is not None
    disabled = await backend.schedules.put(schedule.model_copy(update={"enabled": False}))
    assert disabled.runs_so_far == 1 and disabled.last_run_id == stored.last_run_id
    assert await backend.schedules.due(now=one_pm) == []
    assert (await backend.admitter.admit_due(disabled, now=one_pm)).run_ids == ()
    assert await _row(backend) == {
        "enabled": False,
        "runs_so_far": 1,
        "last_run_for": NOON.isoformat(),
        "last_fired_at": NOON,
        "next_due_at": one_pm,
    }

    # Re-enabled, it fires the owed occurrence; that reaches max_runs, so the
    # same write disables it and clears the due cursor.
    await backend.schedules.put(schedule.model_copy(update={"enabled": True}))
    [second] = await _tick(backend, one_pm)
    # `disabled` is read back from the same `record_fire` that counted the run.
    assert len(second.run_ids) == 1 and second.disabled is True
    assert await _row(backend) == {
        "enabled": False,
        "runs_so_far": 2,
        "last_run_for": one_pm.isoformat(),
        "last_fired_at": one_pm,
        "next_due_at": None,
    }

    two_pm = NOON + timedelta(hours=2)
    assert await backend.schedules.due(now=two_pm) == []
    assert await _tick(backend, two_pm) == []
    assert await _occurrence_run_ids(backend, NOON, one_pm, two_pm) == [
        *first.run_ids,
        *second.run_ids,
        None,
    ]


async def test_a_not_yet_due_schedule_records_its_cursor_and_leaves_due(
    backend: Backend,
) -> None:
    tick = NOON + timedelta(seconds=30)
    await backend.schedules.put(
        Schedule(
            schedule_id=SCHEDULE_ID,
            workspace_id=WORKSPACE,
            project_id=backend.project_id,
            name="hourly",
            cron="0 * * * *",
            graph_template_id=TEMPLATE_ID,
            actor_principal_id="test-actor-principal",
            created_at=NOON + timedelta(seconds=1),
        )
    )

    # An unknown cursor is due by contract; the evaluation fires nothing and
    # only records where the first occurrence is.
    [admission] = await _tick(backend, tick)
    assert admission.run_ids == ()
    assert await _row(backend) == {
        "enabled": True,
        "runs_so_far": 0,
        "last_run_for": None,
        "last_fired_at": None,
        "next_due_at": NOON + timedelta(hours=1),
    }
    assert await backend.schedules.due(now=NOON + timedelta(minutes=59)) == []
    assert [s.schedule_id for s in await backend.schedules.due(now=NOON + timedelta(hours=1))] == [
        SCHEDULE_ID
    ]


async def test_a_timezone_edit_cannot_re_eligibil_an_already_claimed_instant(
    backend: Backend,
) -> None:
    """The occurrence claim is the instant, not the wall clock (#850).

    The claim every backend compares is the `scheduled_for` text, and the cron
    walker renders moments in the schedule's timezone — so editing the timezone
    re-rendered an already-claimed instant as different text, the lookup
    missed, and the same firing was admitted a second time. A crashed winner's
    claim must hold across the edit on every backend, and the canonical instant
    must be what lands in each store's claim index.
    """
    schedule = await backend.schedules.put(
        Schedule(
            schedule_id=SCHEDULE_ID,
            workspace_id=WORKSPACE,
            project_id=backend.project_id,
            name="hourly",
            cron="0 * * * *",
            graph_template_id=TEMPLATE_ID,
            actor_principal_id="test-actor-principal",
            overlap_policy=OverlapPolicy.ALLOW,
            catchup_window_seconds=6 * 3600.0,
            created_at=NOON - timedelta(days=30),
            last_fired_at=NOON - timedelta(hours=1),
        )
    )
    # Ticker A claims NOON and dies before `record_fire` — the state a crash
    # between creating the Run and advancing the cursor leaves.
    template = await backend.templates.get(TEMPLATE_ID)
    assert template is not None
    winner = await backend.admitter._admit_one(schedule, template, FireDecision(scheduled_for=NOON))

    # The operator edits the timezone: the due cursor is cleared (the
    # recurrence changed) while the enumeration cursor stays, so the next tick
    # re-enumerates the owed occurrence — rendered in the new zone.
    edited = await backend.schedules.put(schedule.model_copy(update={"timezone": "Europe/Berlin"}))
    assert edited.next_due_at is None

    [admission] = await _tick(backend, NOON + timedelta(hours=2))

    assert NOON in admission.already_fired, "the claimed instant stayed claimed"
    assert len(admission.run_ids) == 2, "the newer occurrences still fired"
    assert admission.failures == ()
    assert await _occurrence_run_ids(backend, NOON) == [winner]
    assert await _row(backend) == {
        "enabled": True,
        "runs_so_far": 2,
        "last_run_for": canonical_occurrence_instant(NOON + timedelta(hours=2)),
        "last_fired_at": NOON + timedelta(hours=2),
        "next_due_at": NOON + timedelta(hours=3),
    }


async def test_future_manual_markers_are_selected_without_changing_recurrence(
    backend: Backend,
) -> None:
    future = NOON + timedelta(days=365)
    schedule = await backend.schedules.put(
        Schedule(
            schedule_id=SCHEDULE_ID,
            workspace_id=WORKSPACE,
            project_id=backend.project_id,
            name="pending manual",
            cron="0 * * * *",
            graph_template_id=TEMPLATE_ID,
            actor_principal_id="test-actor-principal",
            next_due_at=future,
        )
    )
    assert await backend.schedules.due(now=NOON) == []
    reserved = await backend.schedules.reserve_fire(SCHEDULE_ID, fire_id="pending")
    assert reserved is not None and reserved.next_due_at == future
    assert [row.schedule_id for row in await backend.schedules.due(now=NOON)] == [SCHEDULE_ID]
    # Selection cannot itself spend/release a reservation or rewrite the cursor.
    assert await backend.schedules.get(SCHEDULE_ID) == reserved
    await backend.schedules.put(schedule.model_copy(update={"enabled": False}))
    assert await backend.schedules.due(now=NOON) == []
    await backend.schedules.put(schedule)
    await backend.schedules.settle_pending_fire(SCHEDULE_ID, "pending", run_id=None)
    assert await backend.schedules.due(now=NOON) == []
    assert (await backend.schedules.get(SCHEDULE_ID)).next_due_at == future
