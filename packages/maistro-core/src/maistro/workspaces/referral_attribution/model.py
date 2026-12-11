"""Domain model for durable privacy-safe referral attribution (#2717)."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: The provenance expiry window is a referral-reward term — an open parameter
#: of the owner decisions (#2709 D2 reward economics / #2711 D4 ownership), so
#: it is read from configuration at the D4 boundary instead of banked as a
#: literal (the shape the M7 commercial boundary fitness gate requires). A
#: deployment sets ``MAISTRO_REFERRAL_EXPIRY_DAYS``; the fallback only keeps
#: unconfigured runs on the previously shipped behavior until the owner record
#: ratifies a number. Malformed configuration fails loudly rather than being
#: silently re-guessed.
DEFAULT_REFERRAL_EXPIRY_DAYS = int(os.environ.get("MAISTRO_REFERRAL_EXPIRY_DAYS", "30"))
DEFAULT_POLICY_VERSION = "2026-12-08/v1"
#: The only tie-break this policy version defines: the first non-expired,
#: non-self provenance claim recorded for a customer is the one that becomes
#: ``ATTRIBUTED``; later claims for the same customer never displace it.
FIRST_ELIGIBLE_WINS = "first-eligible-wins"


class AttributionStatus(StrEnum):
    """Lifecycle of a referral record.

    * ``PROVENANCE`` — an interaction carried a referral token; the claim is
      recorded but not yet eligible for reward.
    * ``ATTRIBUTED`` — the customer was acquired while the provenance was
      still valid; exactly one row per customer reaches this state.
    """

    PROVENANCE = "provenance"
    ATTRIBUTED = "attributed"


class ReferralAttribution(BaseModel):
    """One referral provenance/attribution record.

    No PII is stored: ``customer_id``, ``referrer_id`` and ``referral_token``
    are opaque tenant-scoped identifiers. The protected customer payload
    (email, profile, billing data) lives in its own store and is never copied
    here.
    """

    model_config = ConfigDict(extra="forbid")

    attribution_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:16])
    tenant_id: str
    customer_id: str
    referrer_id: str
    referral_token: str
    status: AttributionStatus = AttributionStatus.PROVENANCE
    provenance_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    attributed_at: datetime | None = None
    expires_at: datetime | None = None
    policy_version: str = DEFAULT_POLICY_VERSION

    @field_validator("tenant_id", "customer_id", "referrer_id", "referral_token")
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value

    @model_validator(mode="after")
    def _normalize_timestamps(self) -> ReferralAttribution:
        object.__setattr__(self, "provenance_at", as_utc(self.provenance_at))
        if self.attributed_at is not None:
            object.__setattr__(self, "attributed_at", as_utc(self.attributed_at))
        if self.expires_at is not None:
            object.__setattr__(self, "expires_at", as_utc(self.expires_at))
        return self


class AttributionPolicy(BaseModel):
    """Tie-breaking and expiry rules published with every attribution row.

    * ``tie_breaker`` — currently ``first-eligible-wins``: the first
      non-expired, non-self referral claim for a customer is the one that
      becomes ``ATTRIBUTED``.
    * ``expiry_days`` — number of days after ``provenance_at`` after which a
      provenance record can no longer be promoted to ``ATTRIBUTED``.
    """

    model_config = ConfigDict(extra="forbid")

    version: str = DEFAULT_POLICY_VERSION
    tie_breaker: str = FIRST_ELIGIBLE_WINS
    expiry_days: int = Field(default=DEFAULT_REFERRAL_EXPIRY_DAYS, ge=0)

    @field_validator("tie_breaker")
    @classmethod
    def _require_supported_tie_breaker(cls, value: str) -> str:
        if value != FIRST_ELIGIBLE_WINS:
            raise ValueError(
                f"unsupported tie_breaker {value!r}; this policy version implements "
                f"{FIRST_ELIGIBLE_WINS!r}"
            )
        return value

    def expiry_for(self, provenance_at: datetime) -> datetime:
        """Compute the eligibility deadline for a provenance timestamp."""
        return provenance_at + timedelta(days=self.expiry_days)


class SelfReferralError(ValueError):
    """The referrer and customer owner are the same identity."""


class ExpiredReferralError(ValueError):
    """The referral provenance is past the policy expiry window."""


class UnsupportedReferralPolicyError(ValueError):
    """The service was handed a policy whose tie-break it does not implement."""


class AcquisitionPrecedesProvenanceError(ValueError):
    """The acquisition event predates the referral interaction it would honour.

    An acquisition replayed out of order must not attribute a referral the
    customer did not follow: eligibility starts at the provenance moment.
    """


def as_utc(value: datetime) -> datetime:
    """Read a timestamp on the module's UTC convention: naive means UTC."""
    return value if value.utcoffset() is not None else value.replace(tzinfo=UTC)
