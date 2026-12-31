"""Built-in System worker identities and the operations each one may run.

A worker cannot widen this list. An operation outside it is refused before
any store is touched (ADR-122926-901d, #3381).
"""

from __future__ import annotations

from dataclasses import dataclass


class WorkerOperationRefused(PermissionError):
    """The named worker is not allowed to run this operation."""


@dataclass(frozen=True)
class WorkerCharter:
    """One System worker: a stable identity and a fixed operation list."""

    worker_id: str
    identity: str
    operations: frozenset[str]


WORKERS: dict[str, WorkerCharter] = {
    "cleanup": WorkerCharter(
        worker_id="cleanup",
        identity="system:cleanup",
        operations=frozenset(
            {
                "expire_approvals",
                "expire_recovery_questions",
                "clear_abandoned_admissions",
            }
        ),
    ),
    "recovery": WorkerCharter(
        worker_id="recovery",
        identity="system:recovery",
        operations=frozenset(
            {
                "recover_abandoned_attempts",
                "resume_crashed_graphs",
            }
        ),
    ),
    "dispatch": WorkerCharter(
        worker_id="dispatch",
        identity="system:dispatch",
        operations=frozenset(
            {
                "execute_admitted_runs",
                "resume_parked_runs",
                "fire_due_schedules",
                "wake_due_graphs",
            }
        ),
    ),
    "events": WorkerCharter(
        worker_id="events",
        identity="system:events",
        operations=frozenset({"process_durable_events"}),
    ),
    "budgets": WorkerCharter(
        worker_id="budgets",
        identity="system:budgets",
        operations=frozenset(
            {
                "release_expired_reservations",
                "reconcile_usage",
            }
        ),
    ),
}


def authorize(worker_id: str, operation: str) -> WorkerCharter:
    """Return the charter when ``operation`` is on that worker's list."""
    charter = WORKERS.get(worker_id)
    if charter is None or operation not in charter.operations:
        raise WorkerOperationRefused(f"worker {worker_id!r} is refused operation {operation!r}")
    return charter
