"""Health check endpoints — startup, liveness, and readiness probes."""

from __future__ import annotations

import asyncio
import os
import time
from typing import Annotated, Any, Literal

import asyncpg
from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel

import maistro.agents.circuit_breaker as circuit_breaker
from maistro.config.settings import Settings, get_settings
from maistro.http import shared_client_stats
from maistro.security.container_limits import CGROUP_V2_ROOT, read_effective_container_limits
from maistro_server.api.auth import auth_enabled, resolve_principal, security_scheme
from maistro_server.startup import StartupPhase, get_startup_phase

router = APIRouter(tags=["health"])

_start_time = time.monotonic()

CGROUP_ROOT = CGROUP_V2_ROOT


class ProbeResult(BaseModel):
    status: str  # "ok" or "error"
    latency_ms: float = 0
    detail: str = ""


class StartupHealthResponse(BaseModel):
    status: Literal["ok", "starting", "failed"]
    startup_complete: bool


class DetailedHealthResponse(BaseModel):
    status: str  # "ok", "degraded", "unhealthy"
    uptime_seconds: float
    service: str
    version: str
    checks: dict[str, ProbeResult]
    effective_resource_policy: dict[str, int | float | bool]
    container_limits: dict[str, int | float | str] | None
    strike_tracker: dict[str, str | bool]
    persistence: dict[str, dict[str, str | bool]]


def _run_concurrency_ceilings(settings: Settings) -> dict[str, int | None]:
    """The effective root-Run ceilings every RunStore enforces (#1182).

    Rides the admin payload beside `effective_resource_policy` rather than
    inside it: the opt-in system-wide ceiling has no numeric baseline to be
    weakenable against, so `None` is the honest value — and the policy dict
    carries only the governed floors. Assembled into the response payload
    (which has `response_model=None`) rather than declared as another model
    field, which vulture would score as dead code for exactly the reason this
    endpoint exists: a field only serialization reads is invisible to it.
    """
    return {
        "per_principal": settings.max_active_root_runs_per_principal,
        "per_workspace": settings.max_active_root_runs_per_workspace,
        "system": settings.max_active_root_runs_system,
    }


async def _admin_diagnostics_authorized(
    credentials: HTTPAuthorizationCredentials | None, settings: Settings
) -> bool:
    """Detailed readiness diagnostics are operational configuration (#365).

    They are served only when API auth is enabled and the caller presents a
    valid admin-scoped token. Anonymous or lower-scoped probes — and any probe
    against an auth-disabled deployment, where no authorization decision can
    be made at all — get the minimal status-only contract. The #72 durability
    facts (backend/durable per store family) ride the same gate: they are
    operator diagnostics, not public surface.
    """
    if not auth_enabled(settings):
        return False
    token = credentials.credentials if credentials is not None else ""
    principal = await resolve_principal(token, settings)
    return principal is not None and principal.is_admin


async def _container_limits_for(
    credentials: HTTPAuthorizationCredentials | None, settings: Settings
) -> dict[str, int | float | str] | None:
    """Deployment capacity helps size a resource-exhaustion attack, and the
    `/health` prefix is public and rate-limit exempt, so only an admin sees it."""
    token = credentials.credentials if credentials is not None else ""
    principal = await resolve_principal(token, settings)
    if principal is None or not principal.is_admin:
        return None
    return read_effective_container_limits(CGROUP_ROOT).as_dict()


def _strike_tracker_diagnostics(container: Any) -> dict[str, str | bool]:
    """Report the configured strike tracker without touching its state."""
    tracker = getattr(container, "strike_tracker", None)
    if tracker is None:
        return {"enabled": False, "backend": "none", "durable": False}
    durable = type(tracker).__name__.startswith("Pg")
    return {"enabled": True, "backend": type(tracker).__name__, "durable": durable}


def _persistence_diagnostics(container: Any) -> dict[str, dict[str, str | bool]]:
    """Describe actual stores, including deliberate process-local fallbacks."""
    stores = {
        "audit": getattr(container, "audit_log", None),
        "elevation": getattr(container, "elevation_store", None),
        "sessions": getattr(container, "session_store", None),
        "strikes": getattr(container, "strike_tracker", None),
        "quota": getattr(container, "quota_tracker", None),
        "learnings": getattr(container, "learning_store", None),
        "usage_log": getattr(container, "usage_log", None),
    }
    result: dict[str, dict[str, str | bool]] = {}
    # A pathless `sqlite://` wires the durable-twin classes over SQLite's
    # in-memory database. The class name alone would call that durable, so
    # the container's recorded disposition decides (#72). Read directly —
    # the field is part of the Container contract, and a defensive getattr
    # string would hide the read from the wiring-reads ratchet.
    memory_backed = container is not None and bool(container.stores_memory_backed)
    for name, store in stores.items():
        backend = type(store).__name__ if store is not None else "none"
        durable = backend.startswith("Pg") or (backend.startswith("Sqlite") and not memory_backed)
        entry: dict[str, str | bool] = {"backend": backend, "durable": durable}
        if backend.startswith("Sqlite") and memory_backed:
            entry["note"] = "pathless sqlite:// runs SQLite in-memory; restart-ephemeral"
        result[name] = entry
    usage_persistence = getattr(container, "usage_log_persistence", None)
    if usage_persistence is not None:
        result["usage_log"]["persistence_backend"] = type(usage_persistence).__name__
        result["usage_log"]["mode"] = "write-behind; flush_usage_log required"
        # The write-behind twin cannot make SQLite's :memory: database survive
        # a restart. Preserve the backend-derived disposition above instead of
        # reporting persistence as durable merely because it exists (#72).
        if not memory_backed:
            result["usage_log"]["durable"] = True
    return result


async def _check_postgres(settings: Settings) -> ProbeResult:
    """Check PostgreSQL connectivity."""
    try:
        conn = await asyncio.wait_for(
            asyncpg.connect(
                host=settings.db.host,
                port=settings.db.port,
                user=settings.db.user,
                password=settings.db.password,
                database=settings.db.name,
            ),
            timeout=3.0,
        )
        await conn.close()
        return ProbeResult(status="ok")
    except Exception as exc:
        return ProbeResult(status="error", detail=str(exc)[:100])


async def _check_docker() -> ProbeResult:
    """Probe Docker daemon availability."""
    t0 = time.monotonic()
    try:
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "info",
            "--format",
            "{{.ServerVersion}}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
        latency = (time.monotonic() - t0) * 1000
        if proc.returncode == 0:
            return ProbeResult(status="ok", latency_ms=round(latency, 1))
        return ProbeResult(
            status="error", latency_ms=round(latency, 1), detail="docker info failed"
        )
    except FileNotFoundError:
        return ProbeResult(status="error", detail="docker binary not found")
    except TimeoutError:
        return ProbeResult(status="error", detail="docker probe timed out")
    except Exception as exc:
        return ProbeResult(status="error", detail=str(exc)[:200])


@router.get("/health")
async def health_check() -> dict[str, str]:
    """Minimal public liveness response; diagnostics stay off the public path."""
    return {"status": "ok"}


@router.get("/health/live")
async def liveness() -> dict[str, str]:
    """Unconditional liveness — Kubernetes liveness probe."""
    return {"status": "ok"}


class BuildProvenanceResponse(BaseModel):
    """What this process was built and deployed from (#2673 AC-3)."""

    service: str
    version: str
    build_sha: str


# V103, not ledger debt: FastAPI's decorator registers the handler for
# dispatch, which import scanning cannot see — the same disposition as this
# package's backlog route handlers (api/backlog.py, #2673 exact-debt-ledger).
@router.get("/health/version", response_model=BuildProvenanceResponse)  # noqa: V103
async def build_provenance(request: Request) -> BuildProvenanceResponse:
    """Report the build provenance a UAT session can cite (#2673).

    The staging defect: UAT ran for days against a build context 110 commits
    behind trunk because nothing could answer "which code am I testing?".
    The deployer stamps ``MAISTRO_BUILD_SHA`` with the pinned build context's
    HEAD at deploy time; a process started without that stamp reports
    ``"unknown"`` — honest absence, not a fabricated identity. This is
    provenance, not operational detail: no paths, no topology, no dependency
    state, which is why it is public while the diagnostic payload above stays
    admin-scoped.
    """
    build_sha = os.environ.get("MAISTRO_BUILD_SHA", "").strip()
    return BuildProvenanceResponse(
        service="maistro-server",
        version=request.app.version,
        build_sha=build_sha or "unknown",
    )


@router.get(
    "/health/startup",
    response_model=StartupHealthResponse,
    responses={503: {"model": StartupHealthResponse}},
)
async def startup(request: Request, response: Response) -> StartupHealthResponse:
    """Report whether mandatory lifespan bootstrap has completed."""
    phase = get_startup_phase(request.app)
    if phase is StartupPhase.COMPLETE:
        return StartupHealthResponse(status="ok", startup_complete=True)

    response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    if phase is StartupPhase.FAILED:
        # SECURITY-REVIEW: Never expose the initialization exception or internal paths.
        return StartupHealthResponse(status="failed", startup_complete=False)
    return StartupHealthResponse(status="starting", startup_complete=False)


@router.get("/health/ready", response_model=None)
async def readiness(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security_scheme)],
) -> dict[str, str] | DetailedHealthResponse | JSONResponse:
    """Minimal public readiness response after dependency checks.

    Reconciliation of #365 (public health exposes only liveness/readiness)
    with #1567/#72 (operators can read what the process actually enforces,
    including which stores are durable): the detailed diagnostic payload is
    served only to admin-scoped callers; every other caller gets the
    status-only contract.
    """
    uptime = time.monotonic() - _start_time
    container = getattr(request.app.state, "container", None)
    docker_result = (
        await _check_docker()
        if settings.sandbox.readiness_required
        else ProbeResult(status="ok", detail="Docker sandbox is not required by this deployment")
    )
    postgres_result = await _check_postgres(settings)

    circuit_domains = circuit_breaker.llm_circuits.snapshot()
    unhealthy = [row for row in circuit_domains if row["state"] != "closed"]
    # Domain names are sanitized endpoint x routing target — no credentials.
    # Any open or recovering domain marks the LLM dependency not-ready; the
    # detailed (admin-only) payload names which domain, so an operator can
    # tell a single provider outage from a shared-gateway one.
    _MAX_CIRCUIT_DETAIL = 8
    detail = "all circuits closed" if circuit_domains else "no circuits registered"
    if unhealthy:
        shown = ", ".join(
            f"{row['name']}={row['state']}" for row in unhealthy[:_MAX_CIRCUIT_DETAIL]
        )
        remaining = len(unhealthy) - _MAX_CIRCUIT_DETAIL
        if remaining > 0:
            shown += f"; +{remaining} more"
        detail = f"unhealthy domains: {shown}"
    llm_result = ProbeResult(
        status="ok" if not unhealthy else "error",
        detail=f"circuits={detail}",
    )

    # The outbound pool is a process resource rather than an external
    # dependency, so observing it cannot make readiness fail through a network
    # probe. Surface its live occupancy and configured ceilings so operators can
    # distinguish provider latency from local connection-pool pressure.
    http_stats = shared_client_stats()
    http_pool_result = ProbeResult(
        status="ok",
        detail=(
            f"cached_clients={http_stats['cached_clients']}, "
            f"clients_this_loop={http_stats['clients_this_loop']}, "
            f"max_connections={http_stats['max_connections']}, "
            f"max_keepalive_connections={http_stats['max_keepalive_connections']}"
        ),
    )

    checks = {
        "docker": docker_result,
        "postgres": postgres_result,
        "llm_provider": llm_result,
        "http_pool": http_pool_result,
    }
    all_ok = all(c.status == "ok" for c in checks.values())
    detailed = await _admin_diagnostics_authorized(credentials, settings)
    container_limits = await _container_limits_for(credentials, settings) if detailed else None
    result = (
        DetailedHealthResponse(
            status="ok" if all_ok else "degraded",
            uptime_seconds=round(uptime, 1),
            service="maistro-engine",
            version=request.app.version,
            checks=checks,
            effective_resource_policy=settings.effective_resource_policy().as_dict(),
            container_limits=container_limits,
            strike_tracker=_strike_tracker_diagnostics(container),
            persistence=_persistence_diagnostics(container),
        )
        if detailed
        else None
    )

    if not all_ok:
        if result is not None:
            return JSONResponse(
                content={
                    **result.model_dump(),
                    "run_concurrency_limits": _run_concurrency_ceilings(settings),
                },
                status_code=503,
            )
        # Do not disclose which dependency, policy, or backend failed to an
        # anonymous probe; operators use the secured metrics path instead.
        return JSONResponse(content={"status": "not_ready"}, status_code=503)
    if result is not None:
        return JSONResponse(
            content={
                **result.model_dump(),
                "run_concurrency_limits": _run_concurrency_ceilings(settings),
            }
        )
    return {"status": "ok"}
