"""Idempotent, retrying dispatch over a Channel (SPEC-251 / ADR-047, #2707).

A channel's own verdict is authoritative: ``sent`` succeeds, ``failed`` is a
transient effect failure that the retry budget exists to re-drive, and
``dropped`` is a deterministic refusal that passes through untouched -- otherwise
a retry loop converts "this wiring refuses" into three identical failures and
hides the reason behind a retry count (#2707 AC-2: delivery failures must be
observable as what they are).
"""

from __future__ import annotations

import asyncio

from maistro.agents.circuit_breaker import CircuitBreaker
from maistro.delivery.registry import ChannelRegistry
from maistro.delivery.types import DeliveryPayload, DeliveryResult, DeliveryTarget
from maistro.resilience.backoff import jittered_backoff


def _delivery_key(target: DeliveryTarget, payload: DeliveryPayload) -> str:
    task_id = payload.metadata.get("task_id", "")
    return f"{task_id}:{target.channel}:{target.address}"


def _dropped(target: DeliveryTarget) -> DeliveryResult:
    return DeliveryResult(
        target=target,
        status="dropped",
        provider_message_id=None,
        error=None,
        attempts=0,
    )


def _prevented(
    key: str,
    target: DeliveryTarget,
    seen_keys: set[str] | None,
    breaker: CircuitBreaker | None,
) -> bool:
    """Whether this delivery must not reach a channel at all.

    Dedup first, then the breaker: a key already dispatched is the same logical
    effect, and an open breaker means the destination is already known-bad.
    Neither is a failure to report as one -- both are "we did not send".
    """

    if seen_keys is not None:
        if key in seen_keys:
            return True
        seen_keys.add(key)
    return breaker is not None and not breaker.allow_request()


async def _backoff(attempt: int, max_attempts: int) -> None:
    if attempt < max_attempts:
        await asyncio.sleep(jittered_backoff(attempt))


def _record_outcome(breaker: CircuitBreaker | None, result: DeliveryResult) -> None:
    """Feed one channel verdict to the breaker: success only for a real send."""

    if breaker is None:
        return
    if result.status == "sent":
        breaker.record_success()
    else:
        breaker.record_failure()


async def dispatch(
    registry: ChannelRegistry,
    target: DeliveryTarget,
    payload: DeliveryPayload,
    *,
    breaker: CircuitBreaker | None = None,
    max_attempts: int = 3,
    seen_keys: set[str] | None = None,
) -> DeliveryResult:
    key = _delivery_key(target, payload)
    if _prevented(key, target, seen_keys, breaker):
        return _dropped(target)

    channel = registry.get(target.channel)
    last_error: str | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            result = await channel.send(target, payload)
        except Exception as exc:
            last_error = str(exc)
            if breaker is not None:
                breaker.record_failure()
            await _backoff(attempt, max_attempts)
            continue
        _record_outcome(breaker, result)
        if result.status == "sent":
            return DeliveryResult(
                target=target,
                status="sent",
                provider_message_id=result.provider_message_id,
                error=None,
                attempts=attempt,
            )
        if result.status == "dropped":
            # A refusal the channel decided for structural reasons. Retrying
            # repeats it, and the ledger would read three attempts for a send
            # that never crossed the boundary.
            return result
        last_error = result.error or "channel reported a failed delivery"
        if attempt == max_attempts:
            return result
        await _backoff(attempt, max_attempts)

    return DeliveryResult(
        target=target,
        status="failed",
        provider_message_id=None,
        error=last_error,
        attempts=max_attempts,
    )
