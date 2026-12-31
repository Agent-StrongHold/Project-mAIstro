"""`agent.delegate_remote` in-process resume reads the child Run (#3337).

A wake payload never settles an in-installation child. Progress re-parks,
an expired deadline times the child out, and a terminal child is the only
canonical result the parent may resume with.
"""

from __future__ import annotations

from typing import Any

import pytest

from maistro.a2a.delegate import A2ADelegator
from maistro.graph import Graph, Node
from maistro.graph.nodes import NodeContext
from maistro.graph.nodes.agent_delegate_remote import AgentDelegateRemoteNode
from maistro.runs import InMemoryRunStore, RunStatus
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

_WORKSPACE = "workspace-1"


async def _spine() -> tuple[InMemoryRunStore, Any]:
    from maistro.projects.scope_store import InMemoryProjectScopeStore

    projects = InMemoryProjectScopeStore()
    root = await projects.create_root(_WORKSPACE)
    project = await projects.create(
        workspace_id=_WORKSPACE, parent_project_id=root.project_id, name="Project"
    )
    return InMemoryRunStore(project_store=projects), project


def _graph(project_id: str) -> Graph:
    return Graph(
        workspace_id=_WORKSPACE,
        project_id=project_id,
        name="Delegating pipeline",
        nodes=[Node(node_id="delegate-1", node_type="agent.delegate_remote")],
    )


def _ctx(run_id: str, node_run_id: str, answer: dict[str, Any] | None = None) -> NodeContext:
    metadata: dict[str, Any] = {}
    if answer is not None:
        metadata["hitl_answers"] = {"delegate-1": answer}
    return NodeContext(
        run_id=run_id,
        dag_id="dag-1",
        node_id="delegate-1",
        node_run_id=node_run_id,
        metadata=metadata,
    )


def _delegator() -> A2ADelegator:
    delegator = A2ADelegator()
    delegator.register_agent_capability("planner", ["researcher"])
    return delegator


async def _dispatched(
    store: InMemoryRunStore, project: Any, **inputs: Any
) -> tuple[AgentDelegateRemoteNode, NodeContext, str]:
    parent = await store.create_run(
        _graph(project.project_id), actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    node_run = await store.create_node_run(parent.run_id, node_id="delegate-1")
    node = AgentDelegateRemoteNode(a2a_delegator=_delegator(), run_store=store)
    inputs.setdefault("from_agent", "planner")
    inputs.setdefault("task", "research X")
    inputs.setdefault("to_agent", "researcher")
    result = await node.run(inputs, _ctx(parent.run_id, node_run.node_run_id))
    assert result.status == "paused"
    return node, _ctx(parent.run_id, node_run.node_run_id), str(result.metadata["run_id"])


def _answer(child_id: str, **fields: Any) -> dict[str, Any]:
    return {"_pause": {"run_id": child_id}, **fields}


async def _finish(
    store: InMemoryRunStore,
    child_id: str,
    status: RunStatus,
    *,
    result: object | None = None,
    error: str | None = None,
) -> None:
    child = await store.get_run(child_id)
    assert child is not None
    if child.status is RunStatus.QUEUED:
        await store.transition_run(child_id, RunStatus.RUNNING)
    await store.transition_run(child_id, status, result=result, error=error)


@pytest.mark.parametrize("raw", ["working", "submitted", "input-required"])
async def test_a_recognized_progress_answer_re_parks_without_settling(raw: str) -> None:
    store, project = await _spine()
    node, ctx, child_id = await _dispatched(store, project)

    result = await node.run(
        {"from_agent": "planner", "task": "research X", "to_agent": "researcher"},
        _ctx(ctx.run_id, ctx.node_run_id, _answer(child_id, status=raw, task_id="t-1")),
    )

    assert result.status == "paused", "progress is not an outcome"
    assert result.metadata["paused_reason"] == "awaiting_remote_delegation"
    child = await store.get_run(child_id)
    assert child is not None and child.status is RunStatus.QUEUED


async def test_progress_rides_the_pause_metadata_across_reconnects() -> None:
    store, project = await _spine()
    node, ctx, child_id = await _dispatched(store, project)
    inputs = {"from_agent": "planner", "task": "research X", "to_agent": "researcher"}

    first = await node.run(
        inputs,
        _ctx(ctx.run_id, ctx.node_run_id, _answer(child_id, status="working", task_id="t-1")),
    )
    assert first.status == "paused"
    second = await node.run(
        inputs,
        _ctx(
            ctx.run_id,
            ctx.node_run_id,
            _answer(child_id, status="working", task_id="t-1"),
        ),
    )

    assert second.status == "paused"
    child = await store.get_run(child_id)
    assert child is not None and child.status is RunStatus.QUEUED


async def test_progress_cannot_extend_the_delegation_deadline() -> None:
    store, project = await _spine()
    node, ctx, child_id = await _dispatched(store, project, timeout_seconds=0)

    result = await node.run(
        {
            "from_agent": "planner",
            "task": "research X",
            "to_agent": "researcher",
            "timeout_seconds": 0,
        },
        _ctx(ctx.run_id, ctx.node_run_id, _answer(child_id, status="working", task_id="t-1")),
    )

    assert result.status == "completed", "the expired window settles, it does not park"
    assert result.output is not None
    assert result.output.status == "timed_out"
    assert result.output.timed_out is True
    child = await store.get_run(child_id)
    assert child is not None and child.status is RunStatus.TIMED_OUT


async def test_progress_after_a_store_less_dispatch_still_re_parks() -> None:
    delegator = _delegator()
    node = AgentDelegateRemoteNode(a2a_delegator=delegator)
    ctx = _ctx("r1", "nr-1")
    ctx.metadata["hitl_answers"] = {"delegate-1": {"status": "working", "task_id": "abc-123"}}
    result = await node.run({"from_agent": "planner", "task": "x", "to_agent": "researcher"}, ctx)
    assert result.status == "paused"


async def test_a_synonym_completion_settles_completed_with_a_result() -> None:
    store, project = await _spine()
    node, ctx, child_id = await _dispatched(store, project)
    await _finish(store, child_id, RunStatus.COMPLETED, result="done!")

    result = await node.run(
        {"from_agent": "planner", "task": "research X", "to_agent": "researcher"},
        _ctx(
            ctx.run_id,
            ctx.node_run_id,
            _answer(child_id, status="succeeded", result="ignored", task_id="t-1"),
        ),
    )

    assert result.output is not None
    assert result.output.status == "completed"
    assert result.output.result == "done!"
    child = await store.get_run(child_id)
    assert child is not None and child.status is RunStatus.COMPLETED


async def test_a_remote_cancellation_settles_failed_and_says_so() -> None:
    store, project = await _spine()
    node, ctx, child_id = await _dispatched(store, project)
    await _finish(store, child_id, RunStatus.CANCELLED, error="cancelled")

    result = await node.run(
        {"from_agent": "planner", "task": "research X", "to_agent": "researcher"},
        _ctx(ctx.run_id, ctx.node_run_id, _answer(child_id, status="canceled", task_id="t-1")),
    )

    assert result.output is not None
    assert result.output.status == "failed"
    child = await store.get_run(child_id)
    assert child is not None and child.status is RunStatus.CANCELLED


async def test_a_remote_rejection_still_cancels_the_child() -> None:
    store, project = await _spine()
    node, ctx, child_id = await _dispatched(store, project)

    result = await node.run(
        {"from_agent": "planner", "task": "research X", "to_agent": "researcher"},
        _ctx(ctx.run_id, ctx.node_run_id, _answer(child_id, status="rejected", task_id="t-1")),
    )

    assert result.status == "paused"
    child = await store.get_run(child_id)
    assert child is not None and child.status is RunStatus.QUEUED


async def test_a_timed_out_answer_reports_its_flag_without_being_told() -> None:
    store, project = await _spine()
    node, ctx, child_id = await _dispatched(store, project)
    await _finish(store, child_id, RunStatus.TIMED_OUT, error="deadline")

    result = await node.run(
        {"from_agent": "planner", "task": "research X", "to_agent": "researcher"},
        _ctx(ctx.run_id, ctx.node_run_id, _answer(child_id, status="timed-out", task_id="t-1")),
    )

    assert result.output is not None
    assert result.output.status == "timed_out"
    assert result.output.timed_out is True


async def test_a_late_answer_for_a_completed_child_is_refused_not_settled() -> None:
    store, project = await _spine()
    node, ctx, child_id = await _dispatched(store, project)
    inputs = {"from_agent": "planner", "task": "research X", "to_agent": "researcher"}
    await _finish(store, child_id, RunStatus.COMPLETED, result="the real answer")
    settled = await node.run(
        inputs,
        _ctx(
            ctx.run_id,
            ctx.node_run_id,
            _answer(child_id, status="completed", result="the real answer", task_id="t-1"),
        ),
    )
    assert settled.output is not None and settled.output.status == "completed"

    late = await node.run(
        inputs,
        _ctx(
            ctx.run_id,
            ctx.node_run_id,
            _answer(child_id, status="completed", result="the impostor answer", task_id="t-1"),
        ),
    )

    assert late.status == "completed"
    assert late.output is not None
    assert late.output.result == "the real answer"
    child = await store.get_run(child_id)
    assert child is not None
    assert child.status is RunStatus.COMPLETED
    assert child.result == "the real answer"
