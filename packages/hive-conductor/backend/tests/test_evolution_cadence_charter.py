"""#1867 / #2870: the delegated Evolution cadence actor.

The owner decision (issue #1867 comment of 2026-12-13, superseding the
2026-12-01 ``svc-evolution-cadence`` charter) makes the background actor the
user's Workshop Agent: the deterministic ``workspace-agent:<ws>`` principal
(#1037) holding delegated authority for the Workspace that owns the Evolution
work. The delegation is ordinary canonical scope data -- one
``canonical_project_memberships`` row carrying exactly the enumerated
capabilities, written by the Workspace owner. These tests drive the real
paths the decision names: real Project-scope delegation rows, real
``resolve_project_authorization`` (deny-wins), and real canonical admission
through ``create_run``/``require_admitted_actor``.

Decision-table coverage: absent / valid / invalid / foreign / revoked /
admitted-then-failed authority. Every refusal case must spawn no Run and
dispatch no model call; the valid case must yield a canonical Run whose
``actor_principal_id`` is the delegated Workshop Agent principal in the
delegated scope. No actor-injecting autouse fixture, no admission bypass, no
invented principal, no task-service identity reuse: the "valid authority"
case is produced by the delegation mechanism itself.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from services.evolution import (
    EVOLUTION_CADENCE_GRANTS,
    CanonicalEvolutionRunError,
    _EvolutionService,
    evolution_cadence_principal_id,
)
from services.evolution_graph import run_canonical_evolution_cycle

from maistro.capabilities.effect_context import binding_scope_policy, new_in_memory_effect_context
from maistro.capabilities.model_binding_bootstrap import bootstrap_model_bindings
from maistro.capabilities.model_chat import ModelChatEgress
from maistro.capabilities.providers import llm_gateway
from maistro.capabilities.providers.llm_gateway import GatewayEndpoint
from maistro.graph.durable_runs import CanonicalDurableRunStore, InMemoryGraphContinuationStore
from maistro.projects.scope import ProjectMembership
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.providers.registry import InMemoryProviderRegistry
from maistro.providers.router import CostAwareRouter
from maistro.providers.types import ModelMetadata
from maistro.quota.tracker import InMemoryQuotaTracker
from maistro.quota.usage_log import InMemoryUsageLog
from maistro.runs.model import RunStatus
from maistro.runs.store import InMemoryRunStore
from maistro.types.config import ModelBindingConfig
from maistro_evolve.archive import CandidateArchive
from maistro_evolve.benchmarks import ifeval
from maistro_evolve.cycle import EvolutionConfig
from maistro_evolve.diversity import emergency_spawn
from maistro_evolve.harness import EvalHarness
from maistro_evolve.population import PopulationStore
from maistro_evolve.tournament import EloTournament

pytestmark = pytest.mark.contract("behavioral")

WORKSPACE_ID = "ws-evolve"
FOREIGN_WORKSPACE_ID = "ws-elsewhere"


async def _charter(
    scope: InMemoryProjectScopeStore,
    root: Any,
    *,
    workspace_id: str = WORKSPACE_ID,
    grants: set[str] | None = None,
    denies: Iterable[str] = (),
) -> None:
    """Write the owner's charter row through the real membership API.

    This is the authorized mechanism itself (ADR-113026-8c41 mechanics), not
    an actor injection: the actor only exists downstream because this row
    does, and admission still validates it independently.
    """
    await scope.set_membership(
        ProjectMembership(
            workspace_id=workspace_id,
            project_id=root.project_id,
            principal_id=evolution_cadence_principal_id(workspace_id),
            grants=set(EVOLUTION_CADENCE_GRANTS if grants is None else grants),
            denies=set(denies),
        )
    )


@pytest.fixture
async def charter_env(monkeypatch: pytest.MonkeyPatch):
    """The real canonical composition with the charter seam left unwritten.

    Only the gateway transport/corpus are replaced; graph execution, Binding
    bootstrap/resolution, Project scope, canonical admission and Run stores
    are production implementations (same posture as
    test_evolution_model_correlation.py). No charter row exists until a test
    writes one, which is the absent-authority default.
    """
    scope = InMemoryProjectScopeStore()
    root = await scope.create_root(WORKSPACE_ID)
    foreign_root = await scope.create_root(FOREIGN_WORKSPACE_ID)
    declaration = ModelBindingConfig(binding_id="evolve-model", project_id=root.project_id)
    config = SimpleNamespace(
        workspace_id=WORKSPACE_ID, model_bindings=[declaration], litellm_key="scoped-test-key"
    )
    effects = new_in_memory_effect_context(
        policy_evaluator=binding_scope_policy,
        usage_log=InMemoryUsageLog(),
        quota_tracker=InMemoryQuotaTracker(),
    )
    await bootstrap_model_bindings(config, effects)
    registry = InMemoryProviderRegistry(
        models=[
            ModelMetadata(
                name="test-model",
                provider="test-provider",
                cost_per_1k_input=0.5,
                cost_per_1k_output=1.0,
                latency_p50_ms=1,
            )
        ]
    )
    egress = ModelChatEgress(
        effects,
        registry=registry,
        router=CostAwareRouter(registry),
        endpoint=GatewayEndpoint(base_url="http://gateway", api_key="unused-unscoped-key"),
    )
    runs = InMemoryRunStore(project_store=scope)
    owner = SimpleNamespace(
        config=config,
        capability_effects=effects,
        run_store=runs,
        project_scope_store=scope,
        graph_run_store=CanonicalDurableRunStore(runs, InMemoryGraphContinuationStore()),
    )
    monkeypatch.setattr(
        "services.engine.get_engine",
        lambda: SimpleNamespace(
            agent_port=SimpleNamespace(container=owner, governed_egress=egress)
        ),
    )
    monkeypatch.setattr("services.evolution._default_chat_model", lambda: "test-model")
    monkeypatch.setattr(
        ifeval,
        "IFEVAL_SAMPLES",
        [
            {
                "instruction": "Say accepted",
                "rules": [{"type": "exact_match", "value": "accepted"}],
            },
            {
                "instruction": "Say accepted again",
                "rules": [{"type": "exact_match", "value": "accepted"}],
            },
        ],
    )
    calls: list[dict[str, Any]] = []
    body: dict[str, Any] = {
        "model": "test-model-v2",
        "choices": [{"message": {"content": "accepted"}}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8},
    }

    class Response:
        status_code = 200

        def json(self):
            return body

    class Client:
        async def post(self, url, **kwargs):
            calls.append({"url": url, **kwargs})
            return Response()

    @asynccontextmanager
    async def client(**kwargs):
        yield Client()

    monkeypatch.setattr(llm_gateway, "shared_client", client)

    population = PopulationStore()
    genome = emergency_spawn([], 1)[0]
    population.add(genome)
    service = _EvolutionService()
    service._population = population
    service._tournament = EloTournament()
    service._archive = CandidateArchive()
    service._refresh_execution_availability()
    return SimpleNamespace(
        owner=owner,
        scope=scope,
        root=root,
        foreign_root=foreign_root,
        effects=effects,
        calls=calls,
        runs=runs,
        service=service,
        population=population,
        genome=genome,
    )


async def _run_loop_ticks(env: Any, *, ticks: int = 1) -> None:
    """Drive ``run_loop`` through real ticks with the cadence sleep elided.

    The 300-second sleep is wall-clock cadence, not behavior under test; the
    charter resolution, canonical admission and cycle execution on each tick
    are all the production path.
    """
    service: _EvolutionService = env.service
    sleeps = 0

    async def _no_sleep(_: float) -> None:
        nonlocal sleeps
        sleeps += 1
        if sleeps >= ticks + 1:
            service.stop()

    import services.evolution as evo

    original_sleep = evo.asyncio.sleep
    evo.asyncio.sleep = _no_sleep  # type: ignore[assignment]
    try:
        await asyncio.wait_for(service.run_loop(), timeout=120)
    finally:
        evo.asyncio.sleep = original_sleep


@pytest.mark.ac("ADR-113026-8c41/AC-1")
@pytest.mark.ac("ADR-113026-8c41/AC-10")
async def test_absent_charter_yields_no_run_and_honest_cadence_status(charter_env):
    """No charter row: the cadence never attempts admission and says so."""
    env = charter_env
    await _run_loop_ticks(env)
    assert env.runs._runs == {}, "an unchartered cadence must not spawn a Run"
    assert env.calls == [], "an unchartered cadence must not dispatch a model call"
    status = env.service.status()
    assert status["cadence_authorized"] is False
    assert status["cadence_principal"] is None
    assert status["cadence_authority"] == "no agent authority"
    assert status["cadence_authority_reason"] is not None
    # Manual readiness is independent of the background charter (#1867
    # deliverable 3): engine + domain state stay executable.
    assert status["execution_available"] is True


@pytest.mark.ac("ADR-113026-8c41/AC-2")
@pytest.mark.ac("ADR-113026-8c41/AC-10")
async def test_foreign_scope_charter_yields_no_run(charter_env):
    """A charter in a foreign Workspace does not travel to this one."""
    env = charter_env
    await _charter(env.scope, env.foreign_root, workspace_id=FOREIGN_WORKSPACE_ID)
    await _run_loop_ticks(env)
    assert env.runs._runs == {}, "a foreign-scope charter must not spawn a Run"
    assert env.calls == []
    status = env.service.status()
    assert status["cadence_authorized"] is False
    assert status["cadence_authority"] == "no agent authority"
    assert WORKSPACE_ID in str(status["cadence_authority_reason"])


@pytest.mark.ac("ADR-113026-8c41/AC-3")
async def test_incomplete_charter_names_the_missing_grant(charter_env):
    """A charter missing one enumerated capability is refused, naming it."""
    env = charter_env
    incomplete = set(EVOLUTION_CADENCE_GRANTS) - {"binding.invoke(model.chat)"}
    await _charter(env.scope, env.root, grants=incomplete)
    await _run_loop_ticks(env)
    assert env.runs._runs == {}
    assert env.calls == []
    reason = env.service.status()["cadence_authority_reason"]
    assert env.service.status()["cadence_authorized"] is False
    assert "binding.invoke(model.chat)" in reason


@pytest.mark.ac("ADR-113026-8c41/AC-4")
async def test_denied_grant_overrides_an_apparent_charter(charter_env):
    """Deny-wins: a deny row on one capability voids the charter."""
    env = charter_env
    await _charter(env.scope, env.root, denies={"evolution.domain.write"})
    await _run_loop_ticks(env)
    assert env.runs._runs == {}
    assert env.calls == []
    status = env.service.status()
    assert status["cadence_authorized"] is False
    assert "evolution.domain.write" in status["cadence_authority_reason"]


@pytest.mark.ac("ADR-113026-8c41/AC-5")
@pytest.mark.ac("ADR-113026-8c41/AC-10")
async def test_valid_charter_admits_a_canonical_run_with_chartered_provenance(charter_env):
    """The chartered tick admits one canonical Run owned by the chartered
    principal in the chartered workspace -- the same production seam the
    cadence tick calls (``run_loop`` forwarding itself is pinned by the
    revocation test's spy, which must not patch cadence sleeps around a real
    cycle: the executor's lease heartbeat/backoff spins on elided delays)."""
    env = charter_env
    await _charter(env.scope, env.root)
    service: _EvolutionService = env.service
    actor, reason = await service._resolve_cadence_actor()
    assert actor == evolution_cadence_principal_id(WORKSPACE_ID) and reason is None
    service._record_cadence_authority(actor, reason)
    run_id = await service._run_one_cycle(actor_principal_id=actor)
    assert service.cycle_count == 1
    assert run_id is not None
    run = await env.runs.get_run(run_id)
    assert run is not None
    assert run.status is RunStatus.COMPLETED
    assert run.actor_principal_id == evolution_cadence_principal_id(WORKSPACE_ID)
    assert run.workspace_id == WORKSPACE_ID
    status = service.status()
    assert status["cadence_authorized"] is True
    assert status["cadence_authority"] == "agent-authorized"
    assert status["cadence_principal"] == evolution_cadence_principal_id(WORKSPACE_ID)
    assert status["cadence_authority_reason"] is None


@pytest.mark.ac("ADR-113026-8c41/AC-6")
async def test_revoked_charter_stops_the_cadence_at_the_next_tick(charter_env):
    """Revocation between ticks fails the next tick closed and stops the
    cadence with an honest reason (decision-table row 5)."""
    env = charter_env
    await _charter(env.scope, env.root)
    service: _EvolutionService = env.service
    seen_actors: list[str | None] = []

    async def _first_tick_revokes(
        self_, *, actor_principal_id: str | None = None, rejection_correction: str = ""
    ) -> str:
        seen_actors.append(actor_principal_id)
        await env.scope.remove_membership(
            env.root.project_id, principal_id=evolution_cadence_principal_id(WORKSPACE_ID)
        )
        return "run-revoked-mid-cadence"

    import services.evolution as evo

    # Elide the 300s cadence sleep but keep it a real suspension point: if a
    # tick stub ever mismatches run_loop's seam and the loop spins in its
    # except arm, asyncio.wait_for below must still be able to preempt it
    # (the #2315 CI-hang class).
    original_sleep = evo.asyncio.sleep

    async def _no_sleep(_: float) -> None:
        await original_sleep(0)

    monkeypatch_sleep = _no_sleep
    evo.asyncio.sleep = monkeypatch_sleep  # type: ignore[assignment]
    original_cycle = _EvolutionService._run_one_cycle
    _EvolutionService._run_one_cycle = _first_tick_revokes  # type: ignore[assignment]
    try:
        await asyncio.wait_for(service.run_loop(), timeout=30)
    finally:
        evo.asyncio.sleep = original_sleep
        _EvolutionService._run_one_cycle = original_cycle  # type: ignore[assignment]
    assert seen_actors == [evolution_cadence_principal_id(WORKSPACE_ID)], (
        "exactly one chartered tick; the revoked second tick must not admit"
    )
    assert service._running is True, "the lifecycle flag survives; the cadence loop is what stopped"
    status = service.status()
    assert status["cadence_authorized"] is False
    assert "missing or denied grant" in str(status["cadence_authority_reason"])


@pytest.mark.ac("ADR-113026-8c41/AC-7")
async def test_admitted_run_failure_remains_a_run_failure(charter_env):
    """An admitted Run that later fails stays a Run failure with the
    chartered provenance intact; authority and manual availability are
    unchanged (decision-table final row)."""
    env = charter_env
    await _charter(env.scope, env.root)
    service: _EvolutionService = env.service
    actor, reason = await service._resolve_cadence_actor()
    assert actor == evolution_cadence_principal_id(WORKSPACE_ID) and reason is None
    service._record_cadence_authority(actor, reason)
    # The charter does not manufacture model authority: revoking the binding
    # fails the admitted Run at the model effect, a real executor failure.
    await env.effects.bindings.revoke("evolve-model")
    with pytest.raises(CanonicalEvolutionRunError):
        await service._run_one_cycle(actor_principal_id=actor)
    run_id = service.last_run_id
    assert run_id is not None
    run = await env.runs.get_run(run_id)
    assert run is not None
    assert run.status is RunStatus.FAILED
    assert run.actor_principal_id == evolution_cadence_principal_id(WORKSPACE_ID)
    honest = service.status()
    assert honest["last_run_status"] == RunStatus.FAILED.value
    assert honest["last_error"] is not None
    # The failure is the Run's, not the engine's or the charter's: honest
    # status keeps manual readiness and cadence authority as they were.
    assert service.execution_available is True
    status = service.status()
    assert status["cadence_authorized"] is True
    assert status["availability"] == "executable"


@pytest.mark.ac("ADR-113026-8c41/AC-8")
async def test_manual_actor_stays_usable_without_a_background_charter(charter_env):
    """A valid manual request actor admits a Run while no background charter
    exists: the two provenance sources are independent (#1867 deliverable 3)."""
    env = charter_env
    record = await run_canonical_evolution_cycle(
        population=env.population,
        tournament=env.service._tournament,
        archive=env.service._archive,
        config=EvolutionConfig(
            population_size=1,
            eval_batch_size=1,
            cull_pct=0,
            breed_pct=0,
            self_improve=False,
            target_benchmarks=["proxy_ifeval"],
        ),
        harness=EvalHarness(benchmark_fidelity="proxy"),
        llm_call=env.service.build_llm_call(),
        container=env.owner,
        actor_principal_id="human-request-actor",
    )
    assert record.run.status is RunStatus.COMPLETED
    assert record.run.actor_principal_id == "human-request-actor"
    # And the cadence is still honestly unchartered for the same deployment.
    await _run_loop_ticks(env)
    assert env.service.status()["cadence_authorized"] is False
    assert env.runs._runs[record.run_id].actor_principal_id == "human-request-actor"


# Decision-table row "charter unresolvable": every way the charter read itself
# can fail is a fail-closed refusal that names the failure -- never a fallback
# actor, never an admission attempt, never a Run. Pinned one failure point per
# test, each through ``run_loop`` so the "cadence does not start" half of the
# row is proven alongside the refusal reason.


@pytest.mark.ac("ADR-113026-8c41/AC-9")
async def test_unresolvable_charter_without_a_workspace_refuses_fail_closed(
    charter_env, monkeypatch
):
    """The owner Container carries a scope store but no Workspace, so no
    charter can be scoped to one.

    (A Container with no scope store at all never reaches the charter read:
    ``canonical_execution_owner`` refuses it one level earlier as an
    *availability* answer, so it is the engine-unavailable row, not this one.)
    """
    env = charter_env
    monkeypatch.setattr(env.owner.config, "workspace_id", "")
    service: _EvolutionService = env.service
    actor, reason = await service._resolve_cadence_actor()
    assert actor is None
    assert reason is not None and "workspace or project scope store is unavailable" in reason
    await _run_loop_ticks(env)
    assert env.runs._runs == {}, "an unresolvable charter must not spawn a Run"
    assert env.calls == [], "an unresolvable charter must not dispatch a model call"
    status = service.status()
    assert status["cadence_authorized"] is False
    assert status["cadence_principal"] is None
    assert "scope store is unavailable" in str(status["cadence_authority_reason"])
    # The refusal is the charter's, not the engine's: manual readiness stands.
    assert status["execution_available"] is True


@pytest.mark.ac("ADR-113026-8c41/AC-9")
async def test_unresolvable_charter_scope_lookup_failure_refuses_fail_closed(
    charter_env, monkeypatch
):
    """The scope store fails while reading the Root Project for this Workspace."""
    env = charter_env
    service: _EvolutionService = env.service

    async def _offline(workspace_id: str, **_: Any) -> Any:
        raise RuntimeError("scope store offline")

    monkeypatch.setattr(env.scope, "root_for_workspace", _offline)
    actor, reason = await service._resolve_cadence_actor()
    assert actor is None, "a failed charter read must never yield a fallback actor"
    assert reason is not None and "could not be resolved" in reason
    assert "RuntimeError" in reason
    await _run_loop_ticks(env)
    assert env.runs._runs == {}
    assert env.calls == []
    status = service.status()
    assert status["cadence_authorized"] is False
    assert "could not be resolved" in str(status["cadence_authority_reason"])
    assert status["execution_available"] is True


@pytest.mark.ac("ADR-113026-8c41/AC-9")
async def test_unresolvable_charter_authorization_failure_refuses_fail_closed(
    charter_env, monkeypatch
):
    """The charter row exists, but the deny-wins authorization read over it
    fails: an apparently valid charter is still refused, not trusted."""
    env = charter_env
    await _charter(env.scope, env.root)
    service: _EvolutionService = env.service

    async def _broken(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("authorization read offline")

    monkeypatch.setattr("maistro.projects.authorization.resolve_project_authorization", _broken)
    actor, reason = await service._resolve_cadence_actor()
    assert actor is None, "an unprovable charter must never yield an actor"
    assert reason is not None and "could not be resolved" in reason
    await _run_loop_ticks(env)
    assert env.runs._runs == {}
    assert env.calls == []
    status = service.status()
    assert status["cadence_authorized"] is False
    assert "RuntimeError" in str(status["cadence_authority_reason"])
    assert status["execution_available"] is True
