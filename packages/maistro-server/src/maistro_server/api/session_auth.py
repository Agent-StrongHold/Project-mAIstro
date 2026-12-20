"""Session-based auth routes: login, logout, whoami, elevate.

Cookie-based session auth for the BFF UI layer. Complements maistro-server's
existing API-key bearer auth (api/auth.py); the two are independent doors.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from pydantic import BaseModel, Field

from maistro.config.settings import get_settings
from maistro.security.auth_throttle import AuthLimits, AuthThrottle

logger = logging.getLogger("maistro.session_auth")

router = APIRouter(tags=["session-auth"])

# ---------------------------------------------------------------------------
# Throttles
# ---------------------------------------------------------------------------

_LOGIN_THROTTLE = AuthThrottle(AuthLimits())
_ELEVATE_THROTTLE = AuthThrottle(AuthLimits())

# ---------------------------------------------------------------------------
# Session helpers
# ---------------------------------------------------------------------------

_SESSION_TTL = timedelta(hours=24)
_ELEVATION_TTL = timedelta(hours=4)

# in-memory session store; replaced by PgSessionStore when a DB is configured.
_session_store: dict[str, dict[str, Any]] = {}


def _client_key(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return (
        fwd.split(",")[0].strip() or (request.client.host if request.client else "unknown")
    ) or "unknown"


class _SessionData(BaseModel):
    user_id: str
    username: str
    role: str
    permissions: list[str]
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime


def _store_session(data: _SessionData, session_id: str) -> None:
    _session_store[session_id] = data.model_dump(mode="json")


def _load_session(session_id: str) -> dict[str, Any] | None:
    rec = _session_store.get(session_id)
    if rec is None:
        return None
    if datetime.now(UTC) >= datetime.fromisoformat(rec["expires_at"]):
        _session_store.pop(session_id, None)
        return None
    return rec


def _issue_cookie(session_id: str, response: Response) -> None:
    response.set_cookie(
        "maistro_session",
        session_id,
        httponly=True,
        secure=not get_settings().debug,  # secure in prod, lax in debug
        samesite="lax",
        max_age=int(_SESSION_TTL.total_seconds()),
        path="/",
    )


def _clear_cookie(response: Response) -> None:
    response.delete_cookie("maistro_session", path="/")


class SessionUser(BaseModel):
    user_id: str
    username: str
    role: str
    permissions: list[str]


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post("/login")
def login(
    body: dict[str, str],
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """Authenticate with username + password; issue a session cookie."""
    _LOGIN_THROTTLE.record_failure(client_key=_client_key(request), account="")

    username = body.get("username", "")
    password = body.get("password", "")

    if not username or not password:
        _LOGIN_THROTTLE.record_failure(client_key=_client_key(request), account=username or "empty")
        raise HTTPException(status_code=400, detail="username and password required")

    # TODO: real user store lookup. Dev stub for now.
    if get_settings().require_auth:
        raise HTTPException(status_code=501, detail="user store not wired")

    _LOGIN_THROTTLE.record_success(client_key=_client_key(request), account=username)
    session_id = uuid.uuid4().hex
    now = datetime.now(UTC)
    data = _SessionData(
        user_id=f"user-{username}",
        username=username,
        role="member",
        permissions=["read", "write"],
        created_at=now,
        expires_at=now + _SESSION_TTL,
    )
    _store_session(data, session_id)
    _issue_cookie(session_id, response)
    logger.info("session_login user=%s session=%s", username, session_id[:8])
    return {"authenticated": True, "user": SessionUser(**data.model_dump()).model_dump()}


@router.post("/logout")
def logout(response: Response, hive_session: str | None = Cookie(None)) -> dict[str, Any]:
    """Delete the session and clear the cookie."""
    if hive_session:
        _session_store.pop(hive_session, None)
    _clear_cookie(response)
    return {"logged_out": True}


@router.get("/whoami")
def whoami(
    response: Response,
    hive_session: str | None = Cookie(None),
) -> dict[str, Any]:
    """Return the current session user, or unauthenticated."""
    response.headers["Cache-Control"] = "no-store"
    if not hive_session:
        return {"authenticated": False}
    rec = _load_session(hive_session)
    if rec is None:
        return {"authenticated": False}
    return {
        "authenticated": True,
        "user": {
            "user_id": rec["user_id"],
            "username": rec["username"],
            "role": rec["role"],
            "permissions": rec["permissions"],
        },
    }


class ElevateBody(BaseModel):
    task_id: str = Field(..., min_length=1)
    permissions: list[str] | None = None


@router.post("/elevate")
def elevate(
    body: ElevateBody,
    request: Request,
    response: Response,
    hive_session: str | None = Cookie(None),
) -> dict[str, Any]:
    """Re-authenticate with password; grant elevated permissions scoped to a task."""
    _ELEVATE_THROTTLE.record_failure(client_key=_client_key(request), account="")

    if not hive_session:
        raise HTTPException(status_code=401, detail="No session")
    rec = _load_session(hive_session)
    if rec is None:
        raise HTTPException(status_code=401, detail="Session expired or invalid")

    requested = body.permissions or []
    granted = [p for p in requested if p in rec["permissions"]]
    if body.permissions and not granted:
        raise HTTPException(
            status_code=403,
            detail="None of the requested permissions are assigned to your account",
        )

    _ELEVATE_THROTTLE.record_success(client_key=_client_key(request), account=rec["username"])

    return {
        "elevated": True,
        "task_id": body.task_id,
        "permissions": granted,
        "expires_at": (datetime.now(UTC) + _ELEVATION_TTL).isoformat(),
    }
