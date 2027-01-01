"""A parked schedule Run resumes where it stopped, or stays parked (#641).

SPEC-082926-a44e. #636 gave the consumer a real yield disposition; nothing read
it back. `execute_admitted_runs` polls QUEUED only, so a Run that paused was
durably correct and permanently inert -- and the obvious repair, requeueing it,
is worse than the gap: the consumer opens a *new* NodeRun at the node's
beginning, and `agent.delegate_remote` dispatches before it pauses.

The dispatch-counting node is the load-bearing fixture here. Every other case
could be satisfied by a tick that resumed nothing at all; only a node that
counts how many times it took its dispatch branch can tell "correctly refused"
from "did nothing".
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from maistro.container import Container, create_container
from maistro.graph import Graph, Node
from maistro.graph.nodes import BaseNode, NodeContext, register_node
from maistro.graph.nodes.base import (
    PAUSE_AWAITING_REMOTE_DELEGATION,
    PAUSE_RESUME_CONDITIONS,
    PAUSE_WAITING_ON_JIRA_SUBTASKS,
    RESUME_ON_ANSWER,
    RESUME_ON_ELAPSED,
    pause_until,
    resumed_pause,
)
from maistro.runs.model import AttemptStatus, RunStatus
from maistro.runs.sources import ADMISSION_SOURCE, SCHEDULE_INPUTS_KEY, SCHEDULE_SOURCE
from maistro.runs.store import RunIntegrityError
from maistro.testing import (
    DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    grant_configured_workspace_membership,
    grant_workspace_membership,
)
from maistro.types.config import AgentConfig

pytestmark = [pytest.mark.contract("behavioral")]

#: A reason no node raises and the table does not classify. Spelled here rather
#: than borrowed from the table, because the case under test is precisely a
#: reason the table has never heard of.
UNCLASSIFIED_REASON = "awaiting_something_nobody_declared"


class _PauseIn(BaseModel):
    marker: str = "m"


class _PauseOut(BaseModel):
    text: str


class _PollingPauseNode(BaseNode[_PauseIn, _PauseOut]):
    """Pauses on a poll reason, then completes once resumed."""

    kind: ClassVar[str] = "test.resume.polling"
    kind_category: ClassVar = "wait"
    input_schema: ClassVar[type[BaseModel]] = _PauseIn
    output_schema: ClassVar[type[BaseModel]] = _PauseOut
    reaches: ClassVar[int] = 0
    carried: ClassVar[dict[str, Any]] = {}

    async def _execute(self, inputs: _PauseIn, ctx: NodeContext) -> _PauseOut:
        type(self).reaches += 1
        carried = resumed_pause(ctx)
        type(self).carried = carried
        if not carried:
            pause_until(
                PAUSE_WAITING_ON_JIRA_SUBTASKS,
                resume_at=datetime.now(UTC) - timedelta(seconds=1),
                metadata={"first_seen": datetime.now(UTC).isoformat()},
            )
        return _PauseOut(text=f"resumed:{inputs.marker}")


class _DispatchingPauseNode(BaseNode[_PauseIn, _PauseOut]):
    """`agent.delegate_remote`'s shape: dispatch, then pause for the answer.

    The counter is the point. A tick that re-entered this node would take the
    dispatch branch a second time, because the answer it waits for is not
    there -- and a second dispatch is a second piece of real work sent out.
    """

    kind: ClassVar[str] = "test.resume.dispatching"
    kind_category: ClassVar = "wait"
    input_schema: ClassVar[type[BaseModel]] = _PauseIn
    output_schema: ClassVar[type[BaseModel]] = _PauseOut
    dispatches: ClassVar[int] = 0

    async def _execute(self, inputs: _PauseIn, ctx: NodeContext) -> _PauseOut:
        type(self).dispatches += 1
        pause_until(
            PAUSE_AWAITING_REMOTE_DELEGATION,
            resume_at=datetime.now(UTC) - timedelta(seconds=1),
            metadata={"dispatched": True},
        )
        return _PauseOut(text="unreachable")


class _FailingNode(BaseNode[_PauseIn, _PauseOut]):
    """Fails, so its Run parks WAITING and is never resumable.

    The backlog this tick has to see past. A failure's park means a retry
    decision is owed, which is somebody else's to take.
    """

    kind: ClassVar[str] = "test.resume.failing"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _PauseIn
    output_schema: ClassVar[type[BaseModel]] = _PauseOut
    reaches: ClassVar[int] = 0

    async def _execute(self, inputs: _PauseIn, ctx: NodeContext) -> _PauseOut:
        type(self).reaches += 1
        raise RuntimeError("this node always fails")


class _UnclassifiedPauseNode(BaseNode[_PauseIn, _PauseOut]):
    """Pauses for a reason the table has never heard of."""

    kind: ClassVar[str] = "test.resume.unclassified"
    kind_category: ClassVar = "wait"
    input_schema: ClassVar[type[BaseModel]] = _PauseIn
    output_schema: ClassVar[type[BaseModel]] = _PauseOut
    reaches: ClassVar[int] = 0

    async def _execute(self, inputs: _PauseIn, ctx: NodeContext) -> _PauseOut:
        type(self).reaches += 1
        pause_until(
            UNCLASSIFIED_REASON,
            resume_at=datetime.now(UTC) - timedelta(seconds=1),
        )
        return _PauseOut(text="unreachable")


class _HardCrash(BaseException):
    """Simulate process death without letting the Attempt terminalize."""


class _LeaseResumeNode(BaseNode[_PauseIn, _PauseOut]):
    """Pause once, then exercise a resumed Attempt's lease."""

    kind: ClassVar[str] = "test.resume.lease"
    kind_category: ClassVar = "wait"
    input_schema: ClassVar[type[BaseModel]] = _PauseIn
    output_schema: ClassVar[type[BaseModel]] = _PauseOut
    reaches: ClassVar[int] = 0
    mode: ClassVar[str] = "complete"

    async def _execute(self, inputs: _PauseIn, ctx: NodeContext) -> _PauseOut:
        type(self).reaches += 1
        if type(self).reaches == 1:
            pause_until(
                PAUSE_WAITING_ON_JIRA_SUBTASKS,
                resume_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        if type(self).mode == "slow":
            # Longer than the healthy-resume TTL below, so completion proves
            # the heartbeat renewed the lease. Half a second leaves room for a
            # coverage runner to stall the loop; a 60ms TTL lapsed on #3492
            # with "confirmed lease expiry already passed".
            await asyncio.sleep(1.2)
        elif type(self).mode == "crash":
            raise _HardCrash()
        return _PauseOut(text=f"resumed:{inputs.marker}")


class _CrashAfterResumeNode(BaseNode[_PauseIn, _PauseOut]):
    """Pauses once, then stays live until the resumed worker is killed."""

    kind: ClassVar[str] = "test.resume.crash-after-resume"
    kind_category: ClassVar = "wait"
    input_schema: ClassVar[type[BaseModel]] = _PauseIn
    output_schema: ClassVar[type[BaseModel]] = _PauseOut
    resumed_started: ClassVar[asyncio.Event | None] = None

    async def _execute(self, inputs: _PauseIn, ctx: NodeContext) -> _PauseOut:
        if resumed_pause(ctx):
            event = type(self).resumed_started
            assert event is not None
            event.set()
            await asyncio.sleep(3600)
        pause_until(
            PAUSE_WAITING_ON_JIRA_SUBTASKS,
            resume_at=datetime.now(UTC) - timedelta(seconds=1),
        )
        return _PauseOut(text="unreachable")


class _CrashOnceAfterResumeNode(BaseNode[_PauseIn, _PauseOut]):
    """Pauses, hangs on its first resume until killed, completes on the second."""

    kind: ClassVar[str] = "test.resume.crash-once-after-resume"
    kind_category: ClassVar = "wait"
    input_schema: ClassVar[type[BaseModel]] = _PauseIn
    output_schema: ClassVar[type[BaseModel]] = _PauseOut
    resumed_started: ClassVar[asyncio.Event | None] = None
    resumes: ClassVar[int] = 0
    carried: ClassVar[dict[str, Any]] = {}

    async def _execute(self, inputs: _PauseIn, ctx: NodeContext) -> _PauseOut:
        carried = resumed_pause(ctx)
        if carried:
            type(self).resumes += 1
            type(self).carried = carried
            if type(self).resumes == 1:
                event = type(self).resumed_started
                assert event is not None
                event.set()
                await asyncio.sleep(3600)
            return _PauseOut(text=f"resumed:{inputs.marker}")
        pause_until(
            PAUSE_WAITING_ON_JIRA_SUBTASKS,
            resume_at=datetime.now(UTC) - timedelta(seconds=1),
            metadata={"first_seen": "2026-09-01T00:00:00+00:00"},
        )
        return _PauseOut(text="unreachable")


for _cls in (
    _PollingPauseNode,
    _DispatchingPauseNode,
    _UnclassifiedPauseNode,
    _CrashAfterResumeNode,
    _CrashOnceAfterResumeNode,
    _FailingNode,
    _LeaseResumeNode,
):
    with contextlib.suppress(ValueError):
        register_node(_cls)


async def _container() -> Container:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    await grant_configured_workspace_membership(container)
    return container


async def _parked_run(container: Container, kind: str, *, workspace: str) -> str:
    """Admit a schedule Run and tick it once, so it parks the way production does.

    Built by *running* the consumer rather than by writing a parked row: a
    hand-made NodeRun and Attempt would let this suite agree with itself about
    what a pause looks like while disagreeing with the code that writes one.
    """
    if await container.workspace_store.get(workspace) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace, workspace_id=workspace
        )
    await grant_workspace_membership(container.workspace_store, workspace)
    root = await container.project_scope_store.create_root(workspace)
    graph = Graph(
        workspace_id=workspace,
        project_id=root.project_id,
        name="scheduled work",
        nodes=[Node(node_id="n1", node_type=kind)],
    )
    run = await container.run_store.create_run(
        graph,
        provenance={ADMISSION_SOURCE: SCHEDULE_SOURCE, SCHEDULE_INPUTS_KEY: {"marker": "m"}},
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert await container.execute_admitted_runs() == 1
    parked = await container.run_store.get_run(run.run_id)
    assert parked is not None
    assert parked.status in {RunStatus.WAITING, RunStatus.PAUSED}
    return run.run_id


class TestResumedAttemptLeases:
    async def _parked_lease_run(self, container: Container) -> tuple[Any, Any, Any]:
        _LeaseResumeNode.reaches = 0
        _LeaseResumeNode.mode = "complete"
        run_id = await _parked_run(container, _LeaseResumeNode.kind, workspace="resume-lease-ws")
        run = await container.run_store.get_run(run_id)
        assert run is not None
        (node_run,) = await container.run_store.list_node_runs(run_id)
        attempts = await container.run_store.list_attempts(node_run.node_run_id)
        assert len(attempts) == 1
        from maistro.runs.consumption import resumable_pause

        pause = resumable_pause(node_run, attempts, now=datetime.now(UTC))
        assert pause is not None
        return run, node_run, pause

    @pytest.mark.ac("ADR-082526-b36a/AC-8")
    async def test_a_healthy_resumed_attempt_renews_its_lease(self) -> None:
        """A resumed Attempt survives work longer than its configured TTL."""
        from maistro.runs.consumption import ScheduleAttemptExecutor
        from maistro.runtime import PythonExecutionRuntime

        container = await _container()
        run, _node_run, pause = await self._parked_lease_run(container)
        _LeaseResumeNode.mode = "slow"
        executor = ScheduleAttemptExecutor(
            container.run_store,
            runtime=PythonExecutionRuntime(),
            lease_ttl=timedelta(seconds=0.5),
        )

        resumed = await executor.resume(run, pause)

        assert resumed.status is RunStatus.COMPLETED
        (node_run,) = await container.run_store.list_node_runs(run.run_id)
        attempts = await container.run_store.list_attempts(node_run.node_run_id)
        assert attempts[-1].status is AttemptStatus.COMPLETED
        assert attempts[-1].execution_lease is not None
        assert _LeaseResumeNode.reaches == 2

    @pytest.mark.ac("ADR-082526-b36a/AC-1")
    @pytest.mark.ac("ADR-082526-b36a/AC-3")
    @pytest.mark.ac("ADR-082526-b36a/AC-7")
    async def test_a_restarted_resume_attempt_is_reclaimed_and_can_retry(self) -> None:
        """A fresh executor preserves recovery across a resumed Attempt crash."""
        from maistro.runs.consumption import ScheduleAttemptExecutor
        from maistro.runtime import PythonExecutionRuntime

        container = await _container()
        run, node_run, pause = await self._parked_lease_run(container)
        _LeaseResumeNode.mode = "crash"
        ttl = timedelta(seconds=0.06)
        restarted_executor = ScheduleAttemptExecutor(
            container.run_store,
            runtime=PythonExecutionRuntime(),
            lease_ttl=ttl,
        )

        with pytest.raises(_HardCrash):
            await restarted_executor.resume(run, pause)

        attempts = await container.run_store.list_attempts(node_run.node_run_id)
        resumed_attempt = attempts[-1]
        assert resumed_attempt.status is AttemptStatus.RUNNING
        lease = resumed_attempt.execution_lease
        assert lease is not None and lease.expires_at is not None

        assert (
            await container.recover_abandoned_attempts(
                now=lease.expires_at + timedelta(microseconds=1)
            )
            == 1
        )
        recovered = await container.run_store.get_attempt(resumed_attempt.attempt_id)
        assert recovered is not None and recovered.status is AttemptStatus.CANCELLED

        _LeaseResumeNode.mode = "complete"
        after_recovery = await container.run_store.get_run(run.run_id)
        assert after_recovery is not None and after_recovery.status is RunStatus.WAITING
        completed = await restarted_executor.resume(after_recovery, pause)

        assert completed.status is RunStatus.COMPLETED
        attempts = await container.run_store.list_attempts(node_run.node_run_id)
        assert attempts[-1].status is AttemptStatus.COMPLETED
        assert len(attempts) == 3


class TestTheTableClassifiesEveryPause:
    @pytest.mark.ac("SPEC-082926-a44e/AC-6")
    def test_every_reason_states_what_wakes_it(self) -> None:
        """An unclassified reason is not resumable, so a reason that fell out of
        the table would go quiet rather than loud. The set is pinned against the
        owners table, which the #545 structural guard already ties to the nodes."""
        from maistro.graph.nodes.base import PAUSE_REASON_OWNERS

        assert set(PAUSE_RESUME_CONDITIONS) == set(PAUSE_REASON_OWNERS)
        assert set(PAUSE_RESUME_CONDITIONS.values()) <= {RESUME_ON_ANSWER, RESUME_ON_ELAPSED}

    @pytest.mark.ac("SPEC-082926-a44e/AC-6")
    def test_every_human_pause_needs_an_answer(self) -> None:
        """A person cannot be woken by a clock. If a human reason were ever
        classified elapsed, the tick would re-enter a node that is showing
        somebody a prompt."""
        from maistro.graph.nodes.base import HUMAN_PAUSE_REASONS

        assert all(PAUSE_RESUME_CONDITIONS[r] == RESUME_ON_ANSWER for r in HUMAN_PAUSE_REASONS)

    @pytest.mark.ac("SPEC-082926-a44e/AC-6")
    def test_a_dispatching_pause_is_answer_gated_even_though_a_system_owes_it(self) -> None:
        """The reason the two tables cannot be one: `awaiting_remote_delegation`
        is owed by the *system*, and re-entering it still re-dispatches."""
        assert PAUSE_RESUME_CONDITIONS[PAUSE_AWAITING_REMOTE_DELEGATION] == RESUME_ON_ANSWER


class TestAnElapsedPollResumes:
    @pytest.mark.ac("SPEC-082926-a44e/AC-1")
    async def test_a_parked_poll_whose_time_has_passed_is_resumed(self) -> None:
        _PollingPauseNode.reaches = 0
        container = await _container()
        run_id = await _parked_run(container, _PollingPauseNode.kind, workspace="resume-ws-1")

        assert await container.resume_parked_runs() == 1

        run = await container.run_store.get_run(run_id)
        assert run is not None
        assert run.status is RunStatus.COMPLETED
        assert _PollingPauseNode.reaches == 2

    @pytest.mark.ac("SPEC-082926-a44e/AC-3")
    async def test_resuming_continues_the_parked_node_run(self) -> None:
        """One NodeRun, two Attempts. A second NodeRun would make the Run's own
        history claim the node was reached twice, which is what parking rather
        than failing was supposed to avoid."""
        _PollingPauseNode.reaches = 0
        container = await _container()
        run_id = await _parked_run(container, _PollingPauseNode.kind, workspace="resume-ws-2")
        (before,) = await container.run_store.list_node_runs(run_id)

        await container.resume_parked_runs()

        (after,) = await container.run_store.list_node_runs(run_id)
        assert after.node_run_id == before.node_run_id
        attempts = await container.run_store.list_attempts(after.node_run_id)
        assert [a.ordinal for a in attempts] == [1, 2]
        assert attempts[0].status is AttemptStatus.YIELDED
        assert attempts[1].status is AttemptStatus.COMPLETED

    @pytest.mark.ac("SPEC-082926-a44e/AC-3")
    async def test_the_pause_metadata_reaches_the_resumed_node(self) -> None:
        """Continuing rather than restarting is only true if the node can tell.
        Without its own pause record back, a polling node takes its first-reach
        branch again and its deadline can never be reached."""
        _PollingPauseNode.reaches = 0
        _PollingPauseNode.carried = {}
        container = await _container()
        await _parked_run(container, _PollingPauseNode.kind, workspace="resume-ws-3")

        await container.resume_parked_runs()

        assert _PollingPauseNode.carried.get("first_seen")
        assert _PollingPauseNode.carried["paused_reason"] == PAUSE_WAITING_ON_JIRA_SUBTASKS


@pytest.mark.ac("ADR-082526-b36a/AC-7")
async def test_a_resumed_schedule_attempt_is_leased_and_reclaimed_after_worker_death(
    schedule_spine: Any,
) -> None:
    """A resumed physical try has the same crash boundary as first reach.

    The store fixture covers memory, SQLite, and PostgreSQL when configured. A
    fresh durable store is reopened for the SQLite and PostgreSQL legs before
    the ordinary recovery tick, modeling a restarted worker without introducing
    schedule-owned repair. The final explicit retry proves recovery leaves the
    canonical spine usable by the policy that owns retry decisions.
    """
    from maistro.runs.consumption import ScheduleAttemptExecutor, resumable_pause

    store, workspace, project_id, reopen = schedule_spine
    recovery_container = await _container()
    graph = Graph(
        workspace_id=workspace,
        project_id=project_id,
        name="resumable schedule lease",
        nodes=[Node(node_id="n1", node_type=_CrashAfterResumeNode.kind)],
    )
    run = await store.create_run(
        graph,
        provenance={ADMISSION_SOURCE: SCHEDULE_SOURCE, SCHEDULE_INPUTS_KEY: {"marker": "m"}},
        initial_status=RunStatus.QUEUED,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    # The lease must outlive worst-case event-loop latency on a loaded,
    # coverage-instrumented runner: the heartbeat ticks at ttl/3, and a
    # first tick that lands after the expiry boundary is refused
    # (`renew_attempt_lease` raises on a lapsed lease) and stops the
    # heartbeat permanently — correct production behavior for a worker
    # silent past its TTL, but here it reads as "never renewed" and fails
    # the poll below (seen as a flaky "not renewed by the heartbeat" on
    # the no-services coverage job, run 40142381555; reproduced locally by
    # stalling the loop for 1s after resume with ttl=0.5s). 5s keeps the
    # first tick ~1.7s, far inside the lease, while the recovery tick's
    # explicit clock keeps the expiry boundary itself deterministic.
    ttl = timedelta(seconds=5)
    executor = ScheduleAttemptExecutor(store, lease_ttl=ttl)

    parked = await executor.execute(run)
    assert parked.status in {RunStatus.WAITING, RunStatus.PAUSED}
    (node_run,) = await store.list_node_runs(run.run_id)
    attempts = await store.list_attempts(node_run.node_run_id)
    first_lease = attempts[0].execution_lease
    assert first_lease is not None and first_lease.expires_at is not None
    assert first_lease.expires_at - first_lease.issued_at == ttl
    pause = resumable_pause(node_run, attempts, now=datetime.now(UTC))
    assert pause is not None

    _CrashAfterResumeNode.resumed_started = asyncio.Event()
    worker = asyncio.create_task(executor.resume(parked, pause))
    try:
        await _CrashAfterResumeNode.resumed_started.wait()
        attempts = await store.list_attempts(node_run.node_run_id)
        resumed = attempts[-1]
        assert resumed.status is AttemptStatus.RUNNING
        lease = resumed.execution_lease
        assert lease is not None and lease.expires_at is not None, (
            "a schedule resume must opt into the same finite lease as first reach"
        )
        assert lease.expires_at - lease.issued_at == ttl
        # Poll for a renewal instead of sleeping a fixed multiple of the TTL:
        # PostgreSQL round trips can consume most of a short test window, while
        # the explicit recovery clock below makes expiry itself deterministic.
        # The budget is completed poll iterations, not wall-clock: on a
        # coverage-instrumented CI runner, leaked background threads and disk
        # stalls can starve this loop's cooperative tasks (the heartbeat with
        # them) for whole seconds while any clock keeps advancing, so a
        # wall-clock deadline can expire without the heartbeat ever getting a
        # turn (seen as a flaky "not renewed by the heartbeat" on the
        # no-services coverage job and again on the coverage (PostgreSQL)
        # job's sqlite leg, adjacent pass and fail runs on the same head).
        # Each completed iteration proves the loop was scheduled; once it is,
        # the heartbeat's lapsed timer fires within a few iterations, so an
        # exhausted budget means the heartbeat genuinely never renewed.
        live = await store.get_attempt(resumed.attempt_id)
        polls_left = 150
        while (
            live is None
            or live.execution_lease is None
            or live.execution_lease.expires_at is None
            or live.execution_lease.expires_at <= lease.expires_at
        ):
            if polls_left <= 0:
                pytest.fail("a live resumed Attempt was not renewed by the heartbeat")
            polls_left -= 1
            await asyncio.sleep(0.05)
            live = await store.get_attempt(resumed.attempt_id)
        live_lease = live.execution_lease
        assert live_lease is not None and live_lease.expires_at is not None

        async def _dead(*_args: Any, **_kwargs: Any) -> Any:
            raise ConnectionError("resumed worker is gone")

        # Stop the heartbeat without orderly cancellation: this is the process
        # death boundary, leaving the Attempt durably RUNNING for recovery. The
        # recovery tick's explicit clock advances past the unrenewed expiry, so
        # this remains deterministic even when a durable backend has a sweep
        # running in another process.
        store.renew_lease = _dead  # type: ignore[method-assign]

        # Reopen the durable store before recovery. PostgreSQL gets a fresh
        # store object and SQLite closes/reopens its file-backed connection;
        # neither relies on the worker's process-local store state.
        recovery_store = await reopen()
        recovery_container.run_store = recovery_store
        assert (
            await recovery_container.recover_abandoned_attempts(
                now=live_lease.expires_at + timedelta(microseconds=1)
            )
            == 1
        )

        recovered = await recovery_store.get_attempt(resumed.attempt_id)
        recovered_node = await recovery_store.get_node_run(node_run.node_run_id)
        recovered_run = await recovery_store.get_run(run.run_id)
        assert recovered is not None and recovered.status is AttemptStatus.CANCELLED
        assert recovered_node is not None and recovered_node.status is RunStatus.WAITING
        assert recovered_run is not None and recovered_run.status is RunStatus.WAITING

        # Recovery parks the logical work; it does not invent a schedule retry.
        # Prove the canonical retry seam can make the next physical Attempt
        # when an owning policy explicitly chooses to continue.
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        from maistro.runs.service import RunExecutionService
        from maistro.runtime import PythonExecutionRuntime

        retry_service = RunExecutionService(
            store=recovery_store,
            runtime=PythonExecutionRuntime(),
            lease_ttl=ttl,
        )

        async def _retry(_work_item: Any, _context: Any) -> dict[str, bool]:
            return {"recovered": True}

        retried = await retry_service.retry_node(
            node_run.node_run_id,
            {"marker": "m"},
            None,
            executor=_retry,
            executor_id="schedule-consumer",
        )
        assert retried.status is AttemptStatus.COMPLETED
        completed_node = await recovery_store.get_node_run(node_run.node_run_id)
        completed_run = await recovery_store.get_run(run.run_id)
        assert completed_node is not None and completed_node.status is RunStatus.COMPLETED
        assert completed_run is not None and completed_run.status is RunStatus.COMPLETED
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


class TestAResumeThatCrashedIsResumedAgain:
    """The ordinary tick, not a hand-driven retry, continues after recovery (#1112).

    `recover_abandoned_attempts` reclaims the dead resume's Attempt as
    CANCELLED and parks the Run WAITING. Before this, `resumable_pause` read
    only the newest Attempt, so the reclaimed row hid the pause behind it and
    every later `resume_parked_runs` tick skipped the Run: durably parked,
    permanently inert, exactly the state #641 removed for the first pause.
    """

    async def test_the_tick_resumes_past_the_reclaimed_attempt(self) -> None:
        _CrashOnceAfterResumeNode.resumes = 0
        _CrashOnceAfterResumeNode.carried = {}
        _CrashOnceAfterResumeNode.resumed_started = asyncio.Event()
        container = await _container()
        run_id = await _parked_run(container, _CrashOnceAfterResumeNode.kind, workspace="ws-crash")
        (node_run,) = await container.run_store.list_node_runs(run_id)

        worker = asyncio.create_task(container.resume_parked_runs())
        try:
            await _CrashOnceAfterResumeNode.resumed_started.wait()
            attempts = await container.run_store.list_attempts(node_run.node_run_id)
            resumed = attempts[-1]
            assert resumed.status is AttemptStatus.RUNNING
            assert resumed.execution_lease is not None

            async def _dead(*_args: Any, **_kwargs: Any) -> Any:
                raise ConnectionError("resumed worker is gone")

            # Process death: the heartbeat stops without orderly cancellation
            # and the Attempt stays durably RUNNING until the sweep reclaims it.
            container.run_store.renew_lease = _dead  # type: ignore[method-assign]
            live = await container.run_store.get_attempt(resumed.attempt_id)
            assert live is not None and live.execution_lease is not None
            expires_at = live.execution_lease.expires_at
            assert expires_at is not None
            assert (
                await container.recover_abandoned_attempts(
                    now=expires_at + timedelta(microseconds=1)
                )
                == 1
            )
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

        reclaimed = await container.run_store.get_attempt(resumed.attempt_id)
        parked = await container.run_store.get_run(run_id)
        assert reclaimed is not None and reclaimed.status is AttemptStatus.CANCELLED
        assert parked is not None and parked.status is RunStatus.WAITING

        # The finding: nothing hand-drives a retry here. The same tick that
        # resumed the first pause sees past the recovery artefact.
        assert await container.resume_parked_runs() == 1

        completed = await container.run_store.get_run(run_id)
        assert completed is not None and completed.status is RunStatus.COMPLETED
        attempts = await container.run_store.list_attempts(node_run.node_run_id)
        assert [attempt.status for attempt in attempts] == [
            AttemptStatus.YIELDED,
            AttemptStatus.CANCELLED,
            AttemptStatus.COMPLETED,
        ]
        assert _CrashOnceAfterResumeNode.resumes == 2
        # The pause the YIELDED Attempt recorded is what the node gets back,
        # metadata included, not the reclaimed row's empty result.
        assert _CrashOnceAfterResumeNode.carried["paused_reason"] == PAUSE_WAITING_ON_JIRA_SUBTASKS
        assert _CrashOnceAfterResumeNode.carried["first_seen"] == "2026-09-01T00:00:00+00:00"


class TestAnAnswerGatedPauseIsLeftAlone:
    @pytest.mark.ac("SPEC-082926-a44e/AC-2")
    @pytest.mark.ac("SPEC-082926-a44e/AC-4")
    async def test_a_dispatched_delegation_is_not_dispatched_again(self) -> None:
        """The criterion the whole classification exists for. The pause's
        `resume_at` is already in the past, so a tick that read the timer alone
        would re-enter the node and send a second delegation."""
        _DispatchingPauseNode.dispatches = 0
        container = await _container()
        run_id = await _parked_run(container, _DispatchingPauseNode.kind, workspace="resume-ws-4")
        assert _DispatchingPauseNode.dispatches == 1

        assert await container.resume_parked_runs() == 0

        assert _DispatchingPauseNode.dispatches == 1
        run = await container.run_store.get_run(run_id)
        assert run is not None
        assert run.status in {RunStatus.WAITING, RunStatus.PAUSED}


class TestAnUnclassifiedPauseStaysParked:
    @pytest.mark.ac("SPEC-082926-a44e/AC-5")
    async def test_a_reason_the_table_does_not_know_is_left_parked_and_visible(self) -> None:
        """Not resumed, and not terminalized either: parked and visible is the
        honest record for a wait nobody has said how to end."""
        _UnclassifiedPauseNode.reaches = 0
        container = await _container()
        run_id = await _parked_run(container, _UnclassifiedPauseNode.kind, workspace="resume-ws-5")

        assert await container.resume_parked_runs() == 0

        assert _UnclassifiedPauseNode.reaches == 1
        run = await container.run_store.get_run(run_id)
        assert run is not None
        assert run.status in {RunStatus.WAITING, RunStatus.PAUSED}


class TestWhatTheTickRefusesToTouch:
    async def test_a_parked_run_from_another_source_is_not_ours(self) -> None:
        """The parked mirror of the QUEUED allowlist. A Run parked by another
        producer belongs to whoever admitted it."""
        _PollingPauseNode.reaches = 0
        container = await _container()
        run_id = await _parked_run(container, _PollingPauseNode.kind, workspace="resume-ws-6")
        run = await container.run_store.get_run(run_id)
        assert run is not None
        stored = container.run_store._runs[run_id]  # type: ignore[attr-defined]
        container.run_store._runs[run_id] = stored.model_copy(  # type: ignore[attr-defined]
            update={"provenance": {ADMISSION_SOURCE: "some.other.producer"}}
        )

        assert await container.resume_parked_runs() == 0

    async def test_a_pause_whose_time_has_not_come_is_left_parked(self) -> None:
        _PollingPauseNode.reaches = 0
        container = await _container()
        await _parked_run(container, _PollingPauseNode.kind, workspace="resume-ws-7")

        resumed = await container.resume_parked_runs(now=datetime.now(UTC) - timedelta(minutes=5))

        assert resumed == 0
        assert _PollingPauseNode.reaches == 1

    async def test_a_failed_park_is_not_a_pause_to_resume(self) -> None:
        """A FAILED Attempt parks its NodeRun WAITING too, and that park means a
        retry decision is owed -- somebody else's call, not this tick's."""
        from maistro.runs.consumption import resumable_pause
        from maistro.runs.model import Attempt, NodeRun

        node_run = NodeRun(run_id="r", node_id="n1", ordinal=1, status=RunStatus.WAITING)
        failed = Attempt(
            node_run_id=node_run.node_run_id,
            ordinal=1,
            status=AttemptStatus.FAILED,
            result={"paused_reason": PAUSE_WAITING_ON_JIRA_SUBTASKS, "resume_at": None},
            finished_at=datetime.now(UTC),
        )

        assert resumable_pause(node_run, [failed], now=datetime.now(UTC)) is None

    async def test_a_run_whose_every_attempt_was_reclaimed_stays_parked(self) -> None:
        """Looking past typed RECOVERED Attempts can run out of Attempts.

        Reading past a recovery artefact only works because a real pause was
        recorded before it. A NodeRun whose every physical try was reclaimed
        has no recorded pause at all, so there is nothing to re-enter and it
        must stay parked rather than be resumed on an invented one.
        """
        from maistro.runs.consumption import resumable_pause
        from maistro.runs.lifecycle import reclaim_attempt
        from maistro.runs.model import Attempt, ExecutionLease, NodeRun

        node_run = NodeRun(run_id="r", node_id="n1", ordinal=1, status=RunStatus.WAITING)
        reclaimed = []
        for ordinal in (1, 2):
            running = Attempt(
                node_run_id=node_run.node_run_id,
                ordinal=ordinal,
                status=AttemptStatus.RUNNING,
                started_at=datetime.now(UTC),
            )
            running = running.model_copy(
                update={
                    "execution_lease": ExecutionLease(
                        attempt_id=running.attempt_id,
                        node_run_id=running.node_run_id,
                        lease_epoch=1,
                        holder=f"worker-{ordinal}",
                        issued_at=datetime.now(UTC) - timedelta(seconds=2),
                        expires_at=datetime.now(UTC) - timedelta(seconds=1),
                    )
                }
            )
            reclaimed.append(reclaim_attempt(running, at=datetime.now(UTC)))

        assert resumable_pause(node_run, reclaimed, now=datetime.now(UTC)) is None
        assert resumable_pause(node_run, [], now=datetime.now(UTC)) is None


class TestThePollDeadlineCanNowBeReached:
    @pytest.mark.ac("SPEC-082926-a44e/AC-6")
    async def test_a_resumed_jira_wait_reports_its_own_timeout(self, monkeypatch) -> None:
        """`wait_first_seen:<node_id>` was read and never written -- by anything
        but tests. So the node took its first-reach branch on every real path
        and the deadline it recorded could not be reached: a poll that never
        expires, which a resume tick turns into an unbounded loop."""
        from maistro.graph.nodes.base import RESUMED_PAUSE_KEY
        from maistro.graph.nodes.jira_wait_for_subtasks import JiraWaitForSubtasksNode

        node = JiraWaitForSubtasksNode()
        long_ago = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
        ctx = NodeContext(
            run_id="r",
            dag_id="d",
            node_id="n1",
            workspace_id="w1",
            project_id="p1",
            node_run_id="nr1",
            attempt_id="a1",
            metadata={RESUMED_PAUSE_KEY: {"first_seen": long_ago}},
        )

        async def _statuses(*_args: Any, **_kwargs: Any) -> dict[str, str]:
            return {"PROJ-1": "In Progress"}

        import maistro.graph.nodes.jira_wait_for_subtasks as jira_module

        monkeypatch.setattr(jira_module, "_fetch_subtask_statuses", _statuses)
        result = await node.run(
            {
                "binding_id": "test-jira-subtasks-binding",
                "parent_key": "PROJ-100",
                "timeout_seconds": 60,
                "poll_interval_seconds": 60,
            },
            ctx,
        )

        assert result.status == "completed"
        assert result.output is not None
        assert result.output.timed_out is True


class TestTheTickUnderStress:
    async def test_two_ticks_resume_one_parked_run_once(self) -> None:
        """The claim is the parked->RUNNING transition, exactly as the QUEUED
        tick's claim is QUEUED->RUNNING. The transition table is the mutex, so
        the loser skips rather than resuming the same NodeRun twice."""
        _PollingPauseNode.reaches = 0
        container = await _container()
        run_id = await _parked_run(container, _PollingPauseNode.kind, workspace="resume-ws-8")

        first, second = await asyncio.gather(
            container.resume_parked_runs(),
            container.resume_parked_runs(),
        )

        assert first + second == 1
        assert _PollingPauseNode.reaches == 2
        (node_run,) = await container.run_store.list_node_runs(run_id)
        attempts = await container.run_store.list_attempts(node_run.node_run_id)
        assert len(attempts) == 2

    async def test_a_caught_resume_failure_is_failed_accounting_not_resumed(
        self, monkeypatch
    ) -> None:
        """#849: the tick counted a caught resume failure as a resumed Run, so
        a tick that re-entered three polls and blew up on all three reported
        three resumed. The breakdown is the honest answer now; the int return
        keeps its attempted meaning, documented as such."""
        _PollingPauseNode.reaches = 0
        container = await _container()
        await _parked_run(container, _PollingPauseNode.kind, workspace="accounting-ws")

        async def _boom(*_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("the resolver blew up before any Attempt existed")

        monkeypatch.setattr("maistro.runs.consumption.ScheduleAttemptExecutor.resume", _boom)

        accounting = await container.resume_parked_runs_accounting()

        assert accounting.attempted == 1
        assert accounting.succeeded == 0, "a caught failure is not a resumed Run"
        assert accounting.failed == 1
        assert accounting.skipped == 0
        # The compatibility return: attempted, as its docstring now states.
        assert await container.resume_parked_runs() == 1

    async def test_a_resume_that_fails_outright_leaves_the_run_parked(self, monkeypatch) -> None:
        """Not RUNNING over a parked NodeRun. Nothing about the pause has
        changed, so the honest record is the one the resume found, and the next
        tick may try again."""
        _PollingPauseNode.reaches = 0
        container = await _container()
        run_id = await _parked_run(container, _PollingPauseNode.kind, workspace="resume-ws-9")
        parked_before = await container.run_store.get_run(run_id)
        assert parked_before is not None

        async def _boom(*_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("the resolver blew up before any Attempt existed")

        monkeypatch.setattr("maistro.runs.consumption.ScheduleAttemptExecutor.resume", _boom)

        await container.resume_parked_runs()

        run = await container.run_store.get_run(run_id)
        assert run is not None
        assert run.status is parked_before.status
        (node_run,) = await container.run_store.list_node_runs(run_id)
        assert len(await container.run_store.list_attempts(node_run.node_run_id)) == 1

    async def test_a_run_with_more_than_one_node_run_is_not_resumed(self) -> None:
        """Two NodeRuns for a single-node Run means the node was restarted
        somewhere, which is the state this tick exists to avoid creating.
        Guessing which one to continue would compound it."""
        _PollingPauseNode.reaches = 0
        container = await _container()
        run_id = await _parked_run(container, _PollingPauseNode.kind, workspace="resume-ws-10")
        await container.run_store.create_node_run(run_id, node_id="n1")

        assert await container.resume_parked_runs() == 0
        assert _PollingPauseNode.reaches == 1


class TestWhatCountsAsAReadablePause:
    """`resumable_pause`'s refusals, each of which is a real durable state.

    Direct rather than through the tick: every one of these is a row the tick
    would have to be handed, and building five parked Runs to reach five guards
    would test the fixture rather than the rule.
    """

    def _attempt(self, node_run: Any, result: Any, *, status: AttemptStatus) -> Any:
        from maistro.runs.model import Attempt

        return Attempt(
            node_run_id=node_run.node_run_id,
            ordinal=1,
            status=status,
            result=result,
            finished_at=datetime.now(UTC),
        )

    def _parked_node_run(self, status: RunStatus = RunStatus.WAITING) -> Any:
        from maistro.runs.model import NodeRun

        return NodeRun(run_id="r", node_id="n1", ordinal=1, status=status)

    def test_a_running_node_run_is_not_parked(self) -> None:
        from maistro.runs.consumption import resumable_pause

        node_run = self._parked_node_run(RunStatus.RUNNING)

        assert resumable_pause(node_run, [], now=datetime.now(UTC)) is None

    def test_a_parked_node_run_with_no_attempts_has_no_pause_to_read(self) -> None:
        """A pause is a thing an Attempt recorded. Without one there is nothing
        saying what this NodeRun waits for, and inventing an answer is worse
        than leaving it visible."""
        from maistro.runs.consumption import resumable_pause

        assert resumable_pause(self._parked_node_run(), [], now=datetime.now(UTC)) is None

    def _elapsed_pause(self, node_run: Any) -> Any:
        return self._attempt(
            node_run,
            {
                "paused_reason": PAUSE_WAITING_ON_JIRA_SUBTASKS,
                "resume_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
                "metadata": {"first_seen": "then"},
            },
            status=AttemptStatus.YIELDED,
        )

    def test_a_pause_is_read_past_the_attempts_recovery_reclaimed(self) -> None:
        """Crash recovery's CANCELLED row is an artefact of the worker dying,
        not a decision about the work; the pause behind it still stands."""
        from maistro.runs.consumption import resumable_pause
        from maistro.runs.lifecycle import reclaim_attempt
        from maistro.runs.model import Attempt, ExecutionLease

        node_run = self._parked_node_run()
        paused = self._elapsed_pause(node_run)
        reclaimed = []
        for ordinal in (2, 3):
            running = Attempt(
                node_run_id=node_run.node_run_id,
                ordinal=ordinal,
                status=AttemptStatus.RUNNING,
                started_at=datetime.now(UTC),
            )
            running = running.model_copy(
                update={
                    "execution_lease": ExecutionLease(
                        attempt_id=running.attempt_id,
                        node_run_id=running.node_run_id,
                        lease_epoch=1,
                        holder=f"worker-{ordinal}",
                        issued_at=datetime.now(UTC) - timedelta(seconds=2),
                        expires_at=datetime.now(UTC) - timedelta(seconds=1),
                    )
                }
            )
            reclaimed.append(reclaim_attempt(running, at=datetime.now(UTC)))
        assert all(attempt.status is AttemptStatus.CANCELLED for attempt in reclaimed)

        pause = resumable_pause(node_run, [paused, *reclaimed], now=datetime.now(UTC))

        assert pause is not None
        assert pause.reason == PAUSE_WAITING_ON_JIRA_SUBTASKS
        assert pause.metadata == {"first_seen": "then"}

    def test_a_failed_retry_after_a_pause_still_owes_a_decision(self) -> None:
        from maistro.runs.consumption import resumable_pause

        node_run = self._parked_node_run()
        failed = self._attempt(node_run, None, status=AttemptStatus.FAILED).model_copy(
            update={"ordinal": 2, "error": "the resumed poll raised"}
        )

        assert (
            resumable_pause(
                node_run, [self._elapsed_pause(node_run), failed], now=datetime.now(UTC)
            )
            is None
        )

    def test_a_cancellation_that_was_not_a_reclaim_is_not_looked_past(self) -> None:
        """Same status as a reclaim, different meaning: a person or policy
        cancelled this try, and that is not a pause to resume through."""
        from maistro.runs.consumption import resumable_pause

        node_run = self._parked_node_run()
        cancelled = self._attempt(node_run, None, status=AttemptStatus.CANCELLED).model_copy(
            update={"ordinal": 2, "error": "cancelled by operator"}
        )

        assert (
            resumable_pause(
                node_run, [self._elapsed_pause(node_run), cancelled], now=datetime.now(UTC)
            )
            is None
        )

    def test_spoofed_reclaim_error_text_is_not_looked_past(self) -> None:
        """String-prefix reclaim evidence is not look-past authority (#232 P5a)."""
        from maistro.runs.consumption import resumable_pause
        from maistro.runs.lifecycle import reclaimed_attempt_error

        node_run = self._parked_node_run()
        spoofed = self._attempt(node_run, None, status=AttemptStatus.CANCELLED).model_copy(
            update={"ordinal": 2, "error": reclaimed_attempt_error("worker-spoof")}
        )
        assert spoofed.cancellation_cause is None

        assert (
            resumable_pause(
                node_run, [self._elapsed_pause(node_run), spoofed], now=datetime.now(UTC)
            )
            is None
        )

    def test_a_yielded_attempt_whose_result_is_not_a_record_is_not_read(self) -> None:
        """`result` is free-form on the model. A yielded Attempt carrying a bare
        value says nothing about what it waits for."""
        from maistro.runs.consumption import resumable_pause

        node_run = self._parked_node_run()
        attempt = self._attempt(node_run, "paused", status=AttemptStatus.YIELDED)

        assert resumable_pause(node_run, [attempt], now=datetime.now(UTC)) is None

    def test_a_pause_with_no_usable_resume_time_is_not_elapsed(self) -> None:
        """Absent, or a value that is not a timestamp. Either way there is no
        moment to compare against, and "no stated time" must not read as "any
        time will do"."""
        from maistro.runs.consumption import _pause_from_attempt

        node_run = self._parked_node_run()
        for raw in (None, 12345, "not-a-timestamp"):
            attempt = self._attempt(
                node_run,
                {"paused_reason": PAUSE_WAITING_ON_JIRA_SUBTASKS, "resume_at": raw},
                status=AttemptStatus.YIELDED,
            )
            pause = _pause_from_attempt(node_run, attempt)

            assert pause is not None
            assert pause.resume_at is None
            assert pause.elapsed(datetime.now(UTC)) is False

    def test_a_naive_resume_time_is_read_as_utc(self) -> None:
        """A store that dropped the offset must not make the comparison raise;
        UTC is what every writer here records."""
        from maistro.runs.consumption import _pause_from_attempt

        node_run = self._parked_node_run()
        attempt = self._attempt(
            node_run,
            {
                "paused_reason": PAUSE_WAITING_ON_JIRA_SUBTASKS,
                "resume_at": datetime(2020, 1, 1, 12, 0).isoformat(),
            },
            status=AttemptStatus.YIELDED,
        )

        pause = _pause_from_attempt(node_run, attempt)

        assert pause is not None
        assert pause.resume_at == datetime(2020, 1, 1, 12, 0, tzinfo=UTC)
        assert pause.elapsed(datetime.now(UTC)) is True


class TestTheClaimAndTheWayBack:
    """The tick's two failure paths, forced rather than raced.

    `asyncio.gather` on an in-memory store does not reliably interleave two
    ticks at the transition, so the concurrency test above can pass by the
    "second tick saw nothing parked" route without ever exercising the lost
    claim. Making the claim fail outright is the same fact, deterministically:
    the transition table refused, so this Run is not ours.
    """

    async def test_a_tick_that_loses_the_claim_resumes_nothing(self, monkeypatch) -> None:
        _PollingPauseNode.reaches = 0
        container = await _container()
        await _parked_run(container, _PollingPauseNode.kind, workspace="resume-ws-11")

        async def refuse(*_args: Any, **_kwargs: Any) -> None:
            raise RunIntegrityError("another tick already claimed this Run")

        monkeypatch.setattr(container.run_store, "transition_run", refuse)

        assert await container.resume_parked_runs() == 0
        assert _PollingPauseNode.reaches == 1

    async def test_a_running_node_run_with_no_live_attempt_is_re_parked(self, monkeypatch) -> None:
        """The state `prepare_execution` can leave behind (#666 review).

        It un-parks the NodeRun *before* the Attempt is created, so a failure in
        between leaves a RUNNING NodeRun with nothing running under it. That is
        invisible to both ticks -- this one looks for parked Runs, and
        abandoned-attempt recovery looks for Attempts, of which there are none.
        Left alone the Run is RUNNING forever, which is why "the NodeRun says
        RUNNING" is not on its own a reason to stand back.

        An earlier version of this test asserted the opposite and was wrong.
        """
        _PollingPauseNode.reaches = 0
        container = await _container()
        run_id = await _parked_run(container, _PollingPauseNode.kind, workspace="resume-ws-12")
        (node_run,) = await container.run_store.list_node_runs(run_id)

        async def start_then_fail(self: Any, run: Any, pause: Any) -> None:
            await container.run_store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
            raise RuntimeError("the store refused the Attempt after preparation")

        monkeypatch.setattr(
            "maistro.runs.consumption.ScheduleAttemptExecutor.resume", start_then_fail
        )

        await container.resume_parked_runs()

        run = await container.run_store.get_run(run_id)
        settled = await container.run_store.get_node_run(node_run.node_run_id)
        assert run is not None and run.status is RunStatus.WAITING
        assert settled is not None and settled.status is RunStatus.WAITING

    async def test_a_live_attempt_is_left_to_the_recovery_tick(self, monkeypatch) -> None:
        """The other half. Something is genuinely executing, or died holding a
        lease; either way abandoned-attempt recovery owns it, and re-parking the
        Run over a live Attempt would say the work stopped when it had not."""
        _PollingPauseNode.reaches = 0
        container = await _container()
        run_id = await _parked_run(container, _PollingPauseNode.kind, workspace="resume-ws-12b")
        (node_run,) = await container.run_store.list_node_runs(run_id)

        async def start_an_attempt_then_fail(self: Any, run: Any, pause: Any) -> None:
            await container.run_store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
            attempt = await container.run_store.create_attempt(
                node_run.node_run_id, executor_id="probe"
            )
            lease = attempt.execution_lease
            await container.run_store.transition_attempt(
                attempt.attempt_id,
                AttemptStatus.RUNNING,
                fencing_token=lease.fencing_token if lease else None,
            )
            raise RuntimeError("the executor died with its Attempt still open")

        monkeypatch.setattr(
            "maistro.runs.consumption.ScheduleAttemptExecutor.resume",
            start_an_attempt_then_fail,
        )

        await container.resume_parked_runs()

        run = await container.run_store.get_run(run_id)
        assert run is not None and run.status is RunStatus.RUNNING

    async def test_a_failing_re_park_is_logged_rather_than_raised(
        self, monkeypatch, caplog
    ) -> None:
        """The tick is a loop over many Runs. A store that refuses the way back
        for one of them must not take the other ninety-nine with it."""
        import logging

        _PollingPauseNode.reaches = 0
        container = await _container()
        await _parked_run(container, _PollingPauseNode.kind, workspace="resume-ws-13")

        async def boom_resume(*_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("resume failed")

        async def boom_read(*_args: Any, **_kwargs: Any) -> None:
            raise RunIntegrityError("the store is unreachable")

        monkeypatch.setattr("maistro.runs.consumption.ScheduleAttemptExecutor.resume", boom_resume)
        monkeypatch.setattr(container.run_store, "get_node_run", boom_read)

        with caplog.at_level(logging.WARNING, logger="maistro.container"):
            assert await container.resume_parked_runs() == 1

        assert "could not be re-parked" in caplog.text


class TestTheTickIsNotStarvedByWhatItCannotResume:
    """The backlog is the steady state, not an edge case (#666 review).

    Every Run parked by a *failed* Attempt sits WAITING until somebody decides
    to retry it, and `list_by_status` is oldest-first. So asking for `limit`
    rows and filtering afterwards meant a standing backlog of ineligible rows
    made every tick inspect the same ones and never reach a resumable Run —
    permanently, not until it cleared.
    """

    async def _failed_parked_run(self, container: Container, index: int) -> str:
        """A Run parked WAITING by a failure, which is never resumable."""
        run_id = await _parked_run(container, _FailingNode.kind, workspace=f"starve-ws-{index}")
        return run_id

    async def test_a_backlog_of_failures_does_not_hide_a_resumable_poll(self) -> None:
        _FailingNode.reaches = 0
        _PollingPauseNode.reaches = 0
        container = await _container()
        for index in range(4):
            await self._failed_parked_run(container, index)
        await _parked_run(container, _PollingPauseNode.kind, workspace="starve-ws-live")

        # A work limit smaller than the backlog. Before the fix the scan was
        # bounded by this same number, so the poll behind four failures was
        # invisible however many times the tick ran.
        assert await container.resume_parked_runs(limit=1) == 1
        assert _PollingPauseNode.reaches == 2

    async def test_the_work_limit_still_bounds_what_one_tick_resumes(self) -> None:
        """The scan is wide; the work is not. A tick that resumed everything it
        could see would be unbounded, which is the discipline ADR-019 sets."""
        _PollingPauseNode.reaches = 0
        container = await _container()
        for index in range(3):
            await _parked_run(container, _PollingPauseNode.kind, workspace=f"bound-ws-{index}")

        assert await container.resume_parked_runs(limit=2) == 2
        assert _PollingPauseNode.reaches == 5  # 3 first reaches + 2 resumes


class TestTheScanRotatesRatherThanAlwaysStartingOver:
    """Raising the scan bound moved the starvation cliff; it did not remove it.

    Past `RESUME_SCAN_LIMIT` permanently-ineligible rows the tick is back to
    inspecting the same prefix every time, and the warning that says so is a
    description rather than a fix (#666 review, second round). The scan now
    resumes where the last one stopped and wraps at the end, so every parked
    Run is reached within one lap however long the prefix grows.
    """

    async def test_a_resumable_run_behind_a_full_scan_page_is_reached_on_a_later_tick(
        self, monkeypatch
    ) -> None:
        """The case a bigger constant cannot answer. The scan page is shrunk to
        two rather than the backlog grown past a thousand, because what is under
        test is the rotation, and a test that needed 1001 rows to see it would
        be measuring the constant instead."""
        import maistro.container as container_module

        monkeypatch.setattr(container_module, "RESUME_SCAN_LIMIT", 2)
        _FailingNode.reaches = 0
        _PollingPauseNode.reaches = 0
        container = await _container()
        for index in range(4):
            await _parked_run(container, _FailingNode.kind, workspace=f"rotate-ws-{index}")
        await _parked_run(container, _PollingPauseNode.kind, workspace="rotate-ws-live")

        # Tick 1 sees rows 0-1, tick 2 rows 2-3: four ineligible failures, and
        # a fixed oldest-first page of two would have stopped at the first pair
        # forever.
        assert await container.resume_parked_runs(limit=1) == 0
        assert await container.resume_parked_runs(limit=1) == 0
        assert await container.resume_parked_runs(limit=1) == 1
        assert _PollingPauseNode.reaches == 2

    async def test_the_cursor_wraps_so_the_oldest_rows_are_seen_again(self, monkeypatch) -> None:
        """A cursor that only advanced would starve the front of the list
        instead of the back — the same defect facing the other way."""
        import maistro.container as container_module

        monkeypatch.setattr(container_module, "RESUME_SCAN_LIMIT", 2)
        _PollingPauseNode.reaches = 0
        container = await _container()
        await _parked_run(container, _PollingPauseNode.kind, workspace="wrap-ws-0")
        for index in range(3):
            await _parked_run(container, _FailingNode.kind, workspace=f"wrap-ws-f{index}")

        # Lap the cursor past the end and back round to the resumable row.
        resumed = [await container.resume_parked_runs(limit=1) for _ in range(4)]

        assert sum(resumed) >= 1, "the oldest row was never revisited"


class TestAnAttemptThatNeverStartedIsNotSomethingRunning:
    @pytest.mark.ac("SPEC-082926-a44e/AC-3")
    async def test_a_created_attempt_does_not_hold_the_run_claimed(self) -> None:
        """`prepare_execution` persists the Attempt and then transitions it; an
        exception in between leaves it `CREATED`. Treating merely-non-terminal
        as live read that as somebody else's work — and nobody's it was:
        `ScheduleAttemptExecutor` sets no lease TTL, so nothing expires it and
        no recovery tick reclaims it. The Run stayed RUNNING for ever (#666
        review, second round).
        """
        container = await _container()
        run_id = await _parked_run(container, _PollingPauseNode.kind, workspace="created-ws")
        run = await container.run_store.get_run(run_id)
        assert run is not None
        parked_as = run.status
        (node_run,) = await container.run_store.list_node_runs(run_id)

        await container.run_store.transition_run(run_id, RunStatus.RUNNING)
        await container.run_store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
        await container.run_store.create_attempt(node_run.node_run_id)

        await container._repark_after_failed_resume(run_id, node_run.node_run_id, parked_as)

        settled = await container.run_store.get_run(run_id)
        assert settled is not None
        assert settled.status is parked_as, "a CREATED Attempt held the Run claimed"

    async def test_a_running_attempt_is_still_left_to_the_recovery_tick(self) -> None:
        """The other direction, and the reason this is not simply 'always
        re-park': an Attempt that is genuinely RUNNING, or died holding a lease,
        belongs to abandoned-attempt recovery."""
        container = await _container()
        run_id = await _parked_run(container, _PollingPauseNode.kind, workspace="running-ws")
        run = await container.run_store.get_run(run_id)
        assert run is not None
        parked_as = run.status
        (node_run,) = await container.run_store.list_node_runs(run_id)

        await container.run_store.transition_run(run_id, RunStatus.RUNNING)
        await container.run_store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
        attempt = await container.run_store.create_attempt(node_run.node_run_id)
        await container.run_store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)

        await container._repark_after_failed_resume(run_id, node_run.node_run_id, parked_as)

        settled = await container.run_store.get_run(run_id)
        assert settled is not None
        assert settled.status is RunStatus.RUNNING


class TestThePauseIsRereadAfterTheClaim:
    async def test_a_pause_that_moved_between_the_read_and_the_claim_is_not_used(
        self, monkeypatch
    ) -> None:
        """Two replicas read the same elapsed pause. The first resumes, yields
        again with a later `resume_at`, and parks it back; the second's claim
        then succeeds because the Run is parked once more. Resuming on the pause
        it read *beforehand* polls immediately instead of honouring the delay
        just recorded — every replica collapsing the interval into a burst,
        which is the one thing a poll deadline exists to prevent (#666 review,
        second round).
        """
        container = await _container()
        run_id = await _parked_run(container, _PollingPauseNode.kind, workspace="stale-ws")
        _PollingPauseNode.reaches = 0

        real = Container._resumable_pause_for
        calls: list[int] = []

        async def _moves_after_the_first_read(self, run, moment):
            calls.append(1)
            # The second call is the one made after the claim: answer None, as
            # a pause whose deadline has moved into the future would.
            if len(calls) >= 2:
                return None
            return await real(self, run, moment)

        monkeypatch.setattr(Container, "_resumable_pause_for", _moves_after_the_first_read)

        assert await container.resume_parked_runs() == 0
        assert _PollingPauseNode.reaches == 0, "resumed on a pause that had moved"

        settled = await container.run_store.get_run(run_id)
        assert settled is not None
        assert settled.status is not RunStatus.RUNNING, "left claimed with nothing running"

    async def test_the_pause_handed_to_the_executor_is_the_one_read_after_the_claim(
        self, monkeypatch
    ) -> None:
        """The half the None case cannot see, and the reason it is not enough.

        Answering None after the claim exercises the guard but not the choice:
        with the re-read discarded and the earlier pause passed on, that test
        still passes, because it never reaches the line that picks one. This
        one asserts by identity which object the executor was handed.
        """
        from maistro.runs.consumption import ScheduleAttemptExecutor

        container = await _container()
        await _parked_run(container, _PollingPauseNode.kind, workspace="fresh-ws")

        real = Container._resumable_pause_for
        seen: list[Any] = []

        async def _reads(self, run, moment):
            pause = await real(self, run, moment)
            seen.append(pause)
            return pause

        handed: list[Any] = []

        async def _capture(self, run, pause):
            handed.append(pause)

        monkeypatch.setattr(Container, "_resumable_pause_for", _reads)
        monkeypatch.setattr(ScheduleAttemptExecutor, "resume", _capture)

        assert await container.resume_parked_runs() == 1

        assert len(seen) == 2, "the pause was not re-read after the claim"
        assert handed and handed[0] is seen[1], "the executor got the pre-claim pause"


class TestAMultiNodeRunIsNotThisTicksToResume:
    @pytest.mark.ac("SPEC-082926-a44e/AC-5")
    async def test_a_multi_node_parked_run_is_left_alone(self) -> None:
        """`unresolvable_reason` answers `None` for a multi-node graph on
        purpose — it is owed to the durable Graph traversal, not unrunnable. So
        a multi-node Run parked at its first pause has exactly one NodeRun and
        passed every other check; the tick claimed it, `_single_node` raised,
        and the warning repeated forever without the graph advancing.
        """
        from maistro.runs.consumption import resumable_by_consumer

        container = await _container()
        if await container.workspace_store.get("multi-ws") is None:
            await container.workspace_store.create(
                creator_user_id="test", name="multi-ws", workspace_id="multi-ws"
            )
        await grant_workspace_membership(container.workspace_store, "multi-ws")
        root = await container.project_scope_store.create_root("multi-ws")
        graph = Graph(
            workspace_id="multi-ws",
            project_id=root.project_id,
            name="two nodes",
            nodes=[
                Node(node_id="n1", node_type=_PollingPauseNode.kind),
                Node(node_id="n2", node_type=_PollingPauseNode.kind),
            ],
        )
        run = await container.run_store.create_run(
            graph,
            provenance={ADMISSION_SOURCE: SCHEDULE_SOURCE},
            initial_status=RunStatus.QUEUED,
            actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        )
        await container.run_store.transition_run(run.run_id, RunStatus.RUNNING)
        await container.run_store.transition_run(run.run_id, RunStatus.WAITING)
        parked = await container.run_store.get_run(run.run_id)
        assert parked is not None

        assert resumable_by_consumer(parked) is False
        assert await container.resume_parked_runs() == 0
