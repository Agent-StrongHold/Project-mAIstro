"""System worker charters refuse foreign operations, and pause survives a new reader."""

from __future__ import annotations

import pytest

from maistro.events.envelope import EventEnvelope, InMemoryEventStore
from maistro.system_workers import (
    WorkerControl,
    WorkerOperationRefused,
    WorkerPaused,
    authorize,
)

pytestmark = [pytest.mark.contract("behavioral")]


def test_each_worker_refuses_an_operation_outside_its_list() -> None:
    authorize("events", "process_durable_events")
    with pytest.raises(WorkerOperationRefused):
        authorize("events", "recover_abandoned_attempts")
    with pytest.raises(WorkerOperationRefused):
        authorize("dispatch", "process_durable_events")
    with pytest.raises(WorkerOperationRefused):
        authorize("unknown", "process_durable_events")


@pytest.mark.asyncio
async def test_pause_raises_an_alert_and_a_second_reader_sees_it() -> None:
    store = InMemoryEventStore()
    writer = WorkerControl(store)
    alert = await writer.pause("recovery", actor_id="operator", reason="maintenance")

    reader = WorkerControl(store)
    snapshot = await reader.snapshot("recovery")
    assert snapshot.paused is True
    assert snapshot.alert == alert
    assert snapshot.identity == "system:recovery"
    with pytest.raises(WorkerPaused):
        await reader.require_running("recovery", "recover_abandoned_attempts")

    resumed = await reader.resume("recovery", actor_id="operator", reason="maintenance finished")
    assert resumed.paused is False
    assert resumed.alert is None
    charter = await writer.require_running("recovery", "recover_abandoned_attempts")
    assert charter.identity == "system:recovery"


@pytest.mark.asyncio
async def test_pause_requires_a_reason_and_leaves_other_workers_running() -> None:
    control = WorkerControl(InMemoryEventStore())
    with pytest.raises(ValueError, match="pause reason"):
        await control.pause("events", actor_id="operator", reason="  ")
    with pytest.raises(ValueError, match="resume reason"):
        await control.resume("events", actor_id="operator", reason="  ")
    await control.pause("events", actor_id="operator", reason="hold delivery")

    workers = {item.worker_id: item for item in await control.list_workers()}
    assert set(workers) == {"budgets", "cleanup", "dispatch", "events", "recovery"}
    assert workers["events"].paused is True
    assert workers["events"].alert is not None
    assert workers["events"].alert.reason == "hold delivery"
    assert workers["dispatch"].paused is False
    await control.require_running("dispatch", "execute_admitted_runs")


@pytest.mark.asyncio
async def test_pause_replay_ignores_foreign_events_and_pages_the_stream() -> None:
    store = InMemoryEventStore()
    for index in range(100):
        await store.append(
            EventEnvelope(
                type="system_worker.note",
                stream_scope="system-workers",
                payload={"worker_id": "events", "index": index},
            )
        )
    await store.append(
        EventEnvelope(
            type="system_worker.paused",
            stream_scope="system-workers",
            payload={"worker_id": "not-a-worker", "reason": "ignored"},
        )
    )
    control = WorkerControl(store)
    await control.pause("events", actor_id="operator", reason="after the first page")
    snapshot = await control.snapshot("events")
    assert snapshot.paused is True
    assert snapshot.alert is not None
    assert snapshot.alert.reason == "after the first page"


class _UnsequencedStore:
    """A stream page whose event has not been assigned a sequence yet."""

    def __init__(self) -> None:
        self.calls = 0

    async def list_stream(
        self,
        stream_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 100,
    ) -> list[EventEnvelope]:
        del stream_id, limit
        self.calls += 1
        if self.calls > 2 or after_sequence > 0:
            return []
        return [
            EventEnvelope(
                type="system_worker.paused",
                stream_scope="system-workers",
                sequence=None,
                payload={"worker_id": "events", "reason": "not yet durable"},
            )
        ]


@pytest.mark.asyncio
async def test_pause_replay_skips_an_event_with_no_sequence() -> None:
    store = _UnsequencedStore()
    control = WorkerControl(store)  # type: ignore[arg-type]
    snapshot = await control.snapshot("events")
    assert snapshot.paused is False
    assert store.calls == 1
