"""Workspace budget management API (ADR-122926-9d21, #3339).

Users create, read, change and remove budgets and read usage. Changes are
audited by the core service. The Agent cannot raise a limit through this
surface because the caller is the authenticated user.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.identity import Principal
from maistro.quota.budgets import (
    BudgetLimitRaiseDenied,
    BudgetNotFound,
    BudgetScope,
    BudgetService,
    BudgetUnit,
    UserBudget,
)
from maistro.workspaces import WorkspaceStore
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

router = APIRouter(prefix="/{workspace_id}/budgets", tags=["budgets"])
__all__ = [
    "create_budget",
    "delete_budget",
    "get_budget",
    "list_budgets",
    "read_budget_usage",
    "router",
    "set_model_price",
    "update_budget",
]


class BudgetCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: BudgetUnit
    limit: int = Field(ge=0)
    scope: BudgetScope = BudgetScope.WORKSPACE
    scope_id: str | None = Field(default=None, max_length=256)
    period: str | None = None
    timezone: str = Field(default="UTC", max_length=64)
    parent_budget_id: str | None = Field(default=None, max_length=128)


class BudgetUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int | None = Field(default=None, ge=0)
    period: str | None = None
    timezone: str | None = Field(default=None, max_length=64)


class ModelPriceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    micro_usd_per_token: int = Field(ge=0)


_service: BudgetService | None = None


def configure_budgets(service: BudgetService | None) -> None:
    """Bind the process budget service; ``None`` takes routes offline."""
    global _service
    _service = service


def get_budgets() -> BudgetService:
    if _service is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Budgets are not configured")
    return _service


Budgets = Annotated[BudgetService, Depends(get_budgets)]
Workspaces = Annotated[WorkspaceStore, Depends(get_workspace_store)]


def _view(budget: UserBudget) -> dict[str, Any]:
    return {
        "budget_id": budget.budget_id,
        "workspace_id": budget.workspace_id,
        "unit": str(budget.unit),
        "limit": budget.limit,
        "scope": str(budget.scope),
        "scope_id": budget.scope_id,
        "period": budget.period,
        "timezone": budget.timezone,
        "parent_budget_id": budget.parent_budget_id,
    }


async def _member(store: WorkspaceStore, workspace_id: str, auth: Principal | None) -> str:
    caller = user_id(auth)
    if auth is not None and auth.is_admin:
        if await store.get(workspace_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")
        return caller
    membership = await require_workspace_membership(store, workspace_id, caller)
    return membership.user_id if hasattr(membership, "user_id") else caller


async def _writer(store: WorkspaceStore, workspace_id: str, auth: Principal | None) -> str:
    caller = await _member(store, workspace_id, auth)
    if auth is not None and auth.is_admin:
        return caller
    membership = await require_workspace_membership(store, workspace_id, caller)
    if not membership.can_contribute:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Workspace contributor permission required")
    return caller


async def _owned(service: BudgetService, workspace_id: str, budget_id: str) -> UserBudget:
    try:
        budget = await service.get(budget_id)
    except BudgetNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Budget not found") from exc
    if budget.workspace_id != workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Budget not found")
    return budget


@router.get("")
async def list_budgets(
    workspace_id: str, auth: RequireAuth, store: Workspaces, service: Budgets
) -> list[dict[str, Any]]:
    await _member(store, workspace_id, auth)
    return [_view(budget) for budget in await service.list_workspace(workspace_id)]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_budget(
    workspace_id: str,
    body: BudgetCreateBody,
    auth: RequireAuth,
    store: Workspaces,
    service: Budgets,
) -> dict[str, Any]:
    actor = await _writer(store, workspace_id, auth)
    try:
        created = await service.create(
            workspace_id=workspace_id,
            actor_id=actor,
            unit=body.unit,
            limit=body.limit,
            scope=body.scope,
            scope_id=body.scope_id,
            period=body.period,
            timezone=body.timezone,
            parent_budget_id=body.parent_budget_id,
        )
    except (ValueError, BudgetNotFound) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    return _view(created)


@router.put("/prices/{model:path}")
async def set_model_price(
    workspace_id: str,
    model: str,
    body: ModelPriceBody,
    auth: RequireAuth,
    store: Workspaces,
    service: Budgets,
) -> dict[str, Any]:
    actor = await _writer(store, workspace_id, auth)
    await service.set_price(workspace_id, model, body.micro_usd_per_token, actor_id=actor)
    return {"model": model, "micro_usd_per_token": body.micro_usd_per_token}


@router.get("/{budget_id}")
async def get_budget(
    workspace_id: str,
    budget_id: str,
    auth: RequireAuth,
    store: Workspaces,
    service: Budgets,
) -> dict[str, Any]:
    await _member(store, workspace_id, auth)
    return _view(await _owned(service, workspace_id, budget_id))


@router.get("/{budget_id}/usage")
async def read_budget_usage(
    workspace_id: str,
    budget_id: str,
    auth: RequireAuth,
    store: Workspaces,
    service: Budgets,
) -> dict[str, Any]:
    await _member(store, workspace_id, auth)
    await _owned(service, workspace_id, budget_id)
    usage = await service.usage(budget_id)
    return {
        "budget_id": usage.budget_id,
        "spent": usage.spent,
        "held": usage.held,
        "limit": usage.limit,
        "available": usage.available,
    }


@router.patch("/{budget_id}")
async def update_budget(
    workspace_id: str,
    budget_id: str,
    body: BudgetUpdateBody,
    auth: RequireAuth,
    store: Workspaces,
    service: Budgets,
) -> dict[str, Any]:
    actor = await _writer(store, workspace_id, auth)
    await _owned(service, workspace_id, budget_id)
    try:
        updated = await service.update(
            budget_id,
            actor_id=actor,
            limit=body.limit,
            period=body.period,
            timezone=body.timezone,
        )
    except BudgetLimitRaiseDenied as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    return _view(updated)


@router.delete("/{budget_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_budget(
    workspace_id: str,
    budget_id: str,
    auth: RequireAuth,
    store: Workspaces,
    service: Budgets,
) -> None:
    actor = await _writer(store, workspace_id, auth)
    await _owned(service, workspace_id, budget_id)
    await service.delete(budget_id, actor_id=actor)
