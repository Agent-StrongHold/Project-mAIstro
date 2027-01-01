"""Wave planning and comparison stay; the wave executor does not (#3384)."""

from __future__ import annotations

import inspect

import pytest

from maistro.orchestrator.planner import SuperPlanner
from maistro.orchestrator.waves.ensemble import (
    AsyncResultComparator,
    LLMJudgeComparator,
    MultiStrategyExpander,
    QualityComparator,
    ResultComparator,
    SuperPlannerConfig,
    Wave,
    WaveEnsembleError,
    WaveExpander,
    WaveResult,
    WaveTask,
)


def make_task(task_id: str = "task-1") -> WaveTask:
    return WaveTask(id=task_id, description="solve it", context={"shared": {"k": "v"}})


def make_result(wave_id: str, score: float, task_id: str = "task-1") -> WaveResult:
    return WaveResult(
        wave_id=wave_id,
        task_id=task_id,
        output=f"output-{wave_id}",
        metadata={"quality_score": score},
    )


class TestMultiStrategyExpander:
    @pytest.mark.asyncio
    async def test_produces_n_waves_with_distinct_strategies(self) -> None:
        waves = await MultiStrategyExpander().expand(make_task(), max_waves=3)
        assert len(waves) == 3
        strategies = [w.context["reasoning_strategy"] for w in waves]
        assert strategies == ["chain_of_thought", "tree_of_thought", "self_critique"]
        assert len({w.id for w in waves}) == 3

    @pytest.mark.asyncio
    async def test_max_waves_caps_expansion(self) -> None:
        waves = await MultiStrategyExpander().expand(make_task(), max_waves=2)
        assert len(waves) == 2

    @pytest.mark.asyncio
    async def test_contexts_are_isolated_no_shared_mutable_state(self) -> None:
        task = make_task()
        waves = await MultiStrategyExpander().expand(task, max_waves=3)
        waves[0].context["shared"]["k"] = "mutated"
        waves[0].context["extra"] = True
        assert waves[1].context["shared"]["k"] == "v"
        assert waves[2].context["shared"]["k"] == "v"
        assert task.context["shared"]["k"] == "v"
        assert "extra" not in waves[1].context

    @pytest.mark.asyncio
    async def test_custom_strategies(self) -> None:
        expander = MultiStrategyExpander(("a", "b"), timeout_ms=123)
        waves = await expander.expand(make_task(), max_waves=5)
        assert [w.agent_ids for w in waves] == [["agent_a"], ["agent_b"]]
        assert all(w.timeout_ms == 123 for w in waves)


class TestQualityComparator:
    def test_picks_highest_quality(self) -> None:
        results = [make_result("w0", 0.2), make_result("w1", 0.9), make_result("w2", 0.5)]
        assert QualityComparator().compare(results).wave_id == "w1"

    def test_deterministic_on_ties_and_repeat_calls(self) -> None:
        results = [make_result("w0", 0.7), make_result("w1", 0.7)]
        comparator = QualityComparator()
        winners = {comparator.compare(results).wave_id for _ in range(10)}
        assert winners == {"w0"}

    def test_missing_quality_score_defaults_to_zero(self) -> None:
        no_score = WaveResult(wave_id="w0", task_id="t", output="x")
        scored = make_result("w1", 0.1)
        assert QualityComparator().compare([no_score, scored]).wave_id == "w1"

    def test_empty_results_raise(self) -> None:
        with pytest.raises(WaveEnsembleError):
            QualityComparator().compare([])

    @pytest.mark.asyncio
    async def test_llm_judge_is_a_stub(self) -> None:
        with pytest.raises(NotImplementedError):
            await LLMJudgeComparator().compare([make_result("w0", 0.1)])


def test_existing_plan_api_unchanged() -> None:
    waves = SuperPlanner().plan()
    assert len(waves) > 1


def test_a_wave_must_name_an_agent() -> None:
    with pytest.raises(WaveEnsembleError, match="wave w0 names no agent"):
        Wave(id="w0", agent_ids=[])
    wave = Wave(id="w0", agent_ids=["a1"])
    assert wave.agent_ids == ["a1"]


def test_planning_defaults_and_protocols() -> None:
    wave = Wave(id="w0", agent_ids=["a1"])
    assert wave.timeout_ms == 30_000
    assert wave.priority == 0
    assert WaveResult(wave_id="w0", task_id="t0").quality_score == 0.0
    config = SuperPlannerConfig()
    assert config.max_waves == 3
    assert config.timeout_ms == 60_000
    assert isinstance(MultiStrategyExpander(), WaveExpander)
    assert isinstance(QualityComparator(), ResultComparator)
    assert isinstance(LLMJudgeComparator(), AsyncResultComparator)
    signature = inspect.signature(MultiStrategyExpander.__init__)
    assert signature.parameters["timeout_ms"].kind is inspect.Parameter.KEYWORD_ONLY
