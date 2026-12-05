from __future__ import annotations

from typing import Any

import aiosqlite
import pytest

from maistro.graph import Graph, Node
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import (
    AttemptExecutionService,
    AttemptStatus,
    InMemoryRunStore,
    RunStatus,
    SqliteRunStore,
    StaleExecutionFence,
)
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
    import asyncio
    import time
    from datetime import UTC, datetime, timedelta

    from maistro.observability.metrics import heartbeat_lease_lapses_total
    from maistro.runs.execution import AttemptExecutionService, ExecutionLeaseLapsed
    from maistro.runs.model import AttemptStatus, CancellationCause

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
        lease_ttl=timedelta(seconds=0.12),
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
    assert worker.done(), "the executor must be stopped at the lapse bound, not run forever"
    assert renewal_attempts == 3, (
        "ceil(TTL/interval) = 3 consecutive failures is the bound: fewer means the "
        "executor was stopped while the lease may still have been live, more means "
        "it kept running unleased past its lapse"
    )

    still = await store.get_attempt(attempt.attempt_id)
    assert still is not None and still.status is AttemptStatus.RUNNING, (
        "the executor must not have terminalized the Attempt: the RECOVERED leaf is "
        "recovery's (#232 P3c), and the record stays for the reclaimer"
    )
    assert still.cancellation_cause is None
    assert still.execution_lease is not None and still.execution_lease.expires_at is not None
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
    import asyncio
    from datetime import timedelta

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
    import asyncio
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
    import asyncio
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
async def test_a_permanent_renewal_refusal_still_stops_the_heartbeat() -> None:
    """The complement of the transient tolerance (#1244).

    A refusal that can never turn into a renewal -- terminalized Attempt,
    expired lease, superseded token -- must still end the heartbeat rather
    than be retried for the life of the executor: recovery has already
    answered the liveness question, so proving it again is impossible, not
    transient. The executor's own terminalization meets the same refusal
    through its fencing token, which is what surfaces the truth.
    """
    import asyncio
    from datetime import timedelta

    from maistro.runs.execution import AttemptExecutionService
    from maistro.runs.lifecycle import InvalidLifecycleTransition

    projects, graph = await _scope()
    store = InMemoryRunStore(project_store=projects)
    node_run = await _running_node_run(store, graph)
    ttl = timedelta(seconds=0.06)
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime(), lease_ttl=ttl)

    refusal_attempts = 0

    async def _refuses_permanently(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal refusal_attempts
        refusal_attempts += 1
        raise InvalidLifecycleTransition("cannot renew the lease of a cancelled Attempt")

    store.renew_lease = _refuses_permanently  # type: ignore[method-assign]

    async def _work(*_args: Any, **_kwargs: Any) -> str:
        await asyncio.sleep(0.16)  # several ticks' worth; a retry loop would keep calling
        return "done"

    terminal = await service.execute(node_run.node_run_id, {}, {}, executor=_work)

    assert terminal.status is AttemptStatus.COMPLETED
    assert refusal_attempts == 1, (
        "a permanent refusal must stop the heartbeat; no retry can succeed"
    )


@pytest.mark.asyncio
@pytest.mark.ac("ADR-082526-b36a/AC-5")
async def test_an_executor_without_a_ttl_creates_no_expiry() -> None:
    """The default, and what keeps this additive: no TTL, no heartbeat, no
    reclamation, and exactly today's behaviour."""
    from datetime import timedelta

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
    from datetime import timedelta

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
    from datetime import timedelta

    from maistro.runs.lifecycle import StaleLeaseRenewal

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
    from datetime import timedelta

    from maistro.runs.lifecycle import InvalidLifecycleTransition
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
    from datetime import UTC, datetime, timedelta

    from maistro.runs.lifecycle import renewed_lease
    from maistro.runs.model import ExecutionLease

    lease = ExecutionLease(node_run_id="n", attempt_id="a", lease_epoch=1, holder="worker-a")

    with pytest.raises(ValueError, match="ttl must be positive"):
        renewed_lease(lease, at=datetime.now(UTC), ttl=timedelta(0))
