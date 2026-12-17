"""Coverage for maistro.agents.tournament.Tournament (was 0%)."""

from __future__ import annotations

import inspect
import math

import pytest

import maistro.agents.tournament as tournament_mod
from maistro.agents.tournament import (
    _DEFAULT_ELO,
    _K_FACTOR,
    _MIN_BATTLES,
    _PROMOTION_THRESHOLD,
    AgentRating,
    BattleRecord,
    Tournament,
)


def _expected(ra: float, rb: float) -> float:
    return 1 / (1 + math.pow(10, (rb - ra) / 400))


# --- AgentRating -----------------------------------------------------------


def test_agent_rating_defaults() -> None:
    rating = AgentRating(agent="a", intent="chat")
    assert rating.elo == _DEFAULT_ELO
    assert rating.wins == 0
    assert rating.losses == 0
    assert rating.draws == 0
    assert rating.total_battles == 0
    assert rating.win_rate == 0.0


def test_agent_rating_win_rate_counts_draws_as_half() -> None:
    rating = AgentRating(agent="a", intent="chat", wins=3, losses=1, draws=2)
    assert rating.total_battles == 6
    assert rating.win_rate == (3 + 0.5 * 2) / 6


def test_agent_rating_win_rate_zero_battles_is_zero_not_division_error() -> None:
    rating = AgentRating(agent="a", intent="chat", wins=0, losses=0, draws=0)
    assert rating.win_rate == 0.0


# --- record_battle: winner determination -----------------------------------


def test_record_battle_agent_a_wins_when_score_a_higher() -> None:
    t = Tournament()
    record = t.record_battle("chat", "alpha", "beta", score_a=0.9, score_b=0.4)
    assert record.winner == "alpha"
    assert record.score_a == 0.9
    assert record.score_b == 0.4
    assert record.id == 1
    assert record.intent == "chat"
    assert record.agent_a == "alpha"
    assert record.agent_b == "beta"


def test_record_battle_agent_b_wins_when_score_b_higher() -> None:
    t = Tournament()
    record = t.record_battle("chat", "alpha", "beta", score_a=0.2, score_b=0.7)
    assert record.winner == "beta"


def test_record_battle_draw_when_scores_equal() -> None:
    t = Tournament()
    record = t.record_battle("chat", "alpha", "beta", score_a=0.5, score_b=0.5)
    assert record.winner == "draw"


def test_record_battle_ids_increment_across_calls() -> None:
    t = Tournament()
    r1 = t.record_battle("chat", "a", "b", 1.0, 0.0)
    r2 = t.record_battle("chat", "a", "b", 1.0, 0.0)
    r3 = t.record_battle("chat", "a", "b", 1.0, 0.0)
    assert (r1.id, r2.id, r3.id) == (1, 2, 3)


def test_record_battle_judge_model_default_is_empty_string() -> None:
    t = Tournament()
    record = t.record_battle("chat", "a", "b", 1.0, 0.0)
    assert record.judge_model == ""


def test_record_battle_judge_model_recorded_when_provided() -> None:
    t = Tournament()
    record = t.record_battle("chat", "a", "b", 1.0, 0.0, judge_model="gpt-judge")
    assert record.judge_model == "gpt-judge"


# --- record_battle: exact Elo math ------------------------------------------


def test_record_battle_equal_elo_win_moves_rating_by_half_k() -> None:
    # Both start at default Elo 1200, so expected_a = expected_b = 0.5.
    # Winner gets +K*(1-0.5) = +16, loser gets +K*(0-0.5) = -16.
    t = Tournament()
    t.record_battle("chat", "alpha", "beta", score_a=1.0, score_b=0.0)

    ra = t._get_rating("alpha", "chat")
    rb = t._get_rating("beta", "chat")

    assert ra.elo == _DEFAULT_ELO + _K_FACTOR * 0.5
    assert rb.elo == _DEFAULT_ELO - _K_FACTOR * 0.5
    assert ra.elo == 1216.0
    assert rb.elo == 1184.0
    assert ra.wins == 1
    assert ra.losses == 0
    assert rb.wins == 0
    assert rb.losses == 1


def test_record_battle_draw_at_equal_elo_leaves_elo_unchanged() -> None:
    # expected_a = expected_b = 0.5, actual_a = actual_b = 0.5 -> delta is 0.
    t = Tournament()
    t.record_battle("chat", "alpha", "beta", score_a=0.5, score_b=0.5)

    ra = t._get_rating("alpha", "chat")
    rb = t._get_rating("beta", "chat")

    assert ra.elo == _DEFAULT_ELO
    assert rb.elo == _DEFAULT_ELO
    assert ra.draws == 1
    assert rb.draws == 1


def test_record_battle_underdog_upset_gains_more_than_half_k() -> None:
    # Pre-seed unequal ratings: alpha=1400, beta=1000 (400 elo gap).
    t = Tournament()
    t._ratings[("alpha", "chat")] = AgentRating(agent="alpha", intent="chat", elo=1400.0)
    t._ratings[("beta", "chat")] = AgentRating(agent="beta", intent="chat", elo=1000.0)

    expected_alpha = _expected(1400.0, 1000.0)
    expected_beta = 1 - expected_alpha

    # Underdog beta wins.
    t.record_battle("chat", "alpha", "beta", score_a=0.1, score_b=0.9)

    ra = t._get_rating("alpha", "chat")
    rb = t._get_rating("beta", "chat")

    assert ra.elo == 1400.0 + _K_FACTOR * (0.0 - expected_alpha)
    assert rb.elo == 1000.0 + _K_FACTOR * (1.0 - expected_beta)
    # Favorite losing to a 400-point underdog should drop more than half of K.
    assert _DEFAULT_ELO < 1400.0  # sanity: default unused here, just documents baseline
    assert (1400.0 - ra.elo) > _K_FACTOR / 2


def test_record_battle_favorite_win_gains_less_than_half_k() -> None:
    t = Tournament()
    t._ratings[("alpha", "chat")] = AgentRating(agent="alpha", intent="chat", elo=1400.0)
    t._ratings[("beta", "chat")] = AgentRating(agent="beta", intent="chat", elo=1000.0)

    expected_alpha = _expected(1400.0, 1000.0)

    t.record_battle("chat", "alpha", "beta", score_a=0.9, score_b=0.1)

    ra = t._get_rating("alpha", "chat")
    assert ra.elo == 1400.0 + _K_FACTOR * (1.0 - expected_alpha)
    # A heavy favorite winning the expected result should gain less than half K.
    assert (ra.elo - 1400.0) < _K_FACTOR / 2


def test_record_battle_separate_intents_get_independent_ratings() -> None:
    t = Tournament()
    t.record_battle("chat", "alpha", "beta", score_a=1.0, score_b=0.0)
    t.record_battle("code", "alpha", "beta", score_a=0.0, score_b=1.0)

    chat_alpha = t._get_rating("alpha", "chat")
    code_alpha = t._get_rating("alpha", "code")
    assert chat_alpha.elo == 1216.0
    assert code_alpha.elo == 1184.0
    assert chat_alpha.wins == 1
    assert code_alpha.losses == 1


def test_record_battle_evicts_oldest_when_exceeding_max_battles() -> None:
    t = Tournament()
    t._max_battles = 3
    for _i in range(4):
        t.record_battle("chat", "alpha", "beta", score_a=1.0, score_b=0.0)
    assert len(t._battles) == 3
    # The first battle (id=1) should have been evicted.
    assert [b.id for b in t._battles] == [2, 3, 4]


# --- get_leaderboard ---------------------------------------------------------


def test_get_leaderboard_sorted_descending_by_elo() -> None:
    t = Tournament()
    t.record_battle("chat", "alpha", "beta", score_a=1.0, score_b=0.0)
    board = t.get_leaderboard("chat")
    assert [row["agent"] for row in board] == ["alpha", "beta"]
    assert board[0]["elo"] == 1216.0
    assert board[1]["elo"] == 1184.0
    assert board[0]["wins"] == 1
    assert board[0]["losses"] == 0
    assert board[0]["total"] == 1
    assert board[0]["win_rate"] == 1.0
    assert board[1]["win_rate"] == 0.0


def test_get_leaderboard_filters_by_intent() -> None:
    t = Tournament()
    t.record_battle("chat", "alpha", "beta", score_a=1.0, score_b=0.0)
    t.record_battle("code", "gamma", "delta", score_a=1.0, score_b=0.0)
    board = t.get_leaderboard("chat")
    assert {row["agent"] for row in board} == {"alpha", "beta"}


def test_get_leaderboard_empty_intent_returns_empty_list() -> None:
    t = Tournament()
    assert t.get_leaderboard("nonexistent") == []


def test_get_leaderboard_rounds_elo_and_win_rate() -> None:
    t = Tournament()
    t._ratings[("alpha", "chat")] = AgentRating(
        agent="alpha", intent="chat", elo=1234.567, wins=1, losses=2
    )
    board = t.get_leaderboard("chat")
    assert board[0]["elo"] == 1234.6
    assert board[0]["win_rate"] == round(1 / 3, 3)


# --- check_promotions ---------------------------------------------------------


def test_check_promotions_returns_none_when_no_challengers() -> None:
    t = Tournament()
    assert t.check_promotions("chat", "incumbent") is None


def test_check_promotions_returns_none_when_below_min_battles() -> None:
    t = Tournament()
    challenger = AgentRating(agent="challenger", intent="chat", elo=1300.0, wins=_MIN_BATTLES - 1)
    t._ratings[("challenger", "chat")] = challenger
    t._ratings[("incumbent", "chat")] = AgentRating(agent="incumbent", intent="chat", elo=1200.0)
    assert t.check_promotions("chat", "incumbent") is None


def test_check_promotions_returns_none_when_margin_below_threshold() -> None:
    t = Tournament()
    # Margin of exactly threshold-1 should not promote.
    challenger = AgentRating(
        agent="challenger",
        intent="chat",
        elo=1200.0 + _PROMOTION_THRESHOLD - 1,
        wins=_MIN_BATTLES,
    )
    t._ratings[("challenger", "chat")] = challenger
    t._ratings[("incumbent", "chat")] = AgentRating(agent="incumbent", intent="chat", elo=1200.0)
    assert t.check_promotions("chat", "incumbent") is None


def test_check_promotions_promotes_at_exact_threshold_margin() -> None:
    t = Tournament()
    challenger = AgentRating(
        agent="challenger",
        intent="chat",
        elo=1200.0 + _PROMOTION_THRESHOLD,
        wins=_MIN_BATTLES,
    )
    t._ratings[("challenger", "chat")] = challenger
    t._ratings[("incumbent", "chat")] = AgentRating(agent="incumbent", intent="chat", elo=1200.0)
    assert t.check_promotions("chat", "incumbent") == "challenger"


def test_check_promotions_picks_largest_margin_among_multiple_challengers() -> None:
    t = Tournament()
    t._ratings[("incumbent", "chat")] = AgentRating(agent="incumbent", intent="chat", elo=1200.0)
    t._ratings[("small_margin", "chat")] = AgentRating(
        agent="small_margin", intent="chat", elo=1260.0, wins=_MIN_BATTLES
    )
    t._ratings[("big_margin", "chat")] = AgentRating(
        agent="big_margin", intent="chat", elo=1400.0, wins=_MIN_BATTLES
    )
    assert t.check_promotions("chat", "incumbent") == "big_margin"


def test_check_promotions_ignores_incumbent_itself() -> None:
    t = Tournament()
    t._ratings[("incumbent", "chat")] = AgentRating(
        agent="incumbent", intent="chat", elo=1400.0, wins=_MIN_BATTLES
    )
    assert t.check_promotions("chat", "incumbent") is None


def test_check_promotions_ignores_other_intents() -> None:
    t = Tournament()
    t._ratings[("incumbent", "chat")] = AgentRating(agent="incumbent", intent="chat", elo=1200.0)
    t._ratings[("challenger", "code")] = AgentRating(
        agent="challenger", intent="code", elo=1400.0, wins=_MIN_BATTLES
    )
    assert t.check_promotions("chat", "incumbent") is None


# --- get_battle_history -------------------------------------------------------


def test_get_battle_history_returns_all_fields() -> None:
    t = Tournament()
    t.record_battle("chat", "alpha", "beta", score_a=1.0, score_b=0.0, judge_model="judge1")
    history = t.get_battle_history()
    assert len(history) == 1
    entry = history[0]
    assert entry["id"] == 1
    assert entry["intent"] == "chat"
    assert entry["agent_a"] == "alpha"
    assert entry["agent_b"] == "beta"
    assert entry["winner"] == "alpha"
    assert entry["score_a"] == 1.0
    assert entry["score_b"] == 0.0
    assert entry["judge_model"] == "judge1"
    assert "timestamp" in entry


def test_get_battle_history_filters_by_agent_either_side() -> None:
    t = Tournament()
    t.record_battle("chat", "alpha", "beta", score_a=1.0, score_b=0.0)
    t.record_battle("chat", "gamma", "alpha", score_a=0.0, score_b=1.0)
    t.record_battle("chat", "gamma", "delta", score_a=1.0, score_b=0.0)

    history = t.get_battle_history(agent="alpha")
    assert len(history) == 2
    assert all("alpha" in (h["agent_a"], h["agent_b"]) for h in history)


def test_get_battle_history_filters_by_intent() -> None:
    t = Tournament()
    t.record_battle("chat", "alpha", "beta", score_a=1.0, score_b=0.0)
    t.record_battle("code", "alpha", "beta", score_a=1.0, score_b=0.0)
    history = t.get_battle_history(intent="code")
    assert len(history) == 1
    assert history[0]["intent"] == "code"


def test_get_battle_history_respects_limit_and_returns_most_recent() -> None:
    t = Tournament()
    for _ in range(5):
        t.record_battle("chat", "alpha", "beta", score_a=1.0, score_b=0.0)
    history = t.get_battle_history(limit=2)
    assert len(history) == 2
    assert [h["id"] for h in history] == [4, 5]


def test_get_battle_history_no_filters_returns_everything_up_to_default_limit() -> None:
    t = Tournament()
    for _ in range(3):
        t.record_battle("chat", "alpha", "beta", score_a=1.0, score_b=0.0)
    history = t.get_battle_history()
    assert len(history) == 3


# --- get_stats -----------------------------------------------------------------


def test_get_stats_empty_tournament() -> None:
    t = Tournament()
    stats = t.get_stats()
    assert stats == {"total_battles": 0, "total_ratings": 0, "intents_tracked": 0}


def test_get_stats_counts_battles_ratings_and_distinct_intents() -> None:
    t = Tournament()
    t.record_battle("chat", "alpha", "beta", score_a=1.0, score_b=0.0)
    t.record_battle("chat", "alpha", "beta", score_a=0.0, score_b=1.0)
    t.record_battle("code", "gamma", "delta", score_a=1.0, score_b=0.0)

    stats = t.get_stats()
    assert stats["total_battles"] == 3
    assert stats["total_ratings"] == 4
    assert stats["intents_tracked"] == 2


# --- BattleRecord dataclass defaults ------------------------------------------


def test_battle_record_defaults() -> None:
    record = BattleRecord()
    assert record.id == 0
    assert record.intent == ""
    assert record.agent_a == ""
    assert record.agent_b == ""
    assert record.winner == ""
    assert record.score_a == 0.0
    assert record.score_b == 0.0
    assert record.judge_model == ""
    assert isinstance(record.timestamp, float)


def test_tournament_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    # L15/L16/L47/L63/L185 exact constants, total_battles arithmetic (kills BitOr/BitXor), _max_battles, limit=50
    assert _PROMOTION_THRESHOLD == 50
    assert _MIN_BATTLES == 10
    assert AgentRating(agent="a", intent="i", wins=1, losses=2, draws=2).total_battles == 5
    t = Tournament()
    assert t._max_battles == 10000
    assert inspect.signature(Tournament.get_battle_history).parameters["limit"].default == 50

    # L82/L106/L109/L113/L116 score_b > score_a with non-interned floats (draw vs b-win vs a-win), Elo floor-div kill, rb.wins += 1
    a_name = "".join(["zzz_", "agent_a"])
    b_name = "".join(["aaa_", "agent_b"])
    # Set Elo diff = 200 so (rb.elo - ra.elo) / 400 == 0.5 != 200 // 400 == 0
    ra = t._get_rating(a_name, "math_intent")
    rb = t._get_rating(b_name, "math_intent")
    ra.elo = 1000.0
    rb.elo = 1200.0
    # Draw with distinct float objects (kills score_b is not score_a / != score_a)
    s_a = float("0.5")
    s_b = float("0.50")
    rec_draw = t.record_battle("math_intent", a_name, b_name, score_a=s_a, score_b=s_b)
    assert rec_draw.winner == "draw"
    expected_a = 1 / (1 + math.pow(10, 200.0 / 400))
    assert ra.elo == pytest.approx(1000.0 + _K_FACTOR * (0.5 - expected_a))

    # agent_b wins where b_name < a_name (kills winner <= agent_a and winner is agent_b)
    t2 = Tournament()
    a2 = "".join(["zzz_", "alpha"])
    b2 = "".join(["aaa_", "beta"])
    t2.record_battle("code", a2, b2, score_a=0.1, score_b=0.9)
    assert t2._get_rating(b2, "code").wins == 1
    assert t2._get_rating(a2, "code").losses == 1

    # agent_a wins where a2 > b2 (kills winner is agent_a)
    t2.record_battle(
        "code", "".join(["zzz_", "alpha"]), "".join(["aaa_", "beta"]), score_a=0.9, score_b=0.1
    )
    assert t2._get_rating(a2, "code").wins == 1

    # L137 get_leaderboard with non-interned intent between "aaa" and "zzz" (kills is and <=)
    t3 = Tournament()
    t3.record_battle("aaa_intent", "x", "y", score_a=1.0, score_b=0.0)
    t3.record_battle("mmm_intent", "p", "q", score_a=1.0, score_b=0.0)
    t3.record_battle("zzz_intent", "u", "v", score_a=1.0, score_b=0.0)
    lb = t3.get_leaderboard("".join(["mmm_", "intent"]))
    assert {row["agent"] for row in lb} == {"p", "q"}

    # L159-L171 check_promotions: other intents before/after (kills != -> >, continue -> break, is not),
    # incumbent skipped (kills == -> >/>=/is), low-battle challenger skipped (kills continue -> break, < -> !=/is not),
    # high-Elo challenger with elo=3080 vs inc=1500 (margin 1580 vs 3080%1500=80, beats second challenger 1650 with margin 150 -> kills Sub_Mod!),
    # tie-break preserves first challenger (kills > -> >=/!=/is not), and logger.info spy asserts L171 if best_challenger:
    t4 = Tournament()
    target_intent = "".join(["mmm_", "target"])
    inc_name = "".join(["mmm_", "incumbent"])
    # 1. Other intent lexicographically smaller than target_intent
    r_other_lo = t4._get_rating("other_lo", "aaa_other")
    r_other_lo.elo = 9000.0
    r_other_lo.wins = 20
    # 2. Low-battle challenger on target_intent (9 battles < 10)
    r_low = t4._get_rating("low_chal", target_intent)
    r_low.elo = 9000.0
    r_low.wins = 9
    # 3. Incumbent on target_intent
    r_inc = t4._get_rating(inc_name, target_intent)
    r_inc.elo = 1500.0
    r_inc.wins = 20
    # 4. Best challenger (name < incumbent, total_battles=11 > 10, elo=3080 -> 3080-1500=1580, 3080%1500=80)
    r_best = t4._get_rating("aaa_best", target_intent)
    r_best.elo = 3080.0
    r_best.wins = 11
    # 5. Equal-margin challenger AFTER r_best (tie must keep r_best, kills margin > best_margin -> >=)
    r_tie = t4._get_rating("nnn_tie", target_intent)
    r_tie.elo = 3080.0
    r_tie.wins = 15
    # 6. Lower-margin challenger with larger mod (1650-1500=150, 1650%1500=150 > 80 -> kills Sub_Mod!)
    r_mod = t4._get_rating("zzz_mod", target_intent)
    r_mod.elo = 1650.0
    r_mod.wins = 15

    logged: list[tuple[object, ...]] = []
    monkeypatch.setattr(tournament_mod.logger, "info", lambda *a, **kw: logged.append(a))
    winner = t4.check_promotions("".join(["mmm_", "target"]), "".join(["mmm_", "incumbent"]))
    assert winner == "aaa_best"
    assert len(logged) == 1 and "Promotion candidate" in str(logged[0][0])

    # No challenger -> returns None and does NOT log Promotion candidate (kills L171 AddNot)
    logged.clear()
    t_empty = Tournament()
    assert t_empty.check_promotions("chat", "solo") is None
    assert logged == []

    # L113 draw where "draw" <= agent_b ("zzz_b") must record a draw, NOT a win for agent_b (kills winner <= agent_b)
    t_draw = Tournament()
    t_draw.record_battle("code", "aaa_a", "zzz_b", score_a=0.5, score_b=0.5)
    assert t_draw._get_rating("zzz_b", "code").draws == 1
    assert t_draw._get_rating("zzz_b", "code").wins == 0

    # L161 challenger with name > incumbent ("zzz_win" > "mmm_inc") must NOT be skipped (kills == -> > and >=)
    t_gt = Tournament()
    r_inc_gt = t_gt._get_rating("mmm_inc", "code")
    r_inc_gt.elo = 1500.0
    r_inc_gt.wins = 20
    r_chal_gt = t_gt._get_rating("zzz_win", "code")
    r_chal_gt.elo = 1700.0
    r_chal_gt.wins = 15
    assert t_gt.check_promotions("code", "mmm_inc") == "zzz_win"

    # L189/L191 get_battle_history with non-interned agent & intent flanked by smaller/larger names (kills is, <=, >=)
    t5 = Tournament()
    t5.record_battle("aaa_i", "aaa_a", "bbb_b", score_a=1.0, score_b=0.0)
    t5.record_battle("mmm_i", "aaa_x", "bbb_y", score_a=1.0, score_b=0.0)
    t5.record_battle("mmm_i", "mmm_a", "zzz_b", score_a=1.0, score_b=0.0)
    t5.record_battle("mmm_i", "aaa_a", "mmm_a", score_a=0.0, score_b=1.0)
    t5.record_battle("zzz_i", "mmm_a", "zzz_b", score_a=1.0, score_b=0.0)
    hist = t5.get_battle_history(
        agent="".join(["mmm_", "a"]),
        intent="".join(["mmm_", "i"]),
    )
    assert len(hist) == 2
    assert all(h["intent"] == "mmm_i" for h in hist)
    assert all("mmm_a" in (h["agent_a"], h["agent_b"]) for h in hist)
