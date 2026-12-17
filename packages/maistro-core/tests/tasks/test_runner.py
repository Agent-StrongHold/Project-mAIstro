"""Tests for maistro.tasks.runner — TaskRunner (worker pool over TaskQueue)."""

from __future__ import annotations

import asyncio
import contextlib
import inspect

import pytest

import maistro.tasks.runner as runner_mod
from maistro.agents.types import CodeOutput, ConductorOutput
from maistro.runs.consumer_claim import ConsumerClaimLost
from maistro.tasks.lanes import Lane, LaneGate
from maistro.tasks.models import TaskCreate, TaskResult, TaskStatus
from maistro.tasks.queue import TaskQueue
from maistro.tasks.runner import TaskRunner


async def success_executor(_request: TaskCreate) -> ConductorOutput:
    return ConductorOutput(
        success=True,
        code=CodeOutput(files_changed=["a.py"], description="changed a file"),
        final_answer="done",
    )


async def failure_executor(_request: TaskCreate) -> ConductorOutput:
    return ConductorOutput(success=False, final_answer="boom")


async def raising_executor(_request: TaskCreate) -> ConductorOutput:
    raise RuntimeError("executor blew up")


class FakeWebhook:
    def __init__(self, *, fail: bool = False) -> None:
        self.notified: list[object] = []
        self.closed = False
        self._fail = fail

    async def notify(self, payload: object) -> None:
        if self._fail:
            raise RuntimeError("webhook unreachable")
        self.notified.append(payload)

    async def aclose(self) -> None:
        self.closed = True


async def make_task(queue: TaskQueue, description: str = "do thing") -> str:
    response = await queue.submit(TaskCreate(description=description))
    return response.task_id


class TestStartStop:
    @pytest.mark.asyncio
    async def test_start_sets_running_and_creates_worker_task(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor)
        await runner.start()
        assert runner._running is True
        assert runner._worker_task is not None
        await runner.stop()

    @pytest.mark.asyncio
    async def test_stop_cancels_worker_task_and_closes_webhook(self) -> None:
        queue = TaskQueue()
        webhook = FakeWebhook()
        runner = TaskRunner(queue, success_executor, progress_webhook=webhook)
        await runner.start()
        await runner.stop()
        assert runner._running is False
        assert webhook.closed is True

    @pytest.mark.asyncio
    async def test_stop_drains_active_tasks_within_timeout(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor)
        task_id = await make_task(queue)

        async def slow() -> None:
            await asyncio.sleep(0.05)

        t = asyncio.create_task(slow())
        runner._active_tasks.add(t)
        await runner.start()
        await runner.stop(drain_timeout=1.0)
        assert t not in runner._active_tasks or t.done()
        del task_id

    @pytest.mark.asyncio
    async def test_stop_cancels_tasks_exceeding_drain_timeout(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor)

        async def hangs() -> None:
            await asyncio.sleep(10)

        t = asyncio.create_task(hangs())
        runner._active_tasks.add(t)
        await runner.start()
        await runner.stop(drain_timeout=0.01)
        assert t.cancelled() or t.done()


class TestDrain:
    @pytest.mark.asyncio
    async def test_drain_waits_for_active_tasks_then_stops_worker(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor)

        async def quick() -> None:
            await asyncio.sleep(0.01)

        t = asyncio.create_task(quick())
        runner._active_tasks.add(t)
        await runner.start()
        await runner.drain(timeout=1)
        assert runner._draining is False
        assert runner._running is False

    @pytest.mark.asyncio
    async def test_drain_cancels_tasks_exceeding_timeout(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor)

        async def hangs() -> None:
            await asyncio.sleep(10)

        t = asyncio.create_task(hangs())
        runner._active_tasks.add(t)
        await runner.start()
        await runner.drain(timeout=0)
        assert t.cancelled() or t.done()

    @pytest.mark.asyncio
    async def test_drain_with_webhook_closes_it(self) -> None:
        queue = TaskQueue()
        webhook = FakeWebhook()
        runner = TaskRunner(queue, success_executor, progress_webhook=webhook)
        await runner.start()
        await runner.drain(timeout=1)
        assert webhook.closed is True


class TestDispatcherLoop:
    @pytest.mark.asyncio
    async def test_timeout_with_no_tasks_keeps_looping(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("maistro.tasks.runner.WORKER_POLL_TIMEOUT", 0.01)
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor)
        await runner.start()
        await asyncio.sleep(0.05)
        assert runner._worker_task is not None
        assert not runner._worker_task.done()
        await runner.stop()

    @pytest.mark.asyncio
    async def test_dispatches_submitted_task_to_executor(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor)
        await runner.start()
        task_id = await make_task(queue)
        for _ in range(50):
            task = queue.get(task_id)
            assert task is not None
            if task.status == TaskStatus.COMPLETED:
                break
            await asyncio.sleep(0.02)
        await runner.stop()
        task = queue.get(task_id)
        assert task is not None
        assert task.status == TaskStatus.COMPLETED


class TestRunWithPermit:
    @pytest.mark.asyncio
    async def test_success_releases_permit(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor)
        runner._gate = LaneGate(4, live_reserved=2, background_reserved=1)
        await runner._gate.acquire(Lane.BACKGROUND)
        task_id = await make_task(queue)
        await runner._run_with_permit(task_id, Lane.BACKGROUND)
        assert runner._gate.held(Lane.BACKGROUND) == 0
        task = queue.get(task_id)
        assert task is not None
        assert task.status == TaskStatus.COMPLETED

    @pytest.mark.asyncio
    async def test_exception_marks_task_failed_and_releases_permit(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, raising_executor)
        runner._gate = LaneGate(4, live_reserved=2, background_reserved=1)
        await runner._gate.acquire(Lane.BACKGROUND)
        task_id = await make_task(queue)
        await runner._run_with_permit(task_id, Lane.BACKGROUND)
        task = queue.get(task_id)
        assert task is not None
        assert task.status == TaskStatus.FAILED
        assert task.result is not None
        assert task.result.error == "executor blew up"
        assert runner._gate.held(Lane.BACKGROUND) == 0

    @pytest.mark.asyncio
    async def test_cancelled_error_marks_task_failed_and_releases_permit(self) -> None:
        async def cancels(_request: TaskCreate) -> ConductorOutput:
            raise asyncio.CancelledError

        queue = TaskQueue()
        runner = TaskRunner(queue, cancels)
        runner._gate = LaneGate(4, live_reserved=2, background_reserved=1)
        await runner._gate.acquire(Lane.BACKGROUND)
        task_id = await make_task(queue)
        await runner._run_with_permit(task_id, Lane.BACKGROUND)
        task = queue.get(task_id)
        assert task is not None
        assert task.status == TaskStatus.FAILED
        assert task.result is not None
        assert task.result.error == "Task cancelled during shutdown"
        assert runner._gate.held(Lane.BACKGROUND) == 0


class TestEmitProgressWebhook:
    @pytest.mark.asyncio
    async def test_no_webhook_returns_immediately(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor)
        await runner._emit_progress_webhook("nonexistent")

        assert runner._progress_webhook is None

    @pytest.mark.asyncio
    async def test_missing_task_returns_without_notifying(self) -> None:
        queue = TaskQueue()
        webhook = FakeWebhook()
        runner = TaskRunner(queue, success_executor, progress_webhook=webhook)
        await runner._emit_progress_webhook("nonexistent")
        assert webhook.notified == []

    @pytest.mark.asyncio
    async def test_notifies_webhook_with_existing_task(self) -> None:
        queue = TaskQueue()
        webhook = FakeWebhook()
        runner = TaskRunner(queue, success_executor, progress_webhook=webhook)
        task_id = await make_task(queue)
        await runner._emit_progress_webhook(task_id)
        assert len(webhook.notified) == 1

    @pytest.mark.asyncio
    async def test_webhook_failure_is_swallowed(self) -> None:
        queue = TaskQueue()
        webhook = FakeWebhook(fail=True)
        runner = TaskRunner(queue, success_executor, progress_webhook=webhook)
        task_id = await make_task(queue)
        await runner._emit_progress_webhook(task_id)

        assert webhook.notified == []


class TestExecuteTask:
    @pytest.mark.asyncio
    async def test_missing_task_returns_early(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor)
        task_id = await make_task(queue)
        await runner._execute_task("nonexistent")

        task = queue.get(task_id)
        assert task is not None
        assert task.status == TaskStatus.QUEUED

    @pytest.mark.asyncio
    async def test_success_path_sets_completed_with_files_changed(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor)
        task_id = await make_task(queue)
        await runner._execute_task(task_id)
        task = queue.get(task_id)
        assert task is not None
        assert task.status == TaskStatus.COMPLETED
        assert task.result == TaskResult(files_changed=["a.py"])

    @pytest.mark.asyncio
    async def test_success_with_no_code_defaults_files_changed_empty(self) -> None:
        async def success_no_code(_request: TaskCreate) -> ConductorOutput:
            return ConductorOutput(success=True, code=None, final_answer="done")

        queue = TaskQueue()
        runner = TaskRunner(queue, success_no_code)
        task_id = await make_task(queue)
        await runner._execute_task(task_id)
        task = queue.get(task_id)
        assert task is not None
        assert task.result is not None
        assert task.result.files_changed == []

    @pytest.mark.asyncio
    async def test_failure_path_sets_failed_with_final_answer_as_error(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, failure_executor)
        task_id = await make_task(queue)
        await runner._execute_task(task_id)
        task = queue.get(task_id)
        assert task is not None
        assert task.status == TaskStatus.FAILED
        assert task.result is not None
        assert task.result.error == "boom"


class TestLaneReservation:
    """ADR-010's acceptance criteria. These build the gate the way `start()`
    does rather than running the dispatcher, so they assert admission policy
    without depending on worker-loop timing."""

    def _gate_for(self, runner: TaskRunner) -> LaneGate:
        return LaneGate(
            runner._max_workers,
            live_reserved=runner._live_slots,
            background_reserved=runner._background_slots,
        )

    @pytest.mark.asyncio
    async def test_live_task_runs_when_background_pool_is_full(self) -> None:
        runner = TaskRunner(TaskQueue(), success_executor, max_workers=4)
        gate = self._gate_for(runner)
        # Defaults are live=2, background=1, so exactly one permit is shared:
        # background's floor plus that shared permit saturates everything it
        # is allowed to touch.
        saturating = runner._background_slots + (
            runner._max_workers - runner._live_slots - runner._background_slots
        )
        for _ in range(saturating):
            await gate.acquire(Lane.BACKGROUND, "P5")
        assert gate.stats()["shared_free"] == 0
        with pytest.raises(TimeoutError):  # background genuinely cannot take more
            await asyncio.wait_for(gate.acquire(Lane.BACKGROUND, "P5"), timeout=0.05)
        # The reserved slot is what makes this succeed rather than block.
        await asyncio.wait_for(gate.acquire(Lane.LIVE, "P0"), timeout=0.5)
        assert gate.held(Lane.LIVE) == 1

    @pytest.mark.asyncio
    async def test_defaults_shrink_rather_than_breaking_small_pools(self) -> None:
        """A runner predating lanes (max_workers=1 or 2) must still construct."""
        for mw in (1, 2, 3, 8):
            runner = TaskRunner(TaskQueue(), success_executor, max_workers=mw)
            assert runner._live_slots + runner._background_slots <= mw
            self._gate_for(runner)  # must not raise

    @pytest.mark.asyncio
    async def test_explicit_floors_are_validated_not_clamped(self) -> None:
        """Only defaults adapt. Silently shrinking an operator's explicit floor
        would make the guarantee they asked for quietly untrue."""
        runner = TaskRunner(
            TaskQueue(), success_executor, max_workers=2, live_slots=2, background_slots=2
        )
        with pytest.raises(ValueError, match="exceed total"):
            self._gate_for(runner)

    @pytest.mark.asyncio
    async def test_task_lane_and_tier_drive_admission(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor, max_workers=4)
        response = await queue.submit(
            TaskCreate(description="interactive", lane=Lane.LIVE, priority_tier="P0")
        )
        assert runner._schedule_of(response.task_id) == (Lane.LIVE, "P0")

    @pytest.mark.asyncio
    async def test_lane_survives_the_queue_round_trip(self) -> None:
        """The label has to be stored, not just accepted. Before TaskResponse
        carried these fields, submit() dropped them and every task reached the
        dispatcher as BACKGROUND/P2 regardless of what the caller asked for."""
        queue = TaskQueue()
        response = await queue.submit(
            TaskCreate(description="interactive", lane=Lane.LIVE, priority_tier="P1")
        )
        stored = queue.get(response.task_id)
        assert stored is not None
        assert (stored.lane, stored.priority_tier) == (Lane.LIVE, "P1")

    @pytest.mark.asyncio
    async def test_default_task_is_background_p2(self) -> None:
        queue = TaskQueue()
        runner = TaskRunner(queue, success_executor)
        response = await queue.submit(TaskCreate(description="batch"))
        assert runner._schedule_of(response.task_id) == (Lane.BACKGROUND, "P2")

    @pytest.mark.asyncio
    async def test_missing_task_still_yields_a_releasable_lane(self) -> None:
        """A task removed between dequeue and lookup must not leave the
        dispatcher without a lane to release against."""
        runner = TaskRunner(TaskQueue(), success_executor)
        assert runner._schedule_of("does-not-exist") == (Lane.BACKGROUND, "P2")


class TestDispatcherDoesNotHeadOfLineBlock:
    """The dispatcher used to `await gate.acquire(...)` inline, which meant the
    single loop blocked on whatever was at the head of the FIFO. A later
    LIVE/P0 task could not overtake it even with LIVE reservations sitting
    free, and the gate never held more than one waiter, so its tier heap had
    nothing to order. These assert the behaviour the lanes exist to provide.
    """

    @pytest.mark.asyncio
    async def test_live_task_overtakes_a_blocked_background_queue(self) -> None:
        started: list[str] = []
        release = asyncio.Event()

        async def slow_executor(request: TaskCreate) -> ConductorOutput:
            started.append(request.description)
            if request.description.startswith("bg"):
                await release.wait()
            return ConductorOutput(success=True, final_answer="ok")

        queue = TaskQueue()
        runner = TaskRunner(queue, slow_executor, max_workers=4)
        await runner.start()
        try:
            # Saturate everything BACKGROUND is allowed to touch (floor +
            # shared), then queue one more that cannot be admitted.
            for i in range(3):
                await queue.submit(TaskCreate(description=f"bg{i}"))
            await asyncio.sleep(0.15)
            await queue.submit(TaskCreate(description="live", lane=Lane.LIVE, priority_tier="P0"))
            # The LIVE task must start on its reserved floor while the extra
            # BACKGROUND task is still waiting.
            for _ in range(50):
                if "live" in started:
                    break
                await asyncio.sleep(0.02)
            assert "live" in started, f"LIVE never started; started={started}"
        finally:
            release.set()
            await runner.stop(drain_timeout=2.0)

    @pytest.mark.asyncio
    async def test_queued_tasks_become_concurrent_waiters_on_the_gate(self) -> None:
        """Tier ordering can only work if more than one task waits at once."""
        release = asyncio.Event()

        async def blocking_executor(_request: TaskCreate) -> ConductorOutput:
            await release.wait()
            return ConductorOutput(success=True, final_answer="ok")

        queue = TaskQueue()
        runner = TaskRunner(queue, blocking_executor, max_workers=4)
        await runner.start()
        try:
            for i in range(10):
                await queue.submit(TaskCreate(description=f"t{i}"))
            await asyncio.sleep(0.25)
            assert runner._gate is not None
            waiting = runner._gate.stats()["waiting"]
            assert waiting > 1, f"expected several concurrent waiters, got {waiting}"
        finally:
            release.set()
            await runner.stop(drain_timeout=2.0)


class TestTaskRunnerMutationHardening:
    async def _assert_work_webhook_and_claim_lost(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # _execute_work routing for all 3 combinations of (attempts, run_id)
        exec_calls: list[str] = []
        attempt_calls: list[str] = []

        async def _spy_exec(req: TaskCreate) -> ConductorOutput:
            exec_calls.append(req.user_id or "")
            return ConductorOutput(success=True, final_answer="ok")

        class _SpyAttempts:
            async def execute(self, run_id: str, req: TaskCreate, fn: object) -> ConductorOutput:
                attempt_calls.append(run_id)
                return ConductorOutput(success=True, final_answer="ok")

        req_sample = TaskCreate(description="d", user_id="u-42")
        r_no_att = TaskRunner(TaskQueue(), _spy_exec, attempts=None)
        await r_no_att._execute_work("run-1", req_sample)
        assert exec_calls == ["u-42"] and attempt_calls == []

        r_att = TaskRunner(TaskQueue(), _spy_exec, attempts=_SpyAttempts())  # type: ignore[arg-type]
        await r_att._execute_work(None, req_sample)
        assert len(exec_calls) == 2 and attempt_calls == []
        await r_att._execute_work("run-99", req_sample)
        assert attempt_calls == ["run-99"]

        # _emit_progress_webhook logs exc_info=True on failure
        debug_calls: list[dict[str, object]] = []

        async def _rec_adebug(*args: object, **kwargs: object) -> None:
            debug_calls.append(kwargs)

        monkeypatch.setattr(runner_mod.logger, "adebug", _rec_adebug)

        class _BoomWebhook:
            async def notify(self, payload: object) -> None:
                raise RuntimeError("hook down")

            async def aclose(self) -> None:
                return None

        q_wh = TaskQueue()
        tid_wh = (await q_wh.submit(TaskCreate(description="wh", user_id="u-77"))).task_id
        r_wh = TaskRunner(q_wh, _spy_exec, progress_webhook=_BoomWebhook())  # type: ignore[arg-type]
        await r_wh._emit_progress_webhook(tid_wh)
        assert debug_calls[-1]["exc_info"] is True

        # _execute_task forwards non-empty user_id and does NOT abandon receipt on normal success
        abandoned: list[str] = []
        monkeypatch.setattr(q_wh, "abandon_local_receipt", lambda tid: abandoned.append(tid))
        exec_calls.clear()
        await r_wh._execute_task(tid_wh)
        assert exec_calls == ["u-77"]
        assert abandoned == []

        # ConsumerClaimLost sets claim_lost=True, skips _settle_outcome, and abandons local receipt
        q_cl = TaskQueue()
        tid_cl = (await q_cl.submit(TaskCreate(description="lost"))).task_id
        abandoned_cl: list[str] = []
        monkeypatch.setattr(q_cl, "abandon_local_receipt", lambda tid: abandoned_cl.append(tid))

        async def _lose_claim(_req: TaskCreate) -> ConductorOutput:
            raise ConsumerClaimLost("taken by peer")

        r_cl = TaskRunner(q_cl, _lose_claim)
        await r_cl._execute_task(tid_cl)
        assert abandoned_cl == [tid_cl]

    @pytest.mark.asyncio
    async def test_defaults_slot_math_lifecycle_settle_work_webhook_and_claim_lost(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert runner_mod.DEFAULT_MAX_WORKERS == 4
        assert runner_mod.DEFAULT_LIVE_SLOTS == 2
        assert runner_mod.DEFAULT_BACKGROUND_SLOTS == 1
        assert runner_mod.CANCELLED_SETTLE_TIMEOUT == 5.0
        assert inspect.signature(TaskRunner.stop).parameters["drain_timeout"].default == 30.0
        assert inspect.signature(TaskRunner.drain).parameters["timeout"].default == 30

        q = TaskQueue()
        r0 = TaskRunner(q, success_executor, max_workers=0)
        assert r0._running is False
        assert r0._draining is False
        assert r0._live_slots == 0
        assert r0._background_slots == 0

        # Slot math killing L80 (-2, >> 1) and L87 (-1, +, &, |, ^, <<, *, >>)
        r3 = TaskRunner(q, success_executor, max_workers=3)
        assert r3._live_slots == 2
        assert r3._background_slots == 0
        assert TaskRunner(q, success_executor, max_workers=3, live_slots=3)._background_slots == 0
        assert TaskRunner(q, success_executor, max_workers=3, live_slots=5)._background_slots == 0
        assert TaskRunner(q, success_executor, max_workers=4, live_slots=2)._background_slots == 1

        # stop() and drain() work when never started (_worker_task is None)
        await r0.stop(drain_timeout=0.1)
        await r0.drain(timeout=1)

        # drain() sets _draining=True while draining and cancels _worker_task
        draining_observed: list[bool] = []
        r_drain = TaskRunner(TaskQueue(), success_executor, max_workers=2)

        async def _observe_drain() -> None:
            draining_observed.append(r_drain._draining)

        await r_drain.start()
        active_task = asyncio.create_task(_observe_drain())
        r_drain._active_tasks.add(active_task)
        worker_task = r_drain._worker_task
        assert worker_task is not None
        await r_drain.drain(timeout=1)
        assert draining_observed == [True]
        assert r_drain._draining is False
        assert worker_task.done()

        # _dispatcher_loop breaks on CancelledError even while _running is True
        r_loop = TaskRunner(TaskQueue(), success_executor, max_workers=2)
        r_loop._running = True

        async def _raise_cancel() -> str:
            raise asyncio.CancelledError

        monkeypatch.setattr(r_loop._queue, "next_task", _raise_cancel)
        await asyncio.wait_for(r_loop._dispatcher_loop(), timeout=1.0)

        # _admit_and_run returns cleanly on CancelledError during acquire (does not re-raise)
        r_admit = TaskRunner(TaskQueue(), success_executor, max_workers=1)
        r_admit._gate = LaneGate(1, live_reserved=0, background_reserved=0)
        await r_admit._gate.acquire(Lane.BACKGROUND, "P2")
        admit_task = asyncio.create_task(r_admit._admit_and_run("t1", Lane.BACKGROUND, "P2"))
        await asyncio.sleep(0.02)
        admit_task.cancel()
        assert await asyncio.wait_for(admit_task, timeout=1.0) is None
        r_admit._gate.release(Lane.BACKGROUND)

        # _settle_cancelled logs count=1 when 1 stuck task times out, and does NOT warn when 0 stuck
        warns: list[tuple[tuple[object, ...], dict[str, object]]] = []

        async def _rec_awarning(*args: object, **kwargs: object) -> None:
            warns.append((args, kwargs))

        monkeypatch.setattr(runner_mod.logger, "awarning", _rec_awarning)
        monkeypatch.setattr(runner_mod, "CANCELLED_SETTLE_TIMEOUT", 0.02)
        done_fast = asyncio.create_task(asyncio.sleep(10))
        await r0._settle_cancelled({done_fast})
        assert warns == []

        release_stuck = asyncio.Event()

        async def _ignore_cancel() -> None:
            while not release_stuck.is_set():
                try:
                    await asyncio.sleep(5)
                except asyncio.CancelledError:
                    if release_stuck.is_set():
                        return

        stuck_task = asyncio.create_task(_ignore_cancel())
        await asyncio.sleep(0.01)
        await r0._settle_cancelled({stuck_task})
        release_stuck.set()
        stuck_task.cancel()
        with contextlib.suppress(BaseException):
            await stuck_task
        assert len(warns) == 1
        assert warns[0][0] == ("task_cancellation_did_not_settle",)
        assert warns[0][1] == {"count": 1}

        # _execute_work routing for all 3 combinations of (attempts, run_id)
        exec_calls: list[str] = []
        attempt_calls: list[str] = []

        async def _spy_exec(req: TaskCreate) -> ConductorOutput:
            exec_calls.append(req.user_id or "")
            return ConductorOutput(success=True, final_answer="ok")

        class _SpyAttempts:
            async def execute(self, run_id: str, req: TaskCreate, fn: object) -> ConductorOutput:
                attempt_calls.append(run_id)
                return ConductorOutput(success=True, final_answer="ok")

        req_sample = TaskCreate(description="d", user_id="u-42")
        r_no_att = TaskRunner(TaskQueue(), _spy_exec, attempts=None)
        await r_no_att._execute_work("run-1", req_sample)
        assert exec_calls == ["u-42"] and attempt_calls == []

        r_att = TaskRunner(TaskQueue(), _spy_exec, attempts=_SpyAttempts())  # type: ignore[arg-type]
        await r_att._execute_work(None, req_sample)
        assert len(exec_calls) == 2 and attempt_calls == []
        await r_att._execute_work("run-99", req_sample)
        assert attempt_calls == ["run-99"]

        # _emit_progress_webhook logs exc_info=True on failure
        debug_calls: list[dict[str, object]] = []

        async def _rec_adebug(*args: object, **kwargs: object) -> None:
            debug_calls.append(kwargs)

        monkeypatch.setattr(runner_mod.logger, "adebug", _rec_adebug)

        class _BoomWebhook:
            async def notify(self, payload: object) -> None:
                raise RuntimeError("hook down")

            async def aclose(self) -> None:
                return None

        q_wh = TaskQueue()
        tid_wh = (await q_wh.submit(TaskCreate(description="wh", user_id="u-77"))).task_id
        r_wh = TaskRunner(q_wh, _spy_exec, progress_webhook=_BoomWebhook())  # type: ignore[arg-type]
        await r_wh._emit_progress_webhook(tid_wh)
        assert debug_calls[-1]["exc_info"] is True

        # _execute_task forwards non-empty user_id and does NOT abandon receipt on normal success
        abandoned: list[str] = []
        monkeypatch.setattr(q_wh, "abandon_local_receipt", lambda tid: abandoned.append(tid))
        exec_calls.clear()
        await r_wh._execute_task(tid_wh)
        assert exec_calls == ["u-77"]
        assert abandoned == []

        # ConsumerClaimLost sets claim_lost=True, skips _settle_outcome, and abandons local receipt
        q_cl = TaskQueue()
        tid_cl = (await q_cl.submit(TaskCreate(description="lost"))).task_id
        abandoned_cl: list[str] = []
        monkeypatch.setattr(q_cl, "abandon_local_receipt", lambda tid: abandoned_cl.append(tid))

        async def _lose_claim(_req: TaskCreate) -> ConductorOutput:
            raise ConsumerClaimLost("taken by peer")

        r_cl = TaskRunner(q_cl, _lose_claim)
        await r_cl._execute_task(tid_cl)
        assert abandoned_cl == [tid_cl]
