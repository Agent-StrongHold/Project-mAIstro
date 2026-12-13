"""CanvasJobRunner — claim/retry mechanics projected over canonical execution.

The Canvas store still owns queue claims, worker leases, retry budget, and the
user-facing GenerationJobRecord receipt. Physical provider work is delegated to
CanvasExecutor, which records it as canonical Attempts. This runner therefore
must never terminalize the receipt without reconciling the canonical Run first.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from maistro_canvas.canvas.retry_policy import (
    DEFAULT_RETRY_BACKOFF,
    PERMANENT_FAILURE_CLASSES,
    RetryBackoff,
    classify_failure,
)

if TYPE_CHECKING:
    from maistro_canvas.canvas.executor import CanvasExecutor
    from maistro_canvas.protocols import CanvasJobStore
    from maistro_canvas.types import GenerationJobRecord

logger = logging.getLogger("maistro.canvas.runner")

#: Receipt/Run error for a job whose worker lease expired at its retry ceiling.
#: Preclassified (Codex #1535): worker loss is not a provider failure, and the
#: generic sanitiser would otherwise report it as one.
LEASE_EXPIRED_MESSAGE = "Generation failed: canvas worker lease expired before the job completed."


class CanvasJobRunner:
    """Background job runner with atomic claim, lease reaping, and bounded retries."""

    def __init__(
        self,
        *,
        store: CanvasJobStore,
        executor: CanvasExecutor,
        worker_id: str = "canvas-worker-1",
        lease_seconds: int = 300,
        poll_interval: float = 1.0,
        reap_interval: float = 30.0,
        max_execution_seconds: float = 1800.0,
        retry_backoff: RetryBackoff = DEFAULT_RETRY_BACKOFF,
        concurrency: int = 1,
    ) -> None:
        if max_execution_seconds <= 0:
            raise ValueError("max_execution_seconds must be positive")
        if concurrency < 1:
            raise ValueError("concurrency must be at least 1")
        self._store = store
        self._executor = executor
        self._worker_id = worker_id
        self._lease_seconds = lease_seconds
        self._poll_interval = poll_interval
        self._reap_interval = reap_interval
        self._max_execution_seconds = max_execution_seconds
        self._retry_backoff = retry_backoff
        self._concurrency = concurrency
        self._running = False

    async def start(self) -> None:
        """Run the poll loop until stop() is called.

        With ``concurrency > 1`` up to that many claimed jobs execute
        concurrently, so independent ready jobs (unrelated artifact branches)
        progress in parallel where the queue allows it (#93). Each concurrent
        unit is the same fenced ``tick_once``: claims stay atomic (one
        ``claim_next_pending`` per unit, each pinning its own attempt
        generation), and every terminal write fences on the exact claim it
        belongs to, so two units can never double-process one physical job.

        ``stop()`` stops *claiming* and then drains in-flight jobs before this
        coroutine returns; if the caller cannot wait (the composition layer's
        bounded shutdown cancels this task at its grace deadline), the
        ``CancelledError`` path cancels the in-flight ticks too — mirroring
        the serial design, where cancellation lands inside the one in-flight
        tick rather than leaving orphaned provider work running past shutdown.
        """
        self._running = True
        logger.info(
            "canvas_runner_started worker=%s concurrency=%d",
            self._worker_id,
            self._concurrency,
        )
        in_flight: set[asyncio.Task[bool]] = set()
        reap_counter = 0.0
        try:
            while self._running or in_flight:
                if not self._running:
                    # Draining after stop(): wait for claimed jobs to finish.
                    await self._drain_one_round(in_flight)
                    continue
                # Retire finished units first so their slots free up and no
                # exception sits unretrieved.
                self._retire_finished(in_flight)
                self._fill_free_slots(in_flight)
                reap_counter = await self._reap_periodically(reap_counter)
                await asyncio.sleep(self._poll_interval)
        except asyncio.CancelledError:
            # Bounded shutdown (bind_canvas_runner_lifecycle) cancelled this
            # loop at its grace deadline. Cancel the in-flight ticks as well:
            # leaving them running would keep executing provider work after
            # the service was told to stop, and the canonical adapter records
            # the cancellation like it does for the serial design.
            self._running = False
            await self._cancel_in_flight(in_flight)
            raise
        finally:
            self._running = False

    async def _drain_one_round(self, in_flight: set[asyncio.Task[bool]]) -> None:
        """Wait for one claimed job to finish while draining after stop()."""
        done, _pending = await asyncio.wait(in_flight, return_when=asyncio.FIRST_COMPLETED)
        in_flight.difference_update(done)
        for task in done:
            self._consume_tick(task)

    def _retire_finished(self, in_flight: set[asyncio.Task[bool]]) -> None:
        """Consume finished tick outcomes so their slots free up cleanly."""
        finished = {task for task in in_flight if task.done()}
        in_flight.difference_update(finished)
        for task in finished:
            self._consume_tick(task)

    def _fill_free_slots(self, in_flight: set[asyncio.Task[bool]]) -> None:
        """Top the in-flight set back up to the configured concurrency."""
        while len(in_flight) < self._concurrency:
            in_flight.add(asyncio.create_task(self.tick_once()))

    async def _reap_periodically(self, reap_counter: float) -> float:
        """Run the lease reaper once per reap interval; return the new counter."""
        reap_counter += self._poll_interval
        if reap_counter < self._reap_interval:
            return reap_counter
        try:
            await self.reap_once()
        except Exception:
            logger.exception("canvas_runner_reap_error")
        return 0.0

    @staticmethod
    async def _cancel_in_flight(in_flight: set[asyncio.Task[bool]]) -> None:
        """Cancel every in-flight tick and wait for the cancellations to land."""
        for task in in_flight:
            task.cancel()
        await asyncio.gather(*in_flight, return_exceptions=True)

    @staticmethod
    def _consume_tick(task: asyncio.Task[bool]) -> None:
        """Retrieve one finished tick's outcome; log unexpected failures."""
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("canvas_runner_tick_error", exc_info=exc)

    def stop(self) -> None:
        self._running = False

    async def reap_once(self) -> list[GenerationJobRecord]:
        """Reap expired Canvas leases and reconcile exhausted jobs canonically.

        ``reap_expired_leases`` only requeues candidates with retry budget
        left (returned already ``pending``); a candidate at its retry
        ceiling comes back still ``running`` — its stale lease holder
        cleared, but not yet terminal — specifically so this method decides
        when it becomes ``failed``: only after canonical reconciliation
        (``fail_job_execution``) has actually run and returned. If that call
        raises, or this worker dies before the follow-up ``update_job``
        commits, the row stays ``running`` with its already-expired lease
        and is picked up again on the next sweep — it never silently
        diverges from its canonical Run/NodeRun/Attempt.

        The terminal write is a compare-and-set on ``running`` at the reaped
        claim generation: a user cancellation can land while
        ``fail_job_execution`` runs, and its ``cancelled`` receipt (matching an
        already-cancelled canonical Run) must not be overwritten as
        ``failed`` (Codex #1535). The same fence covers the wider #2820
        window: a cancel whose canonical leg already committed while its
        receipt write had not landed is projected onto the receipt inside
        ``fail_job_execution`` itself, so this worker's FAILED write is
        refused behind that projection and the returned record is re-read to
        report the winning terminal state rather than the stale one.
        """
        from maistro_canvas.canvas.executor import PreclassifiedJobFailure
        from maistro_canvas.types import JobLeaseLostError, JobStatus

        reaped: list[GenerationJobRecord] = await self._store.reap_expired_leases()
        terminal_failure = getattr(self._executor, "fail_job_execution", None)
        for index, job in enumerate(reaped):
            if job.status != JobStatus.RUNNING:
                continue
            error = PreclassifiedJobFailure(LEASE_EXPIRED_MESSAGE)
            if terminal_failure is not None:
                job.error_message = await terminal_failure(job, error)
            else:
                # Compatibility for runner-focused test doubles whose executor
                # predates the canonical adapter and has no reconciliation to run.
                job.error_message = str(error)
            job.status = JobStatus.FAILED
            job.completed_at = job.completed_at or datetime.now(UTC)
            job.leased_by = None
            job.lease_expires_at = None
            # Scope rides the receipt (#857): the reaper reconciles the
            # job under the org it was admitted in, never a global one.
            try:
                await self._store.update_job(
                    job,
                    org_id=job.org_id,
                    expected_status=JobStatus.RUNNING,
                    expected_attempts=job.attempts,
                )
            except JobLeaseLostError:
                logger.warning(
                    "canvas_reap_terminal_superseded job=%s; a concurrent terminal write won",
                    job.id,
                )
                # The receipt follows the canonical winner, not this stale
                # failure disposition: report the row that actually won.
                superseded = await self._store.get_job(job.id, org_id=job.org_id)
                if superseded is not None:
                    reaped[index] = superseded
        return reaped

    async def tick_once(self) -> bool:
        """Claim and execute one job. Returns True if work was done."""
        from maistro_canvas.types import JobLeaseLostError, JobStatus

        # A real CanvasExecutor exposes this flag. Refuse before taking a lease
        # when production composition forgot the canonical binding: claiming
        # first would make an unavailable execution path look like worker loss.
        # Runner-focused test doubles predate the adapter and intentionally omit
        # the attribute, so None preserves their narrow claim/retry contract.
        if getattr(self._executor, "canonical_enabled", None) is False:
            raise RuntimeError(
                "CanvasJobRunner requires canonical execution binding before claiming provider work"
            )

        # Reconciliation precedes claiming. A process can die after canonical
        # admission and before the Canvas receipt insert; the canonical Run is
        # the durable recovery owner and recreates that receipt here.
        reconcile = getattr(self._executor, "reconcile_admissions", None)
        if reconcile is not None:
            await reconcile()

        job = await self._store.claim_next_pending(self._worker_id, self._lease_seconds)
        if job is None:
            return False
        claimed_attempt = job.attempts

        logger.info(
            "canvas_job_claimed job=%s worker=%s attempt=%d", job.id, self._worker_id, job.attempts
        )

        try:
            await self._execute_claimed_with_lease_renewal(job)
            job.status = JobStatus.DONE
            job.completed_at = datetime.now(UTC)
            job.next_retry_at = None
            job.leased_by = None
            job.lease_expires_at = None
        except Exception as exc:
            logger.warning("canvas_job_failed job=%s error=%s", job.id, str(exc)[:200])
            failure_class = classify_failure(exc)
            if job.attempts < job.max_attempts and failure_class not in PERMANENT_FAILURE_CLASSES:
                # The canonical Attempt has already failed and parked its
                # NodeRun. Requeueing is a Canvas retry-policy decision; the
                # next claim calls retry_node under that same NodeRun. The
                # requeue carries the shared backoff schedule on the durable
                # row (#398): ``claim_next_pending`` refuses the receipt until
                # ``next_retry_at``, so a failing job cannot hammer the
                # provider in a tight claim loop. A zero delay means no gate:
                # NULL, never now-plus-epsilon that the claim's ``<= now()``
                # would then refuse.
                job.status = JobStatus.PENDING
                delay = self._retry_backoff.delay_for_attempt(job.attempts)
                job.next_retry_at = (
                    datetime.now(UTC) + timedelta(seconds=delay) if delay > 0 else None
                )
                job.leased_by = None
                job.lease_expires_at = None
            else:
                # Two ways here, one terminal write: the retry ceiling is
                # exhausted, or the failure class is permanent (a poison job —
                # an auth fault can never succeed, so spending the remaining
                # budget would only delay the same receipt reaching FAILED).
                if failure_class in PERMANENT_FAILURE_CLASSES:
                    logger.warning(
                        "canvas_job_poison_failure job=%s class=%s; terminalizing without"
                        " further retries",
                        job.id,
                        failure_class.name,
                    )
                terminal_failure = getattr(self._executor, "fail_job_execution", None)
                if terminal_failure is not None:
                    job.error_message = await terminal_failure(job, exc)
                else:
                    # Compatibility for runner-focused test doubles. The real
                    # CanvasExecutor always provides fail_job_execution and
                    # sanitizes before the domain receipt becomes terminal.
                    job.error_message = f"Generation failed: {str(exc)[:500]}"
                job.status = JobStatus.FAILED
                job.completed_at = datetime.now(UTC)
                job.next_retry_at = None
                job.leased_by = None
                job.lease_expires_at = None

        # Fence on this exact claim: the worker id alone is reusable (every
        # production instance defaults to the same id), so the claim's
        # attempt number pins the generation, and ``running`` refuses to
        # replace a cancellation that landed while the provider call ran.
        try:
            await self._store.update_job(
                job,
                org_id=job.org_id,
                expected_leased_by=self._worker_id,
                expected_attempts=claimed_attempt,
                expected_status=JobStatus.RUNNING,
            )
        except JobLeaseLostError:
            # The lease expired and was reaped (another claim — possibly under
            # this same worker id — may now hold it, or a retry is pending),
            # or the receipt was cancelled, before this completion write
            # landed. This worker's result is stale; discard it rather than
            # clobber whatever the newer writer has since written.
            logger.warning(
                "canvas_job_lease_reclaimed job=%s worker=%s; discarding stale completion",
                job.id,
                self._worker_id,
            )
        return True

    async def _execute_claimed_with_lease_renewal(self, job: GenerationJobRecord) -> None:
        """Run one claimed job while periodically renewing its lease.

        Provider calls (image generation) can outlast a single
        ``lease_seconds`` window. Without a heartbeat, `reap_expired_leases`
        would treat this worker as dead partway through and let another
        worker reclaim and re-execute the same job while the original
        provider call is still in flight — canonical Attempt fencing guards
        the Run/NodeRun/Attempt records but cannot cancel an in-flight
        external provider request, so this risks a duplicate paid
        generation. A store without `renew_lease` (a narrow test double
        predating it) simply gets no heartbeat, matching prior behavior.

        Renewal is bounded (Codex #1535): the lease is renewed only for
        ``max_execution_seconds``, then left to expire so the reaper can
        recover a job whose call never returns. The runner does not cancel
        the call itself -- cancelling the awaiting task would be recorded
        canonically as a *requested* cancellation that terminalizes the Run
        (Codex #1560). The deadline that ends the call is the executor's
        ``execution_timeout_s``, enforced by the canonical Runtime as a
        retryable timeout; composition gives both the same value.
        """
        renew = getattr(self._store, "renew_lease", None)
        if renew is None:
            await self._executor._execute_claimed(job)
            return

        interval = max(1.0, self._lease_seconds / 3)
        claimed_attempt = job.attempts
        loop = asyncio.get_running_loop()
        renew_until = loop.time() + self._max_execution_seconds

        async def _heartbeat() -> None:
            while True:
                await asyncio.sleep(interval)
                if loop.time() >= renew_until:
                    logger.error(
                        "canvas_lease_renewal_stopped job=%s limit=%ss; lease left to expire",
                        job.id,
                        self._max_execution_seconds,
                    )
                    return
                try:
                    await renew(
                        job.id,
                        self._worker_id,
                        self._lease_seconds,
                        expected_attempts=claimed_attempt,
                    )
                except Exception:
                    logger.exception("canvas_lease_renew_error job=%s", job.id)

        heartbeat = asyncio.create_task(_heartbeat())
        try:
            await self._executor._execute_claimed(job)
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat
