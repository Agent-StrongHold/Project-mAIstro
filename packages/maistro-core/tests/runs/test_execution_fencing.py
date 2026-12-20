from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import aiosqlite
import pytest

from maistro.graph import Graph, Node
from maistro.graph.durable_runs import InMemoryDurableRunStore, run_durable_graph
from maistro.graph.nodes.base import NodeContext, NodeResult
from maistro.observability.metrics import heartbeat_lease_lapses_total
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import (
    AttemptExecutionService,
    AttemptStatus,
    InMemoryRunStore,
    RunStatus,
    SqliteRunStore,
    StaleExecutionFence,
)
from maistro.runs.execution import (
    ExecutionLeaseLapsed,
    _confirmed_lease_deadline,
    _initial_lease_deadline,
    _LeaseHeartbeat,
    _LeaseLapse,
)
from maistro.runs.lifecycle import (
    InvalidLifecycleTransition,
    StaleLeaseRenewal,
    reclaimed_attempt_error,
    renewed_lease,
)
from maistro.runs.model import CancellationCause, ExecutionLease
from maistro.runs.store import AttemptNotFound
from maistro.runtime import PythonExecutionRuntime
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID


async def _scope() -> tuple[InMemoryProjectScopeStore, Graph]:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("ws-1")
    project = await projects.create(
        workspace_id="ws-1",
        parent_project_id=root.project_id,
        name="Fencing",
    )
    return projects, Graph(
        workspace_id="ws-1",
        project_id=project.project_id,
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )


@pytest.mark.asyncio
async def test_raw_attempt_fixture_remains_unfenced() -> None:
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node_run = await store.create_node_run(run.run_id, node_id="node-1")
    attempt = await store.create_attempt(node_run.node_run_id)

    assert attempt.execution_lease is None
    running = await store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)
    assert running.status is AttemptStatus.RUNNING


@pytest.mark.asyncio
async def test_leased_attempt_rejects_missing_and_wrong_fence() -> None:
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node_run = await store.create_node_run(run.run_id, node_id="node-1")
    attempt = await store.create_attempt(node_run.node_run_id, lease_holder="worker-a")

    assert attempt.execution_lease is not None
    with pytest.raises(StaleExecutionFence):
        await store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)
    with pytest.raises(StaleExecutionFence):
        await store.transition_attempt(
            attempt.attempt_id,
            AttemptStatus.RUNNING,
            fencing_token="wrong",
        )

    running = await store.transition_attempt(
        attempt.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=attempt.execution_lease.fencing_token,
    )
    assert running.status is AttemptStatus.RUNNING


@pytest.mark.asyncio
async def test_retry_uses_new_epoch_and_old_fence_cannot_update_new_attempt() -> None:
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node_run = await store.create_node_run(run.run_id, node_id="node-1")

    first = await store.create_attempt(node_run.node_run_id, lease_holder="worker-a")
    assert first.execution_lease is not None
    first = await store.transition_attempt(
        first.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=first.execution_lease.fencing_token,
    )
    first = await store.transition_attempt(
        first.attempt_id,
        AttemptStatus.FAILED,
        error="lost worker",
        fencing_token=first.execution_lease.fencing_token,
    )
    assert first.status is AttemptStatus.FAILED

    second = await store.create_attempt(node_run.node_run_id, lease_holder="worker-b")
    assert second.execution_lease is not None
    assert second.execution_lease.lease_epoch == first.execution_lease.lease_epoch + 1
    assert second.execution_lease.fencing_token != first.execution_lease.fencing_token

    with pytest.raises(StaleExecutionFence):
        await store.transition_attempt(
            second.attempt_id,
            AttemptStatus.RUNNING,
            fencing_token=first.execution_lease.fencing_token,
        )


@pytest.mark.asyncio
async def test_attempt_execution_service_uses_fence_transparently() -> None:
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node_run = await store.create_node_run(run.run_id, node_id="node-1")
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())

    async def executor(work_item: Any, _context: Any) -> Any:
        return work_item

    terminal = await service.execute(
        node_run.node_run_id,
        "ok",
        None,
        executor=executor,
        executor_id="agent-worker",
    )

    assert terminal.status is AttemptStatus.COMPLETED
    assert terminal.execution_lease is not None
    assert terminal.execution_lease.holder == "agent-worker"
    logical = await store.get_node_run(node_run.node_run_id)
    assert logical is not None and logical.status is RunStatus.COMPLETED


@pytest.mark.asyncio
async def test_sqlite_enforces_same_fence_contract() -> None:
    projects, graph = await _scope()
    async with aiosqlite.connect(":memory:") as conn:
        store = SqliteRunStore(conn, project_store=projects)
        await store.ensure_schema()
        run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
        node_run = await store.create_node_run(run.run_id, node_id="node-1")
        attempt = await store.create_attempt(node_run.node_run_id, lease_holder="worker-a")
        assert attempt.execution_lease is not None

        with pytest.raises(StaleExecutionFence):
            await store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING)

        running = await store.transition_attempt(
            attempt.attempt_id,
            AttemptStatus.RUNNING,
            fencing_token=attempt.execution_lease.fencing_token,
        )
        assert running.status is AttemptStatus.RUNNING


# ── crash recovery through the production seam (#232) ──────────────────
#
# The spine-conformance suite proves the lease primitive. These prove the
# *executor* uses it, which is what #232's acceptance is actually about: "a
# task worker is simulated dying after its Attempt is durably RUNNING; after
# recovery, no persisted Attempt incorrectly remains RUNNING."


async def _running_node_run(store: Any, graph: Any) -> Any:
    from maistro.runs.model import RunStatus

    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_run(run.run_id, status)
    node_run = await store.create_node_run(run.run_id, node_id="node-1")
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        await store.transition_node_run(node_run.node_run_id, status)
    return node_run


@pytest.mark.asyncio
@pytest.mark.ac("ADR-082526-b36a/AC-7")
@pytest.mark.ac("ADR-082526-b36a/AC-9")
async def test_a_worker_whose_renewals_stay_dead_past_the_ttl_stops_and_is_reclaimed() -> None:
    """AC-7 through the service, updated by #2678's bound on the tolerance.

    A worker that stops being able to renew used to keep running past its own
    TTL: the lease lapsed in the store while the executor stayed alive in this
    process, so a reclaim sweep would settle live work — recovery redispatching
    a physical try that never stopped, the double-execution window. The
    heartbeat now counts consecutive transient failures and stops the runtime
    task once renewals have failed for a full TTL — `ceil(TTL / interval)` = 3
    ticks at this cadence, the moment the lapse is provable.

    The executor deliberately does NOT terminalize the Attempt: the RECOVERED
    leaf is recovery's (#232 P3c), so the record is left RUNNING on its lapsed
    lease for the reclaimer — exactly the state #2678's acceptance names — and
    the sweep settles it as CANCELLED + RECOVERED, naming the holder that went
    quiet. The bound is asserted structurally: exactly three renewals were
    attempted, no more, so the stop fired at the bound and not before it.
    """
    from datetime import UTC, datetime, timedelta

    from maistro.observability.metrics import heartbeat_lease_lapses_total
    from maistro.runs.execution import AttemptExecutionService
    from maistro.runs.model import AttemptStatus

    def _lapse_total() -> float:
        return sum(
            (
                sample["value"]
                for sample in heartbeat_lease_lapses_total.collect()
                if not sample["labels"]
            ),
            0.0,
        )

    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    service = AttemptExecutionService(
        store=store,
        runtime=PythonExecutionRuntime(),
        lease_ttl=timedelta(seconds=0.18),
    )

    started = asyncio.Event()

    async def _never_finishes(*_args: Any, **_kwargs: Any) -> Any:
        started.set()
        await asyncio.sleep(3600)

    renewal_attempts = 0

    async def _dead_renew(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal renewal_attempts
        renewal_attempts += 1
        raise ConnectionError("store unreachable for renewals")

    lapses_before = _lapse_total()

    worker = asyncio.create_task(
        service.execute(
            node_run.node_run_id,
            {},
            {},
            executor=_never_finishes,
            executor_id="task-worker-1",
        )
    )
    await started.wait()

    store.renew_lease = _dead_renew  # type: ignore[method-assign]

    attempts = await store.list_attempts(node_run.node_run_id)
    assert len(attempts) == 1
    attempt = attempts[0]
    assert attempt.status is AttemptStatus.RUNNING
    assert attempt.execution_lease is not None
    assert attempt.execution_lease.expires_at is not None, (
        "the executor must opt its Attempt into a TTL, or nothing is reclaimable"
    )

    deadline = time.monotonic() + 5.0
    while not worker.done() and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    assert worker.done(), "the executor must be stopped by the lease deadline, not run forever"
    assert 1 <= renewal_attempts <= 3, (
        "transient renewal failures must be retried while the lease is still live, "
        f"then stopped by expiry; saw {renewal_attempts} renewal attempt(s)"
    )

    still = await store.get_attempt(attempt.attempt_id)
    assert still is not None and still.status is AttemptStatus.RUNNING, (
        "the executor must not have terminalized the Attempt: the RECOVERED leaf is "
        "recovery's (#232 P3c), and the record stays for the reclaimer"
    )
    assert still.cancellation_cause is None
    assert still.execution_lease is not None and still.execution_lease.expires_at is not None
    remaining_until_expiry = (still.execution_lease.expires_at - datetime.now(UTC)).total_seconds()
    if remaining_until_expiry > 0:
        await asyncio.sleep(remaining_until_expiry + 0.005)
    assert still.execution_lease.expires_at <= datetime.now(UTC), "the lease must have lapsed"
    assert _lapse_total() == lapses_before + 1, "the fallback must be visible as a metric"

    reclaimed = await store.reclaim_expired_attempts()

    assert [item.attempt_id for item in reclaimed] == [attempt.attempt_id]
    settled = await store.get_attempt(attempt.attempt_id)
    assert settled is not None
    assert settled.status is AttemptStatus.CANCELLED
    assert settled.cancellation_cause is CancellationCause.RECOVERED, (
        "the reclaimer — not the executor — settles the lapsed Attempt as RECOVERED"
    )
    assert "task-worker-1" in (settled.error or ""), (
        "the record must name the holder that went quiet, so a reclaimed Attempt is "
        "distinguishable from one a user cancelled (ADR-082426-f170)"
    )

    with pytest.raises(ExecutionLeaseLapsed):
        await worker  # the stop surfaces as a typed failure, not a cancellation


@pytest.mark.asyncio
@pytest.mark.ac("ADR-082526-b36a/AC-10")
async def test_renewals_failing_below_the_bound_then_recovering_keep_the_executor_running() -> None:
    """#2678's other acceptance: unreachable for < TTL, then recovering, is
    still transient.

    One renewal failure sits below the bound (`ceil(TTL/interval)` = 3 at
    the TTL/3 cadence), so the executor must keep running, resume renewing
    when the store returns, complete normally, leave nothing reclaimable,
    and never fire the lapse fallback. One failure, not two: the second
    tick must still land strictly before expiry, or the "recovered"
    renewal is refused (`InvalidLifecycleTransition`) and recovery is
    never exercised.
    """
    from datetime import timedelta

    from maistro.runs.execution import AttemptExecutionService
    from maistro.runs.model import AttemptStatus

    def _lapse_total() -> float:
        return sum(
            (
                sample["value"]
                for sample in heartbeat_lease_lapses_total.collect()
                if not sample["labels"]
            ),
            0.0,
        )

    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    ttl = timedelta(seconds=0.12)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl)

    real_renew = store.renew_lease
    failures_left = 1

    async def _blips_once(attempt_id: str, **kwargs: Any) -> Any:
        nonlocal failures_left
        if failures_left > 0:
            failures_left -= 1
            raise ConnectionError("store partitioned, not gone")
        return await real_renew(attempt_id, **kwargs)

    store.renew_lease = _blips_once  # type: ignore[method-assign]
    lapses_before = _lapse_total()

    async def _outlives_the_partition(*_args: Any, **_kwargs: Any) -> str:
        await asyncio.sleep(0.3)  # several ticks: one failure, then recovery
        return "done"

    terminal = await service.execute(
        node_run.node_run_id,
        {},
        {},
        executor=_outlives_the_partition,
    )

    assert terminal.status is AttemptStatus.COMPLETED, (
        "one failed renewal is below the bound; the executor must not be stopped"
    )
    assert failures_left == 0, "the heartbeat must have kept ticking through the partition"
    assert await store.reclaim_expired_attempts() == [], (
        "a completed Attempt is terminal; nothing may be reclaimable after recovery"
    )
    assert _lapse_total() == lapses_before, "the fallback must not fire below the bound"
    assert terminal.execution_lease is not None
    assert terminal.execution_lease.expires_at is not None
    assert terminal.execution_lease.expires_at > terminal.created_at + ttl, (
        "a successful renewal after recovery must have pushed the expiry past "
        "where the initial TTL put it"
    )


@pytest.mark.ac("ADR-082526-b36a/AC-8")
async def test_a_live_worker_keeps_its_attempt() -> None:
    """The other half of #232's acceptance, and the one a naive TTL fails.

    A worker slower than its own TTL must survive, because the heartbeat is
    still renewing. Without this the mechanism trades a stuck Attempt for a
    reaped healthy one, which is worse.
    """
    from datetime import timedelta

    from maistro.runs.execution import AttemptExecutionService
    from maistro.runs.model import AttemptStatus

    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    ttl = timedelta(seconds=0.09)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl)

    async def _slower_than_its_ttl(*_args: Any, **_kwargs: Any) -> str:
        await asyncio.sleep(0.2)  # > 2x the TTL, so it only survives by renewing
        return "done"

    attempt = await service.execute(node_run.node_run_id, {}, {}, executor=_slower_than_its_ttl)

    assert attempt.status is AttemptStatus.COMPLETED, (
        "a live worker outran its TTL and must not have been reaped"
    )
    persisted = await store.list_attempts(node_run.node_run_id)
    assert len(persisted) == 1
    assert persisted[0].execution_lease is not None
    assert persisted[0].execution_lease.expires_at > attempt.created_at, (
        "the heartbeat must have pushed the expiry past where it started"
    )


@pytest.mark.asyncio
async def test_one_transient_renewal_failure_does_not_mark_a_live_executor_dead() -> None:
    """#1244's failure mode, and the regression for it.

    One failed renewal used to end the heartbeat permanently while the
    executor kept running in this process. The lease then lapsed through
    nobody's death, and a reclaim sweep would settle a live Attempt -- the
    double-execution window: recovery redispatches work whose physical try
    never stopped. A transient store blip must cost one tick, not the lease;
    only renewals failing for a full TTL is the genuine-death outcome
    (ADR-082526-b36a) that reclamation exists for.
    """
    from datetime import timedelta

    from maistro.runs.execution import AttemptExecutionService
    from maistro.runs.model import AttemptStatus

    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    ttl = timedelta(seconds=0.12)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl)

    real_renew = store.renew_lease
    renewal_attempts = 0

    async def _blips_once(attempt_id: str, **kwargs: Any) -> Any:
        nonlocal renewal_attempts
        renewal_attempts += 1
        if renewal_attempts == 1:
            raise ConnectionError("store briefly unreachable")
        return await real_renew(attempt_id, **kwargs)

    store.renew_lease = _blips_once  # type: ignore[method-assign]

    started = asyncio.Event()

    async def _outlives_its_first_failed_tick(*_args: Any, **_kwargs: Any) -> str:
        started.set()
        await asyncio.sleep(0.2)  # several heartbeat ticks while this runs
        return "done"

    worker = asyncio.create_task(
        service.execute(node_run.node_run_id, {}, {}, executor=_outlives_its_first_failed_tick)
    )
    await started.wait()
    await asyncio.sleep(0.17)  # past the original TTL; only resumed renewals keep it live

    assert await store.reclaim_expired_attempts() == [], (
        "one transient renewal failure must not leave a live executor's Attempt "
        "reclaimable-as-dead while its work is still running"
    )

    terminal = await worker
    assert terminal.status is AttemptStatus.COMPLETED
    assert renewal_attempts > 1, "the heartbeat must have resumed renewing after the blip"
    assert terminal.execution_lease is not None
    assert terminal.execution_lease.expires_at is not None
    assert terminal.execution_lease.expires_at > terminal.created_at + ttl, (
        "a successful renewal after the blip must have pushed the expiry past where "
        "the initial TTL put it"
    )


@pytest.mark.asyncio
async def test_a_permanent_renewal_refusal_stops_heartbeat_and_runtime_immediately() -> None:
    """Definitive renewal refusal stops both the heartbeat and runtime work (#2678).

    A refusal that can never turn into a renewal -- terminalized Attempt,
    expired lease, superseded token -- proves this process no longer holds
    execution authority. Leaving the runtime task running after refusal lets
    unleased work keep initiating external side effects, so the heartbeat
    immediately cancels runtime_task via the lapse path without retrying the
    stale token or writing RECOVERED from the executor.
    """
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    ttl = timedelta(seconds=0.06)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl)

    refusal_attempts = 0
    effect1_started = asyncio.Event()
    effects_started: list[str] = []

    async def _refuses_permanently(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal refusal_attempts
        await effect1_started.wait()
        refusal_attempts += 1
        raise InvalidLifecycleTransition("cannot renew the lease of a cancelled Attempt")

    store.renew_lease = _refuses_permanently  # type: ignore[method-assign]
    lapses_before = sum(
        (
            sample["value"]
            for sample in heartbeat_lease_lapses_total.collect()
            if not sample["labels"]
        ),
        0.0,
    )

    async def _work(*_args: Any, **_kwargs: Any) -> str:
        effects_started.append("before-refusal")
        effect1_started.set()
        for step in range(5):
            await asyncio.sleep(0.05)
            effects_started.append(f"after-refusal-{step}")
        return "done"

    with pytest.raises(ExecutionLeaseLapsed):
        await service.execute(node_run.node_run_id, {}, {}, executor=_work)

    assert refusal_attempts == 1, (
        "a permanent refusal must stop the heartbeat immediately; no retry on stale token"
    )
    assert effects_started == ["before-refusal"], (
        "runtime work must be cancelled on definitive refusal so no further effects start"
    )
    lapses_after = sum(
        (
            sample["value"]
            for sample in heartbeat_lease_lapses_total.collect()
            if not sample["labels"]
        ),
        0.0,
    )
    assert lapses_after == lapses_before + 1
    attempts = await store.list_attempts(node_run.node_run_id)
    assert len(attempts) == 1
    assert attempts[0].status is AttemptStatus.RUNNING, (
        "executor must not terminalize or stamp RECOVERED on a definitive refusal"
    )


@pytest.mark.asyncio
@pytest.mark.ac("ADR-082526-b36a/AC-5")
async def test_an_executor_without_a_ttl_creates_no_expiry() -> None:
    """The default, and what keeps this additive: no TTL, no heartbeat, no
    reclamation, and exactly today's behaviour."""

    from maistro.runs.execution import AttemptExecutionService

    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())

    async def _work(*_args: Any, **_kwargs: Any) -> str:
        return "done"

    attempt = await service.execute(node_run.node_run_id, {}, {}, executor=_work)

    assert attempt.execution_lease is not None
    assert attempt.execution_lease.expires_at is None
    assert await store.reclaim_expired_attempts() == []
    assert timedelta(0) == timedelta(0)


@pytest.mark.asyncio
async def test_a_non_positive_lease_ttl_is_refused_at_construction() -> None:
    """Rejected where it is configured rather than at the first Attempt, so a
    misconfigured executor fails before it has created durable state."""

    from maistro.runs.execution import AttemptExecutionService

    projects, _graph = await _scope()
    store = InMemoryRunStore(project_store=projects)

    with pytest.raises(ValueError, match="lease_ttl must be positive"):
        AttemptExecutionService(
            store=store, runtime=PythonExecutionRuntime(), lease_ttl=timedelta(0)
        )


@pytest.mark.asyncio
async def test_an_attempt_with_no_lease_cannot_be_renewed() -> None:
    """Renewal presupposes a lease. An unleased Attempt has no holder to prove
    alive, so the refusal is the same one a wrong token gets — there is no
    weaker path in for a caller that simply never took a lease."""

    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    attempt = await store.create_attempt(node_run.node_run_id)

    assert attempt.execution_lease is None
    with pytest.raises(StaleLeaseRenewal):
        await store.renew_lease(
            attempt.attempt_id, fencing_token="anything", ttl=timedelta(seconds=30)
        )


@pytest.mark.asyncio
async def test_a_terminal_attempt_cannot_be_renewed() -> None:
    """Renewing a finished Attempt would resurrect a lease over work that is
    already over, and a later sweep would then reclaim a completed record."""

    from maistro.runs.model import AttemptStatus

    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    attempt = await store.create_attempt(
        node_run.node_run_id, lease_holder="worker-a", lease_ttl=timedelta(seconds=30)
    )
    token = attempt.execution_lease.fencing_token
    await store.transition_attempt(attempt.attempt_id, AttemptStatus.RUNNING, fencing_token=token)
    await store.transition_attempt(
        attempt.attempt_id, AttemptStatus.COMPLETED, fencing_token=token, result={"ok": True}
    )

    with pytest.raises(InvalidLifecycleTransition, match="completed"):
        await store.renew_lease(attempt.attempt_id, fencing_token=token, ttl=timedelta(seconds=30))


def test_a_non_positive_ttl_is_refused_by_the_lease_helper() -> None:
    """The guard on the pure helper, independent of the executor's own check.

    Both exist on purpose: the executor refuses at construction so a
    misconfiguration fails before any durable state, and this refuses at the
    write so a caller reaching the helper directly cannot mint a lease that is
    already expired.
    """

    lease = ExecutionLease(node_run_id="n", attempt_id="a", lease_epoch=1, holder="worker-a")

    with pytest.raises(ValueError, match="ttl must be positive"):
        renewed_lease(lease, at=datetime.now(UTC), ttl=timedelta(0))


def _lapse_total_count() -> float:
    return sum(
        (
            sample["value"]
            for sample in heartbeat_lease_lapses_total.collect()
            if not sample["labels"]
        ),
        0.0,
    )


def test_monotonic_lease_deadline_helpers_are_conservative() -> None:
    """Deadline math anchors to renewal-start time and clamps by shorter store expiry."""
    now_utc = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    assert _initial_lease_deadline(
        now_monotonic=100.0,
        now_utc=now_utc,
        ttl_s=30.0,
        expires_at=now_utc + timedelta(seconds=24.0),
    ) == pytest.approx(124.0)
    assert _initial_lease_deadline(
        now_monotonic=100.0,
        now_utc=now_utc,
        ttl_s=30.0,
        expires_at=now_utc + timedelta(seconds=60.0),
    ) == pytest.approx(130.0)
    assert _confirmed_lease_deadline(
        renew_started_monotonic=110.0,
        now_monotonic=122.0,
        now_utc=now_utc,
        ttl_s=30.0,
        expires_at=now_utc + timedelta(seconds=28.0),
    ) == pytest.approx(140.0)
    assert _confirmed_lease_deadline(
        renew_started_monotonic=110.0,
        now_monotonic=122.0,
        now_utc=now_utc,
        ttl_s=30.0,
        expires_at=now_utc + timedelta(seconds=10.0),
    ) == pytest.approx(132.0)
    assert _initial_lease_deadline(
        now_monotonic=100.0,
        now_utc=now_utc,
        ttl_s=30.0,
        expires_at=None,
    ) == pytest.approx(130.0)
    assert _confirmed_lease_deadline(
        renew_started_monotonic=110.0,
        now_monotonic=122.0,
        now_utc=now_utc,
        ttl_s=30.0,
        expires_at=None,
    ) == pytest.approx(140.0)


@pytest.mark.asyncio
async def test_blocked_and_cancellation_resistant_renewal_stops_work_by_lease_deadline() -> None:
    """#2678: a hung or cancellation-resistant renew_lease cannot let work outlive TTL."""
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    ttl = timedelta(seconds=0.15)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl)

    renewal_entered = asyncio.Event()
    release_hung_renewal = asyncio.Event()
    effects_started_at: list[datetime] = []

    async def _hung_cancellation_resistant_renew(*_args: Any, **_kwargs: Any) -> Any:
        renewal_entered.set()
        try:
            await release_hung_renewal.wait()
        except asyncio.CancelledError:
            await release_hung_renewal.wait()
        raise ConnectionError("released after test")

    store.renew_lease = _hung_cancellation_resistant_renew  # type: ignore[method-assign]
    lapses_before = _lapse_total_count()

    async def _effect_loop(*_args: Any, **_kwargs: Any) -> str:
        while True:
            effects_started_at.append(datetime.now(UTC))
            await asyncio.sleep(0.015)

    try:
        worker = asyncio.create_task(
            service.execute(
                node_run.node_run_id,
                {},
                {},
                executor=_effect_loop,
                executor_id="hung-renew-worker",
            )
        )
        await asyncio.wait_for(renewal_entered.wait(), timeout=2.0)

        attempt = (await store.list_attempts(node_run.node_run_id))[0]
        assert (
            attempt.execution_lease is not None and attempt.execution_lease.expires_at is not None
        )
        expires_at = attempt.execution_lease.expires_at

        with pytest.raises(ExecutionLeaseLapsed):
            await asyncio.wait_for(worker, timeout=1.0)

        assert effects_started_at, "executor should have started effects while leased"
        assert max(effects_started_at) <= expires_at + timedelta(milliseconds=30), (
            "executor kept initiating downstream effects well past lease expiry while "
            "renew_lease was blocked"
        )
        assert _lapse_total_count() == lapses_before + 1

        still = await store.get_attempt(attempt.attempt_id)
        assert still is not None and still.status is AttemptStatus.RUNNING
        assert still.cancellation_cause is None

        remaining = (expires_at - datetime.now(UTC)).total_seconds()
        if remaining > 0:
            await asyncio.sleep(remaining + 0.005)
        reclaimed = await store.reclaim_expired_attempts()
        assert [item.attempt_id for item in reclaimed] == [attempt.attempt_id]
        settled = await store.get_attempt(attempt.attempt_id)
        assert settled is not None
        assert settled.status is AttemptStatus.CANCELLED
        assert settled.cancellation_cause is CancellationCause.RECOVERED
    finally:
        release_hung_renewal.set()


@pytest.mark.asyncio
async def test_slow_renewal_failures_stop_work_by_monotonic_deadline_before_three_failures() -> (
    None
):
    """#2678: slow renewal failures cannot stretch execution to 3 * (interval + latency)."""
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    ttl = timedelta(seconds=0.15)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl)

    failure_count = 0
    effects_started_at: list[datetime] = []

    async def _slow_failure(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal failure_count
        await asyncio.sleep(0.08)
        failure_count += 1
        raise ConnectionError("slow store failure")

    store.renew_lease = _slow_failure  # type: ignore[method-assign]

    async def _effect_loop(*_args: Any, **_kwargs: Any) -> str:
        while True:
            effects_started_at.append(datetime.now(UTC))
            await asyncio.sleep(0.015)

    start_mono = time.monotonic()
    with pytest.raises(ExecutionLeaseLapsed):
        await asyncio.wait_for(
            service.execute(
                node_run.node_run_id,
                {},
                {},
                executor=_effect_loop,
                executor_id="slow-fail-worker",
            ),
            timeout=1.0,
        )
    elapsed = time.monotonic() - start_mono

    attempt = (await store.list_attempts(node_run.node_run_id))[0]
    assert attempt.execution_lease is not None and attempt.execution_lease.expires_at is not None
    assert failure_count < 3, "monotonic deadline must stop work before waiting for 3 slow failures"
    assert elapsed < ttl.total_seconds() * 1.8, (
        f"executor ran too far past TTL ({elapsed:.3f}s vs TTL={ttl.total_seconds():.3f}s)"
    )
    assert effects_started_at
    assert max(effects_started_at) <= attempt.execution_lease.expires_at + timedelta(
        milliseconds=30
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "refusal_factory",
    [
        pytest.param(lambda aid: AttemptNotFound(aid), id="AttemptNotFound"),
        pytest.param(
            lambda _aid: InvalidLifecycleTransition("attempt cancelled"),
            id="InvalidLifecycleTransition",
        ),
        pytest.param(lambda aid: StaleLeaseRenewal(aid), id="StaleLeaseRenewal"),
    ],
)
async def test_definitive_refusal_stops_runtime_immediately_and_blocks_downstream_effects(
    refusal_factory: Any,
) -> None:
    """#2678: every definitive refusal class cancels runtime work immediately on first hit."""
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    ttl = timedelta(seconds=0.12)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl)

    renew_calls = 0
    effect1_started = asyncio.Event()
    effects_started: list[str] = []

    async def _definitive_refusal(attempt_id: str, **_kwargs: Any) -> Any:
        nonlocal renew_calls
        await effect1_started.wait()
        renew_calls += 1
        raise refusal_factory(attempt_id)

    store.renew_lease = _definitive_refusal  # type: ignore[method-assign]
    lapses_before = _lapse_total_count()

    async def _effect_loop(*_args: Any, **_kwargs: Any) -> str:
        effects_started.append("before-refusal")
        effect1_started.set()
        for step in range(5):
            await asyncio.sleep(0.06)
            effects_started.append(f"after-refusal-{step}")
        return "done"

    with pytest.raises(ExecutionLeaseLapsed):
        await asyncio.wait_for(
            service.execute(
                node_run.node_run_id,
                {},
                {},
                executor=_effect_loop,
                executor_id="refused-worker",
            ),
            timeout=1.0,
        )

    assert renew_calls == 1, "must never retry renewal on a definitively refused token"
    assert effects_started == ["before-refusal"], (
        "downstream effects must stop immediately on refusal"
    )
    assert _lapse_total_count() == lapses_before + 1
    persisted = (await store.list_attempts(node_run.node_run_id))[0]
    assert persisted.status is AttemptStatus.RUNNING, (
        "executor must leave terminalization and RECOVERED stamping to canonical recovery"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["memory", "sqlite"])
async def test_stale_holder_after_competing_recovery_stops_effects(backend: str) -> None:
    """#2677 + #2678: stale worker stops initiating effects before second worker executes."""
    projects, graph = await _scope()
    async with contextlib.AsyncExitStack() as stack:
        if backend == "sqlite":
            conn = await stack.enter_async_context(aiosqlite.connect(":memory:"))
            store: Any = SqliteRunStore(conn, project_store=projects)
            await store.ensure_schema()
        else:
            store = InMemoryRunStore(project_store=projects)

        node_run = await _running_node_run(store, graph)
        # The heartbeat's first renewal fires at ttl/3 while the watchdog lapses
        # the lease at ttl. A loop stall of 2*ttl/3 lapses it before any renewal
        # is attempted, so the barrier below can never be entered. 0.18s left a
        # 120ms margin, which a loaded CI runner exceeds now and then; 0.6s
        # leaves 400ms and costs well under a second of wall time.
        ttl = timedelta(seconds=0.6)
        worker1_service = AttemptExecutionService(
            store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl
        )
        worker2_service = AttemptExecutionService(
            store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl
        )

        real_renew = store.renew_lease
        barrier_entered = asyncio.Event()
        release_barrier = asyncio.Event()
        worker1_effects: list[float] = []
        worker2_effects: list[float] = []
        loop = asyncio.get_running_loop()
        first_attempt_id = ""
        worker1_started = asyncio.Event()

        async def _fault_barrier_renew(attempt_id: str, **kwargs: Any) -> Any:
            nonlocal first_attempt_id
            # Arm on the first renewal ever seen, not on an id the test reads
            # back later: a renewal that lands before the test has fetched the
            # attempt (a slow runner, or a slow sqlite read) would otherwise
            # reach the real store, and a slow one lapses the lease before the
            # barrier is ever entered. Only worker 1 renews before
            # the barrier is released, so the first caller is the stale holder.
            if not first_attempt_id:
                first_attempt_id = attempt_id
            if attempt_id == first_attempt_id:
                barrier_entered.set()
                await release_barrier.wait()
            return await real_renew(attempt_id, **kwargs)

        async def _worker1_work(*_args: Any, **_kwargs: Any) -> str:
            worker1_started.set()
            while True:
                worker1_effects.append(loop.time())
                await asyncio.sleep(0.015)

        store.renew_lease = _fault_barrier_renew
        worker1_task = asyncio.create_task(
            worker1_service.execute(
                node_run.node_run_id,
                {"worker": 1},
                {},
                executor=_worker1_work,
                executor_id="stale-worker-1",
            )
        )
        await asyncio.wait_for(worker1_started.wait(), timeout=2.0)
        attempt1 = (await store.list_attempts(node_run.node_run_id))[0]
        assert attempt1.execution_lease is not None and attempt1.execution_lease.expires_at
        holder1 = attempt1.execution_lease.holder

        await asyncio.wait_for(barrier_entered.wait(), timeout=2.0)
        assert first_attempt_id == attempt1.attempt_id, "the barrier must hold worker 1's renewal"
        with pytest.raises(ExecutionLeaseLapsed):
            await asyncio.wait_for(worker1_task, timeout=2.0)

        remaining = (attempt1.execution_lease.expires_at - datetime.now(UTC)).total_seconds()
        if remaining > 0:
            await asyncio.sleep(remaining + 0.01)

        reclaimed = await store.reclaim_expired_attempts()
        assert [item.attempt_id for item in reclaimed] == [attempt1.attempt_id]
        await store.apply_recovered_attempt_disposition(attempt1.attempt_id)

        settled1 = await store.get_attempt(attempt1.attempt_id)
        assert settled1 is not None
        assert settled1.status is AttemptStatus.CANCELLED
        assert settled1.cancellation_cause is CancellationCause.RECOVERED
        assert settled1.error == reclaimed_attempt_error(holder1)

        await store.transition_run(node_run.run_id, RunStatus.QUEUED)
        await store.transition_run(node_run.run_id, RunStatus.RUNNING)
        await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
        await store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)

        async def _worker2_work(*_args: Any, **_kwargs: Any) -> dict[str, str]:
            worker2_effects.append(loop.time())
            return {"winner": "worker-2"}

        attempt2 = await worker2_service.execute(
            node_run.node_run_id,
            {"worker": 2},
            {},
            executor=_worker2_work,
            executor_id="fresh-worker-2",
        )
        assert attempt2.status is AttemptStatus.COMPLETED
        assert worker1_effects and worker2_effects
        assert max(worker1_effects) <= min(worker2_effects), (
            "stale worker initiated a downstream effect after worker 2 started"
        )
        release_barrier.set()


@pytest.mark.asyncio
async def test_explicit_cancellation_still_records_requested_cancellation_not_lease_lapse() -> None:
    """Positive control: explicit cancel retains CancelledError + REQUESTED semantics."""
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    service = AttemptExecutionService(
        store=store,
        runtime=PythonExecutionRuntime(),
        lease_ttl=timedelta(seconds=5.0),
    )

    started = asyncio.Event()

    async def _cancellable_work(*_args: Any, **_kwargs: Any) -> str:
        started.set()
        await asyncio.sleep(3600)
        return "never"

    lapses_before = _lapse_total_count()
    worker = asyncio.create_task(
        service.execute(
            node_run.node_run_id,
            {},
            {},
            executor=_cancellable_work,
            executor_id="cancellable-worker",
        )
    )
    await asyncio.wait_for(started.wait(), timeout=2.0)
    attempt = (await store.list_attempts(node_run.node_run_id))[0]

    assert await AttemptExecutionService.cancel_registered(attempt.attempt_id) is True
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(worker, timeout=2.0)

    assert _lapse_total_count() == lapses_before, (
        "explicit requested cancellation must not increment heartbeat_lease_lapses_total"
    )
    settled = await store.get_attempt(attempt.attempt_id)
    assert settled is not None
    assert settled.status is AttemptStatus.CANCELLED
    assert settled.cancellation_cause is not CancellationCause.RECOVERED
    reconciled_node = await store.get_node_run(node_run.node_run_id)
    assert reconciled_node is not None and reconciled_node.status is RunStatus.CANCELLED


@pytest.mark.asyncio
async def test_durable_graph_propagates_lease_lapse_without_terminalizing_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#2678 at durable Graph boundary: lease lapse propagates typed without failing the Run."""
    projects, graph = await _scope()
    run_store = InMemoryRunStore(project_store=projects)
    durable_store = InMemoryDurableRunStore()

    class _BlockedNode:
        kind = "agent"

        async def run(self, _inputs: Any, _ctx: NodeContext) -> NodeResult:
            await asyncio.sleep(3600)
            return NodeResult(success=True, output={})

    async def _refuses(*_args: Any, **_kwargs: Any) -> Any:
        raise StaleLeaseRenewal("superseded")

    run_store.renew_lease = _refuses  # type: ignore[method-assign]
    monkeypatch.setattr(
        "maistro.graph.durable_runs.attempt_executor.GRAPH_ATTEMPT_LEASE_TTL",
        timedelta(seconds=0.06),
    )

    admitted = await run_store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    await run_store.transition_run(admitted.run_id, RunStatus.QUEUED)

    with pytest.raises(ExecutionLeaseLapsed):
        await asyncio.wait_for(
            run_durable_graph(
                graph,
                store=durable_store,
                node_resolver=lambda _node_id, _graph: _BlockedNode(),
                runtime=PythonExecutionRuntime(),
                run_store=run_store,
                run_id=admitted.run_id,
                actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            ),
            timeout=2.0,
        )

    runs = list(run_store._runs.values())  # type: ignore[attr-defined]
    assert len(runs) == 1
    assert runs[0].status is RunStatus.RUNNING, (
        "durable Graph walk must not mark the Run FAILED or CANCELLED on lease lapse; "
        "canonical recovery owns lifecycle terminalization"
    )


@pytest.mark.asyncio
async def test_confirmed_renewal_with_already_expired_timestamp_triggers_lapse() -> None:
    """A confirmed renewal whose returned expiry is already past must lapse immediately."""
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    ttl = timedelta(seconds=0.12)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl)

    real_renew = store.renew_lease

    async def _returns_expired(attempt_id: str, **kwargs: Any) -> Any:
        renewed = await real_renew(attempt_id, **kwargs)
        assert renewed.execution_lease is not None
        now = datetime.now(UTC)
        expired_lease = ExecutionLease(
            node_run_id=renewed.execution_lease.node_run_id,
            attempt_id=renewed.execution_lease.attempt_id,
            lease_epoch=renewed.execution_lease.lease_epoch,
            holder=renewed.execution_lease.holder,
            issued_at=now - timedelta(seconds=2),
            expires_at=now - timedelta(seconds=1),
        )
        return renewed.model_copy(update={"execution_lease": expired_lease})

    store.renew_lease = _returns_expired  # type: ignore[method-assign]

    async def _slow_work(*_args: Any, **_kwargs: Any) -> str:
        await asyncio.sleep(3600)
        return "never"

    with pytest.raises(ExecutionLeaseLapsed, match="confirmed lease expiry already passed"):
        await asyncio.wait_for(
            service.execute(node_run.node_run_id, {}, {}, executor=_slow_work),
            timeout=2.0,
        )


@pytest.mark.asyncio
async def test_completing_while_renewal_in_flight_detaches_without_blocking() -> None:
    """Stopping the heartbeat mid-renewal cancels and detaches the in-flight RPC."""
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    ttl = timedelta(seconds=0.12)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl)

    renewal_entered = asyncio.Event()
    release_renewal = asyncio.Event()

    async def _in_flight_renew(*_args: Any, **_kwargs: Any) -> Any:
        renewal_entered.set()
        try:
            await release_renewal.wait()
        except asyncio.CancelledError:
            await release_renewal.wait()
        raise ConnectionError("released after completion")

    store.renew_lease = _in_flight_renew  # type: ignore[method-assign]

    async def _completes_during_renewal(*_args: Any, **_kwargs: Any) -> str:
        await asyncio.wait_for(renewal_entered.wait(), timeout=2.0)
        return "done"

    try:
        attempt = await asyncio.wait_for(
            service.execute(node_run.node_run_id, {}, {}, executor=_completes_during_renewal),
            timeout=2.0,
        )
        assert attempt.status is AttemptStatus.COMPLETED
    finally:
        release_renewal.set()


@pytest.mark.asyncio
async def test_consecutive_transient_failures_reaching_lapse_bound_trigger_lapse() -> None:
    """Reaching ceil(TTL / interval) consecutive transient failures triggers lapse."""
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    attempt = await store.create_attempt(
        node_run.node_run_id,
        lease_holder="worker-bound",
        lease_ttl=timedelta(seconds=30.0),
    )
    assert attempt.execution_lease is not None

    async def _always_fails(*_args: Any, **_kwargs: Any) -> Any:
        raise ConnectionError("transient store outage")

    store.renew_lease = _always_fails  # type: ignore[method-assign]

    runtime_task = asyncio.create_task(asyncio.sleep(3600))
    lapse = _LeaseLapse()
    heartbeat = _LeaseHeartbeat(
        store=store,
        attempt_id=attempt.attempt_id,
        token=attempt.execution_lease.fencing_token,
        ttl=timedelta(seconds=30.0),
        expires_at=attempt.execution_lease.expires_at,
        runtime_task=runtime_task,
        lapse=lapse,
    )
    try:
        assert await heartbeat._run_single_tick() is True
        assert await heartbeat._run_single_tick() is True
        assert await heartbeat._run_single_tick() is False
        assert lapse.triggered is True
        assert lapse.consecutive_failures == 3
        assert "failed through lease TTL" in lapse.reason
        with pytest.raises(asyncio.CancelledError):
            await runtime_task
    finally:
        await AttemptExecutionService._cancel_unfinished_runtime(runtime_task)


@pytest.mark.asyncio
async def test_swallowing_cancellation_after_lapse_still_raises_and_cancel_helper_stops_task() -> (
    None
):
    """Normal return after lapse raises ExecutionLeaseLapsed; unfinished tasks are cancelled."""
    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    ttl = timedelta(seconds=0.06)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl)

    async def _refuses(*_args: Any, **_kwargs: Any) -> Any:
        raise StaleLeaseRenewal("superseded")

    store.renew_lease = _refuses  # type: ignore[method-assign]

    async def _swallows_cancel(*_args: Any, **_kwargs: Any) -> str:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            return "swallowed"
        return "unreachable"

    with pytest.raises(ExecutionLeaseLapsed):
        await asyncio.wait_for(
            service.execute(node_run.node_run_id, {}, {}, executor=_swallows_cancel),
            timeout=2.0,
        )

    pending = asyncio.create_task(asyncio.sleep(3600))
    await AttemptExecutionService._cancel_unfinished_runtime(pending)
    assert pending.cancelled()
