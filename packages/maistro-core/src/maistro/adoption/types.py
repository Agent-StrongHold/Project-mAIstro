"""Post-settlement adoption contracts (#2725).

After an external interaction is confirmed settled, the participant may be
shown a success receipt and an *optional* trial opt-in. The types here are the
whole vocabulary of that flow, deliberately narrow:

- nothing in this module names the originating tenant, its membership, or the
  interaction content: the offer and the decision records are built from
  allow-listed facts only, so "no originating data/membership leak" holds by
  construction rather than by redaction after the fact;
- :class:`TrialOffer` intentionally carries no duration, credits or limits:
  trial entitlement policy is #2715's contract and the trial economics are
  unratified owner decisions (#2708 D1, #2709 D2). B3 offers the *invitation*;
  it never mints entitlements itself;
- adoption is optional by definition: a declined decision is a first-class,
  recorded outcome that leaves the settled interaction untouched;
- datetimes are UTC-aware by contract; the flow never interprets naive
  wall-clock values it was handed.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

#: Non-blank string contract for adoption identifiers and labels.
NonBlankStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class PromotionMode(StrEnum):
    """Tenant-resolved promotion gate for the post-settlement surface.

    The *tenant policy authority* (#2716 seam) resolves which mode applies to
    one settled interaction; this flow only enforces the resolved value. There
    is deliberately no default mode: a caller that cannot name the tenant's
    resolved mode must fail closed (treat it as :attr:`OFF`) rather than guess
    towards promotion.
    """

    OFF = "off"
    OPT_IN = "opt_in"


class TrialDecisionKind(StrEnum):
    """The participant's explicit trial decision."""

    ACCEPTED = "accepted"
    DECLINED = "declined"


class ConversionStage(StrEnum):
    """Coarse funnel milestones emitted as privacy-safe conversion events.

    These are adoption-funnel markers, not execution lifecycle states: they
    never gate, schedule or retry anything, so they stay outside the
    execution-lifecycle ledger by construction.
    """

    OFFER_SHOWN = "offer_shown"
    TRIAL_ACCEPTED = "trial_accepted"
    TRIAL_DECLINED = "trial_declined"


class SettlementEvidence(BaseModel):
    """The typed fact one settled external interaction produces.

    This is the seam the canonical settlement path (#2721: NodeRun
    answer/resume) fills in. The adoption flow *reads* it and never settles,
    mutates or re-resolves an interaction: no second ticket lifecycle, no
    parallel authority over runs.

    ``interaction_ref`` is an opaque token the participant's host already
    understands; confidential interaction content must never be placed here.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    settlement_id: NonBlankStr = Field(..., description="Canonical settlement record id.")
    interaction_ref: NonBlankStr = Field(
        ...,
        description="Opaque interaction token; never interaction content.",
    )
    outcome: NonBlankStr = Field(
        ...,
        description="Settled outcome label rendered on the receipt.",
    )
    settled_at: datetime = Field(..., description="When settlement was confirmed (UTC).")
    settled: bool = Field(
        ...,
        description="True only after the canonical settlement path confirmed.",
    )


class SettlementReceipt(BaseModel):
    """Always-accessible proof the interaction settled.

    A receipt is derived deterministically from its :class:`SettlementEvidence`
    and is never stored or mutated by adoption decisions: accepting or
    declining a trial cannot change, hide or invalidate it (AC: the receipt
    stays accessible and the interaction remains settled either way).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    receipt_token: str = Field(
        ...,
        description="Unguessable capability token; the receipt's address.",
    )
    settlement_id: str
    interaction_ref: str = Field(
        ...,
        description="Opaque interaction token; never interaction content.",
    )
    outcome: str
    settled_at: datetime
    evidence_digest: str = Field(
        ...,
        description="Hex digest binding this receipt to its settlement facts.",
    )


class TrialOffer(BaseModel):
    """The optional opt-in invitation shown after settlement.

    No trial duration, credits or elevated limits live here: those are
    #2715/#2708 concerns. The offer is an invitation plus the exact consent
    text version a participant must acknowledge to accept. The offer's stable
    identity is the deterministic function of ``settlement_id`` the service
    derives; a decision records that identity, not a minted field.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    receipt_token: str
    settlement_id: str
    promotion_mode: PromotionMode
    title: str
    description: str
    consent_text_version: str = Field(
        ...,
        description="Version of the consent text acceptance acknowledges.",
    )


class TrialDecision(BaseModel):
    """The recorded explicit decision on a trial offer.

    The record carries adoption-scoped facts only. There is deliberately no
    field for a tenant id, originating workspace, membership or interaction
    content: the pseudonym is the only participant identifier conversion
    reporting may see, and only when a deployment provisioned a salt for it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    decision_id: str = Field(
        ...,
        description="Stable decision identity; idempotent per settlement.",
    )
    offer_id: str | None = Field(
        default=None,
        description="Deterministic offer identity; None when promotion was off.",
    )
    settlement_id: str
    kind: TrialDecisionKind
    consent_text_version: str | None = Field(
        default=None,
        description="Consent text acknowledged; required for accepted decisions.",
    )
    decided_at: datetime = Field(
        ...,
        description="When the decision was recorded (UTC).",
    )
    account_workspace_id: str | None = Field(
        default=None,
        description="Isolated personal workspace created by explicit registration.",
    )
    pseudonym: str | None = Field(
        default=None,
        description="Salted HMAC of the verified identity ref; None without salt.",
    )


class ConversionEvent(BaseModel):
    """Privacy-safe conversion fact for adoption-funnel reporting (#2726).

    The vocabulary is closed: stage, coarse time, policy mode and the optional
    pseudonym. Anything tenant-, membership- or content-shaped is absent by
    construction — :meth:`to_payload` is the entire serialization surface, and
    the flow emits nothing outside it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    stage: ConversionStage
    occurred_at: datetime
    promotion_mode: PromotionMode
    pseudonym: str | None = None

    def to_payload(self) -> dict[str, Any]:
        """Return the complete, privacy-safe serialization of this event."""
        return {
            "stage": self.stage.value,
            "occurred_at": self.occurred_at.isoformat(),
            "promotion_mode": self.promotion_mode.value,
            "pseudonym": self.pseudonym,
        }
