"""Evolution service -- wires maistro-evolve into hive-conductor.

Population, fitness, lineage and tournament state remain Evolve domain state.
Actual cycle execution is delegated to ``services.evolution_graph`` so the live
product path records one canonical Run with NodeRuns and physical Attempts.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from maistro.capabilities.binding_store import BindingNotFound, BindingStore
from maistro.capabilities.model_chat import MODEL_CHAT_CAPABILITY, ModelChatEgress, ModelChatRequest
from maistro.graph.nodes.base import NodeContext
from maistro.runs.model import RunStatus
from maistro.runs.store import RunIntegrityError
from maistro.types.config import ModelBindingConfig

logger = logging.getLogger(__name__)

if TYPE_CHECKING:  # pragma: no cover - import used only for annotations
    from services.evolution_generations import GenerationStack

_service: _EvolutionService | None = None


def evolution_cadence_principal_id(workspace_id: str | None) -> str | None:
    """The delegated principal the unattended Evolution cadence runs as (#2870).

    The owner decision (issue #1867 comment of 2026-12-13) supersedes the
    2026-12-01 ``svc-evolution-cadence`` service charter (ADR-113026-8c41,
    amended in place): the background actor is the user's Workshop Agent --
    the one persistent Workspace Agent of the Workspace that owns the
    Evolution work (#1037, ADR-092326-7ed7) -- acting under delegated
    authority. The Conductor task-service principal is not Evolution
    authority and is not reused; no new principal source is minted.

    The delegation is the same canonical scope data the charter always was:
    the Workspace owner writes the enumerated capability grant onto their
    agent's deterministic ``workspace-agent:`` principal as a
    ``canonical_project_memberships`` row on the Root Project.
    """
    if workspace_id is None or not workspace_id.strip():
        return None
    from services.agent_materialization import workspace_agent_id

    return workspace_agent_id(workspace_id.strip())


#: The exhaustive capability grant the delegated authority must carry
#: (ADR-113026-8c41 as amended). Everything not listed is denied; the cadence
#: validates all three through ``resolve_project_authorization`` (deny-wins)
#: before forwarding the actor.
EVOLUTION_CADENCE_GRANTS = frozenset(
    {
        "evolution.cycle.admit",
        "evolution.domain.write",
        "binding.invoke(model.chat)",
    }
)
#: Honest cadence-authority status before the loop's first resolution. Before
#: the first resolution no authority is known, so the fail-closed token is
#: ``no agent authority``; the detail says the resolution has not happened yet.
_CADENCE_AUTHORITY_UNRESOLVED = "background authority has not been resolved"

#: Stable decision-table tokens for cadence readiness (#2870). Cadence
#: readiness reports ``agent-authorized`` only while the Workshop Agent's
#: delegated authority exists for the Workspace; otherwise ``no agent
#: authority`` -- never an executable claim while every tick would be refused.
_CADENCE_AUTHORIZED_TOKEN = "agent-authorized"
_CADENCE_UNAUTHORIZED_TOKEN = "no agent authority"


def _public_failure(exc: BaseException) -> str:
    """What /status and the browser may learn: the kind, never the message.

    Exception text here carries import paths, Container diagnostics, and
    provider replies; those stay in the server log (CodeQL py/stack-trace-exposure).
    """
    return f"{type(exc).__name__}: evolution failed; see server logs"


class _GovernedModelCall:
    """Bind Evolve prompts to the execution and declared model authority it already has.

    No Binding or credential is created here. Container bootstrap owns both;
    each call resolves the operator declaration in this NodeContext's scope.
    The Invocation service remains the only dispatch/replay/usage authority.
    """

    def __init__(
        self,
        *,
        egress: ModelChatEgress,
        bindings: BindingStore,
        declarations: tuple[ModelBindingConfig, ...],
        workspace_id: str,
        default_model: str,
    ) -> None:
        self._egress = egress
        self._bindings = bindings
        self._declarations = declarations
        self._workspace_id = workspace_id
        self._default_model = default_model

    def _binding_id(self, ctx: NodeContext) -> str:
        candidates = [
            declaration
            for declaration in self._declarations
            if (declaration.workspace_id.strip() or self._workspace_id) == ctx.workspace_id
            and declaration.project_id == ctx.project_id
            and declaration.node_id in ("", ctx.node_id)
        ]
        exact = [item for item in candidates if item.node_id == ctx.node_id]
        selected = exact or candidates
        if len(selected) != 1:
            raise BindingNotFound(
                "Evolve model work requires one unambiguous operator-declared model.chat "
                f"Binding for Workspace {ctx.workspace_id!r}, Project {ctx.project_id!r} "
                f"and Node {ctx.node_id!r}"
            )
        return selected[0].binding_id

    @contextmanager
    def for_context(self, ctx: NodeContext) -> Iterator[Callable[..., Any]]:
        """One call sequence per physical Attempt, with a failure fence before publication.

        Benchmarks may catch provider errors and return a score anyway. Retain
        the first failure inside this node only, so no such score is published;
        a later recovery Attempt receives a fresh fence and the same effect keys.
        """
        identity = (
            ctx.run_id,
            ctx.node_run_id,
            ctx.attempt_id,
            ctx.node_id,
            ctx.workspace_id,
            ctx.project_id,
            ctx.user_id,
        )
        if any(not value or not value.strip() for value in identity):
            raise RunIntegrityError("Evolve model work requires a complete canonical NodeContext")
        call_number = 0
        failure: BaseException | None = None
        active = True

        async def call(messages: list[dict[str, Any]] | str, **kwargs: Any) -> str:
            nonlocal call_number, failure
            if not active:
                raise RunIntegrityError("Evolve model callable outlived its NodeContext")
            if failure is not None:
                raise RuntimeError("a prior Evolve model effect failed") from failure
            sequence = call_number
            call_number += 1
            try:
                return await self._complete(ctx, sequence, messages, kwargs)
            except BaseException as exc:
                # A benchmark timeout cancels the callable before swallowing
                # TimeoutError. That also cannot become an accepted score.
                failure = exc
                raise

        try:
            yield call
            if failure is not None:
                raise RuntimeError("Evolve model effect failed") from failure
        finally:
            active = False

    async def _complete(
        self,
        ctx: NodeContext,
        sequence: int,
        messages: list[dict[str, Any]] | str,
        kwargs: dict[str, Any],
    ) -> str:
        binding = await self._bindings.resolve(
            self._binding_id(ctx),
            workspace_id=str(ctx.workspace_id),
            project_id=str(ctx.project_id),
            node_id=ctx.node_id,
            capability=MODEL_CHAT_CAPABILITY,
        )
        request = ModelChatRequest(
            model=kwargs.get("model") or self._default_model,
            messages=(
                [{"role": "user", "content": messages}]
                if isinstance(messages, str)
                else [dict(message) for message in messages]
            ),
            temperature=kwargs.get("temperature", 0.3),
            max_tokens=kwargs.get("max_tokens", 4096),
        )
        digest = hashlib.sha256(request.model_dump_json().encode()).hexdigest()[:16]
        result = await self._egress.complete(
            binding=binding,
            run_id=ctx.run_id,
            node_run_id=ctx.node_run_id,
            attempt_id=ctx.attempt_id,
            effect_key=f"evolve.model:{ctx.node_id}:{sequence}:{digest}",
            request=request,
            actor_id=str(ctx.user_id),
        )
        choices = result.body.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("evolve: governed gateway returned no choices")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise RuntimeError("evolve: governed gateway returned no content")
        return content


def _default_chat_model() -> str:
    """The deployment's default chat model alias, or "" (router selects).

    The raw egress read ``settings.chat_default_model``; the governed path
    keeps the same default so cutover does not change which model Evolve
    selects — only whose authority the call crosses.
    """
    try:
        from config import get_settings

        return str(get_settings().chat_default_model or "")
    except Exception:
        return ""


class EvolutionServiceNotStarted(RuntimeError):
    """The Evolve service has not been installed by application lifespan."""


class EvolutionUnavailableError(RuntimeError):
    """Evolve domain state exists, but canonical execution cannot admit work."""

    def __init__(self, message: str, *, availability: str) -> None:
        super().__init__(message)
        self.availability = availability


class CanonicalEvolutionRunError(RuntimeError):
    """A canonical Evolve Run reached a terminal non-success state."""

    def __init__(self, *, run_id: str, status: RunStatus, diagnostic: str) -> None:
        self.run_id = run_id
        self.status = status
        self.diagnostic = diagnostic
        super().__init__(f"Evolution cycle canonical Run {run_id} did not complete: {diagnostic}")

    def as_detail(self) -> dict[str, str]:
        return {
            "code": "canonical_run_failed",
            "run_id": self.run_id,
            "status": self.status.value,
            "diagnostic": self.diagnostic,
            "message": str(self),
        }


def get_evolution_service() -> _EvolutionService:
    if _service is None:
        raise EvolutionServiceNotStarted("EvolutionService not started")
    return _service


def select_domain_store() -> Any | None:
    """Pick the durable Evolve domain store this deployment can honestly back (#1064).

    PostgreSQL when the canonical engine's container carries an asyncpg pool
    (``pg_pool`` — the container keeps its SQLite connection, when any, in a
    separate ``db_pool``); sqlite when the canonical spine itself is a sqlite
    file; ``None`` when the
    deployment is memory-backed — where every canonical Run is memory-backed
    too, so a cross-process durable domain ledger would silently pretend a
    durability the spine doesn't have. The recovery contract stays honest:
    a restart of a memory-backed deployment refuses recovery exactly as
    before, via ``EvolveRecoveryBlocked``.
    """
    from services.evolution_graph import CanonicalExecutionUnavailable, canonical_execution_owner

    try:
        owner = canonical_execution_owner()
    except CanonicalExecutionUnavailable:
        return None
    # PostgreSQL is selected only from the asyncpg pool: a SQLite-backed
    # container's ``db_pool`` is a sqlite3 connection (no ``acquire()``), so
    # branching on it would hand the SQLite deployment a Pg store whose
    # ``ensure_schema`` and every later cycle publication fail (Codex review).
    pool = getattr(owner, "pg_pool", None)
    if pool is not None:
        from services.evolve_domain_store import PgEvolveDomainStore

        return PgEvolveDomainStore(pool)
    # Owner doubles in tests (and owners of degraded engines) may carry no
    # config at all; a missing config is just not-sqlite-backed, not an error.
    config = getattr(owner, "config", None)
    database_url = str(getattr(config, "database_url", "") or "") if config else ""
    if database_url.startswith("sqlite:"):
        path = database_url.removeprefix("sqlite:///").removeprefix("sqlite://") or ""
        if path and path != ":memory:":
            from services.evolve_domain_store import SqliteEvolveDomainStore

            return SqliteEvolveDomainStore(path)
    return None


async def start_evolution() -> None:
    global _service
    _service = _EvolutionService()
    # Durable domain first (#1064): attach the store this deployment can
    # honestly back, then restore-or-initialize through it. A deployment with
    # durable state reconstructs the exact population/tournament a stranded
    # Run was admitted against; a memory-backed one keeps the historical
    # fresh init (and its honest recovery refusal).
    _service.attach_domain_store(select_domain_store())
    await _service.restore_or_initialize_domain_state()
    # A degraded/stub engine retains Evolve's domain projection for inspection,
    # but must not start a cadence that is guaranteed to fail admission.
    if _service.execution_available:
        # Keep a reference to the background task so it isn't garbage-collected mid-flight.
        _service.task = asyncio.ensure_future(_service.run_loop())

    # The restart/recovery cadence (#1064) is bracketed by THIS service's own
    # lifecycle, not the engine's. Application startup previously started it
    # from `EngineService.start()`, well before this function ever ran --
    # `_recovery_resolver` then raised `EvolutionServiceNotStarted` for any
    # due RUNNING Run inspected in that window, which the executor's own
    # failure boundary turns into a terminal FAILED Run for no reason but
    # lifecycle ordering. Starting it here, only once `_service` exists, closes
    # that window. Unconditional (unlike the cadence task above): a
    # degraded/stub engine still needs recovery ticking so a later Run stays
    # eligible instead of stalling until a restart that happens to start with
    # a healthy engine -- the tick itself already no-ops safely (0 recovered)
    # via `canonical_execution_owner()` when the engine cannot admit work.
    from services.evolution_recovery import start_evolution_recovery

    start_evolution_recovery()


async def stop_evolution() -> None:
    global _service
    # Stop and join the recovery cadence BEFORE clearing the singleton, the
    # mirror image of start: application shutdown previously cleared this
    # singleton in `_shutdown_background_services` before `EngineService.stop()`
    # got around to cancelling the cadence task, leaving the same
    # `EvolutionServiceNotStarted` window open at the other end of the
    # process's life. Stopping first means the cadence can never observe
    # `_service is None` mid-tick.
    from services.evolution_recovery import stop_evolution_recovery

    await stop_evolution_recovery()
    if _service is not None:
        _service.stop()
        _service = None


class _EvolutionService:
    def __init__(self) -> None:
        self._running = True
        self._population: Any = None
        self._cycle_count = 0
        self._last_cycle_error: str | None = None
        self._last_run_id: str | None = None
        self._last_run_status: RunStatus | None = None
        self.task: asyncio.Task[None] | None = None
        self._tournament: Any = None
        self._archive: Any = None
        # Evidence-gated pack search domain (#2829): the search that replaces
        # the quarantined tournaments when ``EVOLVE_SEARCH_MODE=pack``. None
        # until the pack restore/init path runs; the tournament domain objects
        # above remain the retired, read-only archive it seeds from.
        self._pack_domain: Any = None
        # Durable Evolve domain store (#1064): the snapshot + publication
        # ledger that lets a genuinely new process reconstruct the exact
        # population/tournament this Run was admitted against. ``None`` keeps
        # the historical process-local behavior for deployments without a
        # durable backend; ``attach_domain_store``/``select_domain_store``
        # wire the production store before the first cycle.
        self._domain_store: Any = None
        self._domain_restore: dict[str, Any] | None = None
        # Fail-closed latch for a failed durable restore (Codex review): while
        # set, the fresh population stays inspectable but execution and
        # publication stay blocked. Admitting a cycle over fabricated state
        # would publish it as the newest admission snapshot and advance the
        # journal watermark past durable battles a later restore must replay.
        self._restore_failed_reason: str | None = None
        # Run ids whose finalize NodeRun carries a durably committed
        # publication marker (#1064). Seeded at restore and refreshed at the
        # start of every recovery tick: the recovery resolver reads this set
        # synchronously (resolver construction has no await point) to tell
        # "the restored population IS this Run's committed post-finalize
        # domain" apart from foreign drift. Sound against staleness because
        # lease fencing hides a live worker's commit from recovery until its
        # lease lapses — and a later tick re-reads the ledger before then.
        self._committed_finalize_runs: set[str] = set()
        # Manual requests and the cadence task share one admission lock. This
        # serializes cycle planning/finalization without making the population
        # store a second execution authority.
        self._cycle_lock = asyncio.Lock()
        self._execution_available = False
        self._availability = "unavailable"
        self._availability_reason: str | None = "canonical engine execution has not been checked"
        # Cadence authority (#1867 charter, ADR-113026-8c41): separate from
        # ``execution_available`` -- that flag stays engine+domain readiness so
        # a valid manual actor is never gated by a missing background charter
        # (the two provenance sources must not be conflated).
        self._cadence_authorized = False
        self._cadence_authority: str = _CADENCE_UNAUTHORIZED_TOKEN
        self._cadence_authority_reason: str | None = _CADENCE_AUTHORITY_UNRESOLVED
        self._cadence_principal: str | None = None
        # Stacked dependent generations (#2870): why the cadence is holding
        # (a pending stack decision) and the rejection correction the Agent
        # carries into its next cycle after a denial.
        self._generation_gate: str | None = None
        self._generation_correction: str | None = None
        self._refresh_execution_availability()

    @property
    def domain_store(self) -> Any:
        """The durable domain snapshot/publication store, or ``None`` (#1064)."""
        # Conservative default for instances built without __init__ (tests,
        # module reloads): no store means the durable choreography is off.
        return getattr(self, "_domain_store", None)

    @property
    def domain_restore(self) -> dict[str, Any] | None:
        """What the last durable domain restore reconstructed, or ``None`` (#1064).

        Honest restart observability: ``/evolution/status`` reports which
        snapshot a restarted process restored (run_id, kind, counts) instead
        of silently presenting a rebuilt population as if it were fresh.
        """
        return getattr(self, "_domain_restore", None)

    @property
    def committed_finalize_run_ids(self) -> set[str]:
        """Run ids with a durably committed finalize publication (#1064)."""
        # Conservative default for instances built without __init__ (tests,
        # module reloads): no committed evidence means the membership checks
        # refuse, never widen.
        return set(getattr(self, "_committed_finalize_runs", None) or ())

    async def refresh_committed_finalize_evidence(self) -> None:
        """Re-read committed finalize markers from the durable ledger (#1064).

        Called at restore time and at the start of every recovery tick so the
        synchronous membership checks in ``_recovery_resolver`` see durable
        committed-finalize evidence for Runs whose publishing process died
        between ``_publish_finalize_committed`` and its Attempt terminal.
        """
        store = self.domain_store
        workspace = self.workspace_id
        if store is None or not workspace:
            return
        list_markers = getattr(store, "list_finalize_markers", None)
        if list_markers is None:
            return
        committed: set[str] = set()
        try:
            for marker in await list_markers(workspace):
                if str(marker.payload.get("status")) == "committed" and marker.run_id:
                    committed.add(str(marker.run_id))
        except Exception as exc:
            # A broken ledger must not silently widen or narrow the refusal:
            # keep the previous evidence (an empty set refuses conservatively).
            logger.warning(
                "Evolve committed-finalize evidence refresh failed: %s", exc, exc_info=True
            )
            return
        self._committed_finalize_runs = committed

    @property
    def execution_available(self) -> bool:
        return self._execution_available

    def _refresh_execution_availability(self) -> None:
        from services.evolution_graph import (
            CanonicalExecutionUnavailable,
            canonical_execution_owner,
        )

        try:
            canonical_execution_owner()
        except CanonicalExecutionUnavailable as exc:
            self._execution_available = False
            self._availability = exc.availability
            logger.warning("Evolution execution unavailable: %s", exc, exc_info=True)
            self._availability_reason = _public_failure(exc)
            return
        # A failed durable restore is a hard stop, not a fallback (Codex
        # review): the fresh population built by the fallback is
        # inspection-only. Only a successful restore re-opens execution.
        if getattr(self, "_restore_failed_reason", None):
            self._execution_available = False
            self._availability = "unavailable"
            self._availability_reason = self._restore_failed_reason
            return
        # A healthy engine is necessary, not sufficient: a cycle also needs the
        # domain state `initialize_domain_state` builds. Advertising
        # "executable" without it enabled the Run Cycle button and started the
        # cadence, and every request then failed before Run admission with
        # "population is not initialized" (Codex review). Readiness is one
        # answer, not two.
        if self._population is None or self._tournament is None:
            self._execution_available = False
            self._availability = "unavailable"
            self._availability_reason = self._domain_state_reason()
            return
        self._execution_available = True
        self._availability = "executable"
        self._availability_reason = None

    def _domain_state_reason(self) -> str:
        if self.search_mode == "pack" and getattr(self, "_pack_domain", None) is None:
            # Pack mode (#2829): the search domain is the missing piece, not
            # the retired tournament population.
            reason = "Evolution pack search domain is not initialized"
        else:
            reason = "Evolution population is not initialized"
        if self._last_cycle_error:
            reason = f"{reason}: {self._last_cycle_error}"
        return reason

    @property
    def pack_domain(self) -> Any:
        """The evidence-gated pack search domain, or ``None`` (#2829)."""
        return getattr(self, "_pack_domain", None)

    @property
    def search_mode(self) -> str:
        """The search mode this deployment runs (ADR-088 retirement path)."""
        from services.evolution_graph import resolve_search_mode

        return resolve_search_mode()

    def _initialize_pack_domain_fresh(self) -> None:
        """Initialize the pack search domain, retiring any tournament domain read-only.

        The retired population/tournament export is the search's seed material
        and stays visible through the same inspection routes; nothing mutates
        it afterwards. The budget defaults to a zero-spend ledger — pack
        evaluation runs on the eval gates (free or local inference) by default
        — and an operator widens it explicitly via ``EVOLVE_PACK_BUDGET_USD``.
        """
        import os

        from services.pack_search import BudgetLedger, PackSearchDomain

        self.initialize_domain_state()
        if self._pack_domain is not None:
            return
        try:
            budget_usd = float(os.environ.get("EVOLVE_PACK_BUDGET_USD") or "0")
        except ValueError:
            budget_usd = 0.0
        domain = PackSearchDomain(
            pack_id=os.environ.get("EVOLVE_PACK_ID") or "evolve-agent-defaults",
            budget=BudgetLedger(budget_usd=max(budget_usd, 0.0)),
        )
        if self._population is not None and self._tournament is not None:
            self._retire_tournament_domain(domain)
        self._pack_domain = domain
        self._refresh_execution_availability()

    def _retire_tournament_domain(self, domain: Any) -> None:
        """Archive the live tournament domain read-only into the pack domain."""
        from maistro_evolve.durable_snapshot import export_domain_state

        export = export_domain_state(self._population, self._tournament)
        domain.retire_population(
            population=list(export.genomes),
            tournament=dict(export.tournament_state),
            membership_ids=[str(genome.id) for genome in self._population.list_all()],
        )

    async def _restore_or_initialize_pack_domain(self) -> bool:
        """Restore the pack search domain from the durable store, or initialize fresh (#2829).

        The newest pack snapshot (committed preferred over admission) plus the
        journal rows published after its recorded head reconstruct the exact
        domain: publication replay applies the same payloads the live nodes
        applied, so restart + replay yield the identical domain state.
        """
        from services.pack_search import PACK_EFFECT_KINDS, PackSearchDomain

        store = self.domain_store
        workspace = self.workspace_id
        if self._pack_domain is not None:
            # Already restored or initialized this process; never rebuild the
            # search domain out from under the cycle lock holder.
            return self._domain_restore is not None
        if store is None or not workspace:
            self._initialize_pack_domain_fresh()
            return False
        try:
            await store.ensure_schema()
            # The newest pack boundary is the restore point: the committed
            # snapshot of a completed cycle, else the admission snapshot of an
            # interrupted one. Either restores the exact state its journal
            # head implies — replay applies the rows published after that
            # head, so both restore points converge on the same domain.
            committed = await store.latest_snapshot(workspace, kind="pack_committed")
            snapshot = committed or await store.latest_snapshot(workspace, kind="pack_admission")
        except Exception as exc:
            logger.warning("Evolve pack domain restore failed: %s", exc, exc_info=True)
            self._restore_failed_reason = (
                "durable pack domain restore failed; execution blocked until restore "
                "succeeds: " + _public_failure(exc)
            )
            self._last_cycle_error = _public_failure(exc)
            self._initialize_pack_domain_fresh()
            return False
        if snapshot is None or not snapshot.pack_state:
            self._initialize_pack_domain_fresh()
            return False
        domain = PackSearchDomain.restore_state(snapshot.pack_state)
        head = int(snapshot.last_pack_seq or 0)
        replayed = 0
        try:
            journal = []
            for effect_kind in PACK_EFFECT_KINDS:
                journal.extend(
                    await store.list_pack_publications(workspace, effect_kind, after_seq=head)
                )
            journal.sort(key=lambda publication: publication.sequence)
            for publication in journal:
                domain.apply_publication(publication.effect_kind, publication.payload)
                replayed += 1
        except Exception as exc:
            logger.warning("Evolve pack journal replay failed: %s", exc, exc_info=True)
            self._restore_failed_reason = (
                "durable pack journal replay failed; execution blocked until restore "
                "succeeds: " + _public_failure(exc)
            )
            self._last_cycle_error = _public_failure(exc)
            self._pack_domain = None
            return False
        self._pack_domain = domain
        retired = domain.retired_population
        if retired is not None:
            self._restore_retired_domain_view(retired)
        else:
            self.initialize_domain_state()
        self._domain_restore = {
            "run_id": snapshot.run_id,
            "kind": snapshot.kind,
            "search_mode": "pack",
            "replayed_pack_publications": replayed,
            "pack": domain.summary(),
        }
        self._restore_failed_reason = None
        logger.info(
            "evolve_pack_domain_restored store=%s run=%s kind=%s trials=%d replayed=%d",
            store.backend,
            snapshot.run_id,
            snapshot.kind,
            domain.summary()["trials"],
            replayed,
        )
        self._refresh_execution_availability()
        return True

    def _restore_retired_domain_view(self, retired: Any) -> None:
        """Rebuild the read-only inspection view of the retired tournament domain."""
        from maistro_evolve.population import PopulationStore
        from maistro_evolve.tournament import EloTournament

        population = PopulationStore()
        tournament = EloTournament()
        population.restore_genomes_snapshot(list(retired.population))
        tournament.restore_snapshot(dict(retired.tournament))
        self._population = population
        self._tournament = tournament

    def initialize_domain_state(self) -> None:
        """Initialize inspectable Evolve state without claiming execution is live.

        Ends by re-deriving availability either way: the domain state is part
        of what "executable" means, so a successful init is what turns the
        flag on and a failed one is what keeps it off.
        """
        if self._population is not None and self._tournament is not None:
            self._refresh_execution_availability()
            return
        try:
            from maistro_evolve.archive import CandidateArchive
            from maistro_evolve.population import PopulationStore
            from maistro_evolve.tournament import EloTournament

            self._population = PopulationStore()
            self._tournament = EloTournament()
            # M4-A6: the candidate archive is Evolve domain state alongside the
            # population/tournament — immutable candidate lineage snapshots,
            # surviving cull/retirement for provenance, branching, and
            # retention evaluation.
            self._archive = CandidateArchive()
        except Exception as exc:
            logger.warning("Evolution population init failed: %s", exc, exc_info=True)
            self._last_cycle_error = _public_failure(exc)
        self._refresh_execution_availability()

    async def restore_or_initialize_domain_state(self) -> bool:
        """Reconstruct the exact domain from the durable store, or fabricate fresh (#1064).

        This is the seam that makes Evolve recovery honest across a genuine
        process restart: a restarted process must not present a fabricated
        fresh population as the domain a stranded Run was admitted against.
        When a durable snapshot exists, this restores the exact serialized
        population/tournament/markers and replays the battle journal rows
        published after that snapshot (deterministic Elo math, so replay is
        exact); the committed finalize markers come back with the snapshot so
        a recovered finalize returns idempotently and a faulted one fails
        closed across the restart. ``False`` means no durable state was
        found (or no store is attached) and the historical fresh-init path
        ran instead.

        When the deployment runs the pack search (``EVOLVE_SEARCH_MODE=pack``,
        #2829), this delegates to the pack domain's own restore path: the
        newest pack snapshot plus journal replay reconstructs the exact
        search state.
        """
        if self.search_mode == "pack":
            return await self._restore_or_initialize_pack_domain()
        if self._population is not None and self._tournament is not None:
            # Already restored or initialized this process; never rebuild a
            # live domain out from under the cycle lock holder.
            return self._domain_restore is not None
        store = self._domain_store
        if store is None:
            # No durable backend this deployment can honestly back: the
            # historical fresh init, recovery refusing as it always has.
            self.initialize_domain_state()
            return False
        workspace_id = self.workspace_id
        if not workspace_id:
            # No durable ledger key: same honest fallback.
            self.initialize_domain_state()
            return False
        try:
            await store.ensure_schema()
            # Restore the newest publication boundary, not "any committed
            # snapshot if one exists". A later cycle's admission snapshot is
            # the compensation base for that cycle and may contain legitimate
            # member changes absent from the previous cycle's committed view.
            # Pack-search boundaries (#2829) are never tournament boundaries.
            from services.pack_search import PACK_SNAPSHOT_KINDS

            snapshot = await store.latest_snapshot(workspace_id, exclude_kinds=PACK_SNAPSHOT_KINDS)
            snapshot_kind = snapshot.kind if snapshot is not None else "admission"
        except Exception as exc:
            # A broken durable store must not silently downgrade to a fresh
            # fabricated population that anything downstream would trust:
            # recovery membership verification already refuses it, and the
            # fail-closed latch now keeps manual/cadence admission from
            # publishing that fabricated domain as the newest snapshot or
            # advancing the journal watermark past durable battles (Codex
            # review). Fresh init remains for inspection only; only a
            # successful restore re-opens execution/publication.
            logger.warning("Evolve durable domain restore failed: %s", exc, exc_info=True)
            self._restore_failed_reason = (
                "durable domain restore failed; execution blocked until restore succeeds: "
                + _public_failure(exc)
            )
            self._last_cycle_error = _public_failure(exc)
            self.initialize_domain_state()
            return False
        if snapshot is None:
            self.initialize_domain_state()
            return False
        from maistro_evolve.archive import CandidateArchive
        from maistro_evolve.population import PopulationStore
        from maistro_evolve.tournament import EloTournament

        population = PopulationStore()
        tournament = EloTournament()
        # M4-A6: the candidate archive is Evolve domain state too. A durable
        # snapshot does not carry archive contents (they are not part of the
        # admission/commit export), but lineage archival for all future live
        # and recovered cycles must still be installed here; leaving the
        # constructor's ``None`` would silently disable the retired-genome
        # and created-child snapshots on every restored process.
        archive = CandidateArchive()
        (
            replayed_battles,
            replayed_evaluations,
            committed_finalize_runs,
        ) = await self._replay_domain_journal(
            store=store,
            workspace_id=workspace_id,
            snapshot=snapshot,
            population=population,
            tournament=tournament,
        )
        self._population = population
        self._tournament = tournament
        self._archive = archive
        self._cycle_count = snapshot.completed_cycles
        self._committed_finalize_runs = committed_finalize_runs
        self._domain_restore = {
            "run_id": snapshot.run_id,
            "kind": snapshot_kind,
            "population_size": len(population.list_all()),
            "total_battles": tournament.get_stats().get("total_battles", 0),
            "replayed_battles": replayed_battles,
            "replayed_evaluations": replayed_evaluations,
            "completed_cycles": snapshot.completed_cycles,
        }
        self._restore_failed_reason = None
        logger.info(
            "evolve_domain_restored store=%s run=%s kind=%s population=%d battles=%d "
            "replayed=%d evaluations=%d",
            store.backend,
            snapshot.run_id,
            snapshot_kind,
            len(population.list_all()),
            tournament.get_stats().get("total_battles", 0),
            replayed_battles,
            replayed_evaluations,
        )
        self._refresh_execution_availability()
        return True

    async def _replay_domain_journal(
        self,
        *,
        store: Any,
        workspace_id: str,
        snapshot: Any,
        population: Any,
        tournament: Any,
    ) -> tuple[int, int, set[str]]:
        """Fold the durable journal into a freshly restored domain (#1064).

        Evaluation receipts first (they carry the winning publisher's folded
        scores), then battle rows (deterministic Elo math, so replay is
        exact), then the finalize markers (a faulted finalize has no committed
        snapshot, so the admission snapshot's markers predate the fault and
        the fail-closed disposition must survive the restart). Returns
        ``(replayed_battles, replayed_evaluations, committed_finalize_run_ids)``
        with the last feeding the recovery resolver's membership decision.
        """
        from maistro_evolve.durable_snapshot import EvolveDomainExport, restore_domain_state

        restore_domain_state(
            population,
            tournament,
            EvolveDomainExport(
                genomes=snapshot.genomes,
                tournament_state=snapshot.tournament,
                cycle_markers=snapshot.cycle_markers,
            ),
        )
        # Replay exactly the evaluation publications published after this
        # snapshot (#1064). The admission snapshot is pre-cycle: the genomes
        # are unscored, and every evaluation NodeRun the dead process
        # completed has a durable receipt row carrying its folded scores —
        # replaying them reconstructs scored genomes instead of resuming
        # against the unscored admission state. Re-applying is a SET of the
        # receipt's values (the winner's fold, durably recorded), so it is
        # idempotent even when the snapshot already carries them (a committed
        # snapshot pins the journal head past its own cycle's rows).
        from services.evolution_graph import _apply_evaluation_receipt

        replayed_evaluations = 0
        for publication in await store.list_evaluation_publications(
            workspace_id, after_seq=snapshot.last_battle_seq
        ):
            payload = publication.payload
            genome_id = str(payload.get("genome_id", ""))
            genome = population.get(genome_id)
            if genome is None:
                # Culled by a later committed cycle this snapshot already
                # supersedes; its scores have no live genome to land on.
                continue
            population.add(_apply_evaluation_receipt(genome, payload))
            replayed_evaluations += 1
        # Replay exactly the battles published after this snapshot. The
        # journal rows carry their (NodeRun, benchmark) identity, so the
        # rebuilt tournament's publication index answers the idempotency
        # question for a recovered battle Attempt without a second battle.
        replayed_battles = 0
        for publication in await store.list_battle_publications(
            workspace_id, after_seq=snapshot.last_battle_seq
        ):
            payload = publication.payload
            tournament.record_battle(
                benchmark=publication.benchmark,
                genome_a_id=str(payload.get("genome_a_id", "")),
                genome_b_id=str(payload.get("genome_b_id", "")),
                score_a=float(payload.get("score_a", 0.0)),
                score_b=float(payload.get("score_b", 0.0)),
                node_run_id=publication.node_run_id,
                attempt_id=publication.attempt_id,
            )
            replayed_battles += 1
        committed_finalize_runs: set[str] = set()
        for marker in await store.list_finalize_markers(workspace_id):
            population.record_cycle_marker(f"finalize:{marker.node_run_id}", dict(marker.payload))
            if str(marker.payload.get("status")) == "committed" and marker.run_id:
                committed_finalize_runs.add(str(marker.run_id))
        return replayed_battles, replayed_evaluations, committed_finalize_runs

    @property
    def workspace_id(self) -> str | None:
        """The canonical workspace this service's domain state belongs to."""
        from services.evolution_graph import (
            CanonicalExecutionUnavailable,
            canonical_execution_owner,
        )

        try:
            owner = canonical_execution_owner()
        except CanonicalExecutionUnavailable:
            return None
        # Owner doubles may carry no config; an unresolvable workspace simply
        # means no durable ledger key, which callers handle by not restoring.
        owner_config = getattr(owner, "config", None)
        return (
            str(getattr(owner_config, "workspace_id", "") or "") or None if owner_config else None
        )

    def attach_domain_store(self, store: Any) -> None:
        """Attach the durable domain store before the first domain init (#1064).

        Called once at startup, before ``restore_or_initialize_domain_state``.
        Attaching after population/tournament exist would let the durable
        truth and the live memory drift apart, so this refuses instead.
        """
        if self._domain_store is not None:
            return
        if self._population is not None or self._tournament is not None:
            raise RuntimeError(
                "the Evolve domain store must be attached before initialize_domain_state"
            )
        self._domain_store = store

    def stop(self) -> None:
        self._running = False

    @property
    def cycle_count(self) -> int:
        return self._cycle_count

    @property
    def population(self) -> Any:
        return self._population

    @property
    def tournament(self) -> Any:
        return self._tournament

    @property
    def archive(self) -> Any:
        """The candidate archive (M4-A6) — may be ``None`` before init, like
        ``population``/``tournament``."""
        return self._archive

    @property
    def last_run_id(self) -> str | None:
        return self._last_run_id

    @property
    def cycle_lock(self) -> asyncio.Lock:
        """The lock manual/cadence cycles and seeding share (#1064).

        A recovery tick must hold this same lock while it executes graph
        nodes and mutates ``population``/``tournament``, exactly as
        ``seed_population`` and ``_run_one_cycle_locked`` already do, or
        recovery could interleave with a live cycle/seed and corrupt the
        shared domain state despite the normal path's own serialization.
        """
        return self._cycle_lock

    def record_recovered_run(
        self, run_id: str, status: RunStatus, *, error: str | None = None
    ) -> None:
        """Fold one recovery-terminalized Run into this service's status (#1064).

        Mirrors the bookkeeping ``_run_one_cycle_locked`` performs for a live
        cycle. Without this, a stranded/due Run recovered to a terminal
        status left ``/evolution/status`` reporting the previous cycle's
        ``cycle_count``/``last_run_id``/``last_run_status``, and the next
        live admission could reuse the recovered cycle's ``cycle_number``.
        """
        self._last_run_id = run_id
        self._last_run_status = status
        if status is RunStatus.COMPLETED:
            self._cycle_count += 1
            self._last_cycle_error = None
        else:
            self._last_cycle_error = error or f"canonical Run ended {status.value}"

    async def _resolve_cadence_actor(self) -> tuple[str | None, str | None]:
        """Resolve the chartered background actor, or an honest refusal reason.

        The charter is read through the canonical Project scope store every
        time it is consulted (startup and every tick), so owner revocation --
        removing or disabling the ``canonical_project_memberships`` grant --
        fails the next tick closed with no admission attempt (ADR-113026-8c41
        decision-table row: revoked authority). Any resolution failure is a
        refusal, never a fallback actor: absent, invalid, foreign-scope and
        broken-store states are all fail-closed here.
        """
        from services.evolution_graph import (
            CanonicalExecutionUnavailable,
            canonical_execution_owner,
        )

        try:
            owner = canonical_execution_owner()
        except CanonicalExecutionUnavailable:
            # Engine loss is an availability answer, not a charter answer:
            # route it through the one truthful availability writer so
            # ``execution_available`` never claims executable against a dead
            # engine, and report the same reason as the cadence refusal.
            self._refresh_execution_availability()
            return None, self._availability_reason
        store = getattr(owner, "project_scope_store", None)
        workspace_id = self.workspace_id
        if store is None or not workspace_id:
            return None, (
                "no agent authority: workspace or project scope store is "
                "unavailable, so delegated authority cannot be resolved"
            )
        try:
            root = await store.root_for_workspace(workspace_id)
        except Exception as exc:
            return None, (
                f"no agent authority: delegated authority could not be resolved "
                f"(scope-store failure: {type(exc).__name__}: evolution failed; "
                "see server logs)"
            )
        if root is None:
            return None, (
                "no agent authority: no Project scope exists for workspace "
                f"{workspace_id!r}, so the Workshop Agent's delegated authority "
                "cannot be granted"
            )
        from maistro.projects.authorization import resolve_project_authorization

        principal_id = evolution_cadence_principal_id(workspace_id)
        if principal_id is None:
            return None, (
                "no agent authority: the cadence Workspace is unset, so no "
                "Workshop Agent principal can be resolved"
            )
        try:
            effective = await resolve_project_authorization(
                store,
                project_id=root.project_id,
                principal_id=principal_id,
            )
        except Exception as exc:
            return None, (
                f"no agent authority: delegated authority could not be resolved "
                f"(authorization read failure: {type(exc).__name__}: evolution "
                "failed; see server logs)"
            )
        missing = sorted(grant for grant in EVOLUTION_CADENCE_GRANTS if not effective.allows(grant))
        if missing:
            return None, (
                f"no agent authority: the Workshop Agent "
                f"{principal_id!r} does not hold delegated authority for "
                f"workspace {workspace_id!r}: missing or denied grant(s): "
                f"{', '.join(missing)}"
            )
        return principal_id, None

    def _record_cadence_authority(self, actor: str | None, reason: str | None) -> None:
        """Publish the honest cadence-authority status (#2870 decision table).

        ``_cadence_authority`` carries the stable decision-table token:
        ``agent-authorized`` only while the Workshop Agent's delegated
        authority exists for this Workspace, ``no agent authority`` otherwise.
        ``_cadence_authority_reason`` keeps the detailed human-readable answer
        (``None`` when authority resolved), and ``_cadence_principal`` the
        exact principal the next tick would admit as.
        """
        self._cadence_authorized = actor is not None
        self._cadence_authority = (
            _CADENCE_AUTHORIZED_TOKEN if actor is not None else _CADENCE_UNAUTHORIZED_TOKEN
        )
        self._cadence_authority_reason = reason
        self._cadence_principal = actor

    async def _generation_stack(self) -> GenerationStack | None:
        """The stacked-generation decision service over the canonical Runs.

        ``None`` when there is no admitted generation yet or the canonical
        execution owner is unavailable -- an availability answer, not an
        authority or approval answer: the gate consult never fabricates a
        stack. The stack itself is derived from canonical ``parent_run_id``
        edges (services.evolution_generations), never from a second ledger.
        """
        if not self._last_run_id:
            # Restarted process: the in-memory head is gone, but a completed
            # generation awaiting approval is durable canonical state. Recover
            # the newest completed evolve Run as the generation head before
            # deciding there is no stack, so the persisted pending decision
            # still surfaces in Attention and holds the cadence gate (#2870).
            # Interrupted (non-terminal) Runs are covered by the recovery
            # cadence, not here.
            recovered = await self._recover_generation_head()
            if recovered is None:
                return None
            self._last_run_id = recovered
        from services.evolution_generations import GenerationStack
        from services.evolution_graph import (
            CanonicalExecutionUnavailable,
            canonical_execution_owner,
        )

        try:
            owner = canonical_execution_owner()
        except CanonicalExecutionUnavailable:
            return None
        store = getattr(owner, "run_store", None)
        if store is None:
            return None
        return GenerationStack(run_reader=store.get_run)

    async def _recover_generation_head(self) -> str | None:
        """The newest completed evolve Run, or ``None`` when none is durable.

        ``list_by_status`` is oldest-first (#251), so paging it for "the newest
        completed evolve Run" would resurrect the first generation ever
        completed. The recent-runs page is the one canonical listing that is
        newest-first: scan it bounded, newest first, for the first Run that
        terminalized COMPLETED under the ``evolve`` admission source (both
        cycle flavors stamp it, tournament and pack). The scan paginates
        ``list_recent_runs`` by offset (Codex review: ≥25 newer non-Evolution
        Runs push the head past the first page) until a match is found or a
        short page ends the history, so exhaustion is a real empty answer.
        A store failure answers ``None`` — an availability answer, never a
        fabricated head.
        """
        from services.evolution_graph import _admitted_by_evolve, canonical_execution_owner

        workspace_id = self.workspace_id
        if not workspace_id:
            return None
        try:
            owner = canonical_execution_owner()
            recovered = None
            offset = 0
            page = 25
            while True:
                recent = await owner.run_store.list_recent_runs(
                    workspace_id, limit=page, offset=offset
                )
                recovered = next(
                    (
                        run.run_id
                        for run in recent
                        if run.status is RunStatus.COMPLETED and _admitted_by_evolve(run)
                    ),
                    None,
                )
                if recovered is not None or len(recent) < page:
                    break
                offset += page
        except Exception as exc:
            logger.warning(
                "evolve_generation_head_recovery_failed: %s",
                _public_failure(exc),
                exc_info=True,
            )
            return None
        if recovered is None:
            return None
        # A rejected head must not be resurrected as the generation head:
        # the chain it roots is fully decided (denials cascade), but the next
        # generation attached under it would be unapprovable forever. Fresh
        # work resumes on a new approval chain (Codex review, #2870).
        from services.evolution_generations import DECISION_REJECTED, GenerationStack

        stack = GenerationStack(run_reader=owner.run_store.get_run)
        nodes = await stack.nodes(newest_run_id=recovered)
        if nodes and nodes[-1].decision == DECISION_REJECTED:
            return None
        return recovered

    async def _generation_stack_state(self) -> tuple[bool, str | None, str | None]:
        """Whether the Agent may continue the stack, and why not when it may not.

        Returns ``(gate_open, gate_reason, correction)``. The gate is open
        when no generation stack exists or every node is decided; a stack
        with undecided nodes holds the Agent -- no admission attempt -- until
        the human decides, and a denial rides back to the Agent as the
        correction its next cycle reports (#2870 decision table).
        """
        stack = await self._generation_stack()
        if stack is None:
            return True, None, None
        nodes = await stack.nodes(newest_run_id=self._last_run_id)
        pending = [node for node in nodes if node.pending]
        correction = await stack.correction_summary(self._last_run_id)
        if not pending:
            return True, None, correction
        reason = (
            "stacked generation pending approval: the Workshop Agent does not "
            f"continue until the human decides {[node.run_id for node in pending]}"
        )
        if correction:
            reason += f"; rejection correction: {correction}"
        return False, reason, correction

    async def decide_generation(
        self,
        run_id: str,
        *,
        approved: bool,
        decider: str,
        reason: str = "",
    ) -> list[dict[str, Any]]:
        """Record one cascading generation decision on the shared stream (#2870)."""
        stack = await self._generation_stack()
        if stack is None:
            raise KeyError("no Evolution generation stack to decide")
        nodes = await stack.decide(
            self._last_run_id,
            run_id,
            approved=approved,
            decider=decider,
            reason=reason,
        )
        # A recorded denial is the Agent's correction; publish it now so
        # /status carries it before the next tick consults the gate.
        _open, _reason, correction = await self._generation_stack_state()
        self._generation_correction = correction
        if not approved:
            # A denial ends this chain: every node is decided, so the gate
            # reopens, but a fresh generation attached under the denied Run
            # could never be approved — an ancestor's first decision is
            # immutable, so approve-all over the extended chain is a no-op.
            # Clear the head so the next cycle admits a new root generation
            # on its own approval chain (the denial reason stays as the
            # Agent's correction) (Codex review, #2870).
            self._last_run_id = None
        return [node.as_dict() for node in nodes]

    async def approve_all_generations(
        self, *, decider: str, reason: str = ""
    ) -> list[dict[str, Any]]:
        """Approve the whole decided-open stack; the Agent continues (#2870)."""
        stack = await self._generation_stack()
        if stack is None:
            raise KeyError("no Evolution generation stack to approve")
        nodes = await stack.approve_all(self._last_run_id, decider=decider, reason=reason)
        return [node.as_dict() for node in nodes]

    async def generation_stack_snapshot(self) -> list[dict[str, Any]]:
        """The whole stack, oldest generation first, for inspection routes."""
        stack = await self._generation_stack()
        if stack is None:
            return []
        nodes = await stack.nodes(newest_run_id=self._last_run_id)
        return [node.as_dict() for node in nodes]

    async def pending_generation_stack(self) -> list[dict[str, Any]]:
        """The undecided stacked generations Attention surfaces (#2870).

        One stack is one decision: every undecided node rides the same item
        until the human decides, so Approve all / Approve 1, 2 / Deny are
        operations over the stack the item evidences.
        """
        gate_open, gate_reason, _correction = await self._generation_stack_state()
        if gate_open:
            return []
        stack = await self._generation_stack()
        if stack is None:
            return []
        nodes = await stack.nodes(newest_run_id=self._last_run_id)
        return [{**node.as_dict(), "gate_reason": gate_reason} for node in nodes if node.pending]

    async def run_loop(self) -> None:
        await self.restore_or_initialize_domain_state()
        if self._population is None or self._tournament is None:
            return
        self._refresh_execution_availability()
        if not self._execution_available:
            return
        # Charter check before the first tick (#1867 ADR-113026-8c41): an
        # unchartered cadence must not repeatedly attempt the guaranteed-
        # impossible admission the pre-charter contract produced. Stop with an
        # honest reason instead; a valid manual actor stays independently
        # usable via ``execution_available``.
        actor, reason = await self._resolve_cadence_actor()
        if actor is None:
            logger.warning("Evolution cadence not started: %s", reason)
            self._record_cadence_authority(actor, reason)
            return
        self._record_cadence_authority(actor, reason)

        while self._running:
            await asyncio.sleep(300)
            if not self._running:
                break
            self._refresh_execution_availability()
            if not self._execution_available:
                logger.warning("Evolution cadence stopped: %s", self._availability_reason)
                break
            # Re-read the charter every tick: revocation between ticks fails
            # the next tick closed (ADR-113026-8c41 decision-table row 5).
            actor, reason = await self._resolve_cadence_actor()
            if actor is None:
                logger.warning("Evolution cadence stopped: %s", reason)
                self._record_cadence_authority(actor, reason)
                break
            self._record_cadence_authority(actor, reason)
            # Stacked dependent generations (#2870): the human decides the
            # pending stack before the Agent continues. No admission attempt
            # while the decision is outstanding -- the same no-impossible-
            # retries contract as the authority gate -- with the loop still
            # alive so a recorded decision resumes the cadence on a later
            # tick. A denial feeds its reason back as the correction.
            gate_open, gate_reason, correction = await self._generation_stack_state()
            self._generation_correction = correction
            if not gate_open:
                self._generation_gate = gate_reason
                logger.info("Evolution cadence holding: %s", gate_reason)
                continue
            self._generation_gate = None
            try:
                await self._run_one_cycle(
                    actor_principal_id=actor,
                    # A rejection's correction is the next generation's input,
                    # not just a status string (Codex review, #2870).
                    rejection_correction=correction or "",
                )
            except Exception as exc:
                logger.warning("Evolution cycle failed: %s", exc, exc_info=True)
                self._last_cycle_error = _public_failure(exc)

    async def seed_population(self, count: int) -> tuple[int, int]:
        """Fence seeding against cycle planning, traversal, and finalization."""
        from maistro_evolve.diversity import emergency_spawn

        async with self._cycle_lock:
            if self._population is None:
                raise RuntimeError("Evolution population is not initialized")
            existing = self._population.list_all()
            spawned = emergency_spawn(existing, count)
            for genome in spawned:
                self._population.add(genome)
            return len(spawned), len(self._population.list_all())

    async def _run_one_cycle(
        self,
        *,
        actor_principal_id: str | None = None,
        rejection_correction: str = "",
    ) -> str:
        async with self._cycle_lock:
            return await self._run_one_cycle_locked(
                actor_principal_id=actor_principal_id,
                rejection_correction=rejection_correction,
            )

    async def _run_one_cycle_locked(
        self,
        *,
        actor_principal_id: str | None = None,
        rejection_correction: str = "",
    ) -> str:
        from services.evolution_graph import (
            CanonicalExecutionUnavailable,
            canonical_execution_owner,
            run_canonical_evolution_cycle,
        )

        try:
            canonical_execution_owner()
        except CanonicalExecutionUnavailable as exc:
            self._execution_available = False
            self._availability = exc.availability
            logger.warning("Evolution cycle refused: %s", exc, exc_info=True)
            self._availability_reason = _public_failure(exc)
            raise EvolutionUnavailableError(
                self._availability_reason,
                availability=self._availability,
            ) from exc
        restore_failed = getattr(self, "_restore_failed_reason", None)
        if restore_failed:
            # The manual admission boundary for the same latch `/status` and
            # the cadence honor: publication must not run over the fabricated
            # fallback domain (Codex review).
            self._execution_available = False
            self._availability = "unavailable"
            self._availability_reason = restore_failed
            raise EvolutionUnavailableError(restore_failed, availability=self._availability)
        if self._population is None or self._tournament is None:
            # Same answer `/status` gives: unavailable, with the reason, as a
            # 503 rather than a bare 500 from a RuntimeError. Checked before
            # importing maistro_evolve so a failed domain init (broken package
            # import) still becomes EvolutionUnavailableError, not ImportError.
            self._execution_available = False
            self._availability = "unavailable"
            self._availability_reason = self._domain_state_reason()
            raise EvolutionUnavailableError(
                self._availability_reason, availability=self._availability
            )
        self._execution_available = True
        self._availability = "executable"
        self._availability_reason = None

        from services.evolution_graph import resolve_search_mode

        if resolve_search_mode() == "pack":
            return await self._run_pack_cycle_locked(
                actor_principal_id=actor_principal_id,
                rejection_correction=rejection_correction,
            )

        from maistro_evolve.cycle import EvolutionConfig
        from maistro_evolve.harness import EvalHarness

        config = EvolutionConfig(
            self_improve=True,
            self_improve_top_n=3,
        )
        harness = EvalHarness(benchmark_fidelity="proxy")
        record = await run_canonical_evolution_cycle(
            population=self._population,
            tournament=self._tournament,
            config=config,
            harness=harness,
            llm_call=self._build_llm_call(),
            actor_principal_id=actor_principal_id,
            cycle_number=self._cycle_count + 1,
            archive=self._archive,
            domain_store=self._domain_store,
            # Stacked dependent generations (#2870): generation N is a
            # canonical child of generation N-1's Run.
            parent_run_id=self._last_run_id,
            # A rejection's correction is a declared cycle input, not just a
            # status string (Codex review, #2870).
            rejection_correction=rejection_correction,
        )
        self._last_run_id = record.run_id
        self._last_run_status = record.run.status
        if record.run.status is not RunStatus.COMPLETED:
            detail = record.run.error or f"canonical Run ended {record.run.status.value}"
            failure = CanonicalEvolutionRunError(
                run_id=record.run_id,
                status=record.run.status,
                diagnostic=detail,
            )
            self._last_cycle_error = str(failure)
            raise failure

        self._cycle_count += 1
        self._last_cycle_error = None
        pop_size = len(self._population.list_all())
        logger.info(
            "Evolution cycle %d complete as canonical Run %s, population: %d",
            self._cycle_count,
            record.run_id,
            pop_size,
        )
        return record.run_id

    async def _run_pack_cycle_locked(
        self, *, actor_principal_id: str | None, rejection_correction: str = ""
    ) -> str:
        """One evidence-gated pack-search cycle as a canonical Run (#2829).

        Same charter, same governed model call, same durable publication key;
        the NodeRuns are propose/evaluate/promote over pack trials instead of
        evaluate/pair/battle/finalize over genomes.
        """

        from services.evolution_graph import run_canonical_pack_search_cycle

        if self._pack_domain is None:
            self._execution_available = False
            self._availability = "unavailable"
            self._availability_reason = self._domain_state_reason()
            raise EvolutionUnavailableError(
                self._availability_reason, availability=self._availability
            )
        config = self._build_pack_cycle_config(rejection_correction=rejection_correction)
        record = await run_canonical_pack_search_cycle(
            domain=self._pack_domain,
            config=config,
            llm_call=self._build_llm_call(),
            actor_principal_id=actor_principal_id,
            cycle_number=self._cycle_count + 1,
            domain_store=self._domain_store,
            # Stacked dependent generations (#2870): this cycle is a canonical
            # child of the previous generation's Run and consumes its results
            # through the restored evidence-gated domain.
            parent_run_id=self._last_run_id,
        )
        self._last_run_id = record.run_id
        self._last_run_status = record.run.status
        if record.run.status is not RunStatus.COMPLETED:
            detail = record.run.error or f"canonical Run ended {record.run.status.value}"
            failure = CanonicalEvolutionRunError(
                run_id=record.run_id,
                status=record.run.status,
                diagnostic=detail,
            )
            self._last_cycle_error = str(failure)
            raise failure
        self._cycle_count += 1
        self._last_cycle_error = None
        logger.info(
            "Evolution pack-search cycle %d complete as canonical Run %s, trials: %d",
            self._cycle_count,
            record.run_id,
            self._pack_domain.summary()["trials"],
        )
        return record.run_id

    def _build_pack_cycle_config(self, *, rejection_correction: str = "") -> Any:
        """The declared pack-search cycle inputs, env-tunable, derived from the retired domain."""
        import os

        from services.evolution_graph import PackSearchCycleConfig
        from services.pack_search import PromotionTier

        seed_payload, base_ref = self._pack_seed_materialization()
        if not seed_payload:
            raise EvolutionUnavailableError(
                "pack search has no seed materialization: retire a tournament population "
                "first or set EVOLVE_PACK_SEED_GENOME_JSON to a serialized PipelineGenome",
                availability="unavailable",
            )
        tier_raw = (os.environ.get("EVOLVE_PACK_TIER") or "candidate").strip().lower()
        try:
            tier = PromotionTier(tier_raw)
        except ValueError:
            tier = PromotionTier.CANDIDATE
        try:
            trials = int(os.environ.get("EVOLVE_PACK_TRIALS_PER_CYCLE") or "3")
        except ValueError:
            trials = 3
        try:
            reserve = float(os.environ.get("EVOLVE_PACK_PER_TRIAL_RESERVE_USD") or "0")
        except ValueError:
            reserve = 0.0
        benchmarks = [
            item.strip()
            for item in (
                os.environ.get("EVOLVE_PACK_TARGET_BENCHMARKS") or "proxy_ifeval,proxy_bfcl"
            ).split(",")
            if item.strip()
        ]
        telemetry_refs, failure_refs = self._pack_proposal_refs()
        return PackSearchCycleConfig(
            trials_per_cycle=max(1, min(trials, 10)),
            target_benchmarks=benchmarks or ["proxy_ifeval", "proxy_bfcl"],
            tier=tier,
            per_trial_reserve_usd=max(reserve, 0.0),
            telemetry_refs=telemetry_refs,
            failure_refs=failure_refs,
            seed_materialization=seed_payload,
            base_ref=base_ref,
            changes_catalog=self._pack_changes_catalog(seed_payload),
            rejection_correction=rejection_correction,
        )

    def _pack_seed_materialization(self) -> tuple[dict[str, Any], str]:
        """The retired champion's executable payload — the variants' base (#2829)."""
        import json
        import os

        retired = self._pack_domain.retired_population if self._pack_domain else None
        best: tuple[float, dict[str, Any], str] | None = None
        for raw in retired.population if retired else []:
            try:
                payload = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(payload, dict):
                continue
            fitness = payload.get("fitness_score")
            score = float(fitness) if isinstance(fitness, (int, float)) else float("-inf")
            if best is None or score > best[0]:
                best = (score, payload, str(payload.get("id") or ""))
        if best is not None and best[1]:
            return best[1], best[2] or "retired-champion"
        raw_seed = os.environ.get("EVOLVE_PACK_SEED_GENOME_JSON") or ""
        if raw_seed.strip():
            try:
                payload = json.loads(raw_seed)
            except ValueError as exc:
                raise EvolutionUnavailableError(
                    "EVOLVE_PACK_SEED_GENOME_JSON is not a valid serialized genome",
                    availability="unavailable",
                ) from exc
            if isinstance(payload, dict) and payload:
                return payload, str(payload.get("id") or "configured-seed")
        return {}, "seed"

    def _pack_proposal_refs(self) -> tuple[list[str], list[str]]:
        """Deterministic propose inputs: retired eval failures + tournament telemetry.

        The retired genomes' recorded eval scores below the 0.5 gate become
        eval-failure refs (one proposed variant each); the retired tournament
        export becomes the telemetry ref. Sorted, so the same retired domain
        proposes the same trials.
        """
        import json

        retired = self._pack_domain.retired_population if self._pack_domain else None
        telemetry_refs: list[str] = []
        failure_refs: list[str] = []
        if retired is None:
            return telemetry_refs, failure_refs
        if retired.tournament:
            telemetry_refs.append("telemetry:retired_tournament_export")
        scored: list[tuple[str, str, float]] = []
        for raw in retired.population:
            try:
                payload = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(payload, dict):
                continue
            genome_id = str(payload.get("id") or "unknown-genome")
            for benchmark, score in sorted((payload.get("eval_scores") or {}).items()):
                try:
                    value = float(score)
                except (TypeError, ValueError):
                    continue
                if value < 0.5:
                    scored.append((benchmark, genome_id, value))
        scored.sort()
        failure_refs = [
            f"eval_failure:{benchmark}:{genome_id}:score={value:.3f}"
            for benchmark, genome_id, value in scored[:8]
        ]
        return telemetry_refs, failure_refs

    def _pack_changes_catalog(self, seed: dict[str, Any]) -> list[dict[str, Any]]:
        """A small deterministic pack-delta catalog over the seed's entry node.

        Each proposed variant applies the next catalog delta; the catalog is a
        function of the seed materialization, so the same seed proposes the
        same variants.
        """
        nodes = ((seed.get("topology") or {}).get("nodes")) or []
        catalog: list[dict[str, Any]] = []
        if nodes and isinstance(nodes[0], dict):
            node_id = str(nodes[0].get("id") or "")
            temperature = nodes[0].get("temperature")
            if isinstance(temperature, (int, float)):
                catalog.append(
                    {
                        "node_changes": {
                            node_id: {"temperature": round(min(1.0, temperature + 0.2), 3)}
                        }
                    }
                )
                catalog.append(
                    {
                        "node_changes": {
                            node_id: {"temperature": round(max(0.0, temperature - 0.2), 3)}
                        }
                    }
                )
            rounds = nodes[0].get("max_tool_rounds")
            if isinstance(rounds, int) and not isinstance(rounds, bool):
                catalog.append({"node_changes": {node_id: {"max_tool_rounds": rounds + 1}}})
        if not catalog:
            catalog.append({})
        return catalog

    async def record_pack_approval_decision(
        self, *, request_id: str, approved: bool, approver: str
    ) -> Any:
        """Record a human decision on one pending preferred promotion (#2829).

        The decision is published exactly once under the shared domain-store
        key (keyed by the approval request id) before it is applied, so a
        restarted process reconstructs it from the journal like every other
        pack effect.
        """
        from services.evolve_domain_store import EvolveDomainPublication
        from services.pack_search import PACK_EFFECT_APPROVAL, build_approval_decision

        domain = self._pack_domain
        if domain is None:
            raise EvolutionUnavailableError(
                "pack search domain is not initialized",
                availability="unavailable",
            )
        request = domain.approval_request(request_id)
        if request is None:
            raise KeyError(f"unknown approval request {request_id!r}")
        decided = build_approval_decision(
            request,
            approved=approved,
            approver=approver,
            decided_at=domain._clock(),
        )
        payload = {"decision": decided.model_dump()}
        store = self._domain_store
        if store is not None:
            workspace = self.workspace_id
            inserted = await store.record_pack_publication(
                workspace,
                PACK_EFFECT_APPROVAL,
                EvolveDomainPublication(
                    effect_kind=PACK_EFFECT_APPROVAL,
                    node_run_id=request_id,
                    benchmark="",
                    attempt_id="",
                    run_id="",
                    payload=payload,
                ),
            )
            if not inserted:
                winner = await store.find_pack_publication(
                    workspace, PACK_EFFECT_APPROVAL, request_id, ""
                )
                if winner is not None:
                    domain.apply_publication(PACK_EFFECT_APPROVAL, winner.payload)
                    raise ValueError(
                        f"approval request {request_id!r} was already decided in another "
                        "process; that decision is final"
                    )
        domain.apply_publication(PACK_EFFECT_APPROVAL, payload)
        return decided

    def pending_pack_approvals(self) -> list[Any]:
        """The pending preferred-promotion approvals Attention projects (#2829)."""
        domain = self._pack_domain
        if domain is None:
            return []
        return domain.pending_approvals()

    def build_llm_call(self) -> _GovernedModelCall:
        """Public accessor so a restart-recovery resolver can reconstruct the
        same llm_call this service would have built for a live cycle (#1064).
        """
        return self._build_llm_call()

    def _governed_llm_seam(self) -> tuple[Any, Any] | None:
        """Use the existing engine model egress and its Container-owned Bindings."""
        try:
            from services.engine import get_engine

            engine = get_engine()
        except RuntimeError:
            return None
        port = getattr(engine, "agent_port", None) or getattr(engine, "_agent_port", None)
        egress = getattr(port, "governed_egress", None)
        container = getattr(port, "container", None)
        if egress is None or getattr(container, "capability_effects", None) is None:
            return None
        return egress, container

    def _build_llm_call(self) -> _GovernedModelCall:
        seam = self._governed_llm_seam()
        if seam is None:
            raise EvolutionUnavailableError(
                "Evolve requires the canonical model egress; raw model fallback is disabled",
                availability="unavailable",
            )
        egress, container = seam
        return _GovernedModelCall(
            egress=egress,
            bindings=container.capability_effects.bindings,
            declarations=tuple(container.config.model_bindings),
            workspace_id=str(container.config.workspace_id),
            default_model=_default_chat_model(),
        )

    def status(self) -> dict[str, Any]:
        self._refresh_execution_availability()
        get_stats = getattr(self._tournament, "get_stats", None)
        tournament_stats = get_stats() if callable(get_stats) else {}
        return {
            # `running` is deliberately executable availability, not merely the
            # lifetime of this projection service.
            "running": self._running and self._execution_available,
            "execution_available": self._execution_available,
            "availability": self._availability,
            "availability_reason": self._availability_reason,
            "domain_state_only": not self._execution_available,
            "cycle_count": self._cycle_count,
            "population_size": len(self._population.list_all()) if self._population else 0,
            "archive_size": len(self._archive) if self._archive is not None else 0,
            "last_error": self._last_cycle_error,
            "last_run_id": self._last_run_id,
            "last_run_status": self._last_run_status.value if self._last_run_status else None,
            "tournament": tournament_stats,
            # Honest restart observability (#1064): what durable backend backs
            # the domain (``None`` = process-local only) and, after a
            # restart, exactly which snapshot was restored. A rebuilt
            # population is never presented as a fresh one. getattr, not the
            # attribute: service doubles (and instances built before this
            # change) carry neither field, which reports honestly as
            # process-local/no restore.
            "domain_store_backend": (
                getattr(self._domain_store, "backend", None)
                if getattr(self, "_domain_store", None)
                else None
            ),
            "domain_restore": getattr(self, "_domain_restore", None),
            "restore_failed": getattr(self, "_restore_failed_reason", None),
            # Cadence authority is its own answer, separate from
            # ``execution_available``: manual readiness must not absorb a
            # missing Workshop Agent delegation and vice versa (#1867
            # deliverable 3, #2870 decision table).
            "cadence_authorized": getattr(self, "_cadence_authorized", False),
            # Stable decision-table token (#2870): ``agent-authorized`` only
            # while the Workshop Agent's delegated authority exists for this
            # Workspace; otherwise ``no agent authority`` -- never an
            # executable cadence claim while every tick would be refused.
            "cadence_authority": getattr(self, "_cadence_authority", _CADENCE_UNAUTHORIZED_TOKEN),
            "cadence_authority_reason": getattr(
                self, "_cadence_authority_reason", _CADENCE_AUTHORITY_UNRESOLVED
            ),
            "cadence_principal": getattr(self, "_cadence_principal", None),
            # Stacked dependent generations (#2870): why the cadence is
            # holding (a pending stack decision -- ``None`` when it is not),
            # and the rejection correction the Agent's next cycle carries.
            "generation_gate": getattr(self, "_generation_gate", None),
            "generation_correction": getattr(self, "_generation_correction", None),
            # Which search this deployment runs (#2829): the quarantined
            # tournament (default, retirement date in services.pack_search /
            # ADR-088) or the evidence-gated pack search. The pack summary is
            # present only when a pack domain is initialized, so tournament
            # deployments report no pack state at all.
            "search_mode": self.search_mode,
            "pack_search": (
                self._pack_domain.summary() if getattr(self, "_pack_domain", None) else None
            ),
        }
