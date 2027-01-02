"""Maistro Engine — FastAPI application entry point."""

from __future__ import annotations

import asyncio
import importlib.metadata
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import maistro.agents.conductor as conductor
import maistro.config.settings as settings_module
import maistro.memory.store as memory_store
import maistro.persistence as persistence
from maistro.agents.types import ConductorOutput
from maistro.api_versioning import (
    API_VERSIONS,
    DEFAULT_API_VERSION,
    VersionNegotiationMiddleware,
)
from maistro.config.database import resolve_database_url, to_asyncpg_dsn
from maistro.config.loader import load_yaml_config
from maistro.config.settings import Settings, get_settings
from maistro.container import POSTGRES_SCHEMES, create_container
from maistro.graph.concurrency import configure_graph_concurrency
from maistro.http import aclose_shared_clients, configure_shared_http
from maistro.observability.logging import configure_logging
from maistro.observability.middleware import RequestIDMiddleware
from maistro.runs.store_boundary import RunStoreBoundary
from maistro.security.outbound import configure_outbound_policy, configured_endpoints
from maistro.tasks.execution import DEFAULT_TASK_LEASE_TTL, TaskAttemptExecutor
from maistro.tasks.http_contract import (
    IDEMPOTENCY_KEY_HEADER,
    WORKSPACE_ID_HEADER,
    WORKSPACE_SCOPE_SIGNATURE_HEADER,
)
from maistro.tasks.models import TaskCreate
from maistro.tasks.progress_webhook import ProgressWebhookNotifier
from maistro.tasks.queue import configure_task_queue, get_task_queue, reset_task_queue
from maistro.tasks.runner import TaskRunner
from maistro.types.config import AgentConfig, ModelBindingConfig, SecurityConfig
from maistro_server.abandoned_attempt_recovery import (
    start_abandoned_attempt_recovery,
    stop_abandoned_attempt_recovery,
)
from maistro_server.api import (
    a2a,
    adoption,
    agent_authority,
    agent_custody,
    canvas,
    catalog,
    chat_completions,
    decisions,
    extensions,
    health,
    interactions,
    metrics,
    model_access,
    models,
    runs,
    self_improvement,
    strikes,
    system_workers,
    tasks,
    user_model,
    webhooks,
    workspace_missions,
    workspaces,
    ws,
)
from maistro_server.api.auth import (
    API_KEY_ENTRY_DOC,
    CSRF_HEADER_NAME,
    ambiguous_api_key_entries,
    auth_enabled,
    invalid_api_key_entries,
)
from maistro_server.api.chat_completions import RUN_ID_HEADER
from maistro_server.api.middleware import PayloadSizeLimitMiddleware, SecurityHeadersMiddleware
from maistro_server.api.rate_limit import RateLimitMiddleware
from maistro_server.api.schemas import ErrorDetail, ErrorResponse
from maistro_server.conductor_agent import CONDUCTOR_AGENT_NAME, ConductorAgent
from maistro_server.durable_event_tick import (
    start_durable_event_tick,
    stop_durable_event_tick,
)
from maistro_server.graph_hooks import unwire_graph_hooks, wire_graph_hooks
from maistro_server.startup import StartupPhase, get_startup_phase, set_startup_phase

if TYPE_CHECKING:
    from maistro.agents.base import Agent
    from maistro.capabilities.model_chat import ModelChatEgress

logger = structlog.get_logger()

_runner: TaskRunner | None = None


async def _configure_user_model(spine_pool: Any) -> None:
    """Bind the durable user-model service (#1047), or take the routes offline.

    PostgreSQL-only by design (ADR-092526-4391): an in-process fallback would
    silently forget that a fact must survive restart, so without a database
    the routes stay offline (503) rather than serving a lookalike store.
    """
    from maistro_server.api import user_model

    if spine_pool is None or memory_store.get_async_session_factory() is None:
        user_model.configure_user_model_service(None)
        await structlog.get_logger().awarning(
            "user_model_offline",
            detail=(
                "no PostgreSQL database is configured, so /v1/user-model routes "
                "answer 503 instead of serving facts that could not survive restart"
            ),
        )
        return
    from maistro.memory.user_model.pg_store import PostgresUserModelStore
    from maistro.memory.user_model.service import UserModelService
    from maistro.persistence.pg_audit import PgAuditLog

    user_model.configure_user_model_service(
        UserModelService(
            store=PostgresUserModelStore(memory_store.get_async_session_factory()),
            audit_log=PgAuditLog(spine_pool),
        )
    )


# Single source of truth for version — read from installed package metadata
try:
    APP_VERSION = importlib.metadata.version("maistro-server")
except importlib.metadata.PackageNotFoundError:
    APP_VERSION = "0.9.0-dev"

# Graceful shutdown drain timeout (seconds)
SHUTDOWN_DRAIN_TIMEOUT = 30.0

#: Upper bound on one lifespan-teardown phase that owns no internal deadline
#: (#2249). Sandbox destroys (one bounded docker call each, but the loop over
#: many containers is not), the shared-client close, the container release and
#: the engine disposal each awaited as long as their dependency pleased — and
#: on a host whose docker daemon or database is wedged, which is exactly the
#: drain-window condition the soak harness runs under, that is forever. One
#: stuck phase held the whole shutdown open until the container's grace
#: deadline ended in SIGKILL. A phase the deadline cancels is logged and
#: shutdown proceeds: the process is exiting anyway, so abandoning its
#: cleanup is strictly better than never exiting.
TEARDOWN_PHASE_TIMEOUT = 10.0


async def _teardown_phase(phase: str, step: Callable[[], Awaitable[object]]) -> None:
    """Run one shutdown step under a hard deadline; never let it stop shutdown.

    `wait_for` cancels the step at the deadline — the honest disposition for
    a cleanup that will not finish — and every other failure is logged and
    swallowed: shutdown must proceed even when a phase fails or hangs, the
    same best-effort contract `_drain_queue_singleton` already follows.
    """
    try:
        await asyncio.wait_for(step(), TEARDOWN_PHASE_TIMEOUT)
    except asyncio.CancelledError:
        raise
    except TimeoutError:
        await logger.awarning(
            "lifespan_teardown_phase_timeout",
            phase=phase,
            timeout_s=TEARDOWN_PHASE_TIMEOUT,
        )
    except Exception:
        await logger.aerror("lifespan_teardown_phase_failed", phase=phase, exc_info=True)


def _validate_startup(settings: Settings) -> None:
    """Fail-fast startup checks. Raises RuntimeError if critical config is missing."""
    if settings.require_auth and not auth_enabled(settings):
        raise RuntimeError(
            "CRITICAL: No API keys configured and REQUIRE_AUTH is true. "
            "Set API_KEYS or ADMIN_API_KEYS env var, or set REQUIRE_AUTH=false "
            "for local development."
        )
    # #843: fail closed at boot rather than serving a config where keys
    # silently share an invented identity. Descriptions never echo key
    # material (invalid_api_key_entries guarantees that).
    invalid_entries = invalid_api_key_entries(settings)
    if invalid_entries:
        raise RuntimeError(
            "CRITICAL: API key entries without an explicit canonical "
            f"principal (#843): {'; '.join(invalid_entries)}. Rewrite every "
            f"entry as {API_KEY_ENTRY_DOC}; put administrator entries in "
            "ADMIN_API_KEYS. A legacy plain key keeps working "
            "once prefixed with its principal — the same secret keeps "
            "authenticating, now attributed to the named principal. See "
            "docs/install/api-key-identity.md for the migration path."
        )
    # #1095: one bearer credential must resolve to exactly one principal and
    # authority. A secret shared across entries made configuration order the
    # tiebreaker for who a request authenticates as, so the collision itself
    # is a startup failure. Descriptions never echo key material
    # (ambiguous_api_key_entries guarantees that).
    ambiguous_entries = ambiguous_api_key_entries(settings)
    if ambiguous_entries:
        raise RuntimeError(
            "CRITICAL: API key credentials that resolve to more than one "
            f"principal (#1095): {'; '.join(ambiguous_entries)}. Give each "
            "principal its own secret — which identity a credential carries "
            "must never depend on configuration order."
        )
    if settings.require_webhook_secrets and not (
        settings.github_webhook_secret and settings.ci_webhook_secret
    ):
        raise RuntimeError(
            "CRITICAL: REQUIRE_WEBHOOK_SECRETS is true but GITHUB_WEBHOOK_SECRET "
            "and/or CI_WEBHOOK_SECRET is unset. Set both, or set "
            "REQUIRE_WEBHOOK_SECRETS=false if this deployment receives no webhooks."
        )
    if not _router_api_key().strip():
        # Stated here rather than left to surface from inside container wiring
        # (#142). This app now builds a `Container`, and `create_container`
        # refuses an empty `router_api_key` — correctly, but with a `ConfigError`
        # raised several frames deep in lifespan, which reads as a bug rather
        # than as a missing setting. Said once, by name, beside the other two.
        raise RuntimeError(
            "CRITICAL: ROUTER_API_KEY is unset. The server builds a maistro-core "
            "Container so that every chat turn reaches the Conduit, and that "
            "requires it. Set ROUTER_API_KEY."
        )


class _CanvasAssetRegistry:
    """Adapt the AssetInstance store to ``GET /v2/canvas/assets``.

    The canvas route lists through ``AssetRegistry.list_by_kind``. The
    AssetInstance store lists through ``list_definitions_by_kind`` and an
    org id. This adapter is that seam, scoped to the canvas default org.
    """

    def __init__(self, store: Any, *, org_id: str = "default") -> None:
        self._store = store
        self._org_id = org_id

    async def list_by_kind(self, kind: str) -> list[Any]:
        rows = await self._store.list_definitions_by_kind(kind, org_id=self._org_id)
        return list(rows)


def _bind_canvas_asset_registry(app: FastAPI, store: Any) -> None:
    """Set ``canvas_asset_registry`` unless a deployment already injected one."""
    if getattr(app.state, "canvas_asset_registry", None) is None:
        app.state.canvas_asset_registry = _CanvasAssetRegistry(store)


def _wire_canvas_assetinstance(app: FastAPI) -> bool:
    """Mount the ADR-044 AssetInstance surface on the process (#2311 CONNECT).

    LayerRecord ``canvas_store`` stays the design/persistence path (#851). This
    binds ``AssetTool`` plus the asset ``/v2/canvas`` router (definitions,
    instances, sheets, plan) so ``asset_*`` modules are process-reachable from
    ``maistro_server.main``. It also binds ``canvas_asset_registry`` so
    ``GET /v2/canvas/assets`` lists the same store. Idempotent: an
    already-mounted surface is kept.
    """
    if getattr(app.state, "canvas_asset_tool", None) is not None:
        return True
    try:
        from maistro_canvas.canvas.composition import build_asset_instance_surface
    except ImportError as exc:  # pragma: no cover - shipped envs always have it
        logger.error(
            "canvas_assetinstance_unavailable",
            detail=f"maistro-canvas AssetInstance surface missing ({exc})",
        )
        return False
    surface = build_asset_instance_surface()
    app.state.canvas_asset_tool = surface.tool
    _bind_canvas_asset_registry(app, surface.store)
    if not getattr(app.state, "canvas_asset_router_mounted", False):
        app.include_router(surface.router)
        app.state.canvas_asset_router_mounted = True
    logger.info(
        "canvas_assetinstance_wired",
        backend="in_memory",
        postgres_store=surface.postgres_store_cls.__name__,
    )
    return True


def _wire_canvas_ability(app: FastAPI, engine: Any) -> bool:
    """Bind the shipped Canvas store to ``app.state.canvas_store`` (#851).

    The ``/v2/canvas`` surface is mounted and authenticated unconditionally, and
    every one of its routes answers 503 until a store is injected — so a default
    startup shipped a permanently-unavailable product surface. When the shared
    engine exists (a PostgreSQL database is configured — the same resolver
    alembic and the canonical spine read), the real ``PgCanvasStore`` backs the
    routes; without a database the surface keeps answering 503, which is the
    truthful answer, and the log says which of the two happened.

    Import is lazy on purpose: ``maistro_server.api.canvas`` duck-types the
    store so the server package carries no import-time dependency on
    maistro-canvas. In the shipped workspace the package is always present;
    a leaner environment simply keeps the 503 rather than failing startup.

    An already-injected store is never replaced — deployments and tests that
    compose their own keep theirs.

    When a store is (or becomes) present, also CONNECT the ADR-044
    AssetInstance surface (#2311) so asset modules are process-reachable
    alongside the LayerRecord path without deleting it.

    Returns whether a store is (now) present.
    """
    if getattr(app.state, "canvas_store", None) is not None:
        _wire_canvas_assetinstance(app)
        return True
    if engine is None:
        logger.info(
            "canvas_store_unavailable",
            detail="no PostgreSQL database is configured; /v2/canvas answers 503",
        )
        return False
    try:
        from maistro_canvas.canvas.store import PgCanvasStore
    except ImportError as exc:  # pragma: no cover - shipped envs always have it
        logger.error(
            "canvas_store_unavailable",
            detail=f"maistro-canvas is not installed; /v2/canvas answers 503 ({exc})",
        )
        return False
    app.state.canvas_store = PgCanvasStore(engine)
    logger.info("canvas_store_wired", backend="postgresql")
    _wire_canvas_assetinstance(app)
    return True


async def _run_store_pool() -> Any:
    """An asyncpg pool for the canonical spine, or None (#132).

    None is an ordinary answer, not a degraded one: a deployment with no
    PostgreSQL database gets the in-process store and is told so. Only a
    *configured but unreachable* server is a startup failure, and that failure
    belongs to `get_pool` rather than to a guess made here.

    The URL comes from the one resolver alembic also uses (#187), so the spine
    lands in the database the migrations describe rather than in whichever one a
    second reading of the environment happened to name.
    """
    database_url = resolve_database_url()
    if not database_url.startswith(POSTGRES_SCHEMES):
        return None

    return await persistence.get_pool(to_asyncpg_dsn(database_url))


def _router_api_key() -> str:
    """`ROUTER_API_KEY`, from the same place the rest of the config reads it.

    Not on `Settings`. `Settings` is the server's own env-driven model;
    `router_api_key` lives on `MaistroYamlConfig`, which `config.loader` fills
    from `maistro.yaml` and the environment. Read through that when it has been
    loaded, and fall back to the variable itself when it has not — a server
    started without a YAML file still has the environment.
    """
    yaml_config = settings_module.get_yaml_config()
    if yaml_config is not None and yaml_config.router_api_key:
        return yaml_config.router_api_key
    return os.getenv("ROUTER_API_KEY", "")


def _gateway_credential(settings: Settings) -> str:
    """The credential the deployment's gateway actually authenticates (#1824).

    Resolved through the one effective-key precedence matrix
    (`maistro.config.gateway_key.effective_gateway_key`, #2247) — the same
    contract Hive's `effective_llm_gateway_key` resolves through — so a
    deployment that states both `MAISTRO_LLM_API_KEY` and `LITELLM_API_KEY`
    cannot end up with the engine authenticating as one caller and Hive as
    another. This composition has no vault, so its legs are: env
    `MAISTRO_LLM_API_KEY` → env `LITELLM_API_KEY` → env `LITELLM_PROXY_KEY`
    → the bundled master key (`LITELLM_MASTER_KEY`, what `LiteLLMSettings`
    reads). The bundled proxy authenticates with its master key; an external
    gateway (`LITELLM_BASE_URL` pointed off-stack) authenticates with the key
    the operator states for it. Server construction used to read only the
    bundled `LITELLM_MASTER_KEY` setting, so a stack switched to an external
    gateway kept presenting the bundled proxy's key to it and every governed
    call came back 401. Nothing here synthesizes a credential: an unconfigured
    deployment resolves to `""`, which the scoped credential bootstrap treats
    as no credential at all — fail-closed, never a placeholder. The physical
    key registered as the scoped `model.chat` gateway credential and the one
    the roster-facing endpoint carries are resolved here, once, together —
    the two doors cannot disagree (and neither value is ever logged).
    """
    from maistro.config.gateway_key import effective_gateway_key

    return (
        effective_gateway_key(
            maistro_key=os.getenv("MAISTRO_LLM_API_KEY"),
            litellm_key=os.getenv("LITELLM_API_KEY"),
            proxy_alias=os.getenv("LITELLM_PROXY_KEY"),
            master_alias=settings.litellm.master_key,
        )
        or ""
    )


def _provider_data_dir() -> Path:
    """Durable directory for provider keys and connection records."""
    configured = os.getenv("MAISTRO_DATA_DIR", "").strip()
    return Path(configured).expanduser() if configured else Path.home() / ".maistro"


def _attach_provider_connections(access: Any, settings: Settings) -> None:
    """Open the encrypted provider store and bind it to Workspace model access."""
    if access is None:
        return
    from maistro.capabilities.provider_connection import WorkspaceProviderConnections
    from maistro.capabilities.providers.llm_gateway import GatewayEndpoint
    from maistro.credentials.store import UserCredentialStore

    data_dir = _provider_data_dir()
    connections = WorkspaceProviderConnections(
        UserCredentialStore.open(data_dir),
        data_dir / "provider-connections.json",
    )
    access.attach_connections(connections)
    access.attach_gateway(
        GatewayEndpoint(
            base_url=settings.litellm.base_url,
            api_key=_gateway_credential(settings),
        )
    )


async def _stop_canvas_job_runner(handle: Any) -> None:
    """Stop the Canvas runner boundedly, or no-op when none was started."""
    if handle is None:
        return
    from maistro_server.canvas_runtime import stop_canvas_job_runner

    await stop_canvas_job_runner(handle)


async def _start_canvas_job_runner(
    app: FastAPI, settings: Settings, container: Any, spine_pool: Any
) -> Any:
    """Start the Canvas job runner on this process, or skip truthfully (#2311).

    Start conditions are exactly the two the issue's composition owes: a
    wired Canvas store (PostgreSQL configured — the same resolver the spine
    reads) and a durable spine (``spine_pool`` is not None). Anything else is
    a logged skip, not a degraded start: a runner claiming against an
    in-process spine cannot see admitted Runs, and the worker service refuses
    the same situation for the same reason.

    An explicit opt-out precedes all of that: a deployment running the
    supported ``maistro-canvas-worker`` service sets
    ``CANVAS_SERVER_CONSUMER_ENABLED=false`` so this process never competes
    for the shared ``generation_jobs`` queue. The server's governed image
    egress cannot execute ``refine``, so a claim it wins against the external
    worker would burn the job's attempts and terminalize it as failed —
    supplying the external adapter alone does not prevent that race.

    Returns the runner handle for the lifespan's shutdown, or None.
    """
    if not settings.canvas_server_consumer_enabled:
        await logger.ainfo(
            "canvas_runner_not_started",
            detail="disabled by configuration (CANVAS_SERVER_CONSUMER_ENABLED=false); "
            "an externally managed maistro-canvas-worker owns the queue",
        )
        return None
    store = getattr(app.state, "canvas_store", None)
    if spine_pool is None:
        await logger.ainfo(
            "canvas_runner_not_started",
            detail="no durable PostgreSQL spine; Canvas jobs cannot be claimed in-process",
        )
        return None
    if store is None:
        await logger.ainfo(
            "canvas_runner_not_started",
            detail="no Canvas store wired; /v2/canvas answers 503",
        )
        return None
    from maistro.capabilities.providers.llm_gateway import GatewayEndpoint
    from maistro_server.canvas_runtime import start_canvas_job_runner

    try:
        return await start_canvas_job_runner(
            store=store,
            container=container,
            endpoint=GatewayEndpoint(
                base_url=settings.litellm.base_url,
                api_key=_gateway_credential(settings),
            ),
            workspace_id=settings.workspace_id,
        )
    except ImportError as exc:  # pragma: no cover - shipped envs always have it
        # Same contract as `_wire_canvas_ability`: a leaner environment
        # without maistro-canvas keeps a truthful no-runner log rather than
        # failing startup — the Canvas surface there already answers 503.
        await logger.awarning(
            "canvas_runner_not_started",
            detail=f"maistro-canvas is not installed ({exc})",
        )
        return None


def _agents_dir() -> str:
    """`agents_dir`, from the same place, for the same reason."""
    yaml_config = settings_module.get_yaml_config()
    return yaml_config.agents_dir if yaml_config is not None else ""


def _agent_config(settings: Settings) -> AgentConfig:
    """The `AgentConfig` this server's Container is wired from (#142).

    Mapped explicitly rather than by passing `Settings` through. They are
    different models — `AgentConfig` is what `create_container` receives, and
    several of these fields are not on `Settings` at all — so a structural
    overlap between them is how a setting comes to exist in one place and
    quietly do nothing in the other.

    `database_url` comes from the resolver alembic also uses (#187), which is
    the same one `_run_store_pool` reads, so the container cannot decide it is
    talking to a different database than the pool it is handed.

    `workspace_id` is stated for the reason `hive-conductor` states it: core
    defaults it to `"default"` too, so the value is identical today — but a
    server that changed its default Workspace and a core that did not would
    then disagree about where unscoped Runs live, with nothing saying so.
    """
    yaml_config = settings_module.get_yaml_config()
    catalog_path, provider_gateway_keys = (
        ("", {}) if yaml_config is None else _provider_catalog_seam(yaml_config)
    )
    return AgentConfig(
        router_api_key=_router_api_key(),
        litellm_url=settings.litellm.base_url,
        litellm_key=_gateway_credential(settings),
        agents_dir=_agents_dir(),
        database_url=resolve_database_url(),
        workspace_id=settings.workspace_id,
        # The provider catalog + per-pool gateway credentials (#2614), read
        # from the same operator YAML as the bindings below: without this
        # mapping a declared `provider_config_path` never reached the config
        # the Container is built from, so the cost-aware router (ADR-079)
        # always composed against an empty registry.
        provider_config_path=catalog_path,
        provider_gateway_keys=provider_gateway_keys,
        # The Sentinel permission table is fail-closed (#1165): an empty table
        # denies every tool, so the grants an operator states in
        # `security.permission_preset` / `security.permissions` must reach the
        # config the Container is built from, or no deployment can ever
        # authorize one.
        security=_security_config(),
        # Same reasoning, for the canonical `model.chat` Binding authority
        # (#1079): `bootstrap_model_bindings()` reads `AgentConfig.model_bindings`
        # and authorizes nothing when it is empty, so an operator's
        # `model_bindings:` YAML declarations must reach this config or every
        # `llm.summarize` node refuses every Binding in production.
        model_bindings=_model_bindings(),
        evaluator_binding=_evaluator_binding(),
        # Chat and tasks here use only declared access (#3332, #3333).
        legacy_model_binding=False,
    )


def _evaluator_binding() -> str:
    yaml_config = settings_module.get_yaml_config()
    if isinstance(yaml_config, settings_module.MaistroYamlConfig):
        return yaml_config.evaluator_binding
    return str(getattr(yaml_config, "evaluator_binding", "") or "")


def _security_config() -> SecurityConfig:
    """The Sentinel grants and strike-tracking switch, from `maistro.yaml`.

    Read through the loaded YAML config like `_router_api_key` and
    `_agents_dir`, because that is where an operator states them; a server
    started without a YAML file gets the shipped defaults, which is the empty
    fail-closed table (#1165) and strike tracking off.
    """
    yaml_config = settings_module.get_yaml_config()
    if yaml_config is None:
        return SecurityConfig()
    return SecurityConfig(
        permission_preset=yaml_config.security.permission_preset,
        permissions=yaml_config.security.permissions,
        strike_tracking_enabled=yaml_config.security.strike_tracking_enabled,
    )


def _model_bindings() -> list[ModelBindingConfig]:
    """The operator-declared `model.chat` Bindings, from `maistro.yaml`'s
    `model_bindings` section.

    Read through the loaded YAML config like `_security_config`, because that
    is where an operator states them; a server started without a YAML file
    gets the shipped default, which is the empty fail-closed list -- no
    Binding, no authorization (#1079).
    """
    yaml_config = settings_module.get_yaml_config()
    if yaml_config is None:
        return []
    return list(yaml_config.model_bindings)


def _provider_catalog_seam(yaml_config: Any) -> tuple[str, dict[str, str]]:
    """The provider-catalog wiring (#2614): catalog path + per-pool keys.

    Read from the loaded YAML config the same way `_model_bindings` is: this
    is operator-declared wiring, and a server started without a YAML file
    keeps the empty fail-closed defaults (no catalog, no per-pool keys).
    """
    return yaml_config.provider_config_path, dict(yaml_config.provider_gateway_keys)


def _load_operator_yaml() -> None:
    """Load the operator YAML inside this worker process (#1880).

    `maistro_server.entrypoint.main` runs the migrations and then `os.execvp`s
    uvicorn, so the parent that may have read `maistro.yaml` no longer exists
    when the worker starts: `load_yaml_config`'s process-wide singleton dies
    with the exec'd-away interpreter, and every reader below —
    `_validate_startup`'s `_router_api_key`, then `_agent_config`'s
    `_security_config` and `_model_bindings` on the way into
    `create_container` — would see `None` and silently ship the fail-closed
    defaults no matter what the operator declared. Loading here, before those
    consumers, is what makes the declarations reach the Container the worker
    actually builds.

    A file that parses but violates the schema — and a malformed one — must
    stop startup rather than degrade into those defaults, so the loader's
    exception is logged sanitized and re-raised without its cause: parser
    errors embed raw file contents (`_load_raw_yaml`'s "Invalid YAML in ...")
    and a type-invalid value echoes the operator's input, so the event carries
    only the config path and the exception type, and `from None` cuts the
    chained traceback that would otherwise publish them to stderr.
    """
    config_path = os.getenv("MAISTRO_CONFIG", "config/maistro.yaml")
    try:
        load_yaml_config()
    except Exception as exc:
        logger.error(
            "operator_yaml_config_invalid",
            config_path=config_path,
            reason=type(exc).__name__,
        )
        msg = (
            f"Operator YAML configuration is invalid; refusing to start "
            f"({config_path}). See the operator_yaml_config_invalid startup "
            f"log event."
        )
        raise RuntimeError(msg) from None


async def _build_container(settings: Settings, pg_pool: Any) -> tuple[Any, ModelChatEgress]:
    """The process's one Container and the governed egress it comes with.

    `Conduit.route_request` answers "No agents available." when `agents` is
    empty, and this server has never built any. `run_task` needs no roster,
    which is why the OpenAI door works today on deployments that configured
    none — so an empty map here would convert every one of their chat turns
    into a refusal.

    `ConductorAgent` is that floor: the same executor, reached through the
    pipeline instead of around it.

    The egress is returned rather than rebuilt per caller because both doors
    into the conductor LLM path need the same authority (#718): the chat door
    through `ConductorAgent`, and the `/tasks` worker through its executor.
    Two constructions over one Container would still share its effect
    context, but one construction keeps the deployment's gateway endpoint —
    and the fail-closed Binding scope its credential registers in — a single
    decision this composition point owns.

    **`agents_dir` is deliberately not read here.** It is on `AgentConfig` and
    `create_agents` would consume it, but that factory needs an LLM client and
    a `Container` does not carry one — `hive-conductor` builds its own before
    calling it. Choosing this server's client is a deployment decision nobody
    has asked for yet: `agents_dir` defaults to empty and this app has never
    read it, so wiring a roster now would be inventing the requirement rather
    than meeting it. The setting is carried on the config so that whoever does
    want one starts from a Container that already has it.
    """
    container = await create_container(_agent_config(settings), pg_pool=pg_pool)
    from maistro.capabilities.admitted_model import AdmittedModelCalls
    from maistro.capabilities.model_chat import ModelChatEgress
    from maistro.capabilities.providers.llm_gateway import GatewayEndpoint
    from maistro.runs.self_improvement import configured_evaluator_bindings

    endpoint = GatewayEndpoint(
        base_url=settings.litellm.base_url,
        api_key=_gateway_credential(settings),
    )
    governed_egress = ModelChatEgress(
        container.capability_effects,
        registry=container.provider_registry,
        router=container.llm_router,
        endpoint=endpoint,
    )
    evaluators = configured_evaluator_bindings(container.config)
    governed_egress.admitted = AdmittedModelCalls(
        container.capability_effects,
        registry=container.provider_registry,
        router=container.llm_router,
        endpoint=endpoint,
        run_store=container.run_store,
        binding_ids=tuple(
            d.binding_id
            for d in container.config.model_bindings
            if d.binding_id not in evaluators and not d.disabled
        ),
        adapters=getattr(container, "provider_adapter_catalog", None),
        access=container.model_access,
    )
    # `Container.agents` is typed `dict[str, Agent]`, and `Agent` is a concrete
    # base class rather than a protocol — but `Conduit` uses the map
    # structurally: `handle(...)`, and `priority_tier` only if present.
    # `ConductorAgent` provides exactly that and deliberately does not subclass
    # `BaseAgent`, which would bring a second strategy stack and a second
    # extraction pass over an answer `run_task` has already produced.
    container.agents = cast(
        "dict[str, Agent]",
        {
            CONDUCTOR_AGENT_NAME: ConductorAgent(
                governed_egress=governed_egress,
                workspace_id=settings.workspace_id,
                router=container.llm_router,
                warden=container.warden,
                sentinel=container.sentinel,
            )
        },
    )
    await logger.ainfo("container_wired", agents=sorted(container.agents))
    return container, governed_egress


async def _drain_queue_singleton() -> None:
    """Drain the task queue's in-flight receipt writes before teardown (#849).

    The runner drains its own workers' writes in `stop()`; this covers a
    straggler request that terminalized a task after the runner stopped, whose
    scheduled write would otherwise be abandoned when the singleton is dropped.
    Idempotent after the runner's drain — a queue with nothing scheduled returns
    immediately — and best-effort, because shutdown must proceed even if the
    drain itself fails (the canonical Run still holds the truth, and recovery
    reconciles from it).
    """
    try:
        await get_task_queue().drain_persistence()
    except Exception:
        await logger.awarning("task_receipt_drain_on_shutdown_failed", exc_info=True)


def _require_durable_event_tick(container: Any) -> None:
    """Start the durable-event cadence or refuse to serve (#3334).

    Nothing called `process_durable_events`, so a canonical Event whose bridge
    append failed never reached the durable log and trigger dispatch never ran.
    The tick is replica-safe and idempotent; a cadence that failed to register
    would silently bring back that gap, so startup fails instead.
    """
    if not start_durable_event_tick(container):
        raise RuntimeError(
            "durable-event tick failed to start; unbridged canonical Events "
            "would never reach the durable log (#3334)"
        )


@asynccontextmanager
async def _runtime_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Start/stop the background task runner with the app lifecycle."""
    global _runner

    # Configure structured logging (JSON in production, console in debug)
    settings = get_settings()
    configure_logging(debug=settings.debug, json_output=not settings.debug)

    # The worker loads the operator YAML itself (#1880, carrying #1824): the
    # entrypoint parent exec'd uvicorn away, taking any preload with it, and
    # every consumer below — `_validate_startup` through `_router_api_key`,
    # then `_agent_config` through `_security_config`/`_model_bindings` on the
    # way into `create_container` — reads the singleton this sets. An invalid
    # file stops startup here rather than bringing the server up as if the
    # operator had declared nothing. Loading only in the entrypoint parent
    # cannot work — `os.execvp` replaces that process — and tests injecting
    # the singleton do not prove the shipped path.
    _load_operator_yaml()

    # Fail-fast startup validation
    _validate_startup(settings)

    # Explicitly instantiate the graph LLM admission gate during application
    # startup. Lazy construction remains a safe library fallback, but the server
    # should own its runtime resource initialization rather than relying on the
    # first graph node to do it implicitly.
    configure_graph_concurrency()

    # Size the shared outbound HTTP pool before the first request — clients
    # already built keep the limits they were created with.
    configure_shared_http(
        max_connections=settings.http_max_connections,
        max_keepalive_connections=settings.http_max_keepalive_connections,
        keepalive_expiry=settings.http_keepalive_expiry_s,
    )

    # And name the endpoints this deployment is supposed to reach, before the
    # first request (#155). The guard at that pool's transport is on for
    # everything else; an endpoint nobody configured is not reachable by
    # accident.
    configure_outbound_policy(*configured_endpoints(settings))

    # Initialise database engine (no-op if DATABASE_URL unset)
    engine = memory_store.get_engine()
    # The shipped Canvas surface gets its store from this same engine (#851):
    # /v2/canvas is mounted and authenticated either way, and only this wiring
    # decides whether it is operable or a wall of 503s.
    _wire_canvas_ability(app, engine)

    # Canonical execution identity (#41): every task submitted through /tasks
    # gets a Run over a one-node Graph, and the response carries its run_id.
    #
    # Durable when this deployment names a PostgreSQL database (#132). The spine
    # is the one thing that must not be ephemeral — it is what an audit, a
    # recovery, a retry and a resumed HITL pause all read — so an in-process
    # store is the fallback, not the default, and the log says which one is live
    # rather than leaving a run_id that silently stops resolving to be
    # discovered.
    spine_pool = await _run_store_pool()
    # One Container, and the spine comes *from* it (ADR-082426-2192, #142).
    # `create_container` wires `wire_execution_spine` and `wire_chat_admission`
    # itself, so calling either here as well would give this process two
    # RunStores — a run_id returned by /tasks would not resolve for a chat turn
    # and vice versa, which is an advertised handle that silently stops
    # resolving. The pool opened above is handed over rather than left for the
    # container to open a second one against the same server.
    container, governed_egress = await _build_container(settings, spine_pool)
    app.state.container = container
    run_store = container.run_store
    if spine_pool is None:
        await logger.awarning(
            "run_store_in_process_only",
            workspace_id=settings.workspace_id,
            detail=(
                "no PostgreSQL database is configured, so Runs admitted by /tasks "
                "are lost on restart"
            ),
        )
    queue = configure_task_queue(
        admitter=container.task_admitter,
        # Same claim tier the spine selected (#1176): a retry reconciles across
        # a restart or a replica handoff exactly as far as the Runs it names
        # are durable.
        idempotency_store=container.task_idempotency,
        # Task acceptance policy (#2315): the Container's policy is the one
        # admission gate, installed before the first submission reaches the
        # singleton so no task is ever admitted under a pre-policy regime.
        acceptance_policy=container.task_acceptance_policy,
    )
    # Rebuild receipts from canonical QUEUED task Runs before starting workers.
    # This is the restart-safe handoff for both admission/receipt gaps; the Run
    # already contains the immutable payload needed to execute the original id —
    # including the originating-principal evidence (#1057), which survives the
    # restart in the same committed payload the admission wrote.
    await queue.recover(run_store)
    # The handles these APIs return must resolve against the exact stores the
    # Container selected, not lookalike stores reconstructed by the server.
    runs.configure_run_store(run_store)
    runs.configure_run_retry(container)
    # Route visibility answers through the same Workspace-membership boundary
    # the Container's stores back (#1152): missing and foreign ids fail closed
    # identically at the one seam.
    # Delegated Workshop Agent admission and resumption (#2882) re-decide
    # against the durable grant store the Container selected — the exact
    # store, not a lookalike — so a revocation is effective immediately and
    # an absent grant refuses identically to an unknown principal. A
    # hand-built boundary without a grant store stays fail-closed: delegated
    # admission is refused, never downgraded to a bare agent id.
    #
    # ADR-121426-c8e1: delegated authority requires a signed capability chain
    # walking to a trusted user root. The server holds standalone Ed25519
    # keys (#3373) when deployment key material is configured. Without that
    # material the resolver stays unset and delegated admission fails closed.
    # Default-on access stays off until permission limits and the starting
    # autonomy level are enforced (ADR-122826-a298 rollout).
    custody = container.delegation_custody
    runs.configure_run_boundary(
        RunStoreBoundary(
            run_store,
            container.workspace_store,
            container.project_scope_store,
            grant_store=container.workshop_agent_grant_store,
            trusted_user_roots=custody,
            delegation_custody=custody,
        )
    )
    a2a.configure_a2a_admission(
        run_store,
        container.project_scope_store,
        workspace_id=settings.workspace_id,
    )
    workspaces.configure_workspace_store(container.workspace_store)
    workspace_missions.configure_workspace_missions(_provider_data_dir() / "missions.json")
    # Evaluation dispatches through the same governed egress as every other
    # model call this server makes (ADR-122826-b452).
    container.run_evaluator = container.run_evaluator.with_egress(governed_egress)
    self_improvement.configure_self_improvement(container.run_evaluator, container.run_reader)
    access = getattr(container, "model_access", None)
    _attach_provider_connections(access, settings)
    model_access.configure_model_access(access)
    # External interaction gateway: scoped non-member access (#2719).
    #
    # The store here is the reference in-memory implementation, and that is the
    # scope #2719 was cut to: its acceptance criteria are the reveal/settlement
    # boundary (scoping, fail-closed refusals, CSRF/rate-limit/token-leakage
    # defenses, no new session or membership), while durable invite and
    # settlement state across restart and replicas belongs to the canonical
    # settlement slice (#2721, epic #2703 slice 5) with the multi-replica proof
    # in #2724 (slice 7). Until that store lands, an outstanding invite token
    # lives only in this process: a restart or a second replica answers it with
    # the same uniform 404 a forgery gets, so the failure is fail-closed rather
    # than permissive. `InteractionInviteStore` is the seam a PostgreSQL
    # implementation plugs into without touching a single route.
    from maistro.interactions import (
        ExternalInteractionGateway,
        InMemoryInteractionInviteStore,
    )

    interactions.configure_gateway(ExternalInteractionGateway(InMemoryInteractionInviteStore()))
    await _configure_user_model(spine_pool)
    decisions.start_decisions(spine_pool)
    # The OpenAI-compatible door now routes through the same Container (#142),
    # which owns the Gate scan, the Run admission and the terminalization that
    # #150 had to build here for want of one.
    chat_completions.configure_container(container)
    await wire_graph_hooks(app, container, engine)

    progress_wh: ProgressWebhookNotifier | None = None
    if settings.task_progress_webhook_url.strip():
        progress_wh = ProgressWebhookNotifier(
            post_url=settings.task_progress_webhook_url.strip(),
            api_key=settings.task_progress_webhook_api_key,
        )

    async def runner_executor(task: TaskCreate) -> ConductorOutput:
        # #718: the `/tasks` worker is the server's second door into the
        # conductor LLM path, and it crosses the same canonical effect
        # authority the chat door's `ConductorAgent` does — the egress built
        # with this Container, not a per-caller recording callback. Without
        # it, every task this queue completes leaves no Invocation and no
        # quota evidence, while per-provider rows present as complete.
        return await conductor.run_task(
            task,
            governed_egress=governed_egress,
        )

    container.interrupted_task_executor = runner_executor
    _runner = TaskRunner(
        queue,
        executor=runner_executor,
        progress_webhook=progress_wh,
        # Same store the admitter files Runs in, so a task's NodeRun and
        # Attempt land under the Run `POST /tasks` already returned (#143).
        # The TTL is collectable because this lifespan also ticks
        # `recover_abandoned_attempts` (#232). Without the tick a leased
        # Attempt whose worker died would stay RUNNING forever.
        attempts=TaskAttemptExecutor(run_store, lease_ttl=DEFAULT_TASK_LEASE_TTL),
    )
    await _runner.start()
    # Fail fast when the sweep cannot start (#2677): this process writes
    # leased Attempts, and a cadence that silently failed to register would
    # leave every lapsed lease orphaned in RUNNING forever — the exact
    # 2026-12-04 outage. ADR-019 keeps maistro-core from asserting about its
    # own scheduling, so the deployment asserts here instead.
    from maistro.system_workers import WorkerControl

    system_workers.configure_system_workers(WorkerControl(container.capability_effects.event_store))
    if not start_abandoned_attempt_recovery(container):
        raise RuntimeError(
            "abandoned-Attempt recovery cadence failed to start; lapsed "
            "leases would orphan RUNNING Attempts forever (#2677)"
        )
    # Durable events (#3334): nothing called `process_durable_events`, so a
    # canonical Event whose bridge append failed never reached the durable log
    # and trigger dispatch never ran. The tick is replica-safe and idempotent.
    _require_durable_event_tick(container)
    # ADR-045 / #2311: start CanvasJobRunner in the default composition. The
    # shipped server process owns a live claim/lease/reap loop over the same
    # durable generation_jobs queue the Canvas surfaces write to, so admitted
    # jobs have a reachable consumer with no external runner. Truthful skip
    # (logged) when the deployment has no durable spine or no Canvas store —
    # an in-process spine cannot see admitted Runs, the same refusal the
    # maistro-canvas-worker service makes for the same reason.
    canvas_runner = await _start_canvas_job_runner(app, settings, container, spine_pool)
    await logger.ainfo("maistro_engine_started", version=APP_VERSION)

    # No signal handler is installed here. Uvicorn owns SIGTERM/SIGINT for the
    # process: its `handle_exit` sets `should_exit`, the main loop returns, and
    # the lifespan shutdown block below runs as part of `server.shutdown()`.
    # This used to install its own `loop.add_signal_handler` that drained the
    # runner directly — which *replaced* Uvicorn's handler (asyncio allows one
    # handler per signal), so `should_exit` was never set: the server ignored
    # SIGTERM, none of the shutdown block ran, and the container's grace
    # deadline ended in SIGKILL with sandboxes, pooled clients and the DB
    # engine all still live (#819). Draining composes through lifespan
    # shutdown instead; see the `finally` block and `SHUTDOWN_DRAIN_TIMEOUT`.

    try:
        yield
    finally:
        # Stop before draining the runner and dropping the spine, so a tick
        # cannot reclaim against a store this process is tearing down.
        await stop_abandoned_attempt_recovery()
        await stop_durable_event_tick()
        await _teardown_phase("decision_refit_stop", decisions.stop_decisions)
        # Graceful shutdown: drain tasks → flush quota snapshots → cleanup.
        # Reached via Uvicorn's SIGTERM/SIGINT handling — the drain is bounded
        # (`SHUTDOWN_DRAIN_TIMEOUT`), tasks the deadline cancels are marked
        # FAILED, and shutdown continues to process exit either way.
        if _runner:
            await _runner.stop(drain_timeout=SHUTDOWN_DRAIN_TIMEOUT)
        # The Canvas runner stops before the container closes: its poll loop
        # holds no provider calls while idle, and a stuck tick gets the same
        # bounded cancel-and-abandon ladder the composition seam uses.
        await _stop_canvas_job_runner(canvas_runner)
        unwire_graph_hooks(app)
        container = getattr(app.state, "container", None)
        if container is not None:
            # Best-effort and bounded (#2249): a wedged usage-log flush or a
            # container release stuck on a draining store connection must not
            # hold the shutdown open past the process's grace period.
            await _teardown_phase("usage_log_flush", container.flush_usage_log)
            await _teardown_phase("container_aclose", container.aclose)

        # Drop the queue singleton after draining, so a later lifespan in the same
        # interpreter can install a fresh one. Startup refuses to replace a queue
        # that has accepted tasks — correctly, since a queued task cannot be given a
        # Run afterwards — and without this that guard latched permanently.
        await _drain_queue_singleton()
        reset_task_queue()
        runs.configure_run_store(None)
        runs.configure_run_retry(None)
        runs.configure_run_boundary(None)
        a2a.configure_a2a_admission(None, None)
        workspaces.configure_workspace_store(None)
        workspace_missions.configure_workspace_missions(None)
        self_improvement.configure_self_improvement(None)
        model_access.configure_model_access(None)
        # External interaction gateway cleanup (#2719)
        interactions.configure_gateway(None)
        system_workers.configure_system_workers(None)

        # Imported here, not at module scope: the sandbox MCP server is the
        # one import in this module's graph that pulls the optional fastmcp
        # stack (maistro-core's `[llm]` extra). Importing it eagerly made
        # merely *importing* this app require that extra — so any leaner
        # environment (a test interpreter, an embedding host) failed at
        # import time even though it never starts a sandbox. If the extra is
        # absent no sandbox containers can exist, so there is nothing to
        # clean up and skipping the call is correct, not a fallback (#1057).
        try:
            from maistro.tools.sandbox.server import cleanup_all_containers
        except ImportError:
            pass
        else:
            # Bounded as a whole (#2249): each destroy is a bounded docker
            # call, but the loop over many containers is not, and a docker
            # daemon that stopped answering during the drain window must not
            # stop the process from exiting.
            await _teardown_phase("sandbox_cleanup", cleanup_all_containers)

        # Release pooled outbound connections. After the runner has drained, so
        # in-flight tasks still have their client.
        await _teardown_phase("shared_clients_close", aclose_shared_clients)

        # Dispose database engine
        engine = memory_store.get_engine()
        if engine:
            await _teardown_phase("engine_dispose", engine.dispose)
        memory_store.reset_engine_cache()

        await logger.ainfo("maistro_engine_stopped")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Expose deterministic startup state around the real runtime lifespan."""
    set_startup_phase(app, StartupPhase.STARTING)
    try:
        async with _runtime_lifespan(app):
            set_startup_phase(app, StartupPhase.COMPLETE)
            try:
                yield
            finally:
                set_startup_phase(app, StartupPhase.NOT_STARTED)
    except BaseException:
        if get_startup_phase(app) is StartupPhase.STARTING:
            set_startup_phase(app, StartupPhase.FAILED)
        raise


app = FastAPI(
    title="Maistro Engine",
    description="Software engineering department in a box",
    version=APP_VERSION,
    lifespan=lifespan,
)
set_startup_phase(app, StartupPhase.NOT_STARTED)

# --- Middleware (applied in reverse order — last added = first executed) ---

_settings = get_settings()

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Request-ID",
        # The task submission contract (#1176): the standard Idempotency-Key
        # header is how a browser client carries a retry's identity, and the
        # workspace-scope headers are how the trusted Hive boundary carries the
        # Workspace binding across to maestro-server. Without these in the CORS
        # allow-list, a preflight that carries any of them is rejected with
        # "400 Disallowed CORS headers" and the cross-origin client cannot
        # submit a task with an idempotency key at all.
        IDEMPOTENCY_KEY_HEADER,
        WORKSPACE_ID_HEADER,
        WORKSPACE_SCOPE_SIGNATURE_HEADER,
        # The cookie-session CSRF contract (ADR-113026-c5ef): a legitimate
        # cross-origin browser client must be able to preflight the header the
        # CSRF gate requires, or a trusted-origin SPA gets 403 from its own
        # mutating calls. Untrusted origins still fail the allow_origins check
        # above, so preflighting this header grants nobody a bypass.
        CSRF_HEADER_NAME,
        # The external interaction surface (#2719): a non-member's only
        # credentials are the invite token in the query string plus these two
        # headers, and the settle route *refuses* without `X-External-Request`.
        # Leaving either out of the allow-list makes every browser client dead
        # on arrival — a preflight carrying a disallowed header is a 400
        # "Disallowed CORS headers" that never reaches the handler, so the
        # external party cannot even view its assigned interaction. Naming the
        # constants rather than repeating literals keeps the allow-list bound to
        # the header the routes actually parse; pinned by
        # TestCorsBoundary::test_external_headers_are_on_the_cors_allow_list and
        # the live preflight in test_a_browsers_settle_preflight_is_answered.
        interactions.EXTERNAL_IDENTITY_HEADER,
        interactions.EXTERNAL_CSRF_HEADER,
    ],
    # Response headers a browser client may actually read. Without this the
    # header is sent and then hidden: `response.headers` in browser JS only
    # exposes the CORS-safelisted set, so `X-Maistro-Run-Id` would have been
    # an advertised correlation path that no cross-origin UI could follow.
    # `Retry-After` likewise: a refused chat turn's 503 (#1108) names its
    # retry delay there, and it is not on the safelist either.
    expose_headers=[RUN_ID_HEADER, "X-Request-ID", "Retry-After"],
)

# Rate limiting
app.add_middleware(RateLimitMiddleware)

# Request correlation IDs
app.add_middleware(RequestIDMiddleware)

# Global payload size limit — rejects oversized/malformed bodies before
# CORS/rate-limit/request-id do any work.
app.add_middleware(
    PayloadSizeLimitMiddleware,
    max_bytes=_settings.max_request_body_bytes,
)

# API version negotiation (ADR-076) — the negotiated version is selected by
# Accept media type / api_version query / api_version JSON body field, the
# default is advertised on every response, and an unsupported selector is a
# 406 that never reaches a route handler. Infrastructure paths (health,
# metrics, OpenAPI/docs) and A2A (whose versioning the ADR scopes out) pass
# through untouched. Added before the security headers so it stays inside
# them: even a 406 carries the security header set.
app.add_middleware(
    VersionNegotiationMiddleware,
    versions=API_VERSIONS,
    default_version=DEFAULT_API_VERSION,
    skip_prefixes=(
        "/health",
        "/metrics",
        "/docs",
        "/redoc",
        "/openapi.json",
        "/a2a",
    ),
)

# Security headers — the true outermost middleware (added last), so headers
# land on every response, including early rejections from the middlewares
# added above (e.g. 413 from PayloadSizeLimitMiddleware, 429 from RateLimit).
app.add_middleware(SecurityHeadersMiddleware)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Wrap HTTPException in consistent error envelope."""
    request_id = getattr(request.state, "request_id", uuid.uuid4().hex[:12])
    return JSONResponse(
        status_code=exc.status_code,
        content=ErrorResponse(
            error=ErrorDetail(
                type="http_error",
                message=exc.detail if isinstance(exc.detail, str) else str(exc.detail),
                request_id=request_id,
            ),
        ).model_dump(),
        # Kept, not rebuilt: a 429's or 503's Retry-After or a 401's
        # WWW-Authenticate is part of the status the route chose.
        headers=exc.headers,
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Catch-all handler for unhandled exceptions — log and return structured JSON."""
    request_id = getattr(request.state, "request_id", uuid.uuid4().hex[:12])
    logger.exception(
        "unhandled_exception",
        request_id=request_id,
        path=request.url.path,
        method=request.method,
    )
    return JSONResponse(
        status_code=500,
        content=ErrorResponse(
            error=ErrorDetail(
                type="internal_error",
                message="Internal server error",
                request_id=request_id,
            ),
        ).model_dump(),
    )


# Register routers — unversioned operational endpoints
app.include_router(health.router)
app.include_router(metrics.router)
app.include_router(a2a.router)

# API v1 — all business endpoints under /v1 prefix for versioning
API_V1_PREFIX = "/v1"
app.include_router(tasks.router, prefix=API_V1_PREFIX)
app.include_router(runs.router, prefix=API_V1_PREFIX)
app.include_router(strikes.router, prefix=API_V1_PREFIX)
app.include_router(system_workers.router, prefix=API_V1_PREFIX)
# Keep the admin handlers reachable for static analysis: include_router alone
# does not count as a use of the decorated callables (#2315). Same for the
# adoption surface's handlers (#2725).
_ = (
    strikes.unlock_strikes,
    strikes.enable_strikes,
    strikes.remove_strikes,
    system_workers.list_system_workers,
    system_workers.pause_system_worker,
    system_workers.resume_system_worker,
    adoption.register_settlement,
    adoption.get_receipt,
    adoption.get_offer,
    adoption.post_decision,
    workspace_missions.list_workspace_missions,
    workspace_missions.create_workspace_mission,
    workspace_missions.clear_workspace_missions,
    workspace_missions.get_workspace_mission,
    workspace_missions.list_workspace_mission_steps,
    workspace_missions.update_workspace_mission_status,
    workspace_missions.delete_workspace_mission,
    workspace_missions.record_workspace_mission_guidance,
)
app.include_router(workspaces.router, prefix=API_V1_PREFIX)
app.include_router(agent_authority.router, prefix=API_V1_PREFIX)
app.include_router(agent_custody.router, prefix=API_V1_PREFIX)
# Governed extension install lifecycle (#953): inspect → authorize → install.
# Every route is authenticated; Workspace-scoped writes require ADMINISTER.
app.include_router(extensions.router, prefix=API_V1_PREFIX)
app.include_router(catalog.router, prefix=API_V1_PREFIX)
# These routers already declare `/v1`. Mounting them under `/v1` again published
# `/v1/v1/chat/completions` and `/v1/v1/models` (#3360).
app.include_router(chat_completions.router)
app.include_router(models.router)
app.include_router(webhooks.router, prefix=API_V1_PREFIX)
app.include_router(ws.router, prefix=API_V1_PREFIX)
app.include_router(user_model.router, prefix=API_V1_PREFIX)
app.include_router(decisions.router, prefix=API_V1_PREFIX)
# External interaction gateway: scoped non-member access (#2719).
# Member routes (workspace-scoped) and external routes (token-gated).
app.include_router(interactions.router, prefix=API_V1_PREFIX)

# Post-settlement adoption surface (#2725): receipt + optional trial opt-in
# for external participants, authenticated by receipt-token capability (no
# Workspace principal exists for the participant and none is granted here).
# Unconfigured deployments fail closed with 503 on every adoption route.
app.include_router(adoption.router, prefix=API_V1_PREFIX)

# API v2 — canvas ability boundary (ADR-045 / SPEC-070226-8239 Phase 1).
# The router carries its own /v2/canvas prefix (ADR-042 mount). Deployments
# must inject app.state.canvas_store (and optionally canvas_compositor,
# canvas_events, canvas_asset_registry) — see maistro_server.api.canvas.
app.include_router(canvas.router)

# Backward compatibility — also mount at root (will be removed in v2)
app.include_router(tasks.router)
app.include_router(runs.router)
app.include_router(workspaces.router)
app.include_router(webhooks.router)
app.include_router(ws.router)
app.include_router(user_model.router)

# Legacy Knights dashboard removed — Hive Conductor (port 8101) is the product UI.
