"""A2A (Agent-to-Agent) delegation — public surface (ADR-058, SPEC-182).

One delegation protocol behind :class:`A2ABroker`. Phases 1-2 (export surface,
lifecycle fixes, budgets, local transport) are implemented; the federated
transport is Phase 3 follow-up. In-installation handoff runs as a child Run
(#3337); the in-memory delegation queue is gone.

External Agent discovery (M9-D1, #958) exports the descriptor/card adapter and
the canonical capability projection (:mod:`maistro.a2a.external`): external
descriptors are ingested as *data*, projected through policy, and never become
a second Agent-definition authority.
"""

from maistro.a2a.broker import (
    A2ABroker,
    A2AError,
    AgentInvoker,
    CardResolver,
    DelegationBudget,
    DelegationRefused,
    LocalTransport,
    Transport,
)
from maistro.a2a.delegate import A2ADelegator, A2ATask, DelegationMode
from maistro.a2a.delegation_context import (
    DelegationContext,
    DelegationContextError,
    DelegationScopeExceeded,
    attenuate_scopes,
)
from maistro.a2a.external import (
    EXTERNAL_PRIORITY_TIER,
    EXTERNAL_TRUST_TIER,
    AuthorityEscalationRefused,
    Availability,
    AvailabilityState,
    CapabilityAuthorization,
    DefaultDenyProjectionPolicy,
    DescriptorAlreadyRegistered,
    DescriptorError,
    DescriptorInvalid,
    DescriptorProvenance,
    EndpointConflict,
    ExternalAgentRegistry,
    ProjectionPolicy,
    RegisteredExternalAgent,
    RemoteAgentDescriptor,
    RemoteCapabilities,
    SpecialistProjection,
    UnknownExternalAgent,
    UnsupportedCapability,
    parse_remote_card,
    payload_digest,
)
from maistro.a2a.guest_peers import (
    AuditLogger,
    DelegationResult,
    GuestPeerManager,
    InMemoryAuditLogger,
    PeerTrust,
)
from maistro.a2a.normalize import (
    CancellationProjection,
    CanonicalDelegationTruth,
    RemoteProgressObservation,
    RemoteRetryDecision,
    RemoteState,
    RetryDecision,
    SettlementDecision,
    decide_cancellation,
    decide_retry,
    decide_settlement,
    normalize_remote_state,
    record_progress,
    settle_outcome,
)

__all__ = [
    "EXTERNAL_PRIORITY_TIER",
    "EXTERNAL_TRUST_TIER",
    "A2ABroker",
    "A2ADelegator",
    "A2AError",
    "A2ATask",
    "AgentInvoker",
    "AuditLogger",
    "AuthorityEscalationRefused",
    "Availability",
    "AvailabilityState",
    "CancellationProjection",
    "CanonicalDelegationTruth",
    "CapabilityAuthorization",
    "CardResolver",
    "DefaultDenyProjectionPolicy",
    "DelegationBudget",
    "DelegationContext",
    "DelegationContextError",
    "DelegationMode",
    "DelegationRefused",
    "DelegationResult",
    "DelegationScopeExceeded",
    "DescriptorAlreadyRegistered",
    "DescriptorError",
    "DescriptorInvalid",
    "DescriptorProvenance",
    "EndpointConflict",
    "ExternalAgentRegistry",
    "GuestPeerManager",
    "InMemoryAuditLogger",
    "LocalTransport",
    "PeerTrust",
    "ProjectionPolicy",
    "RegisteredExternalAgent",
    "RemoteAgentDescriptor",
    "RemoteCapabilities",
    "RemoteProgressObservation",
    "RemoteRetryDecision",
    "RemoteState",
    "RetryDecision",
    "SettlementDecision",
    "SpecialistProjection",
    "Transport",
    "UnknownExternalAgent",
    "UnsupportedCapability",
    "attenuate_scopes",
    "decide_cancellation",
    "decide_retry",
    "decide_settlement",
    "normalize_remote_state",
    "parse_remote_card",
    "payload_digest",
    "record_progress",
    "settle_outcome",
]
