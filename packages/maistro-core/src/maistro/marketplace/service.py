"""Marketplace service: orchestrates bounties, escrow, delivery attestation, and reputation."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from maistro.marketplace.models import (
    Bounty,
    BountyStatus,
    BountyType,
    DeliveryAttestation,
    EscrowAgreement,
    EscrowStatus,
    ReputationRecord,
    StrikeRecord,
)
from maistro.protocols import EscrowLedger
from maistro.protocols.escrow_ledger_impl import MemoryEscrowLedger

logger = logging.getLogger("maistro.marketplace.service")


# ---------------------------------------------------------------------------
# Storage protocols (DI seams)
# ---------------------------------------------------------------------------


@runtime_checkable
class BountyStore(Protocol):
    """Storage for bounty listings."""

    async def create(self, bounty: Bounty) -> Bounty: ...
    async def get(self, bounty_id: str) -> Bounty | None: ...
    async def update(self, bounty: Bounty) -> Bounty: ...
    async def list_open(self, bounty_type: BountyType | None = None) -> list[Bounty]: ...
    async def list_by_customer(self, customer_id: str) -> list[Bounty]: ...
    async def list_by_maistro(self, maistro_id: str) -> list[Bounty]: ...


@runtime_checkable
class EscrowStore(Protocol):
    """Storage for escrow agreements."""

    async def create(self, agreement: EscrowAgreement) -> EscrowAgreement: ...
    async def get(self, agreement_id: str) -> EscrowAgreement | None: ...
    async def get_by_bounty(self, bounty_id: str) -> EscrowAgreement | None: ...
    async def update(self, agreement: EscrowAgreement) -> EscrowAgreement: ...


@runtime_checkable
class DeliveryStore(Protocol):
    """Storage for delivery attestations."""

    async def create(self, attestation: DeliveryAttestation) -> DeliveryAttestation: ...
    async def get(self, attestation_id: str) -> DeliveryAttestation | None: ...
    async def get_by_escrow(self, escrow_id: str) -> list[DeliveryAttestation]: ...
    async def update(self, attestation: DeliveryAttestation) -> DeliveryAttestation: ...


@runtime_checkable
class ReputationStore(Protocol):
    """Storage for maistro reputation records."""

    async def get(self, lightning_key: str) -> ReputationRecord | None: ...
    async def upsert(self, record: ReputationRecord) -> ReputationRecord: ...


@runtime_checkable
class StrikeStore(Protocol):
    """Storage for strike records."""

    async def create(self, strike: StrikeRecord) -> StrikeRecord: ...
    async def get_by_maistro(self, maistro_key: str) -> list[StrikeRecord]: ...
    async def count_by_maistro(self, maistro_key: str) -> int: ...


@runtime_checkable
class BenchScoreResolver(Protocol):
    """Resolves a maistro's AgentManagerBench score from its Lightning key."""

    async def resolve(self, lightning_key: str) -> float | None: ...


@runtime_checkable
class CapabilityResolver(Protocol):
    """Resolves a maistro's active capabilities (its 'cap')."""

    async def get_capabilities(self, maistro_lightning_key: str) -> list[str]: ...


@runtime_checkable
class LightningClient(Protocol):
    """Lightning Network operations for payments."""

    async def lock_sats(
        self, from_key: str, to_key: str, amount_sats: int, preimage_hash: str
    ) -> str:
        """Lock sats in a HTLC or similar construct. Returns payment hash."""
        ...

    async def release_sats(self, payment_hash: str, preimage: str) -> bool:
        """Release locked sats with preimage."""
        ...

    async def refund_sats(self, payment_hash: str) -> bool:
        """Refund locked sats (HTLC expiry or cooperative close)."""
        ...

    async def get_balance(self, lightning_key: str) -> int:
        """Get on-chain + off-chain balance for a Lightning node."""
        ...


@runtime_checkable
class PhantomVerifier(Protocol):
    """Verifies Phantom test passing for delivery attestation."""

    async def verify(self, work_product_uri: str, expected_hash: str) -> tuple[bool, str]:
        """Returns (passed, proof_string)."""
        ...


# ---------------------------------------------------------------------------
# In-memory reference implementations (for testing)
# ---------------------------------------------------------------------------


class InMemoryBountyStore:
    def __init__(self) -> None:
        self._bounties: dict[str, Bounty] = {}

    async def create(self, bounty: Bounty) -> Bounty:
        self._bounties[bounty.id] = bounty
        return bounty

    async def get(self, bounty_id: str) -> Bounty | None:
        return self._bounties.get(bounty_id)

    async def update(self, bounty: Bounty) -> Bounty:
        self._bounties[bounty.id] = bounty
        return bounty

    async def list_open(self, bounty_type: BountyType | None = None) -> list[Bounty]:
        bounties = [b for b in self._bounties.values() if b.status == BountyStatus.OPEN]
        if bounty_type:
            bounties = [b for b in bounties if b.bounty_type == bounty_type]
        return bounties

    async def list_by_customer(self, customer_id: str) -> list[Bounty]:
        return [b for b in self._bounties.values() if b.customer_id == customer_id]

    async def list_by_maistro(self, maistro_id: str) -> list[Bounty]:
        return [b for b in self._bounties.values() if b.accepted_by == maistro_id]


class InMemoryEscrowStore:
    def __init__(self) -> None:
        self._agreements: dict[str, EscrowAgreement] = {}

    async def create(self, agreement: EscrowAgreement) -> EscrowAgreement:
        self._agreements[agreement.id] = agreement
        return agreement

    async def get(self, agreement_id: str) -> EscrowAgreement | None:
        return self._agreements.get(agreement_id)

    async def get_by_bounty(self, bounty_id: str) -> EscrowAgreement | None:
        for a in self._agreements.values():
            if a.bounty_id == bounty_id:
                return a
        return None

    async def update(self, agreement: EscrowAgreement) -> EscrowAgreement:
        self._agreements[agreement.id] = agreement
        return agreement


class InMemoryDeliveryStore:
    def __init__(self) -> None:
        self._attestations: dict[str, DeliveryAttestation] = {}

    async def create(self, attestation: DeliveryAttestation) -> DeliveryAttestation:
        self._attestations[attestation.id] = attestation
        return attestation

    async def get(self, attestation_id: str) -> DeliveryAttestation | None:
        return self._attestations.get(attestation_id)

    async def get_by_escrow(self, escrow_id: str) -> list[DeliveryAttestation]:
        return [a for a in self._attestations.values() if a.escrow_agreement_id == escrow_id]

    async def update(self, attestation: DeliveryAttestation) -> DeliveryAttestation:
        self._attestations[attestation.id] = attestation
        return attestation


class InMemoryReputationStore:
    def __init__(self) -> None:
        self._records: dict[str, ReputationRecord] = {}

    async def get(self, lightning_key: str) -> ReputationRecord | None:
        return self._records.get(lightning_key)

    async def upsert(self, record: ReputationRecord) -> ReputationRecord:
        self._records[record.lightning_key] = record
        return record


class InMemoryStrikeStore:
    def __init__(self) -> None:
        self._strikes: dict[str, StrikeRecord] = {}

    async def create(self, strike: StrikeRecord) -> StrikeRecord:
        self._strikes[strike.id] = strike
        return strike

    async def get_by_maistro(self, maistro_key: str) -> list[StrikeRecord]:
        return [s for s in self._strikes.values() if s.maistro_lightning_key == maistro_key]

    async def count_by_maistro(self, maistro_key: str) -> int:
        return len(await self.get_by_maistro(maistro_key))


class InMemoryCapabilityResolver:
    """Capability resolver with configurable capabilities per maistro."""

    def __init__(self, capabilities: dict[str, list[str]] | None = None) -> None:
        self._capabilities = capabilities or {}

    async def get_capabilities(self, maistro_lightning_key: str) -> list[str]:
        return self._capabilities.get(maistro_lightning_key, [])


class NoopBenchScoreResolver:
    """Bench score resolver that returns None (score unknown)."""

    async def resolve(self, lightning_key: str) -> float | None:
        return None


class NoopCapabilityResolver:
    """Capability resolver that returns empty capabilities."""

    async def get_capabilities(self, maistro_lightning_key: str) -> list[str]:
        return []


class NoopLightningClient:
    """Lightning client that simulates operations."""

    async def lock_sats(
        self, from_key: str, to_key: str, amount_sats: int, preimage_hash: str
    ) -> str:
        return f"payment_hash_{preimage_hash}"

    async def release_sats(self, payment_hash: str, preimage: str) -> bool:
        return True

    async def refund_sats(self, payment_hash: str) -> bool:
        return True

    async def get_balance(self, lightning_key: str) -> int:
        return 1000000  # 1M sats default


class NoopPhantomVerifier:
    """Phantom verifier that always passes."""

    async def verify(self, work_product_uri: str, expected_hash: str) -> tuple[bool, str]:
        return True, "phantom-proof-placeholder"


# ---------------------------------------------------------------------------
# Marketplace Service
# ---------------------------------------------------------------------------


@dataclass
class MarketplaceService:
    """Core marketplace operations."""

    bounty_store: BountyStore
    escrow_store: EscrowStore
    delivery_store: DeliveryStore
    reputation_store: ReputationStore
    strike_store: StrikeStore
    escrow_ledger: EscrowLedger
    bench_resolver: BenchScoreResolver
    capability_resolver: CapabilityResolver
    lightning: LightningClient
    phantom: PhantomVerifier
    org_id: str = "default"
    team_id: str = "default"

    # -----------------------------------------------------------------------
    # Bounty lifecycle
    # -----------------------------------------------------------------------

    async def list_bounty(
        self,
        *,
        customer_id: str,
        customer_lightning_key: str,
        title: str,
        description: str,
        bounty_type: BountyType,
        price_sats: int,
        required_capabilities: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Bounty:
        """Customer lists a new bounty."""
        bounty = Bounty(
            customer_id=customer_id,
            customer_lightning_key=customer_lightning_key,
            title=title,
            description=description,
            bounty_type=bounty_type,
            price_sats=price_sats,
            required_capabilities=required_capabilities or [],
            metadata=metadata or {},
        )
        await self.bounty_store.create(bounty)
        logger.info("Bounty listed: %s by %s for %d sats", bounty.id, customer_id, price_sats)
        return bounty

    async def get_bounty(self, bounty_id: str) -> Bounty | None:
        return await self.bounty_store.get(bounty_id)

    async def list_open_bounties(self, bounty_type: BountyType | None = None) -> list[Bounty]:
        return await self.bounty_store.list_open(bounty_type)

    async def accept_bounty(
        self,
        bounty_id: str,
        maistro_lightning_key: str,
        maistro_capabilities: list[str] | None = None,
    ) -> tuple[Bounty, EscrowAgreement]:
        """Maistro accepts a bounty. Checks cap, creates escrow, locks sats."""
        bounty = await self.bounty_store.get(bounty_id)
        if not bounty:
            raise ValueError(f"Bounty {bounty_id} not found")
        if bounty.status != BountyStatus.OPEN:
            raise ValueError(f"Bounty {bounty_id} is not open (status: {bounty.status})")

        # Resolve capabilities if not provided
        if maistro_capabilities is None:
            maistro_capabilities = await self.capability_resolver.get_capabilities(
                maistro_lightning_key
            )

        # Check cap: maistro must have ALL required capabilities
        if not bounty.can_accept(maistro_capabilities):
            missing = [c for c in bounty.required_capabilities if c not in maistro_capabilities]
            raise ValueError(f"Maistro lacks required capabilities: {missing}")

        # Create escrow agreement
        escrow = EscrowAgreement(
            bounty_id=bounty.id,
            customer_id=bounty.customer_id,
            customer_lightning_key=bounty.customer_lightning_key,
            maistro_id=maistro_lightning_key,
            maistro_lightning_key=maistro_lightning_key,
            amount_sats=bounty.price_sats,
        )

        # Lock sats from customer (HTLC or similar)
        preimage_hash = hashlib.sha256(f"{escrow.id}{bounty.id}".encode()).hexdigest()[:32]
        await self.lightning.lock_sats(
            from_key=bounty.customer_lightning_key,
            to_key=maistro_lightning_key,
            amount_sats=bounty.price_sats,
            preimage_hash=preimage_hash,
        )

        # Fund the escrow
        escrow = escrow.fund()
        await self.escrow_store.create(escrow)

        # Update bounty with acceptance and escrow link
        bounty = (
            bounty.accept(maistro_lightning_key)
            .with_escrow(escrow.id)
            .with_status(BountyStatus.IN_PROGRESS)
        )
        await self.bounty_store.update(bounty)

        # Bill the escrow ledger for the escrow creation (idempotent on escrow id)
        await self.escrow_ledger.charge_usage(
            charge_key=escrow.id,
            request_id=f"escrow-create-{escrow.id}",
            org_id=self.org_id,
            team_id=self.team_id,
            user_id=bounty.customer_id,
            model_used="marketplace",
            provider="lightning",
            input_tokens=0,
            output_tokens=0,
        )

        logger.info(
            "Bounty %s accepted by %s, escrow %s funded",
            bounty_id,
            maistro_lightning_key,
            escrow.id,
        )
        return bounty, escrow

    # -----------------------------------------------------------------------
    # Delivery and attestation
    # -----------------------------------------------------------------------

    async def submit_delivery(
        self,
        escrow_agreement_id: str,
        maistro_lightning_key: str,
        work_product_uri: str,
        work_product_hash: str | None = None,
    ) -> DeliveryAttestation:
        """Maistro submits delivery for verification."""
        escrow = await self.escrow_store.get(escrow_agreement_id)
        if not escrow:
            raise ValueError(f"Escrow agreement {escrow_agreement_id} not found")
        if escrow.maistro_lightning_key != maistro_lightning_key:
            raise ValueError("Only the accepting maistro can submit delivery")
        if escrow.status != EscrowStatus.FUNDED:
            raise ValueError(f"Escrow is not funded (status: {escrow.status})")

        # Compute hash if not provided
        if work_product_hash is None:
            work_product_hash = hashlib.sha256(work_product_uri.encode()).hexdigest()

        # Verify with Phantom
        phantom_passed, phantom_proof = await self.phantom.verify(
            work_product_uri, work_product_hash
        )

        attestation = DeliveryAttestation(
            escrow_agreement_id=escrow_agreement_id,
            maistro_id=maistro_lightning_key,
            work_product_hash=work_product_hash,
            work_product_uri=work_product_uri,
            phantom_proof=phantom_proof if phantom_passed else None,
        )

        await self.delivery_store.create(attestation)

        # Update bounty status
        bounty = await self.bounty_store.get(escrow.bounty_id)
        if bounty:
            bounty = bounty.with_status(BountyStatus.DELIVERED)
            await self.bounty_store.update(bounty)

        logger.info(
            "Delivery submitted for escrow %s by %s, phantom_passed=%s",
            escrow_agreement_id,
            maistro_lightning_key,
            phantom_passed,
        )
        return attestation

    async def verify_delivery(
        self,
        attestation_id: str,
        verifier_lightning_key: str,
        is_valid: bool,
        notes: str = "",
    ) -> tuple[DeliveryAttestation, EscrowAgreement]:
        """Customer (or independent verifier) verifies delivery.

        If valid: releases escrow to maistro, updates reputation.
        If invalid: refunds escrow to customer, records strike.
        """
        attestation = await self.delivery_store.get(attestation_id)
        if not attestation:
            raise ValueError(f"Attestation {attestation_id} not found")

        escrow = await self.escrow_store.get(attestation.escrow_agreement_id)
        if not escrow:
            raise ValueError(f"Escrow {attestation.escrow_agreement_id} not found")

        if is_valid:
            # Verify Phantom proof if present
            if attestation.phantom_proof:
                phantom_passed, _ = await self.phantom.verify(
                    attestation.work_product_uri, attestation.work_product_hash
                )
                if not phantom_passed:
                    raise ValueError("Phantom verification failed")

            # Release sats to maistro
            payment_hash = f"payment_hash_{hashlib.sha256(f'{escrow.id}{escrow.bounty_id}'.encode()).hexdigest()[:32]}"
            await self.lightning.release_sats(payment_hash, "preimage-placeholder")

            # Update escrow and attestation
            escrow = escrow.release()
            attestation = attestation.verify(verifier_lightning_key, notes)

            # Update bounty status
            bounty = await self.bounty_store.get(escrow.bounty_id)
            if bounty:
                bounty = bounty.with_status(BountyStatus.ACCEPTED_DELIVERY).with_status(
                    BountyStatus.SETTLED
                )
                await self.bounty_store.update(bounty)

            # Update maistro reputation
            await self._update_reputation_on_completion(
                escrow.maistro_lightning_key, escrow.amount_sats
            )

        else:
            # Refund sats to customer
            payment_hash = f"payment_hash_{hashlib.sha256(f'{escrow.id}{escrow.bounty_id}'.encode()).hexdigest()[:32]}"
            await self.lightning.refund_sats(payment_hash)

            # Update escrow and attestation
            escrow = escrow.refund()
            attestation = attestation.reject(verifier_lightning_key, notes)

            # Update bounty status
            bounty = await self.bounty_store.get(escrow.bounty_id)
            if bounty:
                bounty = bounty.with_status(BountyStatus.REJECTED_DELIVERY)
                await self.bounty_store.update(bounty)

            # Record strike on payment graph
            strike = StrikeRecord(
                maistro_lightning_key=escrow.maistro_lightning_key,
                customer_lightning_key=escrow.customer_lightning_key,
                bounty_id=escrow.bounty_id,
                escrow_agreement_id=escrow.id,
                reason=notes or "Delivery rejected by customer",
            )
            await self.strike_store.create(strike)

            # Update maistro reputation
            await self._update_reputation_on_rejection(escrow.maistro_lightning_key)

        await self.escrow_store.update(escrow)
        await self.delivery_store.update(attestation)

        logger.info(
            "Delivery %s verified: valid=%s, escrow=%s", attestation_id, is_valid, escrow.status
        )
        return attestation, escrow

    async def _update_reputation_on_completion(self, maistro_key: str, sats: int) -> None:
        record = await self.reputation_store.get(maistro_key)
        if record is None:
            record = ReputationRecord(lightning_key=maistro_key)
        record = record.record_completion(sats)

        # Also resolve bench score if not set
        if record.bench_score is None:
            bench_score = await self.bench_resolver.resolve(maistro_key)
            if bench_score is not None:
                record = record.with_bench_score(bench_score)

        await self.reputation_store.upsert(record)

    async def _update_reputation_on_rejection(self, maistro_key: str) -> None:
        record = await self.reputation_store.get(maistro_key)
        if record is None:
            record = ReputationRecord(lightning_key=maistro_key)
        record = record.record_rejection()
        await self.reputation_store.upsert(record)

    # -----------------------------------------------------------------------
    # Reputation queries
    # -----------------------------------------------------------------------

    async def get_reputation(self, lightning_key: str) -> ReputationRecord | None:
        """Get a maistro's reputation record by Lightning key."""
        return await self.reputation_store.get(lightning_key)

    async def get_bench_score(self, lightning_key: str) -> float | None:
        """Get a maistro's bench score (resolvable from Lightning key)."""
        record = await self.reputation_store.get(lightning_key)
        if record and record.bench_score is not None:
            return record.bench_score
        return await self.bench_resolver.resolve(lightning_key)

    # -----------------------------------------------------------------------
    # Dispute resolution (v1: minimal - just refund + strike)
    # -----------------------------------------------------------------------

    async def dispute_delivery(
        self,
        attestation_id: str,
        customer_lightning_key: str,
        reason: str,
    ) -> tuple[DeliveryAttestation, EscrowAgreement, StrikeRecord]:
        """Customer disputes a delivery. In v1, this refunds escrow and records a strike.

        No arbitration in v1 - the customer's rejection is final.
        """
        attestation = await self.delivery_store.get(attestation_id)
        if not attestation:
            raise ValueError(f"Attestation {attestation_id} not found")

        escrow = await self.escrow_store.get(attestation.escrow_agreement_id)
        if not escrow:
            raise ValueError(f"Escrow {attestation.escrow_agreement_id} not found")

        if escrow.customer_lightning_key != customer_lightning_key:
            raise ValueError("Only the customer can dispute")

        # Refund sats
        payment_hash = f"payment_hash_{hashlib.sha256(f'{escrow.id}{escrow.bounty_id}'.encode()).hexdigest()[:32]}"
        await self.lightning.refund_sats(payment_hash)

        # Update escrow
        escrow = escrow.refund()  # Using refund for dispute resolution in v1
        await self.escrow_store.update(escrow)

        # Update attestation
        attestation = attestation.reject(customer_lightning_key, f"Disputed: {reason}")
        await self.delivery_store.update(attestation)

        # Record strike
        strike = StrikeRecord(
            maistro_lightning_key=escrow.maistro_lightning_key,
            customer_lightning_key=customer_lightning_key,
            bounty_id=escrow.bounty_id,
            escrow_agreement_id=escrow.id,
            reason=reason,
        )
        await self.strike_store.create(strike)

        # Update reputation
        await self._update_reputation_on_rejection(escrow.maistro_lightning_key)

        # Update bounty
        bounty = await self.bounty_store.get(escrow.bounty_id)
        if bounty:
            bounty = bounty.with_status(BountyStatus.DISPUTED)
            await self.bounty_store.update(bounty)

        logger.info(
            "Delivery %s disputed by %s: %s", attestation_id, customer_lightning_key, reason
        )
        return attestation, escrow, strike


# ---------------------------------------------------------------------------
# Factory for creating a fully wired service (for testing and production)
# ---------------------------------------------------------------------------


def create_marketplace_service(
    *,
    bounty_store: BountyStore | None = None,
    escrow_store: EscrowStore | None = None,
    delivery_store: DeliveryStore | None = None,
    reputation_store: ReputationStore | None = None,
    strike_store: StrikeStore | None = None,
    escrow_ledger: EscrowLedger | None = None,
    bench_resolver: BenchScoreResolver | None = None,
    capability_resolver: CapabilityResolver | None = None,
    lightning: LightningClient | None = None,
    phantom: PhantomVerifier | None = None,
    org_id: str = "default",
    team_id: str = "default",
) -> MarketplaceService:
    """Create a marketplace service with sensible defaults."""
    return MarketplaceService(
        bounty_store=bounty_store or InMemoryBountyStore(),
        escrow_store=escrow_store or InMemoryEscrowStore(),
        delivery_store=delivery_store or InMemoryDeliveryStore(),
        reputation_store=reputation_store or InMemoryReputationStore(),
        strike_store=strike_store or InMemoryStrikeStore(),
        escrow_ledger=escrow_ledger or MemoryEscrowLedger(),
        bench_resolver=bench_resolver or NoopBenchScoreResolver(),
        capability_resolver=capability_resolver or NoopCapabilityResolver(),
        lightning=lightning or NoopLightningClient(),
        phantom=phantom or NoopPhantomVerifier(),
        org_id=org_id,
        team_id=team_id,
    )
