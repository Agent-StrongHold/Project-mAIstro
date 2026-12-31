"""Claimed task and schedule execution bind the Run id for logs (#3354).

`execute_claimed` binds the NodeRun and Attempt. The caller already holds the
Run, and a log line emitted inside that Attempt has to name it.
"""

from __future__ import annotations

import contextlib
from typing import ClassVar

from pydantic import BaseModel

from maistro.agents.types import CodeOutput, ConductorOutput
from maistro.container import create_container
from maistro.graph import Graph, Node
from maistro.graph.nodes import BaseNode, NodeContext, register_node
from maistro.observability.correlation import current_execution_context
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.sources import ADMISSION_SOURCE, SCHEDULE_INPUTS_KEY, SCHEDULE_SOURCE
from maistro.runs.store import InMemoryRunStore
from maistro.tasks.admission import TaskRunAdmitter
from maistro.tasks.execution import TaskAttemptExecutor
from maistro.tasks.models import TaskCreate
from maistro.tasks.queue import TaskQueue
from maistro.tasks.runner import TaskRunner
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.types.config import AgentConfig

_SEEN_RUN_IDS: list[str] = []


class _TickIn(BaseModel):
    greeting: str = "hello"


class _TickOut(BaseModel):
    text: str


class _RunIdTickNode(BaseNode[_TickIn, _TickOut]):
    kind: ClassVar[str] = "test.consumer.run-id"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _TickIn
    output_schema: ClassVar[type[BaseModel]] = _TickOut

    async def _execute(self, inputs: _TickIn, ctx: NodeContext) -> _TickOut:
        _SEEN_RUN_IDS.append(current_execution_context().run_id)
        return _TickOut(text=inputs.greeting)


with contextlib.suppress(ValueError):
    register_node(_RunIdTickNode)


async def test_schedule_execution_binds_run_id_for_logs() -> None:
    _SEEN_RUN_IDS.clear()
    container = await create_container(AgentConfig(router_api_key="test-key"))
    workspace = "schedule-run-id-ws"
    await container.workspace_store.create(
        creator_user_id="test", name=workspace, workspace_id=workspace
    )
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="scheduled work",
        nodes=[Node(node_id="n1", node_type=_RunIdTickNode.kind)],
    )
    run = await container.run_store.create_run(
        graph,
        provenance={
            ADMISSION_SOURCE: SCHEDULE_SOURCE,
            SCHEDULE_INPUTS_KEY: {"greeting": "scheduled"},
        },
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    assert await container.execute_admitted_runs() == 1
    assert [run.run_id] == _SEEN_RUN_IDS


async def test_task_execution_binds_run_id_for_logs() -> None:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("w1")
    runs = InMemoryRunStore(project_store=projects)
    queue = TaskQueue(admitter=TaskRunAdmitter(runs, workspace_id="w1", project_id=root.project_id))
    seen: list[str] = []

    async def executor(request: TaskCreate) -> ConductorOutput:
        seen.append(current_execution_context().run_id)
        return ConductorOutput(
            success=True,
            final_answer="done",
            code=CodeOutput(description="generated", files_changed=["a.py"]),
        )

    task = await queue.submit(
        TaskCreate(description="Fix the parser", user_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    )
    await TaskRunner(queue, executor=executor, attempts=TaskAttemptExecutor(runs))._execute_task(
        task.task_id
    )

    assert task.run_id
    assert [task.run_id] == seen
