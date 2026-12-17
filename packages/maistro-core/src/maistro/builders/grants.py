"""Scoped delegation grants, mandatory approval effects, and lease heartbeats.

Implements Slice 2A of the Fleet & Factory Builders integration
(ADR-121626-c306 / SPEC-121626-52fd @AC-10):

- :class:`GrantScope`, :class:`GrantCostBudget`, :class:`GrantLease`,
  :class:`DelegationGrant`: strict Pydantic v2 models (`extra="forbid"`).
- :func:`grant_digest`: deterministic SHA-256 over canonical JSON excluding
  ``signature``.
- :class:`GrantSignatureVerifier`, :func:`sign_delegation_grant`,
  :func:`verify_grant_signature`, :class:`HmacGrantSignatureVerifier`:
  HMAC-SHA256 signing and verification using caller-supplied keys; the
  comparison never exits early on a mismatch.
- :func:`validate_delegation_grant`: fail-closed, model-independent validation
  (even for ``model_construct``-created instances or untrusted mappings).
- :data:`APPROVAL_REQUIRED_EFFECTS`, :func:`requires_human_approval`,
  :func:`check_effect_approval_gate`: non-bypassable Sentinel HITL gate.
- :func:`lease_heartbeat`: async context manager renewing attempt leases
  periodically during long Builders turns with clean task cancellation.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import json
import logging
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from maistro.security.sentinel.approval_effects import (
    APPROVAL_REQUIRED_EFFECTS,
    EffectApprovalDecision,
    EffectApprovalRecord,
    check_effect_approval_gate,
    requires_human_approval,
)

logger = logging.getLogger("maistro.builders.grants")

_HMAC_PREFIX = "hmac-sha256:"


class GrantRejectedError(ValueError):
    """Raised when a delegation grant fails fail-closed validation."""


def _is_tz_aware(dt: object) -> bool:
    return isinstance(dt, datetime) and dt.tzinfo is not None and dt.utcoffset() is not None


def _parse_iso_tz_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        if not _is_tz_aware(value):
            raise ValueError("lease.expires_at must be timezone-aware")
        return value
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise ValueError("lease.expires_at must be a non-empty ISO-8601 timestamp")
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise ValueError(f"lease.expires_at is not valid ISO-8601: {raw!r}") from exc
        if not _is_tz_aware(parsed):
            raise ValueError("lease.expires_at must include an explicit timezone offset")
        return parsed
    raise ValueError("lease.expires_at must be a timezone-aware datetime or ISO-8601 string")


class GrantScope(BaseModel):
    """Allowed repository and filesystem roots for a delegated attempt."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    repositories: tuple[str, ...] = ()
    filesystem_roots: tuple[str, ...] = ()


class GrantCostBudget(BaseModel):
    """Finite, non-negative cost cap attached to a delegation grant."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    amount: float
    currency_or_unit: str

    @field_validator("amount", mode="before")
    @classmethod
    def _validate_amount(cls, value: Any) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("max_cost.amount must be a finite non-negative number")
        amount = float(value)
        if not math.isfinite(amount) or amount < 0.0:
            raise ValueError("max_cost.amount must be finite and non-negative")
        return 0.0 if amount == 0.0 else amount

    @field_validator("currency_or_unit", mode="before")
    @classmethod
    def _validate_unit(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("max_cost.currency_or_unit must be a non-empty string")
        return value.strip()


class GrantLease(BaseModel):
    """Time-bounded execution lease for a delegated attempt."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    expires_at: datetime

    @field_validator("expires_at", mode="before")
    @classmethod
    def _validate_expires_at(cls, value: Any) -> datetime:
        return _parse_iso_tz_datetime(value)


class DelegationGrant(BaseModel):
    """Immutable, strictly-typed Builders worker delegation grant."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    grant_id: str
    run_id: str
    attempt_id: str
    worker_identity: str
    allowed_tools: tuple[str, ...]
    scope: GrantScope
    max_cost: GrantCostBudget
    max_runtime_s: int
    lease: GrantLease
    signature: str | None = None

    @field_validator("max_runtime_s", mode="before")
    @classmethod
    def _validate_runtime(cls, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError("max_runtime_s must be a positive integer")
        return value


def _canonical_grant_payload(grant: DelegationGrant) -> dict[str, Any]:
    if not isinstance(grant.max_cost, GrantCostBudget):
        raise GrantRejectedError("max_cost must be a GrantCostBudget")
    if not isinstance(grant.lease, GrantLease) or not _is_tz_aware(grant.lease.expires_at):
        raise GrantRejectedError("lease.expires_at must be a timezone-aware datetime")
    if not isinstance(grant.scope, GrantScope):
        raise GrantRejectedError("scope must be a GrantScope")
    amount = float(grant.max_cost.amount)
    if not math.isfinite(amount):
        raise GrantRejectedError("max_cost.amount must be finite")
    if amount == 0.0:
        amount = 0.0
    return {
        "grant_id": grant.grant_id,
        "run_id": grant.run_id,
        "attempt_id": grant.attempt_id,
        "worker_identity": grant.worker_identity,
        "allowed_tools": list(grant.allowed_tools),
        "scope": {
            "repositories": list(grant.scope.repositories),
            "filesystem_roots": list(grant.scope.filesystem_roots),
        },
        "max_cost": {
            "amount": amount,
            "currency_or_unit": grant.max_cost.currency_or_unit,
        },
        "max_runtime_s": grant.max_runtime_s,
        "lease": {
            "expires_at": grant.lease.expires_at.astimezone(UTC).isoformat(),
        },
    }


def grant_digest(grant: DelegationGrant) -> str:
    """Compute a deterministic SHA-256 digest of *grant* excluding ``signature``."""
    # SECURITY-REVIEW: Canonical sorted JSON with allow_nan=False guarantees two
    # semantically equivalent grants hash identically and excludes the signature.
    payload = _canonical_grant_payload(grant)
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"


@runtime_checkable
class GrantSignatureVerifier(Protocol):
    """Protocol for verifying cryptographic signatures on delegation grants."""

    def verify(self, grant: DelegationGrant, digest: str) -> bool: ...


def _require_non_empty_key(key: bytes) -> bytes:
    if not isinstance(key, (bytes, bytearray)) or len(key) == 0:
        raise ValueError("HMAC signing key must be non-empty bytes")
    return bytes(key)


def sign_delegation_grant(grant: DelegationGrant, *, key: bytes) -> DelegationGrant:
    """Return a copy of *grant* signed with HMAC-SHA256 using caller-supplied *key*."""
    # SECURITY-REVIEW: Signing key is caller-supplied (never hardcoded) and
    # binds over grant_digest(grant), covering every non-signature field.
    raw_key = _require_non_empty_key(key)
    digest = grant_digest(grant)
    mac = hmac.new(raw_key, digest.encode("utf-8"), hashlib.sha256).hexdigest()
    return grant.model_copy(update={"signature": f"{_HMAC_PREFIX}{mac}"})


def verify_grant_signature(grant: DelegationGrant, *, key: bytes) -> bool:
    """Verify *grant*'s HMAC-SHA256 signature without an early-exit comparison."""
    # SECURITY-REVIEW: Uses hmac.compare_digest to prevent timing side channels.
    raw_key = _require_non_empty_key(key)
    if not isinstance(grant.signature, str) or not grant.signature.startswith(_HMAC_PREFIX):
        return False
    try:
        digest = grant_digest(grant)
    except GrantRejectedError:
        return False
    expected = (
        f"{_HMAC_PREFIX}{hmac.new(raw_key, digest.encode('utf-8'), hashlib.sha256).hexdigest()}"
    )
    return hmac.compare_digest(grant.signature, expected)


class HmacGrantSignatureVerifier:
    """HMAC-SHA256 :class:`GrantSignatureVerifier` bound to a caller-supplied key."""

    def __init__(self, key: bytes) -> None:
        self._key = _require_non_empty_key(key)

    def verify(self, grant: DelegationGrant, digest: str) -> bool:
        if not isinstance(grant.signature, str) or not grant.signature.startswith(_HMAC_PREFIX):
            return False
        expected = (
            f"{_HMAC_PREFIX}"
            f"{hmac.new(self._key, digest.encode('utf-8'), hashlib.sha256).hexdigest()}"
        )
        return hmac.compare_digest(grant.signature, expected)


def _require_non_blank_str(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise GrantRejectedError(f"{field_name} must be a non-empty string")
    return value.strip()


def _validate_tools(raw_tools: object) -> None:
    if not isinstance(raw_tools, (tuple, list)) or len(raw_tools) == 0:
        raise GrantRejectedError("allowed_tools must contain at least one tool")
    seen: set[str] = set()
    for tool in raw_tools:
        if not isinstance(tool, str) or not tool.strip():
            raise GrantRejectedError("allowed_tools entries must be non-empty strings")
        normalized = tool.strip()
        if normalized in seen:
            raise GrantRejectedError(f"allowed_tools contains duplicate tool {normalized!r}")
        seen.add(normalized)


def _validate_scope(scope: object) -> None:
    if not isinstance(scope, GrantScope):
        raise GrantRejectedError("scope must be a GrantScope")
    if not isinstance(scope.repositories, (tuple, list)) or not isinstance(
        scope.filesystem_roots, (tuple, list)
    ):
        raise GrantRejectedError("scope.repositories and scope.filesystem_roots must be sequences")
    if not scope.repositories and not scope.filesystem_roots:
        raise GrantRejectedError("scope must specify at least one repository or filesystem_root")
    for repo in scope.repositories:
        _require_non_blank_str(repo, "scope.repositories entry")
    for root in scope.filesystem_roots:
        cleaned = _require_non_blank_str(root, "scope.filesystem_roots entry")
        if "\x00" in cleaned or ".." in PurePosixPath(cleaned.replace("\\", "/")).parts:
            raise GrantRejectedError(
                f"scope.filesystem_roots entry contains unsafe path traversal: {cleaned!r}"
            )


def _validate_cost(max_cost: object) -> None:
    if not isinstance(max_cost, GrantCostBudget):
        raise GrantRejectedError("max_cost must be a GrantCostBudget")
    if isinstance(max_cost.amount, bool) or not isinstance(max_cost.amount, (int, float)):
        raise GrantRejectedError("max_cost.amount must be a finite non-negative number")
    amount = float(max_cost.amount)
    if not math.isfinite(amount) or amount < 0.0:
        raise GrantRejectedError("max_cost.amount must be finite and non-negative")
    _require_non_blank_str(max_cost.currency_or_unit, "max_cost.currency_or_unit")


def _validate_lease(lease: object, *, effective_now: datetime) -> None:
    if not isinstance(lease, GrantLease):
        raise GrantRejectedError("lease must be a GrantLease")
    if not _is_tz_aware(lease.expires_at):
        raise GrantRejectedError("lease.expires_at must be timezone-aware")
    if lease.expires_at <= effective_now:
        raise GrantRejectedError(
            f"delegation grant lease expired at {lease.expires_at.isoformat()}"
        )


def _validate_signature_block(
    resolved: DelegationGrant,
    signature_verifier: GrantSignatureVerifier | None,
) -> None:
    if resolved.signature is not None and (
        not isinstance(resolved.signature, str) or not resolved.signature.strip()
    ):
        raise GrantRejectedError("signature must be a non-empty string when present")
    if signature_verifier is None:
        return
    if resolved.signature is None:
        raise GrantRejectedError("delegation grant is missing required signature")
    digest = grant_digest(resolved)
    try:
        valid = bool(signature_verifier.verify(resolved, digest))
    except Exception as exc:
        raise GrantRejectedError(f"signature verification failed: {exc}") from exc
    if not valid:
        raise GrantRejectedError("delegation grant signature verification failed")


def _coerce_grant(grant: DelegationGrant | Mapping[str, Any]) -> DelegationGrant:
    if isinstance(grant, Mapping):
        try:
            return DelegationGrant.model_validate(grant)
        except ValidationError as exc:
            raise GrantRejectedError(f"invalid delegation grant schema: {exc}") from exc
    if isinstance(grant, DelegationGrant):
        return grant
    raise GrantRejectedError("grant must be a DelegationGrant or mapping")


def validate_delegation_grant(
    grant: DelegationGrant | Mapping[str, Any],
    *,
    now: datetime | None = None,
    signature_verifier: GrantSignatureVerifier | None = None,
) -> DelegationGrant:
    """Validate *grant* fail-closed, independent of Pydantic model construction.

    Accepts either a :class:`DelegationGrant` (including one built via
    ``model_construct``) or a raw mapping. Rejects missing/blank identifiers,
    empty or duplicate ``allowed_tools``, empty or unsafe ``scope``, NaN/inf or
    negative ``max_cost``, non-positive ``max_runtime_s``, naive or expired
    leases, and missing/invalid signatures when *signature_verifier* is set.
    """
    # SECURITY-REVIEW: Re-validates every invariant even if the caller bypassed
    # Pydantic validation via model_construct, failing closed on any defect.
    if now is not None and not _is_tz_aware(now):
        raise GrantRejectedError("now must be a timezone-aware datetime")
    effective_now = now if now is not None else datetime.now(UTC)
    resolved = _coerce_grant(grant)

    _require_non_blank_str(resolved.grant_id, "grant_id")
    _require_non_blank_str(resolved.run_id, "run_id")
    _require_non_blank_str(resolved.attempt_id, "attempt_id")
    _require_non_blank_str(resolved.worker_identity, "worker_identity")
    _validate_tools(resolved.allowed_tools)
    _validate_scope(resolved.scope)
    _validate_cost(resolved.max_cost)
    if (
        isinstance(resolved.max_runtime_s, bool)
        or not isinstance(resolved.max_runtime_s, int)
        or resolved.max_runtime_s <= 0
    ):
        raise GrantRejectedError("max_runtime_s must be a positive integer")
    _validate_lease(resolved.lease, effective_now=effective_now)
    _validate_signature_block(resolved, signature_verifier)

    return resolved


@dataclass
class LeaseHeartbeatState:
    """Observable counters for an active or finished :func:`lease_heartbeat`."""

    ticks: int = 0
    errors: int = 0
    last_error: Exception | None = None
    stopped: bool = False


async def _invoke_maybe_async(fn: Callable[..., Any], *args: Any) -> Any:
    result = fn(*args)
    if inspect.isawaitable(result):
        return await result
    return result


@asynccontextmanager
async def lease_heartbeat(
    renew_fn: Callable[[], Awaitable[Any] | Any],
    *,
    interval_s: float = 30.0,
    on_error: Callable[[Exception], Awaitable[Any] | Any] | None = None,
) -> AsyncIterator[LeaseHeartbeatState]:
    """Periodically call *renew_fn* while the wrapped Builders turn runs.

    Cancels and awaits the background renewal task cleanly on exit, whether the
    body succeeds or raises. Renewal failures are reported to *on_error* (when
    provided) without cancelling the wrapped turn or leaking background tasks.
    """
    if isinstance(interval_s, bool) or not math.isfinite(interval_s) or interval_s <= 0.0:
        raise ValueError("interval_s must be a positive finite number")

    state = LeaseHeartbeatState()

    async def _loop() -> None:
        while True:
            await asyncio.sleep(interval_s)
            try:
                await _invoke_maybe_async(renew_fn)
                state.ticks += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                state.errors += 1
                state.last_error = exc
                if on_error is not None:
                    try:
                        await _invoke_maybe_async(on_error, exc)
                    except Exception:
                        logger.warning("lease_heartbeat on_error callback raised", exc_info=True)
                else:
                    logger.warning("lease_heartbeat renewal failed: %s", exc)

    task = asyncio.create_task(_loop(), name="builders-lease-heartbeat")
    try:
        yield state
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        state.stopped = True


__all__ = [
    "APPROVAL_REQUIRED_EFFECTS",
    "DelegationGrant",
    "EffectApprovalDecision",
    "EffectApprovalRecord",
    "GrantCostBudget",
    "GrantLease",
    "GrantRejectedError",
    "GrantScope",
    "GrantSignatureVerifier",
    "HmacGrantSignatureVerifier",
    "LeaseHeartbeatState",
    "check_effect_approval_gate",
    "grant_digest",
    "lease_heartbeat",
    "requires_human_approval",
    "sign_delegation_grant",
    "validate_delegation_grant",
    "verify_grant_signature",
]
