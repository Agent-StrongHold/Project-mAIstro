"""Referral attribution store protocol and in-memory reference."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

from maistro.workspaces.referral_attribution.model import (
    AttributionStatus,
    ReferralAttribution,
)


class AttributionNotFound(KeyError):
    """No attribution record carries this id."""

    def __init__(self, attribution_id: str) -> None:
        super().__init__(attribution_id)


class CustomerAlreadyAttributedError(ValueError):
    """The customer already has an eligible attribution."""

    def __init__(self, customer_id: str) -> None:
        super().__init__(f"customer {customer_id!r} already has an eligible attribution")
        self.customer_id = customer_id


@runtime_checkable
class ReferralAttributionStore(Protocol):
    """Durable, tenant-scoped referral attribution records.

    Implementations must guarantee that ``record_provenance`` and
    ``set_attributed`` are idempotent under concurrency: repeated or parallel
    calls for the same customer cannot multiply attribution.
    """

    async def record_provenance(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        referrer_id: str,
        referral_token: str,
        provenance_at: datetime | None = None,
        expires_at: datetime | None = None,
        policy_version: str | None = None,
    ) -> ReferralAttribution:
        """Record (or replay) the provenance from an interaction.

        A repeated call for the same ``(tenant_id, customer_id)`` must return
        the existing record unchanged, so concurrent/repeated invites cannot
        multiply attribution.
        """
        ...

    async def get_attribution(self, tenant_id: str, customer_id: str) -> ReferralAttribution | None:
        """Return the current attribution row for a customer, if any."""
        ...

    async def set_attributed(
        self,
        tenant_id: str,
        customer_id: str,
        *,
        attributed_at: datetime | None = None,
    ) -> ReferralAttribution:
        """Promote provenance to an eligible attribution.

        Idempotent: if the row is already ``ATTRIBUTED``, return it. Raises
        :class:`AttributionNotFound` when there is no provenance to promote.
        """
        ...


class InMemoryReferralAttributionStore:
    """Reference store used by tests and by deployments that accept reset."""

    def __init__(self) -> None:
        self._attributions: dict[tuple[str, str], ReferralAttribution] = {}

    async def record_provenance(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        referrer_id: str,
        referral_token: str,
        provenance_at: datetime | None = None,
        expires_at: datetime | None = None,
        policy_version: str | None = None,
    ) -> ReferralAttribution:
        key = (tenant_id, customer_id)
        existing = self._attributions.get(key)
        if existing is not None:
            return existing.model_copy(deep=True)

        provenance_at = provenance_at or datetime.now(UTC)
        record = ReferralAttribution(
            tenant_id=tenant_id,
            customer_id=customer_id,
            referrer_id=referrer_id,
            referral_token=referral_token,
            status=AttributionStatus.PROVENANCE,
            provenance_at=provenance_at,
            attributed_at=None,
            expires_at=expires_at,
            policy_version=policy_version
            or ReferralAttribution.model_fields["policy_version"].default,
        )
        self._attributions[key] = record
        return record.model_copy(deep=True)

    async def get_attribution(self, tenant_id: str, customer_id: str) -> ReferralAttribution | None:
        record = self._attributions.get((tenant_id, customer_id))
        return record.model_copy(deep=True) if record is not None else None

    async def set_attributed(
        self,
        tenant_id: str,
        customer_id: str,
        *,
        attributed_at: datetime | None = None,
    ) -> ReferralAttribution:
        key = (tenant_id, customer_id)
        record = self._attributions.get(key)
        if record is None:
            raise AttributionNotFound(f"{tenant_id}/{customer_id}")
        if record.status is AttributionStatus.ATTRIBUTED:
            return record.model_copy(deep=True)

        updated = record.model_copy(
            update={
                "status": AttributionStatus.ATTRIBUTED,
                "attributed_at": attributed_at or datetime.now(UTC),
            }
        )
        self._attributions[key] = updated
        return updated.model_copy(deep=True)
