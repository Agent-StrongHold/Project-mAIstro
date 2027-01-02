"""The canonical consumer executes admitted Runs nobody else drives (#251).

A schedule Run's admission is its submission; without the consumer tick it sat
QUEUED forever. These tests prove the tick executes exactly the eligible work:
QUEUED, allowlisted source, one registered node — and nothing else, because
CREATED is a legitimate resting state for Runs that must never execute here.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.container import Container, create_container
from maistro.graph import Graph, Node
from maistro.graph.definitions import GraphTemplate
from maistro.graph.nodes import BaseNode, NodeContext, register_node
from maistro.graph.nodes.base import (
    HUMAN_PAUSE_REASONS,
    RESUMED_PAUSE_KEY,
    TIMER_RESUMABLE_PAUSE_REASONS,
)
from maistro.runs.consumption import (
    DEFAULT_SCHEDULE_LEASE_TTL,
    ParkedPause,
    ScheduleAttemptExecutor,
    ScheduleExecutionFailed,
    _awaits_human_answer,
    _pause_behind_recovery,
    _pause_evidence,
    _pause_from_attempt,
    _with_attempt_identity,
    consumer_owns,
    executable_by_consumer,
    parked_by_consumer,
    resumable_by_consumer,
    resumable_pause,
    unresolvable_reason,
)
from maistro.runs.execution import ExecutionYielded
from maistro.runs.lifecycle import is_reclaimed_attempt, reclaimed_attempt_error
from maistro.runs.model import AttemptStatus, CancellationCause, RunStatus
from maistro.runs.sources import ADMISSION_SOURCE, SCHEDULE_INPUTS_KEY, SCHEDULE_SOURCE
from maistro.runs.store import run_cursor_key
from maistro.scheduling.model import Schedule
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.types.config import AgentConfig
from maistro.workspaces.model import WorkspaceRole


class _TickIn(BaseModel):
    greeting: str = "hello"


class _TickOut(BaseModel):
    text: str


class _TickNode(BaseNode[_TickIn, _TickOut]):
    kind: ClassVar[str] = "test.consumer.tick"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _TickIn
    output_schema: ClassVar[type[BaseModel]] = _TickOut
    calls: ClassVar[int] = 0

    async def _execute(self, inputs: _TickIn, ctx: NodeContext) -> _TickOut:
        type(self).calls += 1
        return _TickOut(text=inputs.greeting.upper())


class _BoomTickNode(BaseNode[_TickIn, _TickOut]):
    kind: ClassVar[str] = "test.consumer.boom"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _TickIn
    output_schema: ClassVar[type[BaseModel]] = _TickOut

    async def _execute(self, inputs: _TickIn, ctx: NodeContext) -> _TickOut:
        raise RuntimeError("scheduled work blew up")


for _cls in (_TickNode, _BoomTickNode):
    with contextlib.suppress(ValueError):
        register_node(_cls)


async def _container() -> Container:
    return await create_container(AgentConfig(router_api_key="test-key"))


async def _admit_schedule_run(
    container: Container,
    *,
    kind: str = _TickNode.kind,
    nodes: int = 1,
    source: str | None = SCHEDULE_SOURCE,
    status: RunStatus = RunStatus.QUEUED,
    inputs: dict[str, Any] | None = None,
    workspace: str = "consumer-ws",
) -> str:
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="scheduled work",
        nodes=[Node(node_id=f"n{i}", node_type=kind) for i in range(1, nodes + 1)],
    )
    provenance: dict[str, Any] = {}
    if source is not None:
        provenance[ADMISSION_SOURCE] = source
    if inputs is not None:
        provenance[SCHEDULE_INPUTS_KEY] = inputs
    run = await container.run_store.create_run(
        graph,
        provenance=provenance,
        initial_status=status,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    return run.run_id


@pytest.mark.ac("ADR-082826-b601/AC-1")
async def test_the_schedule_admitter_run_reaches_the_consumer_tick() -> None:
    """The production admission seam and consumer share the Container spine."""
    _TickNode.calls = 0
    container = await _container()
    workspace = "admitter-consumer-ws"
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    await container.workspace_store.set_membership(
        workspace,
        user_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        role=WorkspaceRole.CONTRIBUTOR,
    )
    root = await container.project_scope_store.create_root(workspace)
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    template = GraphTemplate(
        template_id="admitter-consumer-template",
        workspace_id=workspace,
        version=1,
        name="admitter consumer",
        nodes=[Node(node_id="n1", node_type=_TickNode.kind)],
    )
    assert container.template_store is not None
    await container.template_store.put(template)
    schedule = Schedule(
        workspace_id=workspace,
        project_id=root.project_id,
        name="admitter consumer schedule",
        cron="* * * * *",
        graph_template_id=template.template_id,
        created_at=now - timedelta(days=1),
        last_fired_at=now - timedelta(minutes=1),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    await container.schedule_store.put(schedule)
    assert container.schedule_admitter is not None

    admission = await container.schedule_admitter.admit_due(schedule, now=now)
    assert len(admission.run_ids) == 1
    admitted = await container.run_store.get_run(admission.run_ids[0])
    assert admitted is not None and admitted.status is RunStatus.QUEUED

    assert await container.execute_admitted_runs() == 1

    completed = await container.run_store.get_run(admission.run_ids[0])
    assert completed is not None and completed.status is RunStatus.COMPLETED
    (node_run,) = await container.run_store.list_node_runs(completed.run_id)
    (attempt,) = await container.run_store.list_attempts(node_run.node_run_id)
    assert node_run.status is RunStatus.COMPLETED
    assert attempt.status.value == "completed"
    assert _TickNode.calls == 1


@pytest.mark.ac("ADR-082826-b601/AC-1")
async def test_admitted_schedule_run_executes_to_completion() -> None:
    """The whole point of #251: admitted work is executed, canonically."""
    _TickNode.calls = 0
    container = await _container()
    run_id = await _admit_schedule_run(container, inputs={"greeting": "scheduled"})

    executed = await container.execute_admitted_runs()

    assert executed == 1
    assert _TickNode.calls == 1
    run = await container.run_store.get_run(run_id)
    assert run is not None
    # Derived from the NodeRun (ADR-082526-237d), not asserted by the consumer.
    assert run.status is RunStatus.COMPLETED
    (node_run,) = await container.run_store.list_node_runs(run_id)
    assert node_run.status is RunStatus.COMPLETED
    # The schedule's configured payload reached the node.
    assert node_run.result == {"text": "SCHEDULED"}
    (attempt,) = await container.run_store.list_attempts(node_run.node_run_id)
    assert attempt.status.value == "completed"


async def test_admitted_schedule_run_executes_on_the_sqlite_container(tmp_path: Any) -> None:
    """The production claim-capable SQLite wiring closes the same loop."""
    _TickNode.calls = 0
    container = await create_container(
        AgentConfig(
            router_api_key="test-key",
            database_url=f"sqlite:///{tmp_path / 'consumer.sqlite3'}",
        )
    )
    try:
        workspace = "sqlite-admitter-consumer-ws"
        if await container.workspace_store.get(workspace) is None:
            await container.workspace_store.create(
                creator_user_id="test", name=workspace, workspace_id=workspace
            )
        await container.workspace_store.set_membership(
            workspace,
            user_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            role=WorkspaceRole.CONTRIBUTOR,
        )
        root = await container.project_scope_store.create_root(workspace)
        template = GraphTemplate(
            template_id="sqlite-admitter-consumer-template",
            workspace_id=workspace,
            version=1,
            name="sqlite admitter consumer",
            nodes=[Node(node_id="n1", node_type=_TickNode.kind)],
        )
        assert container.template_store is not None
        await container.template_store.put(template)
        schedule = Schedule(
            workspace_id=workspace,
            project_id=root.project_id,
            name="sqlite admitter consumer schedule",
            cron="* * * * *",
            graph_template_id=template.template_id,
            created_at=datetime.now(UTC) - timedelta(days=1),
            last_fired_at=datetime.now(UTC) - timedelta(minutes=1),
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        await container.schedule_store.put(schedule)
        assert container.schedule_admitter is not None

        admission = await container.schedule_admitter.admit_due(schedule, now=datetime.now(UTC))
        assert len(admission.run_ids) == 1
        assert await container.execute_admitted_runs() == 1

        run = await container.run_store.get_run(admission.run_ids[0])
        assert run is not None and run.status is RunStatus.COMPLETED
        (node_run,) = await container.run_store.list_node_runs(run.run_id)
        (attempt,) = await container.run_store.list_attempts(node_run.node_run_id)
        assert node_run.status is RunStatus.COMPLETED
        assert attempt.status.value == "completed"
        assert _TickNode.calls == 1
    finally:
        await container.aclose()


@pytest.mark.ac("ADR-082826-b601/AC-2")
async def test_ineligible_runs_are_never_claimed() -> None:
    """CREATED, foreign-source, and multi-node Runs stay exactly as admitted."""
    _TickNode.calls = 0
    container = await _container()
    created = await _admit_schedule_run(container, status=RunStatus.CREATED, workspace="ws-created")
    foreign = await _admit_schedule_run(container, source="task_queue", workspace="ws-foreign")
    unsourced = await _admit_schedule_run(container, source=None, workspace="ws-none")
    multi = await _admit_schedule_run(container, nodes=2, workspace="ws-multi")

    executed = await container.execute_admitted_runs()

    assert executed == 0
    assert _TickNode.calls == 0
    for run_id, expected in (
        (created, RunStatus.CREATED),
        (foreign, RunStatus.QUEUED),
        (unsourced, RunStatus.QUEUED),
        (multi, RunStatus.QUEUED),
    ):
        run = await container.run_store.get_run(run_id)
        assert run is not None
        assert run.status is expected
        assert await container.run_store.list_node_runs(run_id) == []


@pytest.mark.ac("ADR-082826-b601/AC-3")
async def test_failed_scheduled_work_parks_and_is_not_silently_retried() -> None:
    """A failed physical try is the recovery disposition's parked row."""
    container = await _container()
    run_id = await _admit_schedule_run(container, kind=_BoomTickNode.kind)

    assert await container.execute_admitted_runs() == 1

    run = await container.run_store.get_run(run_id)
    assert run is not None
    assert run.status is RunStatus.WAITING
    (node_run,) = await container.run_store.list_node_runs(run_id)
    assert node_run.status is RunStatus.WAITING
    (attempt,) = await container.run_store.list_attempts(node_run.node_run_id)
    assert attempt.status.value == "failed"

    # Parked is not QUEUED: the next tick must not invent a retry decision.
    assert await container.execute_admitted_runs() == 0


async def test_caught_failures_are_failed_accounting_not_succeeded() -> None:
    """#849: the tick's one number used to count caught failures, so an
    all-failing batch presented as a full executed batch. The breakdown is the
    contract now: a tick-level exception is `failed`, a node failure that
    parked its Run is `parked`, and neither is ever `succeeded` — while the
    int return keeps its historical attempted meaning for existing callers."""
    container = await _container()
    await _admit_schedule_run(container, kind=_BoomTickNode.kind)

    accounting = await container.execute_admitted_runs_accounting()

    assert accounting.attempted == 1
    assert accounting.succeeded == 0, "a caught failure is not a successful execution"
    assert accounting.failed == 0, "the node failure was recorded, not raised to the tick"
    assert accounting.parked == 1
    assert accounting.skipped == 0
    # The compatibility return is attempted, not succeeded — but it is now
    # documented as such and every caller that needs the truth reads the
    # breakdown above.
    assert await container.execute_admitted_runs() == 0  # the Run is parked WAITING


async def test_an_infrastructure_failure_is_failed_accounting_not_succeeded(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The case the defect names: an execution call that raises must count as
    a failed attempt, never as a succeeded one."""
    import logging

    container = await _container()
    await _admit_schedule_run(container, kind=_UnbuildableTickNode.kind)

    with caplog.at_level(logging.WARNING):
        accounting = await container.execute_admitted_runs_accounting()

    assert accounting.attempted == 1
    assert accounting.succeeded == 0, "a caught failure is not a successful execution"
    assert accounting.failed == 1
    assert accounting.parked == 0
    assert "failed during consumption" in caplog.text


async def test_a_successful_tick_accounts_succeeded() -> None:
    container = await _container()
    _TickNode.calls = 0
    await _admit_schedule_run(container, inputs={"greeting": "hi"})

    accounting = await container.execute_admitted_runs_accounting()

    assert accounting.attempted == 1
    assert accounting.succeeded == 1
    assert accounting.failed == 0
    assert accounting.parked == 0
    assert accounting.skipped == 0


async def test_a_lost_claim_is_skipped_accounting() -> None:
    """A lost claim race is a skip, not an attempt and not a failure."""
    from maistro.runs.consumer_claim import ConsumerClaimLost

    container = await _container()
    await _admit_schedule_run(container)

    # Wrap the store so every claim loses, without touching anything else.
    original = container.run_store

    class _Veto:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

        async def claim_consumer_run(self, *args: Any, **kwargs: Any) -> Any:
            raise ConsumerClaimLost("claimed by a concurrent tick")

    container.run_store = _Veto(original)  # type: ignore[assignment]
    try:
        accounting = await container.execute_admitted_runs_accounting()
    finally:
        container.run_store = original  # type: ignore[assignment]

    assert accounting.attempted == 0
    assert accounting.succeeded == 0
    assert accounting.failed == 0
    assert accounting.parked == 0
    assert accounting.skipped == 1


@pytest.mark.ac("ADR-082826-b601/AC-4")
async def test_concurrent_ticks_execute_each_run_once() -> None:
    """The QUEUED→RUNNING transition is the claim; the loser skips."""
    _TickNode.calls = 0
    container = await _container()
    run_id = await _admit_schedule_run(container)

    first, second = await asyncio.gather(
        container.execute_admitted_runs(),
        container.execute_admitted_runs(),
    )

    assert first + second == 1
    assert _TickNode.calls == 1
    assert len(await container.run_store.list_node_runs(run_id)) == 1


@pytest.mark.ac("ADR-082826-b601/AC-4")
async def test_the_tick_is_idempotent_once_the_backlog_is_drained() -> None:
    container = await _container()
    await _admit_schedule_run(container)
    assert await container.execute_admitted_runs() == 1
    assert await container.execute_admitted_runs() == 0


@pytest.mark.parametrize("status", [RunStatus.QUEUED, RunStatus.CREATED])
async def test_list_by_status_returns_only_that_status_oldest_first(
    spine: Any, status: RunStatus
) -> None:
    store, workspace_id, project_id = spine
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type=_TickNode.kind)],
    )
    older = await store.create_run(
        graph, initial_status=status, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    newer = await store.create_run(
        graph, initial_status=status, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    other_status = RunStatus.CREATED if status is RunStatus.QUEUED else RunStatus.QUEUED
    await store.create_run(
        graph, initial_status=other_status, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    owned = await store.create_run(
        graph,
        initial_status=other_status,
        provenance={ADMISSION_SOURCE: "owned"},
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    await store.create_run(
        graph,
        initial_status=other_status,
        provenance={ADMISSION_SOURCE: "foreign"},
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    listed = await store.list_by_status(status, limit=10)

    assert [run.run_id for run in listed[:2]] == [older.run_id, newer.run_id]
    assert all(run.status is status for run in listed)
    limited = await store.list_by_status(status, limit=1)
    assert [run.run_id for run in limited] == [older.run_id]

    continued = await store.list_by_status(status, limit=10, after=run_cursor_key(limited[0]))
    assert [run.run_id for run in continued] == [newer.run_id]

    scoped = await store.list_by_status(status, limit=10, project_id=project_id)
    assert [run.run_id for run in scoped[:2]] == [older.run_id, newer.run_id]
    assert [
        run.run_id
        for run in await store.list_by_status(
            other_status,
            limit=10,
            admission_source="owned",
        )
    ] == [owned.run_id]
    assert await store.list_by_status(status, limit=10, project_id="project-elsewhere") == []
    with pytest.raises(ValueError):
        await store.list_by_status(status, limit=0)


@pytest.mark.parametrize("status", [RunStatus.QUEUED, RunStatus.CREATED])
async def test_list_by_status_offset_walks_past_the_first_page(
    spine: Any, status: RunStatus
) -> None:
    """`offset` is how the resume tick (#641) sees rows a standing prefix would
    otherwise hide behind forever, since its eligibility filter runs after the
    query rather than in it."""
    store, workspace_id, project_id = spine
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type=_TickNode.kind)],
    )
    older = await store.create_run(
        graph, initial_status=status, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    newer = await store.create_run(
        graph, initial_status=status, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )

    first_page = await store.list_by_status(status, limit=1, offset=0)
    second_page = await store.list_by_status(status, limit=1, offset=1)
    past_the_end = await store.list_by_status(status, limit=1, offset=2)

    assert [run.run_id for run in first_page] == [older.run_id]
    assert [run.run_id for run in second_page] == [newer.run_id]
    assert past_the_end == []
    # Matched on the message, not just the type: `limit` raises `ValueError`
    # here too, so a bare catch passes whichever guard fired. Refused rather
    # than clamped because SQLite reads a negative OFFSET as no offset at all
    # while PostgreSQL raises -- and the caller is a cursor, where silently
    # starting from the beginning again is the bug the offset exists to stop.
    with pytest.raises(ValueError, match="offset must not be negative"):
        await store.list_by_status(status, limit=10, offset=-1)


@pytest.mark.ac("ADR-082826-b601/AC-6")
async def test_list_by_status_conformance_on_the_reference_store(memory_spine: Any) -> None:
    """The AC evidence pin for the discovery surface; `spine` covers the durable
    backends above, but its postgres leg may skip and a skipped leg is no
    evidence, so the criterion is marked on the store with no environment gate."""
    store, workspace_id, project_id = memory_spine
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type=_TickNode.kind)],
    )
    older = await store.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    newer = await store.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    await store.create_run(
        graph, initial_status=RunStatus.CREATED, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )

    listed = await store.list_by_status(RunStatus.QUEUED, limit=10)
    assert [run.run_id for run in listed] == [older.run_id, newer.run_id]
    assert await store.list_by_status(RunStatus.QUEUED, limit=1) == listed[:1]


# --- the tick's failure arms -------------------------------------------------


class _UnbuildableTickNode(BaseNode[_TickIn, _TickOut]):
    """Registered, so eligibility passes — but construction needs wiring the
    consumer does not have. Resolving it is the infrastructure failure that
    happens before any NodeRun exists."""

    kind: ClassVar[str] = "test.consumer.unbuildable"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _TickIn
    output_schema: ClassVar[type[BaseModel]] = _TickOut

    def __init__(self) -> None:
        raise RuntimeError("this kind needs wiring the consumer does not carry")

    async def _execute(self, inputs: _TickIn, ctx: NodeContext) -> _TickOut:
        raise AssertionError("never constructed")


class _RawOutTickNode(BaseNode[_TickIn, _TickOut]):
    """Hands back a plain-dict output — legal per NodeResult — so consumption
    must persist it as-is rather than assuming a model_dump."""

    kind: ClassVar[str] = "test.consumer.rawout"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _TickIn
    output_schema: ClassVar[type[BaseModel]] = _TickOut

    async def _execute(self, inputs: _TickIn, ctx: NodeContext) -> _TickOut:
        return _TickOut(text="ignored")

    async def run(self, inputs: Any, ctx: NodeContext) -> Any:
        result = await super().run(inputs, ctx)
        return result.model_copy(update={"output": {"text": "raw"}})


for _extra in (_UnbuildableTickNode, _RawOutTickNode):
    with contextlib.suppress(ValueError):
        register_node(_extra)


class _Proxy:
    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


async def test_a_lost_claim_is_skipped_rather_than_failed() -> None:
    """The atomic claim race has one winner; the loser touches no state."""
    from maistro.runs.consumer_claim import ConsumerClaimLost

    container = await _container()
    run_id = await _admit_schedule_run(container)

    class _ClaimVeto(_Proxy):
        async def claim_consumer_run(self, *args: Any, **kwargs: Any) -> Any:
            raise ConsumerClaimLost("claimed by a concurrent tick")

    container.run_store = _ClaimVeto(container.run_store)  # type: ignore[assignment]
    assert await container.execute_admitted_runs() == 0
    run = await container.run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.QUEUED
    assert await container.run_store.list_node_runs(run_id) == []


async def test_infrastructure_failure_is_physical_evidence_and_parks_waiting(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    from maistro.runs.model import AttemptStatus

    container = await _container()
    run_id = await _admit_schedule_run(container, kind=_UnbuildableTickNode.kind)
    with caplog.at_level(logging.WARNING):
        executed = await container.execute_admitted_runs()
    assert executed == 1
    assert "failed during consumption" in caplog.text
    run = await container.run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.WAITING
    (node_run,) = await container.run_store.list_node_runs(run_id)
    (attempt,) = await container.run_store.list_attempts(node_run.node_run_id)
    assert node_run.status is RunStatus.WAITING
    assert attempt.status is AttemptStatus.FAILED
    assert attempt.execution_lease is not None
    assert "needs wiring" in (attempt.error or "")


# --- the executor's own guards ----------------------------------------------


async def test_a_nonpositive_timeout_is_refused() -> None:
    from maistro.runs.consumption import ScheduleAttemptExecutor

    container = await _container()
    with pytest.raises(ValueError):
        ScheduleAttemptExecutor(container.run_store, timeout_s=0)


async def test_multi_node_run_is_refused_by_the_executor() -> None:
    from maistro.runs.consumption import ScheduleAttemptExecutor
    from maistro.runs.store import RunIntegrityError

    container = await _container()
    run_id = await _admit_schedule_run(container, nodes=2, workspace="ws-direct-multi")
    run = await container.run_store.get_run(run_id)
    assert run is not None

    with pytest.raises(RunIntegrityError):
        await ScheduleAttemptExecutor(container.run_store).execute(run)


async def test_a_run_that_disappears_mid_consumption_is_an_integrity_error() -> None:
    """Purged or archived out from under the consumer between the node's work
    and the read-back: an integrity error, never an invented answer."""
    from maistro.runs.consumption import ScheduleAttemptExecutor
    from maistro.runs.model import TERMINAL_RUN_STATUSES
    from maistro.runs.store import RunIntegrityError

    container = await _container()
    run_id = await _admit_schedule_run(container, workspace="ws-vanish")
    claimed = await container.run_store.transition_run(run_id, RunStatus.RUNNING)

    class _Vanishing(_Proxy):
        async def get_run(self, run_id: str) -> Any:
            run = await self._inner.get_run(run_id)
            if run is not None and run.status in TERMINAL_RUN_STATUSES:
                return None
            return run

    with pytest.raises(RunIntegrityError):
        await ScheduleAttemptExecutor(_Vanishing(container.run_store)).execute(claimed)


async def test_plain_dict_output_is_persisted_as_given() -> None:
    container = await _container()
    run_id = await _admit_schedule_run(container, kind=_RawOutTickNode.kind)

    assert await container.execute_admitted_runs() == 1

    (node_run,) = await container.run_store.list_node_runs(run_id)
    assert node_run.status is RunStatus.COMPLETED
    assert node_run.result == {"text": "raw"}


async def test_created_runs_are_ineligible_even_when_offered_directly() -> None:
    from maistro.runs.consumption import executable_by_consumer

    container = await _container()
    run_id = await _admit_schedule_run(
        container, status=RunStatus.CREATED, workspace="ws-direct-created"
    )
    run = await container.run_store.get_run(run_id)
    assert run is not None
    assert executable_by_consumer(run) is False


# --- #251 criterion 2: owned work this process can never run must not sit ----


async def test_a_run_naming_an_unregistered_kind_fails_visibly() -> None:
    """#251's second criterion. Eligibility used to exclude an unresolvable
    kind *before* the claim, so the Run was never touched and sat QUEUED
    forever — durable state claiming work nobody would ever do, which is the
    defect the consumer exists to remove."""
    from maistro.runs.consumption import UNRESOLVABLE_NODE_KIND

    container = await _container()
    run_id = await _admit_schedule_run(
        container, kind="test.consumer.never_registered", workspace="ws-unresolvable"
    )

    executed = await container.execute_admitted_runs()

    assert executed == 0  # nothing ran; the Run was disposed of, not executed
    run = await container.run_store.get_run(run_id)
    assert run is not None
    assert run.status is RunStatus.FAILED
    assert run.error is not None
    assert UNRESOLVABLE_NODE_KIND in run.error
    assert "test.consumer.never_registered" in run.error


async def test_a_multi_node_run_still_waits_rather_than_failing() -> None:
    """ "Not yet" is not "never": traversal (#44/#34) will run this one, so
    failing it here would destroy work that is legitimately owed."""
    container = await _container()
    run_id = await _admit_schedule_run(container, nodes=2, workspace="ws-multi-waits")

    assert await container.execute_admitted_runs() == 0

    run = await container.run_store.get_run(run_id)
    assert run is not None
    assert run.status is RunStatus.QUEUED


async def test_an_unowned_run_with_an_unregistered_kind_is_left_alone() -> None:
    """Disposal is only for Runs this consumer owns. A foreign admission
    source keeps its Run, unresolvable here or not."""
    container = await _container()
    run_id = await _admit_schedule_run(
        container,
        kind="test.consumer.never_registered",
        source="task_queue",
        workspace="ws-foreign-unresolvable",
    )

    assert await container.execute_admitted_runs() == 0

    run = await container.run_store.get_run(run_id)
    assert run is not None
    assert run.status is RunStatus.QUEUED


async def test_two_ticks_do_not_both_dispose_of_one_unresolvable_run() -> None:
    """The claim is the mutex for disposal exactly as it is for execution."""
    container = await _container()
    run_id = await _admit_schedule_run(
        container, kind="test.consumer.never_registered", workspace="ws-unresolvable-race"
    )

    await asyncio.gather(
        container.execute_admitted_runs(),
        container.execute_admitted_runs(),
    )

    run = await container.run_store.get_run(run_id)
    assert run is not None
    assert run.status is RunStatus.FAILED


async def test_a_disposal_that_loses_its_claim_is_logged_never_raised(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The concurrent-disposal case from the losing side.

    Two ticks can only race here when the second still sees the Run listed;
    once the first has disposed of it, the second's claim is refused by the
    lifecycle table. That refusal is normal, not an error to propagate — a
    tick that lost is finished, and the Run is already in the state it wanted.
    """
    import logging

    container = await _container()
    run_id = await _admit_schedule_run(
        container, kind="test.consumer.never_registered", workspace="ws-lost-disposal"
    )
    # Dispose of it, exactly as the winning tick would.
    await container._fail_unresolvable_run(run_id, "unresolvable_node_kind: x")

    with caplog.at_level(logging.WARNING):
        await container._fail_unresolvable_run(run_id, "unresolvable_node_kind: x")

    assert "could not be settled" in caplog.text
    run = await container.run_store.get_run(run_id)
    assert run is not None
    assert run.status is RunStatus.FAILED


async def test_schedule_executor_requires_physical_claim_capability() -> None:
    from maistro.projects.scope_store import InMemoryProjectScopeStore
    from maistro.runs.consumption import ScheduleAttemptExecutor
    from maistro.runs.store import InMemoryRunStore, RunIntegrityError

    store = InMemoryRunStore(project_store=InMemoryProjectScopeStore())
    with pytest.raises(RunIntegrityError, match="consumer claim capability"):
        ScheduleAttemptExecutor(store)


class _FakeClaimStore:
    def __init__(self) -> None:
        self.captured_deadlines: list[datetime | None] = []

    async def claim_consumer_run(self, _run_id: str, **kwargs: Any) -> Any:
        self.captured_deadlines.append(kwargs.get("deadline_at"))
        return SimpleNamespace(
            attempt=SimpleNamespace(
                attempt_id="att-1",
                node_run_id="nr-1",
                run_id=_run_id,
                status=AttemptStatus.RUNNING,
            )
        )

    async def get_run(self, run_id: str) -> Any:
        return SimpleNamespace(run_id=run_id, status=RunStatus.COMPLETED)


def _fake_consumer_run(
    *,
    status: RunStatus = RunStatus.QUEUED,
    source: str = SCHEDULE_SOURCE,
    node_types: tuple[str, ...] = ("test.consumer.tick",),
) -> Any:
    nodes = [
        SimpleNamespace(node_id=f"n{i}", node_type=nt, parameters={}, inputs={})
        for i, nt in enumerate(node_types)
    ]
    graph = SimpleNamespace(graph_id="g-1", materialize=lambda: SimpleNamespace(nodes=nodes))
    return SimpleNamespace(
        run_id="r-1",
        status=status,
        provenance={ADMISSION_SOURCE: source},
        graph=graph,
        accounting_principal_id="u-1",
        workspace_id="ws-1",
        project_id="proj-1",
    )


@pytest.mark.asyncio
async def test_consumption_mutation_contracts() -> None:
    """Exact contracts for executor bounds, deadlines, pause/failure translation, and recovery resume."""
    assert timedelta(seconds=30) == DEFAULT_SCHEDULE_LEASE_TTL
    kw = inspect.Parameter.KEYWORD_ONLY
    assert inspect.signature(ScheduleAttemptExecutor.__init__).parameters["runtime"].kind is kw
    assert inspect.signature(ScheduleAttemptExecutor._context).parameters["resumed"].kind is kw
    assert inspect.signature(resumable_pause).parameters["now"].kind is kw

    # Minimal claim-capable store for constructor & deadline checks
    fake_store = _FakeClaimStore()
    captured_deadlines = fake_store.captured_deadlines
    _fake_run = _fake_consumer_run
    # timeout_s & lease_ttl validation (L95, L97)
    assert ScheduleAttemptExecutor(fake_store, timeout_s=0.5) is not None  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="timeout_s"):
        ScheduleAttemptExecutor(fake_store, timeout_s=0.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="timeout_s"):
        ScheduleAttemptExecutor(fake_store, timeout_s=-1.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="lease_ttl"):
        ScheduleAttemptExecutor(fake_store, lease_ttl=timedelta(seconds=0))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="lease_ttl"):
        ScheduleAttemptExecutor(fake_store, lease_ttl=timedelta(seconds=-1))  # type: ignore[arg-type]

    # consumer_owns / unresolvable_reason / executable_by_consumer / parked_by_consumer / resumable_by_consumer
    assert consumer_owns(_fake_run(status=RunStatus.WAITING)) is False
    assert unresolvable_reason(_fake_run(node_types=())) is None
    assert (
        unresolvable_reason(_fake_run(node_types=("test.consumer.tick", "test.consumer.tick")))
        is None
    )
    assert executable_by_consumer(_fake_run(node_types=())) is False
    assert parked_by_consumer(_fake_run(status=RunStatus.WAITING, source="manual")) is False
    assert parked_by_consumer(_fake_run(status=RunStatus.RUNNING, source=SCHEDULE_SOURCE)) is False
    assert resumable_by_consumer(_fake_run(status=RunStatus.QUEUED)) is False
    assert resumable_by_consumer(_fake_run(status=RunStatus.WAITING, node_types=())) is False
    assert (
        resumable_by_consumer(
            _fake_run(
                status=RunStatus.WAITING,
                node_types=("test.consumer.tick", "test.consumer.tick"),
            )
        )
        is False
    )
    assert (
        resumable_by_consumer(
            _fake_run(status=RunStatus.WAITING, node_types=("test.consumer.never_registered",))
        )
        is False
    )
    assert resumable_by_consumer(_fake_run(status=RunStatus.WAITING)) is True

    # deadline_at computation (L140) + execute() / _node_executor() status & output translation (L156-163, L230-268)
    human_reason = next(iter(HUMAN_PAUSE_REASONS))
    timer_reason = next(iter(TIMER_RESUMABLE_PAUSE_REASONS))
    t_resume = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)

    class _FakeNode:
        def __init__(self, result: Any) -> None:
            self._result = result

        async def run(self, _inputs: Any, _ctx: Any) -> Any:
            return self._result

    async def _exercise_both(
        result_obj: Any,
        *,
        expect_exc: type[Exception] | None = None,
        match: str | None = None,
        expected_out: Any = None,
    ) -> None:
        run_obj = _fake_run()
        spec = run_obj.graph.materialize().nodes[0]
        exec_obj = ScheduleAttemptExecutor(
            fake_store,  # type: ignore[arg-type]
            timeout_s=60.0,
            node_resolver=lambda _nid, _g: _FakeNode(result_obj),
        )
        # 1. Direct _node_executor
        fn = exec_obj._node_executor(run_obj, spec, {})
        if expect_exc is not None:
            with pytest.raises(expect_exc, match=match):
                await fn({}, None)
        else:
            assert await fn({}, None) == expected_out

        # 2. execute() inner _run + deadline_at verification
        captured_fn: list[Any] = []

        async def _capture_execute_claimed(
            _att: Any, _inp: Any, _ctx: Any, *, executor: Any, **_kw: Any
        ) -> Any:
            captured_fn.append(executor)
            return await executor({}, None)

        exec_obj._attempts = SimpleNamespace(execute_claimed=_capture_execute_claimed)  # type: ignore[assignment]
        captured_deadlines.clear()
        before = datetime.now(UTC)
        if expect_exc is ExecutionYielded:
            with pytest.raises(ExecutionYielded):
                await exec_obj.execute(run_obj)
        else:
            await exec_obj.execute(run_obj)
        after = datetime.now(UTC)
        dl = captured_deadlines[0]
        assert dl is not None
        assert before + timedelta(seconds=55) <= dl <= after + timedelta(seconds=65)
        if expect_exc is not None:
            with pytest.raises(expect_exc, match=match):
                await captured_fn[0]({}, None)
        else:
            assert await captured_fn[0]({}, None) == expected_out

    await _exercise_both(
        SimpleNamespace(
            status="".join(["p", "a", "u", "s", "e", "d"]),
            success=True,
            resume_at=t_resume,
            metadata={"paused_reason": human_reason},
            error_code=None,
            error_message=None,
            output=None,
        ),
        expect_exc=ExecutionYielded,
    )
    await _exercise_both(
        SimpleNamespace(
            status="paused",
            success=False,
            resume_at=None,
            metadata=None,
            error_code=None,
            error_message=None,
            output=None,
        ),
        expect_exc=ScheduleExecutionFailed,
        match=r"paused: node 'n0' did not complete",
    )
    await _exercise_both(
        SimpleNamespace(
            status="z_other",
            success=True,
            resume_at=None,
            metadata=None,
            error_code="E_Z",
            error_message="z fail",
            output=None,
        ),
        expect_exc=ScheduleExecutionFailed,
        match=r"E_Z: z fail",
    )
    await _exercise_both(
        SimpleNamespace(
            status="aaa_fail",
            success=True,
            resume_at=None,
            metadata=None,
            error_code=None,
            error_message="a fail",
            output=None,
        ),
        expect_exc=ScheduleExecutionFailed,
        match=r"aaa_fail: a fail",
    )
    await _exercise_both(
        SimpleNamespace(
            status="completed",
            success=False,
            resume_at=None,
            metadata=None,
            error_code="E_COMP",
            error_message="bad comp",
            output=None,
        ),
        expect_exc=ScheduleExecutionFailed,
        match=r"E_COMP: bad comp",
    )
    await _exercise_both(
        SimpleNamespace(
            status="".join(["c", "o", "m", "p", "l", "e", "t", "e", "d"]),
            success=True,
            resume_at=None,
            metadata=None,
            error_code=None,
            error_message=None,
            output=_TickOut(text="dumped"),
        ),
        expected_out={"text": "dumped"},
    )
    await _exercise_both(
        SimpleNamespace(
            status="completed",
            success=True,
            resume_at=None,
            metadata=None,
            error_code=None,
            error_message=None,
            output={"raw": 42},
        ),
        expected_out={"raw": 42},
    )

    # _context resumed resume_at set vs None (L308) + _awaits_human_answer / _pause_evidence (L330-337) + _with_attempt_identity (L352)
    exec_plain = ScheduleAttemptExecutor(fake_store)  # type: ignore[arg-type]
    run_one = _fake_run()
    spec_one = run_one.graph.materialize().nodes[0]
    p_with_dt = ParkedPause("nr-1", "n0", timer_reason, t_resume, {"k": "v"})
    p_no_dt = ParkedPause("nr-1", "n0", timer_reason, None, {})
    assert (
        exec_plain._context(run_one, spec_one, resumed=p_with_dt).metadata[RESUMED_PAUSE_KEY][
            "resume_at"
        ]
        == t_resume.isoformat()
    )
    assert (
        exec_plain._context(run_one, spec_one, resumed=p_no_dt).metadata[RESUMED_PAUSE_KEY][
            "resume_at"
        ]
        is None
    )

    assert _awaits_human_answer(SimpleNamespace(metadata=None)) is False
    assert _awaits_human_answer(SimpleNamespace(metadata={"paused_reason": human_reason})) is True
    assert _pause_evidence(SimpleNamespace(metadata={"paused_reason": ""}, resume_at=None)) == {
        "paused_reason": None,
        "resume_at": None,
        "metadata": {"paused_reason": ""},
    }
    assert _pause_evidence(
        SimpleNamespace(metadata={"paused_reason": timer_reason}, resume_at=t_resume)
    ) == {
        "paused_reason": timer_reason,
        "resume_at": t_resume.isoformat(),
        "metadata": {"paused_reason": timer_reason},
    }
    plain_ctx = object()
    assert (
        _with_attempt_identity(SimpleNamespace(node_run_id="nr", attempt_id="a"), plain_ctx)
        is plain_ctx
    )


def test_consumption_pause_and_recovery_mutation_contracts() -> None:
    human_reason = next(iter(HUMAN_PAUSE_REASONS))
    timer_reason = next(iter(TIMER_RESUMABLE_PAUSE_REASONS))
    t_resume = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    p_with_dt = ParkedPause("nr-1", "n0", timer_reason, t_resume, {"k": "v"})
    p_no_dt = ParkedPause("nr-1", "n0", timer_reason, None, {})

    # ParkedPause dataclass (frozen + slots, L447) and elapsed() boundaries (L463)
    with pytest.raises(FrozenInstanceError):
        p_with_dt.reason = "x"  # type: ignore[misc]
    assert not hasattr(p_with_dt, "__dict__")
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    now_eq = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    assert p_no_dt.elapsed(now) is False
    assert p_with_dt.elapsed(now_eq) is True
    assert p_with_dt.elapsed(now + timedelta(seconds=1)) is True
    assert p_with_dt.elapsed(now - timedelta(seconds=1)) is False

    # _pause_from_attempt (L474-492) & _pause_behind_recovery (L509-511) & resumable_pause (L534-543)
    nr_wait = SimpleNamespace(node_run_id="nr-1", node_id="n0", status=RunStatus.WAITING)
    nr_run = SimpleNamespace(node_run_id="nr-1", node_id="n0", status=RunStatus.RUNNING)
    for bad_status in (AttemptStatus.FAILED, AttemptStatus.CANCELLED, AttemptStatus.TIMED_OUT):
        assert _pause_from_attempt(nr_wait, SimpleNamespace(status=bad_status, result={})) is None  # type: ignore[arg-type]
    assert (
        _pause_from_attempt(nr_wait, SimpleNamespace(status=AttemptStatus.YIELDED, result="bad"))
        is None
    )  # type: ignore[arg-type]

    tz_plus2 = timezone(timedelta(hours=2))
    att_naive = SimpleNamespace(
        status=AttemptStatus.YIELDED,
        result={
            "paused_reason": timer_reason,
            "resume_at": "2026-06-01T11:00:00",
            "metadata": {"a": 1},
        },
        error="",
    )
    att_aware = SimpleNamespace(
        status=AttemptStatus.YIELDED,
        result={
            "paused_reason": timer_reason,
            "resume_at": "2026-06-01T11:00:00+02:00",
            "metadata": "bad",
        },
        error="",
    )
    p_naive = _pause_from_attempt(nr_wait, att_naive)  # type: ignore[arg-type]
    assert (
        p_naive is not None
        and p_naive.resume_at == datetime(2026, 6, 1, 11, 0, tzinfo=UTC)
        and p_naive.metadata == {"a": 1}
    )
    p_aware = _pause_from_attempt(nr_wait, att_aware)  # type: ignore[arg-type]
    assert (
        p_aware is not None
        and p_aware.resume_at == datetime(2026, 6, 1, 11, 0, tzinfo=tz_plus2)
        and p_aware.metadata == {}
    )

    reclaimed_att = SimpleNamespace(
        status=AttemptStatus.CANCELLED,
        cancellation_cause=CancellationCause.RECOVERED,
        result=None,
        error=reclaimed_attempt_error("worker-1"),
    )
    assert is_reclaimed_attempt(reclaimed_att) is True  # type: ignore[arg-type]
    behind = _pause_behind_recovery(nr_wait, [att_naive, reclaimed_att])  # type: ignore[arg-type,list-item]
    assert behind is not None and behind.reason == timer_reason

    # resumable_pause all 5 guard branches
    assert resumable_pause(nr_run, [att_naive], now=now) is None  # type: ignore[arg-type,list-item]
    assert resumable_pause(nr_wait, [], now=now) is None  # type: ignore[arg-type]
    assert (
        resumable_pause(
            nr_wait, [SimpleNamespace(status=AttemptStatus.FAILED, result={}, error="")], now=now
        )
        is None
    )  # type: ignore[arg-type,list-item]
    att_human = SimpleNamespace(
        status=AttemptStatus.YIELDED,
        result={
            "paused_reason": human_reason,
            "resume_at": "2026-06-01T11:00:00+00:00",
            "metadata": {},
        },
        error="",
    )
    assert resumable_pause(nr_wait, [att_human], now=now) is None  # type: ignore[arg-type,list-item]
    att_future = SimpleNamespace(
        status=AttemptStatus.YIELDED,
        result={
            "paused_reason": timer_reason,
            "resume_at": "2026-06-01T13:00:00+00:00",
            "metadata": {},
        },
        error="",
    )
    assert resumable_pause(nr_wait, [att_future], now=now) is None  # type: ignore[arg-type,list-item]
    assert resumable_pause(nr_wait, [att_naive, reclaimed_att], now=now) == p_naive  # type: ignore[arg-type,list-item]

    # L97 lease_ttl validation fires BEFORE L99 RunIntegrityError on non-claim store.
    for bad_ttl in (timedelta(0), timedelta(seconds=-0.5), timedelta(seconds=-2)):
        with pytest.raises(ValueError, match="lease_ttl must be positive"):
            ScheduleAttemptExecutor(object(), lease_ttl=bad_ttl)  # type: ignore[arg-type]

    # L391 unresolvable_reason returns None for multi-node graphs even when node[0] has unknown kind.
    two_node_run = SimpleNamespace(
        graph=SimpleNamespace(
            materialize=lambda: SimpleNamespace(
                nodes=[
                    SimpleNamespace(node_type="definitely_unknown_kind"),
                    SimpleNamespace(node_type="also_unknown"),
                ]
            )
        )
    )
    assert unresolvable_reason(two_node_run) is None  # type: ignore[arg-type]
