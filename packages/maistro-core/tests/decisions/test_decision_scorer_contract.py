"""AC tests for DecisionScorer implementations."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

import maistro.decisions.scorer as scorer_module
from maistro.decisions.scorer import (
    DEFAULT_TIMEOUT_MS,
    ONNX_TIMEOUT_REASON,
    SIDECAR_ERROR_REASON,
    SIDECAR_INVALID_PAYLOAD_REASON,
    SIDECAR_TIMEOUT_REASON,
    DeterministicFallbackScorer,
    OnnxCpuDecisionScorer,
    SidecarDecisionScorer,
    build_scored_decision,
    onnx_context_features,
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


# --- recorded propensity (SPEC-121626-6522 AC-4 replay seam) -------------------------


@pytest.mark.asyncio
async def test_deterministic_scorer_records_the_propensity_of_its_argmax_policy() -> None:
    """Selection is argmax and never sampled, so the chosen option's propensity is 1.0.

    A softmax over this input's log-odds is about 0.668, but nothing draws from
    it: the same input picks the same option every time. Logging 0.668 would
    bias every inverse-propensity estimate built on the records.
    """
    scorer = DeterministicFallbackScorer()
    decisions = [await scorer.score(_ctx(), _candidates()) for _ in range(8)]
    assert {d.chosen_id for d in decisions} == {"heavy"}
    assert {d.propensity for d in decisions} == {1.0}

    medium = RoutingCandidate(model_id="mid", litellm_id="mid", tier="medium", provider="p")
    three_way = await scorer.score(_ctx(), [*_candidates(), medium])
    assert three_way.propensity == 1.0


@pytest.mark.asyncio
async def test_onnx_scorer_records_the_propensity_of_its_argmax_policy() -> None:
    scorer = OnnxCpuDecisionScorer(session_runner=lambda _f: [0.0, 1.0])
    decisions = [await scorer.score(_ctx(), _candidates()) for _ in range(4)]
    assert {d.chosen_id for d in decisions} == {"heavy"}
    assert {d.propensity for d in decisions} == {1.0}

    # A tie goes to the earliest candidate, every time, with certainty.
    tied = OnnxCpuDecisionScorer(session_runner=lambda _f: [1.0, 1.0])
    ties = [await tied.score(_ctx(), _candidates()) for _ in range(4)]
    assert {d.chosen_id for d in ties} == {"cheap"}
    assert {d.propensity for d in ties} == {1.0}


# --- a sidecar answer that is JSON but not a scoring payload -------------------------


def _answering(body: Any) -> Any:
    def post(_url: str, _payload: dict[str, Any]) -> Any:
        return body

    return post


def _option(**fields: Any) -> dict[str, Any]:
    return {"model_id": "heavy", "log_odds": 1.0, **fields}


#: (body the sidecar returns, the failure kind the fallback reason must name)
_MALFORMED_SIDECAR_BODIES: dict[str, tuple[Any, str]] = {
    "score_missing": ({"options": [{"model_id": "heavy"}]}, "score"),
    "score_not_numeric": ({"options": [_option(log_odds="n/a")]}, "score"),
    "score_null": ({"options": [_option(log_odds=None)]}, "score"),
    "score_nan": ({"options": [_option(log_odds=float("nan"))]}, "score"),
    "score_infinite": ({"options": [_option(log_odds=float("inf"))]}, "score"),
    "score_overflows_float": ({"options": [_option(log_odds=10**400)]}, "score"),
    "confidence_not_numeric": ({"options": [_option(confidence="high")]}, "score"),
    "family_unknown": ({"family": "nope", "options": [_option()]}, "family"),
    "family_unhashable": ({"family": ["x"], "options": [_option()]}, "family"),
    "options_empty": ({"options": []}, "options_empty"),
    "options_absent": ({"chosen_id": "heavy"}, "options_shape"),
    "options_a_number": ({"options": 5}, "options_shape"),
    "options_an_object": ({"options": {"model_id": "heavy"}}, "options_shape"),
    "option_a_number": ({"options": [3]}, "option_shape"),
    "option_a_string": ({"options": ["heavy"]}, "option_shape"),
    "option_reasons_a_number": ({"options": [_option(reasons=5)]}, "option_shape"),
    "option_id_missing": ({"options": [{"log_odds": 1.0}]}, "option_id"),
    "option_id_empty": ({"options": [_option(model_id="")]}, "option_id"),
    "option_id_not_a_string": ({"options": [_option(model_id=7)]}, "option_id"),
    "chosen_not_among_options": ({"chosen_id": "ghost", "options": [_option()]}, "chosen_id"),
    "chosen_unhashable": ({"chosen_id": ["heavy"], "options": [_option()]}, "chosen_id"),
    "chosen_null": ({"chosen_id": None, "options": [_option()]}, "chosen_id"),
    "propensity_zero": ({"propensity": 0.0, "options": [_option()]}, "propensity"),
    "propensity_above_one": ({"propensity": 1.5, "options": [_option()]}, "propensity"),
    "propensity_nan": ({"propensity": float("nan"), "options": [_option()]}, "propensity"),
    "propensity_not_numeric": ({"propensity": "most", "options": [_option()]}, "propensity"),
    "body_a_list": ([{"options": []}], "body_shape"),
    "body_null": (None, "body_shape"),
    "body_a_string": ("ok", "body_shape"),
}


@pytest.mark.ac("SPEC-121626-6522/AC-3")
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "kind"),
    list(_MALFORMED_SIDECAR_BODIES.values()),
    ids=list(_MALFORMED_SIDECAR_BODIES),
)
async def test_sidecar_payload_that_is_not_a_scoring_answer_falls_back(
    body: Any, kind: str
) -> None:
    scorer = SidecarDecisionScorer(post_json=_answering(body), endpoint="http://127.0.0.1:9/decide")
    decision = await scorer.score(_ctx(), _candidates())
    expected = build_scored_decision(_ctx(), _candidates())
    # The deterministic scorer answered, and the decision names the class of failure.
    assert decision.chosen_id == expected.chosen_id
    assert decision.options == expected.options
    assert decision.fallback_reason == f"{SIDECAR_INVALID_PAYLOAD_REASON}:{kind}"
    assert decision.fallback_reason.startswith(f"{SIDECAR_ERROR_REASON}:")


@pytest.mark.ac("SPEC-121626-6522/AC-3")
@pytest.mark.asyncio
async def test_sidecar_fallback_reason_and_log_do_not_echo_the_payload(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "LEAKED-PAYLOAD-CONTENT"
    bodies = [
        {"options": [_option(log_odds=secret)]},
        {"family": secret, "options": [_option()]},
        {"chosen_id": secret, "options": [_option()]},
        {"options": [_option(model_id=secret, reasons=secret)]},
    ]
    with caplog.at_level(logging.WARNING, logger=scorer_module.logger.name):
        for body in bodies:
            scorer = SidecarDecisionScorer(
                post_json=_answering(body), endpoint="http://127.0.0.1:9/decide"
            )
            decision = await scorer.score(_ctx(), _candidates())
            assert decision.fallback_reason is not None
            assert decision.fallback_reason.startswith(SIDECAR_INVALID_PAYLOAD_REASON)
            assert secret not in decision.fallback_reason
    assert caplog.records
    assert secret not in caplog.text


@pytest.mark.asyncio
async def test_sidecar_answer_without_optional_fields_is_still_used() -> None:
    """Only the scoring fields are required: no chosen_id means the first option."""
    scorer = SidecarDecisionScorer(
        post_json=_answering({"options": [_option(), {"model_id": "cheap", "log_odds": 0.5}]}),
        endpoint="http://127.0.0.1:9/decide",
    )
    decision = await scorer.score(_ctx(), _candidates())
    assert decision.fallback_reason is None
    assert decision.chosen_id == "heavy"
    assert decision.propensity == 1.0
    assert decision.family.value == "coordinator_tier"


# --- ONNX categorical features must not depend on the process ------------------------

_FEATURE_PROBE = """
import asyncio, json
from maistro.decisions.scorer import OnnxCpuDecisionScorer
from maistro.decisions.types import DecisionContext, RoutingCandidate

seen = []

def runner(features):
    seen.append(features)
    return [0.0, 1.0]

ctx = DecisionContext(
    user_id="u", workspace_id="w", session_id="s", mounted_tool_hash="pack",
    widget_fingerprint="tabs", word_count=20, complexity_label="complex", priority="P2",
)
candidates = [RoutingCandidate("a", "a", "small", "p"), RoutingCandidate("b", "b", "large", "p")]
asyncio.run(OnnxCpuDecisionScorer(session_runner=runner).score(ctx, candidates))
print(json.dumps(seen[0]))
"""


def _model_input_under_hash_seed(seed: str) -> list[float]:
    # Point the child at the same source tree as this test, whatever is installed.
    src = str(Path(scorer_module.__file__).resolve().parents[2])
    path = os.pathsep.join(p for p in (src, os.environ.get("PYTHONPATH", "")) if p)
    env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": path}
    done = subprocess.run(
        [sys.executable, "-c", _FEATURE_PROBE],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    model_input: list[float] = json.loads(done.stdout)
    return model_input


def test_onnx_model_input_is_identical_under_different_hash_seeds() -> None:
    """`hash()` is salted per process; the model input for one context must not be."""
    by_seed = {seed: _model_input_under_hash_seed(seed) for seed in ("1", "2", "3", "random")}
    assert len({tuple(v) for v in by_seed.values()}) == 1, by_seed
    # word_count, len(mounted_tool_hash), complexity bucket, widget bucket, then padding.
    assert by_seed["1"] == [20.0, 4.0, 3.0, 3.0, 0.0, 0.0, 0.0, 0.0]


def test_onnx_context_features_are_a_fixed_function_of_the_context() -> None:
    def features(complexity: str, widget: str) -> list[float]:
        ctx = DecisionContext(
            user_id="u",
            workspace_id="w",
            session_id="s",
            mounted_tool_hash="",
            widget_fingerprint=widget,
            word_count=9,
            complexity_label=complexity,
            priority="P2",
        )
        return onnx_context_features(ctx)

    # Pinned: a trained model is only valid against this exact encoding.
    assert features("simple", "") == [9.0, 0.0, 3.0, 5.0]
    assert features("moderate", "board") == [9.0, 0.0, 4.0, 1.0]
    assert features("complex", "tabs") == [9.0, 0.0, 3.0, 3.0]
    # Buckets stay in range for any text, and a lone surrogate does not raise.
    for text in ("", "a", "tabs|board", "é中\U0001f600", "\ud800", "x" * 10_000):
        _w, _t, complexity_bucket, widget_bucket = features(text, text)
        assert 0.0 <= complexity_bucket < 7.0
        assert 0.0 <= widget_bucket < 13.0
