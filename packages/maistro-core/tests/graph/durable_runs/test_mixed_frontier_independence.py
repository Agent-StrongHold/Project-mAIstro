"""Confirmed AC3 gap (#2721): a mixed frontier cannot fold a completing sibling.

Issue #2721 acceptance criterion "independent branches proceed" asks that an
unanswered external pause never blocks an independent branch. The reachable
canonical executor does not yet satisfy the strong form of this: when one
frontier member completes while a sibling pauses, the pause checkpoint shrinks
``graph_state.active_node_ids`` to the paused members without recording a
TraversalCommit for the completed sibling, so the durable-record invariant

    commits[-1].resulting_frontier == graph_state.active_node_ids
    (packages/maistro-core/src/maistro/graph/durable_runs/types.py:222-226)

is violated and ``run_durable_graph`` raises a ValidationError. The uniform
pause case (every frontier member pauses, e.g. ``test_frontier_hitl.py``) keeps
the frontier equal to the prior commit's and is unaffected; the concurrent
all-compute fan-out (``test_frontier_execution.py``) never enters the pause
path. Only the *mixed* frontier — an independent compute branch completing
beside an externally paused sibling — hits the gap.

This reproduction is kept as a strict xfail so the gap stays executable
evidence rather than prose: it fails for the documented reason today, and a
future canonical-executor fix that commits the completed subset before the
pause checkpoint will make it XPASS, forcing this marker to be removed. The
fix belongs in the authoritative fold / pause checkpoint (commit the completed
siblings with ``resulting_frontier`` = the paused frontier), which is a
dedicated change to the traversal-commit model rather than a settlement-seam
repair; it is recorded here so the work is not lost.
"""

from __future__ import annotations

from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.graph.durable_runs import InMemoryDurableRunStore, RunStatus
from maistro.graph.nodes import BaseNode, NodeContext
from maistro.graph.nodes.base import PAUSE_AWAITING_HARNESS, now_utc, pause_until

from .._canonical_helpers import run_legacy_dag_fixture as run_durable_dag


class _In(BaseModel):
    pass


class _Out(BaseModel):
    text: str = "ok"


class _ExternalWait(BaseNode[_In, _Out]):
    kind: ClassVar[str] = "test.mixed_frontier.wait"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _Out

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _Out:
        pause_until(PAUSE_AWAITING_HARNESS, resume_at=now_utc(), metadata={"handle_id": "h-1"})


class _Compute(BaseNode[_In, _Out]):
    kind: ClassVar[str] = "test.mixed_frontier.compute"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _In
    output_schema: ClassVar[type[BaseModel]] = _Out

    async def _execute(self, inputs: _In, ctx: NodeContext) -> _Out:
        return _Out(text="computed")


def _resolver(node_id: str, _dag: dict[str, Any]) -> BaseNode[Any, Any]:
    return _ExternalWait() if node_id == "wait" else _Compute()


def _mixed_dag() -> dict[str, Any]:
    return {
        "id": "mixed-frontier",
        "entry_node": "start",
        "nodes": [
            {"id": "start", "kind": _Compute.kind},
            {"id": "wait", "kind": _ExternalWait.kind},
            {"id": "compute", "kind": _Compute.kind},
        ],
        "edges": [
            {"id": "s-w", "from_node": "start", "to_node": "wait"},
            {"id": "s-c", "from_node": "start", "to_node": "compute", "parallel": True},
        ],
    }


@pytest.mark.xfail(
    strict=True,
    raises=Exception,
    reason=(
        "#2721 AC3 confirmed gap: the canonical pause checkpoint shrinks the "
        "frontier to paused-only without committing the completed sibling, "
        "violating the latest-TraversalCommit-frontier invariant "
        "(durable_runs/types.py:222-226). Needs a dedicated authoritative-fold "
        "fix; see module docstring."
    ),
)
async def test_independent_compute_branch_proceeds_beside_an_external_pause() -> None:
    store = InMemoryDurableRunStore()
    result = await run_durable_dag(_mixed_dag(), store=store, node_resolver=_resolver)
    by_node = {nr.node_id: nr.status for nr in result.node_runs}
    assert result.run.status is RunStatus.WAITING
    assert by_node["compute"] is RunStatus.COMPLETED
    assert by_node["wait"] is RunStatus.WAITING
