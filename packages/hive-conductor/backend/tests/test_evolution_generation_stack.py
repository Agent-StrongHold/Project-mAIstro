"""#2870: stacked dependent Evolution generations and cascading approval.

The owner decision (issue #1867 comment of 2026-12-13) makes Evolution
generations dependent canonical Runs -- run 2 depends on run 1, run 3 depends
on run 2 -- surfacing to the human as one stacked decision decided against the
shared decision stream (#2828). These tests drive the real paths: real
canonical admission (``create_run`` through the same seam the cycle functions
use, and the real ``run_canonical_evolution_cycle`` for the dependency edge),
the real decision stream (first-wins records, audit, corrections), the real
service gate inside ``run_loop``, and the real Attention projection.

Decision-table coverage: approve all approves the whole stack; approve a
prefix leaves the rest pending; a denial auto-denies every undecided
descendant and leaves ancestors unchanged; a node with an undecided parent
cannot be approved; the first decision wins; the rejection reason reaches the
Agent as a correction; the cadence does not tick into a pending stack and
continues only after the human decides. No admission bypass, no invented
principal, no actor-injecting fixture: Runs exist because canonical admission
created them.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from services.evolution import (
    EVOLUTION_CADENCE_GRANTS,
    EvolutionServiceNotStarted,
    _EvolutionService,
    evolution_cadence_principal_id,
)
from services.evolution_generations import GENERATION_DECISION_KIND
from services.evolution_graph import run_canonical_evolution_cycle

from maistro.capabilities.effect_context import binding_scope_policy, new_in_memory_effect_context
from maistro.capabilities.model_binding_bootstrap import bootstrap_model_bindings
from maistro.capabilities.model_chat import ModelChatEgress
from maistro.capabilities.providers import llm_gateway
from maistro.capabilities.providers.llm_gateway import GatewayEndpoint
from maistro.fleet_comms.decision_stream import DecisionStreamRegistry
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
_NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)

_CYCLE_CONFIG = EvolutionConfig(
    population_size=1,
    eval_batch_size=1,
    cull_pct=0,
    breed_pct=0,
    self_improve=False,
    target_benchmarks=["proxy_ifeval"],
)


async def _delegate(scope: InMemoryProjectScopeStore, root: Any) -> None:
    """Write the owner's delegation row: the Workshop Agent's authority (#2870)."""
    await scope.set_membership(
        ProjectMembership(
            workspace_id=WORKSPACE_ID,
            project_id=root.project_id,
            principal_id=evolution_cadence_principal_id(WORKSPACE_ID),
            grants=set(EVOLUTION_CADENCE_GRANTS),
        )
    )


@pytest.fixture
async def stack_env(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Any]:
    """The real canonical composition with the delegation left unwritten.

    Same posture as test_evolution_cadence_charter.py: real Project scope,
    real canonical admission and Run stores, real decision stream; only the
    gateway transport/corpus are replaced. A fresh DecisionStreamRegistry is
    installed per test so stack decisions never leak between tests.
    """
    scope = InMemoryProjectScopeStore()
    root = await scope.create_root(WORKSPACE_ID)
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
            agent_port=SimpleNamespace(container=owner, governed_egress=egress),
            # Attention's failed-run projection tolerates no canonical reader
            # (honest unavailable flag); this fixture pins no Run reads there.
            run_reader=None,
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
            return Response()

    @asynccontextmanager
    async def client(**kwargs):
        yield Client()

    monkeypatch.setattr(llm_gateway, "shared_client", client)

    decision_registry = DecisionStreamRegistry()
    monkeypatch.setattr(
        "services.evolution_generations.get_decision_registry", lambda: decision_registry
    )

    population = PopulationStore()
    genome = emergency_spawn([], 1)[0]
    population.add(genome)
    service = _EvolutionService()
    service._population = population
    service._tournament = EloTournament()
    service._archive = CandidateArchive()
    service._refresh_execution_availability()
    yield SimpleNamespace(
        owner=owner,
        scope=scope,
        root=root,
        effects=effects,
        runs=runs,
        service=service,
        population=population,
        genome=genome,
        decisions=decision_registry,
    )


async def _admit_generation(env: Any, *, cycle_number: int, parent_run_id: str | None) -> Any:
    """Admit one stacked generation through real canonical admission.

    Same seam the cycle functions call (``owner.run_store.create_run``) with
    the same evolve provenance the cadence stamps, so the stack under test is
    built from real canonical Runs -- never a parallel ledger.
    """
    from services.evolution_graph import _build_graph

    project = await env.owner.project_scope_store.root_for_workspace(WORKSPACE_ID)
    graph = _build_graph(
        workspace_id=WORKSPACE_ID,
        project_id=project.project_id,
        population=env.population,
        config=EvolutionConfig(population_size=1, eval_batch_size=1),
        membership_ids=[env.genome.id],
    )
    return await env.owner.run_store.create_run(
        graph,
        parent_run_id=parent_run_id,
        actor_principal_id=evolution_cadence_principal_id(WORKSPACE_ID),
        provenance={
            "admission_source": "evolve",
            "product": "evolve",
            "cycle_number": cycle_number,
            "evolve_parent_run_id": parent_run_id,
            **(
                {
                    "post_terminal_child": {
                        "parent_run_id": parent_run_id,
                        "relation": "evolve-generation",
                    }
                }
                if parent_run_id is not None
                else {}
            ),
        },
        initial_status=RunStatus.QUEUED,
    )


async def _set_newest(env: Any, run: Any) -> None:
    env.service._last_run_id = run.run_id
    env.service._last_run_status = run.status


@pytest.mark.ac("#2870/generations-edge")
async def test_generations_link_by_the_canonical_dependency_edge(stack_env):
    """Generation 2 is admitted as a canonical child of generation 1's Run.

    Proven on the real cycle path: two real ``run_canonical_evolution_cycle``
    admissions, the second carrying the first's run id on the canonical
    ``parent_run_id`` edge and in provenance, and the derived stack listing
    both in order.
    """
    env = stack_env
    await _delegate(env.scope, env.root)
    service: _EvolutionService = env.service
    actor, reason = await service._resolve_cadence_actor()
    assert actor == evolution_cadence_principal_id(WORKSPACE_ID) and reason is None
    first = await run_canonical_evolution_cycle(
        population=env.population,
        tournament=service._tournament,
        archive=service._archive,
        config=_CYCLE_CONFIG,
        harness=EvalHarness(benchmark_fidelity="proxy"),
        llm_call=service.build_llm_call(),
        container=env.owner,
        actor_principal_id=actor,
        cycle_number=1,
    )
    second = await run_canonical_evolution_cycle(
        population=env.population,
        tournament=service._tournament,
        archive=service._archive,
        config=_CYCLE_CONFIG,
        harness=EvalHarness(benchmark_fidelity="proxy"),
        llm_call=service.build_llm_call(),
        container=env.owner,
        actor_principal_id=actor,
        cycle_number=2,
        parent_run_id=first.run_id,
    )
    assert second.run.parent_run_id == first.run_id, (
        "generation 2 must carry the canonical dependency edge to generation 1"
    )
    assert second.run.provenance["evolve_parent_run_id"] == first.run_id
    assert first.run.provenance["evolve_parent_run_id"] is None
    await _set_newest(env, second.run)
    snapshot = await service.generation_stack_snapshot()
    assert [node["run_id"] for node in snapshot] == [first.run_id, second.run_id]
    assert snapshot[1]["parent_run_id"] == first.run_id


@pytest.mark.ac("#2870/approve-all")
async def test_approve_all_approves_the_whole_stack(stack_env):
    """Approve all approves every undecided generation; the Agent continues."""
    env = stack_env
    run1 = await _admit_generation(env, cycle_number=1, parent_run_id=None)
    run2 = await _admit_generation(env, cycle_number=2, parent_run_id=run1.run_id)
    run3 = await _admit_generation(env, cycle_number=3, parent_run_id=run2.run_id)
    await _set_newest(env, run3)
    service: _EvolutionService = env.service
    stack = await service.approve_all_generations(decider="human-owner")
    assert [(node["run_id"], node["decision"]) for node in stack] == [
        (run1.run_id, "approved"),
        (run2.run_id, "approved"),
        (run3.run_id, "approved"),
    ]
    # One durable canonical decision record per ask, with audit, on the
    # shared stream (#2828) -- not a private ledger.
    audit_kinds = {event.event_type for event in env.decisions.audit_events()}
    assert "decision_recorded" in audit_kinds
    gate_open, gate_reason, _correction = await service._generation_stack_state()
    assert gate_open and gate_reason is None


@pytest.mark.ac("#2870/approve-prefix")
async def test_approve_prefix_leaves_the_descendant_pending(stack_env):
    """Approve 1, 2 approves a prefix; run 3 stays pending until its parent."""
    env = stack_env
    run1 = await _admit_generation(env, cycle_number=1, parent_run_id=None)
    run2 = await _admit_generation(env, cycle_number=2, parent_run_id=run1.run_id)
    run3 = await _admit_generation(env, cycle_number=3, parent_run_id=run2.run_id)
    await _set_newest(env, run3)
    service: _EvolutionService = env.service
    await service.decide_generation(run1.run_id, approved=True, decider="human-owner")
    await service.decide_generation(run2.run_id, approved=True, decider="human-owner")
    snapshot = await service.generation_stack_snapshot()
    assert [node["decision"] for node in snapshot] == ["approved", "approved", None]
    assert snapshot[2]["run_id"] == run3.run_id and snapshot[2]["pending"] is True
    gate_open, gate_reason, _correction = await service._generation_stack_state()
    assert gate_open is False
    assert "pending approval" in str(gate_reason)


@pytest.mark.ac("#2870/deny-cascade")
async def test_deny_cascades_downward_and_leaves_ancestors_approved(stack_env):
    """Deny 2 auto-denies run 3 and every descendant; run 1 stays approved.

    Each auto-denied descendant carries the rejection reason as the
    correction the Agent's next cycle consumes (#2870, #2828).
    """
    env = stack_env
    run1 = await _admit_generation(env, cycle_number=1, parent_run_id=None)
    run2 = await _admit_generation(env, cycle_number=2, parent_run_id=run1.run_id)
    run3 = await _admit_generation(env, cycle_number=3, parent_run_id=run2.run_id)
    await _set_newest(env, run3)
    service: _EvolutionService = env.service
    # The prefix was approved first ("Approve 1"), then the human denies 2.
    await service.decide_generation(run1.run_id, approved=True, decider="human-owner")
    stack = await service.decide_generation(
        run2.run_id, approved=False, decider="human-owner", reason="wrong direction"
    )
    assert [(node["run_id"], node["decision"]) for node in stack] == [
        (run1.run_id, "approved"),
        (run2.run_id, "rejected"),
        (run3.run_id, "rejected"),
    ]
    # The rejection reason reaches the Agent as the correction (#2828).
    record = env.decisions.get_decision(GENERATION_DECISION_KIND, run3.run_id, "3")
    assert record is not None and record.outcome == "rejected"
    assert "wrong direction" in record.reason
    status = service.status()
    assert status["generation_correction"] is not None


@pytest.mark.ac("#2870/undecided-parent")
async def test_node_with_undecided_parent_cannot_be_approved(stack_env):
    """A generation is approvable only if every ancestor is approved."""
    env = stack_env
    run1 = await _admit_generation(env, cycle_number=1, parent_run_id=None)
    run2 = await _admit_generation(env, cycle_number=2, parent_run_id=run1.run_id)
    await _set_newest(env, run2)
    service: _EvolutionService = env.service
    with pytest.raises(ValueError, match="not approvable"):
        await service.decide_generation(run2.run_id, approved=True, decider="human-owner")
    # Nothing was recorded: the refused approval left no decision behind.
    snapshot = await service.generation_stack_snapshot()
    assert [node["decision"] for node in snapshot] == [None, None]


@pytest.mark.ac("#2870/first-decision-wins")
async def test_first_decision_wins_on_a_generation_ask(stack_env):
    """A decided generation refuses re-decision: the first outcome stands."""
    env = stack_env
    run1 = await _admit_generation(env, cycle_number=1, parent_run_id=None)
    await _set_newest(env, run1)
    service: _EvolutionService = env.service
    await service.decide_generation(
        run1.run_id, approved=True, decider="human-owner", reason="keep going"
    )
    with pytest.raises(ValueError, match="already decided"):
        await service.decide_generation(
            run1.run_id, approved=False, decider="human-owner", reason="changed my mind"
        )
    snapshot = await service.generation_stack_snapshot()
    assert snapshot[0]["decision"] == "approved"


@pytest.mark.ac("#2870/cadence-holds")
async def test_cadence_holds_on_a_pending_stack_and_continues_after_approval(stack_env):
    """No tick into a pending stack; the human's decision resumes the cadence.

    Drives the real ``run_loop``: generation 1 completes through the real
    cycle path, the next tick holds with an honest ``generation_gate`` and
    admits nothing, approve-all opens the gate, and the following tick admits
    generation 2 as a canonical child of generation 1.
    """
    env = stack_env
    await _delegate(env.scope, env.root)
    service: _EvolutionService = env.service
    actor, _reason = await service._resolve_cadence_actor()
    assert actor is not None
    first_run_id = await service._run_one_cycle(actor_principal_id=actor)
    assert first_run_id is not None

    import services.evolution as evo

    # Elide only the cadence loop's own 300-second sleep: the shim is bound
    # on the evo module, so the executor's real lease heartbeats/backoffs
    # keep their wall-clock behavior (the AC-6 spy convention in
    # test_evolution_cadence_charter.py: never elide sleeps around a real
    # cycle's executor).
    real_sleep = asyncio.sleep

    class _CadenceClock:
        def __getattr__(self, name: str):
            return getattr(asyncio, name)

        @staticmethod
        async def sleep(delay: float, *args: Any, **kwargs: Any) -> None:
            await real_sleep(0.001 if delay >= 300 else delay)

    sleeps = 0
    original_module_asyncio = evo.asyncio

    async def _clock_sleep(delay: float, *args: Any, **kwargs: Any) -> None:
        nonlocal sleeps
        sleeps += 1
        if sleeps == 2:
            # The human decides the pending stack between ticks.
            await service.approve_all_generations(decider="human-owner")
        if sleeps >= 3:
            service.stop()
        await real_sleep(0.001)

    _CadenceClock.sleep = staticmethod(_clock_sleep)  # type: ignore[method-assign]
    evo.asyncio = _CadenceClock()  # type: ignore[assignment]
    try:
        await asyncio.wait_for(service.run_loop(), timeout=120)
    finally:
        evo.asyncio = original_module_asyncio

    runs = list(env.runs._runs.values())
    assert len(runs) == 2, "the held tick must not admit; the resumed tick admits exactly one"
    second = next(run for run in runs if run.run_id != first_run_id)
    assert second.parent_run_id == first_run_id
    status = service.status()
    assert status["generation_gate"] is None
    assert status["cadence_authorized"] is True
    assert service.cycle_count == 2


@pytest.mark.ac("#2870/rejection-starts-fresh-chain")
async def test_rejection_starts_a_fresh_approval_chain(stack_env):
    """A denial does not poison the next generation's approvability.

    After generation 1 is rejected, the next cycle must admit a fresh root
    (no ``parent_run_id`` into the rejected Run), so it is approvable on its
    own chain — otherwise an immutable rejected ancestor would make every
    future generation permanently unapprovable (Codex review, #2870).
    """
    env = stack_env
    await _delegate(env.scope, env.root)
    service: _EvolutionService = env.service
    actor, _reason = await service._resolve_cadence_actor()
    assert actor is not None

    first_run_id = await service._run_one_cycle(actor_principal_id=actor)
    assert first_run_id is not None
    denied = await service.decide_generation(
        first_run_id, approved=False, decider="human-owner", reason="not good enough"
    )
    assert denied[0]["decision"] == "rejected"

    second_run_id = await service._run_one_cycle(actor_principal_id=actor)
    assert second_run_id != first_run_id
    from services.evolution_generations import GenerationStack

    store = env.owner.run_store
    stack = GenerationStack(run_reader=store.get_run)
    nodes = await stack.nodes(newest_run_id=second_run_id)
    assert [node.run_id for node in nodes] == [second_run_id], (
        "the post-denial generation roots a fresh chain, not the rejected Run"
    )
    assert nodes[0].parent_run_id is None
    assert nodes[0].approvable and nodes[0].pending
    approved = await service.decide_generation(second_run_id, approved=True, decider="human-owner")
    assert approved[0]["decision"] == "approved"
    # The fresh chain no longer carries the old denial as a pending correction.
    assert service._generation_correction is None


@pytest.mark.ac("#2870/generation-head-recovery")
async def test_pending_stack_survives_a_process_restart(stack_env):
    """A completed generation awaiting approval outlives the process.

    ``_last_run_id`` is process memory; the pending human decision is durable
    canonical state. A restarted service (empty head) must recover the newest
    completed evolve Run from the canonical store — not the first one ever
    completed, which ``list_by_status``'s oldest-first page would name — so
    the stack still surfaces for decision and still holds the cadence gate
    (#2870 review).
    """
    env = stack_env
    run1 = await _admit_generation(env, cycle_number=1, parent_run_id=None)
    await env.runs.transition_run(run1.run_id, RunStatus.RUNNING)
    await env.runs.transition_run(run1.run_id, RunStatus.COMPLETED)
    run2 = await _admit_generation(env, cycle_number=2, parent_run_id=run1.run_id)
    await env.runs.transition_run(run2.run_id, RunStatus.RUNNING)
    await env.runs.transition_run(run2.run_id, RunStatus.COMPLETED)
    await _set_newest(env, run2)
    service: _EvolutionService = env.service
    pending = await service.pending_generation_stack()
    assert [node["run_id"] for node in pending] == [run1.run_id, run2.run_id]

    # The restart: the in-memory head is gone, the durable stack is not.
    service._last_run_id = None
    pending_after = await service.pending_generation_stack()
    assert [node["run_id"] for node in pending_after] == [run1.run_id, run2.run_id], (
        "the recovered head is the newest completed evolve Run, not the oldest"
    )
    assert service.last_run_id == run2.run_id


@pytest.mark.ac("#2870/rejected-head-not-resurrected")
async def test_a_rejected_head_is_not_resurrected_after_a_restart(stack_env):
    """A denial ends the chain permanently, including across a restart.

    The rejection decided every node, so the gate reopens; resurrecting the
    denied Run as the generation head would attach the next generation under
    an immutable rejection and make it unapprovable forever. Recovery must
    answer ``None`` so the next cycle roots a fresh chain (#2870).
    """
    env = stack_env
    await _delegate(env.scope, env.root)
    service: _EvolutionService = env.service
    run1 = await _admit_generation(env, cycle_number=1, parent_run_id=None)
    await env.runs.transition_run(run1.run_id, RunStatus.RUNNING)
    await env.runs.transition_run(run1.run_id, RunStatus.COMPLETED)
    await _set_newest(env, run1)
    denied = await service.decide_generation(run1.run_id, approved=False, decider="human-owner")
    assert denied[0]["decision"] == "rejected"
    # decide_generation cleared the in-memory head; the recovery seam — the
    # same one a restarted process consults — must refuse to resurrect the
    # denied Run, leaving no stack and no head to extend.
    assert service.last_run_id is None
    assert await service.pending_generation_stack() == []
    assert service.last_run_id is None


@pytest.mark.ac("#2870/rejection-correction-input")
async def test_rejection_correction_rides_the_next_generation_provenance(stack_env):
    """A rejection's correction is the next generation's declared input.

    The denial reason is not just a status string: the next cycle carries it
    as a declared, durable cycle input (``evolve_rejection_correction``) so
    the generation the Agent plans reflects the corrective feedback (#2870
    review). Pinned on the same ``_run_one_cycle`` seam ``run_loop`` ticks
    through with the recorded correction.
    """
    env = stack_env
    await _delegate(env.scope, env.root)
    service: _EvolutionService = env.service
    actor, _reason = await service._resolve_cadence_actor()
    assert actor is not None
    first = await service._run_one_cycle(actor_principal_id=actor)
    denied = await service.decide_generation(
        first, approved=False, decider="human-owner", reason="avoid the eval-dodge prompt"
    )
    assert denied[0]["decision"] == "rejected"
    second = await service._run_one_cycle(
        actor_principal_id=actor,
        rejection_correction=service._generation_correction or "",
    )
    run = await env.runs.get_run(second)
    assert run is not None
    assert run.provenance["evolve_rejection_correction"] == "avoid the eval-dodge prompt"


@pytest.mark.ac("#2870/attention-one-decision")
async def test_attention_surfaces_the_pending_stack_as_one_decision(
    stack_env, monkeypatch: pytest.MonkeyPatch
):
    """The undecided stack surfaces as one Needs-you item, not N asks (#2828)."""
    from services.attention import list_attention
    from services.workspace_authority import create_workspace

    env = stack_env
    workspace = await create_workspace(
        creator_user_id="human-owner",
        name="Evolution stack",
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    # Attention reads through the one evolution service seam; the fixture's
    # real service (real canonical Runs, real decision stream) is that seam.
    monkeypatch.setattr("services.evolution.get_evolution_service", lambda: env.service)
    # The stack projects only into the Evolution service's own workspace
    # (workspace-scoping review fix); point the canonical owner — and thus
    # the service's workspace_id — at the workspace the test reads Attention
    # from.
    env.owner.config.workspace_id = workspace.id

    run1 = await _admit_generation(env, cycle_number=1, parent_run_id=None)
    run2 = await _admit_generation(env, cycle_number=2, parent_run_id=run1.run_id)
    await _set_newest(env, run2)
    service: _EvolutionService = env.service

    body = await list_attention("human-owner", workspace.id, now=_NOW)
    assert body is not None
    stack_items = [
        item for item in body["items"] if item["source_kind"] == "evolve_generation_stack"
    ]
    assert len(stack_items) == 1, "one stack is one decision"
    item = stack_items[0]
    assert item["workspace_id"] == workspace.id
    assert item["attention_class"] == "queued"
    evidence = item["evidence"]
    assert [entry["run_id"] for entry in evidence["pending"]] == [run1.run_id, run2.run_id]
    assert evidence["approve_href"].endswith(f"/generations/{run1.run_id}/approve")
    assert evidence["approves_href"].endswith("/generations/approve-all")
    # After the human approves the stack, the ask leaves Attention.
    await service.approve_all_generations(decider="human-owner")
    body = await list_attention("human-owner", workspace.id, now=_NOW)
    assert body is not None
    assert [
        item for item in body["items"] if item["source_kind"] == "evolve_generation_stack"
    ] == []


# --- The decision routes: the recording surface the human clicks ---------


class _StackServiceDouble:
    """Only the generation seams the routes call, with honest failures."""

    def __init__(self, outcome: Any) -> None:
        self._outcome = outcome
        self.calls: list[dict[str, Any]] = []

    async def decide_generation(self, run_id: str, **kwargs: Any) -> Any:
        self.calls.append({"seam": "decide", "run_id": run_id, **kwargs})
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome

    async def approve_all_generations(self, **kwargs: Any) -> Any:
        self.calls.append({"seam": "approve_all", **kwargs})
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome

    async def generation_stack_snapshot(self) -> list[dict[str, Any]]:
        return self._outcome if not isinstance(self._outcome, Exception) else []


def _route_client(monkeypatch: pytest.MonkeyPatch, service: Any | None) -> Any:
    """The evolution router under a middleware that authenticates a human."""
    import services.evolution as evolution_module
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routes.evolution import router

    def _missing() -> Any:
        raise EvolutionServiceNotStarted()

    monkeypatch.setattr(
        evolution_module,
        "get_evolution_service",
        (lambda: service) if service is not None else _missing,
        raising=False,
    )
    app = FastAPI()
    app.include_router(router, prefix="/v1/evolution")

    @app.middleware("http")
    async def _authenticate(request: Any, call_next: Any) -> Any:
        actor = request.headers.get("x-test-actor")
        if actor:
            request.state.user_id = actor
        return await call_next(request)

    return TestClient(app)


@pytest.mark.ac("#2870/generation-routes")
async def test_generation_decision_routes_require_an_actor_and_map_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """403 anonymous, 404 unknown run, 409 already-decided, 200 decided echo."""
    from routes.evolution import router  # noqa: F401 - imported for route table sanity

    decided = [{"run_id": "run-1", "decision": "approved"}]
    service = _StackServiceDouble(decided)
    client = _route_client(monkeypatch, service)

    # An anonymous click is refused, never recorded unattributed.
    assert client.post("/v1/evolution/generations/run-1/approve").status_code == 403
    assert service.calls == []

    ok = client.post(
        "/v1/evolution/generations/run-1/approve",
        headers={"x-test-actor": "human-owner"},
    )
    assert ok.status_code == 200
    assert ok.json()["decided_by"] == "human-owner"
    assert service.calls[-1]["approved"] is True

    service2 = _StackServiceDouble(KeyError("unknown generation run 'run-x'"))
    client2 = _route_client(monkeypatch, service2)
    assert (
        client2.post(
            "/v1/evolution/generations/run-x/approve",
            headers={"x-test-actor": "human-owner"},
        ).status_code
        == 404
    )

    service3 = _StackServiceDouble(
        ValueError("generation 'run-1' was already decided; the first decision wins")
    )
    client3 = _route_client(monkeypatch, service3)
    assert (
        client3.post(
            "/v1/evolution/generations/run-1/approve",
            headers={"x-test-actor": "human-owner"},
        ).status_code
        == 409
    )

    # Deny cascade over the same recording surface.
    service4 = _StackServiceDouble(decided)
    client4 = _route_client(monkeypatch, service4)
    denied = client4.post(
        "/v1/evolution/generations/run-2/reject",
        headers={"x-test-actor": "human-owner"},
    )
    assert denied.status_code == 200
    assert service4.calls[-1]["approved"] is False


@pytest.mark.ac("#2870/generation-routes")
async def test_approve_all_route_and_unstarted_stack_listing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Approve-all is one route action over the stack; an unstarted service lists none."""
    service = _StackServiceDouble([{"run_id": "run-1", "decision": "approved"}])
    client = _route_client(monkeypatch, service)
    ok = client.post(
        "/v1/evolution/generations/approve-all",
        headers={"x-test-actor": "human-owner"},
    )
    assert ok.status_code == 200
    assert ok.json()["approved_by"] == "human-owner"

    # An evolution service that has not started contributes no stack rows.
    empty_client = _route_client(monkeypatch, None)
    assert empty_client.get("/v1/evolution/generations").json() == []
