"""Pydantic models for the referral credit settlement ledger (#2723).

The commercial referral ledger is authoritative for referral credit lifecycle:
attribution -> qualification -> settlement -> reversal. It is deliberately
kept separate from the provider quota ledger (LiteLLM spend tracking) and
from core graph runtime state.

Key invariants:
- Every settlement is keyed by a server-generated idempotency key derived
  from (referrer_id, conversion_event_id) so replays are safe.
- A settled credit is immutable except via an explicit reversal record.
- Balances are always derived from the settlement log, never stored
  separately (no drift between a cached balance and the log).
"""

from __future__ import annotations

import enum
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class ReferralConversionTier(enum.StrEnum):
    """Only full-month paid conversions are credit-eligible (#2723)."""

    FULL_MONTH_PAID = "full_month_paid"


class SettlementStatus(enum.StrEnum):
    PENDING = "pending"
    SETTLED = "settled"
    REVERSED = "reversed"


class ReferralAttribution(BaseModel):
    """Server-generated attribution record linking a conversion to a referrer.

    The attribution key is derived deterministically from the conversion
    event so that duplicate webhooks / replays map to the same record.
    """

    model_config = ConfigDict(extra="ignore")

    attribution_id: str = Field(default_factory=lambda: str(uuid4()))
    referrer_id: str
    referee_id: str
    conversion_event_id: str
    conversion_tier: ReferralConversionTier
    evidence: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SettlementRecord(BaseModel):
    """Immutable settlement row: one per (referrer, conversion_event_id).

    ``idempotency_key`` is the canonical dedup key. It is server-generated
    as ``f"ref-settle:{referrer_id}:{conversion_event_id}"`` so concurrent
    retries and replayed billing events collapse to one reward (#2723 AC1).
    """

    model_config = ConfigDict(extra="ignore")

    settlement_id: str = Field(default_factory=lambda: str(uuid4()))
    idempotency_key: str
    referrer_id: str
    referee_id: str
    conversion_event_id: str
    conversion_tier: ReferralConversionTier
    credit_amount: float
    status: SettlementStatus = SettlementStatus.PENDING
    settled_at: datetime | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class ReversalRecord(BaseModel):
    """Explicit reversal (refund / chargeback) of a settled credit (#2723 AC2).

    A reversal does not delete the settlement — it appends a debit so the
    audit trail is append-only and the net balance stays derivable.
    """

    model_config = ConfigDict(extra="ignore")

    reversal_id: str = Field(default_factory=lambda: str(uuid4()))
    settlement_id: str
    idempotency_key: str
    referrer_id: str
    reason: str  # "refund" | "chargeback" | "fraud" | policy reason
    credit_amount: float  # positive number debited from balance
    reversed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    evidence: dict[str, Any] = Field(default_factory=dict)


class ReferralBalance(BaseModel):
    """Derived balance snapshot for a referrer.

    This is a read projection — the authoritative source is the settlement
    log plus the reversal log. Balances and lifetime progression follow the
    ratified policy (#2723 AC3).
    """

    model_config = ConfigDict(extra="ignore")

    referrer_id: str
    total_settled: float = 0.0
    total_reversed: float = 0.0
    net_balance: float = 0.0
    settled_count: int = 0
    reversed_count: int = 0
    lifetime_credits: float = 0.0  # cumulative settled, never decreases
    computed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
