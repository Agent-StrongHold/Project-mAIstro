from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

import maistro_evolve.benchmarks.ragas as ragas_mod
from maistro_evolve.benchmarks.datasets import RAGAS_SAMPLES
from maistro_evolve.benchmarks.ragas import (
    _judge_rag_quality,
    _score_faithfulness,
    _score_relevance,
    run_ragas,
)

# ---------------------------------------------------------------------------
# _score_faithfulness
# ---------------------------------------------------------------------------


class TestScoreFaithfulness:
    def test_empty_expected_answer_returns_half(self):
        assert _score_faithfulness("anything", "anything", "") == 0.5

    def test_full_coverage_partial_support_exact_value(self):
        response = "cats are small mammals that purr"
        context = "cats are small mammals that purr a lot. dogs bark loudly outside"
        expected_answer = "cats mammals"
        # exp_words = {"cats", "mammals"}; both found in response -> coverage = 1.0
        # ctx_claims = ["cats are small mammals that purr a lot", "dogs bark loudly outside"]
        # claim 1 overlap = 6/8 = 0.75 > 0.3 -> supported
        # claim 2 overlap = 0/4 = 0.0 -> not supported
        # support_ratio = 1/2 = 0.5
        # score = 1.0*0.6 + 0.5*0.4 = 0.8
        assert _score_faithfulness(response, context, expected_answer) == pytest.approx(0.8)

    def test_no_claims_long_enough_support_ratio_defaults_to_one(self):
        # every sentence fragment is <=15 chars after strip -> ctx_claims is empty
        context = "yes. ok. no."
        response = "cats mammals"
        expected_answer = "cats mammals"
        # exp_words = {"cats", "mammals"}, both found -> coverage = 1.0
        # ctx_claims empty -> support_ratio = 1.0 (falsy branch)
        # score = 1.0*0.6 + 1.0*0.4 = 1.0
        assert _score_faithfulness(response, context, expected_answer) == pytest.approx(1.0)

    def test_partial_coverage_mixed_support_exact_value(self):
        response = "cats are small mammals that purr a lot indeed"
        context = (
            "cats are small mammals that purr a lot. dogs are loud animals that bark constantly"
        )
        expected_answer = "cats mammals bark"
        # exp_words = {"cats", "mammals", "bark"}; found = {"cats", "mammals"} -> coverage = 2/3
        # ctx_claims = ["cats are small mammals that purr a lot", "dogs are loud animals that bark constantly"]
        # claim 1 overlap = 7/8 = 1.0 > 0.3 -> supported += 1
        # claim 2 overlap = 2/7 ~= 0.2857 <= 0.3 -> not supported (no increment)
        # support_ratio = 1/2 = 0.5
        # score = (2/3)*0.6 + 0.5*0.4 = 0.6
        assert _score_faithfulness(response, context, expected_answer) == pytest.approx(0.6)


# ---------------------------------------------------------------------------
# _score_relevance
# ---------------------------------------------------------------------------


class TestScoreRelevance:
    def test_expected_answer_all_stopwords_returns_half(self):
        assert _score_relevance("anything", "what?", "the a is") == 0.5

    def test_basic_term_coverage_capped_with_min(self):
        response = "cats purr loudly"
        question = "tell me about cats"
        expected_answer = "cats purr"
        # exp_key_terms = {"cats", "purr"}; both found -> term_coverage = 1.0
        assert _score_relevance(response, question, expected_answer) == pytest.approx(1.0)

    def test_basic_term_coverage_partial_ratio(self):
        response = "cats purr"
        question = "tell me about animals"
        expected_answer = "cats dogs birds"
        # exp_key_terms = {"cats", "dogs", "birds"}; found = {"cats"} -> 1/3
        assert _score_relevance(response, question, expected_answer) == pytest.approx(1 / 3)

    def test_difference_question_with_contrast_words(self):
        response = "cats differ from dogs, however cats purr"
        question = "what is the difference between cats and dogs?"
        expected_answer = "cats purr dogs bark"
        # NOTE: this question also contains "what is", so both the "difference" and
        # "relationship/what is" blocks fire (they are independent `if`s, not elif).
        # exp_key_terms = {"cats", "purr", "dogs", "bark"}; found = {"cats", "purr", "dogs"} -> 3/4
        # has_contrast: "however" in response -> True
        # term_coverage = 0.75*0.7 + 0.3 = 0.825
        # has_explanation: len(response) > 30 -> True (len==41)
        # term_coverage = 0.825*0.8 + 0.2 = 0.86
        result = _score_relevance(response, question, expected_answer)
        assert result == pytest.approx(0.86)

    def test_difference_question_without_contrast_words(self):
        response = "cats purr dogs bark"
        question = "how do cats differ from dogs in difference of sound?"
        expected_answer = "cats purr dogs bark"
        # "difference" present, no "relationship"/"what is" -> only first block fires
        # exp_key_terms = {"cats", "purr", "dogs", "bark"}; all found -> term_coverage = 1.0
        # has_contrast: none of the contrast words appear in response -> False
        # term_coverage = 1.0*0.7 + 0.0 = 0.7
        assert _score_relevance(response, question, expected_answer) == pytest.approx(0.7)

    def test_relationship_question_with_long_explanation(self):
        response = "cats and dogs are both popular pets that people love deeply"
        question = "what is the relationship between cats and dogs?"
        expected_answer = "cats dogs pets"
        # exp_key_terms = {"cats", "dogs", "pets"}; all found -> term_coverage = 1.0
        # "relationship" present -> has_explanation: len(response) > 30 -> True
        # term_coverage = 1.0*0.8 + 0.2 = 1.0 (clamped by min, value already == 1.0)
        assert _score_relevance(response, question, expected_answer) == pytest.approx(1.0)

    def test_relationship_question_with_short_explanation(self):
        response = "pets"
        question = "what is the relationship between cats and dogs?"
        expected_answer = "cats dogs pets"
        # exp_key_terms = {"cats", "dogs", "pets"}; found = {"pets"} -> 1/3
        # "relationship" + "what is" both present -> has_explanation: len("pets")=4 not > 30 -> False
        # term_coverage = (1/3)*0.8 + 0.0 = 0.2666...
        assert _score_relevance(response, question, expected_answer) == pytest.approx((1 / 3) * 0.8)

    def test_min_clamp_at_exact_ceiling(self):
        # Demonstrates the min(1.0, ...) clamp boundary: with full term coverage and
        # both bonus blocks satisfied, term_coverage reaches exactly 1.0, never exceeding it
        # (the clamp is structurally unreachable past 1.0 given the formula, since
        # term_coverage <= 1.0 going in and every transform is a convex combination).
        response = "cats differ from dogs, however they are both wonderful pets indeed"
        question = "what is the difference between cats and dogs?"
        expected_answer = "cats dogs"
        result = _score_relevance(response, question, expected_answer)
        assert result == pytest.approx(1.0)
        assert result <= 1.0


# ---------------------------------------------------------------------------
# _judge_rag_quality
# ---------------------------------------------------------------------------


class TestJudgeRagQuality:
    @pytest.mark.asyncio
    async def test_faithfulness_criteria_in_prompt(self):
        captured: list[dict[str, Any]] = []

        async def fake_llm_call(messages, **kwargs):
            captured.append({"messages": messages, "kwargs": kwargs})
            return "score: 8"

        result = await _judge_rag_quality(
            "q?", "some context", "some response", "faithfulness", fake_llm_call
        )
        assert result == pytest.approx(0.8)
        prompt = captured[0]["messages"][1]["content"]
        assert "Is the answer faithful to the provided context?" in prompt
        assert "Rate 0-10. Respond with ONLY a number." in prompt
        assert captured[0]["kwargs"]["temperature"] == 0.0
        assert captured[0]["kwargs"]["max_tokens"] == 10

    @pytest.mark.asyncio
    async def test_relevance_criteria_in_prompt(self):
        captured: list[dict[str, Any]] = []

        async def fake_llm_call(messages, **kwargs):
            captured.append({"messages": messages, "kwargs": kwargs})
            return "score: 5"

        result = await _judge_rag_quality(
            "q?", "some context", "some response", "relevance", fake_llm_call
        )
        assert result == pytest.approx(0.5)
        prompt = captured[0]["messages"][1]["content"]
        assert "Is the answer relevant to the question?" in prompt

    @pytest.mark.asyncio
    async def test_exception_in_llm_call_returns_zero(self):
        async def failing_llm_call(messages, **kwargs):
            raise RuntimeError("boom")

        result = await _judge_rag_quality("q?", "ctx", "resp", "faithfulness", failing_llm_call)
        assert result == 0.0

    @pytest.mark.asyncio
    async def test_timeout_returns_zero(self):
        import asyncio

        async def slow_llm_call(messages, **kwargs):
            await asyncio.sleep(10)
            return "score: 9"

        # Patch wait_for's timeout indirectly isn't needed: we directly trigger the
        # except branch via a call that raises asyncio.TimeoutError synchronously instead,
        # since waiting 10s in tests is undesirable.
        async def timeout_llm_call(messages, **kwargs):
            raise TimeoutError("simulated timeout")

        result = await _judge_rag_quality("q?", "ctx", "resp", "relevance", timeout_llm_call)
        assert result == 0.0


# ---------------------------------------------------------------------------
# run_ragas
# ---------------------------------------------------------------------------


class TestRunRagas:
    @pytest.mark.asyncio
    async def test_llm_call_none_raises(self, genome):
        with pytest.raises(ValueError, match="requires an llm_call"):
            await run_ragas(genome, None)

    @pytest.mark.asyncio
    async def test_high_static_overlap_no_longer_skips_the_judge(self, genome):
        """#384: the old static >= 0.6 judge-skip is gone.

        A response echoing the expected answer + context has near-perfect word
        overlap — the exact response the old scorer credited without any
        verification. Now the judge runs for every sample and its verdict is
        the only credit.
        """
        judge_calls: list[str] = []

        async def fake_llm_call(messages, **kwargs):
            prompt = messages[-1]["content"]
            if "Rate 0-10" in prompt:
                judge_calls.append(prompt)
                return "score: 9"
            sample = next(s for s in RAGAS_SAMPLES if s["context"] in prompt)
            return sample["expected_answer"] + " " + sample["context"]

        result = await run_ragas(genome, fake_llm_call)
        assert result.samples_evaluated == 12
        # Judge ran for every sample — no static bypass.
        assert len(judge_calls) == 12
        # cost: 0.001 (main) + 0.0005 (judge) per sample, every sample judged.
        assert result.cost_usd == pytest.approx(round(0.0015 * 12, 4))
        assert result.score == pytest.approx(0.9)

    @pytest.mark.asyncio
    async def test_high_static_overlap_does_not_inflate_above_judge(self, genome):
        """#384: max(static, judged) is gone — a judged-low response scores
        judged-low even when its static word overlap is near 1.0."""

        async def fake_llm_call(messages, **kwargs):
            prompt = messages[-1]["content"]
            if "Rate 0-10" in prompt:
                return "score: 2"
            sample = next(s for s in RAGAS_SAMPLES if s["context"] in prompt)
            # Near-total word overlap with expected answer + context: static
            # diagnostic is high, but the verified verdict is 0.2.
            return sample["expected_answer"] + " " + sample["context"]

        result = await run_ragas(genome, fake_llm_call)
        # The old scorer took max(static, judged) and scored ~1.0 here.
        assert result.score == pytest.approx(0.2)

    @pytest.mark.asyncio
    async def test_static_overlap_reported_as_uncarded_diagnostic(self, genome):
        """#384: the static overlap is still computed — for calibration
        visibility — and metadata marks it explicitly as uncredited."""

        async def fake_llm_call(messages, **kwargs):
            prompt = messages[-1]["content"]
            if "Rate 0-10" in prompt:
                return "score: 5"
            sample = next(s for s in RAGAS_SAMPLES if s["context"] in prompt)
            return sample["expected_answer"]

        result = await run_ragas(genome, fake_llm_call)
        evidence = result.metadata["evidence"]
        assert evidence["method"] == "llm-judge"
        assert evidence["diagnostic_credited"] is False
        assert 0.0 <= evidence["static_overlap_diagnostic_mean"] <= 1.0

    @pytest.mark.asyncio
    async def test_judge_llm_call_override_is_used_for_verification(self, genome):
        """#384: judge_llm_call supplies the verifier channel, distinct from
        the candidate channel."""
        judge_calls: list[int] = []

        async def candidate_llm(messages, **kwargs):
            return "some answer text"

        async def judge_llm(messages, **kwargs):
            judge_calls.append(1)
            return "score: 6"

        result = await run_ragas(genome, candidate_llm, judge_llm_call=judge_llm)
        assert len(judge_calls) == 12
        assert result.score == pytest.approx(0.6)

    @pytest.mark.asyncio
    async def test_judge_always_runs_even_for_low_overlap(self, genome):
        judge_calls: list[str] = []

        async def fake_llm_call(messages, **kwargs):
            prompt = messages[-1]["content"]
            if "Rate 0-10" in prompt:
                judge_calls.append(prompt)
                return "score: 7"
            # A response sharing no words with any sample's expected_answer/context.
            return "zzz qqq xxx yyy completely unrelated gibberish"

        result = await run_ragas(genome, fake_llm_call)
        assert result.samples_evaluated == 12
        assert len(judge_calls) == 12
        # cost: 0.001 (main call) + 0.0005 (judge call) per sample = 0.0015 * 12
        assert result.cost_usd == pytest.approx(round(0.0015 * 12, 4))
        # The judge's verdict is the score.
        assert result.score == pytest.approx(0.7)

    @pytest.mark.asyncio
    async def test_llm_call_exception_increments_evaluated_without_score(self, genome):
        async def failing_llm_call(messages, **kwargs):
            raise RuntimeError("network error")

        result = await run_ragas(genome, failing_llm_call)
        assert result.samples_evaluated == 12
        assert result.score == 0.0
        assert result.cost_usd == 0.0


@pytest.mark.asyncio
async def test_ragas_mutation_contracts(genome, monkeypatch: pytest.MonkeyPatch) -> None:
    # L34 len(s.strip()) > 15: len==15 excluded (support_ratio=1.0), len==16 included (support_ratio=0.0)
    assert _score_faithfulness("ok", "a" * 15, "ok") == pytest.approx(1.0)
    assert _score_faithfulness("ok", "a" * 16, "ok") == pytest.approx(0.6)

    # L39 len(claim_words) == 1 supported (kills == 1) & L45 1 claim -> support_ratio == 1.0 (kills max(..., 2))
    assert _score_faithfulness(
        "supercalifragilistic", "supercalifragilistic", "supercalifragilistic"
    ) == pytest.approx(1.0)

    # L41/L42 overlap > 0.3: 3/10 == 0.3 NOT supported (kills >=0.3, <0.3, <=0.3, AddNot, ^, -, %); 4/10 == 0.4 supported
    ten_words = "w1 w2 w3 w4 w5 w6 w7 w8 w9 w10"
    assert _score_faithfulness("w1 w2 w3", ten_words, "w1") == pytest.approx(0.6)
    assert _score_faithfulness("w1 w2 w3 w4", ten_words, "w1") == pytest.approx(1.0)

    # L101 has_explanation = len(resp_lower) > 30: len==30 False (0.8), len==31 True (1.0)
    r30 = "alpha" + " " * 25
    r31 = "alpha" + " " * 26
    assert len(r30) == 30 and len(r31) == 31
    assert _score_relevance(r30, "what is alpha", "alpha") == pytest.approx(0.8)
    assert _score_relevance(r31, "what is alpha", "alpha") == pytest.approx(1.0)

    # L114/L142 _judge_rag_quality: non-interned "faithfulness", "aaa_other" (< "faithfulness"), and wait_for timeout == 15.0
    seen_prompts: list[str] = []
    seen_timeouts: list[float] = []
    real_wait_for = asyncio.wait_for

    async def _spy_wait_for(coro: Any, timeout: float | None = None) -> Any:
        if timeout is not None:
            seen_timeouts.append(timeout)
        return await real_wait_for(coro, timeout=timeout)

    monkeypatch.setattr(ragas_mod.asyncio, "wait_for", _spy_wait_for)

    async def _judge_stub(messages: Any, **_kw: Any) -> str:
        seen_prompts.append(messages[-1]["content"])
        return "score: 8"

    await _judge_rag_quality("q", "c", "r", "".join(["faith", "fulness"]), _judge_stub)
    await _judge_rag_quality("q", "c", "r", "aaa_other", _judge_stub)
    assert "faithful" in seen_prompts[0]
    assert "relevant" in seen_prompts[1]
    assert seen_timeouts == [15.0, 15.0]

    # Empty RAGAS_SAMPLES -> kills L184 static_sum=1/-1 & L231/L247 max(evaluated, 0) ZeroDivisionError
    monkeypatch.setattr(ragas_mod, "RAGAS_SAMPLES", [])
    empty_res = await run_ragas(genome, _judge_stub)
    assert empty_res.score == 0.0
    assert empty_res.metadata["evidence"]["static_overlap_diagnostic_mean"] == 0.0

    # Single sample with empty model_config -> kills L204 temp=0.1, L205 max_tokens=512, L207 timeout=30.0, L231/L247 max(evaluated, 2)
    monkeypatch.setattr(ragas_mod, "build_model_config", lambda _g: {})
    seen_timeouts.clear()
    seen_llm_kwargs: list[dict[str, Any]] = []

    async def _one_llm(messages: Any, **kw: Any) -> str:
        seen_llm_kwargs.append(kw)
        return "supercalifragilistic"

    async def _one_judge(messages: Any, **_kw: Any) -> str:
        return "score: 8"

    monkeypatch.setattr(
        ragas_mod,
        "RAGAS_SAMPLES",
        [
            {
                "context": "supercalifragilistic",
                "question": "q",
                "expected_answer": "supercalifragilistic",
                "eval_type": "".join(["faith", "fulness"]),
            }
        ],
    )
    ticks_one = iter([2.0, 5.23456])
    monkeypatch.setattr(ragas_mod, "time", SimpleNamespace(monotonic=lambda: next(ticks_one)))
    one_res = await run_ragas(genome, _one_llm, judge_llm_call=_one_judge)
    assert seen_llm_kwargs == [{"temperature": 0.1, "max_tokens": 512}]
    assert seen_timeouts == [30.0, 15.0]
    assert one_res.score == 0.8
    assert one_res.duration_seconds == 3.235
    assert one_res.metadata["evidence"]["static_overlap_diagnostic_mean"] == 1.0

    # 3 samples with non-interned "faithfulness", "aaa_other" (<), "zzz_other" (>) -> kills ALL L212 eval_type mutations,
    # L236/L237/L247 rounding (4 decimals vs 3/5) and L247 // vs /
    dispatched: list[str] = []
    orig_f = ragas_mod._score_faithfulness
    orig_r = ragas_mod._score_relevance
    monkeypatch.setattr(
        ragas_mod,
        "_score_faithfulness",
        lambda *a: (dispatched.append("f"), orig_f(*a))[1],
    )
    monkeypatch.setattr(
        ragas_mod,
        "_score_relevance",
        lambda *a: (dispatched.append("r"), orig_r(*a))[1],
    )
    monkeypatch.setattr(
        ragas_mod,
        "RAGAS_SAMPLES",
        [
            {
                "context": "a" * 16,
                "question": "q",
                "expected_answer": "supercalifragilistic",
                "eval_type": "".join(["faith", "fulness"]),
            },
            {
                "context": "c",
                "question": "what is alpha",
                "expected_answer": "alpha",
                "eval_type": "aaa_other",
            },
            {
                "context": "c",
                "question": "q",
                "expected_answer": "beta",
                "eval_type": "zzz_other",
            },
        ],
    )
    judge_scores = iter(["score: 3", "score: 3", "score: 4"])

    async def _three_llm(messages: Any, **_kw: Any) -> str:
        return "supercalifragilistic alpha"

    async def _three_judge(messages: Any, **_kw: Any) -> str:
        return next(judge_scores)

    ticks_three = iter([1.0, 2.0])
    monkeypatch.setattr(ragas_mod, "time", SimpleNamespace(monotonic=lambda: next(ticks_three)))
    three_res = await run_ragas(genome, _three_llm, judge_llm_call=_three_judge)
    assert dispatched == ["f", "r", "r"]
    assert three_res.score == 0.3333
    assert three_res.cost_usd == 0.0045
    assert three_res.metadata["evidence"]["static_overlap_diagnostic_mean"] == 0.4667
