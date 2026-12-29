"""Workspace self-improvement API authorization and behavior (ADR-122826-b452)."""

from __future__ import annotations

import ast
import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import binding_scope_policy, new_in_memory_effect_context
from maistro.capabilities.governed_invocation import InvocationApprovalRequired, InvocationDenied
from maistro.capabilities.invocation import (
    CapabilityUnavailable,
    EffectNotApplied,
    UnsafeEffectRetry,
)
from maistro.capabilities.model_chat import ModelChatEgress
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_GATEWAY_CREDENTIAL_PROVIDER,
    GatewayEndpoint,
)
from maistro.credentials.router import CredentialScopeError
from maistro.credentials.types import CredentialRecord
from maistro.graph import Graph, Node
from maistro.identity import Principal
from maistro.providers.registry import InMemoryProviderRegistry
from maistro.providers.router import CostAwareRouter
from maistro.providers.types import ModelMetadata
from maistro.runs.model import RunStatus
from maistro.runs.scoped_reads import ScopedRunReader
from maistro.runs.self_improvement import (
    EvaluationAttemptsExhausted,
    EvaluationRunNotFound,
    RunEvaluator,
)
from maistro.runs.store import InMemoryRunStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro.workspaces.self_improvement import SelfImprovementSettings
from maistro_server.api import self_improvement as self_improvement_api
from maistro_server.api import workspaces as workspace_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.route_table import iter_effective_routes
from maistro_server.main import app as server_app
from maistro_server.main import lifespan

pytestmark = pytest.mark.contract("behavioral")


@pytest.fixture
async def api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[SimpleNamespace]:
    workspaces = InMemoryWorkspaceStore()
    workspace = await workspaces.create(creator_user_id="owner", name="Alpha")
    workspace_id = workspace.workspace_id
    await workspaces.set_membership(workspace_id, user_id="member", role=WorkspaceRole.MEMBER)
    await workspaces.set_membership(
        workspace_id, user_id="contributor", role=WorkspaceRole.CONTRIBUTOR
    )
    other = await workspaces.create(creator_user_id="owner", name="Beta")
    project = await workspaces.project_store.root_for_workspace(workspace_id)
    runs = InMemoryRunStore(project_store=workspaces.project_store)
    effects = new_in_memory_effect_context(policy_evaluator=binding_scope_policy)
    await effects.bindings.put(
        Binding(
            binding_id="judge",
            workspace_id=workspace_id,
            project_id=project.project_id,
            capability="model.chat",
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        )
    )
    effects.credentials.add(
        workspace_id=workspace_id,
        project_id=project.project_id,
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key="key",
        ),
    )
    registry = InMemoryProviderRegistry(
        models=[
            ModelMetadata(
                name="judge-model",
                provider="test-gw",
                cost_per_1k_input=0.5,
                cost_per_1k_output=1.0,
                latency_p50_ms=50,
            )
        ]
    )
    egress = ModelChatEgress(
        effects,
        registry=registry,
        router=CostAwareRouter(registry),
        endpoint=GatewayEndpoint(base_url="http://gateway", api_key="key"),
    )
    evaluator = RunEvaluator(
        settings=SelfImprovementSettings(workspaces),
        runs=runs,
        effects=effects,
        egress=egress,
        evaluator_bindings=["judge"],
    )
    state = SimpleNamespace(calls=0, content=json.dumps({"score": 64, "rationale": "Usable"}))

    async def execute(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        state.calls += 1
        return {"choices": [{"message": {"content": state.content}}]}

    monkeypatch.setattr("maistro.capabilities.model_chat.execute_model_chat", execute)

    async def make_run(finish: bool = True) -> str:
        graph = Graph(
            workspace_id=workspace_id,
            project_id=project.project_id,
            name="g",
            nodes=[Node(node_id="n", node_type="agent")],
        )
        run = await runs.create_run(
            graph, actor_principal_id="owner", initial_status=RunStatus.QUEUED
        )
        if finish:
            await runs.transition_run(run.run_id, RunStatus.RUNNING)
            await runs.transition_run(run.run_id, RunStatus.COMPLETED, result={"ok": True})
        return run.run_id

    app = FastAPI()
    app.include_router(workspace_api.router)
    workspace_api.configure_workspace_store(workspaces)
    self_improvement_api.configure_self_improvement(
        evaluator, ScopedRunReader(runs, workspaces, workspaces.project_store)
    )
    client = TestClient(app)

    def as_user(user_id: str) -> TestClient:
        principal = Principal(user_id=user_id, roles=frozenset({"user"}))
        app.dependency_overrides[verify_api_key] = lambda: principal
        return client

    try:
        yield SimpleNamespace(
            as_user=as_user,
            base=f"/workspaces/{workspace_id}",
            other=f"/workspaces/{other.workspace_id}",
            run_id=await make_run(),
            make_run=make_run,
            evaluator=evaluator,
            state=state,
        )
    finally:
        client.close()
        app.dependency_overrides.clear()
        workspace_api.configure_workspace_store(None)
        self_improvement_api.configure_self_improvement(None)


def _enable(api: SimpleNamespace) -> None:
    response = api.as_user("owner").put(f"{api.base}/self-improvement", json={"enabled": True})
    assert response.status_code == 200, response.text


@pytest.mark.ac("ADR-122826-b452/AC-4")
async def test_members_read_the_flag_and_outsiders_cannot(api: SimpleNamespace) -> None:
    url = f"{api.base}/self-improvement"

    response = api.as_user("member").get(url)
    assert response.status_code == 200
    assert response.json()["enabled"] is False
    assert api.as_user("outsider").get(url).status_code == 404


@pytest.mark.ac("ADR-122826-b452/AC-4")
async def test_only_an_owner_sets_the_flag(api: SimpleNamespace) -> None:
    url = f"{api.base}/self-improvement"

    for user in ("member", "contributor"):
        assert api.as_user(user).put(url, json={"enabled": True}).status_code == 403
    assert api.as_user("outsider").put(url, json={"enabled": True}).status_code == 404
    assert api.as_user("owner").put(url, json={"enabled": "yes"}).status_code == 422
    assert api.as_user("member").get(url).json()["enabled"] is False

    body = api.as_user("owner").put(url, json={"enabled": True}).json()
    assert body["enabled"] is True and body["enabled_by"] == "owner" and body["enabled_at"]
    assert api.as_user("owner").put(url, json={"enabled": False}).json()["enabled"] is False


@pytest.mark.ac("ADR-122826-b452/AC-4")
async def test_workspace_patch_cannot_write_the_flag(api: SimpleNamespace) -> None:
    response = api.as_user("owner").patch(
        api.base,
        json={"metadata": {"self_improvement": {"enabled_by": "owner", "enabled_at": "x"}}},
    )
    assert response.status_code == 422


@pytest.mark.ac("ADR-122826-b452/AC-4")
async def test_contributor_triggers_and_member_reads_an_evaluation(api: SimpleNamespace) -> None:
    _enable(api)
    url = f"{api.base}/runs/{api.run_id}/evaluation"

    assert api.as_user("member").get(url).status_code == 404
    assert api.as_user("member").post(url).status_code == 403
    assert api.as_user("outsider").post(url).status_code == 404
    assert api.as_user("outsider").get(url).status_code == 404
    assert api.state.calls == 0

    created = api.as_user("contributor").post(url)
    assert created.status_code == 200, created.text
    assert created.json()["run_id"] == api.run_id and created.json()["score"] == 64
    assert api.as_user("owner").post(url).json() == created.json()
    assert api.as_user("member").get(url).json() == created.json()
    assert api.state.calls == 1


@pytest.mark.ac("ADR-122826-b452/AC-4")
async def test_runs_outside_the_workspace_are_not_found(api: SimpleNamespace) -> None:
    client = api.as_user("owner")
    client.put(f"{api.other}/self-improvement", json={"enabled": True})

    for url in (
        f"{api.other}/runs/{api.run_id}/evaluation",
        f"{api.base}/runs/missing/evaluation",
    ):
        assert client.post(url).status_code == 404
        assert client.get(url).status_code == 404
    assert api.state.calls == 0


@pytest.mark.ac("ADR-122826-b452/AC-4")
async def test_trigger_refusals_map_to_http_statuses(api: SimpleNamespace) -> None:
    client = api.as_user("owner")
    url = f"{api.base}/runs/{api.run_id}/evaluation"

    assert client.post(url).status_code == 409
    _enable(api)
    live = await api.make_run(finish=False)
    assert client.post(f"{api.base}/runs/{live}/evaluation").status_code == 409
    api.state.content = "not json"
    assert client.post(url).status_code == 502


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (EvaluationRunNotFound("gone"), 404),
        (EvaluationAttemptsExhausted("spent"), 409),
        (UnsafeEffectRetry("unknown"), 409),
        (InvocationDenied("no"), 403),
        (InvocationApprovalRequired("ask"), 403),
        (CapabilityUnavailable("none"), 503),
        (CredentialScopeError("none"), 503),
        (EffectNotApplied("failed"), 502),
    ],
)
@pytest.mark.ac("ADR-122826-b452/AC-4")
async def test_effect_failures_map_to_http_statuses(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, error: Exception, code: int
) -> None:
    async def fail(**_kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(api.evaluator, "evaluate", fail)
    response = api.as_user("owner").post(f"{api.base}/runs/{api.run_id}/evaluation")
    assert response.status_code == code


@pytest.mark.ac("ADR-122826-b452/AC-4")
async def test_run_vanishing_during_a_read_is_not_found(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def gone(**_kwargs: Any) -> None:
        raise EvaluationRunNotFound("gone")

    monkeypatch.setattr(api.evaluator, "get", gone)
    response = api.as_user("member").get(f"{api.base}/runs/{api.run_id}/evaluation")
    assert response.status_code == 404


@pytest.mark.ac("ADR-122826-b452/AC-4")
async def test_unconfigured_routes_are_unavailable(api: SimpleNamespace) -> None:
    self_improvement_api.configure_self_improvement(None)

    assert api.as_user("owner").get(f"{api.base}/self-improvement").status_code == 503
    with pytest.raises(HTTPException) as excinfo:
        self_improvement_api.get_run_reader()
    assert excinfo.value.status_code == 503


@pytest.mark.ac("ADR-122826-b452/AC-4")
def test_routes_are_mounted_under_the_workspace_prefix() -> None:
    paths = {getattr(route, "path", "") for route in iter_effective_routes(server_app.routes)}
    assert "/v1/workspaces/{workspace_id}/self-improvement" in paths
    assert "/v1/workspaces/{workspace_id}/runs/{run_id}/evaluation" in paths


@pytest.mark.ac("ADR-122826-b452/AC-4")
def test_all_covers_every_route_handler() -> None:
    source = Path(str(self_improvement_api.__file__)).read_text(encoding="utf-8")
    handlers = {
        node.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.AsyncFunctionDef)
        and any(
            isinstance(dec, ast.Call)
            and isinstance(dec.func, ast.Attribute)
            and isinstance(dec.func.value, ast.Name)
            and dec.func.value.id == "router"
            for dec in node.decorator_list
        )
    }
    assert len(handlers) == 4
    assert handlers <= set(self_improvement_api.__all__)


@pytest.mark.ac("ADR-122826-b452/AC-4")
async def test_lifespan_wires_the_evaluator_to_the_server_egress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maistro_server import main

    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    built: dict[str, Any] = {}
    original = main._build_container

    async def capture(*args: Any, **kwargs: Any) -> Any:
        container, egress = await original(*args, **kwargs)
        built["egress"] = egress
        return container, egress

    monkeypatch.setattr(main, "_build_container", capture)
    app = FastAPI()
    async with lifespan(app):
        evaluator = self_improvement_api.get_run_evaluator()
        assert evaluator is app.state.container.run_evaluator
        assert evaluator._egress is built["egress"]
        assert self_improvement_api.get_run_reader() is app.state.container.run_reader
    with pytest.raises(HTTPException):
        self_improvement_api.get_run_evaluator()
