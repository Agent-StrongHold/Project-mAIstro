"""Adoption surface: post-settlement receipt, offer and decision (#2725).

Three capability-token routes for the external participant plus one
shared-secret registration route for the settlement path:

- ``GET  /v1/adoption/receipts/{receipt_token}`` — the always-accessible
  success receipt. Pure derivation from the settlement facts, so it answers
  identically before and after any trial decision.
- ``GET  /v1/adoption/receipts/{receipt_token}/offer`` — the optional trial
  opt-in; ``204`` with no body when the tenant's resolved promotion mode is
  ``off`` (the restricted surface contains no promotion payload).
- ``POST /v1/adoption/receipts/{receipt_token}/decision`` — explicit accept or
  decline; acceptance requires acknowledged consent and reuses the verified
  identity through the account-provisioner port (#2714 seam).
- ``POST /v1/adoption/settlements`` — where the canonical settlement path
  (#2721 seam) registers a confirmed settlement and its tenant-resolved
  promotion mode. Guarded by ``adoption_settlement_secret`` (the webhook
  precedent); unconfigured deployments fail closed with ``503``.

The participant routes authenticate by receipt-token capability, not by
Workspace principal: the external participant holds no Workspace membership
and must never gain one here. #2719's scoped external gateway can sit in
front of these routes; this module adds no second authorization authority.
"""

from __future__ import annotations

import asyncio
import hmac
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.adoption import (
    AccountProvisioner,
    DecisionConflictError,
    ExplicitConsentRequiredError,
    InMemoryTrialDecisionStore,
    LoggingConversionEventSink,
    PromotionMode,
    ProvisionerRequiredError,
    SettlementEvidence,
    TrialDecision,
    TrialDecisionKind,
    TrialOfferService,
    TrialProhibitedError,
    UnsettledInteractionError,
    VerifiedIdentityRequiredError,
)
from maistro.config.settings import Settings, get_settings

router = APIRouter(prefix="/adoption", tags=["adoption"])

_SETTLEMENT_HEADER = "X-Adoption-Settlement-Secret"


def _utc_now() -> datetime:
    return datetime.now(UTC)


class SettlementRegistration(BaseModel):
    """One confirmed settlement and its tenant-resolved promotion gate.

    The registration carries only the adoption-safe evidence fields; the
    tenant-policy authority (#2716 seam) resolves ``promotion_mode`` before
    registering, so tenant identity itself never enters this surface.
    """

    model_config = ConfigDict(extra="forbid")

    settlement_id: str = Field(min_length=1)
    interaction_ref: str = Field(min_length=1)
    outcome: str = Field(min_length=1)
    settled: bool = True
    promotion_mode: PromotionMode

    def to_evidence(self) -> SettlementEvidence:
        """Project the registration onto the adoption settlement contract."""
        return SettlementEvidence(
            settlement_id=self.settlement_id,
            interaction_ref=self.interaction_ref,
            outcome=self.outcome,
            settled_at=_utc_now(),
            settled=self.settled,
        )


class SettlementRegistered(BaseModel):
    """The registration acknowledgement: the receipt's capability token."""

    model_config = ConfigDict(extra="forbid")

    receipt_token: str


class DecisionRequest(BaseModel):
    """An explicit trial decision from the participant.

    ``verified_identity_ref`` is supplied by the external gateway after its
    own verification (#2719/#2714 seams); this surface never verifies
    identities itself and never derives one from interaction data.
    """

    model_config = ConfigDict(extra="forbid")

    kind: TrialDecisionKind
    consent_acknowledged: bool = False
    consent_text_version: str | None = None
    verified_identity_ref: str | None = None


class DecisionResponse(BaseModel):
    """The recorded decision plus the still-accessible receipt token."""

    model_config = ConfigDict(extra="forbid")

    decision: TrialDecision
    receipt_token: str


class InMemorySettlementIndex:
    """Receipt-token index of registered settlements (host-lane seam).

    The canonical settlement path registers each confirmed settlement here so
    the capability routes can resolve evidence from a receipt token. It is
    the composition point #2719/#2720's external host replaces with its own
    durable settlement lookup; the adoption domain itself stays storage-free
    by design (receipts are derived, decisions live in the canonical event
    authority).
    """

    def __init__(self) -> None:
        self._by_token: dict[str, tuple[SettlementEvidence, PromotionMode]] = {}
        self._lock = asyncio.Lock()

    async def register(self, registration: SettlementRegistration, receipt_token: str) -> None:
        async with self._lock:
            self._by_token.setdefault(
                receipt_token, (registration.to_evidence(), registration.promotion_mode)
            )

    async def lookup(self, receipt_token: str) -> tuple[SettlementEvidence, PromotionMode] | None:
        return self._by_token.get(receipt_token)


_settlements = InMemorySettlementIndex()
_decisions = InMemoryTrialDecisionStore()


def get_adoption_service(
    settings: Annotated[Settings, Depends(get_settings)],
) -> TrialOfferService:
    """Build the flow service for one request from deployment settings."""
    return TrialOfferService(
        decision_store=_decisions,
        receipt_token_secret=settings.adoption_receipt_token_secret,
        pseudonym_salt=settings.adoption_pseudonym_salt or None,
        conversion_sink=LoggingConversionEventSink(),
    )


def get_account_provisioner() -> AccountProvisioner | None:
    """Return the wired explicit-registration provisioner (#2714 seam).

    Deployments override this dependency to wire their account-conversion
    implementation. The default is ``None``, which makes acceptance fail
    closed with ``503`` — never a hidden account creation.
    """
    return None


async def _resolve(
    receipt_token: str, settings: Settings
) -> tuple[TrialOfferService, SettlementEvidence, PromotionMode]:
    """Resolve a receipt token to its service, evidence and policy mode."""
    if not settings.adoption_receipt_token_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="adoption surface is not configured",
        )
    service = get_adoption_service(settings)
    registered = await _settlements.lookup(receipt_token)
    if registered is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="unknown receipt",
        )
    evidence, policy_mode = registered
    return service, evidence, policy_mode


@router.post("/settlements", response_model=SettlementRegistered)
async def register_settlement(
    registration: SettlementRegistration,
    settings: Annotated[Settings, Depends(get_settings)],
    x_adoption_settlement_secret: Annotated[str | None, Header()] = None,
) -> SettlementRegistered:
    """Register a confirmed settlement (canonical settlement path, #2721 seam)."""
    if not settings.adoption_settlement_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="settlement registration is not configured",
        )
    presented = x_adoption_settlement_secret or ""
    if not hmac.compare_digest(presented, settings.adoption_settlement_secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid settlement secret",
        )
    service = TrialOfferService(
        decision_store=_decisions,
        receipt_token_secret=settings.adoption_receipt_token_secret,
    )
    try:
        receipt = await service.receipt_for(registration.to_evidence())
    except UnsettledInteractionError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error
    await _settlements.register(registration, receipt.receipt_token)
    return SettlementRegistered(receipt_token=receipt.receipt_token)


@router.get("/receipts/{receipt_token}")
async def get_receipt(
    receipt_token: str,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, object]:
    """Return the settlement receipt; accessible regardless of trial state."""
    service, evidence, _policy_mode = await _resolve(receipt_token, settings)
    receipt = await service.receipt_for(evidence)
    return receipt.model_dump(mode="json")


@router.get("/receipts/{receipt_token}/offer", response_model=None)
async def get_offer(
    receipt_token: str,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, object] | Response:
    """Return the optional trial offer, or ``204`` when promotion is off.

    ``204`` carries no body at all: the no-promotion surface contains no
    promotional payload, not even a stub offer.
    """
    service, evidence, policy_mode = await _resolve(receipt_token, settings)
    offer = await service.offer_for(evidence, policy_mode)
    if offer is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return offer.model_dump(mode="json")


@router.post("/receipts/{receipt_token}/decision", response_model=DecisionResponse)
async def post_decision(
    receipt_token: str,
    request: DecisionRequest,
    settings: Annotated[Settings, Depends(get_settings)],
    provisioner: Annotated[AccountProvisioner | None, Depends(get_account_provisioner)] = None,
) -> DecisionResponse:
    """Record the participant's explicit trial decision."""
    service, evidence, policy_mode = await _resolve(receipt_token, settings)
    try:
        decision = await service.decide(
            evidence,
            policy_mode,
            request.kind,
            verified_identity_ref=request.verified_identity_ref,
            consent_text_version=request.consent_text_version,
            consent_acknowledged=request.consent_acknowledged,
            provisioner=provisioner,
        )
    except TrialProhibitedError as error:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(error)) from error
    except (ExplicitConsentRequiredError, VerifiedIdentityRequiredError) as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        ) from error
    except ProvisionerRequiredError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error)
        ) from error
    except (DecisionConflictError, UnsettledInteractionError) as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
    return DecisionResponse(
        decision=decision,
        receipt_token=service.receipt_token_for(evidence),
    )


__all__ = [
    "DecisionRequest",
    "DecisionResponse",
    "InMemorySettlementIndex",
    "SettlementRegistered",
    "SettlementRegistration",
    "get_account_provisioner",
    "get_adoption_service",
    "router",
]
