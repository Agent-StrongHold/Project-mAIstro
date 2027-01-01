"""The Workshop Agent delegation grant API (#2882).

The routes are the operator's write path for delegation authority, so these
tests drive the real stores the Container pattern composes: an owner grants
through ``POST``, a member reads through ``GET``, a second delegation answers
409, and a revocation answers the one
uniform 404 an absent grant gets — no existence oracle. The full round trip
then proves the composition the production seam uses: a grant made over HTTP
admits a canonical Run **as the agent** through ``RunStoreBoundary.create_run``
(not as the human who granted). Configured server-held custody mints the
signed capability chain (ADR-121426-c8e1 s2, #3373), records the immutable
grant provenance and the admitted audit envelope, and a revocation made over
HTTP refuses both further admission and resumption of the already-admitted
Run. Without that custody, a live grant still refuses.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maistro.events.envelope import InMemoryEventStore
from maistro.graph import Graph, Node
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
    workspace_agent_principal_id,
)
from maistro.workspaces.agent_delegation.custody import wire_delegation_custody
from maistro.workspaces.agent_delegation.identity import AgentId
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal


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
    custody = await wire_delegation_custody(
        None,
        grant_store=grants,
        workspace_store=workspaces,
        event_store=events,
        deployment_key=Fernet.generate_key(),
    )
    app = FastAPI()
    app.state.container = SimpleNamespace(
        workshop_agent_grant_store=grants, delegation_custody=custody
    )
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


def _grant(client: TestClient, workspace_id: str) -> dict:
    response = client.post(f"/workspaces/{workspace_id}/workshop-agent-grants")
    assert response.status_code == 201, response.text
    return response.json()


async def test_owner_grants_member_lists_duplicate_conflicts(
    api,
) -> None:
    app, client, workspaces, _, grants, _events = api
    _as_user(app, "alice")
    workspace_id = _workspace(client)
    agent = (await grants.agents.ensure_persistent("alice", workspace_id)).agent_id
    await workspaces.set_membership(workspace_id, user_id="bob", role=WorkspaceRole.MEMBER)

    grant = _grant(client, workspace_id)
    assert grant["workspace_id"] == workspace_id
    assert grant["agent_principal_id"] == agent
    assert grant["granted_by"] == "alice"
    assert grant["scope"] == "workspace"
    assert grant["revoked_at"] is None
    # The store the route wrote is the one the container handed the route.
    assert (await grants.get_active(workspace_id, agent)) is not None

    # One active grant per agent: a second delegation conflicts.
    again = client.post(f"/workspaces/{workspace_id}/workshop-agent-grants")
    assert again.status_code == 409, again.text

    # A member (VIEW) reads the Workspace's grants, revoked included.
    _as_user(app, "bob")
    listed = client.get(f"/workspaces/{workspace_id}/workshop-agent-grants")
    assert listed.status_code == 200, listed.text
    assert [g["agent_principal_id"] for g in listed.json()] == [agent]


async def test_only_administer_may_grant_or_revoke_and_outsiders_get_uniform_404(api) -> None:
    app, client, workspaces, _, _, _ = api
    _as_user(app, "alice")
    workspace_id = _workspace(client)
    await workspaces.set_membership(workspace_id, user_id="bob", role=WorkspaceRole.MEMBER)

    # A plain member holds VIEW, not ADMINISTER: steering is 403, reads pass.
    _as_user(app, "bob")
    denied = client.post(f"/workspaces/{workspace_id}/workshop-agent-grants")
    assert denied.status_code == 403, denied.text
    denied_revoke = client.delete(
        f"/workspaces/{workspace_id}/workshop-agent-grants/{workspace_agent_principal_id(workspace_id)}"
    )
    assert denied_revoke.status_code == 403, denied_revoke.text
    assert client.get(f"/workspaces/{workspace_id}/workshop-agent-grants").status_code == 200

    # An outsider gets the same 404 an unknown Workspace gets, on every
    # method, so the routes are no Workspace-existence oracle.
    _as_user(app, "mallory")
    for method, path in (
        ("post", f"/workspaces/{workspace_id}/workshop-agent-grants"),
        ("get", f"/workspaces/{workspace_id}/workshop-agent-grants"),
        (
            "delete",
            f"/workspaces/{workspace_id}/workshop-agent-grants/{workspace_agent_principal_id(workspace_id)}",
        ),
    ):
        call = getattr(client, method)
        response = call(path)
        assert response.status_code == 404, response.text


async def test_revoke_answers_one_uniform_404_for_absent_and_revoked(api) -> None:
    app, client, _, _, _, _ = api
    _as_user(app, "alice")
    workspace_id = _workspace(client)
    agent = _grant(client, workspace_id)["agent_principal_id"]

    revoked = client.delete(f"/workspaces/{workspace_id}/workshop-agent-grants/{agent}")
    assert revoked.status_code == 204, revoked.text

    # A revoked grant and a never-granted agent answer identically: the
    # refusal cannot disclose that a grant ever existed.
    twice = client.delete(f"/workspaces/{workspace_id}/workshop-agent-grants/{agent}")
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
    agent = (await grants.agents.ensure_persistent("alice", workspace_id)).agent_id
    root = await projects.root_for_workspace(workspace_id)
    custody = app.state.container.delegation_custody
    await custody.ensure_user_key("alice")
    await custody.reload_trusted_roots("alice")

    grant = _grant(client, workspace_id)
    # The production seam main.py composes: the boundary over the exact
    # stores the fixture wired, handed the container's grant store and the
    # server-held custody that is also the trusted user-root resolver.
    runs = InMemoryRunStore(project_store=projects, workspace_store=workspaces)
    boundary = RunStoreBoundary(
        runs,
        workspaces,
        projects,
        grant_store=grants,
        trusted_user_roots=custody,
        delegation_custody=custody,
    )

    # Without custody, a live grant and no proof still fail closed.
    with pytest.raises(AgentAuthorityRefused):
        await RunStoreBoundary(
            runs,
            workspaces,
            projects,
            grant_store=grants,
            trusted_user_roots=custody,
        ).create_run(
            _graph(workspace_id, root.project_id),
            delegated_agent_principal_id=agent,
            user_requested=True,
        )

    graph = _graph(workspace_id, root.project_id)
    run = await boundary.create_run(
        graph,
        delegated_agent_principal_id=agent,
        user_requested=True,
    )
    # The Run's actor is the agent, not the human who granted it.
    assert run.actor_principal_id == agent
    assert run.initiating_principal_id == "alice"
    assert run.provenance[GRANT_PROVENANCE_KEY] == grant["grant_id"]
    # The delegation chain is recorded as public identity only — never a
    # signature or private key.
    chain = run.provenance["workshop_agent_chain"]
    assert len(chain) == 1
    assert chain[0]["agent_principal_id"] == agent
    assert "signature" not in chain[0]
    # The admitted audit envelope landed on the event store the wiring owns.
    stream = await events.list_stream(f"workspace:{workspace_id}")
    by_type = [ev.type for ev in stream]
    assert by_type.count(GRANT_EVENT_TYPE) == 1
    assert by_type.count(ADMITTED_EVENT_TYPE) == 1
    admitted = next(ev for ev in stream if ev.type == ADMITTED_EVENT_TYPE)
    assert admitted.run_id == run.run_id
    assert admitted.actor_id == agent
    assert admitted.causation_id == grant["grant_id"]

    revoked = client.delete(f"/workspaces/{workspace_id}/workshop-agent-grants/{agent}")
    assert revoked.status_code == 204, revoked.text

    # Admission under the revoked grant is refused, exactly as an unknown
    # principal: no second Run exists.
    with pytest.raises(AgentAuthorityRefused):
        await boundary.create_run(
            graph,
            delegated_agent_principal_id=agent,
            user_requested=True,
        )
    # Resumption of the already-admitted Run is refused too — with or
    # without a valid fresh chain, because the grant is gone; the Run itself
    # stays readable with its recorded actor intact.
    with pytest.raises(AgentAuthorityRefused):
        await boundary.require_run_resumption(run.run_id)
    readable = await boundary.require_run(run.run_id, principal_id="alice")
    assert readable.actor_principal_id == agent


async def test_missing_authority_fail_closed_without_a_grant_store(api) -> None:
    app, client, workspaces, projects, _, _ = api
    _as_user(app, "alice")
    workspace_id = _workspace(client)
    agent = workspace_agent_principal_id(workspace_id)
    root = await projects.root_for_workspace(workspace_id)
    _grant(client, workspace_id)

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
            delegated_agent_principal_id=agent,
            user_requested=True,
        )


async def test_no_store_on_the_container_answers_503(api) -> None:
    app, client, _, _, _, _ = api
    _as_user(app, "alice")
    app.state.container = SimpleNamespace()  # no workshop_agent_grant_store
    response = client.post("/workspaces/ws-without-store/workshop-agent-grants")
    assert response.status_code == 503, response.text


@pytest.mark.ac("ADR-121426-c8e1/AC-6")
async def test_caller_cannot_choose_another_workspaces_agent(api) -> None:
    app, client, _, _, grants, _ = api
    _as_user(app, "alice")
    victim = _workspace(client, "Victim")
    _as_user(app, "mallory")
    own = _workspace(client, "Mallory")
    response = client.post(
        f"/workspaces/{own}/workshop-agent-grants",
        json={"agent_principal_id": workspace_agent_principal_id(victim)},
    )
    assert response.status_code == 422, response.text
    issued = AgentId.parse(_grant(client, own)["agent_principal_id"])
    assert (issued.user_id, issued.workspace_id, issued.kind) == (
        "mallory",
        own,
        "persistent",
    )
    assert await grants.list(victim, principal_id="alice") == []
    assert all(a.user_id == "mallory" for a in await grants.agents.list("mallory"))
    assert await grants.agents.list("alice") == []
    _as_user(app, "alice")
    assert _grant(client, victim)["granted_by"] == "alice"


async def test_store_validation_refusal_answers_400(api) -> None:
    app, client, _, _, grants, _ = api
    _as_user(app, "alice")
    workspace_id = _workspace(client)

    async def refuse(**_: Any) -> None:
        raise ValueError("refused by the grant model")

    grants.grant = refuse
    response = client.post(f"/workspaces/{workspace_id}/workshop-agent-grants")
    assert response.status_code == 400, response.text
