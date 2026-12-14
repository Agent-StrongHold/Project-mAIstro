"""Capture scheduler and inspection evidence from the real parity scenario.

Run explicitly, not as a test: ``python -m tests.cross_product_parity.capture_schedule_inspection``.
The capture is evidence, not an automatically updated golden expectation.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from tests.cross_product_parity.test_cross_product_parity import _schedule_conductor_scenario

_ROOT = Path(__file__).resolve().parents[1] / "golden_baselines" / "observations" / "v2"
_COMMAND = "python -m tests.cross_product_parity.capture_schedule_inspection"
_WALL_CLOCK = {"started_at", "finished_at", "created_at", "updated_at"}


def _without_wall_clock(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _without_wall_clock(item) for key, item in value.items() if key not in _WALL_CLOCK
        }
    if isinstance(value, list):
        return [_without_wall_clock(item) for item in value]
    return value


def evaluate_v1_schedules() -> dict[str, dict[str, Any]]:
    """Execute the three v1 fire-decision inputs on the canonical engine."""
    from maistro.scheduling import Schedule
    from maistro.scheduling.engine import evaluate

    noon = datetime(2026, 8, 21, 12, tzinfo=UTC)
    schedule = Schedule(
        schedule_id="s",
        workspace_id="parity-schedule-ws",
        project_id="parity-project",
        cron="0 * * * *",
        graph_template_id="parity-schedule-template",
        created_at=noon - timedelta(days=1),
        last_fired_at=noon - timedelta(hours=1),
    )
    late = evaluate(schedule, now=noon + timedelta(minutes=5))
    on_time = evaluate(schedule, now=noon + timedelta(seconds=30))
    overlap = evaluate(schedule, now=noon, active_run=True)
    [late_fire] = late.fires
    [on_time_fire] = on_time.fires
    return {
        "late_occurrence_is_catchup": {
            "scheduled_for": late_fire.scheduled_for.isoformat(),
            "catchup": late_fire.catchup,
        },
        "on_time_occurrence_is_not_catchup": {
            "scheduled_for": on_time_fire.scheduled_for.isoformat(),
            "catchup": on_time_fire.catchup,
        },
        "overlap_skip_does_not_stack": {"new_fire_count": len(overlap.fires)},
    }


async def _capture() -> None:
    result = await _schedule_conductor_scenario()
    assert result.observation is not None
    observation = result.observation
    detail = _without_wall_clock(observation["inspection_detail"])
    reopened = _without_wall_clock(observation["inspection_reopened_detail"])
    inspection = {
        "capture_command": _COMMAND,
        "scenarios": {
            "inspection_identifies_canonical_run": detail,
            "inspection_exposes_run_evidence": detail,
            "inspection_reopen_preserves_identities": {"before": detail, "after": reopened},
            "stale_projection_cannot_resurrect": {
                "before": _without_wall_clock(observation["stale_schedule_projection"]),
                "after": _without_wall_clock(observation["repaired_schedule_projection"]),
                "deleted_canonical": observation["deleted_canonical_schedule"],
                "deleted_projection": observation["deleted_schedule_projection"],
            },
        },
    }
    schedules = {
        "capture_command": _COMMAND,
        "scenarios": {
            **evaluate_v1_schedules(),
            "fire_produces_canonical_run_and_provenance": {
                "run": _without_wall_clock(observation["schedule_run"]),
                "audit": _without_wall_clock(observation["schedule_run_audit"]),
                "status": "gap",
                "reason": "This real tick uses a different schedule input from the v1 scenario; "
                "the v1 literals have not yet been verified using their original inputs.",
            },
            "fire_advances_durable_cursor_once": _without_wall_clock(
                observation["schedule_cursor"]
            ),
            "restart_preserves_cursor_without_second_run": {
                "before": _without_wall_clock(observation["schedule_cursor"]),
                "after": _without_wall_clock(observation["schedule_reopened_cursor"]),
                "runs": _without_wall_clock(observation["schedule_reopened_runs"]),
            },
        },
    }
    _ROOT.mkdir(parents=True, exist_ok=True)
    for product, payload in (("inspection", inspection), ("schedules", schedules)):
        (_ROOT / f"{product}.json").write_text(json.dumps(payload, indent=2) + "\n")


def main() -> None:
    asyncio.run(_capture())


if __name__ == "__main__":
    main()
