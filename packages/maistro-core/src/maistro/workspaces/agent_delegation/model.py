"""Delegation grant model: a Workspace-scoped Workshop Agent principal (#2882).

M1 product-local projection: Agent

A Workspace owner (or any principal holding ADMINISTER, #1150) may delegate a
Workshop Agent principal scoped to exactly one Workspace. The grant records
who granted it, which agent principal it names, the Workspace (and through it
its Projects) it covers, when it was granted and revoked, and the provenance
of that decision. It is authority only: the agent itself (composer, Goal
reconciliation, widgets) is M3 (#804) and is not modelled here.

The grant decides nothing that `require_project_administer_on` does not
already decide: granting and revoking are Workspace ADMINISTER actions, and
admission under a grant is the canonical Run admission seam (#1152) handed a
resolved :class:`maistro.runs.access.RunAuthorization`. No new authority
class, no new principal source -- the task-service principal is refused as a
Workshop Agent actor by construction (#1057 / #1867).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: The Conductor task-service principal (`maistro_service_principal`, default
#: ``"conductor"``) is a service identity, not a Workshop Agent. It is refused
#: as the agent a grant names so a deployment cannot make the shared task
#: credential into Workspace authority by delegating to it (#1057, #1867).
TASK_SERVICE_PRINCIPAL_ID = "conductor"

#: One grant covers exactly one Workspace and, through it, that Workspace's
#: Projects. There is no narrower or wider scope in this slice.
GRANT_SCOPE = "workspace"

#: Canonical Event types for the audit trail. Every delegation, revocation and
#: admission under a grant emits exactly one of these, correlated to the
#: Workspace and the agent principal.
GRANT_EVENT_TYPE = "workshop_agent.delegation_granted"
REVOKE_EVENT_TYPE = "workshop_agent.delegation_revoked"
ADMITTED_EVENT_TYPE = "workshop_agent.run_admitted"
REFUSED_EVENT_TYPE = "workshop_agent.admission_refused"

#: Signed actions for graph hook operations that create no Run (ADR-122826-8b40).
ACTION_PREPARE_HOOK = "prepare-hook"
ACTION_INSPECT_HOOK = "inspect-hook"
ACTION_PROPOSE_HOOK = "propose-hook"

#: The provenance key an admitted Run carries naming the grant it was admitted
#: under, so a later resume can re-decide against the durable grant.
GRANT_PROVENANCE_KEY = "workshop_agent_grant_id"

#: The provenance key holding the public identity of the capability chain the
#: Run was admitted under. Only the admission boundary writes it.
CHAIN_PROVENANCE_KEY = "workshop_agent_chain"

#: Namespace of the one stable Workspace Agent per Workspace (ADR-092326-7ed7).
WORKSPACE_AGENT_PREFIX = "workspace-agent:"


#: Recorded as ``revoked_by`` on legacy grants retired by the move to stable IDs.
LEGACY_RETIRED_BY = "system:agent-id-migration-3372"


def workspace_agent_principal_id(workspace_id: str) -> str:
    """The Workspace Agent principal that belongs to ``workspace_id``."""
    return f"{WORKSPACE_AGENT_PREFIX}{workspace_id}"


AuthorityStatus = Literal["no agent authority", "agent authority foreign workspace"]


class WorkshopAgentGrant(BaseModel):
    """One Workspace-scoped delegation to one Workshop Agent principal."""

    model_config = ConfigDict(extra="forbid")

    grant_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:16])
    workspace_id: str
    agent_principal_id: str
    granted_by: str
    scope: str = GRANT_SCOPE
    granted_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    revoked_at: datetime | None = None
    revoked_by: str | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)

    @field_validator("workspace_id", "agent_principal_id", "granted_by")
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value

    @model_validator(mode="after")
    def _validate(self) -> WorkshopAgentGrant:
        if self.agent_principal_id == TASK_SERVICE_PRINCIPAL_ID:
            raise ValueError(
                "the task-service principal is not a Workshop Agent and cannot hold a grant"
            )
        if self.scope != GRANT_SCOPE:
            raise ValueError(f"scope must be exactly {GRANT_SCOPE!r}")
        if self.granted_by == self.agent_principal_id:
            raise ValueError("a principal cannot delegate to itself")
        for name in ("granted_at", "revoked_at"):
            value = getattr(self, name)
            if value is not None and value.utcoffset() is None:
                object.__setattr__(self, name, value.replace(tzinfo=UTC))
        if (self.revoked_at is None) != (self.revoked_by is None):
            raise ValueError("revoked_at and revoked_by are set or cleared together")
        if self.revoked_at is not None and self.revoked_at < self.granted_at:
            raise ValueError("revoked_at cannot precede granted_at")
        return self

    @property
    def active(self) -> bool:
        """Exactly ``revoked_at is None``."""
        return self.revoked_at is None


class AgentAuthorityRefused(LookupError):
    """Admission under a delegated Workshop Agent principal was refused.

    M1 product-local projection: Agent

    ``status`` is the #2870 readiness vocabulary. An absent grant and a
    revoked grant are both ``no agent authority`` -- a revoked grant is
    refused exactly as an unknown principal, so the refusal never discloses
    that a grant ever existed. A grant held for another Workspace is a
    cross-Workspace access and says so.
    """

    def __init__(self, status: AuthorityStatus, detail: str = "") -> None:
        super().__init__(detail or status)
        self.status = status


class WorkshopAgentAlreadyDelegated(ValueError):
    """The agent already holds an active grant for this Workspace."""


__all__ = [
    "ACTION_INSPECT_HOOK",
    "ACTION_PREPARE_HOOK",
    "ACTION_PROPOSE_HOOK",
    "ADMITTED_EVENT_TYPE",
    "CHAIN_PROVENANCE_KEY",
    "GRANT_EVENT_TYPE",
    "GRANT_PROVENANCE_KEY",
    "GRANT_SCOPE",
    "LEGACY_RETIRED_BY",
    "REFUSED_EVENT_TYPE",
    "REVOKE_EVENT_TYPE",
    "TASK_SERVICE_PRINCIPAL_ID",
    "WORKSPACE_AGENT_PREFIX",
    "AgentAuthorityRefused",
    "AuthorityStatus",
    "WorkshopAgentAlreadyDelegated",
    "WorkshopAgentGrant",
    "workspace_agent_principal_id",
]
