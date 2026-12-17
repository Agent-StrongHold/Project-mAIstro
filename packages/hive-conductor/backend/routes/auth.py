"""Auth routes — login, logout, whoami, elevate (2FA stub).

Elevation is task-scoped: permissions are bound to a task_id and revoked
when the task completes, fails, or is cancelled.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import threading
import weakref
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, TypeGuard, TypeVar
from uuid import uuid4

import stores
from config import get_settings
from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from models.schemas import HiveAccount
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from services import authorization, registration_policy, username_registry
from services.conductor_persistence import PostgresConductorBackend, session_token_hash
from services.engine import get_engine
from services.event_fanout import publish_user_event, publish_user_event_async
from services.human_auth_mode import HumanAuthModePolicy
from services.oauth_login import (
    OAUTH_CONVERSION_TICKET_MAX_LENGTH,
    OAUTH_CONVERSION_TTL_SECONDS,
    OAUTH_MAX_PENDING_STATES,
    OAUTH_STATE_MAX_LENGTH,
    OAUTH_STATE_TTL_SECONDS,
    OAuthLoginDenied,
    get_oauth_login_service,
    oauth_conversion_cookie_name,
    oauth_state_cookie_name,
)
from services.session_principal_cache import CachedPrincipal, get_session_principal_cache
from starlette.responses import JSONResponse, RedirectResponse

from maistro.security.auth_throttle import (  # pyright: ignore[reportMissingImports]
    AuthLimits,
    AuthThrottle,
    StricterLimits,
)
from maistro.security.passwords import (  # pyright: ignore[reportMissingImports]
    equal_cost_verify,
    hash_password,
    needs_rehash,
)
from maistro.security.passwords import (  # pyright: ignore[reportMissingImports]
    validate_password as validate_canonical_password,
)
from maistro.security.rate_limiter import RateLimiterBackend
from maistro.security.transport import (  # pyright: ignore[reportMissingImports]
    is_trusted_proxy,
    parse_trusted_proxies,
)
from routes.audit import log_audit

logger = logging.getLogger("hive.auth")
router = APIRouter(tags=["auth"])
_R = TypeVar("_R")

# One throttle per endpoint class, because their budgets differ and sharing
# state would let cheap registration attempts consume a login budget (#366).
_STRICTER = StricterLimits()
_LOGIN_THROTTLE = AuthThrottle()
_REGISTER_THROTTLE = AuthThrottle(_STRICTER.register)

_ELEVATE_THROTTLE = AuthThrottle(_STRICTER.elevate)
# In one state lifetime, anonymous starts cannot fill the bounded state store
# even when distributed across client addresses.
_OAUTH_START_GLOBAL_LIMIT = OAUTH_MAX_PENDING_STATES // 2
_OAUTH_START_LIMITS = AuthLimits(
    per_client=10,
    per_account=_OAUTH_START_GLOBAL_LIMIT,
    global_failures=_OAUTH_START_GLOBAL_LIMIT,
    window_seconds=float(OAUTH_STATE_TTL_SECONDS),
    max_delay_seconds=0.5,
)
_OAUTH_START_THROTTLE = AuthThrottle(_OAUTH_START_LIMITS)
_OAUTH_CALLBACK_THROTTLE = AuthThrottle(_OAUTH_START_LIMITS)
_OAUTH_START_ACCOUNT = "oauth-start"
_OAUTH_CALLBACK_ACCOUNT = "oauth-callback"
#: Explicit conversion attempts share the callback budget class: both are
#: anonymous authentication boundaries whose only cost is a bounded lookup —
#: the expensive part (an account) needs a ticket a real provider login minted.
_OAUTH_CONVERT_ACCOUNT = "oauth-convert"

# Optional shared cluster-wide rate-limiter backend (Postgres or Redis) wired at
# startup when running multi-pod. None preserves single-node in-process AuthThrottle.
_AUTH_RATE_LIMITER: RateLimiterBackend | None = None


def configure_auth_rate_limiter(backend: RateLimiterBackend | None) -> None:
    """Install or clear the shared ``RateLimiterBackend`` used by auth routes."""
    global _AUTH_RATE_LIMITER
    _AUTH_RATE_LIMITER = backend


def get_auth_rate_limiter() -> RateLimiterBackend | None:
    """Return the active shared ``RateLimiterBackend``, or ``None`` for local-only."""
    return _AUTH_RATE_LIMITER


async def _run_store_op(fn: Callable[[], _R]) -> _R:
    """Run sync store work on a worker thread when backed by Postgres (zero event-loop blocking)."""
    if getattr(stores.persistence_backend(), "bypass_local_cache", False):
        return await asyncio.to_thread(fn)
    return fn()


#: Longest caller-supplied text kept verbatim in a shared bucket key. The
#: username and, behind a proxy, the forwarded address are both chosen by the
#: caller; a bucket key is a database primary key and a Redis key, so an
#: unbounded one lets a request make its own limiter write fail.
_SHARED_KEY_PART_MAX = 128

#: An overlong part is replaced by a stretched digest (PBKDF2-HMAC-SHA256), the
#: same derivation services/airtable_cache.py uses for its fingerprints, so a key
#: read back out of the limiter store is no cheap oracle for the name or address
#: it stands for. The salt is fixed rather than drawn per process: every pod must
#: derive the same key for the same caller, or the shared budgets stop being shared.
_SHARED_KEY_PART_SALT = b"maistro.hive.auth.shared-rate-limit-key.v1"
_SHARED_KEY_PART_ITERATIONS = 10_000


def _bounded_key_part(value: str) -> str:
    if len(value) <= _SHARED_KEY_PART_MAX:
        return value
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        value.encode("utf-8", "replace"),
        _SHARED_KEY_PART_SALT,
        _SHARED_KEY_PART_ITERATIONS,
    )
    return "pbkdf2:" + digest.hex()


def _shared_scope_keys(action: str, client_key: str, account: str) -> tuple[str, str, str]:
    normalized_account = _bounded_key_part(account.strip().casefold())
    return (
        f"auth:{action}:c:{_bounded_key_part(client_key)}",
        f"auth:{action}:a:{normalized_account}",
        f"auth:{action}:global",
    )


async def _check_shared_rate_limit(
    action: str,
    *,
    client_key: str,
    account: str,
    limits: AuthLimits,
) -> tuple[bool, int]:
    """Enforce shared multi-pod auth budgets; degrade safely to local throttle on error."""
    backend = _AUTH_RATE_LIMITER
    if backend is None:
        return True, 60
    client_bucket, account_bucket, global_bucket = _shared_scope_keys(action, client_key, account)
    unavailable: list[str] = []
    # Narrowest scope first. Every bucket charged is a spend, so an attempt
    # that one address or one account has already used up must be refused
    # *before* it reaches the cluster-wide bucket: otherwise a single noisy
    # address drains the budget every other caller shares, and the whole
    # deployment is locked out by one client that was itself being refused.
    for bucket, limit in (
        (client_bucket, limits.per_client),
        (account_bucket, limits.per_account),
        (global_bucket, limits.global_failures),
    ):
        try:
            decision = await backend.check_and_increment(
                bucket,
                limit=limit,
                window_seconds=limits.window_seconds,
            )
        except Exception as exc:
            # Fail safe (maistro.security.auth_throttle): a bucket the store
            # cannot serve is skipped and the in-process limiter covers it,
            # rather than failing completely open or taking down all logins.
            # Each bucket stands alone, so a narrow one that errors must not
            # also skip the cluster-wide one behind it.
            unavailable.append(f"{type(exc).__name__}: {exc}")
            continue
        if not decision.allowed:
            retry_after = max(1, int(decision.retry_after_seconds or 60))
            return False, retry_after
    if unavailable:
        logger.warning(
            "shared auth rate-limiter unavailable (%s); using local throttle",
            "; ".join(unavailable),
        )
    return True, 60


async def _reset_shared_rate_limit(
    action: str,
    *,
    client_key: str,
    account: str,
    limits: AuthLimits | None,
) -> None:
    """Settle the shared budgets after a verified success.

    Clears this caller's per-client and per-account counters, and gives back the
    one attempt the cluster-wide bucket was charged up front. That bucket is a
    budget of *failures* spread across every account and address (the same
    meaning the in-process throttle gives it); without the refund, ordinary
    successful sign-ins would spend it, and a deployment with enough real users
    would lock itself out of login without anyone guessing a password.
    """
    backend = _AUTH_RATE_LIMITER
    if backend is None:
        return
    client_bucket, account_bucket, global_bucket = _shared_scope_keys(action, client_key, account)
    steps: list[Callable[[], Awaitable[None]]] = [
        lambda: backend.reset(client_bucket),
        lambda: backend.reset(account_bucket),
    ]
    if limits is not None:
        window = limits.window_seconds
        steps.append(lambda: backend.refund(global_bucket, window_seconds=window))
    # Each step stands alone: a store that cannot clear one counter is no
    # reason to leave the others charged.
    for step in steps:
        try:
            await step()
        except Exception as exc:
            logger.warning("shared auth rate-limiter reset failed (%s)", exc)


def _client_key(request: Request) -> str:
    """The address an attempt is charged to.

    The socket peer, unless it is a proxy this deployment named — in which case
    the leftmost `X-Forwarded-For` entry, which is the address that proxy saw.
    Anyone can append to that header, so believing it from an untrusted peer
    would let an attacker mint a fresh budget per request by varying it, which
    is the same as having no per-client limit at all (#369 established the
    trusted-proxy check; this is the second thing that needs it).
    """
    peer = request.client.host if request.client else ""
    if not peer:
        # No peer address (a Unix socket, say). One shared bucket rather than
        # an empty key per request: unattributable attempts must still be
        # bounded together.
        return "unattributed"
    trusted = parse_trusted_proxies(get_settings().trusted_proxy_ips)
    if not is_trusted_proxy(peer, trusted):
        return peer
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or peer


_PASSWORD_HASH_SEMAPHORES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, asyncio.Semaphore
] = weakref.WeakKeyDictionary()


def _password_hash_concurrency() -> int:
    """Bounded worker concurrency for CPU-heavy Argon2id operations."""
    raw = os.getenv("HIVE_PASSWORD_HASH_CONCURRENCY", "").strip()
    if raw:
        try:
            parsed = int(raw)
            if parsed >= 1:
                return parsed
        except ValueError:
            pass
    return max(4, (os.cpu_count() or 2) * 2)


def _password_hash_semaphore() -> asyncio.Semaphore:
    """Return the per-event-loop semaphore bounding concurrent password hashes."""
    loop = asyncio.get_running_loop()
    sem = _PASSWORD_HASH_SEMAPHORES.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(_password_hash_concurrency())
        _PASSWORD_HASH_SEMAPHORES[loop] = sem
    return sem


async def _hash_password_offloaded(password: str) -> str:
    """Run Argon2id hashing off the event loop under a bounded concurrency cap."""
    async with _password_hash_semaphore():
        return await asyncio.to_thread(hash_password, password)


async def _equal_cost_verify_offloaded(password: str, stored_hash: str | None) -> bool:
    """Run equal-cost Argon2id verification off the event loop under a concurrency cap."""
    async with _password_hash_semaphore():
        return await asyncio.to_thread(equal_cost_verify, password, stored_hash)


async def _enforce(throttle: AuthThrottle, request: Request, account: str, action: str) -> None:
    """Charge an attempt, or refuse it. Always pays the progressive delay.

    The delay is applied whether or not the attempt is allowed, so how long an
    answer takes never says which limit a caller is near — and never says
    whether the account exists.

    The refusal body says nothing about *which* scope ran out: "you hit the
    per-account limit" confirms the account is real, which is the enumeration
    this endpoint is being hardened against. The reason goes to the audit log,
    where a defender can read it and an attacker cannot.
    """
    client_key = _client_key(request)
    decision = throttle.check(client_key=client_key, account=account)
    if decision.delay_seconds:
        await asyncio.sleep(decision.delay_seconds)
    if not decision.allowed:
        log_audit(f"{action}_throttled", account, severity="warning")
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Wait a few minutes and try again.",
            headers={"Retry-After": "60"},
        )
    if _AUTH_RATE_LIMITER is not None and hasattr(throttle, "_limits"):
        shared_allowed, retry_after = await _check_shared_rate_limit(
            action,
            client_key=client_key,
            account=account,
            limits=throttle._limits,
        )
        if not shared_allowed:
            log_audit(f"{action}_throttled", account, severity="warning")
            raise HTTPException(
                status_code=429,
                detail="Too many attempts. Wait a few minutes and try again.",
                headers={"Retry-After": str(retry_after)},
            )


_SESSION_COOKIE = "hive_session"
# Governed session policy: production sessions expire after 30 minutes without
# eligible authenticated activity and never live longer than seven days.
# These are server-side limits; browser restoration/preferences cannot change them.
_COOKIE_MAX_AGE = 60 * 60 * 24 * 7
_ELEVATION_TTL_SECONDS = 15 * 60
_SESSION_IDLE_TIMEOUT = 60 * 30
_SESSION_ABSOLUTE_TTL = _COOKIE_MAX_AGE
# Throttle durable last_activity_at writes so frequent authenticated GETs do not
# amplify writes on PostgreSQL or SQLite while preserving idle-timeout accuracy.
_SESSION_ACTIVITY_WRITE_INTERVAL_S = 60.0
_SESSION_ACTIVITY_EXCLUDED_PATHS = frozenset({"/v1/auth/whoami", "/v1/events/stream"})
_SESSION_LOCK = threading.RLock()
_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_-]{3,32}$")
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,128}$")
_TERMINAL_TASK_STATUSES = frozenset({"completed", "failed", "cancelled", "canceled", "deleted"})

# Registered task-authority callbacks (e.g. routes/missions.py registers its
# mission lookup here so auth enforces canonical ownership and terminal
# lifecycle without importing a retiring router or store). Each callback returns
# (owner_user_id, status) when it knows `task_id`, or None otherwise.
_TaskAuthorityLookup = Callable[[str], tuple[str | None, str | None] | None]
_TASK_AUTHORITY_LOOKUPS: list[_TaskAuthorityLookup] = []


def register_task_authority(lookup: _TaskAuthorityLookup) -> None:
    """Register a canonical task-state lookup consulted for task elevation."""
    if lookup not in _TASK_AUTHORITY_LOOKUPS:
        _TASK_AUTHORITY_LOOKUPS.append(lookup)


def _lookup_canonical_task(task_id: str) -> tuple[bool, str | None, str | None]:
    """Return ``(exists, owner_user_id, status)`` from canonical task authorities."""
    try:
        engine = get_engine()
        if getattr(engine, "_backend", None) is not None:
            record = engine.get_task(task_id)
            if record is not None:
                raw_owner = getattr(record, "user_id", None)
                owner = str(raw_owner) if isinstance(raw_owner, str) and raw_owner else None
                raw_status = getattr(record, "mission_status", None) or getattr(
                    record, "status", None
                )
                status = str(raw_status).lower() if raw_status is not None else None
                return True, owner, status
    except Exception:
        pass
    for lookup in _TASK_AUTHORITY_LOOKUPS:
        try:
            found = lookup(task_id)
        except Exception:
            continue
        if found is not None:
            owner, status = found
            return True, owner, status.lower() if status is not None else None
    return False, None, None


def _elevation_ttl_seconds() -> int:
    """Live elevation TTL for newly issued grants.

    ``HIVE_ELEVATION_TTL_SECONDS`` lets a deployment shorten the window. It can
    only SHORTEN it: the value is clamped to the 15-minute default from above
    and to one second from below, so a stray or hostile env value can never
    extend how long an elevation outlives its task. The clamp is also what the
    authorization browser E2E uses to prove a grant expiring for real.
    """
    raw = os.getenv("HIVE_ELEVATION_TTL_SECONDS", "").strip()
    if not raw:
        return _ELEVATION_TTL_SECONDS
    try:
        requested = int(raw)
    except ValueError:
        return _ELEVATION_TTL_SECONDS
    return max(1, min(requested, _ELEVATION_TTL_SECONDS))


def _elevation_ttl_message(ttl_seconds: int) -> str:
    if ttl_seconds % 60 == 0:
        return f"They expire in {ttl_seconds // 60} minutes or when the task completes."
    return f"They expire in {ttl_seconds} seconds or when the task completes."


_OAUTH_CODE_MAX_LENGTH = 4096
_OAUTH_FAILURE_DETAIL = "OAuth authentication failed"
_OAUTH_LINK_COOKIE_PREFIX = "__Host-hive_oauth_link_"


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    username: str
    password: str


class RegisterBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    username: str
    password: str
    confirm_password: str
    #: A one-time invitation code (#313). Optional because an administrator
    #: may have opened registration outright; when the policy is closed this
    #: is the only thing that makes the attempt succeed.
    invitation_token: str | None = None

    @field_validator("invitation_token")
    @classmethod
    def validate_invitation_token(cls, value: str | None) -> str | None:
        if value is None:
            return None
        token = value.strip()
        if not token:
            return None
        if len(token) > 128:
            raise ValueError("Invitation code is too long.")
        return token

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        name = value.strip()
        if not _USERNAME_RE.match(name):
            msg = "Username must be 3-32 characters (letters, numbers, underscore, hyphen)."
            raise ValueError(msg)
        return name

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return validate_canonical_password(value)

    @model_validator(mode="after")
    def passwords_match(self) -> RegisterBody:
        if self.password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        return self


class ElevateBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    password: str
    permissions: list[str] = Field(default_factory=list)
    task_id: str

    @field_validator("task_id")
    @classmethod
    def validate_task_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or not _TASK_ID_RE.match(cleaned):
            raise ValueError("task_id must be 1-128 safe identifier characters.")
        return cleaned


def _session_now() -> datetime:
    """Return the server clock used for every session decision."""
    return datetime.now(UTC)


def _session_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def _session_expiries(sess: dict[str, Any], now: datetime) -> tuple[datetime, datetime] | None:
    created = _session_timestamp(sess.get("created_at"))
    last_activity = _session_timestamp(sess.get("last_activity_at"))
    if created is None:
        return None
    # Records written before idle expiry shipped are treated as having been
    # active at creation, rather than being granted an unbounded lifetime.
    if last_activity is None:
        last_activity = created
    return (
        created + timedelta(seconds=_SESSION_ABSOLUTE_TTL),
        last_activity + timedelta(seconds=_SESSION_IDLE_TIMEOUT),
    )


def _is_session_record(sess: object) -> TypeGuard[dict[str, Any]]:
    """Whether a record in the sessions store claims to be an auth session.

    The sessions store is a shared KV, not a session-only table: the setup
    wizard keeps its durable one-shot first-run claim (``claimed_at``) and the
    completed-setup config marker (``completed_at``) there, and neither has a
    session shape. Anything without the session shape fails resolution closed
    — and must never be *deleted* by resolution: popping records that do not
    parse as sessions would let any unauthenticated request name a marker in
    its session cookie and evict a one-shot boundary it could never read.
    Eviction is reserved for records that resolve as real sessions.
    """
    return (
        isinstance(sess, dict)
        and isinstance(sess.get("created_at"), str)
        and isinstance(sess.get("user_id"), str)
        and bool(sess["user_id"])
    )


def _resolve_session(
    session_id: str,
    *,
    refresh_activity: bool = False,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Resolve and optionally touch one session as one locked operation.

    The lock makes expiry, revocation, and the sliding timestamp a single
    server-side decision for this process; a late request cannot resurrect an
    expired or revoked record. ``whoami`` deliberately calls this without a
    refresh because it is a health probe, not user activity.
    """
    if not session_id:
        return None
    current = now or _session_now()
    with _SESSION_LOCK:
        sess = stores.sessions.get(session_id)
        if not _is_session_record(sess):
            # Fail closed WITHOUT deleting: the store also holds the setup
            # claim/config markers, and destroying those on an unparseable
            # record would release the first-run one-shot boundary (#1187).
            return None
        expiries = _session_expiries(sess, current)
        if expiries is None or current >= min(expiries):
            stores.sessions.pop(session_id, None)
            return None
        # Deactivation is revocation: remove the opaque session while the
        # account is inactive so reactivation cannot resurrect it.
        user = stores.users.get(sess.get("user_id"))
        if user is None or not user.is_active:
            stores.sessions.pop(session_id, None)
            return None
        if refresh_activity:
            previous = _session_timestamp(sess.get("last_activity_at"))
            # A wall-clock correction must not move activity backwards. The
            # absolute expiry remains anchored to the original creation time.
            # Persist at most once per _SESSION_ACTIVITY_WRITE_INTERVAL_S so
            # authenticated GETs do not cause write amplification on Postgres/SQLite.
            if (
                previous is None
                or (current - previous).total_seconds() >= _SESSION_ACTIVITY_WRITE_INTERVAL_S
            ):
                updated = {**sess, "last_activity_at": current.isoformat()}
                stores.sessions[session_id] = updated
                return updated
        return sess


def _grant_meta(sess: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw = sess.get("elevated_grant_meta", {})
    if not isinstance(raw, dict):
        return {}
    return {
        str(task_id): dict(meta)
        for task_id, meta in raw.items()
        if isinstance(task_id, str) and isinstance(meta, dict)
    }


def _grant_is_unexpired(expiries: object, task_id: str, now: datetime) -> bool:
    """Return True only when ``task_id`` has a valid future ISO expiry."""
    raw_expiry = expiries.get(task_id) if isinstance(expiries, dict) else None
    if not raw_expiry:
        # Missing expiry fails closed — never grant indefinite elevation.
        return False
    try:
        expiry = datetime.fromisoformat(str(raw_expiry))
    except ValueError:
        # A malformed expiry fails closed instead of extending a grant.
        return False
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    return expiry > now


def _resolve_active_task_meta(
    task_id: str,
    meta: dict[str, Any],
    *,
    user_id: str | None,
    is_admin: bool,
) -> dict[str, Any] | None:
    """Verify canonical task existence, ownership, and lifecycle for a grant."""
    task_bound = bool(meta.get("task_bound", False))
    exists, owner, status = _lookup_canonical_task(task_id)
    if task_bound and not exists:
        return None
    if exists:
        if status in _TERMINAL_TASK_STATUSES:
            return None
        if not is_admin and user_id is not None and owner != user_id:
            return None
        meta["task_bound"] = True
    return meta


def _active_grants(
    sess: dict[str, Any],
    *,
    user_id: str | None = None,
    is_admin: bool = False,
) -> tuple[dict[str, list[str]], dict[str, dict[str, Any]]]:
    """Return active, unexpired, non-terminal elevation grants and their metadata.

    # SECURITY-REVIEW: Fail closed on missing/malformed expiry, expired TTL,
    # terminal or deleted canonical tasks, and ownership mismatches (#1239).
    """
    grants = sess.get("elevated_grants", {})
    expiries = sess.get("elevated_grant_expires", {})
    meta_map = _grant_meta(sess)
    now = _session_now()
    active: dict[str, list[str]] = {}
    active_meta: dict[str, dict[str, Any]] = {}
    if not isinstance(grants, dict):
        return active, active_meta
    for task_id, permissions in grants.items():
        if not isinstance(task_id, str) or not _TASK_ID_RE.match(task_id):
            continue
        if not isinstance(permissions, list) or not _grant_is_unexpired(expiries, task_id, now):
            continue
        resolved = _resolve_active_task_meta(
            task_id, dict(meta_map.get(task_id, {})), user_id=user_id, is_admin=is_admin
        )
        if resolved is None:
            continue
        active[task_id] = list(permissions)
        active_meta[task_id] = resolved
    return active, active_meta


def _grant_expiries(sess: dict[str, Any]) -> dict[str, str]:
    expiries = sess.get("elevated_grant_expires", {})
    return (
        {task_id: str(value) for task_id, value in expiries.items()}
        if isinstance(expiries, dict)
        else {}
    )


def verify_task_elevation(
    user: Mapping[str, Any],
    task_id: str,
    permission: str,
) -> tuple[bool, str]:
    """Verify host-authorized task-scoped elevation and canonical task ownership.

    # SECURITY-REVIEW: Enforces #1239 at the HTTP consumption boundary: a
    # client-supplied task_id is never authorization proof by itself; it must
    # match an active, unexpired grant bound to that exact task_id, and any
    # canonical task must be live (non-terminal) and owned by the caller.
    """
    normalized = task_id.strip()
    if not normalized or not _TASK_ID_RE.match(normalized):
        return False, "invalid_task_id"
    if user.get("role") == "admin":
        return True, "admin"
    if permission not in user.get("permissions", []):
        return False, "permission_not_assigned"
    task_grants = user.get("elevated_task_grants", {})
    if not isinstance(task_grants, Mapping) or normalized not in task_grants:
        return False, "task_not_elevated"
    granted_perms = task_grants.get(normalized, ())
    if permission not in granted_perms:
        return False, "permission_not_in_task_grant"
    exists, owner, status = _lookup_canonical_task(normalized)
    if exists:
        if status in _TERMINAL_TASK_STATUSES:
            return False, "terminal_task"
        if owner != user.get("id"):
            return False, "foreign_task"
    elif normalized in user.get("elevated_task_bound", ()):
        return False, "task_missing"
    return True, "granted"


def refresh_session_activity(session_id: str | None) -> bool:
    """Refresh one eligible session, failing closed on concurrent revocation."""
    return _resolve_session(session_id or "", refresh_activity=True) is not None


def _postgres_backend() -> PostgresConductorBackend | None:
    persisted = stores.persistence_backend()
    backend = getattr(persisted, "_backend", None)
    if isinstance(backend, PostgresConductorBackend):
        return backend
    return None


def _expires_at_epoch(sess: dict[str, Any], current: datetime) -> float:
    expiries = _session_expiries(sess, current)
    if expiries is None:
        return 0.0
    return min(expiries).timestamp()


def _build_principal(
    user: HiveAccount, sess: dict[str, Any], current: datetime
) -> dict[str, Any] | None:
    grants, grant_meta = _active_grants(
        sess,
        user_id=user.id,
        is_admin=(user.role == "admin"),
    )
    # SECURITY-REVIEW: Canonical task-bound grants are NEVER flattened into
    # session-wide `elevated_permissions` (#1239). They are only consumable
    # when the request explicitly names that task_id and passes ownership/TTL
    # checks. Non-task operational UI grants still expire by TTL and are
    # rejected whenever a request specifies a different task_id.
    all_elevated: list[str] = []
    for task_id, perms in grants.items():
        if grant_meta.get(task_id, {}).get("task_bound", False):
            continue
        for p in perms:
            if p not in all_elevated:
                all_elevated.append(p)
    expiries = _session_expiries(sess, current)
    if expiries is None:
        return None
    absolute_expires_at, idle_expires_at = expiries
    return {
        "id": user.id,
        "username": user.username,
        "role": user.role,
        "permissions": user.permissions,
        "did": user.did,
        "elevated_permissions": all_elevated,
        "elevated_tasks": list(grants.keys()),
        "elevated_task_grants": {task_id: list(perms) for task_id, perms in grants.items()},
        "elevated_task_bound": sorted(
            task_id for task_id, meta in grant_meta.items() if meta.get("task_bound", False)
        ),
        "elevated_task_expiries": {
            task_id: expiry
            for task_id, expiry in _grant_expiries(sess).items()
            if task_id in grants
        },
        "session_policy": {
            "idle_timeout_seconds": _SESSION_IDLE_TIMEOUT,
            "absolute_ttl_seconds": _SESSION_ABSOLUTE_TTL,
            "idle_expires_at": idle_expires_at.isoformat(),
            "absolute_expires_at": absolute_expires_at.isoformat(),
            "effective_expires_at": min(absolute_expires_at, idle_expires_at).isoformat(),
        },
    }


def get_current_user(
    session_id: str | None,
    *,
    refresh_activity: bool = False,
) -> dict[str, Any] | None:
    if not session_id:
        return None
    current = _session_now()
    sess = _resolve_session(session_id, refresh_activity=refresh_activity, now=current)
    if sess is None:
        return None
    user = stores.users.get(sess["user_id"])
    if user is None or not user.is_active:
        return None
    return _build_principal(user, sess, current)


async def _maybe_touch_session_postgres(
    backend: PostgresConductorBackend,
    session_id: str,
    sess: dict[str, Any],
    current: datetime,
) -> dict[str, Any] | None:
    """Record activity on a session, or return ``None`` if the session is gone.

    The update is conditional, so it also matches nothing when a peer pod
    recorded activity a moment ago. It cannot say which of the two happened, so
    when it matches nothing the row is read again: still there means a peer got
    there first (and its newer state is what this request should see), missing
    means the session was ended elsewhere and must not be served from a copy
    this pod already holds.
    """
    previous = _session_timestamp(sess.get("last_activity_at"))
    if (
        previous is not None
        and (current - previous).total_seconds() < _SESSION_ACTIVITY_WRITE_INTERVAL_S
    ):
        return sess
    activity_iso = current.isoformat()
    updated = {**sess, "last_activity_at": activity_iso}
    cutoff_epoch = (current - timedelta(seconds=_SESSION_ACTIVITY_WRITE_INTERVAL_S)).timestamp()
    touched = await backend.touch_session_activity(
        session_id,
        activity_epoch=current.timestamp(),
        activity_iso=activity_iso,
        expires_at=_expires_at_epoch(updated, current),
        previous_activity_cutoff_epoch=cutoff_epoch,
    )
    if touched:
        return updated
    reread = await backend.get_session_with_user(session_id)
    if reread is None or not _is_session_record(reread[0]):
        return None
    return dict(reread[0])


async def _load_session_and_user(
    backend: PostgresConductorBackend, session_id: str
) -> tuple[dict[str, Any], HiveAccount, CachedPrincipal | None] | None:
    """Return the session and its user from the principal cache or PostgreSQL.

    The third item is the cache entry they were served from, or ``None`` when
    they were just read from PostgreSQL.
    """
    cache = get_session_principal_cache()
    cached = cache.get(session_id)
    if cached is not None:
        sess = dict(cached.session)
        if not cached.user_active or not _is_session_record(sess):
            cache.evict_session(session_id)
            return None
        try:
            return sess, HiveAccount.model_validate(cached.user_payload), cached
        except Exception:
            cache.evict_session(session_id)
            return None
    loaded = await backend.get_session_with_user(session_id)
    if loaded is None:
        return None
    sess_raw, user_raw = loaded
    if not _is_session_record(sess_raw):
        return None
    try:
        return dict(sess_raw), HiveAccount.model_validate(user_raw), None
    except Exception:
        return None


async def get_current_user_async(
    session_id: str | None,
    *,
    refresh_activity: bool = False,
) -> dict[str, Any] | None:
    if not session_id:
        return None
    backend = _postgres_backend()
    if backend is None:
        return get_current_user(session_id, refresh_activity=refresh_activity)

    current = _session_now()
    cache = get_session_principal_cache()
    stamp = cache.begin_read()
    loaded = await _load_session_and_user(backend, session_id)
    if loaded is None:
        return None
    sess, user, served = loaded

    expiries = _session_expiries(sess, current)
    if expiries is None or current >= min(expiries) or not user.is_active:
        cache.evict_session(session_id)
        await backend.delete_session(session_id)
        return None
    if refresh_activity:
        touched_session = await _maybe_touch_session_postgres(backend, session_id, sess, current)
        if touched_session is None:
            cache.evict_session(session_id)
            return None
        sess = touched_session

    principal = await _run_store_op(lambda: _build_principal(user, sess, current))
    if principal is None:
        cache.evict_session(session_id)
        return None
    cache.put(
        session_id,
        principal=principal,
        session=sess,
        user_payload=user.model_dump(mode="json"),
        user_active=user.is_active,
        user_id=user.id,
        stamp=stamp,
        served=served,
    )
    return principal


async def refresh_session_activity_async(session_id: str | None) -> bool:
    if not session_id:
        return False
    return (await get_current_user_async(session_id, refresh_activity=True)) is not None


def user_has_permission(session_id: str | None, perm: str) -> bool:
    if not session_id:
        return False
    sess = _resolve_session(session_id)
    if sess is None:
        return False
    user = stores.users.get(sess["user_id"])
    if user is None or not user.is_active:
        return False
    return bool(user.has_permission(perm))


def _cookie_secure() -> bool:
    """Read the Secure flag at call time, not import time, so tests and
    deployments can set SESSION_COOKIE_SECURE without re-importing this module."""
    return bool(get_settings().session_cookie_secure)


def _cookie_samesite() -> Literal["lax", "strict", "none"]:
    """Read SameSite at call time, for the same reason as Secure (#369).

    Configurable rather than the hardcoded `"lax"` it was, because a deployment
    that fronts the Conductor with nothing cross-site wants `strict` and had no
    way to ask for it. The default stays `lax`, which is what makes an emailed
    link to a Conductor page work.
    """
    return get_settings().session_cookie_samesite


def _human_auth_policy() -> HumanAuthModePolicy:
    return HumanAuthModePolicy(mode=get_settings().human_auth_mode)


def _username_taken(username: str) -> bool:
    # This is an indexed lookup, retained as the policy-facing availability
    # helper. It is only advisory: the atomic account allocation below is the
    # authority under concurrency.
    return username_registry.is_claimed(username)


def _issue_session(user: Any, response: Response) -> dict[str, Any]:
    # SECURITY-REVIEW: This is the canonical Hive authentication/session
    # issuance boundary used by both password and verified OAuth login.
    session_id = str(uuid4())
    issued_at = _session_now()
    with _SESSION_LOCK:
        stores.sessions[session_id] = {
            "user_id": user.id,
            "username": user.username,
            "role": user.role,
            "permissions": user.permissions,
            "elevated_grants": {},
            "elevated_grant_expires": {},
            "elevated_grant_meta": {},
            "created_at": issued_at.isoformat(),
            "last_activity_at": issued_at.isoformat(),
        }
    response.set_cookie(
        key=_SESSION_COOKIE,
        value=session_id,
        max_age=_COOKIE_MAX_AGE,
        httponly=True,
        samesite=_cookie_samesite(),
        secure=_cookie_secure(),
        path="/",
    )
    return {
        "ok": True,
        "user": {
            "id": user.id,
            "username": user.username,
            "role": user.role,
            "permissions": user.permissions,
            "did": user.did,
        },
    }


def revoke_task_elevation(session_id: str, task_id: str) -> None:
    owner_id: str | None = None
    with _SESSION_LOCK:
        if session_id not in stores.sessions:
            return
        sess = stores.sessions[session_id]
        if not _is_session_record(sess):
            return
        raw_grants = sess.get("elevated_grants", {})
        grants = dict(raw_grants) if isinstance(raw_grants, dict) else {}
        expiries = _grant_expiries(sess)
        meta = _grant_meta(sess)
        changed = False
        if task_id in grants:
            del grants[task_id]
            changed = True
        if task_id in expiries:
            expiries.pop(task_id, None)
            changed = True
        if task_id in meta:
            meta.pop(task_id, None)
            changed = True
        if changed:
            stores.sessions[session_id] = {
                **sess,
                "elevated_grants": grants,
                "elevated_grant_expires": expiries,
                "elevated_grant_meta": meta,
            }
            raw_owner = sess.get("user_id")
            if isinstance(raw_owner, str) and raw_owner:
                owner_id = raw_owner
    if owner_id:
        publish_user_event(
            "permissions.changed",
            owner_id,
            detail={"action": "elevation_revoked", "task_id": task_id[:64]},
        )


def revoke_task_elevation_for_task(task_id: str) -> int:
    """Revoke elevation for ``task_id`` across every active session (#1239)."""
    # One read of every session, taking no lock: on PostgreSQL each ``get`` is a
    # database round trip, and holding the process-wide session lock across a
    # row-by-row walk stalled every sign-in on the pod behind it. The lock is
    # taken only for the few sessions that hold the grant, and
    # ``revoke_task_elevation`` re-reads each one under it before writing.
    holders = [
        session_id
        for session_id, sess in list(stores.sessions.items())
        if _is_session_record(sess)
        and isinstance(sess.get("elevated_grants"), dict)
        and task_id in sess["elevated_grants"]
    ]
    for session_id in holders:
        revoke_task_elevation(session_id, task_id)
    return len(holders)


def _normalized_oauth_provider(provider: str) -> str:
    # SECURITY-REVIEW: the provider path segment is untrusted. The returned
    # value is a configured provider key or the literal "unknown" — never the
    # request bytes. Cookie names and audit targets are built from it, so no
    # attacker-chosen string can reach a Set-Cookie name (CodeQL
    # py/cookie-injection #4560) or an audit record. Configured keys are
    # lowercase URL-safe slugs by the settings validator, and the middleware
    # enforces the same configured-provider allowlist before an anonymous
    # request reaches these routes.
    for configured in get_settings().oauth_providers:
        if configured == provider:
            return configured
    return "unknown"


def _oauth_link_cookie_name(provider: str) -> str:
    return f"{_OAUTH_LINK_COOKIE_PREFIX}{provider}"


async def _charge_oauth_start(request: Request) -> None:
    """Count each anonymous state allocation before it can reach the store."""
    # SECURITY-REVIEW: This anonymous authentication boundary trusts only the
    # canonical proxy-aware client key and charges before allocating state.
    client_key = _client_key(request)
    decision = _OAUTH_START_THROTTLE.check(
        client_key=client_key,
        account=_OAUTH_START_ACCOUNT,
    )
    if decision.delay_seconds:
        await asyncio.sleep(decision.delay_seconds)
    if not decision.allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Wait a few minutes and try again.",
            headers={"Retry-After": "60"},
        )
    shared_allowed, retry_after = await _check_shared_rate_limit(
        "oauth_start",
        client_key=client_key,
        account=_OAUTH_START_ACCOUNT,
        limits=_OAUTH_START_LIMITS,
    )
    if not shared_allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Wait a few minutes and try again.",
            headers={"Retry-After": str(retry_after)},
        )
    # AuthThrottle calls this a failure because password routes charge only
    # failed credentials. A start is itself the bounded resource spend, so
    # every allowed allocation is charged.
    _OAUTH_START_THROTTLE.record_failure(
        client_key=client_key,
        account=_OAUTH_START_ACCOUNT,
    )


async def _charge_oauth_callback(request: Request) -> None:
    """Count each anonymous callback before it can reach audit or state work."""
    # SECURITY-REVIEW: This anonymous authentication boundary trusts only the
    # canonical proxy-aware client key and charges before audit amplification.
    client_key = _client_key(request)
    decision = _OAUTH_CALLBACK_THROTTLE.check(
        client_key=client_key,
        account=_OAUTH_CALLBACK_ACCOUNT,
    )
    if decision.delay_seconds:
        await asyncio.sleep(decision.delay_seconds)
    if not decision.allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Wait a few minutes and try again.",
            headers={"Retry-After": "60"},
        )
    shared_allowed, retry_after = await _check_shared_rate_limit(
        "oauth_callback",
        client_key=client_key,
        account=_OAUTH_CALLBACK_ACCOUNT,
        limits=_OAUTH_START_LIMITS,
    )
    if not shared_allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Wait a few minutes and try again.",
            headers={"Retry-After": str(retry_after)},
        )
    _OAUTH_CALLBACK_THROTTLE.record_failure(
        client_key=client_key,
        account=_OAUTH_CALLBACK_ACCOUNT,
    )


async def _charge_oauth_convert(request: Request) -> None:
    """Count each explicit conversion attempt before any ticket or state work."""
    # SECURITY-REVIEW: Anonymous authentication boundary; charges the canonical
    # proxy-aware client key before the ticket lookup so an unbounded stream of
    # attempts cannot use it as an amplifier. The ticket itself is a bearer
    # proof and is never written to the audit log.
    client_key = _client_key(request)
    decision = _OAUTH_CALLBACK_THROTTLE.check(
        client_key=client_key,
        account=_OAUTH_CONVERT_ACCOUNT,
    )
    if decision.delay_seconds:
        await asyncio.sleep(decision.delay_seconds)
    if not decision.allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Wait a few minutes and try again.",
            headers={"Retry-After": "60"},
        )
    _OAUTH_CALLBACK_THROTTLE.record_failure(
        client_key=client_key,
        account=_OAUTH_CONVERT_ACCOUNT,
    )


def _audit_oauth_failure(provider: str, failure: OAuthLoginDenied) -> None:
    normalized_provider = _normalized_oauth_provider(provider)
    detail = {
        "provider": normalized_provider,
        "stage": failure.stage,
        "reason": failure.reason,
    }
    if failure.subject is not None:
        detail["subject"] = failure.subject
    if failure.local_user_id is not None:
        detail["local_user_id"] = failure.local_user_id
    log_audit(
        "auth.oauth.failed",
        failure.local_user_id or "oauth",
        target=normalized_provider,
        detail=detail,
        severity="warning",
    )


def _oauth_response_headers(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _clear_oauth_state_cookie(response: Response, provider: str) -> None:
    safe_provider = _normalized_oauth_provider(provider)
    response.set_cookie(
        key=oauth_state_cookie_name(safe_provider),
        value="",
        max_age=0,
        expires=0,
        path="/",
        httponly=True,
        secure=True,
        samesite="lax",
    )


def _clear_oauth_link_cookie(response: Response, provider: str) -> None:
    safe_provider = _normalized_oauth_provider(provider)
    response.set_cookie(
        key=_oauth_link_cookie_name(safe_provider),
        value="",
        max_age=0,
        expires=0,
        path="/",
        httponly=True,
        secure=True,
        samesite="lax",
    )


def _clear_oauth_conversion_cookie(response: Response, provider: str) -> None:
    safe_provider = _normalized_oauth_provider(provider)
    response.set_cookie(
        key=oauth_conversion_cookie_name(safe_provider),
        value="",
        max_age=0,
        expires=0,
        path="/",
        httponly=True,
        secure=True,
        samesite="lax",
    )


def _oauth_failure_response(provider: str, failure: OAuthLoginDenied) -> Response:
    _audit_oauth_failure(provider, failure)
    content: dict[str, object] = {"detail": _OAUTH_FAILURE_DETAIL}
    # M7/B1 #2714: a verified-but-unlinked identity may be offered explicit
    # conversion. Only an opaque ticket handle reaches the browser — here and
    # in an HttpOnly `__Host-` cookie carrying the same value — never the
    # subject; the identity is read back server-side when the ticket is
    # presented. The two copies are compared at conversion time, so a handle
    # lifted from a response body alone converts nothing.
    ticket = (
        failure.conversion_ticket
        if failure.reason == "unlinked_identity" and failure.conversion_ticket is not None
        else None
    )
    if ticket is not None:
        content["conversion_ticket"] = ticket
        content["conversion_expires_in"] = OAUTH_CONVERSION_TTL_SECONDS
    response = JSONResponse(status_code=401, content=content)
    if ticket is not None:
        response.set_cookie(
            key=oauth_conversion_cookie_name(_normalized_oauth_provider(provider)),
            value=ticket,
            max_age=OAUTH_CONVERSION_TTL_SECONDS,
            httponly=True,
            secure=True,
            samesite="lax",
            path="/",
        )
    else:
        _clear_oauth_conversion_cookie(response, provider)
    _clear_oauth_state_cookie(response, provider)
    _clear_oauth_link_cookie(response, provider)
    return _oauth_response_headers(response)


def _single_callback_value(request: Request, name: str, max_length: int) -> str | None:
    values = request.query_params.getlist(name)
    if len(values) != 1 or not values[0] or len(values[0]) > max_length:
        return None
    return values[0]


@router.get("/oauth/{provider}/start")
async def oauth_start(provider: str, request: Request) -> Response:
    """Begin fixed-redirect Authorization Code + PKCE login."""
    await _charge_oauth_start(request)
    if not _human_auth_policy().oauth_provider_enabled(provider):
        return _oauth_failure_response(
            provider,
            OAuthLoginDenied(stage="configuration", reason="unknown_provider"),
        )
    try:
        service = get_oauth_login_service()
        authorization_url, state = await service.start(provider)
    except OAuthLoginDenied as failure:
        return _oauth_failure_response(provider, failure)
    except Exception:
        return _oauth_failure_response(
            provider,
            OAuthLoginDenied(stage="configuration", reason="missing"),
        )

    response = RedirectResponse(authorization_url, status_code=303)
    safe_provider = _normalized_oauth_provider(provider)
    response.set_cookie(
        key=oauth_state_cookie_name(safe_provider),
        value=state,
        max_age=OAUTH_STATE_TTL_SECONDS,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return _oauth_response_headers(response)


@router.post("/oauth/{provider}/link/start")
async def oauth_link_start(
    provider: str,
    request: Request,
    hive_session: str | None = Cookie(None),
) -> Response:
    """Start an explicit provider-link flow for the authenticated Hive user."""
    await _charge_oauth_start(request)
    current = await _run_store_op(lambda: get_current_user(hive_session))
    if current is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not _human_auth_policy().oauth_provider_enabled(provider):
        return _oauth_failure_response(
            provider,
            OAuthLoginDenied(stage="configuration", reason="unknown_provider"),
        )
    try:
        service = get_oauth_login_service()
        authorization_url, state = await service.start(provider)
    except OAuthLoginDenied as failure:
        return _oauth_failure_response(provider, failure)
    except Exception:
        return _oauth_failure_response(
            provider,
            OAuthLoginDenied(stage="configuration", reason="missing"),
        )

    response = RedirectResponse(authorization_url, status_code=303)
    safe_provider = _normalized_oauth_provider(provider)
    response.set_cookie(
        key=oauth_state_cookie_name(safe_provider),
        value=state,
        max_age=OAUTH_STATE_TTL_SECONDS,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    # Marker only. The authoritative link target is re-resolved from the
    # authenticated hive_session at callback time; no user id is client-carried.
    response.set_cookie(
        key=_oauth_link_cookie_name(safe_provider),
        value="1",
        max_age=OAUTH_STATE_TTL_SECONDS,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return _oauth_response_headers(response)


async def _oauth_provider_error_callback(provider: str, request: Request) -> Response:
    """Consume a failed authorization response's state, then fail closed.

    The state must still be burned even when the provider reports `error`:
    otherwise a denied authorization leaves a pending state that could be
    replayed against a later attempt.
    """
    state = _single_callback_value(request, "state", OAUTH_STATE_MAX_LENGTH)
    if state is None:
        return _oauth_failure_response(
            provider,
            OAuthLoginDenied(stage="state", reason="missing"),
        )
    safe_provider = _normalized_oauth_provider(provider)
    browser_state = request.cookies.get(oauth_state_cookie_name(safe_provider))
    try:
        service = get_oauth_login_service()
        await service.consume_failed_callback(
            provider=provider,
            state=state,
            browser_state=browser_state,
        )
    except OAuthLoginDenied as failure:
        return _oauth_failure_response(provider, failure)
    except Exception:
        return _oauth_failure_response(
            provider,
            OAuthLoginDenied(stage="provider", reason="provider_rejected"),
        )
    return _oauth_failure_response(
        provider,
        OAuthLoginDenied(stage="provider", reason="provider_rejected"),
    )


@router.get("/oauth/{provider}/callback")
async def oauth_callback(provider: str, request: Request) -> Response:
    """Verify an OIDC callback and issue or link the existing Hive identity."""
    # SECURITY-REVIEW: OAuth query/cookie values are untrusted authentication
    # inputs. They are bounded, browser-bound, single-use, and never logged.
    await _charge_oauth_callback(request)
    if not _human_auth_policy().oauth_provider_enabled(provider):
        return _oauth_failure_response(
            provider,
            OAuthLoginDenied(stage="configuration", reason="unknown_provider"),
        )
    if request.query_params.getlist("error"):
        return await _oauth_provider_error_callback(provider, request)

    code = _single_callback_value(request, "code", _OAUTH_CODE_MAX_LENGTH)
    state = _single_callback_value(request, "state", OAUTH_STATE_MAX_LENGTH)
    if code is None or state is None:
        return _oauth_failure_response(
            provider,
            OAuthLoginDenied(
                stage="exchange" if code is None else "state",
                reason="missing",
            ),
        )

    safe_provider = _normalized_oauth_provider(provider)
    browser_state = request.cookies.get(oauth_state_cookie_name(safe_provider))
    link_requested = request.cookies.get(_oauth_link_cookie_name(safe_provider)) == "1"
    try:
        service = get_oauth_login_service()
        if link_requested:
            current = await _run_store_op(
                lambda: get_current_user(request.cookies.get(_SESSION_COOKIE))
            )
            if current is None:
                raise OAuthLoginDenied(stage="identity", reason="unknown_user")
            result = await service.link_authenticated_user(
                provider=provider,
                code=code,
                state=state,
                browser_state=browser_state,
                user_id=current["id"],
            )
        else:
            result = await service.authenticate(
                provider=provider,
                code=code,
                state=state,
                browser_state=browser_state,
            )
    except OAuthLoginDenied as failure:
        return _oauth_failure_response(provider, failure)
    except Exception:
        return _oauth_failure_response(
            provider,
            OAuthLoginDenied(stage="provider", reason="provider_rejected"),
        )

    response = RedirectResponse(service.success_path, status_code=303)
    if link_requested:
        log_audit(
            "auth.oauth.link.complete",
            result.user.id,
            target=result.provider,
            detail={
                "provider": result.provider,
                "stage": "identity",
                "reason": "success",
                "subject": result.subject,
                "local_user_id": result.user.id,
            },
        )
    else:
        await _run_store_op(lambda: _issue_session(result.user, response))
        log_audit(
            "auth.oauth.login",
            result.user.id,
            target=result.provider,
            detail={
                "provider": result.provider,
                "stage": "session",
                "reason": "success",
                "subject": result.subject,
                "local_user_id": result.user.id,
            },
        )
    _clear_oauth_state_cookie(response, provider)
    _clear_oauth_link_cookie(response, provider)
    return _oauth_response_headers(response)


def _audit_conversion_failure(provider: str, failure: OAuthLoginDenied) -> None:
    normalized_provider = _normalized_oauth_provider(provider)
    detail: dict[str, object] = {
        "provider": normalized_provider,
        "stage": failure.stage,
        "reason": failure.reason,
    }
    if failure.subject is not None:
        detail["subject"] = failure.subject
    log_audit(
        "auth.external.convert.failed",
        failure.subject or "convert",
        target=normalized_provider,
        detail=detail,
        severity="warning",
    )


def _conversion_http_failure(failure: OAuthLoginDenied, invitation: bool) -> HTTPException:
    # Reasons mirror `/register`: the policy answer is uniform (an enumeration
    # oracle #366 closed), and the machine-readable reason stays in the audit.
    if failure.stage == "state":
        # Unknown, expired, replayed, or other-provider ticket.
        return HTTPException(status_code=401, detail="Conversion failed")
    if failure.reason == "registration_refused":
        if invitation:
            return HTTPException(status_code=403, detail="Invalid or expired invitation.")
        return HTTPException(status_code=403, detail="Registration is closed on this hive.")
    if failure.reason in ("link_conflict", "username_allocation_failed"):
        return HTTPException(status_code=409, detail=f"Conversion failed: {failure.reason}")
    if failure.reason == "workspace_creation_failed":
        return HTTPException(status_code=503, detail="Conversion could not complete; please retry.")
    return HTTPException(status_code=400, detail=f"Conversion failed: {failure.reason}")


class ConvertExternalPrincipalBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # The opaque handle from the unlinked-identity callback response. The
    # verified identity is held server-side; no identity field is accepted.
    ticket: str = Field(min_length=1, max_length=OAUTH_CONVERSION_TICKET_MAX_LENGTH)
    # Presented to the durable registration policy exactly as on `/register`.
    invitation_token: str | None = Field(default=None, max_length=128)


@router.post("/oauth/{provider}/convert")
async def convert_external_principal(
    provider: str,
    body: ConvertExternalPrincipalBody,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """Explicit progressive account conversion for an external principal.

    Consents to a new isolated account for the identity a callback verified
    and held server-side (M7/B1 #2714). The request proves both halves of the
    browser binding — the ticket in the body and the same value in the HttpOnly
    cookie the callback set — and admission is the durable registration
    policy. On success the account is ``role="user"`` with no permissions, the
    identity is linked to it, it owns one isolated personal default Workspace,
    and an ordinary ``hive_session`` is issued. Declining (never calling this)
    leaves the callback's refusal in place and nothing else.
    """
    await _charge_oauth_convert(request)
    if not _human_auth_policy().oauth_provider_enabled(provider):
        raise HTTPException(status_code=403, detail="OAuth provider not enabled")

    # SECURITY-REVIEW: the ticket is an untrusted bearer value. It is bounded
    # by the model, compared in constant time against the browser-bound copy,
    # and never logged.
    browser_ticket = request.cookies.get(
        oauth_conversion_cookie_name(_normalized_oauth_provider(provider))
    )
    if browser_ticket is None or not hmac.compare_digest(
        browser_ticket.encode("utf-8"), body.ticket.encode("utf-8")
    ):
        failure = OAuthLoginDenied(stage="state", reason="invalid")
        _audit_conversion_failure(provider, failure)
        raise _conversion_http_failure(failure, bool(body.invitation_token)) from None

    try:
        service = get_oauth_login_service()
        result = await service.convert_external_principal(
            provider=provider,
            ticket=body.ticket,
            invitation_token=body.invitation_token,
        )
    except OAuthLoginDenied as failure:
        _audit_conversion_failure(provider, failure)
        raise _conversion_http_failure(failure, bool(body.invitation_token)) from failure
    except Exception:
        log_audit(
            "auth.external.convert.failed",
            "convert",
            target=_normalized_oauth_provider(provider),
            detail={"provider": _normalized_oauth_provider(provider), "reason": "internal_error"},
            severity="warning",
        )
        raise HTTPException(status_code=500, detail="Conversion failed") from None

    session_result = await _run_store_op(lambda: _issue_session(result.user, response))
    _clear_oauth_conversion_cookie(response, provider)
    _oauth_response_headers(response)
    # ``workspace_id`` is set only when this call created the account and its
    # personal default Workspace; an identity that was already linked is simply
    # signed into its existing account, whose default follows the ordinary
    # create-on-first-need lifecycle.
    return {
        "ok": True,
        "user": session_result["user"],
        "workspace_created": result.workspace_id is not None,
        "workspace_id": result.workspace_id,
    }


@router.post("/register")
async def register(body: RegisterBody, request: Request, response: Response) -> dict[str, Any]:
    # SECURITY-REVIEW: public signup creates role=user only; passwords hashed with Argon2id.
    #
    # Throttled before the availability check and before hashing (#366).
    # Registration hashes unconditionally on the success path, so it is the
    # same 64 MiB primitive as login, reachable by the same anonymous caller —
    # and it also creates rows, so an unbounded stream is a storage attack as
    # well as a memory one.
    await _enforce(_REGISTER_THROTTLE, request, body.username, "register")
    # #313: the durable policy decides, and it fails closed — no record,
    # unreadable record, or an instance still mid-bootstrap all read as
    # "closed". The old gate here was `len(stores.users) > 0`, which meant
    # finishing setup turned public signup ON forever; this is the inversion
    # of that. Reasons stay uniform in the response (an enumeration oracle
    # #366 closed for login); the machine-readable reason goes to the audit
    # log, where a defender can read it and an attacker cannot.
    decision = await _run_store_op(
        lambda: registration_policy.evaluate_registration(body.invitation_token)
    )
    if not decision.allowed:
        log_audit(
            "register_blocked",
            body.username,
            detail={"reason": decision.reason},
            severity="warning",
        )
        if body.invitation_token:
            raise HTTPException(status_code=403, detail="Invalid or expired invitation.")
        raise HTTPException(status_code=403, detail="Registration is closed on this hive.")
    # Handle invitation redemption before password hashing to avoid wasted work
    # on invalid invitations. The redemption is atomic via JsonStore.put_if_absent.
    if (
        body.invitation_token is not None
        and decision.reason == "invitation"
        and not await _run_store_op(
            lambda: registration_policy.redeem_invitation(
                body.invitation_token or "", username=body.username
            )
        )
    ):
        log_audit(
            "register_blocked",
            body.username,
            detail={"reason": "invitation_race"},
            severity="warning",
        )
        raise HTTPException(status_code=403, detail="Invalid or expired invitation.")
    # Allocate username and create user atomically.
    user_id = str(uuid4())
    password_hash = await _hash_password_offloaded(body.password)
    now_ts = datetime.now(UTC)
    user = HiveAccount(
        id=user_id,
        username=body.username,
        password_hash=password_hash,
        role="user",
        is_active=True,
        permissions=[],
        did=None,
        created_at=now_ts,
    )
    try:
        await _run_store_op(lambda: username_registry.create_users([user]))
    except username_registry.UsernameTakenError as exc:
        _REGISTER_THROTTLE.record_failure(client_key=_client_key(request), account=body.username)
        raise HTTPException(status_code=409, detail="Username is already taken.") from exc
    except username_registry.UsernameAllocationError as exc:
        raise HTTPException(
            status_code=503,
            detail="Account could not be durably allocated; please retry.",
        ) from exc
    if decision.reason == "invitation":
        log_audit(
            "registration_invitation_redeemed",
            body.username,
            target=decision.invitation_id,
            detail={"invitation_id": decision.invitation_id},
        )
    log_audit("user_register", body.username, target=user_id)
    result = await _run_store_op(lambda: _issue_session(user, response))
    return result


@router.post("/login")
async def login(body: LoginBody, request: Request, response: Response) -> dict[str, Any]:
    await _enforce(_LOGIN_THROTTLE, request, body.username, "login")
    policy = _human_auth_policy()
    if not policy.ordinary_password_login_enabled:
        log_audit(
            "login_auth_mode_denied",
            "password",
            target=policy.mode,
            severity="warning",
        )
        raise HTTPException(
            status_code=403, detail="Password login is disabled for this deployment."
        )

    # Find the account first, then ALWAYS verify exactly once — against a decoy
    # when there is no account (#366). The previous form was:
    #
    #     if user.username == body.username and user.verify_password(...)
    #
    # and `and` short-circuits, so an unknown username never reached Argon2.
    # Measured: 87.6 ms for a known username with the wrong password, ~0 ms for
    # an unknown one. Four orders of magnitude, readable from one request.
    # Username identity is resolved through the canonical claim index. A
    # quarantined historical duplicate therefore fails closed rather than
    # selecting whichever user a storage iteration happens to return.
    match = await _run_store_op(lambda: username_registry.resolve(body.username))
    verified = await _equal_cost_verify_offloaded(
        body.password, match.password_hash if match else None
    )

    if match is not None and verified:
        if not match.is_active:
            # A disabled account is told apart from a wrong password on
            # purpose: the person holding the right credential needs to know
            # why they are out, and they have already proved they own it.
            log_audit("login_disabled", match.username, severity="warning")
            raise HTTPException(status_code=403, detail="Account disabled")
        if needs_rehash(match.password_hash):
            rehashed = await _hash_password_offloaded(body.password)

            def _update_rehash(
                user_obj: HiveAccount = match, new_hash: str = rehashed
            ) -> HiveAccount:
                updated_user = user_obj.model_copy(update={"password_hash": new_hash})
                stores.users[user_obj.id] = updated_user
                return updated_user

            match = await _run_store_op(_update_rehash)
        client_key = _client_key(request)
        _LOGIN_THROTTLE.record_success(client_key=client_key, account=body.username)
        await _reset_shared_rate_limit(
            "login",
            client_key=client_key,
            account=body.username,
            limits=getattr(_LOGIN_THROTTLE, "_limits", None),
        )
        log_audit("login", match.username)
        return await _run_store_op(lambda: _issue_session(match, response))

    _LOGIN_THROTTLE.record_failure(client_key=_client_key(request), account=body.username)
    log_audit("login_failed", body.username, severity="warning")
    raise HTTPException(status_code=401, detail="Invalid credentials")


@router.post("/logout")
def logout(response: Response, hive_session: str | None = Cookie(None)) -> dict[str, Any]:
    invalidated_user_id: str | None = None
    if hive_session:
        with _SESSION_LOCK:
            user_info = _resolve_session(hive_session)
            actor = user_info.get("username", "unknown") if user_info else "unknown"
            # Pop only what resolved as a live session: the pop keys off the
            # raw presented cookie value, which any caller can name, while the
            # store also holds the setup claim/config markers — deleting those
            # on an unresolvable cookie would let a request evict a one-shot
            # boundary it could never read. Expired or revoked sessions are
            # already evicted by the resolution above, so real sessions are
            # invalidated here exactly as before.
            if user_info is not None:
                stores.sessions.pop(hive_session, None)
                raw_uid = user_info.get("user_id")
                if isinstance(raw_uid, str) and raw_uid:
                    invalidated_user_id = raw_uid
        log_audit("logout", actor)
        if hive_session:
            get_session_principal_cache().evict_session(hive_session)
        if invalidated_user_id:
            publish_user_event(
                "session.invalidated",
                invalidated_user_id,
                detail={"reason": "logout"},
            )
    # A cookie is only cleared when the delete matches the attributes it was set
    # with. Dropping path/secure/samesite here left the original cookie in place
    # on any deployment where they differed, so `logout` returned ok:true while
    # the browser kept sending a session id the server had already discarded —
    # harmless today only because `stores.sessions.pop` above invalidates it
    # server-side too.
    response.delete_cookie(
        key=_SESSION_COOKIE,
        path="/",
        httponly=True,
        samesite=_cookie_samesite(),
        secure=_cookie_secure(),
    )
    return {"ok": True}


@router.get("/whoami")
def whoami(response: Response, hive_session: str | None = Cookie(None)) -> dict[str, Any]:
    # Intentionally observational: the SPA may call this during restoration,
    # but a health check must not keep an unattended session alive.
    response.headers["Cache-Control"] = "no-store"
    user = get_current_user(hive_session, refresh_activity=False)
    if user is None:
        return {"authenticated": False}
    return {"authenticated": True, "user": user}


@router.get("/capabilities")
def capabilities(response: Response, hive_session: str | None = Cookie(None)) -> dict[str, Any]:
    """Return the live effective policy used by the HTTP authorization gate.

    This is intentionally a fresh, no-store projection. The frontend may use it
    for convenience, but it cannot grant access: AuthMiddleware evaluates the
    same policy again on every request.
    """
    user = get_current_user(hive_session)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    response.headers["Cache-Control"] = "no-store"
    return authorization.capability_snapshot(user)


@router.post("/elevate")
async def elevate(
    body: ElevateBody, request: Request, hive_session: str | None = Cookie(None)
) -> dict[str, Any]:
    if not hive_session:
        raise HTTPException(status_code=401, detail="No session")
    sess = await _run_store_op(lambda: _resolve_session(hive_session))
    if sess is None:
        raise HTTPException(status_code=401, detail="No session")
    user = await _run_store_op(lambda: stores.users.get(sess["user_id"]))

    # Bounded separately and far more tightly than login (#366). This is only
    # reachable with a valid session, so the budget is not about anonymous
    # guessing — it is about stopping a *stolen* session from grinding against
    # the privilege check that stands between it and elevated permissions. A
    # legitimate user elevates rarely, so a small budget costs them nothing.
    #
    # Keyed on the session rather than the username: two people are not
    # sharing a session, and keying on the account would let one compromised
    # session lock out the real owner's other ones. The key is a hash of the
    # session id, never the id itself: it reaches the shared rate-limit store
    # and the audit log, and neither may hold a value that works as a cookie.
    throttle_account = session_token_hash(hive_session)
    await _enforce(_ELEVATE_THROTTLE, request, throttle_account, "elevate")

    verified = await _equal_cost_verify_offloaded(
        body.password, user.password_hash if user else None
    )
    client_key = _client_key(request)
    if user is None or not verified:
        # Equal cost here too: a session whose user row has been deleted must
        # not answer faster than one whose password is merely wrong.
        _ELEVATE_THROTTLE.record_failure(client_key=client_key, account=throttle_account)
        log_audit("elevate_failed", sess.get("username", "unknown"), severity="warning")
        raise HTTPException(status_code=401, detail="Invalid password")
    _ELEVATE_THROTTLE.record_success(client_key=client_key, account=throttle_account)
    await _reset_shared_rate_limit(
        "elevate",
        client_key=client_key,
        account=throttle_account,
        limits=getattr(_ELEVATE_THROTTLE, "_limits", None),
    )

    requested = body.permissions if body.permissions else list(user.permissions)
    granted = [p for p in requested if user.has_permission(p)]
    if body.permissions and not granted:
        raise HTTPException(
            status_code=403,
            detail="None of the requested permissions are assigned to your account",
        )

    # SECURITY-REVIEW: Validate canonical task ownership and non-terminal
    # lifecycle before issuing a task elevation grant (#1239).
    exists, owner, status = await _run_store_op(lambda: _lookup_canonical_task(body.task_id))
    if exists:
        if user.role != "admin" and owner != user.id:
            log_audit(
                "elevate_denied",
                user.username,
                target=body.task_id,
                detail={"reason": "foreign_task"},
                severity="warning",
            )
            raise HTTPException(status_code=403, detail="Task elevation denied.")
        if status in _TERMINAL_TASK_STATUSES:
            log_audit(
                "elevate_denied",
                user.username,
                target=body.task_id,
                detail={"reason": "terminal_task"},
                severity="warning",
            )
            raise HTTPException(
                status_code=403,
                detail="Cannot elevate permissions for a completed or terminated task.",
            )

    ttl_seconds = _elevation_ttl_seconds()
    expiry_iso = (_session_now() + timedelta(seconds=ttl_seconds)).isoformat()

    def _persist_elevation() -> None:
        with _SESSION_LOCK:
            # Re-read under the same lock as expiry/revocation so an elevation
            # cannot overwrite a concurrent logout, revocation, or other task grant.
            current = _resolve_session(hive_session)
            if current is None:
                raise HTTPException(status_code=401, detail="No session")
            raw_grants = current.get("elevated_grants", {})
            grants: dict[str, list[str]] = (
                {str(k): list(v) for k, v in raw_grants.items() if isinstance(v, list)}
                if isinstance(raw_grants, dict)
                else {}
            )
            grants[body.task_id] = granted
            expiries = _grant_expiries(current)
            expiries[body.task_id] = expiry_iso
            meta = _grant_meta(current)
            meta[body.task_id] = {"task_bound": exists, "owner_id": user.id}
            stores.sessions[hive_session] = {
                **current,
                "elevated_grants": grants,
                "elevated_grant_expires": expiries,
                "elevated_grant_meta": meta,
            }

    await _run_store_op(_persist_elevation)
    await publish_user_event_async(
        "permissions.changed",
        user.id,
        detail={"action": "elevated", "task_id": body.task_id[:64]},
    )
    log_audit(
        "elevate",
        user.username,
        target=body.task_id,
        detail={"permissions": granted, "task_bound": exists},
        severity="warning",
    )
    return {
        "ok": True,
        "task_id": body.task_id,
        "elevated_permissions": granted,
        "elevated_until": expiry_iso,
        "task_bound": exists,
        "message": f"Permissions elevated for this task. {_elevation_ttl_message(ttl_seconds)}",
    }


class GrantPermissionsBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    permissions: list[str]


@router.patch("/users/{user_id}/permissions")
def set_user_permissions(
    user_id: str, body: GrantPermissionsBody, hive_session: str | None = Cookie(None)
) -> dict[str, Any]:
    """Admin-only: replace a user's assigned permission set.

    This is the assignment half of the two-step model that /elevate is the
    other half of: elevate can only raise permissions the account already
    HOLDS, and registration assigns none — so before this route existed there
    was no supported way for the daily account to ever satisfy a scope like
    `rsi.execute` or `harness.execute`. The admin (break-glass) account
    assigns; the daily account then elevates per task with its password.
    """
    actor = get_current_user(hive_session)
    if actor is None:
        raise HTTPException(status_code=401, detail="No session")
    if actor["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin role required to assign permissions")

    target = stores.users.get(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Unknown user")

    updated = target.model_copy(update={"permissions": sorted(set(body.permissions))})
    stores.users[user_id] = updated
    publish_user_event(
        "permissions.changed",
        user_id,
        detail={"action": "permissions_assigned"},
    )
    log_audit(
        "permissions_assigned",
        actor["username"],
        target=user_id,
        detail={"permissions": updated.permissions},
        severity="warning",
    )
    return {"ok": True, "user_id": user_id, "permissions": updated.permissions}


# --- Registration policy (#313) ---------------------------------------------
#
# Admin-only surface over the durable registration policy. These are NOT in
# AuthMiddleware's public table: dispatch 401s them without a session, and
# the in-route role check is the same shape `set_user_permissions` above uses.
# The anonymous surface is exactly two things — the register route itself,
# which enforces the policy, and the `registration.mode` bit published by
# `/v1/setup/status` so the login page need not offer a form that cannot
# succeed.


class RegistrationPolicyBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mode: str


def _require_admin(hive_session: str | None) -> dict[str, Any]:
    actor = get_current_user(hive_session)
    if actor is None:
        raise HTTPException(status_code=401, detail="No session")
    if actor["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin role required to change registration")
    return actor


@router.get("/registration/policy")
def get_registration_policy(hive_session: str | None = Cookie(None)) -> dict[str, Any]:
    """The active registration policy and the health of its durable record."""
    _require_admin(hive_session)
    return {"ok": True, "policy": registration_policy.describe()}


@router.put("/registration/policy")
def put_registration_policy(
    body: RegistrationPolicyBody, hive_session: str | None = Cookie(None)
) -> dict[str, Any]:
    """Open or close public registration. Durable, and audited."""
    actor = _require_admin(hive_session)
    try:
        policy = registration_policy.set_mode(body.mode, actor=f"admin:{actor['username']}")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except registration_policy.RegistrationPolicyError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"registration policy was not persisted: {exc}",
        ) from exc
    log_audit(
        "registration_policy_changed",
        actor["username"],
        detail={"mode": body.mode},
        severity="warning",
    )
    return {"ok": True, "policy": policy}


class InvitationBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ttl_seconds: int | None = None
    note: str | None = None


@router.post("/registration/invitations")
def create_invitation(
    body: InvitationBody, hive_session: str | None = Cookie(None)
) -> dict[str, Any]:
    """Issue one single-use registration invitation.

    The token is returned exactly once and stored only as a digest — this
    response is the only place it can be read.
    """
    actor = _require_admin(hive_session)
    try:
        invitation = registration_policy.issue_invitation(
            actor=f"admin:{actor['username']}",
            ttl_seconds=body.ttl_seconds,
            note=body.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except registration_policy.RegistrationPolicyError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"invitation was not persisted: {exc}",
        ) from exc
    log_audit(
        "registration_invitation_issued",
        actor["username"],
        target=invitation["invitation_id"],
        detail={"ttl_seconds": invitation["ttl_seconds"]},
        severity="warning",
    )
    return {
        "ok": True,
        **invitation,
        "warning": (
            "Show the invitation code now — it is stored only as a hash and "
            "cannot be retrieved again."
        ),
    }


@router.get("/registration/invitations")
def list_registration_invitations(
    hive_session: str | None = Cookie(None),
) -> dict[str, Any]:
    """List issued invitations: statuses and metadata, never tokens."""
    _require_admin(hive_session)
    return {"ok": True, "invitations": registration_policy.list_invitations()}
