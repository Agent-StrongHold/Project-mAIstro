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

import logging
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from services.decision_routing import (
    inspect_preferences,
    record_feedback,
    reset_preferences,
    staging_snapshot,
    staging_unavailable,
)
from services.request_principal import require_actor_id, require_principal
from services.workspace_authority import is_member
from starlette.concurrency import run_in_threadpool

from maistro.decisions.types import DecisionFamily
from routes.hitl import _request_user_id
from routes.settings import _discover_gateway_models

logger = logging.getLogger(__name__)

router = APIRouter(tags=["decision-routing"])
profile_router = APIRouter(tags=["profile"])

_READ_SCOPE = "workspaces.read"
_WRITE_SCOPE = "workspaces.write"

# Discovery's own not_configured sentence is written for the model picker, where
# the stored default is offered as the one choice. Under "staged model
# unavailable" in the dock it reads as a contradiction, so staging says plainly
# what is happening instead.
_NOT_CONFIGURED_MESSAGE = (
    "No LLM gateway is configured, so the agent uses the default model saved in Settings."
)


class DecisionFeedbackBody(BaseModel):
    session_id: str = Field(min_length=1)
    option_id: str = Field(min_length=1)
    kind: Literal["override", "pin", "not_this", "silent_approval"] = "override"
    # A not_this rejects the option, so it must count against it: the head moves
    # toward the reward, and a positive one would make the rejected model the
    # staged choice. Left out, the reward follows the kind.
    reward: float | None = Field(
        default=None,
        description=(
            "Defaults to -1.0 for not_this and 1.0 for every other kind. "
            "A not_this reward must be negative."
        ),
    )
    propensity: float = Field(default=1.0, ge=0.0, le=1.0)
    features: list[float] | None = None
    # The enum, not a free string: an unknown family is refused as a 422 here
    # rather than raising inside the service.
    family: DecisionFamily = DecisionFamily.COORDINATOR_TIER

    @model_validator(mode="after")
    def _a_rejection_counts_against_the_option(self) -> DecisionFeedbackBody:
        if self.kind == "not_this" and self.reward is not None and self.reward >= 0.0:
            raise ValueError("a not_this rejects the option, so its reward must be negative")
        return self

    @property
    def effective_reward(self) -> float:
        """The reward sent, or the kind's default when none was."""
        if self.reward is not None:
            return self.reward
        return -1.0 if self.kind == "not_this" else 1.0


@router.get("/{workspace_id}/decision/staging")
async def get_decision_staging(workspace_id: str, request: Request) -> dict[str, Any]:
    """What the agent has staged, or `available: false` when it has no model to stage.

    Candidates are the models the configured gateway really serves, discovered
    the same way `GET /v1/settings/models` does (AGENTS.md: dynamic discovery,
    no static list). Only a live catalog counts: discovery's stored-default
    substitute is not a gateway answer, so a failed, unconfigured or empty
    discovery is reported as unavailable instead of staging a guess.
    """
    user_id = _request_user_id(request)
    if not require_principal(request).has_permission(_READ_SCOPE):
        raise HTTPException(status_code=403, detail=f"Permission '{_READ_SCOPE}' required.")
    if not await is_member(user_id, workspace_id):
        raise HTTPException(status_code=404, detail="workspace not found")
    try:
        # Discovery is a blocking HTTP call; keep it off the event loop.
        models, discovery = await run_in_threadpool(_discover_gateway_models)
    except Exception as exc:  # staging must degrade to "unavailable", not 500.
        logger.warning("staging catalog discovery raised %s", type(exc).__name__)
        return staging_unavailable(
            "unexpected", "An unexpected error occurred while discovering gateway models."
        )
    if not discovery.get("discovered"):
        error = discovery.get("error") or {}
        kind = str(error.get("kind") or "unexpected")
        if kind == "not_configured":
            return staging_unavailable(kind, _NOT_CONFIGURED_MESSAGE)
        return staging_unavailable(
            kind,
            str(error.get("message") or "The gateway model catalog could not be discovered."),
        )
    return await staging_snapshot(
        user_id=user_id,
        workspace_id=workspace_id,
        session_id=f"staging:{workspace_id}",
        candidates=[{"model_id": model_id} for model_id in models],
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
        reward=body.effective_reward,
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
