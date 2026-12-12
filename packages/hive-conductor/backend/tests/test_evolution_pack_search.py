"""Canonical execution of the evidence-gated pack search (#2829, M3-E).

The mapping under test: one pack-search cycle is ONE canonical Run whose
NodeRuns are propose → evaluate (per trial slot) → promote, published exactly
once under the shared ``(workspace_id, effect_kind, node_run_id, benchmark)``
key, with the promotion gated on a matching eval hash and preferred
promotions gated on a recorded human approval. Restart + replay reconstruct
the identical domain state from the durable snapshot and journal.

The tournament suites (charter/recovery/replay) keep proving the quarantined
search unchanged; here the pack search that replaces it is proven on the same
spine.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from services.evolution import _EvolutionService
from services.evolution_graph import (
    PackSearchCycleConfig,
    resolve_search_mode,
    run_canonical_pack_search_cycle,
)
from services.evolve_domain_store import SqliteEvolveDomainStore
from services.pack_search import (
    PACK_EFFECT_EVALUATION,
    PACK_EFFECT_PROMOTION,
    PACK_EFFECT_PROPOSE,
    BudgetLedger,
    PackSearchDomain,
    PromotionTier,
)

import maistro_evolve.harness as harness_module
from maistro.graph.durable_runs import CanonicalDurableRunStore, InMemoryGraphContinuationStore
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.store import InMemoryRunStore
from maistro_evolve.types import DAGTopology, EvalWeights, NodeGenome, PipelineGenome

pytestmark = pytest.mark.contract("behavioral")

_WS = "workspace-evolve-pack"
_ACTOR = "evolve-user"
_FIXED_CLOCK = "2026-12-12T00:00:00+00:00"


def _seed_genome() -> PipelineGenome:
    return PipelineGenome(
        id="seed-genome",
        name="seed",
        topology=DAGTopology(
            nodes=[
                NodeGenome(
                    id="n1",
                    role="worker",
                    strategy="react",
                    model="test-model",
                    temperature=0.4,
                    max_tokens=512,
                    system_prompt="seed prompt",
                    max_tool_rounds=3,
                )
            ],
            edges=[],
            entry_node="n1",
            max_cycles=1,
            beam_width=1,
            use_scout=False,
        ),
        eval_weights=EvalWeights(),
        created_at="2026-12-01T00:00:00+00:00",
        updated_at="2026-12-01T00:00:00+00:00",
    )


def _clock() -> str:
    return _FIXED_CLOCK


class _FakeHarness:
    """A deterministic eval-gate double: free, local, fully evidenced."""

    fidelity = "proxy"

    def __init__(self, score: float = 0.9) -> None:
        self.score = score
        self.calls: list[str] = []

    async def evaluate_genome(self, genome: Any, benchmarks: list[str], llm_call: Any):
        self.calls.append(str(genome.id))
        return [
            SimpleNamespace(
                benchmark=benchmark,
                score=self.score,
                cost_usd=0.0,
                duration_seconds=0.01,
                samples_evaluated=3,
                metadata={"evidence": {"method": "structured-call-match"}},
            )
            for benchmark in benchmarks
        ]


async def _container() -> Any:
    project_store = InMemoryProjectScopeStore()
    await project_store.create_root(_WS)
    return SimpleNamespace(
        config=SimpleNamespace(workspace_id=_WS),
        project_scope_store=project_store,
        run_store=InMemoryRunStore(project_store=project_store),
        graph_run_store=None,  # filled by the caller once the store exists
    )


async def _memory_container() -> Any:
    container = await _container()
    continuation = InMemoryGraphContinuationStore()
    container.graph_run_store = CanonicalDurableRunStore(container.run_store, continuation)
    return container


def _domain(seed: PipelineGenome, budget_usd: float = 10.0) -> PackSearchDomain:
    return PackSearchDomain(
        pack_id="evolve-agent-defaults",
        budget=BudgetLedger(budget_usd=budget_usd),
        clock=_clock,
    )


def _config(
    *,
    trials: int = 2,
    tier: PromotionTier = PromotionTier.CANDIDATE,
    reserve: float = 0.0,
    seed_payload: dict[str, Any] | None = None,
) -> PackSearchCycleConfig:
    return PackSearchCycleConfig(
        trials_per_cycle=trials,
        target_benchmarks=["proxy_ifeval", "proxy_bfcl"],
        tier=tier,
        per_trial_reserve_usd=reserve,
        telemetry_refs=["telemetry:retired_tournament_export"],
        failure_refs=["eval_failure:proxy_ifeval:g1:score=0.250"],
        seed_materialization=seed_payload
        if seed_payload is not None
        else _seed_genome().model_dump(),
        base_ref="seed-genome",
        changes_catalog=[
            {"node_changes": {"n1": {"temperature": 0.6}}},
            {"node_changes": {"n1": {"temperature": 0.2}}},
        ],
    )


async def _run_pack_cycle(
    *,
    domain: PackSearchDomain,
    container: Any,
    config: PackSearchCycleConfig,
    harness: _FakeHarness | None = None,
    domain_store: Any = None,
    monkeypatch: pytest.MonkeyPatch | None = None,
) -> Any:
    if harness is None:
        harness = _FakeHarness()
    return await run_canonical_pack_search_cycle(
        domain=domain,
        config=config,
        harness=harness,
        llm_call=None,
        actor_principal_id=_ACTOR,
        cycle_number=1,
        container=container,
        domain_store=domain_store,
    )


def _node_outputs(record: Any) -> dict[str, Any]:
    return {node_run.node_id: node_run.result for node_run in record.node_runs}


def _node_ids(record: Any) -> list[str]:
    return [node_run.node_id for node_run in record.node_runs]


# --- AC2: a search run promotes a pack with a full evidence record ------------


@pytest.mark.asyncio
async def test_pack_cycle_is_one_canonical_run_with_propose_evaluate_promote() -> None:
    container = await _memory_container()
    domain = _domain(_seed_genome())
    record = await _run_pack_cycle(domain=domain, container=container, config=_config())

    assert record.run.status is RunStatus.COMPLETED
    assert record.run.actor_principal_id == _ACTOR
    # One canonical Run: propose, evaluate-1, evaluate-2, promote — exactly the
    # propose/evaluate/promote cycle the issue names, with the tournament's
    # pair/battle work gone.
    assert _node_ids(record) == [
        "evolve-pack-propose",
        "evolve-pack-evaluate-1",
        "evolve-pack-evaluate-2",
        "evolve-pack-promote",
    ]
    outputs = _node_outputs(record)
    assert outputs["evolve-pack-propose"]["trial_count"] == 2
    assert outputs["evolve-pack-evaluate-1"]["evaluated"] is True
    assert outputs["evolve-pack-evaluate-1"]["eval_hash"]
    promote_output = outputs["evolve-pack-promote"]
    # One promotion per (trial, benchmark): two trials measured on two gates.
    assert len(promote_output["promotion_ids"]) == 4
    assert promote_output["budget_exhausted"] is False

    # The promoted trials carry full evidence records in the domain.
    promotions = domain.promotions()
    assert len(promotions) == 4
    for promotion in promotions:
        evidence = domain.evidence_for(promotion.trial_id)
        assert evidence is not None
        assert evidence.fidelity == "proxy"
        assert evidence.run_id == record.run_id
        assert [result.eval_hash for result in evidence.results]
        assert promotion.eval_hash in {result.eval_hash for result in evidence.results}
        assert promotion.tier is PromotionTier.CANDIDATE
        assert promotion.approver is None
        assert promotion.run_id == record.run_id
        assert promotion.attempt_id
    # The variants really are pack variants: they differ from the seed.
    trials = domain.trials()
    assert trials[0].materialization["topology"]["nodes"][0]["temperature"] == 0.6
    assert trials[1].materialization["topology"]["nodes"][0]["temperature"] == 0.2


@pytest.mark.asyncio
async def test_pack_cycle_publications_land_on_the_shared_exactly_once_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = SqliteEvolveDomainStore(str(tmp_path / "evolve-pack.sqlite"))
    await store.ensure_schema()
    domain = _domain(_seed_genome())
    record = await _run_pack_cycle(
        domain=domain,
        container=await _memory_container(),
        config=_config(trials=1),
        domain_store=store,
    )
    workspace = _WS
    # Every pack effect is published under (workspace, effect_kind, node_run,
    # benchmark) — the same key shape the tournament publishers race on.
    proposed = await store.find_pack_publication(
        workspace, PACK_EFFECT_PROPOSE, f"{record.run_id}:evolve-pack-propose", ""
    )
    evaluations = await store.list_pack_publications(workspace, PACK_EFFECT_EVALUATION)
    promotions = await store.list_pack_publications(workspace, PACK_EFFECT_PROMOTION)
    node_run_ids = {node_run.node_run_id for node_run in record.node_runs}
    assert proposed is None  # keyed by the real node_run_id, not a composite
    evaluations_by_node = {}
    for publication in evaluations:
        evaluations_by_node[publication.node_run_id] = publication
        assert publication.run_id == record.run_id
        assert publication.payload["evidence"]["results"][0]["eval_hash"]
    assert set(evaluations_by_node) <= node_run_ids
    assert len(evaluations_by_node) == 1
    assert len(promotions) == 1
    assert promotions[0].run_id == record.run_id
    assert len(promotions[0].payload["outcomes"]) == 2
    assert promotions[0].payload["outcomes"][0]["promotion"]["eval_hash"]

    # A replaying publisher of the same logical NodeRun cannot insert again.
    assert (
        await store.record_pack_publication(
            workspace,
            PACK_EFFECT_EVALUATION,
            evaluations[0].model_copy(update={"payload": {"tampered": True}}),
        )
        is False
    )


@pytest.mark.asyncio
async def test_pack_cycle_refuses_a_claim_without_a_matching_eval_hash() -> None:
    """A promotion claim whose hash no recorded evidence corroborates is refused."""
    container = await _memory_container()
    domain = _domain(_seed_genome())
    await _run_pack_cycle(domain=domain, container=container, config=_config(trials=1))
    assert domain.promotions()

    # A later claim references the promoted trial's benchmark but carries a
    # hash nothing recorded — the durable form of "promote without evidence".
    from services.pack_search import PromotionRequest

    trial_id = domain.trials()[0].trial_id
    domain.apply_publication(
        PACK_EFFECT_EVALUATION,
        {
            "promotion_requests": [
                PromotionRequest(
                    trial_id=trial_id,
                    benchmark="proxy_ifeval",
                    eval_hash="0" * 64,
                    tier=PromotionTier.CANDIDATE,
                    requested_at=_clock(),
                ).model_dump()
            ]
        },
    )
    second = await _run_pack_cycle(domain=domain, container=container, config=_config(trials=1))
    assert second.run.status is RunStatus.COMPLETED
    refusals = domain.refusals()
    assert any("does not match the recorded evidence" in refusal.reason for refusal in refusals)
    assert any("matching eval hash" in refusal.reason for refusal in refusals)
    outputs = _node_outputs(second)
    assert outputs["evolve-pack-promote"]["refusal_count"] >= 1


# --- AC3: the budget ledger bounds spend and stops truthfully -----------------


@pytest.mark.asyncio
async def test_pack_cycle_stops_evaluation_when_the_budget_is_exhausted() -> None:
    container = await _memory_container()
    harness = _FakeHarness()
    domain = _domain(_seed_genome(), budget_usd=0.005)
    record = await _run_pack_cycle(
        domain=domain,
        container=container,
        config=_config(trials=2, reserve=0.004),
        harness=harness,
    )
    assert record.run.status is RunStatus.COMPLETED
    outputs = _node_outputs(record)
    # Trial 1 evaluated and charged; trial 2 was refused by the ledger with
    # the truthful reason recorded on its NodeRun output.
    assert outputs["evolve-pack-evaluate-1"]["evaluated"] is True
    skipped = outputs["evolve-pack-evaluate-2"]
    assert skipped["evaluated"] is False
    assert "budget exhausted" in skipped["skip_reason"]
    assert "$0.0050" in skipped["skip_reason"]
    assert "evaluate pack trial" in skipped["skip_reason"]
    # The harness was never called for the refused trial.
    assert len(harness.calls) == 1
    # The ledger recorded exactly the affordable spend; promote reports the stop.
    assert domain.budget.spent_usd == pytest.approx(0.004)
    promote_output = outputs["evolve-pack-promote"]
    assert promote_output["budget_exhausted"] is True
    assert "budget exhausted" in promote_output["budget_stop_reason"]
    # Only the evaluated trial's claims resolve; the unevaluated one has no
    # evidence and is refused, never promoted.
    assert len(domain.promotions()) == 2
    # The skipped trial recorded no claim at all — nothing claimed, nothing to
    # refuse, and no evidence to promote under.
    assert domain.evidence_for(skipped["trial_id"]) is None
    assert all(promotion.trial_id != skipped["trial_id"] for promotion in domain.promotions())


# --- AC4: restart and replay yield the identical domain state -----------------


async def _sqlite_container(tmp_path: Path, name: str) -> Any:
    """One process's independent sqlite spine over the shared durable files."""
    import aiosqlite

    from maistro.graph.durable_runs.continuation import SqliteGraphContinuationStore
    from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
    from maistro.runs.sqlite_store import SqliteRunStore

    conn = await aiosqlite.connect(tmp_path / "spine.db")
    project_store = SqliteProjectScopeStore(conn)
    await project_store.ensure_schema()
    await project_store.create_root(_WS)
    run_store = SqliteRunStore(conn, project_store=project_store)
    await run_store.ensure_schema()
    continuations = SqliteGraphContinuationStore(conn)
    await continuations.ensure_schema()
    return SimpleNamespace(
        config=SimpleNamespace(workspace_id=_WS),
        project_scope_store=project_store,
        run_store=run_store,
        graph_run_store=CanonicalDurableRunStore(run_store, continuations),
        _conn=conn,
        _name=name,
    )


@pytest.mark.asyncio
async def test_pack_search_restart_replay_yields_the_identical_domain_state(
    tmp_path: Path,
) -> None:
    """Restart + replay reconstruct the exact domain from snapshot + journal."""
    store = SqliteEvolveDomainStore(str(tmp_path / "pack-domain.sqlite"))
    await store.ensure_schema()
    container_a = await _sqlite_container(tmp_path, "a")
    domain_a = _domain(_seed_genome())
    record = await _run_pack_cycle(
        domain=domain_a,
        container=container_a,
        config=_config(trials=2),
        domain_store=store,
    )
    assert record.run.status is RunStatus.COMPLETED
    final_export = domain_a.export_state()
    await container_a._conn.close()

    # Restarted process, sharing nothing but durable state: restore the
    # ADMISSION boundary (pre-cycle) and replay every journal row.
    admission = await store.latest_snapshot(_WS, kind="pack_admission")
    assert admission is not None and admission.pack_state
    domain_b = PackSearchDomain.restore_state(admission.pack_state, clock=_clock)
    journal: list[Any] = []
    for effect_kind in (PACK_EFFECT_PROPOSE, PACK_EFFECT_EVALUATION, PACK_EFFECT_PROMOTION):
        journal.extend(await store.list_pack_publications(_WS, effect_kind))
    journal.sort(key=lambda publication: publication.sequence)
    for publication in journal:
        domain_b.apply_publication(publication.effect_kind, publication.payload)
    assert domain_b.export_state() == final_export

    # The committed boundary restores the same state with no replayed rows.
    committed = await store.latest_snapshot(_WS, kind="pack_committed")
    assert committed is not None and committed.pack_state
    domain_c = PackSearchDomain.restore_state(committed.pack_state, clock=_clock)
    replayed = 0
    for effect_kind in (PACK_EFFECT_PROPOSE, PACK_EFFECT_EVALUATION, PACK_EFFECT_PROMOTION):
        rows = await store.list_pack_publications(
            _WS, effect_kind, after_seq=committed.last_pack_seq
        )
        for publication in rows:
            domain_c.apply_publication(publication.effect_kind, publication.payload)
            replayed += 1
    assert replayed == 0
    assert domain_c.export_state() == final_export


@pytest.mark.asyncio
async def test_pack_service_restore_or_initialize_restores_the_exact_domain(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The Evolution service's pack restore path rebuilds the exact domain."""
    import services.evolution_graph as evolution_graph

    store = SqliteEvolveDomainStore(str(tmp_path / "pack-service.sqlite"))
    await store.ensure_schema()
    domain_a = _domain(_seed_genome())
    record = await _run_pack_cycle(
        domain=domain_a,
        container=await _memory_container(),
        config=_config(trials=1),
        domain_store=store,
    )
    assert record.run.status is RunStatus.COMPLETED

    monkeypatch.setattr(
        evolution_graph,
        "canonical_execution_owner",
        lambda *_args, **_kwargs: SimpleNamespace(config=SimpleNamespace(workspace_id=_WS)),
    )
    monkeypatch.setattr(evolution_graph, "resolve_search_mode", lambda: "pack")
    service = _EvolutionService()
    service.attach_domain_store(store)
    restored = await service.restore_or_initialize_domain_state()
    assert restored is True
    assert service.pack_domain is not None
    assert service.pack_domain.export_state() == domain_a.export_state()
    assert service.domain_restore["search_mode"] == "pack"
    assert service.domain_restore["replayed_pack_publications"] >= 0

    # The tournament restore never mistakes a pack boundary for its own.
    monkeypatch.setattr(evolution_graph, "resolve_search_mode", lambda: "tournament")
    tournament_service = _EvolutionService()
    tournament_service.attach_domain_store(store)
    assert await tournament_service.restore_or_initialize_domain_state() is False


@pytest.mark.asyncio
async def test_pack_service_cycle_runs_end_to_end_in_pack_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``EVOLVE_SEARCH_MODE=pack`` dispatches the cadence onto the pack search."""
    import services.evolution_graph as evolution_graph

    container = await _memory_container()
    monkeypatch.setattr(
        evolution_graph,
        "canonical_execution_owner",
        lambda *_args, **_kwargs: container,
    )
    monkeypatch.setattr(harness_module, "EvalHarness", lambda benchmark_fidelity: _FakeHarness())
    monkeypatch.setenv("EVOLVE_SEARCH_MODE", "pack")
    monkeypatch.setenv("EVOLVE_PACK_TRIALS_PER_CYCLE", "2")
    monkeypatch.setenv("EVOLVE_PACK_TARGET_BENCHMARKS", "proxy_ifeval,proxy_bfcl")

    service = _EvolutionService()
    # The tournament domain retires read-only into the pack search's archive.
    # Its recorded eval failures below the gate are what the search proposes
    # from.
    service.initialize_domain_state()
    failing_genome = _seed_genome()
    failing_genome.eval_scores = {"proxy_ifeval": 0.25, "proxy_bfcl": 0.3}
    service._population.add(failing_genome)
    service._initialize_pack_domain_fresh()
    assert service.pack_domain is not None
    assert service.pack_domain.retired_population is not None
    assert service.pack_domain.retired_population.population

    monkeypatch.setattr(service, "_build_llm_call", lambda: None)
    run_id = await service._run_one_cycle(actor_principal_id=_ACTOR)
    assert service._last_run_status is RunStatus.COMPLETED
    assert service.cycle_count == 1
    assert run_id
    # The pack search proposed from the retired population's eval failures,
    # evaluated the variants on the eval gates, and promoted them with full
    # evidence records (#2829 AC2): two trials on two gates.
    assert len(service.pack_domain.trials()) == 2
    assert len(service.pack_domain.promotions()) == 4
    assert service.pack_domain.evidence_for(service.pack_domain.trials()[0].trial_id)
    status = service.status()
    assert status["search_mode"] == "pack"
    assert status["pack_search"]["promotions"] == 4


@pytest.mark.asyncio
async def test_pack_service_cycle_without_seed_materialization_refuses_honestly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.evolution import EvolutionUnavailableError

    container = await _memory_container()
    monkeypatch.setattr(
        evolution_graph_module(),
        "canonical_execution_owner",
        lambda *_args, **_kwargs: container,
    )
    monkeypatch.setenv("EVOLVE_SEARCH_MODE", "pack")
    monkeypatch.delenv("EVOLVE_PACK_SEED_GENOME_JSON", raising=False)

    service = _EvolutionService()
    service._initialize_pack_domain_fresh()
    with pytest.raises(EvolutionUnavailableError, match="no seed materialization"):
        await service._run_one_cycle(actor_principal_id=_ACTOR)


def evolution_graph_module() -> Any:
    import services.evolution_graph as evolution_graph

    return evolution_graph


# --- preferred tier: pending approval opens; the decision completes it -------


@pytest.mark.asyncio
async def test_preferred_promotion_opens_an_attention_approval_and_the_decision_completes_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.attention import _pack_promotion_item

    container = await _memory_container()
    domain = _domain(_seed_genome())
    config = _config(trials=1, tier=PromotionTier.PREFERRED)
    first = await _run_pack_cycle(domain=domain, container=container, config=config)
    assert first.run.status is RunStatus.COMPLETED
    # Evaluation evidence alone never confers the preferred tier: the requests
    # are refused and their pending approvals open for Attention.
    assert not domain.promotions()
    pending = domain.pending_approvals()
    assert len(pending) == 2  # one per (trial, benchmark)
    outputs = _node_outputs(first)
    assert outputs["evolve-pack-promote"]["pending_approval_ids"] == [
        item.request_id for item in pending
    ]

    item = _pack_promotion_item(pending[0], workspace_id=_WS)
    assert item is not None
    assert item.source_kind == "evolve_pack_promotion"
    assert item.attention_class == "proactive"
    assert item.evidence["approve_href"] == (
        f"/v1/evolution/pack-promotions/{pending[0].request_id}/approve"
    )
    assert item.evidence["reject_href"].endswith("/reject")

    # The recorded human decisions (durable pack.approval publications)
    # complete the promotions on the next cycle.
    for item in pending:
        decided = await _decide(domain, item.request_id, approved=True)
        assert decided.status == "approved"
    second = await _run_pack_cycle(domain=domain, container=container, config=config)
    assert second.run.status is RunStatus.COMPLETED
    promotions = domain.promotions()
    assert len(promotions) == 2
    assert all(promotion.tier is PromotionTier.PREFERRED for promotion in promotions)
    assert all(promotion.approver == "human-1" for promotion in promotions)


async def _decide(domain: PackSearchDomain, request_id: str, *, approved: bool) -> Any:
    from services.pack_search import PACK_EFFECT_APPROVAL, build_approval_decision

    request = domain.approval_request(request_id)
    assert request is not None
    decided = build_approval_decision(
        request, approved=approved, approver="human-1", decided_at=_clock()
    )
    domain.apply_publication(PACK_EFFECT_APPROVAL, {"decision": decided.model_dump()})
    return decided


@pytest.mark.asyncio
async def test_service_record_pack_approval_decision_publishes_durably_and_is_final(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The service seam the approval routes call records the decision exactly once.

    Regression (#2829): ``record_pack_approval_decision`` publishes through the
    durable domain store with ``EvolveDomainPublication``. A wrong import here
    failed only at the moment a human approved a preferred promotion — never
    in the domain-level tests above — so this exercises the service seam the
    ``/pack-promotions/{id}/approve|reject`` routes actually call.
    """
    import services.evolution_graph as evolution_graph
    from services.evolve_domain_store import SqliteEvolveDomainStore

    store = SqliteEvolveDomainStore(str(tmp_path / "pack-approval.sqlite"))
    await store.ensure_schema()
    container = await _memory_container()
    monkeypatch.setattr(
        evolution_graph,
        "canonical_execution_owner",
        lambda *_args, **_kwargs: container,
    )
    service = _EvolutionService()
    service.attach_domain_store(store)
    service._pack_domain = _domain(_seed_genome())
    record = await _run_pack_cycle(
        domain=service.pack_domain,
        container=container,
        config=_config(trials=1, tier=PromotionTier.PREFERRED),
        domain_store=store,
    )
    assert record.run.status is RunStatus.COMPLETED
    pending = service.pack_domain.pending_approvals()
    assert len(pending) == 2

    decided = await service.record_pack_approval_decision(
        request_id=pending[0].request_id, approved=True, approver="human-7"
    )
    assert decided.status == "approved"
    assert decided.approver == "human-7"
    # The decision landed as a durable pack.approval publication under the
    # shared exactly-once key, so a restarted process replays it.
    published = await store.find_pack_publication(_WS, "pack.approval", pending[0].request_id, "")
    assert published is not None
    assert published.payload["decision"]["status"] == "approved"

    # The recorded decision is final: a later decision on the same request is
    # refused (the route maps ValueError to 409).
    with pytest.raises(ValueError, match="already"):
        await service.record_pack_approval_decision(
            request_id=pending[0].request_id, approved=False, approver="human-7"
        )
    # An unknown request id is a KeyError (the route maps it to 404).
    with pytest.raises(KeyError):
        await service.record_pack_approval_decision(
            request_id="pack-approval-unknown", approved=True, approver="human-7"
        )


# --- search mode selection ----------------------------------------------------


def test_search_mode_defaults_to_the_quarantined_tournament(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.pack_search import TOURNAMENT_RETIREMENT_DATE

    monkeypatch.delenv("EVOLVE_SEARCH_MODE", raising=False)
    assert resolve_search_mode() == "tournament"
    # The quarantine is a flag with a retirement date, recorded in ADR-088.
    assert TOURNAMENT_RETIREMENT_DATE
    monkeypatch.setenv("EVOLVE_SEARCH_MODE", "pack")
    assert resolve_search_mode() == "pack"
    monkeypatch.setenv("EVOLVE_SEARCH_MODE", "roulette")
    with pytest.raises(ValueError, match="EVOLVE_SEARCH_MODE"):
        resolve_search_mode()
