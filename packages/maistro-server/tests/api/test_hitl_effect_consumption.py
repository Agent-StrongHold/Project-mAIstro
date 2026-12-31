"""Approval-required execution is consumed after restart by the same effect authority.

The HITL door settles the durable approval and queues the paused Graph. The
canonical recovery seam then resumes that Run through the reconstructible
``infra.approval_gated_action`` node, which re-resolves the Binding and the
infra provider from the live effect context. These tests pin that path across
a SQLite restart: one physical host call, and one Invocation that joins the
Run, NodeRun, Attempt, Binding, provider, revision, and usage.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from uuid import uuid4

import aiosqlite
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from maistro.capabilities.binding import Binding
from maistro.capabilities.bootstrap import default_capability_registry
from maistro.capabilities.durable_hitl_approval import (
    SELF_REPAIR_APPROVAL_NODE_ID,
    admit_self_repair_approval,
)
from maistro.capabilities.effect_context import (
    new_postgres_effect_context,
    new_sqlite_effect_context,
)
from maistro.capabilities.providers.host_health import HostHealthAction
from maistro.capabilities.self_repair_incident import stable_effect_key
from maistro.capabilities.slots.infra import InfraAction
from maistro.graph.durable_runs import recover_queued_graph_runs
from maistro.graph.durable_runs.canonical_store import CanonicalDurableRunStore
from maistro.graph.durable_runs.continuation import SqliteGraphContinuationStore
from maistro.graph.durable_runs.pg_continuation import PgGraphContinuationStore
from maistro.graph.execution_state import thaw_json_value
from maistro.graph.nodes import compose_node
from maistro.persistence import get_pool, release_pool
from maistro.projects.pg_scope_store import PgProjectScopeStore
from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.pg_store import PgRunStore
from maistro.runs.sqlite_store import SqliteRunStore
from maistro.testing.postgres import postgres_dsn
from maistro.workspaces.pg_store import PgWorkspaceStore
from maistro.workspaces.sqlite_store import SqliteWorkspaceStore
from maistro_server.api import hitl as hitl_api
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal

_WORKSPACE = "ws-hitl-effect"
_BINDING = Binding(
    binding_id="builtin:self-repair:infra-action",
    workspace_id="default",
    project_id="default",
    node_id="self-repair",
    capability="infra_action",
)
_ACTION = "restart_container"
_PARAMS = {"name": "litellm"}
_EFFECT_KEY = stable_effect_key("docker:litellm", _ACTION, _PARAMS)


class _FakeHttp:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def get_json(self, path: str) -> dict[str, Any]:
        return {"status": "ok", "path": path}

    async def post_json(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((path, body))
        return {"status": "ok", "detail": "restarted"}


def _principal() -> Principal:
    return Principal(user_id="dev", roles=frozenset({"user"}))


def _provider(http: _FakeHttp) -> HostHealthAction:
    return HostHealthAction(http, autonomy="approve_all")


def _registry(provider: HostHealthAction) -> Any:
    registry = default_capability_registry(entry_points=())
    registry.register(provider, trust_tier="t0")
    registry.activate("infra_action", provider.name)
    return registry


async def _open_spine(path: Path) -> tuple[aiosqlite.Connection, Any, SqliteRunStore, Any]:
    conn = await aiosqlite.connect(path)
    projects = SqliteProjectScopeStore(conn)
    await projects.ensure_schema()
    workspaces = SqliteWorkspaceStore(conn, project_store=projects)
    await workspaces.ensure_schema()
    projects.bind_workspace_store(workspaces)
    runs = SqliteRunStore(conn, project_store=projects, workspace_store=workspaces)
    await runs.ensure_schema()
    continuations = SqliteGraphContinuationStore(conn)
    await continuations.ensure_schema()
    durable = CanonicalDurableRunStore(runs, continuations)
    return conn, workspaces, runs, durable


def _door(durable: Any, workspaces: Any, approvals: Any) -> TestClient:
    app = FastAPI()
    app.include_router(hitl_api.router, prefix="/v1")
    app.dependency_overrides[verify_api_key] = _principal
    hitl_api.configure_hitl(durable, workspaces, approvals)
    return TestClient(app)


async def _ensure_binding(effects: Any) -> Binding:
    """Reuse the immutable self-repair Binding when this database already holds it."""
    existing = await effects.bindings.get(_BINDING.binding_id)
    if existing is None:
        return await effects.bindings.put(_BINDING)
    assert existing.capability == _BINDING.capability
    assert existing.node_id == _BINDING.node_id
    return existing


def _pause_request_id(record: Any) -> str:
    metadata = thaw_json_value(record.graph_state.metadata)
    pause = metadata.get("pause") if isinstance(metadata, dict) else None
    body = pause.get("metadata") if isinstance(pause, dict) else None
    if not isinstance(body, dict):
        return ""
    return str(body.get("approval_request_id") or "")


async def test_approval_pause_survives_sqlite_restart_and_the_effect_is_consumed(
    tmp_path: Path,
) -> None:
    spine_path = tmp_path / "spine.sqlite3"
    effect_path = tmp_path / "effects.sqlite3"
    admit_http = _FakeHttp()
    admit_provider = _provider(admit_http)

    spine_conn, workspaces, run_store, durable = await _open_spine(spine_path)
    effect_conn = await aiosqlite.connect(effect_path)
    try:
        await workspaces.create(
            creator_user_id="dev",
            name="hitl-effect",
            workspace_id=_WORKSPACE,
        )
        project = await workspaces.project_store.root_for_workspace(_WORKSPACE)
        effects = await new_sqlite_effect_context(effect_conn)
        binding = await _ensure_binding(effects)

        async def resolve_provider(_candidate: Binding) -> InfraAction:
            return admit_provider

        record = await admit_self_repair_approval(
            store=durable,
            effect_context=effects,
            binding=binding,
            workspace_id=_WORKSPACE,
            project_id=project.project_id,
            action=_ACTION,
            params=_PARAMS,
            effect_key=_EFFECT_KEY,
            resolve_provider=resolve_provider,
            actor_principal_id="dev",
            run_store=run_store,
            resource="docker:litellm",
        )
        request_id = _pause_request_id(record)
        pause = thaw_json_value(record.graph_state.metadata)["pause"]["metadata"]
        effect_key = str(pause["effect_key"])
        assert request_id
        assert effect_key
        assert record.run.status is RunStatus.PAUSED
        assert admit_http.calls == []
        run_id = record.run.run_id
        node_run_id = record.node_runs[0].node_run_id
        parked_attempt_id = record.attempts[0].attempt_id
    finally:
        hitl_api.configure_hitl(None, None, None)
        await spine_conn.close()
        await effect_conn.close()

    resume_http = _FakeHttp()
    resume_provider = _provider(resume_http)
    spine_conn, workspaces, run_store, durable = await _open_spine(spine_path)
    effect_conn = await aiosqlite.connect(effect_path)
    try:
        effects = await new_sqlite_effect_context(effect_conn)
        reloaded = await durable.get(run_id)
        assert reloaded is not None
        assert reloaded.run.status is RunStatus.PAUSED
        assert resume_http.calls == []

        client = _door(durable, workspaces, effects.approval_store)
        try:
            listed = client.get("/v1/hitl/pending", params={"workspace_id": _WORKSPACE})
            assert listed.status_code == 200
            items = listed.json()["items"]
            assert len(items) == 1
            assert items[0]["run_id"] == run_id
            assert items[0]["approval_request_id"] == request_id

            answered = client.post(
                f"/v1/hitl/{run_id}/{SELF_REPAIR_APPROVAL_NODE_ID}/answer",
                json={"approved": True, "expected_approval_request_id": request_id},
            )
            assert answered.status_code == 200
            assert answered.json()["run_status"] == "queued"
        finally:
            hitl_api.configure_hitl(None, None, None)

        settled = await effects.approval_store.get(request_id)
        assert settled is not None
        assert settled.status.value == "approved"
        assert settled.actor == "dev"
        assert resume_http.calls == []

        registry = _registry(resume_provider)
        composed = compose_node(
            "infra.approval_gated_action",
            {"effect_context": effects, "capability_registry": registry},
        )

        def resolver(_run: Any) -> Any:
            def resolve(_node_id: str, _graph: Any) -> Any:
                return composed

            return resolve

        recovered = await recover_queued_graph_runs(
            store=durable,
            run_store=run_store,
            node_resolver_factory=resolver,
            eligible=lambda run: run.provenance.get("admission_source") == "self_repair",
        )
        assert recovered == 1
        finished = await durable.get(run_id)
        assert finished is not None
        assert finished.run.status is RunStatus.COMPLETED
        assert resume_http.calls == [(f"/action/{_ACTION}", _PARAMS)]

        invocations = await effects.invocation_store.list_effect(
            run_id=run_id,
            node_run_id=None,
            binding_id=_BINDING.binding_id,
            effect_key=effect_key,
            effect_scope=effect_key,
        )
        completed = [item for item in invocations if item.status.value == "completed"]
        assert len(completed) == 1
        invocation = completed[0]
        assert invocation.run_id == run_id
        assert invocation.node_run_id == node_run_id
        assert invocation.attempt_id
        assert invocation.attempt_id != parked_attempt_id
        assert invocation.binding.binding_id == _BINDING.binding_id
        assert invocation.binding.provider_name == resume_provider.name
        assert invocation.revision == 2
        assert invocation.actor_id == "dev"
        assert invocation.usage is not None
        assert invocation.usage.units == "calls"
        assert invocation.usage.input_units == 1
        assert invocation.usage.provider == resume_provider.name
        assert finished.run.workspace_id == _WORKSPACE
        assert finished.run.actor_principal_id == "dev"
        assert invocation.effect_key == effect_key
        assert invocation.request == {"action": _ACTION, "params": _PARAMS}
        assert invocation.result == {
            "ok": True,
            "detail": "restarted",
            "blocked_pending_approval": False,
        }

        events = [
            event
            for event in await effects.event_store.list_stream("workspace:default", limit=100)
            if event.run_id == run_id
        ]
        by_type = [event.type for event in events]
        assert "capability.invocation.approval_required" in by_type
        assert "capability.invocation.approval_satisfied" in by_type
        assert "capability.invocation.completed" in by_type
        allowed = [
            event
            for event in events
            if event.type == "capability.invocation.policy_decision"
            and event.payload.get("decision") == "allow"
            and event.payload.get("approved") is True
        ]
        assert len(allowed) == 1
        assert allowed[0].node_run_id == node_run_id
        assert allowed[0].attempt_id == invocation.attempt_id
        satisfied = next(
            event for event in events if event.type == "capability.invocation.approval_satisfied"
        )
        assert satisfied.payload.get("actor") == "dev"
        finished_event = next(
            event for event in events if event.type == "capability.invocation.completed"
        )
        assert finished_event.invocation_id == invocation.invocation_id
        assert finished_event.payload.get("provider_name") == resume_provider.name

        again = await recover_queued_graph_runs(
            store=durable,
            run_store=run_store,
            node_resolver_factory=resolver,
            eligible=lambda run: run.provenance.get("admission_source") == "self_repair",
        )
        assert again == 0
        assert resume_http.calls == [(f"/action/{_ACTION}", _PARAMS)]
    finally:
        await spine_conn.close()
        await effect_conn.close()


async def test_denied_approval_survives_sqlite_restart_without_a_host_call(tmp_path: Path) -> None:
    spine_path = tmp_path / "spine.sqlite3"
    effect_path = tmp_path / "effects.sqlite3"
    admit_provider = _provider(_FakeHttp())

    spine_conn, workspaces, run_store, durable = await _open_spine(spine_path)
    effect_conn = await aiosqlite.connect(effect_path)
    try:
        await workspaces.create(
            creator_user_id="dev",
            name="hitl-deny",
            workspace_id="ws-hitl-deny",
        )
        project = await workspaces.project_store.root_for_workspace("ws-hitl-deny")
        effects = await new_sqlite_effect_context(effect_conn)
        binding = await _ensure_binding(effects)

        async def resolve_provider(_candidate: Binding) -> InfraAction:
            return admit_provider

        record = await admit_self_repair_approval(
            store=durable,
            effect_context=effects,
            binding=binding,
            workspace_id="ws-hitl-deny",
            project_id=project.project_id,
            action=_ACTION,
            params=_PARAMS,
            effect_key=stable_effect_key("docker:deny", _ACTION, _PARAMS),
            resolve_provider=resolve_provider,
            actor_principal_id="dev",
            run_store=run_store,
            resource="docker:deny",
        )
        request_id = _pause_request_id(record)
        run_id = record.run.run_id
    finally:
        await spine_conn.close()
        await effect_conn.close()

    resume_http = _FakeHttp()
    spine_conn, workspaces, run_store, durable = await _open_spine(spine_path)
    effect_conn = await aiosqlite.connect(effect_path)
    try:
        effects = await new_sqlite_effect_context(effect_conn)
        client = _door(durable, workspaces, effects.approval_store)
        try:
            answered = client.post(
                f"/v1/hitl/{run_id}/{SELF_REPAIR_APPROVAL_NODE_ID}/answer",
                json={"approved": False, "expected_approval_request_id": request_id},
            )
            assert answered.status_code == 200
            assert answered.json()["run_status"] == "queued"
        finally:
            hitl_api.configure_hitl(None, None, None)

        settled = await effects.approval_store.get(request_id)
        assert settled is not None
        assert settled.status.value == "denied"
        registry = _registry(_provider(resume_http))
        composed = compose_node(
            "infra.approval_gated_action",
            {"effect_context": effects, "capability_registry": registry},
        )

        def resolver(_run: Any) -> Any:
            def resolve(_node_id: str, _graph: Any) -> Any:
                return composed

            return resolve

        recovered = await recover_queued_graph_runs(
            store=durable,
            run_store=run_store,
            node_resolver_factory=resolver,
            eligible=lambda run: run.run_id == run_id,
        )
        assert recovered == 1
        finished = await durable.get(run_id)
        assert finished is not None
        assert finished.run.status is RunStatus.FAILED
        assert resume_http.calls == []
    finally:
        await spine_conn.close()
        await effect_conn.close()


def _require_pg() -> str:
    dsn = postgres_dsn()
    if dsn:
        return dsn
    if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
        raise RuntimeError(
            "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: "
            "the HITL effect-consumption leg cannot run and must not be silently skipped"
        )
    pytest.skip("MAISTRO_TEST_PG_DSN is unset; the HITL effect-consumption leg needs PostgreSQL")


async def _pg_spine(dsn: str) -> tuple[Any, Any, PgRunStore, CanonicalDurableRunStore]:
    pool = await get_pool(dsn, min_size=1, max_size=4)
    projects = PgProjectScopeStore(pool)
    workspaces = PgWorkspaceStore(pool, project_store=projects)
    projects.bind_workspace_store(workspaces)
    runs = PgRunStore(pool, project_store=projects, workspace_store=workspaces)
    durable = CanonicalDurableRunStore(runs, PgGraphContinuationStore(pool))
    return pool, workspaces, runs, durable


async def test_approval_pause_survives_postgres_restart_and_the_effect_is_consumed() -> None:
    dsn = _require_pg()
    suffix = uuid4().hex[:10]
    workspace_id = f"ws-hitl-effect-{suffix}"
    resource = f"docker:litellm-{suffix}"
    admit_provider = _provider(_FakeHttp())

    pool, workspaces, run_store, durable = await _pg_spine(dsn)
    try:
        await workspaces.create(
            creator_user_id="dev",
            name="hitl-effect",
            workspace_id=workspace_id,
        )
        project = await workspaces.project_store.root_for_workspace(workspace_id)
        effects = await new_postgres_effect_context(pool)
        binding = await _ensure_binding(effects)

        async def resolve_provider(_candidate: Binding) -> InfraAction:
            return admit_provider

        record = await admit_self_repair_approval(
            store=durable,
            effect_context=effects,
            binding=binding,
            workspace_id=workspace_id,
            project_id=project.project_id,
            action=_ACTION,
            params=_PARAMS,
            effect_key=stable_effect_key(resource, _ACTION, _PARAMS),
            resolve_provider=resolve_provider,
            actor_principal_id="dev",
            run_store=run_store,
            resource=resource,
        )
        request_id = _pause_request_id(record)
        pause = thaw_json_value(record.graph_state.metadata)["pause"]["metadata"]
        effect_key = str(pause["effect_key"])
        run_id = record.run.run_id
        node_run_id = record.node_runs[0].node_run_id
        parked_attempt_id = record.attempts[0].attempt_id
        assert record.run.status is RunStatus.PAUSED
    finally:
        await release_pool(pool)

    resume_http = _FakeHttp()
    resume_provider = _provider(resume_http)
    pool, workspaces, run_store, durable = await _pg_spine(dsn)
    try:
        effects = await new_postgres_effect_context(pool)
        app = FastAPI()
        app.include_router(hitl_api.router, prefix="/v1")
        app.dependency_overrides[verify_api_key] = _principal
        hitl_api.configure_hitl(durable, workspaces, effects.approval_store)
        try:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                listed = await client.get("/v1/hitl/pending", params={"workspace_id": workspace_id})
                assert listed.status_code == 200
                items = [item for item in listed.json()["items"] if item["run_id"] == run_id]
                assert len(items) == 1
                assert items[0]["approval_request_id"] == request_id
                answered = await client.post(
                    f"/v1/hitl/{run_id}/{SELF_REPAIR_APPROVAL_NODE_ID}/answer",
                    json={"approved": True, "expected_approval_request_id": request_id},
                )
                assert answered.status_code == 200
                assert answered.json()["run_status"] == "queued"
        finally:
            hitl_api.configure_hitl(None, None, None)

        registry = _registry(resume_provider)
        composed = compose_node(
            "infra.approval_gated_action",
            {"effect_context": effects, "capability_registry": registry},
        )

        def resolver(_run: Any) -> Any:
            def resolve(_node_id: str, _graph: Any) -> Any:
                return composed

            return resolve

        recovered = await recover_queued_graph_runs(
            store=durable,
            run_store=run_store,
            node_resolver_factory=resolver,
            eligible=lambda run: run.run_id == run_id,
        )
        assert recovered == 1
        finished = await durable.get(run_id)
        assert finished is not None
        assert finished.run.status is RunStatus.COMPLETED
        assert resume_http.calls == [(f"/action/{_ACTION}", _PARAMS)]

        invocations = await effects.invocation_store.list_effect(
            run_id=run_id,
            node_run_id=None,
            binding_id=_BINDING.binding_id,
            effect_key=effect_key,
            effect_scope=effect_key,
        )
        completed = [item for item in invocations if item.status.value == "completed"]
        assert len(completed) == 1
        invocation = completed[0]
        assert invocation.node_run_id == node_run_id
        assert invocation.attempt_id != parked_attempt_id
        assert invocation.binding.provider_name == resume_provider.name
        assert invocation.revision == 2
        assert invocation.actor_id == "dev"
        assert invocation.usage is not None
        assert invocation.usage.units == "calls"
        assert invocation.usage.input_units == 1
        assert invocation.usage.provider == resume_provider.name
        assert finished.run.workspace_id == workspace_id
        assert finished.run.actor_principal_id == "dev"
        events = [
            event
            for event in await effects.event_store.list_stream("workspace:default", limit=200)
            if event.run_id == run_id
        ]
        assert any(event.type == "capability.invocation.approval_satisfied" for event in events)
        completed_events = [
            event for event in events if event.type == "capability.invocation.completed"
        ]
        assert len(completed_events) == 1
        assert completed_events[0].invocation_id == invocation.invocation_id
    finally:
        await release_pool(pool)
