"""Fleet communication layer (SPEC-286).

The owner relay, bounded attention, decision relay, the shared decision
stream for permission asks (#2828), agent-to-agent handoffs, and the single
daily digest, behind one composition root (:class:`FleetComms`). Import
contracts from the channel modules directly when wiring a subset; import
:class:`FleetComms` when wiring the layer.
"""

from __future__ import annotations

from maistro.fleet_comms.attention import (
    DEFAULT_DEDUPE_WINDOW_SECONDS,
    DEFAULT_PER_LANE_CAP,
    DEFAULT_TOTAL_CAP,
    AttentionEntry,
    AttentionEvent,
    AttentionLedger,
)
from maistro.fleet_comms.decision_relay import (
    OWNER_MUST_POST_SCOPES,
    DecisionLedger,
    RelayedDecision,
    RelayError,
    RelayProhibited,
    RelayVerdict,
    Ruling,
    UnattributedRelay,
    UnknownRuling,
    classify_ruling,
)
from maistro.fleet_comms.decision_stream import (
    APPROVAL_INVALIDATED,
    DECISION_RECORDED,
    OUTCOMES,
    DecisionAuditEvent,
    DecisionRecord,
    DecisionResult,
    DecisionStreamId,
    DecisionStreamRegistry,
    get_decision_registry,
    record_decision,
)
from maistro.fleet_comms.digest import OwnerDigest, OwnerDigestBuilder
from maistro.fleet_comms.escalation import (
    PAGE_CONDITIONS,
    SELF_HEAL_CONDITIONS,
    EscalationAction,
    EscalationDecision,
    EscalationPolicy,
    LaneCondition,
    LaneSignal,
    LoggedDecision,
    OwnerPage,
    OwnerRelay,
)
from maistro.fleet_comms.handoffs import (
    ACTIVITY_CERT_EVIDENCE,
    ACTIVITY_HANDOFF,
    ACTIVITY_UNBLOCK,
    BoardActivity,
    CertEvidence,
    DependencyDeclaration,
    HandoffBoard,
    HandoffRecord,
    PrerequisiteLanded,
)
from maistro.fleet_comms.layer import FleetComms

__all__ = [
    "ACTIVITY_CERT_EVIDENCE",
    "ACTIVITY_HANDOFF",
    "ACTIVITY_UNBLOCK",
    "APPROVAL_INVALIDATED",
    "DECISION_RECORDED",
    "DEFAULT_DEDUPE_WINDOW_SECONDS",
    "DEFAULT_PER_LANE_CAP",
    "DEFAULT_TOTAL_CAP",
    "OUTCOMES",
    "OWNER_MUST_POST_SCOPES",
    "PAGE_CONDITIONS",
    "SELF_HEAL_CONDITIONS",
    "AttentionEntry",
    "AttentionEvent",
    "AttentionLedger",
    "BoardActivity",
    "CertEvidence",
    "DecisionAuditEvent",
    "DecisionLedger",
    "DecisionRecord",
    "DecisionResult",
    "DecisionStreamId",
    "DecisionStreamRegistry",
    "DependencyDeclaration",
    "EscalationAction",
    "EscalationDecision",
    "EscalationPolicy",
    "FleetComms",
    "HandoffBoard",
    "HandoffRecord",
    "LaneCondition",
    "LaneSignal",
    "LoggedDecision",
    "OwnerDigest",
    "OwnerDigestBuilder",
    "OwnerPage",
    "OwnerRelay",
    "PrerequisiteLanded",
    "RelayError",
    "RelayProhibited",
    "RelayVerdict",
    "RelayedDecision",
    "Ruling",
    "UnattributedRelay",
    "UnknownRuling",
    "classify_ruling",
    "get_decision_registry",
    "record_decision",
]
