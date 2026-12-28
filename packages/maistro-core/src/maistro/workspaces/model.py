from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _naive_as_utc(value: datetime) -> datetime:
    """A bare wall-clock value here means UTC, not the reading process's zone.

    `astimezone()` on a naive datetime asks the platform to guess the zone it
    was written in, so the same stored row would decode to a different instant
    depending on which host reads it (#1149). Matches the normalization
    `maistro.scheduling.model.Schedule` already applies to its own timestamps.

    Awareness is determined by `utcoffset()`, not merely by `tzinfo is not
    None`: a `tzinfo` object that itself returns `None` from `utcoffset()` is
    naive per Python's own definition and must still be normalized to UTC.
    """

    return value if value.utcoffset() is not None else value.replace(tzinfo=UTC)


class WorkspaceRole(StrEnum):
    MEMBER = "member"
    CONTRIBUTOR = "contributor"
    OWNER = "owner"


class Workspace(BaseModel):
    """A durable MAIstro product environment.

    Workspace identity and Workspace access are intentionally separate.
    Ownership is represented by WorkspaceMembership, not by a user field on the
    Workspace record itself.
    """

    model_config = ConfigDict(extra="forbid")

    workspace_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str
    description: str = ""
    metadata: dict[str, object] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("workspace_id", "name")
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value

    @model_validator(mode="after")
    def _normalize_timestamps(self) -> Workspace:
        object.__setattr__(self, "created_at", _naive_as_utc(self.created_at))
        object.__setattr__(self, "updated_at", _naive_as_utc(self.updated_at))
        return self


class WorkspaceMembership(BaseModel):
    """One user's access relationship to one Workspace."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: str
    user_id: str
    role: WorkspaceRole = WorkspaceRole.MEMBER
    added_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("workspace_id", "user_id")
    @classmethod
    def _require_non_blank_identity(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value

    @model_validator(mode="after")
    def _normalize_added_at(self) -> WorkspaceMembership:
        object.__setattr__(self, "added_at", _naive_as_utc(self.added_at))
        return self

    @property
    def can_use(self) -> bool:
        return True

    @property
    def can_contribute(self) -> bool:
        return self.role in {WorkspaceRole.CONTRIBUTOR, WorkspaceRole.OWNER}

    @property
    def can_administer(self) -> bool:
        return self.role is WorkspaceRole.OWNER


#: Metadata key of the self-improvement grant (ADR-122826-b452).
SELF_IMPROVEMENT_FLAG = "self_improvement"


def without_owner_grant(workspace: Workspace, user_id: str) -> Workspace | None:
    """``workspace`` without the self-improvement grant ``user_id`` enabled.

    Stores apply this in the same write that ends ``user_id``'s ownership, so
    the grant cannot come back if that principal later becomes an owner again.
    Returns ``None`` when there is nothing to revoke.
    """
    grant = workspace.metadata.get(SELF_IMPROVEMENT_FLAG)
    if not isinstance(grant, dict) or grant.get("enabled_by") != user_id:
        return None
    metadata = {k: v for k, v in workspace.metadata.items() if k != SELF_IMPROVEMENT_FLAG}
    return workspace.model_copy(update={"metadata": metadata, "updated_at": datetime.now(UTC)})


def creation_memberships(
    workspace: Workspace,
    creator_user_id: str,
    initial_memberships: Mapping[str, WorkspaceRole] | None,
) -> list[WorkspaceMembership]:
    """Validate the entire initial roster before any canonical create write.

    Convergence imports supply a roster once, in the identity/Root transaction,
    never as later membership upserts which could undo a concurrent revocation.
    Ordinary creates still provision only their creator as owner.
    """
    roles = {creator_user_id: WorkspaceRole.OWNER, **(initial_memberships or {})}
    memberships = [
        WorkspaceMembership(
            workspace_id=workspace.workspace_id,
            user_id=user_id,
            role=role,
            added_at=workspace.created_at,
        )
        for user_id, role in roles.items()
    ]
    if roles[creator_user_id] != WorkspaceRole.OWNER:
        raise ValueError("the Workspace creator must be an owner")
    return memberships


# Backward-compatible alias: WorkspaceMembership is the canonical identity;
# WorkspaceMember remains only for pre-convergence import compatibility.
WorkspaceMember = WorkspaceMembership


class WorkspaceNotFound(KeyError):
    pass


class WorkspaceDeleted(KeyError):
    """The Workspace's id was deleted and can never be re-created (#37).

    Deletion is the one irreversible fact the canonical store records: a
    tombstone row joins the Workspace row's delete in the same transaction,
    so no later caller — a convergence import replaying a stale mirror, a
    provisioning helper that kept the id in configuration, a recovery tool —
    can mint a new authority under a deleted id. A Workspace that never
    existed raises :class:`WorkspaceNotFound`; only a deleted one raises
    this.
    """


class WorkspaceAccessDenied(PermissionError):
    pass


class WorkspaceOwnershipError(ValueError):
    pass


__all__ = [
    "SELF_IMPROVEMENT_FLAG",
    "Workspace",
    "WorkspaceAccessDenied",
    "WorkspaceDeleted",
    "WorkspaceMember",
    "WorkspaceMembership",
    "WorkspaceNotFound",
    "WorkspaceOwnershipError",
    "WorkspaceRole",
    "without_owner_grant",
]
