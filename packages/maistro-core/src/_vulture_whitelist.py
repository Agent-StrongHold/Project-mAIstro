"""Explicit Vulture references for framework/public surfaces in maistro-core.

This module is quality-scanner input only. ``maistro-core`` packages only
``src/maistro``, so this file is not shipped in the wheel. Vulture scans the
whole ``src`` directory and therefore sees these references to symbols whose
usage is implicit through Pydantic or intentionally external through the public
Invocation execution API.
"""

from maistro import identity as identity_package
from maistro.a2a.external import ExternalAgentRegistry
from maistro.agents.self_edit import SelfEditGate, UserConfirmation
from maistro.agents.spec.agent_spec import AgentRole
from maistro.backlog.markdown_io import ParsedItem
from maistro.backlog.model import (
    BacklogClaim,
    BacklogClosure,
    BacklogEvent,
    BacklogItem,
    BacklogOrigin,
)
from maistro.backlog.pg_store import PgBacklogStore
from maistro.backlog.sqlite_store import SqliteBacklogStore
from maistro.backlog.store import BacklogStore, InMemoryBacklogStore
from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.expected_effect import ExpectedEffectEvidence
from maistro.capabilities.invocation import Invocation, InvocationExecutionService
from maistro.cli._backlog import RoleChoice
from maistro.cli._backlog import cutover as backlog_cutover_command
from maistro.cli._backlog import import_cmd as backlog_import_command
from maistro.cli._backlog import revert as backlog_revert_command
from maistro.cli._connectors import connectors_describe, connectors_verify
from maistro.cli._extension_authoring import extension_new
from maistro.cli._extensions import (
    extensions_certify,
    extensions_compat,
    extensions_contract,
    extensions_explain,
    extensions_history,
    extensions_lock,
    extensions_preflight,
    extensions_show,
    extensions_verify_certification,
)
from maistro.container import Container
from maistro.extensions.compat import (
    FEATURE_DEPRECATED,
    FEATURE_REMOVED,
    CompatError,
    ContractRange,
    ContractVersion,
    FeatureStatus,
    IncompatibleContract,
    ensure_compatible,
    parse_contract_range,
    parse_contract_version,
    parse_feature_status,
)
from maistro.extensions.context import ExtensionCancellation, ExtensionConfigView, ExtensionContext
from maistro.extensions.effective_authority import EffectiveAuthority
from maistro.extensions.health import (
    ExtensionHealthService,
    ExtensionHealthStore,
    InMemoryExtensionHealthStore,
)
from maistro.extensions.host import ExtensionHost
from maistro.extensions.isolation import SandboxViolationLog
from maistro.extensions.metering import (
    ExtensionMeter,
    ExtensionQuotaLedger,
    ExtensionUsageEvent,
)
from maistro.extensions.packs import InstallablePackRegistry
from maistro.extensions.quarantine import (
    ActorKind,
    AdmissionDecision,
    ExtensionGovernanceService,
    GovernanceDecision,
    InFlightDisposition,
)
from maistro.extensions.resolution import LockState
from maistro.extensions.sqlite_health_store import SqliteExtensionHealthStore
from maistro.extensions.sqlite_store import SqliteExtensionInstallStore
from maistro.extensions.store import (
    ExtensionInstallStore,
    InMemoryExtensionInstallStore,
)
from maistro.extensions.tenancy import (
    ScopeBoundExtensionState,
    TenantScopedExtensionState,
)
from maistro.extensions.tool_skill.registration import ExtensionToolCatalog
from maistro.extensions.ui import (
    GovernedActionCall,
    RenderedComponent,
    SandboxPolicy,
    UiProjectionService,
)
from maistro.goals.reconciliation.model import WakeReason
from maistro.goals.reconciliation.reconciler import ReconciliationOutcome
from maistro.goals.reconciliation.store import (
    GoalReconciliationStore,
    InMemoryGoalStore,
    SqliteGoalStore,
)
from maistro.governance.promotion import PromotionContract, PromotionLedger
from maistro.graph.durable_runs.canonical_store import CanonicalDurableRunStore
from maistro.graph.durable_runs.execution_store import DurableRunExecutionStore
from maistro.graph.durable_runs.protocol import DurableRunStore
from maistro.graph.durable_runs.stores import InMemoryDurableRunStore, SqliteDurableRunStore
from maistro.graph.editing import GraphEditor, InMemoryGraphVersionStore
from maistro.graph.harness_targets import HarnessEvolutionProposal, HarnessTargetKind
from maistro.identity import __getattr__ as identity_getattr
from maistro.identity._crypto import ConductorSeed, DerivedKey
from maistro.identity.principal import Principal
from maistro.interactions.external_surface import (
    ExternalSubmissionCall,
    InteractionSurface,
    SurfaceDocument,
    ValidatedResponse,
)
from maistro.memory.learnings.approval import LearningApprovalGate
from maistro.memory.learnings.gauntlet import ChainedGauntlet, IndependentTrialsGauntlet
from maistro.memory.learnings.lifecycle import InMemoryLearningLifecycle
from maistro.memory.working.protocol import WorkingMemoryStats
from maistro.ontology.rubric import (
    PassFailScale,
    RubricDimension,
    RubricGate,
    RubricProvenance,
    RubricScale,
    RubricSemantic,
)
from maistro.persistence.pg_audit import PgAuditLog
from maistro.persistence.sqlite_audit import SqliteAuditLog
from maistro.policy import TrialPolicyConfig
from maistro.projects.rubric_store import RubricStore
from maistro.protocols.exchange import CreditExchange
from maistro.protocols.memory import AuditLog
from maistro.protocols.workshop import (
    CompositionRuntime,
    WidgetRegistry,
    WorkspaceExporter,
    WorkspaceImporter,
    WorkspaceLayoutStore,
    WorkspaceTemplateStore,
)
from maistro.quota.entitlements import (
    ElevatedLimit,
    EntitlementDecision,
    EntitlementEvidenceConflict,
    EntitlementGrant,
    EntitlementKind,
    EntitlementPolicy,
    EntitlementState,
    GrantReceipt,
    budgets_for_grant,
)
from maistro.quota.shadow_price import ShadowPriceQuote
from maistro.quota.sqlite_entitlements import SqliteEntitlementStore
from maistro.runs import AdmissionAssessment  # published surface, not the submodule
from maistro.runs.model import EvalJudge, EvalMethod, RunEvalScore
from maistro.runs.pg_store import PgRunStore
from maistro.runs.scoped_reads import ScopedRunReader
from maistro.runs.sqlite_store import SqliteRunStore
from maistro.runs.store import InMemoryRunStore, RunStore
from maistro.security.sentinel.audit import InMemoryAuditLog
from maistro.security.sentinel.delegation import InMemoryDelegationAuthority
from maistro.security.strikes import InMemoryStrikeTracker
from maistro.skills.parser import SKILL_SECURITY_SCAN_VERSION
from maistro.state import PersistedStore
from maistro.tools.git.github_worksurface import (
    GitHubChangedFile,
    GitHubCheckRun,
    GitHubChecksSummary,
    GitHubIssueSummary,
    GitHubLinkedPR,
    GitHubRepoIdentity,
)
from maistro.tools.git.server import github_get_pr_checks, github_list_linked_prs
from maistro.workshop.exporter import WorkspaceTemplateExporter
from maistro.workshop.importer import WorkspaceTemplateImporter
from maistro.workshop.model import (
    HOST_SURFACES,
    REGION_SIZES,
    UNAVAILABLE_REASONS,
    CompositionLayout,
    CompositionRecord,
    CompositionScope,
    PackageRequirement,
    WidgetInstance,
    WidgetRegistration,
    WidgetResolution,
    WorkspaceTemplate,
    Worksurface,
)
from maistro.workshop.pg_store import (
    PgWidgetRegistry,
    PgWorkspaceLayoutStore,
    PgWorkspaceTemplateStore,
)
from maistro.workshop.registry import (
    InMemoryWidgetRegistry,
    populate_widget_registry,
)
from maistro.workshop.runtime import WorkshopCompositionRuntime
from maistro.workshop.sqlite_store import (
    SqliteWidgetRegistry,
    SqliteWorkspaceLayoutStore,
    SqliteWorkspaceTemplateStore,
)
from maistro.workshop.stores import (
    InMemoryWorkspaceLayoutStore,
    InMemoryWorkspaceTemplateStore,
)
from maistro.workspaces.campaigns.model import (
    Actor,
    AreaRef,
    BacklogItemView,
    CampaignDefinition,
    ControlRecord,
    ItemPolicyRecord,
    ParkEvidence,
    ParkRecord,
    ParkUnpark,
)
from maistro.workspaces.campaigns.sqlite_store import SqliteCampaignStore
from maistro.workspaces.campaigns.store import CampaignSelector
from maistro.workspaces.referral_attribution.model import AttributionPolicy
from maistro.workspaces.referral_attribution.service import ReferralAttributionService

# OpenTelemetry API keywords mirrored by the Protocol signature in
# maistro.observability.telemetry_safety.TelemetryTracer. The keywords are
# the API contract callers pass (``record_exception=False`` disables vendor
# exception export), so the parameters are referenced here rather than
# renamed or dropped.
record_exception = "record_exception"
set_status_on_exception = "set_status_on_exception"

_VULTURE_REFERENCES = (record_exception, set_status_on_exception)

# TrialEntitlement's frozen-dataclass instance fields (#2708, consumer #2715).
# Frozen-dataclass instance attributes like latest_by_dimension below: a
# class-object reference would not typecheck, so they are named through these
# module variables instead. Unlike the snapshots below these are common
# vocabulary, so name the scope honestly: no other packages/*/src module
# declares either name unreferenced today (if one did, this row could not
# have been needed), and if a future banked identity shares the name, the
# gate fails loudly on the stale ledger row rather than silently clearing it.
identity_id = "identity_id"
deactivation_reason = "deactivation_reason"

# EvalSummary's projection field (#792). A frozen-dataclass instance attribute:
# a class-object reference would not typecheck, so the whitelist below names it
# through this module variable instead. The name is distinctive enough to be
# safe at name level.
latest_by_dimension = "latest_by_dimension"

# Root-admission envelope snapshot fields (#1851, parent #1845). Frozen-dataclass
# instance attributes like latest_by_dimension above: a class-object reference
# would not typecheck, so they are named through these module variables instead.
# The names are distinctive enough to be safe at name level.
receipt_snapshot = "receipt_snapshot"
provenance_snapshot = "provenance_snapshot"
format_version = "format_version"

_VULTURE_WHITELIST = (
    # AgentRole's closed vocabulary is the agent-spec wire contract: role
    # values round-trip through YAML manifests and API payloads by string
    # value, and the spec tests pin the complete member set. #847 removed
    # DEFAULT_TOOLS, the only in-src reference to the intent_router member;
    # the vocabulary itself stays, so the member is named here the same way
    # the #793 pack-contract enums are.
    AgentRole.INTENT_ROUTER,
    # P0.1 identity split (#53): Principal is always importable; crypto and lifecycle
    # symbols load through __getattr__ and ConductorSeed's public API.
    identity_getattr,
    Principal.from_legacy_dict,
    Principal.to_legacy_dict,
    ConductorSeed.from_mnemonic,
    ConductorSeed.derive_named,
    ConductorSeed.did_key,
    ConductorSeed.mnemonic_words,
    ConductorSeed.zero,
    DerivedKey.curve,
    Binding._validate_binding,
    ResolvedBinding._validate_resolved,
    ResolvedBinding.provider_trust_tier,
    ResolvedBinding.resolved_at,
    Invocation._validate_invocation,
    InvocationExecutionService.invoke,
    # The expected-effect evidence model (#57) validates its cross-field
    # digest contract through Pydantic decorator dispatch; no scanned call
    # site names the validator (same shape as Binding._validate_binding
    # above).
    ExpectedEffectEvidence._validate_evidence,
    # PersistedStore's atomic username-claim transactions (#1061). The durable
    # backend is reached from packages/hive-conductor's username_registry via
    # getattr(backend, ...) duck-typing, so no scanned call site names these
    # methods; they are the production allocation/rollback boundary, not dead
    # code.
    PersistedStore.delete_raw_with_unique_claims,
    PersistedStore.put_raw_with_unique_claims,
    # The scoped canonical Run read seam (#1152) is consumed by Hive's
    # backend (services/engine.py, services/dag_run_inspection.py), which
    # this `packages/*/src` scan does not walk.
    Container.run_reader,
    ScopedRunReader.get_runs,
    # Audit cursor reads (#358) are called through AuditLog by Hive's
    # backend/services/audit_bridge.py::page_core_audit_entries. That real
    # consumer lies outside the packages/*/src scan. Preserve the protocol
    # and all three Container-bound adapters, not a list-and-slice fallback.
    AuditLog.get_page,
    PgAuditLog.get_page,
    SqliteAuditLog.get_page,
    InMemoryAuditLog.get_page,
    # --- #102 backlog work-source (maistro.backlog) -----------------------
    # Pydantic invokes these field/model validators at runtime; static import
    # scanning cannot see decorator-based dispatch (same shape as
    # Binding._validate_binding above).
    BacklogClosure._require_non_blank_summary,
    BacklogClosure._require_resolvable_refs,
    BacklogClosure._normalize_closed_at,
    BacklogOrigin._require_non_blank,
    BacklogItem._require_non_blank,
    BacklogItem._status_is_a_defined_value,
    BacklogItem._clean_tags,
    BacklogItem._clean_dependencies,
    BacklogItem._require_positive_revision,
    BacklogItem._enforce_consistency,
    BacklogClaim._require_non_blank_identity,
    BacklogClaim._normalize_timestamps,
    BacklogEvent._require_non_blank_identity,
    BacklogEvent._normalize_at,
    # Declarative model field on BacklogItem: written by every store
    # (created_by=actor), validated at the boundary and serialized into the
    # item/event tables; vulture cannot count model_dump/INSERT serialization
    # as a read (same shape as ResolvedBinding.provider_trust_tier above).
    BacklogItem.created_by,
    # BacklogStore.extend_claim is the port's lease-extension operation,
    # conformance-pinned across all three backends
    # (packages/maistro-core/tests/backlog/test_backlog_store_conformance.py
    # :: expired-lease reclaim and claim exclusivity). Its production
    # consumers are the downstream agent/RSI loops the surface exists for;
    # within this repository no process entry point extends a lease yet.
    BacklogStore.extend_claim,
    InMemoryBacklogStore.extend_claim,
    SqliteBacklogStore.extend_claim,
    PgBacklogStore.extend_claim,
    # ParsedItem.written_block is the parse-record accessor the migration
    # round-trip suite asserts verbatim reconstruction with
    # (test_markdown_migration.py); it is the import-side twin of the
    # exporter's _render_header and is consumed outside the scanned tree by
    # the migration test suite and downstream import tooling.
    ParsedItem.written_block,
    # Workspace work campaigns (#103, SPEC-092626-1831). Pydantic invokes the
    # validators; the Actor-valued fields are serialization surface written
    # through model_dump_json and read by consumers outside this scan (the
    # HTTP API responses and the importing product's UI).
    Actor._require_identity,
    AreaRef._require_value,
    BacklogItemView._require_identity,
    CampaignDefinition._require_campaign_text,
    ControlRecord._scope_matches_kind,
    ParkEvidence._require_reason,
    CampaignDefinition.created_by,
    ControlRecord.set_by,
    ControlRecord.cleared_by,
    ItemPolicyRecord.updated_by,
    ParkRecord.parked_by,
    ParkUnpark.unparked_by,
    # The retention deletion path is resolved dynamically by
    # scripts/check-durable-table-inventory.py from
    # quality/durable-table-retention.json; no scanned call site names it.
    SqliteCampaignStore.delete_campaign,
    # Extension metering/quota public surface (#977, M9-I2). The ledger is
    # consumed at the extension seam by hosts and the test suite; no in-tree
    # src caller exists until extension identity propagation (#976) wires
    # invocation attribution, so the settlement surface
    # (register_policy/release/correct), the read/aggregation surface
    # (totals/breakdown/lineage/policy_balance) and the deployment-step
    # ensure_schema
    # are referenced as the reviewed public API they are. extension_version is
    # attribution payload validated and persisted with every usage row
    # (class-object reference mirrors the WorkingMemoryStats entries below).
    ExtensionMeter.ensure_schema,
    ExtensionMeter.totals,
    ExtensionMeter.breakdown,
    ExtensionMeter.lineage,
    ExtensionQuotaLedger.ensure_schema,
    ExtensionQuotaLedger.register_policy,
    ExtensionQuotaLedger.policy_balance,
    ExtensionQuotaLedger.release,
    ExtensionQuotaLedger.correct,
    ExtensionUsageEvent.extension_version,  # type: ignore[misc]
    # The selection entrypoint is the contract's public face (#804 persistent
    # Workspace Agent now, #50 RSI later). Consumers live outside this scan
    # until those issues land; the contract ships first by design.
    CampaignSelector.eligible_items,
    CampaignSelector.select_next,
    # Conductor identity extras (ADR-021): the package-level lazy loader is
    # part of the recoverability contract of the optional `identity` extra.
    # The loader is exercised by every `maistro.identity.ConductorSeed`-style
    # access those consumers make; it is referenced in both import spellings
    # (`identity_getattr` above and the package-qualified form here) so the
    # scanner sees the symbol whichever way a consumer reaches it.
    identity_package.__getattr__,
    # Working-memory observability snapshot (#301, ADR-082226-5104 §5): the
    # frozen stats surface is read by operators and the conformance suite
    # (stats.degraded_reason is the honest "what is not serving" field); no
    # scanned src path reads every field. The references are static scanner
    # input (this module never executes), so instance-only dataclass fields
    # are fine to name directly.
    WorkingMemoryStats.index_terms,  # type: ignore[misc]
    WorkingMemoryStats.embedded_records,  # type: ignore[misc]
    WorkingMemoryStats.degraded_reason,  # type: ignore[misc]
    # EPIC M4-E (#25): the closed evolvable-harness-component vocabulary and
    # the proposal's Pydantic model validators. Members are the serialized
    # values an optimizer's proposal carries (the same posture as the ledger's
    # schema-enum-member rule: enum members are serialized values that need
    # not appear as direct reads in package-local static analysis); the
    # validators run at proposal construction. Their in-tree consumers are the
    # #783/#822 child streams, outside this scan until those issues land.
    HarnessTargetKind.PROMPT,
    HarnessTargetKind.TOOL_SELECTION,
    HarnessTargetKind.SKILLS,
    HarnessTargetKind.MEMORY_RETRIEVAL_POLICY,
    HarnessTargetKind.PLANNING_STRATEGY,
    HarnessTargetKind.SUBAGENT_DEFINITIONS,
    HarnessTargetKind.GRAPH_TOPOLOGY,
    HarnessTargetKind.AUTHORIZED_CODE,
    HarnessEvolutionProposal._identifier_fields_are_not_blank,
    HarnessEvolutionProposal._candidate_edges_reference_candidate_nodes,
    # Eval scores as Run evidence on the canonical spine (M7-A3, #792).
    # The store write/read seam is reached by the scoring caller inside the
    # producing execution and by the #779 family-consistency reader, both
    # outside this `packages/*/src` scan; the contract ships first by design,
    # like CampaignSelector above. The Pydantic validators are invoked
    # implicitly; the enum members and fields are serialization surface
    # written through model_dump_json — `HUMAN` waits on the HITL fence
    # (M7-A5) and `MODEL_JUDGE` rides Capability → Provider → Binding.
    RunStore.record_eval_score,
    RunStore.get_eval_score,
    InMemoryRunStore.record_eval_score,
    InMemoryRunStore.get_eval_score,
    SqliteRunStore.record_eval_score,
    SqliteRunStore.get_eval_score,
    PgRunStore.record_eval_score,
    PgRunStore.get_eval_score,
    # Exact-ID lease reclaim (#2358 / #232 P2b). Protocol + three stores ship
    # ahead of the Graph adapter caller (P3a); tests exercise the seam, and
    # this packages/*/src scan does not read tests — same posture as the
    # eval-score write/read seam above.
    RunStore.reclaim_expired_attempt,
    InMemoryRunStore.reclaim_expired_attempt,
    SqliteRunStore.reclaim_expired_attempt,
    PgRunStore.reclaim_expired_attempt,
    # Owned CREATED prelaunch compensation (#2369 / #232 P2d). Wired through
    # AttemptExecutionService; the packages/*/src scan still needs the
    # protocol/backends named because the Protocol method is structural.
    RunStore.compensate_unlaunched_attempt,
    InMemoryRunStore.compensate_unlaunched_attempt,
    SqliteRunStore.compensate_unlaunched_attempt,
    PgRunStore.compensate_unlaunched_attempt,
    DurableRunExecutionStore.compensate_unlaunched_attempt,
    # Recovered logical parking (#232 P4a). Protocol + three backends; parked
    # from the reconciler wire (P4b) and the durable adapter mirror.
    RunStore.apply_recovered_attempt_disposition,
    InMemoryRunStore.apply_recovered_attempt_disposition,
    SqliteRunStore.apply_recovered_attempt_disposition,
    PgRunStore.apply_recovered_attempt_disposition,
    # Graph orphan recovery (#2417 / #232 P3b). Wired from attempt_executor;
    # protocol + backends still need naming for the packages/*/src scan.
    RunStore.recover_orphaned_attempt,
    InMemoryRunStore.recover_orphaned_attempt,
    SqliteRunStore.recover_orphaned_attempt,
    PgRunStore.recover_orphaned_attempt,
    DurableRunExecutionStore.recover_orphaned_attempt,
    EvalMethod.MODEL_JUDGE,
    EvalMethod.HUMAN,
    EvalJudge._validate_judge,
    RunEvalScore._validate_eval_score,
    RunEvalScore.raw_score,
    RunEvalScore.evidence_pointers,
    # A frozen-dataclass instance attribute (#792): named via the module
    # variable above rather than a class-object reference, which would not
    # typecheck.
    latest_by_dimension,
    # The Gauntlet seam (M4-B2, #118): IndependentTrialsGauntlet and
    # ChainedGauntlet are constructed by the embedding host (or tests) and
    # injected into LearningPromoter(gauntlet=...); no scanned call site in
    # `packages/*/src` instantiates them, the same intentionally-external
    # posture as CampaignSelector above. TrialSpec's type vocabulary lives on
    # TrialResult, which the evaluator protocol returns.
    IndependentTrialsGauntlet,
    ChainedGauntlet,
    # Learning promotion approval gate (ported from Stronghold). The promoter's
    # gated flow (LearningPromoter._check_with_gate) queues approvals and
    # consumes get_approved_ids()/mark_promoted; the admin verbs themselves are
    # the review surface for the humans approving those queued promotions —
    # exercised by tests/memory/learnings/test_approval.py and consumed by the
    # Stronghold port, both outside this packages/*/src scan. `reject`,
    # `get_pending` and `get_all` are banked in quality/vulture-baseline.json;
    # `approve` rode along unflagged only because the RSI CLI happened to bind
    # a local named `approve` to its argparse subparser (name-level matching),
    # and #110's review-verb refactor replaced that binding — so name it here,
    # explicitly, for the same reason as its siblings.
    LearningApprovalGate.approve,
    # Learning lifecycle (M4-B4, #120, SPEC-282). The revisable-learning
    # contract ships first: its in-tree consumers are its tests, and the
    # durable ledger twins plus the orchestrator/retrieval wiring that calls
    # these follow, as they did for the episodic store's dynamics. Same
    # "contract ships first by design" posture as CampaignSelector and the
    # eval-score seam above.
    InMemoryLearningLifecycle.weaken,
    InMemoryLearningLifecycle.record_contradiction,
    InMemoryLearningLifecycle.resolve_conflict,
    InMemoryLearningLifecycle.supersede,
    InMemoryLearningLifecycle.retire,
    InMemoryLearningLifecycle.evidence_for,
    InMemoryLearningLifecycle.revisions_for,
    # Goal `Rubric` as a first-class ontology kind (M7-A2, #791). The issue
    # ships persistence + ontology only — its stop condition ("Do not score
    # anything in this PR") defers the consumers to later M7 work, so the
    # store methods' callers (eval scoring, the acceptance fence) are outside
    # this `packages/*/src` scan; the contract ships first by design, like
    # CampaignSelector above. The Pydantic validators are invoked implicitly
    # at validation time; the fields are contract vocabulary (id, name,
    # weight, scale, method, evidence_required; pass/fail gate; authorship
    # provenance) serialized through model_dump_json and read by those
    # deferred consumers.
    RubricScale._at_least_one,
    RubricProvenance._pack_shape,
    RubricSemantic._dimension_consistency,
    PassFailScale.pass_value,
    PassFailScale.fail_value,
    RubricDimension.evidence_required,
    RubricGate.pass_threshold,
    RubricProvenance.authored_by,
    RubricStore.update_dimensions,
    RubricStore.instantiate_from_catalog,
    RubricStore.record_run_binding,
    RubricStore.binding_for_run,
    # Root-admission identity contracts (#1851, parent #1845): the inactive
    # contract leaf ships the types first, and production activation is a
    # separately scoped #1845 integration step — no scanned call site reads
    # these names yet, the exact "contract ships first by design" posture of
    # CampaignSelector and the learning lifecycle above. The snapshot fields
    # are validated by name in __post_init__ (a getattr loop the scanner
    # cannot see through) and consumed by the future admission backend; they
    # are named through the module variables above. format_version is the
    # decoder discriminator every record stamps via field(init=False). The
    # StrEnum members are the prospective C2 assessment vocabulary — serialized
    # values that need not appear as static reads, the same posture as the
    # HarnessTargetKind and EvalMethod members above. This is scanner input
    # only (this module never executes and ships in no wheel); it is not a
    # caller of the contract and wires nothing.
    receipt_snapshot,
    provenance_snapshot,
    format_version,
    AdmissionAssessment.MISMATCH,
    AdmissionAssessment.REPLAYED,
    AdmissionAssessment.PENDING,
    AdmissionAssessment.TAKEOVER,
    AdmissionAssessment.REPLACE_EXPIRED,
    AdmissionAssessment.LEGACY_UNRESOLVED,
    # The one governed promotion contract (M4-A9, #116; ADR/SPEC-100126-a9c4).
    # The contract ships first by design, the same posture as
    # CampaignSelector and the learning lifecycle above: its in-tree consumers
    # are its tests (tests/governance/test_promotion_contract.py), and each
    # family's store minting PromotionRecords is the spec's recorded follow-up
    # (family-mapping table, "Record adoption: follow-up"; Non-goals:
    # "migration of existing stores to the ledger"). `promote` is the only
    # sanctioned append path; `attach_effect` and `mark_reversed` are the
    # AC-6 effect-traceability and reversal surfaces those adoptions will call.
    PromotionContract.promote,
    PromotionLedger.attach_effect,
    PromotionLedger.mark_reversed,
    # Canonical public extension contract (M9-A2, #950). The context/lifecycle
    # SDK ships as the extension front door: its callers are external
    # extensions and the conformance suites that pin the contract, both
    # outside this `packages/*/src` scan — the same "contract ships first by
    # design" posture as CampaignSelector and the learning lifecycle above.
    # The runtime wiring that drives extensions from graph execution follows
    # in later M9 work (#950 scope is the contract, not its graph integration).
    ExtensionConfigView.as_dict,
    ExtensionCancellation.from_predicate,
    ExtensionCancellation.wait,
    ExtensionContext.service,
    ExtensionContext.invoke_effect,
    ExtensionContext.report_progress,
    ExtensionHost.activation_context,
    ExtensionHost.invocation_context,
    # Governed extension registry persistence (M9-B1, #952). The write side of
    # the contract ships first by design: the inspect→authorize→install flow
    # that calls `register_publisher`/`record_install` is #953 and the
    # pin/upgrade/rollback lifecycle is #954, so until those land the write
    # methods' in-tree consumers are the conformance suite
    # (packages/maistro-core/tests/extensions/). `ensure_schema` is the
    # initialization step a store consumer runs on open, reached dynamically
    # from wiring and the conformance fixture rather than a scanned call site.
    # The `maistro extensions` read commands are invoked through typer
    # dispatch, the same surface the ledger's maistro-cli-command-surface rule
    # classifies.
    ExtensionInstallStore.register_publisher,
    ExtensionInstallStore.record_install,
    InMemoryExtensionInstallStore.register_publisher,
    InMemoryExtensionInstallStore.record_install,
    SqliteExtensionInstallStore.register_publisher,
    SqliteExtensionInstallStore.record_install,
    SqliteExtensionInstallStore.ensure_schema,
    # The exact-identity read seam of the same contract: the #953 install
    # flow and the pin/upgrade/rollback lifecycle (#954) look records up by
    # full identity, while the CLI read commands filter history by name and
    # version; until those consumers land, the method's callers are the
    # conformance suite. Same contract-ships-first posture as the write
    # methods above.
    ExtensionInstallStore.get_install,
    InMemoryExtensionInstallStore.get_install,
    SqliteExtensionInstallStore.get_install,
    extensions_contract,
    # The lock-state read seam (#957): the upgrade preflight consumes the
    # whole installed set, not one extension's history. The CLI preflight
    # command is its in-tree caller (typer dispatch, same posture as the
    # other `maistro extensions` read commands); the library-level caller is
    # the #957 test suite.
    ExtensionInstallStore.all_installs,
    InMemoryExtensionInstallStore.all_installs,
    SqliteExtensionInstallStore.all_installs,
    extension_new,
    extensions_history,
    extensions_preflight,
    extensions_show,
    # The `maistro backlog` cutover lifecycle commands are invoked through
    # typer dispatch (#102), the same surface the ledger's
    # maistro-cli-command-surface rule classifies; the StrEnum members are
    # typer's --role choices, consumed by option parsing.
    backlog_import_command,
    backlog_cutover_command,
    backlog_revert_command,
    RoleChoice.viewer,
    RoleChoice.editor,
    RoleChoice.owner,
    # Deterministic extension dependency resolution (M9-C2, #956). The two
    # `maistro extensions` lock commands are typer-dispatched like the read
    # commands above. `identity_keys` is the restart-equality seam the #953
    # install flow asserts against (lock identity set == installed record
    # set); until that flow lands its callers are the resolution suites in
    # packages/maistro-core/tests/extensions/ — the same
    # contract-ships-first posture as the store seams above.
    extensions_lock,
    extensions_explain,
    LockState.identity_keys,
    # Extension operational evidence (M9-I3, #978). `record_observation` is
    # the HOST's invocation seam — health evidence is canonical precisely
    # because extensions cannot reach it; the invocation hosts that call it
    # land with the M9-E connector/adapter and M9-G sandbox runs. The store
    # twins' `append_error` records standalone classified failures (loader,
    # policy, platform) that are not tied to one invocation; its in-tree
    # consumers are the conformance suite
    # (packages/maistro-core/tests/extensions/). Same
    # contract-ships-first posture as the M9-B1/M9-C2 seams above.
    ExtensionHealthService.record_observation,
    ExtensionHealthStore.append_error,
    InMemoryExtensionHealthStore.append_error,
    SqliteExtensionHealthStore.append_error,
    # Third-party tool/Skill contracts (M9-E3, #964): the host catalog's
    # exposure and Binding seams are consumed by the products that embed
    # maistro-core (model-facing tool surface, workspace binding flows), not
    # by maistro-core itself; the maistro-core test suite is their caller in
    # this tree. Framework surface, not dead code.
    ExtensionToolCatalog.exposed_tools,
    ExtensionToolCatalog.tool_binding,
    extensions_compat,
    # Extension contract compatibility policy (M9-C1, #955). The negotiation
    # core (`negotiate`, `parse_compat_metadata`, `HostContractMetadata`,
    # `CompatibilityReport.to_dict`) is referenced by the `maistro extensions
    # compat` preflight command, so only the fail-fast form and the
    # low-level parse/version surfaces lack an in-tree caller: they are the
    # API an activating host (#953/#954) and the ext-sdk host binding
    # (#956/#957 preflight/migration reporting) call.
    ensure_compatible,
    parse_contract_range,
    parse_contract_version,
    ContractRange.parse,
    ContractVersion.__str__,
    # The closed feature-lifecycle vocabulary: the `supported` singleton is
    # exercised by HOST_FEATURES; the deprecated/removed states have no live
    # row by design (nothing is deprecated today — the first real
    # deprecation adds a table row, not new code) and are reached by tests
    # plus future policy edits. The parser is the only string→status path.
    FEATURE_DEPRECATED,
    FEATURE_REMOVED,
    parse_feature_status,
    FeatureStatus.__str__,
    CompatError,
    IncompatibleContract,
    # Connector/source SDK (M9-E2, #963). The Typer callbacks are dispatched
    # by registration, and the protocol members below are the public SDK
    # surface out-of-tree connectors implement and call — the same
    # consumed-outside-this-scan posture the core-public-api-surface ledger
    # rule records. SyncEngine.query_items routing keeps query_items called in
    # src; the rest of the SDK surface (dataclass fields, store/protocol
    # members) is exercised by the engine and the shared conformance suite.
    connectors_verify,
    connectors_describe,
    # External Agent discovery (M9-D1, #958). The registry's lifecycle API
    # ships first by design, the same contract-first posture as the M9-B1
    # store seams above: its in-tree consumers are the conformance suite
    # (packages/maistro-core/tests/a2a/test_external_agents.py), and the
    # caller that binds external delegation to canonical Runs is M9-D2
    # (#959). `refresh` is the only mutation path for changed descriptor
    # bytes (policy-evaluated broadening, `refresh_descriptor`);
    # `report_availability` records health-probe evidence;
    # `eligible_specialists` is the read the delegation binder will filter
    # through. Until #959 lands, no scanned production call site names them
    # — by construction, since discovery is deliberately decoupled from
    # invocation.
    ExternalAgentRegistry.refresh_descriptor,
    ExternalAgentRegistry.report_availability,
    ExternalAgentRegistry.eligible_specialists,
    # Tenant-scoped extension runtime state (#971, M9-G3). Configuration is
    # served over the operator API (GET/PUT /v1/extensions/state); the cache
    # and checkpoint namespaces are the host/runtime substrate — the
    # activation substrate (M9-B2's ExtensionCodeLoader hosts) and the
    # quarantine flow (#972) bind them through
    # ExtensionInstallService.extension_state, so their in-tree callers are
    # the cross-tenant noninterference suites
    # (packages/maistro-core/tests/extensions/test_org_workspace_policy.py)
    # until those hosts land. Same contract-ships-first posture as the store
    # seams above.
    ScopeBoundExtensionState.delete_config,
    ScopeBoundExtensionState.cache_set,
    ScopeBoundExtensionState.cache_get,
    ScopeBoundExtensionState.cache_delete,
    ScopeBoundExtensionState.checkpoint_save,
    ScopeBoundExtensionState.checkpoint_load,
    ScopeBoundExtensionState.checkpoint_names,
    TenantScopedExtensionState.clear_scope,
    # Pre-publication extension certification (M9-H3, #975). The
    # `maistro extensions certify` / `verify-certification` commands are
    # typer-dispatched like the lock commands above: their production caller
    # is the command wiring, their consumers the CLI conformance suite
    # (packages/maistro-core/tests/extensions/test_cli_certification.py).
    extensions_certify,
    extensions_verify_certification,
    # Governed UI/A2UI extension components (M9-F2, #967). The projection
    # contract ships first by design, the same contract-first posture as the
    # M9-B1 store seams and the M9-D1 registry above. `render_component` is
    # the single-component read the HTTP/UI seam calls (the multi-component
    # `render` already has its in-tree caller shape); its consumers are the
    # host's surface layer, outside this packages/*/src scan until the UI
    # packs land (#968). The SandboxPolicy directive fields are read through
    # the closed directive table (`to_csp` walks them via getattr), and
    # `sandbox_csp`/`permissions_required` are serialized projection surface
    # consumed by the rendering client and the host's seam executor — the
    # same posture as the ledger's schema-field rule: contract vocabulary
    # need not appear as direct scans in package-local analysis.
    SandboxPolicy.script_src,  # type: ignore[misc]
    SandboxPolicy.style_src,
    SandboxPolicy.img_src,
    RenderedComponent.sandbox_csp,  # type: ignore[misc]
    GovernedActionCall.permissions_required,  # type: ignore[misc]
    UiProjectionService.render_component,
    # Schema-driven external interaction surfaces (M3/A7, #2720). The surface
    # contract ships ahead of its external host: #2719 lands the scoped
    # non-member gateway that calls `validate_response` and `resolve_submission`,
    # and until that PR exists the consumers of these serialized projection
    # fields are the gateway's own request handling and audit path, outside this
    # packages/*/src scan. Same contract-first posture as the #967 governed UI
    # entries above — the fields are the published shape a host reads, not dead
    # vocabulary: `descriptor` is the versioned surface document, `visible_fields`
    # and `ignored_fields` are what a host logs to show that a submission could
    # not widen the surface, and `permissions_required`/`surface_sha256` are the
    # governed seam's own declaration and the anchored schema digest.
    SurfaceDocument.descriptor,  # type: ignore[misc]
    SurfaceDocument.surface_sha256,  # type: ignore[misc]
    # `is_expired` is a real method on the class rather than a declared field, so
    # this reference type-checks: no ignore belongs here.
    InteractionSurface.is_expired,
    ValidatedResponse.visible_fields,  # type: ignore[misc]
    ValidatedResponse.ignored_fields,  # type: ignore[misc]
    ExternalSubmissionCall.permissions_required,  # type: ignore[misc]
    ExternalSubmissionCall.surface_sha256,  # type: ignore[misc]
    # Extension sandbox boundary evidence (M9-G2, #970). The bounded,
    # per-identity query is the operational half of "violations are
    # attributable and visible": the M9-G4 disable/quarantine flow consumes
    # it, and until that flow lands its in-tree callers are the runner and
    # conformance suites in packages/maistro-core/tests/extensions/ — the
    # same contract-ships-first posture as the M9-B1 store seams above.
    SandboxViolationLog.violations_for,
    # Installable domain-pack contracts (M9-F1, #966). The pack contract
    # ships first by design, the same posture as the M9-B1 store seams and
    # the M9-D1 registry above: its in-tree consumers are the conformance
    # suite (packages/maistro-core/tests/extensions/test_pack_contracts.py),
    # and the Workspace-scoped activation/configuration lifecycle that drives
    # these verbs in production is M9-F3 (#968). `activate` is the disable
    # gate's reversal (new use only — nothing was deleted; named activate,
    # not enable, so the scanner's name-level matching cannot un-bank the
    # unrelated security-store `enable` rows); the three `instantiate_*`
    # methods are the gated instantiation entrypoints that compose the
    # module-level pure functions behind the registry's active check.
    InstallablePackRegistry.activate,
    InstallablePackRegistry.instantiate_graph,
    InstallablePackRegistry.instantiate_persona,
    InstallablePackRegistry.instantiate_rubric,
    # Effective-authority evidence linkage (M9-G1, #969). `with_execution_context`
    # pins a computed intersection to canonical Run evidence (run/node-run/attempt
    # ids) without mutating the digest-anchored result; its consumers are the
    # Invocation/Run wiring that lands with the M9-G2/G3 enforcement and policy
    # issues. Until then its callers are the conformance suite
    # (packages/maistro-core/tests/extensions/test_effective_authority.py) — the
    # same contract-ships-first posture as the seams above.
    EffectiveAuthority.with_execution_context,
    # Extension quarantine/suspension (M9-G4, #972). The governance service is
    # the single admission gate and the only writer of suspension state; hosts
    # call it from their invocation seams and consume decisions
    # (`AdmissionDecision.governing_state`), leases, and the TERMINATE
    # disposition policy; the EXTENSION actor kind exists to be refused. Its
    # in-tree callers are the quarantine suite
    # (packages/maistro-core/tests/extensions/test_extension_quarantine.py)
    # until host wiring lands — the same contract-ships-first posture.
    ExtensionGovernanceService.begin_invocation,
    ExtensionGovernanceService.finish_invocation,
    ExtensionGovernanceService.disable_version,
    ExtensionGovernanceService.quarantine_package,
    ExtensionGovernanceService.quarantine_publisher,
    ExtensionGovernanceService.re_enable_version,
    ExtensionGovernanceService.re_enable_package,
    ExtensionGovernanceService.re_enable_publisher,
    AdmissionDecision.governing_state,
    GovernanceDecision.suspended,
    ActorKind.EXTENSION,
    InFlightDisposition.TERMINATE,
    # Strike-tracker admin verb (M3 lockout ladder, #134). The protocol
    # (maistro.protocols.strikes) deliberately keeps `enable` off the DI seam:
    # it "exist[s] on the in-memory implementation and [is] admin surface
    # reached through other paths", and no operator console exists yet
    # (types/config.py strike_tracking_enabled documents the missing recovery
    # path). The durable twins carry reviewed ledger grants (#1172:
    # PgStrikeTracker.enable, StrikeRecoveryService.enable -- consumers outside
    # the packages/*/src scan); the in-memory verb is the same reviewed public
    # admin API, so it is named here as retained surface rather than banked as
    # unclassified debt.
    InMemoryStrikeTracker.enable,
    # Goal reconciliation control-plane mechanics (M3-D2, #806). These are
    # control metadata, not an execution authority: the canonical work they
    # name is still admitted as Goal -> Graph -> Run -> NodeRun -> Attempt.
    # The two Container ticks are operator-scheduled by ADR-019's
    # bounded/idempotent/never-self-starting pattern (the same shape as
    # recover_stranded_chat_admissions above), so no scanned in-package call
    # site drives them; the issue's activation composition is #805/#804's
    # wiring round. The store methods are the control-plane port and its two
    # durable twins, exercised by the three-backend reconciliation suite
    # (packages/maistro-core/tests/goals/) rather than by package-local code.
    # WakeReason.SAFETY_SWEEP is the serialized reason the bounded sweep
    # records; ReconciliationOutcome's two fields are the inspectable
    # "skipped a sleeping Goal" / "slept into this status" evidence callers
    # assert on. Named here as reviewed retained surface, not banked as new
    # vulture debt (a ledger floor-raise needs a separately landed grant).
    Container.sweep_goal_leases,
    Container.reconcile_goals,
    GoalReconciliationStore.cancel_goal,
    InMemoryGoalStore.cancel_goal,
    SqliteGoalStore.cancel_goal,
    GoalReconciliationStore.reconciliation_view,
    InMemoryGoalStore.reconciliation_view,
    SqliteGoalStore.reconciliation_view,
    WakeReason.SAFETY_SWEEP,
    ReconciliationOutcome.skipped_asleep,
    ReconciliationOutcome.slept_as,
    # Host-authorized delegation seam (#845): the grant mutation entry point
    # is consumed by the host and operator tooling outside this
    # packages/*/src scan (the shipped composition wires the durable authority
    # in maistro.security.sentinel.delegation_durable, whose async
    # ``add_host_grant`` provisions the same store); it is reviewed public
    # surface, not dead code. The execution-mode resolver this row used to
    # name moved to the hive-conductor adapter (services/execution_mode.py),
    # which the scan does not walk.
    InMemoryDelegationAuthority.add_host_grant,
    # Installable domain-pack contracts (M9-F1, #966). The pack contract
    # ships first by design, the same posture as the M9-B1 store seams and
    # the M9-D1 registry above: its in-tree consumers are the conformance
    # suite (packages/maistro-core/tests/extensions/test_pack_contracts.py),
    # and the Workspace-scoped activation/configuration lifecycle that drives
    # these verbs in production is M9-F3 (#968). `activate` is the disable
    # gate's reversal (new use only — nothing was deleted; named activate,
    # not enable, so the scanner's name-level matching cannot un-bank the
    # unrelated security-store `enable` rows); the three `instantiate_*`
    # methods are the gated instantiation entrypoints that compose the
    # module-level pure functions behind the registry's active check.
    InstallablePackRegistry.activate,
    InstallablePackRegistry.instantiate_graph,
    InstallablePackRegistry.instantiate_persona,
    InstallablePackRegistry.instantiate_rubric,
    # #288 scan-surface provenance: `security_scan` (maistro.skills.parser) is a
    # public content scanner, but its policy-version identity is surfaced only
    # by the HTTP scan route (packages/hive-conductor/backend/routes/skills.py),
    # which this packages/*/src scan does not walk. Whitelist the identity, not
    # a stub -- the route names the rule set a `clean` verdict was judged by.
    SKILL_SECURITY_SCAN_VERSION,
    # M4 #783's root-Agent self-edit surface. The GraphEditor's three modes
    # and the promotion door are the canonical mutation boundary the #804
    # root Agent (or a human editor) calls; the in-tree consumers today are
    # the behavioral suite
    # (packages/maistro-core/tests/graph/test_graph_editing.py), with the
    # agent-runtime wiring that invokes them per turn landing in later M4
    # work — the same ship-contract-first posture the M9 pack registry rows
    # above record. `current_reusable` is the fence that keeps Goal-scoped
    # tactical versions from resolving as reusable production material;
    # both the protocol and the reference store carry it.
    GraphEditor.apply_direct,
    GraphEditor.apply_evolve,
    GraphEditor.apply_hill_climb,
    GraphEditor.to_promotion_candidate,
    InMemoryGraphVersionStore.current_reusable,
    # The SelfEditGate's per-domain checks are the acceptance gates #783
    # names (prompt sections, tool authorization, memory contract, Warden
    # -scanned Skills, Persona confirmation); their in-tree consumers are
    # packages/maistro-core/tests/agents/test_self_edit.py plus the Turing
    # expansion suite, with per-turn tool dispatch wiring following in M4.
    # `confirmed_at` is the recorded timestamp of an explicit Persona
    # confirmation — data the audit trail reads, not dead structure.
    SelfEditGate.check_prompt,
    SelfEditGate.check_tool,
    SelfEditGate.check_memory_retrieval,
    SelfEditGate.check_skill_activation,
    SelfEditGate.check_persona,
    UserConfirmation.confirmed_at,
    # Trial and promotional entitlement policy (#2708, ADR-120726-a70e /
    # SPEC-120726-a70f). The configuration model is the decision record's
    # shipped contract: its in-tree consumers are the acceptance suite
    # (packages/maistro-core/tests/policy/test_trial_policy.py) and the
    # downstream enforcement wiring (#2715). The validator methods fire
    # through Pydantic decorator dispatch (same shape as
    # BacklogClosure._require_non_blank_summary above); the Pydantic model
    # fields are declarative configuration surface #2715 enforces at charge
    # time (same shape as BacklogItem.created_by above); the two bare names
    # are TrialEntitlement's frozen-dataclass instance fields, named through
    # the module variables above (same shape as latest_by_dimension). Named
    # here as reviewed retained surface, not banked as new vulture debt (a
    # ledger floor-raise needs a separately landed grant).
    TrialPolicyConfig._credits_positive,
    TrialPolicyConfig._per_run_cap_le_total,
    TrialPolicyConfig._coerce_tiers,
    TrialPolicyConfig.complimentary_credits,
    TrialPolicyConfig.conversion_window_days,
    TrialPolicyConfig.per_run_cap,
    TrialPolicyConfig.restricted_model_tiers,
    deactivation_reason,
    identity_id,
    # --- Trial & promotional entitlements (#2715) --------------------------
    # --- Trial & promotional entitlements (#2715) --------------------------
    # The allocation/authorization surface is the production path the
    # importing product (Stronghold signup/conversion) and the behavioral
    # suite (packages/maistro-core/tests/quota/) consume; no scanned src call
    # site exists yet, the same ship-contract-first posture as the M9 pack
    # registry rows above. `register_policy` installs a ratified
    # parameterization; `allocate`/`authorize`/`expire_due` are the
    # idempotent allocation, independent authorization and bookkeeping
    # expiry; `apply_paid_upgrade`/`apply_cancellation` are the lifecycle
    # transitions the acceptance criteria name; `grants_for` is the audit
    # read. `policy` is the ratified-parameterization read-back.
    SqliteEntitlementStore.ensure_schema,
    SqliteEntitlementStore.register_policy,
    SqliteEntitlementStore.policy,
    SqliteEntitlementStore.allocate,
    SqliteEntitlementStore.authorize,
    SqliteEntitlementStore.expire_due,
    SqliteEntitlementStore.apply_paid_upgrade,
    SqliteEntitlementStore.apply_cancellation,
    SqliteEntitlementStore.grants_for,
    budgets_for_grant,
    # The state/kind vocabularies are serialized verbatim into the grants
    # table and read back by audit tooling outside this scan (same posture
    # as the schema-enum-member rows above); the top-of-file imports are the
    # scanner-visible name references.
    EntitlementState,
    EntitlementKind,
    # Evidence conflict and receipts are the contract's error/receipt face;
    # the behavioral suite asserts them by name.
    EntitlementEvidenceConflict,
    GrantReceipt.created,  # type: ignore[misc]
    EntitlementDecision.allowed,
    EntitlementDecision.credits_microchips,
    EntitlementDecision.reason,
    EntitlementDecision.evaluated_at,  # type: ignore[misc]
    EntitlementGrant.live_at,
    EntitlementGrant.decided_at,
    EntitlementGrant.superseded_by,
    EntitlementPolicy.term_seconds,  # type: ignore[misc]
    EntitlementPolicy.credits_microchips,  # type: ignore[misc]
    EntitlementPolicy.elevated_limits,
    EntitlementPolicy.source_decision,
    ElevatedLimit.unit,  # type: ignore[misc]
    ElevatedLimit.limit,  # type: ignore[misc]
    # The API-credit exchange seam (#2891, ADR-120826-2711): sats in,
    # provider credits out, the conductor as counterparty. The protocol is a
    # declaration only — every implementation is an adapter owned by the
    # commercial product, which owns money state — and the engine's one
    # in-scan consumption point is the admission door's `balance` read
    # (maistro.container._require_exchange_balance). The remaining verbs'
    # production callers live downstream: `exchange_credits` is the agent's
    # buy action, `credit_earnings` the ADR-027 bounty / pay-per-solve /
    # pay-per-query credit, `settle_report` the conductor's reconciliation —
    # each implemented by the commercial adapter and conformed by
    # packages/maistro-core/tests/protocols/test_exchange_conformance.py,
    # the same ship-contract-first posture as the HITL, Workshop and
    # entitlement seams above. Named here as reviewed retained surface, not
    # banked as new vulture debt (a ledger floor-raise needs a separately
    # landed grant).
    CreditExchange.exchange_credits,
    CreditExchange.credit_earnings,
    CreditExchange.settle_report,
    # ShadowPriceQuote.quoted_at_ts is the quote's recorded provenance —
    # stamped at pricing time by shadow_price_quote, read by the acceptance
    # suite (packages/maistro-core/tests/quota/test_shadow_price.py) and by
    # downstream auditors of the published price, not by in-package routing
    # code (the router consumes routing_multiplier only). Same
    # write-only-in-package evidence-field posture as GrantReceipt.created
    # above.
    ShadowPriceQuote.quoted_at_ts,  # type: ignore[misc]
    # Durable privacy-safe referral attribution (M7-B5, #2717). The service
    # is the acceptance authority for turning interaction provenance into
    # one eligible attribution; its in-tree consumers today are the
    # acceptance suite
    # (packages/maistro-core/tests/workspaces/referral_attribution/), and
    # the production call sites — interaction ingestion (#2707 delivery) and
    # downstream settlement (#2723) — are separately scoped M7 work. Same
    # ship-contract-first posture as the eval-score seam above; the durable
    # stores themselves are referenced by the Container wiring
    # (maistro.workspaces.referral_attribution.wiring), so only the service
    # verbs need naming here.
    ReferralAttributionService.record_interaction,
    ReferralAttributionService.record_acquisition,
    # The policy validator is invoked implicitly by pydantic at construction
    # time — the same posture as HarnessEvolutionProposal's and the Rubric
    # validators named above.
    AttributionPolicy._require_supported_tie_breaker,
    # The derived acceptance seam over the wired store, in the same shape as
    # `Container.goal_reader` / `Container.run_reader` above: the Container
    # exposes one authority for "did this referral become one eligible
    # attribution" instead of leaving every consumer to build its own service
    # over the raw store. Its production readers are the separately scoped M7
    # deliveries — interaction ingestion (#2707) and settlement (#2723) — so
    # nothing under `packages/*/src` calls it yet; the acceptance suite
    # exercises it through `create_container`.
    Container.referral_attribution,
    # Canonical HITL reassignment (#2722 A9): one reviewer-binding rebind per
    # store port. The production caller is the Hive backend's HITL management
    # door (packages/hive-conductor/backend/routes/hitl.py), which this
    # packages/*/src scan does not walk — the same scan-surface provenance as
    # SKILL_SECURITY_SCAN_VERSION above — and the durable acceptance suite
    # (packages/maistro-core/tests/graph/durable_runs/test_hitl_reassign.py)
    # exercises each port directly. Whitelist the identity, not a stub.
    DurableRunStore.reassign_hitl,
    InMemoryDurableRunStore.reassign_hitl,
    SqliteDurableRunStore.reassign_hitl,
    CanonicalDurableRunStore.reassign_hitl,
    # The Workshop composition stack (#2861, epic #2860). The protocols and
    # their implementations are the contract surface #2862's shell/host split
    # consumes, in the same ship-contract-first posture as the referral and
    # HITL seams above: the conformance suite
    # (packages/maistro-core/tests/conformance/test_workshop_conformance.py)
    # and the consumer suite (packages/maistro-core/tests/workshop/) exercise
    # every name below through real stores; the production call sites land
    # with the shell. Whitelist the identity, not a stub.
    WorkspaceTemplateStore.list_templates,
    WorkspaceTemplateStore.delete_template,
    WidgetRegistry.register,
    WidgetRegistry.resolve,
    WidgetRegistry.registered_ids,
    WorkspaceLayoutStore.load_layout,
    WorkspaceLayoutStore.save_layout,
    CompositionRuntime.load_composition,
    CompositionRuntime.save_composition,
    CompositionRuntime.compose_adaptive,
    CompositionRuntime.resolve_widget,
    WorkspaceImporter.import_workspace,
    WorkspaceExporter.export_workspace,
    InMemoryWidgetRegistry.register,
    InMemoryWidgetRegistry.resolve,
    InMemoryWidgetRegistry.registered_ids,
    populate_widget_registry,
    InMemoryWorkspaceTemplateStore.list_templates,
    InMemoryWorkspaceTemplateStore.delete_template,
    InMemoryWorkspaceLayoutStore.load_layout,
    InMemoryWorkspaceLayoutStore.save_layout,
    SqliteWidgetRegistry.register,
    SqliteWidgetRegistry.resolve,
    SqliteWidgetRegistry.registered_ids,
    SqliteWorkspaceTemplateStore.list_templates,
    SqliteWorkspaceTemplateStore.delete_template,
    SqliteWorkspaceLayoutStore.load_layout,
    SqliteWorkspaceLayoutStore.save_layout,
    PgWidgetRegistry.register,
    PgWidgetRegistry.resolve,
    PgWidgetRegistry.registered_ids,
    PgWorkspaceTemplateStore.list_templates,
    PgWorkspaceTemplateStore.delete_template,
    PgWorkspaceLayoutStore.load_layout,
    PgWorkspaceLayoutStore.save_layout,
    WorkshopCompositionRuntime.compose_adaptive,
    WorkshopCompositionRuntime.resolve_widget,
    WorkspaceTemplateImporter.import_workspace,
    WorkspaceTemplateExporter.export_workspace,
    HOST_SURFACES,
    REGION_SIZES,
    UNAVAILABLE_REASONS,
    CompositionScope._host_pair,
    WidgetInstance.representation,
    WidgetInstance._shape_id,
    WidgetInstance._shape_widget_id,
    WidgetInstance._shape_version,
    WidgetInstance._shape_resource_type,
    WidgetInstance._shape_resource_id,
    WidgetInstance._shape_reason,
    CompositionLayout._bounded_unique,
    CompositionRecord._shape_revision,
    WidgetRegistration._shape_widget_id,
    WidgetRegistration._shape_title,
    WidgetRegistration._shape_extension_id,
    WidgetRegistration._shape_version,
    WidgetRegistration._shape_digest,
    WidgetResolution._pair,
    PackageRequirement.package_id,
    PackageRequirement._shape_package_id,
    PackageRequirement._shape_range,
    Worksurface.adaptive_slots,
    Worksurface._shape_id,
    Worksurface._shape_title,
    Worksurface._shape_widgets,
    WorkspaceTemplate.required_packages,
    WorkspaceTemplate.run_graph_document,
    WorkspaceTemplate.seed_data,
    WorkspaceTemplate._shape_template_id,
    WorkspaceTemplate._shape_name,
    WorkspaceTemplate._shape_version,
    WorkspaceTemplate._unique_surfaces,
    GitHubRepoIdentity.full_name,
    GitHubRepoIdentity.default_branch,
    GitHubIssueSummary.body_excerpt,
    GitHubChangedFile.patch_excerpt,
    GitHubLinkedPR.head_ref,
    GitHubLinkedPR.head_repo_full_name,
    GitHubLinkedPR.changed_files_count,
    GitHubCheckRun.check_run_id,
    GitHubCheckRun.check_app,
    GitHubChecksSummary.skipped_count,
    GitHubChecksSummary.cancelled_count,
    github_list_linked_prs,
    github_get_pr_checks,
)
