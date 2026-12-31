"""In-installation agent handoff runs as an ordinary child Run (#3337).

The current in-process path queues an A2A task in memory and parks the parent
on ``awaiting_remote_delegation``. Nothing executes that task, so the child
Run stays a projection and the parent never resumes with a result.
"""

from __future__ import annotations

from typing import Any

from maistro.container import Container, create_container
from maistro.goals.model import GoalRevisionDraft
from maistro.runs.admission import admit_direct_work
from maistro.runs.model import TERMINAL_RUN_STATUSES, RunStatus
from maistro.runs.sources import GOAL_RECONCILIATION_SOURCE
from maistro.runs.task_kinds import DELEGATE_NODE_KIND, GOAL_RECONCILIATION_AGENT
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.types.agent import AgentResponse
from maistro.types.config import AgentConfig

WORKSPACE = "ws-in-process-handoff"
PARENT_AGENT = "planner"
CHILD_AGENT = "researcher"
TASK = "summarize the incident"
CHILD_RESULT = "incident summarized"


class _RecordingAgent:
    """A roster agent that records the handed-off task and returns a result."""

    def __init__(self, result: str) -> None:
        self.result = result
        self.tasks: list[str] = []

    async def handle(
        self, messages: list[dict[str, Any]], auth: Any = None, **_kwargs: Any
    ) -> AgentResponse:
        text = ""
        for message in reversed(messages):
            if message.get("role") == "user":
                text = str(message.get("content") or "")
                break
        self.tasks.append(text)
        return AgentResponse(content=self.result, agent_name=CHILD_AGENT)


async def _container() -> tuple[Container, str, _RecordingAgent]:
    container = await create_container(
        AgentConfig(
            router_api_key="test-key",
            database_url="sqlite://",
            workspace_id=WORKSPACE,
        )
    )
    root = await container.project_scope_store.create_root(WORKSPACE)
    agent = _RecordingAgent(CHILD_RESULT)
    container.agents[CHILD_AGENT] = agent  # type: ignore[assignment]
    container.agents[PARENT_AGENT] = agent  # type: ignore[assignment]
    delegator = container.a2a_delegator
    if delegator is not None:
        register = getattr(delegator, "register_agent_capability", None)
        if callable(register):
            register(PARENT_AGENT, [CHILD_AGENT])
            register(GOAL_RECONCILIATION_AGENT, [CHILD_AGENT])
    return container, root.project_id, agent


async def _drive(container: Container, *, rounds: int = 8) -> None:
    """Run the same admitted-work ticks a production cadence would run."""
    for _ in range(rounds):
        await container.execute_admitted_runs()
        settle = getattr(container, "settle_in_process_handoffs", None)
        if callable(settle):
            await settle()
        await container.resume_parked_runs()


async def _child_of(container: Container, parent_run_id: str) -> Any:
    found = [
        run
        for run in await container.run_store.list_recent_runs(WORKSPACE, limit=100)
        if run.parent_run_id == parent_run_id
    ]
    assert len(found) == 1, f"expected one child Run of {parent_run_id}, got {found!r}"
    return found[0]


async def test_in_installation_handoff_executes_child_and_resumes_parent() -> None:
    container, project_id, agent = await _container()
    try:
        parent = await admit_direct_work(
            container.run_store,
            workspace_id=WORKSPACE,
            project_id=project_id,
            node_type=DELEGATE_NODE_KIND,
            name="handoff",
            source=GOAL_RECONCILIATION_SOURCE,
            parameters={
                "from_agent": PARENT_AGENT,
                "task": TASK,
                "to_agent": CHILD_AGENT,
            },
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            initial_status=RunStatus.QUEUED,
        )

        await _drive(container)

        child = await _child_of(container, parent.run_id)
        assert child.parent_run_id == parent.run_id
        assert child.parent_node_run_id
        assert child.project_id == parent.project_id
        assert child.status in TERMINAL_RUN_STATUSES, (
            f"child Run {child.run_id} stayed {child.status.value}; "
            "in-installation handoff must execute on the regular queue"
        )
        assert agent.tasks == [TASK]

        settled_parent = await container.run_store.get_run(parent.run_id)
        assert settled_parent is not None
        assert settled_parent.status is RunStatus.COMPLETED, (
            f"parent Run stayed {settled_parent.status.value}; it must resume with the child result"
        )
        parent_nodes = await container.run_store.list_node_runs(parent.run_id)
        assert parent_nodes
        result = parent_nodes[0].result
        assert result is not None
        rendered = result if isinstance(result, str) else str(result)
        assert CHILD_RESULT in rendered
    finally:
        await container.aclose()


async def test_handoff_child_stays_in_the_parent_project() -> None:
    container, project_id, _agent = await _container()
    try:
        other = await container.project_scope_store.create(
            workspace_id=WORKSPACE,
            parent_project_id=project_id,
            name="Other",
        )
        parent = await admit_direct_work(
            container.run_store,
            workspace_id=WORKSPACE,
            project_id=project_id,
            node_type=DELEGATE_NODE_KIND,
            name="handoff",
            source=GOAL_RECONCILIATION_SOURCE,
            parameters={
                "from_agent": PARENT_AGENT,
                "task": TASK,
                "to_agent": CHILD_AGENT,
                "to_project_id": other.project_id,
            },
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            initial_status=RunStatus.QUEUED,
        )
        await container.execute_admitted_runs()
        children = [
            run
            for run in await container.run_store.list_recent_runs(WORKSPACE, limit=100)
            if run.parent_run_id == parent.run_id
        ]
        assert children == []
        settled = await container.run_store.get_run(parent.run_id)
        assert settled is not None
        assert settled.status in {RunStatus.FAILED, RunStatus.WAITING, RunStatus.PAUSED}
    finally:
        await container.aclose()


async def test_handoff_child_times_out_when_it_cannot_finish() -> None:
    container, project_id, agent = await _container()
    try:

        async def _hang(
            messages: list[dict[str, Any]], auth: Any = None, **_kwargs: Any
        ) -> AgentResponse:
            await __import__("asyncio").sleep(30)
            return AgentResponse(content="late", agent_name=CHILD_AGENT)

        agent.handle = _hang  # type: ignore[method-assign]
        parent = await admit_direct_work(
            container.run_store,
            workspace_id=WORKSPACE,
            project_id=project_id,
            node_type=DELEGATE_NODE_KIND,
            name="handoff",
            source=GOAL_RECONCILIATION_SOURCE,
            parameters={
                "from_agent": PARENT_AGENT,
                "task": TASK,
                "to_agent": CHILD_AGENT,
                "timeout_seconds": 0,
            },
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            initial_status=RunStatus.QUEUED,
        )
        await container.execute_admitted_runs()
        await container.settle_in_process_handoffs()
        child = await _child_of(container, parent.run_id)
        assert child.status is RunStatus.TIMED_OUT
        await _drive(container)
        settled_parent = await container.run_store.get_run(parent.run_id)
        assert settled_parent is not None
        assert settled_parent.status in TERMINAL_RUN_STATUSES
    finally:
        await container.aclose()


async def test_goal_reconciliation_handoff_reaches_a_terminal_state() -> None:
    container, project_id, agent = await _container()
    try:
        container.agents["goal-agent"] = agent  # type: ignore[assignment]
        goal = await container.goal_store.create_goal(
            workspace_id=WORKSPACE,
            project_id=project_id,
            agent_id=CHILD_AGENT,
            draft=GoalRevisionDraft(desired_state=TASK, author=CHILD_AGENT),
            goal_id="g-handoff",
        )
        assert await container.reconcile_goals() == 1
        await _drive(container)
        pursuits = [
            run
            for run in await container.run_store.list_recent_runs(WORKSPACE, limit=100)
            if run.goal_id == goal.goal_id and run.parent_run_id is None
        ]
        assert len(pursuits) == 1
        assert pursuits[0].status in TERMINAL_RUN_STATUSES, (
            f"Goal pursuit stayed {pursuits[0].status.value}"
        )
        child = await _child_of(container, pursuits[0].run_id)
        assert child.status in TERMINAL_RUN_STATUSES
        assert agent.tasks == [TASK]
    finally:
        await container.aclose()


async def test_handoff_child_records_the_parent_budget_owner() -> None:
    container, project_id, _agent = await _container()
    try:
        parent = await admit_direct_work(
            container.run_store,
            workspace_id=WORKSPACE,
            project_id=project_id,
            node_type=DELEGATE_NODE_KIND,
            name="handoff",
            source=GOAL_RECONCILIATION_SOURCE,
            parameters={
                "from_agent": PARENT_AGENT,
                "task": TASK,
                "to_agent": CHILD_AGENT,
            },
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            initial_status=RunStatus.QUEUED,
        )
        await container.execute_admitted_runs()
        child = await _child_of(container, parent.run_id)
        assert child.project_id == parent.project_id
        assert child.provenance["budget_owner_run_id"] == parent.run_id
        assert child.actor_principal_id == parent.actor_principal_id
        assert child.acting_principal_id == parent.acting_principal_id
    finally:
        await container.aclose()


def test_in_memory_delegation_queue_and_lifecycle_entries_are_gone() -> None:
    import json
    from pathlib import Path

    import maistro.a2a.delegate as delegate

    assert not hasattr(delegate, "TaskStatus")
    ledger = json.loads(
        Path(__file__)
        .resolve()
        .parents[5]
        .joinpath("quality/execution-lifecycles.json")
        .read_text()
    )
    assert "maistro.a2a.delegate::TaskStatus" not in ledger["lifecycles"]
    assert "maistro.graph.nodes.agent_delegate_remote::DelegationStatus" not in ledger["lifecycles"]
    delegator = delegate.A2ADelegator()
    assert not hasattr(delegator, "_tasks")
