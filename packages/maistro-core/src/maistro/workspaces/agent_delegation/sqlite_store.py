"""SQLite persistence for Workspace-scoped Workshop Agent grants (#2882)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.sqlite_schema import (
    connection_transaction_lock,
    execute_schema_script,
    serialized_schema_upgrade,
)
from maistro.workspaces.agent_delegation.agents import DelegatedAgents
from maistro.workspaces.agent_delegation.identity_rows import SqliteAgentRows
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

    import aiosqlite

    from maistro.events.envelope import EventEnvelope, EventStore
    from maistro.workspaces.store import WorkspaceStore

_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS canonical_workshop_agent_grants (
    grant_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    agent_principal_id TEXT NOT NULL,
    granted_by TEXT NOT NULL,
    scope TEXT NOT NULL,
    granted_at TEXT NOT NULL,
    revoked_at TEXT,
    revoked_by TEXT,
    payload TEXT NOT NULL,
    FOREIGN KEY (workspace_id) REFERENCES canonical_workspaces(workspace_id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_workshop_agent_grants_active_agent
    ON canonical_workshop_agent_grants (agent_principal_id)
    WHERE revoked_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_workshop_agent_grants_workspace
    ON canonical_workshop_agent_grants (workspace_id, granted_at);

CREATE TABLE IF NOT EXISTS workshop_agent_spent_proofs (
    proof_id TEXT PRIMARY KEY,
    grant_id TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    FOREIGN KEY (grant_id) REFERENCES canonical_workshop_agent_grants(grant_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_workshop_agent_spent_proofs_expiry
    ON workshop_agent_spent_proofs (expires_at);
"""


def _iso(moment: datetime) -> str:
    value = moment if moment.utcoffset() is not None else moment.replace(tzinfo=UTC)
    return value.isoformat()


class SqliteWorkshopAgentGrantStore:
    """Durable SQLite twin of :class:`InMemoryWorkshopAgentGrantStore`.

    M1 product-local projection: Agent

    Every grant and revocation re-checks Workspace ADMINISTER inside
    ``BEGIN IMMEDIATE`` via :func:`require_workspace_action_on`, serializing
    against a concurrent owner demotion on the same database. Every read hits
    SQLite directly so a revocation committed by another connection is visible
    immediately with no stale cache.
    """

    def __init__(
        self,
        conn: aiosqlite.Connection,
        *,
        workspace_store: WorkspaceStore,
        event_store: EventStore | None = None,
    ) -> None:
        self._conn = conn
        self._workspace_store = workspace_store
        self._event_store = event_store
        self._lock = connection_transaction_lock(conn)
        self._agent_rows = SqliteAgentRows(conn, workspace_store)
        self._agents = DelegatedAgents(
            self._agent_rows, workspace_store=workspace_store, event_store=event_store
        )

    @property
    def agents(self) -> DelegatedAgents:
        return self._agents

    async def ensure_schema(self) -> None:
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _SCHEMA)
        await self._agent_rows.ensure_schema()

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
        async with self._lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                await self._require_administer_in_tx(workspace_id, principal_id)
                await self._insert_grant(grant)
            except BaseException:
                await self._conn.rollback()
                raise
            await self._conn.commit()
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
        async with self._lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                await self._require_administer_in_tx(workspace_id, principal_id)
                active = await self._fetch_active_in_workspace(workspace_id, agent_principal_id)
                if active is None:
                    raise AgentAuthorityRefused("no agent authority", "no active grant for agent")
                now = max(datetime.now(UTC), active.granted_at)
                revoked = active.model_copy(update={"revoked_at": now, "revoked_by": principal_id})
                await self._conn.execute(
                    """UPDATE canonical_workshop_agent_grants
                       SET revoked_at = ?, revoked_by = ?, payload = ?
                       WHERE grant_id = ? AND revoked_at IS NULL""",
                    (_iso(now), principal_id, revoked.model_dump_json(), revoked.grant_id),
                )
                revoke_envelope = None if event_store is None else revoke_event(revoked)
            except BaseException:
                await self._conn.rollback()
                raise
            await self._conn.commit()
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
        return await self._fetch_active_in_workspace(workspace_id, agent_principal_id)

    async def get_active_for_agent(
        self,
        agent_principal_id: str,
    ) -> WorkshopAgentGrant | None:
        if not agent_principal_id.strip():
            return None
        async with self._conn.execute(
            """SELECT payload FROM canonical_workshop_agent_grants
               WHERE agent_principal_id = ? AND revoked_at IS NULL""",
            (agent_principal_id,),
        ) as cursor:
            row = await cursor.fetchone()
        return WorkshopAgentGrant.model_validate_json(row[0]) if row is not None else None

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
        async with self._conn.execute(
            """SELECT payload FROM canonical_workshop_agent_grants
               WHERE grant_id = ? AND workspace_id = ?""",
            (grant_id, workspace_id),
        ) as cursor:
            row = await cursor.fetchone()
        return WorkshopAgentGrant.model_validate_json(row[0]) if row is not None else None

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
            "WHERE workspace_id = ? ORDER BY granted_at ASC, grant_id ASC"
            if include_revoked
            else "SELECT payload FROM canonical_workshop_agent_grants "
            "WHERE workspace_id = ? AND revoked_at IS NULL "
            "ORDER BY granted_at ASC, grant_id ASC"
        )
        async with self._conn.execute(sql, (workspace_id,)) as cursor:
            rows = await cursor.fetchall()
        return [WorkshopAgentGrant.model_validate_json(row[0]) for row in rows]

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
        async with self._lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                async with self._conn.execute(
                    """SELECT 1 FROM canonical_workshop_agent_grants
                       WHERE grant_id = ? AND revoked_at IS NULL""",
                    (grant.grant_id,),
                ) as cursor:
                    if await cursor.fetchone() is None:
                        raise AgentAuthorityRefused("no agent authority")
                await self._conn.execute(
                    "DELETE FROM workshop_agent_spent_proofs WHERE expires_at < ?", (now,)
                )
                cursor = await self._conn.execute(
                    """INSERT OR IGNORE INTO workshop_agent_spent_proofs
                       (proof_id, grant_id, expires_at) VALUES (?, ?, ?)""",
                    (proof_id, grant.grant_id, expires_at),
                )
                if cursor.rowcount != 1:
                    raise AgentAuthorityRefused("no agent authority", PROOF_ALREADY_SPENT)
            except BaseException:
                await self._conn.rollback()
                raise
            await self._conn.commit()

    async def revoke_legacy(self) -> tuple[WorkshopAgentGrant, ...]:
        """Revoke every active grant held under a legacy Workspace Agent ID."""
        async with self._lock:
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                async with self._conn.execute(
                    "SELECT payload FROM canonical_workshop_agent_grants"
                    " WHERE revoked_at IS NULL AND substr(agent_principal_id, 1, ?) = ?",
                    (len(WORKSPACE_AGENT_PREFIX), WORKSPACE_AGENT_PREFIX),
                ) as cursor:
                    rows = await cursor.fetchall()
                retired = [
                    retired_legacy(WorkshopAgentGrant.model_validate_json(r[0])) for r in rows
                ]
                await self._conn.executemany(
                    "UPDATE canonical_workshop_agent_grants"
                    " SET revoked_at = ?, revoked_by = ?, payload = ? WHERE grant_id = ?",
                    [
                        (
                            _iso(g.revoked_at or g.granted_at),
                            g.revoked_by,
                            g.model_dump_json(),
                            g.grant_id,
                        )
                        for g in retired
                    ],
                )
                await self._conn.commit()
            finally:
                await self._conn.rollback()  # no-op once committed
        await publish_revocations(self._event_store, retired)
        return tuple(retired)

    async def _require_administer_in_tx(self, workspace_id: str, principal_id: str) -> None:
        async with self._conn.execute(
            "SELECT 1 FROM canonical_workspaces WHERE workspace_id = ?",
            (workspace_id,),
        ) as cursor:
            if await cursor.fetchone() is None:
                raise WorkspaceAuthorizationDenied
        await require_workspace_action_on(
            self._workspace_store,
            self._conn,
            workspace_id,
            principal_id,
            WorkspaceAction.ADMINISTER,
        )

    async def _insert_grant(self, grant: WorkshopAgentGrant) -> None:
        try:
            await self._conn.execute(
                """INSERT INTO canonical_workshop_agent_grants
                   (grant_id, workspace_id, agent_principal_id, granted_by, scope,
                    granted_at, revoked_at, revoked_by, payload)
                   VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?)""",
                (
                    grant.grant_id,
                    grant.workspace_id,
                    grant.agent_principal_id,
                    grant.granted_by,
                    grant.scope,
                    _iso(grant.granted_at),
                    grant.model_dump_json(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise WorkshopAgentAlreadyDelegated(
                f"agent {grant.agent_principal_id!r} already holds an active grant"
            ) from exc

    async def _fetch_active_in_workspace(
        self, workspace_id: str, agent_principal_id: str
    ) -> WorkshopAgentGrant | None:
        async with self._conn.execute(
            """SELECT payload FROM canonical_workshop_agent_grants
               WHERE workspace_id = ? AND agent_principal_id = ? AND revoked_at IS NULL""",
            (workspace_id, agent_principal_id),
        ) as cursor:
            row = await cursor.fetchone()
        return WorkshopAgentGrant.model_validate_json(row[0]) if row is not None else None


__all__ = ["SqliteWorkshopAgentGrantStore"]
