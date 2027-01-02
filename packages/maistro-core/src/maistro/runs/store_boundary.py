"""Workspace-membership scope gate and delegated admission boundary for Runs (#364, #2882)."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from maistro.workspaces.agent_delegation.identity import RUN_PERMISSION, is_agent_id
from maistro.workspaces.agent_delegation.model import (
    CHAIN_PROVENANCE_KEY,
    GRANT_PROVENANCE_KEY,
    TASK_SERVICE_PRINCIPAL_ID,
    AgentAuthorityRefused,
    WorkshopAgentGrant,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
    from datetime import datetime

    from maistro.graph.definitions import Graph
    from maistro.projects.scope_store import ProjectScopeStore
    from maistro.runs.access import RunAuthorization
    from maistro.runs.model import Attempt, NodeRun, Run, RunStatus
    from maistro.runs.scoped_reads import ScopedRunReader
    from maistro.runs.store import RunStore
    from maistro.workspaces.agent_delegation.capability import (
        CapabilityProof,
        TrustedUserRoots,
    )
    from maistro.workspaces.agent_delegation.store import WorkshopAgentGrantStore
    from maistro.workspaces.store import WorkspaceStore

logger = logging.getLogger(__name__)


class RunStoreBoundary:
    def __init__(
        self,
        run_store: RunStore,
        workspace_store: WorkspaceStore,
        project_store: ProjectScopeStore,
        *,
        grant_store: WorkshopAgentGrantStore | None = None,
        trusted_user_roots: TrustedUserRoots | None = None,
        service_principal_ids: Collection[str] = (TASK_SERVICE_PRINCIPAL_ID,),
        delegation_custody: Any = None,
    ) -> None:
        self._run_store = run_store
        self._workspace_store = workspace_store
        self._project_store = project_store
        self._grant_store = grant_store
        self._trusted_user_roots = trusted_user_roots
        self._delegation_custody = delegation_custody
        self._service_principals = frozenset(service_principal_ids) | {TASK_SERVICE_PRINCIPAL_ID}

    def _reader(self) -> ScopedRunReader:
        from maistro.runs.scoped_reads import ScopedRunReader

        return ScopedRunReader(self._run_store, self._workspace_store, self._project_store)

    async def require_run(self, run_id: str, *, principal_id: str) -> Run:
        return await self._reader().get_run(run_id, principal_id=principal_id)

    async def list_recent_runs(
        self, workspace_id: str, *, principal_id: str, limit: int = 100
    ) -> list[Run]:
        return await self._reader().list_recent_runs(
            workspace_id, principal_id=principal_id, limit=limit
        )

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

    async def require_invocation_payload(self, run_id: str, *, principal_id: str) -> Run:
        """Admit a payload read on one visible Run.

        Summaries are a Workspace membership read. Request and result payloads
        need Workspace administration (#1036). The Run's initiator does not
        receive that permission by having started the Run. A refusal is the
        read seam's `RunNotVisible`, so the route keeps answering 404.
        """
        run = await self.require_run(run_id, principal_id=principal_id)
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
        if self._grant_store is not None and is_agent_id(cleaned_agent):
            await self._grant_store.agents.resolve(
                cleaned_agent,
                user_id=grant.granted_by,
                workspace_id=grant.workspace_id,
                permission=RUN_PERMISSION,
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
        capability_proof: CapabilityProof | None = None,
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
        user_requested: bool = False,
    ) -> Run:
        """Admit a canonical Run for either a manual actor or a delegated Workshop Agent.

        Manual request actors pass ``actor_principal_id`` / ``authorization``
        and remain completely unchanged with no grant required. Delegated
        Workshop Agent admission passes ``delegated_agent_principal_id`` plus
        an authenticated signed capability chain
        (``capability_proof``, ADR-121426-c8e1 s2): the chain's root must walk
        to a trusted user root resolved by the injected resolver, every link
        must be signed, unexpired and attenuating, and the terminal link must
        name the agent principal of a live durable grant covering the
        Workspace — a live grant alone no longer admits, and no chain
        verifies without the resolver. The Run records the immutable grant
        provenance plus the chain's public identity (never a signature or
        private key) and appends a canonical audit EventEnvelope.
        """
        from maistro.runs.model import RunStatus as _RunStatus

        effective_status = initial_status if initial_status is not None else _RunStatus.CREATED
        if delegated_agent_principal_id is None:
            for reserved in (GRANT_PROVENANCE_KEY, CHAIN_PROVENANCE_KEY):
                if provenance is not None and reserved in provenance:
                    raise ValueError(
                        f"{reserved!r} is reserved for delegated Workshop Agent admission"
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
        try:
            return await self._admit_delegated_run(
                graph,
                delegated_agent_principal_id=delegated_agent_principal_id,
                capability_proof=capability_proof,
                cached_grant=cached_grant,
                parent_run_id=parent_run_id,
                parent_node_run_id=parent_node_run_id,
                allow_cross_project=allow_cross_project,
                persona_id=persona_id,
                provenance=provenance,
                retention_expires_at=retention_expires_at,
                initial_status=effective_status,
                goal_id=goal_id,
                goal_revision=goal_revision,
                user_requested=user_requested,
            )
        except AgentAuthorityRefused as exc:
            await self._record_refusal(
                workspace_id=graph.workspace_id,
                project_id=graph.project_id,
                agent_principal_id=delegated_agent_principal_id,
                reason=exc.status,
            )
            raise

    async def _admit_delegated_run(
        self,
        graph: Graph,
        *,
        delegated_agent_principal_id: str,
        capability_proof: CapabilityProof | None,
        cached_grant: WorkshopAgentGrant | None,
        parent_run_id: str | None,
        parent_node_run_id: str | None,
        allow_cross_project: bool,
        persona_id: str | None,
        provenance: dict[str, Any] | None,
        retention_expires_at: datetime | None,
        initial_status: RunStatus,
        goal_id: str | None,
        goal_revision: int | None,
        user_requested: bool,
    ) -> Run:
        grant, resolved_auth = await self.resolve_workshop_agent_authorization(
            workspace_id=graph.workspace_id,
            project_id=graph.project_id,
            agent_principal_id=delegated_agent_principal_id,
            cached_grant=cached_grant,
        )
        if is_agent_id(delegated_agent_principal_id) and not user_requested:
            raise AgentAuthorityRefused(
                "no agent authority",
                "starting a graph requires the user to ask",
            )
        from maistro.workspaces.agent_delegation.capability import (
            ACTION_ADMIT_RUN,
            admission_digest,
        )

        capability_proof = await self._proof_for_admission(
            grant,
            capability_proof,
            graph=graph,
            parent_run_id=parent_run_id,
            parent_node_run_id=parent_node_run_id,
            allow_cross_project=allow_cross_project,
            persona_id=persona_id,
            provenance=provenance,
            retention_expires_at=retention_expires_at,
            initial_status=initial_status,
            goal_id=goal_id,
            goal_revision=goal_revision,
        )
        chain_record = await self._verify_agent_capability(
            grant,
            capability_proof=capability_proof,
            action=ACTION_ADMIT_RUN,
            workspace_id=graph.workspace_id,
            project_id=graph.project_id,
            request_digest=admission_digest(
                graph,
                parent_run_id=parent_run_id,
                parent_node_run_id=parent_node_run_id,
                allow_cross_project=allow_cross_project,
                persona_id=persona_id,
                provenance=provenance,
                retention_expires_at=retention_expires_at,
                initial_status=initial_status,
                goal_id=goal_id,
                goal_revision=goal_revision,
            ),
        )
        admitted_provenance = {
            **(provenance or {}),
            GRANT_PROVENANCE_KEY: grant.grant_id,
            "workshop_agent_granted_by": grant.granted_by,
            "workshop_agent_workspace_id": grant.workspace_id,
            CHAIN_PROVENANCE_KEY: chain_record,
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
            initial_status=initial_status,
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
        capability_proof: CapabilityProof | None = None,
    ) -> Run:
        """Gate resuming a Run; delegated Runs must re-present live authority (#2882).

        A Run already admitted under a revoked grant keeps its recorded actor
        and remains readable, but cannot be resumed under the revoked grant.
        With a live grant, the runtime continues the Run under the chain
        recorded at admission, re-checking its root, bindings and expiry, so
        timers, recovery and human approvals need no agent key. A supplied
        ``capability_proof`` is verified and spent instead, which lets the
        agent present a renewed chain for the same grant. Manual Runs with no
        grant provenance are unaffected.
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
        try:
            return await self._resume_delegated_run(
                run, grant_id=grant_id, capability_proof=capability_proof
            )
        except AgentAuthorityRefused as exc:
            granted_by = run.provenance.get("workshop_agent_granted_by")
            await self._record_refusal(
                workspace_id=run.workspace_id,
                project_id=run.project_id,
                agent_principal_id=run.actor_principal_id or "",
                reason=exc.status,
                run_id=run.run_id,
                granted_by=granted_by if isinstance(granted_by, str) else "",
            )
            raise

    async def _resume_delegated_run(
        self,
        run: Run,
        *,
        grant_id: object,
        capability_proof: CapabilityProof | None,
    ) -> Run:
        if not isinstance(grant_id, str) or not grant_id.strip():
            raise AgentAuthorityRefused("no agent authority", "malformed grant provenance on Run")
        actor = require_admitted_actor(run.actor_principal_id)
        grant, _authorization = await self.resolve_workshop_agent_authorization(
            workspace_id=run.workspace_id,
            project_id=run.project_id,
            agent_principal_id=actor,
            grant_id=grant_id,
        )
        if capability_proof is None:
            await self._refresh_roots(grant)
            try:
                self._verify_recorded_capability(grant, run)
            except AgentAuthorityRefused:
                if not await self._renewed_chain_still_covers(grant, run):
                    raise
            return run
        from maistro.workspaces.agent_delegation.capability import ACTION_RESUME_RUN

        await self._verify_agent_capability(
            grant,
            capability_proof=capability_proof,
            action=ACTION_RESUME_RUN,
            workspace_id=run.workspace_id,
            project_id=run.project_id,
            run_id=run.run_id,
        )
        return run

    async def authorize_hook_operation(
        self,
        *,
        workspace_id: str,
        project_id: str,
        agent_principal_id: str,
        action: str,
        request: Mapping[str, Any],
        prove: Callable[[WorkshopAgentGrant, str], Awaitable[CapabilityProof]],
    ) -> tuple[WorkshopAgentGrant, Sequence[dict[str, object]]]:
        """Obtain, verify and spend a proof for a hook operation that creates no Run.

        ``action`` fixes the capability the chain must grant (ADR-122826-8b40).
        Run admission and resumption actions are refused here, so this path
        never stands in for :meth:`create_run`. ``prove`` receives the live
        grant and the request digest, and is not called unless the grant is
        live and trusted roots are configured. Returns the grant and the
        chain's public identity.
        """
        grant, _authorization = await self.resolve_workshop_agent_authorization(
            workspace_id=workspace_id,
            project_id=project_id,
            agent_principal_id=agent_principal_id,
        )
        self._trusted_roots_for(grant)
        from maistro.workspaces.agent_delegation.capability import (
            HOOK_ACTION_CAPABILITIES,
            hook_request_digest,
        )

        required = HOOK_ACTION_CAPABILITIES.get(action)
        if required is None:
            raise ValueError(f"{action!r} is not a graph hook action")
        digest = hook_request_digest(action, request)
        proof = await prove(grant, digest)
        grant, _authorization = await self.resolve_workshop_agent_authorization(
            workspace_id=workspace_id,
            project_id=project_id,
            agent_principal_id=grant.agent_principal_id,
            cached_grant=grant,
        )
        chain_record = await self._verify_agent_capability(
            grant,
            capability_proof=proof,
            action=action,
            workspace_id=workspace_id,
            project_id=project_id,
            request_digest=digest,
            required=required,
        )
        return grant, chain_record

    async def _record_refusal(
        self,
        *,
        workspace_id: str,
        project_id: str,
        agent_principal_id: str,
        reason: str,
        run_id: str | None = None,
        granted_by: str = "",
    ) -> None:
        store = self._grant_store
        record = getattr(store, "record_refusal", None)
        if record is None:
            return
        if not granted_by and store is not None and agent_principal_id:
            try:
                grant = await store.get_active_for_agent(agent_principal_id)
            except Exception:
                grant = None
            if grant is not None:
                granted_by = grant.granted_by
        try:
            await record(
                workspace_id=workspace_id,
                agent_principal_id=agent_principal_id,
                reason=reason,
                granted_by=granted_by,
                project_id=project_id,
                run_id=run_id,
            )
        except Exception:
            # The refusal itself stays closed even when the audit append fails.
            logger.exception("delegated refusal audit failed")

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
        custody = self._delegation_custody
        if custody is not None and await custody.opted_out(grant.granted_by, grant.workspace_id):
            raise AgentAuthorityRefused("no agent authority")

    async def _proof_for_admission(
        self,
        grant: WorkshopAgentGrant,
        capability_proof: CapabilityProof | None,
        **admission: Any,
    ) -> CapabilityProof | None:
        """Mint a proof with the server-held agent key when the caller brought none."""
        if capability_proof is not None or self._delegation_custody is None:
            return capability_proof
        from maistro.workspaces.agent_delegation.capability import (
            ACTION_ADMIT_RUN,
            admission_digest,
        )

        graph = admission.pop("graph")
        minted: CapabilityProof = await self._delegation_custody.admit_proof(
            grant,
            action=ACTION_ADMIT_RUN,
            project_id=graph.project_id,
            request_digest=admission_digest(graph, **admission),
        )
        return minted

    async def _refresh_roots(self, grant: WorkshopAgentGrant) -> None:
        reload = getattr(self._trusted_user_roots, "reload_trusted_roots", None)
        if reload is not None:
            await reload(grant.granted_by)

    def _trusted_roots_for(self, grant: WorkshopAgentGrant) -> frozenset[bytes]:
        if self._trusted_user_roots is None:
            raise AgentAuthorityRefused(
                "no agent authority",
                "no trusted user-root resolver is configured for delegated authority",
            )
        return self._trusted_user_roots.trusted_root_keys(grant.granted_by)

    async def _renewed_chain_still_covers(self, grant: WorkshopAgentGrant, run: Run) -> bool:
        """Continue a paused Run under the current chain of the same grant."""
        if self._delegation_custody is None:
            return False
        from maistro.workspaces.agent_delegation.capability import (
            CapabilityChainRefused,
            verify_recorded_chain,
        )

        await self._refresh_roots(grant)
        try:
            await self._delegation_custody.renew_chain(grant)
        except Exception:
            return False
        record = await self._delegation_custody.current_chain_record(grant.grant_id)
        try:
            verify_recorded_chain(
                record,
                trusted_root_keys=self._trusted_roots_for(grant),
                grant_id=grant.grant_id,
                workspace_id=run.workspace_id,
                agent_principal_id=grant.agent_principal_id,
                now=int(time.time()),
            )
        except CapabilityChainRefused:
            return False
        return True

    def _verify_recorded_capability(self, grant: WorkshopAgentGrant, run: Run) -> None:
        """Fail closed unless the chain recorded at admission is still valid."""
        from maistro.workspaces.agent_delegation.capability import (
            CapabilityChainRefused,
            verify_recorded_chain,
        )

        roots = self._trusted_roots_for(grant)
        try:
            verify_recorded_chain(
                run.provenance.get(CHAIN_PROVENANCE_KEY),
                trusted_root_keys=roots,
                grant_id=grant.grant_id,
                workspace_id=run.workspace_id,
                agent_principal_id=grant.agent_principal_id,
                now=int(time.time()),
            )
        except CapabilityChainRefused as exc:
            raise AgentAuthorityRefused("no agent authority", str(exc)) from exc

    async def _verify_agent_capability(
        self,
        grant: WorkshopAgentGrant,
        *,
        capability_proof: CapabilityProof | None,
        action: str,
        workspace_id: str,
        project_id: str,
        run_id: str | None = None,
        request_digest: str | None = None,
        required: str | None = None,
    ) -> Sequence[dict[str, object]]:
        """Fail closed unless an authenticated signed chain ties the grant to this write.

        Implements ADR-121426-c8e1 at the Run write: the chain must walk to a
        trusted user root for the granting principal — roots come only from
        the resolver injected at wiring, never from the caller — every link
        must be signed, unexpired, bound to this grant and Workspace and
        attenuating, the terminal link must name the granted agent
        principal, and the terminal key must have signed this exact request
        right now. The proof is then spent in the grant store, so it works
        once. With no resolver wired there is no trusted user root at all, so
        the whole delegated path fails closed (the production key-custody
        gap, named in ``maistro_server.main``'s boundary composition).
        Returns the chain's public identity for provenance; never persists a
        signature or private key.
        """
        from maistro.workspaces.agent_delegation.capability import (
            CAP_RUN,
            POSSESSION_MAX_AGE_SECONDS,
            CapabilityChainRefused,
            chain_provenance,
            require_capability,
            verify_capability_chain,
            verify_capability_possession,
        )

        await self._refresh_roots(grant)
        roots = self._trusted_roots_for(grant)
        if capability_proof is None:
            raise AgentAuthorityRefused(
                "no agent authority",
                "delegated Workshop Agent authority requires a signed capability chain",
            )
        now = int(time.time())
        try:
            terminal_key = verify_capability_chain(
                capability_proof.chain,
                trusted_root_keys=roots,
                grant_id=grant.grant_id,
                workspace_id=workspace_id,
                agent_principal_id=grant.agent_principal_id,
                now=now,
            )
            require_capability(capability_proof.chain[-1].cap, required or CAP_RUN)
            proof_id = verify_capability_possession(
                capability_proof,
                terminal_public_key=terminal_key,
                action=action,
                grant_id=grant.grant_id,
                workspace_id=workspace_id,
                project_id=project_id,
                agent_principal_id=grant.agent_principal_id,
                run_id=run_id,
                request_digest=request_digest,
                now=now,
            )
        except CapabilityChainRefused as exc:
            raise AgentAuthorityRefused("no agent authority", str(exc)) from exc
        assert self._grant_store is not None
        # Kept one extra window so a replica with a faster clock cannot prune
        # a proof another replica would still accept.
        await self._grant_store.consume_capability_proof(
            grant,
            proof_id,
            expires_at=capability_proof.possession_issued_at + 2 * POSSESSION_MAX_AGE_SECONDS,
            now=now,
        )
        return chain_provenance(capability_proof.chain)


def require_admitted_actor(actor_principal_id: str | None) -> str:
    if actor_principal_id is None or not str(actor_principal_id).strip():
        raise ValueError("actor_principal_id is required")
    return str(actor_principal_id).strip()


__all__ = ["RunStoreBoundary", "require_admitted_actor"]
