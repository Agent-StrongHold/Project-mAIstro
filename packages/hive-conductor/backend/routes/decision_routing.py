"""Decision staging and preference feedback routes (SPEC-121626-d7f3).

Two routers, because the routes sit under two prefixes: `router` is mounted
under `/v1/workspaces` and `profile_router` under `/v1/profile`.

The `/v1/profile/decision-preferences` pair lives here rather than in
`routes/profile.py` on purpose. That file's handlers are plain `def` because
they wait on a synchronous SQLite flush, and its test holds every handler in
it to that. These two await the asynchronous `PreferenceStore` instead, so
they are `async def` and stay on the event loop without blocking it.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from services.decision_routing import (
    inspect_preferences,
    record_feedback,
    reset_preferences,
    staging_snapshot,
)
from services.request_principal import require_actor_id, require_principal
from services.workspace_authority import is_member

from maistro.decisions.types import DecisionFamily
from routes.hitl import _request_user_id

router = APIRouter(tags=["decision-routing"])
profile_router = APIRouter(tags=["profile"])

_READ_SCOPE = "workspaces.read"
_WRITE_SCOPE = "workspaces.write"


class DecisionFeedbackBody(BaseModel):
    session_id: str = Field(min_length=1)
    option_id: str = Field(min_length=1)
    kind: Literal["override", "pin", "not_this", "silent_approval"] = "override"
    reward: float = 1.0
    propensity: float = Field(default=1.0, ge=0.0, le=1.0)
    features: list[float] | None = None
    # The enum, not a free string: an unknown family is refused as a 422 here
    # rather than raising inside the service.
    family: DecisionFamily = DecisionFamily.COORDINATOR_TIER


@router.get("/{workspace_id}/decision/staging")
async def get_decision_staging(workspace_id: str, request: Request) -> dict[str, Any]:
    user_id = _request_user_id(request)
    if not require_principal(request).has_permission(_READ_SCOPE):
        raise HTTPException(status_code=403, detail=f"Permission '{_READ_SCOPE}' required.")
    if not await is_member(user_id, workspace_id):
        raise HTTPException(status_code=404, detail="workspace not found")
    return await staging_snapshot(
        user_id=user_id,
        workspace_id=workspace_id,
        session_id=f"staging:{workspace_id}",
    )


@router.post("/{workspace_id}/decision/feedback")
async def post_decision_feedback(
    workspace_id: str,
    body: DecisionFeedbackBody,
    request: Request,
) -> dict[str, Any]:
    user_id = _request_user_id(request)
    if not require_principal(request).has_permission(_WRITE_SCOPE):
        raise HTTPException(status_code=403, detail=f"Permission '{_WRITE_SCOPE}' required.")
    if not await is_member(user_id, workspace_id):
        raise HTTPException(status_code=404, detail="workspace not found")
    return await record_feedback(
        user_id=user_id,
        workspace_id=workspace_id,
        session_id=body.session_id,
        option_id=body.option_id,
        kind=body.kind,
        reward=body.reward,
        propensity=body.propensity,
        features=body.features,
        family=body.family.value,
    )


@profile_router.get("/decision-preferences")
async def get_decision_preferences(request: Request) -> dict:
    """Inspect the caller's learned routing preference head (SPEC-121626-d7f3)."""
    return await inspect_preferences(require_actor_id(request))


@profile_router.post("/decision-preferences/reset")
async def reset_decision_preferences(request: Request) -> dict:
    """Clear the caller's learned routing preferences, and nobody else's."""
    return await reset_preferences(require_actor_id(request))
