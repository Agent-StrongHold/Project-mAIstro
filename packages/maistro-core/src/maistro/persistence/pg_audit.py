"""PostgreSQL audit log."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.observability.metrics import (
    PostgresFetchRow,
    postgres_table_sample,
    publish_retention_table_health,
    retention_health_probe_due,
)
from maistro.persistence.audit_pages import (
    AUDIT_PAGE_INDEXES,
    AuditPage,
    make_page,
    page_query,
)
from maistro.persistence.decision_evidence import DECISION_COLUMNS, decision_fields, decision_values
from maistro.security.sentinel.signing import SIGNING_KEY_ENV, AuditSigner
from maistro.types.security import AuditEntry

if TYPE_CHECKING:
    import asyncpg

logger = logging.getLogger("maistro.persistence.audit")


_ALLOWED_FILTER_COLUMNS: frozenset[str] = frozenset(
    {
        "user_id",
        "agent_id",
        "org_id",
    }
)

_AUDIT_COLUMNS: tuple[str, ...] = (
    "timestamp",
    "boundary",
    "user_id",
    "org_id",
    "team_id",
    "agent_id",
    "tool_name",
    "verdict",
    "detail",
    "trace_id",
    "request_id",
    "signature",
    "signing_key_id",
    "proof_type",
)
_AUDIT_SELECT = f"SELECT {', '.join(_AUDIT_COLUMNS)} FROM audit_log"

#: The audit table's shape, as the migration chain builds it (005, plus 036's
#: ``org_id``). The bootstrap below creates the table when it is missing so a
#: container can come up against a database that has never run the chain —
#: the same contract ``ensure_event_schema`` gives the durable event stores.
#:
#: The indexes 005 builds are part of that shape, not decoration: ``get_entries``
#: filters ``user_id``/``agent_id`` under a ``timestamp DESC`` order, and a
#: bootstrapped database is never migrated afterwards (see ``ensure_schema``),
#: so an index left out here is missing for the database's whole life.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log (
    id BIGSERIAL PRIMARY KEY,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT now(),
    boundary TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL DEFAULT '',
    org_id TEXT NOT NULL DEFAULT '',
    team_id TEXT NOT NULL DEFAULT '',
    agent_id TEXT NOT NULL DEFAULT '',
    tool_name TEXT,
    verdict TEXT NOT NULL DEFAULT 'allowed',
    detail TEXT NOT NULL DEFAULT '',
    trace_id TEXT NOT NULL DEFAULT '',
    request_id TEXT NOT NULL DEFAULT '',
    signature TEXT NOT NULL DEFAULT '',
    signing_key_id TEXT NOT NULL DEFAULT '',
    proof_type TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_audit_log_timestamp ON audit_log (timestamp);
CREATE INDEX IF NOT EXISTS ix_audit_log_user ON audit_log (user_id, timestamp);
CREATE INDEX IF NOT EXISTS ix_audit_log_agent ON audit_log (agent_id, timestamp);
"""

#: Namespace for the bootstrap advisory lock. Arbitrary but fixed: any two
#: processes bootstrapping the audit table must pick the same number, and no
#: unrelated advisory lock in this database should pick it too. Distinct from
#: the durable-event schema lock, so the two bootstraps never serialise
#: against each other.
_SCHEMA_LOCK_KEY = 0x6D61_6175  # "mau"


class PgAuditLog:
    """PostgreSQL-backed immutable audit log."""

    def __init__(self, pool: asyncpg.Pool, *, signer: AuditSigner | None = None) -> None:
        self._pool = pool
        self.signer = signer or AuditSigner.from_environment()
        if self.signer.ephemeral:
            logger.warning(
                "audit_log signing key is process-generated (%s is unset): decisions written "
                "to this durable store will not verify after this process exits",
                SIGNING_KEY_ENV,
            )

    async def ensure_schema(self) -> None:
        """Create or upgrade the audit table and its proof columns.

        A container wired against a PostgreSQL database that has never run the
        migration chain must still come up: the table is created here when it
        is missing, and the ADR-073 proof columns are added to the databases
        created before signed audit records existed.

        ``CREATE TABLE IF NOT EXISTS`` is idempotent but **not** serialised:
        two workers that both observe the table as absent can both run the
        DDL, and one loses with ``duplicate key value violates unique
        constraint "pg_type_typname_nsp_index"`` rather than a clean no-op.
        A transaction-scoped advisory lock serialises them, exactly as
        ``ensure_event_schema`` does for the durable event stores.

        The page indexes ``audit_pages.page_query`` names are created too, for
        the same reason the SQLite sibling creates them: this database has no
        migration to add them later, and a cursor page without its ordered
        index sorts the whole table on every read.

        The migration chain remains the real path for a managed deployment;
        this is what lets tests and single-command dev runs work without one.
        A database this bootstrap has touched must not be migrated afterwards
        — the chain creates ``audit_log`` itself — which is the same ordering
        constraint the durable event stores already carry.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _SCHEMA_LOCK_KEY)
            await conn.execute(_SCHEMA)
            await conn.execute(
                "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS org_id TEXT NOT NULL DEFAULT ''"
            )
            await conn.execute(
                "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS signature TEXT NOT NULL DEFAULT ''"
            )
            await conn.execute(
                "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS signing_key_id TEXT NOT NULL DEFAULT ''"
            )
            await conn.execute(
                "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS proof_type TEXT NOT NULL DEFAULT ''"
            )
            for name, definition in DECISION_COLUMNS.items():
                await conn.execute(
                    f"ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS {name} {definition}"
                )
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_audit_log_scope ON audit_log (org_id, timestamp)"
            )
            for name, fields in AUDIT_PAGE_INDEXES.items():
                await conn.execute(
                    f"CREATE INDEX IF NOT EXISTS {name} ON audit_log ({', '.join(fields)})"
                )

    @staticmethod
    def _signed_timestamp(entry: AuditEntry) -> datetime:
        """Store the timestamp the signature covers, not the insert time.

        ``audit_log.timestamp`` has a ``now()`` default. Leaving the column to
        that default would silently break verification: every reloaded row would
        differ from the bytes that were signed, no matter how intact the rest of
        the record is.
        """
        timestamp = entry.timestamp
        if timestamp.tzinfo is None:
            return timestamp.replace(tzinfo=UTC)
        return timestamp

    async def log(self, entry: AuditEntry) -> None:
        """Sign and record an audit entry."""
        signed = self.signer.sign(entry)
        async with self._pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO audit_log
                   (boundary, user_id, org_id, team_id, agent_id,
                    tool_name, verdict, detail, trace_id, request_id,
                    action, principal_id, policy_snapshot, payload, decision_signature,
                    signature_key_id, signature_algorithm, signature_public_key, violations,
                    inputs_hash, signature, signing_key_id, proof_type, timestamp)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,
                           $19,$20,$21,$22,$23,$24)""",
                entry.boundary,
                entry.user_id,
                getattr(entry, "org_id", "") or "",
                getattr(entry, "team_id", ""),
                entry.agent_id,
                getattr(entry, "tool_name", "") or "",
                entry.verdict,
                entry.detail,
                getattr(signed, "trace_id", ""),
                getattr(signed, "request_id", ""),
                *decision_values(signed),
                signed.signature,
                signed.signing_key_id,
                signed.proof_type,
                self._signed_timestamp(signed),
            )

    async def purge_expired(
        self,
        *,
        before: datetime,
        limit: int = 1_000,
        legal_hold_user_ids: tuple[str, ...] = (),
    ) -> int:
        """Delete a bounded old batch while preserving held principals.

        The mechanism for the audit log's bounded lifetime; the policy (the
        horizon, and who is held) is the importing product's per the #325
        owner decision. One transaction of at most ``limit`` oldest rows, so
        a replica's lock hold is bounded and a crashed attempt commits
        nothing — retries and concurrent replicas stay idempotent.
        """
        if limit <= 0:
            raise ValueError("limit must be positive")
        hold = "" if not legal_hold_user_ids else " AND user_id <> ALL($2::text[])"
        params: tuple[Any, ...]
        if legal_hold_user_ids:
            params = (before.astimezone(UTC), list(legal_hold_user_ids), limit)
            limit_mark = "$3"
        else:
            params = (before.astimezone(UTC), limit)
            limit_mark = "$2"
        query = (
            "DELETE FROM audit_log WHERE id IN (SELECT id FROM audit_log "
            "WHERE timestamp < $1" + hold + " ORDER BY timestamp, id LIMIT " + limit_mark + ")"
        )
        async with self._pool.acquire() as conn, conn.transaction():
            result = await conn.execute(query, *params)
        await self._publish_table_health()
        try:
            return int(result.rsplit(" ", 1)[-1])
        except (ValueError, IndexError):
            return 0

    async def _publish_table_health(self) -> None:
        """Publish the audit log's stored volume after a successful purge (#325).

        Same contract as the SQLite store's probe: the horizon is the
        importing product's policy; the engine makes the level observable.
        PostgreSQL adds the one number SQLite cannot honestly produce —
        `pg_total_relation_size` per table. Throttled per store by the
        publisher, so a swept audit log costs one probe per interval.
        """
        if not retention_health_probe_due("audit:postgres"):
            return
        async with self._pool.acquire() as conn:
            fetchrow: PostgresFetchRow = conn.fetchrow
            sample = await postgres_table_sample(
                fetchrow, "audit_log", "timestamp", oldest_unit="datetime"
            )
        if sample is not None:
            publish_retention_table_health(
                "audit:postgres", "postgres", [sample], min_interval_s=0.0
            )

    async def get_page(
        self,
        *,
        org_id: str = "",
        user_id: str | None = None,
        boundary: str | None = None,
        denied: bool | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> AuditPage:
        query, params = page_query(
            org_id=org_id,
            user_id=user_id,
            boundary=boundary,
            denied=denied,
            limit=limit,
            cursor=cursor,
            postgres=True,
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(query, *params)
        return make_page(rows, limit)

    async def get_entries(
        self,
        *,
        user_id: str | None = None,
        agent_id: str | None = None,
        org_id: str = "",
        limit: int = 100,
    ) -> list[AuditEntry]:
        """Retrieve audit entries with optional filtering.

        ``org_id`` is always an exact SQL predicate. The empty string is the
        explicit system/unscoped scope and therefore reads only system rows;
        this adapter never turns an omitted scope into an all-organization
        read. A caller that needs a tenant read must pass its non-empty org id.
        """
        if org_id is None:
            raise ValueError("org_id cannot be None; pass '' for an unscoped read")

        conditions: list[str] = []
        params: list[Any] = []
        idx = 1

        filters: list[tuple[str, str]] = []
        if user_id:
            filters.append(("user_id", user_id))
        if agent_id:
            filters.append(("agent_id", agent_id))
        filters.append(("org_id", org_id))

        for col, value in filters:
            if col not in _ALLOWED_FILTER_COLUMNS:
                raise ValueError(f"Invalid filter column: {col!r}")
            conditions.append(f"{col} = ${idx}")
            params.append(value)
            idx += 1

        where = " AND ".join(conditions) if conditions else "TRUE"
        params.append(limit)
        query = f"{_AUDIT_SELECT} WHERE {where} ORDER BY timestamp DESC LIMIT ${idx}"  # nosec B608

        async with self._pool.acquire() as conn:
            rows = await conn.fetch(query, *params)

        return [
            AuditEntry(
                timestamp=r["timestamp"],
                boundary=r.get("boundary", ""),
                user_id=r.get("user_id", ""),
                org_id=r.get("org_id", ""),
                team_id=r.get("team_id", ""),
                agent_id=r.get("agent_id", ""),
                tool_name=r.get("tool_name"),
                verdict=r.get("verdict", "allowed"),
                detail=r.get("detail", ""),
                trace_id=r.get("trace_id", ""),
                request_id=r.get("request_id", ""),
                signature=r.get("signature", ""),
                signing_key_id=r.get("signing_key_id", ""),
                proof_type=r.get("proof_type", ""),
                **decision_fields(r),
            )
            for r in rows
        ]

    def verify(self, entry: AuditEntry) -> bool:
        """Verify a row returned by this store against its configured key."""
        return self.signer.verify(entry)
