"""Data models for the paid-work marketplace."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4


class BountyType(StrEnum):
    """Types of bounties per ADR-027 primitives."""

    SKILL_BOUNTY = "skill_bounty"
    TIP_JAR = "tip_jar"
    PAY_PER_QUERY = "pay_per_query"
    FEDERATED_RED_TEAM = "federated_red_team"


class BountyStatus(StrEnum):
    """Lifecycle states of a bounty."""

    OPEN = "open"
    ACCEPTED = "accepted"
    IN_PROGRESS = "in_progress"
    DELIVERED = "delivered"
    ACCEPTED_DELIVERY = "accepted_delivery"
    REJECTED_DELIVERY = "rejected_delivery"
    DISPUTED = "disputed"
    SETTLED = "settled"
    CANCELLED = "cancelled"


class EscrowStatus(StrEnum):
    """States of an escrow agreement."""

    PENDING = "pending"  # Customer has locked sats, waiting for maistro acceptance
    FUNDED = "funded"  # Sats locked, maistro accepted, work can begin
    RELEASED = "released"  # Delivery attested, sats released to maistro
    REFUNDED = "refunded"  # Delivery rejected, sats returned to customer
    DISPUTED = "disputed"  # In dispute resolution


@dataclass(frozen=True)
class Bounty:
    """A work listing that a customer posts and a maistro can accept.

    The bounty defines what work is needed, the price in sats, and the
    capability requirements (cap) that a maistro must satisfy to accept.
    """

    id: str = field(default_factory=lambda: f"bounty-{uuid4().hex[:12]}")
    customer_id: str = ""  # Customer's identity (Lightning node ID or DID)
    customer_lightning_key: str = ""  # Customer's Lightning public key for payments
    title: str = ""
    description: str = ""
    bounty_type: BountyType = BountyType.SKILL_BOUNTY
    price_sats: int = 0  # Gross price in satoshis
    required_capabilities: list[str] = field(
        default_factory=list
    )  # Capability slots the maistro must have
    status: BountyStatus = BountyStatus.OPEN
    accepted_by: str | None = None  # Maistro's Lightning node ID
    accepted_at: datetime | None = None
    escrow_agreement_id: str | None = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
    metadata: dict[str, Any] = field(default_factory=dict)

    def can_accept(self, maistro_capabilities: list[str]) -> bool:
        """Check if a maistro with the given capabilities can accept this bounty.

        A maistro must have ALL required capabilities to accept.
        """
        return all(cap in maistro_capabilities for cap in self.required_capabilities)

    def accept(self, maistro_lightning_key: str) -> Bounty:
        """Return a new bounty with acceptance recorded."""
        return Bounty(
            id=self.id,
            customer_id=self.customer_id,
            customer_lightning_key=self.customer_lightning_key,
            title=self.title,
            description=self.description,
            bounty_type=self.bounty_type,
            price_sats=self.price_sats,
            required_capabilities=self.required_capabilities,
            status=BountyStatus.ACCEPTED,
            accepted_by=maistro_lightning_key,
            accepted_at=datetime.utcnow(),
            escrow_agreement_id=self.escrow_agreement_id,
            created_at=self.created_at,
            updated_at=datetime.utcnow(),
            metadata=self.metadata,
        )

    def with_escrow(self, escrow_id: str) -> Bounty:
        """Return a new bounty with escrow agreement linked."""
        return Bounty(
            id=self.id,
            customer_id=self.customer_id,
            customer_lightning_key=self.customer_lightning_key,
            title=self.title,
            description=self.description,
            bounty_type=self.bounty_type,
            price_sats=self.price_sats,
            required_capabilities=self.required_capabilities,
            status=self.status,
            accepted_by=self.accepted_by,
            accepted_at=self.accepted_at,
            escrow_agreement_id=escrow_id,
            created_at=self.created_at,
            updated_at=datetime.utcnow(),
            metadata=self.metadata,
        )

    def with_status(self, status: BountyStatus) -> Bounty:
        """Return a new bounty with updated status."""
        return Bounty(
            id=self.id,
            customer_id=self.customer_id,
            customer_lightning_key=self.customer_lightning_key,
            title=self.title,
            description=self.description,
            bounty_type=self.bounty_type,
            price_sats=self.price_sats,
            required_capabilities=self.required_capabilities,
            status=status,
            accepted_by=self.accepted_by,
            accepted_at=self.accepted_at,
            escrow_agreement_id=self.escrow_agreement_id,
            created_at=self.created_at,
            updated_at=datetime.utcnow(),
            metadata=self.metadata,
        )


@dataclass(frozen=True)
class EscrowAgreement:
    """The canonical agreement between customer and maistro for a bounty.

    This is the billable unit for the escrow ledger. The escrow agreement
    id is the charge_key for idempotent billing.
    """

    id: str = field(default_factory=lambda: f"escrow-{uuid4().hex[:12]}")
    bounty_id: str = ""
    customer_id: str = ""
    customer_lightning_key: str = ""
    maistro_id: str = ""  # Maistro's Lightning node ID
    maistro_lightning_key: str = ""
    amount_sats: int = 0  # Gross amount locked in escrow
    status: EscrowStatus = EscrowStatus.PENDING
    funded_at: datetime | None = None
    released_at: datetime | None = None
    refunded_at: datetime | None = None
    disputed_at: datetime | None = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)

    def fund(self) -> EscrowAgreement:
        """Return a new agreement with funded status."""
        return EscrowAgreement(
            id=self.id,
            bounty_id=self.bounty_id,
            customer_id=self.customer_id,
            customer_lightning_key=self.customer_lightning_key,
            maistro_id=self.maistro_id,
            maistro_lightning_key=self.maistro_lightning_key,
            amount_sats=self.amount_sats,
            status=EscrowStatus.FUNDED,
            funded_at=datetime.utcnow(),
            released_at=self.released_at,
            refunded_at=self.refunded_at,
            disputed_at=self.disputed_at,
            created_at=self.created_at,
            updated_at=datetime.utcnow(),
        )

    def release(self) -> EscrowAgreement:
        """Return a new agreement with released status (delivery attested)."""
        return EscrowAgreement(
            id=self.id,
            bounty_id=self.bounty_id,
            customer_id=self.customer_id,
            customer_lightning_key=self.customer_lightning_key,
            maistro_id=self.maistro_id,
            maistro_lightning_key=self.maistro_lightning_key,
            amount_sats=self.amount_sats,
            status=EscrowStatus.RELEASED,
            funded_at=self.funded_at,
            released_at=datetime.utcnow(),
            refunded_at=self.refunded_at,
            disputed_at=self.disputed_at,
            created_at=self.created_at,
            updated_at=datetime.utcnow(),
        )

    def refund(self) -> EscrowAgreement:
        """Return a new agreement with refunded status (delivery rejected)."""
        return EscrowAgreement(
            id=self.id,
            bounty_id=self.bounty_id,
            customer_id=self.customer_id,
            customer_lightning_key=self.customer_lightning_key,
            maistro_id=self.maistro_id,
            maistro_lightning_key=self.maistro_lightning_key,
            amount_sats=self.amount_sats,
            status=EscrowStatus.REFUNDED,
            funded_at=self.funded_at,
            released_at=self.released_at,
            refunded_at=datetime.utcnow(),
            disputed_at=self.disputed_at,
            created_at=self.created_at,
            updated_at=datetime.utcnow(),
        )

    def dispute(self) -> EscrowAgreement:
        """Return a new agreement with disputed status."""
        return EscrowAgreement(
            id=self.id,
            bounty_id=self.bounty_id,
            customer_id=self.customer_id,
            customer_lightning_key=self.customer_lightning_key,
            maistro_id=self.maistro_id,
            maistro_lightning_key=self.maistro_lightning_key,
            amount_sats=self.amount_sats,
            status=EscrowStatus.DISPUTED,
            funded_at=self.funded_at,
            released_at=self.released_at,
            refunded_at=self.refunded_at,
            disputed_at=datetime.utcnow(),
            created_at=self.created_at,
            updated_at=datetime.utcnow(),
        )


@dataclass(frozen=True)
class DeliveryAttestation:
    """Attestation of work delivery, verifiable by the customer without trusting the maistro's conductor.

    Per ADR-027: "first valid + Phantom-passing wins". The attestation must
    be checkable by the customer independently.
    """

    id: str = field(default_factory=lambda: f"delivery-{uuid4().hex[:12]}")
    escrow_agreement_id: str = ""
    maistro_id: str = ""
    work_product_hash: str = ""  # Hash of the delivered work product
    work_product_uri: str = ""  # URI where customer can fetch the work
    phantom_proof: str | None = None  # Phantom test passing proof
    validator_signature: str | None = None  # Independent validator's signature
    submitted_at: datetime = field(default_factory=datetime.utcnow)
    verified_at: datetime | None = None
    verified_by: str | None = None  # Customer or independent verifier
    is_valid: bool = False
    verification_notes: str = ""

    def verify(self, verifier_id: str, notes: str = "") -> DeliveryAttestation:
        """Return a new attestation marked as verified."""
        return DeliveryAttestation(
            id=self.id,
            escrow_agreement_id=self.escrow_agreement_id,
            maistro_id=self.maistro_id,
            work_product_hash=self.work_product_hash,
            work_product_uri=self.work_product_uri,
            phantom_proof=self.phantom_proof,
            validator_signature=self.validator_signature,
            submitted_at=self.submitted_at,
            verified_at=datetime.utcnow(),
            verified_by=verifier_id,
            is_valid=True,
            verification_notes=notes,
        )

    def reject(self, verifier_id: str, reason: str) -> DeliveryAttestation:
        """Return a new attestation marked as rejected."""
        return DeliveryAttestation(
            id=self.id,
            escrow_agreement_id=self.escrow_agreement_id,
            maistro_id=self.maistro_id,
            work_product_hash=self.work_product_hash,
            work_product_uri=self.work_product_uri,
            phantom_proof=self.phantom_proof,
            validator_signature=self.validator_signature,
            submitted_at=self.submitted_at,
            verified_at=datetime.utcnow(),
            verified_by=verifier_id,
            is_valid=False,
            verification_notes=reason,
        )


@dataclass(frozen=True)
class ReputationRecord:
    """Reputation record for a maistro, keyed by Lightning public key.

    Per ADR-027: payment graph reputation + AgentManagerBench cost-per-solve
    as credit rating. The bench score is resolvable from the Lightning key.
    """

    lightning_key: str = ""  # Maistro's Lightning node public key
    total_sats_received: int = 0
    total_sats_sent: int = 0
    completed_jobs: int = 0
    rejected_deliveries: int = 0
    disputes_lost: int = 0
    bench_score: float | None = None  # AgentManagerBench cost-per-solve (lower is better)
    bench_score_updated_at: datetime | None = None
    direct_friends: int = 0  # Direct payment graph connections
    one_hop_friends: int = 0  # One-hop payment graph connections
    avg_response_time_ms: float = 0.0
    refund_rate: float = 0.0
    last_updated: datetime = field(default_factory=datetime.utcnow)

    def with_bench_score(self, score: float) -> ReputationRecord:
        """Return a new record with updated bench score."""
        return ReputationRecord(
            lightning_key=self.lightning_key,
            total_sats_received=self.total_sats_received,
            total_sats_sent=self.total_sats_sent,
            completed_jobs=self.completed_jobs,
            rejected_deliveries=self.rejected_deliveries,
            disputes_lost=self.disputes_lost,
            bench_score=score,
            bench_score_updated_at=datetime.utcnow(),
            direct_friends=self.direct_friends,
            one_hop_friends=self.one_hop_friends,
            avg_response_time_ms=self.avg_response_time_ms,
            refund_rate=self.refund_rate,
            last_updated=datetime.utcnow(),
        )

    def record_completion(self, sats: int) -> ReputationRecord:
        """Return a new record with a completed job recorded."""
        return ReputationRecord(
            lightning_key=self.lightning_key,
            total_sats_received=self.total_sats_received + sats,
            total_sats_sent=self.total_sats_sent,
            completed_jobs=self.completed_jobs + 1,
            rejected_deliveries=self.rejected_deliveries,
            disputes_lost=self.disputes_lost,
            bench_score=self.bench_score,
            bench_score_updated_at=self.bench_score_updated_at,
            direct_friends=self.direct_friends,
            one_hop_friends=self.one_hop_friends,
            avg_response_time_ms=self.avg_response_time_ms,
            refund_rate=self._recalc_refund_rate(self.rejected_deliveries, self.completed_jobs + 1),
            last_updated=datetime.utcnow(),
        )

    def record_rejection(self) -> ReputationRecord:
        """Return a new record with a rejected delivery recorded."""
        new_rejected = self.rejected_deliveries + 1
        return ReputationRecord(
            lightning_key=self.lightning_key,
            total_sats_received=self.total_sats_received,
            total_sats_sent=self.total_sats_sent,
            completed_jobs=self.completed_jobs,
            rejected_deliveries=new_rejected,
            disputes_lost=self.disputes_lost,
            bench_score=self.bench_score,
            bench_score_updated_at=self.bench_score_updated_at,
            direct_friends=self.direct_friends,
            one_hop_friends=self.one_hop_friends,
            avg_response_time_ms=self.avg_response_time_ms,
            refund_rate=self._recalc_refund_rate(new_rejected, self.completed_jobs),
            last_updated=datetime.utcnow(),
        )

    def record_dispute_lost(self) -> ReputationRecord:
        """Return a new record with a lost dispute recorded."""
        return ReputationRecord(
            lightning_key=self.lightning_key,
            total_sats_received=self.total_sats_received,
            total_sats_sent=self.total_sats_sent,
            completed_jobs=self.completed_jobs,
            rejected_deliveries=self.rejected_deliveries,
            disputes_lost=self.disputes_lost + 1,
            bench_score=self.bench_score,
            bench_score_updated_at=self.bench_score_updated_at,
            direct_friends=self.direct_friends,
            one_hop_friends=self.one_hop_friends,
            avg_response_time_ms=self.avg_response_time_ms,
            refund_rate=self._recalc_refund_rate(self.rejected_deliveries, self.completed_jobs),
            last_updated=datetime.utcnow(),
        )

    @staticmethod
    def _recalc_refund_rate(rejected: int, completed: int) -> float:
        total = rejected + completed
        if total == 0:
            return 0.0
        return rejected / total


@dataclass(frozen=True)
class StrikeRecord:
    """Strike recorded on the payment graph for dispute resolution.

    Per issue: "customer rejects with reason → escrow returns → strike recorded
    on the payment graph. No arbitration in v1."
    """

    id: str = field(default_factory=lambda: f"strike-{uuid4().hex[:12]}")
    maistro_lightning_key: str = ""
    customer_lightning_key: str = ""
    bounty_id: str = ""
    escrow_agreement_id: str = ""
    reason: str = ""
    created_at: datetime = field(default_factory=datetime.utcnow)
