"""Workspace-wide model access (ADR-122926-d90d)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from maistro.agents import conductor
from maistro.agents.types import ConductorOutput
from maistro.capabilities.admitted_model import AdmittedModelCalls
from maistro.capabilities.binding import Binding
from maistro.capabilities.binding_store import (
    MODEL_ACCESS_GRANT_KEY,
    MODEL_ACCESS_PREFIX,
    BindingNotFound,
    BindingResolutionError,
    BindingScopeDenied,
    SqliteBindingStore,
    require_live_grant,
)
from maistro.capabilities.effect_context import binding_scope_policy, new_in_memory_effect_context
from maistro.capabilities.model_access import (
    ModelAccessNotGranted,
    ModelAccessTerms,
    WorkspaceModelAccess,
)
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF as REF,
)
from maistro.capabilities.providers.llm_gateway import GatewayEndpoint, ModelChatRequest
from maistro.container import create_container
from maistro.credentials.router import CredentialScopeError
from maistro.graph.definitions import Graph, Node
from maistro.runs.model import RunStatus
from maistro.tasks.execution import DEFAULT_TASK_LEASE_TTL, TaskAttemptExecutor
from maistro.tasks.models import TaskCreate
from maistro.testing import grant_configured_workspace_membership
from maistro.types.config import AgentConfig

pytestmark = pytest.mark.contract("behavioral")
MESSAGES = [{"role": "user", "content": "hi"}]


def _config(**kw: Any) -> AgentConfig:
    base = {"router_api_key": "k", "workspace_id": "ws", "litellm_key": "gw"}
    base["litellm_url"] = "http://gateway"
    base["legacy_model_binding"] = False
    return AgentConfig(**{**base, **kw})


@pytest.fixture
async def env(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[SimpleNamespace]:
    c = await create_container(_config())
    await grant_configured_workspace_membership(c, "ann")
    projects = c.project_scope_store
    root = (await projects.root_for_workspace("ws")).project_id
    kids = [
        (await projects.create(workspace_id="ws", parent_project_id=root, name=n)).project_id
        for n in ("one", "two")
    ]
    sent: list[str] = []

    async def execute(provider: Any, request: ModelChatRequest, **kw: Any) -> dict[str, Any]:
        assert kw["endpoint"].api_key == "gw"
        sent.append(request.model)
        content = json.dumps(
            {"plan": {"summary": "s", "subtasks": []}, "final_answer": "ok", "success": True}
        )
        return {"choices": [{"message": {"content": content}}]}

    monkeypatch.setattr("maistro.capabilities.model_chat.execute_model_chat", execute)

    def calls(*ids: str) -> AdmittedModelCalls:
        return AdmittedModelCalls(
            c.capability_effects,
            registry=c.provider_registry,
            router=c.llm_router,
            endpoint=GatewayEndpoint(base_url="http://gateway"),
            run_store=c.run_store,
            binding_ids=ids,
            access=c.model_access,
        )

    async def inside(work: Any, project: str = root, actor: str | None = "ann") -> None:
        graph = Graph(
            workspace_id="ws",
            project_id=project,
            name="g",
            nodes=[Node(node_id="n", node_type="agent")],
        )
        run = await c.run_store.create_run(
            graph, actor_principal_id=actor, initial_status=RunStatus.QUEUED
        )
        errors: list[Exception] = []

        async def body(_: Any) -> ConductorOutput:
            try:
                await work()
            except Exception as exc:
                errors.append(exc)
            return ConductorOutput(success=True, final_answer="x")

        executor = TaskAttemptExecutor(c.run_store, lease_ttl=DEFAULT_TASK_LEASE_TTL)
        await executor.execute(run.run_id, TaskCreate(description="d"), body)
        if errors:
            raise errors[0]

    consumer = calls()

    def ask(model: str = "m1", **kw: Any) -> Any:
        return lambda: consumer.complete(
            request=ModelChatRequest(model=model, messages=MESSAGES), effect_key="e", **kw
        )

    yield SimpleNamespace(
        c=c,
        access=c.model_access,
        root=root,
        kids=kids,
        sent=sent,
        calls=calls,
        inside=inside,
        ask=ask,
    )
    await c.aclose()


@pytest.mark.ac("ADR-122926-d90d/AC-1")
async def test_nothing_is_allowed_until_granted_then_every_project_is(env: Any) -> None:
    with pytest.raises(ModelAccessNotGranted):
        await env.inside(env.ask())
    grant = await env.access.grant("ws", ModelAccessTerms(), granted_by="admin")
    for project in (env.root, *env.kids):
        await env.inside(env.ask(), project)
    assert env.sent == ["m1"] * 3
    assert await env.access.grants("ws") == [grant]


@pytest.mark.ac("ADR-122926-d90d/AC-2")
async def test_project_and_model_limits(env: Any) -> None:
    one, two = env.kids
    terms = ModelAccessTerms(
        models=("m1", "m2"), project_ids=(env.root, one), project_models={one: ("m2",)}
    )
    await env.access.grant("ws", terms, granted_by="admin")
    await env.inside(env.ask("m1"))
    await env.inside(env.ask(""))
    await env.inside(env.ask("other", model_is_preference=True), one)
    await env.inside(env.ask("m2", model_is_preference=True))
    assert env.sent == ["m1", "m1", "m2", "m2"]
    with pytest.raises(BindingScopeDenied):
        await env.inside(env.ask("m1"), one)
    with pytest.raises(ModelAccessNotGranted):
        await env.inside(env.ask("m1"), two)
    await env.access.grant("ws", ModelAccessTerms(models=("m3",)), granted_by="admin")
    await env.inside(env.ask("m3"))
    assert env.sent[-1] == "m3"


async def test_unrestricted_grant_allows_a_model_an_older_grant_refuses(env: Any) -> None:
    await env.access.grant("ws", ModelAccessTerms(models=("m1",)), granted_by="admin")
    await env.access.grant("ws", ModelAccessTerms(), granted_by="admin")
    await env.inside(env.ask("m2"))
    assert env.sent == ["m2"]


async def test_stream_selects_the_grant_that_allows_the_requested_model(env: Any) -> None:
    await env.access.grant("ws", ModelAccessTerms(models=("m1",)), granted_by="admin")
    await env.access.grant("ws", ModelAccessTerms(models=("m2",)), granted_by="admin")
    consumer = AdmittedModelCalls(
        env.c.capability_effects,
        registry=env.c.provider_registry,
        router=env.c.llm_router,
        endpoint=GatewayEndpoint(base_url="http://gateway"),
        run_store=env.c.run_store,
        binding_ids=(),
        access=env.access,
    )

    async def stream_m2() -> None:
        async for _chunk in consumer.stream(
            request=ModelChatRequest(model="m2", messages=MESSAGES), effect_key="stream-m2"
        ):
            pass

    await env.inside(stream_m2)
    assert env.sent == ["m2"]


async def test_circuit_admission_uses_the_model_the_grant_serves(env: Any) -> None:
    from maistro.agents.circuit_breaker import DomainCircuitBank, resolve_failure_domain

    await env.access.grant(
        "ws", ModelAccessTerms(models=("anthropic/granted",)), granted_by="admin"
    )
    seen: list[str] = []
    bank = DomainCircuitBank()
    real_admit = bank.admit

    def admit(domain: Any) -> bool:
        seen.append(domain.provider)
        return real_admit(domain)

    bank.admit = admit  # type: ignore[method-assign]
    consumer = AdmittedModelCalls(
        env.c.capability_effects,
        registry=env.c.provider_registry,
        router=env.c.llm_router,
        endpoint=GatewayEndpoint(base_url="http://gateway"),
        run_store=env.c.run_store,
        binding_ids=(),
        access=env.access,
    )
    egress = type("Egress", (), {"admitted": consumer})()
    call = conductor.ConductorCall(
        model="openai/preferred",
        base_url="http://gateway",
        api_key="gw",
        system_prompt="sys",
    )

    async def run() -> None:
        await conductor._run_with_retry(
            call,
            "p",
            conductor.DEFAULT_TIERS[conductor.Tier.STANDARD].model_copy(
                update={"max_llm_retries": 1}
            ),
            10,
            governed_egress=egress,  # type: ignore[arg-type]
            workspace_id="ws",
            project_id=env.root,
            circuits=bank,
        )

    await env.inside(run)
    assert env.sent == ["anthropic/granted"]
    assert seen[0] == resolve_failure_domain("anthropic/granted", "http://gateway").provider
    assert seen[0] != resolve_failure_domain("openai/preferred", "http://gateway").provider


@pytest.mark.parametrize(
    "kw",
    [
        {"models": (" ",)},
        {"project_models": {"p": ()}},
        {"models": ("a",), "project_models": {"p": ("b",)}},
        {"project_ids": ("p",), "project_models": {"q": ("b",)}},
    ],
)
def test_inconsistent_terms(kw: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        ModelAccessTerms(**kw)


async def test_invalid_grants(env: Any) -> None:
    with pytest.raises(ValueError):
        await env.access.grant("ws", ModelAccessTerms(), granted_by="")
    with pytest.raises(ValueError, match="not in this Workspace"):
        await env.access.grant("ws", ModelAccessTerms(project_ids=("nope",)), granted_by="a")
    await env.access.grant("ws", ModelAccessTerms(), granted_by="a")
    keyless = WorkspaceModelAccess(env.c.capability_effects, env.c.project_scope_store, {})
    with pytest.raises(CredentialScopeError):
        await keyless.grant("ws", ModelAccessTerms(), granted_by="a")
    with pytest.raises(CredentialScopeError):
        await keyless.binding_for("ws", env.root)
    odd = WorkspaceModelAccess(SimpleNamespace(bindings=object()), None, {REF: "k"})  # type: ignore[arg-type]
    with pytest.raises(ModelAccessNotGranted):
        await odd.grants("ws")


@pytest.mark.ac("ADR-122926-d90d/AC-3")
async def test_revocation_reaches_derived_bindings(env: Any) -> None:
    store = env.c.capability_effects.bindings
    grant = await env.access.grant("ws", ModelAccessTerms(), granted_by="admin")
    derived = await env.access.binding_for("ws", env.kids[0])
    parent = await store.get(derived.config[MODEL_ACCESS_GRANT_KEY])
    await require_live_grant(store, parent)
    foreign = derived.model_copy(update={"workspace_id": "elsewhere"})
    with pytest.raises(BindingScopeDenied):
        await require_live_grant(store, foreign)

    with pytest.raises(BindingNotFound):
        await env.access.revoke_grant("ws", "unknown")
    await env.access.revoke_grant("ws", grant.grant_id)

    with pytest.raises(BindingNotFound):
        await env.access.revoke_grant("ws", grant.grant_id)
    with pytest.raises(BindingNotFound):
        await store.resolve(
            derived.binding_id,
            workspace_id="ws",
            project_id=env.kids[0],
            node_id="n",
            capability="model.chat",
        )
    orphan = Binding(
        binding_id=MODEL_ACCESS_PREFIX + "x",
        workspace_id="ws",
        project_id="p",
        capability="model.chat",
    )
    with pytest.raises(BindingNotFound):
        await require_live_grant(store, orphan)
    with pytest.raises(ModelAccessNotGranted):
        await env.inside(env.ask(), env.kids[0])


async def test_project_binding_takes_precedence(env: Any) -> None:
    await env.access.grant("ws", ModelAccessTerms(), granted_by="admin")
    await env.access.binding_for("ws", env.root)  # provisions the root credential
    await env.c.capability_effects.bindings.put(
        Binding(
            binding_id="own",
            workspace_id="ws",
            project_id=env.root,
            capability="model.chat",
            credential_refs=(REF,),
            config={"allowed_models": ["ignored"]},
        )
    )
    consumer = env.calls("missing", "own")

    async def work(**kw: Any) -> None:
        await consumer.complete(
            request=ModelChatRequest(model="", messages=MESSAGES), effect_key=str(kw), **kw
        )

    # An empty model on the declared Binding goes to the router, which has none.
    with pytest.raises(Exception, match="eligible"):
        await env.inside(work)
    with pytest.raises(BindingResolutionError):
        await env.inside(lambda: work(binding_id="unknown"))
    await env.inside(
        lambda: consumer.complete(
            request=ModelChatRequest(model="free", messages=MESSAGES), effect_key="f"
        )
    )
    assert env.sent == ["free"]


async def test_conductor_uses_grants_and_refusal_spares_the_breaker(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = conductor.get_settings().model_copy(update={"maistro_dry_run": False})
    monkeypatch.setattr(conductor, "get_settings", lambda: settings)
    egress = env.c.model_chat_egress
    egress.admitted = env.calls()

    def run() -> Any:
        return conductor.run_task(TaskCreate(description="do"), governed_egress=egress)

    for _ in range(8):
        with pytest.raises(ModelAccessNotGranted):
            await env.inside(run)
    await env.access.grant("ws", ModelAccessTerms(models=("granted",)), granted_by="admin")
    await env.inside(run)
    assert env.sent == ["granted"]


@pytest.mark.ac("ADR-122926-d90d/AC-4")
async def test_boot_binding_is_stable_and_stays_revoked(tmp_path: Path) -> None:
    config = _config(database_url=f"sqlite:///{tmp_path / 'c.db'}", legacy_model_binding=True)
    first = await create_container(config)
    original = first.model_chat_binding
    grant = await first.model_access.grant("ws", ModelAccessTerms(), granted_by="admin")
    await first.aclose()

    second = await create_container(config)
    assert second.model_chat_binding == original
    assert isinstance(second.capability_effects.bindings, SqliteBindingStore)
    assert await second.model_access.grants("ws") == [grant]
    await second.capability_effects.bindings.revoke(original.binding_id)
    await second.model_access.revoke_grant("ws", grant.grant_id)
    await second.aclose()

    third = await create_container(config)
    assert third.model_chat_binding is None and third.model_chat_client is None
    assert await third.model_access.grants("ws") == []
    await third.aclose()


async def test_memory_listing_is_scoped() -> None:
    store = new_in_memory_effect_context(policy_evaluator=binding_scope_policy).bindings
    await store.put(Binding(workspace_id="a", project_id="p", capability="c"))
    assert await store.list_in_scope(workspace_id="b", project_id="p", capability="c") == []  # type: ignore[attr-defined]
