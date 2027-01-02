"""Crash-loop quarantine, version-drift refusal, and checkpoint fold (SPEC-256).

Canonical Graph recovery is the production caller. A Run records the recipe
and code-registry versions it was admitted under. Crash recovery refuses a
drifted Run, quarantines a Run recovered more times than the configured
limit, and folds any task checkpoints the continuation still holds.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from maistro.agents.circuit_breaker import CircuitBreaker
from maistro.tasks.checkpoint import CheckpointKind, TaskCheckpoint
from maistro.tasks.replay import replay

DEFAULT_RECIPE_VERSION = "0"
DEFAULT_CODE_REGISTRY_VERSION = "0"
DEFAULT_MAX_RECOVERY_ATTEMPTS = 5
RECOVERY_ATTEMPTS_KEY = "recovery_attempts"
RESUME_STATE_KEY = "resume_state"
TASK_CHECKPOINTS_KEY = "task_checkpoints"


class CrashLoopPolicy:
    def record_crash(self, breaker: CircuitBreaker) -> None:
        breaker.record_failure()

    def should_quarantine(self, breaker: CircuitBreaker) -> bool:
        return not breaker.allow_request()


class RecoveryRefused(ValueError):
    """Recovery refused a Run whose recorded versions no longer match."""


class RecoveryQuarantined(RuntimeError):
    """Recovery refused a Run that has already been recovered too often."""


def version_compatible(
    checkpoint: TaskCheckpoint,
    *,
    current_recipe_version: str,
    current_code_registry_version: str,
) -> bool:
    return (
        checkpoint.recipe_version == current_recipe_version
        and checkpoint.code_registry_version == current_code_registry_version
    )


def stamp_recovery_versions(
    provenance: Mapping[str, Any] | None,
    *,
    recipe_version: str = DEFAULT_RECIPE_VERSION,
    code_registry_version: str = DEFAULT_CODE_REGISTRY_VERSION,
) -> dict[str, Any]:
    """Record the versions a newly admitted Run must be recovered under."""
    stamped = dict(provenance or {})
    stamped.setdefault("recipe_version", recipe_version)
    stamped.setdefault("code_registry_version", code_registry_version)
    return stamped


@dataclass(frozen=True)
class RecoveryDecision:
    """What crash recovery decided before the Graph walk continues."""

    resume_state: dict[str, Any]
    recovery_attempts: int


def decide_crash_recovery(
    *,
    provenance: Mapping[str, Any],
    metadata: Mapping[str, Any],
    current_recipe_version: str,
    current_code_registry_version: str,
    max_recovery_attempts: int = DEFAULT_MAX_RECOVERY_ATTEMPTS,
) -> RecoveryDecision:
    """Refuse drift, quarantine a crash loop, otherwise fold what was left open.

    A Run admitted before versions were recorded has nothing to compare, so
    recovery continues. An empty recovery history is never quarantined.
    """
    drift = _version_drift(
        provenance,
        current_recipe_version=current_recipe_version,
        current_code_registry_version=current_code_registry_version,
    )
    if drift is not None:
        raise RecoveryRefused(drift)

    attempts = _attempt_count(metadata)
    quarantine = _quarantine_reason(attempts, max_recovery_attempts)
    if quarantine is not None:
        raise RecoveryQuarantined(quarantine)

    checkpoints = checkpoints_from_metadata(metadata)
    folded = replay(checkpoints)
    recovery_markers = sum(
        1 for checkpoint in checkpoints if checkpoint.kind is CheckpointKind.RECOVERY_ATTEMPTED
    )
    complete = not checkpoints and not folded.open_tool_calls and not folded.pending_approval_gates
    return RecoveryDecision(
        resume_state={
            "complete": complete,
            "open_tool_calls": len(folded.open_tool_calls),
            "pending_approval_gates": len(folded.pending_approval_gates),
            "cumulative_spend": folded.cumulative_spend,
            "waves_recorded": len(folded.wave_status),
            "recovery_markers": recovery_markers,
        },
        recovery_attempts=attempts + 1,
    )


def checkpoints_from_metadata(metadata: Mapping[str, Any]) -> tuple[TaskCheckpoint, ...]:
    raw = metadata.get(TASK_CHECKPOINTS_KEY, ())
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    loaded: list[TaskCheckpoint] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        created = item["created_at"]
        created_at = (
            created if isinstance(created, datetime) else datetime.fromisoformat(str(created))
        )
        loaded.append(
            TaskCheckpoint(
                task_id=str(item["task_id"]),
                sequence=int(item["sequence"]),
                kind=CheckpointKind(str(item["kind"])),
                payload=dict(item["payload"]),
                recipe_version=str(item["recipe_version"]),
                code_registry_version=str(item["code_registry_version"]),
                created_at=created_at,
            )
        )
    return tuple(loaded)


def _version_drift(
    provenance: Mapping[str, Any],
    *,
    current_recipe_version: str,
    current_code_registry_version: str,
) -> str | None:
    recorded_recipe = provenance.get("recipe_version")
    recorded_registry = provenance.get("code_registry_version")
    if recorded_recipe is None and recorded_registry is None:
        return None
    recipe = str(recorded_recipe) if recorded_recipe is not None else current_recipe_version
    registry = (
        str(recorded_registry) if recorded_registry is not None else current_code_registry_version
    )
    if recipe == current_recipe_version and registry == current_code_registry_version:
        return None
    if recipe != current_recipe_version:
        return (
            "recovery refused recipe version drift: "
            f"recorded recipe version {recipe}, running recipe version {current_recipe_version}"
        )
    return (
        "recovery refused code registry version drift: "
        f"recorded code registry version {registry}, "
        f"running code registry version {current_code_registry_version}"
    )


def _attempt_count(metadata: Mapping[str, Any]) -> int:
    raw = metadata.get(RECOVERY_ATTEMPTS_KEY, 0)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return 0
    return raw


def _quarantine_reason(attempts: int, max_recovery_attempts: int) -> str | None:
    if attempts == 0:
        return None
    breaker = CircuitBreaker(
        failure_threshold=max_recovery_attempts,
        name="recovery.crash_loop",
    )
    policy = CrashLoopPolicy()
    for _ in range(attempts):
        policy.record_crash(breaker)
    if not policy.should_quarantine(breaker):
        return None
    return f"recovered {attempts} time(s) without completing; the limit is {max_recovery_attempts}"
