"""Queued recovery rebuilds a forked child from its fork fact, or refuses (#3338)."""

from __future__ import annotations

import pytest

from maistro.graph import Graph, Node
from maistro.graph.durable_runs.recovery import _queued_record_for_recovery
from maistro.graph.execution_state import GraphExecutionState
from maistro.runs.model import DURABLE_GRAPH_FORK_PROVENANCE, GraphSnapshot, Run, RunStatus


def _forked_run(fact: object) -> Run:
    graph = Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="fork",
        nodes=[Node(node_id="a", node_type="test.fork")],
        edges=[],
    )
    return Run(
        run_id="child-1",
        workspace_id=graph.workspace_id,
        project_id=graph.project_id,
        graph=GraphSnapshot.from_graph(graph),
        status=RunStatus.QUEUED,
        actor_principal_id="user-1",
        provenance={DURABLE_GRAPH_FORK_PROVENANCE: fact},
    )


async def test_an_incomplete_fork_fact_is_not_relaunched_from_an_empty_start() -> None:
    class _Store:
        async def load_state(self, run_id: str, sequence: int) -> object:
            raise AssertionError("an incomplete fact must not load parent state")

    with pytest.raises(ValueError, match="incomplete fork fact"):
        await _queued_record_for_recovery(_Store(), _forked_run({"parent_run_id": "parent-1"}))


async def test_a_fork_fact_without_a_timeline_loader_is_refused() -> None:
    fact = {"parent_run_id": "parent-1", "source_event_sequence": 1}
    with pytest.raises(ValueError, match="cannot rebuild its continuation"):
        await _queued_record_for_recovery(object(), _forked_run(fact))


async def test_a_fork_fact_rebuilds_the_child_from_the_parent_sequence() -> None:
    state = GraphExecutionState(run_id="parent-1", active_node_ids=("a",))

    class _Store:
        async def load_state(self, run_id: str, sequence: int) -> object:
            assert run_id == "parent-1"
            assert sequence == 2
            return type("Load", (), {"graph_state": state})()

    record = await _queued_record_for_recovery(
        _Store(),
        _forked_run({"parent_run_id": "parent-1", "source_event_sequence": 2}),
    )
    assert record.graph_state.run_id == "child-1"
    assert record.graph_state.active_node_ids == ("a",)
