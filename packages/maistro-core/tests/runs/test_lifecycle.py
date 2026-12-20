from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from maistro.graph import Graph, Node
from maistro.runs import (
    AcceptedNodeOutcome,
    Attempt,
    AttemptResult,
    AttemptStatus,
    ExecutionLease,
    GraphSnapshot,
    InvalidLifecycleTransition,
    NodeRun,
    Run,
    RunStatus,
    transition_attempt,
    transition_node_run,
    transition_run,
)
from maistro.runs.lifecycle import (
    StaleLeaseRenewal,
    UnearnedRunCompletion,
    _logical_values,
    _migrate_legacy_completed_node_run,
    check_completion_is_earned,
    has_live_execution_lease,
    is_reclaimed_attempt,
    latest_node_runs,
    lease_is_expired,
    reclaim_attempt,
    reclaimed_attempt_error,
    refuse_completion_under_terminal_run,
    renew_attempt_lease,
    renewed_lease,
    settle_open_node_run,
    transition_path,
)
from maistro.runs.model import CancellationCause
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID


def _graph() -> Graph:
    return Graph(
        graph_id="graph-1",
        workspace_id="workspace-1",
        project_id="project-1",
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )


def test_graph_snapshot_is_stable_after_mutable_graph_changes() -> None:
    graph = _graph()
    snapshot = GraphSnapshot.from_graph(graph)

    graph.nodes[0].parameters["model"] = "changed-later"

    materialized = snapshot.materialize()
    assert materialized.nodes[0].parameters == {}
    assert snapshot.content_hash != graph.content_hash
    assert snapshot.project_id == "project-1"


def test_run_requires_graph_snapshot_from_same_workspace_and_project() -> None:
    snapshot = GraphSnapshot.from_graph(_graph())

    with pytest.raises(ValueError, match="same Workspace"):
        Run(
            workspace_id="workspace-2",
            project_id="project-1",
            graph=snapshot,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )

    with pytest.raises(ValueError, match="same Project"):
        Run(
            workspace_id="workspace-1",
            project_id="project-2",
            graph=snapshot,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )


def test_run_transition_sets_start_and_finish_timestamps() -> None:
    created_at = datetime(2026, 8, 13, 12, tzinfo=UTC)
    run = Run(
        workspace_id="workspace-1",
        project_id="project-1",
        graph=GraphSnapshot.from_graph(_graph()),
        created_at=created_at,
        updated_at=created_at,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    queued = transition_run(run, RunStatus.QUEUED, at=created_at + timedelta(seconds=1))
    running = transition_run(queued, RunStatus.RUNNING, at=created_at + timedelta(seconds=2))
    completed = transition_run(
        running,
        RunStatus.COMPLETED,
        at=created_at + timedelta(seconds=3),
        result={"ok": True},
    )

    assert run.status is RunStatus.CREATED
    assert running.started_at == created_at + timedelta(seconds=2)
    assert completed.finished_at == created_at + timedelta(seconds=3)
    assert completed.result == {"ok": True}
    assert completed.project_id == "project-1"

    with pytest.raises(InvalidLifecycleTransition, match="completed -> running"):
        transition_run(completed, RunStatus.RUNNING)


def test_node_run_uses_same_logical_transition_rules() -> None:
    node_run = NodeRun(run_id="run-1", node_id="node-1", ordinal=1)
    queued = transition_node_run(node_run, RunStatus.QUEUED)
    running = transition_node_run(queued, RunStatus.RUNNING)
    waiting = transition_node_run(running, RunStatus.WAITING)

    assert waiting.status is RunStatus.WAITING
    assert waiting.finished_at is None


def test_attempt_yield_is_terminal_physical_outcome() -> None:
    attempt = Attempt(node_run_id="node-run-1", ordinal=1)
    running = transition_attempt(attempt, AttemptStatus.RUNNING)
    yielded = transition_attempt(running, AttemptStatus.YIELDED)

    assert yielded.finished_at is not None
    with pytest.raises(InvalidLifecycleTransition, match="yielded -> running"):
        transition_attempt(yielded, AttemptStatus.RUNNING)


# ── settling an open NodeRun (#226, ADR-082426-a47f) ───────────────


@pytest.mark.parametrize(
    "run_target",
    [RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.TIMED_OUT],
)
def test_an_open_node_run_settles_to_cancelled_whatever_its_run_did(
    run_target: RunStatus,
) -> None:
    """The node did not itself succeed, fail or time out — something outside it
    ended the work. Mirroring the Run's status would invent a physical outcome
    the node never had."""
    node_run = transition_node_run(
        transition_node_run(NodeRun(run_id="run-1", node_id="node-1", ordinal=1), RunStatus.QUEUED),
        RunStatus.RUNNING,
    )

    settled = settle_open_node_run(node_run, run_target)

    assert settled.status is RunStatus.CANCELLED
    assert settled.finished_at is not None
    assert settled.error == f"cancelled because its Run terminalized as {run_target.value}"


def test_every_open_status_can_be_settled() -> None:
    """The cascade must not be able to fail part-way through because one node
    happened to be parked rather than running."""
    node_run = NodeRun(run_id="run-1", node_id="node-1", ordinal=1)
    queued = transition_node_run(node_run, RunStatus.QUEUED)
    running = transition_node_run(queued, RunStatus.RUNNING)
    for open_node_run in (
        node_run,
        queued,
        running,
        transition_node_run(running, RunStatus.WAITING),
    ):
        assert settle_open_node_run(open_node_run, RunStatus.FAILED).status is RunStatus.CANCELLED


def test_settling_supersedes_an_accepted_paused_outcome() -> None:
    """`NodeRun` validates that its status *is* its accepted outcome's logical
    status, so a settled node cannot keep an acceptance reading `paused` — the
    record would claim both at once. The evidence survives on the Attempt."""
    node_run = NodeRun(run_id="run-1", node_id="node-1", ordinal=1)
    running = transition_node_run(
        transition_node_run(node_run, RunStatus.QUEUED), RunStatus.RUNNING
    )
    attempt = transition_attempt(
        transition_attempt(
            Attempt(node_run_id=node_run.node_run_id, ordinal=1), AttemptStatus.RUNNING
        ),
        AttemptStatus.COMPLETED,
        result={"paused": "for a human"},
    )
    outcome = AcceptedNodeOutcome(
        node_run_id=node_run.node_run_id,
        attempt_result=AttemptResult.from_attempt(attempt),
        logical_status=RunStatus.PAUSED,
        result={"paused": "for a human"},
    )
    paused = transition_node_run(
        running, RunStatus.PAUSED, result=outcome.result, accepted_outcome=outcome
    )
    assert paused.accepted_outcome is not None

    settled = settle_open_node_run(paused, RunStatus.CANCELLED)

    assert settled.status is RunStatus.CANCELLED
    assert settled.accepted_outcome is None


def test_settling_stamps_the_caller_s_clock() -> None:
    """So every node in one cascade carries the same `finished_at` as the Run,
    rather than a spread that reads like they ended at different moments."""
    at = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
    node_run = NodeRun(run_id="run-1", node_id="node-1", ordinal=1)

    settled = settle_open_node_run(node_run, RunStatus.CANCELLED, at=at)

    assert settled.finished_at == at


def test_transition_path_is_empty_when_there_is_nothing_to_do() -> None:
    assert transition_path(RunStatus.RUNNING, RunStatus.RUNNING) == ()


def test_transition_path_returns_the_single_legal_edge() -> None:
    assert transition_path(RunStatus.QUEUED, RunStatus.RUNNING) == (RunStatus.RUNNING,)


def test_transition_path_walks_the_gap_rather_than_jumping_it() -> None:
    """A node answered out of a HITL pause has to reach COMPLETED through the
    statuses the table actually has edges for."""
    assert transition_path(RunStatus.PAUSED, RunStatus.COMPLETED) == (
        RunStatus.QUEUED,
        RunStatus.RUNNING,
        RunStatus.COMPLETED,
    )


def test_transition_path_refuses_to_invent_an_exit_from_a_terminal_status() -> None:
    """Silently returning nothing here would hide a real disagreement between
    two records about work that is already finished."""
    with pytest.raises(ValueError, match="no legal transition path"):
        transition_path(RunStatus.COMPLETED, RunStatus.RUNNING)


def test_lifecycle_mutation_contracts() -> None:
    """Exact contracts for signatures, legacy migration, latest ordinals, earned completion, leases, and attempts."""
    kw = inspect.Parameter.KEYWORD_ONLY
    for fn, param in (
        (_logical_values, "at"),
        (transition_run, "at"),
        (transition_node_run, "at"),
        (renewed_lease, "at"),
        (renew_attempt_lease, "fencing_token"),
        (reclaim_attempt, "at"),
        (settle_open_node_run, "at"),
        (transition_attempt, "at"),
    ):
        assert inspect.signature(fn).parameters[param].kind is kw

    t0 = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
    t1 = t0 + timedelta(seconds=10)
    t2 = t0 + timedelta(seconds=20)

    # _logical_values started_at preservation & non-RUNNING transitions (L137)
    snap = GraphSnapshot.from_graph(_graph())
    run_created = Run(
        workspace_id="workspace-1",
        project_id="project-1",
        graph=snap,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    run_queued = transition_run(run_created, RunStatus.QUEUED, at=t0)
    assert run_queued.started_at is None
    run_timed_out = transition_run(run_queued, RunStatus.TIMED_OUT, at=t1)
    assert run_timed_out.started_at is None
    run_running = transition_run(run_queued, RunStatus.RUNNING, at=t1)
    assert run_running.started_at == t1
    run_waiting = transition_run(run_running, RunStatus.WAITING, at=t2)
    run_restarted = transition_run(run_waiting, RunStatus.RUNNING, at=t2 + timedelta(seconds=5))
    assert run_restarted.started_at == t1

    # _migrate_legacy_completed_node_run & transition_node_run (L161-171, L200, L208-209)
    done_att = transition_attempt(
        transition_attempt(Attempt(node_run_id="nr-leg", ordinal=1), AttemptStatus.RUNNING, at=t0),
        AttemptStatus.COMPLETED,
        at=t1,
        result={"ok": 1},
    )
    att_res = AttemptResult.from_attempt(done_att)
    ok_outcome = AcceptedNodeOutcome(
        node_run_id="nr-leg",
        attempt_result=att_res,
        logical_status=RunStatus.COMPLETED,
        result={"ok": 1},
        error=None,
    )
    legacy_nr = NodeRun.model_construct(
        node_run_id="nr-leg",
        run_id="run-1",
        node_id="n1",
        ordinal=1,
        status=RunStatus.COMPLETED,
        result={"ok": 1},
        error=None,
        accepted_outcome=None,
        created_at=t0,
        updated_at=t1,
        started_at=t0,
        finished_at=t1,
    )
    migrated = transition_node_run(legacy_nr, RunStatus.COMPLETED, accepted_outcome=ok_outcome)
    assert migrated.accepted_outcome == ok_outcome
    assert migrated.updated_at == t1

    # Matching non-interned error string succeeds (L171 is not)
    legacy_err_nr = legacy_nr.model_copy(update={"error": "".join(["e", "rr"])})
    ok_err_outcome = ok_outcome.model_copy(update={"error": "".join(["e", "rr"])})
    assert (
        transition_node_run(
            legacy_err_nr, RunStatus.COMPLETED, accepted_outcome=ok_err_outcome
        ).accepted_outcome
        == ok_err_outcome
    )

    # Mismatched error (both < and >) & mismatched result & non-completed outcome & double/missing outcome
    for bad_err_nr, bad_err_out in (("a", "b"), ("b", "a")):
        with pytest.raises(InvalidLifecycleTransition, match="error differs"):
            transition_node_run(
                legacy_nr.model_copy(update={"error": bad_err_nr}),
                RunStatus.COMPLETED,
                accepted_outcome=ok_outcome.model_copy(update={"error": bad_err_out}),
            )
    with pytest.raises(InvalidLifecycleTransition, match="result differs"):
        transition_node_run(
            legacy_nr,
            RunStatus.COMPLETED,
            accepted_outcome=ok_outcome.model_copy(update={"result": {"ok": 2}}),
        )
    for bad_ls in (RunStatus.CANCELLED, RunStatus.FAILED):
        with pytest.raises(InvalidLifecycleTransition, match="completed accepted outcome"):
            transition_node_run(
                legacy_nr,
                RunStatus.COMPLETED,
                accepted_outcome=ok_outcome.model_copy(update={"logical_status": bad_ls}),
            )
    with pytest.raises(InvalidLifecycleTransition, match="completed -> completed"):
        transition_node_run(legacy_nr, RunStatus.COMPLETED, accepted_outcome=None)
    with pytest.raises(InvalidLifecycleTransition, match="completed -> completed"):
        transition_node_run(migrated, RunStatus.COMPLETED, accepted_outcome=ok_outcome)

    # Non-legacy combinations return None from _migrate_legacy_completed_node_run (L161)
    assert (
        _migrate_legacy_completed_node_run(
            legacy_nr.model_copy(update={"status": RunStatus.CANCELLED}),
            RunStatus.COMPLETED,
            ok_outcome,
        )
        is None
    )
    assert (
        _migrate_legacy_completed_node_run(
            legacy_nr.model_copy(update={"status": RunStatus.RUNNING}),
            RunStatus.COMPLETED,
            ok_outcome,
        )
        is None
    )
    assert _migrate_legacy_completed_node_run(legacy_nr, RunStatus.CANCELLED, ok_outcome) is None
    assert _migrate_legacy_completed_node_run(legacy_nr, RunStatus.FAILED, ok_outcome) is None

    # transition_node_run L200 (requires AcceptedNodeOutcome) & L208-209 (superseding guard)
    nr_running = transition_node_run(
        transition_node_run(NodeRun(run_id="r1", node_id="n1", ordinal=1), RunStatus.QUEUED),
        RunStatus.RUNNING,
    )
    with pytest.raises(InvalidLifecycleTransition, match="AcceptedNodeOutcome"):
        transition_node_run(nr_running, RunStatus.COMPLETED, accepted_outcome=None)

    wait_att = transition_attempt(
        transition_attempt(
            Attempt(node_run_id=nr_running.node_run_id, ordinal=1),
            AttemptStatus.RUNNING,
            at=t0,
        ),
        AttemptStatus.COMPLETED,
        at=t1,
        result={"ok": 1},
    )
    wait_outcome = ok_outcome.model_copy(
        update={
            "node_run_id": nr_running.node_run_id,
            "attempt_result": AttemptResult.from_attempt(wait_att),
            "logical_status": RunStatus.WAITING,
        }
    )
    nr_wait_with_out = transition_node_run(
        nr_running, RunStatus.WAITING, result={"ok": 1}, accepted_outcome=wait_outcome
    )
    with pytest.raises(ValidationError):
        transition_node_run(nr_wait_with_out, RunStatus.PAUSED)

    nr_running_with_out = nr_running.model_construct(
        **{**nr_running.model_dump(mode="python"), "accepted_outcome": wait_outcome}
    )
    with pytest.raises(ValidationError):
        transition_node_run(nr_running_with_out, RunStatus.CANCELLED)

    # latest_node_runs ordinal ordering and tie-breaking (L246-248)
    nr_o1 = NodeRun(node_run_id="o1", run_id="r1", node_id="n1", ordinal=1)
    nr_o2a = NodeRun(node_run_id="o2a", run_id="r1", node_id="n1", ordinal=2)
    nr_o2b = NodeRun(node_run_id="o2b", run_id="r1", node_id="n1", ordinal=2)
    nr_o3 = NodeRun(node_run_id="o3", run_id="r1", node_id="n1", ordinal=3)
    assert latest_node_runs([nr_o2a, nr_o1, nr_o2b])["n1"].node_run_id == "o2a"
    assert latest_node_runs([nr_o3, nr_o1])["n1"].node_run_id == "o3"
    assert latest_node_runs([nr_o1, nr_o3])["n1"].node_run_id == "o3"

    # check_completion_is_earned (L291-296)
    def _nr(nid: str, st: RunStatus) -> NodeRun:
        return NodeRun.model_construct(
            node_run_id=f"nr-{nid}",
            run_id="r1",
            node_id=nid,
            ordinal=1,
            status=st,
            created_at=t0,
            updated_at=t0,
        )

    check_completion_is_earned(RunStatus.CANCELLED, [_nr("a", RunStatus.FAILED)])
    check_completion_is_earned(RunStatus.FAILED, [_nr("a", RunStatus.FAILED)])
    check_completion_is_earned(
        RunStatus.COMPLETED,
        [
            _nr("a", RunStatus.COMPLETED),
            _nr("b", RunStatus.RUNNING),
            _nr("c", RunStatus.WAITING),
            _nr("d", RunStatus.QUEUED),
            _nr("e", RunStatus.CREATED),
        ],
    )
    with pytest.raises(UnearnedRunCompletion):
        check_completion_is_earned(
            RunStatus.COMPLETED, [_nr("a", RunStatus.COMPLETED), _nr("b", RunStatus.FAILED)]
        )
    with pytest.raises(UnearnedRunCompletion):
        check_completion_is_earned(RunStatus.COMPLETED, [_nr("a", RunStatus.CANCELLED)])
    with pytest.raises(UnearnedRunCompletion):
        check_completion_is_earned(RunStatus.COMPLETED, [_nr("a", RunStatus.PAUSED)])

    # is_reclaimed_attempt (L333)
    att_reclaimed = Attempt.model_construct(
        attempt_id="a-rec",
        node_run_id="nr-1",
        ordinal=1,
        status=AttemptStatus.CANCELLED,
        cancellation_cause=CancellationCause.RECOVERED,
        error=reclaimed_attempt_error("worker-1"),
        created_at=t0,
    )
    assert is_reclaimed_attempt(att_reclaimed) is True
    assert (
        is_reclaimed_attempt(att_reclaimed.model_copy(update={"cancellation_cause": None})) is False
    )
    assert (
        is_reclaimed_attempt(
            att_reclaimed.model_copy(update={"cancellation_cause": CancellationCause.REQUESTED})
        )
        is False
    )
    assert (
        is_reclaimed_attempt(att_reclaimed.model_copy(update={"status": AttemptStatus.FAILED}))
        is False
    )

    # lease_is_expired & has_live_execution_lease (L349-354, L369-370)
    t_issued = t0 - timedelta(seconds=5)
    lease_past = ExecutionLease(
        node_run_id="nr-1",
        attempt_id="a1",
        lease_epoch=1,
        holder="h1",
        fencing_token="tok",
        issued_at=t_issued,
        expires_at=t0,
    )
    lease_eq = ExecutionLease(
        node_run_id="nr-1",
        attempt_id="a1",
        lease_epoch=1,
        holder="h1",
        fencing_token="tok",
        issued_at=t_issued,
        expires_at=datetime(2026, 8, 24, 12, 0, 10, tzinfo=UTC),
    )
    lease_fut = ExecutionLease(
        node_run_id="nr-1",
        attempt_id="a1",
        lease_epoch=1,
        holder="h1",
        fencing_token="tok",
        issued_at=t_issued,
        expires_at=t2,
    )
    lease_none_exp = ExecutionLease(
        node_run_id="nr-1",
        attempt_id="a1",
        lease_epoch=1,
        holder="h1",
        fencing_token="tok",
        issued_at=t_issued,
        expires_at=None,
    )

    def _att(st: AttemptStatus, lease: ExecutionLease | None) -> Attempt:
        return Attempt.model_construct(
            attempt_id="a1",
            node_run_id="nr-1",
            ordinal=1,
            status=st,
            execution_lease=lease,
            created_at=t0,
        )

    assert lease_is_expired(_att(AttemptStatus.COMPLETED, lease_past), t1) is False
    assert lease_is_expired(_att(AttemptStatus.RUNNING, None), t1) is False
    assert lease_is_expired(_att(AttemptStatus.RUNNING, lease_none_exp), t1) is False
    assert lease_is_expired(_att(AttemptStatus.RUNNING, lease_past), t1) is True
    assert lease_is_expired(_att(AttemptStatus.RUNNING, lease_eq), t1) is True
    assert lease_is_expired(_att(AttemptStatus.RUNNING, lease_fut), t1) is False

    assert has_live_execution_lease([_att(AttemptStatus.COMPLETED, lease_fut)], t1) is False
    assert has_live_execution_lease([_att(AttemptStatus.RUNNING, None)], t1) is False
    assert has_live_execution_lease([_att(AttemptStatus.RUNNING, lease_past)], t1) is False
    assert has_live_execution_lease([_att(AttemptStatus.RUNNING, lease_fut)], t1) is True
    assert has_live_execution_lease([_att(AttemptStatus.RUNNING, lease_none_exp)], t1) is True

    # renewed_lease (L383-385)
    assert renewed_lease(lease_fut, at=t1, ttl=timedelta(seconds=15)).expires_at == t1 + timedelta(
        seconds=15
    )
    with pytest.raises(ValueError, match="positive"):
        renewed_lease(lease_fut, at=t1, ttl=timedelta(seconds=0))
    with pytest.raises(ValueError, match="positive"):
        renewed_lease(lease_fut, at=t1, ttl=timedelta(seconds=-1))

    # renew_attempt_lease (L413-422) & reclaim_attempt (L432)
    with pytest.raises(StaleLeaseRenewal):
        renew_attempt_lease(
            _att(AttemptStatus.RUNNING, None), fencing_token="tok", ttl=timedelta(seconds=5), at=t1
        )
    for bad_tok in ("aaa", "zzz"):
        with pytest.raises(StaleLeaseRenewal):
            renew_attempt_lease(
                _att(AttemptStatus.RUNNING, lease_fut),
                fencing_token=bad_tok,
                ttl=timedelta(seconds=5),
                at=t1,
            )
    with pytest.raises(InvalidLifecycleTransition, match="cannot renew"):
        renew_attempt_lease(
            _att(AttemptStatus.COMPLETED, lease_fut),
            fencing_token="tok",
            ttl=timedelta(seconds=5),
            at=t1,
        )
    for exp_lease in (lease_past, lease_eq):
        with pytest.raises(InvalidLifecycleTransition, match="expired lease"):
            renew_attempt_lease(
                _att(AttemptStatus.RUNNING, exp_lease),
                fencing_token="tok",
                ttl=timedelta(seconds=5),
                at=t1,
            )
    renewed_att = renew_attempt_lease(
        _att(AttemptStatus.RUNNING, lease_fut),
        fencing_token="".join(["t", "o", "k"]),
        ttl=timedelta(seconds=30),
        at=t1,
    )
    assert renewed_att.execution_lease is not None
    assert renewed_att.execution_lease.expires_at == t1 + timedelta(seconds=30)
    renewed_none_exp = renew_attempt_lease(
        _att(AttemptStatus.RUNNING, lease_none_exp),
        fencing_token="tok",
        ttl=timedelta(seconds=30),
        at=t1,
    )
    assert renewed_none_exp.execution_lease is not None
    assert renewed_none_exp.execution_lease.expires_at == t1 + timedelta(seconds=30)

    rec_with_holder = reclaim_attempt(_att(AttemptStatus.RUNNING, lease_past), at=t1)
    assert "'h1'" in (rec_with_holder.error or "")
    assert rec_with_holder.cancellation_cause is CancellationCause.RECOVERED
    with pytest.raises(InvalidLifecycleTransition, match="no execution lease"):
        reclaim_attempt(_att(AttemptStatus.RUNNING, None), at=t1)

    # refuse_completion_under_terminal_run (L504)
    refuse_completion_under_terminal_run(RunStatus.RUNNING, "att-1")
    with pytest.raises(InvalidLifecycleTransition, match="terminal Run"):
        refuse_completion_under_terminal_run(RunStatus.CANCELLED, "att-1")

    # transition_attempt started_at boundaries (L531)
    att_created = Attempt(node_run_id="nr-1", ordinal=1)
    assert transition_attempt(att_created, AttemptStatus.CANCELLED, at=t0).started_at is None
    att_run = transition_attempt(att_created, AttemptStatus.RUNNING, at=t0)
    assert att_run.started_at == t0
    assert transition_attempt(att_run, AttemptStatus.TIMED_OUT, at=t2).started_at == t0
    att_run_no_start = Attempt.model_construct(
        attempt_id="a-ns",
        node_run_id="nr-1",
        ordinal=1,
        status=AttemptStatus.RUNNING,
        started_at=None,
        created_at=t0,
    )
    assert transition_attempt(att_run_no_start, AttemptStatus.TIMED_OUT, at=t2).started_at is None
