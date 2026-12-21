"""The REST seam for the latching hands-free live voice mode (#2810).

Thin over `services.voice_live`: map its exceptions to status codes, resolve
the authenticated principal, and answer nothing else. Every turn's execution
stays in the canonical chat path (`/v1/chat/stream` → `chat_runs`); these
endpoints broker scoped credentials and record the mode's telemetry only, so
there is no second execution authority and no second transcript store.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from services import voice_live
from services.program_hyperagent import user_id_from_request

router = APIRouter(tags=["voice-live"])


class ConsentBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    provider: str = ""
    acknowledges_destination: bool = False
    acknowledges_retention: bool = False
    acknowledges_transcript_policy: bool = False
    acknowledges_metering: bool = False


class StartLiveBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    chat_session_id: str
    workspace_id: str
    project_id: str | None = None
    consent: ConsentBody


class LiveEventBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: str
    payload: dict[str, Any] | None = None


def _consent(body: ConsentBody) -> voice_live.VoiceLiveConsent:
    return voice_live.VoiceLiveConsent(**body.model_dump())


def _principal(request: Request, live_session_id: str) -> str:
    """The acting user: the browser session, bound by the control token.

    Authentication itself stays with `AuthMiddleware` (browser session, or a
    voice device credential that can never own a chat session and therefore
    never starts one). What this layer adds is binding: if the request
    presents a Bearer token, it must be the exact control token minted for
    *this* live session — any other presented token is a 401, not a silent
    fallback. No header at all falls through to the authenticated principal,
    which is what the first-party UI sends.
    """
    auth = request.headers.get("authorization") or ""
    if auth.startswith("Bearer "):
        presented = auth[7:].strip()
        if presented:
            owner = voice_live.credential_matches(live_session_id, presented)
            if owner is None:
                raise HTTPException(status_code=401, detail="live voice credential rejected")
            return owner
    return user_id_from_request(request)


def _view(session: voice_live.VoiceLiveSession) -> dict[str, Any]:
    remaining = max(0, int((session.expires_at - datetime.now(UTC)).total_seconds()))
    return {
        "live_session_id": session.live_session_id,
        "chat_session_id": session.chat_session_id,
        "workspace_id": session.workspace_id,
        "project_id": session.project_id,
        "provider_name": session.provider_name,
        "status": session.status,
        "end_reason": session.end_reason,
        "expires_at": session.expires_at.isoformat(),
        "remaining_seconds": remaining,
    }


@router.get("/manifest")
async def manifest() -> dict[str, Any]:
    """What the consent sheet must show, or 409 when the mode does not exist.

    A 409 — not a success body with `available: false` — is deliberate: the
    only client-side behaviour an unregistered provider authorizes is the
    explicit "unavailable" state, never a fallback to a different mode.
    """
    provider = voice_live.registered_provider()
    if provider is None:
        raise HTTPException(
            status_code=409,
            detail="native audio live mode is not configured on this deployment",
        )
    return {
        "provider": provider.name,
        "provider_display_name": provider.display_name,
        "model": provider.model,
        "supports_barge_in": provider.supports_barge_in,
        "consent": voice_live.consent_policy(provider),
    }


@router.post("/sessions")
async def start_session(body: StartLiveBody, request: Request) -> dict[str, Any]:
    user_id = user_id_from_request(request)
    try:
        issued = await voice_live.start_live_session(
            user_id,
            body.workspace_id,
            body.chat_session_id,
            _consent(body.consent),
            project_id=body.project_id,
        )
    except voice_live.LiveUnavailable:
        raise HTTPException(
            status_code=409,
            detail="native audio live mode is not configured on this deployment",
        ) from None
    except voice_live.ConsentRequired:
        raise HTTPException(
            status_code=422,
            detail="live voice requires affirmative consent to the provider, "
            "destination, retention, transcript policy and metering",
        ) from None
    except voice_live.SessionAlreadyActive:
        raise HTTPException(
            status_code=409,
            detail="a live voice session is already latched for this chat session; end it first",
        ) from None
    except voice_live.ProviderFailure as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    # End (or expiry) between the consent sheet and this response must not
    # strand a session the client never saw: the view is read back through
    # the same sweep any later call takes.
    session = issued.session
    view = _view(voice_live.get_live_session(user_id, session.live_session_id))
    provider_obj = voice_live.registered_provider()
    assert provider_obj is not None  # start succeeded, so one is registered
    return {
        **view,
        # The control-plane token authorizes /events and DELETE for exactly
        # this live session until `expires_at`. It is not the provider key.
        "control_token": issued.control_token,
        "provider": {
            "name": provider_obj.name,
            "endpoint": provider_obj.endpoint,
            "model": provider_obj.model,
            # Provider-issued ephemeral client credential: scoped and
            # expiring, minted server-side. The long-lived provider key
            # never crosses this boundary.
            "credential": issued.ephemeral_credential,
            "credential_expires_at": issued.ephemeral_expires_at.isoformat()
            if issued.ephemeral_expires_at
            else None,
        },
    }


@router.get("/sessions/{live_session_id}")
async def get_session(live_session_id: str, request: Request) -> dict[str, Any]:
    user_id = _principal(request, live_session_id)
    try:
        session = voice_live.get_live_session(user_id, live_session_id)
    except voice_live.SessionNotFound:
        raise HTTPException(status_code=404, detail="live voice session not found") from None
    return _view(session)


@router.post("/sessions/{live_session_id}/events")
async def post_event(live_session_id: str, body: LiveEventBody, request: Request) -> dict[str, Any]:
    user_id = _principal(request, live_session_id)
    try:
        session = voice_live.apply_event(user_id, live_session_id, body.kind, body.payload)
    except voice_live.SessionNotFound:
        raise HTTPException(status_code=404, detail="live voice session not found") from None
    except voice_live.SessionExpired:
        raise HTTPException(
            status_code=410,
            detail="live voice session expired or was already released",
        ) from None
    except voice_live.UnknownEventKind as exc:
        raise HTTPException(status_code=422, detail=f"unknown live voice event: {exc}") from None
    return _view(session)


@router.delete("/sessions/{live_session_id}", status_code=204)
async def end_session(live_session_id: str, request: Request) -> None:
    user_id = _principal(request, live_session_id)
    try:
        voice_live.end_live_session(user_id, live_session_id)
    except voice_live.SessionNotFound:
        raise HTTPException(status_code=404, detail="live voice session not found") from None


@router.get("/report")
async def report(request: Request) -> dict[str, Any]:
    """AC2 telemetry for this caller: distributions and failures, not averages."""
    return voice_live.usage_report(user_id_from_request(request))
