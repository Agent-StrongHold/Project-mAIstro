"""Select the User store on the database the deployment already owns.

Same rule as Goals, Workspaces and Graph Proposals: a supplied PostgreSQL pool
always selects PostgreSQL; otherwise a shared aiosqlite connection selects
SQLite; only a deployment with neither gets the in-memory reference, with a
warning that accounts and settings will be lost on restart.
"""

from __future__ import annotations

import logging
from typing import Any

from maistro.users import InMemoryUserStore, UserStore

logger = logging.getLogger(__name__)


async def wire_user_store(
    conn: Any,
    *,
    pg_pool: Any = None,
) -> UserStore:
    """Return the User store on the deployment's selected backend."""
    if pg_pool is not None:
        from maistro.users.pg_store import PgUserStore, ensure_user_schema

        await ensure_user_schema(pg_pool)
        return PgUserStore(pg_pool)
    if conn is not None:
        from maistro.users.sqlite_store import SqliteUserStore

        store = SqliteUserStore(conn)
        await store.ensure_schema()
        return store
    logger.warning(
        "No database is available, so Users are in-process and lost on restart. "
        "Run with a database URL so accounts and settings persist."
    )
    return InMemoryUserStore()


__all__ = ["wire_user_store"]
