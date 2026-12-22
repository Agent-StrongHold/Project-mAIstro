"""Session-cookie auth for the Workshop BFF, backed by ``maistro.users``.

This is the human login door. It complements maistro-server's bearer API-key
auth (``api/auth.py``); it does not replace or reinterpret bearer credentials.
Login and elevation verify the User's Argon2 credential through the canonical
``UserStore``; ``whoami`` re-reads the User on every call so disabling an
account revokes its live sessions instead of leaving a stale cookie usable.

The opaque session record is still process-local. It carries the real
``User.id`` and task-scoped grants; moving that record to a durable shared
store is a separate multi-replica concern, not a reason to keep fake users.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from pydantic import BaseModel, Field

from maistro.config.settings import get_settings
from maistro.security.auth_throttle import AuthLimits, AuthThrottle
from maistro.users import InvalidCredentials, User, UserDisabled, UserStore

logger = logging.getLogger("maistro.session_auth")

router = APIRouter(tags=["session-auth"])

_LOGIN_THROTTLE = AuthThrottle(AuthLimits())
_ELEVATE_THROTTLE = AuthThrottle(AuthLimits())

_SESSION_TTL = timedelta(hours=24)
_ELEVATION_TTL = timedelta(hours=4)
_COOKIE_NAME = "maistro_session"

# Process-local opaque session records. The User identity they carry is
# canonical and durable; this cookie-to-record map is the multi-replica
# follow-up, not an identity source.
_session_store: dict[str, dict[str, Any]] = {}


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    return (
        forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")
    ) or "unknown"


def _user_store(request: Request) -> UserStore:
    container = getattr(request.app.state, "container", None)
    store = getattr(container, "user_store", None)
    # `UserStore` is a runtime-checkable Protocol: this both narrows the
    # container's `Any` for the type checker and fails closed (503) when the
    # attribute is missing or the container carries something not shaped like
    # a UserStore, instead of returning `Any` from a misconfigured container.
    if not isinstance(store, UserStore):
        raise HTTPException(status_code=503, detail="User store is not configured")
    return store


class _SessionData(BaseModel):
    user_id: str
    username: str
    role: str
    permissions: list[str]
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime
    #: task_id -> {permissions, expires_at}. A grant is usable only while its
    #: task is open; the task lifecycle revokes it on terminalization.
    grants: dict[str, dict[str, Any]] = Field(default_factory=dict)


class SessionUser(BaseModel):
    user_id: str
    username: str
    role: str
    permissions: list[str]


class LoginBody(BaseModel):
    username: str = Field(min_length=1)
    password: str = Field(min_length=1)


class ElevateBody(BaseModel):
    task_id: str = Field(min_length=1)
    password: str = Field(min_length=1)
    permissions: list[str] | None = None


def _issue_cookie(session_id: str, response: Response) -> None:
    response.set_cookie(
        _COOKIE_NAME,
        session_id,
        httponly=True,
        secure=not get_settings().debug,
        samesite="lax",
        max_age=int(_SESSION_TTL.total_seconds()),
        path="/",
    )


def _clear_cookie(response: Response) -> None:
    response.delete_cookie(_COOKIE_NAME, path="/")


def _new_session(user: User) -> tuple[str, _SessionData]:
    session_id = uuid.uuid4().hex
    now = datetime.now(UTC)
    return session_id, _SessionData(
        user_id=user.id,
        username=user.username,
        role=user.role,
        permissions=list(user.permissions),
        created_at=now,
        expires_at=now + _SESSION_TTL,
    )


def _load_session(session_id: str | None) -> _SessionData | None:
    if not session_id:
        return None
    raw = _session_store.get(session_id)
    if raw is None:
        return None
    data = _SessionData.model_validate(raw)
    if datetime.now(UTC) >= data.expires_at:
        _session_store.pop(session_id, None)
        return None
    return data


def _save_session(session_id: str, data: _SessionData) -> None:
    _session_store[session_id] = data.model_dump(mode="json")


def _public_user(user: User) -> dict[str, Any]:
    return SessionUser(
        user_id=user.id,
        username=user.username,
        role=user.role,
        permissions=list(user.permissions),
    ).model_dump()


async def _throttle(
    throttle: AuthThrottle,
    *,
    client_key: str,
    account: str,
) -> None:
    decision = throttle.check(client_key=client_key, account=account)
    if not decision.allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many authentication attempts; retry later",
            headers={"Retry-After": str(max(1, int(decision.delay_seconds)))},
        )
    if decision.delay_seconds > 0:
        await asyncio.sleep(decision.delay_seconds)


@router.post("/login")
async def login(
    body: LoginBody,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """Verify the User's credential and issue an HttpOnly session cookie."""
    store = _user_store(request)
    client_key = _client_key(request)
    await _throttle(_LOGIN_THROTTLE, client_key=client_key, account=body.username)
    try:
        user = await store.authenticate(body.username, body.password)
    except InvalidCredentials as exc:
        _LOGIN_THROTTLE.record_failure(client_key=client_key, account=body.username)
        raise HTTPException(status_code=401, detail="Invalid credentials") from exc
    except UserDisabled as exc:
        _LOGIN_THROTTLE.record_failure(client_key=client_key, account=body.username)
        raise HTTPException(status_code=403, detail="Account disabled") from exc

    _LOGIN_THROTTLE.record_success(client_key=client_key, account=body.username)
    session_id, data = _new_session(user)
    _save_session(session_id, data)
    _issue_cookie(session_id, response)
    logger.info("session_login user=%s session=%s", user.username, session_id[:8])
    return {"authenticated": True, "user": _public_user(user)}


@router.post("/logout")
def logout(response: Response, maistro_session: str | None = Cookie(None)) -> dict[str, Any]:
    """Drop the opaque session and clear its cookie."""
    if maistro_session:
        _session_store.pop(maistro_session, None)
    _clear_cookie(response)
    return {"logged_out": True}


@router.get("/whoami")
async def whoami(
    response: Response,
    request: Request,
    maistro_session: str | None = Cookie(None),
) -> dict[str, Any]:
    """Return the current User, revalidated against the canonical store."""
    response.headers["Cache-Control"] = "no-store"
    data = _load_session(maistro_session)
    if data is None:
        return {"authenticated": False}
    user = await _user_store(request).get(data.user_id)
    if user is None or not user.is_active:
        _session_store.pop(maistro_session or "", None)
        return {"authenticated": False}
    return {"authenticated": True, "user": _public_user(user)}


@router.post("/elevate")
async def elevate(
    body: ElevateBody,
    request: Request,
    maistro_session: str | None = Cookie(None),
) -> dict[str, Any]:
    """Re-authenticate and record a task-scoped grant on the live session."""
    store = _user_store(request)
    data = _load_session(maistro_session)
    if data is None:
        raise HTTPException(status_code=401, detail="Session expired or invalid")

    client_key = _client_key(request)
    await _throttle(_ELEVATE_THROTTLE, client_key=client_key, account=maistro_session or "")
    user = await _reauthenticate_session_user(
        store, data, body.password, maistro_session, client_key
    )
    granted = _task_scoped_permissions(user, body)

    now = datetime.now(UTC)
    data.grants[body.task_id] = {
        "permissions": granted,
        "expires_at": (now + _ELEVATION_TTL).isoformat(),
    }
    _save_session(maistro_session or "", data)
    _ELEVATE_THROTTLE.record_success(client_key=client_key, account=maistro_session or "")
    return {
        "elevated": True,
        "task_id": body.task_id,
        "permissions": granted,
        "expires_at": (now + _ELEVATION_TTL).isoformat(),
    }


async def _reauthenticate_session_user(
    store: UserStore,
    data: _SessionData,
    password: str,
    maistro_session: str | None,
    client_key: str,
) -> User:
    """Re-verify the session user's credential, throttling every failure.

    The password is re-verified rather than trusted from the cookie, and
    the canonical store keeps the equal-cost contract: unknown user and
    wrong password are indistinguishable (401), while the right password on
    a disabled account is told why (403) — the holder of the correct
    credential learns the account's state, an attacker learns nothing.
    """
    try:
        return await store.authenticate(data.username, password)
    except InvalidCredentials as exc:
        _ELEVATE_THROTTLE.record_failure(client_key=client_key, account=maistro_session or "")
        raise HTTPException(status_code=401, detail="Invalid password") from exc
    except UserDisabled as exc:
        _ELEVATE_THROTTLE.record_failure(client_key=client_key, account=maistro_session or "")
        raise HTTPException(status_code=403, detail="Account disabled") from exc


def _task_scoped_permissions(user: User, body: ElevateBody) -> list[str]:
    """The permissions this elevation grants, narrowed to the account's own.

    Omitted ``permissions`` means the task may use the account's full set;
    an explicit request is intersected with the account's set, and a
    request the account cannot satisfy any part of is refused whole rather
    than partially granted.
    """
    requested = body.permissions if body.permissions is not None else list(user.permissions)
    granted = [permission for permission in requested if permission in user.permissions]
    if requested and not granted:
        raise HTTPException(
            status_code=403,
            detail="None of the requested permissions are assigned to your account",
        )
    return granted
