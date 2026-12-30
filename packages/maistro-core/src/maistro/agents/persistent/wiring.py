"""Select the PersistentAgent store on the database the deployment already owns.

Same rule as Users, Goals and Workspaces: a supplied PostgreSQL pool always
selects PostgreSQL; otherwise a shared aiosqlite connection selects SQLite;
only a deployment with neither gets the in-memory reference, with a warning
that agent identities will be lost on restart — which is the one loss this
store exists to make impossible (§3.3: restarting the server never creates a
new identity), so the warning says exactly that.

The owner-validating ``UserStore`` is injected, not derived: the wiring
layer that owns the database also owns which User store the agent door
validates against, and the two must answer through the same backend or a
SQLite agent store would be validating owners against an in-memory user
table that says nobody exists.
"""

from __future__ import annotations

import logging
from typing import Any

from maistro.agents.persistent.store import (
    InMemoryPersistentAgentStore,
    PersistentAgentStore,
)
from maistro.users import UserStore

logger = logging.getLogger(__name__)


async def wire_persistent_agent_store(
    users: UserStore,
    conn: Any,
    *,
    pg_pool: Any = None,
) -> PersistentAgentStore:
    """Return the PersistentAgent store on the deployment's selected
    backend, validating owners through the injected canonical User store."""
    if pg_pool is not None:
        from maistro.agents.persistent.pg_store import (
            PgPersistentAgentStore,
            ensure_persistent_agent_schema,
        )

        await ensure_persistent_agent_schema(pg_pool)
        return PgPersistentAgentStore(pg_pool, users)
    if conn is not None:
        from maistro.agents.persistent.sqlite_store import SqlitePersistentAgentStore

        store = SqlitePersistentAgentStore(conn, users)
        await store.ensure_schema()
        return store
    logger.warning(
        "No database is available, so PersistentAgent identities are in-process "
        "and lost on restart — a restart would create new agent identities, the "
        "one outcome spec §3.3 forbids. Run with a database URL so identities persist."
    )
    return InMemoryPersistentAgentStore(users)


__all__ = ["wire_persistent_agent_store"]
