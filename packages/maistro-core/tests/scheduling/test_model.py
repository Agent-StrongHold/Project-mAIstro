"""Schedule definition: scope, bounds, and unfireable expressions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from maistro.scheduling.model import (
    DEFAULT_CATCHUP_WINDOW_SECONDS,
    OverlapPolicy,
    PendingFire,
    Schedule,
    _naive_as_utc,
)


def _schedule(**overrides: object) -> Schedule:
    defaults: dict[str, object] = {
        "workspace_id": "w1",
        "project_id": "p1",
        "cron": "0 9 * * *",
        "graph_template_id": "daily-status",
    }
    return Schedule(**{**defaults, **overrides})  # type: ignore[arg-type]


def test_defaults_are_the_conservative_ones() -> None:
    schedule = _schedule()
    assert schedule.overlap_policy is OverlapPolicy.SKIP
    assert schedule.catchup_window_seconds == DEFAULT_CATCHUP_WINDOW_SECONDS
    assert schedule.max_runs is None and schedule.enabled is True


def test_schedule_points_at_a_definition_not_a_task() -> None:
    """The pointer is into the canonical definition layer; a Schedule owns no
    execution concept of its own."""
    fields = set(Schedule.model_fields)
    assert "graph_template_id" in fields
    assert "last_run_id" in fields
    assert not fields & {"task_template", "last_task_id", "prompt", "agent"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"workspace_id": "  "},
        {"project_id": ""},
        {"graph_template_id": ""},
        {"catchup_window_seconds": -1.0},
        {"catchup_window_seconds": 604_801.0},
        {"max_runs": 0},
        {"runs_so_far": -1},
        {"cron": "not a cron"},
        {"cron": "0 9 * * 9"},
        {"timezone": "Mars/Olympus"},
    ],
)
def test_invalid_definitions_are_rejected_at_creation(overrides: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        _schedule(**overrides)


def test_exhaustion_and_remaining_budget() -> None:
    assert _schedule().runs_remaining is None
    assert _schedule(max_runs=3, runs_so_far=1).runs_remaining == 2
    assert _schedule(max_runs=3, runs_so_far=3).exhausted is True
    assert _schedule(max_runs=3, runs_so_far=1).exhausted is False


def test_next_fire_after_honours_the_schedule_timezone() -> None:
    schedule = _schedule(cron="0 9 * * *", timezone="America/New_York")
    fire = schedule.next_fire_after(datetime(2026, 8, 21, 0, 0, tzinfo=UTC))
    assert fire.hour == 9
    assert fire.utcoffset() is not None and fire.utcoffset().total_seconds() == -4 * 3600


def test_the_catchup_window_ceiling_is_seven_days() -> None:
    """An arbitrary window made the catch-up walk grow with it (#1200); the
    definition model refuses anything past the substrate's own ceiling, so an
    over-large window is rejected when filed rather than discovered mid-walk."""
    _schedule(catchup_window_seconds=604_800.0)  # exactly the ceiling is legal
    with pytest.raises(ValueError, match="seven days"):
        _schedule(catchup_window_seconds=604_800.5)


def test_defaults_boundaries_timestamp_normalization_and_pending_fire_budget() -> None:
    assert DEFAULT_CATCHUP_WINDOW_SECONDS == 3600.0

    # _naive_as_utc attaches UTC to naive datetimes and preserves non-UTC aware offsets
    naive = datetime(2026, 6, 1, 12, 0)
    assert _naive_as_utc(naive).tzinfo == UTC
    plus2 = timezone(timedelta(hours=2))
    aware = datetime(2026, 6, 1, 12, 0, tzinfo=plus2)
    assert _naive_as_utc(aware).tzinfo == plus2

    # PendingFire.fires default == 1; Schedule.runs_so_far default == 0; exhausted False when unbounded
    pf = PendingFire(fire_id="f1", stamped_at=naive, updated_at_before=naive)
    assert pf.fires == 1
    assert pf.stamped_at.tzinfo == UTC
    assert pf.updated_at_before.tzinfo == UTC

    base = _schedule()
    assert base.runs_so_far == 0
    assert base.exhausted is False

    # Exact lower boundaries: catchup_window_seconds=0.0 and max_runs=1 are legal
    assert _schedule(catchup_window_seconds=0.0, max_runs=1).max_runs == 1

    # _normalise_timestamps converts all four naive datetime fields to UTC-aware
    s_ts = _schedule(
        last_fired_at=naive,
        next_due_at=naive,
        created_at=naive,
        updated_at=naive,
    )
    assert s_ts.last_fired_at is not None and s_ts.last_fired_at.tzinfo == UTC
    assert s_ts.next_due_at is not None and s_ts.next_due_at.tzinfo == UTC
    assert s_ts.created_at.tzinfo == UTC
    assert s_ts.updated_at.tzinfo == UTC

    # exhausted and runs_remaining arithmetic with pending_fires
    pf2 = PendingFire(fire_id="f2", fires=2, stamped_at=naive, updated_at_before=naive)
    assert _schedule(max_runs=4, runs_so_far=3, pending_fires=(pf2,)).exhausted is True
    assert _schedule(max_runs=6, runs_so_far=2, pending_fires=(pf2,)).exhausted is False

    assert _schedule(max_runs=5, runs_so_far=5, pending_fires=(pf,)).runs_remaining == 0
    assert _schedule(max_runs=6, runs_so_far=2, pending_fires=(pf,)).runs_remaining == 3
