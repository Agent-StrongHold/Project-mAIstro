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
the spine gets its foreign key on the next ``ensure_schema`` after the spine
exists, since the migration's ``CREATE TABLE IF NOT EXISTS`` leaves it as-is.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.runs.evidence_json import json_of, model_of
from maistro.workspaces.agent_delegation.agents import DelegatedAgents
from maistro.workspaces.agent_delegation.identity_rows import (
    PostgresAgentRows,
    ensure_postgres_schema,
)
from maistro.workspaces.agent_delegation.model import (
    GRANT_SCOPE,
    WORKSPACE_AGENT_PREFIX,
    AgentAuthorityRefused,
    WorkshopAgentAlreadyDelegated,
    WorkshopAgentGrant,
)
from maistro.workspaces.agent_delegation.store import (
    PROOF_ALREADY_SPENT,
    admitted_event,
    grant_event,
    publish_revocations,
    require_own_agent,
    retired_legacy,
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


#: Spent capability proofs, provisioned at wiring on every PostgreSQL shape.
POSTGRES_WORKSHOP_AGENT_SPENT_PROOFS_SCHEMA = """
CREATE TABLE IF NOT EXISTS workshop_agent_spent_proofs (
    proof_id TEXT PRIMARY KEY,
    grant_id TEXT NOT NULL
        REFERENCES canonical_workshop_agent_grants(grant_id) ON DELETE CASCADE,
    expires_at BIGINT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_workshop_agent_spent_proofs_expiry
    ON workshop_agent_spent_proofs (expires_at);
"""

_SPINE_FK_PRESENT = """
SELECT 1 FROM pg_constraint
WHERE contype = 'f'
  AND conrelid = 'canonical_workshop_agent_grants'::regclass
  AND confrelid = 'canonical_workspaces'::regclass
"""

_ATTACH_SPINE_FK = """
LOCK TABLE canonical_workshop_agent_grants IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE contype = 'f'
          AND conrelid = 'canonical_workshop_agent_grants'::regclass
          AND confrelid = 'canonical_workspaces'::regclass
    ) THEN
        DELETE FROM canonical_workshop_agent_grants g
        WHERE NOT EXISTS (
            SELECT 1 FROM canonical_workspaces w WHERE w.workspace_id = g.workspace_id
        );
        ALTER TABLE canonical_workshop_agent_grants
            ADD CONSTRAINT canonical_workshop_agent_grants_workspace_id_fkey
            FOREIGN KEY (workspace_id)
            REFERENCES canonical_workspaces(workspace_id) ON DELETE CASCADE;
    END IF;
END $$;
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
        self._agents = DelegatedAgents(
            PostgresAgentRows(pool, workspace_store),
            workspace_store=workspace_store,
            event_store=event_store,
        )

    @property
    def agents(self) -> DelegatedAgents:
        return self._agents

    async def ensure_schema(self) -> None:
        """Provision the grants table, attaching the spine FK when it exists.

        Probes ``to_regclass('canonical_workspaces')``: the spine is
        migration-owned (019), so on a database it has not reached the FK
        cannot exist — the probe selects the self-provisioning DDL and wiring
        proceeds; on a database that has the spine, the executed DDL is
        byte-identical to migration 079, cascade foreign key included, and a
        table left over from before the spine has the key attached.
        """
        async with self._pool.acquire() as conn:
            spine = await conn.fetchval("SELECT to_regclass('canonical_workspaces')")
            if spine is None:
                await conn.execute(POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA_NO_SPINE)
            else:
                await conn.execute(POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA)
                if await conn.fetchval(_SPINE_FK_PRESENT) is None:
                    await conn.execute(_ATTACH_SPINE_FK)
            await conn.execute(POSTGRES_WORKSHOP_AGENT_SPENT_PROOFS_SCHEMA)
            await ensure_postgres_schema(conn, spine=spine is not None)

    async def grant(
        self,
        *,
        workspace_id: str,
        agent_principal_id: str,
        principal_id: str,
        provenance: Mapping[str, Any] | None = None,
    ) -> WorkshopAgentGrant:
        cleaned_agent = validate_delegate_agent(agent_principal_id, workspace_id)
        await require_own_agent(self._agents, cleaned_agent, principal_id, workspace_id)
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

    async def record_refusal(
        self,
        *,
        workspace_id: str,
        agent_principal_id: str,
        reason: str,
        granted_by: str = "",
        project_id: str | None = None,
        run_id: str | None = None,
    ) -> EventEnvelope | None:
        if self._event_store is None:
            return None
        from maistro.workspaces.agent_delegation.store import refused_event

        return await self._event_store.append(
            refused_event(
                workspace_id=workspace_id,
                agent_principal_id=agent_principal_id,
                reason=reason,
                granted_by=granted_by,
                project_id=project_id,
                run_id=run_id,
            )
        )

    async def consume_capability_proof(
        self,
        grant: WorkshopAgentGrant,
        proof_id: str,
        *,
        expires_at: int,
        now: int,
    ) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            live = await conn.fetchval(
                """SELECT 1 FROM canonical_workshop_agent_grants
                   WHERE grant_id = $1 AND revoked_at IS NULL
                   FOR SHARE""",
                grant.grant_id,
            )
            if live is None:
                raise AgentAuthorityRefused("no agent authority")
            await conn.execute("DELETE FROM workshop_agent_spent_proofs WHERE expires_at < $1", now)
            spent = await conn.fetchval(
                """INSERT INTO workshop_agent_spent_proofs (proof_id, grant_id, expires_at)
                   VALUES ($1, $2, $3)
                   ON CONFLICT (proof_id) DO NOTHING
                   RETURNING proof_id""",
                proof_id,
                grant.grant_id,
                expires_at,
            )
            if spent is None:
                raise AgentAuthorityRefused("no agent authority", PROOF_ALREADY_SPENT)

    async def revoke_legacy(self) -> tuple[WorkshopAgentGrant, ...]:
        """Revoke every active grant held under a legacy Workspace Agent ID."""
        async with self._pool.acquire() as conn, conn.transaction():
            rows = await conn.fetch(
                "SELECT payload FROM canonical_workshop_agent_grants"
                " WHERE revoked_at IS NULL AND starts_with(agent_principal_id, $1) FOR UPDATE",
                WORKSPACE_AGENT_PREFIX,
            )
            retired = [retired_legacy(model_of(WorkshopAgentGrant, r["payload"])) for r in rows]
            for grant in retired:
                await conn.execute(
                    "UPDATE canonical_workshop_agent_grants"
                    " SET revoked_at = $1, revoked_by = $2, payload = $3 WHERE grant_id = $4",
                    grant.revoked_at,
                    grant.revoked_by,
                    json_of(grant),
                    grant.grant_id,
                )
        await publish_revocations(self._event_store, retired)
        return tuple(retired)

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
    "POSTGRES_WORKSHOP_AGENT_SPENT_PROOFS_SCHEMA",
    "PgWorkshopAgentGrantStore",
]
