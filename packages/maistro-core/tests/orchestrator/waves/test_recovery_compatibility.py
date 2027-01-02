"""Canonical graph recovery checks the versions a Run recorded (#624, #3384).

ADR-056 gave recovery a version fence and a crash-loop quarantine. The wave
executor was the only production caller. Recovery now belongs to
``resume_durable_graph``: a drifted Run is refused, a matching Run reuses
completed NodeRun results, and repeated crash recovery quarantines.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.graph import Edge, Graph, Node
from maistro.graph.durable_runs import (
    InMemoryDurableRunStore,
    resume_durable_graph,
    run_durable_graph,
)
from maistro.graph.durable_runs.executor import _replace_state
from maistro.graph.nodes import BaseNode, NodeContext, pause_until
from maistro.graph.nodes.base import PAUSE_WAITING_ON_JIRA_SUBTASKS
from maistro.runs.model import RunStatus
from maistro.runs.recovery_events import RecoveryDispositionEvent
from maistro.tasks.checkpoint import CheckpointKind, TaskCheckpoint
from maistro.tasks.recovery import RecoveryQuarantined, RecoveryRefused
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

PAST = datetime(2020, 1, 1, tzinfo=UTC)


class _Empty(BaseModel):
    pass


class _Seed(BaseModel):
    seed: str


class _Start(BaseNode[_Empty, _Seed]):
    kind: ClassVar[str] = "test.recovery.start"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Empty
    output_schema: ClassVar[type[BaseModel]] = _Seed
    calls: ClassVar[int] = 0

    async def _execute(self, inputs: _Empty, ctx: NodeContext) -> _Seed:
        del inputs, ctx
        type(self).calls += 1
        return _Seed(seed="saved")


class _Hold(BaseNode[_Seed, _Seed]):
    kind: ClassVar[str] = "test.recovery.hold"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Seed
    output_schema: ClassVar[type[BaseModel]] = _Seed
    calls: ClassVar[int] = 0
    finish: ClassVar[bool] = False

    async def _execute(self, inputs: _Seed, ctx: NodeContext) -> _Seed:
        del ctx
        type(self).calls += 1
        if not type(self).finish:
            pause_until(PAUSE_WAITING_ON_JIRA_SUBTASKS, resume_at=PAST)
        return inputs


class _Recorder:
    def __init__(self) -> None:
        self.events: list[RecoveryDispositionEvent] = []

    async def emit(self, event: RecoveryDispositionEvent) -> None:
        self.events.append(event)

    def dispositions(self) -> list[str]:
        return [event.disposition for event in self.events]

    def error_for(self, disposition: str) -> str:
        matches = [event.error or "" for event in self.events if event.disposition == disposition]
        assert matches, f"{disposition} not emitted; got {self.dispositions()}"
        return matches[0]


def _graph() -> Graph:
    return Graph(
        workspace_id="ws-recovery",
        project_id="project-recovery",
        name="recovery fence",
        nodes=[
            Node(node_id="start", node_type=_Start.kind),
            Node(node_id="hold", node_type=_Hold.kind),
        ],
        edges=[Edge(from_node="start", to_node="hold")],
        metadata={"entry_node": "start"},
    )


def _resolver(node_id: str, graph: Graph) -> BaseNode[Any, Any]:
    del graph
    if node_id == "start":
        return _Start()
    return _Hold()


async def _parked(
    *,
    recipe_version: str = "1",
    code_registry_version: str = "a",
) -> tuple[InMemoryDurableRunStore, str]:
    _Start.calls = 0
    _Hold.calls = 0
    _Hold.finish = False
    store = InMemoryDurableRunStore()
    record = await run_durable_graph(
        _graph(),
        store=store,
        node_resolver=_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance={
            "recipe_version": recipe_version,
            "code_registry_version": code_registry_version,
        },
    )
    assert record.run.status is RunStatus.WAITING
    assert _Start.calls == 1
    return store, record.run_id


async def _resume(
    store: InMemoryDurableRunStore,
    run_id: str,
    *,
    recipe_version: str = "1",
    code_registry_version: str = "a",
    recorder: _Recorder | None = None,
    max_recovery_attempts: int = 5,
) -> Any:
    return await resume_durable_graph(
        run_id,
        store=store,
        node_resolver=_resolver,
        crash_recovery=True,
        recipe_version=recipe_version,
        code_registry_version=code_registry_version,
        max_recovery_attempts=max_recovery_attempts,
        events=recorder,
        now=PAST + timedelta(days=1),
    )


@pytest.mark.ac("SPEC-256/AC-1")
@pytest.mark.ac("SPEC-256/AC-6")
async def test_a_checkpoint_from_another_recipe_version_is_not_resumed() -> None:
    store, run_id = await _parked()
    recorder = _Recorder()

    with pytest.raises(RecoveryRefused) as raised:
        await _resume(store, run_id, recipe_version="2", recorder=recorder)

    message = str(raised.value)
    assert "1" in message and "2" in message
    assert _Start.calls == 1
    assert _Hold.calls == 1
    parked = await store.get(run_id)
    assert parked is not None
    assert parked.run.status is RunStatus.WAITING
    assert "recipe" in recorder.error_for("refused")


@pytest.mark.ac("SPEC-256/AC-2")
async def test_a_checkpoint_from_another_code_registry_version_is_not_resumed() -> None:
    store, run_id = await _parked()
    recorder = _Recorder()

    with pytest.raises(RecoveryRefused) as raised:
        await _resume(store, run_id, code_registry_version="b", recorder=recorder)

    message = str(raised.value)
    assert "a" in message and "b" in message
    assert _Hold.calls == 1
    assert "code registry" in recorder.error_for("refused")


@pytest.mark.ac("SPEC-256/AC-3")
async def test_a_matching_checkpoint_still_recovers() -> None:
    """A check that refused everything would satisfy the drift tests while
    deleting recovery. Matching versions reuse the completed start NodeRun."""
    store, run_id = await _parked()
    recorder = _Recorder()
    _Hold.finish = True

    resumed = await _resume(store, run_id, recorder=recorder)

    assert resumed.run.status is RunStatus.COMPLETED
    assert _Start.calls == 1
    assert _Hold.calls == 2
    start = next(node for node in resumed.node_runs if node.node_id == "start")
    assert start.result == {"seed": "saved"}
    assert "resumed" in recorder.dispositions()


@pytest.mark.ac("SPEC-256/AC-4")
@pytest.mark.ac("SPEC-256/AC-6")
async def test_repeated_recovery_quarantines_the_task() -> None:
    store, run_id = await _parked()
    recorder = _Recorder()

    await _resume(store, run_id, recorder=recorder, max_recovery_attempts=2)
    await _resume(store, run_id, recorder=recorder, max_recovery_attempts=2)

    with pytest.raises(RecoveryQuarantined) as raised:
        await _resume(store, run_id, recorder=recorder, max_recovery_attempts=2)

    assert "the limit is 2" in str(raised.value)
    assert "quarantined" in recorder.dispositions()
    parked = await store.get(run_id)
    assert parked is not None
    assert parked.run.status is RunStatus.WAITING


@pytest.mark.ac("SPEC-256/AC-4")
async def test_a_task_with_no_checkpoints_is_not_quarantined() -> None:
    """A fresh Run has no recovery history. Quarantine must not fire on it."""
    _Start.calls = 0
    _Hold.calls = 0
    _Hold.finish = True
    store = InMemoryDurableRunStore()
    record = await run_durable_graph(
        _graph(),
        store=store,
        node_resolver=_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance={"recipe_version": "1", "code_registry_version": "a"},
    )
    assert record.run.status is RunStatus.COMPLETED
    assert _Start.calls == 1


@pytest.mark.ac("SPEC-256/AC-5")
async def test_an_interruption_before_completion_reports_what_was_left_open() -> None:
    store, run_id = await _parked()
    record = await store.get(run_id)
    assert record is not None
    checkpoints = (
        TaskCheckpoint(
            task_id=run_id,
            sequence=0,
            kind=CheckpointKind.TOOL_CALL_ABOUT_TO_FIRE,
            payload={"call_id": "c1"},
            recipe_version="1",
            code_registry_version="a",
            created_at=PAST,
        ),
        TaskCheckpoint(
            task_id=run_id,
            sequence=1,
            kind=CheckpointKind.APPROVAL_GATE_RAISED,
            payload={"gate_id": "g1"},
            recipe_version="1",
            code_registry_version="a",
            created_at=PAST,
        ),
        TaskCheckpoint(
            task_id=run_id,
            sequence=2,
            kind=CheckpointKind.SPEND_UPDATE,
            payload={"delta": 2.5},
            recipe_version="1",
            code_registry_version="a",
            created_at=PAST,
        ),
    )
    updated = record.model_copy(
        update={
            "graph_state": _replace_state(
                record.graph_state,
                metadata={
                    **dict(record.graph_state.metadata),
                    "task_checkpoints": [
                        {
                            "task_id": item.task_id,
                            "sequence": item.sequence,
                            "kind": item.kind.value,
                            "payload": item.payload,
                            "recipe_version": item.recipe_version,
                            "code_registry_version": item.code_registry_version,
                            "created_at": item.created_at.isoformat(),
                        }
                        for item in checkpoints
                    ],
                },
            ),
            "version": record.version + 1,
        }
    )
    await store.update(updated)
    recorder = _Recorder()

    resumed = await _resume(store, run_id, recorder=recorder)

    state = resumed.graph_state.metadata["resume_state"]
    assert state["complete"] is False
    assert state["open_tool_calls"] == 1
    assert state["pending_approval_gates"] == 1
    assert state["cumulative_spend"] == 2.5
    assert "resumed" in recorder.dispositions()


@pytest.mark.ac("SPEC-256/AC-5")
async def test_recorded_task_checkpoints_can_be_folded() -> None:
    """The fold must accept the checkpoint shape recovery stores, including a
    task-level marker that carries no per-wave id."""
    store, run_id = await _parked()
    record = await store.get(run_id)
    assert record is not None
    updated = record.model_copy(
        update={
            "graph_state": _replace_state(
                record.graph_state,
                metadata={
                    **dict(record.graph_state.metadata),
                    "task_checkpoints": [
                        {
                            "task_id": run_id,
                            "sequence": 0,
                            "kind": CheckpointKind.WAVE_FAN_OUT.value,
                            "payload": {"state": "waves_planned", "wave_ids": ["wave_0"]},
                            "recipe_version": "1",
                            "code_registry_version": "a",
                            "created_at": PAST.isoformat(),
                        }
                    ],
                },
            ),
            "version": record.version + 1,
        }
    )
    await store.update(updated)

    resumed = await _resume(store, run_id)

    assert resumed.graph_state.metadata["resume_state"]["waves_recorded"] == 0
