"""Canonical reviewer reassignment for live human pauses (#2722 A9).

The pause is the only authority on who may answer. Reassignment rewrites the
pause's reviewer binding in one durable write and leaves the pause, its
deadline, and the Run's execution state untouched; the stale binding is
revoked by construction because the answer door reads the same metadata.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.graph import Graph, Node
from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    HitlAuthorization,
    InMemoryDurableRunStore,
    InMemoryGraphContinuationStore,
    SqliteDurableRunStore,
    pending_hitl_node_ids,
    run_durable_graph,
)
from maistro.graph.durable_runs.hitl import HitlDeadlineElapsed, hitl_deadline
from maistro.graph.durable_runs.stores import (
    REVIEWER_ASSIGNED_AT_KEY,
    REVIEWER_ASSIGNED_BY_KEY,
    REVIEWER_BINDING_EPOCH_KEY,
    REVIEWER_BINDING_KEY,
    REVIEWER_REASSIGNED_FROM_KEY,
    reassign_hitl_record,
)
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import GraphExecutionState
from maistro.graph.nodes import get_node
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import InMemoryRunStore
from maistro.runs.lifecycle import transition_node_run, transition_run
from maistro.runs.model import GraphSnapshot, NodeRun, Run, RunStatus
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

pytestmark = [pytest.mark.contract("behavioral")]

_NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
_DEADLINE = _NOW + timedelta(hours=4)


async def _allow_membership(_principal: str, _workspace_id: str) -> bool:
    return True


def _authorization(*workspace_ids: str) -> HitlAuthorization:
    return HitlAuthorization(
        effective_principal="interaction-manager",
        workspace_ids=frozenset(workspace_ids or {"ws-interactions"}),
        membership_check=_allow_membership,
    )


def _paused_record(
    run_id: str = "run-reassign",
    *,
    workspace_id: str = "ws-interactions",
    reviewer_id: str | None = "first-reviewer",
    deadline: datetime | None = _DEADLINE,
) -> DurableRunRecord:
    """A Run paused on one human node, shaped as the durable executor persists it."""
    graph = Graph(
        workspace_id=workspace_id,
        project_id="proj-interactions",
        name="interactions",
        nodes=[Node(node_id="ask", node_type="human.ask_question")],
    )
    run = Run(
        run_id=run_id,
        workspace_id=workspace_id,
        project_id=graph.project_id,
        graph=GraphSnapshot.from_graph(graph),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    for status in (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.PAUSED):
        run = transition_run(run, status)
    node_run = NodeRun(run_id=run_id, node_id="ask", ordinal=1)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.PAUSED):
        node_run = transition_node_run(node_run, status)
    metadata: dict[str, Any] = {"paused_reason": "awaiting_human_answer", "question": "Ship it?"}
    if reviewer_id is not None:
        metadata[REVIEWER_BINDING_KEY] = reviewer_id
    state = GraphExecutionState(
        run_id=run_id,
        active_node_ids=("ask",),
        blackboard_snapshot={},
        metadata={
            "initial_inputs": {},
            "hitl_answers": {},
            "pauses": {
                "ask": {
                    "kind": "hitl",
                    "metadata": metadata,
                    "resume_at": deadline.isoformat() if deadline else None,
                }
            },
        },
    )
    return DurableRunRecord(run=run, graph_state=state, node_runs=(node_run,), version=1)


def _pause_metadata(record: DurableRunRecord, node_id: str = "ask") -> dict[str, Any]:
    pause = record.graph_state.metadata["pauses"][node_id]
    return dict(pause["metadata"])


async def _canonical_paused_run(
    *, workspace_id: str = "ws-interactions"
) -> tuple[CanonicalDurableRunStore, DurableRunRecord]:
    """A real spine-backed Run paused on `human.ask_question`, as production admits it."""
    projects = InMemoryProjectScopeStore()
    run_store = InMemoryRunStore(project_store=projects)
    store = CanonicalDurableRunStore(run_store, InMemoryGraphContinuationStore())
    root = await projects.create_root(workspace_id)
    project = await projects.create(
        workspace_id=workspace_id,
        parent_project_id=root.project_id,
        name="interaction reassignment",
    )
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project.project_id,
        name="interaction",
        nodes=[
            Node(
                node_id="ask",
                node_type="human.ask_question",
                inputs={"question": "Ship it?", "timeout_seconds": 100},
            )
        ],
    )
    admitted = await run_store.create_run(
        graph,
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    record = await run_durable_graph(
        graph,
        store=store,
        node_resolver=lambda node_id, current_graph: get_node("human.ask_question")(),
        run_id=admitted.run_id,
        run_store=run_store,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    return store, record


@pytest.mark.parametrize("store_kind", ["memory", "sqlite"])
async def test_reassign_rebinds_reviewer_and_revokes_stale_binding(
    store_kind: str, tmp_path
) -> None:
    store = (
        InMemoryDurableRunStore()
        if store_kind == "memory"
        else SqliteDurableRunStore(tmp_path / "durable.db")
    )
    record = _paused_record()
    await store.create(record)

    updated = await store.reassign_hitl(
        record.run.run_id,
        "ask",
        reviewer_id="second-reviewer",
        authorization=_authorization(),
        at=_NOW,
        workspace_id=record.run.workspace_id,
    )

    metadata = _pause_metadata(updated)
    assert metadata[REVIEWER_BINDING_KEY] == "second-reviewer"
    assert metadata[REVIEWER_REASSIGNED_FROM_KEY] == "first-reviewer"
    assert metadata[REVIEWER_ASSIGNED_BY_KEY] == "interaction-manager"
    assert metadata[REVIEWER_ASSIGNED_AT_KEY] == _NOW.isoformat()
    assert metadata[REVIEWER_BINDING_EPOCH_KEY] == 1
    # Management only: pause, deadline, frontier, and lifecycle all untouched.
    assert updated.run.status is RunStatus.PAUSED
    assert updated.node_runs[0].status is RunStatus.PAUSED
    assert updated.graph_state.active_node_ids == ("ask",)
    assert hitl_deadline(updated, "ask") == _DEADLINE
    assert updated.version == record.version + 1
    # Reassignment revokes the stale link in the same canonical write: a
    # second reassignment records the *new* previous binding and bumps the
    # epoch, so anything minted under generation 1 is stale evidence.
    again = await store.reassign_hitl(
        record.run.run_id,
        "ask",
        reviewer_id="third-reviewer",
        authorization=_authorization(),
        at=_NOW,
        workspace_id=record.run.workspace_id,
    )
    metadata = _pause_metadata(again)
    assert metadata[REVIEWER_BINDING_KEY] == "third-reviewer"
    assert metadata[REVIEWER_REASSIGNED_FROM_KEY] == "second-reviewer"
    assert metadata[REVIEWER_BINDING_EPOCH_KEY] == 2


async def test_reassign_unbound_pause_records_no_prior_reviewer() -> None:
    store = InMemoryDurableRunStore()
    record = _paused_record(reviewer_id=None)
    await store.create(record)

    updated = await store.reassign_hitl(
        record.run.run_id,
        "ask",
        reviewer_id="second-reviewer",
        authorization=_authorization(),
        at=_NOW,
    )

    metadata = _pause_metadata(updated)
    assert metadata[REVIEWER_BINDING_KEY] == "second-reviewer"
    assert REVIEWER_REASSIGNED_FROM_KEY not in metadata
    assert metadata[REVIEWER_BINDING_EPOCH_KEY] == 1


def test_reassign_record_refuses_blank_and_unchanged_reviewer() -> None:
    record = _paused_record()
    with pytest.raises(ValueError, match="non-blank reviewer_id"):
        reassign_hitl_record(record, "ask", reviewer_id="   ", decided_by="manager", at=_NOW)
    with pytest.raises(ValueError, match="reassigns nothing"):
        reassign_hitl_record(
            record, "ask", reviewer_id="first-reviewer", decided_by="manager", at=_NOW
        )


def test_reassign_record_refuses_non_live_or_expired_pause() -> None:
    elapsed = _paused_record(deadline=_NOW - timedelta(seconds=1))
    with pytest.raises(HitlDeadlineElapsed):
        reassign_hitl_record(elapsed, "ask", reviewer_id="next", decided_by="manager", at=_NOW)
    settled = _paused_record()
    settled = settled.model_copy(
        update={"graph_state": settled.graph_state, "version": settled.version}
    )
    # A non-human pause is not this seam's target: only kind "hitl" rebinds.
    pauses = dict(settled.graph_state.metadata["pauses"])
    pauses["ask"] = {**pauses["ask"], "kind": "external_wake"}
    state = GraphExecutionState(
        run_id=settled.run_id,
        active_node_ids=("ask",),
        blackboard_snapshot={},
        metadata={**settled.graph_state.metadata, "pauses": pauses},
    )
    foreign = DurableRunRecord(
        run=settled.run,
        graph_state=state,
        node_runs=settled.node_runs,
        version=settled.version,
    )
    with pytest.raises(ValueError, match="not awaiting human input"):
        reassign_hitl_record(foreign, "ask", reviewer_id="next", decided_by="manager", at=_NOW)


async def test_reassign_refuses_run_outside_authorized_workspace() -> None:
    store = InMemoryDurableRunStore()
    record = _paused_record(workspace_id="ws-other")
    await store.create(record)

    with pytest.raises(KeyError):
        await store.reassign_hitl(
            record.run.run_id,
            "ask",
            reviewer_id="next",
            authorization=_authorization("ws-interactions"),
            at=_NOW,
            workspace_id="ws-other",
        )


async def test_canonical_store_reassign_rebinds_and_run_stays_pending() -> None:
    store, record = await _canonical_paused_run()

    updated = await store.reassign_hitl(
        record.run.run_id,
        "ask",
        reviewer_id="second-reviewer",
        authorization=_authorization(record.run.workspace_id),
        workspace_id=record.run.workspace_id,
    )

    reread = await store.get(record.run.run_id)
    assert reread is not None
    metadata = _pause_metadata(reread)
    assert metadata[REVIEWER_BINDING_KEY] == "second-reviewer"
    assert metadata[REVIEWER_ASSIGNED_BY_KEY] == "interaction-manager"
    assert isinstance(metadata[REVIEWER_ASSIGNED_AT_KEY], str)
    assert metadata[REVIEWER_BINDING_EPOCH_KEY] == 1
    assert reread.run.status is RunStatus.PAUSED
    # The pause is still live human work: the canonical pending predicate —
    # the same one the HITL door and Attention walk — still names the node.
    assert tuple(pending_hitl_node_ids(reread)) == ("ask",)
    assert updated.run.status is RunStatus.PAUSED


async def test_canonical_store_reassign_refuses_foreign_workspace_authorization() -> None:
    store, record = await _canonical_paused_run(workspace_id="ws-other")

    with pytest.raises(KeyError, match="outside the authorized Workspace"):
        await store.reassign_hitl(
            record.run.run_id,
            "ask",
            reviewer_id="second-reviewer",
            authorization=_authorization("ws-interactions"),
            workspace_id="ws-other",
        )

    unsettled = await store.get(record.run.run_id)
    assert unsettled is not None
    assert REVIEWER_BINDING_KEY not in _pause_metadata(unsettled)


async def test_canonical_store_reassign_missing_run_is_keyerror() -> None:
    store, _record = await _canonical_paused_run()
    with pytest.raises(KeyError):
        await store.reassign_hitl(
            "run-missing",
            "ask",
            reviewer_id="second-reviewer",
            authorization=_authorization(),
        )
