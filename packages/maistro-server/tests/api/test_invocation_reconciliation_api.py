"""maistro-server operator path for ambiguous Invocations (#3341)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.effect_context import (
    binding_scope_policy,
    new_in_memory_effect_context,
)
from maistro.capabilities.invocation import Invocation, InvocationStatus
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole
from maistro_server.api import workspaces
from maistro_server.api.auth import verify_api_key
from maistro_server.api.principal import Principal
from maistro_server.api.workspace_access import configure_workspace_store

OWNER = "owner-1"
MEMBER = "member-1"


class _Provider:
    name = "provider-a"
    slot = "external_write"
    trust_tier = "trusted"


class Api:
    def __init__(self) -> None:
        self.user = OWNER
        self.projects = InMemoryProjectScopeStore()
        self.workspaces = InMemoryWorkspaceStore(project_store=self.projects)
        self.effects = new_in_memory_effect_context(policy_evaluator=binding_scope_policy)
        app = FastAPI()
        app.state.container = SimpleNamespace(
            capability_effects=self.effects,
            project_scope_store=self.projects,
            workspace_store=self.workspaces,
        )
        self.app = app
        app.include_router(workspaces.router, prefix="/v1")
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id=self.user, roles=frozenset({"user"})
        )
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        self.workspace_id = ""
        self.project_id = ""

    async def start(self) -> None:
        configure_workspace_store(self.workspaces)
        created = await self.workspaces.create(creator_user_id=OWNER, name="Ops")
        self.workspace_id = created.workspace_id
        await self.workspaces.set_membership(
            self.workspace_id,
            user_id=MEMBER,
            role=WorkspaceRole.MEMBER,
            principal_id=OWNER,
        )
        root = await self.projects.root_for_workspace(self.workspace_id)
        self.project_id = root.project_id

    async def call(self, method: str, path: str, status: int = 200, **kwargs: Any) -> Any:
        response = await self.http.request(method, path, **kwargs)
        assert response.status_code == status, response.text
        return response.json() if response.content else None


@pytest.fixture
async def api() -> AsyncIterator[Api]:
    api = Api()
    await api.start()
    yield api
    await api.http.aclose()
    configure_workspace_store(None)


async def _unknown(api: Api) -> Any:
    async def resolver(_binding: Binding) -> _Provider:
        return _Provider()

    async def crash(_provider: Any, _request: Any) -> dict[str, Any]:
        raise RuntimeError("connection dropped after the provider committed")

    with pytest.raises(RuntimeError, match="connection dropped"):
        await api.effects.invocations.invoke(
            binding=Binding(
                binding_id="binding-1",
                workspace_id=api.workspace_id,
                project_id=api.project_id,
                capability="external_write",
            ),
            run_id="run-1",
            node_run_id="node-run-1",
            attempt_id="attempt-1",
            effect_key="write:1",
            effect_scope="logical-write-1",
            request={"id": "remote-1", "api_key": "secret-value"},
            resolver=resolver,
            executor=crash,
        )
    history = await api.effects.invocation_store.list_effect(
        run_id="run-1",
        node_run_id="node-run-1",
        binding_id="binding-1",
        effect_key="write:1",
        effect_scope="logical-write-1",
    )
    assert history[-1].status is InvocationStatus.UNKNOWN
    return history[-1]


def _list_path(api: Api) -> str:
    cutoff = (datetime.now(UTC) + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (
        f"/v1/workspaces/{api.workspace_id}/projects/{api.project_id}"
        f"/invocations?stale_before={cutoff}"
    )


async def test_owner_lists_and_resolves_an_ambiguous_invocation(api: Api) -> None:
    unknown = await _unknown(api)
    listed = await api.call("GET", _list_path(api))
    assert [item["invocation_id"] for item in listed["items"]] == [unknown.invocation_id]
    assert "request" not in listed["items"][0]
    assert "secret-value" not in str(listed)

    inspected = await api.call(
        "GET",
        f"/v1/workspaces/{api.workspace_id}/projects/{api.project_id}"
        f"/invocations/{unknown.invocation_id}",
    )
    assert inspected["status"] == "unknown"
    assert "request" not in inspected

    settled = await api.call(
        "POST",
        f"/v1/workspaces/{api.workspace_id}/projects/{api.project_id}"
        f"/invocations/{unknown.invocation_id}/reconcile",
        json={
            "disposition": "not_applied",
            "reason": "provider has no receipt",
            "evidence": {"receipt": None},
        },
    )
    assert settled["status"] == "failed"
    assert settled["actor"] == OWNER
    remaining = await api.call("GET", _list_path(api))
    assert remaining["items"] == []


async def test_member_cannot_list_or_resolve(api: Api) -> None:
    unknown = await _unknown(api)
    api.user = MEMBER
    await api.call("GET", _list_path(api), 403)
    await api.call(
        "POST",
        f"/v1/workspaces/{api.workspace_id}/projects/{api.project_id}"
        f"/invocations/{unknown.invocation_id}/reconcile",
        403,
        json={
            "disposition": "not_applied",
            "reason": "provider has no receipt",
            "evidence": {"receipt": None},
        },
    )
    stored = await api.effects.invocation_store.get(unknown.invocation_id)
    assert stored is not None
    assert stored.status is InvocationStatus.UNKNOWN


async def test_owner_cannot_settle_without_evidence_or_a_live_dispatch(api: Api) -> None:
    unknown = await _unknown(api)
    path = (
        f"/v1/workspaces/{api.workspace_id}/projects/{api.project_id}"
        f"/invocations/{unknown.invocation_id}/reconcile"
    )
    await api.call(
        "POST",
        path,
        422,
        json={"disposition": "applied", "reason": "receipt missing from the body"},
    )
    stored = await api.effects.invocation_store.get(unknown.invocation_id)
    assert stored is not None
    assert stored.status is InvocationStatus.UNKNOWN

    api.app.state.container.capability_effects = None
    await api.call("GET", _list_path(api), 503)
    api.app.state.container.capability_effects = api.effects

    await api.call(
        "GET",
        f"/v1/workspaces/{api.workspace_id}/projects/missing-project/invocations"
        f"?stale_before=2026-12-31T00:00:00Z",
        404,
    )


async def test_live_dispatch_refuses_settlement(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    unknown = await _unknown(api)

    async def still_live(*_args: Any, **_kwargs: Any) -> Any:
        from maistro.capabilities.invocation import UnsafeEffectRetry

        raise UnsafeEffectRetry("still dispatching")

    monkeypatch.setattr(api.effects.invocations, "reconcile", still_live)
    await api.call(
        "POST",
        f"/v1/workspaces/{api.workspace_id}/projects/{api.project_id}"
        f"/invocations/{unknown.invocation_id}/reconcile",
        409,
        json={
            "disposition": "not_applied",
            "reason": "provider has no receipt",
            "evidence": {"receipt": None},
        },
    )


async def test_omitted_cutoff_does_not_settle_a_live_invocation(api: Api) -> None:
    started = datetime.now(UTC) - timedelta(minutes=5)
    binding = Binding(
        binding_id="binding-live",
        workspace_id=api.workspace_id,
        project_id=api.project_id,
        capability="external_write",
    )
    live = await api.effects.invocation_store.create(
        Invocation(
            run_id="run-live",
            node_run_id="node-live",
            attempt_id="attempt-live",
            workspace_id=api.workspace_id,
            project_id=api.project_id,
            binding=ResolvedBinding.from_provider(binding, _Provider()),
            effect_key="write:live",
            effect_scope="logical-write-live",
            status=InvocationStatus.RUNNING,
            started_at=started,
            created_at=started,
            dispatch_active=True,
        )
    )
    await api.call(
        "POST",
        f"/v1/workspaces/{api.workspace_id}/projects/{api.project_id}"
        f"/invocations/{live.invocation_id}/reconcile",
        409,
        json={
            "disposition": "not_applied",
            "reason": "provider has no receipt",
            "evidence": {"receipt": None},
        },
    )
    stored = await api.effects.invocation_store.get(live.invocation_id)
    assert stored is not None
    assert stored.status is InvocationStatus.RUNNING


async def test_foreign_invocation_is_not_found(api: Api) -> None:
    unknown = await _unknown(api)
    other = await api.workspaces.create(creator_user_id=OWNER, name="Other")
    other_root = await api.projects.root_for_workspace(other.workspace_id)
    await api.call(
        "GET",
        f"/v1/workspaces/{other.workspace_id}/projects/{other_root.project_id}"
        f"/invocations/{unknown.invocation_id}",
        404,
    )
    await api.call(
        "GET",
        f"/v1/workspaces/{api.workspace_id}/projects/{api.project_id}/invocations/missing",
        404,
    )
    await api.call(
        "POST",
        f"/v1/workspaces/{api.workspace_id}/projects/{api.project_id}/invocations/missing/reconcile",
        404,
        json={
            "disposition": "not_applied",
            "reason": "provider has no receipt",
            "evidence": {"receipt": None},
        },
    )
