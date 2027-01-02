"""Canvas DAG, visual evaluation, and hill-climb status on maistro-server (H-48)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from maistro.graph.definitions import Graph, Node
from maistro.identity import Principal
from maistro.runs.store import InMemoryRunStore
from maistro.workspaces import InMemoryWorkspaceStore
from maistro_server.api import canvas_quality, workspace_access
from maistro_server.api import runs as runs_api
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")


class FakeEgress:
    """Governed egress stub that returns one scored evaluation."""

    def __init__(self, content: str | None = None, error: Exception | None = None) -> None:
        self.content = content
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def complete(self, *, context: dict[str, str], request: dict[str, Any]) -> dict[str, Any]:
        self.calls.append({"context": context, "request": request})
        if self.error is not None:
            raise self.error
        return {"body": {"choices": [{"message": {"content": self.content}}]}}


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def api() -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    app.include_router(canvas_quality.router, prefix="/v1")
    workspaces = InMemoryWorkspaceStore()
    workspace = await workspaces.create(creator_user_id="alice", name="Studio")
    root = await workspaces.project_store.root_for_workspace(
        workspace.workspace_id, principal_id="alice"
    )
    runs = InMemoryRunStore(project_store=workspaces.project_store, workspace_store=workspaces)
    graph = Graph(
        graph_id="canvas-eval",
        workspace_id=workspace.workspace_id,
        project_id=root.project_id,
        name="Canvas eval",
        nodes=[Node(node_id="critic", node_type="llm", name="Critic")],
    )
    run = await runs.create_run(graph, actor_principal_id="alice")
    workspace_access.configure_workspace_store(workspaces)
    runs_api.configure_run_store(runs)
    egress = FakeEgress('{"score": 81, "rationale": "clear layout"}')
    canvas_quality.configure_canvas_quality_door(egress=egress)

    def login(user: str) -> None:
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id=user, roles=frozenset({"user"})
        )

    async with _client(app) as http:
        http.login = login  # type: ignore[attr-defined]
        http.run_id = run.run_id  # type: ignore[attr-defined]
        http.egress = egress  # type: ignore[attr-defined]
        login("alice")
        yield http
    canvas_quality.configure_canvas_quality_door()
    runs_api.configure_run_store(None)
    workspace_access.configure_workspace_store(None)


async def test_dag_lists_stages_without_a_model_catalog(api: httpx.AsyncClient) -> None:
    response = await api.get("/v1/canvas/dag")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "canvas_davinci"
    assert {node["id"] for node in body["nodes"]} >= {"style_interpreter", "critic"}
    assert all("model" not in node for node in body["nodes"])


async def test_eval_returns_the_governed_score(api: httpx.AsyncClient) -> None:
    response = await api.post(
        "/v1/canvas/eval",
        json={
            "description": "A blue city at dusk",
            "run_id": api.run_id,  # type: ignore[attr-defined]
            "model": "discovered-model",
        },
    )
    assert response.status_code == 200
    assert response.json()["score"] == 81
    assert api.egress.calls[0]["request"]["model"] == "discovered-model"  # type: ignore[attr-defined]


async def test_eval_without_egress_or_run_is_unavailable(api: httpx.AsyncClient) -> None:
    canvas_quality.configure_canvas_quality_door(egress=None)
    missing_egress = await api.post(
        "/v1/canvas/eval",
        json={"description": "scene", "run_id": api.run_id, "model": "m"},  # type: ignore[attr-defined]
    )
    assert missing_egress.status_code == 503
    canvas_quality.configure_canvas_quality_door(
        egress=FakeEgress('{"score": 1, "rationale": "x"}')
    )
    runs_api.configure_run_store(None)
    missing_store = await api.post(
        "/v1/canvas/eval",
        json={"description": "scene", "run_id": api.run_id, "model": "m"},  # type: ignore[attr-defined]
    )
    assert missing_store.status_code == 503


async def test_foreign_or_missing_run_is_not_found(api: httpx.AsyncClient) -> None:
    missing = await api.post(
        "/v1/canvas/eval",
        json={"description": "scene", "run_id": "missing", "model": "m"},
    )
    api.login("bob")  # type: ignore[attr-defined]
    foreign = await api.post(
        "/v1/canvas/eval",
        json={"description": "scene", "run_id": api.run_id, "model": "m"},  # type: ignore[attr-defined]
    )
    assert missing.status_code == 404
    assert foreign.status_code == 404


async def test_invalid_provider_evaluation_is_502(api: httpx.AsyncClient) -> None:
    canvas_quality.configure_canvas_quality_door(egress=FakeEgress("not-json"))
    response = await api.post(
        "/v1/canvas/eval",
        json={"description": "scene", "run_id": api.run_id, "model": "m"},  # type: ignore[attr-defined]
    )
    assert response.status_code == 502


async def test_provider_failure_is_503(api: httpx.AsyncClient) -> None:
    canvas_quality.configure_canvas_quality_door(egress=FakeEgress(error=RuntimeError("down")))
    response = await api.post(
        "/v1/canvas/eval",
        json={"description": "scene", "run_id": api.run_id, "model": "m"},  # type: ignore[attr-defined]
    )
    assert response.status_code == 503


async def test_hill_climb_status_omits_a_score_until_a_pass_is_recorded(
    api: httpx.AsyncClient,
) -> None:
    empty = await api.get("/v1/canvas/hill-climb/status")
    assert empty.status_code == 200
    assert empty.json() == {"state": "no_data", "passes": 0, "history": []}
    assert "best_score" not in empty.json()
    canvas_quality.configure_canvas_quality_door(
        egress=api.egress,  # type: ignore[attr-defined]
        history=[{"score": 40}, {"score": 70}],
    )
    recorded = await api.get("/v1/canvas/hill-climb/status")
    assert recorded.json()["best_score"] == 70
    assert recorded.json()["passes"] == 2


async def test_anonymous_canvas_quality_read_is_401(api: httpx.AsyncClient) -> None:
    app = api._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[verify_api_key] = lambda: None
    assert (await api.get("/v1/canvas/dag")).status_code == 401


async def test_blank_principal_is_401(api: httpx.AsyncClient) -> None:
    app = api._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[verify_api_key] = lambda: Principal(
        user_id="", roles=frozenset({"user"})
    )
    assert (await api.get("/v1/canvas/hill-climb/status")).status_code == 401


async def test_malformed_provider_bodies_are_502(api: httpx.AsyncClient) -> None:
    cases = [
        FakeEgress(None),
        FakeEgress(content=None),
    ]
    canvas_quality.configure_canvas_quality_door(egress=cases[0])
    # FakeEgress with content None returns a non-text body.
    first = await api.post(
        "/v1/canvas/eval",
        json={"description": "scene", "run_id": api.run_id, "model": "m"},  # type: ignore[attr-defined]
    )

    class NoBody:
        async def complete(self, *, context: dict[str, str], request: dict[str, Any]) -> object:
            del context, request
            return object()

    canvas_quality.configure_canvas_quality_door(egress=NoBody())
    second = await api.post(
        "/v1/canvas/eval",
        json={"description": "scene", "run_id": api.run_id, "model": "m"},  # type: ignore[attr-defined]
    )

    class NoChoices:
        async def complete(
            self, *, context: dict[str, str], request: dict[str, Any]
        ) -> dict[str, Any]:
            del context, request
            return {"body": {"choices": []}}

    canvas_quality.configure_canvas_quality_door(egress=NoChoices())
    third = await api.post(
        "/v1/canvas/eval",
        json={"description": "scene", "run_id": api.run_id, "model": "m"},  # type: ignore[attr-defined]
    )

    canvas_quality.configure_canvas_quality_door(egress=FakeEgress('{"rationale": "no score"}'))
    fourth = await api.post(
        "/v1/canvas/eval",
        json={"description": "scene", "run_id": api.run_id, "model": "m"},  # type: ignore[attr-defined]
    )

    canvas_quality.configure_canvas_quality_door(egress=FakeEgress("[81]"))
    fifth = await api.post(
        "/v1/canvas/eval",
        json={"description": "scene", "run_id": api.run_id, "model": "m"},  # type: ignore[attr-defined]
    )
    assert {
        first.status_code,
        second.status_code,
        third.status_code,
        fourth.status_code,
        fifth.status_code,
    } == {502}


async def test_hill_climb_history_without_scores_omits_best_score(
    api: httpx.AsyncClient,
) -> None:
    canvas_quality.configure_canvas_quality_door(history=[{"note": "started"}])
    response = await api.get("/v1/canvas/hill-climb/status")
    assert response.status_code == 200
    assert response.json()["state"] == "ok"
    assert "best_score" not in response.json()


async def test_governed_egress_selects_the_run_binding() -> None:
    class Result:
        def __init__(self) -> None:
            self.body = {"choices": [{"message": {"content": '{"score": 12, "rationale": "ok"}'}}]}

    class Egress:
        def __init__(self) -> None:
            self.seen: dict[str, Any] = {}

        async def complete(self, **kwargs: Any) -> Result:
            self.seen = kwargs
            return Result()

    async def select(workspace_id: str, project_id: str) -> str:
        return f"{workspace_id}:{project_id}"

    egress = Egress()
    adapter = canvas_quality.GovernedCanvasEgress(egress, select)
    result = await adapter.complete(
        context={
            "run_id": "run-1",
            "workspace_id": "ws",
            "project_id": "proj",
            "actor_id": "alice",
        },
        request={"model": "discovered-model", "messages": [], "temperature": 0.0},
    )
    assert result["body"]["choices"][0]["message"]["content"].startswith("{")
    assert egress.seen["binding"] == "ws:proj"
    assert egress.seen["actor_id"] == "alice"
    assert egress.seen["request"].model == "discovered-model"


def test_canvas_quality_door_binds_the_evaluator_when_present() -> None:
    from types import SimpleNamespace

    from maistro_server import main as server_main

    class Bindings:
        async def select(self, workspace_id: str, project_id: str) -> str:
            return f"{workspace_id}:{project_id}"

    evaluator = SimpleNamespace(_egress=object(), _bindings=Bindings())
    server_main._attach_canvas_quality_door(SimpleNamespace(run_evaluator=evaluator))
    assert isinstance(canvas_quality._EGRESS, canvas_quality.GovernedCanvasEgress)
    server_main._attach_canvas_quality_door(SimpleNamespace(run_evaluator=None))
    assert canvas_quality._EGRESS is None


async def test_governed_eval_binds_the_run_scope(api: httpx.AsyncClient) -> None:
    from maistro.observability.correlation import is_run_scoped_effect

    class ScopedEgress:
        def __init__(self) -> None:
            self.scoped = False

        async def complete(
            self, *, context: dict[str, str], request: dict[str, Any]
        ) -> dict[str, Any]:
            del request
            self.scoped = is_run_scoped_effect()
            if not self.scoped:
                raise ValueError("node-scoped model call requires node_run_id and attempt_id")
            return {
                "body": {"choices": [{"message": {"content": '{"score": 40, "rationale": "ok"}'}}]}
            }

    egress = ScopedEgress()
    canvas_quality.configure_canvas_quality_door(egress=egress)
    response = await api.post(
        "/v1/canvas/eval",
        json={"description": "scene", "run_id": api.run_id, "model": "m"},  # type: ignore[attr-defined]
    )
    assert response.status_code == 200
    assert egress.scoped is True


async def test_boolean_and_out_of_range_scores_are_502(api: httpx.AsyncClient) -> None:
    for content in ('{"score": true}', '{"score": -1}', '{"score": 1000}'):
        canvas_quality.configure_canvas_quality_door(egress=FakeEgress(content))
        response = await api.post(
            "/v1/canvas/eval",
            json={"description": "scene", "run_id": api.run_id, "model": "m"},  # type: ignore[attr-defined]
        )
        assert response.status_code == 502


async def test_production_server_mounts_the_canvas_quality_door(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maistro_server.main import app, lifespan

    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    async with _client(app) as http, lifespan(app):
        listed = await http.get("/v1/canvas/dag")
    assert listed.status_code in {200, 401, 403}
