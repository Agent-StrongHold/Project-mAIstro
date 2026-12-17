"""Tests for the SuperPlanner wave ensemble (SPEC-070226-b624 / ADR-071)."""

from __future__ import annotations

import asyncio
import inspect
from datetime import UTC, datetime
from typing import Any

import pytest

from maistro.graph.strategy import NodeStrategy
from maistro.graph.types import GraphBlackboard, GraphTask
from maistro.orchestrator.planner import SuperPlanner
from maistro.orchestrator.waves.ensemble import (
    EVENT_RECOVERY_RESUMED,
    EVENT_WAVE_COMPLETED,
    EVENT_WAVE_FAILED,
    EVENT_WAVE_STARTED,
    EVENT_WAVES_COMPARED,
    EVENT_WAVES_PLANNED,
    STATE_WAVES_COMPLETE,
    STATE_WAVES_PLANNED,
    AsyncResultComparator,
    CheckpointStore,
    InMemoryCheckpointStore,
    LLMJudgeComparator,
    MultiStrategyExpander,
    QualityComparator,
    ResultComparator,
    SuperPlannerConfig,
    Wave,
    WaveEnsembleError,
    WaveEnsembleOutput,
    WaveEnsembleStrategy,
    WaveExpander,
    WaveOrchestrator,
    WaveResult,
    WaveTask,
    _result_from_payload,
    task_to_wave_task,
)
from maistro.tasks.checkpoint import CheckpointKind, TaskCheckpoint


def make_task(task_id: str = "task-1") -> WaveTask:
    return WaveTask(id=task_id, description="solve it", context={"shared": {"k": "v"}})


def make_result(wave_id: str, score: float, task_id: str = "task-1") -> WaveResult:
    return WaveResult(
        wave_id=wave_id,
        task_id=task_id,
        output=f"output-{wave_id}",
        metadata={"quality_score": score},
    )


class Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    def names(self) -> list[str]:
        return [name for name, _ in self.events]


async def echo_runner(wave: Wave, task: WaveTask) -> WaveResult:
    return WaveResult(
        wave_id=wave.id,
        task_id=task.id,
        output=f"{wave.context.get('reasoning_strategy')}:{task.description}",
        metadata={"quality_score": 0.5},
    )


# ---------------------------------------------------------------------------
# MultiStrategyExpander
# ---------------------------------------------------------------------------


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
        # Mutating one wave's context must not leak into siblings or the task.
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


# ---------------------------------------------------------------------------
# QualityComparator
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# WaveOrchestrator execution
# ---------------------------------------------------------------------------


class TestWaveExecution:
    @pytest.mark.asyncio
    async def test_single_wave_baseline_equivalence(self) -> None:
        """One wave with one agent returns exactly what the agent alone returns."""
        task = make_task()
        wave = Wave(id="wave_0", agent_ids=["agent_chain_of_thought"], context=dict(task.context))
        wave.context["reasoning_strategy"] = "chain_of_thought"
        baseline = await echo_runner(wave, task)

        orchestrator = WaveOrchestrator(
            echo_runner,
            expander=MultiStrategyExpander(("chain_of_thought",)),
            config=SuperPlannerConfig(max_waves=1),
        )
        best = await orchestrator.execute(task)
        assert best.wave_id == "wave_0"
        assert best.output == baseline.output
        assert best.quality_score == baseline.quality_score

    @pytest.mark.asyncio
    async def test_returns_single_best_result(self) -> None:
        scores = {"wave_0": 0.1, "wave_1": 0.9, "wave_2": 0.4}

        async def runner(wave: Wave, task: WaveTask) -> WaveResult:
            return make_result(wave.id, scores[wave.id], task.id)

        best = await WaveOrchestrator(runner).execute(make_task())
        assert best.wave_id == "wave_1"

    @pytest.mark.asyncio
    async def test_waves_run_concurrently_with_isolated_contexts(self) -> None:
        seen: list[dict[str, Any]] = []

        async def runner(wave: Wave, task: WaveTask) -> WaveResult:
            wave.context["scribble"] = wave.id  # mutate own context only
            await asyncio.sleep(0)
            seen.append(wave.context)
            return make_result(wave.id, 0.5, task.id)

        await WaveOrchestrator(runner).execute(make_task())
        assert len(seen) == 3
        assert len({id(ctx["shared"]) for ctx in seen}) == 3  # distinct objects
        assert sorted(ctx["scribble"] for ctx in seen) == ["wave_0", "wave_1", "wave_2"]

    @pytest.mark.asyncio
    async def test_timeout_of_one_wave_does_not_kill_others(self) -> None:
        async def runner(wave: Wave, task: WaveTask) -> WaveResult:
            if wave.context["reasoning_strategy"] == "tree_of_thought":
                await asyncio.sleep(30)  # will hit the per-wave timeout
            return make_result(wave.id, 0.5, task.id)

        recorder = Recorder()
        orchestrator = WaveOrchestrator(
            runner,
            expander=MultiStrategyExpander(timeout_ms=50),
            emit=recorder,
        )
        best = await orchestrator.execute(make_task())
        assert best.wave_id in {"wave_0", "wave_2"}
        failed = [f for n, f in recorder.events if n == EVENT_WAVE_FAILED]
        assert len(failed) == 1 and failed[0]["error"] == "timeout"
        completed = [f for n, f in recorder.events if n == EVENT_WAVE_COMPLETED]
        assert len(completed) == 2

    @pytest.mark.asyncio
    async def test_exception_in_one_wave_does_not_kill_others(self) -> None:
        async def runner(wave: Wave, task: WaveTask) -> WaveResult:
            if wave.id == "wave_0":
                raise RuntimeError("boom")
            return make_result(wave.id, 0.5, task.id)

        best = await WaveOrchestrator(runner).execute(make_task())
        assert best.wave_id in {"wave_1", "wave_2"}

    @pytest.mark.asyncio
    async def test_all_waves_failed_raises(self) -> None:
        async def runner(wave: Wave, task: WaveTask) -> WaveResult:
            raise RuntimeError("boom")

        with pytest.raises(WaveEnsembleError, match="all waves failed"):
            await WaveOrchestrator(runner).execute(make_task())

    @pytest.mark.asyncio
    async def test_event_sequence(self) -> None:
        recorder = Recorder()
        await WaveOrchestrator(echo_runner, emit=recorder).execute(make_task())
        names = recorder.names()
        assert names[0] == EVENT_WAVES_PLANNED
        assert names[-1] == EVENT_WAVES_COMPARED
        assert names.count(EVENT_WAVE_STARTED) == 3
        assert names.count(EVENT_WAVE_COMPLETED) == 3
        planned = recorder.events[0][1]
        assert planned == {"task_id": "task-1", "wave_count": 3}
        compared = recorder.events[-1][1]
        assert compared["winner"] == "wave_0" and compared["task_id"] == "task-1"


# ---------------------------------------------------------------------------
# Checkpointing + crash recovery (ADR-056)
# ---------------------------------------------------------------------------


class TestCheckpointRecovery:
    @pytest.mark.asyncio
    async def test_checkpoints_written_before_and_after(self) -> None:
        store = InMemoryCheckpointStore()
        await WaveOrchestrator(echo_runner, checkpoint_store=store).execute(make_task())
        checkpoints = await store.load("task-1")
        assert [c.kind for c in checkpoints] == [
            CheckpointKind.WAVE_FAN_OUT,
            CheckpointKind.WAVE_COMPLETED,
        ]
        assert checkpoints[0].payload["state"] == STATE_WAVES_PLANNED
        assert checkpoints[0].payload["wave_ids"] == ["wave_0", "wave_1", "wave_2"]
        assert checkpoints[1].payload["state"] == STATE_WAVES_COMPLETE
        assert [c.sequence for c in checkpoints] == [0, 1]

    @pytest.mark.asyncio
    async def test_recovery_skips_rerun_when_waves_complete(self) -> None:
        store = InMemoryCheckpointStore()
        calls: list[str] = []

        async def counting_runner(wave: Wave, task: WaveTask) -> WaveResult:
            calls.append(wave.id)
            return make_result(wave.id, 0.5, task.id)

        orchestrator = WaveOrchestrator(counting_runner, checkpoint_store=store)
        first = await orchestrator.execute(make_task())
        assert len(calls) == 3

        # Simulate a crash + resume: a fresh orchestrator over the same store.
        resumed = WaveOrchestrator(counting_runner, checkpoint_store=store)
        second = await resumed.execute(make_task())
        assert len(calls) == 3  # waves were NOT re-run
        assert second.wave_id == first.wave_id
        assert second.output == first.output

    @pytest.mark.asyncio
    async def test_recovery_reruns_when_only_waves_planned(self) -> None:
        store = InMemoryCheckpointStore()

        async def crashing_runner(wave: Wave, task: WaveTask) -> WaveResult:
            raise asyncio.CancelledError  # crash mid-wave

        crashed = WaveOrchestrator(crashing_runner, checkpoint_store=store)
        with pytest.raises(asyncio.CancelledError):
            await crashed.execute(make_task())
        assert (await store.load("task-1"))[-1].payload["state"] == STATE_WAVES_PLANNED

        calls: list[str] = []

        async def runner(wave: Wave, task: WaveTask) -> WaveResult:
            calls.append(wave.id)
            return make_result(wave.id, 0.5, task.id)

        best = await WaveOrchestrator(runner, checkpoint_store=store).execute(make_task())
        assert len(calls) == 3  # re-ran from waves_planned
        assert best.wave_id == "wave_0"

    @pytest.mark.asyncio
    async def test_restart_strategy_ignores_saved_results(self) -> None:
        store = InMemoryCheckpointStore()
        calls: list[str] = []

        async def runner(wave: Wave, task: WaveTask) -> WaveResult:
            calls.append(wave.id)
            return make_result(wave.id, 0.5, task.id)

        await WaveOrchestrator(runner, checkpoint_store=store).execute(make_task())
        restart = WaveOrchestrator(
            runner,
            checkpoint_store=store,
            config=SuperPlannerConfig(recovery_strategy="restart"),
        )
        await restart.execute(make_task())
        assert len(calls) == 6

    @pytest.mark.asyncio
    async def test_recover_returns_none_without_checkpoint(self) -> None:
        orchestrator = WaveOrchestrator(echo_runner)
        assert await orchestrator.recover("unknown-task") is None


# ---------------------------------------------------------------------------
# SuperPlanner extension
# ---------------------------------------------------------------------------


class TestSuperPlannerEnsemble:
    @pytest.mark.asyncio
    async def test_execute_ensemble(self) -> None:
        recorder = Recorder()
        best = await SuperPlanner().execute_ensemble(make_task(), echo_runner, emit=recorder)
        assert best.wave_id == "wave_0"
        assert EVENT_WAVES_COMPARED in recorder.names()

    def test_build_wave_orchestrator(self) -> None:
        orchestrator = SuperPlanner().build_wave_orchestrator(echo_runner)
        assert isinstance(orchestrator, WaveOrchestrator)

    def test_existing_plan_api_unchanged(self) -> None:
        waves = SuperPlanner().plan()
        assert len(waves) > 1  # legacy template planning still works


# ---------------------------------------------------------------------------
# Graph integration (ADR-062)
# ---------------------------------------------------------------------------


class TestWaveEnsembleStrategy:
    def _strategy(self) -> WaveEnsembleStrategy:
        return WaveEnsembleStrategy(WaveOrchestrator(echo_runner))

    def test_satisfies_node_strategy_protocol(self) -> None:
        strategy = self._strategy()
        assert isinstance(strategy, NodeStrategy)
        assert strategy.output_type is WaveEnsembleOutput

    def test_build_user_prompt_and_scoring(self) -> None:
        strategy = self._strategy()
        task = GraphTask(description="do the thing", workspace="/ws", constraints=["c1"])
        prompt = strategy.build_user_prompt(
            task, GraphBlackboard(task_objective="obj", workspace="ws"), None, None, None
        )
        assert "do the thing" in prompt and "c1" in prompt
        output = WaveEnsembleOutput(winner_wave_id="wave_1", quality_score=0.75)
        assert strategy.score_output(output) == 0.75
        assert strategy.score_output(GraphBlackboard(task_objective="obj", workspace="ws")) == 0.0

    def test_update_blackboard_annotates_winner(self) -> None:
        strategy = self._strategy()
        output = WaveEnsembleOutput(winner_wave_id="wave_1", quality_score=0.75)
        board = strategy.update_blackboard(
            output, GraphBlackboard(task_objective="obj", workspace="ws")
        )
        assert "wave_1" in board.node_annotations["wave_ensemble"]

    @pytest.mark.asyncio
    async def test_run_ensemble_returns_typed_output(self) -> None:
        output = await self._strategy().run_ensemble(make_task())
        assert isinstance(output, WaveEnsembleOutput)
        assert output.winner_wave_id == "wave_0"
        assert output.task_id == "task-1"

    def test_task_to_wave_task(self) -> None:
        task = GraphTask(description="d", workspace="/ws", constraints=["c"])
        wave_task = task_to_wave_task(task)
        assert wave_task.description == "d"
        assert wave_task.context == {"workspace": "/ws", "constraints": ["c"]}


# ---------------------------------------------------------------------------
# Concurrency / load
# ---------------------------------------------------------------------------


class TestConcurrentInvocations:
    @pytest.mark.asyncio
    async def test_ten_concurrent_ensembles_no_context_crossing(self) -> None:
        async def runner(wave: Wave, task: WaveTask) -> WaveResult:
            await asyncio.sleep(0)
            assert wave.context["task_marker"] == task.id  # no cross-task leakage
            return make_result(wave.id, 0.5, task.id)

        async def run_one(i: int) -> WaveResult:
            task = WaveTask(id=f"task-{i}", description="d", context={"task_marker": f"task-{i}"})
            return await WaveOrchestrator(runner).execute(task)

        results = await asyncio.gather(*(run_one(i) for i in range(10)))
        assert [r.task_id for r in results] == [f"task-{i}" for i in range(10)]


async def _assert_ensemble_priority_and_timeouts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # L351 priority ordering: priority 1 BEFORE priority 2 in input -> priority 2 runs FIRST (kills +/none/not)
    run_order: list[str] = []

    class _TwoWaveExpander:
        async def expand(self, task: WaveTask, count: int) -> list[Wave]:
            return [
                Wave(id="low", agent_ids=["a1"], priority=1, timeout_ms=5000),
                Wave(id="high", agent_ids=["a2"], priority=2, timeout_ms=5000),
            ]

    async def _order_runner(wave: Wave, task: WaveTask) -> WaveResult:
        run_order.append(wave.id)
        return make_result(wave.id, 0.8, task.id)

    orch_ord = WaveOrchestrator(_order_runner, expander=_TwoWaveExpander())
    await orch_ord.execute(make_task("t-ord"))
    assert run_order == ["high", "low"]

    # L354 return_exceptions=True survives an exception escaping _run_wave
    orig_run_wave = orch_ord._run_wave

    async def _boom_on_high(wave: Wave, task: WaveTask) -> WaveResult:
        if wave.id == "high":
            raise RuntimeError("escaped")
        return await orig_run_wave(wave, task)

    monkeypatch.setattr(orch_ord, "_run_wave", _boom_on_high)
    res_surv = await orch_ord.execute(make_task("t-surv"))
    assert res_surv.wave_id == "low"

    # L480/L488 _run_wave passes exact wave.timeout_ms / 1000.0 and marks timed_out=True on TimeoutError
    seen_timeouts: list[float | None] = []
    real_wait_for = asyncio.wait_for

    async def _spy_wait_for(coro: Any, timeout: float | None = None) -> Any:
        seen_timeouts.append(timeout)
        return await real_wait_for(coro, timeout=timeout)

    monkeypatch.setattr(asyncio, "wait_for", _spy_wait_for)
    orch_to = WaveOrchestrator(echo_runner)
    await orch_to._run_wave(Wave(id="wt", agent_ids=["a1"], timeout_ms=5000), make_task("t"))
    assert seen_timeouts[-1] == pytest.approx(5.0)


@pytest.mark.asyncio
async def test_ensemble_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    # L114/L115/L135/L145/L288/L289/L296/L549/L551 exact dataclass & model defaults
    w0 = Wave(id="w0", agent_ids=["a1"])
    assert w0.timeout_ms == 30_000
    assert w0.priority == 0
    assert WaveResult(wave_id="w0", task_id="t0").quality_score == 0.0
    assert _result_from_payload({"wave_id": "w0", "task_id": "t0"}).timed_out is False

    cfg0 = SuperPlannerConfig()
    assert cfg0.max_waves == 3
    assert cfg0.timeout_ms == 60_000
    assert cfg0.max_recovery_attempts == 3

    out0 = WaveEnsembleOutput()
    assert out0.quality_score == 0.0
    assert out0.wave_count == 0

    # L154/L205/L224/L247 @runtime_checkable protocols
    assert isinstance(MultiStrategyExpander(), WaveExpander)
    assert isinstance(QualityComparator(), ResultComparator)
    assert isinstance(LLMJudgeComparator(), AsyncResultComparator)
    assert isinstance(InMemoryCheckpointStore(), CheckpointStore)

    # L177/L178/L313/L502 keyword-only parameters + defaults
    exp_sig = inspect.signature(MultiStrategyExpander.__init__)
    assert exp_sig.parameters["timeout_ms"].kind is inspect.Parameter.KEYWORD_ONLY
    assert exp_sig.parameters["timeout_ms"].default == 30_000
    assert (
        inspect.signature(WaveOrchestrator.__init__).parameters["expander"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    cmp_sig = inspect.signature(WaveOrchestrator._compare)
    assert cmp_sig.parameters["recovered"].kind is inspect.Parameter.KEYWORD_ONLY
    assert cmp_sig.parameters["recovered"].default is False

    # L619 task_to_wave_task id length == 12
    wt = task_to_wave_task(GraphTask(description="d", workspace="/ws"))
    assert len(wt.id) == 12

    # L334 recovery_strategy exact == "resume" (non-interned resumes; "zzz_other" > "resume" does NOT)
    store = InMemoryCheckpointStore()
    task_res = make_task("t-res")
    done_payload = {
        "state": "".join(["waves_", "complete"]),
        "results": [
            {
                "wave_id": "w-prev",
                "task_id": "t-res",
                "output": "cached",
                "metadata": {"quality_score": 0.9},
            }
        ],
    }
    await store.save(
        TaskCheckpoint(
            task_id="t-res",
            sequence=0,
            kind=CheckpointKind.WAVE_COMPLETED,
            payload=done_payload,
            recipe_version=cfg0.recipe_version,
            code_registry_version=cfg0.code_registry_version,
            created_at=datetime.now(UTC),
        )
    )
    events: list[tuple[str, dict[str, Any]]] = []
    orch_res = WaveOrchestrator(
        echo_runner,
        config=SuperPlannerConfig(recovery_strategy="".join(["res", "ume"])),
        checkpoint_store=store,
        emit=lambda ev, **kw: events.append((ev, dict(kw))),
    )
    res_rec = await orch_res.execute(task_res)
    assert res_rec.wave_id == "w-prev"
    assert any(ev == EVENT_RECOVERY_RESUMED and kw.get("complete") is True for ev, kw in events)
    assert any(ev == EVENT_WAVES_COMPARED and kw.get("recovered") is True for ev, kw in events)

    # recovery_strategy > "resume" ("zzz") skips recovery and runs fresh
    orch_no_res = WaveOrchestrator(
        echo_runner,
        config=SuperPlannerConfig(recovery_strategy="zzz"),
        checkpoint_store=store,
    )
    res_fresh = await orch_no_res.execute(task_res)
    assert res_fresh.wave_id == "wave_0"

    # L411/L424 checkpoint with state < "waves_complete" ("aaa_partial") emits complete=False and runs fresh
    store_part = InMemoryCheckpointStore()
    await store_part.save(
        TaskCheckpoint(
            task_id="t-part",
            sequence=0,
            kind=CheckpointKind.WAVE_FAN_OUT,
            payload={"state": "aaa_partial"},
            recipe_version=cfg0.recipe_version,
            code_registry_version=cfg0.code_registry_version,
            created_at=datetime.now(UTC),
        )
    )
    part_events: list[tuple[str, dict[str, Any]]] = []
    orch_part = WaveOrchestrator(
        echo_runner,
        checkpoint_store=store_part,
        emit=lambda ev, **kw: part_events.append((ev, dict(kw))),
    )
    await orch_part.execute(make_task("t-part"))
    assert any(
        ev == EVENT_RECOVERY_RESUMED and kw.get("complete") is False for ev, kw in part_events
    )

    # L460/L461/L467/L469 _quarantine_reason with APPROVAL_GATE_ANSWERED (< RECOVERY_ATTEMPTED)
    # and WAVE_COMPLETED (> RECOVERY_ATTEMPTED)
    orch_q = WaveOrchestrator(echo_runner, config=SuperPlannerConfig(max_recovery_attempts=2))
    now = datetime.now(UTC)

    def _cp(seq: int, kind: CheckpointKind) -> TaskCheckpoint:
        return TaskCheckpoint(
            task_id="tq",
            sequence=seq,
            kind=kind,
            payload={},
            recipe_version=cfg0.recipe_version,
            code_registry_version=cfg0.code_registry_version,
            created_at=now,
        )

    assert (
        orch_q._quarantine_reason(
            (_cp(0, CheckpointKind.APPROVAL_GATE_ANSWERED), _cp(1, CheckpointKind.WAVE_COMPLETED))
        )
        is None
    )
    assert (
        orch_q._quarantine_reason(
            (
                _cp(0, CheckpointKind.APPROVAL_GATE_ANSWERED),
                _cp(1, CheckpointKind.RECOVERY_ATTEMPTED),
                _cp(2, CheckpointKind.WAVE_COMPLETED),
            )
        )
        is None
    )
    reason = orch_q._quarantine_reason(
        (
            _cp(0, CheckpointKind.RECOVERY_ATTEMPTED),
            _cp(1, CheckpointKind.RECOVERY_ATTEMPTED),
        )
    )
    assert reason is not None and "2 time(s)" in reason

    # L351 priority ordering: priority 1 BEFORE priority 2 in input -> priority 2 runs FIRST (kills +/none/not)
    run_order: list[str] = []

    class _TwoWaveExpander:
        async def expand(self, task: WaveTask, count: int) -> list[Wave]:
            return [
                Wave(id="low", agent_ids=["a1"], priority=1, timeout_ms=5000),
                Wave(id="high", agent_ids=["a2"], priority=2, timeout_ms=5000),
            ]

    async def _order_runner(wave: Wave, task: WaveTask) -> WaveResult:
        run_order.append(wave.id)
        return make_result(wave.id, 0.8, task.id)

    orch_ord = WaveOrchestrator(_order_runner, expander=_TwoWaveExpander())
    await orch_ord.execute(make_task("t-ord"))
    assert run_order == ["high", "low"]

    # L354 return_exceptions=True survives an exception escaping _run_wave
    orig_run_wave = orch_ord._run_wave

    async def _boom_on_high(wave: Wave, task: WaveTask) -> WaveResult:
        if wave.id == "high":
            raise RuntimeError("escaped")
        return await orig_run_wave(wave, task)

    monkeypatch.setattr(orch_ord, "_run_wave", _boom_on_high)
    res_surv = await orch_ord.execute(make_task("t-surv"))
    assert res_surv.wave_id == "low"

    # L480/L488 _run_wave passes exact wave.timeout_ms / 1000.0 and marks timed_out=True on TimeoutError
    seen_timeouts: list[float | None] = []
    real_wait_for = asyncio.wait_for

    async def _spy_wait_for(coro: Any, timeout: float | None = None) -> Any:
        seen_timeouts.append(timeout)
        return await real_wait_for(coro, timeout=timeout)

    monkeypatch.setattr(asyncio, "wait_for", _spy_wait_for)
    orch_to = WaveOrchestrator(echo_runner)
    await orch_to._run_wave(Wave(id="wt", agent_ids=["a1"], timeout_ms=5000), make_task("t"))
    assert seen_timeouts[-1] == pytest.approx(5.0)

    async def _slow_runner(wave: Wave, task: WaveTask) -> WaveResult:
        await asyncio.sleep(1.0)
        return make_result(wave.id, 1.0, task.id)

    orch_slow = WaveOrchestrator(_slow_runner)
    r_to = await orch_slow._run_wave(
        Wave(id="wt2", agent_ids=["a1"], timeout_ms=10), make_task("t")
    )
    assert r_to.timed_out is True

    # L522 _checkpoint uses len(store.load()) for non-InMemoryCheckpointStore
    class _CustomStore:
        def __init__(self) -> None:
            self.saved: list[TaskCheckpoint] = []

        async def save(self, cp: TaskCheckpoint) -> None:
            self.saved.append(cp)

        async def load(self, task_id: str) -> tuple[TaskCheckpoint, ...]:
            return tuple(c for c in self.saved if c.task_id == task_id)

    cstore = _CustomStore()
    orch_cs = WaveOrchestrator(echo_runner, checkpoint_store=cstore)
    await orch_cs._checkpoint("t-cs", CheckpointKind.WAVE_FAN_OUT, {"a": 1})
    await orch_cs._checkpoint("t-cs", CheckpointKind.WAVE_COMPLETED, {"b": 2})
    assert [c.sequence for c in cstore.saved] == [0, 1]

    # L576/L577 WaveEnsembleStrategy.run_ensemble with None output -> "" and missing wave_count -> 0
    async def _none_runner(wave: Wave, task: WaveTask) -> WaveResult:
        return WaveResult(
            wave_id=wave.id, task_id=task.id, output=None, metadata={"quality_score": 0.5}
        )

    strat_none = WaveEnsembleStrategy(WaveOrchestrator(_none_runner))
    ens_out = await strat_none.run_ensemble(make_task("t-none"))
    assert ens_out.output == ""
    assert ens_out.wave_count == 0

    # L461 _quarantine_reason with max_recovery_attempts=1 and attempts==1 MUST quarantine (kills attempts == 1)
    orch_q1 = WaveOrchestrator(echo_runner, config=SuperPlannerConfig(max_recovery_attempts=1))
    reason_q1 = orch_q1._quarantine_reason((_cp(0, CheckpointKind.RECOVERY_ATTEMPTED),))
    assert reason_q1 is not None and "recovered 1 time(s)" in reason_q1
