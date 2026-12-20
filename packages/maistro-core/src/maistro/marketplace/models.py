"""Data models for the paid-work marketplace (#2892).

Placement (ADR-120826-2711): everything here is canonical identity or evidence.
``EscrowAgreement`` is the canonical identity of one job's escrow; ``DeliveryAttestation``,
``SettlementRecord``, ``ReputationRecord`` and ``StrikeRecord`` are evidence the engine
records about what happened. None of them is money state: balances are never stored here,
they are read back from the ``LightningClient`` adapter (Stronghold owns the one commercial
ledger) and recorded as evidence on the settlement. The rule the owner set for the whole
marketplace is carried by these models: a customer buys *labor*, never *authority* — the
maistro works under its **user's** ``cap``, so an acceptance records the owning user, and
the bounty's capability requirements are checked against the user's delegation only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4


def _now() -> datetime:
    return datetime.now(UTC)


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

    PENDING = "pending"  # Agreement created, sats not yet locked
    FUNDED = "funded"  # Sats locked, work can begin
    RELEASED = "released"  # Delivery attested by the customer, sats released to maistro
    REFUNDED = "refunded"  # Delivery rejected or disputed, sats returned to customer


@dataclass(frozen=True)
class Bounty:
    """A work listing that a customer posts and a maistro can accept.

    The bounty defines what work is needed, the price in sats, and the capability
    requirements that the accepting maistro's **user** must have delegated to it.
    """

    id: str = field(default_factory=lambda: f"bounty-{uuid4().hex[:12]}")
    customer_id: str = ""
    customer_lightning_key: str = ""
    title: str = ""
    description: str = ""
    bounty_type: BountyType = BountyType.SKILL_BOUNTY
    price_sats: int = (
        0  # Gross price in satoshis; the maistro's whole, per owner decision 2026-12-14
    )
    required_capabilities: list[str] = field(default_factory=list)
    status: BountyStatus = BountyStatus.OPEN
    accepted_by: str | None = None  # Maistro's Lightning key
    accepted_owner_user_id: str | None = None  # The user whose cap the maistro acts under
    accepted_at: datetime | None = None
    escrow_agreement_id: str | None = None
    created_at: datetime = field(default_factory=_now)
    updated_at: datetime = field(default_factory=_now)
    metadata: dict[str, Any] = field(default_factory=dict)

    def can_accept(self, delegated_capabilities: list[str]) -> bool:
        """Whether a maistro acting under ``delegated_capabilities`` may accept.

        ``delegated_capabilities`` is the user's delegation to the maistro — never a
        value the accepting maistro supplies. All required capabilities must be present.
        """
        return all(cap in delegated_capabilities for cap in self.required_capabilities)

    def missing_capabilities(self, delegated_capabilities: list[str]) -> list[str]:
        return [c for c in self.required_capabilities if c not in delegated_capabilities]

    def _replace(self, **changes: Any) -> Bounty:
        return Bounty(**{**self.__dict__, **changes})

    def accept(self, maistro_lightning_key: str, owner_user_id: str) -> Bounty:
        """Return a new bounty with acceptance recorded under ``owner_user_id``'s cap."""
        return self._replace(
            status=BountyStatus.ACCEPTED,
            accepted_by=maistro_lightning_key,
            accepted_owner_user_id=owner_user_id,
            accepted_at=_now(),
            updated_at=_now(),
        )

    def with_escrow(self, escrow_id: str) -> Bounty:
        return self._replace(escrow_agreement_id=escrow_id, updated_at=_now())

    def with_status(self, status: BountyStatus) -> Bounty:
        return self._replace(status=status, updated_at=_now())


@dataclass(frozen=True)
class SettlementRecord:
    """Evidence of one released escrow: what the maistro was credited and what the adapter reports.

    Inbound earnings are free (owner decision 2026-12-14 on #2892: "customer → maistro is
    FREE ... A job's gross is the maistro's, whole"), so ``inbound_fee_sats`` is always 0
    and ``net_to_maistro_sats`` equals ``gross_sats``. Balances are **read back from the
    LightningClient adapter**, never computed here; the engine records them as evidence
    that both the maistro's balance and its user's reflect the payment (the user's balance
    is a superset of its maistros' — "balance may grow; reach cannot").
    """

    escrow_agreement_id: str
    bounty_id: str
    maistro_lightning_key: str
    maistro_owner_user_id: str
    gross_sats: int
    inbound_fee_sats: int = 0
    release_receipt: str = ""
    maistro_balance_after_sats: int | None = None
    owner_balance_after_sats: int | None = None
    settled_at: datetime = field(default_factory=_now)

    @property
    def net_to_maistro_sats(self) -> int:
        return self.gross_sats - self.inbound_fee_sats

    @property
    def owner_balance_covers_maistro(self) -> bool:
        """The user's balance must cover the maistro's (the maistro's is ⊆ its user's)."""
        if self.maistro_balance_after_sats is None or self.owner_balance_after_sats is None:
            return False
        return self.owner_balance_after_sats >= self.maistro_balance_after_sats


@dataclass(frozen=True)
class ConsolidationRecord:
    """Evidence of one job's net earnings moved up from the maistro to its user.

    This is the only step that carries a fee: the **mild** consolidation tier (owner
    decision 2026-12-14; tier values are #2893's, supplied through the fee-policy seam).
    """

    escrow_agreement_id: str
    maistro_lightning_key: str
    maistro_owner_user_id: str
    gross_sats: int
    fee_sats: int
    transfer_receipt: str = ""
    maistro_balance_after_sats: int | None = None
    owner_balance_after_sats: int | None = None
    consolidated_at: datetime = field(default_factory=_now)

    @property
    def net_sats(self) -> int:
        return self.gross_sats - self.fee_sats


@dataclass(frozen=True)
class EscrowAgreement:
    """The canonical agreement between customer and maistro for one bounty.

    Escrow mechanics, decided for v1 (the issue left "preimage / hold-up or
    conductor-attested — decide"): conductor-attested over an HTLC-shaped lock. The lock is
    keyed to ``sha256(preimage)`` of a random preimage the escrow conductor (this service)
    holds and reveals only on the customer's attestation — never a value derivable from the
    public agreement id, which the maistro also knows. The ``LightningClient`` adapter maps
    ``release_sats``/``refund_sats`` onto the real construct; the engine never moves money
    itself.
    """

    id: str = field(default_factory=lambda: f"escrow-{uuid4().hex[:12]}")
    bounty_id: str = ""
    customer_id: str = ""
    customer_lightning_key: str = ""
    maistro_lightning_key: str = ""
    maistro_owner_user_id: str = ""  # The user whose cap the maistro acted under
    amount_sats: int = 0  # Gross amount locked
    payment_hash: str = ""  # sha256(preimage): public, what the HTLC is locked to
    preimage: str = ""  # Conductor-held secret; revealed only on the customer's attestation
    lock_receipt: str = ""
    status: EscrowStatus = EscrowStatus.PENDING
    funded_at: datetime | None = None
    released_at: datetime | None = None
    refunded_at: datetime | None = None
    disputed_at: datetime | None = None
    settlement: SettlementRecord | None = None
    consolidation: ConsolidationRecord | None = None
    created_at: datetime = field(default_factory=_now)
    updated_at: datetime = field(default_factory=_now)

    def _replace(self, **changes: Any) -> EscrowAgreement:
        return EscrowAgreement(**{**self.__dict__, **changes})

    def fund(self, lock_receipt: str) -> EscrowAgreement:
        return self._replace(
            status=EscrowStatus.FUNDED,
            funded_at=_now(),
            lock_receipt=lock_receipt,
            updated_at=_now(),
        )

    def release(self, settlement: SettlementRecord) -> EscrowAgreement:
        return self._replace(
            status=EscrowStatus.RELEASED,
            released_at=_now(),
            settlement=settlement,
            updated_at=_now(),
        )

    def refund(self, *, disputed: bool = False) -> EscrowAgreement:
        """Return a new agreement with the sats returned to the customer.

        A dispute is a refund with the dispute time recorded: v1 has no arbitration, so
        the customer's rejection is final and the strike is the maistro's consequence.
        """
        return self._replace(
            status=EscrowStatus.REFUNDED,
            refunded_at=_now(),
            disputed_at=_now() if disputed else None,
            updated_at=_now(),
        )


@dataclass(frozen=True)
class DeliveryAttestation:
    """Attestation of work delivery, checkable by the customer without trusting the maistro.

    Per ADR-027: "first valid + Phantom-passing wins". The attestation carries the work
    product hash and URI and the Phantom proof, so the customer can re-check both
    independently; the engine re-runs the Phantom check at release and fails closed.
    """

    id: str = field(default_factory=lambda: f"delivery-{uuid4().hex[:12]}")
    escrow_agreement_id: str = ""
    maistro_id: str = ""  # Maistro's Lightning key
    work_product_hash: str = ""
    work_product_uri: str = ""
    phantom_proof: str | None = None  # Set only if the Phantom check passed at submission
    validator_signature: str | None = None  # Independent validator's signature (optional)
    submitted_at: datetime = field(default_factory=_now)
    verified_at: datetime | None = None
    verified_by: str | None = None
    is_valid: bool = False
    verification_notes: str = ""

    def _replace(self, **changes: Any) -> DeliveryAttestation:
        return DeliveryAttestation(**{**self.__dict__, **changes})

    def verify(self, verifier_id: str, notes: str = "") -> DeliveryAttestation:
        return self._replace(
            verified_at=_now(), verified_by=verifier_id, is_valid=True, verification_notes=notes
        )

    def reject(self, verifier_id: str, reason: str) -> DeliveryAttestation:
        return self._replace(
            verified_at=_now(), verified_by=verifier_id, is_valid=False, verification_notes=reason
        )

    @property
    def is_decided(self) -> bool:
        return self.verified_by is not None


@dataclass(frozen=True)
class ReputationRecord:
    """Reputation record for a maistro, keyed by Lightning public key.

    Per ADR-027: payment graph reputation + AgentManagerBench cost-per-solve as credit
    rating. Aggregates only — evidence, not money state.
    """

    lightning_key: str = ""
    total_sats_received: int = 0
    total_sats_sent: int = 0
    completed_jobs: int = 0
    rejected_deliveries: int = 0
    disputes_lost: int = 0
    bench_score: float | None = None  # AgentManagerBench cost-per-solve (lower is better)
    bench_score_updated_at: datetime | None = None
    direct_friends: int = 0
    one_hop_friends: int = 0
    avg_response_time_ms: float = 0.0
    refund_rate: float = 0.0
    last_updated: datetime = field(default_factory=_now)

    def _replace(self, **changes: Any) -> ReputationRecord:
        return ReputationRecord(**{**self.__dict__, **changes})

    def with_bench_score(self, score: float) -> ReputationRecord:
        return self._replace(bench_score=score, bench_score_updated_at=_now(), last_updated=_now())

    def record_completion(self, sats: int) -> ReputationRecord:
        completed = self.completed_jobs + 1
        return self._replace(
            total_sats_received=self.total_sats_received + sats,
            completed_jobs=completed,
            refund_rate=_refund_rate(self.rejected_deliveries, completed),
            last_updated=_now(),
        )

    def record_rejection(self) -> ReputationRecord:
        rejected = self.rejected_deliveries + 1
        return self._replace(
            rejected_deliveries=rejected,
            refund_rate=_refund_rate(rejected, self.completed_jobs),
            last_updated=_now(),
        )

    def record_dispute_lost(self) -> ReputationRecord:
        return self._replace(disputes_lost=self.disputes_lost + 1, last_updated=_now())


def _refund_rate(rejected: int, completed: int) -> float:
    total = rejected + completed
    return rejected / total if total else 0.0


@dataclass(frozen=True)
class StrikeRecord:
    """Strike recorded on the payment graph for a rejected or disputed delivery.

    Per issue: "customer rejects with reason → escrow returns → strike recorded on the
    payment graph. No arbitration in v1."
    """

    id: str = field(default_factory=lambda: f"strike-{uuid4().hex[:12]}")
    maistro_lightning_key: str = ""
    customer_lightning_key: str = ""
    bounty_id: str = ""
    escrow_agreement_id: str = ""
    reason: str = ""
    created_at: datetime = field(default_factory=_now)
