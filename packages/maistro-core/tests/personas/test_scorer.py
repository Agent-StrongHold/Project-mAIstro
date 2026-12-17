"""RubricScorer / DeepEvalScorer adapter tests (SPEC-192 P0/P1)."""

from __future__ import annotations

import inspect
import sys
import types
from pathlib import Path

import pytest

import maistro.personas.scorer as scorer_mod
from maistro.personas.rubric import load_evals
from maistro.personas.scorer import (
    DeepEvalScorer,
    RubricScorer,
    create_judge_scorer,
    deepeval_available,
)
from maistro.protocols.scorer import Score, Scorer

FIXTURES = Path(__file__).parent / "fixtures"
PERSONA_YAML = FIXTURES / "plant_wellness_local_seller.yaml"


def _rubric_scorer() -> RubricScorer:
    return RubricScorer(load_evals(PERSONA_YAML)[0])


def test_rubric_scorer_satisfies_protocol() -> None:
    assert isinstance(_rubric_scorer(), Scorer)


async def test_rubric_scorer_scores() -> None:
    scorer = _rubric_scorer()
    score = await scorer.score("A grounding watering routine — a small win. Pet-safe and calm.")
    assert isinstance(score, Score)
    assert score.provider == "rubric"
    assert 0.0 <= score.value <= 1.0
    assert score.passed is (score.value >= 0.5)
    assert "wellness_framing" in score.evidence


async def test_rubric_scorer_never_raises() -> None:
    """Scorer contract: bad rubric input yields value=0, not an exception."""
    from maistro.personas.rubric import RubricEval
    from maistro.personas.schema import CriterionSpec, EvalSpec

    broken = RubricEval(
        "x",
        EvalSpec(
            name="broken", criteria=[CriterionSpec(name="c", weight=1, check={"op": "bogus"})]
        ),
    )
    score = await RubricScorer(broken).score("anything")
    assert score.value == 0.0
    assert score.passed is False
    assert "failed" in score.rationale


def test_rubric_scorer_from_yaml() -> None:
    scorer = RubricScorer.from_yaml(str(PERSONA_YAML), eval_index=1)
    assert scorer.eval_name == "local_commerce"


def test_deepeval_is_absent_here() -> None:
    """This environment intentionally has no deepeval installed."""
    assert deepeval_available() is False


def test_deepeval_scorer_raises_import_error_when_absent() -> None:
    if deepeval_available():
        pytest.skip("deepeval installed; construction path covered elsewhere")
    with pytest.raises(ImportError, match="deepeval is not installed"):
        DeepEvalScorer("voice", "warm and safe", model="some-judge-model")


def test_create_judge_scorer_falls_back_gracefully() -> None:
    """SPEC-192 acceptance: no deepeval → RubricScorer fallback, no import error."""
    fallback = _rubric_scorer()
    scorer = create_judge_scorer("voice", "warm and safe", fallback=fallback, model="judge")
    if deepeval_available():
        assert isinstance(scorer, DeepEvalScorer)
    else:
        assert scorer is fallback


def test_create_judge_scorer_without_model_uses_fallback() -> None:
    fallback = _rubric_scorer()
    assert create_judge_scorer("voice", "criteria", fallback=fallback) is fallback


def test_personas_package_imports_without_deepeval() -> None:
    """Importing the package never requires deepeval (graceful degradation)."""
    import maistro.personas as personas

    assert hasattr(personas, "DeepEvalScorer")


@pytest.mark.asyncio
async def test_scorer_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    # L79/L81/L142/L145 keyword-only params & default threshold=0.5
    sig_de = inspect.signature(DeepEvalScorer.__init__)
    assert sig_de.parameters["model"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig_de.parameters["threshold"].default == 0.5
    sig_cj = inspect.signature(create_judge_scorer)
    assert sig_cj.parameters["fallback"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig_cj.parameters["threshold"].default == 0.5

    # L61 from_yaml default eval_index == 0
    default_from_yaml = RubricScorer.from_yaml(str(PERSONA_YAML))
    assert default_from_yaml.eval_name == load_evals(str(PERSONA_YAML))[0].eval_name

    # L37 (context or {}), L45 (/ 100.0), L53 (value >= 0.5)
    seen_contexts: list[dict[str, object]] = []

    class _StubRubricResult:
        department = "dept"
        eval_name = "ev"

        def __init__(self, s: float) -> None:
            self.score = s
            self.details: dict[str, object] = {"criteria": []}

    class _StubRubric:
        eval_name = "ev"

        def __init__(self, s: float) -> None:
            self._s = s

        async def score(self, output: str, context: dict[str, object]) -> _StubRubricResult:
            seen_contexts.append(context)
            return _StubRubricResult(self._s)

    s50 = await RubricScorer(_StubRubric(50.0)).score("out", context={"k": "v"})  # type: ignore[arg-type]
    assert seen_contexts == [{"k": "v"}]
    assert s50.value == pytest.approx(0.5)
    assert s50.passed is True

    s40 = await RubricScorer(_StubRubric(40.0)).score("out")  # type: ignore[arg-type]
    assert s40.value == pytest.approx(0.4)
    assert s40.passed is False

    # Inject fake deepeval package to cover L102/L111/L112/L117/L120/L124/L136/L152/L155
    geval_inits: list[dict[str, object]] = []
    measure_calls: list[dict[str, object]] = []
    next_metric_result: dict[str, object] = {"score": 0.8, "success": True, "reason": "solid"}

    class _FakeGEval:
        def __init__(self, **kwargs: object) -> None:
            geval_inits.append(kwargs)
            self.score = next_metric_result["score"]
            self.success = next_metric_result["success"]
            self.reason = next_metric_result["reason"]

        async def a_measure(self, test_case: object, **kwargs: object) -> None:
            measure_calls.append(kwargs)

    class _FakeSingleTurnParams:
        ACTUAL_OUTPUT = "actual_output"

    class _FakeLLMTestCase:
        def __init__(self, *, actual_output: str) -> None:
            self.actual_output = actual_output

    mod_root = types.ModuleType("deepeval")
    mod_metrics = types.ModuleType("deepeval.metrics")
    mod_metrics.GEval = _FakeGEval  # type: ignore[attr-defined]
    mod_tc = types.ModuleType("deepeval.test_case")
    mod_tc.LLMTestCase = _FakeLLMTestCase  # type: ignore[attr-defined]
    mod_tc.SingleTurnParams = _FakeSingleTurnParams  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "deepeval", mod_root)
    monkeypatch.setitem(sys.modules, "deepeval.metrics", mod_metrics)
    monkeypatch.setitem(sys.modules, "deepeval.test_case", mod_tc)

    assert deepeval_available() is True

    fallback = _rubric_scorer()
    # L152: model=None still returns fallback even when deepeval is available; model="m" returns DeepEvalScorer
    assert create_judge_scorer("v", "c", fallback=fallback, model=None) is fallback
    judge = create_judge_scorer("v", "c", fallback=fallback, model="judge-m")
    assert isinstance(judge, DeepEvalScorer)

    # L102/L111/L112/L117/L120/L124 with context + non-None score + reason
    r_ctx = await judge.score("hello", context={"a": 1})
    assert geval_inits[-1]["async_mode"] is True
    assert geval_inits[-1]["verbose_mode"] is False
    assert measure_calls[-1]["_show_indicator"] is False
    assert measure_calls[-1]["_additional_context"] == "a=1"
    assert r_ctx.value == pytest.approx(0.8)
    assert r_ctx.rationale == "solid"

    # L102/L120/L124 with context=None, metric.score=None, metric.reason=""
    next_metric_result.update({"score": None, "success": False, "reason": ""})
    r_empty = await judge.score("hello", context=None)
    assert measure_calls[-1]["_additional_context"] is None
    assert r_empty.value == 0.0
    assert r_empty.rationale == "v: 0.00"

    # L155 except ImportError race inside create_judge_scorer falls back gracefully
    def _raise_import(*args: object, **kwargs: object) -> object:
        raise ImportError("race")

    monkeypatch.setattr(scorer_mod, "DeepEvalScorer", _raise_import)
    assert create_judge_scorer("v", "c", fallback=fallback, model="judge-m") is fallback
