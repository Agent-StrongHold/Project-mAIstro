from __future__ import annotations

import logging

from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger("hive.privilege_middleware")

_ADMIN_PATHS: frozenset[str] = frozenset()
_ADMIN_PREFIXES = ("/v1/settings",)


class PrivilegeMiddleware:
    """Placeholder middleware boundary for future path-level privilege checks.

    The class remains installed as an adapter seam even while the current policy
    table is empty, so future settings/admin restrictions can be added without
    changing FastAPI application wiring.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)
