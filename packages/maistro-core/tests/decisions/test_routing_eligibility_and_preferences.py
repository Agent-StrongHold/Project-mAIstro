"""Held-coordinator eligibility and per-user preference routing (SPEC-121626-c4b4, -6522).

Two behaviours of `DecisionRoutingCoordinator`:

* a coordinator held for cache warmth is kept only while it is still one of the
  candidates it was handed (upstream policy and quota filtering dominate);
* the user's saved preference head, loaded by user id, decides among candidates
  through the bounded multiplier, so feedback recorded in the store changes the
  next routing decision.
"""

from __future__ import annotations

import logging
import math
import random
from statistics import NormalDist

import pytest

from maistro.classifier.logging import ClassifierLogger
from maistro.decisions.linear_ts import PREFERENCE_FEATURE_DIM, LinearThompsonSamplingHead
from maistro.decisions.preference_store import InMemoryPreferenceStore
from maistro.decisions.routing import DecisionRoutingCoordinator, RoutingMode, candidate_features
from maistro.decisions.types import (
    DecisionContext,
    DecisionFamily,
    PreferenceHeadState,
    RoutingCandidate,
    ScoredDecision,
    ScoredOption,
)
from maistro.decisions.utility import MULTIPLIER_MAX

pytestmark = [pytest.mark.contract("behavioral")]

_DIM = PREFERENCE_FEATURE_DIM


def _ctx(**kwargs: object) -> DecisionContext:
    base = {
        "user_id": "u",
        "workspace_id": "w",
        "session_id": "sess",
        "mounted_tool_hash": "",
        "widget_fingerprint": "tabs",
        "word_count": 12,
        "complexity_label": "simple",
        "priority": "P0",
        "coordinator_tier": None,
    }
    base.update(kwargs)
    return DecisionContext(**base)  # type: ignore[arg-type]


def _twins() -> list[RoutingCandidate]:
    """Two candidates the scorer cannot tell apart: the first one wins unaided."""
    return [
        RoutingCandidate("a", "a", "medium", "p", quality=1.0),
        RoutingCandidate("b", "b", "medium", "p", quality=1.0),
    ]


def _cheap_and_heavy() -> list[RoutingCandidate]:
    return [
        RoutingCandidate("cheap", "cheap", "small", "p", quality=0.7),
        RoutingCandidate("heavy", "heavy", "large", "p", quality=0.99),
    ]


async def _pin(
    store: InMemoryPreferenceStore, user_id: str, model_id: str, *, times: int, dim: int = _DIM
) -> None:
    """Record ``times`` pins of ``model_id`` the way the feedback route does."""
    head = LinearThompsonSamplingHead(feature_dim=dim)
    for _ in range(times):
        state = await store.load_head(user_id)
        updated = head.rank1_update(
            state, candidate_features(model_id, feature_dim=dim), reward=1.0
        )
        assert await store.save_head(user_id, updated, expected_version=state.version)


class _UnreadableStore(InMemoryPreferenceStore):
    async def load_head(self, user_id: str) -> PreferenceHeadState:
        raise ConnectionError("connection refused by 10.0.0.5")


class _FixedScorer:
    """A scorer whose chosen option is not the highest log-odds one (a separate choice head)."""

    def __init__(self, *, propensity: float = 1.0) -> None:
        self._propensity = propensity

    async def score(
        self, ctx: DecisionContext, candidates: list[RoutingCandidate]
    ) -> ScoredDecision:
        return ScoredDecision(
            family=DecisionFamily.COORDINATOR_TIER,
            options=(
                ScoredOption("a", log_odds=0.30, confidence=0.9, reasons=("tier_a",)),
                ScoredOption("b", log_odds=0.10, confidence=0.9, reasons=("tier_b",)),
            ),
            chosen_id="b",
            propensity=self._propensity,
        )


class _ScriptedScorer:
    """A scorer that answers with exactly the options and choice it was given."""

    def __init__(
        self, options: tuple[ScoredOption, ...], chosen_id: str, *, propensity: float = 1.0
    ) -> None:
        self._options = options
        self._chosen_id = chosen_id
        self._propensity = propensity

    async def score(
        self, ctx: DecisionContext, candidates: list[RoutingCandidate]
    ) -> ScoredDecision:
        return ScoredDecision(
            family=DecisionFamily.COORDINATOR_TIER,
            options=self._options,
            chosen_id=self._chosen_id,
            propensity=self._propensity,
        )


def _option(option_id: str, log_odds: float) -> ScoredOption:
    return ScoredOption(option_id, log_odds=log_odds, confidence=0.9, reasons=(f"r_{option_id}",))


#: P(first of two cold-start twins is chosen on an explored send). Each key is
#: log_odds + clip(N(0, 1), ±ln 2): a continuous tie has no mass, but both clip to
#: the same end with probability 2·(1 - Φ(ln 2))², and the earlier option takes a tie.
_COLD_TWIN_FIRST = 0.5 + (1.0 - NormalDist().cdf(math.log(2.0))) ** 2


def _seed_draws(monkeypatch: pytest.MonkeyPatch, seed: int) -> None:
    """Make the head's exploration draws a fixed sequence for this test only."""
    monkeypatch.setattr(random, "gauss", random.Random(seed).gauss)


# --- Held coordinator must still be eligible --------------------------------


@pytest.mark.asyncio
async def test_trigger1_drops_a_held_coordinator_that_is_no_longer_a_candidate() -> None:
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE)
    allowed = [RoutingCandidate("allowed", "allowed", "small", "p")]

    snapshot = await coord.on_context_change(_ctx(coordinator_tier="removed"), allowed)

    assert snapshot.chosen_model_id == "allowed"
    assert snapshot.reason != "cache_sticky_hysteresis"
    # The stickiness that was not applied is not reported as held.
    assert snapshot.sticky_coordinator is None


@pytest.mark.asyncio
async def test_trigger1_releases_the_held_coordinator_once_policy_filters_it_out() -> None:
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE)
    ctx = _ctx(coordinator_tier="cheap")

    held = await coord.on_context_change(ctx, _cheap_and_heavy())
    assert (held.chosen_model_id, held.sticky_coordinator) == ("cheap", "cheap")

    # Quota now excludes the held model; the same context must not keep it.
    only_heavy = [c for c in _cheap_and_heavy() if c.model_id != "cheap"]
    after = await coord.on_context_change(ctx, only_heavy)
    assert after.chosen_model_id == "heavy"
    assert after.sticky_coordinator is None


@pytest.mark.asyncio
async def test_trigger1_with_no_held_coordinator_still_scores_normally() -> None:
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE)
    snapshot = await coord.on_context_change(_ctx(coordinator_tier=None), _cheap_and_heavy())
    assert snapshot.chosen_model_id == "heavy"
    assert snapshot.sticky_coordinator is None


@pytest.mark.asyncio
async def test_send_does_not_report_a_held_coordinator_that_is_not_a_candidate() -> None:
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE)
    allowed = [RoutingCandidate("allowed", "allowed", "small", "p")]
    snapshot, _buffer = await coord.on_send(
        _ctx(coordinator_tier="removed"), allowed, cheap_model_ids={"allowed"}
    )
    assert snapshot.chosen_model_id == "allowed"
    assert snapshot.sticky_coordinator is None

    kept, _buffer = await coord.on_send(
        _ctx(coordinator_tier="allowed"), allowed, cheap_model_ids={"allowed"}
    )
    assert kept.sticky_coordinator == "allowed"


# --- The saved head decides among candidates --------------------------------


@pytest.mark.asyncio
async def test_a_pinned_model_wins_the_next_routing_call() -> None:
    store = InMemoryPreferenceStore(feature_dim=_DIM)
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, preference_store=store)

    before = await coord.on_context_change(_ctx(session_id="s1"), _twins())
    assert before.chosen_model_id == "a"
    assert before.preference_multiplier == 1.0

    await _pin(store, "u", "b", times=1)

    after = await coord.on_context_change(_ctx(session_id="s2"), _twins())
    assert after.chosen_model_id == "b"
    assert after.reason == "learned_preference"
    # P0 takes no exploration draw, so the learned mean is applied, not a neutral 1.0.
    assert 1.0 < after.preference_multiplier <= MULTIPLIER_MAX


@pytest.mark.asyncio
async def test_a_pin_applies_to_the_send_trigger_at_p0() -> None:
    # P0 takes no draw, so the learned mean decides; off P0 see the exploration tests.
    store = InMemoryPreferenceStore(feature_dim=_DIM)
    await _pin(store, "u", "b", times=1)
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, preference_store=store)

    snapshot, _buffer = await coord.on_send(_ctx(), _twins(), cheap_model_ids=set())

    assert snapshot.chosen_model_id == "b"
    assert snapshot.preference_multiplier > 1.0


@pytest.mark.asyncio
async def test_preferences_are_per_user() -> None:
    store = InMemoryPreferenceStore(feature_dim=_DIM)
    await _pin(store, "someone-else", "b", times=3)
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, preference_store=store)

    snapshot = await coord.on_context_change(_ctx(user_id="u"), _twins())

    assert snapshot.chosen_model_id == "a"
    assert snapshot.preference_multiplier == 1.0


@pytest.mark.asyncio
async def test_a_user_with_no_saved_head_routes_on_the_cold_start_prior() -> None:
    coord = DecisionRoutingCoordinator(
        mode=RoutingMode.LIVE, preference_store=InMemoryPreferenceStore(feature_dim=_DIM)
    )
    snapshot = await coord.on_context_change(_ctx(), _cheap_and_heavy())
    assert snapshot.chosen_model_id == "heavy"
    assert snapshot.preference_multiplier == 1.0


@pytest.mark.asyncio
async def test_an_unreadable_store_fails_open_and_logs_only_the_error_type(
    caplog: pytest.LogCaptureFixture,
) -> None:
    coord = DecisionRoutingCoordinator(
        mode=RoutingMode.LIVE, preference_store=_UnreadableStore(feature_dim=_DIM)
    )
    with caplog.at_level(logging.WARNING, logger="maistro.decisions.routing"):
        staged = await coord.on_context_change(_ctx(), _twins())
        sent, _buffer = await coord.on_send(_ctx(), _twins(), cheap_model_ids=set())

    assert (staged.chosen_model_id, staged.preference_multiplier) == ("a", 1.0)
    assert (sent.chosen_model_id, sent.preference_multiplier) == ("a", 1.0)
    assert "ConnectionError" in caplog.text
    assert "10.0.0.5" not in caplog.text


@pytest.mark.asyncio
async def test_a_learned_preference_cannot_outweigh_a_large_quality_gap() -> None:
    """The multiplier is bounded to [0.5, 2.0], so preference stays subordinate to the scorer."""
    store = InMemoryPreferenceStore(feature_dim=_DIM)
    await _pin(store, "u", "cheap", times=60)  # saturates the head's utility for "cheap"
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, preference_store=store)

    snapshot = await coord.on_context_change(_ctx(), _cheap_and_heavy())

    # heavy leads by ~1.05 log-odds; the largest preference swing here is ln 2 each way.
    assert snapshot.chosen_model_id == "heavy"
    assert snapshot.preference_multiplier <= MULTIPLIER_MAX


@pytest.mark.asyncio
async def test_a_preferred_model_that_is_not_a_candidate_is_never_chosen() -> None:
    store = InMemoryPreferenceStore(feature_dim=_DIM)
    await _pin(store, "u", "b", times=5)
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, preference_store=store)

    snapshot = await coord.on_context_change(_ctx(), [_twins()[0]])

    assert snapshot.chosen_model_id == "a"


@pytest.mark.asyncio
async def test_a_neutral_head_leaves_the_scorers_own_choice_alone() -> None:
    coord = DecisionRoutingCoordinator(
        mode=RoutingMode.LIVE,
        scorer=_FixedScorer(),
        preference_store=InMemoryPreferenceStore(feature_dim=_DIM),
    )
    snapshot = await coord.on_context_change(_ctx(), _twins())
    # The scorer chose "b" although "a" has the higher log-odds; nothing learned, nothing changes.
    assert snapshot.chosen_model_id == "b"


# --- Exploration: around the saved head, never at the staged badge ----------


@pytest.mark.asyncio
async def test_send_explores_around_the_saved_head_not_a_zero_prior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = InMemoryPreferenceStore(feature_dim=_DIM)
    await _pin(store, "u", "b", times=1)
    means: list[float] = []

    def _draw_the_mean(mean: float, _sigma: float) -> float:
        means.append(mean)
        return mean

    monkeypatch.setattr(random, "gauss", _draw_the_mean)
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, preference_store=store)

    snapshot, _buffer = await coord.on_send(_ctx(priority="P2"), _twins(), cheap_model_ids=set())

    # A cold-start head would draw every coordinate around 0.0.
    assert any(mean != 0.0 for mean in means)
    assert snapshot.chosen_model_id == "b"
    assert math.isclose(
        snapshot.preference_multiplier,
        math.exp(
            sum(
                theta * phi
                for theta, phi in zip(
                    (await store.load_head("u")).theta,
                    candidate_features("b", feature_dim=_DIM),
                    strict=True,
                )
            )
        ),
    )


@pytest.mark.asyncio
async def test_the_staged_choice_takes_no_exploration_draw_even_off_p0(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = InMemoryPreferenceStore(feature_dim=_DIM)
    await _pin(store, "u", "b", times=1)

    def _no_draw(_mean: float, _sigma: float) -> float:
        raise AssertionError("Trigger 1 must not draw an exploration sample")

    monkeypatch.setattr(random, "gauss", _no_draw)
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, preference_store=store)

    snapshot = await coord.on_context_change(_ctx(priority="P2"), _twins())

    assert snapshot.chosen_model_id == "b"


@pytest.mark.asyncio
async def test_p0_never_draws_even_on_send(monkeypatch: pytest.MonkeyPatch) -> None:
    store = InMemoryPreferenceStore(feature_dim=_DIM)
    await _pin(store, "u", "b", times=1)

    def _no_draw(_mean: float, _sigma: float) -> float:
        raise AssertionError("P0 must not draw an exploration sample")

    monkeypatch.setattr(random, "gauss", _no_draw)
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, preference_store=store)

    snapshot, _buffer = await coord.on_send(_ctx(priority="P0"), _twins(), cheap_model_ids=set())

    assert snapshot.chosen_model_id == "b"


# --- The option feature vector ----------------------------------------------


def test_candidate_features_are_unit_length_and_stable_across_processes() -> None:
    vector = candidate_features("gateway/model-x", feature_dim=_DIM)
    assert len(vector) == _DIM
    assert math.isclose(sum(v * v for v in vector), 1.0)
    assert vector == candidate_features("gateway/model-x", feature_dim=_DIM)
    # Fixed by SHA-256, not by the per-process salted hash(): these signs must not change.
    scale = _DIM**-0.5
    assert vector[:8] == [-scale, -scale, scale, scale, scale, -scale, scale, -scale]
    assert vector != candidate_features("gateway/model-y", feature_dim=_DIM)


def test_candidate_features_accept_text_that_is_not_valid_unicode() -> None:
    assert len(candidate_features("model-\ud800", feature_dim=_DIM)) == _DIM


# --- A staged model must still be eligible on Send -------------------------


@pytest.mark.asyncio
async def test_shadow_send_drops_a_staged_model_that_is_no_longer_a_candidate() -> None:
    logger = ClassifierLogger()
    coord = DecisionRoutingCoordinator(mode=RoutingMode.SHADOW, classifier_logger=logger)
    staged = await coord.on_context_change(_ctx(), _twins())
    assert staged.chosen_model_id == "a"

    # Quota has since filtered "a" out: shadow mode must not keep serving it.
    only_b = [c for c in _twins() if c.model_id == "b"]
    sent, _buffer = await coord.on_send(_ctx(), only_b, cheap_model_ids={"a", "b"})

    assert sent.chosen_model_id == "b"
    assert sent.reason == "parallel_send_commit"
    assert logger.get_propensity_records()[-1].chosen_id == "b"


# --- Only candidates can be chosen, whatever the scorer answers -------------


@pytest.mark.asyncio
@pytest.mark.parametrize("pins", [0, 5], ids=["neutral-head", "learned-head"])
async def test_a_scorer_option_outside_the_candidates_is_never_chosen(pins: int) -> None:
    # The scorer ranks and chooses a model that policy or quota already removed.
    scorer = _ScriptedScorer((_option("ghost", 5.0), _option("a", 0.3), _option("b", 0.1)), "ghost")
    store = InMemoryPreferenceStore(feature_dim=_DIM)
    await _pin(store, "u", "b", times=pins)
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, scorer=scorer, preference_store=store)

    staged = await coord.on_context_change(_ctx(), _twins())
    sent, _buffer = await coord.on_send(_ctx(), _twins(), cheap_model_ids=set())

    for snapshot in (staged, sent):
        assert snapshot.chosen_model_id in {"a", "b"}
        assert snapshot.propensity == 1.0
    if not pins:
        # Nothing learned: the scorer's best candidate, not its out-of-bounds pick.
        assert (staged.chosen_model_id, sent.chosen_model_id) == ("a", "a")
        assert staged.reason == "r_a"


@pytest.mark.asyncio
async def test_a_scorer_that_names_no_candidate_is_answered_by_the_deterministic_scorer() -> None:
    scorer = _ScriptedScorer((_option("ghost", 5.0),), "ghost")
    coord = DecisionRoutingCoordinator(
        mode=RoutingMode.LIVE, scorer=scorer, preference_store=InMemoryPreferenceStore()
    )

    staged = await coord.on_context_change(_ctx(), _cheap_and_heavy())
    sent, _buffer = await coord.on_send(_ctx(), _cheap_and_heavy(), cheap_model_ids={"cheap"})

    assert (staged.chosen_model_id, sent.chosen_model_id) == ("heavy", "heavy")
    assert (staged.propensity, sent.propensity) == (1.0, 1.0)


# --- The logged propensity is that of the policy that chose -----------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("options", "chosen"),
    [
        ((_option("a", 0.1), _option("ghost", 0.3)), "a"),
        ((_option("a", 0.1), _option("ghost", 0.3)), "ghost"),
        ((_option("b", 0.1), _option("a", 0.3), _option("b", 0.1)), "b"),
    ],
    ids=["drew-eligible", "drew-ineligible", "repeated-option"],
)
async def test_a_scorer_draw_over_options_it_cannot_route_to_is_logged_as_certain(
    options: tuple[ScoredOption, ...], chosen: str
) -> None:
    # The scorer reports its pick with probability 0.6, but over an option set the
    # coordinator narrows: every draw of a dropped or repeated option lands on the
    # same remaining best, so whatever the scorer drew, routing is certain.
    scorer = _ScriptedScorer(options, chosen, propensity=0.6)
    coord = DecisionRoutingCoordinator(
        mode=RoutingMode.LIVE, scorer=scorer, preference_store=InMemoryPreferenceStore()
    )

    staged = await coord.on_context_change(_ctx(), _twins())
    sent, _buffer = await coord.on_send(_ctx(), _twins(), cheap_model_ids=set())

    best = max((o for o in options if o.option_id != "ghost"), key=lambda o: o.log_odds)
    for snapshot in (staged, sent):
        assert (snapshot.chosen_model_id, snapshot.propensity) == (best.option_id, 1.0)


@pytest.mark.asyncio
async def test_an_explored_send_logs_the_probability_of_the_draw_that_chose_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_draws(monkeypatch, 7)
    logger = ClassifierLogger()
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, classifier_logger=logger)

    logged: dict[str, set[float]] = {"a": set(), "b": set()}
    for _ in range(40):
        snapshot, _buffer = await coord.on_send(
            _ctx(priority="P2"), _twins(), cheap_model_ids=set()
        )
        logged[snapshot.chosen_model_id].add(snapshot.propensity)

    # The draws chose each twin at least once, and each choice logged its own probability.
    assert len(logged["a"]) == 1 and len(logged["b"]) == 1
    (p_a,) = logged["a"]
    (p_b,) = logged["b"]
    assert p_a == pytest.approx(_COLD_TWIN_FIRST, abs=1e-9)
    assert p_b == pytest.approx(1.0 - _COLD_TWIN_FIRST, abs=1e-9)
    records = logger.get_propensity_records()
    assert len(records) == 40
    assert all(r.propensity == (p_a if r.chosen_id == "a" else p_b) for r in records)


@pytest.mark.asyncio
async def test_logged_send_propensities_match_how_often_each_model_is_chosen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The propensity is the selection frequency, checked against the real draws."""
    _seed_draws(monkeypatch, 11)
    store = InMemoryPreferenceStore(feature_dim=_DIM)
    await _pin(store, "u", "cheap", times=10)
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, preference_store=store)
    three = [
        RoutingCandidate("cheap", "cheap", "small", "p", quality=0.7),
        RoutingCandidate("mid", "mid", "medium", "p", quality=0.8),
        RoutingCandidate("heavy", "heavy", "large", "p", quality=0.99),
    ]

    sends = 4000
    counts: dict[str, int] = {}
    propensity: dict[str, float] = {}
    for _ in range(sends):
        snapshot, _buffer = await coord.on_send(_ctx(priority="P2"), three, cheap_model_ids=set())
        counts[snapshot.chosen_model_id] = counts.get(snapshot.chosen_model_id, 0) + 1
        propensity.setdefault(snapshot.chosen_model_id, snapshot.propensity)
        assert snapshot.propensity == propensity[snapshot.chosen_model_id]

    assert set(counts) == {"cheap", "mid", "heavy"}
    assert math.isclose(sum(propensity.values()), 1.0, abs_tol=1e-6)
    for model_id, p in propensity.items():
        # Within four standard errors of the frequency the seeded draws produced.
        assert abs(counts[model_id] / sends - p) < 4 * math.sqrt(p * (1 - p) / sends)


@pytest.mark.asyncio
async def test_a_repeated_scorer_option_counts_once_in_the_propensity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_draws(monkeypatch, 7)
    scorer = _ScriptedScorer((_option("a", 0.0), _option("b", 0.0), _option("b", 0.0)), "a")
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, scorer=scorer)

    for _ in range(20):
        snapshot, _buffer = await coord.on_send(
            _ctx(priority="P2"), _twins(), cheap_model_ids=set()
        )
        expected = _COLD_TWIN_FIRST if snapshot.chosen_model_id == "a" else 1 - _COLD_TWIN_FIRST
        assert snapshot.propensity == pytest.approx(expected, abs=1e-9)


@pytest.mark.asyncio
async def test_paths_that_do_not_draw_log_the_probability_of_their_own_choice() -> None:
    # The scorer's own choice ("b") is a draw it reports with probability 0.6.
    store = InMemoryPreferenceStore(feature_dim=_DIM)
    live = DecisionRoutingCoordinator(
        mode=RoutingMode.LIVE, scorer=_FixedScorer(propensity=0.6), preference_store=store
    )

    # Nothing learned: the scorer's choice stands, with the scorer's probability.
    stood = await live.on_context_change(_ctx(priority="P2", session_id="s1"), _twins())
    assert (stood.chosen_model_id, stood.propensity) == ("b", 0.6)
    # A held coordinator is kept every time.
    held = await live.on_context_change(
        _ctx(priority="P2", session_id="s2", coordinator_tier="a"), _twins()
    )
    assert (held.chosen_model_id, held.reason, held.propensity) == (
        "a",
        "cache_sticky_hysteresis",
        1.0,
    )
    # A learned head overrules the scorer by a fixed argmax: no draw, probability 1.
    await _pin(store, "u", "a", times=5)
    learned = await live.on_context_change(_ctx(priority="P2", session_id="s3"), _twins())
    assert (learned.chosen_model_id, learned.reason, learned.propensity) == (
        "a",
        "learned_preference",
        1.0,
    )
    sent, _buffer = await live.on_send(_ctx(session_id="s3"), _twins(), cheap_model_ids=set())
    assert (sent.chosen_model_id, sent.propensity) == ("a", 1.0)

    # Shadow mode keeps the staged model on Send every time, whatever staged it.
    shadow = DecisionRoutingCoordinator(
        mode=RoutingMode.SHADOW, scorer=_FixedScorer(propensity=0.6)
    )
    staged = await shadow.on_context_change(_ctx(), _twins())
    kept, _buffer = await shadow.on_send(_ctx(), _twins(), cheap_model_ids=set())
    assert (staged.chosen_model_id, staged.propensity) == ("b", 0.6)
    assert (kept.chosen_model_id, kept.propensity) == ("b", 1.0)


@pytest.mark.asyncio
async def test_a_pin_raises_the_send_triggers_chance_of_the_pinned_model_off_p0(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Off P0 Send is a draw, so a pin shows as a higher probability, not a sure win."""
    _seed_draws(monkeypatch, 3)

    async def chance_of_b(pins: int) -> float:
        store = InMemoryPreferenceStore(feature_dim=_DIM)
        await _pin(store, "u", "b", times=pins)
        coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, preference_store=store)
        snapshot, _buffer = await coord.on_send(
            _ctx(priority="P2"), _twins(), cheap_model_ids=set()
        )
        return snapshot.propensity if snapshot.chosen_model_id == "b" else 1 - snapshot.propensity

    cold, pinned_once, pinned = await chance_of_b(0), await chance_of_b(1), await chance_of_b(20)

    assert cold == pytest.approx(1.0 - _COLD_TWIN_FIRST, abs=1e-9)
    assert cold < pinned_once < pinned
    assert pinned > 0.5 > cold


# --- A pin steers between models whose codes are alike ----------------------

#: Two realistic gateway ids whose 8-coordinate codes differ in one coordinate
#: (overlap 0.75), and two whose 8-coordinate codes are the same.
_ONE_BIT_APART = ("claude-3-5-haiku", "claude-3-5-sonnet")
_NARROW_COLLISION = ("claude-3-5-haiku", "gemini-1.5-pro")


def _gateway(*model_ids: str) -> list[RoutingCandidate]:
    """Gateway candidates: no tier or quality reported, so the scorer rates them alike."""
    return [RoutingCandidate(m, m, "medium", "gateway") for m in model_ids]


@pytest.mark.asyncio
async def test_a_pinned_model_keeps_the_tie_once_its_neighbour_reaches_the_same_cap() -> None:
    # At 8 coordinates the neighbour's utility is 0.75 of the pinned model's. From
    # about the 25th pin both pass ln 2 / 0.75 and both multipliers sit at the 2.0
    # cap; the tie must still go to the model the head rates higher, not the one
    # listed first.
    narrow = 8
    neighbour, pinned = _ONE_BIT_APART
    phi_n, phi_p = (candidate_features(m, feature_dim=narrow) for m in _ONE_BIT_APART)
    assert math.isclose(sum(a * b for a, b in zip(phi_n, phi_p, strict=True)), 0.75)
    store = InMemoryPreferenceStore(feature_dim=narrow)
    coord = DecisionRoutingCoordinator(
        mode=RoutingMode.LIVE,
        head=LinearThompsonSamplingHead(feature_dim=narrow),
        preference_store=store,
    )
    catalog = _gateway(neighbour, pinned)

    capped_together = 0
    for pins in range(1, 61):
        await _pin(store, "u", pinned, times=1, dim=narrow)
        staged = await coord.on_context_change(_ctx(priority="P2"), catalog)
        sent, _buffer = await coord.on_send(_ctx(priority="P0"), catalog, cheap_model_ids=set())
        assert (staged.chosen_model_id, sent.chosen_model_id) == (pinned, pinned), pins
        assert staged.reason == "learned_preference"
        head = await store.load_head("u")
        utilities = [
            sum(t * f for t, f in zip(head.theta, phi, strict=True)) for phi in (phi_n, phi_p)
        ]
        capped_together += min(utilities) > math.log(MULTIPLIER_MAX)
    # The run did reach the state where both multipliers are capped.
    assert capped_together > 0


@pytest.mark.asyncio
async def test_a_pin_tells_apart_ids_whose_narrow_codes_coincide() -> None:
    # At 8 coordinates these two ids share a code, so no head that narrow could
    # ever prefer one of them; the default width tells them apart.
    first, pinned = _NARROW_COLLISION
    assert candidate_features(first, feature_dim=8) == candidate_features(pinned, feature_dim=8)
    store = InMemoryPreferenceStore()
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, preference_store=store)
    catalog = _gateway(first, pinned)
    assert (await coord.on_context_change(_ctx(), catalog)).chosen_model_id == first

    for pins in range(1, 61):
        await _pin(store, "u", pinned, times=1)
        staged = await coord.on_context_change(_ctx(), catalog)
        assert staged.chosen_model_id == pinned, pins


@pytest.mark.asyncio
async def test_explored_sends_log_the_tie_rule_they_rank_by(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Capped ties are common here, so the ranking and the propensity must break them alike."""
    _seed_draws(monkeypatch, 5)
    narrow = 8
    store = InMemoryPreferenceStore(feature_dim=narrow)
    await _pin(store, "u", _ONE_BIT_APART[1], times=60, dim=narrow)
    coord = DecisionRoutingCoordinator(
        mode=RoutingMode.LIVE,
        head=LinearThompsonSamplingHead(feature_dim=narrow),
        preference_store=store,
    )
    catalog = _gateway(*_ONE_BIT_APART)

    sends = 4000
    counts: dict[str, int] = {}
    propensity: dict[str, float] = {}
    for _ in range(sends):
        snapshot, _buffer = await coord.on_send(_ctx(priority="P2"), catalog, cheap_model_ids=set())
        counts[snapshot.chosen_model_id] = counts.get(snapshot.chosen_model_id, 0) + 1
        propensity.setdefault(snapshot.chosen_model_id, snapshot.propensity)

    assert set(counts) == set(_ONE_BIT_APART)
    assert math.isclose(sum(propensity.values()), 1.0, abs_tol=1e-6)
    for model_id, p in propensity.items():
        assert abs(counts[model_id] / sends - p) < 4 * math.sqrt(p * (1 - p) / sends)


# --- The logged reason is the chosen option's -------------------------------


@pytest.mark.asyncio
async def test_the_staged_reason_is_the_one_the_scorer_gave_for_the_chosen_option() -> None:
    logger = ClassifierLogger()
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, classifier_logger=logger)

    snapshot = await coord.on_context_change(_ctx(), _cheap_and_heavy())

    # "cheap" is listed first but "heavy" is chosen: the reason is heavy's tier.
    assert (snapshot.chosen_model_id, snapshot.reason) == ("heavy", "tier_large")
    record = logger.get_propensity_records()[-1]
    assert (record.chosen_id, record.reasons) == ("heavy", ("tier_large",))
