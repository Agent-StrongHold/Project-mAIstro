"""Service that enforces the referral attribution acceptance rules."""

from __future__ import annotations

from datetime import UTC, datetime

from maistro.workspaces.referral_attribution.model import (
    FIRST_ELIGIBLE_WINS,
    AcquisitionPrecedesProvenanceError,
    AttributionPolicy,
    AttributionStatus,
    ExpiredReferralError,
    ReferralAttribution,
    SelfReferralError,
    UnsupportedReferralPolicyError,
    as_utc,
)
from maistro.workspaces.referral_attribution.store import (
    AttributionNotFound,
    ReferralAttributionStore,
)


class ReferralAttributionService:
    """Enforces privacy-safe, exactly-once referral attribution.

    The service is the single authority for deciding whether a referral
    becomes an eligible attribution. It never rewards an invitation, signup
    or trial on its own: ``record_interaction`` stores only *provenance*, and
    ``record_acquisition`` promotes that provenance to ``ATTRIBUTED`` only
    when an authoritative acquisition event is supplied.
    """

    def __init__(
        self,
        store: ReferralAttributionStore,
        *,
        policy: AttributionPolicy | None = None,
    ) -> None:
        self._store = store
        self._policy = policy or AttributionPolicy()

    async def record_interaction(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        customer_owner_id: str,
        referrer_id: str,
        referral_token: str,
        interacted_at: datetime | None = None,
    ) -> ReferralAttribution:
        """Record provenance from a referral interaction (invite/signup/etc).

        This call does **not** create an eligible attribution; it only stores
        the fact that a referral token was present. Self-referral is refused
        immediately.
        """
        if referrer_id == customer_owner_id:
            raise SelfReferralError("referrer cannot be the same identity as the customer owner")

        provenance_at = interacted_at or datetime.now(UTC)
        expires_at = self._policy.expiry_for(provenance_at)
        return await self._store.record_provenance(
            tenant_id=tenant_id,
            customer_id=customer_id,
            referrer_id=referrer_id,
            referral_token=referral_token,
            provenance_at=provenance_at,
            expires_at=expires_at,
            policy_version=self._policy.version,
        )

    async def record_acquisition(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        acquired_at: datetime | None = None,
    ) -> ReferralAttribution:
        """Promote provenance to one eligible attribution on acquisition.

        The policy tie-breaker (``first-eligible-wins``) and expiry are
        applied here. A customer that is already attributed is returned as-is;
        a customer with no provenance, expired provenance, or an acquisition
        that predates the referral interaction is refused.
        """
        if self._policy.tie_breaker != FIRST_ELIGIBLE_WINS:
            # The tie-break is the promotion rule itself: refusing an unknown
            # policy is what keeps "first-eligible-wins" a published contract
            # instead of a silent default (#2717).
            raise UnsupportedReferralPolicyError(
                f"policy {self._policy.version!r} declares tie_breaker "
                f"{self._policy.tie_breaker!r}; this service implements "
                f"{FIRST_ELIGIBLE_WINS!r}"
            )
        now = as_utc(acquired_at) if acquired_at is not None else datetime.now(UTC)
        existing = await self._store.get_attribution(tenant_id, customer_id)
        if existing is not None and existing.status is AttributionStatus.ATTRIBUTED:
            return existing
        if existing is None:
            raise AttributionNotFound(f"no referral provenance for customer {customer_id!r}")

        if existing.expires_at is not None and now > existing.expires_at:
            raise ExpiredReferralError(
                f"referral for customer {customer_id!r} expired at {existing.expires_at}"
            )
        if now < existing.provenance_at:
            # An acquisition replayed out of order must not attribute a
            # referral the customer did not follow: eligibility starts at the
            # provenance moment, not at the first row the store happens to
            # hold (#2717; PR #2732 review).
            raise AcquisitionPrecedesProvenanceError(
                f"acquisition at {now!s} predates the referral provenance at "
                f"{existing.provenance_at!s} for customer {customer_id!r}"
            )

        return await self._store.set_attributed(tenant_id, customer_id, attributed_at=now)
