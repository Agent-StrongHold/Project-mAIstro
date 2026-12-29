"""Protocol and in-memory reference for Workspace-scoped Workshop Agent grants (#2882).

The in-memory store is the behavioral definition the SQLite and PostgreSQL
implementations are tested against in one conformance suite. Every grant
mutation requires Workspace ADMINISTER via the canonical
:class:`maistro.workspaces.authorization.WorkspaceAuthorizer` (no second
authority class); every grant and revocation emits one canonical persisted
:class:`maistro.events.envelope.EventEnvelope` correlated to the Workspace
and agent principal.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from maistro.events.envelope import EventEnvelope, EventStore
from maistro.workspaces.agent_delegation.agents import DelegatedAgents
from maistro.workspaces.agent_delegation.identity import AgentId, AgentNotFound, is_agent_id
from maistro.workspaces.agent_delegation.identity_rows import MemoryAgentRows
from maistro.workspaces.agent_delegation.model import (
    ADMITTED_EVENT_TYPE,
    GRANT_EVENT_TYPE,
    GRANT_SCOPE,
    LEGACY_RETIRED_BY,
    REFUSED_EVENT_TYPE,
    REVOKE_EVENT_TYPE,
    TASK_SERVICE_PRINCIPAL_ID,
    WORKSPACE_AGENT_PREFIX,
    AgentAuthorityRefused,
    WorkshopAgentAlreadyDelegated,
    WorkshopAgentGrant,
    workspace_agent_principal_id,
)
from maistro.workspaces.authorization import (
    WorkspaceAction,
    WorkspaceAuthorizer,
)
from maistro.workspaces.store import WorkspaceStore

if TYPE_CHECKING:
    from collections.abc import Mapping


PROOF_ALREADY_SPENT = "capability proof was already used"


def grant_event(grant: WorkshopAgentGrant) -> EventEnvelope:
    """Build the canonical audit envelope for a newly persisted delegation."""
    return EventEnvelope(
        type=GRANT_EVENT_TYPE,
        event_id=f"workshop-agent-grant-{grant.grant_id}",
        workspace_id=grant.workspace_id,
        correlation_id=grant.grant_id,
        source="maistro.workspaces.agent_delegation",
        actor_id=grant.granted_by,
        provenance=dict(grant.provenance),
        payload={
            "grant_id": grant.grant_id,
            "workspace_id": grant.workspace_id,
            "agent_principal_id": grant.agent_principal_id,
            "granted_by": grant.granted_by,
            "scope": grant.scope,
            "granted_at": grant.granted_at.isoformat(),
        },
    )


def revoke_event(grant: WorkshopAgentGrant) -> EventEnvelope:
    """Build the canonical audit envelope for a persisted revocation."""
    assert grant.revoked_at is not None and grant.revoked_by is not None
    return EventEnvelope(
        type=REVOKE_EVENT_TYPE,
        event_id=f"workshop-agent-revoke-{grant.grant_id}",
        workspace_id=grant.workspace_id,
        correlation_id=grant.grant_id,
        source="maistro.workspaces.agent_delegation",
        actor_id=grant.revoked_by,
        provenance=dict(grant.provenance),
        payload={
            "grant_id": grant.grant_id,
            "workspace_id": grant.workspace_id,
            "agent_principal_id": grant.agent_principal_id,
            "granted_by": grant.granted_by,
            "revoked_by": grant.revoked_by,
            "revoked_at": grant.revoked_at.isoformat(),
        },
    )


def refused_event(
    *,
    workspace_id: str,
    agent_principal_id: str,
    reason: str,
    granted_by: str = "",
    project_id: str | None = None,
    run_id: str | None = None,
) -> EventEnvelope:
    """Build the canonical audit envelope for a refused delegated admission or resumption."""
    return EventEnvelope(
        type=REFUSED_EVENT_TYPE,
        event_id=f"workshop-agent-refuse-{uuid.uuid4().hex}",
        workspace_id=workspace_id,
        project_id=project_id or "",
        run_id=run_id or "",
        correlation_id=run_id or agent_principal_id or workspace_id,
        source="maistro.workspaces.agent_delegation",
        actor_id=agent_principal_id or "unknown",
        payload={
            "workspace_id": workspace_id,
            "agent_principal_id": agent_principal_id,
            "granted_by": granted_by,
            "project_id": project_id,
            "run_id": run_id,
            "reason": reason,
        },
    )


def admitted_event(
    grant: WorkshopAgentGrant,
    *,
    project_id: str,
    run_id: str,
) -> EventEnvelope:
    """Build the canonical audit envelope for a Run admitted under a grant."""
    return EventEnvelope(
        type=ADMITTED_EVENT_TYPE,
        event_id=f"workshop-agent-admit-{run_id}",
        workspace_id=grant.workspace_id,
        project_id=project_id,
        run_id=run_id,
        correlation_id=run_id,
        causation_id=grant.grant_id,
        source="maistro.workspaces.agent_delegation",
        actor_id=grant.agent_principal_id,
        provenance=dict(grant.provenance),
        payload={
            "grant_id": grant.grant_id,
            "workspace_id": grant.workspace_id,
            "project_id": project_id,
            "run_id": run_id,
            "agent_principal_id": grant.agent_principal_id,
            "granted_by": grant.granted_by,
            "scope": grant.scope,
        },
    )


def validate_delegate_agent(agent_principal_id: str, workspace_id: str) -> str:
    """Reject blank principals, the task-service principal and foreign Workspace Agents."""
    if not isinstance(agent_principal_id, str) or not agent_principal_id.strip():
        raise ValueError("agent_principal_id must be a non-empty string")
    cleaned = agent_principal_id.strip()
    if cleaned == TASK_SERVICE_PRINCIPAL_ID:
        raise ValueError(
            "the task-service principal is not a Workshop Agent and cannot hold a grant"
        )
    if cleaned.startswith(WORKSPACE_AGENT_PREFIX) and cleaned != workspace_agent_principal_id(
        workspace_id
    ):
        raise ValueError("a Workspace Agent principal can only be granted by its own Workspace")
    if is_agent_id(cleaned):
        return str(AgentId.parse(cleaned))
    return cleaned


async def require_own_agent(
    agents: DelegatedAgents, agent_id: str, principal_id: str, workspace_id: str
) -> None:
    """Stable agent IDs are granted only by their owner, in their own Workspace."""
    if not is_agent_id(agent_id):
        return
    try:
        agent = await agents.get(principal_id, agent_id)
    except AgentNotFound:
        raise ValueError("no such delegated agent for this principal") from None
    if agent.workspace_id != workspace_id:
        raise ValueError("a delegated agent can only be granted in its own Workspace")
    if agent.retired_at is not None:
        raise ValueError("the agent is retired")


def retired_legacy(grant: WorkshopAgentGrant) -> WorkshopAgentGrant:
    """The revoked form of a grant issued before stable agent IDs (#3372)."""
    now = max(datetime.now(UTC), grant.granted_at)
    return grant.model_copy(update={"revoked_at": now, "revoked_by": LEGACY_RETIRED_BY})


async def publish_revocations(events: EventStore | None, grants: list[WorkshopAgentGrant]) -> None:
    if events is not None:
        for grant in grants:
            await events.append(revoke_event(grant))


@runtime_checkable
class WorkshopAgentGrantStore(Protocol):
    """Durable store of Workspace-scoped Workshop Agent delegation grants.

    M1 product-local projection: Agent
    """

    @property
    def agents(self) -> DelegatedAgents:
        """Delegated agent records on the same backend as these grants."""
        ...

    async def grant(
        self,
        *,
        workspace_id: str,
        agent_principal_id: str,
        principal_id: str,
        provenance: Mapping[str, Any] | None = None,
    ) -> WorkshopAgentGrant:
        """Delegate ``agent_principal_id`` to ``workspace_id`` as ``principal_id``."""
        ...

    async def revoke(
        self,
        *,
        workspace_id: str,
        agent_principal_id: str,
        principal_id: str,
    ) -> WorkshopAgentGrant:
        """Immediately and durably revoke the active grant for ``agent_principal_id``."""
        ...

    async def get_active(
        self,
        workspace_id: str,
        agent_principal_id: str,
    ) -> WorkshopAgentGrant | None:
        """Return the active grant in ``workspace_id`` for ``agent_principal_id``, or None.

        Always reads from the backing store; never serves a stale cached grant.
        """
        ...

    async def get_active_for_agent(
        self,
        agent_principal_id: str,
    ) -> WorkshopAgentGrant | None:
        """Return the active grant for ``agent_principal_id`` in any Workspace, or None.

        Used strictly by admission to tell an absent/revoked principal apart
        from a cross-Workspace access (a live grant held for a foreign
        Workspace). Never exposed to one Workspace to enumerate another.
        """
        ...

    async def get_by_id(
        self,
        grant_id: str,
        *,
        workspace_id: str,
        principal_id: str,
    ) -> WorkshopAgentGrant | None:
        """Read one grant scoped to ``workspace_id`` for a Workspace viewer."""
        ...

    async def list(
        self,
        workspace_id: str,
        *,
        principal_id: str,
        include_revoked: bool = False,
    ) -> list[WorkshopAgentGrant]:
        """List grants belonging strictly to ``workspace_id`` for a Workspace viewer."""
        ...

    async def record_admission(
        self,
        grant: WorkshopAgentGrant,
        *,
        project_id: str,
        run_id: str,
    ) -> EventEnvelope | None:
        """Append the canonical persisted audit EventEnvelope for an admitted Run."""
        ...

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
        """Append the canonical audit EventEnvelope for a refused admission or resumption."""
        ...

    async def consume_capability_proof(
        self,
        grant: WorkshopAgentGrant,
        proof_id: str,
        *,
        expires_at: int,
        now: int,
    ) -> None:
        """Spend one capability proof under a still-live grant.

        Raises :class:`AgentAuthorityRefused` when the grant is no longer
        live or the proof was already spent. Records expire with the proof's
        freshness window and are pruned on later calls.
        """
        ...


class InMemoryWorkshopAgentGrantStore:
    """Reference implementation of :class:`WorkshopAgentGrantStore`.

    M1 product-local projection: Agent
    """

    def __init__(
        self,
        *,
        workspace_store: WorkspaceStore,
        event_store: EventStore | None = None,
    ) -> None:
        self._workspace_store = workspace_store
        self._event_store = event_store
        self._grants: dict[str, WorkshopAgentGrant] = {}
        self._spent_proofs: dict[str, int] = {}
        self._agents = DelegatedAgents(
            MemoryAgentRows(workspace_store),
            workspace_store=workspace_store,
            event_store=event_store,
        )

    @property
    def agents(self) -> DelegatedAgents:
        return self._agents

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
        await self._prune_deleted_workspaces()
        await WorkspaceAuthorizer(self._workspace_store).require(
            principal_id, workspace_id, WorkspaceAction.ADMINISTER
        )
        for existing in self._grants.values():
            if existing.active and existing.agent_principal_id == cleaned_agent:
                raise WorkshopAgentAlreadyDelegated(
                    f"agent {cleaned_agent!r} already holds an active grant"
                )
        grant = WorkshopAgentGrant(
            workspace_id=workspace_id,
            agent_principal_id=cleaned_agent,
            granted_by=principal_id,
            scope=GRANT_SCOPE,
            granted_at=datetime.now(UTC),
            provenance=dict(provenance or {}),
        )
        envelope = None if self._event_store is None else grant_event(grant)
        self._grants[grant.grant_id] = grant
        if envelope is not None:
            assert self._event_store is not None
            try:
                await self._event_store.append(envelope)
            except BaseException:
                self._grants.pop(grant.grant_id, None)
                raise
        return grant.model_copy(deep=True)

    async def revoke(
        self,
        *,
        workspace_id: str,
        agent_principal_id: str,
        principal_id: str,
    ) -> WorkshopAgentGrant:
        await self._prune_deleted_workspaces()
        await WorkspaceAuthorizer(self._workspace_store).require(
            principal_id, workspace_id, WorkspaceAction.ADMINISTER
        )
        target = self._find_active(workspace_id, agent_principal_id)
        if target is None:
            raise AgentAuthorityRefused("no agent authority", "no active grant for agent")
        now = max(datetime.now(UTC), target.granted_at)
        revoked = target.model_copy(update={"revoked_at": now, "revoked_by": principal_id})
        envelope = None if self._event_store is None else revoke_event(revoked)
        self._grants[revoked.grant_id] = revoked
        if envelope is not None:
            assert self._event_store is not None
            try:
                await self._event_store.append(envelope)
            except BaseException:
                self._grants[target.grant_id] = target
                raise
        return revoked.model_copy(deep=True)

    async def get_active(
        self,
        workspace_id: str,
        agent_principal_id: str,
    ) -> WorkshopAgentGrant | None:
        if not workspace_id.strip() or not agent_principal_id.strip():
            return None
        await self._prune_deleted_workspaces()
        found = self._find_active(workspace_id, agent_principal_id)
        return found.model_copy(deep=True) if found is not None else None

    async def get_active_for_agent(
        self,
        agent_principal_id: str,
    ) -> WorkshopAgentGrant | None:
        if not agent_principal_id.strip():
            return None
        await self._prune_deleted_workspaces()
        for grant in self._grants.values():
            if grant.active and grant.agent_principal_id == agent_principal_id:
                return grant.model_copy(deep=True)
        return None

    async def get_by_id(
        self,
        grant_id: str,
        *,
        workspace_id: str,
        principal_id: str,
    ) -> WorkshopAgentGrant | None:
        await self._prune_deleted_workspaces()
        await WorkspaceAuthorizer(self._workspace_store).require(
            principal_id, workspace_id, WorkspaceAction.VIEW
        )
        grant = self._grants.get(grant_id)
        if grant is None or grant.workspace_id != workspace_id:
            return None
        return grant.model_copy(deep=True)

    async def list(
        self,
        workspace_id: str,
        *,
        principal_id: str,
        include_revoked: bool = False,
    ) -> list[WorkshopAgentGrant]:
        await self._prune_deleted_workspaces()
        await WorkspaceAuthorizer(self._workspace_store).require(
            principal_id, workspace_id, WorkspaceAction.VIEW
        )
        items = [
            grant.model_copy(deep=True)
            for grant in self._grants.values()
            if grant.workspace_id == workspace_id and (include_revoked or grant.active)
        ]
        items.sort(key=lambda item: (item.granted_at, item.grant_id))
        return items

    async def _prune_deleted_workspaces(self) -> None:
        """Honor ON DELETE CASCADE parity with SQLite/PG when a Workspace is deleted."""
        workspace_ids = {grant.workspace_id for grant in self._grants.values()}
        deleted_ids: set[str] = set()
        for workspace_id in workspace_ids:
            if await self._workspace_store.get(workspace_id) is None:
                deleted_ids.add(workspace_id)
        if deleted_ids:
            self._grants = {
                grant_id: grant
                for grant_id, grant in self._grants.items()
                if grant.workspace_id not in deleted_ids
            }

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
        await self._prune_deleted_workspaces()
        live = self._grants.get(grant.grant_id)
        if live is None or not live.active:
            raise AgentAuthorityRefused("no agent authority")
        self._spent_proofs = {
            spent: expiry for spent, expiry in self._spent_proofs.items() if expiry >= now
        }
        if proof_id in self._spent_proofs:
            raise AgentAuthorityRefused("no agent authority", PROOF_ALREADY_SPENT)
        self._spent_proofs[proof_id] = expires_at

    def _find_active(self, workspace_id: str, agent_principal_id: str) -> WorkshopAgentGrant | None:
        for grant in self._grants.values():
            if (
                grant.active
                and grant.workspace_id == workspace_id
                and grant.agent_principal_id == agent_principal_id
            ):
                return grant
        return None


__all__ = [
    "PROOF_ALREADY_SPENT",
    "InMemoryWorkshopAgentGrantStore",
    "WorkshopAgentGrantStore",
    "admitted_event",
    "grant_event",
    "publish_revocations",
    "require_own_agent",
    "retired_legacy",
    "revoke_event",
    "validate_delegate_agent",
]
