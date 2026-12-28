"""The per-Workspace self-improvement feature flag (ADR-122826-b452, #2886).

An owner turning this flag on is the standing approval for run-scoped
evaluation effects in that Workspace. The flag lives on the canonical
``Workspace.metadata`` record, which no API lets a client write directly, and
every read goes back to the store: turning it off, or the enabling principal
losing ownership, takes effect on the next read.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from maistro.workspaces.authorization import (
    WorkspaceAction,
    WorkspaceAuthorizationDenied,
    WorkspaceAuthorizer,
)
from maistro.workspaces.model import Workspace, WorkspaceNotFound
from maistro.workspaces.store import WorkspaceStore

#: Metadata key and the name recorded on every approval this flag grants.
SELF_IMPROVEMENT_FLAG = "self_improvement"


class _StoredGrant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled_by: str = Field(min_length=1, pattern=r"\S")
    enabled_at: AwareDatetime


class SelfImprovementFlag(BaseModel):
    """The effective state of one Workspace's self-improvement flag."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: str
    enabled: bool = False
    enabled_by: str | None = None
    enabled_at: datetime | None = None


def _stored_grant(workspace: Workspace) -> _StoredGrant | None:
    raw = workspace.metadata.get(SELF_IMPROVEMENT_FLAG)
    if raw is None:
        return None
    try:
        return _StoredGrant.model_validate(raw)
    except ValidationError:
        # An unreadable grant authorizes nothing.
        return None


class SelfImprovementSettings:
    """Read and change the self-improvement flag on the canonical Workspace store."""

    def __init__(self, workspaces: WorkspaceStore) -> None:
        self._workspaces = workspaces
        self._authorizer = WorkspaceAuthorizer(workspaces)

    async def read(self, workspace_id: str) -> SelfImprovementFlag:
        """Return the effective flag, freshly read from the durable store.

        A missing Workspace, an absent or malformed grant, and a grant whose
        enabling principal is no longer an owner all read as off.
        """
        workspace = await self._workspaces.get(workspace_id)
        if workspace is None:
            return SelfImprovementFlag(workspace_id=workspace_id)
        return await self._effective(workspace)

    async def set_enabled(
        self, workspace_id: str, *, enabled: bool, principal_id: str
    ) -> SelfImprovementFlag:
        """Turn the flag on or off. Only a Workspace owner may do either.

        Enabling an already effective flag keeps the original grant, so the
        record keeps naming who first approved it and when.
        """
        await self._authorizer.require(principal_id, workspace_id, WorkspaceAction.ADMINISTER)
        workspace = await self._workspaces.get(workspace_id, principal_id=principal_id)
        if workspace is None:
            raise WorkspaceNotFound(workspace_id)
        metadata = dict(workspace.metadata)
        if enabled:
            current = await self._effective(workspace)
            if current.enabled:
                return current
            grant = _StoredGrant(enabled_by=principal_id, enabled_at=datetime.now(UTC))
            metadata[SELF_IMPROVEMENT_FLAG] = grant.model_dump(mode="json")
        else:
            metadata.pop(SELF_IMPROVEMENT_FLAG, None)
        updated = await self._workspaces.update(
            workspace.model_copy(update={"metadata": metadata}), principal_id=principal_id
        )
        return await self._effective(updated)

    async def _effective(self, workspace: Workspace) -> SelfImprovementFlag:
        off = SelfImprovementFlag(workspace_id=workspace.workspace_id)
        grant = _stored_grant(workspace)
        if grant is None:
            return off
        try:
            await self._authorizer.require(
                grant.enabled_by, workspace.workspace_id, WorkspaceAction.ADMINISTER
            )
        except WorkspaceAuthorizationDenied:
            return off
        return SelfImprovementFlag(
            workspace_id=workspace.workspace_id,
            enabled=True,
            enabled_by=grant.enabled_by,
            enabled_at=grant.enabled_at,
        )


__all__ = ["SELF_IMPROVEMENT_FLAG", "SelfImprovementFlag", "SelfImprovementSettings"]
