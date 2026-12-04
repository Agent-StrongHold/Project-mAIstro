"""Canonical Project scope store access for composition surfaces (#2554).

One seam between the HTTP layer and the canonical Project tree
(`maistro.projects`, ADR-081426-b1d3): composition hosts authorize their
project through the *same* store the DAG execution scope and Project
membership use — never a second project registry, and never a client-supplied
identity. The indirection exists so tests can substitute the store without
touching the engine singleton, and so an engine that has not finished
booting answers "unavailable" instead of raising mid-request.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("hive.projects_scope")


def project_scope_store_or_unavailable() -> Any | None:
    """The canonical `ProjectScopeStore`, or `None` when it cannot resolve.

    `None` means the caller answers 503 (fail closed, honestly unavailable) —
    it must never mean "treat projects as absent", which would 404 real
    projects during startup and read as an existence oracle in reverse.
    """
    from services.engine import get_engine

    try:
        engine = get_engine()
    except RuntimeError:
        # The engine is not up (yet). Unavailable, not empty.
        logger.info("engine unavailable; canonical project scope store unresolved")
        return None
    store = getattr(engine, "project_scope_store", None)
    if store is None:
        logger.info("engine container has no project scope store wired")
    return store
