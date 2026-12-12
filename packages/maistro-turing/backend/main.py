"""Turing backend FastAPI entrypoint.

A small, standalone service that imports the maistro_turing library and exposes
the live/admin/chat surface for the Turing self-model frontend. Distinct from
hive-conductor; runs on its own port (default 8120).

Two auth lanes (see middleware/auth.py): human session cookies for the dashboard
/ feed / chat / admin, and a narrowly-scoped Turing-internal service key for
Turing's own producers to publish artifacts.

The cognitive surface (chat execution, producer publishing, self-model
mutation) is dormant by default: the #54 owner ruling of 2026-12-01 disables
it until the M5 future-cognitive-runtime ADR is accepted, and the disable is
enforced at the route seam (dormancy.require_cognition_enabled), not merely
in the UI or by omitting the deployment. Reads, probes, and auth keep
serving while dormant.
"""

from __future__ import annotations

import logging

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from maistro.security.composition import build_canonical_security_dependencies

from .config import (
    TURING_SERVICE_NAME,
    build_registry,
    cognition_enabled,
    cors_origins,
)
from .dormancy import require_cognition_enabled
from .execution import reset_execution_plane
from .middleware.auth import TuringAuthMiddleware
from .routes import admin, auth, chat, feed, health, state
from .security import TuringInboundSecurity, TuringInboundSecurityMiddleware
from .state import reset_state

logger = logging.getLogger("turing.backend")


def create_app(*, inbound_security: TuringInboundSecurity | None = None) -> FastAPI:
    # The application root receives the shared canonical detector and audit
    # sink. A missing composition is a startup failure, never an allow-all.
    if inbound_security is None:
        dependencies = build_canonical_security_dependencies()
        inbound_security = TuringInboundSecurity(
            warden=dependencies.warden,
            audit_log=dependencies.audit_log,
        )
    reset_state(inbound_security=inbound_security)
    # The execution plane is part of the same composition root as the HTTP
    # boundary; direct service callers cannot obtain an unguarded plane.
    reset_execution_plane(inbound_security=inbound_security)
    # The service identity is part of the same composition root: with no
    # explicitly configured key, build_registry() raises and the backend
    # never starts (#858). The registry rides on app.state so readiness can
    # report identity status without a second authority.
    registry = build_registry()
    app = FastAPI(title="Turing Backend", version="0.9.0")
    app.state.turing_security = inbound_security
    app.state.turing_service_registry = registry
    logger.info(
        "turing service identity configured: %s (scopes bounded by the "
        "TURING_INTERNAL_SCOPES route allowlist)",
        TURING_SERVICE_NAME,
    )
    logger.info(
        "turing cognitive surface: %s (#54 dormancy gate enforced at the route seam)",
        "active" if cognition_enabled() else "dormant",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Add the boundary first so auth is the outer middleware: identity is
    # established before protected content is scanned.
    app.add_middleware(TuringInboundSecurityMiddleware, security=inbound_security)
    app.add_middleware(TuringAuthMiddleware, registry=registry)

    app.include_router(health.router)
    app.include_router(auth.router, prefix="/v1/auth")
    app.include_router(state.router, prefix="/v1/state")
    app.include_router(feed.router, prefix="/v1/feed")
    # The chat router is the execution surface the #54 ruling disables: the
    # mount itself carries the dormancy gate, so the surface cannot be
    # served ungated by any composition that mounts it.
    app.include_router(
        chat.router,
        prefix="/v1/chat",
        dependencies=[Depends(require_cognition_enabled)],
    )
    app.include_router(admin.router, prefix="/v1/admin")

    return app


app = create_app()
