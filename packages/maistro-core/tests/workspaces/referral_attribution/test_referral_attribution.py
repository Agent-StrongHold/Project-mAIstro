"""Acceptance tests for durable privacy-safe referral attribution (#2717)."""

from __future__ import annotations

import importlib
from datetime import UTC, datetime, timedelta

import pytest

from maistro.workspaces.referral_attribution import (
    FIRST_ELIGIBLE_WINS,
    AcquisitionPrecedesProvenanceError,
    AttributionNotFound,
    AttributionPolicy,
    AttributionStatus,
    ExpiredReferralError,
    InMemoryReferralAttributionStore,
    ReferralAttribution,
    ReferralAttributionService,
    SelfReferralError,
    UnsupportedReferralPolicyError,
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


def test_unknown_tie_breaker_is_refused_at_policy_construction() -> None:
    """A policy whose tie-break the service cannot honor fails fast (#2717).

    ``first-eligible-wins`` is the published tie-breaking contract; anything
    else must be refused at declaration time, not silently ignored at
    attribution time.
    """
    with pytest.raises(ValueError, match="unsupported tie_breaker"):
        AttributionPolicy(tie_breaker="last-wins")


def _reload_model_with(monkeypatch: pytest.MonkeyPatch, value: str | None) -> object:
    """Reload the attribution model under a patched ``MAISTRO_REFERRAL_EXPIRY_DAYS``.

    The expiry window is read from configuration at import time — the same
    shape ``MAISTRO_MAX_PROJECTS_PER_USER`` uses — so the value under a given
    configuration is only observable by re-executing the module. ``None``
    unsets the variable (the unconfigured deployment).
    """
    import maistro.workspaces.referral_attribution.model as model_module

    if value is None:
        monkeypatch.delenv("MAISTRO_REFERRAL_EXPIRY_DAYS", raising=False)
    else:
        monkeypatch.setenv("MAISTRO_REFERRAL_EXPIRY_DAYS", value)
    return importlib.reload(model_module)


def test_default_expiry_window_is_read_from_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    """The provenance expiry window is an owner-set reward term (#2709/#2711),
    so production must not bank it as a literal (the M7 commercial boundary
    fitness gate enforces this repo-wide). The shipped shape reads it from
    ``MAISTRO_REFERRAL_EXPIRY_DAYS``; this pins that a configured deployment
    actually observes its configured window, both on the module constant and
    on the default policy the service falls back to.
    """
    reloaded = _reload_model_with(monkeypatch, "45")
    try:
        assert reloaded.DEFAULT_REFERRAL_EXPIRY_DAYS == 45
        policy = reloaded.AttributionPolicy()
        assert policy.expiry_days == 45
        window = policy.expiry_for(datetime(2026, 6, 1, tzinfo=UTC))
        assert window == datetime(2026, 7, 16, tzinfo=UTC)
    finally:
        importlib.reload(reloaded)


def test_unconfigured_expiry_window_keeps_the_shipped_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A deployment that sets nothing keeps the window #2717 shipped, so the
    configuration seam cannot silently change behavior for existing tenants.
    """
    reloaded = _reload_model_with(monkeypatch, None)
    try:
        assert reloaded.DEFAULT_REFERRAL_EXPIRY_DAYS == 30
        assert reloaded.AttributionPolicy().expiry_days == 30
    finally:
        importlib.reload(reloaded)


def test_malformed_expiry_configuration_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Degenerate path: a non-integer window must not be re-guessed into some
    plausible default — a silent guess is exactly the "decided on the owner's
    behalf" failure the commercial boundary exists to prevent. Configuration
    errors surface at startup instead.
    """
    import maistro.workspaces.referral_attribution.model as model_module

    monkeypatch.setenv("MAISTRO_REFERRAL_EXPIRY_DAYS", "forty")
    try:
        with pytest.raises(ValueError, match="forty"):
            importlib.reload(model_module)
    finally:
        monkeypatch.delenv("MAISTRO_REFERRAL_EXPIRY_DAYS", raising=False)
        importlib.reload(model_module)


@pytest.mark.asyncio
async def test_service_refuses_a_policy_whose_tie_break_it_does_not_implement() -> None:
    """The enforcement point is the promotion decision, not just the model.

    ``model_construct`` bypasses validators the same way a hand-mutated or
    deserialized policy would, so this proves the service re-checks the
    tie-break before promoting anything, independent of the model's
    fail-fast validator.
    """
    mutated = AttributionPolicy.model_construct(tie_breaker="last-wins")
    mutated_service = ReferralAttributionService(InMemoryReferralAttributionStore(), policy=mutated)
    await mutated_service.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-1",
        referral_token="token-mutated-policy",
    )
    with pytest.raises(UnsupportedReferralPolicyError, match="last-wins"):
        await mutated_service.record_acquisition(tenant_id="tenant-1", customer_id="customer-a")


def test_blank_identity_fields_are_refused() -> None:
    """Opaque does not mean optional: an identifier of blanks is not an id.

    The degenerate half of the non-blank validator — every acceptance case
    above constructs well-formed identifiers, so only this pins the refusal.
    """
    with pytest.raises(ValueError, match="non-empty string"):
        ReferralAttribution(
            tenant_id="tenant-1",
            customer_id="   ",
            referrer_id="referrer-1",
            referral_token="token-blank",
        )


def test_a_supported_tie_breaker_passes_the_validator() -> None:
    """The explicit supported value survives the same validator that refuses
    the unknown one. (The bare default never reaches the validator: pydantic
    skips validation for a value equal to the field default, which is why the
    pass arc needs an explicit value.)
    """
    policy = AttributionPolicy(tie_breaker=FIRST_ELIGIBLE_WINS)
    assert policy.tie_breaker == FIRST_ELIGIBLE_WINS


def test_a_record_without_expiry_or_attribution_keeps_them_none() -> None:
    """Provenance recorded with no policy window normalizes cleanly: the
    timestamp normalizer must leave ``None`` expiry/attribute moments alone
    rather than coerce them, so "no expiry configured" stays distinguishable
    from an expired window.
    """
    record = ReferralAttribution(
        tenant_id="tenant-1",
        customer_id="customer-a",
        referrer_id="referrer-1",
        referral_token="token-no-expiry",
        provenance_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    assert record.expires_at is None
    assert record.attributed_at is None


@pytest.mark.asyncio
async def test_in_memory_set_attributed_without_provenance_is_refused() -> None:
    """Store-level degenerate path: promoting a customer that never recorded
    provenance is a KeyError-shaped refusal, not a silent create.
    """
    store = InMemoryReferralAttributionStore()
    with pytest.raises(AttributionNotFound):
        await store.set_attributed("tenant-1", "customer-a")


@pytest.mark.asyncio
async def test_in_memory_set_attributed_is_idempotent_at_the_store() -> None:
    """Store-level idempotency: the service shields the second acquisition
    with its own already-attributed check, so the store's own contract — a
    repeated promotion returns the winning row, unchanged — is pinned here.
    """
    store = InMemoryReferralAttributionStore()
    moment = datetime(2026, 6, 1, tzinfo=UTC)
    await store.record_provenance(
        tenant_id="tenant-1",
        customer_id="customer-a",
        referrer_id="referrer-1",
        referral_token="token-twice",
        provenance_at=moment,
    )
    first = await store.set_attributed("tenant-1", "customer-a", attributed_at=moment)
    second = await store.set_attributed("tenant-1", "customer-a", attributed_at=moment)
    assert second.attribution_id == first.attribution_id
    assert second.attributed_at == first.attributed_at
    assert second.status is AttributionStatus.ATTRIBUTED


@pytest.mark.asyncio
async def test_naive_acquisition_timestamp_is_read_as_utc(
    service: ReferralAttributionService,
) -> None:
    """A naive acquisition moment means UTC, the module's storage convention:
    the expiry comparison must not crash on mixed awareness, it must attribute
    or refuse on the policy window."""
    await service.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-1",
        referral_token="token-naive",
        interacted_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    attributed = await service.record_acquisition(
        tenant_id="tenant-1",
        customer_id="customer-a",
        acquired_at=datetime(2026, 6, 5),  # naive on purpose
    )
    assert attributed.status is AttributionStatus.ATTRIBUTED
    assert attributed.attributed_at == datetime(2026, 6, 5, tzinfo=UTC)


@pytest.mark.asyncio
async def test_acquisition_predating_the_provenance_is_refused(
    service: ReferralAttributionService,
) -> None:
    """An acquisition replayed out of order must not attribute a referral the
    customer did not follow: an acquisition event earlier than the recorded
    interaction is a refusal, not an attribution of the held provenance.
    """
    await service.record_interaction(
        tenant_id="tenant-1",
        customer_id="customer-a",
        customer_owner_id="owner-a",
        referrer_id="referrer-1",
        referral_token="token-replay",
        interacted_at=datetime(2026, 6, 10, tzinfo=UTC),
    )
    with pytest.raises(AcquisitionPrecedesProvenanceError, match="predates"):
        await service.record_acquisition(
            tenant_id="tenant-1",
            customer_id="customer-a",
            acquired_at=datetime(2026, 6, 1, tzinfo=UTC),
        )
