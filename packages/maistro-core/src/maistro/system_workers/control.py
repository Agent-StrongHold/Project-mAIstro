"""Durable pause state for System workers, recorded on the canonical event stream.

Pause and resume are events on ``scope:system-workers``. The current state is
the latest event for that worker, so a restart and a second replica read the
same pause. Pausing records an alert. Resuming clears it.
"""

from __future__ import annotations

from dataclasses import dataclass

from maistro.events.envelope import EventEnvelope, EventStore
from maistro.system_workers.charter import WORKERS, WorkerCharter, authorize

STREAM_SCOPE = "system-workers"
_STREAM_ID = f"scope:{STREAM_SCOPE}"
_PAUSED = "system_worker.paused"
_RESUMED = "system_worker.resumed"
_PAGE = 100


class WorkerPaused(RuntimeError):
    """The worker is paused and must not run."""


@dataclass(frozen=True)
class WorkerAlert:
    """An open pause alert for one System worker."""

    worker_id: str
    identity: str
    reason: str
    actor_id: str
    event_id: str


@dataclass(frozen=True)
class WorkerSnapshot:
    """One worker's charter and whether an operator has paused it."""

    worker_id: str
    identity: str
    operations: tuple[str, ...]
    paused: bool
    alert: WorkerAlert | None


class WorkerControl:
    """Replay the system-worker stream and append pause or resume events."""

    def __init__(self, store: EventStore) -> None:
        self._store = store

    async def require_running(self, worker_id: str, operation: str) -> WorkerCharter:
        """Authorize ``operation`` and refuse it while the worker is paused."""
        charter = authorize(worker_id, operation)
        snapshot = await self.snapshot(worker_id)
        if snapshot.paused:
            raise WorkerPaused(f"worker {worker_id!r} is paused")
        return charter

    async def pause(self, worker_id: str, *, actor_id: str, reason: str) -> WorkerAlert:
        """Pause one worker and record the alert. A second pause stays paused."""
        charter = _charter(worker_id)
        cleaned = reason.strip()
        if not cleaned:
            raise ValueError("pause reason is required")
        event = await self._store.append(
            EventEnvelope(
                type=_PAUSED,
                stream_scope=STREAM_SCOPE,
                source=charter.identity,
                actor_id=actor_id,
                payload={"worker_id": worker_id, "reason": cleaned},
            )
        )
        return WorkerAlert(
            worker_id=worker_id,
            identity=charter.identity,
            reason=cleaned,
            actor_id=actor_id,
            event_id=event.event_id,
        )

    async def resume(self, worker_id: str, *, actor_id: str, reason: str) -> WorkerSnapshot:
        """Resume one worker. The open pause alert is cleared."""
        charter = _charter(worker_id)
        cleaned = reason.strip()
        if not cleaned:
            raise ValueError("resume reason is required")
        await self._store.append(
            EventEnvelope(
                type=_RESUMED,
                stream_scope=STREAM_SCOPE,
                source=charter.identity,
                actor_id=actor_id,
                payload={"worker_id": worker_id, "reason": cleaned},
            )
        )
        return await self.snapshot(worker_id)

    async def snapshot(self, worker_id: str) -> WorkerSnapshot:
        """Current pause state of one worker."""
        charter = _charter(worker_id)
        alert = (await self._open_pauses()).get(worker_id)
        return WorkerSnapshot(
            worker_id=charter.worker_id,
            identity=charter.identity,
            operations=tuple(sorted(charter.operations)),
            paused=alert is not None,
            alert=alert,
        )

    async def list_workers(self) -> tuple[WorkerSnapshot, ...]:
        """Every built-in worker, in worker-id order."""
        pauses = await self._open_pauses()
        snapshots: list[WorkerSnapshot] = []
        for worker_id in sorted(WORKERS):
            charter = WORKERS[worker_id]
            alert = pauses.get(worker_id)
            snapshots.append(
                WorkerSnapshot(
                    worker_id=charter.worker_id,
                    identity=charter.identity,
                    operations=tuple(sorted(charter.operations)),
                    paused=alert is not None,
                    alert=alert,
                )
            )
        return tuple(snapshots)

    async def _open_pauses(self) -> dict[str, WorkerAlert]:
        pauses: dict[str, WorkerAlert] = {}
        after = 0
        while True:
            page = await self._store.list_stream(_STREAM_ID, after_sequence=after, limit=_PAGE)
            if not page:
                return pauses
            advanced = False
            for event in page:
                if event.sequence is None:
                    continue
                _apply(pauses, event)
                after = event.sequence
                advanced = True
            if not advanced or len(page) < _PAGE:
                return pauses


def _charter(worker_id: str) -> WorkerCharter:
    charter = WORKERS.get(worker_id)
    if charter is None:
        raise KeyError(worker_id)
    return charter


def _apply(pauses: dict[str, WorkerAlert], event: EventEnvelope) -> None:
    worker_id = str(event.payload.get("worker_id") or "")
    charter = WORKERS.get(worker_id)
    if charter is None:
        return
    if event.type == _RESUMED:
        pauses.pop(worker_id, None)
        return
    if event.type != _PAUSED:
        return
    pauses[worker_id] = WorkerAlert(
        worker_id=worker_id,
        identity=charter.identity,
        reason=str(event.payload.get("reason") or ""),
        actor_id=event.actor_id,
        event_id=event.event_id,
    )
