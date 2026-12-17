"""Admission identity: authenticated vs acting principal binding (#1152).

Reads are covered by the Workspace-membership seam (tests/runs/
test_store_boundary.py and the cross-backend conformance suite in
tests/workspaces/test_store_boundary_scope_conformance.py). This module pins
the admission half: accounting attribution derives from the authenticated or
delegated acting principal resolved at admission, and a delegated execution
records its initiating and acting identities explicitly.
"""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError

import pytest

from maistro.graph import Graph, Node
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.access import RunAuthorization, admission_identity_fields
from maistro.runs.store import InMemoryRunStore
from maistro.security.sentinel.authz_types import Principal
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID


async def _project(projects: InMemoryProjectScopeStore, workspace_id: str, name: str):
    try:
        root = await projects.root_for_workspace(workspace_id)
    except KeyError:
        root = await projects.create_root(workspace_id)
    return await projects.create(
        workspace_id=workspace_id,
        parent_project_id=root.project_id,
        name=name,
    )


def _graph(workspace_id: str, project_id: str) -> Graph:
    return Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="inspection",
        nodes=[Node(node_id="node", node_type="agent")],
    )


@pytest.mark.asyncio
async def test_admission_binds_accounting_to_authenticated_and_acting_principals() -> None:
    projects = InMemoryProjectScopeStore()
    project = await _project(projects, "workspace-a", "first")
    store = InMemoryRunStore(project_store=projects)
    authorization = RunAuthorization(
        workspace_id=project.workspace_id,
        project_id=project.project_id,
        authenticated_principal=Principal(id="operator", kind="human"),
        acting_principal=Principal(id="agent", kind="agent", owner="operator"),
    )

    run = await store.create_run(
        _graph(project.workspace_id, project.project_id),
        authorization=authorization,
        actor_principal_id="agent",
        provenance={"user_id": "forged-metadata"},
    )

    assert run.initiating_principal_id == "operator"
    assert run.acting_principal_id == "agent"
    assert run.actor_principal_id == "agent"
    assert run.accounting_principal_id == "agent"
    # Provenance is a record, never an identity source: the forged metadata
    # stays readable as provenance but cannot become the accounting identity.
    assert run.provenance["user_id"] == "forged-metadata"
    with pytest.raises(ValueError, match="does not match"):
        await store.create_run(
            _graph(project.workspace_id, project.project_id),
            authorization=authorization,
            actor_principal_id="forged",
        )


@pytest.mark.asyncio
async def test_delegation_requires_owned_acting_principal() -> None:
    projects = InMemoryProjectScopeStore()
    project = await _project(projects, "workspace-a", "first")
    store = InMemoryRunStore(project_store=projects)

    with pytest.raises(ValueError, match="authenticated or owned"):
        await store.create_run(
            _graph(project.workspace_id, project.project_id),
            authorization=RunAuthorization(
                workspace_id=project.workspace_id,
                project_id=project.project_id,
                authenticated_principal=Principal(id="operator", kind="human"),
                acting_principal=Principal(id="other", kind="human"),
            ),
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )


@pytest.mark.asyncio
async def test_delegated_authorization_must_match_the_graph_scope() -> None:
    """A delegation minted in one Workspace cannot admit work in another."""
    projects = InMemoryProjectScopeStore()
    first = await _project(projects, "workspace-a", "first")
    second = await _project(projects, "workspace-b", "second")
    store = InMemoryRunStore(project_store=projects)

    with pytest.raises(ValueError, match="scope must match"):
        await store.create_run(
            _graph(second.workspace_id, second.project_id),
            authorization=RunAuthorization(
                workspace_id=first.workspace_id,
                project_id=first.project_id,
                authenticated_principal=Principal(id="operator", kind="human"),
            ),
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )


@pytest.mark.asyncio
async def test_two_workspaces_delegate_without_cross_visibility() -> None:
    """Two principals in two Workspaces: each delegation stays in its scope."""
    projects = InMemoryProjectScopeStore()
    alpha = await _project(projects, "workspace-alpha", "alpha-work")
    beta = await _project(projects, "workspace-beta", "beta-work")
    store = InMemoryRunStore(project_store=projects)

    run_alpha = await store.create_run(
        _graph(alpha.workspace_id, alpha.project_id),
        authorization=RunAuthorization(
            workspace_id=alpha.workspace_id,
            project_id=alpha.project_id,
            authenticated_principal=Principal(id="op-alpha", kind="human"),
            acting_principal=Principal(id="agent-alpha", kind="agent", owner="op-alpha"),
        ),
    )
    run_beta = await store.create_run(
        _graph(beta.workspace_id, beta.project_id),
        authorization=RunAuthorization(
            workspace_id=beta.workspace_id,
            project_id=beta.project_id,
            authenticated_principal=Principal(id="op-beta", kind="human"),
            acting_principal=Principal(id="agent-beta", kind="agent", owner="op-beta"),
        ),
    )

    assert run_alpha.initiating_principal_id == "op-alpha"
    assert run_alpha.acting_principal_id == "agent-alpha"
    assert run_alpha.accounting_principal_id == "agent-alpha"
    assert run_beta.initiating_principal_id == "op-beta"
    assert run_beta.acting_principal_id == "agent-beta"
    # No Workspace's admission can project the other's identities.
    assert run_alpha.acting_principal_id != run_beta.acting_principal_id
    assert run_alpha.initiating_principal_id != run_beta.initiating_principal_id


def test_run_authorization_and_admission_identity_boundary_invariants() -> None:
    # Dataclass frozen=True & slots=True
    op_id = "".join(["mmm", "_op"])
    agent_id = "".join(["mmm", "_agent"])
    auth = RunAuthorization(
        workspace_id="ws-m",
        project_id="proj-m",
        authenticated_principal=Principal(id=op_id, kind="human"),
        acting_principal=Principal(
            id=agent_id,
            kind="".join(["ag", "ent"]),
            owner="".join(["mmm", "_op"]),
        ),
    )
    assert not hasattr(auth, "__dict__")
    with pytest.raises(FrozenInstanceError):
        auth.workspace_id = "other"  # type: ignore[misc]

    # Keyword-only boundary on admission_identity_fields
    params = inspect.signature(admission_identity_fields).parameters
    assert params["authorization"].kind is inspect.Parameter.KEYWORD_ONLY

    # Blank workspace OR blank project rejected independently
    with pytest.raises(ValueError, match="non-empty scope"):
        RunAuthorization(
            workspace_id="   ",
            project_id="proj-m",
            authenticated_principal=Principal(id=op_id, kind="human"),
        )
    with pytest.raises(ValueError, match="non-empty scope"):
        RunAuthorization(
            workspace_id="ws-m",
            project_id="   ",
            authenticated_principal=Principal(id=op_id, kind="human"),
        )

    # Non-interned equal acting.id == authenticated.id succeeds even for non-agent
    same_id_auth = RunAuthorization(
        workspace_id="ws-m",
        project_id="proj-m",
        authenticated_principal=Principal(id=op_id, kind="human"),
        acting_principal=Principal(id="".join(["mmm", "_op"]), kind="human"),
    )
    assert same_id_auth.acting_principal_id == op_id

    # acting.id < authenticated.id with non-agent rejected (kills != -> >)
    with pytest.raises(ValueError, match="authenticated or owned"):
        RunAuthorization(
            workspace_id="ws-m",
            project_id="proj-m",
            authenticated_principal=Principal(id=op_id, kind="human"),
            acting_principal=Principal(id="aaa_other", kind="human"),
        )

    # acting.kind != "agent" both > and < "agent" rejected even when owner matches
    for bad_kind in ("human", "aaa"):
        with pytest.raises(ValueError, match="authenticated or owned"):
            RunAuthorization(
                workspace_id="ws-m",
                project_id="proj-m",
                authenticated_principal=Principal(id=op_id, kind="human"),
                acting_principal=Principal(id="other-id", kind=bad_kind, owner=op_id),
            )

    # acting.owner != authenticated.id both < and > rejected even when kind == "agent"
    for bad_owner in ("aaa_owner", "zzz_owner"):
        with pytest.raises(ValueError, match="authenticated or owned"):
            RunAuthorization(
                workspace_id="ws-m",
                project_id="proj-m",
                authenticated_principal=Principal(id=op_id, kind="human"),
                acting_principal=Principal(id="other-agent", kind="agent", owner=bad_owner),
            )

    # Matching non-interned workspace_id, project_id, and legacy_actor_principal_id succeed
    matching_graph = _graph("".join(["ws", "-m"]), "".join(["proj", "-m"]))
    fields = admission_identity_fields(
        matching_graph,
        authorization=auth,
        legacy_actor_principal_id="".join(["mmm", "_agent"]),
    )
    assert fields == {
        "actor_principal_id": agent_id,
        "initiating_principal_id": op_id,
        "acting_principal_id": agent_id,
    }

    # Single-field scope mismatches (< and >) on workspace_id and project_id
    for bad_ws in ("ws-a", "ws-z"):
        with pytest.raises(ValueError, match="scope must match"):
            admission_identity_fields(
                _graph(bad_ws, "proj-m"),
                authorization=auth,
                legacy_actor_principal_id=None,
            )
    for bad_proj in ("proj-a", "proj-z"):
        with pytest.raises(ValueError, match="scope must match"):
            admission_identity_fields(
                _graph("ws-m", bad_proj),
                authorization=auth,
                legacy_actor_principal_id=None,
            )

    # legacy_actor_principal_id < acting_principal_id rejected (kills != -> >)
    with pytest.raises(ValueError, match="does not match"):
        admission_identity_fields(
            matching_graph,
            authorization=auth,
            legacy_actor_principal_id="aaa_forged",
        )
