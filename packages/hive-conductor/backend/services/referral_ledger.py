"""Authoritative commercial referral ledger (#2723).

This module owns the exactly-once settlement of referral credits for
eligible full-month paid conversions. It is deliberately kept **outside**
the core graph runtime and **distinct** from the provider quota panel
(LiteLLM spend tracking) — commercial referral economics and
provider token-usage accounting are different authorities with different
lifecycle, reversal, and audit requirements.

Design invariants
-----------------
1. **Idempotency key**: every settlement attempt is keyed by
   ``ref-settle:{referrer_id}:{conversion_event_id}``. Concurrent retries
   and replayed billing webhooks collapse to exactly one reward (AC1).
2. **Append-only log**: settlements and reversals are appended, never
   mutated or deleted. A refund/chargeback creates a ``ReversalRecord``
   that debits the balance without erasing the original credit (AC2).
3. **Derived balances**: ``ReferralBalance`` is always computed from the
   settlement + reversal logs — there is no separate balance row that
   could drift (AC3).
4. **Provider quota separation**: this ledger never reads or writes the
   LiteLLM spend report or the quota panel (AC4).
5. **Thread safety**: a per-key lock ensures that two concurrent calls
   with the same idempotency key cannot both settle.

The store is process-local (module-level dicts, the existing
hive-conductor domain-store pattern before a store joins the durable
cutover ledger #1046). It is deliberately NOT registered with
``stores.configure_persistence()``: exactly-once settlement is enforced
within a process lifetime, and wiring the settlement/reversal logs into
a ``JsonStore`` via ``stores.register_json_store`` is the recorded
follow-up before this ledger is treated as restart-durable. Restarting
the backend today clears settlements, reversals, and attributions.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from models.referral import (
    ReferralAttribution,
    ReferralBalance,
    ReferralConversionTier,
    ReversalRecord,
    SettlementRecord,
    SettlementStatus,
)

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# In-memory stores — same pattern as stores.py module globals
# --------------------------------------------------------------------------- #

#: attribution_id -> ReferralAttribution
attributions: dict[str, ReferralAttribution] = {}

#: idempotency_key -> SettlementRecord  (the canonical settlement index)
settlements: dict[str, SettlementRecord] = {}

#: settlement_id -> list[ReversalRecord]  (append-only reversal log)
reversals: dict[str, list[ReversalRecord]] = {}

#: Per-key asyncio locks for exactly-once settlement under concurrency.
_settle_locks: dict[str, asyncio.Lock] = {}

# --------------------------------------------------------------------------- #
# Credit policy — ratified amounts per conversion tier (#2723 AC3)
# --------------------------------------------------------------------------- #

#: credit_amount awarded per eligible conversion tier.
CREDIT_POLICY: dict[ReferralConversionTier, float] = {
    ReferralConversionTier.FULL_MONTH_PAID: 10.0,
}

# --------------------------------------------------------------------------- #
# Internal helpers
# --------------------------------------------------------------------------- #


def _idempotency_key(referrer_id: str, conversion_event_id: str) -> str:
    """Deterministic dedup key: server-generated, not caller-supplied.

    Length-prefixed tuple encoding. A naive ``a:b`` join collides distinct
    pairs — ``('alice:team', 'evt-1')`` and ``('alice', 'team:evt-1')``
    would both join to ``ref-settle:alice:team:evt-1``, so the second
    referrer's billing event would silently receive the first referrer's
    settlement (wrong attribution, dropped reward). Prefixing each
    component with its length makes the split unique for every pair of
    identifier strings, including identifiers that contain ``:``.
    """
    return f"ref-settle:{len(referrer_id)}:{referrer_id}:{conversion_event_id}"


def _get_lock(key: str) -> asyncio.Lock:
    """Return (or create) the per-key lock for settlement serialization."""
    if key not in _settle_locks:
        _settle_locks[key] = asyncio.Lock()
    return _settle_locks[key]


def _compute_balance(referrer_id: str) -> ReferralBalance:
    """Derive a referrer's balance from the settlement + reversal logs.

    This is the single source of truth for balance — never cached
    separately, always recomputed on read (AC3).
    """
    total_settled = 0.0
    settled_count = 0
    total_reversed = 0.0
    reversed_count = 0

    for rec in settlements.values():
        if rec.referrer_id != referrer_id:
            continue
        if rec.status == SettlementStatus.SETTLED:
            total_settled += rec.credit_amount
            settled_count += 1
        elif rec.status == SettlementStatus.REVERSED:
            # Fully reversed: the credit was settled then reversed.
            # Count the original settlement in lifetime_credits.
            total_settled += rec.credit_amount
            settled_count += 1

    for rev_list in reversals.values():
        for rev in rev_list:
            if rev.referrer_id != referrer_id:
                continue
            total_reversed += rev.credit_amount
            reversed_count += 1

    return ReferralBalance(
        referrer_id=referrer_id,
        total_settled=total_settled,
        total_reversed=total_reversed,
        net_balance=total_settled - total_reversed,
        settled_count=settled_count,
        reversed_count=reversed_count,
        lifetime_credits=total_settled,
        computed_at=datetime.now(UTC),
    )


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #


def record_attribution(
    *,
    referrer_id: str,
    referee_id: str,
    conversion_event_id: str,
    conversion_tier: ReferralConversionTier,
    evidence: dict[str, Any] | None = None,
) -> ReferralAttribution:
    """Record a referral attribution. Idempotent on conversion_event_id.

    If an attribution already exists for this (referrer, conversion_event_id)
    pair, the existing record is returned unchanged — a replay does not
    create a duplicate attribution.
    """
    for attr in attributions.values():
        if attr.referrer_id == referrer_id and attr.conversion_event_id == conversion_event_id:
            return attr

    attr = ReferralAttribution(
        referrer_id=referrer_id,
        referee_id=referee_id,
        conversion_event_id=conversion_event_id,
        conversion_tier=conversion_tier,
        evidence=evidence or {},
    )
    attributions[attr.attribution_id] = attr
    logger.info(
        "referral attribution recorded: referrer=%s event=%s tier=%s",
        referrer_id,
        conversion_event_id,
        conversion_tier.value,
    )
    return attr


async def settle_referral_credit(
    *,
    referrer_id: str,
    referee_id: str,
    conversion_event_id: str,
    conversion_tier: ReferralConversionTier,
    evidence: dict[str, Any] | None = None,
) -> SettlementRecord:
    """Settle a referral credit exactly once (AC1).

    Concurrent retries / replayed billing events with the same
    ``(referrer_id, conversion_event_id)`` return the *same*
    ``SettlementRecord`` — the per-key lock serializes the check-then-act
    window so only one caller transitions the record from absent to
    settled. Every subsequent call finds the existing record and returns
    it without creating a duplicate.

    The credit amount is determined by the ratified policy for the given
    conversion tier (AC3).
    """
    key = _idempotency_key(referrer_id, conversion_event_id)
    lock = _get_lock(key)

    async with lock:
        existing = settlements.get(key)
        if existing is not None:
            logger.debug(
                "referral settlement idempotent hit: key=%s status=%s",
                key,
                existing.status.value,
            )
            return existing

        credit_amount = CREDIT_POLICY.get(conversion_tier, 0.0)
        if credit_amount <= 0:
            logger.warning(
                "referral settlement: no credit for tier=%s event=%s",
                conversion_tier.value,
                conversion_event_id,
            )
            # Still record it so the attempt is auditable, but with zero credit.
            rec = SettlementRecord(
                idempotency_key=key,
                referrer_id=referrer_id,
                referee_id=referee_id,
                conversion_event_id=conversion_event_id,
                conversion_tier=conversion_tier,
                credit_amount=0.0,
                status=SettlementStatus.SETTLED,
                settled_at=datetime.now(UTC),
                evidence=evidence or {},
            )
            settlements[key] = rec
            return rec

        rec = SettlementRecord(
            idempotency_key=key,
            referrer_id=referrer_id,
            referee_id=referee_id,
            conversion_event_id=conversion_event_id,
            conversion_tier=conversion_tier,
            credit_amount=credit_amount,
            status=SettlementStatus.SETTLED,
            settled_at=datetime.now(UTC),
            evidence=evidence or {},
        )
        settlements[key] = rec
        logger.info(
            "referral credit settled: referrer=%s amount=%.2f event=%s",
            referrer_id,
            credit_amount,
            conversion_event_id,
        )
        return rec


async def reverse_settlement(
    *,
    settlement_id: str,
    reason: str,
    evidence: dict[str, Any] | None = None,
) -> ReversalRecord:
    """Reverse a settled credit (refund / chargeback) — AC2.

    The reversal is append-only: the original settlement row stays intact
    and a ``ReversalRecord`` is appended to the reversal log. The
    settlement's status transitions to REVERSED so that balance derivation
    can reflect it, but the evidence trail is never erased.

    Raises ``KeyError`` if the settlement does not exist.
    Raises ``ValueError`` if the settlement is already fully reversed.
    """
    # Find the settlement by its settlement_id (not idempotency_key).
    target: SettlementRecord | None = None
    for rec in settlements.values():
        if rec.settlement_id == settlement_id:
            target = rec
            break

    if target is None:
        raise KeyError(f"settlement {settlement_id} not found")

    # Check for double-reversal: total reversed must not exceed settled amount.
    existing_reversals = reversals.get(settlement_id, [])
    already_reversed = sum(r.credit_amount for r in existing_reversals)
    remaining = target.credit_amount - already_reversed
    if remaining <= 0:
        raise ValueError(
            f"settlement {settlement_id} already fully reversed "
            f"(settled={target.credit_amount}, reversed={already_reversed})"
        )

    rev = ReversalRecord(
        settlement_id=settlement_id,
        idempotency_key=target.idempotency_key,
        referrer_id=target.referrer_id,
        reason=reason,
        credit_amount=remaining,  # reverse the remaining balance
        evidence=evidence or {},
    )
    reversals.setdefault(settlement_id, []).append(rev)
    target.status = SettlementStatus.REVERSED

    logger.info(
        "referral credit reversed: settlement=%s amount=%.2f reason=%s",
        settlement_id,
        remaining,
        reason,
    )
    return rev


def get_balance(referrer_id: str) -> ReferralBalance:
    """Return a derived balance snapshot for a referrer (AC3)."""
    return _compute_balance(referrer_id)


def get_settlement(idempotency_key: str) -> SettlementRecord | None:
    """Look up a settlement by its canonical idempotency key."""
    return settlements.get(idempotency_key)


def get_settlements_for_referrer(referrer_id: str) -> list[SettlementRecord]:
    """Return all settlement records for a given referrer."""
    return [rec for rec in settlements.values() if rec.referrer_id == referrer_id]


def get_reversals_for_settlement(settlement_id: str) -> list[ReversalRecord]:
    """Return all reversal records for a given settlement."""
    return list(reversals.get(settlement_id, []))


def reset_ledger() -> None:
    """Clear all in-memory state. Test-only; never call in production."""
    attributions.clear()
    settlements.clear()
    reversals.clear()
    _settle_locks.clear()
