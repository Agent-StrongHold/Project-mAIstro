"""#3124: terminal cause survives the real checkpoint/mirror crash boundary."""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import timedelta
from pathlib import Path
from typing import Any, ClassVar

import aiosqlite
import pytest
from pydantic import BaseModel, ValidationError

from maistro.events.envelope import SqliteEventStore
from maistro.graph import Graph, Node
from maistro.graph.durable_runs import canonical_store as canonical_module
from maistro.graph.durable_runs import run_durable_graph
from maistro.graph.durable_runs.canonical_store import CanonicalDurableRunStore
from maistro.graph.durable_runs.continuation import GraphContinuation, SqliteGraphContinuationStore
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.nodes import BaseNode, NodeContext
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.recovery_events import CanonicalEventStoreSink, CanonicalRecoveryEventSink
from maistro.runs.sqlite_store import SqliteRunStore

pytestmark = [pytest.mark.contract("behavioral")]


class _Data(BaseModel):
    pass


class _CancelledNode(BaseNode[_Data, _Data]):
    kind: ClassVar[str] = "test.terminal_provenance.cancel"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Data
    output_schema: ClassVar[type[BaseModel]] = _Data

    async def _execute(self, inputs: _Data, ctx: NodeContext) -> _Data:
        return _Data()


class _Crash(BaseException):
    pass


def _cancelled_resolution(*_: Any) -> _CancelledNode:
    # Before physical dispatch: an in-flight Attempt's reconciler may already
    # settle its Run, which is not the Run-level checkpoint crash window.
    raise asyncio.CancelledError


@pytest.mark.parametrize("cancelled", [False, True], ids=["failure", "cancellation"])
@pytest.mark.parametrize("legacy", [False, True], ids=["current", "legacy"])
async def test_terminal_cause_across_two_real_reopens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancelled: bool, legacy: bool
) -> None:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("ws-provenance")
    project = await projects.create(
        workspace_id="ws-provenance", parent_project_id=root.project_id, name="Provenance"
    )
    graph = Graph(
        workspace_id="ws-provenance",
        project_id=project.project_id,
        name="Terminal evidence",
        nodes=[Node(node_id="step", node_type=_CancelledNode.kind)],
    )
    target = RunStatus.CANCELLED if cancelled else RunStatus.FAILED
    cause = "ExecutionCancelled" if cancelled else "StepBudgetExhausted"
    path = tmp_path / "spine.db"
    real_mirror = canonical_module.mirror_lifecycle
    control: DurableRunRecord
    async with aiosqlite.connect(path) as conn:
        runs = SqliteRunStore(conn, project_store=projects)
        continuations = SqliteGraphContinuationStore(conn)
        events = SqliteEventStore(conn)
        await runs.ensure_schema()
        await continuations.ensure_schema()
        await events.ensure_schema()
        sink = CanonicalRecoveryEventSink(runs, CanonicalEventStoreSink(events))
        store = CanonicalDurableRunStore(runs, continuations, events=sink)

        async def execute() -> DurableRunRecord:
            admitted = await runs.create_run(
                graph, initial_status=RunStatus.QUEUED, actor_principal_id="provenance-actor"
            )
            try:
                return await run_durable_graph(
                    graph,
                    store=store,
                    run_store=runs,
                    run_id=admitted.run_id,
                    node_resolver=_cancelled_resolution
                    if cancelled
                    else lambda *_: _CancelledNode(),
                    actor_principal_id="provenance-actor",
                    # Failure is the executor's own budget error, not a node diagnostic.
                    max_steps=256 if cancelled else 0,
                )
            except asyncio.CancelledError:
                assert cancelled
                settled = await store.get(admitted.run_id)
                assert settled is not None
                return settled

        # An uninterrupted control uses the same production entrypoint and cause.
        control = await execute()
        assert control.run.status is target
        control_continuation = await continuations.get(control.run_id)
        assert control_continuation is not None
        assert control_continuation.terminal_cause == cause
        control_events = Counter(
            e.type for e in await events.list_stream("workspace:ws-provenance")
        )

        stranded_id = ""

        async def crash_after_continuation(record: DurableRunRecord, **kwargs: Any) -> None:
            nonlocal stranded_id
            if record.run.status is not target:
                await real_mirror(record, **kwargs)
                return
            stranded_id = record.run_id
            persisted = await continuations.get(stranded_id)
            assert persisted is not None and persisted.terminal_cause == cause
            assert persisted.version == record.version
            if legacy:
                # Simulate the pre-field JSON format, not a fabricated cause.
                payload = persisted.model_dump(mode="json", exclude={"terminal_cause"})
                payload["version"] += 1
                await continuations.update(GraphContinuation.model_validate(payload))
            raise _Crash

        monkeypatch.setattr(canonical_module, "mirror_lifecycle", crash_after_continuation)
        with pytest.raises(_Crash):
            await execute()
        monkeypatch.setattr(canonical_module, "mirror_lifecycle", real_mirror)
        stranded = await runs.get_run(stranded_id)
        assert stranded is not None and stranded.status is RunStatus.RUNNING
        assert (
            Counter(e.type for e in await events.list_stream("workspace:ws-provenance"))
            == control_events
        )

        # An untrusted node-supplied code/message cannot become persisted provenance.
        unsafe = control.model_copy(
            update={
                "run": control.run.model_copy(
                    update={
                        "status": RunStatus.FAILED,
                        "error": "secret-code-token: password=do-not-persist\nraw traceback",
                    }
                )
            }
        )
        safe = GraphContinuation.of(unsafe)
        assert safe.terminal_cause == "NodeFailure"
        assert "do-not-persist" not in safe.model_dump_json()
        with pytest.raises(ValidationError):
            GraphContinuation.model_validate(
                {**safe.model_dump(), "terminal_cause": "secret-code-token"}
            )

    repaired: DurableRunRecord | None = None
    event_ids: list[str] = []
    # New connections and store objects: no in-process continuation or event state survives.
    for restart in range(2):
        async with aiosqlite.connect(path) as conn:
            runs = SqliteRunStore(conn, project_store=projects)
            continuations = SqliteGraphContinuationStore(conn)
            events = SqliteEventStore(conn)
            sink = CanonicalRecoveryEventSink(runs, CanonicalEventStoreSink(events))
            store = CanonicalDurableRunStore(
                runs, continuations, events=sink, terminal_settle_quiet_period=timedelta(0)
            )
            assert await store.reconcile_persistence() == (1 if restart == 0 else 0)
            record = await store.get(stranded_id)
            assert record is not None
            assert record.run.status is control.run.status
            assert record.run.result == control.run.result
            assert (
                record.run.actor_principal_id
                == control.run.actor_principal_id
                == "provenance-actor"
            )
            assert record.run.acting_principal_id == control.run.acting_principal_id
            assert record.run.initiating_principal_id == control.run.initiating_principal_id
            if legacy:
                assert record.run.error is not None
                assert "incomplete legacy evidence" in record.run.error
            else:
                assert record.run.error == f"{cause}: original detail not persisted"
            emitted = await events.list_stream("workspace:ws-provenance")
            # Recovery adds precisely its dedicated disposition; it cannot duplicate
            # a normal execution event or append again on the second restart.
            assert Counter(e.type for e in emitted) == control_events + Counter(
                {"run.recovery_disposition": 1}
            )
            if restart:
                assert record == repaired
                assert [e.event_id for e in emitted] == event_ids
            repaired = record
            event_ids = [e.event_id for e in emitted]
