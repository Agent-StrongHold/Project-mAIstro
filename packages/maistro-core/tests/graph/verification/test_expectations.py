"""Plan-queue post-state expectations: evaluation, policy parsing, ordering."""

from __future__ import annotations

import inspect
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from maistro.graph import Edge, Graph, Node
from maistro.graph.verification import (
    ExpectationVerdict,
    ExpectationViolation,
    PlanExpectationQueue,
    PostStateExpectation,
    ResultState,
    expectation_from_policy,
)
from maistro.graph.verification.expectations import (
    _json_equal,
    _result_state_violation,
    _topological_node_ids,
)


def _expectation(**kwargs: object) -> PostStateExpectation:
    return PostStateExpectation.model_validate({"node_id": "step", **kwargs})


def test_matching_output_subset_and_state() -> None:
    expectation = _expectation(
        expect_result_state=ResultState.TERMINAL,
        expected_output={"status": "done", "counts.total": 3},
        expected_output_contains={"summary": "shipped"},
    )
    verdict = expectation.evaluate(
        output={"status": "done", "counts": {"total": 3}, "summary": "feature shipped"},
        result_state=ResultState.TERMINAL,
    )
    assert verdict.matched
    assert verdict.violations == ()


def test_missing_output_path_is_a_violation_not_a_none_match() -> None:
    expectation = _expectation(expected_output={"counts.total": 3})
    verdict = expectation.evaluate(output={"counts": None}, result_state=None)
    assert not verdict.matched
    assert verdict.violations[0].kind == "missing_output"


def test_dotted_path_mismatch_reports_actual() -> None:
    expectation = _expectation(expected_output={"counts.total": 3})
    verdict = expectation.evaluate(output={"counts": {"total": 4}}, result_state=None)
    assert not verdict.matched
    assert verdict.violations[0].kind == "output_mismatch"
    assert verdict.violations[0].expected == 3
    assert verdict.violations[0].actual == 4


def test_non_string_contains_target_is_a_violation() -> None:
    expectation = _expectation(expected_output_contains={"summary": "shipped"})
    verdict = expectation.evaluate(output={"summary": 7}, result_state=None)
    assert verdict.violations[0].kind == "output_not_contained"


def test_non_mapping_output_violates_any_output_assertion() -> None:
    expectation = _expectation(expected_output={"a": 1})
    verdict = expectation.evaluate(output="just a string", result_state=None)
    assert not verdict.matched
    assert {violation.kind for violation in verdict.violations} == {"missing_output"}


def test_result_state_mismatch_names_both_sides() -> None:
    expectation = _expectation(expect_result_state=ResultState.TERMINAL)
    verdict = expectation.evaluate(output={}, result_state=ResultState.TRANSITIONAL)
    assert verdict.violations[0].expected == "terminal"
    assert verdict.violations[0].actual == "transitional"


def test_describe_renders_violations_for_durable_evidence() -> None:
    expectation = _expectation(expected_output={"a": 1})
    verdict = expectation.evaluate(output={"a": 2}, result_state=None)
    text = verdict.describe()
    assert "'step'" in text
    assert "output_mismatch" in text
    assert "expected 1" in text and "got 2" in text


def test_policy_absent_returns_none() -> None:
    assert expectation_from_policy("step", {}) is None
    assert expectation_from_policy("step", {"max_attempts": 2}) is None


def test_policy_parses_without_node_id() -> None:
    expectation = expectation_from_policy(
        "step",
        {"expect_post_state": {"expected_output": {"a": 1}}},
    )
    assert expectation is not None
    assert expectation.node_id == "step"
    assert expectation.expected_output == {"a": 1}


def test_policy_for_another_node_raises() -> None:
    with pytest.raises(ValueError, match="predict"):
        expectation_from_policy(
            "step",
            {"expect_post_state": {"node_id": "other", "expected_output": {"a": 1}}},
        )


def test_policy_wrong_shape_raises() -> None:
    with pytest.raises(ValueError, match="mapping"):
        expectation_from_policy("step", {"expect_post_state": "terminal"})


def test_queue_orders_topologically_and_consumes_in_order() -> None:
    from maistro.graph.definitions import Edge

    graph = Graph(
        workspace_id="ws",
        project_id="p",
        name="plan queue",
        nodes=[
            Node(
                node_id="b",
                node_type="noop",
                policies={"expect_post_state": {"expected_output": {"step": "b"}}},
            ),
            Node(
                node_id="a",
                node_type="noop",
                policies={"expect_post_state": {"expected_output": {"step": "a"}}},
            ),
            Node(node_id="c", node_type="noop"),
        ],
        edges=[Edge(from_node="a", to_node="b")],
    )
    queue = PlanExpectationQueue.from_graph(graph)
    assert [e.node_id for e in queue.expectations] == ["a", "b"]
    assert queue.pending_node_ids == ("a", "b")

    first = queue.supervise("a", output={"step": "a"}, result_state=None)
    assert first is not None and first.matched
    assert queue.pending_node_ids == ("b",)

    second = queue.supervise("b", output={"step": "wrong"}, result_state=None)
    assert second is not None and not second.matched
    assert queue.pending_node_ids == ()


def test_queue_cycle_nodes_keep_deterministic_order() -> None:
    from maistro.graph.definitions import Edge

    graph = Graph(
        workspace_id="ws",
        project_id="p",
        name="cycle",
        nodes=[
            Node(node_id="z", node_type="noop", policies={"expect_post_state": {}}),
            Node(node_id="m", node_type="noop", policies={"expect_post_state": {}}),
        ],
        edges=[Edge(from_node="z", to_node="m"), Edge(from_node="m", to_node="z")],
    )
    queue = PlanExpectationQueue.from_graph(graph)
    assert [e.node_id for e in queue.expectations] == ["m", "z"]


def test_supervise_unknown_node_consumes_nothing() -> None:
    queue = PlanExpectationQueue((_expectation(),))
    assert queue.supervise("other", output={}, result_state=None) is None
    assert queue.pending_node_ids == ("step",)


def test_expectations_mutation_contracts() -> None:
    # L49 frozen=True on ExpectationVerdict & L60 violation.path or '<output>'
    verdict = ExpectationVerdict(
        node_id="n",
        matched=False,
        violations=(
            ExpectationViolation(kind="output_mismatch", path="foo", expected=1, actual=2),
            ExpectationViolation(kind="output_mismatch", path="", expected=1, actual=2),
        ),
    )
    with pytest.raises(ValidationError):
        verdict.matched = True  # type: ignore[misc]
    desc = verdict.describe()
    assert "at foo:" in desc and "at <output>:" in desc

    # L81 min_length=1 on PostStateExpectation.node_id
    with pytest.raises(ValidationError):
        PostStateExpectation(node_id="")

    # L89/L296 keyword-only parameters on evaluate and supervise
    assert (
        inspect.signature(PostStateExpectation.evaluate).parameters["output"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(PlanExpectationQueue.supervise).parameters["output"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )

    # L134-L138 _json_equal Mapping, list/tuple, scalar branches
    class _PlainMap(Mapping[str, Any]):
        def __init__(self, data: dict[str, Any]) -> None:
            self._data = data

        def __getitem__(self, key: str) -> Any:
            return self._data[key]

        def __iter__(self):
            return iter(self._data)

        def __len__(self) -> int:
            return len(self._data)

        def __eq__(self, other: object) -> bool:
            return False

    assert _json_equal(_PlainMap({"a": 1}), {"a": 1}) is True
    assert _json_equal(_PlainMap({"a": 1}), {"a": 2}) is False
    assert _json_equal(_PlainMap({"a": 1}), "not-map") is False
    assert _json_equal("not-map", _PlainMap({"a": 1})) is False
    assert _json_equal((1, 2), [1, 2]) is True
    assert _json_equal((1, 2), [1, 3]) is False
    assert _json_equal((1, 3), [1, 2]) is False
    assert _json_equal([1], "not-seq") is False
    assert _json_equal("not-seq", [1]) is False
    assert _json_equal(["a", "b"], "ab") is False
    assert _json_equal([1], 42) is False
    assert _json_equal(42, [1]) is False
    assert _json_equal(int("300"), int("300")) is True
    assert _json_equal(1, 2) is False
    assert _json_equal(2, 1) is False

    # L145 _result_state_violation: lesser StrEnum member fails `is` (kills is -> <=)
    exp_term = _expectation(expect_result_state=ResultState.TERMINAL)
    assert _result_state_violation(exp_term, ResultState.TERMINAL) is None
    assert _result_state_violation(exp_term, ResultState.ACTIONABLE) is not None

    # L176 continue->break on mapping is None with 2 expected keys
    exp_two = _expectation(expected_output={"a": 1, "b": 2})
    v_two = exp_two.evaluate(output="not-a-mapping", result_state=None)
    assert len(v_two.violations) == 2

    # L178 actual is _MISSING (kills is -> == with __eq__->True sentinel)
    class _EqAnything:
        def __eq__(self, other: object) -> bool:
            return True

    exp_one = _expectation(expected_output={"k": _EqAnything()})
    v_eq = exp_one.evaluate(output={"k": _EqAnything()}, result_state=None)
    assert v_eq.matched is True

    # L237 node_id mismatch (<, >, == with non-interned str)
    same_id = "".join(["n", "ode_m"])
    assert (
        expectation_from_policy(
            same_id, {"expect_post_state": {"node_id": "".join(["n", "ode_m"])}}
        )
        is not None
    )
    for other_id in ("node_a", "node_z"):
        with pytest.raises(ValueError, match="declares an expectation"):
            expectation_from_policy("node_m", {"expect_post_state": {"node_id": other_id}})

    # L290 mark_completed ignores unknown, marks known
    q = PlanExpectationQueue((_expectation(),))
    q.mark_completed("unknown")
    assert q._consumed == set()
    q.mark_completed("step")
    assert q.pending_node_ids == ()

    # L322-L345 topological order: diamond with indegree 2, non-alphabetical order, partial cycle, dangling edges
    diamond = Graph(
        workspace_id="ws",
        project_id="p",
        name="diamond",
        nodes=[
            Node(node_id="a", node_type="noop"),
            Node(node_id="c", node_type="noop"),
            Node(node_id="d", node_type="noop"),
            Node(node_id="b", node_type="noop"),
        ],
        edges=[
            Edge(from_node="b", to_node="c"),
            Edge(from_node="d", to_node="c"),
            Edge(from_node="c", to_node="a"),
        ],
    )
    assert _topological_node_ids(diamond) == ("b", "d", "c", "a")

    partial_cycle = Graph(
        workspace_id="ws",
        project_id="p",
        name="partial-cycle",
        nodes=[
            Node(node_id="z", node_type="noop"),
            Node(node_id="b", node_type="noop"),
            Node(node_id="a", node_type="noop"),
        ],
        edges=[
            Edge(from_node="z", to_node="b"),
            Edge(from_node="b", to_node="a"),
            Edge(from_node="a", to_node="b"),
        ],
    )
    assert _topological_node_ids(partial_cycle) == ("z", "a", "b")

    dangling = SimpleNamespace(
        nodes=[Node(node_id="b", node_type="noop"), Node(node_id="a", node_type="noop")],
        edges=[
            Edge(from_node="b", to_node="missing"),
            Edge(from_node="missing", to_node="a"),
            Edge(from_node="b", to_node="a"),
        ],
    )
    assert _topological_node_ids(dangling) == ("b", "a")  # type: ignore[arg-type]
