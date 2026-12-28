"""Select the Proposal store on the database the deployment already owns.

Same rule as ``maistro.goals.wiring`` and ``maistro.users.wiring``: a supplied
PostgreSQL pool always selects PostgreSQL; otherwise a shared aiosqlite
connection selects SQLite; only a deployment with neither gets the in-memory
reference, with a warning that Proposal history will be lost on restart.
"""

from __future__ import annotations

import logging
from typing import Any

from maistro.graph.proposals import InMemoryProposalStore, ProposalStore

logger = logging.getLogger(__name__)


async def wire_proposal_store(
    conn: Any,
    *,
    pg_pool: Any = None,
) -> ProposalStore:
    """Return the Proposal store on the deployment's selected backend."""
    if pg_pool is not None:
        from maistro.graph.pg_proposals import PgProposalStore, ensure_proposal_schema

        await ensure_proposal_schema(pg_pool)
        return PgProposalStore(pg_pool)
    if conn is not None:
        from maistro.graph.sqlite_proposals import SqliteProposalStore

        store = SqliteProposalStore(conn)
        await store.ensure_schema()
        return store
    logger.warning(
        "No database is available, so Graph Proposals are in-process and lost on "
        "restart. Run with a database URL so optimization history persists."
    )
    return InMemoryProposalStore()


__all__ = ["wire_proposal_store"]
