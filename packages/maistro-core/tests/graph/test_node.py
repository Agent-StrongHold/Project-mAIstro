"""Tests for maistro.graph.node — async node execution engine."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from maistro.graph import node as node_mod
from maistro.graph.events import GraphEvent
from maistro.graph.node import (
    BeamCandidate,
    IterationBudget,
    NodeRun,
    _blackboard_prefix,
    _build_system_prompt,
    _coerce_int,
    _normalize_llm_result,
    _read_usage,
    _strip_json_block,
    _to_agent_role,
)
from maistro.graph.phases import NodePhase
from maistro.graph.strategy import PlannerStrategy
from maistro.graph.types import (
    JSON_OUTPUT_SCHEMAS,
    AgentRole,
    GraphBlackboard,
    NodeConfig,
    PlanOutput,
    ScoutContext,
    ToolEvaluation,
)
from maistro.resilience.backoff import BackoffConfig

# --- module-level helpers ----------------------------------------------------


class TestStripJsonBlock:
    def test_extracts_fenced_json(self) -> None:
        assert _strip_json_block('```json\n{"a": 1}\n```') == '{"a": 1}'

    def test_no_fence_returns_stripped_text(self) -> None:
        assert _strip_json_block('  {"a": 1}  ') == '{"a": 1}'


class TestCoerceInt:
    def test_valid_int_string(self) -> None:
        assert _coerce_int("5") == 5

    def test_negative_clamped_to_zero(self) -> None:
        assert _coerce_int(-5) == 0

    def test_non_numeric_returns_zero(self) -> None:
        assert _coerce_int("not-a-number") == 0

    def test_none_returns_zero(self) -> None:
        assert _coerce_int(None) == 0


class TestReadUsage:
    def test_none_usage_returns_zero_zero(self) -> None:
        assert _read_usage(None) == (0, 0)

    def test_dict_usage_openai_shape(self) -> None:
        assert _read_usage({"prompt_tokens": 10, "completion_tokens": 20}) == (10, 20)

    def test_dict_usage_anthropic_shape(self) -> None:
        assert _read_usage({"input_tokens": 3, "output_tokens": 7}) == (3, 7)

    def test_dict_usage_missing_keys_returns_zero(self) -> None:
        assert _read_usage({"unrelated": 1}) == (0, 0)

    def test_object_usage_with_attributes(self) -> None:
        class Usage:
            tokens_in = 4
            tokens_out = 9

        assert _read_usage(Usage()) == (4, 9)

    def test_object_usage_missing_attributes_returns_zero(self) -> None:
        class Empty:
            pass

        assert _read_usage(Empty()) == (0, 0)


class TestNormalizeLlmResult:
    def test_plain_string(self) -> None:
        assert _normalize_llm_result("hello") == ("hello", 0, 0)

    def test_two_tuple_with_usage(self) -> None:
        result = ("hi", {"prompt_tokens": 1, "completion_tokens": 2})
        assert _normalize_llm_result(result) == ("hi", 1, 2)

    def test_dict_with_text_and_usage(self) -> None:
        result = {"text": "abc", "usage": {"input_tokens": 5, "output_tokens": 6}}
        assert _normalize_llm_result(result) == ("abc", 5, 6)

    def test_dict_with_content_fallback(self) -> None:
        result = {"content": "xyz"}
        assert _normalize_llm_result(result) == ("xyz", 0, 0)

    def test_object_with_text_attr(self) -> None:
        class Obj:
            text = "obj-text"
            usage = None

        assert _normalize_llm_result(Obj()) == ("obj-text", 0, 0)

    def test_object_with_content_attr_fallback(self) -> None:
        class Obj:
            text = None
            content = "obj-content"
            usage = None

        assert _normalize_llm_result(Obj()) == ("obj-content", 0, 0)


class TestToAgentRole:
    def test_already_agent_role_returns_unchanged(self) -> None:
        assert _to_agent_role(AgentRole.PLANNER) is AgentRole.PLANNER

    def test_valid_string_coerces(self) -> None:
        assert _to_agent_role("coder") is AgentRole.CODER

    def test_unknown_string_returns_none(self) -> None:
        assert _to_agent_role("totally-arbitrary-kind") is None


class TestBuildSystemPrompt:
    def test_uses_node_config_system_prompt_when_present(self) -> None:
        cfg = NodeConfig(role=AgentRole.PLANNER, system_prompt="custom prompt")
        prompt = _build_system_prompt(AgentRole.PLANNER, cfg)
        assert prompt.startswith("custom prompt")

    def test_falls_back_to_default_for_known_role(self) -> None:
        prompt = _build_system_prompt(AgentRole.PLANNER, None)
        assert "planner" in prompt.lower()

    def test_unknown_role_string_returns_empty_base(self) -> None:
        prompt = _build_system_prompt("arbitrary-kind", None)
        assert prompt == ""


class TestBlackboardPrefix:
    def test_none_blackboard_returns_empty_string(self) -> None:
        assert _blackboard_prefix(AgentRole.PLANNER, None) == ""

    def test_objective_only_returns_empty_string(self) -> None:
        bb = GraphBlackboard(task_objective="do thing", workspace="/ws")
        assert _blackboard_prefix(AgentRole.PLANNER, bb) == ""

    def test_scout_context_renders_relevant_files_and_patterns(self) -> None:
        bb = GraphBlackboard(
            task_objective="do thing",
            workspace="/ws",
            scout_context=ScoutContext(
                relevant_files=[f"f{i}.py" for i in range(15)],
                patterns="use repository pattern",
                similar_implementations=[f"impl{i}" for i in range(8)],
                raw_findings="found stuff",
            ),
        )
        prefix = _blackboard_prefix(AgentRole.PLANNER, bb)
        assert "Relevant files" in prefix
        assert "Patterns to follow" in prefix
        assert "Similar existing implementations" in prefix
        assert "Scout summary" in prefix

    def test_tool_evaluation_only_rendered_for_reviewer_role(self) -> None:
        te = ToolEvaluation(tests_passed=3, tests_failed=1, test_output="output here")
        bb = GraphBlackboard(task_objective="x", workspace="/ws", tool_evaluation=te)

        reviewer_prefix = _blackboard_prefix(AgentRole.REVIEWER, bb)
        assert "Sandbox Results" in reviewer_prefix

        planner_prefix = _blackboard_prefix(AgentRole.PLANNER, bb)
        assert "Sandbox Results" not in planner_prefix

    def test_node_annotation_rendered(self) -> None:
        bb = GraphBlackboard(
            task_objective="x",
            workspace="/ws",
            node_annotations={"planner": "focus on edge cases"},
        )
        prefix = _blackboard_prefix(AgentRole.PLANNER, bb)
        assert "Hyperagent Note for PLANNER" in prefix

    def test_iteration_greater_than_zero_rendered(self) -> None:
        bb = GraphBlackboard(
            task_objective="x",
            workspace="/ws",
            iteration=2,
            node_annotations={"planner": "note"},
        )
        prefix = _blackboard_prefix(AgentRole.PLANNER, bb)
        assert "Optimization Context" in prefix
        assert "Iteration 2" in prefix


# --- IterationBudget ----------------------------------------------------------


class TestIterationBudget:
    def test_consume_within_budget_returns_true(self) -> None:
        budget = IterationBudget(3)
        assert budget.consume() is True
        assert budget.consumed == 1
        assert budget.remaining == 2

    def test_consume_exceeding_budget_returns_false(self) -> None:
        budget = IterationBudget(1)
        assert budget.consume() is True
        assert budget.consume() is False
        assert budget.consumed == 1

    def test_exhausted_true_when_fully_consumed(self) -> None:
        budget = IterationBudget(1)
        budget.consume()
        assert budget.exhausted is True

    def test_max_iterations_property(self) -> None:
        budget = IterationBudget(7)
        assert budget.max_iterations == 7


# --- NodeRun.execute / _execute_single ---------------------------------------


def _planner_node(**overrides: object) -> NodeRun:
    defaults: dict[str, object] = {
        "run_id": "run-1",
        "role": AgentRole.PLANNER,
        "strategy": PlannerStrategy(),
        "system_prompt": "sys",
        "user_prompt": "usr",
        "max_retries": 3,
    }
    defaults.update(overrides)
    return NodeRun(**defaults)  # type: ignore[arg-type]


VALID_PLAN_JSON = '{"summary": "a plan", "subtasks": [{"title": "t", "description": "d"}]}'


async def _llm_returns(text: str) -> str:
    return text


class TestExecuteGuards:
    async def test_execute_noop_when_phase_not_pending(self) -> None:
        node = _planner_node()
        node.phase = NodePhase.SUCCEEDED
        await node.execute(lambda *a, **k: _llm_returns("x"))
        assert node.phase == NodePhase.SUCCEEDED

    async def test_strategy_resolved_via_get_strategy_when_none(self) -> None:
        node = _planner_node(strategy=None)

        async def llm_call(*args: object, **kwargs: object) -> str:
            return VALID_PLAN_JSON

        await node.execute(llm_call)
        assert node.strategy is not None
        assert node.phase == NodePhase.SUCCEEDED

    async def test_execute_emits_started_and_completed_events(self) -> None:
        events: list[GraphEvent] = []

        async def emit(event: GraphEvent) -> None:
            events.append(event)

        node = _planner_node()
        node._emit_event = emit

        async def llm_call(*args: object, **kwargs: object) -> str:
            return VALID_PLAN_JSON

        await node.execute(llm_call)
        kinds = [e.type for e in events]
        assert "node_started" in kinds
        assert "node_completed" in kinds
        assert node.duration_s is not None


class TestExecuteCancellation:
    async def test_cancelled_error_during_execute_marks_cancelled(self) -> None:
        events: list[GraphEvent] = []

        async def emit(event: GraphEvent) -> None:
            events.append(event)

        node = _planner_node()
        node._emit_event = emit

        async def llm_call(*args: object, **kwargs: object) -> str:
            raise asyncio.CancelledError()

        await node.execute(llm_call)
        assert node.phase == NodePhase.CANCELLED
        assert node.duration_s is not None
        assert any(e.type == "node_failed" for e in events)

    async def test_generic_exception_from_executor_finishes_failure(self) -> None:
        """A raw exception escaping _execute_single (not caught by its own
        per-attempt try/except) is handled by execute()'s outer guard."""
        node = _planner_node()

        async def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("escaped the per-attempt try")

        node._execute_single = boom  # type: ignore[method-assign]

        await node.execute(lambda *a, **k: _llm_returns("unused"))
        assert node.phase == NodePhase.FAILED
        assert node.classified_error is not None

    async def test_cancel_requested_mid_loop_marks_cancelled(self) -> None:
        node = _planner_node(max_retries=3)
        call_count = 0

        async def llm_call(*args: object, **kwargs: object) -> str:
            nonlocal call_count
            call_count += 1
            node.cancel()
            raise TimeoutError("connection timed out, please retry")

        await node.execute(llm_call, backoff_config=BackoffConfig(base_delay=0.001, max_delay=0.01))
        assert node._cancel_requested is True
        assert node.phase == NodePhase.CANCELLED
        assert call_count == 1


class TestExecuteSingleFailureModes:
    async def test_circuit_breaker_open_finishes_failure(self) -> None:
        node = _planner_node()
        node.circuit.allow_request = lambda: False  # type: ignore[method-assign]

        async def llm_call(*args: object, **kwargs: object) -> str:
            return VALID_PLAN_JSON

        await node.execute(llm_call)
        assert node.phase == NodePhase.FAILED
        assert node.classified_error is not None

    async def test_iteration_budget_exhausted_finishes_failure(self) -> None:
        node = _planner_node()
        budget = IterationBudget(0)

        async def llm_call(*args: object, **kwargs: object) -> str:
            return VALID_PLAN_JSON

        await node.execute(llm_call, iteration_budget=budget)
        assert node.phase == NodePhase.FAILED

    async def test_parse_failure_retries_then_fails(self) -> None:
        node = _planner_node(max_retries=2)

        async def llm_call(*args: object, **kwargs: object) -> str:
            return "not json at all"

        await node.execute(llm_call)
        assert node.phase == NodePhase.FAILED
        assert node.parse_error is not None
        assert node.retry_count == 1

    async def test_parse_failure_then_success_on_retry(self) -> None:
        node = _planner_node(max_retries=2)
        attempts = 0

        async def llm_call(*args: object, **kwargs: object) -> str:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return "garbage"
            return VALID_PLAN_JSON

        await node.execute(llm_call)
        assert node.phase == NodePhase.SUCCEEDED
        assert attempts == 2

    async def test_non_retryable_exception_finishes_failure_immediately(self) -> None:
        node = _planner_node(max_retries=3)
        attempts = 0

        async def llm_call(*args: object, **kwargs: object) -> str:
            nonlocal attempts
            attempts += 1
            raise ValueError("totally non-retryable and unrecognized")

        await node.execute(llm_call)
        assert node.phase == NodePhase.FAILED
        assert attempts == 1

    async def test_retryable_exception_retries_then_succeeds(self) -> None:
        node = _planner_node(max_retries=3)
        attempts = 0

        async def llm_call(*args: object, **kwargs: object) -> str:
            nonlocal attempts
            attempts += 1
            if attempts < 2:
                raise TimeoutError("connection timed out, please retry")
            return VALID_PLAN_JSON

        await node.execute(llm_call, backoff_config=BackoffConfig(base_delay=0.001, max_delay=0.01))
        assert node.phase == NodePhase.SUCCEEDED
        assert attempts == 2
        assert node.retry_count == 1

    async def test_negative_backoff_delay_finishes_failure(self) -> None:
        node = _planner_node(max_retries=3)

        async def llm_call(*args: object, **kwargs: object) -> str:
            raise TimeoutError("connection timed out, please retry")

        import maistro.graph.node as node_module

        original = node_module.compute_backoff
        node_module.compute_backoff = lambda *a, **k: -1.0  # type: ignore[assignment]
        try:
            await node.execute(llm_call)
        finally:
            node_module.compute_backoff = original
        assert node.phase == NodePhase.FAILED

    async def test_stage_delay_raises_backoff_when_larger(self) -> None:
        """#2318: READ-stage floor can lift a tiny classifier retry_after."""
        node = _planner_node(max_retries=3)
        attempts = 0

        async def llm_call(*args: object, **kwargs: object) -> str:
            nonlocal attempts
            attempts += 1
            if attempts < 2:
                raise TimeoutError("connection timed out, please retry")
            return VALID_PLAN_JSON

        import maistro.graph.node as node_module

        original_backoff = node_module.compute_backoff
        original_stage = node_module.get_delay
        # Tiny backoff so stage_delay (READ base 0.25) wins the max().
        node_module.compute_backoff = lambda *a, **k: 0.01  # type: ignore[assignment]
        node_module.get_delay = lambda *a, **k: 0.25  # type: ignore[assignment]
        try:
            await node.execute(
                llm_call, backoff_config=BackoffConfig(base_delay=0.001, max_delay=0.01)
            )
        finally:
            node_module.compute_backoff = original_backoff
            node_module.get_delay = original_stage
        assert node.phase == NodePhase.SUCCEEDED
        assert attempts == 2

    async def test_stage_delay_does_not_raise_when_backoff_already_larger(self) -> None:
        """#2318 False arc at node.py:533 — suite tests use tiny backoff floors
        that always lose to READ stage_delay; force the keep-backoff path."""
        node = _planner_node(max_retries=3)
        attempts = 0

        async def llm_call(*args: object, **kwargs: object) -> str:
            nonlocal attempts
            attempts += 1
            if attempts < 2:
                raise TimeoutError("connection timed out, please retry")
            return VALID_PLAN_JSON

        import maistro.graph.node as node_module

        original_backoff = node_module.compute_backoff
        original_stage = node_module.get_delay
        node_module.compute_backoff = lambda *a, **k: 1.0  # type: ignore[assignment]
        node_module.get_delay = lambda *a, **k: 0.25  # type: ignore[assignment]
        try:
            await node.execute(
                llm_call, backoff_config=BackoffConfig(base_delay=1.0, max_delay=2.0)
            )
        finally:
            node_module.compute_backoff = original_backoff
            node_module.get_delay = original_stage
        assert node.phase == NodePhase.SUCCEEDED
        assert attempts == 2

    async def test_retrying_emits_node_retrying_event(self) -> None:
        events: list[GraphEvent] = []

        async def emit(event: GraphEvent) -> None:
            events.append(event)

        node = _planner_node(max_retries=3)
        node._emit_event = emit
        attempts = 0

        async def llm_call(*args: object, **kwargs: object) -> str:
            nonlocal attempts
            attempts += 1
            if attempts < 2:
                raise TimeoutError("connection timed out, please retry")
            return VALID_PLAN_JSON

        await node.execute(llm_call, backoff_config=BackoffConfig(base_delay=0.001, max_delay=0.01))
        assert any(e.type == "node_retrying" for e in events)

    async def test_retry_loop_exhausted_without_success_finishes_failure(self) -> None:
        node = _planner_node(max_retries=2)

        async def llm_call(*args: object, **kwargs: object) -> str:
            raise TimeoutError("connection timed out, please retry")

        await node.execute(llm_call, backoff_config=BackoffConfig(base_delay=0.001, max_delay=0.01))
        assert node.phase == NodePhase.FAILED
        assert node.classified_error is not None


class TestFinishFailureEmitSwallowsError:
    async def test_emit_exception_during_failure_is_swallowed(self) -> None:
        node = _planner_node()

        async def emit(event: GraphEvent) -> None:
            if event.type == "node_failed":
                raise RuntimeError("emit boom")

        node._emit_event = emit

        async def llm_call(*args: object, **kwargs: object) -> str:
            raise ValueError("non-retryable")

        await node.execute(llm_call)
        assert node.phase == NodePhase.FAILED


# --- Beam search --------------------------------------------------------------


class TestExecuteBeam:
    async def test_beam_selects_best_scoring_candidate(self) -> None:
        node = _planner_node(beam_width=3)
        plan_one = '{"summary": "s", "subtasks": [{"title": "t", "description": "d"}]}'
        plan_three = (
            '{"summary": "s", "subtasks": ['
            '{"title": "t1", "description": "d1"}, '
            '{"title": "t2", "description": "d2"}, '
            '{"title": "t3", "description": "d3"}]}'
        )

        call_index = 0

        async def llm_call(*args: object, **kwargs: object) -> str:
            nonlocal call_index
            call_index += 1
            return plan_three if call_index == 1 else plan_one

        await node.execute(llm_call)
        assert node.phase == NodePhase.SUCCEEDED
        assert len(node.beam_candidates) == 3
        assert node.beam_selected >= 0
        assert node.score == 3.0

    async def test_beam_attempt_exception_recorded_as_candidate_error(self) -> None:
        node = _planner_node(beam_width=2)
        call_index = 0

        async def llm_call(*args: object, **kwargs: object) -> str:
            nonlocal call_index
            call_index += 1
            if call_index == 1:
                raise RuntimeError("beam attempt failed")
            return VALID_PLAN_JSON

        await node.execute(llm_call)
        assert node.phase == NodePhase.SUCCEEDED
        errored = [c for c in node.beam_candidates if c.error is not None]
        assert len(errored) == 1

    async def test_beam_all_candidates_fail_finishes_failure(self) -> None:
        node = _planner_node(beam_width=2)

        async def llm_call(*args: object, **kwargs: object) -> str:
            raise RuntimeError("always fails")

        await node.execute(llm_call)
        assert node.phase == NodePhase.FAILED

    async def test_beam_attempt_iteration_budget_exhausted_counts_as_failure(self) -> None:
        node = _planner_node(beam_width=2)
        budget = IterationBudget(0)

        async def llm_call(*args: object, **kwargs: object) -> str:
            return VALID_PLAN_JSON

        await node.execute(llm_call, iteration_budget=budget)
        assert node.phase == NodePhase.FAILED

    async def test_beam_attempt_parse_failure_returns_candidate_with_parse_error(self) -> None:
        node = _planner_node(beam_width=2)

        async def llm_call(*args: object, **kwargs: object) -> str:
            return "not valid json"

        await node.execute(llm_call)
        # All candidates parse-failed with no exception, so the node fails
        # with a synthesized LLMProviderError rather than hanging in RUNNING.
        assert node.phase == NodePhase.FAILED
        assert all(c.parse_error for c in node.beam_candidates)

    async def test_beam_completed_event_includes_beam_metadata(self) -> None:
        events: list[GraphEvent] = []

        async def emit(event: GraphEvent) -> None:
            events.append(event)

        node = _planner_node(beam_width=2)
        node._emit_event = emit

        async def llm_call(*args: object, **kwargs: object) -> str:
            return VALID_PLAN_JSON

        await node.execute(llm_call)
        completed = next(e for e in events if e.type == "node_completed")
        assert completed.detail["beam_width"] == 2


# --- parse / strategy-none edge cases ----------------------------------------


class TestParseOutputRaw:
    def test_returns_none_when_strategy_is_none(self) -> None:
        node = _planner_node(strategy=None)
        assert node._parse_output_raw("{}") is None

    def test_parse_output_sets_parse_error_on_failure(self) -> None:
        node = _planner_node()
        result = node._parse_output("not json")
        assert result is None
        assert node.parse_error == "failed to parse LLM output"

    def test_parse_output_raw_returns_validated_model(self) -> None:
        node = _planner_node()
        result = node._parse_output_raw(VALID_PLAN_JSON)
        assert isinstance(result, PlanOutput)


# --- to_result -----------------------------------------------------------------


class TestToResult:
    async def test_success_result_contains_output(self) -> None:
        node = _planner_node()

        async def llm_call(*args: object, **kwargs: object) -> str:
            return VALID_PLAN_JSON

        await node.execute(llm_call)
        result = node.to_result()
        assert result.success is True
        assert "a plan" in result.output

    async def test_classified_error_result_contains_category(self) -> None:
        node = _planner_node()

        async def llm_call(*args: object, **kwargs: object) -> str:
            raise ValueError("non-retryable")

        await node.execute(llm_call)
        result = node.to_result()
        assert result.success is False
        assert "error:" in result.output

    def test_parse_error_only_result_branch(self) -> None:
        node = _planner_node()
        node.phase = NodePhase.FAILED
        node.parse_error = "boom parse"
        result = node.to_result()
        assert result.output == "parse_error: boom parse"

    def test_default_phase_only_result_branch(self) -> None:
        node = _planner_node()
        node.phase = NodePhase.FAILED
        result = node.to_result()
        assert result.output == "error: phase=failed"

    async def test_beam_result_includes_candidates_and_selected_index(self) -> None:
        node = _planner_node(beam_width=2)

        async def llm_call(*args: object, **kwargs: object) -> str:
            return VALID_PLAN_JSON

        await node.execute(llm_call)
        result = node.to_result()
        assert len(result.candidates) == 2
        assert result.selected_candidate >= 0


def test_beam_candidate_defaults() -> None:
    candidate = BeamCandidate(index=0, raw_response="raw")
    assert candidate.parsed_output is None
    assert candidate.score == 0.0
    assert candidate.error is None


async def _assert_node_executor_and_retry_contracts(
    ok_llm: Any, clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    # L442-473: _execute_via_executor (success, retry-then-succeed, preflight stop, max_retries=0, loop fallthrough)
    class _StubExecutor:
        def __init__(self, fail_times: int = 0) -> None:
            self.fail_times = fail_times
            self.calls = 0

        async def run(self, **_kw: Any) -> PlanOutput:
            self.calls += 1
            if self.calls <= self.fail_times:
                raise TimeoutError("transient exec")
            return PlanOutput(summary="exec plan", subtasks=[], estimated_files=[])

    ex_ok = _StubExecutor(fail_times=0)
    nr_ex = NodeRun(run_id="rex1", role=AgentRole.PLANNER, executor=ex_ok, max_retries=3)
    await nr_ex.execute(ok_llm)
    assert nr_ex.phase == NodePhase.SUCCEEDED
    assert ex_ok.calls == 1

    ex_retry = _StubExecutor(fail_times=1)
    nr_ex2 = NodeRun(run_id="rex2", role=AgentRole.PLANNER, executor=ex_retry, max_retries=3)
    await nr_ex2.execute(ok_llm)
    assert nr_ex2.phase == NodePhase.SUCCEEDED
    assert ex_retry.calls == 2

    ex_cancel = _StubExecutor(fail_times=0)
    nr_ex3 = NodeRun(run_id="rex3", role=AgentRole.PLANNER, executor=ex_cancel, max_retries=2)
    nr_ex3.cancel()
    await nr_ex3.execute(ok_llm)
    assert nr_ex3.phase == NodePhase.CANCELLED
    assert ex_cancel.calls == 0

    ex_zero = _StubExecutor(fail_times=0)
    nr_ex0 = NodeRun(
        run_id="rex0",
        role=AgentRole.PLANNER,
        strategy=PlannerStrategy(),
        executor=ex_zero,
        max_retries=0,
    )
    await nr_ex0._execute_via_executor(10.0, BackoffConfig(), None)
    assert nr_ex0.phase == NodePhase.PENDING

    ex_fall = _StubExecutor(fail_times=5)
    nr_exf = NodeRun(
        run_id="rexf",
        role=AgentRole.PLANNER,
        strategy=PlannerStrategy(),
        executor=ex_fall,
        max_retries=1,
    )

    async def always_retry(_exc: Exception, _att: int, _bc: BackoffConfig) -> bool:
        return True

    monkeypatch.setattr(nr_exf, "_handle_attempt_exception", always_retry)
    await nr_exf._execute_via_executor(10.0, BackoffConfig(), None)
    assert nr_exf.phase == NodePhase.FAILED

    # L479: _handle_parse_failure boundary at max_retries=4 (attempt=2 retries, attempt=3 does not)
    nr_pf = NodeRun(run_id="rpf", role=AgentRole.PLANNER, max_retries=4)
    await nr_pf._handle_parse_failure(attempt=2)
    assert nr_pf.retry_count == 1
    await nr_pf._handle_parse_failure(attempt=3)
    assert nr_pf.retry_count == 1

    # L521, L533, L535, L537: _handle_attempt_exception retry boundary + delay clamping + negative delay
    slept: list[float] = []

    async def record_sleep(d: float) -> None:
        slept.append(d)

    real_compute = node_mod.compute_backoff
    monkeypatch.setattr(node_mod.asyncio, "sleep", record_sleep)
    monkeypatch.setattr(node_mod, "should_retry", lambda _s, _a, _e: True)
    monkeypatch.setattr(node_mod, "compute_backoff", lambda *_a, **_kw: 1.0)
    monkeypatch.setattr(node_mod, "get_delay", lambda _s, _a: 5.0)
    nr_ae = NodeRun(run_id="rae", role=AgentRole.PLANNER, max_retries=4)
    assert await nr_ae._handle_attempt_exception(TimeoutError("t"), 2, BackoffConfig()) is True
    assert slept[-1] == 5.0
    assert await nr_ae._handle_attempt_exception(TimeoutError("t"), 3, BackoffConfig()) is False

    monkeypatch.setattr(node_mod, "compute_backoff", lambda *_a, **_kw: 5.0)
    monkeypatch.setattr(node_mod, "get_delay", lambda _s, _a: 1.0)
    nr_ae2 = NodeRun(run_id="rae2", role=AgentRole.PLANNER, max_retries=4)
    assert await nr_ae2._handle_attempt_exception(TimeoutError("t"), 0, BackoffConfig()) is True
    assert slept[-1] == 5.0

    monkeypatch.setattr(node_mod, "compute_backoff", lambda *_a, **_kw: 0.0)
    monkeypatch.setattr(node_mod, "get_delay", lambda _s, _a: 0.0)
    nr_ae3 = NodeRun(run_id="rae3", role=AgentRole.PLANNER, max_retries=4)
    assert await nr_ae3._handle_attempt_exception(TimeoutError("t"), 0, BackoffConfig()) is True
    assert slept[-1] == 0.0

    monkeypatch.setattr(node_mod, "compute_backoff", lambda *_a, **_kw: -1.0)
    monkeypatch.setattr(node_mod, "get_delay", lambda _s, _a: -1.0)
    nr_ae4 = NodeRun(run_id="rae4", role=AgentRole.PLANNER, max_retries=4)
    assert await nr_ae4._handle_attempt_exception(TimeoutError("t"), 0, BackoffConfig()) is False
    assert nr_ae4.phase == NodePhase.FAILED

    monkeypatch.setattr(node_mod, "compute_backoff", real_compute)

    # L651: _beam_attempt exact elapsed = end - start
    clock[0] = 10.0
    monkeypatch.setattr(node_mod.time, "monotonic", lambda: clock[0])
    nr_ba = NodeRun(run_id="rba", role=AgentRole.PLANNER, strategy=PlannerStrategy())
    cand = await nr_ba._beam_attempt(0, [], ok_llm, 10.0, BackoffConfig(), None)
    assert cand.duration_s == pytest.approx(3.5)


async def test_node_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin exact normalization, prompt, budget, repr, timing, executor, retry, beam, and result contracts."""
    # L109: 1-tuple and 3-tuple are NOT unpacked as 2-tuple
    assert _normalize_llm_result(("only",)) == ("", 0, 0)
    assert _normalize_llm_result(("a", "b", "c")) == ("", 0, 0)

    # L141: _build_system_prompt includes JSON schema for known AgentRole and omits for unknown
    assert JSON_OUTPUT_SCHEMAS[AgentRole.PLANNER] in _build_system_prompt(AgentRole.PLANNER)
    assert _build_system_prompt("custom-role") == ""

    # L148, L165, L179: _blackboard_prefix raw str, REVIEWER vs SCOUT, negative iteration
    te = ToolEvaluation(tests_passed=1, tests_failed=0, pass_rate=1.0, test_output="ok")
    bb_ok = GraphBlackboard(
        workspace="/tmp",
        task_objective="ship",
        tool_evaluation=te,
        node_annotations={"planner": "note"},
    )
    assert "Hyperagent Note for PLANNER" in _blackboard_prefix("planner", bb_ok)
    assert "Sandbox Results" in _blackboard_prefix("".join(["rev", "iewer"]), bb_ok)
    assert "Sandbox Results" not in _blackboard_prefix(AgentRole.SCOUT, bb_ok)
    bb_neg = GraphBlackboard.model_construct(
        workspace="/tmp",
        task_objective="ship",
        scout_context=None,
        tool_evaluation=None,
        node_annotations={},
        iteration=-1,
    )
    assert _blackboard_prefix(AgentRole.PLANNER, bb_neg) == ""

    # L212, L216: IterationBudget remaining & exhausted (with >256 int for `is`)
    bud = IterationBudget(4)
    assert bud.consume(1) is True
    assert bud.remaining == 3
    big_bud = IterationBudget(300)
    big_bud._consumed = 299
    assert big_bud.exhausted is False
    big_bud._consumed = 300
    assert big_bud.exhausted is True
    big_bud._consumed = 301
    assert big_bud.exhausted is True

    # L258, L267, L269: default beam_selected == -1, private fields excluded from repr
    nr_def = NodeRun(run_id="r0")
    assert nr_def.beam_selected == -1
    assert "_cancel_requested" not in repr(nr_def)
    assert "_emit_event" not in repr(nr_def)

    # L346, L388, L334: beam_width=0 -> single, response_schema sent, exact duration_s
    seen_schemas: list[Any] = []
    clock = [10.0]

    async def ok_llm(*_a: Any, **kw: Any) -> str:
        seen_schemas.append(kw.get("response_schema"))
        clock[0] = 13.5
        return VALID_PLAN_JSON

    monkeypatch.setattr(node_mod.time, "monotonic", lambda: clock[0])
    nr_single = NodeRun(run_id="r1", role=AgentRole.PLANNER, beam_width=0)
    await nr_single.execute(ok_llm)
    assert nr_single.phase == NodePhase.SUCCEEDED
    assert nr_single.duration_s == pytest.approx(3.5)
    assert isinstance(seen_schemas[0], dict)

    # L334 or->and: started_at == 0.0 (falsy) -> completed_at - completed_at == 0.0
    clock[0] = 0.0
    nr_zero = NodeRun(run_id="r1z", role=AgentRole.PLANNER)
    await nr_zero.execute(ok_llm)
    assert nr_zero.duration_s == pytest.approx(0.0)

    # L318: CancelledError duration_s with started_at=10.0 and started_at=0.0
    async def cancel_llm(*_a: Any, **_kw: Any) -> str:
        clock[0] = 13.5
        raise asyncio.CancelledError()

    clock[0] = 10.0
    nr_c = NodeRun(run_id="rc", role=AgentRole.PLANNER)
    await nr_c.execute(cancel_llm)
    assert nr_c.phase == NodePhase.CANCELLED
    assert nr_c.duration_s == pytest.approx(3.5)

    clock[0] = 0.0
    nr_cz = NodeRun(run_id="rcz", role=AgentRole.PLANNER)
    await nr_cz.execute(cancel_llm)
    assert nr_cz.duration_s == pytest.approx(0.0)

    # L300: backoff_config=None defaults to BackoffConfig() (not None) and explicit config preserved
    seen_cfgs: list[Any] = []
    real_compute = node_mod.compute_backoff

    def spy_compute(attempt: int, cfg: Any, **kw: Any) -> float:
        seen_cfgs.append(cfg)
        return 0.0

    monkeypatch.setattr(node_mod, "compute_backoff", spy_compute)
    monkeypatch.setattr(node_mod, "get_delay", lambda _s, _a: 0.0)
    monkeypatch.setattr(node_mod.asyncio, "sleep", _noop_sleep)
    monkeypatch.setattr(node_mod.time, "monotonic", lambda: 10.0)
    calls = 0

    async def flaky_llm(*_a: Any, **_kw: Any) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TimeoutError("transient")
        return VALID_PLAN_JSON

    nr_bc_none = NodeRun(run_id="rb1", role=AgentRole.PLANNER, max_retries=2)
    await nr_bc_none.execute(flaky_llm, backoff_config=None)
    assert isinstance(seen_cfgs[-1], BackoffConfig)

    calls = 0
    custom_bc = BackoffConfig(base_delay=0.05)
    nr_bc_custom = NodeRun(run_id="rb2", role=AgentRole.PLANNER, max_retries=2)
    await nr_bc_custom.execute(flaky_llm, backoff_config=custom_bc)
    assert seen_cfgs[-1] is custom_bc
    await _assert_node_executor_and_retry_contracts(ok_llm, clock, monkeypatch)

    # L703, L705, L725: _finish_failure preserves preset completed_at, computes duration_s, logs exc_info=True
    nr_ff_pre = NodeRun(run_id="rff1", role=AgentRole.PLANNER, completed_at=42.0, started_at=10.0)
    await nr_ff_pre._finish_failure(ValueError("boom"))
    assert nr_ff_pre.completed_at == 42.0

    clock[0] = 13.5
    nr_ff_dur = NodeRun(run_id="rff2", role=AgentRole.PLANNER, started_at=10.0)
    await nr_ff_dur._finish_failure(ValueError("boom"))
    assert nr_ff_dur.duration_s == pytest.approx(3.5)

    clock[0] = 13.5
    nr_ff_z = NodeRun(run_id="rff3", role=AgentRole.PLANNER, started_at=None)
    await nr_ff_z._finish_failure(ValueError("boom"))
    assert nr_ff_z.duration_s == pytest.approx(0.0)

    warn_calls: list[dict[str, Any]] = []

    async def bad_emit(_ev: Any) -> None:
        raise RuntimeError("emit failed")

    monkeypatch.setattr(node_mod.logger, "warning", lambda *_a, **kw: warn_calls.append(kw))
    nr_ff_emit = NodeRun(run_id="rff4", role=AgentRole.PLANNER, _emit_event=bad_emit)
    await nr_ff_emit._finish_failure(ValueError("boom"))
    assert warn_calls and warn_calls[-1].get("exc_info") is True

    # L744: to_result beam_selected -1 -> 0 and 1 -> 1
    nr_to = NodeRun(run_id="rto", role=AgentRole.PLANNER)
    nr_to.phase = NodePhase.FAILED
    assert nr_to.to_result().success is False
    nr_to.beam_candidates = [
        BeamCandidate(index=0, raw_response="c0"),
        BeamCandidate(index=1, raw_response="c1"),
    ]
    nr_to.beam_selected = -1
    assert nr_to.to_result().selected_candidate == 0
    nr_to.beam_selected = 1
    assert nr_to.to_result().selected_candidate == 1


async def _noop_sleep(_d: float) -> None:
    return None
