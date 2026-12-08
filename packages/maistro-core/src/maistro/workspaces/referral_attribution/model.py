"""Domain model for durable privacy-safe referral attribution (#2717)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DEFAULT_REFERRAL_EXPIRY_DAYS = 30
DEFAULT_POLICY_VERSION = "2026-12-08/v1"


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
        object.__setattr__(self, "provenance_at", _naive_as_utc(self.provenance_at))
        if self.attributed_at is not None:
            object.__setattr__(self, "attributed_at", _naive_as_utc(self.attributed_at))
        if self.expires_at is not None:
            object.__setattr__(self, "expires_at", _naive_as_utc(self.expires_at))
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
    tie_breaker: str = "first-eligible-wins"
    expiry_days: int = Field(default=DEFAULT_REFERRAL_EXPIRY_DAYS, ge=0)

    def expiry_for(self, provenance_at: datetime) -> datetime:
        """Compute the eligibility deadline for a provenance timestamp."""
        return provenance_at + timedelta(days=self.expiry_days)


class SelfReferralError(ValueError):
    """The referrer and customer owner are the same identity."""


class ExpiredReferralError(ValueError):
    """The referral provenance is past the policy expiry window."""


def _naive_as_utc(value: datetime) -> datetime:
    return value if value.utcoffset() is not None else value.replace(tzinfo=UTC)
