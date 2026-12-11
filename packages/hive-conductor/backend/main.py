"""Hive Conductor FastAPI entrypoint: API + optional static SPA."""

from __future__ import annotations

import inspect
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib import import_module
from pathlib import Path

from config import get_settings
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from logging_setup import configure_logging
from middleware.auth import AuthMiddleware
from middleware.privilege import PrivilegeMiddleware
from middleware.request_log import RequestLogMiddleware
from middleware.security_headers import SecurityHeadersMiddleware
from routes import (
    agents,
    api_docs,
    attention,
    audit,
    auth,
    backlog,
    capabilities,
    chat,
    cli,
    composition,
    containers,
    credentials,
    dag_runs,
    dags,
    dashboard_layout,
    discovery,
    eval_judge,
    feedback,
    goals,
    harness,
    health,
    hitl,
    home,
    install,
    interaction_access,
    interactions,
    mcp,
    memory,
    messages,
    missions,
    profile,
    program,
    project_widgets,
    projects,
    providers,
    quotas,
    referrals,
    rum,
    schedules,
    setup,
    setup_checklist,
    skills,
    topology,
    voice,
    widgets,
    work_items,
    workspace_projects,
    workspaces,
    ws,
)

# maistro-server external interaction gateway (#2724)
try:
    from maistro_server.api.interactions import (
        configure_gateway as configure_maistro_gateway,
    )
    from maistro_server.api.interactions import (
        configure_principal_verifier as configure_maistro_principal_verifier,
    )
    from maistro_server.api.interactions import router as maistro_interactions_router

    MAISTRO_INTERACTIONS_AVAILABLE = True
except Exception:  # pragma: no cover - optional dependency
    maistro_interactions_router = None
    configure_maistro_gateway = None
    configure_maistro_principal_verifier = None
    MAISTRO_INTERACTIONS_AVAILABLE = False
from routes import metrics as metrics_r
from routes import optimizer as optimizer_r
from routes import settings as settings_r
from services import engine as engine_service
from services import foundation as foundation_service
from services.oauth_login import close_oauth_login_service
from services.settings_store import SettingsPersistenceError

from maistro.api_versioning import (
    API_VERSIONS,
    DEFAULT_API_VERSION,
    VersionNegotiationMiddleware,
)
from maistro.observability.middleware import REQUEST_ID_HEADER, RequestIDMiddleware

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "frontend" / "dist"
_log = logging.getLogger("hive.lifespan")


def _seed_outbound_policy(settings: object) -> None:
    """Allow exactly the configured Conductor gateway origin."""
    from maistro.security.outbound import configure_outbound_policy, configured_endpoints

    configure_outbound_policy(*configured_endpoints(settings))


def _include_optional_router(
    app: FastAPI,
    module_name: str,
    *,
    prefix: str = "",
) -> None:
    """Mount an optional feature router, making degraded startup observable.

    The outcome is recorded on `app.state.optional_routers`, not only logged.
    A log line is observable by whoever reads the container output on the right
    day; this is answerable -- and one caller needs the answer, because a route
    table missing a router cannot be used to decide that a path is unregistered
    (#295). Without it, `routes.design` failing to import looks exactly like
    the Design page calling endpoints nobody wrote.
    """
    state: dict[str, str | None] = getattr(app.state, "optional_routers", {})
    try:
        module = import_module(module_name)
        app.include_router(module.router, prefix=prefix)
    except Exception as exc:
        # /health returns this string to browsers (CodeQL
        # py/stack-trace-exposure). Keep the kind only; full import text
        # stays in the warning log and audit detail below.
        state[module_name] = f"{type(exc).__name__}: router failed to mount; see server logs"
        _log.warning(
            "optional_router_unavailable: module=%s error=%s",
            module_name,
            exc,
            exc_info=True,
        )
        try:
            # M3-B7 (#97): degraded entry is an operational event, not only a
            # log line. The /v1/audit trail keeps it queryable next to the
            # capability changes it resembles, and severity=warning separates
            # it from routine operations. Wrapped defensively: an audit-store
            # failure must never break startup the way the import failure
            # itself deliberately does not.
            from routes.audit import log_audit

            log_audit(
                "optional_router_degraded",
                "system",
                target=module_name,
                detail={
                    "error": state[module_name],
                    "cause": f"{type(exc).__name__}: {exc}",
                },
                severity="warning",
            )
        except Exception as audit_exc:
            _log.warning(
                "optional_router_audit_failed: module=%s error=%s",
                module_name,
                audit_exc,
            )
    else:
        state[module_name] = None
    app.state.optional_routers = state


async def _shutdown_background_services() -> None:
    """Stop the optional background services, one bad stop never blocking the rest.

    Extracted from `lifespan` so adding a service does not push that function past
    the complexity gate; the ordering here mirrors the order they were started in.
    """
    # (service_module, stop_attr) — imported inside the loop so a module that
    # fails to import only skips its own stop, as when each had its own try.
    stoppers: tuple[tuple[str, str], ...] = (
        ("services.design_service", "stop_design_service"),
        ("services.evolution", "stop_evolution"),
        ("services.scheduler", "stop_scheduler"),
        ("services.memory_decay", "stop_memory_decay"),
    )
    for module_name, attr in stoppers:
        name = module_name.rsplit(".", 1)[-1]
        try:
            result = getattr(import_module(module_name), attr)()
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            _log.warning("%s_stop_failed: %s", name, exc)
    # maistro-server external interaction gateway (#2724)
    try:
        if MAISTRO_INTERACTIONS_AVAILABLE and configure_maistro_gateway is not None:
            configure_maistro_gateway(None)
            configure_maistro_principal_verifier(None)
    except Exception as exc:
        _log.warning("maistro_interactions_gateway_shutdown_failed: %s", exc)
    try:
        await close_oauth_login_service()
    except Exception as exc:
        _log.warning("oauth_login_stop_failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    import asyncio
    import logging as _logging

    from services.audit_bridge import bind_audit_event_loop
    from settings_defaults import apply_default_settings_if_needed

    from maistro.security.transport import assert_session_transport_is_safe

    _lifespan_log = _logging.getLogger("hive.lifespan")
    bind_audit_event_loop(asyncio.get_running_loop())

    # Before anything else, and deliberately NOT inside a try/except (#369).
    # Every other start-up step below degrades on failure, because a Conductor
    # without a design service is still a Conductor. A Conductor that will send
    # its session cookie over plaintext is not a degraded Conductor; it is one
    # whose sessions any network in the path can lift. This raises and the
    # process does not come up.
    #
    # A warning would not do. A warning about a cookie is read once, by whoever
    # ran the container, in a log nobody keeps.
    _settings = get_settings()
    # Seed before any startup service can make an HTTP request. This path also
    # runs when the embedded core bridge is disabled or degrades to its stub,
    # so a configured private gateway never depends on Container construction
    # to become reachable (#285).
    _seed_outbound_policy(_settings)
    assert_session_transport_is_safe(
        cookie_secure=_settings.session_cookie_secure,
        allow_insecure_transport=_settings.allow_insecure_transport,
        profile="hive-conductor",
    )

    # The state database owns provisioned accounts, sessions, settings, and
    # registration policy. A startup failure must stop the API rather than
    # rebinding those security-critical surfaces to a fresh in-memory registry.
    await foundation_service.start_foundation(get_settings())
    apply_default_settings_if_needed()
    try:
        await engine_service.start_engine(get_settings())
    except Exception as exc:
        _lifespan_log.warning("engine_start_failed: %s", exc, exc_info=True)
    try:
        # #840: the product roster is a projection of the canonical manifest
        # roster, re-materialized on EVERY boot in non-demo, non-POC modes --
        # the store is durable, so a when-empty seed branch could neither
        # re-materialize it nor reap stale rows. Fail-closed: a roster that
        # cannot be built leaves NO rows and logs loudly; the fabricated demo
        # rows are demo-mode-only and never substitute for it.
        from services.agent_materialization import materialize_boot_roster

        await materialize_boot_roster(get_settings(), engine_service.get_engine().agent_port)
    except Exception as exc:
        _lifespan_log.error("agent_roster_materialization_failed: %s", exc, exc_info=True)
    # maistro-server external interaction gateway (#2724)
    # Configure the gateway and principal verifier after the engine is ready.
    # The gateway uses the engine's pg_pool for durable invite storage.
    try:
        if MAISTRO_INTERACTIONS_AVAILABLE and configure_maistro_gateway is not None:
            from services.external_principal_verifier import (
                create_oauth_external_principal_verifier,
            )

            from maistro.graph.durable_runs.interaction import (
                ExternalCanonicalSettlement,
            )
            from maistro.interactions import ExternalInteractionGateway
            from maistro.interactions.pg_store import PgInteractionInviteStore

            engine = engine_service.get_engine()
            pg_pool = engine.pg_pool
            graph_run_store = engine.graph_run_store
            canonical = (
                ExternalCanonicalSettlement(graph_run_store)
                if graph_run_store is not None
                else None
            )
            if pg_pool is not None:
                gateway = ExternalInteractionGateway(
                    PgInteractionInviteStore(pg_pool),
                    canonical=canonical,
                )
            else:
                # Fall back to in-memory store if no pg_pool (demo/SQLite mode)
                from maistro.interactions import InMemoryInteractionInviteStore

                gateway = ExternalInteractionGateway(
                    InMemoryInteractionInviteStore(),
                    canonical=canonical,
                )
            configure_maistro_gateway(gateway)
            configure_maistro_principal_verifier(create_oauth_external_principal_verifier())
            _lifespan_log.info("maistro_interactions_gateway_configured")
    except Exception as exc:
        _lifespan_log.warning("maistro_interactions_gateway_failed: %s", exc, exc_info=True)
    try:
        from services.design_service import start_design_service

        await start_design_service(get_settings())
        from services.design_preview import init_design_preview_service
        from services.design_render import init_design_render_service

        init_design_preview_service()
        init_design_render_service()
        _lifespan_log.info("Design preview and render services initialized")
    except Exception as exc:
        _lifespan_log.warning("design_service_start_failed: %s", exc, exc_info=True)
    try:
        from services.scheduler import start_scheduler

        start_scheduler()
    except Exception as exc:
        _lifespan_log.warning("scheduler_start_failed: %s", exc, exc_info=True)
    try:
        # #1823: a crash between the Goal and brief writes (or after the
        # durable commit but before its response) leaves a resumable commit
        # record behind. Recovery is deterministic — the record carries the
        # pre-minted identities — so startup completes each interrupted pair
        # instead of leaving a half-complete intake behind.
        from services.brief_commit import recover_pending_commits

        recovered = await recover_pending_commits()
        if recovered:
            _lifespan_log.info(
                "brief_commit_recovery: %d interrupted commit(s) resumed",
                len(recovered),
            )
    except Exception as exc:
        _lifespan_log.warning("brief_commit_recovery_failed: %s", exc, exc_info=True)
    try:
        # SPEC-080126-9e42: the episodic decay cadence. A process-lifetime task,
        # not a /v1/schedules record — decay is a system cadence and should live
        # exactly as long as the process does.
        from services.memory_decay import start_memory_decay

        await start_memory_decay(get_settings())
    except Exception as exc:
        _lifespan_log.warning("memory_decay_start_failed: %s", exc, exc_info=True)
    try:
        from services.evolution import start_evolution

        await start_evolution()
    except Exception as exc:
        _lifespan_log.warning("evolution_start_failed: %s", exc, exc_info=True)
    yield
    await _shutdown_background_services()
    await engine_service.stop_engine()
    await foundation_service.stop_foundation()


async def unhandled_exception_handler(request: Request, exc: Exception) -> Response:
    """A 500 must still carry the request id every other response does (#1063).

    With no handler registered for this, an unhandled exception propagates
    past `RequestIDMiddleware` (its `call_next` raises rather than
    returning a response), straight to Starlette's outer
    `ServerErrorMiddleware` -- which builds the 500 with no knowledge of
    the id at all, exactly when a caller most needs it to report the
    failure. The body/status is Starlette's own unhandled-exception
    default (`PlainTextResponse("Internal Server Error", 500)`); only the
    header is new. Module-level (not nested in `create_app()`) so a test
    can exercise it against an isolated app, independent of the shared
    production `app` singleton and whatever order other test files touch it.
    """
    from starlette.responses import PlainTextResponse

    request_id = getattr(request.state, "request_id", "")
    logging.getLogger("hive").exception(
        "unhandled_exception: %s", exc, extra={"request_id": request_id}
    )
    response = PlainTextResponse("Internal Server Error", status_code=500)
    if request_id:
        response.headers[REQUEST_ID_HEADER] = request_id
    return response


def create_app() -> FastAPI:
    configure_logging()
    # docs_url=None retires FastAPI's default docs page, which loads Swagger UI
    # from jsdelivr and inlines its bootstrap script — both refused by the
    # enforced CSP, leaving a blank page full of violations (#1425).
    # routes/api_docs serves the reference from vendored first-party assets
    # under the unchanged policy instead; `/redoc` keeps FastAPI's default.
    # #2671: the OpenAPI title is the product's self-declared name (served at
    # /openapi.json and baked into the frontend's generated client) — it ships
    # the owner-ratified orchestra vocabulary, not the retired bee branding.
    app = FastAPI(title="Maistro Conductor", version="0.9.0", lifespan=lifespan, docs_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # Response headers a browser client may actually read (#1063): without
        # this, `response.headers` in browser JS only exposes the
        # CORS-safelisted set, so a server-generated X-Request-ID would have
        # been sent and then invisible to any cross-origin caller that didn't
        # supply its own -- the same hazard maistro-server's own CORS config
        # already names for this exact header.
        expose_headers=[REQUEST_ID_HEADER],
    )
    app.add_middleware(RequestLogMiddleware)
    # Privilege boundary — added before Auth so Auth wraps it and the
    # principal is known when a path-level privilege check runs. Today the
    # policy table is empty and the middleware passes through; installing the
    # seam now means the first admin-path restriction is a table entry, not an
    # application rewiring (#63, the disposition root this fulfils).
    app.add_middleware(PrivilegeMiddleware)
    app.add_middleware(AuthMiddleware)

    # Request correlation — wraps Auth/Privilege/RequestLog/CORS and the route
    # handler, so a request id is bound onto the canonical execution context
    # (#1063) before any of them run: forwarding to maistro-server's own
    # /tasks call, and everything the handler logs, can see it. Missing,
    # invalid, or duplicate `X-Request-ID` values become a fresh server id
    # (see `maistro.observability.middleware`), never an unvalidated pass-through.
    app.add_middleware(RequestIDMiddleware)

    # API version negotiation (ADR-076) — the same maistro-core middleware
    # maistro-server wires: the negotiated version is selected by Accept
    # media type / api_version query / api_version JSON body field, the
    # default is advertised on every response, and an unsupported selector
    # is a 406 that never reaches a route handler. Infrastructure paths
    # (health, docs) pass through untouched. Added before the security
    # headers so it stays inside them: even a 406 carries the header set.
    app.add_middleware(
        VersionNegotiationMiddleware,
        versions=API_VERSIONS,
        default_version=DEFAULT_API_VERSION,
        skip_prefixes=("/health", "/docs", "/redoc", "/openapi.json"),
    )

    # Security headers — the true outermost middleware (added last), so
    # headers land on every response, including early rejections from the
    # middlewares added above (e.g. 401s from AuthMiddleware).
    app.add_middleware(SecurityHeadersMiddleware)

    # The 503 contract belongs to the settings *record*, not to one router.
    # `routes/settings.py` translated it locally, so `/v1/capabilities` — which
    # persists the same record — returned an unclassified 500 for the identical
    # failure. Translated once here so every caller of `settings_store.save`
    # gets the documented status, rather than each router remembering to.
    @app.exception_handler(SettingsPersistenceError)
    async def _settings_not_persisted(
        _request: Request, exc: SettingsPersistenceError
    ) -> JSONResponse:
        logging.getLogger("hive.settings_store").error("settings write not confirmed: %s", exc)
        return JSONResponse(
            status_code=503, content={"detail": f"settings were not persisted: {exc}"}
        )

    app.add_exception_handler(Exception, unhandled_exception_handler)

    app.include_router(health.router)
    # The API reference and its vendored assets (#1425). Public like FastAPI's
    # default /docs was: AuthMiddleware gates only /v1/ and names /docs public.
    app.include_router(api_docs.router)
    app.include_router(auth.router, prefix="/v1/auth")
    app.include_router(credentials.router, prefix="/v1/credentials")
    app.include_router(install.router, prefix="/v1/install")
    app.include_router(providers.router, prefix="/v1/providers")
    app.include_router(chat.router, prefix="/v1/chat")
    app.include_router(hitl.router, prefix="/v1/hitl")
    # The invitee's own door onto an external interaction invitation (#2713).
    # Authenticated like every other /v1/ route; the invitation token is a
    # header/body credential, never a URL segment. Mounted under the
    # already-reviewed /v1/auth identity surface rather than its own top-level
    # prefix: a new authenticated-only /v1/{segment} mount needs an exemption
    # whose grant must land before the prefix ships (#53 AC-P2), and the door
    # is exactly the verified-identity, no-elevation class /v1/auth already
    # carries (invitees hold no platform permission by design). Its POST is
    # named by its own scripts/check_enumerations.ROUTE_EXEMPT entry.
    app.include_router(interaction_access.router, prefix="/v1/auth/interaction-access")
    app.include_router(missions.router, prefix="/v1/tasks")
    app.include_router(schedules.router, prefix="/v1/schedules")
    app.include_router(skills.router, prefix="/v1/skills")
    app.include_router(agents.router, prefix="/v1/agents")
    app.include_router(program.router, prefix="/v1/program")
    # Project onboarding wizard (intake → scan → deploy). Distinct from
    # maistro.projects Workspace/Project *scope* — see disposition
    # hive-project-onboarding. Router already declares prefix=/v1/projects.
    app.include_router(projects.router)
    app.include_router(work_items.router, prefix="/v1/work-items")
    app.include_router(backlog.router)
    app.include_router(workspaces.router, prefix="/v1/workspaces")
    # Canonical Project tabs (#2553): the same /v1/workspaces prefix keeps the
    # route-permissions ledger row (workspaces.write mutations) authoritative;
    # router declares the rest of the path itself.
    app.include_router(workspace_projects.router)
    app.include_router(attention.router, prefix="/v1/workspaces")
    # Interaction management (#2722 A9): the same /v1/workspaces prefix as
    # Attention, so no new route-permissions prefix is introduced. Reads are
    # the HITL walk's authorization; the only mutation here is an idempotent
    # reminder request — settlement/reassign/cancel stay on their canonical
    # doors.
    app.include_router(interactions.router, prefix="/v1/workspaces")
    app.include_router(discovery.router, prefix="/v1/workspaces")
    # Workspace Home (#1048): same /v1/workspaces prefix as Attention, so the
    # route-permissions registry's existing entry covers it — no new prefix,
    # no new exemption.
    app.include_router(home.router, prefix="/v1/workspaces")
    # Shared composition runtime (#2554): Home granular controls and Project
    # host compositions. Same /v1/workspaces prefix and membership gates as
    # the Home router — no new prefix, no new exemption. Both routers write
    # through the ONE `services.home_layouts` authority: project_widgets
    # (#2556) owns the Project composition GET/PUT/pin and the Agent's
    # /adaptive + preferences doors, while this router adds the granular
    # Project controls (add/configure/move/resize/remove/widget-data), the
    # Home granular controls and the /adaptive/compose alias. Neither router
    # registers a path the other does.
    app.include_router(project_widgets.router, prefix="/v1/workspaces")
    app.include_router(composition.router, prefix="/v1/workspaces")
    app.include_router(mcp.router, prefix="/v1/mcp")
    app.include_router(cli.router, prefix="/v1/cli")
    app.include_router(containers.router, prefix="/v1/containers")
    app.include_router(memory.router, prefix="/v1/memory")
    app.include_router(profile.router, prefix="/v1/profile")
    app.include_router(settings_r.router, prefix="/v1/settings")
    app.include_router(capabilities.router, prefix="/v1/capabilities")
    app.include_router(harness.router, prefix="/v1/harness")
    app.include_router(voice.router, prefix="/v1/voice")
    app.include_router(ws.router, prefix="/v1/ws")
    app.include_router(setup.router, prefix="/v1/setup")
    app.include_router(setup_checklist.router, prefix="/v1/setup-checklist")
    app.include_router(widgets.router, prefix="/v1/widgets")
    app.include_router(dags.router, prefix="/v1/dags")
    app.include_router(dashboard_layout.router)
    app.include_router(dag_runs.router, prefix="/v1/dag-runs")
    # M3 #65: the Goal-centric inspection layer, mounted under the already-
    # declared /v1/workspaces prefix (the Home #1048 / Attention #1049 mount)
    # rather than a new /v1/goals prefix the route-permission registry would
    # have to re-review. Read-only — runs listed, identified, and controlled
    # only through the /v1/dag-runs seam above, so the Goal view can never
    # become a second run or Goal authority.
    app.include_router(goals.router, prefix="/v1/workspaces")
    # Phase 5 Signal #4: thumbs feedback piggybacks on /v1/dag-runs path
    # space so the SSE stream + feedback live together for the client.
    app.include_router(feedback.router, prefix="/v1/dag-runs")
    # Phase 5 Signal #5 — per-node latency + token aggregates. NOTE: a
    # separate prefix is needed because /v1/dag-runs/{run_id} would
    # otherwise greedily match /v1/dag-runs/metrics as run_id="metrics".
    app.include_router(metrics_r.router, prefix="/v1/dag-metrics")
    # Phase 5 Signal #3: eval-judge is an INTERNAL maistro agent
    # (LiteLLM-backed, NOT a Claude Code subagent). Endpoints expose the
    # verdict store + a manual trigger.
    app.include_router(eval_judge.router, prefix="/v1/eval-judge")
    # Phase 6 — optimizer endpoints (auto-apply gated by edit_lock; propose
    # surfaces for user accept/reject).
    app.include_router(optimizer_r.router, prefix="/v1/optimizer")
    # Phase 7 — topology variant comparison.
    app.include_router(topology.router, prefix="/v1/topology")
    app.include_router(messages.router, prefix="/v1/messages")
    # #1049 MERGE: Attention projects unread messages without gaining a
    # retirement-ledger importer edge on routes.messages / stores.messages —
    # main already imports both; wire the list door here.
    from services import attention as attention_service

    attention_service.set_message_rows_provider(messages.list_messages)
    app.include_router(audit.router, prefix="/v1/audit")
    app.include_router(quotas.router, prefix="/v1/quotas")
    # Referral credit settlement — authoritative commercial ledger (#2723).
    # Distinct from the provider quota panel; kept outside core graph runtime.
    app.include_router(referrals.router, prefix="/v1/referrals")
    # Perceived-load telemetry collector (#1420). The route exists even when
    # ingest is disabled so an enabled client gets a bounded 202 instead of a
    # 404 churn loop; services/rum_store.py decides whether anything is kept.
    app.include_router(rum.router, prefix="/v1/rum")
    # The ingest handler reads its body manually (byte cap before parsing),
    # so the OpenAPI document needs the router's help to keep describing it;
    # without this the generated client types silently lose the contract
    # (#1048 drift gate).
    rum.ensure_openapi_contract(app)
    # Optional feature slices degrade explicitly: a missing dependency may keep
    # the base API available, but it must never make an entire route family
    # disappear without an actionable startup log.
    _include_optional_router(app, "routes.design", prefix="/v1")
    _include_optional_router(app, "routes.canvas")
    _include_optional_router(app, "routes.evolution", prefix="/v1/evolution")
    _include_optional_router(app, "routes.rsi", prefix="/v1/rsi")

    # maistro-server external interaction gateway (#2724)
    # Mounted at /v1 to match maistro-server's API_V1_PREFIX.
    # Member routes (/v1/workspaces/{workspace_id}/invites) require
    # maistro-server auth and will 401 in hive-conductor; external routes
    # (/v1/interactions/external/*) work with X-External-Proof header.
    if MAISTRO_INTERACTIONS_AVAILABLE and maistro_interactions_router is not None:
        app.include_router(maistro_interactions_router, prefix="/v1")

    if STATIC_DIR.is_dir():
        from starlette.responses import FileResponse

        static_root = STATIC_DIR.resolve()

        # Out of the schema: it is not an API, and listing it would make the
        # OpenAPI document (and `frontend/src/api/types.gen.ts`) depend on
        # whether the frontend happens to be built.
        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str):
            # Do not return the SPA shell for unknown API paths (avoids JSON parse errors in the UI).
            if full_path.startswith("v1/"):
                from starlette.responses import JSONResponse

                return JSONResponse(status_code=404, content={"detail": "Not Found"})
            # SECURITY: this route is UNAUTHENTICATED — AuthMiddleware only gates
            # paths starting with "/v1/" (middleware/auth.py), and this catch-all
            # matches everything else. So `full_path` is fully attacker-controlled
            # and must be contained to static_root before anything is served.
            #
            # Containment cannot be done by inspecting the string: `Path.__truediv__`
            # DISCARDS the left operand when the right one is absolute, so
            # `STATIC_DIR / "/etc/passwd"` is `/etc/passwd` — no dot-segments needed,
            # and the "v1/" guard above never fires for such a path. `..` traversal
            # is the other half. resolve() collapses both (and any symlink escape),
            # and is_relative_to() is the actual boundary check.
            # Two boundary checks on purpose: the normalized string check is
            # the containment a scanner can follow, and `resolve()` closes the
            # symlink escape the string check cannot see.
            root_text = os.path.normpath(str(static_root))
            candidate = os.path.normpath(os.path.join(root_text, full_path))
            if candidate.startswith(root_text + os.sep):
                fp = Path(candidate).resolve()
                if fp.is_relative_to(static_root) and fp.is_file():
                    return FileResponse(fp)
            return FileResponse(static_root / "index.html")

    return app


app = create_app()
