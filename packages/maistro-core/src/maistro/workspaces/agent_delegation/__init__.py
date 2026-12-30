"""Workspace-scoped Workshop Agent delegable principal authority (#2882)."""

from maistro.workspaces.agent_delegation.model import (
    ADMITTED_EVENT_TYPE,
    CHAIN_PROVENANCE_KEY,
    GRANT_EVENT_TYPE,
    GRANT_PROVENANCE_KEY,
    GRANT_SCOPE,
    REFUSED_EVENT_TYPE,
    REVOKE_EVENT_TYPE,
    TASK_SERVICE_PRINCIPAL_ID,
    AgentAuthorityRefused,
    AuthorityStatus,
    WorkshopAgentAlreadyDelegated,
    WorkshopAgentGrant,
    workspace_agent_principal_id,
)
from maistro.workspaces.agent_delegation.pg_store import (
    POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA,
    POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA_NO_SPINE,
    PgWorkshopAgentGrantStore,
)
from maistro.workspaces.agent_delegation.sqlite_store import SqliteWorkshopAgentGrantStore
from maistro.workspaces.agent_delegation.store import (
    InMemoryWorkshopAgentGrantStore,
    WorkshopAgentGrantStore,
    admitted_event,
    grant_event,
    revoke_event,
    validate_delegate_agent,
)
from maistro.workspaces.agent_delegation.wiring import wire_workshop_agent_grant_store

__all__ = [
    "ADMITTED_EVENT_TYPE",
    "CHAIN_PROVENANCE_KEY",
    "GRANT_EVENT_TYPE",
    "GRANT_PROVENANCE_KEY",
    "GRANT_SCOPE",
    "POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA",
    "POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA_NO_SPINE",
    "REFUSED_EVENT_TYPE",
    "REVOKE_EVENT_TYPE",
    "TASK_SERVICE_PRINCIPAL_ID",
    "AgentAuthorityRefused",
    "AuthorityStatus",
    "InMemoryWorkshopAgentGrantStore",
    "PgWorkshopAgentGrantStore",
    "SqliteWorkshopAgentGrantStore",
    "WorkshopAgentAlreadyDelegated",
    "WorkshopAgentGrant",
    "WorkshopAgentGrantStore",
    "admitted_event",
    "grant_event",
    "revoke_event",
    "validate_delegate_agent",
    "wire_workshop_agent_grant_store",
    "workspace_agent_principal_id",
]
