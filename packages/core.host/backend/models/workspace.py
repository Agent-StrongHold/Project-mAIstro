"""Hive presentation models over the canonical MAIstro Workspace authority.

`maistro.workspaces` owns Workspace identity, name, and membership. Hive keeps
only persona/UI choices that are specific to this product, keyed by the
canonical ``workspace_id``. `Workspace` remains the HTTP response shape so the
existing frontend does not have to learn where each field is persisted.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from maistro.branding.policy import TenantBrandingDeclaration

WorkspaceRole = Literal["owner", "editor", "viewer"]


class WorkspaceMember(BaseModel):
    """HTTP projection of a canonical WorkspaceMembership."""

    model_config = ConfigDict(extra="ignore")

    user_id: str
    role: WorkspaceRole = "owner"


class AgentToolBinding(BaseModel):
    """Per-workspace Hive override on top of the persona's declared tools."""

    model_config = ConfigDict(extra="ignore")

    agent_id: str
    tools: list[str] = Field(default_factory=list)
    prompt_fragment: str = ""


class WorkspacePresentation(BaseModel):
    """Hive-owned fields attached to one canonical Workspace identity.

    The key is a foreign identity reference, not another Workspace ID owner.
    Name, membership, and creation time are deliberately absent.
    """

    model_config = ConfigDict(extra="ignore")

    workspace_id: str
    persona_template_id: str
    checklist: list[str] = Field(default_factory=list)
    tool_bindings: list[AgentToolBinding] = Field(default_factory=list)
    theme_id: str = "default"
    voice_tone_override: str | None = None
    #: The tenant's declared outward branding posture (#2716). ``None`` means
    #: "never declared", which resolves to ``standard`` -- the storage half of
    #: "tenant policy enforced server-side"; every surface reads the resolved
    #: policy through ``services.tenant_branding``, never this field directly.
    branding: TenantBrandingDeclaration | None = None
    active: bool = True
    updated_at: datetime

    @property
    def id(self) -> str:
        """Generic Hive persistence key, derived from the canonical identity."""
        return self.workspace_id


class Workspace(BaseModel):
    """Compatibility response composed from canonical + Hive-owned records."""

    model_config = ConfigDict(extra="ignore")

    id: str
    persona_template_id: str
    name: str
    members: list[WorkspaceMember] = Field(default_factory=list)
    checklist: list[str] = Field(default_factory=list)
    tool_bindings: list[AgentToolBinding] = Field(default_factory=list)
    theme_id: str = "default"
    voice_tone_override: str | None = None
    active: bool = True
    created_at: datetime
    updated_at: datetime
