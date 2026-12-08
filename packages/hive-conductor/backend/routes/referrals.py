"""Referral credit settlement routes (#2723).

Authoritative commercial ledger for referral credits. These routes are
deliberately kept **outside** the core graph runtime and **separate** from
the quota panel (``/v1/quotas/*``), which tracks provider token usage via
LiteLLM. Referral economics and provider usage are different authorities
with different lifecycle, reversal, and audit requirements (AC4).

Endpoints:
    POST /v1/referrals/settle    — settle a credit exactly once
    POST /v1/referrals/reverse   — reverse (refund / chargeback) a settlement
    GET  /v1/referrals/balance/{referrer_id}  — derived balance snapshot
    GET  /v1/referrals/settlements/{referrer_id} — settlement history
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from models.referral import ReferralConversionTier
from pydantic import BaseModel, ConfigDict, Field
from services import referral_ledger

logger = logging.getLogger(__name__)

router = APIRouter(tags=["referrals"])


# --------------------------------------------------------------------------- #
# Request / response schemas
# --------------------------------------------------------------------------- #


class SettleRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    referrer_id: str
    referee_id: str
    conversion_event_id: str
    conversion_tier: ReferralConversionTier
    evidence: dict = Field(default_factory=dict)


class SettleResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    settlement_id: str
    idempotency_key: str
    status: str
    credit_amount: float
    settled_at: str | None = None
    is_duplicate: bool = False


class ReverseRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    settlement_id: str
    reason: str
    evidence: dict = Field(default_factory=dict)


class ReverseResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    reversal_id: str
    settlement_id: str
    credit_amount: float
    reversed_at: str
    reason: str


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #


@router.post("/settle")
async def settle_credit(body: SettleRequest) -> dict:
    """Settle a referral credit exactly once (AC1).

    Concurrent retries / replayed billing events with the same
    ``(referrer_id, conversion_event_id)`` return the same settlement
    record — exactly one reward is issued regardless of how many times
    the endpoint is called.
    """
    # Check for pre-existing settlement to flag idempotent hit.
    from services.referral_ledger import _idempotency_key

    key = _idempotency_key(body.referrer_id, body.conversion_event_id)
    pre_existing = referral_ledger.get_settlement(key)

    rec = await referral_ledger.settle_referral_credit(
        referrer_id=body.referrer_id,
        referee_id=body.referee_id,
        conversion_event_id=body.conversion_event_id,
        conversion_tier=body.conversion_tier,
        evidence=body.evidence,
    )

    return {
        "settlement_id": rec.settlement_id,
        "idempotency_key": rec.idempotency_key,
        "status": rec.status.value,
        "credit_amount": rec.credit_amount,
        "settled_at": rec.settled_at.isoformat() if rec.settled_at else None,
        "is_duplicate": pre_existing is not None,
    }


@router.post("/reverse")
async def reverse_credit(body: ReverseRequest) -> dict:
    """Reverse a settled referral credit (refund / chargeback) — AC2.

    The reversal is append-only: the original settlement stays intact and
    a reversal record is appended. A settlement that is already fully
    reversed returns 409 Conflict.
    """
    try:
        rev = await referral_ledger.reverse_settlement(
            settlement_id=body.settlement_id,
            reason=body.reason,
            evidence=body.evidence,
        )
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=f"settlement {body.settlement_id} not found",
        ) from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return {
        "reversal_id": rev.reversal_id,
        "settlement_id": rev.settlement_id,
        "credit_amount": rev.credit_amount,
        "reversed_at": rev.reversed_at.isoformat(),
        "reason": rev.reason,
    }


@router.get("/balance/{referrer_id}")
def get_balance(referrer_id: str) -> dict:
    """Derived balance snapshot for a referrer (AC3).

    Balances and lifetime progression are computed from the settlement +
    reversal logs — never from a separately stored balance that could drift.
    """
    bal = referral_ledger.get_balance(referrer_id)
    return {
        "referrer_id": bal.referrer_id,
        "total_settled": bal.total_settled,
        "total_reversed": bal.total_reversed,
        "net_balance": bal.net_balance,
        "settled_count": bal.settled_count,
        "reversed_count": bal.reversed_count,
        "lifetime_credits": bal.lifetime_credits,
        "computed_at": bal.computed_at.isoformat(),
    }


@router.get("/settlements/{referrer_id}")
def list_settlements(referrer_id: str) -> dict:
    """List all settlement records for a referrer."""
    records = referral_ledger.get_settlements_for_referrer(referrer_id)
    return {
        "referrer_id": referrer_id,
        "settlements": [
            {
                "settlement_id": r.settlement_id,
                "idempotency_key": r.idempotency_key,
                "conversion_event_id": r.conversion_event_id,
                "conversion_tier": r.conversion_tier.value,
                "credit_amount": r.credit_amount,
                "status": r.status.value,
                "settled_at": r.settled_at.isoformat() if r.settled_at else None,
            }
            for r in records
        ],
    }
