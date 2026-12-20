from __future__ import annotations

import hashlib
import inspect
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from maistro.graph import (
    GraphEdgeDecision,
    GraphExecutionState,
    TraversalCheckpoint,
    TraversalCommit,
    accepted_outcome_id,
    edge_decision_id,
    graph_state_hash,
)
from maistro.graph.traversal_commit import (
    _base_accepted_outcome_payload,
    _checkpoint_identity,
    _commit_identity,
    _digest,
    _same_json_value,
    _validate_commit_chain,
    _validate_commit_collections,
    _validate_transition_inputs,
)
from maistro.runs import AcceptedNodeOutcome, AttemptResult, AttemptStatus, RunStatus


def _outcome(
    node_run_id: str,
    attempt_id: str = "attempt-1",
    result: object | None = None,
) -> AcceptedNodeOutcome:
    physical = AttemptResult(
        attempt_id=attempt_id,
        node_run_id=node_run_id,
        ordinal=1,
        status=AttemptStatus.COMPLETED,
        result={"value": node_run_id} if result is None else result,
        finished_at=datetime(2026, 8, 16, 9, 30, tzinfo=UTC),
    )
    return AcceptedNodeOutcome(
        node_run_id=node_run_id,
        attempt_result=physical,
        accepted_at=datetime(2026, 8, 16, 9, 31, tzinfo=UTC),
    )


def _decision(source_node_run_id: str = "nr-a") -> GraphEdgeDecision:
    return GraphEdgeDecision(
        edge_id="edge-a-b",
        source_node_id="a",
        source_node_run_id=source_node_run_id,
        target_node_id="b",
        selected=True,
        cycle=0,
    )


def test_graph_state_hash_is_deterministic_and_state_sensitive() -> None:
    state = GraphExecutionState(
        run_id="run-1",
        active_node_ids=("a",),
        visit_counts={"a": 1},
        blackboard_snapshot={"value": 1},
    )
    equivalent = GraphExecutionState.model_validate(state.model_dump(mode="json"))
    advanced = GraphExecutionState(
        run_id="run-1",
        active_node_ids=("b",),
        cycle=1,
        visit_counts={"a": 1},
        blackboard_snapshot={"value": 1},
    )

    assert graph_state_hash(state) == graph_state_hash(equivalent)
    assert graph_state_hash(state) != graph_state_hash(advanced)


def test_fact_identities_are_stable_across_equivalent_reconstruction() -> None:
    decision = _decision()
    assert edge_decision_id(decision) == edge_decision_id(
        GraphEdgeDecision.model_validate(decision.model_dump(mode="json"))
    )

    first = _outcome("nr-a")
    later_acceptance = AcceptedNodeOutcome(
        node_run_id=first.node_run_id,
        attempt_result=first.attempt_result,
        accepted_at=first.accepted_at + timedelta(minutes=5),
    )
    assert accepted_outcome_id(first) == accepted_outcome_id(later_acceptance)


def test_accepted_outcome_identity_supports_json_serializable_typed_values() -> None:
    outcome = _outcome(
        "nr-a",
        result={
            "observed_at": datetime(2026, 8, 16, 9, 30, tzinfo=UTC),
            "id": UUID("12345678-1234-5678-1234-567812345678"),
        },
    )

    assert len(accepted_outcome_id(outcome)) == 64


def test_same_transition_reconstructs_same_content_addressed_commit() -> None:
    prior = GraphExecutionState(run_id="run-1", active_node_ids=("a",))
    resulting = GraphExecutionState(
        run_id="run-1",
        active_node_ids=("b",),
        cycle=1,
        visit_counts={"a": 1},
        edge_decisions=(_decision(),),
    )
    outcome = _outcome("nr-a")

    first = TraversalCommit.from_transition(
        graph_snapshot_hash="graph-hash",
        prior_state=prior,
        resulting_state=resulting,
        ordered_source_node_run_ids=("nr-a",),
        accepted_outcomes=(outcome,),
        edge_decisions=(_decision(),),
        commit_sequence=1,
    )
    reconstructed = TraversalCommit.from_transition(
        graph_snapshot_hash="graph-hash",
        prior_state=prior,
        resulting_state=resulting,
        ordered_source_node_run_ids=("nr-a",),
        accepted_outcomes=(outcome,),
        edge_decisions=(_decision(),),
        commit_sequence=1,
    )

    assert first.traversal_commit_id == reconstructed.traversal_commit_id
    assert first.prior_state_hash == graph_state_hash(prior)
    assert first.resulting_state_hash == graph_state_hash(resulting)
    assert first.resulting_frontier == ("b",)


def test_transition_requires_accepted_outcomes_in_source_visit_order() -> None:
    prior = GraphExecutionState(run_id="run-1", active_node_ids=("a", "c"))
    resulting = GraphExecutionState(run_id="run-1", active_node_ids=("b",))

    with pytest.raises(ValueError, match="deterministic order"):
        TraversalCommit.from_transition(
            graph_snapshot_hash="graph-hash",
            prior_state=prior,
            resulting_state=resulting,
            ordered_source_node_run_ids=("nr-a", "nr-c"),
            accepted_outcomes=(_outcome("nr-c", "attempt-c"), _outcome("nr-a")),
            edge_decisions=(),
            commit_sequence=1,
        )


def test_transition_rejects_routing_decision_from_other_visit() -> None:
    prior = GraphExecutionState(run_id="run-1", active_node_ids=("a",))
    wrong = _decision("nr-other")
    resulting = GraphExecutionState(
        run_id="run-1",
        active_node_ids=("b",),
        edge_decisions=(wrong,),
    )

    with pytest.raises(ValueError, match="source NodeRuns"):
        TraversalCommit.from_transition(
            graph_snapshot_hash="graph-hash",
            prior_state=prior,
            resulting_state=resulting,
            ordered_source_node_run_ids=("nr-a",),
            accepted_outcomes=(_outcome("nr-a"),),
            edge_decisions=(wrong,),
            commit_sequence=1,
        )


def test_transition_requires_supplied_decisions_to_be_exact_resulting_delta() -> None:
    prior = GraphExecutionState(run_id="run-1", active_node_ids=("a",))
    recorded = _decision()
    resulting = GraphExecutionState(
        run_id="run-1",
        active_node_ids=("b",),
        edge_decisions=(recorded,),
    )

    with pytest.raises(ValueError, match="exactly match"):
        TraversalCommit.from_transition(
            graph_snapshot_hash="graph-hash",
            prior_state=prior,
            resulting_state=resulting,
            ordered_source_node_run_ids=("nr-a",),
            accepted_outcomes=(_outcome("nr-a"),),
            edge_decisions=(),
            commit_sequence=1,
        )


def test_noninitial_commit_requires_prior_commit_identity() -> None:
    prior = GraphExecutionState(run_id="run-1", active_node_ids=("a",))
    resulting = GraphExecutionState(run_id="run-1", active_node_ids=())

    with pytest.raises(ValueError, match="prior_commit_id"):
        TraversalCommit.from_transition(
            graph_snapshot_hash="graph-hash",
            prior_state=prior,
            resulting_state=resulting,
            ordered_source_node_run_ids=("nr-a",),
            accepted_outcomes=(_outcome("nr-a"),),
            edge_decisions=(),
            commit_sequence=2,
        )


def test_initial_commit_rejects_prior_commit_identity() -> None:
    prior = GraphExecutionState(run_id="run-1", active_node_ids=("a",))
    resulting = GraphExecutionState(run_id="run-1", active_node_ids=())

    with pytest.raises(ValueError, match="initial TraversalCommit"):
        TraversalCommit.from_transition(
            graph_snapshot_hash="graph-hash",
            prior_state=prior,
            resulting_state=resulting,
            ordered_source_node_run_ids=("nr-a",),
            accepted_outcomes=(_outcome("nr-a"),),
            edge_decisions=(),
            commit_sequence=1,
            prior_commit_id="unexpected",
        )


def test_paused_visit_has_nonadvancing_checkpoint_evidence() -> None:
    paused = GraphExecutionState(
        run_id="run-1",
        active_node_ids=("human-review",),
        metadata={"pause": {"reason": "approval"}},
    )

    checkpoint = TraversalCheckpoint.from_state(
        graph_snapshot_hash="graph-hash",
        state=paused,
        ordered_source_node_run_ids=("nr-human",),
        checkpoint_sequence=1,
        checkpoint_id="cp-1",
    )
    reconstructed = TraversalCheckpoint.from_state(
        graph_snapshot_hash="graph-hash",
        state=paused,
        ordered_source_node_run_ids=("nr-human",),
        checkpoint_sequence=1,
        checkpoint_id="cp-1",
    )

    assert checkpoint.traversal_checkpoint_id == reconstructed.traversal_checkpoint_id
    assert checkpoint.state_hash == graph_state_hash(paused)
    assert checkpoint.ordered_source_node_run_ids == ("nr-human",)


def test_content_address_detects_tampered_authoritative_transition() -> None:
    prior = GraphExecutionState(run_id="run-1", active_node_ids=("a",))
    resulting = GraphExecutionState(run_id="run-1", active_node_ids=("b",))
    commit = TraversalCommit.from_transition(
        graph_snapshot_hash="graph-hash",
        prior_state=prior,
        resulting_state=resulting,
        ordered_source_node_run_ids=("nr-a",),
        accepted_outcomes=(_outcome("nr-a"),),
        edge_decisions=(),
        commit_sequence=1,
    )
    payload = commit.model_dump(mode="python")
    payload["resulting_state_hash"] = "tampered"

    with pytest.raises(ValueError, match="identity does not match"):
        TraversalCommit.model_validate(payload)


def test_traversal_commit_mutation_contracts() -> None:
    # L33/L35 _digest sort_keys=True & ensure_ascii=False
    assert _digest({"b": 1, "a": 2}) == _digest({"a": 2, "b": 1})
    assert _digest({"text": "café"}) == hashlib.sha256('{"text":"café"}'.encode()).hexdigest()

    # L42/L43 _same_json_value sort_keys, ensure_ascii, and == vs >/>=/</<=/!=/is/is not
    assert _same_json_value({"b": 1, "a": 2}, {"a": 2, "b": 1}) is True
    assert _same_json_value({"a": 2, "b": 1}, {"b": 1, "a": 2}) is True
    assert _same_json_value({"k": "café"}, {"k": "café"}) is True
    assert _same_json_value({"k": "same"}, {"k": "same"}) is True
    assert _same_json_value({"k": "a"}, {"k": "b"}) is False
    assert _same_json_value({"k": "b"}, {"k": "a"}) is False

    # L73-L81 accepted_outcome_id v1 vs v2 across COMPLETED / CANCELLED (<) / FAILED (>),
    # result diff, error diff, and non-interned matching error strings
    def _mk_outcome(
        *,
        status: RunStatus = RunStatus.COMPLETED,
        res: object = None,
        att_res: object = None,
        err: str | None = None,
        att_err: str | None = None,
    ) -> AcceptedNodeOutcome:
        att = AttemptResult(
            attempt_id="att-1",
            node_run_id="nr-a",
            ordinal=1,
            status=AttemptStatus.COMPLETED,
            result={"v": 1} if att_res is None else att_res,
            error=att_err,
            finished_at=datetime(2026, 8, 16, 9, 30, tzinfo=UTC),
        )
        return AcceptedNodeOutcome(
            node_run_id="nr-a",
            attempt_result=att,
            logical_status=status,
            result={"v": 1} if res is None else res,
            error=err,
            accepted_at=datetime(2026, 8, 16, 9, 31, tzinfo=UTC),
        )

    o_v1 = _mk_outcome(err="".join(["err", "-1"]), att_err="".join(["err", "-1"]))
    assert accepted_outcome_id(o_v1) == _digest(_base_accepted_outcome_payload(o_v1))

    for o_v2 in (
        _mk_outcome(status=RunStatus.FAILED),
        _mk_outcome(status=RunStatus.COMPLETED, res={"v": 2}),
        _mk_outcome(status=RunStatus.COMPLETED, err="e2", att_err="e1"),
        _mk_outcome(status=RunStatus.FAILED, res={"v": 2}),
    ):
        expected_v2 = _digest(
            {
                "identity_version": 2,
                "physical": _base_accepted_outcome_payload(o_v2),
                "logical_status": o_v2.logical_status.value,
                "logical_result": o_v2.result,
                "logical_error": o_v2.error,
            }
        )
        assert accepted_outcome_id(o_v2) == expected_v2

    # L161-L169 _validate_commit_collections duplicates, mismatched outcome count (< and >), and >256 len
    big = tuple(f"id-{i}" for i in range(260))
    _validate_commit_collections(source_ids=big, outcome_ids=big, decision_ids=big, frontier=big)
    with pytest.raises(ValueError, match="source NodeRuns"):
        _validate_commit_collections(
            source_ids=("a", "a"), outcome_ids=("o1", "o2"), decision_ids=(), frontier=()
        )
    with pytest.raises(ValueError, match="accepted outcome"):
        _validate_commit_collections(
            source_ids=("a", "b"), outcome_ids=("o1",), decision_ids=(), frontier=()
        )
    with pytest.raises(ValueError, match="accepted outcome"):
        _validate_commit_collections(
            source_ids=("a",), outcome_ids=("o1", "o2"), decision_ids=(), frontier=()
        )
    with pytest.raises(ValueError, match="accepted outcomes must be unique"):
        _validate_commit_collections(
            source_ids=("a", "b"), outcome_ids=("o1", "o1"), decision_ids=(), frontier=()
        )
    with pytest.raises(ValueError, match="edge decisions must be unique"):
        _validate_commit_collections(
            source_ids=("a",), outcome_ids=("o1",), decision_ids=("d1", "d1"), frontier=()
        )
    with pytest.raises(ValueError, match="duplicate nodes"):
        _validate_commit_collections(
            source_ids=("a",), outcome_ids=("o1",), decision_ids=(), frontier=("n1", "n1")
        )

    # L174/L176 _validate_commit_chain exact == 1 / > 1 boundaries
    _validate_commit_chain(2, "prior-1")
    _validate_commit_chain(0, "prior-1")
    _validate_commit_chain(0, None)
    with pytest.raises(ValueError, match="noninitial"):
        _validate_commit_chain(2, None)

    # L188/L191/L200/L203 _validate_transition_inputs
    d1 = _decision("nr-a")
    d2 = GraphEdgeDecision(
        edge_id="edge-b-c",
        source_node_id="b",
        source_node_run_id="nr-a",
        target_node_id="c",
        selected=True,
        cycle=1,
    )
    # Non-interned matching run_id + matching non-empty prior_decisions (kills is not)
    _validate_transition_inputs(
        prior_state=GraphExecutionState(
            run_id="".join(["run", "-1"]), active_node_ids=("a",), edge_decisions=(d1,)
        ),
        resulting_state=GraphExecutionState(
            run_id="".join(["run", "-1"]), active_node_ids=("b",), edge_decisions=(d1, d2)
        ),
        ordered_source_node_run_ids=("nr-a",),
        accepted_outcomes=(_outcome("nr-a"),),
        edge_decisions=(d2,),
    )
    # run_id < and >
    with pytest.raises(ValueError, match="cross Run identity"):
        _validate_transition_inputs(
            prior_state=GraphExecutionState(run_id="run-a", active_node_ids=()),
            resulting_state=GraphExecutionState(run_id="run-z", active_node_ids=()),
            ordered_source_node_run_ids=("nr-a",),
            accepted_outcomes=(_outcome("nr-a"),),
            edge_decisions=(),
        )
    with pytest.raises(ValueError, match="cross Run identity"):
        _validate_transition_inputs(
            prior_state=GraphExecutionState(run_id="run-z", active_node_ids=()),
            resulting_state=GraphExecutionState(run_id="run-a", active_node_ids=()),
            ordered_source_node_run_ids=("nr-a",),
            accepted_outcomes=(_outcome("nr-a"),),
            edge_decisions=(),
        )
    # outcome_node_runs < ordered_source_node_run_ids (kills != -> >)
    with pytest.raises(ValueError, match="deterministic order"):
        _validate_transition_inputs(
            prior_state=GraphExecutionState(run_id="run-1", active_node_ids=()),
            resulting_state=GraphExecutionState(run_id="run-1", active_node_ids=()),
            ordered_source_node_run_ids=("nr-z",),
            accepted_outcomes=(_outcome("nr-a"),),
            edge_decisions=(),
        )
    # Same-length prior/resulting decisions that differ in both directions (kills or->and, != -> > / <)
    with pytest.raises(ValueError, match="prior routing-decision history"):
        _validate_transition_inputs(
            prior_state=GraphExecutionState(
                run_id="run-1", active_node_ids=(), edge_decisions=(d2,)
            ),
            resulting_state=GraphExecutionState(
                run_id="run-1", active_node_ids=(), edge_decisions=(d1,)
            ),
            ordered_source_node_run_ids=("nr-a",),
            accepted_outcomes=(_outcome("nr-a"),),
            edge_decisions=(),
        )
    with pytest.raises(ValueError, match="prior routing-decision history"):
        _validate_transition_inputs(
            prior_state=GraphExecutionState(
                run_id="run-1", active_node_ids=(), edge_decisions=(d1,)
            ),
            resulting_state=GraphExecutionState(
                run_id="run-1", active_node_ids=(), edge_decisions=(d2,)
            ),
            ordered_source_node_run_ids=("nr-a",),
            accepted_outcomes=(_outcome("nr-a"),),
            edge_decisions=(),
        )
    # resulting_decisions tail < edge_decisions (kills != -> >)
    with pytest.raises(ValueError, match="decisions added by transition"):
        _validate_transition_inputs(
            prior_state=GraphExecutionState(run_id="run-1", active_node_ids=()),
            resulting_state=GraphExecutionState(
                run_id="run-1", active_node_ids=(), edge_decisions=(d1,)
            ),
            ordered_source_node_run_ids=("nr-a",),
            accepted_outcomes=(_outcome("nr-a"),),
            edge_decisions=(d2,),
        )

    # L212/L225/L228/L235/L239/L245/L271/L278 TraversalCommit model contracts
    assert (
        inspect.signature(TraversalCommit.from_transition).parameters["graph_snapshot_hash"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    prior = GraphExecutionState(run_id="run-1", active_node_ids=("a",))
    resulting = GraphExecutionState(run_id="run-1", active_node_ids=("b",))
    commit = TraversalCommit.from_transition(
        graph_snapshot_hash="graph-hash",
        prior_state=prior,
        resulting_state=resulting,
        ordered_source_node_run_ids=("nr-a",),
        accepted_outcomes=(_outcome("nr-a"),),
        edge_decisions=(),
        commit_sequence=1,
    )
    with pytest.raises(ValidationError):
        commit.run_id = "mutated"  # type: ignore[misc]

    def _rehash_commit(payload: dict[str, object]) -> dict[str, object]:
        payload["traversal_commit_id"] = _commit_identity(
            run_id=str(payload["run_id"]),
            prior_commit_id=payload["prior_commit_id"],  # type: ignore[arg-type]
            graph_snapshot_hash=str(payload["graph_snapshot_hash"]),
            prior_state_hash=str(payload["prior_state_hash"]),
            ordered_source_node_run_ids=payload["ordered_source_node_run_ids"],  # type: ignore[arg-type]
            accepted_outcome_ids=payload["accepted_outcome_ids"],  # type: ignore[arg-type]
            edge_decision_ids=payload["edge_decision_ids"],  # type: ignore[arg-type]
            resulting_frontier=payload["resulting_frontier"],  # type: ignore[arg-type]
            resulting_state_hash=str(payload["resulting_state_hash"]),
            checkpoint_id=payload["checkpoint_id"],  # type: ignore[arg-type]
            commit_sequence=int(payload["commit_sequence"]),  # type: ignore[arg-type]
        )
        return payload

    bad_seq = _rehash_commit({**commit.model_dump(mode="python"), "commit_sequence": 0})
    with pytest.raises(ValidationError, match="greater than or equal to 1"):
        TraversalCommit.model_validate(bad_seq)
    bad_id_ws = _rehash_commit({**commit.model_dump(mode="python"), "run_id": "   "})
    with pytest.raises(ValidationError, match="must be non-empty"):
        TraversalCommit.model_validate(bad_id_ws)
    bad_mem_ws = _rehash_commit(
        {**commit.model_dump(mode="python"), "ordered_source_node_run_ids": ("   ",)}
    )
    with pytest.raises(ValidationError, match="cannot contain empty"):
        TraversalCommit.model_validate(bad_mem_ws)
    bad_high_hash = commit.model_dump(mode="python")
    bad_high_hash["traversal_commit_id"] = "z" * 64
    with pytest.raises(ValidationError, match="identity does not match"):
        TraversalCommit.model_validate(bad_high_hash)

    # L340/L348/L351/L355/L356/L361/L371/L380 TraversalCheckpoint model contracts
    assert (
        inspect.signature(TraversalCheckpoint.from_state).parameters["graph_snapshot_hash"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    cp = TraversalCheckpoint.from_state(
        graph_snapshot_hash="graph-hash",
        state=prior,
        ordered_source_node_run_ids=big,
        checkpoint_sequence=1,
    )
    with pytest.raises(ValidationError):
        cp.run_id = "mutated"  # type: ignore[misc]

    def _rehash_cp(payload: dict[str, object]) -> dict[str, object]:
        payload["traversal_checkpoint_id"] = _checkpoint_identity(
            run_id=str(payload["run_id"]),
            graph_snapshot_hash=str(payload["graph_snapshot_hash"]),
            state_hash=str(payload["state_hash"]),
            ordered_source_node_run_ids=payload["ordered_source_node_run_ids"],  # type: ignore[arg-type]
            checkpoint_id=payload["checkpoint_id"],  # type: ignore[arg-type]
            checkpoint_sequence=int(payload["checkpoint_sequence"]),  # type: ignore[arg-type]
        )
        return payload

    for field_name, bad_val, err_pat in (
        ("checkpoint_sequence", 0, "greater than or equal to 1"),
        ("run_id", "   ", "must be non-empty"),
        ("graph_snapshot_hash", "   ", "must be non-empty"),
        ("state_hash", "   ", "must be non-empty"),
        ("ordered_source_node_run_ids", ("nr-1", "nr-1"), "must be unique"),
    ):
        cp_bad = _rehash_cp({**cp.model_dump(mode="python"), field_name: bad_val})
        with pytest.raises(ValidationError, match=err_pat):
            TraversalCheckpoint.model_validate(cp_bad)
    for bad_digest in ("0" * 64, "z" * 64):
        cp_bad = {**cp.model_dump(mode="python"), "traversal_checkpoint_id": bad_digest}
        with pytest.raises(ValidationError, match="identity does not match"):
            TraversalCheckpoint.model_validate(cp_bad)
