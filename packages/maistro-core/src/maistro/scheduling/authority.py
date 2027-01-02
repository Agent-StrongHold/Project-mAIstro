"""Per-firing authority for schedule admission (#3344).

A schedule is a standing grant. Membership, role, project access and budget
can change between firings, so each admission rechecks them and pauses the
schedule with a reason the operator can read.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from maistro.graph.templates import template_usable_in
from maistro.projects.scope import ProjectScopeDenied
from maistro.workspaces.agent_delegation.identity import AgentId, is_agent_id
from maistro.workspaces.agent_delegation.model import WORKSPACE_AGENT_PREFIX

if TYPE_CHECKING:
    from maistro.graph.definitions import GraphTemplate
    from maistro.projects.scope_store import ProjectScopeStore
    from maistro.scheduling.model import Schedule
    from maistro.workspaces.store import WorkspaceStore

ScheduleBudgetCheck = Callable[["Schedule"], Awaitable[str | None]]


class ScheduleAccessPaused(Exception):
    """Admission refused this firing and the schedule should pause."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def schedule_actor_user_id(actor_principal_id: str | None) -> str | None:
    """The Workspace member whose authority a firing spends.

    A delegated agent ID names its owning user. The Workspace Agent principal
    is handled separately: it belongs to one Workspace and is not a member row.
    """
    if actor_principal_id is None or not actor_principal_id.strip():
        return None
    if actor_principal_id.startswith(WORKSPACE_AGENT_PREFIX):
        return None
    if is_agent_id(actor_principal_id):
        try:
            return AgentId.parse(actor_principal_id).user_id
        except ValueError:
            return actor_principal_id
    return actor_principal_id


async def require_schedule_firing(
    schedule: Schedule,
    template: GraphTemplate,
    *,
    workspace_store: WorkspaceStore | None,
    project_store: ProjectScopeStore | None,
    budget_check: ScheduleBudgetCheck | None,
) -> None:
    """Refuse a firing that no longer has authority, naming why."""
    if not template_usable_in(template, schedule.workspace_id):
        raise ScheduleAccessPaused(
            f"template {template.template_id!r} belongs to another Workspace"
        )

    actor = schedule.actor_principal_id
    user_id = schedule_actor_user_id(actor)
    if workspace_store is not None:
        await _require_membership(schedule, actor, user_id, workspace_store)
    if project_store is not None:
        await _require_project(schedule, user_id, project_store)
    if budget_check is not None:
        reason = await budget_check(schedule)
        if reason:
            raise ScheduleAccessPaused(reason)


async def _require_membership(
    schedule: Schedule,
    actor: str | None,
    user_id: str | None,
    workspace_store: WorkspaceStore,
) -> None:
    if actor is not None and actor.startswith(WORKSPACE_AGENT_PREFIX):
        owned = actor.removeprefix(WORKSPACE_AGENT_PREFIX)
        if owned != schedule.workspace_id:
            raise ScheduleAccessPaused("Workspace Agent cannot fire another Workspace's schedule")
        if await workspace_store.get(schedule.workspace_id) is None:
            raise ScheduleAccessPaused("membership lost: Workspace no longer exists")
        return
    if user_id is None:
        raise ScheduleAccessPaused("membership lost: schedule has no actor")
    membership = await workspace_store.get_membership(schedule.workspace_id, user_id=user_id)
    if membership is None:
        raise ScheduleAccessPaused("membership lost")
    if not membership.can_contribute:
        raise ScheduleAccessPaused("role cannot contribute")


async def _require_project(
    schedule: Schedule,
    user_id: str | None,
    project_store: ProjectScopeStore,
) -> None:
    try:
        project = await project_store.get(schedule.project_id, principal_id=user_id)
    except ProjectScopeDenied as exc:
        raise ScheduleAccessPaused("project access lost") from exc
    if project is None:
        raise ScheduleAccessPaused("project access lost")
    if project.workspace_id != schedule.workspace_id:
        raise ScheduleAccessPaused("project belongs to another Workspace")
