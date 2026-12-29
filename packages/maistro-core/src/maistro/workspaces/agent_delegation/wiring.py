"""Selecting the Workshop Agent grant store the deployment actually has (#2882).

Follows the referral-attribution rule (``maistro.workspaces.referral_attribution.wiring``,
#2717): the store rides the database the deployment already selected, and a
deployment that cannot honour durability is told so loudly instead of silently
forgetting delegations on restart. A PostgreSQL pool always selects the durable
``PgWorkshopAgentGrantStore`` — creating the
``canonical_workshop_agent_grants`` table at wiring (``ensure_schema``, the
event stores' "wiring creates the schema it needs" contract) — never an
in-process store that only looks the same. SQLite selects its twin over the
same aiosqlite pool the rest of the SQLite backend uses; no database at all
selects the in-memory reference with a warning naming the cost. A persistence
failure (schema creation refusing) propagates: it is never downgraded to the
in-memory store, because an authority that forgets its own revocations is not
the delegated authority #2882 asks for.

Grants are admission authority, not execution: the canonical Run admission
seam (``maistro.runs.store_boundary.RunStoreBoundary``) re-decides every
delegated admission and resumption against the store returned here, and the
Workspace ADMINISTER checks live inside the store itself so no caller — HTTP
or otherwise — can grant authority it does not hold.
"""

from __future__ import annotations

import logging
from typing import Any

from maistro.workspaces.agent_delegation.store import (
    InMemoryWorkshopAgentGrantStore,
    WorkshopAgentGrantStore,
)

logger = logging.getLogger(__name__)

__all__ = ["wire_workshop_agent_grant_store"]


async def wire_workshop_agent_grant_store(
    conn: Any,
    *,
    pg_pool: Any = None,
    workspace_store: Any,
    event_store: Any = None,
) -> WorkshopAgentGrantStore:
    """Return the Workshop Agent grant store on the deployment's database.

    ``conn`` is the aiosqlite pool the SQLite tier shares, ``pg_pool`` the
    asyncpg pool when the deployment selected PostgreSQL, ``workspace_store``
    the canonical Workspace store the grant/revoke ADMINISTER checks
    re-decide against, and ``event_store`` the canonical EventStore the audit
    envelopes append to (``None`` means the deployment publishes no audit
    events yet — the grant lifecycle itself still enforces). A supplied pool
    always selects PostgreSQL; a database missing the grants table gets it
    created at wiring rather than a startup refusal. Only deployments without
    a PostgreSQL pool may select SQLite or memory, and memory only with the
    loud warning below.
    """
    if pg_pool is not None:
        from maistro.workspaces.agent_delegation.pg_store import PgWorkshopAgentGrantStore

        pg_store = PgWorkshopAgentGrantStore(
            pg_pool,
            workspace_store=workspace_store,
            event_store=event_store,
        )
        await pg_store.ensure_schema()
        await pg_store.revoke_legacy()
        return pg_store
    if conn is not None:
        from maistro.workspaces.agent_delegation.sqlite_store import (
            SqliteWorkshopAgentGrantStore,
        )

        sqlite_store = SqliteWorkshopAgentGrantStore(
            conn,
            workspace_store=workspace_store,
            event_store=event_store,
        )
        await sqlite_store.ensure_schema()
        await sqlite_store.revoke_legacy()
        return sqlite_store
    logger.warning(
        "No database is available, so Workshop Agent delegation grants are "
        "in-process and lost on restart: a granted agent loses its authority "
        "and a revoked one regains none, but delegations made before the "
        "restart must be re-granted. Run with a database URL so delegated "
        "authority persists (#2882)."
    )
    return InMemoryWorkshopAgentGrantStore(
        workspace_store=workspace_store,
        event_store=event_store,
    )
