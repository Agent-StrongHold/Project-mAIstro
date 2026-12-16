"""Authenticated per-user SSE invalidation stream (GET /v1/events/stream).

One EventSource per browser tab receives compact invalidation notices
(``profile.updated``, ``session.invalidated``, ``permissions.changed``) strictly
scoped to the authenticated principal's ``user_id``.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from services.event_fanout import EventFanout, UserInvalidationEvent, get_event_fanout
from services.request_principal import require_actor_id

router = APIRouter(tags=["events"])

DEFAULT_KEEPALIVE_SECONDS = 25.0


def _keepalive_interval_seconds() -> float:
    raw = os.getenv("HIVE_EVENTS_KEEPALIVE_SECONDS", "").strip()
    if not raw:
        return DEFAULT_KEEPALIVE_SECONDS
    try:
        parsed = float(raw)
    except ValueError:
        return DEFAULT_KEEPALIVE_SECONDS
    return max(1.0, min(parsed, 300.0))


def format_sse_event(event: UserInvalidationEvent) -> str:
    """Serialize one compact ``UserInvalidationEvent`` into an SSE frame."""
    return f"event: {event.event_type}\ndata: {event.to_client_json()}\n\n"


async def _user_event_generator(
    *,
    user_id: str,
    request: Request,
    fanout: EventFanout,
    keepalive_seconds: float,
) -> AsyncIterator[str]:
    async with fanout.subscribe(user_id) as queue:
        yield ": connected\n\n"
        while True:
            if await request.is_disconnected():
                break
            try:
                event = await asyncio.wait_for(queue.get(), timeout=keepalive_seconds)
            except TimeoutError:
                if await request.is_disconnected():
                    break
                yield ": keepalive\n\n"
                continue
            # Defense-in-depth strict cross-user isolation check.
            if event.user_id != user_id:
                continue
            yield format_sse_event(event)


@router.get("/stream")
async def stream_events(request: Request) -> StreamingResponse:
    """Stream compact real-time invalidation events for the authenticated user."""
    # SECURITY-REVIEW: AuthMiddleware enforces a valid session on all /v1/*
    # routes; require_actor_id re-verifies the authenticated principal here so
    # direct handler calls also fail closed with 401 and scope strictly to user_id.
    user_id = require_actor_id(request)
    fanout = get_event_fanout()
    keepalive = _keepalive_interval_seconds()

    return StreamingResponse(
        _user_event_generator(
            user_id=user_id,
            request=request,
            fanout=fanout,
            keepalive_seconds=keepalive,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
