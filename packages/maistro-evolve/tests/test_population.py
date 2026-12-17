from __future__ import annotations

import inspect
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from maistro_evolve import population as pop_mod
from maistro_evolve.archive import (
    CandidateArchive,
    GovernanceDecision,
    HistoricalRegressionBlocked,
    RetentionReport,
)
from maistro_evolve.audit import GenomeAuditTrail
from maistro_evolve.cycle import EvolutionConfig, EvolutionCycle
from maistro_evolve.harness import EvalHarness
from maistro_evolve.population import IslandPopulation, PopulationStore, migrate_islands
from maistro_evolve.promotion import PromotionPolicy
from maistro_evolve.tournament import EloTournament
from maistro_evolve.types import DAGTopology, EvalWeights, NodeGenome, PipelineGenome


def _evidence(
    genome: PipelineGenome,
    score: float = 0.8,
    samples: int = 2,
    cycle: int = 1,
) -> PipelineGenome:
    """Stamp a genome with minimal governed-promotion-eligible evidence (#854):
    repeated independent samples, stable spread, objective-stamped and current."""
    genome.eval_scores = {"proxy_ifeval": score}
    genome.harness_params["eval_samples"] = {"proxy_ifeval": samples}
    genome.harness_params["eval_history"] = {
        "proxy_ifeval": [score - 0.01] * (samples - 1) + [score + 0.01]
    }
    genome.harness_params["objective_version"] = "objective-test"
    genome.harness_params["evidence_cycle"] = cycle
    genome.harness_params["transfer_by_benchmark"] = {"proxy_ifeval": {"transfer": 0.1}}
    return genome


def _genome(
    genome_id: str,
    fitness_score: float | None = None,
    parent_a_id: str | None = None,
) -> PipelineGenome:
    return PipelineGenome(
        id=genome_id,
        name=genome_id,
        topology=DAGTopology(
            nodes=[
                NodeGenome(
                    id="q1",
                    role="queen",
                    strategy="react",
                    model="gpt-4",
                    temperature=0.3,
                    max_tokens=4096,
                    system_prompt="test",
                    max_tool_rounds=5,
                )
            ],
            edges=[],
            entry_node="q1",
            max_cycles=3,
            beam_width=1,
            use_scout=False,
        ),
        eval_weights=EvalWeights(),
        fitness_score=fitness_score,
        parent_a_id=parent_a_id,
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )


@pytest.fixture(params=["memory", "sqlite"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> PopulationStore:
    if request.param == "memory":
        return PopulationStore()
    return PopulationStore(tmp_path / "pop.db")


def test_add_and_get_roundtrip(store: PopulationStore) -> None:
    genome = _genome("g1", fitness_score=0.5)
    store.add(genome)
    assert store.get("g1") == genome


def test_get_missing_returns_none(store: PopulationStore) -> None:
    assert store.get("missing") is None


def test_list_all_returns_every_added_genome(store: PopulationStore) -> None:
    store.add(_genome("g1"))
    store.add(_genome("g2"))
    ids = {g.id for g in store.list_all()}
    assert ids == {"g1", "g2"}


def test_remove_deletes_genome(store: PopulationStore) -> None:
    store.add(_genome("g1"))
    store.remove("g1")
    assert store.get("g1") is None
    assert store.list_all() == []


def test_get_champion_returns_none_when_no_scored_genomes(store: PopulationStore) -> None:
    store.add(_genome("g1", fitness_score=None))
    assert store.get_champion() is None


def test_get_champion_returns_highest_scoring_genome(store: PopulationStore) -> None:
    low = _evidence(_genome("low", fitness_score=0.2), score=0.26)  # passes the 0.25 gate
    high = _evidence(_genome("high", fitness_score=0.9), score=0.8)
    store.add(low)
    store.add(high)
    store.add(_genome("unscored", fitness_score=None))  # unevaluated: never champion
    champion = store.get_champion()
    assert champion is not None
    assert champion.id == "high"


def test_get_champion_skips_insufficient_evidence(store: PopulationStore) -> None:
    """A genome with a score but only one (lucky) sample is not championable —
    selection runs the same eligibility contract as promotion (#854)."""
    lucky = _evidence(_genome("lucky", fitness_score=0.99), score=0.9, samples=1)
    solid = _evidence(_genome("solid", fitness_score=0.5), score=0.6, samples=2)
    store.add(lucky)
    store.add(solid)
    champion = store.get_champion()
    assert champion is not None
    assert champion.id == "solid"


def test_get_lineage_walks_parent_a_chain(store: PopulationStore) -> None:
    store.add(_genome("grandparent"))
    store.add(_genome("parent", parent_a_id="grandparent"))
    store.add(_genome("child", parent_a_id="parent"))

    lineage = store.get_lineage("child")

    assert [g.id for g in lineage] == ["child", "parent", "grandparent"]


def test_get_lineage_stops_when_parent_id_missing_from_store(store: PopulationStore) -> None:
    store.add(_genome("orphan", parent_a_id="never-added"))
    lineage = store.get_lineage("orphan")
    assert [g.id for g in lineage] == ["orphan"]


def test_get_lineage_for_unknown_genome_returns_empty(store: PopulationStore) -> None:
    assert store.get_lineage("nope") == []


def test_cull_bottom_returns_zero_when_no_scored_genomes(store: PopulationStore) -> None:
    store.add(_genome("g1", fitness_score=None))
    assert store.cull_bottom(0.5) == 0
    assert store.get("g1") is not None


def test_cull_bottom_removes_lowest_scoring_fraction(store: PopulationStore) -> None:
    for i, score in enumerate([0.1, 0.2, 0.3, 0.4, 0.9]):
        store.add(_genome(f"g{i}", fitness_score=score))

    removed = store.cull_bottom(0.4)

    assert removed == 2
    remaining_ids = {g.id for g in store.list_all()}
    assert "g0" not in remaining_ids
    assert "g1" not in remaining_ids
    assert "g4" in remaining_ids


def test_cull_bottom_always_removes_at_least_one(store: PopulationStore) -> None:
    store.add(_genome("only", fitness_score=0.5))
    removed = store.cull_bottom(0.01)
    assert removed == 1
    assert store.list_all() == []


def test_get_breeding_pool_returns_top_n_scored_descending(store: PopulationStore) -> None:
    store.add(_genome("low", fitness_score=0.1))
    store.add(_genome("mid", fitness_score=0.5))
    store.add(_genome("high", fitness_score=0.9))
    store.add(_genome("unscored", fitness_score=None))

    pool = store.get_breeding_pool(top_n=2)

    assert [g.id for g in pool] == ["high", "mid"]


def test_get_breeding_pool_empty_when_no_scored_genomes(store: PopulationStore) -> None:
    store.add(_genome("g1", fitness_score=None))
    assert store.get_breeding_pool(top_n=5) == []


def test_sqlite_store_persists_across_instances(tmp_path: Path) -> None:
    db_path = tmp_path / "pop.db"
    store1 = PopulationStore(db_path)
    store1.add(_genome("g1", fitness_score=0.7))

    store2 = PopulationStore(db_path)
    assert store2.get("g1") is not None
    assert store2.get("g1").fitness_score == 0.7  # type: ignore[union-attr]


def test_sqlite_store_get_caches_in_memory_after_first_load(tmp_path: Path) -> None:
    db_path = tmp_path / "pop.db"
    store1 = PopulationStore(db_path)
    store1.add(_genome("g1"))

    store2 = PopulationStore(db_path)
    first = store2.get("g1")
    assert first is not None
    # second get hits the in-memory cache populated by the first lookup.
    assert store2.get("g1") is first


# ---------------------------------------------------------------------------
# Island model tests (SPEC-070226-5ce3)
# ---------------------------------------------------------------------------


class TestIslandAssignment:
    def test_island_assignment_round_robin_for_seeds(self) -> None:
        """Genomes without parents are assigned round-robin across islands."""
        ip = IslandPopulation(island_count=3)
        g0 = _genome("g0")
        g1 = _genome("g1")
        g2 = _genome("g2")
        g3 = _genome("g3")
        islands = [ip.assign(g) for g in [g0, g1, g2, g3]]
        assert islands == [0, 1, 2, 0]

    def test_child_inherits_parent_island(self) -> None:
        """A child genome is assigned to the same island as its parent_a."""
        ip = IslandPopulation(island_count=3)
        parent = _genome("p0")
        ip.assign(parent)  # round-robin → island 0
        child = _genome("c0", parent_a_id="p0")
        assert ip.assign(child) == 0

    def test_assign_is_idempotent(self) -> None:
        """Calling assign twice on the same genome returns the same island."""
        ip = IslandPopulation(island_count=2)
        g = _genome("g0")
        first = ip.assign(g)
        second = ip.assign(g)
        assert first == second
        assert ip.get_members(first).count("g0") == 1

    def test_remove_clears_membership(self) -> None:
        """After remove(), genome is no longer in any island."""
        ip = IslandPopulation(island_count=2)
        g = _genome("g0")
        iid = ip.assign(g)
        ip.remove("g0")
        assert "g0" not in ip.get_members(iid)
        assert ip.home_island("g0") is None


class TestTournamentDrawsFromIsland:
    def test_tournament_select_draws_from_island_only(self) -> None:
        """With island_count=3, _breed_island uses only island members as candidates."""
        store = PopulationStore()
        for i in range(9):
            g = _genome(f"g{i}", fitness_score=float(i))
            store.add(g)

        ip = IslandPopulation(island_count=3)
        for g in store.list_all():
            ip.assign(g)

        # Record ELO so tournament path fires in _breed_island.
        tournament = EloTournament()
        tournament.record_battle("proxy_ifeval", "g0", "g1", 0.5, 0.6)
        tournament.record_battle("proxy_ifeval", "g1", "g2", 0.6, 0.7)

        cycle = EvolutionCycle(harness=EvalHarness(), tournament=tournament)
        island_0_members_before = set(ip.get_members(0))

        cycle._breed_island(ip, 0, store, EvolutionConfig(population_size=9, island_count=3), cap=5)

        # Any new genomes in island 0 must have parents from island 0.
        # Note: mutation rewrites parent_a_id to the intermediate mutated genome's
        # id, so we verify via the crossover name (cross-{pa[:6]}-{pb[:6]}-all-mut)
        # which preserves the original parent prefixes.
        new_ids = set(ip.get_members(0)) - island_0_members_before
        island_prefixes = {mid[:6] for mid in island_0_members_before}
        for new_id in new_ids:
            child = store.get(new_id)
            assert child is not None
            if child.name.startswith("cross-") and child.name.endswith("-all-mut"):
                inner = child.name[len("cross-") : -len("-all-mut")]
                pa_prefix, _, pb_prefix = inner.partition("-")
                assert pa_prefix in island_prefixes, f"parent {pa_prefix!r} not from island 0"
                assert pb_prefix in island_prefixes, f"parent {pb_prefix!r} not from island 0"


class TestMigration:
    def test_migration_shares_best_genome_across_islands(self) -> None:
        """After migrate_islands, each island's pool contains the best from every other."""
        store = PopulationStore()
        ip = IslandPopulation(island_count=3)

        # Seed: g0→island0 (best), g1→island1 (mid), g2→island2 (low)
        genomes = [
            _genome("g0", fitness_score=0.9),
            _genome("g1", fitness_score=0.5),
            _genome("g2", fitness_score=0.1),
        ]
        for g in genomes:
            store.add(g)
            ip.assign(g)

        migrate_islands(ip, store)

        # Each island should now contain the best from every other island.
        assert "g0" in ip.get_members(1)  # island1 got best of island0
        assert "g0" in ip.get_members(2)  # island2 got best of island0
        assert "g1" in ip.get_members(0)  # island0 got best of island1
        assert "g2" in ip.get_members(0)  # island0 got best of island2

    def test_migration_does_not_duplicate_existing_members(self) -> None:
        """A genome already in its home island is not added twice after migration."""
        store = PopulationStore()
        ip = IslandPopulation(island_count=2)

        g0 = _genome("g0", fitness_score=0.9)
        store.add(g0)
        ip.assign(g0)

        g1 = _genome("g1", fitness_score=0.5)
        store.add(g1)
        ip.assign(g1)

        migrate_islands(ip, store)

        assert ip.get_members(0).count("g0") == 1
        assert ip.get_members(1).count("g1") == 1

    def test_high_fitness_genome_not_in_other_island_before_migration(self) -> None:
        """A genome dominates one island but is absent from others until migration fires."""
        ip = IslandPopulation(island_count=2)
        store = PopulationStore()

        champion = _genome("champ", fitness_score=99.0)
        rival = _genome("rival", fitness_score=1.0)
        store.add(champion)
        store.add(rival)
        ip.assign(champion)  # → island 0
        ip.assign(rival)  # → island 1

        # Before migration: champion is NOT in island 1's pool.
        assert "champ" not in ip.get_members(1)

        migrate_islands(ip, store)

        # After migration: champion IS in island 1's pool.
        assert "champ" in ip.get_members(1)


class TestIslandCountOneDegeneracy:
    @pytest.mark.asyncio
    async def test_island_count_1_degenerates_to_single_pool(self) -> None:
        """With island_count=1 all genomes land in one island — same as single-pool."""
        store = PopulationStore()
        for i in range(4):
            g = _genome(f"g{i}", fitness_score=float(i))
            store.add(g)

        config = EvolutionConfig(
            population_size=8,
            island_count=1,
            eval_batch_size=0,
            self_improve=False,
        )
        cycle = EvolutionCycle(harness=EvalHarness(), tournament=EloTournament())
        await cycle.run_cycle(store, llm_call=None, config=config)

        assert len(store.list_all()) > 4


class TestIslandCulling:
    def test_culling_respects_island_size_cap(self) -> None:
        """Genomes exceeding island_size_cap in _breed_island are not bred past the cap."""
        ip = IslandPopulation(island_count=2)
        store = PopulationStore()

        # Island 0 is already at cap=2; island 1 is empty.
        for gid in ("a", "b"):
            g = _genome(gid, fitness_score=1.0)
            store.add(g)
            ip.assign(g)  # round-robin: a→0, b→1

        cycle = EvolutionCycle(harness=EvalHarness(), tournament=EloTournament())
        # Cap = 1: island 0 already has 1 member (a) → no breeding needed.
        cycle._breed_island(ip, 0, store, EvolutionConfig(population_size=2, island_count=2), cap=1)

        assert len(ip.get_members(0)) == 1


class TestCycleMarkers:
    """#1064: PopulationStore's idempotency ledger for effectful cycle ops
    (currently only Evolve's canonical finalize node)."""

    def test_unknown_marker_is_none(self) -> None:
        store = PopulationStore()
        assert store.get_cycle_marker("finalize:node-1") is None

    def test_record_and_read_marker(self) -> None:
        store = PopulationStore()
        store.record_cycle_marker("finalize:node-1", {"status": "committed", "output": {"a": 1}})
        assert store.get_cycle_marker("finalize:node-1") == {
            "status": "committed",
            "output": {"a": 1},
        }

    def test_marker_can_be_overwritten(self) -> None:
        store = PopulationStore()
        store.record_cycle_marker("finalize:node-1", {"status": "in_progress"})
        store.record_cycle_marker("finalize:node-1", {"status": "committed", "output": {}})
        assert store.get_cycle_marker("finalize:node-1") == {"status": "committed", "output": {}}

    def test_markers_are_independent_per_id(self) -> None:
        store = PopulationStore()
        store.record_cycle_marker("finalize:node-1", {"status": "committed"})
        assert store.get_cycle_marker("finalize:node-2") is None


class _MemoryAudit(GenomeAuditTrail):
    def __init__(self, fail_on: str | None = None) -> None:
        self.events: list[tuple[str, str, str]] = []
        self.fail_on = fail_on

    async def record(self, event: str, genome_id: str, detail: str = "") -> None:
        if event == self.fail_on:
            raise RuntimeError(f"audit fail: {event}")
        self.events.append((event, genome_id, detail))


class TestPopulationMutationContracts:
    """Comprehensive mutation contracts for promotion, rollback, retention, culling, and islands."""

    def test_champion_provenance_none_and_raw_promote_rollback_contracts(self) -> None:
        store = PopulationStore()
        assert store.champion_provenance() is None

        # Keyword-only + default require_capability=True on _promote, keyword-only archive on promote_audited
        sig_p = inspect.signature(PopulationStore._promote)
        assert sig_p.parameters["require_capability"].kind is inspect.Parameter.KEYWORD_ONLY
        assert sig_p.parameters["require_capability"].default is True
        assert inspect.signature(PopulationStore.promote_audited).parameters["archive"].kind is (
            inspect.Parameter.KEYWORD_ONLY
        )

        # _promote error paths: unknown, unapproved, capability gate failure
        with pytest.raises(ValueError, match="unknown genome_id"):
            store._promote("missing")

        unapproved = _evidence(_genome("g_unapproved", fitness_score=0.9))
        unapproved.approved_for_promotion = False
        store.add(unapproved)
        with pytest.raises(PermissionError, match="not been approved"):
            store._promote("g_unapproved")

        weak = _genome("g_weak", fitness_score=0.9)
        weak.approved_for_promotion = True
        weak.eval_scores = {"proxy_ifeval": 0.0}
        store.add(weak)
        with pytest.raises(PermissionError, match="correctness gates"):
            store._promote("g_weak")
        # require_capability=False bypasses capability gate (compensation path)
        promoted_weak = store._promote("g_weak", require_capability=False)
        assert promoted_weak.is_active is True
        assert promoted_weak.rollback_target_id is None

        # Promote g_mid -> re-promote with non-interned id -> promote g_aaa (<) -> promote g_zzz (>)
        for gid in ("g_aaa", "g_mid", "g_zzz"):
            g = _evidence(_genome(gid, fitness_score=0.9))
            g.approved_for_promotion = True
            store.add(g)

        store._promote("g_mid")
        assert store.get_active() is not None and store.get_active().id == "g_mid"
        assert store.get("g_weak").is_active is False  # type: ignore[union-attr]

        # Re-promoting already-active genome with fresh string must NOT deactivate+save previous (kills != -> is not)
        save_states: list[bool] = []
        orig_add = store.add

        def spy_add(g: PipelineGenome) -> None:
            save_states.append(g.is_active)
            orig_add(g)

        store.add = spy_add  # type: ignore[method-assign]
        try:
            store._promote("g_mid".encode("ascii").decode("ascii"))
        finally:
            store.add = orig_add  # type: ignore[method-assign]
        assert store.get("g_mid").is_active is True  # type: ignore[union-attr]
        assert save_states == [True]

        # Promoting id < previous.id and id > previous.id deactivates previous & sets rollback_target_id
        store._promote("g_aaa")
        assert store.get("g_mid").is_active is False  # type: ignore[union-attr]
        assert store.get("g_aaa").rollback_target_id == "g_mid"  # type: ignore[union-attr]

        store._promote("g_zzz")
        assert store.get("g_aaa").is_active is False  # type: ignore[union-attr]
        assert store.get("g_zzz").rollback_target_id == "g_aaa"  # type: ignore[union-attr]

        # _rollback: valid rollback, missing target, no rollback_target_id, no active
        restored = store._rollback()
        assert restored is not None and restored.id == "g_aaa"
        assert store.get("g_zzz").is_active is False  # type: ignore[union-attr]
        assert store.get("g_aaa").is_active is True  # type: ignore[union-attr]

        # Target removed -> rollback returns None
        store.remove("g_mid")
        assert store._rollback() is None

        # Active with rollback_target_id=None -> returns None
        empty_store = PopulationStore()
        assert empty_store._rollback() is None
        solo = _evidence(_genome("solo", fitness_score=0.9))
        solo.approved_for_promotion = True
        empty_store.add(solo)
        empty_store._promote("solo")
        assert empty_store._rollback() is None

    async def test_promote_audited_rollback_audited_and_retention(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        sort_keys_seen: list[bool] = []
        orig_dumps = pop_mod.json.dumps

        def spy_dumps(obj: object, **kwargs: object) -> str:
            if "sort_keys" in kwargs:
                sort_keys_seen.append(bool(kwargs["sort_keys"]))
            return orig_dumps(obj, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(pop_mod.json, "dumps", spy_dumps)

        store = PopulationStore()
        audit = _MemoryAudit()

        # Unknown candidate with no incumbent -> ValueError + sort_keys=True + incumbent_id=None
        with pytest.raises(ValueError, match="unknown genome_id"):
            await store.promote_audited("ghost", audit)
        assert json.loads(audit.events[-1][2])["incumbent_id"] is None
        assert sort_keys_seen[-1] is True

        # Ineligible candidate with no incumbent -> PermissionError + sort_keys=True + incumbent_id=None
        bad = _evidence(_genome("bad", fitness_score=0.8))
        bad.approved_for_promotion = False
        store.add(bad)
        with pytest.raises(PermissionError):
            await store.promote_audited("bad", audit)
        assert json.loads(audit.events[-1][2])["incumbent_id"] is None
        assert sort_keys_seen[-1] is True

        # Compensation when commit fails with NO incumbent -> candidate deactivated
        g1 = _evidence(_genome("g1", fitness_score=0.8))
        g1.approved_for_promotion = True
        store.add(g1)
        with pytest.raises(RuntimeError, match="audit fail"):
            await store.promote_audited("g1", _MemoryAudit(fail_on="promotion_committed"))
        assert store.get("g1").is_active is False  # type: ignore[union-attr]

        # Successful promotion with archive (empty -> "no prior proven set", no prior_archive_event)
        archive = CandidateArchive()
        monkeypatch.setattr(pop_mod, "evaluate_retention", lambda _s, _a, _c, _g: None)
        await store.promote_audited("g1", audit, archive=archive)
        assert store.get_active().id == "g1"  # type: ignore[union-attr]
        assert store.last_promotion_record is not None
        entries_g1 = archive.entries_for("g1")
        assert "no prior proven set" in entries_g1[-1].detail
        assert "prior_archive_event=" not in entries_g1[-1].detail

        # Unknown & ineligible candidates WITH incumbent populate incumbent_id
        with pytest.raises(ValueError):
            await store.promote_audited("ghost2", audit, archive=archive)
        assert json.loads(audit.events[-1][2])["incumbent_id"] == "g1"

        with pytest.raises(PermissionError):
            await store.promote_audited("bad", audit)
        assert json.loads(audit.events[-1][2])["incumbent_id"] == "g1"

        # Retention block -> records "blocked" and raises HistoricalRegressionBlocked;
        # then governance override unlocks it and archive records "retention:" + "prior_archive_event=blocked"
        g2 = _evidence(_genome("g2", fitness_score=0.95), score=0.95)
        g2.approved_for_promotion = True
        store.add(g2)
        blocked_report = RetentionReport(
            policy_mode="replay",
            objective="obj-v1",
            blocked=True,
        )
        monkeypatch.setattr(pop_mod, "evaluate_retention", lambda _s, _a, _c, _g: blocked_report)
        with pytest.raises(HistoricalRegressionBlocked):
            await store.promote_audited("g2", audit, archive=archive)
        assert archive.latest_event("g2") == "blocked"

        gov = GovernanceDecision(
            decided_by="ops",
            rationale="new objective",
            new_objective="obj-v2",
        )
        await store.promote_audited("g2", audit, archive=archive, governance=gov)
        entries_g2 = archive.entries_for("g2")
        assert "retention:" in entries_g2[-1].detail
        assert "prior_archive_event=blocked" in entries_g2[-1].detail

        # Compensation when commit fails WITH incumbent whose capability scores later decayed
        g2_active = store.get("g2")
        assert g2_active is not None
        g2_active.eval_scores = {"proxy_ifeval": 0.0}
        store.add(g2_active)
        g3 = _evidence(_genome("g3", fitness_score=0.99), score=0.99)
        g3.approved_for_promotion = True
        store.add(g3)
        with pytest.raises(RuntimeError, match="audit fail"):
            await store.promote_audited(
                "g3",
                _MemoryAudit(fail_on="promotion_committed"),
                policy=PromotionPolicy(min_promotion_margin=0.0),
            )
        assert store.get("g2").is_active is True  # type: ignore[union-attr]
        assert store.get("g3").is_active is False  # type: ignore[union-attr]

        # rollback_audited: commit failure with target restores `before` and deactivates `target`
        with pytest.raises(RuntimeError, match="audit fail"):
            await store.rollback_audited(_MemoryAudit(fail_on="rollback_committed"))
        assert store.get("g2").is_active is True  # type: ignore[union-attr]
        assert store.get("g3").is_active is False  # type: ignore[union-attr]

        # rollback_audited: success logs rollback with last_promotion_record and audits both ids
        caplog.set_level("INFO", logger="maistro_evolve.population")
        rb_audit = _MemoryAudit()
        target = await store.rollback_audited(rb_audit)
        assert target is not None and target.id == "g3"
        assert rb_audit.events == [
            ("rollback_attempt", "g2", ""),
            ("rollback_committed", "g3", ""),
        ]
        assert "rollback to g3" in caplog.text

        # rollback_audited with target=None and last_promotion_record!=None must not crash on `or`
        solo_store = PopulationStore()
        solo = _evidence(_genome("solo", fitness_score=0.9))
        solo.approved_for_promotion = True
        solo_store.add(solo)
        await solo_store.promote_audited("solo", _MemoryAudit())
        assert solo_store.last_promotion_record is not None
        assert await solo_store.rollback_audited(_MemoryAudit()) is None
        with pytest.raises(RuntimeError, match="audit fail"):
            await solo_store.rollback_audited(_MemoryAudit(fail_on="rollback_committed"))

        # rollback_audited on empty store records empty ids
        empty_audit = _MemoryAudit()
        assert await PopulationStore().rollback_audited(empty_audit) is None
        assert empty_audit.events == [("rollback_attempt", "", ""), ("rollback_committed", "", "")]

    def test_cull_bottom_min_one_island_defaults_force_assign_and_migrate_edge_cases(
        self,
    ) -> None:
        # cull_bottom cutoff = max(1, int(2 * 0.01)) == 1 (not 2)
        store = PopulationStore()
        store.add(_genome("a", fitness_score=0.1))
        store.add(_genome("b", fitness_score=0.9))
        assert store.cull_bottom(0.01) == 1
        assert store.get("b") is not None

        # IslandPopulation default island_count=3, property, clamp max(1, 0)==1
        ip_default = IslandPopulation()
        assert ip_default.island_count == 3
        assert IslandPopulation(island_count=0).island_count == 1

        # assign with parent_a_id not in _primary falls back cleanly
        orphan = _genome("orphan", parent_a_id="missing_parent")
        iid = ip_default.assign(orphan)
        assert iid in (0, 1, 2)

        # force_assign idempotency & no duplicate append when already in island list
        ip_default.force_assign("orphan", (iid + 1) % 3)
        assert ip_default.home_island("orphan") == iid
        ip_default._islands[0].append("pre_present")
        ip_default.force_assign("pre_present", 0)
        assert ip_default.get_members(0).count("pre_present") == 1

        # migrate_islands: empty island 0 (continue not break), unscored/missing ids,
        # 0.0 vs +0.5 (kills or 1.0 & and 0.0) and 0.0 vs -0.5 (kills or -1.0)
        m_store = PopulationStore()
        m_store.add(_genome("unscored", fitness_score=None))
        m_store.add(_genome("zero1", fitness_score=0.0))
        m_store.add(_genome("pos1", fitness_score=0.5))
        m_store.add(_genome("zero2", fitness_score=0.0))
        m_store.add(_genome("neg2", fitness_score=-0.5))

        ip = IslandPopulation(island_count=3)
        # Island 0 has only unscored + missing id -> best_id is None
        ip.force_assign("unscored", 0)
        ip.force_assign("dangling_missing", 0)
        # Island 1 has 0.0 and 0.5 -> pos1 must win
        ip.force_assign("zero1", 1)
        ip.force_assign("pos1", 1)
        # Island 2 has 0.0 and -0.5 -> zero2 must win
        ip.force_assign("zero2", 2)
        ip.force_assign("neg2", 2)

        migrate_islands(ip, m_store)
        assert "pos1" in ip.get_members(0) and "zero1" not in ip.get_members(0)
        assert "zero2" in ip.get_members(0) and "neg2" not in ip.get_members(0)
