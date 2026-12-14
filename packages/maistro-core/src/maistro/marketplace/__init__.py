"""Paid-work marketplace: customers pay maistros in sats — escrow, delivery attestation, reputation (#2892).

Bounty types follow the primitives ADR-027 names (skill bounties, tip jar, pay-per-query,
federated red team). The marketplace is the engine's identity + evidence layer over the
money seams (``LightningClient``, ``ConsolidationFeePolicy``); it ships no ledger and no
Lightning adapter, per ADR-120826-2711. A maistro acts under its **user's** cap, so work
outside that cap cannot be accepted whatever the price.
"""

from __future__ import annotations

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
from maistro.marketplace.service import (
    BenchScoreResolver,
    CapabilityDeniedError,
    CapabilityResolver,
    ConsolidationFeePolicy,
    DenyAllCapabilityResolver,
    EscrowStateError,
    LightningClient,
    MarketplaceError,
    MarketplaceService,
    NotAuthorizedError,
    PhantomFailedError,
    PhantomVerifier,
    UnknownBenchScoreResolver,
    create_marketplace_service,
)

__all__ = [
    "BenchScoreResolver",
    "Bounty",
    "BountyStatus",
    "BountyType",
    "CapabilityDeniedError",
    "CapabilityResolver",
    "ConsolidationFeePolicy",
    "ConsolidationRecord",
    "DeliveryAttestation",
    "DenyAllCapabilityResolver",
    "EscrowAgreement",
    "EscrowStateError",
    "EscrowStatus",
    "LightningClient",
    "MarketplaceError",
    "MarketplaceService",
    "NotAuthorizedError",
    "PhantomFailedError",
    "PhantomVerifier",
    "ReputationRecord",
    "SettlementRecord",
    "StrikeRecord",
    "UnknownBenchScoreResolver",
    "create_marketplace_service",
]
