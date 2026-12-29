"""Create, read, change and resolve delegated agents (#3372).

Each user has one persistent agent above all Workspaces and at most one
active persistent agent in each Workspace they administer. Task agents hang
off another agent in the same Workspace and stay inside its limits.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from maistro.events.envelope import EventEnvelope
from maistro.workspaces.agent_delegation.identity import (
    RUN_PERMISSION,
    AgentId,
    AgentKind,
    AgentNotFound,
    AgentRevisionConflict,
    DelegatedAgent,
    DelegationLimits,
)
from maistro.workspaces.agent_delegation.identity_rows import AgentBackend, AgentWrite
from maistro.workspaces.agent_delegation.model import (
    TASK_SERVICE_PRINCIPAL_ID,
    AgentAuthorityRefused,
)
from maistro.workspaces.authorization import (
    WorkspaceAction,
    WorkspaceAuthorizationDenied,
    WorkspaceAuthorizer,
)

CREATED_EVENT = "delegated_agent.created"
UPDATED_EVENT = "delegated_agent.updated"
RETIRED_EVENT = "delegated_agent.retired"

#: What a Workspace grant has always meant. Finer permissions arrive with #3374.
DEFAULT_LIMITS = DelegationLimits(permissions=frozenset({RUN_PERMISSION}))


def _new(user_id: str, workspace_id: str | None, kind: AgentKind, **fields: Any) -> DelegatedAgent:
    now = datetime.now(UTC)
    return DelegatedAgent(
        agent_id=str(AgentId.mint(user_id, workspace_id, kind)),
        user_id=user_id,
        workspace_id=workspace_id,
        kind=kind,
        created_at=now,
        updated_at=now,
        **fields,
    )


def _event(kind: str, agent: DelegatedAgent) -> EventEnvelope:
    # A per-user stream: only the owner may read these records, so they stay
    # off the Workspace stream other members can see.
    return EventEnvelope(
        type=kind,
        event_id=f"{kind}:{agent.agent_id}:{agent.revision}",
        stream_scope=f"delegated-agents:{agent.user_id}",
        correlation_id=agent.agent_id,
        source="maistro.workspaces.agent_delegation",
        actor_id=agent.user_id,
        payload=agent.model_dump(mode="json"),
    )


def _require_user(user_id: str) -> None:
    if user_id.strip() == TASK_SERVICE_PRINCIPAL_ID:
        raise ValueError("the task-service principal cannot own delegated agents")


def _require_future(limits: DelegationLimits) -> None:
    if limits.expired(datetime.now(UTC)):
        raise ValueError("expires_at must be in the future")


def _require_within(parent: DelegatedAgent, limits: DelegationLimits) -> None:
    if not parent.limits.may_delegate:
        raise ValueError("the parent agent may not delegate")
    if parent.retired_at is not None:
        raise ValueError("the parent agent is retired")
    excess = limits.excess_over(parent.limits)
    if excess:
        raise ValueError(f"exceeds the parent agent's limits: {', '.join(excess)}")


def _require_children_within(
    agents: list[DelegatedAgent], agent_id: str, limits: DelegationLimits
) -> None:
    now = datetime.now(UTC)
    for child in agents:
        if child.parent_agent_id != agent_id or child.kind is not AgentKind.TASK:
            continue
        if child.retired_at is not None or child.limits.expired(now):
            continue
        if not limits.may_delegate or child.limits.excess_over(limits):
            raise ValueError(f"narrow or retire task agent {child.agent_id} first")


class DelegatedAgents:
    """The delegated agents each user owns.

    M1 product-local projection: Agent
    """

    def __init__(self, rows: AgentBackend, *, workspace_store: Any, event_store: Any = None):
        self._rows = rows
        self._authorizer = WorkspaceAuthorizer(workspace_store)
        self._events = event_store

    async def ensure_persistent(
        self, user_id: str, workspace_id: str | None = None
    ) -> DelegatedAgent:
        """Return the user's persistent agent in this scope, creating it once."""
        _require_user(user_id)
        if workspace_id is None:
            return await self._ensure(user_id, None, None, DelegationLimits())
        await self._authorizer.require(user_id, workspace_id, WorkspaceAction.ADMINISTER)
        root = await self._ensure(user_id, None, None, DelegationLimits())
        return await self._ensure(user_id, workspace_id, root.agent_id, DEFAULT_LIMITS)

    async def create_task(
        self, user_id: str, *, parent_agent_id: str, task_id: str, limits: DelegationLimits
    ) -> DelegatedAgent:
        _require_future(limits)
        scope = await self.get(user_id, parent_agent_id)
        if scope.workspace_id is None:
            raise ValueError("a task agent needs a parent inside a Workspace")
        async with self._rows.write(user_id, scope.workspace_id) as tx:
            parent = await self._owned(tx, user_id, parent_agent_id, WorkspaceAction.ADMINISTER)
            _require_within(parent, limits)
            child = _new(
                user_id,
                parent.workspace_id,
                AgentKind.TASK,
                parent_agent_id=parent_agent_id,
                task_id=task_id,
                limits=limits,
            )
            event = _event(CREATED_EVENT, child)
            await tx.insert(child)
        await self._publish(event)
        return child

    async def get(self, user_id: str, agent_id: str) -> DelegatedAgent:
        try:
            parsed = AgentId.parse(agent_id)
        except ValueError:
            raise AgentNotFound("no such agent") from None
        if parsed.user_id != user_id:
            raise AgentNotFound("no such agent")
        agent = await self._rows.load(agent_id)
        if agent is None or agent.user_id != user_id:
            raise AgentNotFound("no such agent")
        if agent.workspace_id is not None:
            try:
                await self._authorizer.require(user_id, agent.workspace_id, WorkspaceAction.VIEW)
            except WorkspaceAuthorizationDenied:
                raise AgentNotFound("no such agent") from None
        return agent

    async def list(self, user_id: str, *, include_retired: bool = False) -> list[DelegatedAgent]:
        visible: dict[str | None, bool] = {None: True}
        found = []
        for agent in await self._rows.owned(user_id):
            if agent.retired_at is not None and not include_retired:
                continue
            if agent.workspace_id not in visible:
                visible[agent.workspace_id] = await self._can_view(user_id, agent)
            if visible[agent.workspace_id]:
                found.append(agent)
        return found

    async def update(
        self, user_id: str, agent_id: str, limits: DelegationLimits, *, expected_revision: int
    ) -> DelegatedAgent:
        _require_future(limits)
        scope = await self.get(user_id, agent_id)
        async with self._rows.write(user_id, scope.workspace_id) as tx:
            agent = await self._live(tx, user_id, agent_id, expected_revision)
            if agent.kind is AgentKind.TASK:
                parent = await self._owned(
                    tx, user_id, str(agent.parent_agent_id), WorkspaceAction.ADMINISTER
                )
                _require_within(parent, limits)
            _require_children_within(await tx.owned(user_id), agent_id, limits)
            changed = agent.model_copy(
                update={
                    "limits": limits,
                    "revision": agent.revision + 1,
                    "updated_at": datetime.now(UTC),
                }
            )
            event = _event(UPDATED_EVENT, changed)
            await tx.replace(changed)
        await self._publish(event)
        return changed

    async def retire(
        self, user_id: str, agent_id: str, *, expected_revision: int
    ) -> DelegatedAgent:
        """End a task agent and every task agent below it."""
        scope = await self.get(user_id, agent_id)
        if scope.kind is not AgentKind.TASK:
            raise ValueError("only task agents are retired; revoke a persistent agent's grant")
        async with self._rows.write(user_id, scope.workspace_id) as tx:
            agent = await self._live(tx, user_id, agent_id, expected_revision)
            now = datetime.now(UTC)
            retired: list[DelegatedAgent] = []
            candidates = [a for a in await tx.owned(user_id) if a.retired_at is None]
            pending = [agent]
            while pending:
                current = pending.pop()
                pending += [a for a in candidates if a.parent_agent_id == current.agent_id]
                done = current.model_copy(
                    update={"retired_at": now, "updated_at": now, "revision": current.revision + 1}
                )
                await tx.replace(done)
                retired.append(done)
        for done in retired:
            await self._publish(_event(RETIRED_EVENT, done))
        return retired[0]

    async def resolve(
        self, agent_id: str, *, user_id: str, workspace_id: str, permission: str
    ) -> DelegatedAgent:
        """Return the record that currently authorizes ``permission``, or refuse.

        The whole line of task agents above this one must still be live and
        still allow it. The caller has already checked Workspace ownership.
        """
        agent = await self._rows.load(agent_id)
        if agent is None or (agent.user_id, agent.workspace_id) != (user_id, workspace_id):
            raise AgentAuthorityRefused("no agent authority")
        now = datetime.now(UTC)
        current: DelegatedAgent | None = agent
        child: DelegatedAgent | None = None
        while True:
            if current is None or not _allows(current, permission, now, child):
                raise AgentAuthorityRefused("no agent authority", "agent authority not live")
            if current.kind is AgentKind.PERSISTENT:
                return agent
            child = current
            current = await self._rows.load(str(current.parent_agent_id))

    async def _ensure(
        self, user_id: str, workspace_id: str | None, parent: str | None, limits: DelegationLimits
    ) -> DelegatedAgent:
        candidate = _new(
            user_id, workspace_id, AgentKind.PERSISTENT, parent_agent_id=parent, limits=limits
        )
        event = _event(CREATED_EVENT, candidate)
        async with self._rows.write(user_id, workspace_id) as tx:
            if workspace_id is not None:
                await tx.require(user_id, workspace_id, WorkspaceAction.ADMINISTER)
            created = await tx.insert(candidate)
            if not created:
                candidate = next(
                    a
                    for a in await tx.owned(user_id)
                    if a.kind is AgentKind.PERSISTENT
                    and a.workspace_id == workspace_id
                    and a.retired_at is None
                )
        if created:
            await self._publish(event)
        return candidate

    async def _owned(
        self, tx: AgentWrite, user_id: str, agent_id: str, action: WorkspaceAction
    ) -> DelegatedAgent:
        agent = await tx.load(agent_id)
        if agent is None:
            raise AgentNotFound("no such agent")
        if agent.workspace_id is not None:
            await tx.require(user_id, agent.workspace_id, action)
        return agent

    async def _live(
        self, tx: AgentWrite, user_id: str, agent_id: str, expected_revision: int
    ) -> DelegatedAgent:
        agent = await self._owned(tx, user_id, agent_id, WorkspaceAction.ADMINISTER)
        if agent.retired_at is not None:
            raise ValueError("the agent is retired")
        if agent.revision != expected_revision:
            raise AgentRevisionConflict(f"agent is at revision {agent.revision}")
        return agent

    async def _can_view(self, user_id: str, agent: DelegatedAgent) -> bool:
        try:
            await self.get(user_id, agent.agent_id)
        except AgentNotFound:
            return False
        return True

    async def _publish(self, event: EventEnvelope) -> None:
        if self._events is not None:
            await self._events.append(event)


def _allows(
    agent: DelegatedAgent, permission: str, now: datetime, child: DelegatedAgent | None
) -> bool:
    if agent.retired_at is not None or agent.limits.expired(now):
        return False
    if child is not None and (
        not agent.limits.may_delegate or child.limits.excess_over(agent.limits)
    ):
        return False
    return permission in agent.limits.permissions and permission not in agent.limits.approvals


__all__ = ["CREATED_EVENT", "DEFAULT_LIMITS", "RETIRED_EVENT", "UPDATED_EVENT", "DelegatedAgents"]
