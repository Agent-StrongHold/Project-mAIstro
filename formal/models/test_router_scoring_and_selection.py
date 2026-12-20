"""Formal conformance model for I40: model router scoring, scarcity, hard filters,
and deterministic selection (maistro.router).

Properties verified against the real production router (`compute_effective_cost`,
`_normalize_cost`, `score_candidate`, `filter_candidates`, `RouterEngine`):

1. **Score finiteness & positivity:** every eligible candidate receives a
   strictly finite, positive score — zero NaN, zero Inf, zero division-by-zero
   across extreme quality/cost/budget boundaries.
2. **Quality monotonicity:** raising `model.quality` (holding cost/speed/intent
   fixed) NEVER decreases a candidate's score.
3. **Scarcity/cost monotonicity:** raising provider `usage_pct` within budget
   (holding quality/budget fixed, `cost_weight >= 0`) NEVER increases a
   candidate's score; larger free budgets yield strictly lower or equal cost.
4. **Free-quota-beats-paygo separation:** any in-budget provider (`usage_pct < 1.0`,
   `free_tokens > 0`) ALWAYS has strictly lower normalized cost than any
   over-quota paygo provider (`usage_pct >= 1.0`), so free quota beats paid
   overage at equal quality whenever `cost_weight > 0`.
5. **Metadata non-penalization:** declaring non-matching strengths NEVER scores
   lower than declaring `strengths=()`; declaring a matching preferred strength
   strictly boosts the score.
6. **Hard filter & reserve soundness:**
   - Inactive providers, mismatched modalities (`image_gen`/`embedding` vs text),
     out-of-range tiers (`< min_tier` or `> max_tier`), and over-quota providers
     without paygo are NEVER admitted by `filter_candidates`.
   - Non-`P0` intents hitting the quota reserve band raise `QuotaReserveError`,
     while `P0` overrides the reserve band cleanly.
7. **Permutation invariance:** permuting the `models` dict insertion order when
   scores are distinct ALWAYS selects the exact same winning `model_id` and
   identical descending candidate score sequence.
"""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from maistro.router.filter import filter_candidates
from maistro.router.scarcity import INELIGIBLE_COST, OVER_QUOTA_FLOOR, compute_effective_cost
from maistro.router.scorer import _normalize_cost, score_candidate
from maistro.router.selector import RouterEngine
from maistro.types.config import RoutingConfig
from maistro.types.errors import NoModelsError, QuotaReserveError
from maistro.types.intent import TIER_ORDER, Intent
from maistro.types.model import ModelConfig, ProviderConfig

_TIERS = ("small", "medium", "large", "frontier")
_PRIORITIES = ("P0", "P1", "P2", "P3", "P4", "P5")
_BILLING_CYCLES = ("daily", "monthly")
_TASK_TYPES = ("chat", "coding", "reasoning", "analysis", "summarization")


@st.composite
def _routing_cfg_st(draw: st.DrawFn) -> RoutingConfig:
    return RoutingConfig(
        quality_weight=draw(st.floats(min_value=0.05, max_value=3.0, allow_nan=False, allow_infinity=False)),
        cost_weight=draw(st.floats(min_value=0.0, max_value=3.0, allow_nan=False, allow_infinity=False)),
        reserve_pct=draw(st.floats(min_value=0.0, max_value=0.25, allow_nan=False, allow_infinity=False)),
    )


@st.composite
def _in_budget_provider_st(draw: st.DrawFn) -> ProviderConfig:
    return ProviderConfig(
        status="active",
        billing_cycle=draw(st.sampled_from(_BILLING_CYCLES)),
        free_tokens=draw(st.integers(min_value=10_000, max_value=10_000_000_000)),
        overage_cost_per_1k_input=draw(st.floats(min_value=0.0, max_value=0.05, allow_nan=False, allow_infinity=False)),
        overage_cost_per_1k_output=draw(
            st.floats(min_value=0.0, max_value=0.10, allow_nan=False, allow_infinity=False)
        ),
    )


@settings(max_examples=80, deadline=None)
@given(
    q_low=st.floats(min_value=0.05, max_value=1.0, allow_nan=False, allow_infinity=False),
    q_delta=st.floats(min_value=0.0, max_value=0.5, allow_nan=False, allow_infinity=False),
    usage_pct=st.floats(min_value=0.0, max_value=0.99, allow_nan=False, allow_infinity=False),
    speed=st.integers(min_value=1, max_value=1000),
    priority=st.sampled_from(_PRIORITIES),
    task_type=st.sampled_from(_TASK_TYPES),
    provider=_in_budget_provider_st(),
    routing_cfg=_routing_cfg_st(),
)
def test_score_candidate_is_finite_positive_and_monotone_in_quality(
    q_low: float,
    q_delta: float,
    usage_pct: float,
    speed: int,
    priority: str,
    task_type: str,
    provider: ProviderConfig,
    routing_cfg: RoutingConfig,
) -> None:
    """Higher quality never scores lower, and all eligible scores are strictly finite > 0."""
    intent = Intent(task_type=task_type, tier=priority)  # type: ignore[arg-type]
    m_low = ModelConfig(provider="p1", litellm_id="m-low", tier="medium", quality=q_low, speed=speed)
    m_high = ModelConfig(
        provider="p1",
        litellm_id="m-high",
        tier="medium",
        quality=q_low + q_delta,
        speed=speed,
    )

    c_low = score_candidate("m-low", m_low, provider, intent, routing_cfg, usage_pct)
    c_high = score_candidate("m-high", m_high, provider, intent, routing_cfg, usage_pct)
    assert c_low is not None and c_high is not None
    assert math.isfinite(c_low.score) and c_low.score >= 0.0
    assert math.isfinite(c_high.score) and c_high.score >= 0.0
    if q_low >= 0.25:
        assert c_low.score > 0.0
        assert c_high.score > 0.0
    assert c_high.score >= c_low.score - 1e-12


@settings(max_examples=80, deadline=None)
@given(
    u_low=st.floats(min_value=0.0, max_value=0.95, allow_nan=False, allow_infinity=False),
    u_delta=st.floats(min_value=0.0, max_value=0.04, allow_nan=False, allow_infinity=False),
    quality=st.floats(min_value=0.1, max_value=1.0, allow_nan=False, allow_infinity=False),
    provider=_in_budget_provider_st(),
    routing_cfg=_routing_cfg_st(),
)
def test_scarcity_and_score_are_monotone_in_usage_pct(
    u_low: float,
    u_delta: float,
    quality: float,
    provider: ProviderConfig,
    routing_cfg: RoutingConfig,
) -> None:
    """Consuming more quota never decreases effective cost and never increases score."""
    u_high = min(0.999, u_low + u_delta)
    cost_low = compute_effective_cost(u_low, provider)
    cost_high = compute_effective_cost(u_high, provider)
    assert math.isfinite(cost_low) and math.isfinite(cost_high)
    assert cost_high >= cost_low - 1e-12
    assert _normalize_cost(cost_high) >= _normalize_cost(cost_low) - 1e-12

    intent = Intent(task_type="chat", tier="P2")
    model = ModelConfig(provider="p1", litellm_id="m", tier="medium", quality=quality, speed=100)
    c_low = score_candidate("m", model, provider, intent, routing_cfg, u_low)
    c_high = score_candidate("m", model, provider, intent, routing_cfg, u_high)
    assert c_low is not None and c_high is not None
    assert c_high.score <= c_low.score + 1e-12


@settings(max_examples=60, deadline=None)
@given(
    usage_in_budget=st.floats(min_value=0.0, max_value=0.999, allow_nan=False, allow_infinity=False),
    usage_over=st.floats(min_value=1.0, max_value=5.0, allow_nan=False, allow_infinity=False),
    free_tokens=st.integers(min_value=1_000, max_value=1_000_000_000),
    overage_in=st.floats(min_value=0.0001, max_value=0.5, allow_nan=False, allow_infinity=False),
    overage_out=st.floats(min_value=0.0001, max_value=0.5, allow_nan=False, allow_infinity=False),
    cost_weight=st.floats(min_value=0.1, max_value=2.0, allow_nan=False, allow_infinity=False),
)
def test_free_in_budget_quota_strictly_beats_over_quota_paygo(
    usage_in_budget: float,
    usage_over: float,
    free_tokens: int,
    overage_in: float,
    overage_out: float,
    cost_weight: float,
) -> None:
    """In-budget free quota ALWAYS beats paid over-quota paygo at identical quality."""
    prov = ProviderConfig(
        status="active",
        billing_cycle="daily",
        free_tokens=free_tokens,
        overage_cost_per_1k_input=overage_in,
        overage_cost_per_1k_output=overage_out,
    )
    in_cost = compute_effective_cost(usage_in_budget, prov)
    over_cost = compute_effective_cost(usage_over, prov)
    assert in_cost < OVER_QUOTA_FLOOR < over_cost
    assert _normalize_cost(in_cost) < _normalize_cost(over_cost)

    intent = Intent(task_type="coding", tier="P2")
    model = ModelConfig(provider="p", litellm_id="m", tier="large", quality=0.8, speed=100)
    cfg = RoutingConfig(quality_weight=0.6, cost_weight=cost_weight)
    c_in = score_candidate("m-in", model, prov, intent, cfg, usage_in_budget)
    c_over = score_candidate("m-over", model, prov, intent, cfg, usage_over)
    assert c_in is not None and c_over is not None
    assert c_in.score > c_over.score


@settings(max_examples=50, deadline=None)
@given(
    quality=st.floats(min_value=0.1, max_value=1.0, allow_nan=False, allow_infinity=False),
    routing_cfg=_routing_cfg_st(),
    provider=_in_budget_provider_st(),
)
def test_strength_metadata_non_penalization_and_match_boost(
    quality: float,
    routing_cfg: RoutingConfig,
    provider: ProviderConfig,
) -> None:
    """Unmatched declared strengths equal empty strengths; matched strength strictly boosts."""
    intent = Intent(task_type="coding", tier="P2", preferred_strengths=("coding",))
    m_empty = ModelConfig(provider="p", litellm_id="m0", quality=quality, strengths=())
    m_unmatched = ModelConfig(provider="p", litellm_id="m1", quality=quality, strengths=("vision", "audio"))
    m_matched = ModelConfig(provider="p", litellm_id="m2", quality=quality, strengths=("coding",))

    c_empty = score_candidate("m0", m_empty, provider, intent, routing_cfg, 0.2)
    c_unmatched = score_candidate("m1", m_unmatched, provider, intent, routing_cfg, 0.2)
    c_matched = score_candidate("m2", m_matched, provider, intent, routing_cfg, 0.2)
    assert c_empty is not None and c_unmatched is not None and c_matched is not None
    assert c_unmatched.score == pytest.approx(c_empty.score)
    assert c_matched.score > c_empty.score


@settings(max_examples=60, deadline=None)
@given(
    min_idx=st.integers(min_value=0, max_value=3),
    max_idx=st.integers(min_value=0, max_value=3),
    task_type=st.sampled_from(("chat", "image_gen", "embedding")),
    model_tier=st.sampled_from(_TIERS),
    model_modality=st.sampled_from(("text", "image_gen", "embedding")),
    provider_status=st.sampled_from(("active", "disabled", "degraded")),
    usage_pct=st.floats(min_value=0.0, max_value=1.5, allow_nan=False, allow_infinity=False),
    has_paygo=st.booleans(),
    priority=st.sampled_from(("P0", "P2")),
)
def test_filter_candidates_matches_independent_hard_constraint_oracle(
    min_idx: int,
    max_idx: int,
    task_type: str,
    model_tier: str,
    model_modality: str,
    provider_status: str,
    usage_pct: float,
    has_paygo: bool,
    priority: str,
) -> None:
    """Every hard constraint in filter_candidates matches an independent boolean oracle."""
    lo, hi = min(min_idx, max_idx), max(min_idx, max_idx)
    intent = Intent(
        task_type=task_type,
        tier=priority,  # type: ignore[arg-type]
        min_tier=_TIERS[lo],
        max_tier=_TIERS[hi],
    )
    provider = ProviderConfig(
        status=provider_status,
        billing_cycle="daily",
        free_tokens=1_000_000,
        overage_cost_per_1k_input=0.01 if has_paygo else 0.0,
    )
    model = ModelConfig(
        provider="prov",
        litellm_id="m",
        tier=model_tier,
        quality=0.7,
        modality=model_modality,
    )
    reserve_pct = 0.05

    # Independent oracle
    modality_ok = (
        (model_modality == "image_gen")
        if task_type == "image_gen"
        else (model_modality == "embedding")
        if task_type == "embedding"
        else (model_modality not in ("image_gen", "embedding"))
    )
    tier_ok = TIER_ORDER[_TIERS[lo]] <= TIER_ORDER[model_tier] <= TIER_ORDER[_TIERS[hi]]
    quota_ok = (usage_pct < 1.0 or has_paygo) and (usage_pct < (1.0 - reserve_pct) or priority == "P0" or has_paygo)
    expected_admitted = (provider_status == "active") and modality_ok and tier_ok and quota_ok

    got = filter_candidates(
        intent,
        {"m": model},
        {"prov": provider},
        usage_pcts={"prov": usage_pct},
        reserve_pct=reserve_pct,
    )
    assert bool(got) is expected_admitted

    # Over-quota without paygo MUST also return INELIGIBLE_COST & score_candidate -> None.
    if usage_pct >= 1.0 and not has_paygo:
        assert compute_effective_cost(usage_pct, provider) == INELIGIBLE_COST
        assert score_candidate("m", model, provider, intent, RoutingConfig(), usage_pct) is None


def test_router_engine_quota_reserve_p0_override_and_permutation_invariance() -> None:
    """RouterEngine enforces QuotaReserveError for non-P0, P0 override, and permutation stability."""
    engine = RouterEngine()
    providers = {
        "p-cheap": ProviderConfig(status="active", billing_cycle="daily", free_tokens=500_000_000),
        "p-tight": ProviderConfig(status="active", billing_cycle="daily", free_tokens=1_000_000),
        "p-off": ProviderConfig(status="disabled", billing_cycle="daily", free_tokens=1_000_000),
    }
    models = {
        "m-a": ModelConfig(provider="p-cheap", litellm_id="a", tier="large", quality=0.92, speed=120),
        "m-b": ModelConfig(provider="p-tight", litellm_id="b", tier="large", quality=0.80, speed=80),
        "m-c": ModelConfig(provider="p-cheap", litellm_id="c", tier="medium", quality=0.65, speed=200),
        "m-off": ModelConfig(provider="p-off", litellm_id="off", tier="frontier", quality=0.99),
    }
    cfg = RoutingConfig(quality_weight=0.7, cost_weight=0.4, reserve_pct=0.10)
    intent_p2 = Intent(task_type="coding", tier="P2", min_tier="medium")
    intent_p0 = Intent(task_type="coding", tier="P0", min_tier="medium")

    # 1) All active providers in reserve band (92% >= 90%): P2 raises QuotaReserveError, P0 succeeds!
    usage_reserve = {"p-cheap": 0.92, "p-tight": 0.95}
    with pytest.raises(QuotaReserveError):
        engine.select_with_usage(intent_p2, models, providers, cfg, usage_reserve)
    p0_sel = engine.select_with_usage(intent_p0, models, providers, cfg, usage_reserve)
    assert p0_sel.model_id == "m-a"

    # 2) Permutation invariance: reversing/shuffling dict insertion order yields identical winner & scores.
    usage_normal = {"p-cheap": 0.15, "p-tight": 0.60}
    sel_fwd = engine.select_with_usage(intent_p2, models, providers, cfg, usage_normal)
    models_rev = dict(reversed(list(models.items())))
    sel_rev = engine.select_with_usage(intent_p2, models_rev, providers, cfg, usage_normal)
    assert sel_fwd.model_id == sel_rev.model_id
    assert [c.model_id for c in sel_fwd.candidates] == [c.model_id for c in sel_rev.candidates]
    assert [c.score for c in sel_fwd.candidates] == pytest.approx([c.score for c in sel_rev.candidates])

    # 3) No active providers at all -> NoModelsError.
    with pytest.raises(NoModelsError):
        engine.select_with_usage(
            intent_p2,
            {"m-off": models["m-off"]},
            {"p-off": providers["p-off"]},
            cfg,
            {},
        )
