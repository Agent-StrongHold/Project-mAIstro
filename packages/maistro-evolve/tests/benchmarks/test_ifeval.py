"""Adversarial tests for the proxy IFEval adapter's rule evaluation (#852).

Bidirectional coverage: a rule passes only when the required property is
actually present and correct, and fails when it is missing, wrong, or the
rule type is unknown. Also pins the redaction of literal rule values in
failure metadata that feeds the optimizer reflection loop.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from maistro_evolve.benchmarks import ifeval as ifeval_mod
from maistro_evolve.benchmarks.ifeval import (
    _evaluate_rule,
    _failed_rule_descriptions,
    _score_response,
    run_ifeval,
)
from maistro_evolve.benchmarks.scoring import json_field_match
from maistro_evolve.types import PipelineGenome


class TestJsonFieldBidirectional:
    def test_required_present_passes(self) -> None:
        assert (
            _evaluate_rule('{"benefits": ["a", "b"]}', {"type": "json_field", "field": "benefits"})
            == 1.0
        )

    def test_missing_field_fails(self) -> None:
        # #852: the hardcoded expected=None rewarded exactly this response.
        assert _evaluate_rule('{"other": 1}', {"type": "json_field", "field": "benefits"}) == 0.0

    def test_empty_object_fails(self) -> None:
        assert _evaluate_rule("{}", {"type": "json_field", "field": "benefits"}) == 0.0

    def test_null_value_fails_presence_policy(self) -> None:
        assert (
            _evaluate_rule('{"benefits": null}', {"type": "json_field", "field": "benefits"}) == 0.0
        )

    def test_explicit_expected_value_enforced(self) -> None:
        rule = {"type": "json_field", "field": "answer", "value": 42}
        assert _evaluate_rule('{"answer": 42}', rule) == 1.0
        assert _evaluate_rule('{"answer": 43}', rule) == 0.0
        assert _evaluate_rule("{}", rule) == 0.0

    def test_scoring_helper_agrees(self) -> None:
        assert json_field_match('{"k": "v"}', "k") == 1.0
        assert json_field_match("{}", "k") == 0.0


class TestUnknownRuleFailsClosed:
    def test_unknown_rule_type_scores_zero(self) -> None:
        # #852: the old 0.5 default let an unrecognized rule satisfy gates
        # without any predicate being evaluated.
        assert _evaluate_rule("anything at all", {"type": "no_such_rule"}) == 0.0

    def test_permissive_mutation_would_flip_score(self) -> None:
        # Mutation killer: if _evaluate_rule were reverted to a permissive
        # default (>= 0.25), a sample with one unknown rule would clear a 0.2
        # gate on that rule alone. Pin the strict behavior from the adapter's
        # aggregate path too.
        assert _score_response("irrelevant", [{"type": "no_such_rule"}]) == 0.0


class TestFailureMetadataRedaction:
    def test_literal_rule_values_redacted(self) -> None:
        rules = [
            {"type": "contains", "value": "secret-keyword"},
            {"type": "json_field", "field": "benefits"},
        ]
        descriptions = _failed_rule_descriptions("no keywords here", rules)
        joined = "; ".join(descriptions)
        assert "secret-keyword" not in joined
        assert "contains=<redacted>" in joined
        # Structural field names stay (they are part of the task description).
        assert "benefits" in joined

    def test_passing_rules_not_reported(self) -> None:
        rules = [{"type": "contains", "value": "solar"}]
        assert _failed_rule_descriptions("solar power", rules) == []

    def test_mutation_leaking_values_is_killed(self) -> None:
        # If a regression re-exposes rule values, this catches it: the rule
        # fails (response contains the forbidden word) but the description
        # must not echo the literal value.
        rules = [{"type": "not_contains", "value": "evaporation"}]
        descriptions = _failed_rule_descriptions("evaporation happens", rules)
        assert descriptions == ["not_contains=<redacted>"]


class TestScoreResponseAggregation:
    def test_perfect_response_scores_full(self) -> None:
        rules = [{"type": "contains", "value": "solar"}]
        assert _score_response("solar energy", rules) == 1.0

    def test_empty_rules_vacuous_full_score_is_pinned(self) -> None:
        # Documented policy: no rules means nothing to violate. Samples in
        # the dataset always carry rules, so this cannot be exploited.
        assert _score_response("anything", []) == 1.0

    def test_partial_compliance_partial_score(self) -> None:
        rules = [{"type": "contains", "value": "solar"}, {"type": "contains", "value": "wind"}]
        assert _score_response("solar only", rules) == 0.5


class TestAllIfevalRuleHandlersAndRunner:
    def test_every_rule_handler_boundaries_and_partial_credit_math(self) -> None:
        # contains
        assert _evaluate_rule("Hello WORLD", {"type": "contains", "value": "world"}) == 1.0
        assert _evaluate_rule("Hello", {"type": "contains", "value": "world"}) == 0.0

        # contains_all: both "values" list and fallback single "value"
        assert (
            _evaluate_rule("alpha beta", {"type": "contains_all", "values": ["ALPHA", "beta"]})
            == 1.0
        )
        assert (
            _evaluate_rule("alpha only", {"type": "contains_all", "values": ["alpha", "beta"]})
            == 0.0
        )
        assert _evaluate_rule("Hello World", {"type": "contains_all", "value": "WORLD"}) == 1.0
        assert _evaluate_rule("Hello", {"type": "contains_all", "value": "WORLD"}) == 0.0

        # not_contains
        assert _evaluate_rule("clean text", {"type": "not_contains", "value": "bad"}) == 1.0
        assert _evaluate_rule("has BAD word", {"type": "not_contains", "value": "bad"}) == 0.0

        # starts_with, ends_with, exact_match, valid_json
        assert _evaluate_rule("Start here", {"type": "starts_with", "value": "start"}) == 1.0
        assert _evaluate_rule("Nope", {"type": "starts_with", "value": "start"}) == 0.0
        assert _evaluate_rule("end here", {"type": "ends_with", "value": "HERE"}) == 1.0
        assert _evaluate_rule("nope", {"type": "ends_with", "value": "HERE"}) == 0.0
        assert _evaluate_rule(" exact ", {"type": "exact_match", "value": "EXACT"}) == 1.0
        assert _evaluate_rule("other", {"type": "exact_match", "value": "EXACT"}) == 0.0
        assert _evaluate_rule('{"a": 1}', {"type": "valid_json"}) == 1.0
        assert _evaluate_rule("not json", {"type": "valid_json"}) == 0.0

        # sentence_count: default tolerance=1, explicit tolerance=0, partial decay *0.2, 0.0 clamp
        assert _evaluate_rule("One. Two. Three.", {"type": "sentence_count", "value": 2}) == 1.0
        # exact match (diff=0 < tolerance=1) kills <= -> == / is;
        # actual=3, target=4 (3^4=7) kills - -> ^; actual=2, target=4 (2//4=0) kills - -> //
        assert _evaluate_rule("One. Two. Three.", {"type": "sentence_count", "value": 3}) == 1.0
        assert _evaluate_rule("One. Two. Three.", {"type": "sentence_count", "value": 4}) == 1.0
        assert _evaluate_rule("One. Two.", {"type": "sentence_count", "value": 4}) == pytest.approx(
            0.6
        )
        assert _evaluate_rule(
            "One. Two. Three. Four.", {"type": "sentence_count", "value": 2}
        ) == pytest.approx(0.6)
        assert (
            _evaluate_rule("1. 2. 3. 4. 5. 6. 7. 8. 9.", {"type": "sentence_count", "value": 2})
            == 0.0
        )
        assert _evaluate_rule(
            "One. Two. Three.", {"type": "sentence_count", "value": 2, "tolerance": 0}
        ) == pytest.approx(0.8)

        # min_word_count & max_word_count exact equality, strictly inside, and miss
        assert _evaluate_rule("a b c", {"type": "min_word_count", "value": 3}) == 1.0
        assert _evaluate_rule("a b c d", {"type": "min_word_count", "value": 3}) == 1.0
        assert _evaluate_rule("a b", {"type": "min_word_count", "value": 3}) == 0.0
        assert _evaluate_rule("a b c", {"type": "max_word_count", "value": 3}) == 1.0
        assert _evaluate_rule("a b", {"type": "max_word_count", "value": 3}) == 1.0
        assert _evaluate_rule("a b c d", {"type": "max_word_count", "value": 3}) == 0.0

        # is_uppercase ignores non-alpha chars and rejects mixed case
        assert _evaluate_rule("HELLO 123!", {"type": "is_uppercase"}) == 1.0
        assert _evaluate_rule("Hello 123!", {"type": "is_uppercase"}) == 0.0

        # min_occurrences: exact, strictly above, zero-count boundary, and fractional below
        assert _evaluate_rule("x x x", {"type": "min_occurrences", "value": "x", "count": 3}) == 1.0
        assert (
            _evaluate_rule("x x x x", {"type": "min_occurrences", "value": "x", "count": 3}) == 1.0
        )
        assert _evaluate_rule("none", {"type": "min_occurrences", "value": "x", "count": 0}) == 1.0
        assert _evaluate_rule(
            "x only", {"type": "min_occurrences", "value": "x", "count": 4}
        ) == pytest.approx(0.25)

        # max_occurrences: exact, strictly below, partial decay *0.3 (5-2=3 != 5/2=2.5), 0.0 clamp
        assert _evaluate_rule("x x", {"type": "max_occurrences", "value": "x", "count": 2}) == 1.0
        assert _evaluate_rule("x", {"type": "max_occurrences", "value": "x", "count": 2}) == 1.0
        assert _evaluate_rule(
            "x x x x x", {"type": "max_occurrences", "value": "x", "count": 2}
        ) == pytest.approx(0.1)
        assert _evaluate_rule(
            "x x x x", {"type": "max_occurrences", "value": "x", "count": 2}
        ) == pytest.approx(0.4)
        assert (
            _evaluate_rule("x x x x x x x", {"type": "max_occurrences", "value": "x", "count": 2})
            == 0.0
        )

        # _score_response exact average over 3 rules (1/3)
        three_rules = [
            {"type": "contains", "value": "hit"},
            {"type": "contains", "value": "miss1"},
            {"type": "contains", "value": "miss2"},
        ]
        assert _score_response("hit only", three_rules) == pytest.approx(1.0 / 3.0)

    @pytest.mark.asyncio
    async def test_run_ifeval_requires_llm_call_and_handles_empty_samples(
        self, genome: PipelineGenome, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(ValueError, match="requires an llm_call"):
            await run_ifeval(genome, None)

        monkeypatch.setattr(ifeval_mod, "IFEVAL_SAMPLES", [])

        async def _unused(*_a: Any, **_kw: Any) -> str:
            return "ok"

        res = await run_ifeval(genome, _unused)
        assert res.score == 0.0
        assert res.samples_evaluated == 0
        assert res.cost_usd == 0.0
        assert res.metadata["total_samples"] == 0
        assert res.metadata["failures"] == []

    @pytest.mark.asyncio
    async def test_run_ifeval_scoring_rounding_cost_timeout_defaults_and_failure_cap(
        self, genome: PipelineGenome, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # 8 samples: 1 passing, 6 failing with score 1/3 (250-char response), 1 raising error -> cap at 5.
        three_rules = [
            {"type": "contains", "value": "hit"},
            {"type": "contains", "value": "m1"},
            {"type": "contains", "value": "m2"},
        ]
        samples = [
            {"instruction": "pass-0", "rules": [{"type": "contains", "value": "hit"}]},
            *[{"instruction": f"fail-{i}", "rules": three_rules} for i in range(6)],
            {"instruction": "boom-7", "rules": three_rules},
        ]
        monkeypatch.setattr(ifeval_mod, "IFEVAL_SAMPLES", samples)
        monkeypatch.setattr(ifeval_mod, "build_model_config", lambda _g: {})

        times = iter([100.0, 250.2346])
        monkeypatch.setattr(ifeval_mod, "time", SimpleNamespace(monotonic=lambda: next(times)))

        seen_timeouts: list[float | None] = []
        real_wait_for = asyncio.wait_for

        async def _spy_wait_for(coro: Any, timeout: float | None = None) -> Any:
            seen_timeouts.append(timeout)
            return await real_wait_for(coro, timeout=timeout)

        monkeypatch.setattr(ifeval_mod.asyncio, "wait_for", _spy_wait_for)

        seen_kwargs: list[dict[str, Any]] = []
        call_idx = 0

        async def _fake_llm(_messages: Any, **kwargs: Any) -> str:
            nonlocal call_idx
            seen_kwargs.append(kwargs)
            idx = call_idx
            call_idx += 1
            if idx == 7:
                raise RuntimeError("transient llm error")
            return "hit " + ("z" * 250)

        res = await run_ifeval(genome, _fake_llm)
        assert seen_timeouts == [30.0] * 8
        assert seen_kwargs[0]["temperature"] == 0.3
        assert seen_kwargs[0]["max_tokens"] == 2048
        assert res.benchmark == "proxy_ifeval"
        assert res.samples_evaluated == 8
        assert res.cost_usd == pytest.approx(0.007)
        assert res.duration_seconds == 150.235
        # (1 + 6*(1/3)) / 8 = 3/8 = 0.375; also check 4-decimal rounding with 3 samples below
        assert res.score == 0.375
        assert res.metadata["total_samples"] == 8
        assert res.metadata["fidelity"] == "proxy"
        failures = res.metadata["failures"]
        assert len(failures) == 5
        assert failures[0]["score"] == 0.333
        assert len(failures[0]["response_excerpt"]) == 200

        # 1-sample run kills max(evaluated, 1) -> max(evaluated, 2); 3-sample run kills round(..., 4) -> 3.
        monkeypatch.setattr(
            ifeval_mod,
            "IFEVAL_SAMPLES",
            [{"instruction": "single", "rules": [{"type": "contains", "value": "hit"}]}],
        )
        monkeypatch.setattr(ifeval_mod.time, "monotonic", lambda: 10.0)

        async def _hit_llm(_messages: Any, **_kwargs: Any) -> str:
            return "hit"

        single_res = await run_ifeval(genome, _hit_llm)
        assert single_res.score == 1.0
        assert single_res.samples_evaluated == 1

        monkeypatch.setattr(
            ifeval_mod,
            "IFEVAL_SAMPLES",
            [
                {"instruction": "p0", "rules": [{"type": "contains", "value": "hit"}]},
                {"instruction": "f1", "rules": three_rules},
                {"instruction": "f2", "rules": three_rules},
            ],
        )
        three_res = await run_ifeval(genome, _hit_llm)
        assert three_res.score == 0.5556

        # Exception-path failure trace recording and cap at 5.
        err_samples = [{"instruction": f"err-{i}", "rules": three_rules} for i in range(6)]
        monkeypatch.setattr(ifeval_mod, "IFEVAL_SAMPLES", err_samples)
        monkeypatch.setattr(ifeval_mod.time, "monotonic", lambda: 10.0)

        async def _always_boom(_messages: Any, **_kwargs: Any) -> str:
            raise TimeoutError("timed out")

        err_res = await run_ifeval(genome, _always_boom)
        assert err_res.score == 0.0
        assert err_res.samples_evaluated == 6
        assert err_res.cost_usd == 0.0
        assert len(err_res.metadata["failures"]) == 5
        assert err_res.metadata["failures"][0] == {
            "instruction": "err-0",
            "failed_rules": ["error_or_timeout"],
            "response_excerpt": "",
            "score": 0.0,
        }

        # Kills L41 <= -> == / is (strictly inside tolerance: abs(2-3)=1 < 2).
        assert (
            _evaluate_rule(
                "One. Two.",
                {"type": "sentence_count", "value": 3, "tolerance": 2},
            )
            == 1.0
        )
