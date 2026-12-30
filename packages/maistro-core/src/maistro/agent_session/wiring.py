"""Select the Agent session store on the database the deployment already owns.

A supplied PostgreSQL pool selects PostgreSQL. Otherwise a shared aiosqlite
connection selects SQLite. With neither, the in-memory reference is used and
a warning says session state will be lost on restart.
"""

from __future__ import annotations

import logging
from typing import Any

from maistro.agent_session.store import AgentSessionStore, InMemoryAgentSessionStore

logger = logging.getLogger(__name__)


async def wire_agent_session_store(
    conn: Any,
    *,
    pg_pool: Any = None,
) -> AgentSessionStore:
    """Return the Agent session store on the deployment's selected backend."""
    if pg_pool is not None:
        from maistro.agent_session.pg_store import (
            PgAgentSessionStore,
            ensure_agent_session_schema,
        )

        await ensure_agent_session_schema(pg_pool)
        return PgAgentSessionStore(pg_pool)
    if conn is not None:
        from maistro.agent_session.sqlite_store import SqliteAgentSessionStore

        store = SqliteAgentSessionStore(conn)
        await store.ensure_schema()
        return store
    logger.warning(
        "No database is available, so Agent sessions are in-process and lost on restart. "
        "Run with a database URL so conversation state persists."
    )
    return InMemoryAgentSessionStore()


__all__ = ["wire_agent_session_store"]
