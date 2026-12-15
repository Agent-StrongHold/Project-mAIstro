"""Referral credit settlement routes (#2723).

HTTP surface of the engine-side settlement adapter (see
``services/referral_ledger.py``). Kept **outside** the core graph runtime and
**separate** from the quota panel (``/v1/quotas/*``), which tracks provider
token usage via LiteLLM (AC4).

Endpoints:
    POST /v1/referrals/settle    — settle one qualified referral exactly once
    POST /v1/referrals/reverse   — reverse a settled credit (refund/chargeback)
    GET  /v1/referrals/balance/{referrer_id}  — derived balance snapshot
    GET  /v1/referrals/settlements/{referrer_id} — settlement history

Authorization: both mutations carry ``billing.write`` (``PROTECTED_OPS``) —
the caller posts authoritative billing facts. The reads are owner-or-operator:
a principal may read its own balance and history; anybody else's requires the
admin role or ``billing.write``. Commercial balances are not a cross-principal
read surface (same posture as the operator-only RUM aggregate).
"""

from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from services import referral_ledger
from services.request_principal import request_principal

from maistro.referral.qualification import BillingEvent

logger = logging.getLogger(__name__)

router = APIRouter(tags=["referrals"])


# --------------------------------------------------------------------------- #
# Request / response schemas
# --------------------------------------------------------------------------- #


class BillingEventIn(BaseModel):
    """One authoritative billing event for the referred customer (B6 contract).

    Mirrors ``maistro.referral.qualification.BillingEvent``; the ledger builds
    the contract dataclass, so the closed event vocabulary, the timezone-aware
    datetime requirement and the per-kind field rules are enforced there.
    """

    model_config = ConfigDict(extra="ignore")

    event_id: str
    kind: str
    occurred_at: datetime
    payment_id: str | None = None
    reverses_payment_id: str | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    amount_paid_minor: int | None = None
    currency: str | None = None

    def to_billing_event(self) -> BillingEvent:
        return BillingEvent(
            event_id=self.event_id,
            kind=self.kind,
            occurred_at=self.occurred_at,
            payment_id=self.payment_id,
            reverses_payment_id=self.reverses_payment_id,
            period_start=self.period_start,
            period_end=self.period_end,
            amount_paid_minor=self.amount_paid_minor,
            currency=self.currency,
        )


class SettleRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    referrer_id: str
    referee_id: str
    #: Audit correlation only (ADR-100826-c0e1); never dedupes.
    request_id: str | None = None
    billing_events: list[BillingEventIn]
    evidence: dict = Field(default_factory=dict)


class ReverseRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    settlement_id: str
    #: The provider's refund/chargeback event id — the reversal's identity.
    reversal_event_id: str
    reason: str
    evidence: dict = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _require_owner_or_operator(request: Request, referrer_id: str) -> None:
    """Refuse a cross-principal commercial read unless the caller is an operator."""
    principal = request_principal(request)
    if principal is None or not principal.actor_id():
        raise HTTPException(status_code=401, detail="Authentication required")
    if (
        principal.user_id == referrer_id
        or principal.is_admin
        or principal.has_permission("billing.write")
    ):
        return
    raise HTTPException(
        status_code=403,
        detail="referral balances are readable by their owner or a billing operator",
    )


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #


@router.post("/settle")
async def settle_credit(body: SettleRequest) -> dict:
    """Settle a qualified referral exactly once (AC1).

    The ledger re-derives qualification from the posted billing events; only
    a conversion whose full paid month elapsed unreversed is rewarded. A
    replay — concurrent or after a restart — returns the original receipt.
    """
    try:
        events = [event.to_billing_event() for event in body.billing_events]
        rec, inserted = await referral_ledger.settle_referral_credit(
            referrer_id=body.referrer_id,
            referee_id=body.referee_id,
            billing_events=events,
            request_id=body.request_id,
            evidence=body.evidence,
        )
    except referral_ledger.SelfReferralError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        # BillingEvent validation (422) or NotQualifiedError / AlreadyRewardedError (409).
        if isinstance(
            exc, referral_ledger.NotQualifiedError | referral_ledger.AlreadyRewardedError
        ):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except referral_ledger.RewardPolicyUnconfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except referral_ledger.RewardNotPayableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return {
        "settlement_id": rec.settlement_id,
        "charge_key": rec.charge_key,
        "request_id": rec.request_id,
        "status": rec.status.value,
        "credit_minor": rec.credit_minor,
        "currency": rec.currency,
        "settled_at": rec.settled_at.isoformat(),
        "is_duplicate": not inserted,
    }


@router.post("/reverse")
async def reverse_credit(body: ReverseRequest) -> dict:
    """Reverse a settled credit for a post-vesting refund/chargeback (AC2).

    Append-only: the original settlement row stays and a reversal record is
    appended for the full credited amount. A replayed reversal event returns
    the original receipt; a different reversal event against an already
    reversed settlement is refused (409) — no second correction identity.
    """
    try:
        rev, inserted = await referral_ledger.reverse_settlement(
            settlement_id=body.settlement_id,
            reversal_event_id=body.reversal_event_id,
            reason=body.reason,
            evidence=body.evidence,
        )
    except referral_ledger.SettlementNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=f"settlement {body.settlement_id} not found",
        ) from exc
    except referral_ledger.DuplicateReversalError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return {
        "reversal_id": rev.reversal_id,
        "settlement_id": rev.settlement_id,
        "reversal_event_id": rev.reversal_event_id,
        "credit_minor": rev.credit_minor,
        "currency": rev.currency,
        "reversed_at": rev.reversed_at.isoformat(),
        "reason": rev.reason,
        "is_duplicate": not inserted,
    }


@router.get("/balance/{referrer_id}")
def get_balance(referrer_id: str, request: Request) -> dict:
    """Derived balance snapshot for a referrer (AC3) — owner or operator only."""
    _require_owner_or_operator(request, referrer_id)
    bal = referral_ledger.get_balance(referrer_id)
    return {
        "referrer_id": bal.referrer_id,
        "total_settled_minor": bal.total_settled_minor,
        "total_reversed_minor": bal.total_reversed_minor,
        "net_minor": bal.net_minor,
        "settled_count": bal.settled_count,
        "reversed_count": bal.reversed_count,
        "computed_at": bal.computed_at.isoformat(),
    }


@router.get("/settlements/{referrer_id}")
def list_settlements(referrer_id: str, request: Request) -> dict:
    """Settlement history for a referrer — owner or operator only."""
    _require_owner_or_operator(request, referrer_id)
    records = referral_ledger.get_settlements_for_referrer(referrer_id)
    return {
        "referrer_id": referrer_id,
        "settlements": [
            {
                "settlement_id": r.settlement_id,
                "charge_key": r.charge_key,
                "referee_id": r.referee_id,
                "qualifying_event_id": r.qualifying_event_id,
                "credit_minor": r.credit_minor,
                "currency": r.currency,
                "status": r.status.value,
                "settled_at": r.settled_at.isoformat(),
            }
            for r in records
        ],
    }
