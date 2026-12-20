from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

import maistro_evolve.benchmarks.terminalbench as terminalbench_module
from maistro_evolve.benchmarks.executable_terminal import HOLDOUT_TASKS, TRAINING_TASKS
from maistro_evolve.benchmarks.terminalbench import run_terminalbench

from .conftest import make_genome

# The underlying engine (initial_files/expected_files verification, action
# language parsing, untrusted-data handling) is exercised directly and
# thoroughly in tests/test_executable_terminal.py. These tests only cover
# run_terminalbench's wiring: prompt building, llm_call plumbing, and result
# aggregation into an EvalResult.

_GOOD_PLAN = json.dumps(
    [
        {"op": "copy", "src": "template.ini", "dst": "config/prod.ini"},
        {"op": "replace", "path": "config/prod.ini", "old": "PORT=8080", "new": "PORT=80"},
        {"op": "replace", "path": "config/prod.ini", "old": "MODE=dev", "new": "MODE=prod"},
    ]
)


class TestRunTerminalbench:
    async def test_llm_call_none_raises(self) -> None:
        genome = make_genome()
        with pytest.raises(ValueError, match="requires an llm_call"):
            await run_terminalbench(genome, None)

    async def test_scores_training_and_holdout_splits_separately(self) -> None:
        """The default task set is train+holdout, and each split is reported.

        The holdout is deliberately NOT withheld from the headline score (3
        training tasks is too thin a fitness signal), so what this asserts is
        observability: the two splits are averaged separately in metadata so
        train-up/holdout-flat divergence is visible instead of averaged away.
        """
        assert len(TRAINING_TASKS) == 3
        assert len(HOLDOUT_TASKS) == 3
        genome = make_genome()

        async def llm_call(messages: Any, **kwargs: Any) -> str:
            # Solves TRAINING_TASKS[0] only; every other task fails. Which tasks
            # pass doesn't matter here — the point is that the per-split means
            # and the combined mean stay consistent with each other.
            return _GOOD_PLAN

        result = await run_terminalbench(genome, llm_call)
        assert result.metadata["total_samples"] == 6
        assert result.metadata["split"] == "combined"
        assert result.metadata["train_samples"] == 3
        assert result.metadata["holdout_samples"] == 3
        assert result.metadata["errors"] == 0
        train = result.metadata["train_score"]
        holdout = result.metadata["holdout_score"]
        assert train is not None and holdout is not None
        # The combined score is the sample-weighted mean of the two splits.
        assert result.score == pytest.approx((train * 3 + holdout * 3) / 6, abs=1e-4)
        assert result.metadata["generalization_gap"] == pytest.approx(train - holdout, abs=1e-4)
        # Every recorded failure is attributed to a split.
        for failure in result.metadata["failures"]:
            assert failure["split"] in {"train", "holdout"}

    async def test_single_split_subset_reports_the_other_split_as_absent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(terminalbench_module, "_TASKS", TRAINING_TASKS[:1])
        genome = make_genome()

        async def llm_call(messages: Any, **kwargs: Any) -> str:
            return _GOOD_PLAN

        result = await run_terminalbench(genome, llm_call)
        assert result.metadata["total_samples"] == 1
        assert result.metadata["train_samples"] == 1
        assert result.metadata["holdout_samples"] == 0
        assert result.metadata["train_score"] == result.score
        # No holdout ran, so there is no holdout score and no gap to report —
        # not a zero, which would read as "the holdout failed".
        assert result.metadata["holdout_score"] is None
        assert result.metadata["generalization_gap"] is None

    async def test_holdout_only_subset_is_attributed_to_the_holdout_split(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(terminalbench_module, "_TASKS", HOLDOUT_TASKS[:1])
        genome = make_genome()

        async def llm_call(messages: Any, **kwargs: Any) -> str:
            return _GOOD_PLAN

        result = await run_terminalbench(genome, llm_call)
        assert result.metadata["holdout_samples"] == 1
        assert result.metadata["train_samples"] == 0
        assert result.metadata["holdout_score"] == result.score
        assert result.metadata["train_score"] is None

    async def test_correct_plan_passes_and_is_scored_via_real_verification(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(terminalbench_module, "_TASKS", TRAINING_TASKS[:1])
        genome = make_genome()

        async def llm_call(messages: Any, **kwargs: Any) -> str:
            return _GOOD_PLAN

        result = await run_terminalbench(genome, llm_call)
        assert result.benchmark == "proxy_terminalbench"
        assert result.samples_evaluated == 1
        assert result.score == 1.0
        assert result.cost_usd > 0.0
        assert result.metadata["fidelity"] == "proxy"
        assert result.metadata["check"] == "verified_filesystem_state"
        assert result.metadata["failures"] == []

    async def test_wrong_plan_fails_with_mismatch_recorded(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(terminalbench_module, "_TASKS", TRAINING_TASKS[:1])
        genome = make_genome()

        async def llm_call(messages: Any, **kwargs: Any) -> str:
            # Does nothing — expected_files never get created.
            return json.dumps([])

        result = await run_terminalbench(genome, llm_call)
        assert result.samples_evaluated == 1
        assert result.score == 0.0
        assert len(result.metadata["failures"]) == 1
        assert result.metadata["failures"][0]["id"] == TRAINING_TASKS[0].id
        assert result.metadata["failures"][0]["mismatches"]

    async def test_prompt_includes_action_language_and_instruction(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(terminalbench_module, "_TASKS", TRAINING_TASKS[:1])
        genome = make_genome()
        captured: dict[str, Any] = {}

        async def llm_call(messages: Any, **kwargs: Any) -> str:
            captured["messages"] = messages
            return _GOOD_PLAN

        await run_terminalbench(genome, llm_call)
        user_content = captured["messages"][-1]["content"]
        assert "Return a JSON array of actions" in user_content
        assert TRAINING_TASKS[0].instruction in user_content

    async def test_llm_call_exception_increments_evaluated_without_score(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(terminalbench_module, "_TASKS", TRAINING_TASKS[:1])
        genome = make_genome()

        async def failing_llm_call(messages: Any, **kwargs: Any) -> str:
            raise RuntimeError("network down")

        result = await run_terminalbench(genome, failing_llm_call)
        assert result.samples_evaluated == 1
        assert result.score == 0.0
        assert result.cost_usd == 0.0
        # A gateway error scores 0.0 exactly like a genuine failure, so the only
        # way to tell "the model was wrong" from "the call never happened" is
        # this counter. Without it a degraded gateway reads as a regression.
        assert result.metadata["errors"] == 1
        assert result.metadata["failures"][0]["error"].startswith("error: ")

    async def test_llm_call_receives_model_config_kwargs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(terminalbench_module, "_TASKS", TRAINING_TASKS[:1])
        genome = make_genome(temperature=0.42, max_tokens=777)
        seen: dict[str, Any] = {}

        async def llm_call(messages: Any, temperature: float = 0.1, max_tokens: int = 1024) -> str:
            seen["temperature"] = temperature
            seen["max_tokens"] = max_tokens
            return _GOOD_PLAN

        await run_terminalbench(genome, llm_call)
        assert seen == {"temperature": 0.42, "max_tokens": 777}

    async def test_terminalbench_mutation_contracts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        genome = make_genome()

        # L107: empty task list -> evaluated=0 must not ZeroDivisionError (kills max(evaluated, 0))
        monkeypatch.setattr(terminalbench_module, "_TASKS", [])

        async def noop_llm(messages: Any, **kwargs: Any) -> str:
            return _GOOD_PLAN

        empty_res = await run_terminalbench(genome, noop_llm)
        assert empty_res.score == 0.0
        assert empty_res.samples_evaluated == 0

        # L82, L83, L85, L108, L126: empty build_model_config defaults (temperature=0.1, max_tokens=1024),
        # exact cost 0.001, and deterministic monotonic delta 1.23456 -> 1.235
        monkeypatch.setattr(terminalbench_module, "build_model_config", lambda _g: {})
        monkeypatch.setattr(terminalbench_module, "_TASKS", TRAINING_TASKS[:1])
        seen_kwargs: list[dict[str, Any]] = []
        ticks = iter([100.0, 201.23456])
        orig_time = terminalbench_module.time
        monkeypatch.setattr(
            terminalbench_module, "time", SimpleNamespace(monotonic=lambda: next(ticks))
        )

        async def spying_llm(messages: Any, **kwargs: Any) -> str:
            seen_kwargs.append(kwargs)
            return _GOOD_PLAN

        one_res = await run_terminalbench(genome, spying_llm)
        monkeypatch.setattr(terminalbench_module, "time", orig_time)
        assert seen_kwargs == [{"temperature": 0.1, "max_tokens": 1024}]
        assert one_res.cost_usd == 0.001
        assert one_res.duration_seconds == 101.235

        # L91 (len(failures) < 5): 7 failing non-exception tasks -> EXACTLY 5 failures recorded
        seven_tasks = list(TRAINING_TASKS) + list(HOLDOUT_TASKS) + [TRAINING_TASKS[0]]
        monkeypatch.setattr(terminalbench_module, "_TASKS", seven_tasks)

        async def always_wrong(messages: Any, **kwargs: Any) -> str:
            return json.dumps([])

        fail_res = await run_terminalbench(genome, always_wrong)
        assert len(fail_res.metadata["failures"]) == 5

        # L103 (splits[split][1] += 1) + L104 (len(failures) < 5 on exception path):
        # 7 raising tasks -> train_samples == 4, holdout_samples == 3, train_score == 0.0 (not >0!), failures == 5
        async def always_raise(messages: Any, **kwargs: Any) -> str:
            raise RuntimeError("boom")

        err_res = await run_terminalbench(genome, always_raise)
        assert err_res.metadata["train_samples"] == 4
        assert err_res.metadata["holdout_samples"] == 3
        assert err_res.metadata["train_score"] == 0.0
        assert err_res.metadata["holdout_score"] == 0.0
        assert len(err_res.metadata["failures"]) == 5

        # L112 (round(..., 4) vs 5), L117 (train_score - holdout_score vs +), L124 (score round(..., 4) vs 5):
        # 3 train tasks (1 passes -> 1/3 = 0.3333) + 3 holdout tasks (2 pass? mock evaluate -> 2/3 = 0.6667 -> combined 3/6?
        # Better: 3 train (1 pass = 0.3333) + 3 holdout (1 pass = 0.3333) gives gap=0 -> use 3 train (2 pass = 0.6667) + 3 holdout (1 pass = 0.3333)!
        # Wait: combined = 3/6 = 0.5; use 3 train (1 pass = 0.3333) + 1 holdout (0 pass? no, 0.3333 - 0 == 0.3333 + 0!).
        # Use 3 train (2 pass = 0.6667) + 2 holdout (1 pass = 0.5) -> combined 3/5 = 0.6;
        # Best: 3 train (2 pass -> 0.6667) + 3 holdout (0.2 -> 1/3 = 0.3333 -> gap = 0.3334 != 1.0) AND 1 extra holdout (0 -> 1/4=0.25) -> combined 3/7 = 0.4286!
        seven_split = list(TRAINING_TASKS) + list(HOLDOUT_TASKS) + [HOLDOUT_TASKS[0]]
        monkeypatch.setattr(terminalbench_module, "_TASKS", seven_split)
        call_idx = 0

        class _EvalRes:
            def __init__(self, score: float) -> None:
                self.score = score
                self.passed = score >= 1.0
                self.error = None
                self.mismatches: list[str] = []

        # train scores: 1, 1, 0 -> 2/3 = 0.6667; holdout scores: 1, 0, 0, 0 -> 1/4 = 0.25;
        # combined: 3/7 = 0.4286; gap = 0.6667 - 0.25 = 0.4167 (vs + = 0.9167!)
        scores = [1.0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.0]

        def fake_eval(_task: Any, _resp: str) -> _EvalRes:
            nonlocal call_idx
            s = scores[call_idx]
            call_idx += 1
            return _EvalRes(s)

        monkeypatch.setattr(
            terminalbench_module, "evaluate_executable_terminal_response", fake_eval
        )
        split_res = await run_terminalbench(genome, always_wrong)
        assert split_res.metadata["train_score"] == 0.6667
        assert split_res.metadata["holdout_score"] == 0.25
        assert split_res.metadata["generalization_gap"] == 0.4167
        assert split_res.score == 0.4286
