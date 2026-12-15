"""Workspace activity log route: "What happened, and who decided" (undo v0).

Read-only projection (``services.activity_log``). The one undo it advertises,
revoking a granted-but-unexecuted approval, settles on the canonical HITL door
``POST /v1/hitl/approvals/{request_id}/revoke``; this router has no mutation.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from services.activity_log import DEFAULT_ACTIVITY_LIMIT, workspace_activity
from services.request_principal import require_principal

from routes.hitl import _request_user_id

router = APIRouter(tags=["activity"])

#: Same scope as Attention and ``/v1/hitl/pending``: entries name in-flight
#: execution (capabilities, policy rules, approvers) of the same sensitivity.
_READ_SCOPE = "dags.write"


@router.get("/{workspace_id}/activity")
async def get_workspace_activity(
    workspace_id: str, request: Request, limit: int = DEFAULT_ACTIVITY_LIMIT
) -> dict[str, Any]:
    user_id = _request_user_id(request)
    if not require_principal(request).has_permission(_READ_SCOPE):
        raise HTTPException(
            status_code=403, detail=f"Permission '{_READ_SCOPE}' required. Elevate to proceed."
        )
    body = await workspace_activity(user_id, workspace_id, now=datetime.now(UTC), limit=limit)
    if body is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return body
