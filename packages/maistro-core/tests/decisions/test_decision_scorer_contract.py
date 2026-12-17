"""AC tests for DecisionScorer implementations."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from maistro.decisions.scorer import (
    DEFAULT_TIMEOUT_MS,
    ONNX_TIMEOUT_REASON,
    SIDECAR_ERROR_REASON,
    SIDECAR_TIMEOUT_REASON,
    DeterministicFallbackScorer,
    OnnxCpuDecisionScorer,
    SidecarDecisionScorer,
    build_scored_decision,
)
from maistro.decisions.types import DecisionContext, RoutingCandidate

pytestmark = [pytest.mark.contract("behavioral")]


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


@pytest.mark.ac("SPEC-121626-6522/AC-1")
@pytest.mark.asyncio
async def test_deterministic_scorer_accepts_dynamic_catalog() -> None:
    scorer = DeterministicFallbackScorer()
    extra = RoutingCandidate(
        model_id="brand-new-gateway-id",
        litellm_id="brand-new-gateway-id",
        tier="medium",
        provider="other",
    )
    catalog = [*_candidates(), extra]
    decision = await scorer.score(_ctx(), catalog)
    # One option per candidate, in catalogue order, and the choice is one of them.
    assert [o.option_id for o in decision.options] == [c.model_id for c in catalog]
    assert decision.chosen_id in {c.model_id for c in catalog}
    assert 0.0 < decision.propensity <= 1.0


@pytest.mark.ac("SPEC-121626-6522/AC-1")
@pytest.mark.asyncio
async def test_deterministic_scorer_scores_ids_and_tiers_it_has_never_seen() -> None:
    """A catalogue of nothing but unknown ids and an unknown tier still scores."""
    catalog = [
        RoutingCandidate("vendor-x/model-2031", "vendor-x/model-2031", "experimental", "vendor-x"),
        RoutingCandidate("vendor-y/other", "vendor-y/other", "frontier", "vendor-y", quality=0.9),
    ]
    decision = await DeterministicFallbackScorer().score(_ctx(), catalog)
    assert [o.option_id for o in decision.options] == [c.model_id for c in catalog]
    assert decision.chosen_id == "vendor-y/other"
    assert decision.fallback_reason is None
    # A catalogue of one is chosen with certainty.
    only = await DeterministicFallbackScorer().score(_ctx(), catalog[:1])
    assert only.chosen_id == "vendor-x/model-2031"
    assert only.propensity == pytest.approx(1.0)


@pytest.mark.ac("SPEC-121626-6522/AC-3")
@pytest.mark.asyncio
async def test_sidecar_past_its_budget_falls_back_without_blocking_the_loop() -> None:
    release = threading.Event()
    caller_threads: list[int] = []

    def slow_post(_url: str, _payload: dict[str, Any]) -> dict[str, Any]:
        caller_threads.append(threading.get_ident())
        release.wait(5.0)
        return {"options": [], "chosen_id": "never-used"}

    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.005)
            ticks += 1

    scorer = SidecarDecisionScorer(post_json=slow_post, endpoint="http://127.0.0.1:9/decide")
    tick_task = asyncio.create_task(ticker())
    try:
        started = asyncio.get_running_loop().time()
        decision = await scorer.score(_ctx(), _candidates())
        elapsed_ms = (asyncio.get_running_loop().time() - started) * 1000.0
    finally:
        release.set()
        tick_task.cancel()

    # The default budget is the 100 ms the criterion names.
    assert DEFAULT_TIMEOUT_MS == 100.0
    assert elapsed_ms >= DEFAULT_TIMEOUT_MS
    assert elapsed_ms < 2000.0
    # The blocking call ran on a worker thread, and the loop kept turning.
    assert caller_threads and caller_threads[0] != threading.get_ident()
    assert ticks >= 5
    # The deterministic scorer answered, and the decision says why.
    expected = build_scored_decision(_ctx(), _candidates())
    assert decision.chosen_id == expected.chosen_id
    assert decision.options == expected.options
    assert decision.fallback_reason == SIDECAR_TIMEOUT_REASON


@pytest.mark.ac("SPEC-121626-6522/AC-3")
@pytest.mark.asyncio
async def test_sidecar_error_falls_back_with_the_error_named() -> None:
    def refused(_url: str, _payload: dict[str, Any]) -> dict[str, Any]:
        raise ConnectionRefusedError("sidecar unavailable")

    scorer = SidecarDecisionScorer(
        post_json=refused, endpoint="http://127.0.0.1:9/decide", timeout_ms=50.0
    )
    decision = await scorer.score(_ctx(), _candidates())
    assert decision.chosen_id == build_scored_decision(_ctx(), _candidates()).chosen_id
    assert decision.fallback_reason == f"{SIDECAR_ERROR_REASON}:ConnectionRefusedError"


@pytest.mark.asyncio
async def test_sidecar_answer_is_used_when_it_arrives_in_time() -> None:
    def answer(_url: str, payload: dict[str, Any]) -> dict[str, Any]:
        assert [c["model_id"] for c in payload["candidates"]] == ["cheap", "heavy"]
        return {
            "family": "coordinator_tier",
            "chosen_id": "heavy",
            "propensity": 0.75,
            "options": [
                {"model_id": "heavy", "log_odds": 1.5, "confidence": 0.9, "reasons": ["sidecar"]},
                {"model_id": "cheap", "log_odds": 0.25},
            ],
        }

    scorer = SidecarDecisionScorer(post_json=answer, endpoint="http://127.0.0.1:9/decide")
    decision = await scorer.score(_ctx(), _candidates())
    assert decision.chosen_id == "heavy"
    assert decision.propensity == 0.75
    assert decision.fallback_reason is None
    assert decision.options[0].reasons == ("sidecar",)
    assert decision.options[1].confidence == 0.5


@pytest.mark.asyncio
async def test_onnx_cpu_scorer_uses_injected_session() -> None:
    scorer = OnnxCpuDecisionScorer(session_runner=lambda _f: [2.0, 0.1], feature_dim=8)
    decision = await scorer.score(_ctx(), _candidates())
    assert decision.chosen_id == "cheap"
    assert decision.fallback_reason is None


@pytest.mark.ac("SPEC-121626-6522/AC-3")
@pytest.mark.asyncio
async def test_onnx_session_runs_off_the_loop_and_times_out_to_fallback() -> None:
    release = threading.Event()
    runner_threads: list[int] = []

    def fast(_features: list[float]) -> list[float]:
        runner_threads.append(threading.get_ident())
        return [0.1, 2.0]

    def stuck(_features: list[float]) -> list[float]:
        release.wait(5.0)
        return [9.0, 0.0]

    decision = await OnnxCpuDecisionScorer(session_runner=fast).score(_ctx(), _candidates())
    assert decision.chosen_id == "heavy"
    assert runner_threads and runner_threads[0] != threading.get_ident()

    try:
        timed_out = await OnnxCpuDecisionScorer(session_runner=stuck, timeout_ms=20.0).score(
            _ctx(), _candidates()
        )
    finally:
        release.set()
    assert timed_out.fallback_reason == ONNX_TIMEOUT_REASON
    assert timed_out.chosen_id == build_scored_decision(_ctx(), _candidates()).chosen_id


def test_build_scored_decision_requires_candidates() -> None:
    with pytest.raises(ValueError):
        build_scored_decision(_ctx(), [])


@pytest.mark.asyncio
async def test_short_prompt_can_escalate_via_scorer_features() -> None:
    ctx = _ctx(word_count=8, tool_hash="high-precision-pack")
    decision = await DeterministicFallbackScorer().score(ctx, _candidates())
    reasons = {r for opt in decision.options for r in opt.reasons}
    assert "high_precision_tool_pack" in reasons
    assert "short_prompt_semantic_escalation" in reasons
    assert decision.chosen_id == "heavy"
