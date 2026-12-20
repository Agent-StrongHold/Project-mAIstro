"""Tests for the paid-work marketplace (#2892).

Fakes for the money and verification seams live here, not in ``maistro/marketplace``: the
engine declares the seams and ships no adapter (ADR-120826-2711). The fake Lightning
adapter enforces the HTLC shape (``sha256(preimage) == payment_hash``) and models the
owner's wallet as a superset of its maistros', so the balance criterion is asserted through
balances the adapter reports — never through a counter the engine keeps itself.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from maistro.marketplace import (
    Bounty,
    BountyStatus,
    BountyType,
    CapabilityDeniedError,
    ConsolidationFeePolicy,
    DeliveryAttestation,
    EscrowAgreement,
    EscrowStateError,
    LightningClient,
    MarketplaceService,
    NotAuthorizedError,
    PhantomFailedError,
    ReputationRecord,
    SettlementRecord,
)
from maistro.marketplace.service import (
    DenyAllCapabilityResolver,
    InMemoryBountyStore,
    InMemoryEscrowStore,
    UnknownBenchScoreResolver,
    create_marketplace_service,
)

_CUSTOMER = "customer_ln_key_123"
_MAISTRO = "maistro_ln_key_456"
_OWNER = "user_owner_789"


# ---------------------------------------------------------------------------
# Fakes for the commercial and verification seams
# ---------------------------------------------------------------------------


@dataclass
class FakeLightningClient:
    """Tracks locked sats, per-wallet balances and the maistro→user wallet nesting."""

    wallets: dict[str, int] = field(default_factory=dict)
    maistros_of: dict[str, str] = field(default_factory=dict)  # maistro key -> owner user id
    locks: dict[str, tuple[str, str, int]] = field(
        default_factory=dict
    )  # payment_hash -> (from, to, amount)
    fee_wallet_sats: int = 0
    receipts: list[str] = field(default_factory=list)

    def fund(self, wallet_key: str, sats: int) -> None:
        self.wallets[wallet_key] = self.wallets.get(wallet_key, 0) + sats

    def own(self, wallet_key: str) -> int:
        return self.wallets.get(wallet_key, 0)

    async def lock_sats(
        self, from_key: str, to_key: str, amount_sats: int, payment_hash: str
    ) -> str:
        if self.own(from_key) < amount_sats:
            raise AssertionError(f"{from_key} cannot lock {amount_sats}: insufficient balance")
        self.wallets[from_key] = self.own(from_key) - amount_sats
        self.locks[payment_hash] = (from_key, to_key, amount_sats)
        return self._receipt("lock")

    async def release_sats(self, payment_hash: str, preimage: str) -> str:
        if hashlib.sha256(preimage.encode()).hexdigest() != payment_hash:
            raise AssertionError("preimage does not match payment hash")
        _from_key, to_key, amount = self.locks.pop(payment_hash)
        self.wallets[to_key] = self.own(to_key) + amount
        return self._receipt("release")

    async def refund_sats(self, payment_hash: str) -> str:
        from_key, _to, amount = self.locks.pop(payment_hash)
        self.wallets[from_key] = self.own(from_key) + amount
        return self._receipt("refund")

    async def transfer_sats(
        self, from_key: str, to_key: str, gross_sats: int, fee_sats: int
    ) -> str:
        if self.own(from_key) < gross_sats:
            raise AssertionError(f"{from_key} cannot move {gross_sats}: insufficient balance")
        self.wallets[from_key] = self.own(from_key) - gross_sats
        self.wallets[to_key] = self.own(to_key) + gross_sats - fee_sats
        self.fee_wallet_sats += fee_sats
        return self._receipt("transfer")

    async def get_balance(self, wallet_key: str) -> int:
        """A user's balance is its own wallet plus every maistro it owns (superset)."""
        total = self.own(wallet_key)
        for maistro, owner in self.maistros_of.items():
            if owner == wallet_key:
                total += self.own(maistro)
        return total

    def _receipt(self, kind: str) -> str:
        self.receipts.append(kind)
        return f"{kind}-{len(self.receipts)}"


@dataclass
class FakePhantomVerifier:
    passing_uris: set[str] = field(default_factory=set)
    checks: list[str] = field(default_factory=list)

    async def verify(self, work_product_uri: str, expected_hash: str) -> tuple[bool, str]:
        self.checks.append(work_product_uri)
        if work_product_uri in self.passing_uris:
            return True, f"phantom:{expected_hash[:8]}"
        return False, ""


@dataclass
class FixedFeePolicy:
    """Mild consolidation tier: a flat rate in basis points of the gross."""

    rate_bps: int = 100  # 1%

    def consolidation_fee_sats(self, gross_sats: int) -> int:
        return gross_sats * self.rate_bps // 10_000


@dataclass
class OutOfRangeFeePolicy:
    def consolidation_fee_sats(self, gross_sats: int) -> int:
        return gross_sats + 1


@dataclass
class DelegatingCapabilityResolver:
    """The user's delegation to each maistro, keyed on the (maistro, owner) pair."""

    delegations: Mapping[tuple[str, str], list[str]] = field(default_factory=dict)

    async def get_capabilities(self, maistro_lightning_key: str, owner_user_id: str) -> list[str]:
        return list(self.delegations.get((maistro_lightning_key, owner_user_id), []))


@dataclass
class FixedBenchResolver:
    scores: Mapping[str, float] = field(default_factory=dict)

    async def resolve(self, lightning_key: str) -> float | None:
        return self.scores.get(lightning_key)


@dataclass
class Rig:
    service: MarketplaceService
    lightning: FakeLightningClient
    phantom: FakePhantomVerifier
    caps: DelegatingCapabilityResolver

    async def list(self, price: int = 10_000, caps: list[str] | None = None) -> Bounty:
        return await self.service.list_bounty(
            customer_id="customer_1",
            customer_lightning_key=_CUSTOMER,
            title="Build a skill",
            description="Create a new skill",
            bounty_type=BountyType.SKILL_BOUNTY,
            price_sats=price,
            required_capabilities=["skill_creation", "testing"] if caps is None else caps,
        )

    async def accept(self, bounty: Bounty, owner: str = _OWNER) -> tuple[Bounty, EscrowAgreement]:
        return await self.service.accept_bounty(bounty.id, _MAISTRO, owner)

    async def deliver(self, escrow: EscrowAgreement, uri: str = "https://example.com/delivery.md"):
        return await self.service.submit_delivery(escrow.id, _MAISTRO, uri)


def _rig(
    *,
    delegated: list[str] | None = None,
    phantom_uris: set[str] | None = None,
    fee_policy: ConsolidationFeePolicy | None = None,
    bench: FixedBenchResolver | None = None,
    customer_sats: int = 1_000_000,
) -> Rig:
    lightning = FakeLightningClient()
    lightning.fund(_CUSTOMER, customer_sats)
    lightning.maistros_of[_MAISTRO] = _OWNER
    phantom = FakePhantomVerifier(
        passing_uris=phantom_uris
        if phantom_uris is not None
        else {"https://example.com/delivery.md"}
    )
    caps = DelegatingCapabilityResolver({(_MAISTRO, _OWNER): delegated or []})
    service = create_marketplace_service(
        lightning=lightning,
        phantom=phantom,
        fee_policy=fee_policy or FixedFeePolicy(),
        capability_resolver=caps,
        bench_resolver=bench or FixedBenchResolver(),
    )
    return Rig(service, lightning, phantom, caps)


_FULL_CAP = ["skill_creation", "testing", "deployment"]


# ---------------------------------------------------------------------------
# Bounty listing and discovery
# ---------------------------------------------------------------------------


async def test_list_bounty_creates_open_bounty() -> None:
    rig = _rig()
    bounty = await rig.list()
    assert bounty.status == BountyStatus.OPEN
    assert bounty.customer_lightning_key == _CUSTOMER
    assert bounty.price_sats == 10_000
    assert bounty.accepted_by is None and bounty.accepted_owner_user_id is None
    assert await rig.service.get_bounty(bounty.id) == bounty


async def test_list_bounty_rejects_negative_price() -> None:
    rig = _rig()
    with pytest.raises(ValueError, match="non-negative"):
        await rig.list(price=-1)


async def test_list_open_bounties_returns_only_open() -> None:
    rig = _rig(delegated=_FULL_CAP)
    open_bounty = await rig.list()
    taken = await rig.list()
    await rig.accept(taken)
    listed = await rig.service.list_open_bounties(BountyType.SKILL_BOUNTY)
    assert [b.id for b in listed] == [open_bounty.id]
    assert await rig.service.list_open_bounties(BountyType.TIP_JAR) == []


# ---------------------------------------------------------------------------
# Acceptance: the maistro acts under its user's cap (AC2)
# ---------------------------------------------------------------------------


async def test_accept_bounty_with_sufficient_cap_succeeds() -> None:
    rig = _rig(delegated=_FULL_CAP)
    bounty = await rig.list()
    accepted, escrow = await rig.accept(bounty)

    assert accepted.status == BountyStatus.IN_PROGRESS
    assert accepted.accepted_by == _MAISTRO
    assert accepted.accepted_owner_user_id == _OWNER
    assert accepted.escrow_agreement_id == escrow.id
    assert escrow.status == "funded"
    assert escrow.amount_sats == 10_000
    assert escrow.maistro_lightning_key == _MAISTRO and escrow.maistro_owner_user_id == _OWNER
    # HTLC shape: the lock is keyed to sha256 of a conductor-held preimage...
    assert hashlib.sha256(escrow.preimage.encode()).hexdigest() == escrow.payment_hash
    assert escrow.payment_hash in rig.lightning.locks
    # ...and the sats really left the customer, locked in the adapter, not in the engine
    assert rig.lightning.own(_CUSTOMER) == 1_000_000 - 10_000
    assert escrow.lock_receipt.startswith("lock-")


async def test_preimage_is_not_derivable_from_the_public_agreement_id() -> None:
    """The maistro knows the agreement id; it must not be able to compute the release preimage."""
    rig = _rig(delegated=_FULL_CAP)
    _, escrow = await rig.accept(await rig.list())
    assert escrow.preimage != f"preimage-{escrow.id}"
    assert hashlib.sha256(f"preimage-{escrow.id}".encode()).hexdigest() != escrow.payment_hash


async def test_accept_bounty_with_insufficient_cap_fails() -> None:
    rig = _rig(delegated=["skill_creation"])  # one of two required
    bounty = await rig.list()
    with pytest.raises(CapabilityDeniedError, match="lacks required capabilities: \\['testing'\\]"):
        await rig.accept(bounty)
    assert (await rig.service.get_bounty(bounty.id)).status == BountyStatus.OPEN
    assert rig.lightning.locks == {}  # nothing locked, nothing charged
    assert (await rig.service.get_bounty(bounty.id)).escrow_agreement_id is None


async def test_accept_bounty_price_irrelevant_if_cap_missing() -> None:
    rig = _rig(delegated=["skill_creation"])
    bounty = await rig.list(price=1_000_000_000)
    with pytest.raises(CapabilityDeniedError):
        await rig.accept(bounty)
    assert (await rig.service.get_bounty(bounty.id)).status == BountyStatus.OPEN


async def test_accept_bounty_under_an_owner_who_did_not_delegate_is_refused() -> None:
    """The cap is the *user's* delegation: presenting a different user grants nothing."""
    rig = _rig(delegated=_FULL_CAP)
    bounty = await rig.list()
    with pytest.raises(CapabilityDeniedError):
        await rig.accept(bounty, owner="user_who_never_delegated")
    assert rig.lightning.locks == {}


async def test_accept_bounty_has_no_capability_injection_parameter() -> None:
    """Structural guard: the acceptor cannot assert capabilities of its own."""
    params = list(inspect.signature(MarketplaceService.accept_bounty).parameters)
    assert params == ["self", "bounty_id", "maistro_lightning_key", "maistro_owner_user_id"]


async def test_default_service_refuses_every_acceptance_until_a_resolver_is_wired() -> None:
    lightning = FakeLightningClient()
    service = create_marketplace_service(
        lightning=lightning, phantom=FakePhantomVerifier(), fee_policy=FixedFeePolicy()
    )
    assert isinstance(service.capability_resolver, DenyAllCapabilityResolver)
    assert isinstance(service.bench_resolver, UnknownBenchScoreResolver)
    bounty = await service.list_bounty(
        customer_id="c",
        customer_lightning_key=_CUSTOMER,
        title="t",
        description="d",
        bounty_type=BountyType.SKILL_BOUNTY,
        price_sats=5,
        required_capabilities=["x"],
    )
    with pytest.raises(CapabilityDeniedError):
        await service.accept_bounty(bounty.id, _MAISTRO, _OWNER)


async def test_money_and_verification_adapters_are_required_not_defaulted() -> None:
    with pytest.raises(TypeError):
        create_marketplace_service()  # type: ignore[call-arg]
    assert getattr(LightningClient, "_is_protocol", False), "LightningClient must stay a seam"


# ---------------------------------------------------------------------------
# Delivery attestation (ADR-027: first valid + Phantom-passing wins)
# ---------------------------------------------------------------------------


async def test_submit_delivery_creates_attestation_with_phantom_proof() -> None:
    rig = _rig(delegated=_FULL_CAP)
    _, escrow = await rig.accept(await rig.list())
    attestation = await rig.deliver(escrow)
    assert attestation.escrow_agreement_id == escrow.id
    assert attestation.maistro_id == _MAISTRO
    assert (
        attestation.work_product_hash
        == hashlib.sha256(b"https://example.com/delivery.md").hexdigest()
    )
    assert attestation.phantom_proof is not None
    assert (await rig.service.get_bounty(escrow.bounty_id)).status == BountyStatus.DELIVERED


async def test_submit_delivery_records_no_proof_when_phantom_fails() -> None:
    rig = _rig(delegated=_FULL_CAP, phantom_uris=set())
    _, escrow = await rig.accept(await rig.list())
    attestation = await rig.deliver(escrow)
    assert attestation.phantom_proof is None


async def test_only_the_accepting_maistro_can_submit_delivery() -> None:
    rig = _rig(delegated=_FULL_CAP)
    _, escrow = await rig.accept(await rig.list())
    with pytest.raises(NotAuthorizedError):
        await rig.service.submit_delivery(escrow.id, "some_other_maistro", "https://example.com/x")
    with pytest.raises(NotAuthorizedError):
        await rig.service.submit_delivery(escrow.id, _CUSTOMER, "https://example.com/x")


# ---------------------------------------------------------------------------
# AC1: list → accept under cap → escrow → attested release → both balances reflect it
# ---------------------------------------------------------------------------


async def test_release_credits_maistro_and_owner_balances() -> None:
    rig = _rig(delegated=_FULL_CAP, bench=FixedBenchResolver({_MAISTRO: 42.5}))
    maistro_before = await rig.lightning.get_balance(_MAISTRO)
    owner_before = await rig.lightning.get_balance(_OWNER)

    _, escrow = await rig.accept(await rig.list())
    attestation = await rig.deliver(escrow)
    verified, released = await rig.service.verify_delivery(
        attestation.id, _CUSTOMER, is_valid=True, notes="ok"
    )

    assert verified.is_valid and verified.verified_by == _CUSTOMER
    assert released.status == "released"
    settlement = released.settlement
    assert settlement is not None
    # Inbound is free: the job's gross is the maistro's, whole (owner decision 2026-12-14).
    assert settlement.gross_sats == 10_000 and settlement.inbound_fee_sats == 0
    assert settlement.net_to_maistro_sats == 10_000
    assert settlement.release_receipt.startswith("release-")
    # Both balances reflect it — as reported by the adapter, not computed by the engine.
    assert settlement.maistro_balance_after_sats == maistro_before + 10_000
    assert settlement.owner_balance_after_sats == owner_before + 10_000
    assert settlement.owner_balance_covers_maistro
    assert escrow.payment_hash not in rig.lightning.locks  # the HTLC was consumed

    assert (await rig.service.get_bounty(escrow.bounty_id)).status == BountyStatus.SETTLED
    reputation = await rig.service.get_reputation(_MAISTRO)
    assert reputation is not None
    assert reputation.completed_jobs == 1 and reputation.total_sats_received == 10_000
    assert reputation.bench_score == 42.5  # resolved from the Lightning key on first completion
    assert await rig.service.get_bench_score(_MAISTRO) == 42.5


async def test_maistro_cannot_release_its_own_escrow() -> None:
    """The customer attests; the maistro's conductor is not trusted with the release."""
    rig = _rig(delegated=_FULL_CAP)
    _, escrow = await rig.accept(await rig.list())
    attestation = await rig.deliver(escrow)
    with pytest.raises(NotAuthorizedError, match="Only the customer"):
        await rig.service.verify_delivery(attestation.id, _MAISTRO, is_valid=True)
    with pytest.raises(NotAuthorizedError):
        await rig.service.verify_delivery(attestation.id, _OWNER, is_valid=True)
    stored = await rig.service.escrow_store.get(escrow.id)
    assert stored is not None and stored.status == "funded"
    assert escrow.payment_hash in rig.lightning.locks and "release" not in rig.lightning.receipts


async def test_phantom_failing_delivery_cannot_be_released() -> None:
    """Fail closed: no Phantom pass, no release — even with the customer's blessing."""
    rig = _rig(delegated=_FULL_CAP, phantom_uris=set())
    _, escrow = await rig.accept(await rig.list())
    attestation = await rig.deliver(escrow)
    with pytest.raises(PhantomFailedError, match="cannot be released"):
        await rig.service.verify_delivery(attestation.id, _CUSTOMER, is_valid=True)
    stored = await rig.service.escrow_store.get(escrow.id)
    assert stored is not None and stored.status == "funded"
    assert "release" not in rig.lightning.receipts
    # The fail-closed escrow can still be returned to the customer.
    _, refunded = await rig.service.verify_delivery(
        attestation.id, _CUSTOMER, is_valid=False, notes="no proof"
    )
    assert refunded.status == "refunded"
    assert rig.lightning.own(_CUSTOMER) == 1_000_000


async def test_first_valid_wins_then_the_escrow_is_state_guarded() -> None:
    rig = _rig(delegated=_FULL_CAP)
    _, escrow = await rig.accept(await rig.list())
    first = await rig.deliver(escrow)
    second = await rig.service.submit_delivery(escrow.id, _MAISTRO, "https://example.com/late.md")
    await rig.service.verify_delivery(first.id, _CUSTOMER, is_valid=True)  # first valid wins

    with pytest.raises(EscrowStateError, match="not funded"):
        await rig.service.verify_delivery(first.id, _CUSTOMER, is_valid=False)  # decided
    with pytest.raises(EscrowStateError):
        await rig.service.verify_delivery(second.id, _CUSTOMER, is_valid=False)
    with pytest.raises(EscrowStateError):
        await rig.service.dispute_delivery(second.id, _CUSTOMER, "too late")
    with pytest.raises(EscrowStateError):
        await rig.service.submit_delivery(escrow.id, _MAISTRO, "https://example.com/later.md")
    stored = await rig.service.escrow_store.get(escrow.id)
    assert stored is not None and stored.status == "released"
    assert rig.lightning.receipts.count("release") == 1 and "refund" not in rig.lightning.receipts


async def test_phantom_is_rechecked_at_release_not_trusted_from_submission() -> None:
    """A proof recorded at submission is evidence, not a release token."""
    rig = _rig(delegated=_FULL_CAP)
    _, escrow = await rig.accept(await rig.list())
    attestation = await rig.deliver(escrow)
    assert attestation.phantom_proof is not None
    rig.phantom.passing_uris = set()  # the work product no longer passes
    with pytest.raises(PhantomFailedError):
        await rig.service.verify_delivery(attestation.id, _CUSTOMER, is_valid=True)


# ---------------------------------------------------------------------------
# AC3: a rejected delivery returns escrow and records a strike
# ---------------------------------------------------------------------------


async def test_verify_invalid_delivery_refunds_escrow_and_records_strike() -> None:
    rig = _rig(delegated=_FULL_CAP)
    _, escrow = await rig.accept(await rig.list())
    attestation = await rig.deliver(escrow)
    assert rig.lightning.own(_CUSTOMER) == 1_000_000 - 10_000

    rejected, refunded = await rig.service.verify_delivery(
        attestation.id, _CUSTOMER, is_valid=False, notes="Work does not meet requirements"
    )
    assert rejected.is_valid is False and rejected.verified_by == _CUSTOMER
    assert refunded.status == "refunded" and refunded.settlement is None
    assert rig.lightning.own(_CUSTOMER) == 1_000_000  # escrow returned in full
    assert escrow.payment_hash not in rig.lightning.locks
    assert "release" not in rig.lightning.receipts

    assert (await rig.service.get_bounty(escrow.bounty_id)).status == BountyStatus.REJECTED_DELIVERY
    strikes = await rig.service.strike_store.get_by_maistro(_MAISTRO)
    assert [(s.reason, s.customer_lightning_key, s.escrow_agreement_id) for s in strikes] == [
        ("Work does not meet requirements", _CUSTOMER, escrow.id)
    ]
    reputation = await rig.service.get_reputation(_MAISTRO)
    assert reputation is not None
    assert reputation.rejected_deliveries == 1 and reputation.completed_jobs == 0
    assert reputation.refund_rate == 1.0


async def test_dispute_delivery_refunds_and_records_strike() -> None:
    rig = _rig(delegated=_FULL_CAP)
    _, escrow = await rig.accept(await rig.list())
    attestation = await rig.deliver(escrow)
    disputed, refunded, strike = await rig.service.dispute_delivery(
        attestation.id, _CUSTOMER, "Not to spec"
    )

    assert disputed.is_valid is False and "Not to spec" in disputed.verification_notes
    assert refunded.status == "refunded" and refunded.disputed_at is not None
    assert rig.lightning.own(_CUSTOMER) == 1_000_000
    assert (strike.reason, strike.maistro_lightning_key) == ("Not to spec", _MAISTRO)
    assert (await rig.service.get_bounty(escrow.bounty_id)).status == BountyStatus.DISPUTED


async def test_dispute_records_a_dispute_lost_while_a_plain_rejection_does_not() -> None:
    """v1 has no arbitration, so a dispute is a dispute lost on the payment graph.

    Both a rejection and a dispute refund the escrow and strike the maistro, so both
    count toward the refund rate; only the dispute increments ``disputes_lost``. A
    maistro that loses every dispute must not show ``disputes_lost == 0`` — the
    reputation record is the customer's credit rating, and that field is dead unless
    the service writes it.
    """
    rig = _rig(delegated=_FULL_CAP)
    _, rejected_escrow = await rig.accept(await rig.list())
    _, disputed_escrow = await rig.accept(await rig.list())
    rejected, _ = await rig.service.verify_delivery(
        (await rig.deliver(rejected_escrow)).id, _CUSTOMER, is_valid=False, notes="Not as described"
    )
    _, _, strike = await rig.service.dispute_delivery(
        (await rig.deliver(disputed_escrow)).id, _CUSTOMER, "Not to spec"
    )
    assert rejected.is_valid is False and strike.reason == "Not to spec"
    assert rig.lightning.own(_CUSTOMER) == 1_000_000  # both escrows returned in full

    reputation = await rig.service.get_reputation(_MAISTRO)
    assert reputation is not None
    assert reputation.completed_jobs == 0
    assert reputation.rejected_deliveries == 2 and reputation.refund_rate == 1.0
    assert reputation.disputes_lost == 1


async def test_only_the_customer_can_dispute() -> None:
    rig = _rig(delegated=_FULL_CAP)
    _, escrow = await rig.accept(await rig.list())
    attestation = await rig.deliver(escrow)
    with pytest.raises(NotAuthorizedError):
        await rig.service.dispute_delivery(attestation.id, _MAISTRO, "self-serving")
    assert rig.lightning.own(_CUSTOMER) == 1_000_000 - 10_000


# ---------------------------------------------------------------------------
# Settlement up to the user: the one fee-bearing step (mild consolidation tier)
# ---------------------------------------------------------------------------


async def test_settle_to_user_applies_mild_consolidation_fee_once_per_job() -> None:
    rig = _rig(delegated=_FULL_CAP, fee_policy=FixedFeePolicy(rate_bps=100))
    _, escrow = await rig.accept(await rig.list())
    attestation = await rig.deliver(escrow)
    await rig.service.verify_delivery(attestation.id, _CUSTOMER, is_valid=True)
    owner_before = await rig.lightning.get_balance(_OWNER)

    settled = await rig.service.settle_to_user(escrow.id)
    record = settled.consolidation
    assert record is not None
    assert record.gross_sats == 10_000 and record.fee_sats == 100 and record.net_sats == 9_900
    assert record.transfer_receipt.startswith("transfer-")
    assert rig.lightning.own(_MAISTRO) == 0  # gross debited from the maistro
    assert rig.lightning.own(_OWNER) == 9_900  # net credited to the user's own wallet
    assert rig.lightning.fee_wallet_sats == 100  # the tier routed to the fee wallet
    # The user's reported balance lost only the fee; the maistro's is back to zero.
    assert record.owner_balance_after_sats == owner_before - 100
    assert record.maistro_balance_after_sats == 0

    with pytest.raises(EscrowStateError, match="already consolidated"):
        await rig.service.settle_to_user(escrow.id)
    assert rig.lightning.receipts.count("transfer") == 1


async def test_settle_to_user_refuses_a_fee_the_policy_gets_wrong() -> None:
    rig = _rig(delegated=_FULL_CAP, fee_policy=OutOfRangeFeePolicy())
    _, escrow = await rig.accept(await rig.list())
    attestation = await rig.deliver(escrow)
    await rig.service.verify_delivery(attestation.id, _CUSTOMER, is_valid=True)
    with pytest.raises(ValueError, match="outside"):
        await rig.service.settle_to_user(escrow.id)
    assert "transfer" not in rig.lightning.receipts


async def test_settle_to_user_requires_a_released_escrow() -> None:
    rig = _rig(delegated=_FULL_CAP)
    _, escrow = await rig.accept(await rig.list())
    with pytest.raises(EscrowStateError, match="no released settlement"):
        await rig.service.settle_to_user(escrow.id)
    with pytest.raises(ValueError, match="not found"):
        await rig.service.settle_to_user("escrow-missing")


# ---------------------------------------------------------------------------
# Reputation and bench score (AC4)
# ---------------------------------------------------------------------------


async def test_get_reputation_returns_record() -> None:
    rig = _rig(delegated=_FULL_CAP)
    assert await rig.service.get_reputation(_MAISTRO) is None
    _, escrow = await rig.accept(await rig.list(caps=["skill_creation"]))
    attestation = await rig.deliver(escrow)
    await rig.service.verify_delivery(attestation.id, _CUSTOMER, is_valid=True)
    reputation = await rig.service.get_reputation(_MAISTRO)
    assert reputation is not None and reputation.lightning_key == _MAISTRO
    assert reputation.completed_jobs == 1


async def test_bench_score_resolvable_from_lightning_key() -> None:
    rig = _rig(delegated=_FULL_CAP, bench=FixedBenchResolver({_MAISTRO: 42.5}))
    assert await rig.service.get_bench_score(_MAISTRO) == 42.5  # cost-per-solve, from the registry
    assert await rig.service.get_bench_score("unknown_key") is None  # unknown, never guessed
    await rig.service.reputation_store.upsert(
        ReputationRecord(lightning_key=_MAISTRO, bench_score=7.0)
    )
    assert await rig.service.get_bench_score(_MAISTRO) == 7.0  # a recorded score wins


# ---------------------------------------------------------------------------
# Model tests
# ---------------------------------------------------------------------------


def test_bounty_can_accept_checks_all_capabilities() -> None:
    bounty = Bounty(required_capabilities=["cap_a", "cap_b", "cap_c"])
    assert bounty.can_accept(["cap_a", "cap_b", "cap_c"]) is True
    assert bounty.can_accept(["cap_a", "cap_b"]) is False
    assert bounty.can_accept([]) is False
    assert bounty.missing_capabilities(["cap_a"]) == ["cap_b", "cap_c"]
    assert Bounty(required_capabilities=[]).can_accept([]) is True


def test_bounty_accept_returns_new_instance_and_records_owner() -> None:
    bounty = Bounty(id="bounty-1", status=BountyStatus.OPEN)
    accepted = bounty.accept("maistro_key", "owner_user")
    assert accepted.status == BountyStatus.ACCEPTED
    assert accepted.accepted_by == "maistro_key" and accepted.accepted_owner_user_id == "owner_user"
    assert bounty.status == BountyStatus.OPEN and bounty.accepted_by is None


def test_escrow_agreement_transitions() -> None:
    escrow = EscrowAgreement(id="escrow-1", amount_sats=5)
    funded = escrow.fund("lock-1")
    assert (
        funded.status == "funded"
        and funded.funded_at is not None
        and funded.lock_receipt == "lock-1"
    )
    released = funded.release(
        SettlementRecord(
            escrow_agreement_id="escrow-1",
            bounty_id="b",
            maistro_lightning_key="m",
            maistro_owner_user_id="u",
            gross_sats=5,
            maistro_balance_after_sats=5,
            owner_balance_after_sats=9,
        )
    )
    assert released.status == "released" and released.released_at is not None
    assert released.settlement is not None and released.settlement.owner_balance_covers_maistro
    assert funded.settlement is None  # original unchanged

    refunded = funded.refund(disputed=True)
    assert (
        refunded.status == "refunded"
        and refunded.refunded_at is not None
        and refunded.disputed_at is not None
    )


def test_settlement_record_inbound_is_free_and_superset_is_checked() -> None:
    record = SettlementRecord(
        escrow_agreement_id="e",
        bounty_id="b",
        maistro_lightning_key="m",
        maistro_owner_user_id="u",
        gross_sats=100,
        maistro_balance_after_sats=100,
        owner_balance_after_sats=150,
    )
    assert record.inbound_fee_sats == 0 and record.net_to_maistro_sats == 100
    assert record.owner_balance_covers_maistro
    flipped = SettlementRecord(
        escrow_agreement_id="e",
        bounty_id="b",
        maistro_lightning_key="m",
        maistro_owner_user_id="u",
        gross_sats=100,
        maistro_balance_after_sats=100,
        owner_balance_after_sats=50,
    )
    assert not flipped.owner_balance_covers_maistro
    unknown = SettlementRecord(
        escrow_agreement_id="e",
        bounty_id="b",
        maistro_lightning_key="m",
        maistro_owner_user_id="u",
        gross_sats=1,
    )
    assert not unknown.owner_balance_covers_maistro  # missing balances never read as "covers"


def test_delivery_attestation_verify_and_reject() -> None:
    attestation = DeliveryAttestation(id="delivery-1")
    assert attestation.is_decided is False
    verified = attestation.verify("customer_key", "Looks good")
    assert (
        verified.is_valid is True and verified.verified_by == "customer_key" and verified.is_decided
    )
    rejected = attestation.reject("customer_key", "Not good")
    assert rejected.is_valid is False and rejected.verification_notes == "Not good"


def test_reputation_record_updates() -> None:
    record = ReputationRecord(lightning_key="key1")
    record = record.record_completion(1000)
    assert (record.completed_jobs, record.total_sats_received, record.refund_rate) == (1, 1000, 0.0)
    record = record.record_rejection()
    assert (record.rejected_deliveries, record.refund_rate) == (1, 0.5)
    record = record.record_completion(2000)
    assert (record.completed_jobs, record.total_sats_received, record.refund_rate) == (
        2,
        3000,
        1 / 3,
    )
    assert record.record_dispute_lost().disputes_lost == 1


# ---------------------------------------------------------------------------
# Stores, factory and the placement rule
# ---------------------------------------------------------------------------


async def test_in_memory_bounty_store() -> None:
    store = InMemoryBountyStore()
    bounty = Bounty(id="b1", customer_id="c1", status=BountyStatus.OPEN)
    await store.create(bounty)
    assert await store.get("b1") == bounty
    assert await store.get("nonexistent") is None
    assert await store.list_open() == [bounty]
    await store.update(bounty.with_status(BountyStatus.SETTLED))
    assert await store.list_open() == []


async def test_in_memory_escrow_store() -> None:
    store = InMemoryEscrowStore()
    escrow = EscrowAgreement(id="e1", bounty_id="b1")
    await store.create(escrow)
    assert await store.get("e1") == escrow
    assert await store.get("nonexistent") is None


def test_marketplace_ships_no_money_ledger() -> None:
    """ADR-120826-2711: the marketplace declares seams and records evidence; it moves no money itself."""
    package = Path(inspect.getfile(MarketplaceService)).parent
    for module in package.glob("*.py"):
        tree = ast.parse(module.read_text(encoding="utf-8"), filename=module.name)
        functions = {
            n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        assert "charge_usage" not in functions, module.name
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                ):
                    assert "balance" not in target.attr.lower(), (
                        f"{module.name} keeps balance state on self.{target.attr}"
                    )
    assert getattr(LightningClient, "_is_protocol", False)
