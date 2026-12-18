"""EngineService — singleton that wires maistro-core into hive-conductor.

Exposes two surfaces:
  chat   — route_request() delegates to MaistroCoreBridge
  tasks  — submit_task() / get_task() / list_tasks() / iter_task_events() via
           a TaskBackend (ADR-096 / SPEC-226): MaistroServerTaskBackend calls
           maistro-server's /tasks API in production; LocalTaskBackend wraps
           an in-process TaskQueue/runner, demo mode only.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING, Any, Literal

from adapters.task_backend import TaskRecord
from protocols.agent import AgentPort

logger = logging.getLogger("hive.engine")

#: The Workspace name both this app and maistro-core default to. Only a
#: deployment that changed it needs the warning below.
DEFAULT_WORKSPACE_ID = "default"

#: How long shutdown waits for deferred post-turn work (outcome and learning
#: writes an agent turn leaves behind after returning its response) before it
#: cancels the remainder. Bounded so a wedged provider cannot hold exit open.
_POST_TURN_DRAIN_TIMEOUT_S = 10.0

if TYPE_CHECKING:
    from config import Settings

__all__ = [
    "EngineService",
    "EngineState",
    "TaskRecord",
    "engine_health",
    "get_engine",
    "process_warden",
    "start_engine",
    "stop_engine",
]

#: Lifecycle states the engine moves through (#1181). /health must be able to
#: tell a successfully stopped engine apart from a boot that failed halfway,
#: and both apart from one that is serving — possibly with a degraded
#: optional component.
EngineState = Literal["not_started", "starting", "ready", "degraded", "startup_failed", "stopped"]

#: Satisfies ``create_container`` when Hive embeds maistro-core locally with a
#: durable database but no maistro-server router credential (homelab compose
# without remote task dispatch). Never sent to maistro-server; remote tasks
# still require ``settings.maistro_router_api_key``.
_EMBEDDED_LOCAL_ROUTER_KEY = "embedded-local-bridge"


def _database_configured_for_embedded_container() -> bool:
    from maistro.config.database import resolve_database_url

    url = resolve_database_url()
    return bool(url) and not url.startswith("memory://")


def _embedded_bridge_requested(settings: Settings) -> bool:
    """Whether this process should compose the in-process maistro Container."""
    return bool(settings.maistro_router_api_key) or _database_configured_for_embedded_container()


def _settings_for_embedded_bridge(settings: Settings) -> Settings:
    """Settings passed to ``MaistroCoreBridge.start`` — includes a local-only
    router key when the durable database is configured but no remote key is."""
    if settings.maistro_router_api_key or not _database_configured_for_embedded_container():
        return settings
    return settings.model_copy(update={"maistro_router_api_key": _EMBEDDED_LOCAL_ROUTER_KEY})


#: Health/JSON surfaces carry the exception *kind* only — never its message
#: and never a traceback (#1181). Startup dependency errors (DSNs, tokens,
#: connection strings) used to be redacted and truncated into /health; CodeQL
#: py/stack-trace-exposure still treats any exception-message flow into the
#: unauthenticated probe as exposure, so the public cause is type-qualified
#: fixed text and the real detail stays in the server log.
def _sanitize_cause(exc: BaseException) -> str:
    """The failure kind /health may show: exception type, never its message."""
    return f"{type(exc).__name__}: startup failed; see server logs"


async def _unwind_agent_port(bridge: Any) -> None:
    """Unwind a configured bridge after a failed boot (#1181).

    `MaistroCoreBridge.start` has no stop half, but it leaves two things
    behind. First the module-global runtime source in
    services.agent_materialization — forgotten first, so nothing can resolve
    against a container that is being torn down. Then the bridge's Container
    itself: its `aclose()` releases exactly what that container took — the
    PostgreSQL pool lease (`holds_pg_pool`) and the SQLite connections it
    opened — and is idempotent. Clearing `_agent_port` alone would only drop
    the last reference: each retryable failed boot would take a fresh pool
    lease until the database runs out of slots, and an aiosqlite worker (a
    non-daemon thread) left holding queued work could block process exit.
    """
    from services.agent_materialization import reset_runtime_source

    reset_runtime_source()
    container = getattr(bridge, "container", None)
    if container is not None:
        await container.aclose()


class EngineService:
    def __init__(self) -> None:
        # The port, not a concrete adapter: the engine's job is to hold the
        # seam (ADR-037's provider-agnostic telemetry/agent boundary), and
        # every consumer below routes through `route()` rather than the
        # bridge's own surface. `_bind_agent_port` is the one assignment
        # point, so the conformance of both implementations is checked where
        # they are chosen, not assumed where they are used (#63).
        self._agent_port: AgentPort | None = None
        self._backend: Any = None
        self._configured = False
        self._capabilities: Any = None
        # The stub-path task-acceptance gate (#2315), memoized for the same
        # reason `capabilities` is: this object is the one handed to the queue,
        # so a fresh instance per access would mean a denial recorded on one
        # access is invisible to the next.
        self._task_policy: Any = None
        # Lifecycle state machine (#1181): `start()` runs the whole boot
        # sequence under one failure/cleanup contract, and `state`/`health()`
        # are the only externally visible account of where it got to.
        self._state: EngineState = "not_started"
        self._startup_error: str | None = None
        self._degradations: list[str] = []

    @property
    def is_configured(self) -> bool:
        return self._configured

    @property
    def state(self) -> EngineState:
        """The lifecycle state (#1181) — see `health()`."""
        return self._state

    def health(self) -> dict[str, Any]:
        """Lifecycle health snapshot (#1181).

        `state` distinguishes what /health must tell apart: `starting` (boot
        in flight), `ready` (all required steps succeeded), `degraded`
        (serving, but a documented optional component failed),
        `startup_failed` (a required step failed and startup was rolled
        back), and `stopped`. `cause` is the exception kind only (never its
        message); `degradations` lists optional-component failures this start
        absorbed, each as ``component: <Type>: startup failed; see server logs``.
        """
        return {
            "state": self._state,
            "cause": self._startup_error,
            "degradations": list(self._degradations),
            "agent_port": type(self._agent_port).__name__ if self._agent_port is not None else None,
            "task_backend": type(self._backend).__name__ if self._backend is not None else None,
            "bridge_configured": self._configured,
            # Stub/read-only surfaces may remain usable without execution authority.
            "graph_execution_available": (
                self.run_store is not None and self.graph_run_store is not None
            ),
        }

    def _record_degradation(self, component: str, exc: BaseException) -> None:
        """Absorb one optional-component failure as a health-visible degradation."""
        self._degradations.append(f"{component}: {_sanitize_cause(exc)}")

    @property
    def agent_port(self) -> AgentPort | None:
        """The bound AgentPort, for boot seams that need the runtime itself
        (the roster materializer reads the bridge's container off it)."""
        return self._agent_port

    @property
    def capabilities(self) -> Any:
        """The CapabilityRegistry backing the API. Sourced from the core Container
        when configured, else a standalone canonical registry (stub/dev mode)."""
        if self._capabilities is None:
            from maistro.capabilities.bootstrap import default_capability_registry

            self._capabilities = default_capability_registry()
        return self._capabilities

    @property
    def episodic_store(self) -> Any:
        """The core Container's EpisodicStore, or None in stub/unconfigured mode.

        The memory-decay driver (SPEC-080126-9e42) sweeps this. None is a real
        answer, not an error: without the bridge there is no episodic memory in
        this process, so there is nothing to decay — and the driver says so.
        """
        container = getattr(self._agent_port, "container", None)
        return getattr(container, "episodic_store", None)

    @property
    def task_admitter(self) -> Any:
        """The core Container's seam onto the canonical Run spine, or None.

        None is a real answer, like `episodic_store` above: without the bridge
        there is no Run store in this process, and a task queue told to admit
        against nothing would fail every submission.
        """
        container = getattr(self._agent_port, "container", None)
        return getattr(container, "task_admitter", None)

    @property
    def task_idempotency(self) -> Any:
        """The claim store paired with the canonical Run spine, or None.

        Demo mode uses the same admission claim tier as maistro-server. Without
        this bridge there is no durable Run to reconcile, so there is no claim
        store to pass to the local queue.
        """
        container = getattr(self._agent_port, "container", None)
        return getattr(container, "task_idempotency", None)

    @property
    def task_acceptance_policy(self) -> Any:
        """The task-acceptance policy the demo queue submits under (#2315).

        With the bridge this is the core Container's own instance — the same
        object maistro-server's queue consults and the same one an operator
        mutates via ``deny_agent``. Without a container (stub port, no
        bridge) the backend still submits through a gate: one local
        ``InMemoryTaskAcceptancePolicy`` held on the engine, so a denial made
        through this property is the denial the queue applies on the next
        submission rather than a write to an object that is thrown away. Every
        demo submission therefore crosses an acceptance policy, so no
        backend shape quietly bypasses the admission gate maistro-server
        enforces.
        """
        container = getattr(self._agent_port, "container", None)
        policy = getattr(container, "task_acceptance_policy", None)
        if policy is not None:
            return policy
        if self._task_policy is None:
            from maistro.config.settings import get_settings
            from maistro.security.task_policy import (
                InMemoryTaskAcceptancePolicy,
                apply_configured_denials,
            )

            policy = InMemoryTaskAcceptancePolicy()
            # Same configuration surface the core Container installs, so a
            # deployment that denies a pair denies it in every backend shape
            # (#2315) — the local gate is not a permanently-empty stand-in.
            apply_configured_denials(policy, get_settings().task_policy_denied_pairs)
            self._task_policy = policy
        return self._task_policy

    @property
    def run_store(self) -> Any:
        """The core Container's canonical Run store, or None.

        None for the same reason as `task_admitter`: without the bridge there
        is no Run store in this process, and the task runner then executes
        without recording a NodeRun rather than inventing one (#143).
        """
        container = getattr(self._agent_port, "container", None)
        return getattr(container, "run_store", None)

    @property
    def project_scope_store(self) -> Any:
        """The canonical Workspace/Project scope store, or None in degraded mode."""
        container = getattr(self._agent_port, "container", None)
        return getattr(container, "project_scope_store", None)

    @property
    def run_reader(self) -> Any:
        """The core Container's Workspace-scoped Run reader, or None (#1152).

        `create_container` builds it over the Container's own `run_store`, so
        it is None when there is no Container, as `run_store` is.
        """
        container = getattr(self._agent_port, "container", None)
        return getattr(container, "run_reader", None)

    @property
    def goal_reader(self) -> Any:
        """The core Container's Workspace-scoped Goal reader, or None (#1572).

        Goal inspection uses this principal-carrying seam rather than reading
        the raw Goal store, just as Run inspection uses ``run_reader``.  It is
        absent only when this process has no embedded core Container.
        """
        container = getattr(self._agent_port, "container", None)
        return getattr(container, "goal_reader", None)

    @property
    def graph_run_store(self) -> Any:
        """The core Container's durable graph-continuation store, or None.

        The DurableRunStore the canonical graph executor checkpoints into —
        Run + GraphExecutionState + NodeRuns + Attempts. None without the
        bridge, like `run_store`: inspection then answers from the projection
        alone rather than inventing graph state it cannot read (#775).
        """
        container = getattr(self._agent_port, "container", None)
        return getattr(container, "graph_run_store", None)

    @property
    def schedule_store(self) -> Any:
        """The core Container's canonical Schedule store, or None.

        None for the same reason as `run_store`. Without it the scheduler keeps
        its cursor on the in-memory `/v1/schedules` row, which is where it lived
        before #231 — lost on restart, and private to one replica.
        """
        container = getattr(self._agent_port, "container", None)
        return getattr(container, "schedule_store", None)

    @property
    def schedule_admitter(self) -> Any:
        """The core Container's schedule admission seam, or None.

        None for the same reason as `schedule_store`: without the bridge there
        is no canonical spine in this process, so registered Graph execution
        refuses rather than creating process-local work (#1113). With the
        bridge, this is what makes a firing
        and its Run one act instead of two (#231).
        """
        container = getattr(getattr(self, "_agent_port", None), "container", None)
        return getattr(container, "schedule_admitter", None)

    @property
    def outcome_store(self) -> Any:
        """The core Container's durable outcome store, or None.

        None for the same reason as `run_store`: without the bridge there is no
        durable store in this process, and `feedback_service` then keeps the
        Hive-local in-memory one rather than writing thumbs nowhere.
        """
        container = getattr(self._agent_port, "container", None)
        return getattr(container, "outcome_store", None)

    def _wire_outcome_store(self) -> None:
        """Point feedback writes at the container's durable store.

        `set_outcome_store` has existed since the feedback route landed and had
        no production caller, so every thumb a user gave went into a capped
        in-process list and was lost on restart. This is the call the setter's
        own docstring already described (#696).

        Without a container this installs a *fresh* Hive-local store rather
        than leaving whatever was bound before. Returning early would be a bug
        on the second start in one process -- an engine restart, or a
        configuration retry that falls back to the stub -- because the module
        global would still point at the previous container's store, and
        feedback would keep being written to a database this engine no longer
        owns, or to a closed connection. `start()` decides the store for the
        engine it is starting; it does not inherit one.
        """
        from maistro.memory.exposure import MemoryExposureMode
        from maistro.memory.outcomes import InMemoryOutcomeStore
        from services import feedback_service

        store = self.outcome_store or InMemoryOutcomeStore(
            exposure_mode=MemoryExposureMode.AGENT_MANAGED
        )
        feedback_service.set_outcome_store(store)
        logger.info("feedback_outcome_store_bound store=%s", type(store).__name__)

    async def _reset_outcome_store_binding(self) -> None:
        """Unwind step for `_wire_outcome_store` (#1181).

        The restart hazard its docstring describes applies to a failed boot
        too: if a later step fails, feedback must not keep pointing at the
        previous engine's store. Rebind the fresh Hive-local one so the
        post-failure process is deterministic.
        """
        from maistro.memory.outcomes import InMemoryOutcomeStore
        from services import feedback_service

        feedback_service.set_outcome_store(InMemoryOutcomeStore())

    async def start(self, settings: Settings) -> None:
        """Run the whole boot sequence under one explicit failure/cleanup
        contract (#1181).

        Every step below is required, except the two documented optional
        degradations: a configured bridge that cannot start falls back to the
        stub port, and capability wiring that cannot apply falls back to
        baselines/SAFE_NOOP — both now recorded as health-visible
        degradations. A required step that raises — or is cancelled while
        awaiting — unwinds the steps that did start, in reverse order, marks
        this instance `startup_failed` with a sanitized cause, clears its
        component handles, and re-raises — so `start_engine` never publishes a
        partially-initialized singleton. A failed start is retryable: the next
        `start()` resets this state and re-runs the sequence from the top once
        the dependency is restored.
        There is no path where a failed boot leaves a live-looking engine
        behind.
        """
        from adapters.maistro_core import MaistroCoreBridge, StubAgentPort

        self._state = "starting"
        self._startup_error = None
        self._degradations = []
        #: Steps that started successfully, in order. The failure path stops
        #: them in reverse — one cleanup contract for the whole sequence.
        unwind: list[tuple[str, Callable[[], Awaitable[None]]]] = []
        try:
            # Required: the agent seam. A configured bridge that fails takes
            # the documented stub path — an optional degradation, not a boot
            # failure. The module logger, not a function-local `import
            # logging`: that import bound `logging` as a local for the whole
            # function, so the later handler's `logging.getLogger(...)` raised
            # UnboundLocalError whenever this branch was not taken — turning
            # any failure below into a different, wrong error.
            if _embedded_bridge_requested(settings):
                bridge = MaistroCoreBridge()
                try:
                    await bridge.start(_settings_for_embedded_bridge(settings))
                    self._bind_agent_port(bridge)
                    self._configured = True
                    # If a later step fails, the unwind must forget the
                    # module-global runtime source the bridge registered in
                    # services.agent_materialization — no seam may keep
                    # pointing at a container this engine no longer owns —
                    # and aclose the container itself, releasing the pool
                    # lease / SQLite connections it took.
                    unwind.append(("agent_port", partial(_unwind_agent_port, bridge)))
                except asyncio.CancelledError:
                    # A cancelled bridge.start may still have registered the
                    # runtime source / opened the container; unwind it here
                    # (it was never appended to `unwind`), then re-raise so
                    # the outer rollback contract runs unchanged.
                    with contextlib.suppress(Exception):
                        await _unwind_agent_port(bridge)
                    raise
                except Exception as exc:
                    logger.warning("maistro-core bridge failed (%s) — falling back to stub", exc)
                    self._bind_agent_port(StubAgentPort())
                    self._record_degradation("agent_port", exc)
            else:
                self._bind_agent_port(StubAgentPort())

            # Required to source the registry; its wiring half is the second
            # documented optional degradation (baselines/SAFE_NOOP).
            # Awaited: boot registration writes a Binding, and on a durable
            # store that is I/O (#1133). Called without `await` the coroutine
            # is created and dropped, so nothing is wired and nothing raises.
            await self._wire_capabilities(settings)

            # Required: the feedback outcome store.
            self._wire_outcome_store()
            unwind.append(("outcome_store", self._reset_outcome_store_binding))

            # A fresh metrics buffer per engine start. `set_store` had no
            # production caller -- the wired-but-unread shape #236 gates -- and
            # a buffer carried across a restart would mix the previous
            # process's observations into this one's window (#698).
            from services.node_metrics_store import reset_store

            await asyncio.to_thread(reset_store)

            # Required: recovery. Recovery is a system reconciliation cadence,
            # not a user schedule. Start it only after the core bridge has
            # established the canonical Run and Graph-continuation stores so
            # another replica can recover a process that died between Run
            # admission and checkpoint 1 (#835/#837).
            from services.canonical_recovery import (
                start_canonical_recovery,
                stop_canonical_recovery,
            )
            from services.dag_recovery import start_dag_recovery, stop_dag_recovery

            start_dag_recovery()
            unwind.append(("dag_recovery", stop_dag_recovery))
            # The Container's own recovery ticks (lease reclaim, stranded chat
            # admissions, elapsed-pause resume) are operator-scheduled
            # (ADR-019); this process is their operator (#62).
            start_canonical_recovery()
            unwind.append(("canonical_recovery", stop_canonical_recovery))

            # Canonical Evolve Run recovery (#1064) is bracketed by the Evolve
            # service's own lifecycle (`services.evolution.start_evolution`/
            # `stop_evolution`), not the engine's: `services.evolution_graph`'s
            # recovery resolver requires the Evolve singleton to exist, and this
            # engine start runs before `start_evolution()` does in application
            # startup. Starting the cadence here raced that ordering -- a due
            # RUNNING Run inspected in the gap terminalized FAILED for no reason
            # but startup sequencing. See `services.evolution.start_evolution`.

            # Required (#1181): the task backend. This was a guarded block
            # that downgraded to "mission dispatch disabled" on failure,
            # leaving a running engine whose every submission path fails only
            # at call time; it now follows the same contract as every other
            # required step — failure rolls the boot back.
            await self._start_task_backend(settings)
            unwind.append(("task_backend", self._stop_backend))
        except BaseException as exc:
            # Rollback must cover cancellation (#1181 review): CancelledError
            # derives from BaseException on every supported Python, so an
            # `except Exception` guard alone would let a cancelled lifespan
            # task skip the unwind — leaving the recovery cadences running,
            # the component handles set, and the instance reading `starting`.
            # Every abnormal exit rolls back, then re-raises unchanged so the
            # caller still observes the original exception.
            self._startup_error = _sanitize_cause(exc)
            self._state = "startup_failed"
            for name, stop_step in reversed(unwind):
                try:
                    await stop_step()
                except asyncio.CancelledError:
                    # A second cancellation during teardown must not abort
                    # the remaining unwind steps; the original exception is
                    # re-raised below either way.
                    logger.warning("engine_start_unwind_cancelled component=%s", name)
                except Exception:
                    logger.exception("engine_start_unwind_failed component=%s", name)
            self._backend = None
            self._agent_port = None
            self._capabilities = None
            self._configured = False
            logger.error("engine_start_failed cause=%s", self._startup_error)
            raise
        self._state = "degraded" if self._degradations else "ready"
        logger.info("engine_started state=%s", self._state)

    async def _start_task_backend(self, settings: Settings) -> None:
        """Start the task backend — a required startup step (#1181)."""
        if settings.hive_mode == "demo":
            from adapters.task_backend import LocalTaskBackend

            from maistro.agents.conductor import run_task

            # Demo mode retains the local backend, but not a product-specific
            # executor switch. Workspace Persona identity is resolved before
            # submission through the generic materialized roster; execution
            # has one authority regardless of legacy POC environment values.
            #
            # #718: that one authority is the bridge's canonical model-chat
            # egress, not a bare `run_task`. Handing the raw function here
            # left every demo task completion off the Invocation/quota
            # ledger while per-provider rows presented as complete — the
            # same defect the maistro-server `/tasks` worker had before it
            # supplied its egress. `None` (stub port, no bridge) keeps the
            # raw call: that process has no canonical authority to cross.
            bridge_egress = getattr(self._agent_port, "governed_egress", None)
            bridge_workspace = settings.hive_default_workspace_id

            async def governed_executor(task: Any) -> Any:
                return await run_task(
                    task,
                    governed_egress=bridge_egress,
                    workspace_id=bridge_workspace,
                )

            backend = LocalTaskBackend(
                executor=governed_executor,
                admitter=self.task_admitter,
                run_store=self.run_store,
                idempotency_store=self.task_idempotency,
                # #2315: demo mode enforces the same task-acceptance policy
                # maistro-server wires on its own queue — one admission gate
                # for every backend shape. With the bridge the policy is the
                # Container's own instance, so a (user, agent) pair an operator
                # denied via ``deny_agent`` is refused here too; without one
                # the property supplies a local policy of the same shape.
                acceptance_policy=self.task_acceptance_policy,
            )
            try:
                await backend.start()
            except BaseException:
                # A cancelled start may also have half-started the runner, so
                # this rollback must cover BaseException (CancelledError),
                # not just Exception; the backend's own stop is
                # exception-suppressed. Either way, re-raise unchanged — the
                # failure/cleanup contract is applied by `start()`.
                with contextlib.suppress(Exception):
                    await backend.stop()
                raise
            self._backend = backend
            logger.info("LocalTaskBackend (demo) using canonical conductor executor")
        else:
            from adapters.task_backend import MaistroServerTaskBackend

            configured_delegation_key = getattr(settings, "maistro_delegation_key", None)
            delegation_key = (
                configured_delegation_key.get_secret_value()
                if configured_delegation_key is not None
                else None
            )
            self._backend = MaistroServerTaskBackend(
                base_url=settings.maistro_base_url,
                api_key=settings.maistro_router_api_key,
                delegation_key=delegation_key,
                service_principal=getattr(settings, "maistro_service_principal", "conductor"),
            )
            if settings.hive_default_workspace_id != DEFAULT_WORKSPACE_ID:
                # This deployment's tasks are admitted by a separate
                # maistro-server, which reads its own WORKSPACE_ID. A Hive
                # that customized its default without an identical remote
                # setting silently files every unscoped submission outside
                # the Workspace it thinks it configured -- said out loud,
                # because the symptom is a correct-looking Run in the wrong
                # Project rather than an error.
                logger.warning(
                    "hive_default_workspace_id=%s is not applied to the remote task "
                    "server; set the same WORKSPACE_ID there or unscoped submissions "
                    "will land in its own default",
                    settings.hive_default_workspace_id,
                )
            logger.info(
                "MaistroServerTaskBackend wired — production tasks via %s",
                settings.maistro_base_url,
            )

    async def _stop_backend(self) -> None:
        if self._backend is not None:
            with contextlib.suppress(Exception):
                await self._backend.stop()

    def _bind_agent_port(self, port: AgentPort) -> None:
        """Assign the one agent seam, checking the port contract as chosen.

        `AgentPort` is runtime-checkable, so the structural claim both
        adapters make is verified at the composition point instead of
        failing later at the first call with a different AttributeError for
        each implementation (#63).
        """
        if not isinstance(port, AgentPort):
            raise TypeError(
                f"{type(port).__name__} does not satisfy AgentPort; "
                "the engine cannot route chat through it"
            )
        self._agent_port = port

    async def _wire_capabilities(self, settings: Settings) -> None:
        """Source the registry (Container when configured, else canonical) and
        register host-health providers + apply activation. Never crashes startup.

        Awaited rather than called: boot registration writes a Binding, and on
        a durable store that is I/O (#1133).
        """
        container = getattr(self._agent_port, "container", None)
        if container is not None and getattr(container, "capabilities", None) is not None:
            self._capabilities = container.capabilities
        else:
            from maistro.capabilities.bootstrap import default_capability_registry

            self._capabilities = default_capability_registry()

        try:
            from services import settings_store
            from services.capabilities_wiring import wire_capabilities
            from services.foundation import get_foundation

            try:
                vault = get_foundation().vault
            except Exception:
                vault = None

            settings_model = await asyncio.to_thread(settings_store.current)
            await wire_capabilities(
                self._capabilities,
                settings_model=settings_model,
                config=settings,
                vault=vault,
                effect_context=getattr(container, "capability_effects", None),
            )
        except Exception as exc:
            logger.warning("capability wiring failed (%s) — slots use baselines/SAFE_NOOP", exc)
            self._record_degradation("capabilities", exc)

    async def stop(self) -> None:
        from maistro.agents.base import drain_background_tasks
        from services.canonical_recovery import stop_canonical_recovery
        from services.dag_recovery import stop_dag_recovery

        await stop_dag_recovery()
        await stop_canonical_recovery()
        # Evolve recovery cadence stop moved to `services.evolution.stop_evolution`
        # (#1064) -- see the matching note in `start()`.
        await self._stop_backend()
        # Chat turns defer their outcome and learning writes past the response;
        # let them land before the stores they write through are dropped.
        await drain_background_tasks(timeout=_POST_TURN_DRAIN_TIMEOUT_S)
        if self._state in ("ready", "degraded", "startup_failed", "starting"):
            # Truthful terminal state (#1181): a stopped engine reads as
            # stopped, never as whatever it was while (or before) serving.
            # A never-attempted engine stays `not_started`.
            self._state = "stopped"

    async def route_request(
        self,
        messages: list[dict[str, Any]],
        *,
        auth: Any = None,
        session_id: str | None = None,
        intent_hint: str = "",
    ) -> dict[str, Any]:
        return await self._agent_port.route(
            messages,
            auth=auth,
            session_id=session_id,
            intent_hint=intent_hint,
        )

    async def submit_task(
        self,
        name: str,
        description: str,
        *,
        user_id: str = "",
        workspace_id: str | None = None,
        task_type: str | None = None,
        agent_id: str | None = None,
        capability: str | None = None,
        program_context: dict | None = None,
    ) -> TaskRecord:
        """Submit one task, optionally under a named Hive Workspace (#158).

        `workspace_id` must already be authorized by the route that accepted the
        request — this service does not know Hive's membership model and does
        not check it. None means the deployment's default Workspace, which is
        what every caller that names no Workspace still gets.
        """
        if self._backend is None:
            raise RuntimeError("TaskQueue not available")
        from maistro.agents.pm_capabilities import (
            AUTONOMOUS_CAPABILITIES,
            GATED_CAPABILITIES,
            is_gated,
            normalize_capability,
        )
        from maistro.tasks.models import TaskCreate

        cap = normalize_capability(capability or "")
        pctx_probe = program_context if isinstance(program_context, dict) else {}
        if is_gated(cap) and not pctx_probe.get("confirmed"):
            raise ValueError(
                f"Capability {cap!r} must use the work-item draft flow (POST /v1/work-items/suggest → confirm)"
            )
        if cap in AUTONOMOUS_CAPABILITIES or cap in GATED_CAPABILITIES:
            raise ValueError(
                f"PM capability execution {cap!r} through the generic task queue is retired; "
                "keep it as a Workspace Persona proposal until canonical Graph execution owns it"
            )

        pctx = program_context
        if pctx is None and user_id:
            try:
                from maistro.agents.program_context import context_for_task
                from services import program_store as prog

                pctx = context_for_task(prog.get_context(user_id))
            except Exception:
                pctx = None

        rec = await self._backend.submit(
            TaskCreate(
                description=description or name,
                task_type=task_type,
                agent_id=agent_id,
                capability=capability,
                program_context=pctx,
            ),
            user_id=user_id,
            workspace_id=workspace_id,
        )
        logger.info(
            "task_submitted id=%s user=%s workspace=%s agent=%s capability=%s type=%s",
            rec.id,
            user_id or "-",
            workspace_id or "-",
            agent_id or "-",
            capability or "-",
            task_type or "-",
        )
        return rec

    def get_task(self, task_id: str, *, user_id: str | None = None) -> TaskRecord | None:
        if self._backend is None:
            return None
        return self._backend.get(task_id, user_id=user_id)

    def list_tasks(self, *, user_id: str | None = None) -> list[TaskRecord]:
        if self._backend is None:
            return []
        return self._backend.list_tasks(user_id=user_id)

    def delete_task(self, task_id: str, *, user_id: str | None = None) -> bool:
        """Remove a terminal local receipt; production cancellation is async."""
        if self._backend is None:
            return False
        remove = getattr(self._backend, "remove", None)
        if remove is None:
            return False
        if user_id is not None and self._backend.get(task_id, user_id=user_id) is None:
            return False
        return bool(remove(task_id))

    async def cancel_task(self, task_id: str, *, user_id: str | None = None) -> bool:
        """Cancel through the one backend, preserving its ownership check.

        The probe is `get_async`, not the sync `get`: this coroutine runs on
        the event loop (async `DELETE /v1/missions/{id}`), and the production
        backend's sync probe is a 30s-timeout httpx GET that would pin every
        coroutine in the worker behind one slow maistro-server response —
        the same blocking boundary #1180 moved out of the stream.
        """
        if self._backend is None or await self._backend.get_async(task_id, user_id=user_id) is None:
            return False
        return await self._backend.cancel(task_id, user_id=user_id)

    @property
    def supports_clear(self) -> bool:
        """Whether this deployment's backend can bulk-clear tasks.

        `MaistroServerTaskBackend` cannot: it has no `remove_where`, so
        `clear_tasks` returns 0 and a caller is told a clear succeeded that
        removed nothing. A UI that can read this can decline to offer the
        control instead of reporting "cleared 0" as a success.
        """
        return self._backend is not None and hasattr(self._backend, "remove_where")

    def clear_tasks(self, *, status: str | None = None) -> int:
        if self._backend is None:
            return 0
        remove_where = getattr(self._backend, "remove_where", None)
        if remove_where is None:
            return 0
        from maistro.tasks.models import TaskStatus

        filter_status: TaskStatus | None = None
        if status == "failed":
            filter_status = TaskStatus.FAILED
        elif status == "completed":
            filter_status = TaskStatus.COMPLETED
        return remove_where(status=filter_status)

    async def iter_task_events(
        self, task_id: str, *, user_id: str | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        if self._backend is None:
            return
        # When scoped to a user, stream only that user's own task. A None from
        # get_async() means "not yours / not found" — yield nothing rather than
        # leaking another principal's in-flight events. LocalTaskBackend scopes
        # by owner (empty-owner tasks fail closed); MaistroServerTaskBackend
        # cannot yet forward the user principal, so it only checks existence
        # (#1057).
        if user_id is not None and await self._backend.get_async(task_id, user_id=user_id) is None:
            return
        if user_id is None:
            events = self._backend.iter_events(task_id)
        else:
            events = self._backend.iter_events(task_id, user_id=user_id)
        async for event in events:
            yield event


_singleton: EngineService | None = None
#: The most recent start attempt that failed, kept for health reporting only:
#: a failed start is never published, but /health must still show why the
#: product cannot serve (#1181).
_failed_startup: EngineService | None = None
#: The boot attempt currently in flight, if any. Without it, `engine_health()`
#: could not distinguish "never attempted" from "mid-boot": both have no
#: singleton and no failed attempt, and a slow dependency (DB reconnect,
#: recovery cadences) would read as the historical `not_started` 200 on
#: `/health/ready` that ADR-100126-f9d6 excludes for `starting` (#1181).
_booting: EngineService | None = None

#: Stand-in detector for a process with no core Container (stub/dev mode, or
#: before `start_engine`). Kept beside the singleton because the point of
#: `process_warden` is that there is exactly one answer per process.
_process_warden: Any = None


def get_engine() -> EngineService:
    if _singleton is None:
        raise RuntimeError("EngineService not started — call start_engine() at app lifespan")
    return _singleton


def engine_health() -> dict[str, Any]:
    """Engine lifecycle health, answerable at any point in the process (#1181).

    A start that failed is not published — `get_engine()` keeps raising — but
    /health must still distinguish a clean not-started engine from one whose
    boot failed and was rolled back, so the failed attempt's snapshot stays
    reachable here until the next start succeeds or the engine stops. A boot
    in flight reports `starting` (not `not_started`), so probes cannot mistake
    a slow dependency for a process that never tried to boot.
    """
    if _singleton is not None:
        engine = _singleton
    elif _booting is not None:
        # The current attempt outranks the retained failure: while a retry is
        # mid-boot, `starting` is the truthful present state.
        engine = _booting
    else:
        engine = _failed_startup
    if engine is None:
        return {
            "state": "not_started",
            "cause": None,
            "degradations": [],
            "agent_port": None,
            "task_backend": None,
            "bridge_configured": False,
        }
    return engine.health()


def process_warden() -> Any:
    """The one Warden this Conductor judges untrusted content with (#66/#1171).

    Conductor chat, voice, HITL definition writes and the inbound harness
    surface each reach a Warden through `services.agent_materialization` or
    `routes.harness`. Resolving it here means those surfaces share the core
    Container's composed detector instead of constructing route-local
    `Warden()` instances: a second detector is exactly how "what counts as
    hostile" drifts between neighbouring surfaces, and it would stay
    pattern-only forever if canonical composition ever gains layers (the
    LLM-judge tier) or a different policy version.

    No container means a process-wide standalone detector, not no detector.
    `get_engine()` raises when the engine never started, and a security
    boundary is the wrong place to turn a boot-order accident into an
    unscanned path. The fallback is cached so "the Warden refused it" still
    names one detector for the life of the process.
    """
    global _process_warden
    container = getattr(getattr(_singleton, "agent_port", None), "container", None)
    canonical = getattr(container, "warden", None)
    if canonical is not None:
        return canonical
    if _process_warden is None:
        # Imported here rather than at module scope: this module is on the app
        # boot path (`main` imports it before any core runtime is built), and
        # the detector drags in the pattern/heuristic stack.
        from maistro.security.warden.detector import Warden

        _process_warden = Warden()
    return _process_warden


async def start_engine(settings: Settings) -> EngineService:
    """Build, start, and only then publish the process-global engine (#1181).

    Publication is the last step, so a boot that fails cannot leave
    `_singleton` installed over half-wired components — the poisoned
    process-global this module used to expose. Policy: a failed start is
    retryable. The failed attempt is retained only for `engine_health()`; the
    next `start_engine()` call runs a fresh boot once the dependency is
    restored.
    """
    global _singleton, _failed_startup, _booting
    engine = EngineService()
    _booting = engine
    try:
        await engine.start(settings)
    except BaseException:
        # Cancellation included: a cancelled boot is still a failed attempt —
        # retain it for `engine_health()` and re-raise unchanged.
        _failed_startup = engine
        raise
    finally:
        # The attempt is over: either published below or retained as the
        # failed one. `starting` must never outlive the boot it described.
        _booting = None
    _singleton = engine
    _failed_startup = None
    return engine


async def stop_engine() -> None:
    global _singleton, _failed_startup
    if _singleton is not None:
        await _singleton.stop()
        _singleton = None
    _failed_startup = None
