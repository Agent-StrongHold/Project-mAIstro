"""Tests for the paid-work marketplace service."""

from __future__ import annotations

import pytest

from maistro.marketplace.models import (
    Bounty,
    BountyStatus,
    BountyType,
    DeliveryAttestation,
    EscrowAgreement,
    EscrowStatus,
    ReputationRecord,
)
from maistro.marketplace.service import (
    InMemoryBountyStore,
    InMemoryCapabilityResolver,
    InMemoryDeliveryStore,
    InMemoryEscrowStore,
    InMemoryReputationStore,
    InMemoryStrikeStore,
    MarketplaceService,
    NoopBenchScoreResolver,
    NoopCapabilityResolver,
    NoopLightningClient,
    NoopPhantomVerifier,
    create_marketplace_service,
)
from maistro.protocols.escrow_ledger_impl import MemoryEscrowLedger as InMemoryEscrowLedger

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def service() -> MarketplaceService:
    return create_marketplace_service()


@pytest.fixture
def customer_lightning_key() -> str:
    return "customer_ln_key_123"


@pytest.fixture
def maistro_lightning_key() -> str:
    return "maistro_ln_key_456"


# ---------------------------------------------------------------------------
# Bounty listing and discovery
# ---------------------------------------------------------------------------


async def test_list_bounty_creates_open_bounty(
    service: MarketplaceService, customer_lightning_key: str
) -> None:
    bounty = await service.list_bounty(
        customer_id="customer_1",
        customer_lightning_key=customer_lightning_key,
        title="Build a skill",
        description="Create a new skill for the marketplace",
        bounty_type=BountyType.SKILL_BOUNTY,
        price_sats=10000,
        required_capabilities=["skill_creation", "testing"],
    )

    assert bounty.id.startswith("bounty-")
    assert bounty.customer_id == "customer_1"
    assert bounty.customer_lightning_key == customer_lightning_key
    assert bounty.title == "Build a skill"
    assert bounty.bounty_type == BountyType.SKILL_BOUNTY
    assert bounty.price_sats == 10000
    assert bounty.required_capabilities == ["skill_creation", "testing"]
    assert bounty.status == BountyStatus.OPEN


async def test_list_open_bounties_returns_only_open(
    service: MarketplaceService, customer_lightning_key: str
) -> None:
    await service.list_bounty(
        customer_id="customer_1",
        customer_lightning_key=customer_lightning_key,
        title="Bounty 1",
        description="Desc",
        bounty_type=BountyType.SKILL_BOUNTY,
        price_sats=1000,
    )
    await service.list_bounty(
        customer_id="customer_2",
        customer_lightning_key="other_key",
        title="Bounty 2",
        description="Desc",
        bounty_type=BountyType.TIP_JAR,
        price_sats=500,
    )

    open_bounties = await service.list_open_bounties()
    assert len(open_bounties) == 2

    skill_bounties = await service.list_open_bounties(BountyType.SKILL_BOUNTY)
    assert len(skill_bounties) == 1
    assert skill_bounties[0].bounty_type == BountyType.SKILL_BOUNTY


# ---------------------------------------------------------------------------
# Capability check (cap) on acceptance
# ---------------------------------------------------------------------------


async def test_accept_bounty_with_sufficient_cap_succeeds(
    service: MarketplaceService,
    customer_lightning_key: str,
    maistro_lightning_key: str,
) -> None:
    # Set up capability resolver to return required capabilities
    service.capability_resolver = InMemoryCapabilityResolver(
        {
            maistro_lightning_key: ["skill_creation", "testing", "deployment"],
        }
    )

    bounty = await service.list_bounty(
        customer_id="customer_1",
        customer_lightning_key=customer_lightning_key,
        title="Build a skill",
        description="Create a new skill",
        bounty_type=BountyType.SKILL_BOUNTY,
        price_sats=10000,
        required_capabilities=["skill_creation", "testing"],
    )

    accepted_bounty, escrow = await service.accept_bounty(
        bounty_id=bounty.id,
        maistro_lightning_key=maistro_lightning_key,
    )

    assert accepted_bounty.status == BountyStatus.IN_PROGRESS
    assert accepted_bounty.accepted_by == maistro_lightning_key
    assert accepted_bounty.escrow_agreement_id == escrow.id
    assert escrow.status == EscrowStatus.FUNDED
    assert escrow.amount_sats == 10000
    assert escrow.maistro_lightning_key == maistro_lightning_key


async def test_accept_bounty_with_insufficient_cap_fails(
    service: MarketplaceService,
    customer_lightning_key: str,
    maistro_lightning_key: str,
) -> None:
    # Maistro only has one of the required capabilities
    service.capability_resolver = InMemoryCapabilityResolver(
        {
            maistro_lightning_key: ["skill_creation"],
        }
    )

    bounty = await service.list_bounty(
        customer_id="customer_1",
        customer_lightning_key=customer_lightning_key,
        title="Build a skill",
        description="Create a new skill",
        bounty_type=BountyType.SKILL_BOUNTY,
        price_sats=10000,
        required_capabilities=["skill_creation", "testing"],
    )

    with pytest.raises(ValueError, match="lacks required capabilities"):
        await service.accept_bounty(
            bounty_id=bounty.id,
            maistro_lightning_key=maistro_lightning_key,
        )

    # Bounty should still be open
    bounty = await service.get_bounty(bounty.id)
    assert bounty.status == BountyStatus.OPEN


async def test_accept_bounty_price_irrelevant_if_cap_missing(
    service: MarketplaceService,
    customer_lightning_key: str,
    maistro_lightning_key: str,
) -> None:
    """Even a high price cannot override missing capabilities."""
    service.capability_resolver = InMemoryCapabilityResolver(
        {
            maistro_lightning_key: ["skill_creation"],
        }
    )

    bounty = await service.list_bounty(
        customer_id="customer_1",
        customer_lightning_key=customer_lightning_key,
        title="Build a skill",
        description="Create a new skill",
        bounty_type=BountyType.SKILL_BOUNTY,
        price_sats=1000000,  # Very high price
        required_capabilities=["skill_creation", "testing", "deployment"],
    )

    with pytest.raises(ValueError, match="lacks required capabilities"):
        await service.accept_bounty(
            bounty_id=bounty.id,
            maistro_lightning_key=maistro_lightning_key,
        )


# ---------------------------------------------------------------------------
# Delivery attestation and escrow release
# ---------------------------------------------------------------------------


async def test_submit_delivery_creates_attestation(
    service: MarketplaceService,
    customer_lightning_key: str,
    maistro_lightning_key: str,
) -> None:
    service.capability_resolver = InMemoryCapabilityResolver(
        {
            maistro_lightning_key: ["skill_creation", "testing"],
        }
    )

    bounty = await service.list_bounty(
        customer_id="customer_1",
        customer_lightning_key=customer_lightning_key,
        title="Build a skill",
        description="Create a new skill",
        bounty_type=BountyType.SKILL_BOUNTY,
        price_sats=10000,
        required_capabilities=["skill_creation", "testing"],
    )

    _accepted_bounty, escrow = await service.accept_bounty(
        bounty_id=bounty.id,
        maistro_lightning_key=maistro_lightning_key,
    )

    attestation = await service.submit_delivery(
        escrow_agreement_id=escrow.id,
        maistro_lightning_key=maistro_lightning_key,
        work_product_uri="https://example.com/delivery/skill.md",
        work_product_hash="abc123",
    )

    assert attestation.escrow_agreement_id == escrow.id
    assert attestation.maistro_id == maistro_lightning_key
    assert attestation.work_product_uri == "https://example.com/delivery/skill.md"
    assert attestation.work_product_hash == "abc123"
    assert attestation.phantom_proof is not None  # NoopPhantomVerifier passes


async def test_verify_valid_delivery_releases_escrow_and_updates_reputation(
    service: MarketplaceService,
    customer_lightning_key: str,
    maistro_lightning_key: str,
) -> None:
    service.capability_resolver = InMemoryCapabilityResolver(
        {
            maistro_lightning_key: ["skill_creation", "testing"],
        }
    )

    bounty = await service.list_bounty(
        customer_id="customer_1",
        customer_lightning_key=customer_lightning_key,
        title="Build a skill",
        description="Create a new skill",
        bounty_type=BountyType.SKILL_BOUNTY,
        price_sats=10000,
        required_capabilities=["skill_creation", "testing"],
    )

    _accepted_bounty, escrow = await service.accept_bounty(
        bounty_id=bounty.id,
        maistro_lightning_key=maistro_lightning_key,
    )

    attestation = await service.submit_delivery(
        escrow_agreement_id=escrow.id,
        maistro_lightning_key=maistro_lightning_key,
        work_product_uri="https://example.com/delivery/skill.md",
    )

    verified_attestation, released_escrow = await service.verify_delivery(
        attestation_id=attestation.id,
        verifier_lightning_key=customer_lightning_key,
        is_valid=True,
        notes="Work looks good",
    )

    assert verified_attestation.is_valid is True
    assert verified_attestation.verified_by == customer_lightning_key
    assert released_escrow.status == EscrowStatus.RELEASED

    # Bounty should be settled
    bounty = await service.get_bounty(bounty.id)
    assert bounty.status == BountyStatus.SETTLED

    # Reputation should be updated
    reputation = await service.get_reputation(maistro_lightning_key)
    assert reputation is not None
    assert reputation.completed_jobs == 1
    assert reputation.total_sats_received == 10000


async def test_verify_invalid_delivery_refunds_escrow_and_records_strike(
    service: MarketplaceService,
    customer_lightning_key: str,
    maistro_lightning_key: str,
) -> None:
    service.capability_resolver = InMemoryCapabilityResolver(
        {
            maistro_lightning_key: ["skill_creation", "testing"],
        }
    )

    bounty = await service.list_bounty(
        customer_id="customer_1",
        customer_lightning_key=customer_lightning_key,
        title="Build a skill",
        description="Create a new skill",
        bounty_type=BountyType.SKILL_BOUNTY,
        price_sats=10000,
        required_capabilities=["skill_creation", "testing"],
    )

    _accepted_bounty, escrow = await service.accept_bounty(
        bounty_id=bounty.id,
        maistro_lightning_key=maistro_lightning_key,
    )

    attestation = await service.submit_delivery(
        escrow_agreement_id=escrow.id,
        maistro_lightning_key=maistro_lightning_key,
        work_product_uri="https://example.com/delivery/skill.md",
    )

    verified_attestation, refunded_escrow = await service.verify_delivery(
        attestation_id=attestation.id,
        verifier_lightning_key=customer_lightning_key,
        is_valid=False,
        notes="Work does not meet requirements",
    )

    assert verified_attestation.is_valid is False
    assert refunded_escrow.status == EscrowStatus.REFUNDED

    # Bounty should be rejected
    bounty = await service.get_bounty(bounty.id)
    assert bounty.status == BountyStatus.REJECTED_DELIVERY

    # Strike should be recorded
    strikes = await service.strike_store.get_by_maistro(maistro_lightning_key)
    assert len(strikes) == 1
    assert strikes[0].reason == "Work does not meet requirements"

    # Reputation should reflect rejection
    reputation = await service.get_reputation(maistro_lightning_key)
    assert reputation is not None
    assert reputation.rejected_deliveries == 1
    assert reputation.refund_rate > 0


# ---------------------------------------------------------------------------
# Dispute resolution (v1: refund + strike, no arbitration)
# ---------------------------------------------------------------------------


async def test_dispute_delivery_refunds_and_records_strike(
    service: MarketplaceService,
    customer_lightning_key: str,
    maistro_lightning_key: str,
) -> None:
    service.capability_resolver = InMemoryCapabilityResolver(
        {
            maistro_lightning_key: ["skill_creation", "testing"],
        }
    )

    bounty = await service.list_bounty(
        customer_id="customer_1",
        customer_lightning_key=customer_lightning_key,
        title="Build a skill",
        description="Create a new skill",
        bounty_type=BountyType.SKILL_BOUNTY,
        price_sats=10000,
        required_capabilities=["skill_creation", "testing"],
    )

    _accepted_bounty, escrow = await service.accept_bounty(
        bounty_id=bounty.id,
        maistro_lightning_key=maistro_lightning_key,
    )

    attestation = await service.submit_delivery(
        escrow_agreement_id=escrow.id,
        maistro_lightning_key=maistro_lightning_key,
        work_product_uri="https://example.com/delivery/skill.md",
    )

    disputed_attestation, disputed_escrow, strike = await service.dispute_delivery(
        attestation_id=attestation.id,
        customer_lightning_key=customer_lightning_key,
        reason="Delivery does not match spec",
    )

    assert disputed_attestation.is_valid is False
    assert disputed_escrow.status == EscrowStatus.REFUNDED
    assert strike.reason == "Delivery does not match spec"
    assert strike.maistro_lightning_key == maistro_lightning_key
    assert strike.customer_lightning_key == customer_lightning_key


# ---------------------------------------------------------------------------
# Reputation and bench score
# ---------------------------------------------------------------------------


async def test_get_reputation_returns_record(
    service: MarketplaceService, maistro_lightning_key: str
) -> None:
    # First, create a reputation record by completing a job
    service.capability_resolver = InMemoryCapabilityResolver(
        {
            maistro_lightning_key: ["skill_creation"],
        }
    )

    bounty = await service.list_bounty(
        customer_id="customer_1",
        customer_lightning_key="customer_key",
        title="Test",
        description="Test",
        bounty_type=BountyType.SKILL_BOUNTY,
        price_sats=5000,
        required_capabilities=["skill_creation"],
    )

    await service.accept_bounty(bounty.id, maistro_lightning_key)
    # Reputation is only created on completion, so submit and verify delivery
    escrow = await service.escrow_store.get_by_bounty(bounty.id)
    attestation = await service.submit_delivery(
        escrow_agreement_id=escrow.id,
        maistro_lightning_key=maistro_lightning_key,
        work_product_uri="https://example.com/delivery/skill.md",
    )
    await service.verify_delivery(
        attestation_id=attestation.id,
        verifier_lightning_key="customer_key",
        is_valid=True,
    )

    reputation = await service.get_reputation(maistro_lightning_key)
    assert reputation is not None
    assert reputation.lightning_key == maistro_lightning_key
    assert reputation.completed_jobs == 1


async def test_bench_score_resolvable_from_lightning_key(
    service: MarketplaceService, maistro_lightning_key: str
) -> None:
    """The maistro's bench score is resolvable from its Lightning key."""

    # Set up a bench resolver that returns a known score
    class FixedBenchResolver:
        async def resolve(self, key: str) -> float | None:
            if key == maistro_lightning_key:
                return 42.5  # cost-per-solve
            return None

    service.bench_resolver = FixedBenchResolver()

    score = await service.get_bench_score(maistro_lightning_key)
    assert score == 42.5

    # Also test via reputation record
    reputation = ReputationRecord(lightning_key=maistro_lightning_key, bench_score=42.5)
    await service.reputation_store.upsert(reputation)

    score2 = await service.get_bench_score(maistro_lightning_key)
    assert score2 == 42.5


# ---------------------------------------------------------------------------
# Escrow ledger billing
# ---------------------------------------------------------------------------


async def test_escrow_ledger_charged_on_acceptance(
    service: MarketplaceService,
    customer_lightning_key: str,
    maistro_lightning_key: str,
) -> None:
    """Accepting a bounty bills the escrow ledger with the escrow agreement id as charge_key."""
    service.capability_resolver = InMemoryCapabilityResolver(
        {
            maistro_lightning_key: ["skill_creation"],
        }
    )

    bounty = await service.list_bounty(
        customer_id="customer_1",
        customer_lightning_key=customer_lightning_key,
        title="Test",
        description="Test",
        bounty_type=BountyType.SKILL_BOUNTY,
        price_sats=1000,
        required_capabilities=["skill_creation"],
    )

    _accepted_bounty, escrow = await service.accept_bounty(
        bounty_id=bounty.id,
        maistro_lightning_key=maistro_lightning_key,
    )

    # Check escrow ledger was charged
    ledger = service.escrow_ledger
    assert isinstance(ledger, InMemoryEscrowLedger)
    assert len(ledger.rows) == 1
    assert ledger.rows[0]["charge_key"] == escrow.id
    assert ledger.rows[0]["user_id"] == bounty.customer_id


# ---------------------------------------------------------------------------
# Bounty model tests
# ---------------------------------------------------------------------------


def test_bounty_can_accept_checks_all_capabilities() -> None:
    bounty = Bounty(
        required_capabilities=["cap_a", "cap_b", "cap_c"],
    )
    assert bounty.can_accept(["cap_a", "cap_b", "cap_c"]) is True
    assert bounty.can_accept(["cap_a", "cap_b"]) is False
    assert bounty.can_accept([]) is False


def test_bounty_accept_returns_new_instance() -> None:
    bounty = Bounty(id="bounty-1", status=BountyStatus.OPEN)
    accepted = bounty.accept("maistro_key")
    assert accepted.status == BountyStatus.ACCEPTED
    assert accepted.accepted_by == "maistro_key"
    assert bounty.status == BountyStatus.OPEN  # Original unchanged


def test_escrow_agreement_transitions() -> None:
    escrow = EscrowAgreement(id="escrow-1", status=EscrowStatus.PENDING)
    funded = escrow.fund()
    assert funded.status == EscrowStatus.FUNDED
    assert funded.funded_at is not None

    released = funded.release()
    assert released.status == EscrowStatus.RELEASED
    assert released.released_at is not None

    refunded = funded.refund()
    assert refunded.status == EscrowStatus.REFUNDED
    assert refunded.refunded_at is not None


def test_delivery_attestation_verify_and_reject() -> None:
    attestation = DeliveryAttestation(id="delivery-1", is_valid=False)
    verified = attestation.verify("verifier_key", "Looks good")
    assert verified.is_valid is True
    assert verified.verified_by == "verifier_key"

    rejected = attestation.reject("verifier_key", "Not good")
    assert rejected.is_valid is False
    assert rejected.verification_notes == "Not good"


def test_reputation_record_updates() -> None:
    record = ReputationRecord(lightning_key="key1")
    record = record.record_completion(1000)
    assert record.completed_jobs == 1
    assert record.total_sats_received == 1000
    assert record.refund_rate == 0.0  # 0 rejections / 1 total

    record = record.record_rejection()
    assert record.rejected_deliveries == 1
    assert record.refund_rate == 0.5  # 1 rejection / 2 total

    record = record.record_completion(2000)
    assert record.completed_jobs == 2
    assert record.total_sats_received == 3000
    assert record.refund_rate == 1 / 3  # 1 rejection / 3 total


# ---------------------------------------------------------------------------
# In-memory store tests
# ---------------------------------------------------------------------------


async def test_in_memory_bounty_store() -> None:
    store = InMemoryBountyStore()
    bounty = Bounty(id="b1", customer_id="c1", status=BountyStatus.OPEN)
    await store.create(bounty)
    assert await store.get("b1") == bounty
    assert await store.get("nonexistent") is None


async def test_in_memory_escrow_store() -> None:
    store = InMemoryEscrowStore()
    escrow = EscrowAgreement(id="e1", bounty_id="b1", status=EscrowStatus.PENDING)
    await store.create(escrow)
    assert await store.get("e1") == escrow
    assert await store.get_by_bounty("b1") == escrow


# ---------------------------------------------------------------------------
# Factory function test
# ---------------------------------------------------------------------------


def test_create_marketplace_service_defaults() -> None:
    svc = create_marketplace_service()
    assert isinstance(svc.bounty_store, InMemoryBountyStore)
    assert isinstance(svc.escrow_store, InMemoryEscrowStore)
    assert isinstance(svc.delivery_store, InMemoryDeliveryStore)
    assert isinstance(svc.reputation_store, InMemoryReputationStore)
    assert isinstance(svc.strike_store, InMemoryStrikeStore)
    assert isinstance(svc.escrow_ledger, InMemoryEscrowLedger)
    assert isinstance(svc.bench_resolver, NoopBenchScoreResolver)
    assert isinstance(svc.capability_resolver, NoopCapabilityResolver)
    assert isinstance(svc.lightning, NoopLightningClient)
    assert isinstance(svc.phantom, NoopPhantomVerifier)
