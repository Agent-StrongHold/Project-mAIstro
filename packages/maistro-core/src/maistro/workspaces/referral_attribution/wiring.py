"""Selecting the referral-attribution store the deployment actually has (#2717).

Follows the Goal/campaign rule (``maistro.goals.wiring``): the store rides the
database the deployment already selected, and a deployment that cannot honour
durability is told so loudly instead of silently losing referral provenance on
restart. A PostgreSQL pool always selects the durable
``PgReferralAttributionStore`` — creating the migration-076 table at wiring
(``ensure_referral_attribution_schema``, the event stores' "wiring creates the
schema it needs" contract) — never an in-process store that only looks the
same. SQLite selects its twin over the same aiosqlite pool the rest of the
SQLite backend uses; no database at all selects the in-memory reference with a
warning naming the cost.

The durable records back downstream commercial-adoption decisions (#2723
settlement), so provenance that dies with the process is not the durable
attribution the M7 epic asks for.
"""

from __future__ import annotations

import logging
from typing import Any

from maistro.workspaces.referral_attribution.pg_store import REFERRAL_ATTRIBUTION_PG_TABLES
from maistro.workspaces.referral_attribution.store import (
    InMemoryReferralAttributionStore,
    ReferralAttributionStore,
)

logger = logging.getLogger(__name__)

__all__ = ["REFERRAL_ATTRIBUTION_PG_TABLES", "wire_referral_attribution_store"]


async def wire_referral_attribution_store(
    conn: Any,
    *,
    pg_pool: Any = None,
) -> ReferralAttributionStore:
    """Return the referral-attribution store on the deployment's database.

    ``conn`` is the aiosqlite pool the SQLite tier shares, ``pg_pool`` the
    asyncpg pool when the deployment selected PostgreSQL. A supplied pool
    always selects PostgreSQL; a database missing the migration-076 table gets
    it created at wiring rather than a startup refusal. Only deployments
    without a PostgreSQL pool may select SQLite or memory.
    """
    if pg_pool is not None:
        from maistro.workspaces.referral_attribution.pg_store import (
            PgReferralAttributionStore,
            ensure_referral_attribution_schema,
        )

        await ensure_referral_attribution_schema(pg_pool)
        return PgReferralAttributionStore(pg_pool)
    if conn is not None:
        from maistro.workspaces.referral_attribution.sqlite_store import (
            SqliteReferralAttributionStore,
        )

        store = SqliteReferralAttributionStore(conn)
        await store.ensure_schema()
        return store
    logger.warning(
        "No database is available, so referral attribution records are in-process "
        "and lost on restart. Run with a database URL so referral provenance "
        "persists (#2717)."
    )
    return InMemoryReferralAttributionStore()
