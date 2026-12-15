"""The Workshop Agent delegation grant API (#2882).

The routes are the operator's write path for delegation authority, so these
tests drive the real stores the Container pattern composes: an owner grants
through ``POST``, a member reads through ``GET``, a second delegation answers
409, the task-service principal answers 400, and a revocation answers the one
uniform 404 an absent grant gets — no existence oracle. The full round trip
then proves the composition the production seam uses: a grant made over HTTP
admits a canonical Run **as the agent** through ``RunStoreBoundary.create_run``
(not as the human who granted) — presenting the agent's authenticated signed
capability chain (ADR-121426-c8e1 s2, minted from canonical custody: the
owner's root key on the conductor seed path, the agent's own key) — records
the immutable grant provenance and the admitted audit envelope, and a
revocation made over HTTP refuses both further admission and resumption of
the already-admitted Run. A live grant without the chain refuses too.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from maistro.events.envelope import InMemoryEventStore
from maistro.graph import Graph, Node
from maistro.identity import ConductorSeed
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.store import InMemoryRunStore
from maistro.runs.store_boundary import RunStoreBoundary
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro.workspaces.agent_delegation import (
    ADMITTED_EVENT_TYPE,
    GRANT_EVENT_TYPE,
    GRANT_PROVENANCE_KEY,
    AgentAuthorityRefused,
    InMemoryWorkshopAgentGrantStore,
)
from maistro.workspaces.agent_delegation.capability import (
    ACTION_RESUME_RUN,
    CAP_RUN,
    CapabilityProof,
    InMemoryTrustedUserRoots,
    build_capability_possession,
    issue_capability_link,
)
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal


class _Custody:
    """Canonical test custody for the signed chain (ADR-121426-c8e1 s2).

    The owner's root is an Ed25519 key on the conductor seed identity path
    (``m/44'/9000'/0'``, ADR-021/ADR-028), registered in the injected trusted
    resolver; the agent holds its own key. No ad hoc trust anchors.
    """

    def __init__(self) -> None:
        self._seed = ConductorSeed.generate()
        self._path = "m/44'/9000'/0'"
        self._agent_key = SigningKey.generate()
        self.roots = InMemoryTrustedUserRoots()

    def register_user(self, principal_id: str) -> None:
        self.roots.register(principal_id, [self._seed.public_key(self._path).hex()])

    def _agent_signer(self):
        def signer(message: bytes) -> bytes:
            return bytes(self._agent_key.sign(message).signature)

        return signer

    def proof(
        self,
        owner: str,
        agent_principal_id: str,
        workspace_id: str,
        project_id: str,
        *,
        action: str = "admit-run",
        run_id: str | None = None,
    ) -> CapabilityProof:
        chain = (
            issue_capability_link(
                lambda message: self._seed.sign(self._path, message),
                iss=self._seed.public_key(self._path).hex(),
                sub=bytes(self._agent_key.verify_key).hex(),
                cap={CAP_RUN},
                workspace_id=workspace_id,
                agent_principal_id=agent_principal_id,
                exp=int(time.time()) + 3600,
            ),
        )
        possession, issued_at = build_capability_possession(
            self._agent_signer(),
            action=action,
            workspace_id=workspace_id,
            project_id=project_id,
            agent_principal_id=agent_principal_id,
            run_id=run_id,
        )
        return CapabilityProof(
            chain=chain,
            possession=possession,
            possession_issued_at=issued_at,
        )


def _principal(user_id: str) -> Principal:
    return Principal(
        user_id=user_id,
        roles=frozenset({"user"}),
    )


def _as_user(app: FastAPI, user_id: str) -> None:
    principal = _principal(user_id)
    app.dependency_overrides[verify_api_key] = lambda: principal


def _graph(workspace_id: str, project_id: str) -> Graph:
    return Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="delegated-work",
        nodes=[Node(node_id="step-1", node_type="agent")],
    )


@pytest.fixture
async def api() -> AsyncIterator[
    tuple[FastAPI, TestClient, InMemoryWorkspaceStore, InMemoryProjectScopeStore, Any, Any]
]:
    projects = InMemoryProjectScopeStore()
    workspaces = InMemoryWorkspaceStore(project_store=projects)
    events = InMemoryEventStore()
    grants = InMemoryWorkshopAgentGrantStore(workspace_store=workspaces, event_store=events)
    app = FastAPI()
    app.state.container = SimpleNamespace(workshop_agent_grant_store=grants)
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(workspaces)
    client = TestClient(app)
    try:
        yield app, client, workspaces, projects, grants, events
    finally:
        client.close()
        app.dependency_overrides.clear()
        workspace_api.configure_workspace_store(None)


def _workspace(client: TestClient, name: str = "Alpha") -> str:
    response = client.post("/workspaces", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["workspace_id"]


def _grant(client: TestClient, workspace_id: str, agent: str) -> dict:
    response = client.post(
        f"/workspaces/{workspace_id}/workshop-agent-grants",
        json={"agent_principal_id": agent},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_owner_grants_member_lists_duplicate_conflicts_service_identity_refused(
    api,
) -> None:
    app, client, workspaces, _, grants, _events = api
    _as_user(app, "alice")
    workspace_id = _workspace(client)
    await workspaces.set_membership(workspace_id, user_id="bob", role=WorkspaceRole.MEMBER)

    grant = _grant(client, workspace_id, "agent-1")
    assert grant["workspace_id"] == workspace_id
    assert grant["agent_principal_id"] == "agent-1"
    assert grant["granted_by"] == "alice"
    assert grant["scope"] == "workspace"
    assert grant["revoked_at"] is None
    # The store the route wrote is the one the container handed the route.
    assert (await grants.get_active(workspace_id, "agent-1")) is not None

    # One active grant per agent: a second delegation conflicts.
    again = client.post(
        f"/workspaces/{workspace_id}/workshop-agent-grants",
        json={"agent_principal_id": "agent-1"},
    )
    assert again.status_code == 409, again.text

    # The task-service principal is a service identity, not a Workshop Agent.
    service = client.post(
        f"/workspaces/{workspace_id}/workshop-agent-grants",
        json={"agent_principal_id": "conductor"},
    )
    assert service.status_code == 400, service.text
    assert "task-service principal" in service.json()["detail"]

    # A member (VIEW) reads the Workspace's grants, revoked included.
    _as_user(app, "bob")
    listed = client.get(f"/workspaces/{workspace_id}/workshop-agent-grants")
    assert listed.status_code == 200, listed.text
    assert [g["agent_principal_id"] for g in listed.json()] == ["agent-1"]


async def test_only_administer_may_grant_or_revoke_and_outsiders_get_uniform_404(api) -> None:
    app, client, workspaces, _, _, _ = api
    _as_user(app, "alice")
    workspace_id = _workspace(client)
    await workspaces.set_membership(workspace_id, user_id="bob", role=WorkspaceRole.MEMBER)

    # A plain member holds VIEW, not ADMINISTER: steering is 403, reads pass.
    _as_user(app, "bob")
    denied = client.post(
        f"/workspaces/{workspace_id}/workshop-agent-grants",
        json={"agent_principal_id": "agent-1"},
    )
    assert denied.status_code == 403, denied.text
    denied_revoke = client.delete(f"/workspaces/{workspace_id}/workshop-agent-grants/agent-1")
    assert denied_revoke.status_code == 403, denied_revoke.text
    assert client.get(f"/workspaces/{workspace_id}/workshop-agent-grants").status_code == 200

    # An outsider gets the same 404 an unknown Workspace gets, on every
    # method, so the routes are no Workspace-existence oracle.
    _as_user(app, "mallory")
    for method, path in (
        ("post", f"/workspaces/{workspace_id}/workshop-agent-grants"),
        ("get", f"/workspaces/{workspace_id}/workshop-agent-grants"),
        ("delete", f"/workspaces/{workspace_id}/workshop-agent-grants/agent-1"),
    ):
        call = getattr(client, method)
        response = (
            call(path, json={"agent_principal_id": "agent-1"}) if method == "post" else call(path)
        )
        assert response.status_code == 404, response.text


async def test_revoke_answers_one_uniform_404_for_absent_and_revoked(api) -> None:
    app, client, _, _, _, _ = api
    _as_user(app, "alice")
    workspace_id = _workspace(client)
    _grant(client, workspace_id, "agent-1")

    revoked = client.delete(f"/workspaces/{workspace_id}/workshop-agent-grants/agent-1")
    assert revoked.status_code == 204, revoked.text

    # A revoked grant and a never-granted agent answer identically: the
    # refusal cannot disclose that a grant ever existed.
    twice = client.delete(f"/workspaces/{workspace_id}/workshop-agent-grants/agent-1")
    never = client.delete(f"/workspaces/{workspace_id}/workshop-agent-grants/agent-9")
    assert twice.status_code == 404, twice.text
    assert never.status_code == 404, never.text
    assert twice.json() == never.json()


async def test_grant_then_delegated_admission_as_agent_then_revoke_denies_everything(
    api,
) -> None:
    app, client, workspaces, projects, grants, events = api
    _as_user(app, "alice")
    workspace_id = _workspace(client)
    root = await projects.root_for_workspace(workspace_id)
    custody = _Custody()
    custody.register_user("alice")

    grant = _grant(client, workspace_id, "agent-1")
    # The production seam main.py composes: the boundary over the exact
    # stores the fixture wired, handed the container's grant store and a
    # trusted user-root resolver (in production today: none, which is the
    # fail-closed custody gap documented in main.py).
    boundary = RunStoreBoundary(
        InMemoryRunStore(project_store=projects, workspace_store=workspaces),
        workspaces,
        projects,
        grant_store=grants,
        trusted_user_roots=custody.roots,
    )

    # A live grant without the authenticated signed chain fails closed: no
    # delegated admission on durable authority alone (ADR-121426-c8e1 s1-2).
    with pytest.raises(AgentAuthorityRefused):
        await boundary.create_run(
            _graph(workspace_id, root.project_id),
            delegated_agent_principal_id="agent-1",
        )

    run = await boundary.create_run(
        _graph(workspace_id, root.project_id),
        delegated_agent_principal_id="agent-1",
        capability_proof=custody.proof("alice", "agent-1", workspace_id, root.project_id),
    )
    # The Run's actor is the agent, not the human who granted it.
    assert run.actor_principal_id == "agent-1"
    assert run.initiating_principal_id == "alice"
    assert run.provenance[GRANT_PROVENANCE_KEY] == grant["grant_id"]
    # The delegation chain is recorded as public identity only — never a
    # signature or private key.
    chain = run.provenance["workshop_agent_chain"]
    assert len(chain) == 1
    assert chain[0]["agent_principal_id"] == "agent-1"
    assert "signature" not in chain[0]
    # The admitted audit envelope landed on the event store the wiring owns.
    stream = await events.list_stream(f"workspace:{workspace_id}")
    by_type = [ev.type for ev in stream]
    assert by_type.count(GRANT_EVENT_TYPE) == 1
    assert by_type.count(ADMITTED_EVENT_TYPE) == 1
    admitted = next(ev for ev in stream if ev.type == ADMITTED_EVENT_TYPE)
    assert admitted.run_id == run.run_id
    assert admitted.actor_id == "agent-1"
    assert admitted.causation_id == grant["grant_id"]

    revoked = client.delete(f"/workspaces/{workspace_id}/workshop-agent-grants/agent-1")
    assert revoked.status_code == 204, revoked.text

    # Admission under the revoked grant is refused, exactly as an unknown
    # principal: no second Run exists.
    with pytest.raises(AgentAuthorityRefused):
        await boundary.create_run(
            _graph(workspace_id, root.project_id),
            delegated_agent_principal_id="agent-1",
            capability_proof=custody.proof("alice", "agent-1", workspace_id, root.project_id),
        )
    # Resumption of the already-admitted Run is refused too — with or
    # without a valid fresh chain, because the grant is gone; the Run itself
    # stays readable with its recorded actor intact.
    with pytest.raises(AgentAuthorityRefused):
        await boundary.require_run_resumption(run.run_id)
    with pytest.raises(AgentAuthorityRefused):
        await boundary.require_run_resumption(
            run.run_id,
            capability_proof=custody.proof(
                "alice",
                "agent-1",
                workspace_id,
                root.project_id,
                action=ACTION_RESUME_RUN,
                run_id=run.run_id,
            ),
        )
    readable = await boundary.require_run(run.run_id, principal_id="alice")
    assert readable.actor_principal_id == "agent-1"


async def test_missing_authority_fail_closed_without_a_grant_store(api) -> None:
    app, client, workspaces, projects, _, _ = api
    _as_user(app, "alice")
    workspace_id = _workspace(client)
    root = await projects.root_for_workspace(workspace_id)
    _grant(client, workspace_id, "agent-1")

    # A hand-built boundary without a grant store (the state before this
    # composition, or a deployment that wired none) refuses delegated
    # admission rather than admitting by bare agent id.
    boundary = RunStoreBoundary(
        InMemoryRunStore(project_store=projects, workspace_store=workspaces),
        workspaces,
        projects,
    )
    with pytest.raises(AgentAuthorityRefused):
        await boundary.create_run(
            _graph(workspace_id, root.project_id),
            delegated_agent_principal_id="agent-1",
        )


async def test_no_store_on_the_container_answers_503(api) -> None:
    app, client, _, _, _, _ = api
    _as_user(app, "alice")
    app.state.container = SimpleNamespace()  # no workshop_agent_grant_store
    response = client.post(
        "/workspaces/ws-without-store/workshop-agent-grants",
        json={"agent_principal_id": "agent-1"},
    )
    assert response.status_code == 503, response.text
