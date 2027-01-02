"""A queued schedule Run recovers with the inputs admission recorded (#3381).

Schedule admission stores ``Schedule.inputs`` on the Run as ``schedule_inputs``
and does not write a ``durable_graph_launch`` snapshot. Recovery that rebuilds
checkpoint 1 from an empty launch would execute different work under the same
Run identity.
"""

from __future__ import annotations

import contextlib
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.graph import Edge, Graph, Node
from maistro.graph.durable_runs import (
    InMemoryDurableRunStore,
    durable_graph_launch_provenance,
    recover_queued_graph_runs,
)
from maistro.graph.durable_runs.launch import launch_state_from_run
from maistro.graph.execution_state import thaw_json_value
from maistro.graph.nodes import BaseNode, NodeContext, register_node
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import InMemoryRunStore
from maistro.runs.model import RunStatus
from maistro.runs.sources import SCHEDULE_INPUTS_KEY
from maistro.runs.store import RunIntegrityError
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

pytestmark = [pytest.mark.contract("behavioral")]


class _In(BaseModel):
    marker: str


class _Out(BaseModel):
    marker: str


class _Echo(BaseNode[_In, _Out]):
    kind: ClassVar[str] = "test.schedule_launch_inputs.echo"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _Out

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _Out:
        del ctx
        return _Out(marker=inputs.marker)


with contextlib.suppress(ValueError):
    register_node(_Echo)


async def _admitted(provenance: dict[str, Any]) -> tuple[InMemoryRunStore, Any]:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("ws-schedule-launch")
    project = await projects.create(
        workspace_id="ws-schedule-launch",
        parent_project_id=root.project_id,
        name="Schedule launch",
    )
    graph = Graph(
        workspace_id="ws-schedule-launch",
        project_id=project.project_id,
        name="scheduled echo",
        nodes=[
            Node(node_id="a", node_type=_Echo.kind),
            Node(node_id="b", node_type=_Echo.kind),
        ],
        edges=[Edge(from_node="a", to_node="b")],
    )
    store = InMemoryRunStore(project_store=projects)
    run = await store.create_run(
        graph,
        initial_status=RunStatus.QUEUED,
        provenance=provenance,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    return store, run


async def test_schedule_inputs_are_the_launch_state_when_no_snapshot_exists() -> None:
    _store, run = await _admitted({SCHEDULE_INPUTS_KEY: {"marker": "configured"}})

    inputs, metadata = launch_state_from_run(run)

    assert inputs == {"marker": "configured"}
    assert metadata == {}
    inputs["marker"] = "mutated"
    assert launch_state_from_run(run)[0] == {"marker": "configured"}


async def test_schedule_inputs_must_be_an_object() -> None:
    _store, run = await _admitted({SCHEDULE_INPUTS_KEY: "configured"})

    with pytest.raises(RunIntegrityError, match="schedule_inputs"):
        launch_state_from_run(run)


async def test_a_matching_launch_snapshot_keeps_the_schedule_inputs() -> None:
    _store, run = await _admitted(
        {
            SCHEDULE_INPUTS_KEY: {"marker": "configured"},
            **durable_graph_launch_provenance(inputs={"marker": "configured"}),
        }
    )

    inputs, metadata = launch_state_from_run(run)

    assert inputs == {"marker": "configured"}
    assert metadata == {}


async def test_a_launch_snapshot_must_match_schedule_inputs() -> None:
    _store, run = await _admitted(
        {
            SCHEDULE_INPUTS_KEY: {"marker": "configured"},
            **durable_graph_launch_provenance(inputs={"marker": "other"}),
        }
    )

    with pytest.raises(RunIntegrityError, match="schedule_inputs"):
        launch_state_from_run(run)


async def test_queued_recovery_runs_the_admitted_schedule_inputs() -> None:
    run_store, run = await _admitted(
        {
            "admission_source": "schedule",
            "executor": "durable_graph",
            SCHEDULE_INPUTS_KEY: {"marker": "configured"},
        }
    )
    durable = InMemoryDurableRunStore()

    recovered = await recover_queued_graph_runs(
        store=durable,
        run_store=run_store,
        node_resolver_factory=lambda _run: lambda _node_id, _graph: _Echo(),
        eligible=lambda _candidate: True,
    )

    finished = await run_store.get_run(run.run_id)
    record = await durable.get(run.run_id)
    assert recovered == 1
    assert finished is not None and finished.status is RunStatus.COMPLETED
    assert finished.result == {"marker": "configured"}
    assert record is not None
    assert thaw_json_value(record.graph_state.metadata["initial_inputs"]) == {
        "marker": "configured"
    }
