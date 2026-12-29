"""Setup guidance and learned preferences over HTTP (ADR-122826-b70a).

The owner of every decision is the authenticated principal. Clients can see
and respond to decisions; they cannot create general decisions.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.decisions.engine import DecisionEngine, PreferenceSummary
from maistro.decisions.learning import (
    DecisionNotFound,
    DecisionOption,
    DecisionRecord,
    DecisionRejected,
    ResponseKind,
)
from maistro.decisions.setup_cards import (
    NONE_OF_THESE,
    SETUP_FAMILY,
    CardSelection,
    SetupCard,
    SetupGuide,
)
from maistro.persistence.pg_decision_learning import pg_learning_store
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import user_id as authenticated_user_id

router = APIRouter(prefix="/decisions", tags=["decisions"])

# FastAPI registers handlers through decorators, which static scanning misses.
__all__ = [
    "get_decision",
    "list_preferences",
    "list_setup_cards",
    "mark_decision_shown",
    "reset_preferences",
    "respond_to_decision",
    "router",
    "select_setup_card",
]

logger = logging.getLogger(__name__)
REFIT_INTERVAL_S = 3600.0

_guide: SetupGuide | None = None
_refitter: asyncio.Task[None] | None = None


def configure_decisions(guide: SetupGuide | None) -> None:
    """Bind the setup guide and its engine; ``None`` takes the routes offline."""
    global _guide
    _guide = guide


def get_guide() -> SetupGuide:
    """The bound guide, or 503 without durable storage."""
    if _guide is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Learned preferences require a durable store; none is configured",
        )
    return _guide


async def _refit_forever(engine: DecisionEngine, interval_s: float) -> None:
    while True:
        await asyncio.sleep(interval_s)
        try:
            promoted = await engine.refit_all()
            logger.info("decision preference refit promoted %d heads", promoted)
        except Exception:
            logger.exception("decision preference refit failed")


def start_refit_loop(engine: DecisionEngine, interval_s: float = REFIT_INTERVAL_S) -> None:
    """Run periodic refits. Conditional saves keep concurrent replicas consistent."""
    global _refitter
    _refitter = asyncio.create_task(_refit_forever(engine, interval_s), name="decision-refit")


def start_decisions(pool: Any) -> None:
    """Serve decisions from PostgreSQL; without a pool the routes stay offline."""
    if pool is None:
        configure_decisions(None)
        logger.warning("decision routes offline: no PostgreSQL database is configured")
        return
    engine = DecisionEngine(pg_learning_store(pool), [SETUP_FAMILY])
    configure_decisions(SetupGuide(engine))
    start_refit_loop(engine)


async def stop_decisions() -> None:
    """Stop refits and take the routes offline."""
    global _refitter
    configure_decisions(None)
    if _refitter is not None:
        _refitter.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _refitter
        _refitter = None


Guide = Annotated[SetupGuide, Depends(get_guide)]


@contextlib.contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except DecisionNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such decision") from None
    except DecisionRejected as exc:
        raise HTTPException(422, str(exc)) from None


class SelectBody(BaseModel):
    """A user's setup question."""

    model_config = ConfigDict(extra="forbid")
    # Unconstrained here: a validation error would echo the text back.
    message: str = ""


class ResponseBody(BaseModel):
    """A user's response to one decision."""

    model_config = ConfigDict(extra="forbid")
    action_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    kind: ResponseKind
    replacement_id: str | None = Field(default=None, max_length=128)


class StoredResponse(BaseModel):
    """The response recorded for an action."""

    action_id: str
    kind: str
    responded_at: datetime


@router.get("/setup-cards")
async def list_setup_cards(guide: Guide, auth: RequireAuth) -> tuple[SetupCard, ...]:
    """Every shared setup card."""
    return guide.cards


@router.post("/setup-cards/select")
async def select_setup_card(body: SelectBody, guide: Guide, auth: RequireAuth) -> CardSelection:
    """Choose setup cards for a question."""
    if not body.message.strip() or len(body.message) > 2000:
        raise HTTPException(422, "message must be 1 to 2000 characters")
    return await guide.select(authenticated_user_id(auth), body.message)


@router.get("/preferences")
async def list_preferences(guide: Guide, auth: RequireAuth) -> list[PreferenceSummary]:
    """What has been learned about the caller."""
    return await guide.engine.summarize(authenticated_user_id(auth))


@router.delete("/preferences", status_code=status.HTTP_204_NO_CONTENT)
async def reset_preferences(guide: Guide, auth: RequireAuth) -> None:
    """Forget the caller's decisions, responses and learned preferences."""
    await guide.engine.reset(authenticated_user_id(auth))


@router.get("/{decision_id}")
async def get_decision(decision_id: str, guide: Guide, auth: RequireAuth) -> DecisionRecord:
    """One of the caller's decisions."""
    with _errors():
        return await guide.engine.get(authenticated_user_id(auth), decision_id)


@router.post("/{decision_id}/shown")
async def mark_decision_shown(decision_id: str, guide: Guide, auth: RequireAuth) -> DecisionRecord:
    """Note that the caller saw this decision."""
    with _errors():
        return await guide.engine.mark_shown(authenticated_user_id(auth), decision_id)


@router.post("/{decision_id}/responses")
async def respond_to_decision(
    decision_id: str, body: ResponseBody, guide: Guide, auth: RequireAuth
) -> StoredResponse:
    """Record the caller's response once per action id."""
    owner = authenticated_user_id(auth)
    with _errors():
        replacement = None
        if body.replacement_id is not None:
            record = await guide.engine.get(owner, decision_id)
            if body.replacement_id == NONE_OF_THESE.option_id or body.replacement_id not in {
                o.option_id for o in record.options
            }:
                raise DecisionRejected("the replacement is not one of this decision's options")
            replacement = DecisionOption(body.replacement_id)
        stored = await guide.engine.respond(
            owner, decision_id, body.kind.value, action_id=body.action_id, replacement=replacement
        )
    return StoredResponse(
        action_id=stored.action_id, kind=stored.kind, responded_at=stored.responded_at
    )
