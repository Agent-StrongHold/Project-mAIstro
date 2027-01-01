"""Conformance and acceptance tests for Workshop Agent delegable principal.

Runs the full grant/revoke/admission/resumption/isolation/audit contract across
all three canonical stores: in-memory reference, SQLite, and PostgreSQL.
Delegated admission and resumption require the authenticated signed capability
chain of ADR-121426-c8e1 s2. Admission legs use stable agent IDs and the
server-held keys of #3373.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from maistro.container import create_container
from maistro.events.envelope import InMemoryEventStore, SqliteEventStore
from maistro.events.pg_envelope import PgEventStore
from maistro.graph import Graph, Node
from maistro.graph.durable_runs import (
    InMemoryDurableRunStore,
    durable_graph_launch_provenance,
    resume_durable_graph,
    run_durable_graph,
)
from maistro.graph.durable_runs.recovery import (
    recover_queued_graph_runs,
    resume_due_graph_runs,
)
from maistro.graph.nodes.base import (
    PAUSE_AWAITING_HARNESS,
    BaseNode,
    NodeContext,
    NodeResult,
)
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.access import RunAuthorization
from maistro.runs.model import RunStatus
from maistro.runs.scoped_reads import RunNotVisible
from maistro.runs.store import InMemoryRunStore
from maistro.runs.store_boundary import RunStoreBoundary
from maistro.security.sentinel.authz_types import Principal
from maistro.testing.postgres import postgres_dsn, temp_postgres_database
from maistro.types.config import AgentConfig
from maistro.workspaces.agent_delegation import (
    ADMITTED_EVENT_TYPE,
    CHAIN_PROVENANCE_KEY,
    GRANT_EVENT_TYPE,
    GRANT_PROVENANCE_KEY,
    POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA,
    POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA_NO_SPINE,
    REVOKE_EVENT_TYPE,
    TASK_SERVICE_PRINCIPAL_ID,
    AgentAuthorityRefused,
    InMemoryWorkshopAgentGrantStore,
    PgWorkshopAgentGrantStore,
    SqliteWorkshopAgentGrantStore,
    WorkshopAgentAlreadyDelegated,
    WorkshopAgentGrant,
    wire_workshop_agent_grant_store,
    workspace_agent_principal_id,
)
from maistro.workspaces.agent_delegation.capability import (
    ACTION_ADMIT_RUN,
    ACTION_RESUME_RUN,
    CAP_RUN,
    CapabilityProof,
    InMemoryTrustedUserRoots,
    SignedCapabilityLink,
    admission_digest,
    build_capability_proof,
    issue_capability_link,
)
from maistro.workspaces.agent_delegation.custody import DelegationCustody, wire_delegation_custody
from maistro.workspaces.agent_delegation.identity import is_agent_id
from maistro.workspaces.agent_delegation.identity_rows import (
    DELEGATED_AGENTS_SCHEMA_NO_SPINE,
)
from maistro.workspaces.agent_delegation.pg_store import (
    POSTGRES_WORKSHOP_AGENT_SPENT_PROOFS_SCHEMA,
)
from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
from maistro.workspaces.model import WorkspaceRole
from maistro.workspaces.store import InMemoryWorkspaceStore


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:12]}"


def _graph(workspace_id: str, project_id: str, *, node_type: str = "agent") -> Graph:
    return Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="delegated-work",
        nodes=[Node(node_id="step-1", node_type=node_type)],
    )


class _PauseOnceNode(BaseNode[Any, Any]):
    """Parks WAITING on its first execution so resumption is tested end to end."""

    kind = "test.pause_once"

    def __init__(self) -> None:
        self.calls = 0

    async def run(self, inputs: Any, ctx: NodeContext) -> NodeResult:
        self.calls += 1
        if self.calls == 1:
            # The pause shape `_requires_continuation_redispatch` accepts: a
            # registered elapsed-resumable `paused_reason` plus a top-level
            # `resume_at` already due, so the resumed visit re-enters this body
            # (calls == 2) instead of replaying the parked Attempt forever.
            return NodeResult(
                success=True,
                status="paused",
                output={"reason": PAUSE_AWAITING_HARNESS},
                resume_at=datetime.now(UTC) - timedelta(seconds=1),
                metadata={"paused_reason": PAUSE_AWAITING_HARNESS},
            )
        return NodeResult(success=True, status="completed", output={"resumed": True})


def _sign(private: bytes, message: bytes) -> bytes:
    from nacl.signing import SigningKey

    return bytes(SigningKey(private).sign(message).signature)


class _Custody:
    """Server-held keys for the signed capability chain (#3373).

    User and agent private keys stay inside :class:`DelegationCustody`.
    Tests that need an expired, over-broad or foreign chain sign that chain
    with the same server-held key; the private bytes never leave this helper.
    """

    def __init__(self, held: DelegationCustody) -> None:
        self.held = held
        self.roots = held
        self.grant_id = "unbound-grant"
        self._public: dict[tuple[str, str], str] = {}

    def bind(self, grant: WorkshopAgentGrant) -> None:
        self.grant_id = grant.grant_id

    async def register_user(self, principal_id: str) -> None:
        view = await self.held.ensure_user_key(principal_id)
        await self.held.reload_trusted_roots(principal_id)
        self._public[("user", principal_id)] = view.public_key

    async def register_agent(self, agent_principal_id: str) -> None:
        view = await self.held.ensure_agent_key(agent_principal_id)
        self._public[("agent", agent_principal_id)] = view.public_key

    def root_public_key_hex(self, principal_id: str) -> str:
        return self._public[("user", principal_id)]

    def agent_public_key_hex(self, agent_principal_id: str) -> str:
        return self._public[("agent", agent_principal_id)]

    async def chain_for(
        self,
        owner: str,
        agent_principal_id: str,
        workspace_id: str,
        *,
        exp: int | None = None,
        cap: set[str] | None = None,
    ) -> tuple[SignedCapabilityLink, ...]:
        await self.register_user(owner)
        await self.register_agent(agent_principal_id)
        private = await self.held._private("user", owner)
        link = issue_capability_link(
            lambda message: _sign(private, message),
            iss=self.root_public_key_hex(owner),
            sub=self.agent_public_key_hex(agent_principal_id),
            cap=cap if cap is not None else {CAP_RUN},
            grant_id=self.grant_id,
            workspace_id=workspace_id,
            agent_principal_id=agent_principal_id,
            exp=exp if exp is not None else int(time.time()) + 3600,
        )
        return (link,)

    async def proof(
        self,
        owner: str,
        agent_principal_id: str,
        workspace_id: str,
        project_id: str,
        *,
        action: str = ACTION_ADMIT_RUN,
        run_id: str | None = None,
        graph: Graph | None = None,
        admission: dict[str, Any] | None = None,
        chain: tuple[SignedCapabilityLink, ...] | None = None,
        now: int | None = None,
    ) -> CapabilityProof:
        await self.register_agent(agent_principal_id)
        effective = (
            chain
            if chain is not None
            else await self.chain_for(owner, agent_principal_id, workspace_id)
        )
        digest = admission_digest(graph, **(admission or {})) if graph is not None else None
        private = await self.held._private("agent", agent_principal_id)
        return build_capability_proof(
            lambda message: _sign(private, message),
            effective,
            action=action,
            project_id=project_id,
            run_id=run_id,
            request_digest=digest,
            now=now,
        )


async def _persistent(harness: _Harness, owner: str, workspace_id: str) -> str:
    agent = await harness.grants.agents.ensure_persistent(owner, workspace_id)
    return agent.agent_id


async def _held(harness: _Harness) -> _Custody:
    return _Custody(harness.custody)


async def _foreign_custody() -> _Custody:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    grants = InMemoryWorkshopAgentGrantStore(workspace_store=workspaces)
    held = await wire_delegation_custody(
        None,
        grant_store=grants,
        workspace_store=workspaces,
        deployment_key=Fernet.generate_key(),
    )
    assert held is not None
    return _Custody(held)


@dataclass
class _Harness:
    workspaces: Any
    projects: Any
    runs: Any
    events: Any
    grants: Any
    grants_peer: Any
    custody: DelegationCustody
    custody_peer: DelegationCustody

    def boundary(
        self,
        *,
        grant_store: Any = ...,
        service_principal_ids: tuple[str, ...] = (TASK_SERVICE_PRINCIPAL_ID,),
        trusted_user_roots: Any = None,
        delegation_custody: Any = None,
    ) -> RunStoreBoundary:
        effective = self.grants if grant_store is ... else grant_store
        return RunStoreBoundary(
            self.runs,
            self.workspaces,
            self.projects,
            grant_store=effective,
            service_principal_ids=service_principal_ids,
            trusted_user_roots=trusted_user_roots,
            delegation_custody=delegation_custody,
        )


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def harness(request: pytest.FixtureRequest, tmp_path: Any) -> Any:
    if request.param == "memory":
        projects = InMemoryProjectScopeStore()
        workspaces = InMemoryWorkspaceStore(project_store=projects)
        runs = InMemoryRunStore(project_store=projects, workspace_store=workspaces)
        events = InMemoryEventStore()
        grants = InMemoryWorkshopAgentGrantStore(workspace_store=workspaces, event_store=events)
        custody = await wire_delegation_custody(
            None,
            grant_store=grants,
            workspace_store=workspaces,
            event_store=events,
            deployment_key=Fernet.generate_key(),
        )
        assert custody is not None
        yield _Harness(
            workspaces=workspaces,
            projects=projects,
            runs=runs,
            events=events,
            grants=grants,
            grants_peer=grants,
            custody=custody,
            custody_peer=custody,
        )
        return

    if request.param == "sqlite":
        import aiosqlite

        from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
        from maistro.runs.sqlite_store import SqliteRunStore
        from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

        db_path = tmp_path / "delegation.db"
        conn_a = await aiosqlite.connect(db_path)
        conn_b = await aiosqlite.connect(db_path)
        try:
            projects_a = SqliteProjectScopeStore(conn_a)
            workspaces_a = SqliteWorkspaceStore(conn_a, project_store=projects_a)
            runs_a = SqliteRunStore(conn_a, project_store=projects_a, workspace_store=workspaces_a)
            events_a = SqliteEventStore(conn_a)
            grants_a = SqliteWorkshopAgentGrantStore(
                conn_a, workspace_store=workspaces_a, event_store=events_a
            )
            await projects_a.ensure_schema()
            await workspaces_a.ensure_schema()
            await runs_a.ensure_schema()
            await events_a.ensure_schema()
            await grants_a.ensure_schema()

            projects_b = SqliteProjectScopeStore(conn_b)
            workspaces_b = SqliteWorkspaceStore(conn_b, project_store=projects_b)
            events_b = SqliteEventStore(conn_b)
            grants_b = SqliteWorkshopAgentGrantStore(
                conn_b, workspace_store=workspaces_b, event_store=events_b
            )
            await grants_b.ensure_schema()
            key = Fernet.generate_key()
            custody = await wire_delegation_custody(
                conn_a,
                grant_store=grants_a,
                workspace_store=workspaces_a,
                event_store=events_a,
                deployment_key=key,
            )
            custody_peer = await wire_delegation_custody(
                conn_b,
                grant_store=grants_b,
                workspace_store=workspaces_b,
                event_store=events_b,
                deployment_key=key,
            )
            assert custody is not None and custody_peer is not None
            yield _Harness(
                workspaces=workspaces_a,
                projects=projects_a,
                runs=runs_a,
                events=events_a,
                grants=grants_a,
                grants_peer=grants_b,
                custody=custody,
                custody_peer=custody_peer,
            )
        finally:
            await conn_b.close()
            await conn_a.close()
        return

    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            raise RuntimeError(
                "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: "
                "the PostgreSQL Workshop Agent delegation leg cannot be silently skipped"
            )
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")

    asyncpg = pytest.importorskip("asyncpg")
    from maistro.projects.pg_scope_store import PgProjectScopeStore
    from maistro.runs.pg_store import PgRunStore
    from maistro.workspaces.pg_store import PgWorkspaceStore

    pool = await asyncpg.create_pool(dsn, min_size=2, max_size=4)
    try:
        projects = PgProjectScopeStore(pool)
        workspaces = PgWorkspaceStore(pool, project_store=projects)
        runs = PgRunStore(pool, project_store=projects, workspace_store=workspaces)
        events = PgEventStore(pool)
        await events.ensure_schema()
        grants = PgWorkshopAgentGrantStore(pool, workspace_store=workspaces, event_store=events)
        await grants.ensure_schema()
        grants_peer = PgWorkshopAgentGrantStore(
            pool, workspace_store=workspaces, event_store=events
        )
        from maistro.workspaces.agent_delegation.custody_rows import CUSTODY_SCHEMA

        await pool.execute(CUSTODY_SCHEMA)
        for table in ("delegation_chains", "delegation_keys", "delegation_opt_outs"):
            await pool.execute(f"DELETE FROM {table}")
        key = Fernet.generate_key()
        custody = await wire_delegation_custody(
            None,
            pg_pool=pool,
            grant_store=grants,
            workspace_store=workspaces,
            event_store=events,
            deployment_key=key,
        )
        custody_peer = await wire_delegation_custody(
            None,
            pg_pool=pool,
            grant_store=grants_peer,
            workspace_store=workspaces,
            event_store=events,
            deployment_key=key,
        )
        assert custody is not None and custody_peer is not None
        yield _Harness(
            workspaces=workspaces,
            projects=projects,
            runs=runs,
            events=events,
            grants=grants,
            grants_peer=grants_peer,
            custody=custody,
            custody_peer=custody_peer,
        )
    finally:
        await pool.close()


async def _workspace_with_project(h: _Harness, owner: str, label: str) -> tuple[Any, Any, Any]:
    ws = await h.workspaces.create(creator_user_id=owner, name=f"WS-{label}-{uuid4().hex[:6]}")
    root = await h.projects.root_for_workspace(ws.workspace_id)
    child = await h.projects.create(
        workspace_id=ws.workspace_id,
        parent_project_id=root.project_id,
        name=f"Proj-{label}",
    )
    return ws, root, child


async def _admit(
    boundary: RunStoreBoundary,
    custody: _Custody,
    grant: WorkshopAgentGrant,
    graph: Graph,
    **admission: Any,
) -> Any:
    custody.bind(grant)
    proof = await custody.proof(
        grant.granted_by,
        grant.agent_principal_id,
        grant.workspace_id,
        graph.project_id,
        graph=graph,
        admission=admission,
    )
    admission.setdefault("user_requested", True)
    return await boundary.create_run(
        graph,
        delegated_agent_principal_id=grant.agent_principal_id,
        capability_proof=proof,
        **admission,
    )


class TestWorkshopAgentGrantModel:
    @pytest.mark.parametrize("field_name", ["workspace_id", "agent_principal_id", "granted_by"])
    def test_blank_identity_fields_refused(self, field_name: str) -> None:
        kwargs: dict[str, Any] = {
            "workspace_id": "ws-1",
            "agent_principal_id": "agent-1",
            "granted_by": "owner-1",
        }
        kwargs[field_name] = "   "
        with pytest.raises(ValueError, match="non-empty"):
            WorkshopAgentGrant(**kwargs)

    @pytest.mark.parametrize("principal", [TASK_SERVICE_PRINCIPAL_ID, "  conductor  "])
    def test_task_service_principal_cannot_be_modeled_as_grant(self, principal: str) -> None:
        with pytest.raises(ValueError, match="task-service principal"):
            WorkshopAgentGrant(
                workspace_id="ws-1",
                agent_principal_id=principal.strip(),
                granted_by="owner-1",
            )

    def test_invalid_scope_self_delegation_and_revocation_invariants(self) -> None:
        with pytest.raises(ValueError, match="scope must be"):
            WorkshopAgentGrant(
                workspace_id="ws-1",
                agent_principal_id="agent-1",
                granted_by="owner-1",
                scope="global",
            )
        with pytest.raises(ValueError, match="delegate to itself"):
            WorkshopAgentGrant(
                workspace_id="ws-1",
                agent_principal_id="owner-1",
                granted_by="owner-1",
            )
        granted_at = datetime(2026, 12, 14, 12, 0, 0)
        grant = WorkshopAgentGrant(
            workspace_id="ws-1",
            agent_principal_id="agent-1",
            granted_by="owner-1",
            granted_at=granted_at,
        )
        assert grant.granted_at.tzinfo is UTC
        assert grant.active is True

        with pytest.raises(ValueError, match="set or cleared together"):
            WorkshopAgentGrant(
                workspace_id="ws-1",
                agent_principal_id="agent-1",
                granted_by="owner-1",
                revoked_at=datetime.now(UTC),
            )
        with pytest.raises(ValueError, match="cannot precede"):
            WorkshopAgentGrant(
                workspace_id="ws-1",
                agent_principal_id="agent-1",
                granted_by="owner-1",
                granted_at=datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC),
                revoked_at=datetime(2026, 12, 14, 11, 59, 0, tzinfo=UTC),
                revoked_by="owner-1",
            )


class TestWorkshopAgentDelegationConformance:
    async def test_grant_admit_records_actor_scope_and_audit_events(
        self, harness: _Harness
    ) -> None:
        owner = _uid("owner")
        ws, root, child = await _workspace_with_project(harness, owner, "main")
        agent = await _persistent(harness, owner, ws.workspace_id)
        custody = await _held(harness)
        await custody.register_user(owner)
        await custody.register_agent(agent)

        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
            provenance={"reason": "unattended-evolution"},
        )
        assert grant.active is True
        assert grant.workspace_id == ws.workspace_id
        assert grant.agent_principal_id == agent
        assert grant.granted_by == owner
        assert grant.scope == "workspace"
        assert grant.revoked_at is None
        assert grant.revoked_by is None
        assert grant.provenance == {"reason": "unattended-evolution"}
        assert await harness.grants.get_active(ws.workspace_id, agent) == grant

        boundary = harness.boundary(
            trusted_user_roots=custody.roots, delegation_custody=custody.held
        )
        root_run = await _admit(
            boundary,
            custody,
            grant,
            _graph(ws.workspace_id, root.project_id),
        )
        child_run = await _admit(
            boundary,
            custody,
            grant,
            _graph(ws.workspace_id, child.project_id),
            provenance={"caller_note": "ok"},
        )
        for run, expected_project in ((root_run, root.project_id), (child_run, child.project_id)):
            assert run.actor_principal_id == agent
            assert run.acting_principal_id == agent
            assert run.initiating_principal_id == owner
            assert run.accounting_principal_id == agent
            assert run.workspace_id == ws.workspace_id
            assert run.project_id == expected_project
            assert run.provenance[GRANT_PROVENANCE_KEY] == grant.grant_id
            assert run.provenance["workshop_agent_granted_by"] == owner
            # The delegation chain is recorded as public identity only — the
            # acting agent's key, the trusted root it walks to, and the
            # attenuated cap — never a signature or private key (ADR-121426
            # s1: provenance answers who acted under whose authority).
            chain = run.provenance["workshop_agent_chain"]
            assert isinstance(chain, list) and len(chain) == 1
            assert chain[0]["iss"] == custody.root_public_key_hex(owner)
            assert chain[0]["sub"] == custody.agent_public_key_hex(agent)
            assert is_agent_id(agent)
            assert chain[0]["cap"] == ["run"]
            assert chain[0]["workspace_id"] == ws.workspace_id
            assert chain[0]["agent_principal_id"] == agent
            assert "signature" not in chain[0]

        stream_events = await harness.events.list_stream(f"workspace:{ws.workspace_id}")
        by_type = [ev.type for ev in stream_events]
        assert by_type.count(GRANT_EVENT_TYPE) == 1
        assert by_type.count(ADMITTED_EVENT_TYPE) == 2

        grant_ev = next(ev for ev in stream_events if ev.type == GRANT_EVENT_TYPE)
        assert grant_ev.workspace_id == ws.workspace_id
        assert grant_ev.actor_id == owner
        assert grant_ev.correlation_id == grant.grant_id
        assert grant_ev.payload["agent_principal_id"] == agent
        assert grant_ev.payload["grant_id"] == grant.grant_id

        admit_evs = [ev for ev in stream_events if ev.type == ADMITTED_EVENT_TYPE]
        admitted_run_ids = {ev.run_id for ev in admit_evs}
        assert admitted_run_ids == {root_run.run_id, child_run.run_id}
        for ev in admit_evs:
            assert ev.workspace_id == ws.workspace_id
            assert ev.actor_id == agent
            assert ev.causation_id == grant.grant_id
            assert ev.correlation_id == ev.run_id
            assert ev.payload["agent_principal_id"] == agent
            assert ev.payload["granted_by"] == owner

    async def test_only_workspace_administer_may_grant_or_revoke(self, harness: _Harness) -> None:
        owner = _uid("owner")
        second_owner = _uid("owner2")
        member = _uid("member")
        contributor = _uid("contrib")
        outsider = _uid("outsider")
        agent = _uid("workshop-agent")
        ws, _, _ = await _workspace_with_project(harness, owner, "authz")
        await harness.workspaces.set_membership(
            ws.workspace_id, user_id=member, role=WorkspaceRole.MEMBER
        )
        await harness.workspaces.set_membership(
            ws.workspace_id, user_id=contributor, role=WorkspaceRole.CONTRIBUTOR
        )
        await harness.workspaces.set_membership(
            ws.workspace_id, user_id=second_owner, role=WorkspaceRole.OWNER
        )

        for non_admin in (member, contributor, outsider, ""):
            with pytest.raises(WorkspaceAuthorizationDenied):
                await harness.grants.grant(
                    workspace_id=ws.workspace_id,
                    agent_principal_id=agent,
                    principal_id=non_admin,
                )

        with pytest.raises(WorkspaceAuthorizationDenied):
            await harness.grants.grant(
                workspace_id="missing-ws",
                agent_principal_id=agent,
                principal_id=owner,
            )

        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=second_owner,
        )
        assert grant.granted_by == second_owner

        for non_admin in (member, contributor, outsider):
            with pytest.raises(WorkspaceAuthorizationDenied):
                await harness.grants.revoke(
                    workspace_id=ws.workspace_id,
                    agent_principal_id=agent,
                    principal_id=non_admin,
                )

        revoked = await harness.grants.revoke(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        assert revoked.revoked_by == owner
        assert revoked.active is False

    async def test_single_workspace_uniqueness_and_regrant_after_revocation(
        self, harness: _Harness
    ) -> None:
        owner = _uid("owner")
        agent = _uid("workshop-agent")
        ws_a, _, _ = await _workspace_with_project(harness, owner, "a")
        ws_b, _, _ = await _workspace_with_project(harness, owner, "b")

        first = await harness.grants.grant(
            workspace_id=ws_a.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        with pytest.raises(WorkshopAgentAlreadyDelegated):
            await harness.grants.grant(
                workspace_id=ws_a.workspace_id,
                agent_principal_id=agent,
                principal_id=owner,
            )
        with pytest.raises(WorkshopAgentAlreadyDelegated):
            await harness.grants.grant(
                workspace_id=ws_b.workspace_id,
                agent_principal_id=agent,
                principal_id=owner,
            )

        await harness.grants.revoke(
            workspace_id=ws_a.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        second = await harness.grants.grant(
            workspace_id=ws_a.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        assert second.grant_id != first.grant_id
        active_only = await harness.grants.list(ws_a.workspace_id, principal_id=owner)
        with_history = await harness.grants.list(
            ws_a.workspace_id, principal_id=owner, include_revoked=True
        )
        assert [g.grant_id for g in active_only] == [second.grant_id]
        assert {g.grant_id for g in with_history} == {first.grant_id, second.grant_id}

    async def test_absent_revoked_foreign_and_stale_all_refuse_with_zero_runs(
        self, harness: _Harness
    ) -> None:
        owner_a = _uid("owner-a")
        owner_b = _uid("owner-b")
        agent_unknown = _uid("unknown-agent")
        ws_a, _, proj_a = await _workspace_with_project(harness, owner_a, "a")
        ws_b, _, proj_b = await _workspace_with_project(harness, owner_b, "b")
        agent_live = await _persistent(harness, owner_a, ws_a.workspace_id)
        boundary = harness.boundary()

        # 1. Absent grant -> no agent authority, zero Runs
        with pytest.raises(AgentAuthorityRefused) as absent_exc:
            await boundary.create_run(
                _graph(ws_a.workspace_id, proj_a.project_id),
                delegated_agent_principal_id=agent_unknown,
                user_requested=True,
            )
        assert absent_exc.value.status == "no agent authority"
        assert await harness.runs.list_recent_runs(ws_a.workspace_id) == []

        # Blank agent or unwired grant_store -> no agent authority, zero Runs
        for bad_agent in ("", "   "):
            with pytest.raises(AgentAuthorityRefused) as blank_exc:
                await boundary.create_run(
                    _graph(ws_a.workspace_id, proj_a.project_id),
                    delegated_agent_principal_id=bad_agent,
                    user_requested=True,
                )
            assert blank_exc.value.status == "no agent authority"
        with pytest.raises(AgentAuthorityRefused) as no_store_exc:
            await harness.boundary(grant_store=None).create_run(
                _graph(ws_a.workspace_id, proj_a.project_id),
                delegated_agent_principal_id=agent_live,
                user_requested=True,
            )
        assert no_store_exc.value.status == "no agent authority"
        assert await harness.runs.list_recent_runs(ws_a.workspace_id) == []

        # 2. Foreign Workspace and cross-Workspace Project -> foreign workspace refusal, zero Runs
        grant = await harness.grants.grant(
            workspace_id=ws_a.workspace_id,
            agent_principal_id=agent_live,
            principal_id=owner_a,
        )
        with pytest.raises(AgentAuthorityRefused) as foreign_exc:
            await boundary.create_run(
                _graph(ws_b.workspace_id, proj_b.project_id),
                delegated_agent_principal_id=agent_live,
                user_requested=True,
            )
        assert foreign_exc.value.status == "agent authority foreign workspace"
        assert await harness.runs.list_recent_runs(ws_b.workspace_id) == []

        with pytest.raises(AgentAuthorityRefused) as foreign_proj_exc:
            await boundary.resolve_workshop_agent_authorization(
                workspace_id=ws_a.workspace_id,
                project_id=proj_b.project_id,
                agent_principal_id=agent_live,
            )
        assert foreign_proj_exc.value.status == "agent authority foreign workspace"

        # 3. Stale cache: revoke through peer connection, then admit with cached grant
        stale_cached = await harness.grants.get_active(ws_a.workspace_id, agent_live)
        assert stale_cached is not None and stale_cached.grant_id == grant.grant_id
        revoked = await harness.grants_peer.revoke(
            workspace_id=ws_a.workspace_id,
            agent_principal_id=agent_live,
            principal_id=owner_a,
        )
        assert revoked.revoked_at is not None

        with pytest.raises(AgentAuthorityRefused) as stale_exc:
            await boundary.create_run(
                _graph(ws_a.workspace_id, proj_a.project_id),
                delegated_agent_principal_id=agent_live,
                cached_grant=stale_cached,
                user_requested=True,
            )
        assert stale_exc.value.status == "no agent authority"

        # 4. Revoked refused identically to unknown principal, zero Runs
        with pytest.raises(AgentAuthorityRefused) as revoked_exc:
            await boundary.create_run(
                _graph(ws_a.workspace_id, proj_a.project_id),
                delegated_agent_principal_id=agent_live,
                user_requested=True,
            )
        assert revoked_exc.value.status == absent_exc.value.status == "no agent authority"
        assert str(revoked_exc.value) == str(absent_exc.value)
        assert await harness.runs.list_recent_runs(ws_a.workspace_id) == []

        # Revocation audit event persisted with exact correlation
        stream_events = await harness.events.list_stream(f"workspace:{ws_a.workspace_id}")
        revoke_evs = [ev for ev in stream_events if ev.type == REVOKE_EVENT_TYPE]
        assert len(revoke_evs) == 1
        assert revoke_evs[0].workspace_id == ws_a.workspace_id
        assert revoke_evs[0].actor_id == owner_a
        assert revoke_evs[0].correlation_id == grant.grant_id
        assert revoke_evs[0].payload["agent_principal_id"] == agent_live
        assert revoke_evs[0].payload["revoked_by"] == owner_a

        # Second revoke fails closed
        with pytest.raises(AgentAuthorityRefused) as second_revoke:
            await harness.grants.revoke(
                workspace_id=ws_a.workspace_id,
                agent_principal_id=agent_live,
                principal_id=owner_a,
            )
        assert second_revoke.value.status == "no agent authority"

        # Re-granting produces a new grant_id; presenting the old stale_cached still refuses
        regranted = await harness.grants.grant(
            workspace_id=ws_a.workspace_id,
            agent_principal_id=agent_live,
            principal_id=owner_a,
        )
        assert regranted.grant_id != stale_cached.grant_id
        with pytest.raises(AgentAuthorityRefused) as stale_regrant_exc:
            await boundary.create_run(
                _graph(ws_a.workspace_id, proj_a.project_id),
                delegated_agent_principal_id=agent_live,
                cached_grant=stale_cached,
                user_requested=True,
            )
        assert stale_regrant_exc.value.status == "no agent authority"
        assert await harness.runs.list_recent_runs(ws_a.workspace_id) == []

    async def test_revocation_keeps_admitted_run_intact_but_blocks_resumption(
        self, harness: _Harness
    ) -> None:
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "resume")
        agent = await _persistent(harness, owner, ws.workspace_id)
        custody = await _held(harness)
        await custody.register_user(owner)
        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        boundary = harness.boundary(
            trusted_user_roots=custody.roots, delegation_custody=custody.held
        )
        graph = _graph(ws.workspace_id, proj.project_id, node_type=_PauseOnceNode.kind)
        run = await _admit(
            boundary,
            custody,
            grant,
            graph,
            provenance=durable_graph_launch_provenance(inputs={}),
            initial_status=RunStatus.QUEUED,
        )

        # Without a trusted resolver, even an admitted Run cannot continue.
        with pytest.raises(AgentAuthorityRefused) as no_chain_exc:
            await harness.boundary().require_run_resumption(run.run_id)
        assert no_chain_exc.value.status == "no agent authority"

        # Start durable graph under active grant -> parks WAITING on first visit
        # (the walker's internal due-continuation re-dispatch re-enters the
        # resumption authority check, so the agent's proof is threaded here
        # exactly as a direct resume would thread it).
        durable_store = InMemoryDurableRunStore()
        node = _PauseOnceNode()
        paused_record = await run_durable_graph(
            graph,
            store=durable_store,
            node_resolver=lambda _node_id, _g: node,
            run_id=run.run_id,
            run_store=harness.runs,
            run_boundary=boundary,
            capability_proof=await custody.proof(
                owner,
                agent,
                ws.workspace_id,
                proj.project_id,
                action=ACTION_RESUME_RUN,
                run_id=run.run_id,
            ),
        )
        assert paused_record.run.status is RunStatus.WAITING
        assert node.calls == 1

        # Resumption check passes while grant is active AND the chain is
        # re-presented: the possession proof is bound to this exact Run.
        checked = await boundary.require_run_resumption(
            run.run_id,
            principal_id=owner,
            capability_proof=await custody.proof(
                owner,
                agent,
                ws.workspace_id,
                proj.project_id,
                action=ACTION_RESUME_RUN,
                run_id=run.run_id,
            ),
        )
        assert checked.run_id == run.run_id

        # A proof minted for another Run cannot resume this one: the
        # possession signature is single-purpose.
        other_proof = await custody.proof(
            owner,
            agent,
            ws.workspace_id,
            proj.project_id,
            action=ACTION_RESUME_RUN,
            run_id="not-this-run",
        )
        with pytest.raises(AgentAuthorityRefused) as wrong_run_exc:
            await boundary.require_run_resumption(run.run_id, capability_proof=other_proof)
        assert wrong_run_exc.value.status == "no agent authority"

        # Resuming a second paused Run while the grant is STILL active succeeds
        active_graph = _graph(ws.workspace_id, proj.project_id, node_type=_PauseOnceNode.kind)
        active_run = await _admit(
            boundary,
            custody,
            grant,
            active_graph,
            provenance=durable_graph_launch_provenance(inputs={}),
            initial_status=RunStatus.QUEUED,
        )
        active_node = _PauseOnceNode()
        active_durable = InMemoryDurableRunStore()
        await run_durable_graph(
            active_graph,
            store=active_durable,
            node_resolver=lambda _node_id, _g: active_node,
            run_id=active_run.run_id,
            run_store=harness.runs,
            run_boundary=boundary,
            capability_proof=await custody.proof(
                owner,
                agent,
                ws.workspace_id,
                proj.project_id,
                action=ACTION_RESUME_RUN,
                run_id=active_run.run_id,
            ),
        )
        from maistro.graph.durable_runs.executor import (
            resume_durable_graph as compat_resume_durable_graph,
        )

        resumed_active = await compat_resume_durable_graph(
            active_run.run_id,
            store=active_durable,
            node_resolver=lambda _node_id, _g: active_node,
            run_store=harness.runs,
            run_boundary=boundary,
            capability_proof=await custody.proof(
                owner,
                agent,
                ws.workspace_id,
                proj.project_id,
                action=ACTION_RESUME_RUN,
                run_id=active_run.run_id,
            ),
        )
        assert resumed_active.run.status is RunStatus.COMPLETED
        assert active_node.calls == 2

        # A root that is no longer trusted stops continuation of the Run.
        with pytest.raises(AgentAuthorityRefused) as scheduler_exc:
            await resume_durable_graph(
                run.run_id,
                store=durable_store,
                node_resolver=lambda _node_id, _g: node,
                run_store=harness.runs,
                run_boundary=harness.boundary(trusted_user_roots=InMemoryTrustedUserRoots()),
                capability_proof=None,
            )
        assert scheduler_exc.value.status == "no agent authority"
        assert node.calls == 1

        # Revoke the grant
        await harness.grants_peer.revoke(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )

        # Existing admitted Run is unaffected and retains its recorded actor
        preserved = await boundary.require_run(run.run_id, principal_id=owner)
        assert preserved.actor_principal_id == agent
        assert preserved.initiating_principal_id == owner
        assert preserved.acting_principal_id == agent
        assert preserved.provenance[GRANT_PROVENANCE_KEY] == grant.grant_id

        # Resumption refuses at boundary and in resume_durable_graph (both with and without boundary)
        with pytest.raises(AgentAuthorityRefused) as boundary_resume_exc:
            await boundary.require_run_resumption(run.run_id)
        assert boundary_resume_exc.value.status == "no agent authority"

        with pytest.raises(AgentAuthorityRefused) as boundary_resume_chain_exc:
            await boundary.require_run_resumption(
                run.run_id,
                capability_proof=await custody.proof(
                    owner,
                    agent,
                    ws.workspace_id,
                    proj.project_id,
                    action=ACTION_RESUME_RUN,
                    run_id=run.run_id,
                ),
            )
        assert boundary_resume_chain_exc.value.status == "no agent authority"

        with pytest.raises(AgentAuthorityRefused) as graph_resume_exc:
            await resume_durable_graph(
                run.run_id,
                store=durable_store,
                node_resolver=lambda _node_id, _g: node,
                run_store=harness.runs,
                run_boundary=boundary,
            )
        assert graph_resume_exc.value.status == "no agent authority"
        assert node.calls == 1

        with pytest.raises(AgentAuthorityRefused) as unguarded_resume_exc:
            await resume_durable_graph(
                run.run_id,
                store=durable_store,
                node_resolver=lambda _node_id, _g: node,
                run_store=harness.runs,
                run_boundary=None,
            )
        assert unguarded_resume_exc.value.status == "no agent authority"
        assert node.calls == 1

        # Even after a new grant is issued for the same agent, the Run bound to
        # the revoked grant cannot be resumed under the revoked grant.
        await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        with pytest.raises(AgentAuthorityRefused) as old_grant_resume_exc:
            await boundary.require_run_resumption(run.run_id)
        assert old_grant_resume_exc.value.status == "no agent authority"

    async def test_granting_principal_demotion_invalidates_granting_chain(
        self, harness: _Harness
    ) -> None:
        alice = _uid("alice")
        bob = _uid("bob")
        ws, _, proj = await _workspace_with_project(harness, alice, "chain")
        agent = await _persistent(harness, alice, ws.workspace_id)
        await harness.workspaces.set_membership(
            ws.workspace_id, user_id=bob, role=WorkspaceRole.OWNER
        )

        await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=alice,
        )
        await harness.workspaces.set_membership(
            ws.workspace_id, user_id=alice, role=WorkspaceRole.MEMBER, principal_id=bob
        )

        boundary = harness.boundary()
        with pytest.raises(AgentAuthorityRefused) as exc:
            await boundary.create_run(
                _graph(ws.workspace_id, proj.project_id),
                delegated_agent_principal_id=agent,
                user_requested=True,
            )
        assert exc.value.status == "no agent authority"
        assert await harness.runs.list_recent_runs(ws.workspace_id) == []

    async def test_two_workspaces_cannot_see_each_others_grants(self, harness: _Harness) -> None:
        owner_a = _uid("owner-a")
        owner_b = _uid("owner-b")
        agent_a = _uid("agent-a")
        agent_b = _uid("agent-b")
        ws_a, _, _ = await _workspace_with_project(harness, owner_a, "iso-a")
        ws_b, _, _ = await _workspace_with_project(harness, owner_b, "iso-b")

        grant_a = await harness.grants.grant(
            workspace_id=ws_a.workspace_id,
            agent_principal_id=agent_a,
            principal_id=owner_a,
        )
        grant_b = await harness.grants.grant(
            workspace_id=ws_b.workspace_id,
            agent_principal_id=agent_b,
            principal_id=owner_b,
        )

        assert [
            g.grant_id for g in await harness.grants.list(ws_a.workspace_id, principal_id=owner_a)
        ] == [grant_a.grant_id]
        assert [
            g.grant_id for g in await harness.grants.list(ws_b.workspace_id, principal_id=owner_b)
        ] == [grant_b.grant_id]

        assert (
            await harness.grants.get_by_id(
                grant_a.grant_id, workspace_id=ws_a.workspace_id, principal_id=owner_a
            )
            == grant_a
        )
        assert (
            await harness.grants.get_by_id(
                grant_b.grant_id, workspace_id=ws_a.workspace_id, principal_id=owner_a
            )
            is None
        )
        assert await harness.grants.get_active(ws_a.workspace_id, agent_b) is None
        assert await harness.grants.get_active("", agent_a) is None
        assert await harness.grants.get_active_for_agent("") is None

        with pytest.raises(WorkspaceAuthorizationDenied):
            await harness.grants.list(ws_b.workspace_id, principal_id=owner_a)
        with pytest.raises(WorkspaceAuthorizationDenied):
            await harness.grants.get_by_id(
                grant_b.grant_id, workspace_id=ws_b.workspace_id, principal_id=owner_a
            )
        with pytest.raises(WorkspaceAuthorizationDenied):
            await harness.grants.revoke(
                workspace_id=ws_b.workspace_id,
                agent_principal_id=agent_b,
                principal_id=owner_a,
            )
        assert await harness.grants.get_active(ws_b.workspace_id, agent_b) == grant_b

    async def test_task_service_principal_refused_as_workshop_agent(
        self, harness: _Harness
    ) -> None:
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "svc")

        for bad in (TASK_SERVICE_PRINCIPAL_ID, f"  {TASK_SERVICE_PRINCIPAL_ID}  ", ""):
            with pytest.raises(ValueError):
                await harness.grants.grant(
                    workspace_id=ws.workspace_id,
                    agent_principal_id=bad,
                    principal_id=owner,
                )

        boundary = harness.boundary(service_principal_ids=(TASK_SERVICE_PRINCIPAL_ID, "custom-svc"))
        for service_id in (TASK_SERVICE_PRINCIPAL_ID, "custom-svc"):
            with pytest.raises(AgentAuthorityRefused) as exc:
                await boundary.create_run(
                    _graph(ws.workspace_id, proj.project_id),
                    delegated_agent_principal_id=service_id,
                    user_requested=True,
                )
            assert exc.value.status == "no agent authority"
        assert await harness.runs.list_recent_runs(ws.workspace_id) == []

    async def test_manual_request_actors_unchanged_with_no_grant(self, harness: _Harness) -> None:
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "manual")
        boundary = harness.boundary()
        graph = _graph(ws.workspace_id, proj.project_id)

        run = await boundary.create_run(graph, actor_principal_id=owner)
        assert run.actor_principal_id == owner
        assert run.initiating_principal_id == owner
        assert GRANT_PROVENANCE_KEY not in run.provenance
        assert (await boundary.require_run_resumption(run.run_id)).run_id == run.run_id

        with pytest.raises(ValueError, match="actor_principal_id is required"):
            await boundary.create_run(graph, actor_principal_id=None)

        with pytest.raises(ValueError, match="reserved"):
            await boundary.create_run(
                graph,
                actor_principal_id=owner,
                provenance={GRANT_PROVENANCE_KEY: "forged"},
            )

        with pytest.raises(ValueError, match="cannot be combined"):
            await boundary.create_run(
                graph,
                actor_principal_id=owner,
                delegated_agent_principal_id="agent-1",
                user_requested=True,
            )
        with pytest.raises(ValueError, match="cannot be combined"):
            await boundary.create_run(
                graph,
                authorization=RunAuthorization(
                    workspace_id=ws.workspace_id,
                    project_id=proj.project_id,
                    authenticated_principal=Principal(id=owner, kind="human"),
                ),
                delegated_agent_principal_id="agent-1",
                user_requested=True,
            )
        with pytest.raises(RunNotVisible):
            await boundary.require_run_resumption("missing-run-id")

        # Malformed grant provenance on a persisted Run fails closed at resumption
        malformed_run = await harness.runs.create_run(
            graph,
            actor_principal_id=owner,
            provenance={GRANT_PROVENANCE_KEY: "   "},
        )
        with pytest.raises(AgentAuthorityRefused) as malformed_exc:
            await boundary.require_run_resumption(malformed_run.run_id)
        assert malformed_exc.value.status == "no agent authority"

    async def test_grant_store_without_event_store_still_enforces_lifecycle(
        self, harness: _Harness
    ) -> None:
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "no-ev")

        if isinstance(harness.grants, InMemoryWorkshopAgentGrantStore):
            quiet: Any = InMemoryWorkshopAgentGrantStore(
                workspace_store=harness.workspaces, event_store=None
            )
        elif isinstance(harness.grants, SqliteWorkshopAgentGrantStore):
            quiet = SqliteWorkshopAgentGrantStore(
                harness.grants._conn, workspace_store=harness.workspaces, event_store=None
            )
        else:
            quiet = PgWorkshopAgentGrantStore(
                harness.grants._pool, workspace_store=harness.workspaces, event_store=None
            )

        agent = (await quiet.agents.ensure_persistent(owner, ws.workspace_id)).agent_id
        grant = await quiet.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        custody = await _held(harness)
        await custody.register_user(owner)
        boundary = harness.boundary(
            grant_store=quiet,
            trusted_user_roots=custody.roots,
            delegation_custody=custody.held,
        )
        run = await _admit(
            boundary,
            custody,
            grant,
            _graph(ws.workspace_id, proj.project_id),
        )
        assert run.actor_principal_id == agent
        revoked = await quiet.revoke(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        assert revoked.grant_id == grant.grant_id
        assert revoked.active is False
        assert (
            await quiet.record_refusal(
                workspace_id=ws.workspace_id,
                agent_principal_id=agent,
                reason="no agent authority",
            )
            is None
        )

    async def test_workspace_delete_releases_agent_for_redelegation(
        self, harness: _Harness
    ) -> None:
        owner = _uid("owner")
        agent = _uid("cascade-agent")
        ws_a, _, _ = await _workspace_with_project(harness, owner, "ws-a")
        ws_b, _, proj_b = await _workspace_with_project(harness, owner, "ws-b")

        await harness.grants.grant(
            workspace_id=ws_a.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        await harness.workspaces.delete(ws_a.workspace_id, principal_id=owner)
        assert await harness.grants.get_active_for_agent(agent) is None

        re_grant = await harness.grants.grant(
            workspace_id=ws_b.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        assert re_grant.workspace_id == ws_b.workspace_id
        # Deleting the cascade source releases the agent for redelegation, and
        # admission under the fresh grant still requires the agent's signed
        # capability chain (ADR-121426-c8e1): the proof is minted from the same
        # granting owner's registered user root for the new Workspace.
        custody = await _held(harness)
        await custody.register_user(owner)
        boundary = harness.boundary(
            trusted_user_roots=custody.roots, delegation_custody=custody.held
        )
        run = await _admit(
            boundary,
            custody,
            re_grant,
            _graph(ws_b.workspace_id, proj_b.project_id),
        )
        assert run.workspace_id == ws_b.workspace_id
        assert run.actor_principal_id == agent

    @pytest.mark.ac("ADR-121426-c8e1/AC-5")
    async def test_background_recovery_continues_delegated_runs_under_the_admitted_chain(
        self, harness: _Harness
    ) -> None:
        """(#2882, ADR-121426-c8e1) Recovery and due-resume continue a delegated
        Run under the chain recorded at admission when given the boundary, and
        refuse without it or once the grant is revoked."""
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "bg-recovery")
        agent = await _persistent(harness, owner, ws.workspace_id)
        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        custody = await _held(harness)
        await custody.register_user(owner)
        boundary = harness.boundary(
            trusted_user_roots=custody.roots, delegation_custody=custody.held
        )

        # 1. QUEUED delegated Run admitted with the agent's signed chain.
        queued_graph = _graph(ws.workspace_id, proj.project_id, node_type=_PauseOnceNode.kind)
        queued_run = await _admit(
            boundary,
            custody,
            grant,
            queued_graph,
            provenance=durable_graph_launch_provenance(inputs={}),
            initial_status=RunStatus.QUEUED,
        )

        class _DueDurableRunStore(InMemoryDurableRunStore):
            async def list_due(
                self,
                *,
                now: datetime,
                limit: int = 100,
                after: tuple[str, str] | None = None,
            ) -> list[Any]:
                rows = sorted(
                    (
                        record
                        for record in self._rows.values()
                        if record.resume_at is not None and record.resume_at <= now
                    ),
                    key=lambda r: (r.resume_at.isoformat() if r.resume_at else "", r.run_id),
                )
                if after is not None:
                    rows = [
                        r
                        for r in rows
                        if (r.resume_at.isoformat() if r.resume_at else "", r.run_id) > after
                    ]
                return rows[:limit]

        durable_store = _DueDurableRunStore()
        node = _PauseOnceNode()

        recovered_without_boundary = await recover_queued_graph_runs(
            store=durable_store,
            run_store=harness.runs,
            node_resolver_factory=lambda _r: lambda _node_id, _g: node,
            eligible=lambda r: r.run_id == queued_run.run_id,
        )
        assert recovered_without_boundary == 0
        assert node.calls == 0

        recovered_with_boundary = await recover_queued_graph_runs(
            store=durable_store,
            run_store=harness.runs,
            node_resolver_factory=lambda _r: lambda _node_id, _g: node,
            eligible=lambda r: r.run_id == queued_run.run_id,
            run_boundary=boundary,
        )
        assert recovered_with_boundary == 1
        assert node.calls == 1
        parked = await durable_store.get(queued_run.run_id)
        assert parked is not None and parked.run.status is RunStatus.WAITING

        # 2. WAITING due delegated Run: the due-resume scan continues it.
        resumed_without_boundary = await resume_due_graph_runs(
            store=durable_store,
            run_store=harness.runs,
            node_resolver=lambda _node_id, _g: node,
            eligible=lambda r: r.run_id == queued_run.run_id,
            now=datetime.now(UTC) + timedelta(seconds=5),
        )
        assert resumed_without_boundary == 0
        assert node.calls == 1

        resumed_with_boundary = await resume_due_graph_runs(
            store=durable_store,
            run_store=harness.runs,
            node_resolver=lambda _node_id, _g: node,
            eligible=lambda r: r.run_id == queued_run.run_id,
            run_boundary=boundary,
            now=datetime.now(UTC) + timedelta(seconds=5),
        )
        assert resumed_with_boundary == 1
        assert node.calls == 2
        completed = await durable_store.get(queued_run.run_id)
        assert completed is not None and completed.run.status is RunStatus.COMPLETED

        # 3. Once the grant is revoked, even the attended resume with a fresh
        # proof refuses: the durable grant — not the chain alone — is the
        # authority of record.
        revoked_graph = _graph(ws.workspace_id, proj.project_id, node_type=_PauseOnceNode.kind)
        revoked_run = await _admit(
            boundary,
            custody,
            grant,
            revoked_graph,
            provenance=durable_graph_launch_provenance(inputs={}),
            initial_status=RunStatus.QUEUED,
        )
        revoked_node = _PauseOnceNode()
        revoked_durable = InMemoryDurableRunStore()
        await run_durable_graph(
            revoked_graph,
            store=revoked_durable,
            node_resolver=lambda _node_id, _g: revoked_node,
            run_id=revoked_run.run_id,
            run_store=harness.runs,
            run_boundary=boundary,
            capability_proof=await custody.proof(
                owner,
                agent,
                ws.workspace_id,
                proj.project_id,
                action=ACTION_RESUME_RUN,
                run_id=revoked_run.run_id,
            ),
        )
        assert revoked_node.calls == 1
        await harness.grants_peer.revoke(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        with pytest.raises(AgentAuthorityRefused) as revoked_exc:
            await resume_durable_graph(
                revoked_run.run_id,
                store=revoked_durable,
                node_resolver=lambda _node_id, _g: revoked_node,
                run_store=harness.runs,
                run_boundary=boundary,
                capability_proof=await custody.proof(
                    owner,
                    agent,
                    ws.workspace_id,
                    proj.project_id,
                    action=ACTION_RESUME_RUN,
                    run_id=revoked_run.run_id,
                ),
            )
        assert revoked_exc.value.status == "no agent authority"
        assert revoked_node.calls == 1


class TestSignedCapabilityChain:
    """ADR-121426-c8e1 s1-2: no authenticated chain, no delegated authority.

    Every leg starts from a live durable grant and valid Workspace scope, so
    what is refused below is refused on the *chain* itself: trust anchoring,
    expiry, attenuation, Workspace binding, terminal principal, possession
    freshness — plus the production fail-closed default (no trusted
    user-root resolver wired). Manual request actors are the control group.
    """

    @pytest.mark.ac("ADR-121426-c8e1/AC-1")
    async def test_live_grant_without_proof_fails_closed_with_zero_runs(
        self, harness: _Harness
    ) -> None:
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "chain")
        agent = await _persistent(harness, owner, ws.workspace_id)
        custody = await _held(harness)
        await custody.register_user(owner)
        await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        # Configured custody mints the proof. A resolver with no custody still
        # refuses a live grant that presents no proof.
        admitted = harness.boundary(
            trusted_user_roots=custody.roots, delegation_custody=custody.held
        )
        run = await admitted.create_run(
            _graph(ws.workspace_id, proj.project_id),
            delegated_agent_principal_id=agent,
            user_requested=True,
        )
        assert run.actor_principal_id == agent

        boundary = harness.boundary(trusted_user_roots=custody.roots)
        with pytest.raises(AgentAuthorityRefused) as exc:
            await boundary.create_run(
                _graph(ws.workspace_id, proj.project_id),
                delegated_agent_principal_id=agent,
                user_requested=True,
            )
        assert exc.value.status == "no agent authority"
        assert len(await harness.runs.list_recent_runs(ws.workspace_id)) == 1

    @pytest.mark.ac("ADR-121426-c8e1/AC-1")
    async def test_no_trusted_resolver_fails_closed(self, harness: _Harness) -> None:
        # The production wiring state: a durable grant store, but no user-root
        # custody behind a resolver — delegated authority refuses rather than
        # degrading to grant-only admission.
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "gap")
        agent = await _persistent(harness, owner, ws.workspace_id)
        custody = await _held(harness)
        await custody.register_user(owner)
        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        custody.bind(grant)
        graph = _graph(ws.workspace_id, proj.project_id)
        boundary = harness.boundary()  # no trusted_user_roots
        proof = await custody.proof(owner, agent, ws.workspace_id, proj.project_id, graph=graph)
        with pytest.raises(AgentAuthorityRefused) as exc:
            await boundary.create_run(
                graph,
                delegated_agent_principal_id=agent,
                capability_proof=proof,
                user_requested=True,
            )
        assert exc.value.status == "no agent authority"
        assert await harness.runs.list_recent_runs(ws.workspace_id) == []

    async def test_untrusted_root_chain_fails_closed(self, harness: _Harness) -> None:
        # A perfectly-formed chain whose root nobody registered: the trust
        # anchor comes from the injected resolver, never the caller.
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "untrusted")
        agent = await _persistent(harness, owner, ws.workspace_id)
        custody = await _held(harness)  # owner NOT registered
        stranger = await _foreign_custody()
        await stranger.register_user(owner)
        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        custody.bind(grant)
        graph = _graph(ws.workspace_id, proj.project_id)
        boundary = harness.boundary(trusted_user_roots=custody.roots)
        stranger.bind(grant)
        forged = await stranger.proof(owner, agent, ws.workspace_id, proj.project_id, graph=graph)
        with pytest.raises(AgentAuthorityRefused) as exc:
            await boundary.create_run(
                graph,
                delegated_agent_principal_id=agent,
                capability_proof=forged,
                user_requested=True,
            )
        assert exc.value.status == "no agent authority"
        assert await harness.runs.list_recent_runs(ws.workspace_id) == []

    async def test_expired_chain_fails_closed(self, harness: _Harness) -> None:
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "expired")
        agent = await _persistent(harness, owner, ws.workspace_id)
        custody = await _held(harness)
        await custody.register_user(owner)
        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        custody.bind(grant)
        graph = _graph(ws.workspace_id, proj.project_id)
        boundary = harness.boundary(trusted_user_roots=custody.roots)
        expired = await custody.proof(
            owner,
            agent,
            ws.workspace_id,
            proj.project_id,
            graph=graph,
            chain=await custody.chain_for(owner, agent, ws.workspace_id, exp=int(time.time()) - 10),
        )
        with pytest.raises(AgentAuthorityRefused) as exc:
            await boundary.create_run(
                graph,
                delegated_agent_principal_id=agent,
                capability_proof=expired,
                user_requested=True,
            )
        assert exc.value.status == "no agent authority"
        assert await harness.runs.list_recent_runs(ws.workspace_id) == []

    async def test_over_broad_capability_exceeds_parent_and_fails_closed(
        self, harness: _Harness
    ) -> None:
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "attenuate")
        agent = await _persistent(harness, owner, ws.workspace_id)
        custody = await _held(harness)
        await custody.register_user(owner)
        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        custody.bind(grant)
        graph = _graph(ws.workspace_id, proj.project_id)
        boundary = harness.boundary(trusted_user_roots=custody.roots)
        broad = await custody.proof(
            owner,
            agent,
            ws.workspace_id,
            proj.project_id,
            graph=graph,
            chain=await custody.chain_for(
                owner, agent, ws.workspace_id, cap={CAP_RUN, "administer"}
            ),
        )
        with pytest.raises(AgentAuthorityRefused) as exc:
            await boundary.create_run(
                graph,
                delegated_agent_principal_id=agent,
                capability_proof=broad,
                user_requested=True,
            )
        assert exc.value.status == "no agent authority"
        assert await harness.runs.list_recent_runs(ws.workspace_id) == []

    async def test_chain_for_foreign_workspace_or_principal_fails_closed(
        self, harness: _Harness
    ) -> None:
        owner = _uid("owner")
        other_owner = _uid("owner2")
        ws, _, proj = await _workspace_with_project(harness, owner, "foreign")
        ws_other, _, _ = await _workspace_with_project(harness, other_owner, "foreign2")
        agent = await _persistent(harness, owner, ws.workspace_id)
        agent_other = _uid("other-agent")
        custody = await _held(harness)
        await custody.register_user(owner)
        await custody.register_user(other_owner)
        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        custody.bind(grant)
        graph = _graph(ws.workspace_id, proj.project_id)
        boundary = harness.boundary(trusted_user_roots=custody.roots)

        # A valid chain issued by another Workspace's owner: the links are
        # signed and rooted, but they are not authority for this Workspace.
        foreign_ws_proof = await custody.proof(
            other_owner, agent, ws_other.workspace_id, proj.project_id, graph=graph
        )
        with pytest.raises(AgentAuthorityRefused) as foreign_exc:
            await boundary.create_run(
                graph,
                delegated_agent_principal_id=agent,
                capability_proof=foreign_ws_proof,
                user_requested=True,
            )
        assert foreign_exc.value.status == "no agent authority"

        # A chain naming a different agent principal than the granted one.
        other_agent_proof = await custody.proof(
            owner, agent_other, ws.workspace_id, proj.project_id, graph=graph
        )
        with pytest.raises(AgentAuthorityRefused) as other_exc:
            await boundary.create_run(
                graph,
                delegated_agent_principal_id=agent,
                capability_proof=other_agent_proof,
                user_requested=True,
            )
        assert other_exc.value.status == "no agent authority"
        assert await harness.runs.list_recent_runs(ws.workspace_id) == []

    async def test_stale_or_future_possession_fails_closed(self, harness: _Harness) -> None:
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "stale")
        agent = await _persistent(harness, owner, ws.workspace_id)
        custody = await _held(harness)
        await custody.register_user(owner)
        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id,
            agent_principal_id=agent,
            principal_id=owner,
        )
        custody.bind(grant)
        graph = _graph(ws.workspace_id, proj.project_id)
        boundary = harness.boundary(trusted_user_roots=custody.roots)

        stale = await custody.proof(
            owner,
            agent,
            ws.workspace_id,
            proj.project_id,
            graph=graph,
            now=int(time.time()) - 3600,
        )
        with pytest.raises(AgentAuthorityRefused) as stale_exc:
            await boundary.create_run(
                graph,
                delegated_agent_principal_id=agent,
                capability_proof=stale,
                user_requested=True,
            )
        assert stale_exc.value.status == "no agent authority"

        future = await custody.proof(
            owner,
            agent,
            ws.workspace_id,
            proj.project_id,
            graph=graph,
            now=int(time.time()) + 3600,
        )
        with pytest.raises(AgentAuthorityRefused) as future_exc:
            await boundary.create_run(
                graph,
                delegated_agent_principal_id=agent,
                capability_proof=future,
                user_requested=True,
            )
        assert future_exc.value.status == "no agent authority"
        assert await harness.runs.list_recent_runs(ws.workspace_id) == []

    @pytest.mark.ac("ADR-121426-c8e1/AC-3")
    async def test_chain_from_a_revoked_grant_does_not_survive_a_regrant(
        self, harness: _Harness
    ) -> None:
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "regrant")
        agent = await _persistent(harness, owner, ws.workspace_id)
        custody = await _held(harness)
        await custody.register_user(owner)
        first = await harness.grants.grant(
            workspace_id=ws.workspace_id, agent_principal_id=agent, principal_id=owner
        )
        custody.bind(first)
        old_chain = await custody.chain_for(owner, agent, ws.workspace_id)
        await harness.grants.revoke(
            workspace_id=ws.workspace_id, agent_principal_id=agent, principal_id=owner
        )
        second = await harness.grants.grant(
            workspace_id=ws.workspace_id, agent_principal_id=agent, principal_id=owner
        )
        boundary = harness.boundary(
            trusted_user_roots=custody.roots, delegation_custody=custody.held
        )
        graph = _graph(ws.workspace_id, proj.project_id)
        with pytest.raises(AgentAuthorityRefused, match="live grant"):
            await boundary.create_run(
                graph,
                delegated_agent_principal_id=agent,
                capability_proof=await custody.proof(
                    owner, agent, ws.workspace_id, proj.project_id, graph=graph, chain=old_chain
                ),
                user_requested=True,
            )
        assert await harness.runs.list_recent_runs(ws.workspace_id) == []
        run = await _admit(boundary, custody, second, graph)
        assert run.provenance[GRANT_PROVENANCE_KEY] == second.grant_id

    @pytest.mark.ac("ADR-121426-c8e1/AC-4")
    async def test_admission_proof_is_bound_to_its_request_and_spent_once(
        self, harness: _Harness
    ) -> None:
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "once")
        agent = await _persistent(harness, owner, ws.workspace_id)
        custody = await _held(harness)
        await custody.register_user(owner)
        peer_custody = _Custody(harness.custody_peer)
        await peer_custody.register_user(owner)
        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id, agent_principal_id=agent, principal_id=owner
        )
        custody.bind(grant)
        boundary = harness.boundary(
            trusted_user_roots=custody.roots, delegation_custody=custody.held
        )
        peer = harness.boundary(
            grant_store=harness.grants_peer,
            trusted_user_roots=peer_custody.roots,
            delegation_custody=peer_custody.held,
        )
        graph = _graph(ws.workspace_id, proj.project_id)
        proof = await custody.proof(owner, agent, ws.workspace_id, proj.project_id, graph=graph)

        other_graph = _graph(ws.workspace_id, proj.project_id, node_type="other")
        with pytest.raises(AgentAuthorityRefused, match="possession signature"):
            await boundary.create_run(
                other_graph,
                delegated_agent_principal_id=agent,
                capability_proof=proof,
                user_requested=True,
            )
        with pytest.raises(AgentAuthorityRefused, match="possession signature"):
            await boundary.create_run(
                graph,
                delegated_agent_principal_id=agent,
                capability_proof=proof,
                provenance={"changed": True},
                user_requested=True,
            )

        run = await boundary.create_run(
            graph,
            delegated_agent_principal_id=agent,
            capability_proof=proof,
            user_requested=True,
        )
        with pytest.raises(AgentAuthorityRefused, match="already used"):
            await peer.create_run(
                graph,
                delegated_agent_principal_id=agent,
                capability_proof=proof,
                user_requested=True,
            )
        assert len(await harness.runs.list_recent_runs(ws.workspace_id)) == 1

        resume = await custody.proof(
            owner,
            agent,
            ws.workspace_id,
            proj.project_id,
            action=ACTION_RESUME_RUN,
            run_id=run.run_id,
        )
        await boundary.require_run_resumption(run.run_id, capability_proof=resume)
        with pytest.raises(AgentAuthorityRefused, match="already used"):
            await peer.require_run_resumption(run.run_id, capability_proof=resume)

    async def test_spent_proofs_are_pruned_and_need_a_live_grant(self, harness: _Harness) -> None:
        owner = _uid("owner")
        ws, _, _ = await _workspace_with_project(harness, owner, "prune")
        agent = await _persistent(harness, owner, ws.workspace_id)
        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id, agent_principal_id=agent, principal_id=owner
        )
        proof_id = _uid("proof")
        await harness.grants.consume_capability_proof(grant, proof_id, expires_at=100, now=50)
        with pytest.raises(AgentAuthorityRefused, match="already used"):
            await harness.grants.consume_capability_proof(grant, proof_id, expires_at=100, now=100)
        await harness.grants.consume_capability_proof(grant, proof_id, expires_at=200, now=101)
        await harness.grants.revoke(
            workspace_id=ws.workspace_id, agent_principal_id=agent, principal_id=owner
        )
        with pytest.raises(AgentAuthorityRefused):
            await harness.grants.consume_capability_proof(
                grant, _uid("proof"), expires_at=200, now=101
            )

    @pytest.mark.ac("ADR-121426-c8e1/AC-5")
    async def test_expired_recorded_chain_stops_continuation_until_renewed(
        self, harness: _Harness, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "renew")
        agent = await _persistent(harness, owner, ws.workspace_id)
        custody = await _held(harness)
        await custody.register_user(owner)
        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id, agent_principal_id=agent, principal_id=owner
        )
        boundary = harness.boundary(trusted_user_roots=custody.roots)
        run = await _admit(boundary, custody, grant, _graph(ws.workspace_id, proj.project_id))
        assert (await boundary.require_run_resumption(run.run_id)).run_id == run.run_id

        later = int(time.time()) + 7200
        monkeypatch.setattr(time, "time", lambda: float(later))
        with pytest.raises(AgentAuthorityRefused, match="expired"):
            await boundary.require_run_resumption(run.run_id)
        configured = harness.boundary(
            trusted_user_roots=custody.roots, delegation_custody=custody.held
        )
        assert (await configured.require_run_resumption(run.run_id)).run_id == run.run_id
        renewed = await custody.proof(
            owner,
            agent,
            ws.workspace_id,
            proj.project_id,
            action=ACTION_RESUME_RUN,
            run_id=run.run_id,
            chain=await custody.chain_for(owner, agent, ws.workspace_id, exp=later + 600),
            now=later,
        )
        resumed = await boundary.require_run_resumption(run.run_id, capability_proof=renewed)
        assert resumed.run_id == run.run_id

    async def test_workspace_agent_principal_belongs_to_its_own_workspace(
        self, harness: _Harness
    ) -> None:
        owner = _uid("owner")
        ws, _, _ = await _workspace_with_project(harness, owner, "own")
        other, _, _ = await _workspace_with_project(harness, owner, "other")
        with pytest.raises(ValueError, match="its own Workspace"):
            await harness.grants.grant(
                workspace_id=ws.workspace_id,
                agent_principal_id=workspace_agent_principal_id(other.workspace_id),
                principal_id=owner,
            )
        own = workspace_agent_principal_id(ws.workspace_id)
        grant = await harness.grants.grant(
            workspace_id=ws.workspace_id, agent_principal_id=own, principal_id=owner
        )
        assert grant.agent_principal_id == own

    async def test_manual_actors_unaffected_by_chain_requirements(self, harness: _Harness) -> None:
        # The control group: with a resolver configured and chains required,
        # manual admission and resumption never ask for a proof.
        owner = _uid("owner")
        ws, _, proj = await _workspace_with_project(harness, owner, "manual")
        custody = await _held(harness)
        await custody.register_user(owner)
        boundary = harness.boundary(
            trusted_user_roots=custody.roots, delegation_custody=custody.held
        )
        run = await boundary.create_run(
            _graph(ws.workspace_id, proj.project_id), actor_principal_id=owner
        )
        assert run.actor_principal_id == owner
        assert GRANT_PROVENANCE_KEY not in run.provenance
        assert (
            await boundary.require_run_resumption(run.run_id, principal_id=owner)
        ).run_id == run.run_id
        assert "workshop_agent_chain" not in run.provenance
        with pytest.raises(ValueError, match="reserved"):
            await boundary.create_run(
                _graph(ws.workspace_id, proj.project_id),
                actor_principal_id=owner,
                provenance={CHAIN_PROVENANCE_KEY: []},
            )


class _RecordingConnection:
    """Record exactly the statements a wired store executes; store nothing."""

    def __init__(self, statements: list[str]) -> None:
        self._statements = statements

    async def __aenter__(self) -> _RecordingConnection:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def execute(self, statement: str) -> None:
        self._statements.append(statement)

    def transaction(self) -> _RecordingConnection:
        return self

    async def fetch(self, query: str, *args: object) -> list[object]:
        return []

    async def fetchval(self, query: str) -> None:
        """The spine probe answers like a bare pool: no canonical_workspaces."""
        return None


class _RecordingPool:
    """Answer only the PostgreSQL bootstrap path; never substitute storage.

    ``PgWorkshopAgentGrantStore.ensure_schema`` acquires a connection, probes
    for the spine (``fetchval`` above answers like a bare database) and
    executes the DDL — this double records exactly that statement and nothing
    else, so the test pins what wiring ran without a live server.
    """

    def __init__(self) -> None:
        self.statements: list[str] = []

    def acquire(self) -> _RecordingConnection:
        return _RecordingConnection(self.statements)


class TestWorkshopAgentGrantWiring:
    """``wire_workshop_agent_grant_store`` selects the backend the deployment has.

    The conformance suite above proves the three stores behave identically;
    these tests prove the composition picks the durable one when the
    deployment actually has a database, says so loudly when it does not, and
    never trades a persistence failure for the in-memory reference.
    """

    async def test_wire_grant_store_selects_sqlite_over_a_sqlite_pool(self, tmp_path: Any) -> None:
        import aiosqlite

        from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
        from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

        conn = await aiosqlite.connect(tmp_path / "grants-wiring.db")
        try:
            projects = SqliteProjectScopeStore(conn)
            workspaces = SqliteWorkspaceStore(conn, project_store=projects)
            await projects.ensure_schema()
            await workspaces.ensure_schema()
            events = InMemoryEventStore()
            store = await wire_workshop_agent_grant_store(
                conn, workspace_store=workspaces, event_store=events
            )
            assert isinstance(store, SqliteWorkshopAgentGrantStore)
            # ensure_schema ran at wiring: the store works immediately, and
            # the event_store handed to wiring is the one it audits through.
            owner = _uid("owner")
            agent = _uid("workshop-agent")
            ws = await workspaces.create(creator_user_id=owner, name=f"WS-wiring-{uuid4().hex[:6]}")
            grant = await store.grant(
                workspace_id=ws.workspace_id,
                agent_principal_id=agent,
                principal_id=owner,
            )
            assert grant.active is True
            stream = await events.list_stream(f"workspace:{ws.workspace_id}")
            assert [ev.type for ev in stream] == [GRANT_EVENT_TYPE]
        finally:
            await conn.close()

    async def test_wire_grant_store_falls_back_to_memory_loudly(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            store = await wire_workshop_agent_grant_store(
                None, workspace_store=InMemoryWorkspaceStore()
            )
        assert isinstance(store, InMemoryWorkshopAgentGrantStore)
        assert any("#2882" in record.message for record in caplog.records), (
            "an in-process delegation ledger must name the durability cost"
        )

    async def test_wire_grant_store_selects_pg_over_a_pool_and_creates_schema(self) -> None:
        pool = _RecordingPool()
        store = await wire_workshop_agent_grant_store(
            None, pg_pool=pool, workspace_store=InMemoryWorkspaceStore()
        )
        assert isinstance(store, PgWorkshopAgentGrantStore)
        # ensure_schema ran at wiring on a bare pool (the probe found no
        # spine): exactly the self-provisioning grants DDL, nothing else.
        assert pool.statements == [
            POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA_NO_SPINE,
            POSTGRES_WORKSHOP_AGENT_SPENT_PROOFS_SCHEMA,
            DELEGATED_AGENTS_SCHEMA_NO_SPINE,
        ]

    async def test_a_supplied_pg_pool_wins_over_the_sqlite_conn(self) -> None:
        pool = _RecordingPool()
        store = await wire_workshop_agent_grant_store(
            object(),  # a conn that must never be consulted
            pg_pool=pool,
            workspace_store=InMemoryWorkspaceStore(),
        )
        assert isinstance(store, PgWorkshopAgentGrantStore)
        assert pool.statements == [
            POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA_NO_SPINE,
            POSTGRES_WORKSHOP_AGENT_SPENT_PROOFS_SCHEMA,
            DELEGATED_AGENTS_SCHEMA_NO_SPINE,
        ]

    async def test_wire_grant_store_persistence_failure_is_never_downgraded_to_memory(
        self, tmp_path: Any
    ) -> None:
        import sqlite3

        import aiosqlite

        conn = await aiosqlite.connect(tmp_path / "broken-grants.db")
        await conn.close()
        # A wiring whose persistence layer refuses propagates the refusal: it
        # must not hand back an in-process store that only looks the same,
        # because an authority that forgets its own revocations is worse than
        # a startup that fails loudly. aiosqlite answers a closed connection
        # with ValueError; the driver family covers the rest.
        with pytest.raises((sqlite3.Error, ValueError)):
            await wire_workshop_agent_grant_store(conn, workspace_store=InMemoryWorkspaceStore())


async def test_container_exposes_the_workshop_agent_grant_store() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    assert container.workshop_agent_grant_store is not None, (
        "container.workshop_agent_grant_store is not wired"
    )


def _require_pg_server() -> str:
    """The conformance DSN, or a skip — never a silent skip in CI."""
    dsn = postgres_dsn()
    if dsn:
        return dsn
    if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
        msg = (
            "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: "
            "the PostgreSQL Workshop Agent delegation leg cannot be silently skipped"
        )
        raise RuntimeError(msg)
    pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")


#: The foreign key the spine DDL attaches, if any: ``confdeltype`` 'c' is
#: pg_constraint's code for ON DELETE CASCADE. Joins by name on both sides so
#: it also answers safely (NULL) on a database without the spine table.
_PG_GRANTS_SPINE_FK = """
SELECT c.confdeltype
FROM pg_constraint c
JOIN pg_class t ON t.oid = c.conrelid
JOIN pg_namespace n ON n.oid = t.relnamespace
JOIN pg_class rt ON rt.oid = c.confrelid
JOIN pg_namespace rn ON rn.oid = rt.relnamespace
WHERE c.contype = 'f'
  AND n.nspname = 'public' AND t.relname = 'canonical_workshop_agent_grants'
  AND rn.nspname = 'public' AND rt.relname = 'canonical_workspaces'
"""


class TestPgGrantSchemaSelfProvisioning:
    """The in-code PG grants DDL never blocks wiring where the spine is absent (#3244).

    ``canonical_workspaces`` is migration-owned on PostgreSQL (019), so a
    bare service container or a mid-cutover deployment has no spine for the
    grants foreign key to reference — the DDL those databases meet must
    provision the grants table without it, while staying byte-identical to
    migration 079 wherever the spine does exist, cascade foreign key
    included.
    """

    async def test_bare_pool_provisions_grants_without_the_spine_fk(self) -> None:
        asyncpg = pytest.importorskip("asyncpg")
        async with temp_postgres_database(
            _require_pg_server(), name_hint="maistro_grants_bare"
        ) as bare_dsn:
            pool = await asyncpg.create_pool(bare_dsn)
            try:
                store = PgWorkshopAgentGrantStore(pool, workspace_store=InMemoryWorkspaceStore())
                await store.ensure_schema()
                async with pool.acquire() as conn:
                    assert (
                        await conn.fetchval(
                            "SELECT to_regclass('public.canonical_workshop_agent_grants')"
                        )
                        is not None
                    )
                    assert await conn.fetchval(_PG_GRANTS_SPINE_FK) is None
                wired = await wire_workshop_agent_grant_store(
                    None, pg_pool=pool, workspace_store=InMemoryWorkspaceStore()
                )
                assert isinstance(wired, PgWorkshopAgentGrantStore)
            finally:
                await pool.close()

    async def test_spine_present_attaches_the_cascade_fk_and_cascades(self) -> None:
        asyncpg = pytest.importorskip("asyncpg")
        async with temp_postgres_database(
            _require_pg_server(), name_hint="maistro_grants_spine"
        ) as bare_dsn:
            pool = await asyncpg.create_pool(bare_dsn)
            try:
                async with pool.acquire() as conn:
                    # The spine exactly as migration 019 shapes it.
                    await conn.execute(
                        """
                        CREATE TABLE canonical_workspaces (
                            workspace_id TEXT PRIMARY KEY,
                            name TEXT NOT NULL,
                            created_at TIMESTAMPTZ NOT NULL,
                            updated_at TIMESTAMPTZ NOT NULL,
                            payload JSONB NOT NULL
                        )
                        """
                    )
                store = PgWorkshopAgentGrantStore(pool, workspace_store=InMemoryWorkspaceStore())
                await store.ensure_schema()
                async with pool.acquire() as conn:
                    # b'c' is pg_constraint's confdeltype for ON DELETE CASCADE
                    # (asyncpg maps the internal `char` type to bytes).
                    assert await conn.fetchval(_PG_GRANTS_SPINE_FK) == b"c"
                    workspace_id = f"ws-{uuid4().hex[:8]}"
                    grant_id = f"grant-{uuid4().hex[:8]}"
                    await conn.execute(
                        "INSERT INTO canonical_workspaces"
                        " (workspace_id, name, created_at, updated_at, payload)"
                        " VALUES ($1, $2, now(), now(), '{}'::jsonb)",
                        workspace_id,
                        "spine",
                    )
                    await conn.execute(
                        "INSERT INTO canonical_workshop_agent_grants"
                        " (grant_id, workspace_id, agent_principal_id, granted_by, scope,"
                        " granted_at, payload)"
                        " VALUES ($1, $2, $3, $4, 'workspace', now(), '{}'::jsonb)",
                        grant_id,
                        workspace_id,
                        "agent-1",
                        "owner-1",
                    )
                    await conn.execute(
                        "DELETE FROM canonical_workspaces WHERE workspace_id = $1",
                        workspace_id,
                    )
                    remaining = await conn.fetchval(
                        "SELECT count(*) FROM canonical_workshop_agent_grants WHERE grant_id = $1",
                        grant_id,
                    )
                    assert remaining == 0
            finally:
                await pool.close()

    async def test_table_created_before_the_spine_gains_the_cascade_fk(self) -> None:
        asyncpg = pytest.importorskip("asyncpg")
        async with temp_postgres_database(
            _require_pg_server(), name_hint="maistro_grants_late"
        ) as bare_dsn:
            pool = await asyncpg.create_pool(bare_dsn)
            try:
                store = PgWorkshopAgentGrantStore(pool, workspace_store=InMemoryWorkspaceStore())
                await store.ensure_schema()
                async with pool.acquire() as conn:
                    assert await conn.fetchval(_PG_GRANTS_SPINE_FK) is None
                    await conn.execute(
                        "CREATE TABLE canonical_workspaces (workspace_id TEXT PRIMARY KEY)"
                    )
                    await conn.execute("INSERT INTO canonical_workspaces VALUES ('ws-live')")
                    for grant_id, workspace_id in (("g-live", "ws-live"), ("g-gone", "ws-gone")):
                        await conn.execute(
                            "INSERT INTO canonical_workshop_agent_grants"
                            " (grant_id, workspace_id, agent_principal_id, granted_by, scope,"
                            " granted_at, payload)"
                            " VALUES ($1, $2, $1, 'owner-1', 'workspace', now(), '{}'::jsonb)",
                            grant_id,
                            workspace_id,
                        )
                await store.ensure_schema()
                await store.ensure_schema()
                async with pool.acquire() as conn:
                    assert await conn.fetchval(_PG_GRANTS_SPINE_FK) == b"c"
                    rows = await conn.fetch("SELECT grant_id FROM canonical_workshop_agent_grants")
                    assert [row["grant_id"] for row in rows] == ["g-live"]
                    await conn.execute("DELETE FROM canonical_workspaces")
                    assert (
                        await conn.fetchval("SELECT count(*) FROM canonical_workshop_agent_grants")
                        == 0
                    )
            finally:
                await pool.close()

    def test_no_spine_ddl_differs_only_by_the_spine_references_clause(self) -> None:
        """Divergence guard: the two constants can never drift apart."""
        removed = POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA.replace(
            "workspace_id TEXT NOT NULL"
            "\n        REFERENCES canonical_workspaces(workspace_id) ON DELETE CASCADE,",
            "workspace_id TEXT NOT NULL,",
        )
        assert removed == POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA_NO_SPINE


@pytest.mark.parametrize("dsn", ["host=localhost dbname=x", "postgresql:///x"])
async def test_temp_postgres_database_refuses_a_non_url_dsn(dsn: str) -> None:
    with pytest.raises(ValueError, match="URL-shaped DSN"):
        async with temp_postgres_database(dsn):
            pytest.fail("a non-URL DSN must be refused")
