"""Durable privacy-safe referral attribution (M7-B5, #2717).

Records eligible referral provenance originating from an interaction,
separated from protected customer payload. The module provides:

* a typed domain model with explicit policy (tie-breaking, expiry);
* a store protocol with an in-memory reference implementation;
* a service that enforces the acceptance rules (one eligible attribution per
  customer, no self-referral, idempotency under concurrency/repetition).

Durable PostgreSQL and SQLite stores live in sibling modules so deployments
survive restarts without multiplying attribution.
"""

from __future__ import annotations

from maistro.workspaces.referral_attribution.model import (
    FIRST_ELIGIBLE_WINS,
    AcquisitionPrecedesProvenanceError,
    AttributionPolicy,
    AttributionStatus,
    ExpiredReferralError,
    ReferralAttribution,
    SelfReferralError,
    UnsupportedReferralPolicyError,
)
from maistro.workspaces.referral_attribution.service import ReferralAttributionService
from maistro.workspaces.referral_attribution.store import (
    AttributionNotFound,
    InMemoryReferralAttributionStore,
    ReferralAttributionStore,
)

__all__ = [
    "FIRST_ELIGIBLE_WINS",
    "AcquisitionPrecedesProvenanceError",
    "AttributionNotFound",
    "AttributionPolicy",
    "AttributionStatus",
    "ExpiredReferralError",
    "InMemoryReferralAttributionStore",
    "ReferralAttribution",
    "ReferralAttributionService",
    "ReferralAttributionStore",
    "SelfReferralError",
    "UnsupportedReferralPolicyError",
]
