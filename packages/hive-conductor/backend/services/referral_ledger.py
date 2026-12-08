"""Referral credit settlement — engine-side conformance adapter (#2723).

This module is the engine's consumer of the coin-ledger identity contract
(ADR-100826-c0e1) for referral rewards, as ADR-120826-5aba ("Canonical ledger
integration") directs: the settlement transaction carries a server-generated
``charge_key`` derived from the attribution identity, ``request_id`` carries
audit correlation only, and a repeated settlement for the same attribution is
idempotent under the same key. It is deliberately **outside** the core graph
runtime and **distinct** from the provider quota panel (LiteLLM spend
tracking): referral economics and provider token usage are different
authorities (AC4).

Ownership posture (D4, #2711, open)
-----------------------------------
The authoritative commercial ledger is Stronghold scope per ADR-120826-5aba
("Stronghold implements the billing integration ... ledger persistence"). This
module is the engine-side adapter that produces conformant settlement and
reversal transactions and holds them in the hive-conductor durable-store
pattern (``JsonStore`` registered with ``stores.register_json_store``) until
the D4 ownership record names the Stronghold ledger. It claims no second
authority: the billing provider remains the sole authority on money, the
reward policy port resolves every amount, and no value is banked here.

Invariants
----------
1. **Qualified conversions only.** Settlement re-derives qualification from
   the authoritative billing events with ``evaluate_referral_qualification``
   (B6, #2718) and refuses anything that does not ``qualifies_now`` — an
   initial payment, a free trial, an early termination, a refunded or
   charged-back qualifying payment, or a qualification revoked after the
   month completed. The caller asserts no verdict and no tier.
2. **Server-generated identity.** ``charge_key`` is derived from
   ``(referrer_id, referee_id, qualifying_event_id)`` where the qualifying
   event is the provider's settled-payment event the qualification fold
   selected. A client-supplied ``request_id`` is stored for audit and never
   dedupes. Distinct referred customers never share a key, so one caller
   cannot suppress another customer's reward (AC1, AC3 of the slice).
3. **Exactly once, proven by the store.** The settlement insert is
   ``JsonStore.put_if_absent`` — one critical section in-process, the durable
   backend's ``ON CONFLICT DO NOTHING`` across processes and restarts, and a
   fail-closed error when a configured backend cannot perform conflict-safe
   inserts. A losing writer adopts the winner's record and returns it.
4. **One reward per referred customer.** A ``referee_id`` claim is taken with
   the same insert-once primitive before the settlement is written, so a
   second referrer (or a second qualifying event) cannot earn from the same
   customer; a replay of the original attribution reuses its own claim. The
   claim is taken only after the reward policy has resolved a payable
   credit, so a failed resolution records nothing (invariant 6).
5. **Self-referral refused.** ``referrer_id == referee_id`` raises before any
   store is touched (ADR-120826-5aba).
6. **No banked amount.** The credit is resolved by the configured reward
   policy port (``configure_reward_resolver``); with none configured the
   settlement fails closed and records nothing.
7. **Append-only reconciliation.** A reversal is keyed on
   ``(settlement_id, reversal_event_id)``: a replayed refund webhook returns
   the original receipt, and a *different* reversal event against an already
   reversed settlement is refused — no second correction identity (AC2).
   The already-reversed decision is a durable insert-once pointer keyed by
   ``settlement_id``, not a scan of cached reversal rows, so two store
   instances over one backend (a second worker warm-booted after the first
   reversal) cannot each append a correction and double-debit the balance.
8. **Status is derived from the receipts, then repaired.** The stored
   ``status`` is a projection written *after* the durable reversal receipt,
   so a crash between the two writes could leave a stale "settled" row
   (issue #2723 closeout box b). Every read therefore derives the status
   from the durable reversal receipts — the same authoritative log the
   balance derives from — so no read can retain stale settled status; and a
   replay of the winning reversal event re-applies the interrupted
   projection, converging the stored row itself.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime
from typing import Any

from models.referral import ReferralBalance, ReversalRecord, SettlementRecord, SettlementStatus
from stores import register_json_store

from maistro.referral.qualification import (
    BillingEvent,
    ReferralQualification,
    evaluate_referral_qualification,
)
from services.model_store import JsonStore

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Durable stores (hive-conductor JsonStore pattern, #1046)
# --------------------------------------------------------------------------- #

#: charge_key -> settlement document
settlements: JsonStore = register_json_store(JsonStore("referral_settlements"))

#: reversal_key -> reversal document
reversals: JsonStore = register_json_store(JsonStore("referral_reversals"))

#: referee_id -> charge_key (one reward per referred customer)
_referee_claims: JsonStore = register_json_store(JsonStore("referral_referee_claims"))

#: settlement_id -> reversal_key (one correction identity per settlement)
_settlement_reversal: JsonStore = register_json_store(
    JsonStore("referral_settlement_reversal_pointers")
)

#: Per-key asyncio locks; they only avoid redundant reward-policy reads. The
#: exactly-once guarantee is the store's insert-once decision (invariant 3).
_settle_locks: dict[str, asyncio.Lock] = {}

# --------------------------------------------------------------------------- #
# Reward policy port (ADR-120826-5aba: no engine code computes a dollar amount)
# --------------------------------------------------------------------------- #

#: Resolves ``(credit_minor, currency)`` for a referrer's vesting period from
#: the settled charges of the authoritative commercial ledger.
RewardResolver = Callable[[str, ReferralQualification], Awaitable[tuple[int, str]]]

_reward_resolver: RewardResolver | None = None


def configure_reward_resolver(resolver: RewardResolver | None) -> None:
    """Wire (or clear) the deployment's reward policy. ``None`` fails closed."""
    global _reward_resolver
    _reward_resolver = resolver


def reward_resolver() -> RewardResolver | None:
    """Return the configured reward policy, or ``None`` when none is wired."""
    return _reward_resolver


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #


class SelfReferralError(ValueError):
    """The attributed referrer is the referred customer (ADR-120826-5aba)."""


class NotQualifiedError(ValueError):
    """The authoritative billing events do not qualify for a reward."""

    def __init__(self, qualification: ReferralQualification) -> None:
        self.qualification = qualification
        revoked = qualification.revoked_at is not None
        detail = "revoked after completion" if revoked else "not qualified"
        super().__init__(f"referral {detail}: reasons={list(qualification.reasons)}")


class AlreadyRewardedError(ValueError):
    """The referred customer already earned a reward under another attribution."""

    def __init__(self, referee_id: str, charge_key: str) -> None:
        self.referee_id = referee_id
        self.charge_key = charge_key
        super().__init__(f"referred customer {referee_id} already rewarded ({charge_key})")


class RewardPolicyUnconfiguredError(RuntimeError):
    """No reward policy is configured, so no amount can be resolved."""


class RewardNotPayableError(RuntimeError):
    """The policy resolved no credit (e.g. the referrer has no paid membership)."""


class SettlementNotFoundError(KeyError):
    """No settlement exists under the given settlement id."""


class DuplicateReversalError(ValueError):
    """The settlement is already reversed by a different reversal event."""

    def __init__(self, settlement_id: str, reversal_key: str) -> None:
        self.settlement_id = settlement_id
        self.reversal_key = reversal_key
        super().__init__(f"settlement {settlement_id} already reversed ({reversal_key})")


# --------------------------------------------------------------------------- #
# Identity
# --------------------------------------------------------------------------- #


def charge_key_for(referrer_id: str, referee_id: str, qualifying_event_id: str) -> str:
    """Server-generated idempotency key for one attribution identity.

    Every component is length-prefixed so the split is unique for all
    identifier strings, including ones that contain the ``:`` delimiter
    (``('alice:team', 'bob', 'e')`` and ``('alice', 'team:bob', 'e')`` differ).
    """
    return (
        f"ref-settle:{len(referrer_id)}:{referrer_id}:"
        f"{len(referee_id)}:{referee_id}:{qualifying_event_id}"
    )


def reversal_key_for(settlement_id: str, reversal_event_id: str) -> str:
    """Server-generated idempotency key for one reversal of one settlement."""
    return f"ref-reverse:{len(settlement_id)}:{settlement_id}:{reversal_event_id}"


def _get_lock(key: str) -> asyncio.Lock:
    if key not in _settle_locks:
        _settle_locks[key] = asyncio.Lock()
    return _settle_locks[key]


def _canonical_json(evidence: dict[str, Any] | None) -> str:
    return json.dumps(evidence or {}, sort_keys=True, separators=(",", ":"), default=str)


# --------------------------------------------------------------------------- #
# Qualification (B6 contract, #2718)
# --------------------------------------------------------------------------- #


def qualify(
    billing_events: Iterable[BillingEvent], *, evaluated_at: datetime
) -> ReferralQualification:
    """Fold the referred customer's authoritative billing events (pure)."""
    return evaluate_referral_qualification(billing_events, evaluated_at=evaluated_at)


# --------------------------------------------------------------------------- #
# Settlement
# --------------------------------------------------------------------------- #


async def settle_referral_credit(
    *,
    referrer_id: str,
    referee_id: str,
    billing_events: Iterable[BillingEvent],
    request_id: str | None = None,
    evidence: dict[str, Any] | None = None,
    evaluated_at: datetime | None = None,
    resolver: RewardResolver | None = None,
) -> tuple[SettlementRecord, bool]:
    """Settle one qualified referral exactly once.

    Returns ``(record, inserted)``. A replay — concurrent or after a restart —
    returns the original record with ``inserted=False`` and records nothing.

    Raises :class:`SelfReferralError` before touching any store,
    :class:`NotQualifiedError` when the events do not qualify,
    :class:`AlreadyRewardedError` when the referred customer already earned a
    reward under a different attribution, :class:`RewardPolicyUnconfiguredError`
    when no reward policy can resolve an amount, and
    :class:`RewardNotPayableError` when the policy resolves no credit
    (nothing is recorded in any of these cases).
    """
    if referrer_id == referee_id:
        raise SelfReferralError(f"referrer {referrer_id} cannot refer themselves")

    qualification = qualify(billing_events, evaluated_at=evaluated_at or datetime.now(UTC))
    if not qualification.qualifies_now:
        raise NotQualifiedError(qualification)

    assert qualification.qualifying_event_id is not None  # guaranteed when qualifies_now
    key = charge_key_for(referrer_id, referee_id, qualification.qualifying_event_id)
    policy = resolver or _reward_resolver

    async with _get_lock(key):
        existing = _load_settlement(key)
        if existing is not None:
            return existing, False

        # Resolve the reward policy BEFORE any durable state is claimed: an
        # unconfigured policy or a forfeited reward must record nothing
        # (invariant 6) — a claim written here would outlive the failure and
        # permanently block the referred customer's reward.
        if policy is None:
            raise RewardPolicyUnconfiguredError(
                "no reward policy configured: referral credit amount cannot be resolved"
            )
        credit_minor, currency = await policy(referrer_id, qualification)
        if credit_minor <= 0:
            raise RewardNotPayableError(
                f"reward policy resolved no credit for referrer {referrer_id} "
                f"({credit_minor} {currency}); reward forfeited"
            )

        # One reward per referred customer: take the claim insert-once. A
        # replay of this attribution finds its own claim; anybody else's is
        # a second reward for the same customer and is refused.
        claimed = _referee_claims.put_if_absent(referee_id, key)
        if not claimed:
            winner = _referee_claims.get(referee_id)
            if winner != key:
                raise AlreadyRewardedError(referee_id, str(winner))

        record = SettlementRecord(
            charge_key=key,
            request_id=request_id,
            referrer_id=referrer_id,
            referee_id=referee_id,
            qualifying_event_id=qualification.qualifying_event_id,
            month_start=qualification.paid_activation_at,
            month_end=qualification.month_ends_at,
            credit_minor=credit_minor,
            currency=currency,
            status=SettlementStatus.SETTLED,
            settled_at=datetime.now(UTC),
            evidence_json=_canonical_json(evidence),
        )
        inserted = settlements.put_if_absent(key, record.model_dump(mode="json"))
        if not inserted:
            existing = _load_settlement(key)
            assert existing is not None  # put_if_absent adopts the winner on conflict
            return existing, False

        logger.info(
            "referral credit settled: referrer=%s referee=%s amount=%d %s event=%s",
            referrer_id,
            referee_id,
            credit_minor,
            currency,
            qualification.qualifying_event_id,
        )
        return record, True


# --------------------------------------------------------------------------- #
# Reversal
# --------------------------------------------------------------------------- #


async def reverse_settlement(
    *,
    settlement_id: str,
    reversal_event_id: str,
    reason: str,
    evidence: dict[str, Any] | None = None,
) -> tuple[ReversalRecord, bool]:
    """Reverse a settled credit for a post-vesting refund or chargeback (AC2).

    Returns ``(record, inserted)``. A replayed reversal event returns the
    original receipt with ``inserted=False`` — re-applying the stored status
    projection if an earlier attempt was interrupted between the receipt and
    the projection write. Raises
    :class:`SettlementNotFoundError` for an unknown settlement and
    :class:`DuplicateReversalError` when a *different* reversal event already
    reversed it — the debit is the full credited amount and there is never a
    second correction identity.
    """
    target = get_settlement_by_id(settlement_id)
    if target is None:
        raise SettlementNotFoundError(settlement_id)

    key = reversal_key_for(settlement_id, reversal_event_id)
    async with _get_lock(key):
        existing_doc = reversals.get(key)
        if existing_doc is not None:
            receipt = ReversalRecord.model_validate(existing_doc)
            # Recovery proof (issue #2723 closeout box b): the stored status
            # is a projection written after this receipt; if the process
            # crashed between the two writes, re-applying the projection here
            # converges the stored row before the original receipt returns.
            _project_reversal_status(receipt.charge_key)
            return receipt, False

        # A cached scan also catches a legacy pre-pointer reversal that is
        # already visible locally, but it is NOT the decision: cache-only
        # ``values()`` is blind to rows another store instance wrote, so two
        # workers over one backend could each pass it. The decision is the
        # insert-once pointer below, which the durable backend adjudicates.
        prior = [
            ReversalRecord.model_validate(doc)
            for doc in reversals.values()
            if doc.get("settlement_id") == settlement_id
        ]
        if prior:
            raise DuplicateReversalError(settlement_id, prior[0].reversal_key)

        # One correction identity per settlement, claimed insert-once before
        # the receipt is written. A replay of the winning reversal event —
        # including one that crashed between pointer and receipt — finds its
        # own pointer and finishes writing the receipt; a different reversal
        # event is refused even when this cache has never seen the first
        # reversal (invariant 7, AC2).
        took = _settlement_reversal.put_if_absent(settlement_id, key)
        if not took:
            winner = _settlement_reversal.get(settlement_id)
            if winner != key:
                raise DuplicateReversalError(settlement_id, str(winner))

        record = ReversalRecord(
            reversal_key=key,
            settlement_id=settlement_id,
            charge_key=target.charge_key,
            referrer_id=target.referrer_id,
            reversal_event_id=reversal_event_id,
            reason=reason,
            credit_minor=target.credit_minor,
            currency=target.currency,
            reversed_at=datetime.now(UTC),
            evidence_json=_canonical_json(evidence),
        )
        inserted = reversals.put_if_absent(key, record.model_dump(mode="json"))
        if not inserted:
            receipt = ReversalRecord.model_validate(reversals.get(key))
            # A receipt this instance did not write (another worker won the
            # insert) means the settlement is reversed here too: converge the
            # local projection before returning the winner's receipt.
            _project_reversal_status(receipt.charge_key)
            return receipt, False

        # The receipt is now the durable reversal fact; the stored status is
        # only a projection. A crash before this write cannot show a stale
        # settled status (reads derive from the receipt, invariant 8), and a
        # replay of this same event re-applies the interrupted projection.
        _project_reversal_status(target.charge_key)
        logger.info(
            "referral credit reversed: settlement=%s amount=%d %s reason=%s event=%s",
            settlement_id,
            record.credit_minor,
            record.currency,
            reason,
            reversal_event_id,
        )
        return record, True


# --------------------------------------------------------------------------- #
# Read projections
# --------------------------------------------------------------------------- #


def _reversed_settlement_ids() -> frozenset[str]:
    """Settlement ids that have a durable reversal receipt.

    The receipt (an append-only ``reversals`` row keyed by
    ``(settlement_id, reversal_event_id)``) is the authoritative reversal
    fact; this is the same cache projection the balance derivation reads,
    reconciled by the restart ``initialize()`` reload.
    """
    return frozenset(
        settlement_id
        for doc in reversals.values()
        if (settlement_id := doc.get("settlement_id")) is not None
    )


def _with_derived_status(
    record: SettlementRecord, reversed_ids: frozenset[str] | None = None
) -> SettlementRecord:
    """Overlay the status derived from the authoritative reversal receipts.

    The stored ``status`` is a projection written after the receipt (a crash
    between the two writes must not be able to show a stale settled status —
    issue #2723 closeout box b), so every read derives from the receipts the
    way the balance does. A receipt for the settlement *is* the reversal: no
    decision reads the stored field, so this cannot change exactly-once
    behavior — only what is reported.
    """
    ids = _reversed_settlement_ids() if reversed_ids is None else reversed_ids
    if record.settlement_id in ids and record.status is not SettlementStatus.REVERSED:
        return record.model_copy(update={"status": SettlementStatus.REVERSED})
    return record


def _project_reversal_status(charge_key: str) -> None:
    """(Re-)apply the ``REVERSED`` status projection for one settlement.

    Idempotent and crash-safe (invariant 8): this runs after the durable
    receipt insert, so a crash before it leaves the stored row stale
    "settled" — the same-event replay calls this again before returning the
    original receipt, converging the stored row.
    """
    doc = settlements.get(charge_key)
    if doc is None or doc.get("status") == SettlementStatus.REVERSED.value:
        return
    stored = SettlementRecord.model_validate(doc)
    settlements[charge_key] = stored.model_copy(
        update={"status": SettlementStatus.REVERSED}
    ).model_dump(mode="json")


def _load_settlement(key: str) -> SettlementRecord | None:
    doc = settlements.get(key)
    if doc is None:
        return None
    return _with_derived_status(SettlementRecord.model_validate(doc))


def get_settlement(charge_key: str) -> SettlementRecord | None:
    """Look up a settlement by its canonical charge key."""
    return _load_settlement(charge_key)


def get_settlement_by_id(settlement_id: str) -> SettlementRecord | None:
    """Look up a settlement by its settlement id."""
    reversed_ids = _reversed_settlement_ids()
    for doc in settlements.values():
        if doc.get("settlement_id") == settlement_id:
            return _with_derived_status(SettlementRecord.model_validate(doc), reversed_ids)
    return None


def get_settlements_for_referrer(referrer_id: str) -> list[SettlementRecord]:
    """Return every settlement record for a referrer."""
    reversed_ids = _reversed_settlement_ids()
    return [
        _with_derived_status(SettlementRecord.model_validate(doc), reversed_ids)
        for doc in settlements.values()
        if doc.get("referrer_id") == referrer_id
    ]


def get_reversals_for_settlement(settlement_id: str) -> list[ReversalRecord]:
    """Return every reversal record for a settlement."""
    return [
        ReversalRecord.model_validate(doc)
        for doc in reversals.values()
        if doc.get("settlement_id") == settlement_id
    ]


def get_balance(referrer_id: str) -> ReferralBalance:
    """Derive a referrer's balance from the settlement + reversal logs (AC3).

    Recomputed on every read; no balance is stored anywhere.
    """
    total_settled = 0
    settled_count = 0
    total_reversed = 0
    reversed_count = 0

    for doc in settlements.values():
        if doc.get("referrer_id") != referrer_id:
            continue
        total_settled += int(doc["credit_minor"])
        settled_count += 1

    for rev in get_reversals_for_referrer(referrer_id):
        total_reversed += rev.credit_minor
        reversed_count += 1

    return ReferralBalance(
        referrer_id=referrer_id,
        total_settled_minor=total_settled,
        total_reversed_minor=total_reversed,
        net_minor=total_settled - total_reversed,
        settled_count=settled_count,
        reversed_count=reversed_count,
        computed_at=datetime.now(UTC),
    )


def get_reversals_for_referrer(referrer_id: str) -> list[ReversalRecord]:
    """Return every reversal record for a referrer."""
    return [
        ReversalRecord.model_validate(doc)
        for doc in reversals.values()
        if doc.get("referrer_id") == referrer_id
    ]


def reset_ledger() -> None:
    """Clear the in-process caches. Test-only; never call in production."""
    for store in (settlements, reversals, _referee_claims, _settlement_reversal):
        for key in list(store.keys()):
            store.pop(key)
    _settle_locks.clear()
