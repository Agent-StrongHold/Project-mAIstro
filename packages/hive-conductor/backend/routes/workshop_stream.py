"""GET /v1/workspaces/{workspace_id}/stream — Unified Workshop SSE stream (`subscribe_runs`).

Mounted under the already-declared ``/v1/workspaces`` prefix (matching Home,
Attention, and Goals), requiring strict canonical Workspace membership (404
for both missing Workspaces and non-members — no existence oracle).

Emits strictly allowlisted typed SSE events projected from local canonical
services only — zero raw prompts, zero secrets, zero outbound network calls.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from services.request_principal import require_actor_id
from services.workshop_stream import stream_workspace_events
from services.workspace_authority import is_member

router = APIRouter(tags=["workshop-stream"])


@router.get("/{workspace_id}/stream")
async def subscribe_workspace_runs(
    workspace_id: str,
    request: Request,
    once: Annotated[
        bool,
        Query(description="Emit initial snapshot + events and close"),
    ] = False,
    poll_interval_ms: Annotated[
        int,
        Query(
            ge=100,
            le=15000,
            description="Poll interval in milliseconds for live stream updates",
        ),
    ] = 1000,
) -> StreamingResponse:
    """Unified CodeSaber-class SSE stream of canonical Workshop run/gate events."""
    # SECURITY-REVIEW: Fail-closed canonical Workspace membership check before
    # opening any SSE generator; non-members and absent workspaces both receive
    # 404 to prevent workspace existence enumeration.
    user_id = require_actor_id(request)
    if not await is_member(user_id, workspace_id):
        raise HTTPException(status_code=404, detail="workspace not found")

    return StreamingResponse(
        stream_workspace_events(
            user_id=user_id,
            workspace_id=workspace_id,
            is_disconnected=request.is_disconnected,
            once=once,
            poll_interval_s=poll_interval_ms / 1000.0,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
