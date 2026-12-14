"""Marketplace service: bounties, escrow, delivery attestation, reputation (#2892).

Placement (ADR-120826-2711). This module owns canonical identity and evidence for the
paid-work marketplace and **declares** the money and verification seams; it ships no
money adapter. ``LightningClient`` (lock / release / refund / transfer / balance read)
and ``ConsolidationFeePolicy`` are ``Protocol`` seams whose adapters belong to the one
commercial ledger. The service records what those adapters report (receipts, balances
read back after settlement) as evidence on the escrow agreement. The in-memory stores
here hold identity and evidence only — bounty listings, agreement records, attestations,
reputation aggregates, strikes — never a balance.

The governing rule (owner, 2026-12-14): a customer buys *labor*, not *authority*. The
maistro acts under its **user's** ``cap`` for the whole job; the cap is resolved from the
user's delegation (``CapabilityResolver``) and cannot be supplied by the accepting caller,
so work outside the maistro's cap cannot be accepted whatever the price. Earnings are
free inbound — the job's gross is the maistro's, whole — and the user's balance is a
superset of its maistros'; the only fee is the mild consolidation tier when a job's net
moves up to the user (``settle_to_user``), with the tier supplied by the fee-policy seam.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

from maistro.marketplace.models import (
    Bounty,
    BountyStatus,
    BountyType,
    ConsolidationRecord,
    DeliveryAttestation,
    EscrowAgreement,
    EscrowStatus,
    ReputationRecord,
    SettlementRecord,
    StrikeRecord,
)

logger = logging.getLogger("maistro.marketplace.service")


class MarketplaceError(ValueError):
    """Base class for marketplace refusals."""


class CapabilityDeniedError(MarketplaceError):
    """The maistro's user has not delegated the capabilities the bounty requires."""


class NotAuthorizedError(MarketplaceError):
    """The caller is not the party allowed to take this action."""


class EscrowStateError(MarketplaceError):
    """The escrow or attestation is not in a state where this action is legal."""


class PhantomFailedError(MarketplaceError):
    """The Phantom check did not pass; a delivery without it cannot be released."""


# ---------------------------------------------------------------------------
# Evidence stores (identity + evidence; no money state — see module docstring)
# ---------------------------------------------------------------------------


@runtime_checkable
class BountyStore(Protocol):
    async def create(self, bounty: Bounty) -> Bounty: ...
    async def get(self, bounty_id: str) -> Bounty | None: ...
    async def update(self, bounty: Bounty) -> Bounty: ...
    async def list_open(self, bounty_type: BountyType | None = None) -> list[Bounty]: ...
    async def list_by_customer(self, customer_id: str) -> list[Bounty]: ...
    async def list_by_maistro(self, maistro_id: str) -> list[Bounty]: ...


@runtime_checkable
class EscrowStore(Protocol):
    async def create(self, agreement: EscrowAgreement) -> EscrowAgreement: ...
    async def get(self, agreement_id: str) -> EscrowAgreement | None: ...
    async def get_by_bounty(self, bounty_id: str) -> EscrowAgreement | None: ...
    async def update(self, agreement: EscrowAgreement) -> EscrowAgreement: ...


@runtime_checkable
class DeliveryStore(Protocol):
    async def create(self, attestation: DeliveryAttestation) -> DeliveryAttestation: ...
    async def get(self, attestation_id: str) -> DeliveryAttestation | None: ...
    async def get_by_escrow(self, escrow_id: str) -> list[DeliveryAttestation]: ...
    async def update(self, attestation: DeliveryAttestation) -> DeliveryAttestation: ...


@runtime_checkable
class ReputationStore(Protocol):
    async def get(self, lightning_key: str) -> ReputationRecord | None: ...
    async def upsert(self, record: ReputationRecord) -> ReputationRecord: ...


@runtime_checkable
class StrikeStore(Protocol):
    async def create(self, strike: StrikeRecord) -> StrikeRecord: ...
    async def get_by_maistro(self, maistro_key: str) -> list[StrikeRecord]: ...
    async def count_by_maistro(self, maistro_key: str) -> int: ...


# ---------------------------------------------------------------------------
# Commercial and verification seams — adapters live with the one commercial ledger
# ---------------------------------------------------------------------------


@runtime_checkable
class LightningClient(Protocol):
    """Money movement for escrow. Every call returns the adapter's receipt (evidence out)."""

    async def lock_sats(
        self, from_key: str, to_key: str, amount_sats: int, payment_hash: str
    ) -> str:
        """Lock ``amount_sats`` under ``payment_hash`` (HTLC-shaped). Returns the lock receipt."""
        ...

    async def release_sats(self, payment_hash: str, preimage: str) -> str:
        """Release the lock on a valid preimage to the maistro. Returns the release receipt."""
        ...

    async def refund_sats(self, payment_hash: str) -> str:
        """Return the locked sats to the customer. Returns the refund receipt."""
        ...

    async def transfer_sats(
        self, from_key: str, to_key: str, gross_sats: int, fee_sats: int
    ) -> str:
        """Move ``gross_sats`` from a maistro to its user, routing ``fee_sats`` to the fee wallet.

        Returns the transfer receipt.
        """
        ...

    async def get_balance(self, wallet_key: str) -> int:
        """The adapter's reported balance for a maistro node or a user wallet."""
        ...


@runtime_checkable
class ConsolidationFeePolicy(Protocol):
    """The consolidation tier for earnings moving up from a maistro to its user (#2893)."""

    def consolidation_fee_sats(self, gross_sats: int) -> int: ...


@runtime_checkable
class CapabilityResolver(Protocol):
    """Resolves the capabilities a user has delegated to a maistro — the maistro's ``cap``."""

    async def get_capabilities(
        self, maistro_lightning_key: str, owner_user_id: str
    ) -> list[str]: ...


@runtime_checkable
class BenchScoreResolver(Protocol):
    """Resolves a maistro's AgentManagerBench cost-per-solve from its Lightning key."""

    async def resolve(self, lightning_key: str) -> float | None: ...


@runtime_checkable
class PhantomVerifier(Protocol):
    """Verifies the Phantom test for a delivered work product."""

    async def verify(self, work_product_uri: str, expected_hash: str) -> tuple[bool, str]:
        """Returns ``(passed, proof_string)``."""
        ...


# ---------------------------------------------------------------------------
# In-memory evidence stores and deny-by-default seam defaults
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


class DenyAllCapabilityResolver:
    """No delegation is known, so no maistro has any cap: every acceptance is refused."""

    async def get_capabilities(self, maistro_lightning_key: str, owner_user_id: str) -> list[str]:
        return []


class UnknownBenchScoreResolver:
    """No bench registry is wired; scores resolve to unknown rather than a guessed value."""

    async def resolve(self, lightning_key: str) -> float | None:
        return None


# ---------------------------------------------------------------------------
# Marketplace Service
# ---------------------------------------------------------------------------


def _payment_hash(preimage: str) -> str:
    return hashlib.sha256(preimage.encode()).hexdigest()


def _work_product_hash(work_product_uri: str) -> str:
    return hashlib.sha256(work_product_uri.encode()).hexdigest()


@dataclass
class MarketplaceService:
    """Core marketplace operations. Money and verification adapters are injected, never defaulted."""

    lightning: LightningClient
    phantom: PhantomVerifier
    fee_policy: ConsolidationFeePolicy
    bounty_store: BountyStore
    escrow_store: EscrowStore
    delivery_store: DeliveryStore
    reputation_store: ReputationStore
    strike_store: StrikeStore
    bench_resolver: BenchScoreResolver
    capability_resolver: CapabilityResolver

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
        if price_sats < 0:
            raise MarketplaceError("price_sats must be non-negative")
        bounty = Bounty(
            customer_id=customer_id,
            customer_lightning_key=customer_lightning_key,
            title=title,
            description=description,
            bounty_type=bounty_type,
            price_sats=price_sats,
            required_capabilities=list(required_capabilities or []),
            metadata=dict(metadata or {}),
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
        maistro_owner_user_id: str,
    ) -> tuple[Bounty, EscrowAgreement]:
        """Maistro accepts a bounty under its user's cap. Checks cap, locks sats, funds escrow.

        The cap comes only from ``CapabilityResolver`` for ``(maistro, owner)`` — the
        user's delegation. There is deliberately no parameter through which the accepting
        maistro could assert capabilities of its own.
        """
        bounty = await self.bounty_store.get(bounty_id)
        if not bounty:
            raise MarketplaceError(f"Bounty {bounty_id} not found")
        if bounty.status != BountyStatus.OPEN:
            raise EscrowStateError(f"Bounty {bounty_id} is not open (status: {bounty.status})")

        delegated = await self.capability_resolver.get_capabilities(
            maistro_lightning_key, maistro_owner_user_id
        )
        if missing := bounty.missing_capabilities(delegated):
            raise CapabilityDeniedError(f"Maistro lacks required capabilities: {missing}")

        preimage = f"preimage-{uuid4().hex}"
        escrow = EscrowAgreement(
            bounty_id=bounty.id,
            customer_id=bounty.customer_id,
            customer_lightning_key=bounty.customer_lightning_key,
            maistro_lightning_key=maistro_lightning_key,
            maistro_owner_user_id=maistro_owner_user_id,
            amount_sats=bounty.price_sats,
            payment_hash=_payment_hash(preimage),
            preimage=preimage,
        )
        lock_receipt = await self.lightning.lock_sats(
            bounty.customer_lightning_key,
            maistro_lightning_key,
            escrow.amount_sats,
            escrow.payment_hash,
        )
        escrow = escrow.fund(lock_receipt)
        await self.escrow_store.create(escrow)

        bounty = bounty.accept(maistro_lightning_key, maistro_owner_user_id)
        bounty = bounty.with_escrow(escrow.id).with_status(BountyStatus.IN_PROGRESS)
        await self.bounty_store.update(bounty)

        logger.info(
            "Bounty %s accepted by %s under %s's cap, escrow %s funded",
            bounty_id,
            maistro_lightning_key,
            maistro_owner_user_id,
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
        escrow = await self._escrow(escrow_agreement_id)
        if escrow.maistro_lightning_key != maistro_lightning_key:
            raise NotAuthorizedError("Only the accepting maistro can submit delivery")
        if escrow.status != EscrowStatus.FUNDED:
            raise EscrowStateError(f"Escrow is not funded (status: {escrow.status})")

        work_hash = work_product_hash or _work_product_hash(work_product_uri)
        phantom_passed, phantom_proof = await self.phantom.verify(work_product_uri, work_hash)
        attestation = DeliveryAttestation(
            escrow_agreement_id=escrow_agreement_id,
            maistro_id=maistro_lightning_key,
            work_product_hash=work_hash,
            work_product_uri=work_product_uri,
            phantom_proof=phantom_proof if phantom_passed else None,
        )
        await self.delivery_store.create(attestation)

        if bounty := await self.bounty_store.get(escrow.bounty_id):
            await self.bounty_store.update(bounty.with_status(BountyStatus.DELIVERED))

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
        """The customer attests a delivery. Valid → escrow released to the maistro; invalid → refunded.

        Only the escrow's customer may attest (the customer checks the work product hash and
        Phantom proof independently; the maistro's conductor is not trusted). A valid attestation
        fails closed on the Phantom check and releases once — "first valid + Phantom-passing
        wins". An invalid one returns the escrow and records a strike on the payment graph.
        """
        attestation = await self._attestation(attestation_id)
        escrow = await self._escrow(attestation.escrow_agreement_id)
        self._require_customer(escrow, verifier_lightning_key)
        self._require_open(escrow, attestation)

        if is_valid:
            escrow, attestation = await self._release(
                escrow, attestation, verifier_lightning_key, notes
            )
        else:
            escrow, attestation = await self._reject(
                escrow, attestation, verifier_lightning_key, notes
            )

        await self.escrow_store.update(escrow)
        await self.delivery_store.update(attestation)
        await self._set_bounty_status(
            escrow.bounty_id, BountyStatus.SETTLED if is_valid else BountyStatus.REJECTED_DELIVERY
        )
        logger.info(
            "Delivery %s attested by %s: valid=%s", attestation_id, verifier_lightning_key, is_valid
        )
        return attestation, escrow

    async def _release(
        self,
        escrow: EscrowAgreement,
        attestation: DeliveryAttestation,
        customer_key: str,
        notes: str,
    ) -> tuple[EscrowAgreement, DeliveryAttestation]:
        passed, _ = await self.phantom.verify(
            attestation.work_product_uri, attestation.work_product_hash
        )
        if not passed or attestation.phantom_proof is None:
            raise PhantomFailedError("Phantom verification failed; delivery cannot be released")
        receipt = await self.lightning.release_sats(escrow.payment_hash, escrow.preimage)
        settlement = SettlementRecord(
            escrow_agreement_id=escrow.id,
            bounty_id=escrow.bounty_id,
            maistro_lightning_key=escrow.maistro_lightning_key,
            maistro_owner_user_id=escrow.maistro_owner_user_id,
            gross_sats=escrow.amount_sats,
            inbound_fee_sats=0,
            release_receipt=receipt,
            maistro_balance_after_sats=await self.lightning.get_balance(
                escrow.maistro_lightning_key
            ),
            owner_balance_after_sats=await self.lightning.get_balance(escrow.maistro_owner_user_id),
        )
        await self._record_completion(escrow.maistro_lightning_key, escrow.amount_sats)
        return escrow.release(settlement), attestation.verify(customer_key, notes)

    async def _reject(
        self,
        escrow: EscrowAgreement,
        attestation: DeliveryAttestation,
        customer_key: str,
        reason: str,
    ) -> tuple[EscrowAgreement, DeliveryAttestation]:
        await self.lightning.refund_sats(escrow.payment_hash)
        await self._record_strike(escrow, reason or "Delivery rejected by customer")
        return escrow.refund(), attestation.reject(customer_key, reason)

    async def dispute_delivery(
        self,
        attestation_id: str,
        customer_lightning_key: str,
        reason: str,
    ) -> tuple[DeliveryAttestation, EscrowAgreement, StrikeRecord]:
        """Customer disputes a delivery. v1 has no arbitration: escrow returns, strike recorded."""
        attestation = await self._attestation(attestation_id)
        escrow = await self._escrow(attestation.escrow_agreement_id)
        self._require_customer(escrow, customer_lightning_key)
        self._require_open(escrow, attestation)

        await self.lightning.refund_sats(escrow.payment_hash)
        strike = await self._record_strike(escrow, reason)
        escrow = escrow.refund(disputed=True)
        attestation = attestation.reject(customer_lightning_key, f"Disputed: {reason}")
        await self.escrow_store.update(escrow)
        await self.delivery_store.update(attestation)
        await self._set_bounty_status(escrow.bounty_id, BountyStatus.DISPUTED)
        logger.info(
            "Delivery %s disputed by %s: %s", attestation_id, customer_lightning_key, reason
        )
        return attestation, escrow, strike

    # -----------------------------------------------------------------------
    # Settlement up to the user (the only fee-bearing step)
    # -----------------------------------------------------------------------

    async def settle_to_user(self, escrow_agreement_id: str) -> EscrowAgreement:
        """Move one released job's net earnings up from the maistro to its user, per job.

        Inbound was free, so ``gross`` is the released net; the consolidation tier from the
        fee-policy seam is the only fee. The adapter debits the gross from the maistro,
        credits ``gross - fee`` to the user and routes the fee to the fee wallet. Once per job.
        """
        escrow = await self._escrow(escrow_agreement_id)
        if escrow.status != EscrowStatus.RELEASED or escrow.settlement is None:
            raise EscrowStateError(
                f"Escrow {escrow_agreement_id} has no released settlement to consolidate"
            )
        if escrow.consolidation is not None:
            raise EscrowStateError(f"Escrow {escrow_agreement_id} already consolidated to its user")

        gross = escrow.settlement.net_to_maistro_sats
        fee = self.fee_policy.consolidation_fee_sats(gross)
        if not 0 <= fee <= gross:
            raise MarketplaceError(
                f"Consolidation fee {fee} outside [0, {gross}]; refusing to settle"
            )
        receipt = await self.lightning.transfer_sats(
            escrow.maistro_lightning_key, escrow.maistro_owner_user_id, gross, fee
        )
        consolidation = ConsolidationRecord(
            escrow_agreement_id=escrow.id,
            maistro_lightning_key=escrow.maistro_lightning_key,
            maistro_owner_user_id=escrow.maistro_owner_user_id,
            gross_sats=gross,
            fee_sats=fee,
            transfer_receipt=receipt,
            maistro_balance_after_sats=await self.lightning.get_balance(
                escrow.maistro_lightning_key
            ),
            owner_balance_after_sats=await self.lightning.get_balance(escrow.maistro_owner_user_id),
        )
        escrow = escrow._replace(consolidation=consolidation)
        await self.escrow_store.update(escrow)
        logger.info(
            "Escrow %s consolidated to user %s: fee %d sats",
            escrow.id,
            escrow.maistro_owner_user_id,
            fee,
        )
        return escrow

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
    # Guards and evidence writers
    # -----------------------------------------------------------------------

    async def _escrow(self, escrow_agreement_id: str) -> EscrowAgreement:
        escrow = await self.escrow_store.get(escrow_agreement_id)
        if escrow is None:
            raise MarketplaceError(f"Escrow agreement {escrow_agreement_id} not found")
        return escrow

    async def _attestation(self, attestation_id: str) -> DeliveryAttestation:
        attestation = await self.delivery_store.get(attestation_id)
        if attestation is None:
            raise MarketplaceError(f"Attestation {attestation_id} not found")
        return attestation

    @staticmethod
    def _require_customer(escrow: EscrowAgreement, caller_key: str) -> None:
        if escrow.customer_lightning_key != caller_key:
            raise NotAuthorizedError("Only the customer can attest delivery")

    @staticmethod
    def _require_open(escrow: EscrowAgreement, attestation: DeliveryAttestation) -> None:
        if escrow.status != EscrowStatus.FUNDED:
            raise EscrowStateError(f"Escrow is not funded (status: {escrow.status})")
        if attestation.is_decided:
            raise EscrowStateError(f"Attestation {attestation.id} was already decided")

    async def _set_bounty_status(self, bounty_id: str, status: BountyStatus) -> None:
        if bounty := await self.bounty_store.get(bounty_id):
            await self.bounty_store.update(bounty.with_status(status))

    async def _record_completion(self, maistro_key: str, sats: int) -> None:
        record = await self.reputation_store.get(maistro_key) or ReputationRecord(
            lightning_key=maistro_key
        )
        record = record.record_completion(sats)
        if (
            record.bench_score is None
            and (score := await self.bench_resolver.resolve(maistro_key)) is not None
        ):
            record = record.with_bench_score(score)
        await self.reputation_store.upsert(record)

    async def _record_strike(self, escrow: EscrowAgreement, reason: str) -> StrikeRecord:
        strike = StrikeRecord(
            maistro_lightning_key=escrow.maistro_lightning_key,
            customer_lightning_key=escrow.customer_lightning_key,
            bounty_id=escrow.bounty_id,
            escrow_agreement_id=escrow.id,
            reason=reason,
        )
        await self.strike_store.create(strike)
        record = await self.reputation_store.get(escrow.maistro_lightning_key) or ReputationRecord(
            lightning_key=escrow.maistro_lightning_key
        )
        await self.reputation_store.upsert(record.record_rejection())
        return strike


# ---------------------------------------------------------------------------
# Factory: evidence stores default in-memory; money/verification adapters must be supplied
# ---------------------------------------------------------------------------


def create_marketplace_service(
    *,
    lightning: LightningClient,
    phantom: PhantomVerifier,
    fee_policy: ConsolidationFeePolicy,
    capability_resolver: CapabilityResolver | None = None,
    bench_resolver: BenchScoreResolver | None = None,
    bounty_store: BountyStore | None = None,
    escrow_store: EscrowStore | None = None,
    delivery_store: DeliveryStore | None = None,
    reputation_store: ReputationStore | None = None,
    strike_store: StrikeStore | None = None,
) -> MarketplaceService:
    """Create a marketplace service.

    ``lightning``, ``phantom`` and ``fee_policy`` are required on purpose: the engine ships
    no money adapter and no always-pass verifier, and it does not guess a fee tier. Without a
    capability resolver every acceptance is refused (deny by default).
    """
    return MarketplaceService(
        lightning=lightning,
        phantom=phantom,
        fee_policy=fee_policy,
        bounty_store=bounty_store or InMemoryBountyStore(),
        escrow_store=escrow_store or InMemoryEscrowStore(),
        delivery_store=delivery_store or InMemoryDeliveryStore(),
        reputation_store=reputation_store or InMemoryReputationStore(),
        strike_store=strike_store or InMemoryStrikeStore(),
        bench_resolver=bench_resolver or UnknownBenchScoreResolver(),
        capability_resolver=capability_resolver or DenyAllCapabilityResolver(),
    )
