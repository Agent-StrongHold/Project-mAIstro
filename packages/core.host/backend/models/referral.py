"""Pydantic models for the referral credit settlement ledger (#2723).

The settlement ledger is the engine-side conformance adapter for the
D4-designated authoritative commercial ledger (ADR-120826-5aba, "Canonical
ledger integration"): it emits one settlement transaction per qualified
attribution and one reversal transaction per post-vesting refund/chargeback.
It is deliberately separate from the provider quota ledger (LiteLLM spend
tracking) and from core graph runtime state.

Identity contract (ADR-100826-c0e1, reused unchanged):

- ``charge_key`` is the idempotency field. It is server-generated from the
  attribution identity — ``(referrer_id, referee_id, qualifying_event_id)``
  — and never from a client-supplied value. Reporting the same attribution
  again is the same logical settlement: nothing new is recorded and the
  original receipt is returned.
- ``request_id`` is the audit-correlation field. It may be client-influenced;
  it is stored and never deduped on.

Immutability: settlement and reversal records are frozen and their evidence
is held as a canonical JSON string, so a stored record cannot be edited in
place — the only permitted transition is the explicit status change an
appended reversal record carries (append-only reconciliation, AC2). That
stored status is a projection written after the durable reversal receipt:
reads derive it from the receipts (``referral_ledger._with_derived_status``)
so a crash between the two writes cannot retain stale settled status, and a
replayed reversal event re-applies the interrupted projection (issue #2723
closeout box b).

No reward amount is defined here. ADR-120826-5aba: "No engine code computes
a dollar amount"; the credit is resolved from the referrer's settled charges
by the configured reward policy (see ``services/referral_ledger.py``).
"""

from __future__ import annotations

import enum
import json
from datetime import datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class SettlementStatus(enum.StrEnum):
    SETTLED = "settled"
    REVERSED = "reversed"


class SettlementRecord(BaseModel):
    """One settlement transaction: exactly one per attribution identity.

    ``credit_minor``/``currency`` are the amount the configured reward policy
    resolved for the vesting period, in minor units — never a value this
    module defines.
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    settlement_id: str = Field(default_factory=lambda: str(uuid4()))
    charge_key: str
    request_id: str | None = None
    referrer_id: str
    referee_id: str
    qualifying_event_id: str
    month_start: datetime | None = None
    month_end: datetime | None = None
    credit_minor: int
    currency: str
    status: SettlementStatus = SettlementStatus.SETTLED
    settled_at: datetime
    evidence_json: str = "{}"

    def evidence(self) -> dict[str, Any]:
        """Return a fresh copy of the evidence mapping (never the stored one)."""
        loaded: dict[str, Any] = json.loads(self.evidence_json)
        return loaded


class ReversalRecord(BaseModel):
    """One reversal transaction: a post-vesting refund or chargeback debit.

    Keyed by ``reversal_key`` (server-generated from the settlement and the
    authoritative reversal event id) so a replayed refund webhook returns the
    original receipt and never mints a second correction identity (AC2).
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    reversal_id: str = Field(default_factory=lambda: str(uuid4()))
    reversal_key: str
    settlement_id: str
    charge_key: str
    referrer_id: str
    reversal_event_id: str
    reason: str  # "refund" | "chargeback" | policy reason
    credit_minor: int  # the full credited amount debited (ADR-120826-5aba)
    currency: str
    reversed_at: datetime
    evidence_json: str = "{}"

    def evidence(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(self.evidence_json)
        return loaded


class ReferralBalance(BaseModel):
    """Derived read projection over the settlement and reversal logs.

    Balances are recomputed from the logs on every read; no balance is stored,
    so nothing can drift. Whether settled credits advance any lifetime tier is
    the open D3 decision (#2710): this projection exposes the counters and
    asserts no progression policy.
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    referrer_id: str
    total_settled_minor: int = 0
    total_reversed_minor: int = 0
    net_minor: int = 0
    settled_count: int = 0
    reversed_count: int = 0
    computed_at: datetime
