"""PostgreSQL persistence for Workspace-scoped Workshop Agent grants (#2882).

The in-code DDL below exists for self-provisioning on PostgreSQL databases
the canonical spine migration has not reached — a bare service container
before ``alembic upgrade``, or a deployment mid-cutover. Migration 079
remains the canonical schema: wherever the spine table exists,
``ensure_schema`` creates the grants table byte-identical to the migration,
spine foreign key and ``ON DELETE CASCADE`` included, so cascade semantics
hold everywhere the spine exists; where it does not, the same DDL minus the
``REFERENCES`` clause provisions the table so container wiring never refuses
on a database the spine has not reached. A grants table provisioned before
the spine keeps no foreign key until the database is re-created — the
migration's ``CREATE TABLE IF NOT EXISTS`` leaves it as-is, so the spine-first
path migrations produce is the canonical one.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.runs.evidence_json import json_of, model_of
from maistro.workspaces.agent_delegation.model import (
    GRANT_SCOPE,
    AgentAuthorityRefused,
    WorkshopAgentAlreadyDelegated,
    WorkshopAgentGrant,
)
from maistro.workspaces.agent_delegation.store import (
    admitted_event,
    grant_event,
    revoke_event,
    validate_delegate_agent,
)
from maistro.workspaces.authorization import (
    WorkspaceAction,
    WorkspaceAuthorizationDenied,
    WorkspaceAuthorizer,
)
from maistro.workspaces.store_boundary import require_workspace_action_on

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Mapping

    import asyncpg

    from maistro.events.envelope import EventEnvelope, EventStore
    from maistro.workspaces.store import WorkspaceStore

POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS canonical_workshop_agent_grants (
    grant_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL
        REFERENCES canonical_workspaces(workspace_id) ON DELETE CASCADE,
    agent_principal_id TEXT NOT NULL,
    granted_by TEXT NOT NULL,
    scope TEXT NOT NULL,
    granted_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    revoked_by TEXT,
    payload JSONB NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_workshop_agent_grants_active_agent
    ON canonical_workshop_agent_grants (agent_principal_id)
    WHERE revoked_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_workshop_agent_grants_workspace
    ON canonical_workshop_agent_grants (workspace_id, granted_at);
"""

#: Identical to :data:`POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA` minus the spine
#: ``REFERENCES`` clause — the self-provisioning shape for databases where
#: ``canonical_workspaces`` does not exist yet (#3244). The two constants must
#: never drift: the delegation suite's divergence guard holds the first to
#: the second plus exactly that clause.
POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA_NO_SPINE = """
CREATE TABLE IF NOT EXISTS canonical_workshop_agent_grants (
    grant_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    agent_principal_id TEXT NOT NULL,
    granted_by TEXT NOT NULL,
    scope TEXT NOT NULL,
    granted_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    revoked_by TEXT,
    payload JSONB NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_workshop_agent_grants_active_agent
    ON canonical_workshop_agent_grants (agent_principal_id)
    WHERE revoked_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_workshop_agent_grants_workspace
    ON canonical_workshop_agent_grants (workspace_id, granted_at);
"""


def _is_unique_violation(exc: Exception) -> bool:
    return getattr(exc, "sqlstate", None) == "23505"


class PgWorkshopAgentGrantStore:
    """Durable PostgreSQL twin of :class:`InMemoryWorkshopAgentGrantStore`.

    M1 product-local projection: Agent

    Every write locks the Workspace row (``SELECT ... FOR UPDATE``) and
    re-decides Workspace ADMINISTER on the writing connection via
    :func:`require_workspace_action_on`, matching ``require_project_administer_on``
    so a concurrent owner demotion cannot slip through. Every read queries
    PostgreSQL directly so revocations from any replica take effect immediately.
    """

    def __init__(
        self,
        pool: asyncpg.Pool,
        *,
        workspace_store: WorkspaceStore,
        event_store: EventStore | None = None,
    ) -> None:
        self._pool = pool
        self._workspace_store = workspace_store
        self._event_store = event_store

    async def ensure_schema(self) -> None:
        """Provision the grants table, attaching the spine FK when it exists.

        Probes ``to_regclass('public.canonical_workspaces')``: the spine is
        migration-owned (019), so on a database it has not reached the FK
        cannot exist — the probe selects the self-provisioning DDL and wiring
        proceeds; on a database that has the spine, the executed DDL is
        byte-identical to migration 079, cascade foreign key included.
        """
        async with self._pool.acquire() as conn:
            spine = await conn.fetchval("SELECT to_regclass('public.canonical_workspaces')")
            ddl = (
                POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA
                if spine is not None
                else POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA_NO_SPINE
            )
            await conn.execute(ddl)

    async def grant(
        self,
        *,
        workspace_id: str,
        agent_principal_id: str,
        principal_id: str,
        provenance: Mapping[str, Any] | None = None,
    ) -> WorkshopAgentGrant:
        cleaned_agent = validate_delegate_agent(agent_principal_id)
        await WorkspaceAuthorizer(self._workspace_store).require(
            principal_id, workspace_id, WorkspaceAction.ADMINISTER
        )
        grant = WorkshopAgentGrant(
            workspace_id=workspace_id,
            agent_principal_id=cleaned_agent,
            granted_by=principal_id,
            scope=GRANT_SCOPE,
            granted_at=datetime.now(UTC),
            provenance=dict(provenance or {}),
        )
        event_store = self._event_store
        grant_envelope = None if event_store is None else grant_event(grant)
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_and_require_administer(conn, workspace_id, principal_id)
            await self._insert_grant(conn, grant)
        if event_store is not None and grant_envelope is not None:
            await event_store.append(grant_envelope)
        return grant.model_copy(deep=True)

    async def revoke(
        self,
        *,
        workspace_id: str,
        agent_principal_id: str,
        principal_id: str,
    ) -> WorkshopAgentGrant:
        event_store = self._event_store
        await WorkspaceAuthorizer(self._workspace_store).require(
            principal_id, workspace_id, WorkspaceAction.ADMINISTER
        )
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_and_require_administer(conn, workspace_id, principal_id)
            payload = await conn.fetchval(
                """SELECT payload FROM canonical_workshop_agent_grants
                   WHERE workspace_id = $1 AND agent_principal_id = $2
                     AND revoked_at IS NULL
                   FOR UPDATE""",
                workspace_id,
                agent_principal_id,
            )
            if payload is None:
                raise AgentAuthorityRefused("no agent authority", "no active grant for agent")
            active = model_of(WorkshopAgentGrant, payload)
            now = max(datetime.now(UTC), active.granted_at)
            revoked = active.model_copy(update={"revoked_at": now, "revoked_by": principal_id})
            await conn.execute(
                """UPDATE canonical_workshop_agent_grants
                   SET revoked_at = $1, revoked_by = $2, payload = $3
                   WHERE grant_id = $4 AND revoked_at IS NULL""",
                now,
                principal_id,
                json_of(revoked),
                revoked.grant_id,
            )
            revoke_envelope = None if event_store is None else revoke_event(revoked)
        if event_store is not None and revoke_envelope is not None:
            await event_store.append(revoke_envelope)
        return revoked.model_copy(deep=True)

    async def get_active(
        self,
        workspace_id: str,
        agent_principal_id: str,
    ) -> WorkshopAgentGrant | None:
        if not workspace_id.strip() or not agent_principal_id.strip():
            return None
        async with self._pool.acquire() as conn:
            payload = await conn.fetchval(
                """SELECT payload FROM canonical_workshop_agent_grants
                   WHERE workspace_id = $1 AND agent_principal_id = $2
                     AND revoked_at IS NULL""",
                workspace_id,
                agent_principal_id,
            )
        return model_of(WorkshopAgentGrant, payload) if payload is not None else None

    async def get_active_for_agent(
        self,
        agent_principal_id: str,
    ) -> WorkshopAgentGrant | None:
        if not agent_principal_id.strip():
            return None
        async with self._pool.acquire() as conn:
            payload = await conn.fetchval(
                """SELECT payload FROM canonical_workshop_agent_grants
                   WHERE agent_principal_id = $1 AND revoked_at IS NULL""",
                agent_principal_id,
            )
        return model_of(WorkshopAgentGrant, payload) if payload is not None else None

    async def get_by_id(
        self,
        grant_id: str,
        *,
        workspace_id: str,
        principal_id: str,
    ) -> WorkshopAgentGrant | None:
        await WorkspaceAuthorizer(self._workspace_store).require(
            principal_id, workspace_id, WorkspaceAction.VIEW
        )
        async with self._pool.acquire() as conn:
            payload = await conn.fetchval(
                """SELECT payload FROM canonical_workshop_agent_grants
                   WHERE grant_id = $1 AND workspace_id = $2""",
                grant_id,
                workspace_id,
            )
        return model_of(WorkshopAgentGrant, payload) if payload is not None else None

    async def list(
        self,
        workspace_id: str,
        *,
        principal_id: str,
        include_revoked: bool = False,
    ) -> list[WorkshopAgentGrant]:
        await WorkspaceAuthorizer(self._workspace_store).require(
            principal_id, workspace_id, WorkspaceAction.VIEW
        )
        sql = (
            "SELECT payload FROM canonical_workshop_agent_grants "
            "WHERE workspace_id = $1 ORDER BY granted_at ASC, grant_id ASC"
            if include_revoked
            else "SELECT payload FROM canonical_workshop_agent_grants "
            "WHERE workspace_id = $1 AND revoked_at IS NULL "
            "ORDER BY granted_at ASC, grant_id ASC"
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, workspace_id)
        return [model_of(WorkshopAgentGrant, row["payload"]) for row in rows]

    async def record_admission(
        self,
        grant: WorkshopAgentGrant,
        *,
        project_id: str,
        run_id: str,
    ) -> EventEnvelope | None:
        if self._event_store is None:
            return None
        return await self._event_store.append(
            admitted_event(grant, project_id=project_id, run_id=run_id)
        )

    async def _lock_and_require_administer(
        self, conn: Any, workspace_id: str, principal_id: str
    ) -> None:
        locked = await conn.fetchval(
            "SELECT workspace_id FROM canonical_workspaces WHERE workspace_id = $1 FOR UPDATE",
            workspace_id,
        )
        if locked is None:
            raise WorkspaceAuthorizationDenied
        await require_workspace_action_on(
            self._workspace_store,
            conn,
            workspace_id,
            principal_id,
            WorkspaceAction.ADMINISTER,
        )

    async def _insert_grant(self, conn: Any, grant: WorkshopAgentGrant) -> None:
        try:
            await conn.execute(
                """INSERT INTO canonical_workshop_agent_grants
                   (grant_id, workspace_id, agent_principal_id, granted_by, scope,
                    granted_at, revoked_at, revoked_by, payload)
                   VALUES ($1, $2, $3, $4, $5, $6, NULL, NULL, $7)""",
                grant.grant_id,
                grant.workspace_id,
                grant.agent_principal_id,
                grant.granted_by,
                grant.scope,
                grant.granted_at,
                json_of(grant),
            )
        except Exception as exc:
            if _is_unique_violation(exc):
                raise WorkshopAgentAlreadyDelegated(
                    f"agent {grant.agent_principal_id!r} already holds an active grant"
                ) from exc
            raise


__all__ = [
    "POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA",
    "PgWorkshopAgentGrantStore",
]
