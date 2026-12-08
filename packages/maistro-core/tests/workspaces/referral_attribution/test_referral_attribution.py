"""Acceptance tests for durable privacy-safe referral attribution (#2717)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from maistro.workspaces.referral_attribution import (
    AttributionNotFound,
    AttributionPolicy,
    AttributionStatus,
    ExpiredReferralError,
    InMemoryReferralAttributionStore,
    ReferralAttributionService,
    SelfReferralError,
)


@pytest.fixture
def service() -> ReferralAttributionService:
    return ReferralAttributionService(InMemoryReferralAttributionStore())


@pytest.mark.asyncio
async def test_one_eligible_attribution_per_customer(service: ReferralAttributionService) -> None:
    await service.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-1",
        referral_token="token-abc",
    )
    first = await service.record_acquisition(tenant_id="tenant-1", customer_id="customer-a")
    assert first.status is AttributionStatus.ATTRIBUTED

    second = await service.record_acquisition(tenant_id="tenant-1", customer_id="customer-a")
    assert second.status is AttributionStatus.ATTRIBUTED
    assert second.attribution_id == first.attribution_id
    assert second.attributed_at == first.attributed_at


@pytest.mark.asyncio
async def test_no_self_referral(service: ReferralAttributionService) -> None:
    with pytest.raises(SelfReferralError):
        await service.record_interaction(
            tenant_id="tenant-1",
            customer_id="customer-a",
            customer_owner_id="owner-a",
            referrer_id="owner-a",
            referral_token="token-self",
        )


@pytest.mark.asyncio
async def test_tie_breaker_is_first_eligible_wins(service: ReferralAttributionService) -> None:
    early = await service.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-1",
        referral_token="token-early",
        interacted_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    late = await service.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-2",
        referral_token="token-late",
        interacted_at=datetime(2026, 1, 2, tzinfo=UTC),
    )
    assert late.attribution_id == early.attribution_id
    assert late.referrer_id == "referrer-1"

    attributed = await service.record_acquisition(
        tenant_id="tenant-1",
        customer_id="customer-a",
        acquired_at=datetime(2026, 1, 5, tzinfo=UTC),
    )
    assert attributed.referrer_id == "referrer-1"
    assert attributed.referral_token == "token-early"


@pytest.mark.asyncio
async def test_expired_provenance_cannot_be_attributed(service: ReferralAttributionService) -> None:
    interacted_at = datetime(2026, 1, 1, tzinfo=UTC)
    await service.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-1",
        referral_token="token-old",
        interacted_at=interacted_at,
    )

    acquired_at = interacted_at + timedelta(days=31)
    with pytest.raises(ExpiredReferralError):
        await service.record_acquisition(
            tenant_id="tenant-1",
            customer_id="customer-a",
            acquired_at=acquired_at,
        )


@pytest.mark.asyncio
async def test_concurrent_or_repeated_invite_cannot_multiply(
    service: ReferralAttributionService,
) -> None:
    provenance = await service.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-1",
        referral_token="token-repeat",
    )

    for _ in range(5):
        repeated = await service.record_interaction(
            tenant_id="tenant-1",
            customer_id="customer-a",
            customer_owner_id="owner-a",
            referrer_id="referrer-2",
            referral_token="token-different",
        )
        assert repeated.attribution_id == provenance.attribution_id
        assert repeated.referrer_id == "referrer-1"

    attributed = await service.record_acquisition(tenant_id="tenant-1", customer_id="customer-a")
    assert attributed.referrer_id == "referrer-1"


@pytest.mark.asyncio
async def test_minimize_pii_and_honor_tenant_policy(service: ReferralAttributionService) -> None:
    await service.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-1",
        referral_token="token-xyz",
    )
    attributed = await service.record_acquisition(tenant_id="tenant-1", customer_id="customer-a")

    # No PII fields exist on the record.
    assert not hasattr(attributed, "email")
    assert not hasattr(attributed, "name")
    assert not hasattr(attributed, "phone")
    # Tenant scoping is enforced: a different tenant sees nothing.
    other = await service._store.get_attribution("tenant-2", "customer-a")
    assert other is None


@pytest.mark.asyncio
async def test_acquisition_without_provenance_is_refused(
    service: ReferralAttributionService,
) -> None:
    with pytest.raises(AttributionNotFound):
        await service.record_acquisition(tenant_id="tenant-1", customer_id="customer-a")


@pytest.mark.asyncio
async def test_policy_version_and_expiry_are_recorded(service: ReferralAttributionService) -> None:
    policy = AttributionPolicy(version="test/v2", expiry_days=7)
    service_with_policy = ReferralAttributionService(
        InMemoryReferralAttributionStore(), policy=policy
    )
    interacted_at = datetime(2026, 6, 1, tzinfo=UTC)
    provenance = await service_with_policy.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-1",
        referral_token="token-policy",
        interacted_at=interacted_at,
    )

    assert provenance.policy_version == "test/v2"
    assert provenance.expires_at == interacted_at + timedelta(days=7)


@pytest.mark.asyncio
async def test_no_reward_on_invitation_or_signup(service: ReferralAttributionService) -> None:
    provenance = await service.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-1",
        referral_token="token-signup",
    )
    # Interaction alone must not create an eligible attribution.
    assert provenance.status is AttributionStatus.PROVENANCE
    assert provenance.attributed_at is None
