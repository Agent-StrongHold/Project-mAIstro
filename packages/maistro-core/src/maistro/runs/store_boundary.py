"""Workspace-membership scope gate and delegated admission boundary for Runs (#364, #2882)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from maistro.workspaces.agent_delegation.model import (
    GRANT_PROVENANCE_KEY,
    TASK_SERVICE_PRINCIPAL_ID,
    AgentAuthorityRefused,
    WorkshopAgentGrant,
)

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime

    from maistro.graph.definitions import Graph
    from maistro.projects.scope_store import ProjectScopeStore
    from maistro.runs.access import RunAuthorization
    from maistro.runs.model import Attempt, NodeRun, Run, RunStatus
    from maistro.runs.scoped_reads import ScopedRunReader
    from maistro.runs.store import RunStore
    from maistro.workspaces.agent_delegation.store import WorkshopAgentGrantStore
    from maistro.workspaces.store import WorkspaceStore


class RunStoreBoundary:
    def __init__(
        self,
        run_store: RunStore,
        workspace_store: WorkspaceStore,
        project_store: ProjectScopeStore,
        *,
        grant_store: WorkshopAgentGrantStore | None = None,
        service_principal_ids: Collection[str] = (TASK_SERVICE_PRINCIPAL_ID,),
    ) -> None:
        self._run_store = run_store
        self._workspace_store = workspace_store
        self._project_store = project_store
        self._grant_store = grant_store
        self._service_principals = frozenset(service_principal_ids) | {TASK_SERVICE_PRINCIPAL_ID}

    def _reader(self) -> ScopedRunReader:
        from maistro.runs.scoped_reads import ScopedRunReader

        return ScopedRunReader(self._run_store, self._workspace_store, self._project_store)

    async def require_run(self, run_id: str, *, principal_id: str) -> Run:
        return await self._reader().get_run(run_id, principal_id=principal_id)

    async def require_run_mutation(self, run_id: str, *, principal_id: str) -> Run:
        """Admit a lifecycle mutation on one visible Run.

        Workspace membership admits reads (#1152), never writes: cancellation
        is a lifecycle mutation, so it stays with the Run's initiating
        principal or a Workspace administrator. An ordinary member's refusal
        is the read seam's one `RunNotVisible`, so the route keeps answering
        its no-enumeration 404.
        """
        run = await self.require_run(run_id, principal_id=principal_id)
        if run.actor_principal_id == principal_id:
            return run
        from maistro.runs.scoped_reads import RunNotVisible
        from maistro.workspaces.authorization import (
            WorkspaceAction,
            WorkspaceAuthorizationDenied,
            WorkspaceAuthorizer,
        )

        try:
            await WorkspaceAuthorizer(self._workspace_store).require(
                principal_id, run.workspace_id, WorkspaceAction.ADMINISTER
            )
        except WorkspaceAuthorizationDenied:
            raise RunNotVisible from None
        return run

    async def require_node_run(self, node_run_id: str, *, principal_id: str) -> NodeRun:
        from maistro.runs.scoped_reads import RunNotVisible

        node_run = await self._run_store.get_node_run(node_run_id)
        if node_run is None:
            raise RunNotVisible
        await self._reader().get_run(node_run.run_id, principal_id=principal_id)
        return node_run

    async def require_attempt(self, attempt_id: str, *, principal_id: str) -> Attempt:
        from maistro.runs.scoped_reads import RunNotVisible

        attempt = await self._run_store.get_attempt(attempt_id)
        if attempt is None:
            raise RunNotVisible
        node_run = await self._run_store.get_node_run(attempt.node_run_id)
        if node_run is None:
            raise RunNotVisible
        await self._reader().get_run(node_run.run_id, principal_id=principal_id)
        return attempt

    async def resolve_workshop_agent_authorization(
        self,
        *,
        workspace_id: str,
        project_id: str,
        agent_principal_id: str,
        grant_id: str | None = None,
        cached_grant: WorkshopAgentGrant | None = None,
    ) -> tuple[WorkshopAgentGrant, RunAuthorization]:
        """Resolve a delegated Workshop Agent principal against its durable grant (#2882).

        Always re-reads from the durable grant store so a stale cache never
        admits or resumes work. Absent and revoked grants raise the exact same
        ``AgentAuthorityRefused("no agent authority")``; a grant scoped to
        another Workspace raises ``AgentAuthorityRefused("agent authority foreign workspace")``;
        the task-service principal is refused regardless of caller configuration.
        """
        cleaned_agent = self._validate_workshop_agent_id(agent_principal_id)
        grant = await self._fetch_live_grant(
            cleaned_agent, grant_id=grant_id, cached_grant=cached_grant
        )
        await self._verify_grant_scope_and_chain(
            grant, workspace_id=workspace_id, project_id=project_id
        )
        from maistro.runs.access import RunAuthorization
        from maistro.security.sentinel.authz_types import Principal

        authorization = RunAuthorization(
            workspace_id=grant.workspace_id,
            project_id=project_id,
            authenticated_principal=Principal(id=grant.granted_by, kind="human"),
            acting_principal=Principal(
                id=grant.agent_principal_id,
                kind="agent",
                owner=grant.granted_by,
            ),
        )
        return grant, authorization

    async def create_run(
        self,
        graph: Graph,
        *,
        actor_principal_id: str | None = None,
        authorization: RunAuthorization | None = None,
        delegated_agent_principal_id: str | None = None,
        cached_grant: WorkshopAgentGrant | None = None,
        parent_run_id: str | None = None,
        parent_node_run_id: str | None = None,
        allow_cross_project: bool = False,
        persona_id: str | None = None,
        provenance: dict[str, Any] | None = None,
        retention_expires_at: datetime | None = None,
        initial_status: RunStatus | None = None,
        goal_id: str | None = None,
        goal_revision: int | None = None,
    ) -> Run:
        """Admit a canonical Run for either a manual actor or a delegated Workshop Agent.

        Manual request actors pass ``actor_principal_id`` / ``authorization``
        and remain completely unchanged with no grant required. Delegated
        Workshop Agent admission passes ``delegated_agent_principal_id``,
        resolves the durable grant and granting chain, stamps immutable grant
        provenance onto the Run, and appends a canonical audit EventEnvelope.
        """
        from maistro.runs.model import RunStatus as _RunStatus

        effective_status = initial_status if initial_status is not None else _RunStatus.CREATED
        if delegated_agent_principal_id is None:
            if provenance is not None and GRANT_PROVENANCE_KEY in provenance:
                raise ValueError(
                    f"{GRANT_PROVENANCE_KEY!r} is reserved for delegated Workshop Agent admission"
                )
            return await self._run_store.create_run(
                graph,
                parent_run_id=parent_run_id,
                parent_node_run_id=parent_node_run_id,
                allow_cross_project=allow_cross_project,
                persona_id=persona_id,
                actor_principal_id=actor_principal_id,
                authorization=authorization,
                provenance=provenance,
                retention_expires_at=retention_expires_at,
                initial_status=effective_status,
                goal_id=goal_id,
                goal_revision=goal_revision,
            )

        if actor_principal_id is not None or authorization is not None:
            raise ValueError(
                "delegated_agent_principal_id cannot be combined with manual actor_principal_id or authorization"
            )
        grant, resolved_auth = await self.resolve_workshop_agent_authorization(
            workspace_id=graph.workspace_id,
            project_id=graph.project_id,
            agent_principal_id=delegated_agent_principal_id,
            cached_grant=cached_grant,
        )
        admitted_provenance = {
            **(provenance or {}),
            GRANT_PROVENANCE_KEY: grant.grant_id,
            "workshop_agent_granted_by": grant.granted_by,
            "workshop_agent_workspace_id": grant.workspace_id,
        }
        run = await self._run_store.create_run(
            graph,
            parent_run_id=parent_run_id,
            parent_node_run_id=parent_node_run_id,
            allow_cross_project=allow_cross_project,
            persona_id=persona_id,
            actor_principal_id=grant.agent_principal_id,
            authorization=resolved_auth,
            provenance=admitted_provenance,
            retention_expires_at=retention_expires_at,
            initial_status=effective_status,
            goal_id=goal_id,
            goal_revision=goal_revision,
        )
        assert self._grant_store is not None
        await self._grant_store.record_admission(
            grant,
            project_id=run.project_id,
            run_id=run.run_id,
        )
        return run

    async def require_run_resumption(
        self,
        run_id: str,
        *,
        principal_id: str | None = None,
    ) -> Run:
        """Gate resuming a Run; delegated Runs must still hold their live grant (#2882).

        A Run already admitted under a revoked grant keeps its recorded actor
        and remains readable, but cannot be resumed under the revoked grant.
        Manual Runs with no grant provenance are unaffected.
        """
        from maistro.runs.scoped_reads import RunNotVisible

        if principal_id is not None:
            run = await self.require_run(run_id, principal_id=principal_id)
        else:
            found = await self._run_store.get_run(run_id)
            if found is None:
                raise RunNotVisible
            run = found
        grant_id = run.provenance.get(GRANT_PROVENANCE_KEY)
        if grant_id is None:
            return run
        if not isinstance(grant_id, str) or not grant_id.strip():
            raise AgentAuthorityRefused("no agent authority", "malformed grant provenance on Run")
        actor = require_admitted_actor(run.actor_principal_id)
        await self.resolve_workshop_agent_authorization(
            workspace_id=run.workspace_id,
            project_id=run.project_id,
            agent_principal_id=actor,
            grant_id=grant_id,
        )
        return run

    def _validate_workshop_agent_id(self, agent_principal_id: str) -> str:
        if not isinstance(agent_principal_id, str) or not agent_principal_id.strip():
            raise AgentAuthorityRefused("no agent authority", "agent_principal_id is required")
        cleaned = agent_principal_id.strip()
        if cleaned in self._service_principals:
            raise AgentAuthorityRefused(
                "no agent authority",
                "task-service principal cannot act as a Workshop Agent",
            )
        return cleaned

    async def _fetch_live_grant(
        self,
        cleaned_agent: str,
        *,
        grant_id: str | None,
        cached_grant: WorkshopAgentGrant | None,
    ) -> WorkshopAgentGrant:
        if self._grant_store is None:
            raise AgentAuthorityRefused("no agent authority", "no grant store configured")
        grant = await self._grant_store.get_active_for_agent(cleaned_agent)
        if grant is None:
            raise AgentAuthorityRefused("no agent authority")
        if grant_id is not None and grant.grant_id != grant_id:
            raise AgentAuthorityRefused("no agent authority")
        if cached_grant is not None and (
            grant.grant_id != cached_grant.grant_id
            or grant.workspace_id != cached_grant.workspace_id
        ):
            raise AgentAuthorityRefused("no agent authority")
        return grant

    async def _verify_grant_scope_and_chain(
        self,
        grant: WorkshopAgentGrant,
        *,
        workspace_id: str,
        project_id: str,
    ) -> None:
        if grant.workspace_id != workspace_id:
            raise AgentAuthorityRefused(
                "agent authority foreign workspace",
                "Workshop Agent grant does not cover this Workspace",
            )
        project = await self._project_store.get(project_id)
        if project is None or project.workspace_id != grant.workspace_id:
            raise AgentAuthorityRefused(
                "agent authority foreign workspace",
                "Project is outside the delegated Workspace scope",
            )
        from maistro.workspaces.authorization import (
            WorkspaceAction,
            WorkspaceAuthorizationDenied,
            WorkspaceAuthorizer,
        )

        try:
            await WorkspaceAuthorizer(self._workspace_store).require(
                grant.granted_by, grant.workspace_id, WorkspaceAction.ADMINISTER
            )
        except WorkspaceAuthorizationDenied:
            raise AgentAuthorityRefused("no agent authority") from None


def require_admitted_actor(actor_principal_id: str | None) -> str:
    if actor_principal_id is None or not str(actor_principal_id).strip():
        raise ValueError("actor_principal_id is required")
    return str(actor_principal_id).strip()


__all__ = ["RunStoreBoundary", "require_admitted_actor"]
