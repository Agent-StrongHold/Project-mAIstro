"""Workshop execution event stream + snapshot (SPEC-121626-a155)."""

from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from maistro.workshop.events import workshop_event

_BUFFER_LIMIT = 500
_MAX_WORKSPACES = 256
_MAX_RUNS_PER_WORKSPACE = 64
_MAX_GATE_QUEUE = 128
_SSE_KEEPALIVE_S = 15.0
_SUBSCRIBER_QUEUE_MAX = 128


@dataclass
class _WorkspaceBuffer:
    seq: int = 0
    events: list[dict[str, Any]] = field(default_factory=list)
    gate_queue: list[dict[str, Any]] = field(default_factory=list)
    runs: dict[str, dict[str, Any]] = field(default_factory=dict)
    subscribers: list[asyncio.Queue[dict[str, Any]]] = field(default_factory=list)


_buffers: OrderedDict[str, _WorkspaceBuffer] = OrderedDict()


def _touch_workspace(workspace_id: str) -> _WorkspaceBuffer:
    if workspace_id in _buffers:
        buf = _buffers.pop(workspace_id)
        _buffers[workspace_id] = buf
        return buf
    while len(_buffers) >= _MAX_WORKSPACES:
        _buffers.popitem(last=False)
    buf = _WorkspaceBuffer()
    _buffers[workspace_id] = buf
    return buf


def _buffer(workspace_id: str) -> _WorkspaceBuffer:
    return _touch_workspace(workspace_id)


def _append(
    workspace_id: str, kind: str, payload: dict[str, Any], *, run_id: str = ""
) -> dict[str, Any]:
    buf = _buffer(workspace_id)
    buf.seq += 1
    event = workshop_event(
        seq=buf.seq,
        workspace_id=workspace_id,
        kind=kind,  # type: ignore[arg-type]
        payload=payload,
        run_id=run_id,
    )
    buf.events.append(event)
    if len(buf.events) > _BUFFER_LIMIT:
        buf.events = buf.events[-_BUFFER_LIMIT:]
    for queue in list(buf.subscribers):
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            buf.subscribers.remove(queue)
    return event


def publish_run_lifecycle(*, workspace_id: str, run_id: str, status: str) -> None:
    buf = _buffer(workspace_id)
    buf.runs[run_id] = {"run_id": run_id, "status": status}
    while len(buf.runs) > _MAX_RUNS_PER_WORKSPACE:
        oldest = next(iter(buf.runs))
        buf.runs.pop(oldest, None)
    _append(workspace_id, "run.lifecycle", {"status": status}, run_id=run_id)


def enqueue_needs_you(*, workspace_id: str, item: dict[str, Any]) -> dict[str, Any]:
    buf = _buffer(workspace_id)
    entry = dict(item)
    buf.gate_queue.append(entry)
    if len(buf.gate_queue) > _MAX_GATE_QUEUE:
        buf.gate_queue = buf.gate_queue[-_MAX_GATE_QUEUE:]
    return _append(workspace_id, "needs_you.enqueue", entry, run_id=str(item.get("run_id", "")))


def resolve_needs_you(*, workspace_id: str, item_id: str) -> None:
    buf = _buffer(workspace_id)
    buf.gate_queue = [item for item in buf.gate_queue if str(item.get("id")) != item_id]
    _append(workspace_id, "needs_you.resolved", {"id": item_id})


def workshop_snapshot(workspace_id: str) -> dict[str, Any]:
    buf = _buffer(workspace_id)
    return {
        "workspace_id": workspace_id,
        "seq": buf.seq,
        "runs": list(buf.runs.values()),
        "gate_queue": list(buf.gate_queue),
        "events": buf.events[-50:],
    }


def subscribe(workspace_id: str) -> asyncio.Queue[dict[str, Any]]:
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=_SUBSCRIBER_QUEUE_MAX)
    _buffer(workspace_id).subscribers.append(queue)
    return queue


def unsubscribe(workspace_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
    buf = _buffer(workspace_id)
    if queue in buf.subscribers:
        buf.subscribers.remove(queue)


async def sse_stream(workspace_id: str):
    """Async generator of SSE data lines for FastAPI StreamingResponse."""
    queue = subscribe(workspace_id)
    try:
        snapshot = workshop_snapshot(workspace_id)
        yield f"data: {json.dumps({'kind': 'snapshot', 'payload': snapshot})}\n\n"
        last_keepalive = time.monotonic()
        while True:
            timeout = max(0.1, _SSE_KEEPALIVE_S - (time.monotonic() - last_keepalive))
            try:
                event = await asyncio.wait_for(queue.get(), timeout=timeout)
            except TimeoutError:
                yield ": keepalive\n\n"
                last_keepalive = time.monotonic()
                continue
            yield f"data: {json.dumps(event)}\n\n"
    finally:
        unsubscribe(workspace_id, queue)
