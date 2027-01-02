"""maistro-server operates the canonical abandoned-Attempt recovery tick.

#2677's acceptance lives here: the cadence this module starts is the
composition-root scheduling the issue found missing, so the suite pins the
interval against the lease TTLs it must beat, proves the loop reclaims real
lapsed Attempts end-to-end within two intervals, and pins the staleness alarm
that rings when non-terminal work ages past the recovery threshold.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from maistro.container import create_container
from maistro.graph.durable_runs.attempt_executor import GRAPH_ATTEMPT_LEASE_TTL
from maistro.observability.metrics import (
    non_terminal_runs,
    oldest_non_terminal_run_age_seconds,
)
from maistro.runs.chat_execution import ChatAttemptExecutor
from maistro.runs.lifecycle import reclaimed_attempt_error
from maistro.runs.model import AttemptStatus, CancellationCause, RunStatus
from maistro.tasks.execution import DEFAULT_TASK_LEASE_TTL
from maistro.testing import (
    DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    grant_configured_workspace_membership,
)
from maistro.types.config import AgentConfig
from maistro_server import abandoned_attempt_recovery as cadence
from maistro_server.abandoned_attempt_recovery import (
    evaluate_recovery_staleness,
    evaluate_recovery_sweep_health,
    start_abandoned_attempt_recovery,
    stop_abandoned_attempt_recovery,
    tick_abandoned_attempt_recovery,
)


def _reset_staleness_alarm() -> None:
    cadence._stale_alerting = False
    cadence._started_monotonic = None
    cadence._last_successful_sweep_monotonic = None
    cadence._consecutive_sweep_failures = 0
    cadence._no_sweep_alerting = False


@pytest.fixture(autouse=True)
async def _cadence_stopped() -> Any:
    await stop_abandoned_attempt_recovery()
    _reset_staleness_alarm()
    yield
    await stop_abandoned_attempt_recovery()
    _reset_staleness_alarm()


async def test_tick_calls_the_container_recovery_sweep() -> None:
    seen: list[int] = []

    class Container:
        async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
            seen.append(limit)
            return 3

    assert await tick_abandoned_attempt_recovery(Container()) == 3
    assert seen == [100]


async def test_tick_ignores_a_retry_that_is_not_awaitable() -> None:
    class Container:
        async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
            return 1

        def retry_interrupted_runs(self, *, limit: int = 100) -> int:
            return 1

    assert await tick_abandoned_attempt_recovery(Container()) == 1


async def test_tick_retries_interrupted_runs_after_the_sweep() -> None:
    order: list[str] = []

    class Container:
        async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
            order.append("recover")
            return 1

        async def retry_interrupted_runs(self, *, limit: int = 100) -> int:
            order.append("retry")
            return 1

    assert await tick_abandoned_attempt_recovery(Container()) == 1
    retry = cadence._retry_task
    assert retry is not None
    await retry
    assert order == ["recover", "retry"]


async def test_a_hung_retry_does_not_block_the_next_reclaim_sweep() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    sweeps = 0

    class Container:
        async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
            nonlocal sweeps
            sweeps += 1
            return 0

        async def retry_interrupted_runs(self, *, limit: int = 100) -> int:
            started.set()
            await release.wait()
            return 1

    assert await tick_abandoned_attempt_recovery(Container()) == 0
    await asyncio.wait_for(started.wait(), timeout=1)
    assert await tick_abandoned_attempt_recovery(Container()) == 0
    assert sweeps == 2
    release.set()
    retry = cadence._retry_task
    assert retry is not None
    await retry


async def test_a_failed_retry_pass_is_logged_and_the_sweep_still_counts(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Container:
        async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
            return 2

        async def retry_interrupted_runs(self, *, limit: int = 100) -> int:
            raise RuntimeError("retry store unavailable")

    assert await tick_abandoned_attempt_recovery(Container()) == 2
    retry = cadence._retry_task
    assert retry is not None
    await retry
    assert "interrupted_run_retry_failed" in caplog.text


async def test_stop_cancels_a_retry_that_is_still_running() -> None:
    started = asyncio.Event()

    class Container:
        async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
            return 0

        async def retry_interrupted_runs(self, *, limit: int = 100) -> int:
            started.set()
            await asyncio.Event().wait()
            return 0

    assert await tick_abandoned_attempt_recovery(Container()) == 0
    await asyncio.wait_for(started.wait(), timeout=1)
    await stop_abandoned_attempt_recovery()
    assert cadence._retry_task is None


async def test_tick_logs_store_failure_and_is_retryable(caplog: pytest.LogCaptureFixture) -> None:
    class Container:
        async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
            raise RuntimeError("database unavailable")

    assert await tick_abandoned_attempt_recovery(Container()) == 0
    assert "abandoned_attempt_recovery_tick_failed" in caplog.text


async def test_container_without_sweep_is_noop() -> None:
    assert await tick_abandoned_attempt_recovery(object()) == 0


async def test_cancelled_tick_propagates_cancellation() -> None:
    class Container:
        async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await tick_abandoned_attempt_recovery(Container())


async def test_non_awaitable_sweep_is_ignored() -> None:
    class Container:
        def recover_abandoned_attempts(self, *, limit: int = 100) -> object:
            return object()

    assert await tick_abandoned_attempt_recovery(Container()) == 0


async def test_start_is_idempotent_and_stop_joins(monkeypatch: pytest.MonkeyPatch) -> None:
    import maistro_server.abandoned_attempt_recovery as cadence

    monkeypatch.setattr(cadence, "_INTERVAL_S", 0.01)
    calls = 0

    class Container:
        async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
            nonlocal calls
            calls += 1
            return 0

    container = Container()
    start_abandoned_attempt_recovery(container)
    start_abandoned_attempt_recovery(container)
    await asyncio.wait_for(_wait_for_call(lambda: calls), timeout=2)
    await stop_abandoned_attempt_recovery()
    calls_at_stop = calls
    await asyncio.sleep(0.03)
    assert calls == calls_at_stop
    assert cadence._task is None


async def _wait_for_call(read_calls: Any) -> None:
    while not read_calls():
        await asyncio.sleep(0.005)


class _BlockedContainer:
    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
        self.entered.set()
        await self.release.wait()
        return 0


async def test_stop_cancels_tick_past_join_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    import maistro_server.abandoned_attempt_recovery as cadence

    monkeypatch.setattr(cadence, "_STOP_TIMEOUT_S", 0.01)
    container = _BlockedContainer()
    start_abandoned_attempt_recovery(container)
    await container.entered.wait()
    await stop_abandoned_attempt_recovery()
    assert cadence._task is None
    container.release.set()


async def test_cancelling_stop_call_leaves_cadence_joinable() -> None:
    import maistro_server.abandoned_attempt_recovery as cadence

    container = _BlockedContainer()
    start_abandoned_attempt_recovery(container)
    await container.entered.wait()
    cadence_task = cadence._task
    assert cadence_task is not None
    stopper = asyncio.create_task(stop_abandoned_attempt_recovery())
    await asyncio.sleep(0)
    stopper.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stopper
    assert cadence._task is cadence_task
    container.release.set()
    await asyncio.wait_for(cadence_task, timeout=1)
    assert not cadence_task.cancelled()


async def test_stop_tolerates_cadence_cancellation() -> None:
    import maistro_server.abandoned_attempt_recovery as cadence

    container = _BlockedContainer()
    start_abandoned_attempt_recovery(container)
    await container.entered.wait()
    cadence_task = cadence._task
    assert cadence_task is not None
    stopper = asyncio.create_task(stop_abandoned_attempt_recovery())
    await asyncio.sleep(0)
    cadence_task.cancel()
    await asyncio.wait_for(stopper, timeout=1)
    assert cadence_task.cancelled()
    assert cadence._task is None


# --- #2677 AC-1: the interval must beat the lease TTLs it reclaims ----------


class TestTheCadenceBeatsTheLeases:
    def test_interval_is_a_fraction_of_every_lease_ttl(self) -> None:
        """A lapsed lease must be reclaimed well inside one TTL.

        #2677's registration contract: the tick is only useful if its interval
        is small against ``GRAPH_ATTEMPT_LEASE_TTL`` and
        ``DEFAULT_TASK_LEASE_TTL`` — with both at 30s and the loop at 10s, a
        worker that dies mid-Attempt is swept within a third of a TTL even if
        one tick is missed. Pinning the arithmetic, not the current numbers:
        editing either constant re-runs this guard.
        """
        import maistro_server.abandoned_attempt_recovery as cadence

        assert GRAPH_ATTEMPT_LEASE_TTL.total_seconds() >= cadence._INTERVAL_S * 2, (
            "the recovery interval must be a fraction of GRAPH_ATTEMPT_LEASE_TTL, "
            "or a crashed worker's Attempt outlives a whole lease period unswept"
        )
        assert DEFAULT_TASK_LEASE_TTL.total_seconds() >= cadence._INTERVAL_S * 2, (
            "the recovery interval must be a fraction of DEFAULT_TASK_LEASE_TTL"
        )

    async def test_the_tick_resolves_the_canonical_container_sweep(self) -> None:
        """The cadence must drive ``Container.recover_abandoned_attempts`` —
        the tick that reclaims lapsed Attempts, replays interrupted
        reconciliations and refreshes the #338 gauges (#2677) — not a lookalike
        the sweep could be renamed away from."""
        seen: list[str] = []

        class Container:
            async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
                seen.append("recover_abandoned_attempts")
                return 0

        assert await tick_abandoned_attempt_recovery(Container()) == 0
        assert seen == ["recover_abandoned_attempts"]

    async def test_start_reports_a_live_cadence_for_the_startup_assertion(self) -> None:
        """The composition root asserts on ``start``'s boolean (#2677): a
        startup that could not start the sweep must be able to tell. Live
        before stop, restorable after it."""
        assert start_abandoned_attempt_recovery(object()) is True
        # Idempotence still answers truthfully about the same live task.
        assert start_abandoned_attempt_recovery(object()) is True

    async def test_stop_reports_the_cadence_has_joined(self) -> None:
        import maistro_server.abandoned_attempt_recovery as cadence

        assert start_abandoned_attempt_recovery(object()) is True
        assert cadence._task is not None
        await stop_abandoned_attempt_recovery()
        assert cadence._task is None


# --- #2677 AC-2: N lapsed Attempts, zero RUNNING within two intervals -------


_MESSAGES = [{"role": "user", "content": "hi"}]


class TestACrashedEngineIsReclaimedByTheCadence:
    """The issue's integration criterion, at the deployment's own seam.

    ``maistro-core``'s suites prove the sweep's semantics per tick; nothing
    proved the *cadence loop maistro-server schedules* converges a store full
    of crashed-worker Attempts without anybody calling the tick by hand. Three
    workers die mid-turn, exactly as an engine process death leaves them; the
    unmodified loop then has two intervals to leave zero Attempts RUNNING.
    """

    _TTL = timedelta(seconds=0.06)
    _LAPSE_WAIT_S = 0.15  # past the TTL, with no successful renewal
    _INTERVAL_S = 0.05

    async def _crashed_engine(self) -> Any:
        """A real Container holding N mid-turn crashes, leases already lapsed.

        Mirrors the engine-death shape from #2677's outage: Attempts durably
        RUNNING, leases expired, nobody left to renew or settle them.
        """
        container = await create_container(AgentConfig(router_api_key="test-key"))
        await grant_configured_workspace_membership(container)
        actor = DEFAULT_TEST_ACTOR_PRINCIPAL_ID

        async def _dead(*_args: Any, **_kwargs: Any) -> Any:
            raise ConnectionError("worker is gone")

        container.run_store.renew_lease = _dead  # type: ignore[method-assign]

        crashed: list[tuple[asyncio.Task[None], str, str, str]] = []
        chat_executor = ChatAttemptExecutor(container.run_store, lease_ttl=self._TTL)
        for _ in range(3):
            run = await container.chat_admitter.admit(_MESSAGES, actor_principal_id=actor)
            await container.run_store.transition_run(run.run_id, RunStatus.QUEUED)
            run = await container.run_store.transition_run(run.run_id, RunStatus.RUNNING)
            arrived = asyncio.Event()

            async def _dispatch(arrived: asyncio.Event = arrived) -> dict[str, Any]:
                arrived.set()
                await asyncio.sleep(3600)
                raise AssertionError("the crashed dispatch never returns")  # pragma: no cover

            async def _worker(run_id: str = run.run_id) -> None:
                with contextlib.suppress(BaseException):
                    await chat_executor.execute(
                        run_id=run_id,
                        messages=_MESSAGES,
                        dispatch=_dispatch,
                    )

            worker = asyncio.create_task(_worker())
            await arrived.wait()
            node_run = (await container.run_store.list_node_runs(run.run_id))[0]
            attempt = (await container.run_store.list_attempts(node_run.node_run_id))[0]
            assert attempt.status is AttemptStatus.RUNNING
            assert attempt.execution_lease is not None, (
                "the executor must opt its Attempt into a TTL, or nothing is reclaimable"
            )
            crashed.append((worker, run.run_id, node_run.node_run_id, attempt.attempt_id))

        await asyncio.sleep(self._LAPSE_WAIT_S)
        return container, crashed

    async def test_two_intervals_leave_zero_attempts_running(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import maistro_server.abandoned_attempt_recovery as cadence

        monkeypatch.setattr(cadence, "_INTERVAL_S", self._INTERVAL_S)
        container, crashed = await self._crashed_engine()
        try:
            start_abandoned_attempt_recovery(container)
            deadline = 2 * self._INTERVAL_S + 0.5  # grace: loop scheduling, not logic
            loop = asyncio.get_running_loop()
            start = loop.time()

            async def _running_attempt_ids() -> list[str]:
                running = []
                for _worker, _run_id, _node_run_id, attempt_id in crashed:
                    attempt = await container.run_store.get_attempt(attempt_id)
                    if attempt is not None and attempt.status is AttemptStatus.RUNNING:
                        running.append(attempt.attempt_id)
                return running

            while loop.time() - start < deadline:
                if not await _running_attempt_ids():
                    break
                await asyncio.sleep(0.005)

            running = await _running_attempt_ids()
            assert running == [], (
                f"the cadence had {deadline:.2f}s (two intervals) to reclaim; "
                f"still RUNNING: {running} (#2677)"
            )
            for _worker, run_id, node_run_id, attempt_id in crashed:
                settled = await container.run_store.get_attempt(attempt_id)
                assert settled is not None
                assert settled.status is AttemptStatus.CANCELLED, (
                    "a reclaim is a RECOVERED cancellation naming the dead holder"
                )
                node = await container.run_store.get_node_run(node_run_id)
                assert node is not None and node.status is RunStatus.WAITING
                parked = await container.run_store.get_run(run_id)
                assert parked is not None and parked.status is RunStatus.WAITING
        finally:
            for worker, *_rest in crashed:
                worker.cancel()
            await asyncio.gather(*(w for w, *_ in crashed), return_exceptions=True)
            await container.aclose()


# --- #2677 AC-3: the staleness alarm rings on the recovery-visibility gauge -


class TestTheStalenessAlarm:
    def test_silent_without_gauge_samples(self) -> None:
        """Before any tick has measured the store, the alarm must not speak:
        an unmeasured deployment is not a stuck one (#325's stale-signal rule)."""

        oldest_non_terminal_run_age_seconds.remove()
        non_terminal_runs.remove()
        assert evaluate_recovery_staleness(threshold_s=0.0) is False

    async def test_fires_once_per_crossing_and_clears(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:

        oldest_non_terminal_run_age_seconds.set(1500.0)
        non_terminal_runs.set(3)
        with caplog.at_level("INFO", logger="maistro_server.abandoned_attempt_recovery"):
            assert evaluate_recovery_staleness(threshold_s=1200.0) is True
            assert evaluate_recovery_staleness(threshold_s=1200.0) is True  # latched
            oldest_non_terminal_run_age_seconds.set(10.0)
            assert evaluate_recovery_staleness(threshold_s=1200.0) is False

        fired = [r for r in caplog.records if "recovery_stale_non_terminal_run " in r.message]
        assert len(fired) == 1, "edge-triggered: one warning per crossing, not per tick"
        assert "oldest_non_terminal_run_age_seconds=1500.0" in fired[0].message
        cleared = [
            r for r in caplog.records if "recovery_stale_non_terminal_run_cleared" in r.message
        ]
        assert len(cleared) == 1
        # Leave the shared gauges in a measured, un alarming state.
        oldest_non_terminal_run_age_seconds.set(0.0)
        non_terminal_runs.set(0)
        _reset_staleness_alarm()

    async def test_long_running_workload_is_distinguished_from_no_successful_sweep(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """#2677 AC-4: healthy sweeps with an aged Run warn staleness, not no-sweep."""

        class HealthyContainer:
            async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
                return 0

        await tick_abandoned_attempt_recovery(HealthyContainer())
        oldest_non_terminal_run_age_seconds.set(1500.0)
        non_terminal_runs.set(1)
        with caplog.at_level("INFO", logger="maistro_server.abandoned_attempt_recovery"):
            assert evaluate_recovery_staleness(threshold_s=1200.0) is True
            assert evaluate_recovery_sweep_health(threshold_s=30.0) is False

        stale = [r for r in caplog.records if "recovery_stale_non_terminal_run " in r.message]
        assert len(stale) == 1
        assert "sweep_health=healthy" in stale[0].message
        assert not any("recovery_no_successful_sweep" in r.message for r in caplog.records)
        oldest_non_terminal_run_age_seconds.set(0.0)
        non_terminal_runs.set(0)

    async def test_no_successful_sweep_alarms_even_without_gauge_sample_and_clears(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """#2677 AC-4: failing ticks / startup outage alarm even when age gauge has no sample."""
        oldest_non_terminal_run_age_seconds.remove()
        non_terminal_runs.remove()

        # Startup before any tick or failure stays silent within threshold.
        cadence._started_monotonic = 100.0
        assert evaluate_recovery_staleness(threshold_s=0.0) is False
        assert evaluate_recovery_sweep_health(threshold_s=30.0, now_monotonic=105.0) is False

        # Passing threshold with zero successful sweeps fires the distinct alarm.
        with caplog.at_level("INFO", logger="maistro_server.abandoned_attempt_recovery"):
            assert evaluate_recovery_sweep_health(threshold_s=30.0, now_monotonic=135.0) is True
            assert evaluate_recovery_sweep_health(threshold_s=30.0, now_monotonic=140.0) is True

        fired = [r for r in caplog.records if "recovery_no_successful_sweep " in r.message]
        assert len(fired) == 1, "edge-triggered: one warning per outage"
        assert "has_ever_succeeded=false" in fired[0].message

        # A failing tick also triggers/keeps the outage alarm active; a healthy sweep clears it.
        class FailingContainer:
            async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
                raise RuntimeError("credential mismatch")

        class HealthyContainer:
            async def recover_abandoned_attempts(self, *, limit: int = 100) -> int:
                return 0

        await tick_abandoned_attempt_recovery(FailingContainer())
        assert evaluate_recovery_sweep_health(threshold_s=30.0) is True

        with caplog.at_level("INFO", logger="maistro_server.abandoned_attempt_recovery"):
            await tick_abandoned_attempt_recovery(HealthyContainer())
            assert evaluate_recovery_sweep_health(threshold_s=30.0) is False

        cleared = [r for r in caplog.records if "recovery_no_successful_sweep_cleared" in r.message]
        assert len(cleared) == 1


async def _wait_until_sqlite_converged(
    run_store: Any,
    recorded: list[tuple[str, str, str, str]],
    *,
    timeout_s: float = 2.0,
) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        done = True
        for run_id, node_run_id, attempt_id, _holder in recorded:
            att = await run_store.get_attempt(attempt_id)
            node = await run_store.get_node_run(node_run_id)
            run = await run_store.get_run(run_id)
            if (
                att is None
                or node is None
                or run is None
                or att.status is not AttemptStatus.CANCELLED
                or node.status is not RunStatus.WAITING
                or run.status is not RunStatus.WAITING
            ):
                done = False
                break
        if done:
            return
        await asyncio.sleep(0.01)


class TestSqliteCrashLoopReclamation:
    """#2677: durable SQLite-backed Attempts survive restart and are reclaimed by cadence."""

    async def test_sqlite_backed_container_reclaims_expired_attempts_after_restart(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db_url = f"sqlite:///{tmp_path / 'crash_loop.db'}"
        ttl = timedelta(seconds=0.06)
        actor = DEFAULT_TEST_ACTOR_PRINCIPAL_ID

        # Process 1: creates durable RUNNING Attempts on SQLite and dies mid-turn.
        first = await create_container(AgentConfig(router_api_key="test-key", database_url=db_url))
        await grant_configured_workspace_membership(first)
        try:

            async def _dead(*_args: Any, **_kwargs: Any) -> Any:
                raise ConnectionError("process 1 dying")

            first.run_store.renew_lease = _dead  # type: ignore[method-assign]
            chat_executor = ChatAttemptExecutor(first.run_store, lease_ttl=ttl)
            recorded: list[tuple[str, str, str, str]] = []
            workers: list[asyncio.Task[None]] = []
            for _ in range(2):
                run = await first.chat_admitter.admit(_MESSAGES, actor_principal_id=actor)
                await first.run_store.transition_run(run.run_id, RunStatus.QUEUED)
                await first.run_store.transition_run(run.run_id, RunStatus.RUNNING)
                arrived = asyncio.Event()

                async def _dispatch(arrived: asyncio.Event = arrived) -> dict[str, Any]:
                    arrived.set()
                    await asyncio.sleep(3600)
                    raise AssertionError("never returns")  # pragma: no cover

                async def _worker(run_id: str = run.run_id) -> None:
                    with contextlib.suppress(BaseException):
                        await chat_executor.execute(
                            run_id=run_id,
                            messages=_MESSAGES,
                            dispatch=_dispatch,
                        )

                task = asyncio.create_task(_worker())
                workers.append(task)
                await arrived.wait()
                node_run = (await first.run_store.list_node_runs(run.run_id))[0]
                attempt = (await first.run_store.list_attempts(node_run.node_run_id))[0]
                assert attempt.execution_lease is not None
                recorded.append(
                    (
                        run.run_id,
                        node_run.node_run_id,
                        attempt.attempt_id,
                        attempt.execution_lease.holder,
                    )
                )

            await asyncio.sleep(0.14)  # wait past lease expiry
            for task in workers:
                task.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
        finally:
            await first.aclose()

        # Process 2: fresh Container on the same SQLite DB schedules the cadence.
        restarted = await create_container(
            AgentConfig(router_api_key="test-key", database_url=db_url)
        )
        try:
            monkeypatch.setattr(cadence, "_INTERVAL_S", 0.05)
            assert start_abandoned_attempt_recovery(restarted) is True
            await _wait_until_sqlite_converged(restarted.run_store, recorded)

            for run_id, node_run_id, attempt_id, holder in recorded:
                settled = await restarted.run_store.get_attempt(attempt_id)
                assert settled is not None
                assert settled.status is AttemptStatus.CANCELLED
                assert settled.cancellation_cause is CancellationCause.RECOVERED
                assert settled.error == reclaimed_attempt_error(holder)
                node = await restarted.run_store.get_node_run(node_run_id)
                assert node is not None and node.status is RunStatus.WAITING
                run = await restarted.run_store.get_run(run_id)
                assert run is not None and run.status is RunStatus.WAITING
        finally:
            await stop_abandoned_attempt_recovery()
            await restarted.aclose()
