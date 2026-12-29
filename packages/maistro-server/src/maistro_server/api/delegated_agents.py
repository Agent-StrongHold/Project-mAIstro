"""The caller's delegated agents and their authority records (#3372).

Every route acts as the authenticated user. The server issues IDs, and an
agent owned by someone else answers exactly like one that does not exist.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Annotated, Any, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from maistro.workspaces.agent_delegation import WorkshopAgentGrantStore
from maistro.workspaces.agent_delegation.agents import DelegatedAgents
from maistro.workspaces.agent_delegation.identity import (
    AgentNotFound,
    AgentRevisionConflict,
    DelegatedAgent,
    DelegationLimits,
)
from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workshop_agent_grants import get_workshop_agent_grant_store
from maistro_server.api.workspace_access import user_id, workspace_denial

__all__ = [
    "create_task_agent",
    "ensure_persistent_agent",
    "get_delegated_agent",
    "list_delegated_agents",
    "retire_delegated_agent",
    "router",
    "update_delegated_agent",
]

router = APIRouter(prefix="/delegated-agents", tags=["delegated-agents"])
_T = TypeVar("_T")


def _agents(
    store: Annotated[WorkshopAgentGrantStore, Depends(get_workshop_agent_grant_store)],
) -> DelegatedAgents:
    return store.agents


_Agents = Annotated[DelegatedAgents, Depends(_agents)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EnsureAgentBody(_Body):
    #: Omit for the persistent agent above all Workspaces.
    workspace_id: str | None = Field(
        default=None, min_length=1, max_length=256, pattern=r"^[^\x00]+$"
    )


class CreateTaskAgentBody(_Body):
    parent_agent_id: str
    task_id: str = Field(min_length=1, max_length=256)
    limits: DelegationLimits


class UpdateAgentBody(_Body):
    expected_revision: int = Field(ge=1)
    limits: DelegationLimits

    @field_validator("limits")
    @classmethod
    def _complete(cls, limits: DelegationLimits) -> DelegationLimits:
        # Replacing every limit means an omitted field would silently clear
        # approvals or expiry.
        missing = DelegationLimits.model_fields.keys() - limits.model_fields_set
        if missing:
            raise ValueError(f"limits must state every field; missing {sorted(missing)}")
        return limits


async def _answer(call: Awaitable[_T]) -> _T:
    try:
        return await call
    except AgentNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agent not found") from exc
    except WorkspaceAuthorizationDenied as exc:
        raise workspace_denial(exc) from exc
    except AgentRevisionConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid agent record") from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@router.post("/persistent", response_model=DelegatedAgent)
async def ensure_persistent_agent(body: EnsureAgentBody, auth: RequireAuth, agents: _Agents) -> Any:
    return await _answer(agents.ensure_persistent(user_id(auth), body.workspace_id))


@router.post("/tasks", response_model=DelegatedAgent, status_code=status.HTTP_201_CREATED)
async def create_task_agent(body: CreateTaskAgentBody, auth: RequireAuth, agents: _Agents) -> Any:
    return await _answer(
        agents.create_task(
            user_id(auth),
            parent_agent_id=body.parent_agent_id,
            task_id=body.task_id,
            limits=body.limits,
        )
    )


@router.get("", response_model=list[DelegatedAgent])
async def list_delegated_agents(
    auth: RequireAuth, agents: _Agents, include_retired: bool = False
) -> Any:
    return await agents.list(user_id(auth), include_retired=include_retired)


@router.get("/{agent_id}", response_model=DelegatedAgent)
async def get_delegated_agent(agent_id: str, auth: RequireAuth, agents: _Agents) -> Any:
    return await _answer(agents.get(user_id(auth), agent_id))


@router.put("/{agent_id}/limits", response_model=DelegatedAgent)
async def update_delegated_agent(
    agent_id: str, body: UpdateAgentBody, auth: RequireAuth, agents: _Agents
) -> Any:
    return await _answer(
        agents.update(
            user_id(auth), agent_id, body.limits, expected_revision=body.expected_revision
        )
    )


@router.delete("/{agent_id}", response_model=DelegatedAgent)
async def retire_delegated_agent(
    agent_id: str,
    expected_revision: Annotated[int, Query(ge=1)],
    auth: RequireAuth,
    agents: _Agents,
) -> Any:
    return await _answer(
        agents.retire(user_id(auth), agent_id, expected_revision=expected_revision)
    )
