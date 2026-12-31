"""Branch coverage for in-installation handoff settlement and child execution."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.graph import Graph, Node
from maistro.graph.nodes.agent_delegate_remote import (
    AgentDelegateRemoteNode,
    DelegateRemoteIn,
    _handoff_result_text,
)
from maistro.graph.nodes.agent_run import AgentRunFailed, AgentRunIn, AgentRunNode
from maistro.graph.nodes.base import (
    PAUSE_AWAITING_REMOTE_DELEGATION,
    RESUMED_PAUSE_KEY,
    NodeContext,
    _NodePaused,
)
from maistro.runs.consumption import ParkedPause, ScheduleAttemptExecutor
from maistro.runs.model import AcceptedNodeOutcome, AttemptResult, AttemptStatus, RunStatus
from maistro.runs.sources import IN_PROCESS_HANDOFF_SOURCE
from maistro.runs.store import RunIntegrityError
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.types.agent import AgentResponse

from .test_in_process_handoff import (
    CHILD_AGENT,
    CHILD_RESULT,
    PARENT_AGENT,
    TASK,
    WORKSPACE,
    _container,
)


def _ctx(*, user_id: str | None = "user-1") -> NodeContext:
    return NodeContext(
        run_id="run-1",
        dag_id="dag-1",
        node_id="agent",
        user_id=user_id,
        project_id="proj-1",
    )


class _Agent:
    async def handle(
        self, messages: list[dict[str, Any]], auth: Any = None, **_kwargs: Any
    ) -> AgentResponse:
        del messages, auth
        return AgentResponse(content=CHILD_RESULT, agent_name=CHILD_AGENT)


def test_handoff_result_text_reads_each_recorded_shape() -> None:
    assert _handoff_result_text(None) is None
    assert _handoff_result_text("done") == "done"
    assert _handoff_result_text({"result": "from-result"}) == "from-result"
    assert _handoff_result_text({"content": "from-content"}) == "from-content"
    assert _handoff_result_text({"output": "from-output"}) == "from-output"
    assert _handoff_result_text({"output": {"result": "nested"}}) == "nested"
    assert _handoff_result_text({"output": {}}) == "{}"
    assert _handoff_result_text(12) == "12"


@pytest.mark.asyncio
async def test_agent_run_refuses_a_missing_target_or_caller() -> None:
    node = AgentRunNode(agents={CHILD_AGENT: _Agent(), "mute": object()})
    with pytest.raises(AgentRunFailed, match="no target agent"):
        await node._execute(AgentRunIn(task=TASK, to_agent="  "), _ctx())
    with pytest.raises(AgentRunFailed, match="not on this installation"):
        await node._execute(AgentRunIn(task=TASK, to_agent="missing"), _ctx())
    with pytest.raises(AgentRunFailed, match="cannot execute"):
        await node._execute(AgentRunIn(task=TASK, to_agent="mute"), _ctx())
    with pytest.raises(AgentRunFailed, match="no caller identity"):
        await node._execute(AgentRunIn(task=TASK, to_agent=CHILD_AGENT), _ctx(user_id=""))
    with pytest.raises(TimeoutError, match="deadline elapsed"):
        await node._execute(
            AgentRunIn(task=TASK, to_agent=CHILD_AGENT, timeout_seconds=0),
            _ctx(),
        )


@pytest.mark.asyncio
async def test_agent_run_returns_the_target_answer() -> None:
    node = AgentRunNode(agents={CHILD_AGENT: _Agent()})
    out = await node._execute(AgentRunIn(task=TASK, to_agent=CHILD_AGENT), _ctx())
    assert out.result == CHILD_RESULT
    assert out.agent_name == CHILD_AGENT


def test_in_process_target_resolution_names_the_roster_agent() -> None:
    node = AgentDelegateRemoteNode(agents={CHILD_AGENT: _Agent()})
    assert node._resolve_in_process_target(DelegateRemoteIn(task=TASK)) == CHILD_AGENT
    crowded = AgentDelegateRemoteNode(agents={CHILD_AGENT: _Agent(), PARENT_AGENT: _Agent()})
    with pytest.raises(ValueError, match="requires a target agent"):
        crowded._resolve_in_process_target(DelegateRemoteIn(task=TASK))
    with pytest.raises(ValueError, match="not on this installation"):
        crowded._resolve_in_process_target(DelegateRemoteIn(task=TASK, to_agent="missing"))


@pytest.mark.asyncio
async def test_live_child_timeout_reads_the_recorded_deadline() -> None:
    container, project_id, _agent = await _container()
    try:
        node = AgentDelegateRemoteNode(run_store=container.run_store)
        child = await container.run_store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="child",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            provenance={"admission_source": IN_PROCESS_HANDOFF_SOURCE},
        )
        assert await node._timeout_live_in_process_child(child, child.run_id) is None
        child.provenance["handoff_deadline_at"] = "not-a-date"
        assert await node._timeout_live_in_process_child(child, child.run_id) is None
        child.provenance["handoff_deadline_at"] = datetime.now().isoformat()
        assert await node._timeout_live_in_process_child(child, child.run_id) is None
        child.provenance["handoff_deadline_at"] = (
            datetime.now(UTC) + timedelta(hours=1)
        ).isoformat()
        assert await node._timeout_live_in_process_child(child, child.run_id) is None
        await container.run_store.transition_run(child.run_id, RunStatus.RUNNING)
        child.provenance["handoff_deadline_at"] = (
            datetime.now(UTC) - timedelta(seconds=1)
        ).isoformat()
        timed = await node._timeout_live_in_process_child(child, child.run_id)
        assert timed is not None
        assert timed.status == "timed_out"
        stored = await container.run_store.get_run(child.run_id)
        assert stored is not None
        assert stored.status is RunStatus.TIMED_OUT
    finally:
        await container.aclose()


@pytest.mark.asyncio
async def test_paused_node_lookup_covers_match_fallback_and_miss() -> None:
    container, project_id, _agent = await _container()
    try:
        executor = ScheduleAttemptExecutor(container.run_store)
        single = await container.run_store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="single",
                nodes=[Node(node_id="only", node_type="agent.run")],
            ),
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        pause = ParkedPause(
            node_run_id="nr",
            node_id="other",
            reason=PAUSE_AWAITING_REMOTE_DELEGATION,
            resume_at=None,
            metadata={},
        )
        assert executor._paused_node(single, pause).node_id == "only"
        multi = await container.run_store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="multi",
                nodes=[
                    Node(node_id="prep", node_type="test"),
                    Node(node_id="delegate", node_type="agent.delegate_remote"),
                ],
            ),
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        matched = ParkedPause(
            node_run_id="nr",
            node_id="delegate",
            reason=PAUSE_AWAITING_REMOTE_DELEGATION,
            resume_at=None,
            metadata={},
        )
        assert executor._paused_node(multi, matched).node_id == "delegate"
        missing = ParkedPause(
            node_run_id="nr",
            node_id="absent",
            reason=PAUSE_AWAITING_REMOTE_DELEGATION,
            resume_at=None,
            metadata={},
        )
        with pytest.raises(RunIntegrityError, match="no Graph node"):
            executor._paused_node(multi, missing)
    finally:
        await container.aclose()


async def _park_parent(container: Any, project_id: str, child_id: str) -> Any:
    store = container.run_store
    parent = await store.create_run(
        Graph(
            workspace_id=WORKSPACE,
            project_id=project_id,
            name="handoff",
            nodes=[Node(node_id="delegate", node_type="agent.delegate_remote")],
        ),
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    await store.transition_run(parent.run_id, RunStatus.RUNNING)
    node_run = await store.create_node_run(parent.run_id, node_id="delegate")
    await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
    node_run = await store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
    attempt = await store.create_attempt(node_run.node_run_id)
    await store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)
    await store.transition_attempt(
        attempt.attempt_id,
        AttemptStatus.YIELDED,
        result={
            "paused_reason": PAUSE_AWAITING_REMOTE_DELEGATION,
            "metadata": {"run_id": child_id, "mode": "in_process"},
        },
    )
    await store.transition_node_run(node_run.node_run_id, RunStatus.PAUSED)
    await store.transition_run(parent.run_id, RunStatus.PAUSED)
    return parent


@pytest.mark.asyncio
async def test_settlement_skips_a_parent_whose_child_is_missing_or_foreign() -> None:
    container, project_id, _agent = await _container()
    try:
        missing = await _park_parent(container, project_id, "no-such-child")
        assert await container.settle_in_process_handoffs() == 0
        still = await container.run_store.get_run(missing.run_id)
        assert still is not None and still.status is RunStatus.PAUSED

        foreign = await container.run_store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="foreign",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        parent = await _park_parent(container, project_id, foreign.run_id)
        assert await container.settle_in_process_handoffs() == 0
        parked = await container.run_store.get_run(parent.run_id)
        assert parked is not None and parked.status is RunStatus.PAUSED
    finally:
        await container.aclose()


@pytest.mark.asyncio
async def test_settlement_waits_for_a_live_child_and_times_out_an_expired_one() -> None:
    container, project_id, _agent = await _container()
    store = container.run_store
    try:
        live = await store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="live-child",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            provenance={
                "admission_source": IN_PROCESS_HANDOFF_SOURCE,
                "handoff_deadline_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            },
        )
        await store.transition_run(live.run_id, RunStatus.RUNNING)
        parent = await _park_parent(container, project_id, live.run_id)
        assert await container.settle_in_process_handoffs() == 0
        waiting = await store.get_run(parent.run_id)
        assert waiting is not None and waiting.status is RunStatus.PAUSED

        expired = await store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="expired-child",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            provenance={
                "admission_source": IN_PROCESS_HANDOFF_SOURCE,
                "handoff_deadline_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
            },
        )
        await store.transition_run(expired.run_id, RunStatus.RUNNING)
        expired_parent = await _park_parent(container, project_id, expired.run_id)
        assert await container.settle_in_process_handoffs() >= 1
        child = await store.get_run(expired.run_id)
        assert child is not None and child.status is RunStatus.TIMED_OUT
        settled = await store.get_run(expired_parent.run_id)
        assert settled is not None and settled.status is not RunStatus.PAUSED
    finally:
        await container.aclose()


@pytest.mark.asyncio
async def test_settlement_fails_a_waiting_child_whose_attempt_failed() -> None:
    container, project_id, _agent = await _container()
    store = container.run_store
    try:
        child = await store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="failed-child",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            provenance={"admission_source": IN_PROCESS_HANDOFF_SOURCE},
        )
        await store.transition_run(child.run_id, RunStatus.RUNNING)
        node_run = await store.create_node_run(child.run_id, node_id="agent")
        await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
        node_run = await store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
        attempt = await store.create_attempt(node_run.node_run_id)
        await store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)
        await store.transition_attempt(
            attempt.attempt_id, AttemptStatus.FAILED, error="agent failed"
        )
        await store.transition_node_run(
            node_run.node_run_id, RunStatus.FAILED, error="agent failed"
        )
        await store.transition_run(child.run_id, RunStatus.WAITING, error="agent failed")
        parent = await _park_parent(container, project_id, child.run_id)
        assert await container._fail_parked_handoff_child(await store.get_run(child.run_id))
        failed = await store.get_run(child.run_id)
        assert failed is not None and failed.status is RunStatus.FAILED
        assert await container.settle_in_process_handoffs() >= 1
        settled = await store.get_run(parent.run_id)
        assert settled is not None and settled.status is not RunStatus.PAUSED
    finally:
        await container.aclose()


@pytest.mark.asyncio
async def test_handoff_deadline_helpers_reject_unusable_timestamps() -> None:
    container, project_id, _agent = await _container()
    try:
        plain = await container.run_store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="plain",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        assert container._handoff_deadline(plain) is None
        child = await container.run_store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="child",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            provenance={"admission_source": IN_PROCESS_HANDOFF_SOURCE},
        )
        assert container._handoff_deadline(child) is None
        child.provenance["handoff_deadline_at"] = "nope"
        assert container._handoff_deadline(child) is None
        child.provenance["handoff_deadline_at"] = datetime.now().isoformat()
        assert container._handoff_deadline(child) is None
        assert await container._timeout_handoff_child(child, datetime.now(UTC)) is False
        child.provenance["handoff_deadline_at"] = (
            datetime.now(UTC) + timedelta(hours=1)
        ).isoformat()
        assert await container._timeout_handoff_child(child, datetime.now(UTC)) is False
        child.provenance["handoff_deadline_at"] = (
            datetime.now(UTC) - timedelta(seconds=1)
        ).isoformat()
        timed = await container._execute_handoff_or_run(
            ScheduleAttemptExecutor(container.run_store), child
        )
        assert timed is not None
        assert timed.status is RunStatus.TIMED_OUT
    finally:
        await container.aclose()


def test_resume_payload_rebuilds_an_in_process_answer_from_the_carried_pause() -> None:
    node = AgentDelegateRemoteNode()
    ctx = NodeContext(
        run_id="parent",
        dag_id="dag",
        node_id="delegate",
        metadata={RESUMED_PAUSE_KEY: {"run_id": "child-1"}},
    )
    payload = node._resume_payload(DelegateRemoteIn(task=TASK, to_agent=CHILD_AGENT), ctx)
    assert payload == {
        "status": "completed",
        "run_id": "child-1",
        "_pause": {"metadata": {"run_id": "child-1"}, "run_id": "child-1"},
    }


@pytest.mark.asyncio
async def test_in_process_dispatch_requires_the_parent_node_run() -> None:
    container, project_id, _agent = await _container()
    try:
        parent = await container.run_store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="parent",
                nodes=[Node(node_id="delegate", node_type="agent.delegate_remote")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        node = AgentDelegateRemoteNode(
            run_store=container.run_store,
            agents={CHILD_AGENT: _Agent()},
        )
        ctx = NodeContext(
            run_id=parent.run_id,
            dag_id=parent.graph.graph_id,
            node_id="delegate",
            user_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            workspace_id=WORKSPACE,
            project_id=project_id,
        )
        await container.run_store.transition_run(parent.run_id, RunStatus.RUNNING)
        with pytest.raises(RunIntegrityError, match="node_run_id"):
            await node._dispatch_in_process(
                DelegateRemoteIn(task=TASK, to_agent=CHILD_AGENT, from_agent=PARENT_AGENT),
                ctx,
                verdict=type("Verdict", (), {"clean": True})(),
            )
    finally:
        await container.aclose()


@pytest.mark.asyncio
async def test_resume_reparks_a_live_child_and_reads_a_completed_node_result() -> None:
    container, project_id, _agent = await _container()
    store = container.run_store
    try:
        node = AgentDelegateRemoteNode(run_store=store, agents={CHILD_AGENT: _Agent()})
        live = await store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="live",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            provenance={"admission_source": IN_PROCESS_HANDOFF_SOURCE},
        )
        ctx = NodeContext(run_id="parent", dag_id="dag", node_id="delegate")
        inputs = DelegateRemoteIn(task=TASK, to_agent=CHILD_AGENT)
        with pytest.raises(_NodePaused):
            await node._resume_in_process(
                inputs, ctx, {"status": "completed", "run_id": live.run_id}
            )
        done = await store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="done",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        await store.transition_run(done.run_id, RunStatus.RUNNING)
        node_run = await store.create_node_run(done.run_id, node_id="agent")
        await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
        node_run = await store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
        await store.transition_run(done.run_id, RunStatus.COMPLETED)
        outcome = await node._in_process_child_outcome(
            await store.get_run(done.run_id), done.run_id
        )
        assert outcome.status == "completed"
        with pytest.raises(_NodePaused):
            node._resume_missing_in_process_child(
                inputs, {"status": "working", "task_id": "t1"}, "missing"
            )
        detached = AgentDelegateRemoteNode()
        with pytest.raises(_NodePaused):
            detached._resume_missing_in_process_child(
                inputs, {"status": "working", "task_id": "t1"}, "missing"
            )
        finished = detached._resume_missing_in_process_child(
            inputs,
            {"status": "failed", "task_id": "t1", "error": "gone", "timed_out": False},
            "missing",
        )
        assert finished.status == "failed"
        assert finished.error == "gone"
    finally:
        await container.aclose()


@pytest.mark.asyncio
async def test_settlement_covers_empty_pause_limit_and_durable_refusal() -> None:
    container, project_id, _agent = await _container()
    store = container.run_store
    try:
        blank = await _park_parent(container, project_id, "")
        bare = await store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="bare",
                nodes=[Node(node_id="delegate", node_type="agent.delegate_remote")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        await store.transition_run(bare.run_id, RunStatus.RUNNING)
        await store.transition_run(bare.run_id, RunStatus.PAUSED)
        await store.create_node_run(bare.run_id, node_id="delegate")
        assert (
            await container._settle_one_handoff(
                blank,
                ScheduleAttemptExecutor(store),
                moment=__import__("datetime").datetime.now(__import__("datetime").UTC),
                terminal=__import__(
                    "maistro.runs.model", fromlist=["TERMINAL_RUN_STATUSES"]
                ).TERMINAL_RUN_STATUSES,
                source=IN_PROCESS_HANDOFF_SOURCE,
                pause_reason=PAUSE_AWAITING_REMOTE_DELEGATION,
            )
            is False
        )
        assert await container._handoff_pause_for(bare) is None

        child = await store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="done-child",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            provenance={"admission_source": IN_PROCESS_HANDOFF_SOURCE},
        )
        await store.transition_run(child.run_id, RunStatus.RUNNING)
        await store.transition_run(child.run_id, RunStatus.COMPLETED, result=CHILD_RESULT)
        parent = await _park_parent(container, project_id, child.run_id)

        class _Durable:
            async def get(self, run_id: str) -> object:
                del run_id
                return object()

            async def submit_external_result(self, *_args: Any, **_kwargs: Any) -> None:
                raise KeyError("no continuation")

        container.graph_run_store = _Durable()  # type: ignore[assignment]
        assert await container.settle_in_process_handoffs(limit=1) == 0
        parked = await store.get_run(parent.run_id)
        assert parked is not None and parked.status is RunStatus.PAUSED
    finally:
        await container.aclose()


@pytest.mark.asyncio
async def test_handoff_child_failure_and_timeout_refuse_illegal_transitions() -> None:
    container, project_id, _agent = await _container()
    store = container.run_store
    try:
        waiting = await store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="waiting",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            provenance={"admission_source": IN_PROCESS_HANDOFF_SOURCE},
        )
        assert await container._fail_parked_handoff_child(waiting) is False
        await store.transition_run(waiting.run_id, RunStatus.RUNNING)
        await store.transition_run(waiting.run_id, RunStatus.WAITING)
        node_run = await store.create_node_run(waiting.run_id, node_id="agent")
        assert (
            await container._fail_parked_handoff_child(await store.get_run(waiting.run_id)) is False
        )
        await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
        node_run = await store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
        attempt = await store.create_attempt(node_run.node_run_id)
        await store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)
        await store.transition_attempt(attempt.attempt_id, AttemptStatus.FAILED, error="boom")

        async def _refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("transition refused")

        original = store.transition_run
        store.transition_run = _refuse  # type: ignore[method-assign]
        assert (
            await container._fail_parked_handoff_child(await store.get_run(waiting.run_id)) is False
        )
        child = await store.get_run(waiting.run_id)
        assert child is not None
        child.provenance["handoff_deadline_at"] = (
            datetime.now(UTC) - timedelta(seconds=1)
        ).isoformat()
        assert await container._timeout_handoff_child(child, datetime.now(UTC)) is False
        store.transition_run = original  # type: ignore[method-assign]
    finally:
        await container.aclose()


async def _completed_child(store: Any, project_id: str) -> Any:
    child = await store.create_run(
        Graph(
            workspace_id=WORKSPACE,
            project_id=project_id,
            name="done-child",
            nodes=[Node(node_id="agent", node_type="agent.run")],
        ),
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance={"admission_source": IN_PROCESS_HANDOFF_SOURCE},
    )
    await store.transition_run(child.run_id, RunStatus.RUNNING)
    await store.transition_run(child.run_id, RunStatus.COMPLETED, result=CHILD_RESULT)
    return child


@pytest.mark.asyncio
async def test_settlement_stops_at_the_limit_and_refuses_a_lost_timeout() -> None:
    container, project_id, _agent = await _container()
    store = container.run_store
    try:
        first = await _completed_child(store, project_id)
        second = await _completed_child(store, project_id)
        await _park_parent(container, project_id, first.run_id)
        await _park_parent(container, project_id, second.run_id)
        assert await container.settle_in_process_handoffs(limit=1) == 1

        expired = await store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="expired",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            provenance={
                "admission_source": IN_PROCESS_HANDOFF_SOURCE,
                "handoff_deadline_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
            },
        )
        await store.transition_run(expired.run_id, RunStatus.RUNNING)
        parent = await _park_parent(container, project_id, expired.run_id)

        async def _refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("transition refused")

        original = store.transition_run
        store.transition_run = _refuse  # type: ignore[method-assign]
        assert (
            await container._timeout_expired_handoff_child(await store.get_run(expired.run_id))
            is None
        )
        store.transition_run = original  # type: ignore[method-assign]

        real_get = store.get_run

        async def _vanish(run_id: str) -> Any:
            if run_id == expired.run_id:
                current = await real_get(run_id)
                if current is not None and current.status is RunStatus.TIMED_OUT:
                    return None
            return await real_get(run_id)

        store.get_run = _vanish  # type: ignore[method-assign]
        timed = await container._terminal_or_timed_out_child(
            await real_get(expired.run_id),
            expired.run_id,
            datetime.now(UTC),
            {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.TIMED_OUT, RunStatus.CANCELLED},
        )
        assert timed is None
        store.get_run = real_get  # type: ignore[method-assign]
        still = await store.get_run(parent.run_id)
        assert still is not None and still.status is RunStatus.PAUSED

        bare = await store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="bare-timeout",
                nodes=[Node(node_id="agent", node_type="agent.run")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            provenance={"admission_source": IN_PROCESS_HANDOFF_SOURCE},
        )
        assert await container._timeout_handoff_child(bare, datetime.now(UTC)) is False
        bare.provenance["handoff_deadline_at"] = "not-a-date"
        assert await container._timeout_handoff_child(bare, datetime.now(UTC)) is False
    finally:
        await container.aclose()


@pytest.mark.asyncio
async def test_resume_covers_durable_success_claim_failure_and_parent_completion() -> None:
    container, project_id, _agent = await _container()
    store = container.run_store
    try:
        child = await _completed_child(store, project_id)
        parent = await _park_parent(container, project_id, child.run_id)
        pause = await container._handoff_pause_for(parent)
        assert pause is not None

        class _Durable:
            async def get(self, run_id: str) -> object:
                del run_id
                return object()

            async def submit_external_result(self, *_args: Any, **_kwargs: Any) -> None:
                return None

        async def _resumed(*_args: Any, **_kwargs: Any) -> None:
            return None

        container.graph_run_store = _Durable()  # type: ignore[assignment]
        monkey = pytest.MonkeyPatch()
        monkey.setattr("maistro.graph.durable_runs.resume_durable_graph", _resumed)
        try:
            assert await container._resume_handoff_parent(
                parent, pause, await store.get_run(child.run_id), ScheduleAttemptExecutor(store)
            )
        finally:
            monkey.undo()
        container.graph_run_store = None

        refused = await _park_parent(container, project_id, child.run_id)

        async def _refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("claim refused")

        original = store.transition_run
        store.transition_run = _refuse  # type: ignore[method-assign]
        assert (
            await container._resume_handoff_parent(
                refused, pause, await store.get_run(child.run_id), ScheduleAttemptExecutor(store)
            )
            is False
        )
        store.transition_run = original  # type: ignore[method-assign]

        class _Broken:
            async def resume_answered(self, *_args: Any, **_kwargs: Any) -> None:
                raise RuntimeError("resume failed")

        broken_parent = await _park_parent(container, project_id, child.run_id)
        broken_pause = await container._handoff_pause_for(broken_parent)
        assert broken_pause is not None
        assert (
            await container._resume_handoff_parent(
                broken_parent,
                broken_pause,
                await store.get_run(child.run_id),
                _Broken(),
            )
            is False
        )
        reparked = await store.get_run(broken_parent.run_id)
        assert reparked is not None and reparked.status is RunStatus.PAUSED

        await container._complete_resumed_handoff_parent("missing-parent")
        unfinished = await store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="unfinished",
                nodes=[Node(node_id="delegate", node_type="agent.delegate_remote")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        await store.transition_run(unfinished.run_id, RunStatus.RUNNING)
        await container._complete_resumed_handoff_parent(unfinished.run_id)
        still_running = await store.get_run(unfinished.run_id)
        assert still_running is not None and still_running.status is RunStatus.RUNNING

        finished = await store.create_run(
            Graph(
                workspace_id=WORKSPACE,
                project_id=project_id,
                name="finished",
                nodes=[Node(node_id="delegate", node_type="agent.delegate_remote")],
            ),
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        await store.transition_run(finished.run_id, RunStatus.RUNNING)
        node_run = await store.create_node_run(finished.run_id, node_id="delegate")
        await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
        node_run = await store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
        attempt = await store.create_attempt(node_run.node_run_id)
        await store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)
        attempt = await store.transition_attempt(
            attempt.attempt_id, AttemptStatus.COMPLETED, result={"result": CHILD_RESULT}
        )
        outcome = AcceptedNodeOutcome(
            node_run_id=node_run.node_run_id,
            attempt_result=AttemptResult.from_attempt(attempt),
            logical_status=RunStatus.COMPLETED,
            result={"result": CHILD_RESULT},
        )
        await store.transition_node_run(
            node_run.node_run_id,
            RunStatus.COMPLETED,
            result={"result": CHILD_RESULT},
            accepted_outcome=outcome,
        )
        await container._complete_resumed_handoff_parent(finished.run_id)
        done = await store.get_run(finished.run_id)
        assert done is not None and done.status is RunStatus.COMPLETED
    finally:
        await container.aclose()


@pytest.mark.asyncio
async def test_receipt_waker_reads_a_plain_status_string() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    container, _project_id, _agent = await _container()
    try:
        store = SimpleNamespace(submit_external_result=AsyncMock())
        container.graph_run_store = store
        await container.wake_external_graph_result(
            SimpleNamespace(
                metadata={"parent_run_id": "run-1", "parent_node_id": "work"},
                status="completed",
                id="t-plain",
                result="r",
                error=None,
            )
        )
        store.submit_external_result.assert_awaited_once()
    finally:
        await container.aclose()
