"""Unit tests for PgDesignProjectStore."""

from __future__ import annotations

import inspect
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from maistro_design.stores import (
    PgDesignProjectStore,
    _coerce_design_output,
    _coerce_design_project,
)
from maistro_design.trust import TrustTier
from maistro_design.types import (
    ArtifactKind,
    ArtifactNode,
    DesignOutput,
    DesignProject,
    DesignProjectNotFoundError,
    DesignScopeError,
    DiscoveryResult,
    OutputFormat,
)


def make_mock_session_factory():
    """Create a callable that returns an async context manager for a mock session."""

    mock_session = AsyncMock()

    @asynccontextmanager
    async def factory():
        yield mock_session

    return factory, mock_session


@pytest.fixture
def sample_project():
    """Create a sample DesignProject for testing."""
    discovery = DiscoveryResult(
        skill_slug="login-flow",
        responses={"auth_methods": "Email/Password", "brand_tone": "Professional"},
        design_system_slug="default",
        trust_tier=TrustTier.T3,
    )
    output = DesignOutput(
        root=ArtifactNode(
            key="root",
            kind=ArtifactKind.FILE,
            format=OutputFormat.REACT_TSX,
            value="export default function LoginFlow() { ... }",
        ),
        trust_tier=TrustTier.T3,
        metadata={"generated_at": "2026-06-28T00:00:00Z"},
    )
    return DesignProject(
        id="test-project-1",
        name="Login Flow (Default)",
        skill_slug="login-flow",
        design_system_slug="default",
        org_id="org-123",
        team_id="team-456",
        trust_tier=TrustTier.T3,
        outputs=[output],
        discovery=discovery,
    )


def test_coerce_design_output():
    """Test that _coerce_design_output converts database row to DesignOutput."""

    class MockRow(dict):
        def __getitem__(self, key):
            return super().get(key)

    row = MockRow(
        format="react_tsx",
        content="export default function() {}",
        url=None,
        trust_tier="t3",
        metadata_json='{"custom": "value"}',
    )

    output = _coerce_design_output(row)

    assert output.format == OutputFormat.REACT_TSX
    assert output.content == "export default function() {}"
    assert output.trust_tier == TrustTier.T3
    assert output.metadata["custom"] == "value"


def test_coerce_design_output_empty_metadata():
    """Test _coerce_design_output with empty metadata."""

    class MockRow(dict):
        def __getitem__(self, key):
            return super().get(key)

    row = MockRow(
        format="html",
        content="<html></html>",
        url=None,
        trust_tier="t1",
        metadata_json=None,
    )

    output = _coerce_design_output(row)

    assert output.format == OutputFormat.HTML
    assert output.metadata == {}


def test_coerce_design_project():
    """Test that _coerce_design_project converts database row to DesignProject."""

    class MockRow(dict):
        def __getitem__(self, key):
            return super().get(key)

    discovery_data = {
        "skill_slug": "login-flow",
        "responses": {"auth": "email"},
        "design_system_slug": "default",
        "trust_tier": "t3",
        "created_at": "2026-06-28T12:00:00+00:00",
    }

    row = MockRow(
        id="proj-123",
        name="Test Project",
        skill_slug="login-flow",
        design_system_slug="default",
        org_id="org-456",
        team_id="team-789",
        trust_tier="t3",
        canvas_id=None,
        discovery_json=json.dumps(discovery_data),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )

    project = _coerce_design_project(row, outputs=[])

    assert project.id == "proj-123"
    assert project.name == "Test Project"
    assert project.org_id == "org-456"
    assert project.team_id == "team-789"
    assert project.discovery is not None
    assert project.discovery.skill_slug == "login-flow"


def test_pg_store_instantiation():
    """Test that PgDesignProjectStore can be instantiated."""
    mock_factory = AsyncMock()
    store = PgDesignProjectStore(session_factory=mock_factory)

    assert store is not None
    assert store.session_factory == mock_factory


@pytest.mark.asyncio
async def test_create_returns_project_with_id(sample_project):
    """Test that create() returns a project with an assigned ID."""
    mock_factory, _session = make_mock_session_factory()
    store = PgDesignProjectStore(session_factory=mock_factory)
    result = await store.create(sample_project)

    assert result.id is not None
    assert result.id != "test-project-1"  # Should have new UUID
    assert len(result.id) == 36  # UUID format
    assert result.name == "Login Flow (Default)"
    assert result.org_id == "org-123"
    assert result.team_id == "team-456"


@pytest.mark.asyncio
async def test_create_calls_execute_for_project_and_outputs(sample_project):
    """Test that create() calls session.execute for project and outputs."""
    mock_factory, session = make_mock_session_factory()
    store = PgDesignProjectStore(session_factory=mock_factory)
    await store.create(sample_project)

    assert session.execute.await_count == 1 + len(sample_project.outputs)
    project_call, output_call = session.execute.await_args_list
    assert "INSERT INTO design_projects" in str(project_call.args[0])
    assert project_call.args[1]["name"] == "Login Flow (Default)"
    assert project_call.args[1]["org_id"] == "org-123"
    assert "INSERT INTO design_outputs" in str(output_call.args[0])
    assert output_call.args[1]["content"] == "export default function LoginFlow() { ... }"
    assert output_call.args[1]["project_id"] != "test-project-1"
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_modifies_project(sample_project):
    """Test that update() persists the changed fields and commits."""
    mock_factory, session = make_mock_session_factory()
    store = PgDesignProjectStore(session_factory=mock_factory)
    sample_project.name = "Updated Name"
    # `update` refuses a statement that matched nothing, so the double has to
    # report a row (#326); AsyncMock's default `rowcount` is a Mock, not 0.
    session.execute.return_value.rowcount = 1
    result = await store.update(sample_project, org_id="org-123")

    execute_call = session.execute.await_args
    assert "UPDATE design_projects" in str(execute_call.args[0])
    assert execute_call.args[1]["id"] == "test-project-1"
    assert execute_call.args[1]["org_id"] == "org-123"
    assert execute_call.args[1]["name"] == "Updated Name"
    session.commit.assert_awaited_once()
    assert result is sample_project


@pytest.mark.asyncio
async def test_delete_project(sample_project):
    """Test that delete() issues the project delete and commits."""
    mock_factory, session = make_mock_session_factory()
    store = PgDesignProjectStore(session_factory=mock_factory)

    await store.delete("proj-123", org_id="org-123")

    execute_call = session.execute.await_args
    assert "DELETE FROM design_projects" in str(execute_call.args[0])
    assert execute_call.args[1] == {"id": "proj-123", "org_id": "org-123"}
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_stores_mutation_contracts(sample_project: DesignProject) -> None:
    # L200/L276/L344 keyword-only org_id on get, update, delete
    for method in (
        PgDesignProjectStore.get,
        PgDesignProjectStore.update,
        PgDesignProjectStore.delete,
    ):
        assert inspect.signature(method).parameters["org_id"].kind is inspect.Parameter.KEYWORD_ONLY

    # L49/L62/L86-L88 _coerce_design_project & _coerce_design_output
    ts = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    row_with_ts = {
        "id": "p1",
        "name": "P",
        "skill_slug": "sk",
        "design_system_slug": "ds",
        "org_id": "org-m",
        "discovery_json": {"skill_slug": "sk", "created_at": ts.isoformat()},
    }
    row_no_ts = {
        **row_with_ts,
        "discovery_json": {"skill_slug": "sk"},
    }
    out_sample = _coerce_design_output(
        {
            "format": "html",
            "content": "<p/>",
            "run_id": "r1",
            "node_run_id": "nr1",
            "attempt_id": "a1",
        }
    )
    assert (out_sample.run_id, out_sample.node_run_id, out_sample.attempt_id) == (
        "r1",
        "nr1",
        "a1",
    )
    proj_ts = _coerce_design_project(row_with_ts, outputs=[out_sample])
    assert proj_ts.discovery is not None and proj_ts.discovery.created_at == ts
    assert proj_ts.outputs == [out_sample]
    proj_nots = _coerce_design_project(row_no_ts)
    assert proj_nots.discovery is not None and proj_nots.discovery.created_at != ts

    # L120/L157/L177/L186-L188 create() with discovery=None/set, metadata empty/set, format None/set, provenance empty/set
    mock_factory, session = make_mock_session_factory()
    store = PgDesignProjectStore(session_factory=mock_factory)
    out_with_prov = DesignOutput(
        root=ArtifactNode(
            key="root", kind=ArtifactKind.FILE, format=OutputFormat.HTML, value="<div/>"
        ),
        trust_tier=TrustTier.T3,
        metadata={"a": 1},
        run_id="run-1",
        node_run_id="nr-1",
        attempt_id="att-1",
    )
    out_empty = SimpleNamespace(
        format=None,
        content="plain",
        url=None,
        trust_tier=TrustTier.T3,
        metadata={},
        run_id="",
        node_run_id="",
        attempt_id="",
    )
    proj_full = DesignProject(
        id="id-1",
        name="Full",
        skill_slug="sk",
        design_system_slug="ds",
        org_id="org-m",
        outputs=[out_with_prov, out_empty],  # type: ignore[list-item]
        discovery=sample_project.discovery,
    )
    await store.create(proj_full)
    p_params = session.execute.await_args_list[0].args[1]
    o1_params = session.execute.await_args_list[1].args[1]
    o2_params = session.execute.await_args_list[2].args[1]
    assert p_params["discovery_json"] is not None
    assert o1_params["metadata_json"] == '{"a": 1}'
    assert o1_params["format"] == "html"
    assert (o1_params["run_id"], o1_params["node_run_id"], o1_params["attempt_id"]) == (
        "run-1",
        "nr-1",
        "att-1",
    )
    assert o2_params["metadata_json"] is None
    assert o2_params["format"] is None
    assert (o2_params["run_id"], o2_params["node_run_id"], o2_params["attempt_id"]) == (
        None,
        None,
        None,
    )

    session.execute.reset_mock()
    proj_nodisc = DesignProject(
        id="id-2", name="NoDisc", skill_slug="sk", design_system_slug="ds", org_id="org-m"
    )
    await store.create(proj_nodisc)
    assert session.execute.await_args.args[1]["discovery_json"] is None

    # L207/L215/L228/L240/L253/L265 get, list_by_skill, list_by_org
    with pytest.raises(DesignScopeError):
        await store.get("p1", org_id="")
    with pytest.raises(DesignScopeError):
        await store.list_by_skill("sk", "")
    with pytest.raises(DesignScopeError):
        await store.list_by_org("")

    res_none = MagicMock()
    res_none.fetchone.return_value = None
    session.execute.return_value = res_none
    assert await store.get("p1", org_id="org-m") is None

    res_proj = MagicMock()
    res_proj.fetchone.return_value = row_with_ts
    res_proj.fetchall.return_value = [row_with_ts]
    res_outs = MagicMock()
    res_outs.fetchall.return_value = [
        {
            "format": "html",
            "content": "<b/>",
            "run_id": "r1",
            "node_run_id": "n1",
            "attempt_id": "a1",
        }
    ]
    session.execute.side_effect = [res_proj, res_outs]
    got = await store.get("p1", org_id="org-m")
    assert got is not None and got.id == "p1" and len(got.outputs) == 1

    session.execute.side_effect = [res_proj, res_outs]
    by_sk = await store.list_by_skill("sk", "org-m")
    assert len(by_sk) == 1 and by_sk[0].id == "p1"

    session.execute.side_effect = [res_proj, res_outs]
    by_org = await store.list_by_org("org-m")
    assert len(by_org) == 1 and by_org[0].id == "p1"
    session.execute.side_effect = None

    # L296/L304/L335 update: scope mismatch (< and >), empty project.org_id, non-interned match,
    # discovery=None vs set, rowcount == 0 raises vs rowcount == -1 succeeds
    res_ok = MagicMock(rowcount=1)
    session.execute.return_value = res_ok

    p_empty_org = DesignProject(
        id="p1", name="N", skill_slug="sk", design_system_slug="ds", org_id="", discovery=None
    )
    await store.update(p_empty_org, org_id="org-m")
    assert session.execute.await_args.args[1]["discovery_json"] is None

    p_lo = DesignProject(
        id="p1", name="N", skill_slug="sk", design_system_slug="ds", org_id="org-a"
    )
    with pytest.raises(DesignScopeError):
        await store.update(p_lo, org_id="org-m")

    p_hi = DesignProject(
        id="p1", name="N", skill_slug="sk", design_system_slug="ds", org_id="org-z"
    )
    with pytest.raises(DesignScopeError):
        await store.update(p_hi, org_id="org-m")

    p_same = DesignProject(
        id="p1",
        name="N",
        skill_slug="sk",
        design_system_slug="ds",
        org_id="".join(["org", "-m"]),
        discovery=sample_project.discovery,
    )
    await store.update(p_same, org_id="".join(["org", "-m"]))
    assert session.execute.await_args.args[1]["discovery_json"] is not None

    session.execute.return_value = MagicMock(rowcount=0)
    with pytest.raises(DesignProjectNotFoundError):
        await store.update(p_same, org_id="org-m")

    session.execute.return_value = MagicMock(rowcount=-1)
    await store.update(p_same, org_id="org-m")
