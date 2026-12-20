from __future__ import annotations

import inspect
import math

import pytest

from maistro_evolve.tournament import (
    _DEFAULT_ELO,
    _K_FACTOR,
    EloTournament,
    GenomeBattle,
    GenomeRating,
)


class TestEloTournament:
    def test_new_tournament_has_no_battles(self):
        t = EloTournament()
        assert t.get_stats()["total_battles"] == 0

    def test_record_battle_winner_a(self):
        t = EloTournament()
        battle = t.record_battle("proxy_ifeval", "g1", "g2", 0.8, 0.4)
        assert battle.winner_id == "g1"
        assert battle.score_a == 0.8
        assert battle.score_b == 0.4

    def test_record_battle_winner_b(self):
        t = EloTournament()
        battle = t.record_battle("proxy_ifeval", "g1", "g2", 0.3, 0.9)
        assert battle.winner_id == "g2"

    def test_record_battle_draw(self):
        t = EloTournament()
        battle = t.record_battle("proxy_ifeval", "g1", "g2", 0.5, 0.5)
        assert battle.winner_id == "draw"

    def test_elo_updates_on_win(self):
        t = EloTournament()
        t.record_battle("proxy_ifeval", "g1", "g2", 0.8, 0.4)
        elo_a = t.get_elo("g1", "proxy_ifeval")
        elo_b = t.get_elo("g2", "proxy_ifeval")
        assert elo_a > _DEFAULT_ELO
        assert elo_b < _DEFAULT_ELO
        delta = elo_a - _DEFAULT_ELO
        assert abs(delta - _K_FACTOR * (1.0 - 0.5)) < 0.01

    def test_elo_converges_over_many_battles(self):
        t = EloTournament()
        for _ in range(50):
            t.record_battle("proxy_ifeval", "strong", "weak", 0.8, 0.2)
        elo_strong = t.get_elo("strong", "proxy_ifeval")
        elo_weak = t.get_elo("weak", "proxy_ifeval")
        assert elo_strong > elo_weak
        assert elo_strong > 1400

    def test_get_avg_elo(self):
        t = EloTournament()
        t.record_battle("proxy_ifeval", "g1", "g2", 0.8, 0.4)
        t.record_battle("proxy_bfcl", "g1", "g2", 0.3, 0.7)
        avg = t.get_avg_elo("g1")
        assert 1100 < avg < 1300

    def test_get_avg_elo_unknown(self):
        t = EloTournament()
        assert t.get_avg_elo("unknown") == _DEFAULT_ELO

    def test_leaderboard_sorted_by_elo(self):
        t = EloTournament()
        for _ in range(20):
            t.record_battle("proxy_ifeval", "g1", "g2", 0.9, 0.1)
            t.record_battle("proxy_ifeval", "g2", "g3", 0.8, 0.2)
        lb = t.get_leaderboard()
        assert lb[0]["genome_id"] == "g1"
        assert lb[0]["avg_elo"] > lb[1]["avg_elo"]

    def test_leaderboard_filtered_by_benchmark(self):
        t = EloTournament()
        t.record_battle("proxy_ifeval", "g1", "g2", 0.8, 0.4)
        t.record_battle("proxy_bfcl", "g1", "g2", 0.3, 0.7)
        lb = t.get_leaderboard(benchmark="proxy_ifeval")
        assert all(isinstance(e, dict) for e in lb)
        assert [e["total_battles"] for e in lb] == [1, 1]

    def test_unfiltered_leaderboard_sums_battles_across_benchmarks(self):
        """No battle is recorded against the name "overall", so looking one up
        reported total_battles=0 for every genome — a perfect record reading as
        unproven. This is user-facing via GET /v1/tournament/leaderboard."""
        t = EloTournament()
        t.record_battle("ifeval", "g1", "g2", 0.9, 0.1)
        t.record_battle("bfcl", "g1", "g2", 0.9, 0.1)
        t.record_battle("swebench", "g1", "g2", 0.5, 0.5)  # draw

        board = {e["genome_id"]: e for e in t.get_leaderboard()}
        assert board["g1"]["total_battles"] == 3
        assert board["g2"]["total_battles"] == 3
        assert board["g1"]["win_rate"] == pytest.approx((2 + 0.5) / 3)
        assert board["g2"]["win_rate"] == pytest.approx(0.5 / 3)

    def test_reading_the_leaderboard_does_not_mutate_ratings(self):
        """_get_rating creates on miss, so the "overall" lookup inserted a
        phantom default-elo rating per genome. get_avg_elo averages over every
        rating for a genome, so merely reading the leaderboard moved the number
        that feeds compute_fitness's elo component."""
        t = EloTournament()
        t.record_battle("ifeval", "g1", "g2", 0.9, 0.1)
        t.record_battle("bfcl", "g1", "g2", 0.9, 0.1)

        before = t.get_avg_elo("g1")
        t.get_leaderboard()
        assert t.get_avg_elo("g1") == before
        assert t.get_leaderboard() == t.get_leaderboard()  # idempotent
        assert all(bench != "overall" for _gid, bench in t._ratings)

    def test_empty_leaderboard(self):
        assert EloTournament().get_leaderboard() == []
        assert EloTournament().get_leaderboard(benchmark="ifeval") == []

    def test_tournament_select(self):
        t = EloTournament()
        for _ in range(20):
            t.record_battle("proxy_ifeval", "strong", "weak", 0.9, 0.1)
        import random

        random.seed(42)
        selected = t.tournament_select(["strong", "weak", "medium"], tournament_size=3)
        assert selected is not None
        assert selected in ["strong", "weak", "medium"]

    def test_tournament_select_empty(self):
        t = EloTournament()
        assert t.tournament_select([]) is None

    def test_battle_history_filter(self):
        t = EloTournament()
        t.record_battle("proxy_ifeval", "g1", "g2", 0.8, 0.4)
        t.record_battle("proxy_bfcl", "g1", "g3", 0.5, 0.6)
        history = t.get_battle_history(genome_id="g1")
        assert len(history) == 2
        ife_history = t.get_battle_history(benchmark="proxy_ifeval")
        assert len(ife_history) == 1

    def test_battle_history_exposes_publication_identity(self):
        """#1064: canonical publication evidence (``node_run_id``/
        ``attempt_id``) must be inspectable through the same public method the
        Hive ``/tournament/battles`` route serializes battles through --
        otherwise it exists only on ``GenomeBattle`` and is never actually
        reachable via the public API."""
        t = EloTournament()
        t.record_battle(
            "proxy_ifeval", "g1", "g2", 0.8, 0.4, node_run_id="node-1", attempt_id="attempt-a"
        )
        # A library/direct caller with no canonical identity still gets a
        # history row -- just with empty (not missing) provenance fields.
        t.record_battle("proxy_bfcl", "g1", "g3", 0.5, 0.6)

        history = t.get_battle_history(genome_id="g1")
        assert len(history) == 2
        by_benchmark = {row["benchmark"]: row for row in history}
        assert by_benchmark["proxy_ifeval"]["node_run_id"] == "node-1"
        assert by_benchmark["proxy_ifeval"]["attempt_id"] == "attempt-a"
        assert by_benchmark["proxy_bfcl"]["node_run_id"] == ""
        assert by_benchmark["proxy_bfcl"]["attempt_id"] == ""

    def test_stats(self):
        t = EloTournament()
        t.record_battle("proxy_ifeval", "g1", "g2", 0.8, 0.4)
        t.record_battle("proxy_bfcl", "g1", "g2", 0.5, 0.6)
        stats = t.get_stats()
        assert stats["total_battles"] == 2
        assert stats["total_genomes_rated"] == 2
        assert stats["benchmarks_tracked"] == 2


class TestBattleIdempotency:
    """#1064: a recovered Attempt for the same logical NodeRun must not
    re-apply wins/losses/Elo a second time."""

    def test_no_node_run_id_always_records_fresh(self):
        """Library/direct callers (no canonical identity) are unaffected."""
        t = EloTournament()
        first = t.record_battle("proxy_ifeval", "g1", "g2", 0.8, 0.4)
        second = t.record_battle("proxy_ifeval", "g1", "g2", 0.8, 0.4)
        assert first.id != second.id
        assert t.get_stats()["total_battles"] == 2

    def test_same_node_run_id_and_benchmark_is_idempotent(self):
        t = EloTournament()
        first = t.record_battle(
            "proxy_ifeval", "g1", "g2", 0.8, 0.4, node_run_id="node-1", attempt_id="attempt-a"
        )
        elo_after_first = t.get_elo("g1", "proxy_ifeval")

        replay = t.record_battle(
            "proxy_ifeval", "g1", "g2", 0.8, 0.4, node_run_id="node-1", attempt_id="attempt-b"
        )

        assert replay.id == first.id
        assert replay.attempt_id == "attempt-a"  # the original publication, not the replay
        assert t.get_stats()["total_battles"] == 1
        assert t.get_elo("g1", "proxy_ifeval") == elo_after_first

    def test_same_node_run_id_different_benchmark_records_independently(self):
        """Idempotency is keyed by (node_run_id, benchmark): a multi-benchmark
        battle NodeRun that faults after recording benchmark A must be able
        to record benchmark B on retry without re-recording A."""
        t = EloTournament()
        t.record_battle(
            "proxy_ifeval", "g1", "g2", 0.8, 0.4, node_run_id="node-1", attempt_id="attempt-a"
        )
        t.record_battle(
            "proxy_bfcl", "g1", "g2", 0.3, 0.7, node_run_id="node-1", attempt_id="attempt-a"
        )
        assert t.get_stats()["total_battles"] == 2

    def test_different_node_run_id_is_a_genuine_new_battle(self):
        """A real later rematch of the same pair/benchmark (a different
        logical NodeRun) must never be suppressed by idempotency."""
        t = EloTournament()
        t.record_battle(
            "proxy_ifeval", "g1", "g2", 0.8, 0.4, node_run_id="node-1", attempt_id="attempt-a"
        )
        t.record_battle(
            "proxy_ifeval", "g1", "g2", 0.2, 0.9, node_run_id="node-2", attempt_id="attempt-b"
        )
        assert t.get_stats()["total_battles"] == 2

    def test_find_published_battle(self):
        t = EloTournament()
        assert t.find_published_battle("node-1", "proxy_ifeval") is None
        assert t.find_published_battle("", "proxy_ifeval") is None
        battle = t.record_battle(
            "proxy_ifeval", "g1", "g2", 0.8, 0.4, node_run_id="node-1", attempt_id="attempt-a"
        )
        found = t.find_published_battle("node-1", "proxy_ifeval")
        assert found is not None
        assert found.id == battle.id

    def test_find_published_battle_is_indexed_not_a_linear_scan(self):
        """#1064: ``record_battle`` calls ``find_published_battle`` for every
        canonical battle it records, so a long-running tournament must not
        pay an O(n) ``_battles`` scan on every one of them -- the index dict
        is consulted directly instead."""
        t = EloTournament()
        for i in range(500):
            t.record_battle(
                "proxy_ifeval",
                f"g{i}",
                f"h{i}",
                0.8,
                0.4,
                node_run_id=f"node-{i}",
                attempt_id="attempt-a",
            )
        assert len(t._battles) == 500
        assert len(t._published_battles) == 500

        # The index, not ``_battles``, is what answers the lookup: emptying
        # ``_battles`` (impossible for a real scan to still find anything in)
        # must not change the answer, proving the index -- not a scan -- is
        # authoritative here.
        last = t._battles[-1]
        t._battles.clear()
        found = t.find_published_battle("node-499", "proxy_ifeval")
        assert found is not None
        assert found.id == last.id


class TestEloTournamentMutationContracts:
    """Comprehensive mutation contracts for Elo formulas, ratings, leaderboard, selection, and history."""

    def test_constants_defaults_and_genome_rating_arithmetic(self) -> None:
        assert _DEFAULT_ELO == 1200.0
        assert _K_FACTOR == 32.0

        empty_battle = GenomeBattle()
        assert empty_battle.id == 0
        assert empty_battle.score_a == 0.0
        assert empty_battle.score_b == 0.0

        # GenomeRating zero battles -> win_rate 0.0; non-zero with 1+1+1 kills | and ^, draws=2 kills 0.5**2
        r0 = GenomeRating("g", "b")
        assert r0.total_battles == 0
        assert r0.win_rate == 0.0
        r1 = GenomeRating("g", "b", wins=3, losses=3, draws=3)
        assert r1.total_battles == 9
        r2 = GenomeRating("g", "b", wins=1, losses=0, draws=2)
        assert r2.total_battles == 3
        assert r2.win_rate == pytest.approx(2.0 / 3.0)

        # Default parameters
        assert (
            inspect.signature(EloTournament.tournament_select).parameters["tournament_size"].default
            == 3
        )
        assert inspect.signature(EloTournament.get_battle_history).parameters["limit"].default == 50

    def test_exact_elo_math_unequal_ratings_draws_and_ids(self) -> None:
        t = EloTournament()
        # Battle 1: equal Elos -> a_low wins (1216 vs 1184)
        b1 = t.record_battle("bm", "a_low", "b_low", 1.0, 0.0)
        assert b1.id == 1
        assert t.get_elo("a_low", "bm") == pytest.approx(1216.0)
        assert t.get_elo("b_low", "bm") == pytest.approx(1184.0)

        # Battle 2: unequal Elos (1216 vs 1184) -> b_low wins (tests pow(10, diff/400), actual 0.0/1.0, ra.losses, rb.wins, sub vs mul)
        ra_before = t.get_elo("a_low", "bm")
        rb_before = t.get_elo("b_low", "bm")
        expected_a = 1.0 / (1.0 + math.pow(10, (rb_before - ra_before) / 400.0))
        b2 = t.record_battle("bm", "a_low", "b_low", 0.1, 0.9)
        assert b2.id == 2
        assert t.get_elo("a_low", "bm") == pytest.approx(
            ra_before + 32.0 * (0.0 - expected_a), abs=1e-9
        )
        assert t.get_elo("b_low", "bm") == pytest.approx(
            rb_before + 32.0 * (1.0 - (1.0 - expected_a)), abs=1e-9
        )
        assert t._get_rating("a_low", "bm").losses == 1
        assert t._get_rating("b_low", "bm").wins == 1

        # Battle 3: draw on unequal Elos with distinct float objects and genome ids < "draw"
        # First make Elos unequal again
        t.record_battle("bm", "a_low", "b_low", 1.0, 0.0)
        ra_d = t.get_elo("a_low", "bm")
        rb_d = t.get_elo("b_low", "bm")
        exp_d = 1.0 / (1.0 + math.pow(10, (rb_d - ra_d) / 400.0))
        b3 = t.record_battle("bm", "a_low", "b_low", float("0.5"), float("0.50"))
        assert b3.winner_id == "draw"
        assert t.get_elo("a_low", "bm") == pytest.approx(ra_d + 32.0 * (0.5 - exp_d), abs=1e-9)
        assert t.get_elo("b_low", "bm") == pytest.approx(
            rb_d + 32.0 * (0.5 - (1.0 - exp_d)), abs=1e-9
        )

    def test_avg_elo_total_battles_leaderboard_selection_and_history_isolation(self) -> None:
        t = EloTournament()
        # Three benchmarks bm_aaa < bm_mid < bm_zzz and three genomes g_aaa < g_mid < g_zzz
        t.record_battle("bm_aaa", "g_aaa", "g_zzz", 1.0, 0.0)  # g_aaa=1216, g_zzz=1184
        t.record_battle("bm_mid", "g_mid", "g_aaa", 1.0, 0.0)  # g_mid=1216, g_aaa=1184
        t.record_battle(
            "bm_mid", "g_zzz", "g_mid", 0.2, 0.8
        )  # g_mid wins on bm_mid -> fractional Elo!
        t.record_battle("bm_zzz", "g_mid", "g_zzz", 0.1, 0.9)  # g_mid=1184 on bm_zzz
        t.record_battle("bm_zzz", "g_aaa", "g_zzz", 1.0, 0.0)  # g_aaa high on bm_zzz
        t.record_battle(
            "bm_aaa", "g_aaa", "g_aaa2", 1.0, 0.0
        )  # g_aaa has 4 battles (!= 3), genome_b < g_mid
        t.record_battle("bm_zzz", "g_zzz", "g_zzz2", 1.0, 0.0)  # genome_a > g_mid

        fresh_mid = "g_mid".encode("ascii").decode("ascii")
        fresh_bm_mid = "bm_mid".encode("ascii").decode("ascii")

        # get_avg_elo isolates g_mid from g_aaa/g_zzz and uses true float division (not //)
        elo_bm_mid = t.get_elo("g_mid", "bm_mid")
        elo_bm_zzz = t.get_elo("g_mid", "bm_zzz")
        expected_avg = (elo_bm_mid + elo_bm_zzz) / 2.0
        assert expected_avg != int(expected_avg)  # fractional so // fails
        assert t.get_avg_elo(fresh_mid) == pytest.approx(expected_avg, abs=1e-9)

        # get_total_battles isolates g_mid (3 battles: 2 on bm_mid + 1 on bm_zzz)
        assert t.get_total_battles(fresh_mid) == 3

        # get_leaderboard unfiltered uses true division and round(..., 1)
        lb_all = {e["genome_id"]: e for e in t.get_leaderboard()}
        assert lb_all["g_mid"]["avg_elo"] == round(expected_avg, 1)
        # Ensure fractional part has >1 decimals so round(..., 2) and round(..., 0) both differ
        assert round(expected_avg, 1) != round(expected_avg, 2)
        assert round(expected_avg, 1) != round(expected_avg, 0)

        # get_leaderboard filtered by non-interned bm_mid (bm_aaa came before -> kills continue->break)
        lb_mid = {e["genome_id"]: e for e in t.get_leaderboard(benchmark=fresh_bm_mid)}
        assert set(lb_mid.keys()) == {"g_mid", "g_aaa", "g_zzz"}
        assert lb_mid["g_mid"]["avg_elo"] == round(elo_bm_mid, 1)
        assert lb_mid["g_mid"]["total_battles"] == 2

        # tournament_select switches between get_avg_elo (benchmark=None) and get_elo (benchmark!=None)
        t_sel = EloTournament()
        # g_high_avg wins heavily on bm_other, loses on bm_spec; g_high_spec wins on bm_spec, loses on bm_other
        t_sel.record_battle("bm_spec", "g_high_spec", "g_high_avg", 1.0, 0.0)
        for _ in range(3):
            t_sel.record_battle("bm_other", "g_high_avg", "g_high_spec", 1.0, 0.0)
        assert t_sel.get_avg_elo("g_high_avg") > t_sel.get_avg_elo("g_high_spec")
        assert t_sel.get_elo("g_high_spec", "bm_spec") > t_sel.get_elo("g_high_avg", "bm_spec")
        assert (
            t_sel.tournament_select(
                ["g_high_avg", "g_high_spec"], benchmark=None, tournament_size=2
            )
            == "g_high_avg"
        )
        assert (
            t_sel.tournament_select(
                ["g_high_avg", "g_high_spec"], benchmark="bm_spec", tournament_size=2
            )
            == "g_high_spec"
        )

        # get_battle_history isolates non-interned genome_id (both a and b positions) & benchmark, and exact [-limit:]
        hist_mid = t.get_battle_history(genome_id=fresh_mid)
        assert [b["id"] for b in hist_mid] == [2, 3, 4]
        hist_bm = t.get_battle_history(benchmark=fresh_bm_mid)
        assert [b["id"] for b in hist_bm] == [2, 3]
        hist_lim = t.get_battle_history(limit=2)
        assert [b["id"] for b in hist_lim] == [6, 7]
