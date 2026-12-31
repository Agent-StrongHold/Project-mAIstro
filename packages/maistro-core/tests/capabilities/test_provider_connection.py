"""Workspace provider credentials and discovery (ADR-122926-4d81)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet

from maistro.capabilities.admitted_model import AdmittedModelCalls
from maistro.capabilities.model_access import ModelAccessTerms
from maistro.capabilities.provider_connection import (
    ProviderConnectionError,
    WorkspaceProviderConnections,
    validate_provider_url,
)
from maistro.capabilities.providers.llm_gateway import GatewayEndpoint, ModelChatRequest
from maistro.container import create_container
from maistro.credentials.store import UserCredentialStore
from maistro.graph.definitions import Graph, Node
from maistro.http import override_transport
from maistro.runs.model import RunStatus
from maistro.security.outbound import current_outbound_policy, reset_outbound_policy
from maistro.tasks.execution import DEFAULT_TASK_LEASE_TTL, TaskAttemptExecutor
from maistro.tasks.models import TaskCreate
from maistro.testing import grant_configured_workspace_membership
from maistro.types.config import AgentConfig

pytestmark = pytest.mark.contract("behavioral")
KEY = "provider-test-key"
BASE = "http://models.example"
CATALOG = {"data": [{"id": "local-small"}, {"id": "frontier"}]}


def _config(**kw: Any) -> AgentConfig:
    base = {"router_api_key": "k", "workspace_id": "ws", "litellm_key": ""}
    base["litellm_url"] = "http://gateway"
    base["legacy_model_binding"] = False
    return AgentConfig(**{**base, **kw})


def _transport(status: int = 200, body: object = CATALOG) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(status, json=body if isinstance(body, dict) else {"data": []})
        return httpx.Response(404)

    return httpx.MockTransport(handle)


@pytest.fixture
def connections(tmp_path: Path) -> WorkspaceProviderConnections:
    store = UserCredentialStore(tmp_path, master_key=Fernet.generate_key())
    return WorkspaceProviderConnections(store, tmp_path / "provider-connections.json")


@pytest.mark.ac("ADR-122926-4d81/AC-1")
async def test_owner_connects_a_key_and_list_never_returns_it(
    connections: WorkspaceProviderConnections,
) -> None:
    with override_transport(_transport()):
        saved = await connections.connect("ws", base_url=BASE, api_key=KEY, connected_by="owner")
    view = connections.public("ws")
    assert saved.base_url == BASE
    assert view is not None and view.connected is True
    dumped = json.dumps(view.model_dump(mode="json"))
    assert KEY not in dumped
    assert "api_key" not in dumped
    assert connections.secret("ws") == KEY


@pytest.mark.ac("ADR-122926-4d81/AC-2")
async def test_failed_probe_does_not_persist_the_key(
    connections: WorkspaceProviderConnections,
) -> None:
    with (
        override_transport(_transport(401, {"error": "denied"})),
        pytest.raises(ProviderConnectionError) as raised,
    ):
        await connections.connect("ws", base_url=BASE, api_key=KEY, connected_by="owner")
    assert raised.value.kind == "auth"
    assert KEY not in str(raised.value)
    assert connections.public("ws") is None
    with pytest.raises(ProviderConnectionError):
        connections.secret("ws")


@pytest.mark.ac("ADR-122926-4d81/AC-3")
async def test_connection_survives_reopening_the_store(tmp_path: Path) -> None:
    key = Fernet.generate_key()
    path = tmp_path / "provider-connections.json"
    first = WorkspaceProviderConnections(UserCredentialStore(tmp_path, master_key=key), path)
    with override_transport(_transport()):
        await first.connect("ws", base_url=BASE, api_key=KEY, connected_by="owner")
    again = WorkspaceProviderConnections(UserCredentialStore(tmp_path, master_key=key), path)
    assert again.public("ws") is not None
    assert again.secret("ws") == KEY


async def test_provider_url_does_not_join_the_outbound_allowlist() -> None:
    reset_outbound_policy()
    url = validate_provider_url("https://api.openai.com/v1")
    assert url == "https://api.openai.com/v1"
    assert not current_outbound_policy().allows(url)


async def test_private_provider_probe_is_refused_by_outbound_policy(
    connections: WorkspaceProviderConnections,
) -> None:
    reset_outbound_policy()
    result = await connections.probe(base_url="http://127.0.0.1:9", api_key=KEY)
    assert result.discovered is False
    assert result.error is not None and result.error.kind == "policy"
    assert not current_outbound_policy().allows("http://127.0.0.1:9")
    assert connections.public("ws") is None


async def test_replacing_the_provider_keeps_an_existing_grant_usable(
    env: SimpleNamespace,
) -> None:
    replacement = "http://other-models.example"
    with override_transport(_transport()):
        await env.connections.connect("ws", base_url=BASE, api_key=KEY, connected_by="owner")
    await env.access.grant("ws", ModelAccessTerms(models=("frontier",)), granted_by="owner")
    root = (await env.access._projects.root_for_workspace("ws")).project_id
    first = await env.access.binding_for("ws", root)
    with override_transport(_transport()):
        await env.connections.connect(
            "ws", base_url=replacement, api_key="replacement-key", connected_by="owner"
        )
    second = await env.access.binding_for("ws", root)
    assert second.binding_id != first.binding_id
    assert second.config["provider_base_url"] == replacement
    await env.ask("frontier")
    assert env.used == [(replacement, "replacement-key")]


async def test_rejects_a_url_that_carries_credentials(
    connections: WorkspaceProviderConnections,
) -> None:
    with pytest.raises(ValueError, match="base_url"):
        await connections.connect(
            "ws",
            base_url="http://user:pass@models.example",
            api_key=KEY,
            connected_by="owner",
        )


def test_provider_url_rejects_blank_and_invalid_ports() -> None:
    with pytest.raises(ValueError, match="required"):
        validate_provider_url("  ")
    with pytest.raises(ValueError, match="invalid port"):
        validate_provider_url("http://models.example:99999")


async def test_connection_guards_and_forget(
    connections: WorkspaceProviderConnections, tmp_path: Path
) -> None:
    with pytest.raises(ProviderConnectionError, match="No provider is connected"):
        connections.endpoint("ws")
    with pytest.raises(ValueError, match="principal"):
        await connections.connect("ws", base_url=BASE, api_key=KEY, connected_by="  ")
    with pytest.raises(ValueError, match="api_key"):
        await connections.connect("ws", base_url=BASE, api_key="  ", connected_by="owner")
    assert connections.forget("ws") is False
    with override_transport(_transport()):
        await connections.connect("ws", base_url=BASE, api_key=KEY, connected_by="owner")
    assert connections.endpoint("ws").base_url == BASE
    assert connections.forget("ws") is True
    assert connections.public("ws") is None
    broken = tmp_path / "broken.json"
    broken.write_text("[]")
    with pytest.raises(ProviderConnectionError, match="unreadable"):
        WorkspaceProviderConnections(
            UserCredentialStore(tmp_path, master_key=Fernet.generate_key()), broken
        )


@pytest.fixture
async def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[SimpleNamespace]:
    container = await create_container(_config())
    await grant_configured_workspace_membership(container, "ann")
    store = UserCredentialStore(tmp_path, master_key=Fernet.generate_key())
    connections = WorkspaceProviderConnections(store, tmp_path / "provider-connections.json")
    container.model_access.attach_connections(connections)
    used: list[tuple[str, str]] = []

    async def execute(provider: Any, request: ModelChatRequest, **kw: Any) -> dict[str, Any]:
        used.append((kw["endpoint"].base_url, kw["endpoint"].api_key))
        content = json.dumps(
            {"plan": {"summary": "s", "subtasks": []}, "final_answer": "ok", "success": True}
        )
        return {"choices": [{"message": {"content": content}}]}

    monkeypatch.setattr("maistro.capabilities.model_chat.execute_model_chat", execute)
    root = (await container.project_scope_store.root_for_workspace("ws")).project_id

    async def ask(model: str = "frontier") -> None:
        graph = Graph(
            workspace_id="ws",
            project_id=root,
            name="g",
            nodes=[Node(node_id="n", node_type="agent")],
        )
        run = await container.run_store.create_run(
            graph, actor_principal_id="ann", initial_status=RunStatus.QUEUED
        )
        errors: list[Exception] = []

        async def body(_: Any) -> Any:
            from maistro.agents.types import ConductorOutput

            try:
                calls = AdmittedModelCalls(
                    container.capability_effects,
                    registry=container.provider_registry,
                    router=container.llm_router,
                    endpoint=GatewayEndpoint(base_url="http://gateway"),
                    run_store=container.run_store,
                    binding_ids=(),
                    access=container.model_access,
                )
                await calls.complete(
                    request=ModelChatRequest(
                        model=model, messages=[{"role": "user", "content": "hi"}]
                    ),
                    effect_key="e",
                )
            except Exception as exc:
                errors.append(exc)
            return ConductorOutput(success=True, final_answer="x")

        await TaskAttemptExecutor(container.run_store, lease_ttl=DEFAULT_TASK_LEASE_TTL).execute(
            run.run_id, TaskCreate(description="d"), body
        )
        if errors:
            raise errors[0]

    yield SimpleNamespace(
        access=container.model_access, connections=connections, used=used, ask=ask
    )
    await container.aclose()


@pytest.mark.ac("ADR-122926-4d81/AC-4")
async def test_connected_key_serves_chat_without_a_deployment_credential(
    env: SimpleNamespace,
) -> None:
    with override_transport(_transport()):
        await env.connections.connect("ws", base_url=BASE, api_key=KEY, connected_by="owner")
        listed = await env.connections.discover("ws")
    assert listed.models == ("frontier", "local-small")
    await env.access.grant("ws", ModelAccessTerms(models=("frontier",)), granted_by="owner")
    await env.ask("frontier")
    assert env.used == [(BASE, KEY)]


@pytest.mark.ac("ADR-122926-4d81/AC-5")
async def test_discovery_lists_the_connected_provider_catalog(env: SimpleNamespace) -> None:
    with override_transport(_transport()):
        await env.connections.connect("ws", base_url=BASE, api_key=KEY, connected_by="owner")
        result = await env.access.discover_models("ws")
    assert result.discovered is True
    assert result.models == ("frontier", "local-small")
    assert result.source == "workspace"
    assert KEY not in result.model_dump_json()
