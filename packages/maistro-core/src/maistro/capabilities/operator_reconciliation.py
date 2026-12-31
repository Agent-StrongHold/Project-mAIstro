"""Scoped operator access to ambiguous Invocation reconciliation (#3341).

This service grants no permissions and never dispatches a provider call.
Workspace ownership decides who may inspect or submit evidence. The
Invocation authority owns the disposition, the audit record, and the quota
repair that follows settlement.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from maistro.capabilities.effect_context import CapabilityEffectContext
from maistro.capabilities.invocation import (
    Invocation,
    InvocationUsage,
    ReconciliationDisposition,
)
from maistro.projects.scope_store import ProjectScopeStore
from maistro.workspaces.authorization import (
    WorkspaceAction,
    WorkspaceAuthorizationDenied,
    WorkspaceAuthorizer,
)
from maistro.workspaces.store import WorkspaceStore

__all__ = [
    "InvocationNotVisible",
    "OperatorInvocationReconciliation",
]


class InvocationNotVisible(LookupError):
    """Missing, foreign, and unauthorized records share one public answer."""

    def __init__(self) -> None:
        super().__init__("Invocation not found")


def _scope(invocation: Invocation) -> tuple[str, str]:
    workspace_id = invocation.workspace_id or invocation.binding.workspace_id
    project_id = invocation.project_id or invocation.binding.project_id
    return workspace_id, project_id


class OperatorInvocationReconciliation:
    """List and settle ambiguous Invocations inside one Workspace Project."""

    def __init__(
        self,
        effects: CapabilityEffectContext,
        workspaces: WorkspaceStore,
        projects: ProjectScopeStore,
    ) -> None:
        self.effects = effects
        self._workspaces = WorkspaceAuthorizer(workspaces)
        self._projects = projects

    async def authorize(self, *, principal_id: str, workspace_id: str, project_id: str) -> None:
        """Require Workspace ownership and a Project that belongs to it."""

        try:
            await self._workspaces.require(principal_id, workspace_id, WorkspaceAction.ADMINISTER)
        except WorkspaceAuthorizationDenied as exc:
            raise InvocationNotVisible from exc
        project = await self._projects.get(project_id)
        if project is None or project.workspace_id != workspace_id:
            raise InvocationNotVisible

    async def list_ambiguous(
        self,
        *,
        principal_id: str,
        workspace_id: str,
        project_id: str,
        stale_before: datetime,
    ) -> list[Invocation]:
        """Return this Project's evidence-requiring Invocations."""

        await self.authorize(
            principal_id=principal_id,
            workspace_id=workspace_id,
            project_id=project_id,
        )
        found = await self.effects.invocations.discover_ambiguous(stale_before=stale_before)
        return [item for item in found if _scope(item) == (workspace_id, project_id)]

    async def get(
        self,
        invocation_id: str,
        *,
        principal_id: str,
        workspace_id: str,
        project_id: str,
    ) -> Invocation:
        """Return one Invocation when it belongs to the authorized Project."""

        await self.authorize(
            principal_id=principal_id,
            workspace_id=workspace_id,
            project_id=project_id,
        )
        item = await self.effects.invocation_store.get(invocation_id)
        if item is None or _scope(item) != (workspace_id, project_id):
            raise InvocationNotVisible
        return item

    async def resolve(
        self,
        invocation_id: str,
        *,
        principal_id: str,
        workspace_id: str,
        project_id: str,
        disposition: ReconciliationDisposition,
        reason: str,
        evidence: Any | None,
        result: Any | None = None,
        usage: InvocationUsage | None = None,
        stale_before: datetime | None = None,
    ) -> Invocation:
        """Apply operator evidence through the canonical Invocation authority."""

        await self.get(
            invocation_id,
            principal_id=principal_id,
            workspace_id=workspace_id,
            project_id=project_id,
        )
        return await self.effects.invocations.reconcile(
            invocation_id,
            disposition=disposition,
            source="operator-api",
            actor=principal_id,
            reason=reason,
            evidence=evidence,
            workspace_id=workspace_id,
            project_id=project_id,
            result=result,
            stale_before=stale_before,
            usage=usage,
        )
