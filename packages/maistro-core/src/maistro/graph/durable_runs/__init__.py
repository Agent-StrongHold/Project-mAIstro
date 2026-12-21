"""Durable canonical Graph execution state.

The canonical :class:`maistro.runs.model.Run` owns lifecycle and scope.
:class:`maistro.graph.execution_state.GraphExecutionState` owns only graph
traversal facts. This package persists the two together with chronological
canonical NodeRuns and Attempts so execution can resume after process loss.

The public durable execution entrypoints cross the canonical physical boundary
through ``Attempt -> AttemptExecutionService -> ExecutionRuntime`` while the
legacy traversal module remains the implementation home for Graph semantics.
"""

from __future__ import annotations

from maistro.runs.model import RunStatus

from .attempt_executor import (
    DEFAULT_MAX_STEPS,
    NodeResolver,
    resume_durable_graph,
    run_durable_graph,
)
from .canonical_store import CanonicalDurableRunStore
from .continuation import (
    GraphContinuation,
    GraphContinuationStore,
    InMemoryGraphContinuationStore,
    SqliteGraphContinuationStore,
)
from .execution_store import DurableRunExecutionStore
from .fair_scan import ScanContinuation, cursor_time
from .fence import (
    GoalRevisionRedirector,
    RubricReviser,
    accept_fence,
    mint_goal_revision,
    park_fence,
    redirect_fence,
)
from .goal_lineage import GoalStoreLineage
from .hitl import (
    MAX_PENDING_SCAN_RECORDS,
    HitlAuthorization,
    HitlAuthorizationRequired,
    HitlDeadlineElapsed,
    HitlDeadlinePending,
    HitlDelegationEvidence,
    HitlSettlementError,
    PendingHitlScan,
    expire_hitl_pauses,
    pending_hitl_node_ids,
    pending_hitl_records,
)
from .interaction import (
    CANONICAL_RESOLUTIONS,
    HUMAN_INTERACTION_KINDS,
    ExtensionCallbackRecipient,
    ExternalHumanRecipient,
    InteractionAssurance,
    InteractionAssuranceFloor,
    InteractionAudience,
    InteractionContinuation,
    InteractionContractError,
    InteractionKind,
    InteractionRecipient,
    InteractionRequest,
    InteractionResolutionError,
    InteractionResolutionSchema,
    InteractionSchemaError,
    InteractionSettlementRoutingError,
    InteractionStateError,
    InternalHumanRecipient,
    assurance_floor_at_least,
    canonical_resolution_for_kind,
    declare_interaction,
    interaction_request_from_pause,
    parse_interaction_recipient,
    pause_metadata,
    pause_reason_for_kind,
    register_callback_reason,
    settle_interaction,
)
from .launch import durable_graph_launch_provenance
from .legacy_archive import (
    ArchivedGraphRun,
    LegacyGraphRunArchive,
    LegacyRunNotResumable,
)
from .protocol import DurableRunStore, RecoveryInfrastructureError
from .recovery import poll_external_results, recover_queued_graph_runs, resume_due_graph_runs
from .stores import InMemoryDurableRunStore, SqliteDurableRunStore
from .time_travel import (
    GraphStateEpoch,
    GraphStateLoad,
    SequenceOutOfRangeError,
    StateHistoryIntegrityError,
    UnknownGraphRunError,
)
from .types import DurableRunRecord

__all__ = [
    "CANONICAL_RESOLUTIONS",
    "DEFAULT_MAX_STEPS",
    "HUMAN_INTERACTION_KINDS",
    "MAX_PENDING_SCAN_RECORDS",
    "ArchivedGraphRun",
    "CanonicalDurableRunStore",
    "DurableRunExecutionStore",
    "DurableRunRecord",
    "DurableRunStore",
    "ExtensionCallbackRecipient",
    "ExternalHumanRecipient",
    "GoalRevisionRedirector",
    "GoalStoreLineage",
    "GraphContinuation",
    "GraphContinuationStore",
    "GraphStateEpoch",
    "GraphStateLoad",
    "HitlAuthorization",
    "HitlAuthorizationRequired",
    "HitlDeadlineElapsed",
    "HitlDeadlinePending",
    "HitlDelegationEvidence",
    "HitlSettlementError",
    "InMemoryDurableRunStore",
    "InMemoryGraphContinuationStore",
    "InteractionAssurance",
    "InteractionAssuranceFloor",
    "InteractionAudience",
    "InteractionContinuation",
    "InteractionContractError",
    "InteractionKind",
    "InteractionRecipient",
    "InteractionRequest",
    "InteractionResolutionError",
    "InteractionResolutionSchema",
    "InteractionSchemaError",
    "InteractionSettlementRoutingError",
    "InteractionStateError",
    "InternalHumanRecipient",
    "LegacyGraphRunArchive",
    "LegacyRunNotResumable",
    "NodeResolver",
    "PendingHitlScan",
    "RecoveryInfrastructureError",
    "RubricReviser",
    "RunStatus",
    "ScanContinuation",
    "SequenceOutOfRangeError",
    "SqliteDurableRunStore",
    "SqliteGraphContinuationStore",
    "StateHistoryIntegrityError",
    "UnknownGraphRunError",
    "accept_fence",
    "assurance_floor_at_least",
    "canonical_resolution_for_kind",
    "cursor_time",
    "declare_interaction",
    "durable_graph_launch_provenance",
    "expire_hitl_pauses",
    "interaction_request_from_pause",
    "mint_goal_revision",
    "park_fence",
    "parse_interaction_recipient",
    "pause_metadata",
    "pause_reason_for_kind",
    "pending_hitl_node_ids",
    "pending_hitl_records",
    "poll_external_results",
    "recover_queued_graph_runs",
    "redirect_fence",
    "register_callback_reason",
    "resume_due_graph_runs",
    "resume_durable_graph",
    "run_durable_graph",
    "settle_interaction",
]
