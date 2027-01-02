"""DI container: wires protocols to implementations.

The Container holds all wired dependencies and provides the main
request entry point via ``route_request()``.

The Conduit pipeline handles the actual request flow:
  classify → route → agent.handle → response
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, Literal, cast
from urllib.parse import urlsplit, urlunsplit

from maistro.a2a.delegate import A2ADelegator
from maistro.a2a.guest_peers import GuestPeerManager
from maistro.agents.context_builder import ContextBuilder
from maistro.agents.intents import IntentRegistry, build_intent_registry
from maistro.archive.wiring import build_archive_store
from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import (
    CapabilityEffectContext,
    binding_scope_policy,
    configure_default_effect_context,
    new_effect_context,
    release_default_effect_context,
)
from maistro.capabilities.invocation import InvocationStore as CapabilityInvocationStore
from maistro.classifier.engine import ClassifierEngine
from maistro.credentials.router import CredentialRouter
from maistro.events.consumer_cursor import LEGACY_BRIDGE_CONSUMER_ID
from maistro.events.publisher import CanonicalEventPublisher
from maistro.events.wiring import CanonicalProjection
from maistro.goals.authorization import ScopedGoalStore
from maistro.goals.reconciliation.discovery import CanonicalGoalChangeBridge
from maistro.goals.reconciliation.production import (
    FactDrivenReconciliationPolicy,
    GoalRunAdmitter,
)
from maistro.goals.reconciliation.wiring import wire_goal_reconciliation
from maistro.goals.store import GoalStore
from maistro.goals.wiring import wire_goal_store
from maistro.graph.durable_runs.canonical_store import CanonicalDurableRunStore
from maistro.graph.durable_runs.protocol import DurableRunStore
from maistro.graph.nodes.agent_spawn_harness import AgentSpawnHarnessNode
from maistro.graph.templates import GraphTemplateStore, NodeTemplateStore
from maistro.memory.context_assembly import DefaultContextAssemblyPolicy
from maistro.memory.episodic.store import InMemoryEpisodicStore
from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.learnings.extractor import ToolCorrectionExtractor
from maistro.memory.learnings.store import InMemoryLearningStore
from maistro.memory.outcomes import InMemoryOutcomeStore

# Two working-memory managers share this package (#301): the durable
# observation-log manager (projection, wired as `working_log` below) and the
# indexed hot projection's manager (hydrated from the authoritative episodic
# store, wired as `hot_working_memory` below). The alias keeps both importable
# without renaming either side's public class.
from maistro.memory.working.manager import (
    WorkingMemoryManager as HotWorkingMemoryManager,
)
from maistro.memory.working.projection import WorkingMemoryManager
from maistro.memory.working.wiring import wire_working_memory
from maistro.memory.working_graph.manager import WorkspaceWorkingMemoryManager
from maistro.memory.working_graph.wiring import (
    build_workspace_working_memory,
    working_memory_context_message,
)
from maistro.personas.wiring import PERSONA_PG_TABLES, wire_persona_store
from maistro.projects.scope_store import ProjectScopeStore
from maistro.quota.recorder import set_default_quota_tracker
from maistro.quota.tracker import InMemoryQuotaTracker
from maistro.quota.usage_log import InMemoryUsageLog, get_default_usage_log
from maistro.router.selector import RouterEngine
from maistro.runs.access import RunAuthorization
from maistro.runs.chat_admission import (
    ADMISSION_INCOMPLETE,
    EXECUTION_NEVER_STARTED,
    ChatRunAdmitter,
    chat_turn_outcome,
    failure_category,
)
from maistro.runs.chat_execution import (
    ChatAttemptExecutor,
    ChatDispatch,
    ChatDispatchUnrecorded,
)
from maistro.runs.chat_refusal import ChatTurnRefused
from maistro.runs.concurrency import RunConcurrencyExceeded
from maistro.runs.execution import ExecutionLeaseLapsed
from maistro.runs.lifecycle import RUN_TRANSITIONS, InvalidLifecycleTransition
from maistro.runs.model import (
    TERMINAL_RUN_STATUSES,
    Attempt,
    AttemptStatus,
    Run,
    RunStatus,
)
from maistro.runs.recovery_events import RecoveryEventSink
from maistro.runs.scoped_reads import ScopedRunReader
from maistro.runs.store import RunIntegrityError, RunNotFound, RunStore
from maistro.runs.wiring import (
    SPINE_PG_TABLES,
    wire_chat_admission,
    wire_execution_spine,
    wire_node_template_store,
)
from maistro.scheduling.admission import ScheduleRunAdmitter
from maistro.scheduling.store import ScheduleStore
from maistro.security._types import ANONYMOUS_AUTH
from maistro.security.gate import Gate
from maistro.security.outbound import configure_outbound_policy, configured_endpoints
from maistro.security.sentinel.authz_types import Principal
from maistro.security.task_policy import InMemoryTaskAcceptancePolicy, apply_configured_denials
from maistro.security.warden.detector import Warden
from maistro.sessions.store import InMemorySessionStore
from maistro.tasks.admission import WorkspaceRoutingAdmitter
from maistro.tasks.idempotency import TaskIdempotencyStore, wire_task_idempotency
from maistro.types.config import AgentConfig
from maistro.types.errors import AgentError, ConfigError
from maistro.workspaces.agent_delegation.store import WorkshopAgentGrantStore
from maistro.workspaces.agent_delegation.wiring import wire_workshop_agent_grant_store
from maistro.workspaces.backlog.store import BacklogItemStore
from maistro.workspaces.backlog.wiring import wire_backlog_store
from maistro.workspaces.backlog_history.store import BacklogHistoryStore
from maistro.workspaces.backlog_history.wiring import wire_backlog_history_store
from maistro.workspaces.campaigns.store import CampaignStore
from maistro.workspaces.campaigns.wiring import (
    wire_campaign_store,
    wire_in_memory_campaign_store,
)
from maistro.workspaces.referral_attribution.service import ReferralAttributionService
from maistro.workspaces.referral_attribution.store import ReferralAttributionStore
from maistro.workspaces.referral_attribution.wiring import wire_referral_attribution_store
from maistro.workspaces.store import WorkspaceStore
from maistro.workspaces.wiring import (
    DEFAULT_WORKSPACE_OWNER,
    WORKSPACE_PG_TABLES,
    wire_workspace_store,
)

if TYPE_CHECKING:
    import httpx  # type: ignore[import-not-found, unused-ignore]

    from maistro.agents.base import Agent
    from maistro.auth.oauth import (
        IdentityLinker,
        OAuth2Client,
        OAuthProviderConfig,
        SecretResolver,
        StateStore,
    )
    from maistro.capabilities.provider_adapters import ProviderAdapterCatalog
    from maistro.capabilities.registry import CapabilityRegistry
    from maistro.code_registry.execution import CodeInvoker, CodeResult
    from maistro.code_registry.registry import CodeRegistry
    from maistro.events.bus import EventBus
    from maistro.events.consumer_cursor import ConsumerCursorStore
    from maistro.events.durable_log import EventLogStore
    from maistro.events.invocations import InvocationStore
    from maistro.events.processing import HandlerCaller
    from maistro.events.trigger_store import TriggerDefinition, TriggerStore
    from maistro.extensions.catalog_service import CatalogService, InMemoryCatalogStore
    from maistro.extensions.health import ExtensionHealthService, InMemoryExtensionHealthStore
    from maistro.extensions.policy import ExtensionPolicyEngine
    from maistro.extensions.service import ExtensionInstallService
    from maistro.extensions.sqlite_health_store import SqliteExtensionHealthStore
    from maistro.extensions.store import ExtensionStore
    from maistro.extensions.tenancy import TenantScopedExtensionState
    from maistro.goals.reconciliation.reconciler import (
        PhysicalAdmitter,
        ReconciliationPolicy,
    )
    from maistro.goals.reconciliation.store import GoalReconciliationStore
    from maistro.graph.harness import HarnessAdapter
    from maistro.identity.lifecycle import (
        AgentIdentity as LifecycleIdentity,
    )
    from maistro.identity.lifecycle import (
        CapabilityToken,
        IdentityStore,
        SecretStore,
        TokenStore,
    )
    from maistro.observability.replay import RecordStore, ReplaySession
    from maistro.observability.tiers import PIIDetector
    from maistro.orchestrator.hierarchy import HarnessRegistry, HierarchicalOrchestrator
    from maistro.personas.golden import GoldenRecordStore
    from maistro.personas.store import PersonaStore
    from maistro.protocols.embeddings import EmbeddingClient
    from maistro.protocols.memory import (
        ContextAssemblyPolicy,
        EpisodicStore,
        LearningStore,
        OutcomeStore,
        SessionStore,
    )
    from maistro.protocols.prompts import PromptManager
    from maistro.protocols.quota import QuotaTracker
    from maistro.protocols.scorer import Scorer
    from maistro.protocols.strikes import StrikeTracker
    from maistro.providers.protocols import LLMProviderRegistry, LLMRouter
    from maistro.resilience.p1 import ResiliencePolicyStore
    from maistro.runs.consumption import ParkedPause, TickAccounting
    from maistro.runs.model import Attempt
    from maistro.runs.reconciliation import AttemptLifecycleReconciler
    from maistro.runs.self_improvement import RunEvaluator
    from maistro.runs.store import RunStore
    from maistro.security._types import AuditLog
    from maistro.security.sentinel.authz_types import Principal
    from maistro.security.sentinel.delegation import DelegationAuthority
    from maistro.security.sentinel.elevation import ElevationStore
    from maistro.security.sentinel.policy import Sentinel
    from maistro.skills.import_pipeline import (
        PolicyAttachmentStore,
        SkillImportRequest,
        SkillImportVerdict,
    )
    from maistro.skills.registry import InMemorySkillRegistry
    from maistro.types.agent import AgentIdentity
    from maistro.types.skill import SkillDefinition

logger = logging.getLogger("maistro.container")


def _admission_source(run: Any, key: str) -> str | None:
    value = run.provenance.get(key)
    return value if isinstance(value, str) else None


def _question_deadline(question: Any) -> datetime | None:
    if question is None:
        return None
    raw = question.payload.get("deadline")
    if not isinstance(raw, str):
        return None
    return datetime.fromisoformat(raw)


#: How many parked Runs `resume_parked_runs` will look at while trying to fill
#: its work limit. The two are different numbers: every Run parked by a failed
#: Attempt is permanently ineligible for resumption and sits in the oldest-first
#: WAITING list forever, so a scan bounded by the work limit inspects the same
#: ineligible rows every tick and never reaches a resumable one (#666 review).
RESUME_SCAN_LIMIT = 1000

#: What one parked Run's resume came to — the vocabulary of `TickAccounting`
#: (#849). "skipped" is the only outcome that is not counted as attempted.
ParkedResumeOutcome = Literal["succeeded", "failed", "parked", "skipped"]

#: How long a chat Run may sit RUNNING with no NodeRun before
#: `recover_stranded_chat_admissions` treats it as stranded rather than merely
#: slow. Generous well past any real admission-to-first-Attempt gap -- a
#: handful of awaits on the same request -- so this only ever catches a
#: genuine crash between `_admit_chat_turn` returning and
#: `ChatAttemptExecutor.execute()` persisting the turn's first NodeRun, never
#: a turn still in flight.
DEFAULT_STRANDED_ADMISSION_AGE = timedelta(minutes=5)

#: How many abandoned Attempts, and separately how many stranded chat Runs, a
#: chat turn refused at a full active-Run ceiling reclaims before asking again
#: (#1182). The operator ticks' own default, so a refused turn costs no more
#: than one scheduled tick would.
_CHAT_SLOT_RECLAIM_LIMIT = 100


def _bare_discovery_context() -> Any:
    """The contributes-nothing discovery context (#1051), lazily imported so
    the Container's module import never pulls the node package earlier than
    it already does."""
    from maistro.graph.nodes.discovery_context import default_discovery_context

    return default_discovery_context()


@dataclass
class Container:
    """Holds all wired dependencies."""

    config: AgentConfig
    router: RouterEngine
    classifier: ClassifierEngine
    quota_tracker: QuotaTracker
    learning_store: LearningStore
    learning_extractor: ToolCorrectionExtractor
    outcome_store: OutcomeStore
    session_store: SessionStore
    warden: Warden
    gate: Gate
    sentinel: Sentinel
    context_builder: ContextBuilder
    intent_registry: IntentRegistry
    # Versioned prompt persistence follows the selected relational backend (#122).
    prompt_manager: PromptManager = None  # type: ignore[assignment]
    capabilities: CapabilityRegistry = None  # type: ignore[assignment]  # wired in create_container
    episodic_store: EpisodicStore = None  # type: ignore[assignment]  # wired in create_container
    # Compatibility name retained for callers; it is the canonical scope store.
    project_store: ProjectScopeStore = None  # type: ignore[assignment]  # wired in create_container
    # Canonical execution spine (#41): the Project scope tree work is filed in,
    # the Run store that holds its execution identity, and the seam that turns a
    # directly-submitted task into a Run over a one-node Graph.
    project_scope_store: ProjectScopeStore = None  # type: ignore[assignment]
    #: Canonical Workspace identity and membership (#516). The Workspace the
    #: scope tree above hangs off: `project_scope_store` has had a durable
    #: backend since #132 while the thing its `workspace_id` names had none,
    #: so the only Workspaces that survived a restart were the Conductor's own.
    workspace_store: WorkspaceStore = None  # type: ignore[assignment]
    #: The live Persona is a Workspace product context, stored beside the
    #: Project tree rather than in a second product-specific ownership store.
    persona_store: PersonaStore = None  # type: ignore[assignment]
    #: Append-only BacklogItem history (#101), on the Project store's backend.
    #: References canonical Goals/Runs; never an execution authority itself.
    backlog_history_store: BacklogHistoryStore = None  # type: ignore[assignment]
    #: Durable home for Workspace work campaigns and their operator controls
    #: (#103, SPEC-092626-1831). SQLite-backed when the deployment selected
    #: SQLite, so pin-next / pause / exclude / human-only survive a restart
    #: (AC-5); in-memory with a loud warning otherwise, because PostgreSQL
    #: campaign tables are not part of the schema yet.
    campaign_store: CampaignStore | None = None
    #: The canonical Goal store (`maistro.goals`, #1572) on the deployment's
    #: selected backend — the ontology owner of the shared Goal concept.
    #: Raw (id-addressed) on purpose: authorization is not the store's job,
    #: it lives in the `goal_reader` seam below, over the canonical Workspace
    #: authorization path (#1150).
    goal_store: GoalStore = None  # type: ignore[assignment]  # wired in create_container
    #: Durable referral provenance/attribution records (#2717, M7-B5), on the
    #: deployment's selected backend. Raw store on purpose: the acceptance
    #: rules (one attribution per customer, no self-referral, expiry) live in
    #: `ReferralAttributionService`, reached through the `referral_attribution`
    #: seam below — or constructed directly by a consumer that publishes its
    #: own tenant policy over this same store.
    referral_attribution_store: ReferralAttributionStore = None  # type: ignore[assignment]  # wired in create_container
    #: Workspace-scoped Workshop Agent delegation grants (#2882), on the
    #: deployment's selected backend. Raw store on purpose: grant and revoke
    #: re-decide Workspace ADMINISTER inside the store, and admission under a
    #: grant is the canonical Run admission seam
    #: (`maistro.runs.store_boundary.RunStoreBoundary`) — the boundary is
    #: handed this store, so a revoked delegation refuses admission and
    #: resumption immediately. Delegation is authority only: the agent itself
    #: is M3 (#804), and unattended use still needs signed capability-chain
    #: verification, which no grant here asserts.
    workshop_agent_grant_store: WorkshopAgentGrantStore = None  # type: ignore[assignment]  # wired in create_container
    #: Server-held delegation keys (#3373). None when deployment key material
    #: is absent, which keeps delegated admission refused.
    delegation_custody: Any = None
    #: Workspace/Project-scoped BacklogItems (#98), on the Project store's backend.
    backlog_store: BacklogItemStore = None  # type: ignore[assignment]

    @property
    def goal_reader(self) -> ScopedGoalStore:
        """The principal-carrying Goal seam over `goal_store` (#1572).

        Derived rather than stored — it wraps two stores this Container
        already wires, so a second stored object would be a second thing to
        keep in step. Workspace membership decides who may read or mutate a
        Goal, and a foreign Goal answers like a missing one. What
        `run_reader` is to `run_store`, this is to `goal_store`.
        """

        return ScopedGoalStore(self.goal_store, self.workspace_store)

    @property
    def referral_attribution(self) -> ReferralAttributionService:
        """The referral acceptance authority over `referral_attribution_store`.

        Derived rather than stored, the same way `goal_reader` is over
        `goal_store`: it wraps a store this Container already wires with the
        policy version this build publishes, so "did this referral become one
        eligible attribution" has a single answer instead of one per caller
        (#2717). A caller that publishes a different tenant policy constructs
        `ReferralAttributionService` over the same store with that policy —
        the store, not the service, is the durable thing here.
        """

        return ReferralAttributionService(self.referral_attribution_store)

    #: Durable log-as-context for repeated autonomous work (#301, M4-H): the
    #: append-only per-Workspace observation log and the disposable working
    #: graphs projected over it (ADR-082226-5104 §5-6). Rides the SQLite pool
    #: like campaigns; in-memory with a loud warning otherwise, because a log
    #: that dies with the process is not the durable context the epic asks for.
    #: Distinct from `working_memory` below (#776): that seam projects chat
    #: context from the episodic/Run stores; this one owns the durable
    #: observation log itself. Same ADR, not the same substrate.
    working_log: WorkingMemoryManager | None = None
    run_store: RunStore = None  # type: ignore[assignment]
    #: The product read seam over `run_store` (#1152): Workspace membership
    #: decides who may read a Run tree, and foreign ids answer like missing ones.
    run_reader: ScopedRunReader = None  # type: ignore[assignment]
    # Routing rather than bound: one Conductor process serves every Workspace
    # its users belong to, so the Workspace is chosen per submission (#158).
    # `config.workspace_id` remains the default for a submission that names none.
    task_admitter: WorkspaceRoutingAdmitter = None  # type: ignore[assignment]
    #: The seam a chat turn is admitted through (#131). Separate from the task
    #: admitter because the two have different retention: a task's Run is kept
    #: as long as its receipt, a chat turn's is swept behind a small window.
    chat_admitter: ChatRunAdmitter = None  # type: ignore[assignment]
    #: Where a Graph definition comes from when a Run is not trivial work — a
    #: schedule firing, or anything else that instantiates a drawn topology
    #: rather than a one-node stand-in (#132). Optional in the same way the rest
    #: of the spine is: a Container built directly, without `create_container`,
    #: still routes requests — it just cannot resolve a template.
    template_store: GraphTemplateStore | None = None
    #: Durable home for reusable NodeTemplate definitions (#556). The
    #: GraphTemplate half has had one since #145; without this one a Node's
    #: `source_template` named a version nothing could resolve after a restart,
    #: so SPEC-081226-bb3a AC-12 held for only one of the two template
    #: families. Optional exactly as `template_store` is, and for the same
    #: reason: a Container built directly still routes requests.
    node_template_store: NodeTemplateStore | None = None
    #: Durable graph execution over the canonical spine (#44). A
    #: `DurableRunStore` in interface only: Run, NodeRuns and Attempts are the
    #: `run_store`'s rows and the Graph continuation is persisted beside them,
    #: so a graph Run resolves through `GET /v1/runs/{id}` and appears in
    #: `list_by_status` like every other Run. Optional the same way the rest of
    #: the spine is -- a Container built directly still routes requests.
    graph_run_store: DurableRunStore | None = None
    #: Per-cycle bounded-discovery context (#1051). The host product supplies
    #: its own implementation (Hive's Workspace config, budgets and fresh
    #: Persona/user-model/Goal reads); the default provides nothing, so
    #: discovery nodes then run context-free — Bindings still gate every
    #: fetch. A Container-owned field so the resolver hands the node the same
    #: instance every other authority comes from.
    discovery_context: Any = field(default_factory=lambda: None)
    #: Domain services graph hook steps resolve (#94). Empty until the
    #: composition root provides one; hook steps fail closed without theirs.
    hook_services: Any = field(default_factory=lambda: _new_hook_services())
    #: Durable home for Schedule definitions and their fire cursors (#231).
    #: The live scheduler reads it, so an occurrence claim survives a restart
    #: and two replicas share one cursor instead of keeping private ones.
    schedule_store: ScheduleStore = None  # type: ignore[assignment]
    #: The seam that turns a due schedule into canonical Runs (#231). Built
    #: here rather than by each caller for the reason `task_admitter` and
    #: `chat_admitter` are: a producer that constructs its own admitter is a
    #: producer with its own idea of what admission means, which is what the
    #: canonical spine exists to stop. `None` when there is no template store,
    #: because an admitter that cannot resolve a template cannot admit.
    schedule_admitter: ScheduleRunAdmitter | None = None
    #: Stable admission identity for task submission (#1176). On the backend
    #: tier the spine chose, so a retry reconciles across a restart or a
    #: replica handoff the same way the Runs it names survive. `None` only for
    #: a Container built by hand that never wired it — submission then behaves
    #: exactly as before, minting a receipt per call.
    task_idempotency: TaskIdempotencyStore | None = None
    #: Task acceptance policy (#2315). Consulted by ``TaskQueue.submit`` before
    #: any claim, receipt or Run exists; ``deny_agent`` is how an operator
    #: names a (user, agent) pair that may not submit work. Wired as the
    #: in-memory policy so the control is live on the admission path; a
    #: deployment swaps in a durable backend at this one field.
    task_acceptance_policy: Any = field(default_factory=lambda: None)
    #: Delegation dependencies (#147). Read by `build_node_resolver`, which is
    #: what makes them admissible under ADR-082426-6201 — that ADR retired
    #: `a2a_broker` for having no reader, and check-wiring-reads.py enforces the
    #: difference rather than trusting this comment.
    a2a_delegator: Any = None
    guest_peers: Any = None
    context_assembly_policy: ContextAssemblyPolicy = None  # type: ignore[assignment]
    #: Per-Workspace working-memory projection (#776, ADR-082226-5104): the
    #: disposable graph the persistent Workspace Agent's chat turns read
    #: graph-backed context from. Never authoritative and never an
    #: authorization path — the block a turn receives is projected from the
    #: turn's Run's own Workspace and carries canonical durable references;
    #: degradation arrives as an explicit health state, not silence.
    #: ``None`` for a Container built by hand: those dispatch exactly as
    #: before, the seam adds context, it never gates a turn.
    working_memory: WorkspaceWorkingMemoryManager | None = None
    agents: dict[str, Agent] = field(default_factory=dict)
    audit_log: AuditLog | None = None
    conduit: Any = None
    #: The SQLite connection, when that backend is selected.
    db_pool: Any = None
    #: The session store's own SQLite connection (#327), when this container
    #: opened one. It is a second connection because the session store is the
    #: only one that holds a transaction across several statements, so it
    #: cannot share `db_pool`; it is this container's to close on the same
    #: terms (`holds_db_pool`), never the store's.
    session_conn: Any = None
    #: The schedule store's own SQLite connection (#1199), on the same terms
    #: as `session_conn`: `SqliteScheduleStore` holds a `BEGIN IMMEDIATE`
    #: across its read and write, so it cannot share `db_pool` with the other
    #: spine stores without colliding with, or rolling back, their open
    #: transactions.
    schedule_conn: Any = None
    #: The BacklogItem history journal's own SQLite connection (#101), on the
    #: same terms as `session_conn` and `schedule_conn`: the journal holds a
    #: `BEGIN IMMEDIATE` across its sequence read and its insert, and the
    #: spine stores sharing `db_pool` — `ClaimingSqliteRunStore` foremost —
    #: commit and roll back on their own locks' cadence, so a journal
    #: transaction paused between read and insert would be committed or
    #: discarded by a sibling while `append` reported success.
    history_conn: Any = None
    #: The asyncpg pool, when PostgreSQL is selected. Separate from `db_pool`
    #: because the two are different objects with different APIs, and code that
    #: branches on "is a database configured" needs to know which.
    pg_pool: Any = None
    #: Whether this container took `pg_pool` from the shared registry. False for
    #: a pool the caller supplied: `aclose()` releases what it took and leaves
    #: the rest, and closing a caller's pool out from under it is the
    #: mirror-image bug of leaking one (#335, ADR-082926-730d).
    #:
    #: Named `holds`, not `owns`, because the registry owns the pool. Two
    #: containers built from one DSN get the same object, so "the one that
    #: opened it closes it" would take the pool out from under the other; the
    #: pool closes when the last holder releases it (Codex, #335).
    holds_pg_pool: bool = False
    #: Whether this container opened the SQLite connections (`db_pool`,
    #: `session_conn` and `schedule_conn`). Same rule as `holds_pg_pool`:
    #: `aclose()` closes what it opened and leaves a connection the caller
    #: supplied for its owner (#1161). One flag for all three, because they
    #: were opened by the same `_wire_sqlite_backend` call and there is no
    #: other way one of them came to exist.
    holds_db_pool: bool = False
    #: Set by `aclose()`, so a second call does not close a pool twice.
    closed: bool = False
    # Agent-harness DAG node adapters (dispatch/poll/cancel), keyed by
    # harness_type (e.g. "rsi_cycle"). Empty by default -- see
    # _wire_harness_adapters for why this container never auto-populates
    # "rsi_cycle" itself.
    harness_adapters: dict[str, HarnessAdapter] = field(default_factory=dict)
    spawn_harness_node: AgentSpawnHarnessNode = None  # type: ignore[assignment]
    # Canonical governed capability-effect boundary (#55): the Binding and
    # Invocation authorities this container's effect nodes resolve against.
    # Owned per-container so a deployment registers Bindings on the context its
    # own nodes consume, instead of mutating a process-global default no
    # application populated. Absence of a registered Binding stays a hard
    # refusal; wiring the context grants nothing on its own.
    capability_effects: CapabilityEffectContext = None  # type: ignore[assignment]  # wired in create_container
    # Registered provider-adapter packages (M9-E1, #961): the catalog this
    # container composed and published as the process default. Held so close()
    # withdraws exactly this container's catalog (identity-checked), the way
    # capability_effects is released; adapters add destinations to the one
    # governed egress, never a second process-wide authority.
    provider_adapter_catalog: Any = None
    # Shared quota usage log for any node/hook that needs one (e.g.
    # RsiQuotaPaceTriggerNode via build_node_resolver). Defaults to the
    # process-wide singleton (quota/usage_log.py) so this container and any
    # caller using build_node_resolver's standalone default share state.
    usage_log: InMemoryUsageLog = field(default_factory=get_default_usage_log)
    #: Durable write-behind owner for the SQLite usage log, when configured.
    #: Callers may flush it periodically via `flush_usage_log()`; `aclose()`
    #: performs the shutdown flush. `None` means the deployment chose an
    #: ephemeral backend; health reports that mixed mode rather than implying
    #: quota-rate accounting survives restart.
    usage_log_persistence: Any = None
    #: True when the relational stores run on SQLite's in-memory database
    #: (pathless `sqlite://`): the store classes are the durable twins, but
    #: the backing database evaporates with the process, so health must
    #: report them as restart-ephemeral rather than durable (#72).
    stores_memory_backed: bool = False
    #: Where `resume_parked_runs`' next scan of each parked status resumes.
    #: In-process and deliberately not durable: losing it on restart costs one
    #: lap back to the oldest page, which is where a fresh process would start
    #: anyway. What it must not do is stay at zero forever (#666 review).
    _resume_scan_offsets: dict[RunStatus, int] = field(default_factory=dict)
    #: Next parked-Run scan offset for `retry_interrupted_runs`. Separate from
    #: the resume scan so one tick cannot hide rows from the other.
    _interrupted_scan_offsets: dict[RunStatus, int] = field(default_factory=dict)
    #: Task executor used to retry an interrupted task Run. The server installs
    #: the same callable the task runner uses. Absent, a task retry asks.
    interrupted_task_executor: Any = None
    #: Provider name → reconciliation adapter. An unclear Invocation is checked
    #: with its adapter before the retry decision. No adapter means the Run asks.
    provider_reconciliation_adapters: dict[str, Any] = field(default_factory=dict)
    # Wired in create_container (P1 resilience, ADR-066).
    resilience_policies: ResiliencePolicyStore = None  # type: ignore[assignment]
    # Durable events (ADR-086): bus bridge + log/trigger/invocation stores.
    event_bus: EventBus = None  # type: ignore[assignment]
    # Canonical Event authority shared by governed effects and recovery. The
    # publisher wraps the exact EventStore selected by the effect context and
    # projects each inserted Event onto `event_bus`, so the durable log bridge
    # and legacy triggers/subscribers keep observing recovery facts.
    canonical_event_publisher: CanonicalEventPublisher = None  # type: ignore[assignment]
    # Recovery dispositions (#2468) announce through the same canonical
    # authority: the sink `create_container` builds over
    # `canonical_event_publisher`, injected into the abandoned-Attempt and
    # terminal-Attempt replay reconcilers so their dispositions persist
    # through the backend-selected EventEnvelope store before the legacy bus
    # observes them as a downstream projection. `None` only on a hand-built
    # Container with no canonical publisher; those sweeps keep the
    # legacy-only projection (`_recovery_events`), never a second authority.
    recovery_event_sink: RecoveryEventSink | None = None
    durable_event_log: EventLogStore = None  # type: ignore[assignment]
    # Replayable canonical-Envelope -> durable-log projection (#2506): the
    # per-stream replay cursor (registered at the canonical watermark,
    # claimed under a lease, advanced under a fence) and the poison
    # bookkeeping for events whose log append keeps failing. `None` only on
    # a hand-built Container; then `process_durable_events` keeps the
    # bridge-only ingress and cannot heal a failed bridge append.
    canonical_projection: CanonicalProjection | None = None
    trigger_store: TriggerStore = None  # type: ignore[assignment]
    invocation_store: Any = None
    handler_invocation_store: InvocationStore = None  # type: ignore[assignment]
    handler_caller: HandlerCaller = None  # type: ignore[assignment]
    # Durable replay cursor for the legacy-event bridge (#1163): a claim
    # lease + fencing token so of several replicas that might tick
    # `process_durable_events` at once, only the lease holder re-scans this
    # round. `_durable_events_holder` identifies this Container instance as
    # a lease holder across repeated ticks/renewals.
    consumer_cursor_store: ConsumerCursorStore = None  # type: ignore[assignment]
    _durable_events_holder: str = field(default_factory=lambda: uuid.uuid4().hex)
    # Goal reconciliation control plane (M3 #806): the one durable store of
    # Goal rows, claim/lease fences, wake facts and admissions, plus the
    # #805-owned decision policy. ``create_container`` composes the production
    # decide-half: the fact-driven policy consults a claimed Goal and the
    # ``GoalRunAdmitter`` fulfils a run admission as one canonical QUEUED Run
    # bound to the Goal (``goal_reconciliation_admitter``). ``None`` only on a
    # hand-built Container: without a policy the Container still reclaims
    # lapsed leases (``sweep_goal_leases``) but never decides, so no admission
    # semantics are invented here.
    goal_reconciliation_store: GoalReconciliationStore = None  # type: ignore[assignment]
    goal_reconciliation_policy: ReconciliationPolicy | None = None
    goal_reconciliation_admitter: PhysicalAdmitter | None = None
    # LLM provider registry + cost-aware router (SPEC-070226-cb8d).
    provider_registry: LLMProviderRegistry = None  # type: ignore[assignment]
    llm_router: LLMRouter = None  # type: ignore[assignment]
    # Compatibility adapters all cross this one canonical model boundary.
    model_chat_binding: Any = None
    model_chat_egress: Any = None
    model_chat_client: Any = None
    model_access: Any = None
    # Self-improvement evaluation of finished Runs (ADR-122826-b452).
    run_evaluator: RunEvaluator | None = None
    # Observability record/replay + PII tier routing (ADR-055).
    record_store: RecordStore = None  # type: ignore[assignment]
    pii_detector: PIIDetector = None  # type: ignore[assignment]
    # Identity lifecycle (ADR-084).
    # None when the `identity` extra is not installed (see create_container).
    identity_store: IdentityStore | None = None
    token_store: TokenStore | None = None
    secret_store: SecretStore | None = None
    # Hierarchical orchestration across foreign harnesses (ADR-101).
    harness_registry: HarnessRegistry = None  # type: ignore[assignment]
    hierarchy: HierarchicalOrchestrator = None  # type: ignore[assignment]
    # Personas golden records (SPEC-192).
    golden_record_store: GoldenRecordStore = None  # type: ignore[assignment]
    # Skill import pipeline (ADR-083).
    skill_registry: InMemorySkillRegistry = None  # type: ignore[assignment]
    policy_attachment_store: PolicyAttachmentStore = None  # type: ignore[assignment]
    # Signed code registry + its governed execution harness (ADR-069, #59).
    # Reachable-by-design from `invoke()` — wiring them here is what connects
    # the code-registry modules to a process entry point.
    code_registry: CodeRegistry = None  # type: ignore[assignment]
    code_invoker: CodeInvoker = None  # type: ignore[assignment]
    # OAuth (ADR-059): state + identity-link stores; clients via oauth_client().
    oauth_state_store: StateStore = None  # type: ignore[assignment]
    identity_linker: IdentityLinker = None  # type: ignore[assignment]
    # Elevation grants (SPEC-247 / ADR-068 §D). Held here as well as inside
    # Sentinel so a future request/confirm surface has somewhere to persist a
    # cleared grant; Sentinel reads the same instance.
    elevation_store: ElevationStore = None  # type: ignore[assignment]
    # Strike ladder (SPEC-012 / security/gate.py). None unless
    # config.security.strike_tracking_enabled -- see create_container.
    strike_tracker: StrikeTracker | None = None
    strike_recovery: Any = None
    # One durable cursor identifies this reactor consumer across restarts. The
    # authoritative position lives in the consumer-cursor store (#1163); this
    # field is the in-process view of what this container's last tick advanced.
    durable_event_cursor: int = 0
    # Governed extension install lifecycle (#953, M9-B2). Process-lifetime
    # in-memory records until the B1 signing/identity substrate (#952) lands;
    # this is a records-and-authority store, never an execution authority.
    # Typed as the store protocol: a host may prewire
    # ``extension_install_service`` over any conforming store, and
    # ``ensure_extension_install_service`` synchronizes this field from that
    # service so every reader observes the one canonical record.
    extension_install_store: ExtensionStore | None = None
    extension_install_service: ExtensionInstallService | None = None
    # Organization/Workspace extension policy + tenant-scoped runtime state
    # (#971, M9-G3). The default engine configures nothing, which leaves the
    # machine's behavior unchanged while still recording decision evidence.
    extension_policy_engine: ExtensionPolicyEngine | None = None
    extension_runtime_state: TenantScopedExtensionState | None = None
    # Extension operational views (#978, M9-I3): health evidence, operator
    # decisions, and the projection facade over the SAME install store —
    # never a second lifecycle authority, only a read/projection layer.
    # Health evidence and operator decisions are durable-admission state:
    # create_container wires the SQLite twin whenever it owns a SQLite
    # connection, so a quarantine/disable survives restart instead of the
    # held extension flipping back to ready.
    extension_health_store: InMemoryExtensionHealthStore | SqliteExtensionHealthStore | None = None
    extension_health_service: ExtensionHealthService | None = None
    # Private organizational extension catalog (#979). In-memory catalog per
    # organization until a durable backend is configured.
    catalog_store: InMemoryCatalogStore | None = None
    catalog_service: CatalogService | None = None

    def __post_init__(self) -> None:
        if self.conduit is None:
            from maistro.conduit import Conduit as ConduitPipeline

            self.conduit = ConduitPipeline(self)
        if self.capabilities is None:
            from maistro.capabilities.bootstrap import default_capability_registry

            self.capabilities = default_capability_registry()

    async def flush_usage_log(self) -> None:
        """Flush durable SQLite usage snapshots when that layer is configured.

        Recording remains synchronous on the quota hot path; callers that own a
        response boundary can await this method at a checkpoint or shutdown.
        """
        if self.usage_log_persistence is not None:
            await self.usage_log_persistence.snapshot(self.usage_log)

    async def _flush_usage_log_on_shutdown(self) -> None:
        """Flush the usage log during `aclose`, without failing the shutdown.

        The final flush of the write-behind `SqliteUsageLog` (#1204): a
        container wired with `usage_log_persistence` must not drop the events
        recorded since the last periodic snapshot just because the process is
        going down. Idempotent by the durable event identity, so a shutdown
        racing a periodic flush cannot double-persist. A failure here must not
        block the rest of the shutdown, which is why the exception is only
        logged.
        """
        try:
            await self.flush_usage_log()
        except Exception:
            logger.exception("container: the usage log did not flush cleanly")

    async def aclose(self) -> None:
        """Release what this container took. Idempotent.

        Only what it took: a pool the caller supplied stays open, because the
        caller still holds it and closing it here would turn a shutdown into a
        broken caller (#335, ADR-082926-730d). Until this existed nothing
        released a pool at all, which is why a leak had no symptom short of the
        server running out of connection slots.

        Releasing rather than closing: the pool belongs to the registry and may
        be shared with another container built from the same DSN, so it closes
        when the last holder lets go (Codex, #335).

        SQLite follows the same ownership rule (#1161): the connections this
        container opened -- `db_pool`, the session store's `session_conn`, the
        schedule store's `schedule_conn` and the history journal's
        `history_conn`, all from one `_wire_sqlite_backend` call -- are closed
        here, each exactly once, and a connection the caller supplied stays
        the caller's.
        aiosqlite's `close()` drains the operations still queued on its worker
        thread before releasing the database, so a durable write a store has
        already issued completes rather than being dropped by the shutdown;
        what a store issues *after* this returns fails loudly on the closed
        connection instead. Unlike the pool there is no registry: the
        connections were opened for this container alone, so they close here
        rather than at a last-holder release -- and a connection left unclosed
        is worse than a leaked pool slot, because aiosqlite's worker thread is
        a non-daemon thread that blocks interpreter exit.
        """
        if self.closed:
            return
        # Marked closed before the await, so a release that raises does not
        # leave the container looking open and invite a second attempt at a pool
        # that is already going down.
        self.closed = True
        release_default_effect_context(self.capability_effects)
        if self.provider_adapter_catalog is not None:
            from maistro.capabilities.provider_adapters import release_default_adapter_catalog

            release_default_adapter_catalog(self.provider_adapter_catalog)
        if self.working_log is not None:
            # Release the working-memory graphs the container took (#301):
            # they are process-local caches over the durable observation log,
            # so shutdown drops the graphs and never the log they were
            # hydrated from — the same lossless-by-construction rule eviction
            # follows.
            self.working_log.release_projections()
        await self._flush_usage_log_on_shutdown()
        if self.holds_pg_pool and self.pg_pool is not None:
            from maistro.persistence import forget_pool, release_pool

            try:
                await release_pool(self.pg_pool)
            except Exception:
                logger.exception("container: the PostgreSQL pool did not close cleanly")
                # The registry must not keep handing out a pool whose close
                # failed half way: a later `get_pool` for that DSN would return
                # something unusable, and the failure would surface as a query
                # error far from here.
                forget_pool(self.pg_pool)
            finally:
                self.pg_pool = None
                self.holds_pg_pool = False
        if self.holds_db_pool:
            await self._close_owned_sqlite_connections()

    async def _close_owned_sqlite_connections(self) -> None:
        """Close the four SQLite connections this container opened.

        Four connections, one ownership decision (#327, #1199, #101): the
        session, schedule and history stores' connections were opened by
        the same `_wire_sqlite_backend` call, so one flag governs all of
        them. A close that raises must not strand the others, and must not
        leave the container looking open (``closed`` is already True, so no
        retry re-enters).
        """
        for connection in (
            self.db_pool,
            self.session_conn,
            self.schedule_conn,
            self.history_conn,
        ):
            if connection is None:
                continue
            try:
                # Drains queued operations before releasing: writes the
                # stores already issued complete (aiosqlite, Connection.close).
                await connection.close()
            except Exception:
                logger.exception("container: the SQLite connection did not close cleanly")
        # Gone either way: aiosqlite's close() spends the connection even
        # when it raises, so a field still naming it would advertise a
        # connection the next user would find dead.
        self.db_pool = None
        self.session_conn = None
        self.schedule_conn = None
        self.history_conn = None
        self.holds_db_pool = False

    @staticmethod
    def _chat_actor_principal(auth: Any) -> str | None:
        principal = getattr(auth, "user_id", None) or getattr(auth, "username", None) or None
        if principal is not None:
            principal = str(principal).strip() or None
        return principal

    async def _chat_run_authorization(self, auth: Any) -> RunAuthorization | None:
        """Build the Run admission identity from the authenticated caller.

        Returns None only for the anonymous fallback: an identity-free turn
        has no authenticated evidence, so admission keeps the legacy
        actor-string path instead of minting a Principal that dresses
        "anonymous" up as an authenticated identity. A real caller's
        authorization carries its Workspace/Project scope and its principal,
        so the store enforces the scope and owned-agent checks (#1152) rather
        than copying one string into actor, initiator, and acting.
        """
        if auth is None or auth is ANONYMOUS_AUTH:
            return None
        principal = self._chat_actor_principal(auth)
        if principal is None or self.chat_admitter is None:
            return None
        workspace_id, project_id = await self.chat_admitter.admission_scope()
        return RunAuthorization(
            workspace_id=workspace_id,
            project_id=project_id,
            # The chat completions boundary authenticates human callers
            # (bearer -> AuthenticatedPrincipal); delegated execution rides on
            # `acting_principal`, which admission resolves from the Graph's
            # agent, never from this string.
            authenticated_principal=Principal(id=principal, kind="human"),
        )

    def _resolve_chat_auth(self, auth: Any) -> Any:
        """Evaluate an identity-free turn as the role-less anonymous principal.

        The fail-closed table (ADR-072726-0d6b, #1165) is armed even when it is
        empty -- it denies. The Agent tool seam also denies every tool call made
        with `auth=None`, so an identity-free turn is routed as the anonymous
        principal: its tool calls are then decided by the table (which grants
        the role-less principal nothing unless an operator says otherwise)
        rather than refused for want of an identity. Armed-control enforcement
        lives in one place: `_require_auth_while_armed`.
        """
        self._require_auth_while_armed(auth)
        if auth is not None:
            return auth
        return ANONYMOUS_AUTH

    async def route_request(
        self,
        messages: list[dict[str, Any]],
        *,
        auth: Any = None,
        session_id: str | None = None,
        request_id: str | None = None,
        intent_hint: str = "",
        run: Run | None = None,
    ) -> dict[str, Any]:
        """Route one chat turn, admitting and terminalizing its Run.

        `run`, if given, is a Run the caller has already admitted and this
        method adopts instead of admitting a second — closed here exactly as
        one admitted here would be. It exists for a caller that must name the
        Run *before* the answer exists: `/v1/chat/completions` puts it in a
        response header, and a streaming response's headers are sent before the
        first byte, so it cannot wait for a return value.

        Passing a Run this container's store does not know about is the caller's
        error; nothing here checks, because the check would be a store read on
        every turn to catch a mistake that is not reachable from within one
        process.
        """
        auth = self._resolve_chat_auth(auth)

        if run is None:
            run = await self._admit_chat_turn(
                messages,
                auth=auth,
                session_id=session_id,
                request_id=request_id,
                intent_hint=intent_hint,
                dispatch_pending=True,
            )

        try:
            dispatch = await self._prepare_chat_dispatch(
                run, messages, auth=auth, session_id=session_id, intent_hint=intent_hint
            )
            result: dict[str, Any] = await self._execute_chat_turn(run, messages, dispatch)
        except ChatDispatchUnrecorded as exc:
            # The turn was answered and the spine could not say so (#1108). The
            # answer goes back as it is -- never through a second dispatch --
            # and the Run stays open on purpose: closing it COMPLETED would
            # cascade the NodeRun the failed write left RUNNING into a terminal
            # state the reconciler then refuses to repair, turning recoverable
            # evidence into a Run that claims an outcome its own record cannot
            # back. Left RUNNING, it is exactly the state the canonical recovery
            # authorities read: an unrenewed lease is reclaimed by
            # `recover_abandoned_attempts`, and a COMPLETED Attempt under a
            # RUNNING NodeRun is what `AttemptLifecycleReconciler` re-derives
            # the logical record from -- the same handoff `_close_chat_run`
            # already makes when its own write fails.
            logger.warning(
                "chat turn %s was answered but could not be recorded as an Attempt; "
                "its Run is left open for recovery",
                exc.run_id,
                exc_info=True,
            )
            # Past the dispatch gap in the other direction: the Run stays open
            # for recovery, unshielded, so once its lease lapses the retention
            # window treats it as the stall it is.
            self._release_chat_dispatch(run)
            result = exc.response
        except ExecutionLeaseLapsed:
            # The heartbeat stopped the turn at the lapse bound (#2678): the
            # Attempt stays active on its lapsed lease for the reclaimer, so
            # the generic net below would terminalize a Run recovery must
            # own -- FAILED for an ordinary exception, CANCELLED for the
            # cancellation it is deliberately not. Leave the Run open, and
            # unshield it like the unrecorded-answer path: the dispatch gap
            # is past, and once the lease is lapsed the retention window
            # should treat the stalled Run as reclaimable. The typed failure
            # travels; recovery owns the outcome.
            self._release_chat_dispatch(run)
            logger.warning(
                "chat turn %s stopped at the lease lapse bound; its Run is left open for recovery",
                run.run_id,
            )
            raise
        except BaseException as exc:
            # Attempt reconciliation already owns cancellation, so a client
            # disconnect observes CANCELLED rather than being reinterpreted as
            # FAILED by this outer product boundary. Other failures retain the
            # existing sanitized failure category.
            cancelled = isinstance(exc, asyncio.CancelledError)
            error = {True: None, False: failure_category(exc)}[cancelled]
            await self._close_chat_run(run, error=error, cancelled=cancelled)
            raise
        else:
            await self._close_chat_run(run, result=chat_turn_outcome(result))
        # Additive. The OpenAI-compatible shape a caller parses is untouched;
        # `run_id` is the handle for anyone who wants to follow the turn
        # through the canonical spine.
        result["run_id"] = run.run_id
        return result

    async def _prepare_chat_dispatch(
        self,
        run: Run,
        messages: list[dict[str, Any]],
        *,
        auth: Any,
        session_id: str | None,
        intent_hint: str,
    ) -> ChatDispatch:
        """Project context once before starting any physical Attempt."""
        # Working memory (#776): the turn's Run names its Workspace, so the
        # graph-backed context block is projected from that Workspace's own
        # projection and from nowhere else. It rides in as a system message
        # ahead of the turn — never a user turn, so it is not Warden-scanned
        # as input, not session-transcribed, and never replaces the client's
        # message shape. It is context for the answering agent only: the
        # Conduit passes it around the gate scan and the classifier, so
        # projected memory neither becomes scanned input nor reclassifies the
        # turn (#142). Degradation is rendered into the block, so the agent
        # sees the state of its working memory instead of a confident blank;
        # durable truth is untouched either way.
        working_block = await working_memory_context_message(
            self.working_memory, run.workspace_id, messages
        )
        context_messages = (working_block,) if working_block is not None else ()

        async def _dispatch() -> dict[str, Any]:
            dispatched: dict[str, Any] = await self.conduit.route_request(
                messages,
                auth=auth,
                session_id=session_id,
                intent_hint=intent_hint,
                context_messages=context_messages,
                # The Run names this turn for the session store, so a second
                # Attempt under the same Run appends nothing rather than
                # writing the user's message again (#327, ADR-083026-5fab).
                turn_id=run.run_id,
            )
            return dispatched

        return _dispatch

    def _require_auth_while_armed(self, auth: Any) -> None:
        """Refuse an unauthenticated turn while a caller-keyed control is armed.

        An armed security control that cannot run is worse than an unarmed
        one: the operator believes it is enforcing. Both controls this
        container can arm are keyed on the caller's identity --
        Gate.process_input derives user_id from auth and skips every strike
        path when it is empty (security/gate.py:62,64,102), and a permission
        table grants by the caller's roles. The Agent tool seam denies every
        tool call made without auth (#1165), so an armed table fails closed
        rather than open -- but an armed strike tracker would still record
        nothing, silently, and an operator's grants would never apply to a
        caller the turn cannot name.

        Refusing here costs nothing at the shipped defaults (empty table, no
        tracker -> this never fires) and converts a silent no-op into an
        unmissable error for anyone who opts in. That is the same defect
        class this container's permission table was fixed for; it should not
        reappear one level up.
        """
        if auth is not None or not (self.sentinel._permission_table or self.strike_tracker):
            return
        armed = []
        if self.sentinel._permission_table:
            armed.append("sentinel permission table")
        if self.strike_tracker:
            armed.append("strike tracking")
        msg = (
            f"route_request() called without auth while {' and '.join(armed)} "
            f"{'are' if len(armed) > 1 else 'is'} armed. These controls key on "
            "the caller identity, so they would silently enforce nothing. "
            "Pass an AuthContext, or disable them in config.security."
        )
        raise AgentError(msg)

    async def _execute_chat_turn(
        self,
        run: Run | None,
        messages: list[dict[str, Any]],
        dispatch: ChatDispatch,
    ) -> dict[str, Any]:
        """Route the turn as a physical Attempt under its Run (#223).

        A turn with no Run, or no store to record its Attempt in, is refused
        with `ChatTurnRefused` rather than dispatched ungoverned (#1108 owner
        decision, amending ADR-082326-c126). So is any spine failure before
        the dispatch started -- a Run deleted underneath the turn, a Graph
        that is not the one node a turn admits, or the store being down --
        because nothing reached the model and the caller can retry.
        `route_request` closes the Run on the way out.

        The executor raises `ChatDispatchUnrecorded` when the spine failed
        *after* the model answered, carrying that answer; it travels through
        here untouched, because what to do with a Run whose record is short is
        the caller's decision, and a second `dispatch()` is never it.
        """
        if run is None or self.run_store is None:
            raise ChatTurnRefused("chat turn has no canonical Run to execute under")
        executor = ChatAttemptExecutor(self.run_store)
        dispatched = False

        async def _tracked() -> dict[str, Any]:
            nonlocal dispatched
            dispatched = True
            return await dispatch()

        try:
            return await executor.execute(run.run_id, messages, _tracked)
        except ChatDispatchUnrecorded:
            raise
        except Exception as exc:
            # Decided by whether the dispatch started, not by the exception
            # class. The dispatch itself can raise a `RunIntegrityError` (a
            # stale fence inside the agent), and a driver error before the
            # Attempt is no less pre-dispatch for being unwrapped.
            if dispatched:
                raise
            raise ChatTurnRefused("chat turn could not be recorded as an Attempt") from exc

    async def _admit_chat_turn(
        self,
        messages: list[dict[str, Any]],
        *,
        auth: Any = None,
        session_id: str | None = None,
        request_id: str | None = None,
        intent_hint: str = "",
        dispatch_pending: bool = False,
    ) -> Run:
        """Admit this turn as a canonical Run, or refuse it (#1108).

        A turn that cannot get its canonical Run -- no admitter wired, or
        admission failing -- raises `ChatTurnRefused` so the door answers a
        retryable 503 and nothing reaches the model (owner decision
        2026-09-23, amending ADR-082326-c126). A full active-Run ceiling
        (#1182) is re-raised as `RunConcurrencyExceeded` instead: that is
        backpressure, which the door answers with 429. Whatever admission already
        persisted is compensated first, so the refusal strands nothing.

        `dispatch_pending` says a dispatch follows in this process: the Run is
        shielded from the retention window until the turn closes, so the
        window cannot evict it in the gap between admission and its first
        Attempt. Only the dispatching seam sets it. An admission-only caller
        leaves it False, because a Run nobody will dispatch is a stall, and
        stalls are exactly what the window exists to forget.
        """
        if self.chat_admitter is None:
            raise ChatTurnRefused("no chat admitter is wired, so the turn cannot get a Run")
        authenticated = auth is not None
        auth = self._resolve_chat_auth(auth)
        run: Run | None = None
        try:
            admitter = self.chat_admitter
            principal = self._chat_actor_principal(auth)
            # Built inside the admission failure net: a boundary that cannot
            # resolve its scope refuses the turn (503) like any other
            # admission failure, rather than admitting on the legacy path.
            authorization = await self._chat_run_authorization(auth) if authenticated else None
            try:
                run = await admitter.admit(
                    messages,
                    session_id=session_id,
                    request_id=request_id,
                    intent_hint=intent_hint,
                    known_task_types=self.config.task_types,
                    actor_principal_id=principal,
                    authorization=authorization,
                )
            except RunConcurrencyExceeded:
                # The slots may be held by turns a crashed process left behind,
                # which no successful admission will ever sweep. Reclaim once,
                # then ask again; a ceiling still full of live turns refuses.
                if not await self._reclaim_stranded_chat_slots():
                    raise
                run = await admitter.admit(
                    messages,
                    session_id=session_id,
                    request_id=request_id,
                    intent_hint=intent_hint,
                    known_task_types=self.config.task_types,
                    actor_principal_id=principal,
                    authorization=authorization,
                )
            # Two hops: a Run is born CREATED and the lifecycle has no edge
            # from there to RUNNING. Queued is momentarily true here — the turn
            # is admitted and about to be dispatched — rather than a fiction
            # invented to satisfy the table.
            await self.run_store.transition_run(run.run_id, RunStatus.QUEUED)
            if dispatch_pending:
                # Marked while the Run is still QUEUED, with no await between
                # the QUEUED write and this mark, so there is no observable
                # moment where the Run is RUNNING, Attempt-less, and unshielded
                # — the retention window could otherwise not tell a turn about
                # to dispatch from a stalled admission. Released when the turn
                # closes. An admission-only caller never marks, so its
                # abandoned Runs stay evictable.
                self.chat_admitter.mark_dispatch_pending(run.run_id)
            return await self.run_store.transition_run(run.run_id, RunStatus.RUNNING)
        except asyncio.CancelledError:
            # The client disconnected mid-admission. Without the shield the
            # compensating write would be aborted by the same cancellation it
            # exists to clean up after — the `_close_chat_run` shield's reason,
            # one step earlier in the turn.
            await asyncio.shield(self._cancel_incomplete_admission(run, admission_failed=True))
            self._release_chat_dispatch(run)
            raise
        except RunConcurrencyExceeded:
            # Backpressure, not an admission outage (#1182): the door answers
            # it with 429, not the 503 a `ChatTurnRefused` gets.
            raise
        except Exception as exc:
            logger.warning("chat turn could not be admitted as a Run", exc_info=True)
            await self._cancel_incomplete_admission(run, admission_failed=True)
            self._release_chat_dispatch(run)
            raise ChatTurnRefused("chat turn could not be admitted as a Run") from exc

    async def _reclaim_stranded_chat_slots(self) -> int:
        """Free active root-Run slots held by dead turns (#1182); say how many.

        The recovery halves of the two ticks an operator schedules, run on
        demand when a chat turn meets a full ceiling -- a deployment that
        schedules neither (maistro-server) would otherwise stay locked out for
        good. Both are bounded, idempotent and judged by a lease or an age,
        never by this request, so a live turn on another replica is never
        reclaimed. Recovery is housekeeping: its failure leaves the refusal
        standing.
        """
        try:
            return await self._reclaim_abandoned_attempts(
                now=None, limit=_CHAT_SLOT_RECLAIM_LIMIT
            ) + await self._recover_stranded_chat_runs(now=None, limit=_CHAT_SLOT_RECLAIM_LIMIT)
        except Exception:
            logger.warning("chat slot reclamation failed", exc_info=True)
            return 0

    async def _cancel_incomplete_admission(
        self, run: Run | None, *, admission_failed: bool = False
    ) -> None:
        """Compensate a failed admission without cancelling newly started work.

        An admission write may commit RUNNING and lose its response. The
        admission caller knows it did not hand this Run to dispatch, and may
        offer that state too. Other callers preserve the pre-RUNNING rule.
        The store atomically rechecks the observed state and NodeRun absence;
        a concurrent dispatch or lifecycle change defeats cancellation.
        """
        if run is None:
            return
        try:
            current = await self.run_store.get_run(run.run_id)
            if current is None or current.status in TERMINAL_RUN_STATUSES:
                return
            if current.status not in (RunStatus.CREATED, RunStatus.QUEUED) and not (
                admission_failed and current.status is RunStatus.RUNNING
            ):
                return
            if await self.run_store.cancel_unstarted_chat_run(current, error=ADMISSION_INCOMPLETE):
                await self._sweep_chat_runs()
        except Exception:
            logger.warning(
                "stranded chat Run %s could not be compensated", run.run_id, exc_info=True
            )

    async def _close_chat_run(
        self,
        run: Run | None,
        *,
        error: str | None = None,
        result: dict[str, Any] | None = None,
        cancelled: bool = False,
    ) -> bool:
        """Terminalize a chat turn's Run, whichever way the turn ended.

        A Run left RUNNING is what recovery scans read as a process that died,
        so the one thing this must not do is leave the turn open — including
        when the turn ended by raising, and including when the request itself
        is cancelled. The write is shielded for that last case: `CancelledError`
        is not an `Exception`, so without the shield a client disconnecting
        during this await would abort the transition and leave behind exactly
        the false "died here" signal the shield exists to prevent.

        Returns whether the terminal state this closure owed is durable. False
        means the terminal write failed and was not retried here — there is no
        chat-private retry queue or sweep (#1170's stop condition). What is
        left behind is the handoff, not a wound: the physical Attempt and its
        NodeRun are already durable by the time this runs, the un-terminalized
        Run is exactly the state the canonical recovery authorities read (an
        expired lease is reclaimable by `recover_abandoned_attempts`; terminal
        physical facts under a non-terminal Run are what Run reconciliation
        re-derives), and a caller that must know whether cleanup landed reads
        this instead of parsing logs. A closure failure never replaces the
        turn's own answer or exception.
        """
        if run is None:
            return True
        self._release_chat_dispatch(run)
        if cancelled and (error is not None or result is not None):
            raise ValueError("cancelled chat closure cannot carry error or result")
        if cancelled:
            target = RunStatus.CANCELLED
        elif error is not None:
            target = RunStatus.FAILED
        else:
            target = RunStatus.COMPLETED
        try:
            await asyncio.shield(self._terminalize(run.run_id, target, result, error))
        except Exception:
            logger.warning("chat Run %s could not be terminalized", run.run_id, exc_info=True)
            return False
        await self._sweep_chat_runs()
        return True

    def _release_chat_dispatch(self, run: Run | None) -> None:
        """Drop the Run's dispatch shield once the turn is closing.

        The shield exists for the gap between admission and the turn's first
        Attempt; closure is past that gap in both directions — the Run
        terminalizes here, or (dispatch unrecorded, #1108) stays open for
        recovery with a lease that expires like any other. Housekeeping, on
        the same terms as the sweep it protects: a failed release is logged,
        never raised — it must not replace the turn's own outcome.
        """
        if run is None or self.chat_admitter is None:
            return
        try:
            self.chat_admitter.release_dispatch_pending(run.run_id)
        except Exception:
            logger.warning("chat dispatch shield release failed", exc_info=True)

    async def _sweep_chat_runs(self) -> None:
        """Trim terminal chat Runs after the canonical seam closes one."""
        if self.chat_admitter is None:
            return
        try:
            await asyncio.shield(self.chat_admitter.sweep())
        except Exception:
            # Retention is housekeeping and must not replace the turn's answer.
            logger.warning("chat Run retention sweep failed", exc_info=True)

    async def _terminalize(
        self,
        run_id: str,
        target: RunStatus,
        result: dict[str, Any] | None,
        error: str | None,
    ) -> None:
        """Move the Run to its terminal state, resuming it first if parked.

        A failed or timed-out Attempt parks its NodeRun, and a Run with no
        other active node parks too (#143) — so a chat turn whose dispatch
        raised arrives here WAITING. WAITING has no edge to COMPLETED or
        FAILED, deliberately: parked work is waiting for a decision, and
        declaring it finished without one would erase the choice.

        For a chat turn the decision is already made and is not a retry — the
        turn is over. So the Run is resumed and then terminalized, which is the
        same two-hop `tasks/admission.py` makes for the same reason. Doing it
        the same way in both places is the point: two entry points onto one
        spine must not grow two ideas of what a parked Run means.
        """
        current = await self.run_store.get_run(run_id)
        if current is not None and current.status in TERMINAL_RUN_STATUSES:
            if current.status is target:
                return
            raise RunIntegrityError(
                f"chat Run {run_id!r} already terminalized as {current.status.value!r}; "
                f"cannot rewrite it as {target.value!r}"
            )
        if (
            current is not None
            and current.status is RunStatus.WAITING
            and target not in RUN_TRANSITIONS[RunStatus.WAITING]
        ):
            await self.run_store.transition_run(run_id, RunStatus.RUNNING)
        await self.run_store.transition_run(run_id, target, result=result, error=error)

    async def process_durable_events(self, *, limit: int = 100) -> int:
        """Tick the durable-event loop (ADR-086): log -> triggers -> handlers.

        Advances and persists the container's replay cursor (#1163); safe to
        call repeatedly (idempotent invocations dedupe redelivery) and safe
        to call from more than one replica at once.

        The tick first replays the canonical-Envelope -> durable-log
        projection (#2506): canonical Events a bridge append failed after
        their canonical commit become durable log rows here, through the
        log's source-`event_id` dedupe, before the legacy pass below
        dispatches them. Healing is therefore reachable only through this
        ordinary production tick — never a direct bus emit or a test-only
        repair call.

        The cursor is a resume optimisation, not the correctness backstop --
        that is `InvocationStore.claim` (ADR-082426-82c7: "the occurrence is
        the claim, not the cursor"). What `consumer_cursor_store.claim` adds
        is: of several replicas that might tick this at once, only the lease
        holder re-scans/redispatches this round, so the rest do not redo
        (idempotent, but wasted) work. The durable position is written only
        after `process_events_batch` returns -- i.e. only once every event up
        to it has a terminal invocation on every matching trigger -- so a
        crash between "processed" and "cursor written" costs at most a replay
        of already-settled, already-idempotent work; it never skips an event
        still in flight. Nor does it skip an event whose id the log handed
        out but has not committed yet: the position stops just below the
        first hole the log has not proven terminally absent -- see
        `_gap_safe_position`. The same
        settled position is also acknowledged on the log itself
        (`EventLogStore.acknowledge_replay`, #836), so the per-consumer
        replay cursor stored beside the events stays truthful for readers
        of the log.

        Both writes are fenced through the primary cursor (#2511): the
        acknowledgement on the log is written only after `advance` accepted
        this holder's token, and its position is re-read from the cursor
        store rather than assumed from this tick's batch -- so a lease taken
        over between the two writes can only ever publish a position the
        authoritative cursor already accepted, never this holder's rejected
        or stale one. A rejected `advance` (the lease lapsed and was
        reclaimed mid-tick) acknowledges nothing and claims no progress: the
        tick reports the authoritative position instead. Both writes remain
        monotonic and neither is the correctness backstop -- that is
        `InvocationStore.claim` -- so a crash between them costs a replay of
        already-settled, idempotent work, never a skip.
        """
        lease = await self.consumer_cursor_store.claim(
            LEGACY_BRIDGE_CONSUMER_ID, holder=self._durable_events_holder
        )
        if lease is None:
            # Another replica currently holds the tick lease; ticking anyway
            # would only repeat work its lease already covers this round.
            return self.durable_event_cursor

        from maistro.events.processing import project_canonical_events

        # Projection pass first (#2506): canonical Events the bridge failed to
        # append become log rows now, so the legacy pass below dispatches the
        # healed occurrence in the same tick. Its own per-stream leases make
        # the pass shared across replicas, and the log's source-id dedupe
        # makes a row the bridge did write come back unchanged — never a
        # second occurrence.
        if self.canonical_projection is not None:
            from maistro.events.publisher import canonical_log_append_kwargs

            outcome = await project_canonical_events(
                projection_store=self.canonical_projection.projection_store,
                event_store=self.capability_effects.event_store,
                event_log=self.durable_event_log,
                failure_store=self.canonical_projection.failure_store,
                append_kwargs=canonical_log_append_kwargs,
                holder=self._durable_events_holder,
                limit=limit,
            )
            if outcome.projected or outcome.dead_lettered:
                logger.info(
                    "Canonical-log projection healed %d event(s), dead-lettered %d, "
                    "across %d stream(s) this tick",
                    outcome.projected,
                    outcome.dead_lettered,
                    outcome.streams_scanned,
                )

        from maistro.events.processing import process_events_batch

        batch = await process_events_batch(
            self.durable_event_log,
            self.trigger_store,
            self.handler_invocation_store,
            self.handler_caller,
            after_id=lease.position,
            limit=limit,
        )
        new_cursor = await self._gap_safe_position(batch.cursor, batch.holes)
        if new_cursor > lease.position:
            advanced = await self.consumer_cursor_store.advance(
                LEGACY_BRIDGE_CONSUMER_ID,
                fencing_token=lease.fencing_token,
                position=new_cursor,
            )
            if not advanced:
                # The lease lapsed mid-tick and another replica took it over
                # (#2511): the canonical cursor refused this holder's write.
                # Acknowledging the rejected position on the log -- whose
                # `event_replay_cursors` row carries no fencing token of its
                # own -- or reporting it as local progress would publish a
                # cursor position the authority explicitly declined. The
                # truthful answer is the authoritative position, whatever the
                # new holder has made it; the events this tick settled stay
                # settled in the InvocationStore and the new holder re-derives
                # them idempotently from there.
                settled = await self.consumer_cursor_store.current_position(
                    LEGACY_BRIDGE_CONSUMER_ID
                )
                logger.warning(
                    "durable-event cursor advance rejected: fencing token stale; "
                    "reporting authoritative position %s instead of attempted %s",
                    settled,
                    new_cursor,
                )
                self.durable_event_cursor = settled
                return settled
            # The primary advance accepted this holder's token, so the stored
            # position is at least `new_cursor` (the write is monotonic).
            # Re-read it rather than assuming `new_cursor`: a lease takeover
            # between this advance and the acknowledgement below must not let
            # an obsolete holder publish its own position onto the log (#2511)
            # -- the log's `event_replay_cursors` row has no fencing token, so
            # deriving the acknowledged position from the authoritative cursor
            # is what keeps the secondary view inside what the primary
            # explicitly accepted. The log's own replay acknowledgement (#836)
            # records the same settlement keyed to this consumer, so
            # `get_replay_cursor` answers from the store the events live in
            # rather than only from the bridge's separate cursor store. The
            # gap-safe position is what was advanced, not the raw batch
            # cursor: a hole is not settled yet, and no acknowledgement may
            # claim otherwise.
            settled = await self.consumer_cursor_store.current_position(LEGACY_BRIDGE_CONSUMER_ID)
            await self.durable_event_log.acknowledge_replay(LEGACY_BRIDGE_CONSUMER_ID, settled)
            self.durable_event_cursor = settled
            return settled
        self.durable_event_cursor = new_cursor
        return new_cursor

    async def _gap_safe_position(self, cursor: int, holes: tuple[int, ...]) -> int:
        """The highest position this tick may persist without skipping an event.

        `holes` are ids below `cursor` that the log did not return (see
        `ProcessedBatch` — every missing id of a run, not just its first). On
        PostgreSQL an id can be allocated by an append that has not committed
        yet; persisting past it would drop that event from every later
        ``id > position`` read. The position therefore stops just below the
        first hole the log has not **proven terminally absent**
        (`EventLogStore.prove_holes_absent`): durable database evidence that
        the allocating transaction ended without committing and that no
        future transaction can ever make the id visible. Each missing id is
        proven on its own — proof that one id of a run rolled back says
        nothing about its neighbours, which may still be in flight. Elapsed
        time never authorizes crossing a hole — a transaction can hold an
        allocated id past any timeout and still commit (#2509) — so a hole
        without evidence pins the cursor for as long as it is unproven. A
        hole that fills is simply not reported next tick, so the event is
        read and dispatched then; every event above the cap was already
        dispatched this tick and is redelivered idempotently until the cap
        lifts.
        """
        if not holes:
            return cursor
        absent = await self.durable_event_log.prove_holes_absent(holes)
        for hole in holes:
            if hole not in absent:
                return hole - 1
        return cursor

    def node_resolver(self) -> Callable[[str, Any], Any]:
        """The production node resolver, wired from this Container's authorities.

        One place builds it so every production consumer — the admitted-Run
        sweep, the parked-Run resume, and a product reading it off the
        Container — resolves node kinds against the same Container-owned
        instances (#1193). `graph_run_store` is what `agent.synth_dag` files
        its child Run into; without it the resolver refuses that kind rather
        than constructing one that would report success for nothing.
        """
        return build_node_resolver(
            harness_adapters=self.harness_adapters,
            usage_log=self.usage_log,
            a2a_delegator=self.a2a_delegator,
            guest_peers=self.guest_peers,
            agents=self.agents,
            run_store=self.run_store,
            # The inbound A2A warden and the security audit log (#1137): the
            # delegate node scans peer-controlled payloads at the canonical
            # boundary and records verdicts beside the canonical audit trail,
            # so resolver-composed delegation carries the same policy the
            # rest of the Container is wired with.
            warden=self.warden,
            audit_log=self.audit_log,
            effect_context=self.capability_effects,
            graph_run_store=self.graph_run_store,
            provider_registry=self.provider_registry,
            llm_router=self.llm_router,
            discovery_context=self.discovery_context,
            # The Container-owned capability slot registry (#2405): required
            # by the reconstructible `infra.approval_gated_action` node, which
            # re-resolves its infra_action provider live on resume instead of
            # trusting an admission-time closure. Unwired containers keep the
            # registry the Container itself lazily boots.
            capability_registry=self.capabilities,
            graph_template_store=self.template_store,
            hook_services=self.hook_services,
        )

    async def recover_abandoned_attempts(
        self, *, now: datetime | None = None, limit: int = 100
    ) -> int:
        """Tick the crash-recovery sweep (ADR-082526-b36a). Returns how many settled.

        The counterpart to `process_durable_events`, and deliberately the same
        shape: a bounded, idempotent tick an operator schedules, rather than a
        background task the Container starts on its own. A Container that swept
        on a timer would make importing the library start work, which
        `maistro-core` does not do (ADR-019).

        Settles Attempts whose holder stopped renewing its lease. Attempts
        created without a TTL are never touched, so a deployment that has not
        opted into leases sees this do nothing.

        Each reclaimed Attempt is carried through the canonical lifecycle seam
        (#462): reconciliation with the ``RECOVERED`` cause parks the NodeRun
        ``WAITING`` and parks its Run, which is the disposition b36a promised
        and the sweep previously stopped short of — a reclaimed Attempt whose
        NodeRun stayed ``RUNNING`` forever was durable state still claiming
        work was in flight. Both halves are idempotent, so a crash between
        them heals on any later reconcile of the same Attempt rather than
        needing this tick to be atomic — including a crash between the
        physical reclaim and that first reconciliation (#1863 / #232 P5a): the
        replay half re-finds a typed RECOVERED Attempt its NodeRun still shows
        ``RUNNING`` for, so the stranded Run is parked on the next tick
        instead of waiting for a reconcile that would never come.

        The tick also refreshes the recovery-visibility gauges (#338): how
        many Runs are non-terminal, and how old the oldest one is.
        """
        from maistro.observability.metrics import (
            non_terminal_runs,
            oldest_non_terminal_run_age_seconds,
        )

        reclaimed = await self._reclaim_abandoned_attempts(now=now, limit=limit)
        reconciled = await self._reconcile_unreconciled_terminal_attempts(now=now, limit=limit)
        open_runs, oldest_created_at = await self.run_store.non_terminal_run_stats()
        non_terminal_runs.set(open_runs)
        moment = now if now is not None else datetime.now(UTC)
        age = (moment - oldest_created_at).total_seconds() if oldest_created_at else 0.0
        oldest_non_terminal_run_age_seconds.set(max(age, 0.0))
        return reclaimed + reconciled

    async def sweep_goal_leases(self, *, now: datetime | None = None, limit: int = 16) -> int:
        """Tick Goal claim/lease recovery (M3 #806). Returns how many reclaimed.

        The fourth tick beside `process_durable_events`,
        `recover_abandoned_attempts` and `execute_admitted_runs`, and the
        same shape: bounded, idempotent, operator-scheduled, never
        self-starting (ADR-019). A Goal claim whose holder stopped renewing
        it is released and the Goal is marked due for the bounded safety
        sweep, so a dead reconciler's fence cannot pin a Goal forever.

        Deliberately policy-free: lease reclamation is pure fence mechanics,
        so it runs with or without a `goal_reconciliation_policy` — exactly
        like `recover_abandoned_attempts` needs no retry policy to settle a
        lapsed Attempt lease.
        """
        reclaimed = await self.goal_reconciliation_store.reclaim_expired(
            now if now is not None else datetime.now(UTC), limit
        )
        return len(reclaimed)

    async def reconcile_goals(self, *, now: datetime | None = None, limit: int = 16) -> int:
        """Tick the Goal reconciliation sweep (M3 #806). Returns passes decided.

        Runs the bounded sweep — lapsed leases, missed wakes, due sleeps —
        under the #805-owned `goal_reconciliation_policy`. ``create_container``
        composes the production policy and the `GoalRunAdmitter`, so a
        production decision is fulfilled as one canonical QUEUED Run bound to
        the Goal; a hand-built Container without a policy returns 0 and
        decides nothing — the mechanics never invent what a reconciliation
        decision means, so activation is composition, not a default. Wakes
        recorded meanwhile stay durable pending facts, and
        `sweep_goal_leases` keeps the fences honest regardless.
        """
        if self.goal_reconciliation_policy is None:
            return 0
        from maistro.goals.reconciliation import GoalReconciler

        reconciler = GoalReconciler(
            self.goal_reconciliation_store,
            self.goal_reconciliation_policy,
            # The same process identity that holds the durable-event cursor
            # lease: one identity per Container for every cross-process fence.
            holder=self._durable_events_holder,
            admitter=self.goal_reconciliation_admitter,
        )
        outcomes = await reconciler.sweep(
            now if now is not None else datetime.now(UTC), limit=limit
        )
        return sum(1 for outcome in outcomes if outcome.decided)

    async def _reclaim_abandoned_attempts(self, *, now: datetime | None, limit: int) -> int:
        """Settle Attempts whose lease lapsed; the recovery half of the tick."""
        from maistro.observability.metrics import recovered_attempts_total
        from maistro.runs.reconciliation import AttemptLifecycleReconciler
        from maistro.runs.recovered_disposition import RecoveredDispositionRefused
        from maistro.runs.store import RunIntegrityError

        reclaimed = await self.run_store.reclaim_expired_attempts(now=now, limit=limit)
        if reclaimed:
            # The canonical sink `create_container` wired (#2468): the sweep's
            # dispositions persist through the backend-selected EventEnvelope
            # store first and only then reach the legacy bus as a downstream
            # projection of the persist-first publisher. A Container built
            # without a canonical publisher still sweeps, projecting on its
            # bare bus; the events are how the decision becomes inspectable,
            # not how it is made.
            reconciler = AttemptLifecycleReconciler(
                self.run_store,
                events=self._recovery_events(),
                source="maistro.container.recover_abandoned_attempts",
            )
            for attempt in reclaimed:
                try:
                    await reconciler.reconcile(attempt)
                except (RunIntegrityError, RecoveredDispositionRefused):
                    # The Attempt is already settled; a NodeRun that never left
                    # CREATED/QUEUED (or another path terminalized concurrently)
                    # is not this sweep's to rewrite (#232 P4a refusal table).
                    logger.warning(
                        "reclaimed Attempt %s could not be reconciled",
                        attempt.attempt_id,
                        exc_info=True,
                    )
            recovered_attempts_total.inc(len(reclaimed))
            logger.info("recovered %d abandoned Attempt(s)", len(reclaimed))
        return len(reclaimed)

    def _recovery_events(self) -> RecoveryEventSink | None:
        """The authority the recovery reconcilers announce dispositions through (#2468).

        The composition root's `CanonicalRecoveryEventSink` persists each
        disposition through the one backend-selected EventEnvelope store and
        only then projects it onto the legacy bus, so repeated sweeps cannot
        mint a second canonical identity for the same logical recovery fact.
        A hand-built Container with no canonical publisher keeps its
        legacy-only projection: there is no canonical store behind it to
        persist through, and none is invented here.
        """
        sink = self.recovery_event_sink
        # A sink captured at composition time can go stale when a recovery
        # replica swaps ``run_store`` (crash-window harnesses do this to model
        # a restart on an independent pool). Re-bind to the live store through
        # the canonical publisher when that happens, so the Run lookup and the
        # persisted disposition agree with the store being recovered. The
        # publisher is the one durable authority; the sink is only its adapter.
        if sink is not None:
            runs = getattr(sink, "_runs", None)
            if runs is None or runs is self.run_store:
                return sink
        if self.canonical_event_publisher is not None:
            from maistro.runs.recovery_events import CanonicalRecoveryEventSink

            return CanonicalRecoveryEventSink(self.run_store, self.canonical_event_publisher)
        if sink is not None:
            return sink
        return self.event_bus

    async def _latest_reconcilable_completed_attempt(
        self, node_run_id: str, *, moment: datetime
    ) -> Attempt | None:
        """The latest COMPLETED Attempt of this NodeRun, if recovery may settle it.

        A terminal Attempt a crash interrupted is recoverable only when no
        sibling Attempt still executes the NodeRun under an unexpired lease --
        otherwise this sweep would overwrite an outcome a live walker is about
        to write itself. Reclaimed (``CANCELLED`` + ``RECOVERED``) Attempts do
        not ride this arm: they are selected by the stranded check below,
        whose RUNNING/WAITING NodeRun gate is what keeps the #232 P4a refusal
        table (prelaunch CREATED/QUEUED leaves) out of the replay (#1621).
        """
        from maistro.runs.lifecycle import has_live_execution_lease

        attempts = await self.run_store.list_attempts(node_run_id)
        if has_live_execution_lease(attempts, moment):
            return None
        return next(
            (
                attempt
                for attempt in reversed(attempts)
                if attempt.status is AttemptStatus.COMPLETED
            ),
            None,
        )

    async def _reconcile_run_terminal_attempts(
        self,
        run_id: str,
        *,
        reconciler: AttemptLifecycleReconciler,
        moment: datetime,
        remaining: int,
    ) -> int:
        """Replay interrupted terminal Attempts of one RUNNING Run; returns the count.

        ``remaining`` bounds this Run's share of the sweep's ``limit``: the
        caller passes the room it has left, so a Run early in the page cannot
        spend the whole budget a second time. Only observed persisted progress
        (an accepted outcome, or a parent Run status change with no NodeRun
        disposition — the #1621 parent-only heal) charges the budget (#1850):
        parking is not a settlement.
        """
        from maistro.runs.model import RunStatus
        from maistro.runs.recovered_disposition import RecoveredDispositionRefused
        from maistro.runs.store import RunIntegrityError

        done = 0
        for node_run in await self.run_store.list_node_runs(run_id):
            if done >= remaining:
                break
            # P5a rediscovery is for mid-flight RUNNING NodeRuns only; a
            # CREATED/QUEUED leaf under a typed RECOVERED Attempt is the
            # reclaim half's refusal table (#232 P4a), not rediscovery scope.
            attempt = await self._replayable_terminal_attempt(
                node_run.node_run_id,
                moment=moment,
                allow_stranded_recovered=node_run.status is RunStatus.RUNNING,
            )
            if attempt is None:
                continue
            try:
                if await self._reconcile_terminal_attempt_progress(attempt, reconciler):
                    done += 1
            except (RunIntegrityError, RecoveredDispositionRefused):
                # Same catch as `_reclaim_abandoned_attempts`: a refusal from
                # the disposition planner must not abort the tick after the
                # physical Attempt is already settled.
                logger.warning(
                    "terminal Attempt %s could not be reconciled",
                    attempt.attempt_id,
                    exc_info=True,
                )
                continue
        return done

    async def _stranded_recovered_attempt(
        self, node_run_id: str, *, moment: datetime
    ) -> Attempt | None:
        """A typed RECOVERED Attempt whose reconciliation a crash interrupted (#232 P5a).

        The lease sweep commits the physical ``CANCELLED``+``RECOVERED`` before
        the Container reconciles it; a process lost in between leaves the
        NodeRun and its Run ``RUNNING`` with no live work behind them.
        Rediscovery is deliberately narrow: only when the typed RECOVERED
        Attempt is still the *newest* row under the NodeRun — a newer Attempt
        means the window already healed. FAILED, TIMED_OUT, requested /
        unknown CANCELLED, and spoofed reclaim-looking error text stay with
        their owners; no string parsing selects rediscovery.
        """
        from maistro.runs.lifecycle import has_live_execution_lease
        from maistro.runs.recovered_disposition import is_typed_recovered_attempt

        attempts = await self.run_store.list_attempts(node_run_id)
        if not attempts or has_live_execution_lease(attempts, moment):
            return None
        latest = max(attempts, key=lambda item: item.ordinal)
        return latest if is_typed_recovered_attempt(latest) else None

    async def _replayable_terminal_attempt(
        self,
        node_run_id: str,
        *,
        moment: datetime,
        allow_stranded_recovered: bool = True,
    ) -> Attempt | None:
        """The one Attempt this sweep may replay for a NodeRun, if any.

        A persisted completion keeps its existing priority — replaying it is
        the older half of this sweep (#804) and must not lose a selection race
        against rediscovery (#1863 / #232 P5a). Only a NodeRun with no
        replayable completion falls to the stranded typed-RECOVERED check, and
        only when ``allow_stranded_recovered`` is true (RUNNING NodeRuns —
        prelaunch CREATED/QUEUED leaves stay with the reclaim refusal path).

        One exception to that gate (#1621): a WAITING NodeRun takes the
        stranded check regardless. WAITING is the crash seam between the
        heal's two writes — the NodeRun parked while its Run is still
        RUNNING — so the newest typed RECOVERED Attempt there is an unfinished
        half of this sweep's own heal, and replaying it is a NodeRun no-op
        while the parent-only park lands. CREATED/QUEUED leaves never reach
        it: the planner's refusal table (#232 P4a) is their disposition, so
        they stay unselected unless a caller deliberately opens the gate.

        Existence is checked first because the caller lists a Run's NodeRuns
        and then selects per NodeRun: a retention purge deleting the Run in
        between must land here as a quiet "nothing to replay", not as a
        `NodeRunNotFound` from the Attempt queries that aborts the tick
        mid-page. `get_node_run` answers None for a purged NodeRun on every
        backend; `list_attempts` raises for one.
        """
        from maistro.runs.model import RunStatus

        node_run = await self.run_store.get_node_run(node_run_id)
        if node_run is None:
            return None
        completed = await self._latest_reconcilable_completed_attempt(node_run_id, moment=moment)
        if completed is not None:
            return completed
        if node_run.status is RunStatus.WAITING or allow_stranded_recovered:
            return await self._stranded_recovered_attempt(node_run_id, moment=moment)
        return None

    async def _reconcile_unreconciled_terminal_attempts(
        self, *, now: datetime | None, limit: int
    ) -> int:
        """Replay reconciliation for terminal Attempts a crash interrupted (#804)."""
        from maistro.runs.model import RunStatus
        from maistro.runs.reconciliation import AttemptLifecycleReconciler
        from maistro.runs.store import run_cursor_key

        moment = now if now is not None else datetime.now(UTC)
        reconciler = AttemptLifecycleReconciler(
            self.run_store,
            events=self._recovery_events(),
            source="maistro.container.recover_abandoned_attempts",
        )
        reconciled = 0
        after = None
        while reconciled < limit:
            page = await self.run_store.list_by_status(
                RunStatus.RUNNING,
                limit=limit - reconciled,
                after=after,
            )
            if not page:
                break
            for run in page:
                after = run_cursor_key(run)
                reconciled += await self._reconcile_run_terminal_attempts(
                    run.run_id,
                    reconciler=reconciler,
                    moment=moment,
                    remaining=limit - reconciled,
                )
            if len(page) < limit - reconciled:
                break
        if reconciled:
            logger.info("reconciled %d unreconciled terminal Attempt(s)", reconciled)
        return reconciled

    async def _reconcile_terminal_attempt_progress(
        self, attempt: Attempt, reconciler: AttemptLifecycleReconciler
    ) -> bool:
        """Observe acceptance/settlement, not exclusive ownership of a repair.

        Store transitions return records, not a won-write flag. A peer may make
        progress between these reads; counting that observation is conservative
        for this tick's budget. Replaying unchanged facts on the next tick must
        not charge again. Timestamps and other incidental changes do not count.
        """
        before_node = await self.run_store.get_node_run(attempt.node_run_id)
        if before_node is None:
            raise RunIntegrityError("terminal replay is missing its NodeRun")
        before_run = await self.run_store.get_run(before_node.run_id)
        if before_run is None:
            raise RunIntegrityError("terminal replay is missing its Run")
        reconciled = await reconciler.reconcile(attempt)
        after_run = await self.run_store.get_run(before_node.run_id)
        accepted = before_node.accepted_outcome is None and reconciled.accepted_outcome is not None
        node_disposition = before_node.status is not reconciled.status
        run_disposition = after_run is not None and before_run.status is not after_run.status
        # A park alongside a NodeRun disposition is the reclaim half's logical
        # completion replayed: parking is not a settlement (#1850), and the
        # reclaim already reported that Attempt. The parent Run moving while
        # every NodeRun record stays put is progress only this half can make —
        # the #1621 crash seam between parking the NodeRun and parking its Run
        # — so that, and only that, joins the accepted outcome.
        return accepted or (run_disposition and not node_disposition)

    async def recover_stranded_chat_admissions(
        self, *, now: datetime | None = None, limit: int = 100
    ) -> int:
        """Compensate a chat Run stranded before its turn got a NodeRun (#338).

        `_admit_chat_turn` persists RUNNING durably before returning, and only
        then does `_execute_chat_turn` construct `ChatAttemptExecutor` and call
        `execute()` -- which is what creates the turn's NodeRun and its first
        Attempt. A crash in that gap (the process dying, not an exception this
        request could catch) leaves a RUNNING chat Run with no NodeRun at all.
        `recover_abandoned_attempts` cannot see it: that sweep reclaims
        Attempts whose lease expired, and there is no Attempt here to carry
        one.

        Bounded, idempotent, operator-scheduled -- the same shape as the other
        two ticks (ADR-019) -- and scoped to `CHAT_SOURCE` alone: a scheduled
        Run's admission claims its first NodeRun, Attempt and lease atomically
        with RUNNING (#251), so "RUNNING with no NodeRun" is a defect only
        chat's two-step admission can produce.

        A crash one step earlier -- between `create_run` and the RUNNING
        write -- leaves the Run CREATED or QUEUED, and those are swept on the
        same terms (#1182). Harmless bookkeeping once, they now each hold an
        active root-Run slot, so without this a handful of crashes would lock
        a principal, or chat's whole Workspace, out of new turns for good.

        `limit` bounds recoveries, not visibility into RUNNING, the same
        contract `execute_admitted_runs` documents for the same reason: a page
        of RUNNING Runs that are all ineligible must not stall the tick before
        it reaches the one that is not.
        """
        return await self._recover_stranded_chat_runs(now=now, limit=limit)

    async def _recover_stranded_chat_runs(self, *, now: datetime | None, limit: int) -> int:
        """Every stranded status's walk for `recover_stranded_chat_admissions`."""
        moment = now if now is not None else datetime.now(UTC)
        cutoff = moment - DEFAULT_STRANDED_ADMISSION_AGE
        recovered = 0
        for status in (RunStatus.RUNNING, RunStatus.QUEUED, RunStatus.CREATED):
            if recovered >= limit:
                break
            recovered += await self._recover_stranded_chat_runs_in(
                status, cutoff=cutoff, limit=limit - recovered
            )
        return recovered

    async def _recover_stranded_chat_runs_in(
        self, status: RunStatus, *, cutoff: datetime, limit: int
    ) -> int:
        """One status's page walk for `recover_stranded_chat_admissions`."""
        from maistro.runs.sources import CHAT_SOURCE
        from maistro.runs.store import run_cursor_key

        recovered = 0
        after = None
        while recovered < limit:
            # Ask the store for the ownership fact rather than hydrating every
            # RUNNING Run and rejecting most of them here: `list_by_status`
            # takes `admission_source`, and both SQL backends push it into the
            # query. A deployment whose RUNNING set is mostly scheduled work
            # would otherwise make this bounded tick read unboundedly many rows
            # that can never be eligible. The predicate narrows what is read;
            # it does not replace the per-candidate check, which still
            # re-derives eligibility from the record it is handed.
            page = await self.run_store.list_by_status(
                status,
                limit=limit,
                after=after,
                admission_source=CHAT_SOURCE,
            )
            if not page:
                break
            for run in page:
                after = run_cursor_key(run)
                if await self._compensate_if_stranded(run, cutoff=cutoff):
                    recovered += 1
                    if recovered >= limit:
                        break
        return recovered

    async def _compensate_if_stranded(self, run: Run, *, cutoff: datetime) -> bool:
        """Cancel `run` if it is a stranded chat admission; say whether it did.

        Eligibility is `CHAT_SOURCE`, older than `cutoff`, and no NodeRun.
        The store compares the listed status/time and checks child absence in
        one write transaction. A dispatch or newer lifecycle write wins even
        when it lands after the last read in this process.
        """
        from maistro.runs.sources import ADMISSION_SOURCE, CHAT_SOURCE

        if run.provenance.get(ADMISSION_SOURCE) != CHAT_SOURCE:
            return False
        if run.updated_at > cutoff:
            return False
        try:
            return await self.run_store.cancel_unstarted_chat_run(
                run,
                # Never reached RUNNING: the same word the in-request
                # compensation uses for an admission that did not finish.
                error=(
                    EXECUTION_NEVER_STARTED
                    if run.status is RunStatus.RUNNING
                    else ADMISSION_INCOMPLETE
                ),
            )
        except RunNotFound:
            # The Run vanished between the page that listed it and this lookup:
            # another worker terminalized it and retention swept it away. That
            # is an already-settled race, and `RunNotFound` is a `KeyError`, so
            # letting it out would abort the whole tick -- abandoning every
            # later stranded Run for one that no longer needs recovering.
            logger.info("stranded chat Run %s disappeared during recovery", run.run_id)
            return False
        except (RunIntegrityError, InvalidLifecycleTransition):
            # Settled by another path -- the turn finished, or another sweep
            # got here first -- between the check above and this write. Not
            # this sweep's to re-litigate.
            logger.warning(
                "stranded chat Run %s could not be compensated", run.run_id, exc_info=True
            )
            return False

    async def execute_admitted_runs(self, *, limit: int = 100) -> int:
        """Tick the canonical consumer for admitted Runs (#251). Returns how many ran.

        The third tick beside `process_durable_events` and
        `recover_abandoned_attempts`, and deliberately the same shape: bounded,
        idempotent, operator-scheduled, never self-starting (ADR-019). A
        schedule Run's admission is its submission — no caller holds a receipt
        that will drive it later — so without this tick `ScheduleRunAdmitter`
        admitted canonical work nobody would ever execute.

        Eligibility is `executable_by_consumer`: QUEUED, an allowlisted
        admission source, one registered node. Claiming atomically persists the
        RUNNING Run, RUNNING NodeRun, and a leased CREATED Attempt; the Run row
        is the cross-process mutex and the Attempt lease is the recovery proof.
        A node failure is parked by the reconciler and never silently retried.

        The return is the *attempted* count — claimed and driven to a
        disposition, failures included (#849). Callers that need to know how
        many actually succeeded must read `execute_admitted_runs_accounting`;
        presenting this number as successes let an all-failing batch present as
        a full executed batch.
        """
        accounting = await self.execute_admitted_runs_accounting(limit=limit)
        return accounting.attempted

    async def execute_admitted_runs_accounting(self, *, limit: int = 100) -> TickAccounting:
        """`execute_admitted_runs` with the honest breakdown (#849).

        One inner loop, two answers: the tick distinguishes what it attempted,
        what succeeded, what failed and what it skipped, so a caught failure is
        never counted as successful execution and a caller can say truthfully
        what one tick did.
        """
        from maistro.runs.consumption import (
            ScheduleAttemptExecutor,
            TickAccounting,
            consumer_owns,
        )
        from maistro.runs.store import run_cursor_key

        # `limit` bounds successful executions, not visibility into QUEUED.
        # Page by the stable oldest-first key so permanently ineligible rows
        # cannot pin every future tick behind the same bounded prefix.
        after = None
        # The wired resolver, not the bare registry. `agent.delegate_remote`,
        # `agent.spawn_harness` and `rsi.quota_pace_trigger` are all registered,
        # so they pass eligibility either way; constructed bare they then fail,
        # or compute against empty state, inside a Run that looks properly
        # admitted. Building it per tick rather than per Run keeps the cost off
        # the loop while still reading whatever this Container was wired with.
        executor = ScheduleAttemptExecutor(self.run_store, node_resolver=self.node_resolver())
        attempted = succeeded = failed = parked = skipped = 0
        while attempted < limit:
            queued = await self.run_store.list_by_status(RunStatus.QUEUED, limit=limit, after=after)
            if not queued:
                break
            for run in queued:
                after = run_cursor_key(run)
                if not consumer_owns(run):
                    continue
                settled, exc = await self._consume_or_skip(executor, run)
                if settled is None and exc is None:
                    # Not this tick's to run: unresolvable (disposed of by
                    # `_consume_or_skip`), ineligible, or a lost claim race.
                    skipped += 1
                    continue
                if settled is None:
                    # Got past the claim, so leased physical evidence exists
                    # and ordinary recovery owns a process loss; the attempt
                    # counts, and as a failure: a caught exception must never
                    # present as successful execution.
                    failed += 1
                    logger.warning(
                        "admitted Run %s failed during consumption",
                        run.run_id,
                        exc_info=exc,
                    )
                elif settled.status is RunStatus.COMPLETED:
                    succeeded += 1
                else:
                    # Settled non-terminal: a failed Attempt's park or a
                    # re-entry's re-yield. Durable, visible, recovery-owned --
                    # and deliberately not called a success.
                    parked += 1
                attempted += 1
                if attempted >= limit:
                    break
        await self.settle_in_process_handoffs(limit=limit)
        return TickAccounting(
            attempted=attempted,
            succeeded=succeeded,
            failed=failed,
            parked=parked,
            skipped=skipped,
        )

    async def settle_in_process_handoffs(
        self, *, limit: int = 100, now: datetime | None = None
    ) -> int:
        """Resume parents whose in-installation child Run has finished (#3337).

        The child executes on the regular admitted-Run queue. The parent stays
        parked on ``awaiting_remote_delegation`` until this tick sees a
        terminal child, or times the child out when its deadline has elapsed.
        """
        from maistro.graph.nodes.base import PAUSE_AWAITING_REMOTE_DELEGATION
        from maistro.runs.consumption import (
            PARKED_RUN_STATUSES,
            ScheduleAttemptExecutor,
        )
        from maistro.runs.model import TERMINAL_RUN_STATUSES
        from maistro.runs.sources import IN_PROCESS_HANDOFF_SOURCE
        from maistro.runs.store import run_cursor_key

        moment = now if now is not None else datetime.now(UTC)
        executor = ScheduleAttemptExecutor(self.run_store, node_resolver=self.node_resolver())
        settled = 0
        for status in PARKED_RUN_STATUSES:
            after = None
            while settled < limit:
                parked = await self.run_store.list_by_status(status, limit=limit, after=after)
                if not parked:
                    break
                for run in parked:
                    after = run_cursor_key(run)
                    if settled >= limit:
                        return settled
                    if await self._settle_one_handoff(
                        run,
                        executor,
                        moment=moment,
                        terminal=TERMINAL_RUN_STATUSES,
                        source=IN_PROCESS_HANDOFF_SOURCE,
                        pause_reason=PAUSE_AWAITING_REMOTE_DELEGATION,
                    ):
                        settled += 1
                if len(parked) < limit:
                    break
        return settled

    async def _settle_one_handoff(
        self,
        run: Any,
        executor: Any,
        *,
        moment: datetime,
        terminal: Any,
        source: str,
        pause_reason: str,
    ) -> bool:
        pause = await self._handoff_pause_for(run)
        if pause is None or pause.reason != pause_reason:
            return False
        child_id = str(pause.metadata.get("run_id") or "")
        if not child_id:
            return False
        child = await self.run_store.get_run(child_id)
        if child is None or child.provenance.get("admission_source") != source:
            return False
        child = await self._terminal_or_timed_out_child(child, child_id, moment, terminal)
        if child is None:
            return False
        return await self._resume_handoff_parent(run, pause, child, executor)

    async def _terminal_or_timed_out_child(
        self, child: Any, child_id: str, moment: datetime, terminal: Any
    ) -> Any | None:
        if child.status in terminal:
            return child
        if await self._fail_parked_handoff_child(child):
            refreshed = await self.run_store.get_run(child_id)
            if refreshed is not None and refreshed.status in terminal:
                return refreshed
        if not await self._timeout_handoff_child(child, moment):
            return None
        refreshed = await self.run_store.get_run(child_id)
        if refreshed is None or refreshed.status not in terminal:
            return None
        return refreshed

    async def _handoff_pause_for(self, run: Any) -> Any:
        from maistro.graph.nodes.base import PAUSE_AWAITING_REMOTE_DELEGATION
        from maistro.runs.consumption import _pause_from_attempt

        node_runs = await self.run_store.list_node_runs(run.run_id)
        for node_run in node_runs:
            attempts = await self.run_store.list_attempts(node_run.node_run_id)
            if not attempts:
                continue
            pause = _pause_from_attempt(node_run, attempts[-1])
            if pause is not None and pause.reason == PAUSE_AWAITING_REMOTE_DELEGATION:
                return pause
        return None

    def _handoff_deadline(self, run: Any) -> datetime | None:
        from maistro.runs.sources import IN_PROCESS_HANDOFF_SOURCE

        if run.provenance.get("admission_source") != IN_PROCESS_HANDOFF_SOURCE:
            return None
        raw = str(run.provenance.get("handoff_deadline_at") or "")
        if not raw:
            return None
        try:
            deadline = datetime.fromisoformat(raw)
        except ValueError:
            return None
        if deadline.tzinfo is None:
            return None
        return deadline

    async def _timeout_expired_handoff_child(self, run: Any) -> Any | None:
        deadline = self._handoff_deadline(run)
        if deadline is None or datetime.now(UTC) < deadline:
            return None
        if not await self._timeout_handoff_child(run, datetime.now(UTC)):
            return None
        return await self.run_store.get_run(run.run_id)

    async def _execute_handoff_or_run(self, executor: Any, run: Any) -> Any:
        from maistro.runs.consumption import ScheduleAttemptExecutor

        deadline = self._handoff_deadline(run)
        if deadline is None:
            return await executor.execute(run)
        remaining = (deadline - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            timed_out = await self._timeout_expired_handoff_child(run)
            return timed_out if timed_out is not None else run
        timed = ScheduleAttemptExecutor(
            self.run_store,
            node_resolver=self.node_resolver(),
            timeout_s=remaining,
        )
        return await timed.execute(run)

    async def _fail_parked_handoff_child(self, child: Any) -> bool:
        """A failed handoff child parks WAITING; settlement has to finish it.

        The admitted-Run consumer parks a failed node for a retry decision.
        A handoff child is one shot: leaving it WAITING keeps the parent
        paused forever, and the parent never sees the failure.
        """
        from maistro.runs.model import AttemptStatus, RunStatus

        if child.status is not RunStatus.WAITING:
            return False
        error = child.error or "handoff child failed"
        failed = False
        for node_run in await self.run_store.list_node_runs(child.run_id):
            attempts = await self.run_store.list_attempts(node_run.node_run_id)
            if not attempts:
                continue
            latest = attempts[-1]
            if latest.status in {AttemptStatus.FAILED, AttemptStatus.TIMED_OUT}:
                failed = True
                error = latest.error or error
        if not failed:
            return False
        try:
            await self.run_store.transition_run(child.run_id, RunStatus.RUNNING)
            await self.run_store.transition_run(child.run_id, RunStatus.FAILED, error=error)
        except Exception:
            logger.warning("handoff child %s could not be failed", child.run_id, exc_info=True)
            return False
        return True

    async def _timeout_handoff_child(self, child: Any, moment: datetime) -> bool:
        from maistro.runs.model import RunStatus

        raw = str(child.provenance.get("handoff_deadline_at") or "")
        if not raw:
            return False
        try:
            deadline = datetime.fromisoformat(raw)
        except ValueError:
            return False
        if deadline.tzinfo is None or moment < deadline:
            return False
        try:
            await self.run_store.transition_run(
                child.run_id,
                RunStatus.TIMED_OUT,
                error="in-installation handoff deadline elapsed",
            )
        except Exception:
            logger.warning("handoff child %s could not be timed out", child.run_id, exc_info=True)
            return False
        return True

    async def _resume_handoff_parent(
        self, parent: Any, pause: Any, child: Any, executor: Any
    ) -> bool:
        from maistro.runs.model import RunStatus

        answer = {
            "status": (
                "completed"
                if child.status is RunStatus.COMPLETED
                else "timed_out"
                if child.status is RunStatus.TIMED_OUT
                else "failed"
            ),
            "run_id": child.run_id,
            "result": child.result,
            "error": child.error,
            "_pause": {"metadata": dict(pause.metadata), "run_id": child.run_id},
        }
        if self.graph_run_store is not None:
            record = await self.graph_run_store.get(parent.run_id)
            if record is not None:
                try:
                    await self.graph_run_store.submit_external_result(
                        parent.run_id, pause.node_id, answer
                    )
                    from maistro.graph.durable_runs import resume_durable_graph

                    await resume_durable_graph(
                        parent.run_id,
                        store=self.graph_run_store,
                        node_resolver=self.node_resolver(),
                        run_store=self.run_store,
                    )
                    return True
                except (KeyError, ValueError):
                    logger.info(
                        "handoff child %s did not wake durable parent %s",
                        child.run_id,
                        parent.run_id,
                    )
                    return False
        parked_as = parent.status
        try:
            current = parent
            if current.status is RunStatus.PAUSED:
                # PAUSED has no edge to RUNNING. Queue first so the resume
                # claim uses the same QUEUED -> RUNNING mutex as first reach.
                current = await self.run_store.transition_run(parent.run_id, RunStatus.QUEUED)
            claimed = await self.run_store.transition_run(current.run_id, RunStatus.RUNNING)
        except Exception:
            return False
        try:
            await executor.resume_answered(claimed, pause, answer)
            await self._complete_resumed_handoff_parent(parent.run_id)
        except Exception:
            logger.warning("handoff parent %s failed during resume", parent.run_id, exc_info=True)
            await self._repark_after_failed_resume(parent.run_id, pause.node_run_id, parked_as)
            return False
        return True

    async def _complete_resumed_handoff_parent(self, run_id: str) -> None:
        """Finish a multi-node parent once every node has completed."""
        from maistro.runs.model import TERMINAL_RUN_STATUSES, RunStatus

        run = await self.run_store.get_run(run_id)
        if run is None or run.status in TERMINAL_RUN_STATUSES:
            return
        node_runs = await self.run_store.list_node_runs(run_id)
        if not node_runs or any(node.status is not RunStatus.COMPLETED for node in node_runs):
            return
        result = next(
            (node.result for node in node_runs if node.node_id and node.result is not None),
            None,
        )
        await self.run_store.transition_run(run_id, RunStatus.COMPLETED, result=result)

    async def _consume_or_skip(
        self, executor: Any, run: Any
    ) -> tuple[Any | None, BaseException | None]:
        """Drive one queued Run, or refuse it. (settled Run, caught exception)

        Returns `(settled_run, None)` when the Run executed to a disposition,
        `(None, exc)` when the execution call raised — `exc` preserved for the
        tick's warning — and `(None, None)` when this tick must skip: an
        unresolvable kind (disposed of here, failed visibly on the Run), an
        ineligible Run, or a lost atomic claim. Keeping the classification out
        of the tick loop is what keeps the loop itself readable; the
        accounting (#849) reads the disposition, nothing else.
        """
        from maistro.runs.consumer_claim import ConsumerClaimLost
        from maistro.runs.consumption import executable_by_consumer, unresolvable_reason

        # Owned and impossible: no later tick makes an unregistered kind
        # appear, so this Run is disposed of rather than left QUEUED
        # forever. A multi-node Run reaches neither branch — it is owed to
        # the durable Graph traversal (#44/#34) and waits for it.
        unresolvable = unresolvable_reason(run)
        if unresolvable is not None:
            await self._fail_unresolvable_run(run.run_id, unresolvable)
            return None, None
        if not executable_by_consumer(run):
            return None, None
        timed_out = await self._timeout_expired_handoff_child(run)
        if timed_out is not None:
            return timed_out, None
        try:
            return await self._execute_handoff_or_run(executor, run), None
        except ConsumerClaimLost:
            # Another tick won the atomic Run + NodeRun + Attempt claim — a
            # skip, not an attempt: this tick touched no state.
            return None, None
        except Exception as exc:
            return None, exc

    async def resume_parked_runs(self, *, limit: int = 100, now: datetime | None = None) -> int:
        """Tick the consumer for parked Runs whose wait is over (#641). Returns how many resumed.

        The read half of #636's write half. A Run that yielded parks WAITING or
        PAUSED, and `execute_admitted_runs` polls `QUEUED` only — so a durably
        correct pause was also a permanently inert one, and the obvious
        workaround (requeue to QUEUED) is worse than the gap: the consumer
        starts a *fresh* Attempt at the node's beginning, and a node that
        dispatched before pausing dispatches again.

        So this resumes only what a timer may safely re-enter:
        `resumable_pause` requires a YIELDED Attempt (a failure's park is a
        retry decision somebody else owns), an elapsed `resume_at`, and a
        pause reason classified `RESUME_ON_ELAPSED` — a node that polls.
        Answer-gated pauses are left parked and visible, which is why
        `agent.delegate_remote` cannot be re-dispatched by this tick.

        Same discipline as its three siblings: bounded, idempotent,
        operator-scheduled, never self-starting (ADR-019). The claim is the
        parked→RUNNING transition itself, so a concurrent tick's loser skips
        rather than resuming the same Run twice.

        The return is the *attempted* count — re-entered and driven to a
        disposition, a caught resume failure included (#849). Read
        `resume_parked_runs_accounting` for the succeeded/failed/skipped
        breakdown instead of presenting this number as successes.
        """
        accounting = await self.resume_parked_runs_accounting(limit=limit, now=now)
        return accounting.attempted

    async def resume_parked_runs_accounting(
        self, *, limit: int = 100, now: datetime | None = None
    ) -> TickAccounting:
        """`resume_parked_runs` with the honest breakdown (#849).

        The resume tick counted a caught failure as a resumed Run — the same
        accounting defect the consumption tick had — so a tick that re-entered
        three polls and blew up on all three reported three resumed. One inner
        loop, two answers: attempted, succeeded, failed, skipped.
        """
        from maistro.runs.consumption import (
            ScheduleAttemptExecutor,
            TickAccounting,
            resumable_by_consumer,
        )

        moment = now if now is not None else datetime.now(UTC)
        parked = await self._parked_candidates()

        executor = ScheduleAttemptExecutor(self.run_store, node_resolver=self.node_resolver())
        attempted = succeeded = failed = parked_count = skipped = 0
        for run in parked:
            if attempted >= limit:
                break
            outcome = await self._resume_one_parked(
                run, executor=executor, moment=moment, resumable=resumable_by_consumer(run)
            )
            if outcome == "skipped":
                skipped += 1
                continue
            # Re-entered and driven to a disposition -- a caught resume failure
            # included (#849). Only "skipped" means the Run was left alone.
            attempted += 1
            if outcome == "succeeded":
                succeeded += 1
            elif outcome == "failed":
                failed += 1
            else:
                parked_count += 1
        return TickAccounting(
            attempted=attempted,
            succeeded=succeeded,
            failed=failed,
            parked=parked_count,
            skipped=skipped,
        )

    async def _resume_one_parked(
        self,
        run: Run,
        *,
        executor: Any,
        moment: datetime,
        resumable: bool,
    ) -> ParkedResumeOutcome:
        """Claim one parked Run and drive it to a disposition (#849).

        Returns the outcome the accounting loop counts. "skipped" means the Run
        was never re-entered: ineligible, its pause unreadable or no longer
        elapsed, or a claim another tick won. The other three are all
        *attempted* — driven past the claim to a durable disposition, a caught
        resume failure included.
        """
        if not resumable:
            return "skipped"
        pause = await self._resumable_pause_for(run, moment)
        if pause is None:
            return "skipped"
        try:
            claimed = await self.run_store.transition_run(run.run_id, RunStatus.RUNNING)
        except Exception:
            # Another tick won the claim, or the Run moved on. Not ours.
            return "skipped"
        # Re-read the pause now the claim is ours (#666 review). The read
        # above happened before it: between the two, another replica can
        # have resumed this Run, yielded again with a later `resume_at`,
        # and parked it back to the status this transition then found. The
        # claim succeeds, and resuming on the pause read beforehand polls
        # immediately instead of honouring the delay just recorded -- every
        # replica collapsing the interval into a burst, which is the one
        # thing a poll deadline exists to prevent.
        fresh = await self._resumable_pause_for(claimed, moment)
        if fresh is None:
            await self._repark_after_failed_resume(run.run_id, pause.node_run_id, run.status)
            return "skipped"
        try:
            settled = await executor.resume(claimed, fresh)
        except Exception:
            logger.warning("parked Run %s failed during resume", run.run_id, exc_info=True)
            await self._repark_after_failed_resume(run.run_id, fresh.node_run_id, run.status)
            return "failed"
        if settled is not None and settled.status is RunStatus.COMPLETED:
            return "succeeded"
        # Re-entered and parked again: a fresh elapsed poll recorded by the
        # node, or a failed Attempt's park. Durable, visible, recovery-owned --
        # and deliberately not called a success.
        return "parked"

    async def retry_interrupted_runs(self, *, limit: int = 100, now: datetime | None = None) -> int:
        """Decide parked interrupted Runs. Returns how many Runs changed.

        Recovery leaves a reclaimed Attempt parked. This tick is the retry
        owner that park was waiting for: safe work is retried within
        `MAX_AUTO_RETRIES`, an unclear outside effect or an abandoned chat
        asks, and an unanswered question expires without a repeat.
        """
        moment = now if now is not None else datetime.now(UTC)
        changed = 0
        for run in await self._interrupted_candidates():
            if changed >= limit:
                break
            try:
                decided = await self._decide_interrupted_run(run, now=moment, explicit=False)
            except Exception:
                # One Run whose owner cannot redispatch it must not stop the
                # rest of the tick. The next tick sees the same parked Run.
                logger.warning("interrupted Run %s was not decided", run.run_id, exc_info=True)
                continue
            if decided:
                changed += 1
        return changed

    async def retry_interrupted_run(self, run_id: str, *, now: datetime | None = None) -> Run:
        """Retry one interrupted Run because the user asked.

        The new Attempt stays on the same Run. An Invocation whose outside
        effect is still unclear refuses the retry.
        """
        run = await self.run_store.get_run(run_id)
        if run is None:
            raise KeyError(run_id)
        moment = now if now is not None else datetime.now(UTC)
        await self._record_recovery_answer(run, now=moment)
        decided = await self._decide_interrupted_run(run, now=moment, explicit=True)
        settled = await self.run_store.get_run(run_id)
        if settled is None:
            raise KeyError(run_id)
        if not decided and settled.status is RunStatus.WAITING:
            raise RuntimeError(f"Run {run_id!r} could not be retried")
        return settled

    async def _interrupted_candidates(self) -> list[Run]:
        parked: list[Run] = []
        for status in (RunStatus.WAITING, RunStatus.PAUSED):
            offset = self._interrupted_scan_offsets.get(status, 0)
            batch = await self.run_store.list_by_status(
                status, limit=RESUME_SCAN_LIMIT, offset=offset
            )
            self._interrupted_scan_offsets[status] = (
                offset + RESUME_SCAN_LIMIT if len(batch) >= RESUME_SCAN_LIMIT else 0
            )
            parked.extend(batch)
        return parked

    async def _decide_interrupted_run(self, run: Run, *, now: datetime, explicit: bool) -> bool:
        from maistro.runs.interrupted_retry import (
            QUESTION_TTL,
            classify_interrupted_recovery,
            recovery_answer_id,
            recovery_question_id,
        )
        from maistro.runs.recovered_disposition import is_typed_recovered_attempt
        from maistro.runs.sources import ADMISSION_SOURCE

        if await self._finish_stranded_expiry(run, now=now):
            return True
        parked = await self._interrupted_park(run)
        if parked is None:
            return False
        node_run, attempts = parked
        recovered = attempts[-1]
        question = await self._recovery_event(
            recovery_question_id(run.run_id, recovered.attempt_id)
        )
        answer = await self._recovery_event(recovery_answer_id(run.run_id, recovered.attempt_id))
        answered = explicit or (
            answer is not None
            and answer.payload.get("decision") == "retry"
            and answer.payload.get("attempt_id") == recovered.attempt_id
        )
        action = classify_interrupted_recovery(
            admission_source=_admission_source(run, ADMISSION_SOURCE),
            replay=self._replay_semantics(run),
            recovered_attempts=sum(
                1 for attempt in attempts if is_typed_recovered_attempt(attempt)
            ),
            invocation_statuses=await self._invocation_statuses(
                run.run_id, recovered.attempt_id, now
            ),
            question_deadline=_question_deadline(question),
            answered_retry=answered,
            now=now,
        )
        action = self._owned_retry_action(run, action, explicit=explicit)
        return await self._apply_recovery_action(
            run,
            node_run_id=node_run.node_run_id,
            attempt_id=recovered.attempt_id,
            action=action,
            question_open=question is not None,
            now=now,
            question_ttl=QUESTION_TTL,
        )

    async def _apply_recovery_action(
        self,
        run: Run,
        *,
        node_run_id: str,
        attempt_id: str,
        action: Any,
        question_open: bool,
        now: datetime,
        question_ttl: timedelta,
    ) -> bool:
        from maistro.runs.interrupted_retry import RecoveryAction

        if action in {RecoveryAction.WAIT, RecoveryAction.IGNORE}:
            return False
        if action is RecoveryAction.EXPIRE:
            await self._expire_recovery_question(run, node_run_id, now=now)
            return True
        if action is RecoveryAction.RETRY and await self._retry_authority_holds(run):
            await self._dispatch_interrupted_retry(run)
            return True
        if question_open:
            return False
        reason = (
            "interrupted_chat" if action is RecoveryAction.INTERRUPT_CHAT else "recovery_question"
        )
        await self._record_recovery_question(
            run,
            node_run_id=node_run_id,
            attempt_id=attempt_id,
            reason=reason,
            deadline=now + question_ttl,
        )
        return True

    async def _interrupted_park(self, run: Run) -> tuple[Any, list[Any]] | None:
        """The parked NodeRun and Attempts when recovery left this Run waiting."""
        from maistro.runs.recovered_disposition import is_typed_recovered_attempt

        if run.status not in {RunStatus.WAITING, RunStatus.PAUSED}:
            return None
        node_runs = await self.run_store.list_node_runs(run.run_id)
        if len(node_runs) != 1 or node_runs[0].status not in {RunStatus.WAITING, RunStatus.PAUSED}:
            return None
        attempts = await self.run_store.list_attempts(node_runs[0].node_run_id)
        if not attempts or not is_typed_recovered_attempt(attempts[-1]):
            return None
        return node_runs[0], attempts

    async def _retry_authority_holds(self, run: Run) -> bool:
        """Recheck that the Run's acting principal still belongs to the Workspace."""
        principal = run.acting_principal_id or run.actor_principal_id
        store = self.workspace_store
        if not principal or store is None:
            return True
        lookup = getattr(store, "get_membership", None)
        if lookup is None:
            return True
        membership = await lookup(run.workspace_id, user_id=principal)
        return membership is not None

    def _replay_semantics(self, run: Run) -> Any:
        from maistro.graph.nodes import get_node
        from maistro.graph.nodes.base import ReplaySemantics

        nodes = run.graph.materialize().nodes
        if len(nodes) != 1:
            return ReplaySemantics.NON_RETRYABLE
        spec = nodes[0]
        try:
            node = self.node_resolver()(spec.node_id, run.graph.materialize())
        except Exception:
            try:
                node = get_node(spec.node_type)()
            except Exception:
                return ReplaySemantics.NON_RETRYABLE
        raw = getattr(node, "replay_semantics", ReplaySemantics.NON_RETRYABLE)
        try:
            semantics = ReplaySemantics(raw)
        except ValueError:
            return ReplaySemantics.NON_RETRYABLE
        if semantics is ReplaySemantics.EFFECT_KEY:
            key_builder = getattr(node, "logical_effect_key", None)
            if not callable(key_builder):
                return ReplaySemantics.NON_RETRYABLE
        return semantics

    async def _invocation_statuses(
        self, run_id: str, attempt_id: str, now: datetime
    ) -> tuple[str, ...]:
        effects = self.capability_effects
        store = getattr(effects, "invocation_store", None)
        if store is None:
            return ()
        rows = await store.list_ambiguous(stale_before=now)
        await self._reconcile_attempt_invocations(rows, run_id, attempt_id, now)
        rows = await store.list_ambiguous(stale_before=now)
        return tuple(
            row.status.value
            for row in rows
            if row.run_id == run_id and row.attempt_id == attempt_id
        )

    async def _reconcile_attempt_invocations(
        self, rows: list[Any], run_id: str, attempt_id: str, now: datetime
    ) -> None:
        effects = self.capability_effects
        reconcile = getattr(getattr(effects, "invocations", None), "reconcile_with_provider", None)
        if not callable(reconcile):
            return
        for row in rows:
            adapter = self._adapter_for_invocation(row, run_id, attempt_id)
            if adapter is None:
                continue
            await reconcile(row.invocation_id, adapter, stale_before=now)

    def _adapter_for_invocation(self, row: Any, run_id: str, attempt_id: str) -> Any:
        if row.run_id != run_id or row.attempt_id != attempt_id:
            return None
        provider = getattr(getattr(row, "binding", None), "provider_name", None)
        if not provider:
            return None
        return self.provider_reconciliation_adapters.get(provider)

    async def _recovery_event(self, event_id: str) -> Any:
        publisher = self.canonical_event_publisher
        if publisher is None:
            return None
        return await publisher.store.get(event_id)

    async def _record_recovery_question(
        self,
        run: Run,
        *,
        node_run_id: str,
        attempt_id: str,
        reason: str,
        deadline: datetime,
    ) -> None:
        from maistro.events.envelope import EventEnvelope
        from maistro.runs.interrupted_retry import RECOVERY_QUESTION_EVENT, recovery_question_id

        publisher = self.canonical_event_publisher
        if publisher is None:
            return
        await publisher.emit(
            EventEnvelope(
                type=RECOVERY_QUESTION_EVENT,
                event_id=recovery_question_id(run.run_id, attempt_id),
                workspace_id=run.workspace_id,
                project_id=run.project_id,
                run_id=run.run_id,
                node_run_id=node_run_id,
                attempt_id=attempt_id,
                correlation_id=run.run_id,
                source="maistro.container.retry_interrupted_runs",
                payload={
                    "reason": reason,
                    "deadline": deadline.isoformat(),
                    "run_id": run.run_id,
                },
            )
        )

    async def _record_recovery_answer(self, run: Run, *, now: datetime) -> None:
        from maistro.events.envelope import EventEnvelope
        from maistro.runs.interrupted_retry import RECOVERY_ANSWER_EVENT, recovery_answer_id
        from maistro.runs.recovered_disposition import is_typed_recovered_attempt

        publisher = self.canonical_event_publisher
        if publisher is None:
            return
        node_runs = await self.run_store.list_node_runs(run.run_id)
        if len(node_runs) != 1:
            return
        attempts = await self.run_store.list_attempts(node_runs[0].node_run_id)
        if not attempts or not is_typed_recovered_attempt(attempts[-1]):
            return
        attempt_id = attempts[-1].attempt_id
        await publisher.emit(
            EventEnvelope(
                type=RECOVERY_ANSWER_EVENT,
                event_id=recovery_answer_id(run.run_id, attempt_id),
                workspace_id=run.workspace_id,
                project_id=run.project_id,
                run_id=run.run_id,
                correlation_id=run.run_id,
                source="maistro.container.retry_interrupted_run",
                payload={
                    "decision": "retry",
                    "answered_at": now.isoformat(),
                    "attempt_id": attempt_id,
                },
            )
        )

    async def _expire_recovery_question(self, run: Run, node_run_id: str, *, now: datetime) -> None:
        reason = "recovery_question_expired"
        # The Run transition is the durable decision, and the store settles
        # every open NodeRun in that same write. Timing the NodeRun out first
        # can strand a WAITING Run that recovery no longer recognizes, because
        # a terminal NodeRun is not a parked recovery.
        await self.run_store.transition_run(run.run_id, RunStatus.TIMED_OUT, error=reason, at=now)

    async def _finish_stranded_expiry(self, run: Run, *, now: datetime) -> bool:
        """Finish expiry when the NodeRun timed out and the Run did not."""
        if run.status not in {RunStatus.WAITING, RunStatus.PAUSED}:
            return False
        node_runs = await self.run_store.list_node_runs(run.run_id)
        if len(node_runs) != 1 or node_runs[0].status is not RunStatus.TIMED_OUT:
            return False
        await self.run_store.transition_run(
            run.run_id, RunStatus.TIMED_OUT, error="recovery_question_expired", at=now
        )
        return True

    def _owned_retry_action(self, run: Run, action: Any, *, explicit: bool) -> Any:
        """Ask when this Container is not the Run's execution owner.

        A durable Graph Run can look like a single safe node and still need
        its launch inputs and continuation. The schedule consumer owns only
        schedule and goal Runs, and a task retry needs the task executor.
        An explicit retry keeps the refusal instead of turning it into a
        fresh question.
        """
        from maistro.runs.consumption import CONSUMABLE_SOURCES
        from maistro.runs.interrupted_retry import RecoveryAction
        from maistro.runs.sources import ADMISSION_SOURCE, TASK_QUEUE_SOURCE

        if explicit or action is not RecoveryAction.RETRY:
            return action
        source = _admission_source(run, ADMISSION_SOURCE)
        if source in CONSUMABLE_SOURCES:
            return action
        if source == TASK_QUEUE_SOURCE and self.interrupted_task_executor is not None:
            return action
        return RecoveryAction.ASK

    async def _dispatch_interrupted_retry(self, run: Run) -> None:
        from maistro.runs.consumption import CONSUMABLE_SOURCES, ScheduleAttemptExecutor
        from maistro.runs.sources import (
            ADMISSION_SOURCE,
            CHAT_SOURCE,
            TASK_QUEUE_SOURCE,
        )
        from maistro.tasks.admission import TASK_PAYLOAD_KEY
        from maistro.tasks.execution import TaskAttemptExecutor
        from maistro.tasks.models import TaskCreate

        source = run.provenance.get(ADMISSION_SOURCE)
        if source == CHAT_SOURCE:
            raise RuntimeError(
                f"Run {run.run_id!r} is an interrupted chat whose turn input was not retained"
            )
        if source == TASK_QUEUE_SOURCE:
            await self._retry_interrupted_task(
                run, TASK_PAYLOAD_KEY, TaskAttemptExecutor, TaskCreate
            )
            return
        if source not in CONSUMABLE_SOURCES:
            raise RuntimeError(
                f"Run {run.run_id!r} is owned by its original executor, not the schedule retry path"
            )
        executor = ScheduleAttemptExecutor(self.run_store, node_resolver=self.node_resolver())
        await executor.retry_interrupted(run)

    async def _retry_interrupted_task(
        self, run: Run, payload_key: str, executor_cls: Any, request_cls: Any
    ) -> None:
        from maistro.tasks.execution import DEFAULT_TASK_LEASE_TTL

        payload = run.provenance.get(payload_key)
        executor = self.interrupted_task_executor
        if not isinstance(payload, dict) or executor is None:
            raise RuntimeError(f"Run {run.run_id!r} has no task executor to retry")
        request = request_cls.model_validate(
            {key: payload[key] for key in request_cls.model_fields if key in payload}
        )
        await executor_cls(self.run_store, lease_ttl=DEFAULT_TASK_LEASE_TTL).execute(
            run.run_id, request, executor
        )

    async def _parked_candidates(self) -> list[Run]:
        """Every parked Run this tick will consider, oldest first.

        The scan bound and the work bound are different numbers, and conflating
        them starved the tick. `list_by_status` is oldest-first, so asking for
        the *work* limit and filtering afterwards meant a standing backlog of
        non-resumable WAITING Runs -- every Run parked by a failed Attempt is
        one, and they sit there until somebody takes the retry decision -- made
        every tick inspect the same ineligible rows and never reach a later
        elapsed poll. Not until the backlog cleared: permanently.

        Raising the bound only moved that cliff, it did not remove it: past
        `RESUME_SCAN_LIMIT` ineligible rows the starvation returns exactly as
        before, and a warning about it is a description, not a fix (#666 review,
        second round). So the scan **rotates**: each tick resumes where the last
        one stopped and wraps at the end. Work per tick stays bounded and every
        parked Run is reached within one lap, however long the ineligible prefix
        grows.

        Offset paging over a table rows leave is approximate -- a Run
        terminalizing ahead of the cursor shifts the page and one row can be
        stepped over. That is acceptable here and nowhere near the defect being
        fixed: the guarantee this needs is that no row is starved *forever*, and
        a skipped row is picked up on the next lap. A row hidden behind a
        permanent prefix never is.
        """
        parked: list[Run] = []
        for status in (RunStatus.WAITING, RunStatus.PAUSED):
            offset = self._resume_scan_offsets.get(status, 0)
            batch = await self.run_store.list_by_status(
                status, limit=RESUME_SCAN_LIMIT, offset=offset
            )
            # Wrap on a short page rather than on an empty one: a full page
            # means there is more behind it, anything less means this pass has
            # reached the end. Advancing past the end and waiting for an empty
            # page would spend one whole tick seeing nothing.
            self._resume_scan_offsets[status] = (
                offset + RESUME_SCAN_LIMIT if len(batch) >= RESUME_SCAN_LIMIT else 0
            )
            parked.extend(batch)
        return parked

    async def _repark_after_failed_resume(
        self,
        run_id: str,
        node_run_id: str,
        parked_as: RunStatus,
    ) -> None:
        """Put a claimed Run back where the resume found it (#641).

        `_settle_unstarted_consumption` is the wrong tool here and would be a
        no-op: it declines to act when a NodeRun exists, and on this path one
        always does -- that is the premise of resuming. Left alone, the Run
        would sit RUNNING over a NodeRun that is still parked, which is exactly
        the "claimed, with nothing running" state that helper exists to prevent,
        one variant across.

        The NodeRun being RUNNING is not on its own a reason to stand back
        (#666 review). `prepare_execution` un-parks it *before* the Attempt is
        created, so a failure in between leaves a RUNNING NodeRun with nothing
        running under it -- and that state is invisible to both ticks: the
        resume tick looks for parked Runs and abandoned-attempt recovery looks
        for Attempts, of which there are none. What decides is whether an
        Attempt is actually live, not what the NodeRun says.

        Live means `RUNNING`, not merely non-terminal (#666 review, second
        round). `CREATED` is the window between persisting the Attempt and
        transitioning it: an exception there leaves a `CREATED` Attempt that
        nothing owns. Reading it as live re-creates the same hole one step in,
        but the schedule executor does configure a finite lease TTL, so the
        ordinary recovery tick can reclaim it if the creator dies. It is
        re-parked with the rest.

        Re-parking rather than failing, because nothing about the pause has
        changed: the next tick may try again, and terminalizing would throw away
        work over what is usually a transient error.
        """
        try:
            node_run = await self.run_store.get_node_run(node_run_id)
            if node_run is None or node_run.status in TERMINAL_RUN_STATUSES:
                return
            if node_run.status is RunStatus.RUNNING:
                attempts = await self.run_store.list_attempts(node_run_id)
                if any(a.status is AttemptStatus.RUNNING for a in attempts):
                    # Something is genuinely executing, or died holding a lease.
                    # Either way it is the recovery tick's, not this one's.
                    return
                await self.run_store.transition_node_run(node_run_id, parked_as)
            await self.run_store.transition_run(run_id, parked_as)
        except Exception:
            logger.warning("parked Run %s could not be re-parked", run_id, exc_info=True)

    async def _resumable_pause_for(self, run: Run, moment: datetime) -> ParkedPause | None:
        """The one parked NodeRun this Run can be resumed through, or None.

        A single-node Run has one NodeRun; more than one would mean the node was
        restarted rather than continued, which is the state this tick exists to
        avoid creating. Refusing to guess between them is the honest answer.
        """
        from maistro.runs.consumption import resumable_pause

        node_runs = await self.run_store.list_node_runs(run.run_id)
        if len(node_runs) != 1:
            return None
        node_run = node_runs[0]
        attempts = await self.run_store.list_attempts(node_run.node_run_id)
        return resumable_pause(node_run, attempts, now=moment)

    async def _fail_unresolvable_run(self, run_id: str, reason: str) -> None:
        """Terminalize an owned Run this process can never execute (#251).

        Through the claim, not around it: `QUEUED` has no edge to `FAILED`,
        and the `QUEUED -> RUNNING` transition is also the mutex that stops
        two consumers disposing of the same Run twice. A concurrent tick that
        loses the claim finds the Run already terminal and does nothing.
        """
        try:
            await self.run_store.transition_run(run_id, RunStatus.RUNNING)
            await self.run_store.transition_run(run_id, RunStatus.FAILED, error=reason)
        except Exception:
            logger.warning("unresolvable Run %s could not be settled", run_id, exc_info=True)
            return
        logger.warning("admitted Run %s cannot be executed here: %s", run_id, reason)

    async def list_durable_triggers(self) -> list[TriggerDefinition]:
        """List the durable trigger definitions backing the reactor loop."""
        return await self.trigger_store.list_triggers()

    async def set_durable_trigger_enabled(self, trigger_id: str, enabled: bool) -> None:
        """Enable/disable one durable trigger without removing it."""
        await self.trigger_store.set_enabled(trigger_id, enabled)

    async def durable_invocations_for(self, event_id: int) -> list[Any]:
        """Handler invocations recorded for one durable event (delivery audit)."""
        return list(await self.handler_invocation_store.list_for_event(event_id))

    async def select_model(self, task: Any, budget: Any = None) -> Any:
        """Budget-constrained model selection via the wired cost-aware router."""
        return await self.llm_router.select(task, budget)

    async def select_embedding_model(self, input_size_tokens: int) -> Any:
        """Cheapest available embedding model that fits the input size."""
        return await self.llm_router.select_embedding(input_size_tokens)

    async def get_embedding_model(self, name: str) -> Any:
        """Look up one embedding model in the wired provider registry."""
        return await self.provider_registry.get_embedding_model(name)

    def replay_session(self, trace_id: str, *, accessor: str = "replay") -> ReplaySession:
        """Create a ReplaySession over the wired record store (ADR-055)."""
        from maistro.observability.replay import ReplaySession as _ReplaySession

        return _ReplaySession(self.record_store, trace_id, accessor=accessor)

    async def create_agent_identity(
        self, agent_id: str, *, seed: bytes | str | list[str] | None = None
    ) -> LifecycleIdentity:
        """Bootstrap a did:key identity for an agent (ADR-084)."""
        from maistro.identity.lifecycle import create_agent_identity

        identity_store, _, secret_store = self._identity_lifecycle_stores()
        return await create_agent_identity(
            agent_id,
            identity_store=identity_store,
            secret_store=secret_store,
            seed=seed,
        )

    async def issue_capability_token(
        self,
        agent_id: str,
        target_agent_id: str,
        capability: str,
        ttl_seconds: int = 3600,
    ) -> CapabilityToken:
        """Issue a signed, expiring capability token via the wired stores."""
        from maistro.identity.lifecycle import issue_capability_token

        identity_store, token_store, secret_store = self._identity_lifecycle_stores()
        return await issue_capability_token(
            agent_id,
            target_agent_id,
            capability,
            ttl_seconds,
            identity_store=identity_store,
            token_store=token_store,
            secret_store=secret_store,
        )

    async def verify_capability_token(self, token: CapabilityToken) -> bool:
        """Verify signature, expiry, and revocation against the wired store."""
        from maistro.identity.lifecycle import verify_capability_token

        _, token_store, _ = self._identity_lifecycle_stores()
        return await verify_capability_token(token, token_store=token_store)

    def _identity_lifecycle_stores(self) -> tuple[IdentityStore, TokenStore, SecretStore]:
        """The wired identity stores, or a loud error naming what is missing.

        Callers import maistro.identity.lifecycle first, so a missing `identity`
        extra has already raised the ImportError that names it; reaching the
        check below means the extra is present and the Container was simply
        built without the stores.
        """
        if self.identity_store is None or self.token_store is None or self.secret_store is None:
            raise RuntimeError("identity lifecycle stores are not wired on this Container")
        return self.identity_store, self.token_store, self.secret_store

    async def import_skill(self, request: SkillImportRequest, **kwargs: Any) -> SkillImportVerdict:
        """Run the fail-closed skill import pipeline against the wired stores."""
        from maistro.skills.import_pipeline import import_skill

        kwargs.setdefault("warden_scan", self.warden.scan)
        return await import_skill(
            request,
            registry=self.skill_registry,
            policy_store=self.policy_attachment_store,
            **kwargs,
        )

    def verify_skill_payload(self, skill_name: str, payload: str) -> tuple[bool, tuple[str, ...]]:
        """Per-use re-scan + content-hash check for an imported skill."""
        from maistro.skills.import_pipeline import verify_skill_payload

        return verify_skill_payload(
            skill_name,
            payload,
            policy_store=self.policy_attachment_store,
            registry=self.skill_registry,
        )

    async def invoke_code(
        self,
        ref: str,
        payload: dict[str, Any],
        principal: Principal,
    ) -> CodeResult:
        """Execute a signed code ref through the governed envelope (ADR-069).

        Resolve (signature recheck) -> Sentinel authorization -> Warden payload
        scan -> sandbox execution with an honest isolation label. Refused, not
        run, when no sandbox runtime is configured. Raises the registry's
        fail-closed errors for an unresolved/tampered ref.
        """
        # Read the wired registry so the DI field is consumed (wiring-reads).
        _ = self.code_registry
        return await self.code_invoker.invoke(ref, payload, principal)

    def persona_scorer(
        self,
        template_path: str,
        eval_index: int = 0,
        *,
        criteria: str = "",
        judge_model: Any = None,
        threshold: float = 0.5,
    ) -> Scorer:
        """Build a persona scorer: LLM judge when available, rubric otherwise.

        Loads the template's Nth eval as the deterministic RubricScorer
        fallback and upgrades to a DeepEval judge only when ``judge_model``
        is supplied and deepeval is importable (SPEC-192 graceful fallback).
        """
        from maistro.personas.scorer import RubricScorer, create_judge_scorer

        fallback = RubricScorer.from_yaml(template_path, eval_index)
        return create_judge_scorer(
            fallback.eval_name,
            criteria or fallback.eval_name,
            fallback=fallback,
            model=judge_model,
            threshold=threshold,
        )

    def oauth_client(
        self,
        providers: dict[str, OAuthProviderConfig],
        http: httpx.AsyncClient,
        secret_resolver: SecretResolver,
    ) -> OAuth2Client:
        """Build an OAuth2 (Auth Code + PKCE) client over the wired stores."""
        from maistro.auth.oauth import OAuth2Client, default_id_token_verifier

        return OAuth2Client(
            providers,
            self.oauth_state_store,
            http,
            secret_resolver,
            id_token_verifier=default_id_token_verifier(),
        )

    def ensure_extension_policy_engine(self) -> ExtensionPolicyEngine:
        """Return the organization/Workspace extension policy engine (#971).

        The default engine configures nothing: evaluation passes every
        candidate with an explicit "the layer imposes nothing" trace, so
        wiring the policy layer changes no behavior until an operator sets a
        policy — but every install decision gains audit evidence from then
        on. Hosts with a policy backend replace ``extension_policy_engine``.
        """
        from maistro.extensions.policy import ExtensionPolicyEngine

        if self.extension_policy_engine is None:
            self.extension_policy_engine = ExtensionPolicyEngine()
        return self.extension_policy_engine

    def ensure_extension_install_service(self) -> ExtensionInstallService:
        """Return the governed extension install lifecycle service (#953).

        Lazily built over the process-lifetime in-memory store. The activation
        loader is deliberately unwired at this layer: a deployment without an
        activation substrate can inspect and decide, but installation fails
        closed with a clear error instead of improvising code execution. Hosts
        that own activation replace ``extension_install_service`` with one
        built over their own loader. A host that prewires the service over
        its own loader *and* store need not mirror the store onto
        ``extension_install_store``; this method synchronizes the field from
        the supplied service so every reader observes the one canonical
        store the returned service owns.
        """
        from maistro.extensions.service import ExtensionInstallService, UnwiredExtensionLoader
        from maistro.extensions.store import InMemoryExtensionStore
        from maistro.extensions.tenancy import TenantScopedExtensionState

        if self.extension_install_service is None:
            if self.extension_install_store is None:
                self.extension_install_store = InMemoryExtensionStore()
            self.extension_install_service = ExtensionInstallService(
                self.extension_install_store,
                loader=UnwiredExtensionLoader(),
                policy_engine=self.ensure_extension_policy_engine(),
                runtime_state=self.extension_runtime_state or TenantScopedExtensionState(),
            )
        else:
            self.extension_install_store = self.extension_install_service.store
        return self.extension_install_service

    def ensure_extension_health_service(self) -> ExtensionHealthService:
        """Return the extension operational-view facade (#978, M9-I3).

        Built over the same install-store instance the install-lifecycle
        service uses, so health projections read the one canonical record of
        activation. ``create_container`` wires the SQLite twin for the health
        store whenever durable storage is configured; the in-memory fallback
        below is only reached by deliberately ephemeral containers and tests.
        """
        from maistro.extensions.health import ExtensionHealthService, InMemoryExtensionHealthStore

        # Ensure the lifecycle side exists first so both services share the
        # one store instance; building them independently could fork the
        # canonical record into two drifting copies. Take the store from the
        # returned service, not from the container field: a host that
        # prewired the service over its own store may never have mirrored
        # the store onto ``extension_install_store``, and reading the field
        # directly could project health from an empty fork.
        install = self.ensure_extension_install_service()
        if self.extension_health_service is None:
            self.extension_health_service = ExtensionHealthService(
                install.store,
                self.extension_health_store or InMemoryExtensionHealthStore(),
            )
        return self.extension_health_service

    def ensure_catalog_service(self) -> CatalogService:
        """Return the private organizational extension catalog service (#979).

        Lazily built over the process-lifetime in-memory store. The store is
        cached back onto the container so callers that bypass the service see
        the same snapshot the API serves.
        """
        from maistro.extensions.catalog_service import CatalogService, InMemoryCatalogStore

        if self.catalog_service is None:
            store = self.catalog_store or InMemoryCatalogStore()
            self.catalog_store = store
            self.catalog_service = CatalogService(store)
        return self.catalog_service

    async def wake_external_graph_result(self, task: Any) -> None:
        """Write an A2A completion into its canonical parent Graph pause.

        A2A task state is only a transport receipt. The metadata stamped at
        dispatch identifies the canonical Run and NodeRun that own the pause;
        this method is the reachable production waker for terminal receipts.
        """
        if self.graph_run_store is None:
            return
        metadata = getattr(task, "metadata", None)
        if not isinstance(metadata, dict):
            return
        run_id = str(metadata.get("parent_run_id") or "")
        node_id = str(metadata.get("parent_node_id") or "")
        raw_status = getattr(task, "status", None)
        status = str(getattr(raw_status, "value", raw_status) or "")
        if not run_id or not node_id or status not in {"completed", "failed", "cancelled"}:
            return
        try:
            await self.graph_run_store.submit_external_result(
                run_id,
                node_id,
                {
                    "status": status,
                    "task_id": str(getattr(task, "id", "")),
                    "result": getattr(task, "result", None),
                    "error": getattr(task, "error", None),
                },
            )
        except (KeyError, ValueError):
            # The parent may have timed out, been answered, or been purged
            # before an at-least-once receipt arrived. Its canonical outcome
            # remains authoritative and must not be rewritten here.
            logger.info(
                "A2A completion did not wake parent Run %s node %s",
                run_id,
                node_id,
            )

    def _schedule_external_graph_result(self, task: Any) -> None:
        """Schedule the async canonical wake from A2A's synchronous receipt API."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.warning("cannot schedule A2A completion without a running event loop")
            return
        scheduled = loop.create_task(
            self.wake_external_graph_result(task),
            name=f"a2a-graph-wakeup-{getattr(task, 'id', 'unknown')}",
        )
        scheduled.add_done_callback(
            lambda completed: None if completed.cancelled() else completed.exception()
        )


def _wire_schedule_admission(
    run_store: RunStore,
    template_store: GraphTemplateStore | None,
    schedule_store: ScheduleStore,
) -> ScheduleRunAdmitter | None:
    """The third admitter, from the three stores the spine already wired.

    Until now `ScheduleRunAdmitter` had no production caller at all — #251
    found it admitting Runs nothing executed, and the other half of that gap
    is that nothing constructed it either, so the live scheduler grew its own
    create-and-advance logic instead (#231).

    A function rather than an inline conditional because `create_container` is
    already at the complexity ceiling: one more branch in it is one more thing
    that has to be read to answer any other question about the wiring.
    """
    if template_store is None:
        return None
    return ScheduleRunAdmitter(run_store, template_store, schedule_store)


def _identity_lifecycle_stores() -> tuple[
    IdentityStore | None, TokenStore | None, SecretStore | None
]:
    """In-memory identity lifecycle stores, or none when the extra is missing.

    maistro.identity is the `identity` extra, which cannot install on every
    image this Container runs in (coincurve has no cp314 wheel; the Hive image
    is Python 3.14). A missing extra leaves the three stores unwired rather
    than refusing the whole Container: the identity methods import
    maistro.identity.lifecycle themselves, so a caller that actually needs an
    identity still gets the ImportError that names the extra.
    """
    try:
        from maistro.identity.lifecycle import (
            InMemoryIdentityStore,
            InMemorySecretStore,
            InMemoryTokenStore,
        )
    except ImportError as exc:
        logger.warning("Identity lifecycle stores not wired: %s", exc)
        return None, None, None
    return InMemoryIdentityStore(), InMemoryTokenStore(), InMemorySecretStore()


async def _wire_campaign_backend(db_pool: Any) -> CampaignStore:
    """The campaign backend follows the SQLite pool; without one, the
    in-memory fallback (whose wiring logs the durability cost) stands in."""
    if db_pool is not None:
        return await wire_campaign_store(db_pool)
    return wire_in_memory_campaign_store()


async def _wire_working_memory_backend(
    db_pool: Any, *, pg_pool: Any = None
) -> WorkingMemoryManager:
    """Working memory follows the pool the deployment selected, PostgreSQL
    first, for the same reason campaigns and Goals do (#301, #105): the
    observation log is only lossless if it outlives the process, and the
    in-memory fallback says so loudly when there is no database at all."""
    return await wire_working_memory(db_pool, pg_pool=pg_pool)


async def _boot_model_binding(store: Any, binding: Any, enabled: bool) -> Any:
    """Register the compatibility Binding under one stable id (#3333).

    A revoked compatibility Binding leaves the Container booting without it.
    """
    from maistro.capabilities.binding_store import BindingNotFound, register_boot_binding

    if not enabled:
        return None
    try:
        return await register_boot_binding(store, binding)
    except BindingNotFound:
        logger.warning("compatibility model Binding %s stays revoked", binding.binding_id)
        return None


def _boot_model_client(client: Any, egress: Any, binding: Any) -> Any:
    return None if binding is None else client(egress, binding)


async def _provision_configured_workspace(
    workspace_store: WorkspaceStore, workspace_id: str
) -> None:
    """Provision the configured Workspace and its owner at composition, not
    left to the first operator action (#1152 review): the default server path
    admits Runs into `workspace_id` from the first request, while the Run read
    boundary answers on Workspace membership held in this store — a fresh
    deployment whose Workspace row and owner membership did not exist yet
    would admit Runs it could then never read, and the HTTP API cannot help
    because it mints ids rather than accepting this one. `create` also files
    the Root Project, which the spine primed already and `create_root` treats
    as create-or-return, and grants its creator the OWNER membership the
    boundary reads. Idempotent: a restart (or a replica that won a concurrent
    first start) finds the row and skips the write; a lost create race is
    re-checked before failing, so only a store that cannot see the row it
    just refused to duplicate raises."""
    if await workspace_store.get(workspace_id) is None:
        try:
            await workspace_store.create(
                creator_user_id=DEFAULT_WORKSPACE_OWNER,
                name=workspace_id,
                workspace_id=workspace_id,
            )
        except Exception:
            if await workspace_store.get(workspace_id) is None:
                raise


@dataclass
class _BackendStores:
    """What one database-URL decision wires, before the Container composes it.

    Kept out of ``create_container`` so adding a backend does not grow the
    composition function's branch count — the same reasoning #122 applied to
    ``_wire_prompt_manager``. ``holds_*`` and ``usage_log`` carry the SQLite
    branch's ownership/restoration decisions exactly as the inline branch
    used to set them; ``create_container`` still resolves the caller-supplied
    pool afterwards and re-derives the usage log from the chosen pool.
    """

    db_pool: Any = None
    session_conn: Any = None
    schedule_conn: Any = None
    history_conn: Any = None
    pg_pool: Any = None
    quota_tracker: Any = None
    learning_store: Any = None
    outcome_store: Any = None
    session_store: Any = None
    stores_memory_backed: bool = False
    holds_db_pool: bool = False
    holds_pg_pool: bool = False
    usage_log: Any = None
    usage_log_persistence: Any = None


async def _wire_backend_stores(
    config: AgentConfig,
    *,
    embeddings: EmbeddingClient | None,
    supplied_pg_pool: Any,
    exposure_mode: MemoryExposureMode,
) -> _BackendStores:
    """Select and open the store backend ``config.database_url`` names."""
    backend = _BackendStores()
    if config.database_url.startswith("sqlite:"):
        # A pathless `sqlite://` selects SQLite's in-memory database: the
        # store classes are the durable twins, but nothing survives restart.
        # Recorded so health reports the real disposition (#72).
        backend.stores_memory_backed = _sqlite_database_path(config.database_url) == ":memory:"
        (
            backend.db_pool,
            backend.session_conn,
            backend.schedule_conn,
            backend.history_conn,
            backend.quota_tracker,
            backend.learning_store,
            backend.outcome_store,
            backend.session_store,
        ) = await _wire_sqlite_backend(config.database_url, exposure_mode=exposure_mode)
        # All four connections were opened for this container (#1161);
        # `aclose` closes them. The pg branch below sets its flag for the same
        # reason.
        backend.holds_db_pool = True
        from maistro.quota.sqlite_usage_log import SqliteUsageLog

        backend.usage_log_persistence = SqliteUsageLog(backend.db_pool)
        await backend.usage_log_persistence.ensure_schema()
        backend.usage_log = await backend.usage_log_persistence.restore()
    elif config.database_url.startswith(POSTGRES_SCHEMES):
        (
            backend.pg_pool,
            backend.quota_tracker,
            backend.learning_store,
            backend.outcome_store,
            backend.session_store,
        ) = await _wire_postgres_backend(
            config.database_url,
            embeddings,
            supplied_pool=supplied_pg_pool,
            exposure_mode=exposure_mode,
        )
        backend.holds_pg_pool = supplied_pg_pool is None
    else:
        _require_ephemeral_is_deliberate(config.database_url)
        backend.quota_tracker = InMemoryQuotaTracker()
        backend.learning_store = InMemoryLearningStore(exposure_mode=exposure_mode)
        backend.outcome_store = InMemoryOutcomeStore(exposure_mode=exposure_mode)
        backend.session_store = InMemorySessionStore()
    return backend


async def create_container(
    config: AgentConfig,
    *,
    harness_adapters: dict[str, HarnessAdapter] | None = None,
    embeddings: EmbeddingClient | None = None,
    pg_pool: Any = None,
    effect_context: CapabilityEffectContext | None = None,
    capability_bindings: Iterable[Binding] = (),
    capability_credentials: CredentialRouter | None = None,
    provider_adapter_catalog: ProviderAdapterCatalog | None = None,
    discovery_context: Any | None = None,
) -> Container:
    """Wire all dependencies and create the container.

    `harness_adapters`, if given, is passed straight through to
    `_wire_harness_adapters` -- see that function for why this container
    cannot construct a real `RsiCycleHarnessAdapter` (`"rsi_cycle"`) on its
    own and instead leaves the map for the caller to populate.

    `embeddings` turns on similarity search over durable memory (#188). It is a
    caller-supplied object for the same reason as the harness adapters: an
    embedding client is a deployment's choice of model and endpoint, and
    `AgentConfig` carries no way to name one. Without it the PostgreSQL
    learning store is keyword-only and the embedding column stays NULL, which
    is the honest state for a deployment with no embedding model rather than a
    degraded one.

    A client whose width the schema cannot store is refused here rather than at
    the first write -- see `memory.vectors.require_matching_dimension`.
    `pg_pool`, if given, is a live `asyncpg.Pool` and selects the PostgreSQL
    stores — durable events included (#135). When it is not given and
    `config.database_url` names PostgreSQL, this container opens one itself
    (#122).

    Both paths exist, and the parameter is not vestigial now that the URL path
    works. #135 landed first and could only offer the parameter, because
    deciding which backend a URL names and owning the pool's lifetime was
    #122's work and this container still refused `postgresql://` outright. #122
    closed that. What the parameter still buys is a caller that already holds a
    pool — a test with a fixture, an embedding application that opened its own
    — being able to hand it over rather than have a second one opened against
    the same server.

    A supplied pool wins over the URL. The caller naming a concrete pool is
    more specific than a string saying which server to reach, and silently
    opening a second pool while the given one sat unused is the shape of bug
    that reads as "PostgreSQL is configured and nothing is durable".

    `capability_bindings` and `capability_credentials` are the explicit
    Workspace provisioning seam for retained external-effect nodes. They never
    accept secret values in Graph input; omitted provisioning leaves the
    canonical Binding authority empty and therefore fails closed.

    `provider_adapter_catalog` is the out-of-tree provider seam (M9-E1, #961):
    a host that registered third-party adapters through
    `register_adapter_models` on its own catalog hands that catalog here, and
    every `AgentConfig.provider_adapters` entry wired against those ids
    resolves. Omitted, the container composes a fresh catalog (reference
    adapter only) — the pre-SDK behavior.
    """
    if not config.router_api_key:
        msg = "ROUTER_API_KEY is required."
        raise ConfigError(msg)

    # The outbound guard is on for every request this process makes (#155), so
    # the endpoints it is *supposed* to reach have to be named before the first
    # one. Seeded from configuration rather than a list kept here, so moving a
    # gateway moves its allowance with it.
    from maistro.config.settings import get_settings

    configure_outbound_policy(
        *configured_endpoints(config),
        *configured_endpoints(get_settings()),
    )

    warden = Warden()
    learning_extractor = ToolCorrectionExtractor()
    # The deployment's declared memory posture (ADR-057 / SPEC-062126-6a31).
    # Every store this container builds receives it; the stores themselves stay
    # fail-closed when constructed without one, so a store built outside this
    # wiring cannot mutate memory silently.
    exposure_mode: MemoryExposureMode = config.memory.exposure_mode
    # Two different handles, deliberately not one. `db_pool` is the SQLite
    # connection the durable-event stores are written against; `pg_pool` is an
    # asyncpg pool. Collapsing them into one `Any` was how the durable-event
    # wiring below came to assume "a database is configured" means "SQLite".
    db_pool: Any = None
    session_conn: Any = None
    schedule_conn: Any = None
    history_conn: Any = None
    # Held aside before the URL branch runs, because that branch rebinds
    # `pg_pool`. Rebinding it unconditionally — which is what merging #122 into
    # #135 first did — drops the parameter on the floor, and a caller-supplied
    # pool silently becomes in-memory durable events: the exact failure #135
    # exists to have fixed, reintroduced by the change that generalised it.
    supplied_pg_pool = pg_pool
    pg_pool = None
    holds_pg_pool = False
    holds_db_pool = False
    usage_log = get_default_usage_log()
    usage_log_persistence: Any = None
    stores_memory_backed = False
    try:
        stores = await _wire_backend_stores(
            config,
            embeddings=embeddings,
            supplied_pg_pool=supplied_pg_pool,
            exposure_mode=exposure_mode,
        )
        db_pool = stores.db_pool
        session_conn = stores.session_conn
        schedule_conn = stores.schedule_conn
        history_conn = stores.history_conn
        pg_pool = stores.pg_pool
        quota_tracker = stores.quota_tracker
        learning_store = stores.learning_store
        outcome_store = stores.outcome_store
        session_store = stores.session_store
        stores_memory_backed = stores.stores_memory_backed
        holds_db_pool = stores.holds_db_pool
        holds_pg_pool = stores.holds_pg_pool
        usage_log = stores.usage_log
        usage_log_persistence = stores.usage_log_persistence
        pg_pool = _resolve_pg_pool(supplied=supplied_pg_pool, from_url=pg_pool)

        usage_log, usage_log_persistence = await _wire_usage_log(db_pool)

        # Prompt persistence is selected by the same backend decision as the
        # rest of the Container, but kept out of this composition function so adding a
        # backend does not grow the orchestration branch count (#122).
        prompt_manager = await _wire_prompt_manager(pg_pool=pg_pool, db_pool=db_pool)

        episodic_store = await _wire_episodic_store(
            database_url=config.database_url,
            pg_pool=pg_pool,
            db_pool=db_pool,
            exposure_mode=exposure_mode,
        )
        archive_store = build_archive_store(config.archive_url)
        # Built here rather than below, because the admission seam routes on it: a
        # separately-constructed default registry would disagree with the one the
        # rest of the container uses (POC mode, or any custom table).
        intent_registry = build_intent_registry()
        (
            project_scope_store,
            run_store,
            task_admitter,
            graph_template_store,
            schedule_store,
            graph_continuations,
        ) = await wire_execution_spine(
            db_pool,
            workspace_id=config.workspace_id,
            intents=intent_registry,
            pg_pool=pg_pool,
            schedule_conn=schedule_conn,
            # The same archive tier the Container holds, handed to the one
            # subsystem that writes to it (#273). Until this line the field was
            # built, stored, and read by nothing -- the defect
            # `quality/wiring-reads-baseline.json` recorded as "Retirement or a
            # reader is its own issue". This is the reader.
            archive_store=archive_store,
            # Not primed here: the Root Project is minted only after the
            # canonical Workspace authority exists (#37). Priming used to run
            # inside this call, before `wire_workspace_store` had provisioned
            # the configured Workspace — exactly the "admitter mints a Root
            # for a Workspace no canonical row owns" hole the admission fence
            # now refuses. The priming call moved below the provisioning.
            prime=False,
        )
        # The same `project_scope_store` object the spine just selected, not a
        # second resolution of the same question: a Workspace whose Root Project is
        # filed in another database is a Workspace whose Runs cannot be filed.
        persona_store = await wire_persona_store(
            db_pool,
            project_store=project_scope_store,
            pg_pool=pg_pool,
        )
        workspace_store = await wire_workspace_store(
            db_pool,
            project_store=project_scope_store,
            persona_store=persona_store,
            pg_pool=pg_pool,
        )
        # The configured Workspace is provisioned at composition, not left to
        # the first operator action (#1152 review) — why is on the helper.
        # This now runs BEFORE the spine is primed (#37): provisioning is what
        # gives the admission fence a Workspace row to verify against, so the
        # eager Root below proves the authority rather than bypassing it.
        await _provision_configured_workspace(workspace_store, config.workspace_id)
        # The eager-Root guarantee, kept: the default Workspace's Root exists
        # before the first request, so a misconfigured scope store fails at
        # startup rather than on somebody's first task. Resolving it through
        # the admitter is itself verified — an id the canonical store does not
        # own refuses here, loudly, instead of minting an orphan Root.
        await task_admitter.admitter_for(config.workspace_id)
        backlog_store = await wire_backlog_store(
            db_pool,
            project_store=project_scope_store,
            pg_pool=pg_pool,
        )
        backlog_history_store = await wire_backlog_history_store(
            history_conn,
            project_store=project_scope_store,
            pg_pool=pg_pool,
        )
        # Campaigns ride the SQLite pool when there is one; a PostgreSQL
        # deployment gets the in-memory fallback plus a startup warning naming
        # the cost, rather than a silent durability lie (#103, AC-5).
        campaign_store: CampaignStore | None = await _wire_campaign_backend(db_pool)
        # The canonical Goal store rides the same backend decision, upgraded where
        # the deployment offers it: a PostgreSQL pool always selects the durable
        # PgGoalStore, creating the migration-063 tables when the database has not
        # run `alembic upgrade head` yet — the event stores' "wiring creates the
        # schema it needs" contract, never a second (in-process) backend (#1572).
        # Without a PG pool, SQLite selects its twin and no database selects memory
        # with a warning.
        # The authorized `goal_reader` seam is derived on
        # the Container from this store and the Workspace store. Later in this
        # composition the store is wrapped by `CanonicalGoalChangeBridge` (the
        # #804 activation seam) so committed changes reach the reconciliation
        # control plane; the admitter below keeps the raw authority on purpose.
        goal_store = await wire_goal_store(db_pool, pg_pool=pg_pool)
        # Referral attribution rides the same backend decision (#2717, M7-B5):
        # a PostgreSQL pool selects the durable PgReferralAttributionStore,
        # creating the migration-076 table at wiring when the chain has not
        # run yet; SQLite selects its twin; no database selects memory with a
        # warning, because referral provenance that dies with the process is
        # not the durable attribution the M7 epic asks for.
        referral_attribution_store = await wire_referral_attribution_store(db_pool, pg_pool=pg_pool)
        working_log = await _wire_working_memory_backend(db_pool, pg_pool=pg_pool)
        node_template_store = await wire_node_template_store(db_pool, pg_pool=pg_pool)
        # Same backend the spine just chose (#1176): claims beside the Runs they
        # reconcile, or the tiers cannot answer a restart the same way.
        task_idempotency = await wire_task_idempotency(db_pool, pg_pool=pg_pool)
        # Task acceptance policy (#2315): the in-memory policy ships live on
        # the admission path — every submission consults it — and an operator
        # denies a (user, agent) pair by configuration
        # (``TASK_POLICY_DENIED_PAIRS``), installed here from the same Settings
        # the auth selector reads. A hand-built field mutation is the second
        # way in, not the only one: a deployed process that could never say no
        # would be a gate with the shape of a gate.
        task_acceptance_policy = InMemoryTaskAcceptancePolicy()
        apply_configured_denials(task_acceptance_policy, get_settings().task_policy_denied_pairs)
        schedule_admitter = _wire_schedule_admission(
            run_store, graph_template_store, schedule_store
        )
        # The backend the spine just chose (#1176 pattern): the Goal control
        # plane lives beside the Runs it reconciles, so a restart answers from
        # the same database the Runs do (M3 #806).
        goal_reconciliation_store = await wire_goal_reconciliation(pg_pool=pg_pool, db_pool=db_pool)
        # The #805 decide-half, production composition: the fact-driven policy
        # answers each claimed Goal's consultation from durable facts, and the
        # admitter fulfils a run admission through the same admission seam as
        # tasks and schedules — one canonical QUEUED Run bound to the Goal and
        # the revision it was admitted against, which the consumer tick then
        # claims, executes and settles under the canonical lineage. Both read
        # the same stores wired above; neither is a second authority.
        goal_reconciliation_policy = FactDrivenReconciliationPolicy()
        goal_reconciliation_admitter = GoalRunAdmitter(run_store, goal_store)
        chat_admitter = wire_chat_admission(
            run_store,
            project_scope_store,
            workspace_id=config.workspace_id,
            intents=intent_registry,
        )
        # Per-Workspace working-memory projection (ADR-082226-5104 §5): a lazy,
        # evictable, disposable hot layer hydrated from the authoritative
        # episodic store. The manager is bound to this instance's Workspace —
        # one instance is one Workspace — so the policy's Layer 1/Layer 4 can
        # never address another Workspace's graph, structurally. Backs Layer 1
        # indexed recall (BM25 + stored embeddings) and the Layer 4 entity
        # graph; every failure degrades loudly to the durable path.
        hot_working_memory = HotWorkingMemoryManager(
            workspace_id=config.workspace_id,
            episodic_store=episodic_store,
            # The same client #188 wires for durable memory similarity.
            embedding_client=embeddings,
        )
        context_assembly_policy = DefaultContextAssemblyPolicy(
            episodic_store=episodic_store,
            outcome_store=outcome_store,
            project_store=project_scope_store,
            # The same client #188 wires for durable memory similarity. Absent, the
            # hybrid score is its lexical term alone rather than a second formula.
            embedding_client=embeddings,
            working_memory=hot_working_memory,
        )
        # The per-Workspace working-memory projection (#776), over the same
        # durable stores everything else in this container reads: episodic memory
        # through each Workspace's own Project tree, Run provenance through the
        # Run store's workspace axis. The projection is disposable process-local
        # state and holds no durable truth, so it needs no shutdown write.
        working_memory = build_workspace_working_memory(
            episodic=episodic_store,
            projects=project_scope_store,
            runs=run_store,
        )

        router = RouterEngine()
        classifier = ClassifierEngine()
        context_builder = ContextBuilder()
        strike_tracker = _wire_strike_tracker(
            enabled=config.security.strike_tracking_enabled, pg_pool=pg_pool
        )

        gate = Gate(warden=warden, strike_tracker=strike_tracker)
        from maistro.security.permission_policy import (
            build_permission_table,
            describe_permission_table,
        )
        from maistro.security.sentinel.policy import Sentinel

        audit_log = await _wire_audit_log(pg_pool=pg_pool, db_pool=db_pool)
        extension_health_store = await _wire_extension_health_store(db_pool=db_pool)
        permission_table = build_permission_table(
            preset=config.security.permission_preset,
            permissions=config.security.permissions,
        )
        # Recovery is an administrative capability; its capability check goes
        # through the same fail-closed table below, so a deployment that arms
        # nothing denies recovery actions too until it configures permissions.
        # Graph node execution is a synthetic (non-tool) action, so its host
        # authorization lives in tier records, not in the tool table (#845).
        tier_policy = _configure_strike_recovery_policy()
        logger.info("Sentinel permission table: %s", describe_permission_table(permission_table))
        # SPEC-247 / ADR-068 §D. Without this, Sentinel._check_elevation_grant is a
        # permanent no-op, so a grant a human/owner already cleared could never be
        # honoured. Starts empty, and is only consulted AFTER the capability check,
        # the budget check and the BLOCKED check have all already passed -- a grant
        # can therefore never flip authorized False -> True, only needs
        # "self_elevation"/"scoped_2fa" -> "none".
        elevation_store = await _wire_elevation_store(pg_pool=pg_pool, db_pool=db_pool)
        # Canonical capability state is created BEFORE Sentinel so the permission
        # source can hold the same registry the container exposes (#1165,
        # ADR-072726-0d6b): a runtime capability disable (set_enabled) must reach
        # Sentinel's next decision through this live source, without a restart.
        from maistro.capabilities.bootstrap import default_capability_registry
        from maistro.security.sentinel.permission_source import CapabilityPermissionSource

        # Delegated authority is host-owned state, separate from the manifest
        # roster. The durable store is wired from the same backend as the other
        # canonical stores, so a host grant survives a restart (#845); a process
        # with no relational backend falls back to the in-memory seam without
        # changing the Agent or Graph execution paths.
        delegation_authority = await _wire_delegation_authority(pg_pool=pg_pool, db_pool=db_pool)
        capabilities = default_capability_registry()
        sentinel = Sentinel(
            warden=warden,
            permission_table=permission_table,
            permission_source=CapabilityPermissionSource(
                base=permission_table,
                capabilities=capabilities,
            ),
            audit_log=audit_log,
            tier_policy=tier_policy,
            elevation_store=elevation_store,
            integrity_signer=_wire_sentinel_signer(),
            delegation_authority=delegation_authority,
        )
        strike_recovery = _wire_strike_recovery(
            tracker=strike_tracker,
            sentinel=sentinel,
            audit_log=audit_log,
        )

        # --- P1 resilience policies (ADR-066) --------------------------------
        from maistro.resilience.p1 import InMemoryResiliencePolicyStore, default_policies

        resilience_policies = InMemoryResiliencePolicyStore(
            default_policies(), include_defaults=False
        )

        # --- Durable events (ADR-086) ----------------------------------------
        from maistro.events.bus import EventBus
        from maistro.events.durable_log import append_from_bus_event
        from maistro.events.processing import HTTPHandlerCaller

        (
            durable_event_log,
            trigger_store,
            handler_invocation_store,
            consumer_cursor_store,
        ) = await _wire_durable_events(pg_pool, db_pool)
        handler_caller = HTTPHandlerCaller(handler_invocation_store)
        sentinel.attach_event_log(durable_event_log)
        # Publish the decision verification-key references at composition time
        # (ids only, never key bytes): this startup line is the out-of-band
        # record operators pin verifiers against (ADR-073 amendment, #69).
        logger.info(
            "Sentinel decision verification keyring: %s", sorted(sentinel.verification_keyring)
        )

        event_bus = EventBus()

        # ADR-086 builtin action handlers + recipe catalog (#2313 CONNECT).
        # Recipes land disabled so localhost defaults cannot fire until ops arm them.
        from maistro.events.wiring import wire_legacy_trigger_surface

        wire_legacy_trigger_surface(event_bus)

        # ADR-047 delivery gateway (#2312 CONNECT): process ChannelRegistry with
        # the default log channel so outbound dispatch is process-reachable.
        from maistro.delivery.wiring import wire_process_delivery_gateway

        wire_process_delivery_gateway()

        async def _persist_bus_event(event: Any) -> None:
            # Bridge: every in-memory bus event is appended to the durable log.
            await durable_event_log.append(**append_from_bus_event(event))

        # Durable persistence is an authoritative pre-handler adapter: a failed
        # append aborts emission instead of manufacturing trigger success.
        event_bus.subscribe(_persist_bus_event, before_handlers=True)

        # --- LLM provider registry + cost-aware router (SPEC-070226-cb8d) ----
        from maistro.providers.config import (
            load_provider_registry,
            load_quota_allocations,
        )
        from maistro.providers.registry import InMemoryProviderRegistry
        from maistro.providers.router import CostAwareRouter

        provider_registry = (
            load_provider_registry(config.provider_config_path)
            if config.provider_config_path
            else InMemoryProviderRegistry()
        )
        if config.provider_config_path:
            # Declared quota allocations (#2614) are validated at boot like
            # the rest of the file: malformed numbers must stop startup, not
            # surface as a mid-cycle parse error when a deployment finally
            # registers the budgets. Registration itself stays the
            # deployment's explicit act — no config file self-authorizes
            # enforcement (the quota slice is opt-in pending audited opening
            # balances, so a boot-time auto-register would also reset spend
            # accounting on every restart).
            load_quota_allocations(config.provider_config_path)
        llm_router = CostAwareRouter(provider_registry)

        # --- Observability record/replay + PII tiers (ADR-055) ---------------
        from maistro.observability.replay import InMemoryRecordStore
        from maistro.observability.tiers import PIIDetector

        record_store = InMemoryRecordStore()
        pii_detector = PIIDetector(mode="prod")

        # --- Identity lifecycle (ADR-084) -------------------------------------
        identity_store, token_store, secret_store = _identity_lifecycle_stores()

        # --- Skill registry + import pipeline (ADR-083) ----------------------
        from maistro.skills.import_pipeline import InMemoryPolicyAttachmentStore
        from maistro.skills.registry import InMemorySkillRegistry

        skill_registry = InMemorySkillRegistry()
        policy_attachment_store = InMemoryPolicyAttachmentStore()

        # --- Signed code registry + governed execution (ADR-069, #59) ---------
        from maistro.code_registry.execution import CodeInvoker
        from maistro.code_registry.registry import CodeRegistry

        # No default verifier and no default sandbox: an empty registry refuses
        # every registration (unsigned) and the invoker refuses every execution
        # (no runtime) until a deployment wires its own key + microVM backend —
        # the ADR-069 degraded-but-honest default.
        code_registry = CodeRegistry()
        code_invoker = CodeInvoker(
            code_registry,
            sentinel=sentinel,
            warden_scan=warden.scan,
        )

        # The live agent map every wiring closure below reads. Populated later by
        # `create_agents`; the closures capture the dict, not its contents.
        agents: dict[str, Agent] = {}

        # --- Hierarchical orchestration (ADR-101) ------------------------------
        harness_registry, hierarchy = _wire_hierarchy(agents, skill_registry)

        # --- Canonical capability effects (#55/#1133) --------------------------
        # Use the same database authority as the Container so a recovered Attempt
        # cannot repeat an effect merely because this process restarted. A caller
        # may inject a fully composed context when its deployment owns the stores.
        capability_effects = await _wire_capability_effects(
            effect_context=effect_context,
            pg_pool=pg_pool,
            db_pool=db_pool,
            database_url=config.database_url,
            capability_bindings=capability_bindings,
            capability_credentials=capability_credentials,
            quota_tracker=quota_tracker,
            usage_log=usage_log,
            provider_registry=provider_registry,
        )
        # The Workspace self-improvement flag is the standing approval for
        # run-scoped evaluation effects (ADR-122826-b452). Composed before any
        # consumer holds the context, so every egress over it sees the resolver.
        from maistro.runs.self_improvement import (
            RunEvaluator,
            configured_evaluator_bindings,
            install_self_improvement_approval,
        )
        from maistro.workspaces.self_improvement import SelfImprovementSettings

        self_improvement = SelfImprovementSettings(workspace_store)
        evaluator_bindings = configured_evaluator_bindings(config)
        install_self_improvement_approval(
            capability_effects,
            settings=self_improvement,
            runs=run_store,
            evaluator_bindings=evaluator_bindings,
        )

        # Workshop Agent delegation grants (#2882) ride the same backend
        # decision as referral attribution (#2717): a PostgreSQL pool selects
        # the durable store, creating the grants table at wiring; SQLite
        # selects its twin; no database selects the in-memory reference with
        # a loud warning, because an authority that forgets its own
        # revocations on restart is not the delegated authority #2882 asks
        # for. Wired after `capability_effects` so the audit envelopes for
        # grant/revoke/admission append to the canonical EventStore the
        # process actually publishes through — the same envelope authority
        # every other canonical event rides — rather than a lookalike store
        # reconstructed here. `RunStoreBoundary` (main's production
        # admission fence) is handed this store, so delegated admission and
        # resumption re-decide against the durable grant on every call.
        workshop_agent_grant_store = await wire_workshop_agent_grant_store(
            db_pool,
            pg_pool=pg_pool,
            workspace_store=workspace_store,
            event_store=capability_effects.event_store,
        )
        from maistro.workspaces.agent_delegation.custody import wire_delegation_custody

        delegation_custody = await wire_delegation_custody(
            db_pool,
            pg_pool=pg_pool,
            grant_store=workshop_agent_grant_store,
            workspace_store=workspace_store,
            event_store=capability_effects.event_store,
        )
        from maistro.workspaces.agent_delegation.enforcement import AgentEffectGate

        capability_effects.invocations.install_agent_gate(
            AgentEffectGate(
                workshop_agent_grant_store.agents,
                capability_effects.event_store,
            )
        )

        # --- Governed communication adapters (#2707) -----------------------------
        # An operator-declared ``communication.email`` Binding becomes a real
        # Channel on the process delivery registry, so an external-interaction
        # invitation leaves through the same Binding/Invocation authority every
        # other capability effect uses -- and through no other path. With no such
        # Binding nothing is registered: the gateway keeps its log default rather
        # than opening a relay beside the effect boundary.
        from maistro.delivery.wiring import register_governed_channels

        register_governed_channels(capability_effects, capability_bindings)

        # One active model Binding per container, composed over the container's
        # own governed effect context. Compatibility callers may derive a scoped
        # copy, but they register it in this same BindingStore before the
        # Invocation starts; no app-specific registry or effect authority
        # exists. The binding names the deployment's default gateway credential
        # so acquire() can route the call through the same scoped pool the
        # operator-declared Bindings use.
        from maistro.capabilities.binding import Binding
        from maistro.capabilities.model_chat import GovernedModelChatClient, ModelChatEgress
        from maistro.capabilities.providers.llm_gateway import (
            DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            GatewayEndpoint,
        )
        from maistro.credentials.types import CredentialRecord

        # The replayable canonical-Envelope -> durable-log projection (#2506),
        # composed beside the canonical EventStore the container actually
        # publishes through. That store decides the projection's backend and
        # connection — pool, SQLite connection, or in-memory — because a
        # caller may inject a composed `effect_context` whose event authority
        # is not the container's own database (#2506 review): an injected
        # context skips `wire_canonical_events`' schema work, so selecting the
        # projection from the container's pools could build the registry on a
        # database that has no `canonical_event_stream_watermarks` table
        # (every publisher emission then fails at registration), or read
        # another database's watermark. The publisher registers streams here
        # before appending, and `process_durable_events` scans them, so a
        # bridge append that fails after the canonical commit heals on the
        # ordinary processing tick instead of leaving a persisted Event
        # permanently invisible to its only durable trigger processor.
        from maistro.events.wiring import wire_canonical_projection

        canonical_projection = await wire_canonical_projection(
            event_store=capability_effects.event_store,
        )

        model_chat_binding = Binding(
            binding_id=f"boot-model-chat:{config.workspace_id}",
            workspace_id=config.workspace_id,
            project_id="default",
            capability="model.chat",
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        )
        model_chat_binding = await _boot_model_binding(
            capability_effects.bindings, model_chat_binding, config.legacy_model_binding
        )
        # The deployment's gateway secret, registered under the one reference
        # the composition root ever registers, so the binding above can acquire
        # it through the canonical credential router (#1091). Without a key
        # there is nothing to authorize and every governed call refuses with
        # CredentialScopeError before reaching the gateway.
        if config.litellm_key:
            capability_effects.credentials.add(
                workspace_id=config.workspace_id,
                project_id="default",
                record=CredentialRecord(
                    key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
                    provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
                    api_key=config.litellm_key,
                ),
            )
        model_chat_egress = ModelChatEgress(
            capability_effects,
            registry=provider_registry,
            router=llm_router,
            endpoint=GatewayEndpoint(base_url=config.litellm_url, api_key=config.litellm_key),
        )
        model_chat_client = _boot_model_client(
            GovernedModelChatClient, model_chat_egress, model_chat_binding
        )
        from maistro.capabilities.model_access import wire_model_access

        # --- Agent-harness DAG node adapters (ADR-062 spawn_harness) -----------
        wired_harness_adapters = _wire_harness_adapters(harness_adapters)
        # Governed effects hold the backend-selected canonical EventStore chosen
        # by `_wire_capability_effects` (#1133); the recovery publisher below is
        # only a delivery wrapper over that exact object (#16) — never a second
        # sequencing authority. It projects each inserted Event onto `event_bus`
        # so the durable-log bridge and legacy trigger/notification fan-out keep
        # firing on recovery facts, as the pre-canonical path delivered them.
        # The projection registry (#2506) makes the durable trigger-log ingress
        # replayable: the legacy bridge stays at-most-once compatibility
        # delivery, never the only path a committed Event can reach the log by.
        canonical_event_publisher = CanonicalEventPublisher(
            capability_effects.event_store,
            legacy_bus=event_bus,
            projection_registry=canonical_projection.projection_store,
        )
        from maistro.runs.recovery_events import CanonicalRecoveryEventSink

        recovery_event_sink = CanonicalRecoveryEventSink(run_store, canonical_event_publisher)
        # The #804 activation seam: wrap the canonical Goal store so every
        # committed Goal change — any creator, chat or not, all flowing
        # through the authorized `goal_reader` derived below — enrolls its
        # reconciliation control row, records the durable wake, and persists
        # the canonical `goal.changed` Event. Without this composition the
        # control plane is dormant: the sweep has no Goal rows to claim, so
        # the persistent Workspace Agent discovers nothing (the gap the
        # milestone-3 handoff recorded — "the first canonical event producer
        # for those types"). The wrapper adds no authority: the canonical
        # store stays the Goal ontology owner, authorization still happens in
        # `ScopedGoalStore` above it, and the control row is derived metadata
        # the #806 store already defines. `GoalRunAdmitter` keeps the raw
        # store on purpose — it reads the authority, not the projection.
        goal_store = CanonicalGoalChangeBridge(
            goal_store, goal_reconciliation_store, canonical_event_publisher
        )
        # Operator-declared model.chat Bindings (#1079/#1522) load into the same
        # canonical Binding authority the provisioning seam above built, so model
        # egress and PM polling egress share one fail-closed door.
        from maistro.capabilities.model_binding_bootstrap import bootstrap_model_bindings

        await bootstrap_model_bindings(config, capability_effects)
        # Registered provider-adapter packages (M9-E1, #961) join the same door:
        # each configured entry registers its models into the canonical registry
        # (so the cost-aware router selects them without a core routing edit),
        # provisions its operator-supplied credential into the scoped pool, and
        # loads its own model.chat Binding. The catalog publishes as the process
        # default so every governed model egress — agents, graph nodes, server —
        # resolves adapter models without a second wiring path; an unconfigured
        # deployment keeps the gateway-only behavior exactly as before.
        from maistro.capabilities.provider_adapters import (
            ProviderAdapterCatalog,
            bootstrap_provider_adapters,
            configure_default_adapter_catalog,
        )

        # A host-supplied catalog carries its already-registered out-of-tree
        # adapters; a fresh one self-registers only the reference adapter.
        adapter_catalog = (
            provider_adapter_catalog
            if provider_adapter_catalog is not None
            else ProviderAdapterCatalog()
        )
        await bootstrap_provider_adapters(
            config, capability_effects, provider_registry, adapter_catalog
        )
        configure_default_adapter_catalog(adapter_catalog)
        spawn_harness_node = AgentSpawnHarnessNode(
            adapters=wired_harness_adapters, effect_context=capability_effects
        )
        # --- Personas golden records (SPEC-192) --------------------------------
        from maistro.personas.golden import InMemoryGoldenRecordStore

        golden_record_store = InMemoryGoldenRecordStore()

        # --- OAuth (ADR-059) ----------------------------------------------------
        from maistro.auth.oauth import IdentityLinker, InMemoryIdentityLinkStore, InMemoryStateStore

        oauth_state_store = InMemoryStateStore()
        identity_linker = IdentityLinker(store=InMemoryIdentityLinkStore())
        # Both are dependency-free: A2ADelegator() takes no arguments and
        # GuestPeerManager defaults its own audit logger. There is no configuration
        # decision behind either, so neither is made optional (ADR-082526-3ca6).
        a2a_delegator = A2ADelegator()
        guest_peers = GuestPeerManager(warden=warden)

        container = Container(
            config=config,
            router=router,
            classifier=classifier,
            quota_tracker=quota_tracker,
            learning_store=learning_store,
            learning_extractor=learning_extractor,
            outcome_store=outcome_store,
            session_store=session_store,
            prompt_manager=prompt_manager,
            warden=warden,
            gate=gate,
            strike_tracker=strike_tracker,
            strike_recovery=strike_recovery,
            sentinel=sentinel,
            elevation_store=elevation_store,
            context_builder=context_builder,
            intent_registry=intent_registry,
            capabilities=capabilities,
            episodic_store=episodic_store,
            project_store=project_scope_store,
            project_scope_store=project_scope_store,
            workspace_store=workspace_store,
            persona_store=persona_store,
            backlog_store=backlog_store,
            backlog_history_store=backlog_history_store,
            campaign_store=campaign_store,
            goal_store=goal_store,
            referral_attribution_store=referral_attribution_store,
            workshop_agent_grant_store=workshop_agent_grant_store,
            delegation_custody=delegation_custody,
            working_log=working_log,
            run_store=run_store,
            run_reader=ScopedRunReader(run_store, workspace_store, project_scope_store),
            task_admitter=task_admitter,
            chat_admitter=chat_admitter,
            template_store=graph_template_store,
            node_template_store=node_template_store,
            graph_run_store=CanonicalDurableRunStore(
                run_store,
                graph_continuations,
                events=recovery_event_sink,
            ),
            schedule_store=schedule_store,
            schedule_admitter=schedule_admitter,
            task_idempotency=task_idempotency,
            task_acceptance_policy=task_acceptance_policy,
            context_assembly_policy=context_assembly_policy,
            working_memory=working_memory,
            agents=agents,
            audit_log=audit_log,
            extension_health_store=extension_health_store,
            db_pool=db_pool,
            session_conn=session_conn,
            schedule_conn=schedule_conn,
            history_conn=history_conn,
            pg_pool=pg_pool,
            holds_pg_pool=holds_pg_pool,
            holds_db_pool=holds_db_pool,
            usage_log=usage_log,
            usage_log_persistence=usage_log_persistence,
            stores_memory_backed=stores_memory_backed,
            resilience_policies=resilience_policies,
            event_bus=event_bus,
            canonical_event_publisher=canonical_event_publisher,
            recovery_event_sink=recovery_event_sink,
            durable_event_log=durable_event_log,
            canonical_projection=canonical_projection,
            trigger_store=trigger_store,
            invocation_store=capability_effects.invocation_store,
            handler_invocation_store=handler_invocation_store,
            handler_caller=handler_caller,
            consumer_cursor_store=consumer_cursor_store,
            goal_reconciliation_store=goal_reconciliation_store,
            goal_reconciliation_policy=goal_reconciliation_policy,
            goal_reconciliation_admitter=goal_reconciliation_admitter,
            provider_registry=provider_registry,
            llm_router=llm_router,
            model_chat_binding=model_chat_binding,
            model_chat_egress=model_chat_egress,
            model_chat_client=model_chat_client,
            model_access=wire_model_access(config, capability_effects, project_scope_store),
            run_evaluator=RunEvaluator(
                settings=self_improvement,
                runs=run_store,
                effects=capability_effects,
                egress=model_chat_egress,
                evaluator_bindings=evaluator_bindings,
            ),
            discovery_context=discovery_context or _bare_discovery_context(),
            record_store=record_store,
            pii_detector=pii_detector,
            identity_store=identity_store,
            token_store=token_store,
            secret_store=secret_store,
            harness_registry=harness_registry,
            hierarchy=hierarchy,
            harness_adapters=wired_harness_adapters,
            spawn_harness_node=spawn_harness_node,
            capability_effects=capability_effects,
            provider_adapter_catalog=adapter_catalog,
            golden_record_store=golden_record_store,
            skill_registry=skill_registry,
            policy_attachment_store=policy_attachment_store,
            code_registry=code_registry,
            code_invoker=code_invoker,
            oauth_state_store=oauth_state_store,
            identity_linker=identity_linker,
            a2a_delegator=a2a_delegator,
            guest_peers=guest_peers,
        )
        # Both process-default publications (#718) happen here, after every
        # construction step that can reject: the Container is the process's
        # one composition root, so its ledger and effect context are the
        # process defaults — the conductor's raw-gateway fallback, the single
        # call class that crosses no canonical Invocation authority, marks its
        # ungoverned evidence on the ledger instead of leaving a
        # ledger-carrying process presenting complete quota percentages while
        # omitting that call. Authoritative recording stays on the canonical
        # effect path; these defaults only receive the fallback's
        # non-Invocation evidence. Publishing late keeps the previous
        # process defaults intact through a failed startup (Codex, #1856):
        # a candidate that never escapes this function must not leave its
        # SQLite-backed tracker — a connection the handler below closes —
        # installed as the process default.
        set_default_quota_tracker(quota_tracker)
        configure_default_effect_context(capability_effects)
    except BaseException:
        # A startup that failed before the Container escaped owns the
        # resources it opened: `aclose` is only reachable through a returned
        # Container, so waiting for it would leak four SQLite worker threads
        # or a registered pool against a database the operator is about to
        # reconfigure (#1856). Ownership is unchanged from `aclose`, and
        # nothing has been published yet -- late publication (tracker and
        # effect context together, immediately above) is what keeps the
        # previous process defaults intact through the failure, so there is
        # no publication to roll back here.
        await _release_failed_startup_resources(
            holds_pg_pool=holds_pg_pool,
            pg_pool=pg_pool,
            holds_db_pool=holds_db_pool,
            db_pool=db_pool,
            session_conn=session_conn,
            schedule_conn=schedule_conn,
            history_conn=history_conn,
        )
        raise
    # One word again, and only because this change is what makes it true.
    #
    # #135 had to report the stores and the durable events separately, because
    # `pg_pool` reached the events and not the stores: saying "PostgreSQL" for
    # both would have described a deployment whose learnings and outcomes were
    # still in memory. That is #122's gap, and this branch closes it — a pool
    # now selects PostgreSQL for the learnings, outcome, session and quota
    # stores as well as for the event log, so the two words would always be the
    # same word.
    #
    # The lesson survives the collapse: the line reports what is *wired*, not
    # what was configured. If a future change makes one of these durable
    # without the other, this splits again rather than rounding up.
    if pg_pool is not None:
        backend = "PostgreSQL"
    elif db_pool is not None:
        backend = "SQLite"
    else:
        backend = "InMemory"
    # Governed signed-code seam (ADR-069): retained as the single consumer of
    # the wired ``code_invoker`` / ``code_registry`` DI attributes. Referenced
    # here so the seam stays reachable from a process entry point even before
    # an end-to-end code-execution route is wired (see invoke_code).
    _ = container.code_registry
    _ = container.invoke_code
    # A2A remains a receipt store; terminal receipts wake the canonical parent
    # through this container-owned bridge rather than a second lifecycle.
    a2a_delegator.set_completion_handler(container._schedule_external_graph_result)

    logger.info("Container wired (%s stores)", backend)
    return container


async def _wire_episodic_store(
    *, database_url: str, pg_pool: Any, db_pool: Any, exposure_mode: MemoryExposureMode
) -> EpisodicStore:
    """Select the episodic store from the configured relational backend.

    Kept out of `create_container` for the reason `_wire_prompt_manager` states:
    adding a backend must not grow that function's branch count (#122). The
    `database_url` test lives here for the same reason.

    Until #710 this read `InMemoryEpisodicStore()` unconditionally — and the
    line sits *after* the backend branch, so a `postgresql://` URL got it too.
    Every tier, weight and reinforcement count in ADR-080 was a property of one
    process's uptime. A `memory://` deployment still gets the in-memory store,
    and now that is a choice rather than the only option (ADR-083026-a322).

    The URL decides, not the pool in hand: `pg_pool` can be a caller-supplied
    pool for the durable-event stores while learnings, outcomes and sessions are
    SQLite, and episodic memory belongs with those. Filing it in a database this
    container does not own would also run this store's DDL there — which is how
    `test_container_pg_durable_events.py` caught it.
    """
    if pg_pool is not None and database_url.startswith(POSTGRES_SCHEMES):
        from maistro.persistence.pg_episodic import PgEpisodicStore

        store = PgEpisodicStore(pg_pool, exposure_mode=exposure_mode)
        await store.ensure_schema()
        return store
    if db_pool is not None:
        from maistro.persistence.sqlite_episodic import SqliteEpisodicStore

        sqlite_store = SqliteEpisodicStore(db_pool, exposure_mode=exposure_mode)
        await sqlite_store.ensure_schema()
        return sqlite_store
    return InMemoryEpisodicStore(exposure_mode=exposure_mode)


async def _wire_prompt_manager(*, pg_pool: Any, db_pool: Any) -> PromptManager:
    """Select the versioned prompt store from the configured relational backend."""
    if pg_pool is not None:
        from maistro.persistence.pg_prompts import PgPromptManager

        return PgPromptManager(pg_pool)
    if db_pool is not None:
        from maistro.persistence.sqlite_prompts import SqlitePromptManager

        manager = SqlitePromptManager(db_pool)
        await manager.ensure_schema()
        return manager

    from maistro.prompts.store import InMemoryPromptManager

    return InMemoryPromptManager()


def _wire_sentinel_signer() -> Any:
    """Build the Sentinel signer from the deployment's durable-key seam.

    `MAISTRO_SENTINEL_SIGNING_KEY` is a base64url raw 32-byte Ed25519 seed.
    It is read here, not persisted, and a malformed value fails container
    construction instead of silently falling back to a process-ephemeral key
    whose `key_id` a pinned verifier cannot know in advance.
    """
    from maistro.security.sentinel.integrity import DecisionSigner

    seed = os.environ.get("MAISTRO_SENTINEL_SIGNING_KEY", "").strip()
    if not seed:
        return DecisionSigner()
    try:
        signer = DecisionSigner.from_seed_b64(seed)
    except ValueError as exc:
        raise ConfigError(
            "MAISTRO_SENTINEL_SIGNING_KEY must be base64url encoding of a 32-byte Ed25519 seed"
        ) from exc
    logger.info("Sentinel signing key: %s", signer.active_key_id)
    return signer


async def _wire_extension_health_store(*, db_pool: Any) -> Any:
    """Select the extension health store from the configured backend (#978).

    Health evidence and the operator decisions recorded against it
    (quarantine, disable) are durable-admission state: leaving the
    in-memory fallback here would let a held extension become ready again
    on the first health request after a restart. The SQLite twin is wired
    whenever the container owns a SQLite connection, matching the other
    relational stores; the in-memory store remains only for the deliberate
    ephemeral configuration and tests.
    """
    if db_pool is not None:
        from maistro.extensions.sqlite_health_store import SqliteExtensionHealthStore

        store = SqliteExtensionHealthStore(db_pool)
        await store.ensure_schema()
        return store

    from maistro.extensions.health import InMemoryExtensionHealthStore

    return InMemoryExtensionHealthStore()


async def _wire_audit_log(*, pg_pool: Any, db_pool: Any) -> Any:
    """Audit persistence follows the selected relational backend (#122).

    PostgreSQL remains the canonical durable system of record. SQLite is the
    supported single-instance/homelab backend, so choosing it must not leave the
    audit log as the one relational store that silently resets on restart.
    """
    if pg_pool is not None:
        from maistro.persistence.pg_audit import PgAuditLog

        pg_audit = PgAuditLog(pg_pool)
        await pg_audit.ensure_schema()
        return pg_audit
    if db_pool is not None:
        from maistro.persistence.sqlite_audit import SqliteAuditLog

        sqlite_audit = SqliteAuditLog(db_pool)
        await sqlite_audit.ensure_schema()
        return sqlite_audit

    from maistro.security.sentinel.audit import InMemoryAuditLog
    from maistro.security.sentinel.signing import AuditSigner

    # A configured external seed keeps proofs verifiable across restarts. The
    # generated fallback remains useful for explicitly ephemeral deployments,
    # but every in-memory decision is still signed before retention.
    return InMemoryAuditLog(signer=AuditSigner.from_environment())


async def _wire_usage_log(db_pool: Any) -> tuple[InMemoryUsageLog, Any]:
    """Restore SQLite rate-accounting events without changing hot-path reads."""
    if db_pool is None:
        return get_default_usage_log(), None
    import importlib

    SqliteUsageLog = importlib.import_module("maistro.quota.sqlite_usage_log").SqliteUsageLog
    persistence = SqliteUsageLog(db_pool)
    await persistence.ensure_schema()
    return await persistence.restore(), persistence


async def _wire_elevation_store(*, pg_pool: Any, db_pool: Any) -> ElevationStore:
    """Keep grants beside the audit and enforcement state they authorize."""
    from maistro.security.sentinel.elevation_durable import build_elevation_store

    return await build_elevation_store(pg_pool=pg_pool, db_pool=db_pool)


async def _wire_delegation_authority(*, pg_pool: Any, db_pool: Any) -> DelegationAuthority:
    """Host-created delegation grants live beside the other durable stores."""
    from maistro.security.sentinel.delegation import DelegationAuthority
    from maistro.security.sentinel.delegation_durable import build_delegation_authority

    # The durable authority resolves its decision asynchronously while the
    # in-memory seam is synchronous; Sentinel and the A2A broker accept either
    # shape (they narrow with ``hasattr(result, "__await__")``), so the
    # protocol's synchronous signature is the seam contract both satisfy.
    authority = await build_delegation_authority(pg_pool=pg_pool, db_pool=db_pool)
    return cast(DelegationAuthority, authority)


def _sqlite_database_path(database_url: str) -> str:
    """Map a ``sqlite:`` URL to the database file it names; pathless is memory."""
    return database_url.removeprefix("sqlite:///").removeprefix("sqlite://") or ":memory:"


#: How long a container SQLite connection waits for another writer's lock.
#: The driver default is 5 seconds. Two processes starting together can hold
#: that lock longer, and a schedule import that gives up leaves the canonical
#: row unwritten. Schema upgrades raise this further and restore the value
#: they found, so the wait set here is what ordinary writes use afterwards.
_SQLITE_BUSY_TIMEOUT_MS = 30_000


async def _connect_sqlite(path: str) -> Any:
    """Open one container SQLite connection that waits out a competing writer."""
    import aiosqlite  # type: ignore[import-not-found, unused-ignore]

    conn = await aiosqlite.connect(path)
    await conn.execute(f"PRAGMA busy_timeout = {_SQLITE_BUSY_TIMEOUT_MS}")
    return conn


def _configure_strike_recovery_policy() -> dict[tuple[str, str], Any]:
    """Register recovery as an admin-only Sentinel tier policy."""
    from maistro.security.sentinel.authz_types import Tier
    from maistro.security.strike_recovery import StrikeRecoveryService

    actions = tuple(
        f"{StrikeRecoveryService.ACTION}.{operation}"
        for operation in ("unlock", "enable", "remove_strikes")
    )
    return {(action, "admin"): Tier.ADMIN for action in actions}


def _wire_strike_recovery(*, tracker: Any, sentinel: Any, audit_log: Any) -> Any:
    """Build the authorized recovery layer beside the canonical tracker."""
    if tracker is None:
        return None
    from maistro.security.strike_recovery import StrikeRecoveryService

    return StrikeRecoveryService(
        tracker=tracker,
        sentinel=sentinel,
        audit_log=audit_log,
    )


def _wire_strike_tracker(*, enabled: bool, pg_pool: Any) -> StrikeTracker | None:
    """The strike ladder, durable when there is a database to keep it in (#134).

    This used to return `InMemoryStrikeTracker` on every backend and warn that
    lockout state resets on restart, because `PgStrikeTracker` advertised itself
    as a drop-in and was not: both its methods returned `dict` where `Gate` does
    attribute access on a `StrikeRecord`, so wiring it raised `AttributeError` on
    the first security violation. That is fixed at the source rather than behind
    an adapter — both trackers satisfy `protocols.StrikeTracker` and are held to
    one conformance suite — so the durable one can simply be selected.

    What the warning was protecting against was real and is worth stating plainly
    now that it is gone: an in-memory ladder means **a locked-out account is
    unlocked by any deploy**. On PostgreSQL the lockout now outlives the process
    that imposed it.

    A pool and nothing else decides. `enabled` is still the operator's switch,
    and no pool still means in-memory — which is correct for the homelab
    deployments that have no database, and is now said at INFO rather than
    warned about, because it is the configuration they chose.
    """
    if not enabled:
        return None
    if pg_pool is not None:
        from maistro.security.pg_strikes import PgStrikeTracker

        logger.info(
            "Strike ladder armed (3-strike escalation via PgStrikeTracker); "
            "lockouts survive restart."
        )
        return PgStrikeTracker(pool=pg_pool)

    from maistro.security.strikes import InMemoryStrikeTracker

    logger.info(
        "Strike ladder armed (3-strike escalation via InMemoryStrikeTracker); "
        "no database is configured, so lockout state resets on restart."
    )
    return InMemoryStrikeTracker()


#: URL schemes that select the PostgreSQL backend. `postgres://` is the legacy
#: spelling libpq still accepts and operators still write; `+asyncpg` is what
#: SQLAlchemy-shaped configuration produces; `+psycopg` is what
#: `DatabaseSettings.sync_url` produces, and therefore what a `DB_*`-only
#: deployment resolves to. Omitting that last one would send exactly the
#: docker-compose case — five variables, no `DATABASE_URL` — to the in-memory
#: branch, which is the defect #187 exists to have fixed.
POSTGRES_SCHEMES: Final = (
    "postgresql://",
    "postgres://",
    "postgresql+asyncpg://",
    "postgresql+psycopg://",
)

#: Oldest PostgreSQL this engine supports. 17 is the floor because it is the
#: oldest release still receiving fixes for the whole of this project's support
#: window, and because `docker-compose.yml` has always run `pgvector:pg17`.
#: 18 is the recommended version; 19 is expected to work and is where
#: ADR-082226-5104's SQL/PGQ interest points.
MIN_POSTGRES_VERSION: Final = 17

#: Tables the PostgreSQL stores read and write. Checked at startup rather than
#: discovered on the first request — see `_require_postgres_schema`.
_REQUIRED_PG_TABLES: Final = (
    "learnings",
    "outcomes",
    "quota_usage",
    "quota_invocation_evidence",
    "quota_usage_events",
    "sessions",
    # A turn's at-most-once marker, a row of its own since 023 (#327). Listed
    # for the same reason as `prompt_labels`: without it a database migrated
    # only as far as 022 passes this preflight and then fails on the first
    # identified append.
    "session_turns",
    "prompts",
    # A prompt label is a row of its own since 022 (#328). Listed beside
    # `prompts` for the same reason the four above are listed at all: without
    # it, a database migrated only as far as 021 passes this preflight and then
    # fails on the first `upsert`, which is the report this list exists to
    # replace.
    "prompt_labels",
    # The canonical execution spine (#132). Listed here for the same reason as
    # the four above: a `postgresql://` deployment that skipped `alembic upgrade
    # head` should be told once, at startup, naming every table it is missing —
    # not on the first request that happens to touch one. `wire_execution_spine`
    # probes the same set for a caller-supplied pool, which reaches it without
    # passing through this preflight.
    *SPINE_PG_TABLES,
    # The strike ladder's three (#134). `pg_strikes._SCHEMA` still creates them
    # for the standalone caller that opens its own pool, but a tracker handed
    # the container's pool does not run it — migration
    # `005_engine_runtime_tables` owns their shape, and a runtime
    # `CREATE TABLE IF NOT EXISTS` behind a migration chain is what let
    # migration 003 keep a shape nobody had migrated (#178). Named here so an
    # unmigrated database is refused at startup, rather than at the first
    # security violation.
    "security_strikes",
    "security_violations",
    "security_rate_limits",
    "elevation_grants",
    # The canonical Workspace (#516). Same reasoning as the spine's tables: a
    # `postgresql://` deployment that skipped `alembic upgrade head` should hear
    # about it once, at startup, naming every table it lacks.
    *WORKSPACE_PG_TABLES,
    # The live Persona is the Workspace's product context. It is listed here so
    # an unmigrated PostgreSQL deployment fails before serving a Workspace that
    # cannot reload its Persona after restart.
    *PERSONA_PG_TABLES,
)


def _asyncpg_dsn(database_url: str) -> str:
    """asyncpg speaks libpq DSNs, not SQLAlchemy's `+driver` spelling.

    Delegates to `config.database.to_asyncpg_dsn` rather than restating the
    rewrite: `to_sync_url` and this are the same question asked of two drivers,
    and two copies of the scheme table drift (#187).
    """
    from maistro.config.database import to_asyncpg_dsn

    return to_asyncpg_dsn(database_url)


async def _require_supported_postgres(conn: Any) -> None:
    """Refuse a server too old for the SQL these stores rely on.

    A version check at startup rather than a failure mid-request. The stores use
    `ON CONFLICT ... DO UPDATE` with composite targets, partial unique indexes
    and `JSONB` throughout — nothing exotic, but a server old enough to lack any
    of it should say so once, at the point the operator can act on it.
    """
    version_num = int(await conn.fetchval("SHOW server_version_num"))
    major = version_num // 10_000
    if major < MIN_POSTGRES_VERSION:
        version = await conn.fetchval("SHOW server_version")
        msg = (
            f"PostgreSQL {version} is older than the minimum supported major "
            f"version {MIN_POSTGRES_VERSION}. Supported: {MIN_POSTGRES_VERSION}-19 "
            f"(18 recommended)."
        )
        raise ConfigError(msg)


async def _require_postgres_schema(conn: Any) -> None:
    """Refuse a database that has not been migrated.

    Without this the first request to touch a store raises `UndefinedTableError`
    from somewhere deep in a handler, and the operator sees a 500 rather than
    the one instruction that fixes it. The check is cheap and runs once.
    """
    missing = [
        table
        for table in _REQUIRED_PG_TABLES
        if not await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", f"public.{table}")
    ]
    if missing:
        msg = (
            f"PostgreSQL is missing {len(missing)} table(s) the engine requires: "
            f"{', '.join(missing)}. Run `alembic upgrade head` against this database."
        )
        raise ConfigError(msg)


def _resolve_pg_pool(*, supplied: Any, from_url: Any) -> Any:
    """Which asyncpg pool the PostgreSQL-backed subsystems should use.

    A supplied pool wins over whatever the URL produced. The caller naming a
    concrete pool is more specific than a string naming a server.

    Since #335 the two can no longer differ when a URL is configured:
    `_wire_postgres_backend` is handed the supplied pool and builds its stores
    against it, so `from_url` *is* `supplied` in that case. This stays because
    the URL branch is not the only way `from_url` can be set, and because a
    preference expressed once is cheaper to read than the absence of one.
    """
    return supplied if supplied is not None else from_url


async def _wire_postgres_backend(
    database_url: str,
    embeddings: EmbeddingClient | None = None,
    *,
    supplied_pool: Any = None,
    exposure_mode: MemoryExposureMode = MemoryExposureMode.AGENT_MANAGED,
) -> tuple[
    Any,
    QuotaTracker,
    LearningStore,
    OutcomeStore,
    SessionStore,
]:
    """Open an asyncpg pool and wire the durable PostgreSQL stores (#122).

    ADR-082226-5104 makes PostgreSQL the durable system of record. Until this
    existed, a `postgresql://` URL took the in-memory branch — learnings,
    outcomes, sessions and quota all vanished on restart with nothing said.

    Both preflight checks run against a real connection before any store is
    built, because both failures are configuration errors an operator can fix in
    a minute and neither is diagnosable from the exception it would otherwise
    raise on some later request.
    """
    import asyncpg  # type: ignore[import-not-found, unused-ignore]

    from maistro.memory.learnings.durable_hybrid import DurableHybridLearningStore
    from maistro.persistence import get_pool
    from maistro.persistence.pg_learnings import PgLearningStore
    from maistro.persistence.pg_outcomes import PgOutcomeStore
    from maistro.persistence.pg_quota import PgQuotaTracker
    from maistro.persistence.pg_sessions import PgSessionStore

    dsn = _asyncpg_dsn(database_url)
    try:
        # A supplied pool is the pool. Opening a second one against the same
        # database and then preferring the caller's left the stores below bound
        # to a pool nothing owned or closed (#335, ADR-082926-730d).
        pool = supplied_pool if supplied_pool is not None else await get_pool(dsn)
    except (OSError, asyncpg.PostgresError) as exc:
        # Redacted, and raised as a config error rather than propagated. A
        # PostgreSQL DSN carries `user:password@` as a matter of course, and
        # asyncpg's own exceptions do not reliably keep it out of the message —
        # which lands in an uncaught startup traceback, so in process logs and
        # whatever collects them. PostgreSQL is the durable system of record, so
        # an unreachable server is a startup failure and not a reason to fall
        # back to in-memory stores (#122).
        msg = (
            f"Could not connect to database_url {_redact_url(database_url)!r}: "
            f"{type(exc).__name__}."
        )
        raise ConfigError(msg) from exc
    try:
        async with pool.acquire() as conn:
            await _require_supported_postgres(conn)
            await _require_postgres_schema(conn)
    except BaseException:
        # A failed preflight means no container, so a pool *this function*
        # opened has no owner. Leaving it holding connections to a database the
        # operator is about to fix is how a retry finds the server still busy.
        # A supplied pool is not ours to close: the caller still holds it, and
        # closing it here would turn a configuration error into a broken caller.
        if supplied_pool is None:
            from maistro.persistence import close_pool

            await close_pool(dsn)
        raise

    pg_learning_store = PgLearningStore(pool, exposure_mode=exposure_mode)
    # The one store with an ensure_schema: an idempotent ALTER that adds the
    # scope column its queries name. Harmless once the migration has run.
    await pg_learning_store.ensure_schema()

    quota_tracker: QuotaTracker = PgQuotaTracker(pool)
    # With an embedding client configured, the vector goes on the row and
    # similarity composes with scope in one query (#188). Without one, the
    # keyword store is the whole story -- the column stays NULL, and
    # `find_similar` is never reached, which is the honest state for a
    # deployment that has no embedding model rather than a degraded one.
    learning_store: LearningStore = (
        DurableHybridLearningStore(pg_learning_store, embeddings)
        if embeddings is not None
        else pg_learning_store
    )
    outcome_store: OutcomeStore = PgOutcomeStore(pool, exposure_mode=exposure_mode)
    session_store: SessionStore = PgSessionStore(pool)

    return pool, quota_tracker, learning_store, outcome_store, session_store


#: Schemes that deliberately select ephemeral in-memory stores.
_EPHEMERAL_SCHEMES: Final = ("memory://",)


def _redact_url(database_url: str) -> str:
    """Drop userinfo from a URL before it goes anywhere it might be read.

    A rejected `database_url` lands in an uncaught startup `ConfigError`, which
    means process logs and whatever collects them. PostgreSQL URLs carry
    `user:password@` as a matter of course, so interpolating the raw value put
    credentials in the logs of every deployment that hit this error — while
    fixing a different silent-failure bug.

    Scheme, host, port and path survive, because those are what makes the error
    diagnosable. An unparseable value is reported as its scheme alone rather than
    echoed: a string urlsplit cannot read is a string this cannot promise to
    redact.
    """
    try:
        parts = urlsplit(database_url)
    except ValueError:
        return f"{database_url.split(':', 1)[0]}:<unparseable>"
    if not parts.netloc:
        return database_url
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    userinfo = "***:***@" if (parts.username or parts.password) else ""
    return urlunsplit((parts.scheme, f"{userinfo}{host}", parts.path, "", ""))


def _require_ephemeral_is_deliberate(database_url: str) -> None:
    """Refuse a configured database this container cannot actually wire (#122).

    Reached only after the durable schemes have been tried: ``sqlite:`` and the
    PostgreSQL schemes each have a backend above, so anything arriving here named
    a database with no wiring behind it. Before #122 such a value fell through to
    in-memory stores, so a deployment set to ``postgres:/typo`` got learnings,
    outcomes, sessions and quota that vanish on restart — with no error, no
    warning, and nothing in the log saying the configured database had been
    ignored. A misconfigured model gives visibly wrong answers; a misconfigured
    database gives correct answers that quietly disappear, which is the worse
    failure and the one `graph_runner.StubLLMNotAllowedError` exists to prevent
    elsewhere.

    Three cases, deliberately distinguished:

    - **unset** — no database was asked for, so in-memory is the honest answer.
      Logged at warning so an operator who *meant* to configure one can see it.
    - **``memory://``** — ephemeral on purpose. Silent, because it was chosen.
    - **anything else** — a database was configured and cannot be honoured.
      That is a configuration error, not a degraded mode to paper over.
    """
    if not database_url.strip():
        logger.warning(
            "No database_url configured; using in-memory stores. Learnings, outcomes, "
            "sessions and quota will not survive a restart. Set database_url to a "
            "postgresql:// or sqlite:///path/to/file.db URL for durability, or "
            "memory:// to select this deliberately."
        )
        return
    if database_url.startswith(_EPHEMERAL_SCHEMES):
        return
    msg = (
        f"database_url {_redact_url(database_url)!r} names a backend this build "
        "cannot wire. Supported: postgresql://user@host/db (durable), "
        "sqlite:///path/to/file.db (durable), sqlite:// (in-memory) and "
        "memory:// (explicitly ephemeral). Falling back to in-memory would "
        "discard the data you configured a database to keep -- see issue #122."
    )
    raise ConfigError(msg)


async def _release_failed_startup_resources(
    *,
    holds_pg_pool: bool,
    pg_pool: Any,
    holds_db_pool: bool,
    db_pool: Any,
    session_conn: Any,
    schedule_conn: Any,
    history_conn: Any,
) -> None:
    """Release what one failed `create_container` call opened (#1856).

    The startup twin of `Container.aclose`, with the same ownership rules: a
    PostgreSQL pool goes back to the registry, which closes it when the last
    holder lets go, and a close that failed half way is forgotten rather than
    handed out again (`release_pool`/`forget_pool`). Only connections and
    pools this call opened are released -- `holds_pg_pool`/`holds_db_pool`
    are False for anything the caller supplied. The four SQLite connections
    were opened for this call alone, so they close here exactly as `aclose`
    would have closed them, each guarded so one failure does not strand the
    rest.
    """
    if holds_pg_pool and pg_pool is not None:
        from maistro.persistence import forget_pool, release_pool

        try:
            await release_pool(pg_pool)
        except Exception:
            logger.exception("container: the PostgreSQL pool did not close cleanly")
            # The registry must not keep handing out a pool whose close
            # failed half way (same rule as `aclose`).
            forget_pool(pg_pool)
    if holds_db_pool:
        await _close_startup_sqlite_connections(db_pool, session_conn, schedule_conn, history_conn)


async def _close_startup_sqlite_connections(*connections: Any) -> None:
    """Close SQLite connections a failed `create_container` opened (#1856).

    The startup twin of `Container._close_owned_sqlite_connections`: a close
    that raises must not strand the others, and aiosqlite's `close()` spends
    the connection even when it raises. Runs only when no Container was
    returned, so these connections have no `aclose` path to wait for.
    """
    for connection in connections:
        if connection is None:
            continue
        try:
            await connection.close()
        except Exception:
            logger.exception("container: the SQLite connection did not close cleanly")


async def _wire_sqlite_backend(
    database_url: str,
    *,
    exposure_mode: MemoryExposureMode = MemoryExposureMode.AGENT_MANAGED,
) -> tuple[
    Any,
    Any,
    Any,
    Any,
    QuotaTracker,
    LearningStore,
    OutcomeStore,
    SessionStore,
]:
    """Open a SQLite connection and wire the homelab/single-instance stores.

    ``database_url`` of the form ``sqlite:///path/to/file.db`` (or
    ``sqlite://`` for an in-memory DB) selects this backend instead of the
    default in-memory stores — no Postgres server required.

    Returns the shared connection first, the session store's own connection
    second (#327), the schedule store's third (#1199) and the history
    journal's fourth (#101), so `create_container` can hold them all and
    record ownership of them: `aclose` closes what this function opened
    (#1161).
    """
    from maistro.persistence.sqlite_learnings import SqliteLearningStore
    from maistro.persistence.sqlite_outcomes import SqliteOutcomeStore
    from maistro.persistence.sqlite_quota import SqliteQuotaTracker
    from maistro.persistence.sqlite_sessions import SqliteSessionStore

    path = _sqlite_database_path(database_url)
    if path == ":memory:":
        # A pathless `sqlite://` is a real SQLite backend and a legitimate dev
        # choice, so it is allowed — but warned, unlike `memory://`. `memory://`
        # is silent because its name announces what it does; this one announces
        # the opposite, and an operator reading "sqlite" reasonably expects a
        # file. The warning lives here rather than in the scheme guard because
        # this line is what makes it true.
        logger.warning(
            "database_url %r has no file path, so SQLite runs in-memory: learnings, "
            "outcomes, sessions and quota will not survive a restart. Use "
            "sqlite:///path/to/file.db for durability, or memory:// to select "
            "ephemeral storage deliberately.",
            database_url,
        )
    conn = await _connect_sqlite(path)

    # The session store gets its own connection, because it is the only store
    # here that holds a *transaction* across several statements (#327). A
    # SQLite transaction belongs to its connection, not to the object that
    # opened it: sharing one means another store's `commit()` can land between
    # this one's `BEGIN IMMEDIATE` and its last insert -- committing half a
    # message batch -- and a rollback here would discard that store's
    # uncommitted work instead of only this store's (Codex, #327).
    #
    # For a file path the two connections are the same database. For a pathless
    # `sqlite://` they are two in-memory databases, which is sound because
    # nothing but this store reads `sessions` or `session_turns`, and that URL
    # is already warned about above as non-durable.
    # Held aside before the wiring below runs, so a failure mid-way knows
    # exactly which of the four this call must close (#1856).
    session_conn: Any = None
    schedule_conn: Any = None
    history_conn: Any = None
    try:
        session_conn = await _connect_sqlite(path)
        # The schedule store's, for the same reason (#1199): its `record_fire`
        # and `put` hold `BEGIN IMMEDIATE` across a read and a write, and the
        # spine stores it would otherwise share `conn` with commit and roll back
        # on their own cadence. Same pathless-`sqlite://` caveat as above: only
        # the schedule store reads `schedules`.
        schedule_conn = await _connect_sqlite(path)
        # The BacklogItem history journal's, for the same reason (#101): its
        # `append` holds `BEGIN IMMEDIATE` across its sequence read and its
        # insert, and the spine stores it would otherwise share `conn` with --
        # `ClaimingSqliteRunStore` foremost -- hold transactions of their own
        # under their own locks, so a sibling's commit or rollback would land
        # inside the journal's while `append` reported success. Same
        # pathless-`sqlite://` caveat as above: only the journal reads
        # `workspace_backlog_history`.
        history_conn = await _connect_sqlite(path)

        sqlite_quota_tracker = SqliteQuotaTracker(conn)
        sqlite_learning_store = SqliteLearningStore(conn, exposure_mode=exposure_mode)
        sqlite_outcome_store = SqliteOutcomeStore(conn, exposure_mode=exposure_mode)
        sqlite_session_store = SqliteSessionStore(session_conn)
        await sqlite_quota_tracker.ensure_schema()
        await sqlite_learning_store.ensure_schema()
        await sqlite_outcome_store.ensure_schema()
        await sqlite_session_store.ensure_schema()
    except BaseException:
        # Mirrors `_wire_postgres_backend`: a failure before this function
        # returns leaves connections nobody owns, and `create_container`
        # cannot close them -- it never saw them. Close the ones opened so
        # far, then let the failure propagate unchanged.
        for opened in (conn, session_conn, schedule_conn, history_conn):
            if opened is not None:
                try:
                    await opened.close()
                except Exception:
                    logger.exception("container: the SQLite connection did not close cleanly")
        raise

    quota_tracker: QuotaTracker = sqlite_quota_tracker
    learning_store: LearningStore = sqlite_learning_store
    outcome_store: OutcomeStore = sqlite_outcome_store
    session_store: SessionStore = sqlite_session_store

    return (
        conn,
        session_conn,
        schedule_conn,
        history_conn,
        quota_tracker,
        learning_store,
        outcome_store,
        session_store,
    )


async def _wire_capability_effects(
    *,
    pg_pool: Any,
    db_pool: Any,
    # Optional because only the SQLite quota door reads it: a caller that has
    # no file-backed database has no durable place to hold a reservation, and
    # an absent URL says exactly that rather than forcing every caller to
    # invent one.
    database_url: str = "",
    effect_context: CapabilityEffectContext | None = None,
    capability_bindings: Iterable[Binding] = (),
    capability_credentials: CredentialRouter | None = None,
    quota_tracker: QuotaTracker | None = None,
    usage_log: InMemoryUsageLog | None = None,
    provider_registry: Any = None,
) -> CapabilityEffectContext:
    """Compose the sole governed effect context from the selected backend.

    Invocation rows stay on the canonical capability Invocation store. Quota
    admission and usage recording are collaborators of that service, not a
    second executor. Binding, approval, and canonical Event stores follow the
    same backend so a durable deployment cannot silently keep an in-memory door.

    The default quota estimator only bounds request count. ``provider_registry``
    remains accepted for composition compatibility, but its prices and output
    defaults cannot establish a provider-enforced, full-request usage ceiling.
    Numeric-budget deployments need a trusted adapter-backed estimator in an
    explicitly composed ``effect_context``; an unknown ceiling refuses spend.
    """
    from maistro.capabilities.invocation import Invocation
    from maistro.events.wiring import wire_canonical_events
    from maistro.quota.invocation_quota import QuotaEstimate

    # A deployment that owns its stores hands in a composed context; building a
    # second one here would give the Container an Invocation authority nobody
    # else holds. Returned before any store is opened, so the injected context
    # is not shadowed by schema work it never asked for.
    if effect_context is not None:
        for binding in capability_bindings:
            await effect_context.bindings.put(binding)
        return effect_context
    if quota_tracker is None:
        quota_tracker = InMemoryQuotaTracker()
    if usage_log is None:
        usage_log = get_default_usage_log()
    canonical_events = await wire_canonical_events(pg_pool=pg_pool, db_pool=db_pool)
    invocation_store = await _wire_capability_invocations(pg_pool=pg_pool, db_pool=db_pool)

    async def estimate(invocation: Invocation, _binding: Any) -> QuotaEstimate:
        # A registry price is not a physical usage bound. The gateway accepts
        # arbitrary model aliases, full message fields, tools, response schemas
        # and multimodal input; neither character counts nor an assumed chat
        # framing constant bounds their billed tokens. Missing max_tokens also
        # leaves output unbounded, never free. Until the selected adapter can
        # prove/enforce bounds for the entire physical request, numeric units
        # must remain unknown (quota.invocation_quota's contract, #1196).
        # QuotaEstimate.maximum("requests") still returns one. Unconfigured
        # quota doors still admit; applicable token/money policies fail closed.
        return QuotaEstimate(principal_id=invocation.actor_id or "system")

    bindings, approvals, quota = await _select_effect_backend(
        pg_pool=pg_pool, db_pool=db_pool, database_url=database_url, estimate=estimate
    )

    context = new_effect_context(
        invocation_store=invocation_store,
        binding_store=bindings,
        event_store=canonical_events.store,
        approval_store=approvals,
        quota=quota,
        usage_log=usage_log,
        quota_tracker=quota_tracker,
        credentials=capability_credentials,
        # The container is an explicit composition root. Bare contexts remain
        # read-only until an application supplies policy authority.
        policy_evaluator=binding_scope_policy,
    )
    # Operator-declared Bindings go into the store this context actually uses,
    # not a second one registered beside it, so model egress and PM polling
    # resolve through the same fail-closed door (#1079/#1522).
    for binding in capability_bindings:
        await context.bindings.put(binding)
    return context


async def _select_effect_backend(
    *,
    pg_pool: Any,
    db_pool: Any,
    database_url: str,
    estimate: Any,
) -> tuple[Any, Any, Any]:
    """Pick the Binding, approval and quota stores for the configured backend.

    Split from `_wire_capability_effects` so the composition root reads as one
    sequence -- events, ledger, stores, context -- rather than three nested
    backend decisions. The quota door is optional on purpose: an in-memory
    deployment and a `:memory:` SQLite one have nowhere durable to hold a
    reservation, and a quota that forgets its holds on restart would admit
    work a real ceiling had already refused.
    """

    from maistro.capabilities.approval_store import (
        ApprovalStore,
        InMemoryApprovalStore,
        PgApprovalStore,
        SqliteApprovalStore,
    )
    from maistro.capabilities.binding_store import (
        InMemoryBindingStore,
        PgBindingStore,
        RevocableBindingStore,
        SqliteBindingStore,
    )
    from maistro.capabilities.invocation import InvocationQuota

    # Named by contract, not by the first branch taken: each backend assigns
    # its own implementation, and `ensure_schema` is called on the concrete
    # object that has it rather than through the protocol, which does not.
    bindings: RevocableBindingStore
    approvals: ApprovalStore
    quota: InvocationQuota | None = None
    if pg_pool is not None:
        from maistro.quota.pg_invocation_quota import PgInvocationQuota

        pg_approvals = PgApprovalStore(pg_pool)
        pg_quota = PgInvocationQuota(pg_pool, estimate=estimate)
        await pg_quota.ensure_schema()
        await pg_approvals.ensure_schema()
        # The boot model-chat Binding registration below `put`s into this
        # store, and `put` reads the revocation tombstone first (#1133) —
        # without ensure_schema a container wired against an unmigrated
        # database dies on `capability_binding_revocations` before it can
        # come up (durable-events job, #1084 CI repair). Mirrors the SQLite
        # branch and new_postgres_effect_context, both of which ensure it.
        bindings = PgBindingStore(pg_pool)
        await bindings.ensure_schema()
        approvals, quota = pg_approvals, pg_quota
    elif db_pool is not None:
        sqlite_bindings = SqliteBindingStore(db_pool)
        sqlite_approvals = SqliteApprovalStore(db_pool)
        await sqlite_bindings.ensure_schema()
        await sqlite_approvals.ensure_schema()
        bindings, approvals = sqlite_bindings, sqlite_approvals
        sqlite_path = database_url.removeprefix("sqlite:///").removeprefix("sqlite://")
        if sqlite_path and sqlite_path != ":memory:":
            from maistro.quota.sqlite_invocation_quota import SqliteInvocationQuota

            sqlite_quota = SqliteInvocationQuota(sqlite_path, estimate=estimate)
            await sqlite_quota.ensure_schema()
            quota = sqlite_quota
    else:
        bindings, approvals = InMemoryBindingStore(), InMemoryApprovalStore()
    return bindings, approvals, quota


async def _wire_capability_invocations(
    *,
    pg_pool: Any,
    db_pool: Any,
) -> CapabilityInvocationStore:
    """Select the canonical effect ledger from the container's durable backend."""
    # Each branch binds its concrete store first: ``ensure_schema`` is a
    # wiring concern the ``InvocationStore`` protocol deliberately does not
    # carry, so it must be called on the concrete class before returning the
    # store as the protocol type.
    if pg_pool is not None:
        from maistro.capabilities.pg_invocation_store import PgInvocationStore

        pg_store = PgInvocationStore(pg_pool)
        await pg_store.ensure_schema()
        return pg_store
    if db_pool is not None:
        from maistro.capabilities.invocation_store import SqliteInvocationStore

        sqlite_store = SqliteInvocationStore(db_pool)
        await sqlite_store.ensure_schema()
        return sqlite_store
    from maistro.capabilities.invocation import InMemoryInvocationStore

    return InMemoryInvocationStore()


async def _wire_durable_events(
    pg_pool: Any, db_pool: Any
) -> tuple[EventLogStore, TriggerStore, InvocationStore, ConsumerCursorStore]:
    """Select the durable-events backend the caller already chose (#135, ADR-086).

    PostgreSQL first: a caller who supplied a pool asked for the durable
    backend, and `db_pool` (SQLite) may be set at the same time because the
    two cover different stores. Silently preferring SQLite here would give
    that caller in-memory-shaped durability on the one backend that can
    actually be shared between workers.
    """
    from maistro.events.consumer_cursor import InMemoryConsumerCursorStore
    from maistro.events.durable_log import InMemoryEventLog
    from maistro.events.invocations import InMemoryInvocationStore
    from maistro.events.trigger_store import InMemoryTriggerStore

    if pg_pool is not None:
        return await _wire_pg_durable_events(pg_pool)
    if db_pool is not None:
        return await _wire_sqlite_durable_events(db_pool)
    return (
        InMemoryEventLog(),
        InMemoryTriggerStore(),
        InMemoryInvocationStore(),
        InMemoryConsumerCursorStore(),
    )


async def _wire_sqlite_durable_events(
    conn: Any,
) -> tuple[EventLogStore, TriggerStore, InvocationStore, ConsumerCursorStore]:
    """Wire the durable-event stores onto the already-open SQLite connection."""
    from maistro.events.consumer_cursor import SqliteConsumerCursorStore
    from maistro.events.durable_log import SqliteEventLog
    from maistro.events.invocations import SqliteInvocationStore
    from maistro.events.trigger_store import SqliteTriggerStore

    sqlite_event_log = SqliteEventLog(conn)
    sqlite_trigger_store = SqliteTriggerStore(conn)
    sqlite_invocation_store = SqliteInvocationStore(conn)
    sqlite_consumer_cursor_store = SqliteConsumerCursorStore(conn)
    await sqlite_event_log.ensure_schema()
    await sqlite_trigger_store.ensure_schema()
    await sqlite_invocation_store.ensure_schema()
    await sqlite_consumer_cursor_store.ensure_schema()
    return (
        sqlite_event_log,
        sqlite_trigger_store,
        sqlite_invocation_store,
        sqlite_consumer_cursor_store,
    )


async def _wire_pg_durable_events(
    pool: Any,
) -> tuple[EventLogStore, TriggerStore, InvocationStore, ConsumerCursorStore]:
    """Wire the durable-event stores onto a caller-supplied `asyncpg.Pool` (#135).

    All four share one pool rather than opening their own, matching
    `persistence/pg_*` and leaving connection lifetime with the caller — which
    also means a single `ensure_event_schema` covers all four tables, instead
    of four `ensure_schema()` calls racing `CREATE TABLE IF NOT EXISTS` across
    pool connections the way the SQLite twin's serial calls cannot.
    """
    from maistro.events.pg_stores import (
        PgConsumerCursorStore,
        PgEventLog,
        PgInvocationStore,
        PgTriggerStore,
        ensure_event_schema,
    )

    await ensure_event_schema(pool)
    return (
        PgEventLog(pool),
        PgTriggerStore(pool),
        PgInvocationStore(pool),
        PgConsumerCursorStore(pool),
    )


def _wire_hierarchy(
    agents: dict[str, Agent],
    skill_registry: InMemorySkillRegistry,
) -> tuple[HarnessRegistry, HierarchicalOrchestrator]:
    """Wire hierarchical orchestration with a loopback transport.

    The AgentSource adapter resolves an agent name from the container's live
    agent map and its skill names from the wired skill registry; connecting
    real foreign harnesses is a deployment concern (register advertisements
    on the returned registry and connect transport handlers).
    """
    from maistro.orchestrator.hierarchy import (
        HierarchicalOrchestrator,
        HierarchyError,
        InMemoryHarnessRegistry,
        LoopbackHarnessTransport,
    )

    class _AgentMapSource:
        async def resolve(self, agent_name: str) -> tuple[AgentIdentity, list[SkillDefinition]]:
            agent = agents.get(agent_name)
            if agent is None:
                raise HierarchyError(f"unknown local agent '{agent_name}'")
            skills = [
                skill
                for name in agent.identity.skills
                if (skill := skill_registry.get(name)) is not None
            ]
            return agent.identity, skills

    registry = InMemoryHarnessRegistry()
    orchestrator = HierarchicalOrchestrator(
        registry=registry,
        transport=LoopbackHarnessTransport(),
        agent_source=_AgentMapSource(),
    )
    return registry, orchestrator


def _wire_harness_adapters(
    overrides: dict[str, HarnessAdapter] | None,
) -> dict[str, HarnessAdapter]:
    """Wire the `agent.spawn_harness` node's adapter map.

    Unlike `_wire_hierarchy`, this has no default
    population of its own. `RsiCycleHarnessAdapter` (`maistro-rsi`, a
    downstream package this one cannot depend on -- `maistro-core` is the
    shared library `maistro-rsi` imports, never the reverse) wraps `RsiCycle`,
    whose `RsiCycleConfig` requires a real `repo_url` + `test_command`: exactly
    the deployment-specific information a generic, `AgentConfig`-driven
    container has no way to source safely. Fabricating placeholder values
    would risk running RSI's self-modifying git operations against a wrong or
    fake repo, so this stays an empty seam by default. Callers that do have
    real RSI deployment config construct their own `RsiCycleHarnessAdapter`
    and pass it via `create_container(config, harness_adapters={"rsi_cycle": ...})`.
    """
    return dict(overrides or {})


def _new_hook_services() -> Any:
    from maistro.graph.hook_nodes import HookServices

    return HookServices()


def build_node_resolver(
    *,
    harness_adapters: dict[str, HarnessAdapter] | None = None,
    usage_log: InMemoryUsageLog | None = None,
    a2a_delegator: Any = None,
    guest_peers: Any = None,
    agents: dict[str, Any] | None = None,
    run_store: RunStore | None = None,
    warden: Any = None,
    audit_log: Any = None,
    effect_context: CapabilityEffectContext | None = None,
    provider_registry: LLMProviderRegistry | None = None,
    llm_router: LLMRouter | None = None,
    graph_run_store: DurableRunStore | None = None,
    discovery_context: Any | None = None,
    capability_registry: Any = None,
    graph_template_store: Any = None,
    hook_services: Any = None,
) -> Callable[[str, Any], Any]:
    """Build the production durable-executor node resolver.

    Canonical durable execution supplies a ``Graph``. Raw DAG dictionaries
    remain accepted only as a definition-layer compatibility seam while
    DagRegistry callers are projected onto canonical Graph at their product
    boundary. Dependency-injected node kinds and plain registry nodes share
    the same resolution path in either representation.

    ``run_store`` is the **canonical** `maistro.runs.store.RunStore`
    (``get_run``/``create_run``/``transition_run``), not the durable executor's
    `DurableRunStore` (``get``/``create``/``update``). The two names are close
    enough to swap by accident, they share no method, and the parameter was
    typed ``Any``: passing the executor's `InMemoryDurableRunStore` type-checked
    and then raised `AttributeError` on the first accepted delegation, after the
    work had already been dispatched. The annotation is the fix -- there is no
    adapter here, because a `DurableRunRecord` is a checkpoint of one graph
    execution and a `Run` is the execution's canonical identity, and pretending
    either can stand in for the other is what produced the confusion.

    ``graph_run_store`` *is* the durable executor's store, and is what
    `agent.synth_dag` files its synthesized sub-graph into as a canonical child
    Run. Every dependency-injected kind is constructed from the authorities its
    class declares (`BaseNode.required_authorities` /
    `optional_authorities`, #1193) rather than from a hand-maintained
    ``if kind == ...`` list: a kind that declares a required authority this
    resolver was not given is refused with `NodeCompositionError`, never built
    bare from the registry with the constructor's own permissive default.
    """
    from maistro.graph.definitions import Graph
    from maistro.graph.nodes import compose_node

    resolved_adapters = harness_adapters if harness_adapters is not None else {}
    resolved_usage_log = usage_log if usage_log is not None else get_default_usage_log()
    # The container passes its own capability_effects so resolver-built
    # effect nodes resolve the same Binding/Invocation authorities the
    # container's own node does (#55). Bare callers keep no populated model
    # collaborators and therefore authorize/route nothing implicitly.
    resolved_effect_context = effect_context

    def _resolver(node_id: str, graph: Any) -> Any:
        kind = ""
        if isinstance(graph, Graph):
            spec = next((node for node in graph.nodes if node.node_id == node_id), None)
            if spec is None:
                raise KeyError(node_id)
            kind = spec.node_type
        elif isinstance(graph, dict):
            for raw in graph.get("nodes", []):
                if str(raw.get("id")) == node_id:
                    kind = str(raw.get("kind", ""))
                    break
            else:
                raise KeyError(node_id)
        else:
            raise TypeError("node resolver requires canonical Graph or raw DAG snapshot")

        return compose_node(kind, authorities)

    # The resolver hands itself on as `node_resolver`, so a composite node
    # (`agent.synth_dag`) builds its child graph's nodes with the same
    # dependencies its own caller wired, not from the bare registry.
    authorities: dict[str, Any] = {
        "harness_adapters": resolved_adapters,
        "usage_log": resolved_usage_log,
        "a2a_delegator": a2a_delegator,
        "guest_peers": guest_peers,
        "agents": agents if agents is not None else {},
        "run_store": run_store,
        # Inbound-content policy and its audit trail (#1137): composed
        # delegation nodes scan peer payloads and record verdicts with the
        # same warden/audit authorities the Container itself holds. Bare
        # callers keep `None`, which `scan_inbound` fails closed on.
        "warden": warden,
        "audit_log": audit_log,
        "graph_run_store": graph_run_store,
        "effect_context": resolved_effect_context,
        # The Container's populated model authorities (#1079): a resolver-built
        # `llm.summarize` routes through the same registry/cost-aware router
        # the rest of the deployment uses, instead of a private empty registry
        # that can only ever gateway-passthrough a named alias.
        "provider_registry": provider_registry,
        "llm_router": llm_router,
        "node_resolver": _resolver,
        # Per-cycle discovery context (#1051): the host's bounded-discovery
        # provider, when the deployment wires one. Bare callers keep None and
        # discovery nodes run context-free (Binding-gated fetches still
        # refuse without a Binding) — the authority never widens execution.
        "discovery_context": discovery_context,
        # Capability slot registry (#2405): required by the reconstructible
        # `infra.approval_gated_action` node; None (bare callers) fails that
        # kind's composition closed rather than resolving providers from
        # nothing.
        "capability_registry": capability_registry,
        # Graph template store: `fusion.fan_out` resolves the pack-driven lane
        # graph template by `lane_graph_id` at fan-out time. Optional; bare
        # callers keep None and the node refuses template-driven lanes closed
        # rather than silently falling back to the minimal placeholder graph.
        "graph_template_store": graph_template_store,
        "hook_services": hook_services,
    }
    return _resolver
