"""AC tests for DecisionScorer implementations."""

from __future__ import annotations

from typing import Any

import pytest

from maistro.decisions.scorer import (
    DeterministicFallbackScorer,
    OnnxCpuDecisionScorer,
    SidecarDecisionScorer,
    build_scored_decision,
)
from maistro.decisions.types import DecisionContext, RoutingCandidate


def _ctx(*, word_count: int = 20, tool_hash: str = "") -> DecisionContext:
    return DecisionContext(
        user_id="u1",
        workspace_id="w1",
        session_id="s1",
        mounted_tool_hash=tool_hash,
        widget_fingerprint="wf",
        word_count=word_count,
        complexity_label="moderate",
        priority="P2",
    )


def _candidates() -> list[RoutingCandidate]:
    return [
        RoutingCandidate(
            model_id="cheap", litellm_id="cheap", tier="small", provider="p", quality=0.8
        ),
        RoutingCandidate(
            model_id="heavy", litellm_id="heavy", tier="large", provider="p", quality=0.95
        ),
    ]


@pytest.mark.asyncio
async def test_deterministic_scorer_accepts_dynamic_catalog() -> None:
    scorer = DeterministicFallbackScorer()
    extra = RoutingCandidate(
        model_id="brand-new-gateway-id",
        litellm_id="brand-new-gateway-id",
        tier="medium",
        provider="other",
    )
    decision = await scorer.score(_ctx(), [*_candidates(), extra])
    assert decision.chosen_id in {c.model_id for c in [*_candidates(), extra]}
    assert 0.0 < decision.propensity <= 1.0


@pytest.mark.asyncio
async def test_sidecar_times_out_to_deterministic_fallback() -> None:
    def slow_post(_url: str, _payload: dict[str, Any]) -> dict[str, Any]:
        raise TimeoutError("sidecar unavailable")

    scorer = SidecarDecisionScorer(
        post_json=slow_post, endpoint="http://127.0.0.1:9/decide", timeout_ms=1.0
    )
    decision = await scorer.score(_ctx(), _candidates())
    assert decision.chosen_id
    assert decision.propensity > 0


@pytest.mark.asyncio
async def test_onnx_cpu_scorer_uses_injected_session() -> None:
    scorer = OnnxCpuDecisionScorer(session_runner=lambda _f: [2.0, 0.1], feature_dim=8)
    decision = await scorer.score(_ctx(), _candidates())
    assert decision.chosen_id == "cheap"


def test_build_scored_decision_requires_candidates() -> None:
    with pytest.raises(ValueError):
        build_scored_decision(_ctx(), [])


@pytest.mark.asyncio
async def test_short_prompt_can_escalate_via_scorer_features() -> None:
    ctx = _ctx(word_count=8, tool_hash="high-precision-pack")
    decision = await DeterministicFallbackScorer().score(ctx, _candidates())
    reasons = {r for opt in decision.options for r in opt.reasons}
    assert "high_precision_tool_pack" in reasons or decision.chosen_id == "heavy"
