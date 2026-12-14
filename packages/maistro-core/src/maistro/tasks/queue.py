"""In-memory task queue with best-effort TaskRecord persistence (ADR-018).

Live task state is held in memory. When a database is configured
(``get_async_session_factory()`` returns a factory), every mutation —
``submit()``, ``update_status()``, ``set_result()`` and ``update_progress()``
— upserts a ``TaskRecord`` row, fire-and-forget, so task execution never
fails because the database is unavailable. Writes for one task are chained so
they land in the order the state changed. With no database the queue behaves
exactly as before. Wired canonical Runs are the restart source (#1114); an
unwired queue remains intentionally in-memory. A restart re-enqueues queued
task Runs from the durable provenance payload committed at admission — the
same snapshot that carries the originating-principal evidence (#1057) — so
recovery never depends on a second handoff path the admission did not
already commit.

When an idempotency store is wired (#1176), ``submit()`` first claims stable
admission identity for the request — supplied or payload-derived key, scoped
to the principal and the effective Workspace and Project — so a retry
reconciles to the original admission instead of minting a second Run. The
claim store is the admission contract; the queue stays the receipt's home. See
:mod:`maistro.tasks.idempotency` for the window, scope and concurrency
semantics this thin integration relies on.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog

from maistro.constants import DESCRIPTION_LOG_PREVIEW_LEN
from maistro.memory.store import TaskRecord, get_async_session_factory
from maistro.observability.metrics import (
    active_tasks,
    tasks_completed_total,
    tasks_failed_total,
    tasks_submitted_total,
)
from maistro.runs.cancellation import CancellationDisposition, CancellationReceipt
from maistro.runs.model import RunStatus
from maistro.runs.sources import ADMISSION_SOURCE
from maistro.runs.task_kinds import resolve_direct_work
from maistro.security.task_policy import TaskAcceptancePolicy, TaskPolicyDenied
from maistro.tasks.admission import (
    TASK_ID_KEY,
    TASK_PAYLOAD_KEY,
    TASK_QUEUE_SOURCE,
    TaskAdmitter,
)
from maistro.tasks.idempotency import (
    DEFAULT_REPLAY_WINDOW,
    DERIVED_KEY_PREFIX,
    MAX_PENDING_POLLS,
    PENDING_POLL,
    TASK_SUBMIT_ACTION,
    AdmissionRecord,
    Ambiguous,
    Claimed,
    IdempotencyPendingTimeout,
    Replayed,
    TaskIdempotencyStore,
    admission_scope_key,
    from_epoch_us,
    normalize_idempotency_key,
    request_fingerprint,
)
from maistro.tasks.models import (
    TaskActorKind,
    TaskCreate,
    TaskProgress,
    TaskResponse,
    TaskResult,
    TaskStatus,
)
from maistro.tasks.pg_admission import (
    AdmissionAlreadyBound,
    AdmissionBound,
    AdmissionOutcome,
    AdmissionRowMissing,
    AdmissionRowReplaced,
    PgRootAdmissionCoordinator,
)
from maistro.tasks.status import can_transition

logger = structlog.get_logger()

#: Bounded re-claim rounds after an atomic admission found its row missing or
#: taken over (#1845). A successor's live claim is waited out inside
#: ``_claim_until_resolved``; this bounds only the row-changed-under-us
#: retries, which for an honest backend means a takeover race landed between
#: two of this caller's steps.
ADMISSION_REACQUIRE_ROUNDS = 4


def _build_unpublished_task(
    request: TaskCreate,
    *,
    task_id: str,
    created_at: datetime,
    user_id: str = "",
    service_principal_id: str | None = None,
    delegation_id: str | None = None,
    actor_kind: TaskActorKind = "user",
    idempotency_key: str | None = None,
) -> TaskResponse:
    """Build the queued receipt before canonical Run admission publishes it."""
    return TaskResponse(
        task_id=task_id,
        status=TaskStatus.QUEUED,
        description=request.description,
        workspace=request.workspace,
        user_id=user_id or request.user_id or "",
        service_principal_id=service_principal_id,
        delegation_id=delegation_id,
        actor_kind=actor_kind,
        task_type=request.task_type,
        agent_id=request.agent_id,
        capability=request.capability,
        program_context=request.program_context,
        branch=request.branch,
        constraints=list(request.constraints),
        tier=request.tier or 2,
        lane=request.lane,
        priority_tier=request.priority_tier,
        session_id=request.session_id,
        idempotency_key=idempotency_key,
        phase="queued",
        progress=TaskProgress(),
        created_at=created_at,
    )


def _record_values(task: TaskResponse) -> dict[str, Any]:
    """Snapshot the TaskRecord column values for one task, taken synchronously
    so the fire-and-forget write cannot race later in-memory mutation."""
    return {
        "id": task.task_id,
        "run_id": task.run_id,
        "user_id": task.user_id,
        "service_principal_id": task.service_principal_id,
        "delegation_id": task.delegation_id,
        "actor_kind": task.actor_kind,
        "status": task.status.value,
        "description": task.description,
        "workspace": task.workspace,
        "constraints": list(task.constraints),
        "branch": task.branch,
        "tier": task.tier,
        "phase": task.phase,
        "progress": task.progress.model_dump(mode="json") if task.progress else None,
        "result": task.result.model_dump(mode="json") if task.result else None,
        "task_type": task.task_type,
        "agent_id": task.agent_id,
        "capability": task.capability,
        "program_context": task.program_context,
        "lane": task.lane.value,
        "priority_tier": task.priority_tier,
        "session_id": task.session_id,
        "started_at": task.started_at,
        "completed_at": task.completed_at,
    }


async def _write_after(
    previous: asyncio.Task[None] | None, factory: Any, values: dict[str, Any]
) -> None:
    """Wait for this task's prior write, then upsert.

    Ordering is the point: without it the persisted row is last-writer-wins
    across concurrent sessions rather than last-state-wins.
    """
    if previous is not None and not previous.done():
        with contextlib.suppress(BaseException):
            await previous
    await _write_record(factory, values)


async def _write_record(factory: Any, values: dict[str, Any]) -> None:
    """Upsert one TaskRecord. Failures are logged and swallowed (ADR-018):
    persistence is best-effort and must never take task execution down.

    The session unwind is cancellation-atomic (#2876): once the write has
    unwound -- after a mid-statement cancellation or a failed merge --
    ``session.close()`` must run to completion even if this coroutine is
    cancelled again. SQLAlchemy's ``AsyncSession.__aexit__`` shields its close
    task but does not wait it out across a re-cancel, so a cancellation
    arriving during the unwind (the persistence drain re-cancelling an
    unsettled write at shutdown, or a teardown sweep hitting a task that is
    already unwinding) leaves that close task running unawaited; the sweep
    then cancels it mid-close and the pooled connection is abandoned. Its
    eventual garbage-collection termination is exactly what spawns asyncpg's
    unawaited ``Connection._cancel`` coroutine (#2876). The explicit
    ``__aenter__``/``__aexit__`` shape here replaces ``async with`` so the
    close is driven through that re-cancel window in every path.
    """
    try:
        session_cm = factory()
        session = await session_cm.__aenter__()
        try:
            await session.merge(TaskRecord(**values))
            await session.commit()
        except BaseException:
            await _close_session_across_recancels(session)
            raise
        await _close_session_across_recancels(session)
    except Exception as exc:
        logger.warning(
            "task_record_persist_failed",
            task_id=values.get("id"),
            error=str(exc),
        )


async def _close_session_across_recancels(session: Any) -> None:
    """Close a session so its pooled connection always reaches the pool.

    ``asyncio.shield`` alone is not enough: it protects the close task from
    the re-cancel, but the awaited shield still raises, and the close task
    would keep running unawaited for the next teardown sweep to cancel
    mid-close. This waits out re-cancels until the close itself finishes (or
    fails), so the connection is checked back in even when this coroutine is
    cancelled again while the close is in flight.
    """
    close_task = asyncio.ensure_future(session.close())
    try:
        while True:
            try:
                await asyncio.shield(close_task)
                return
            except asyncio.CancelledError:
                if close_task.done():
                    raise
                # This coroutine was re-cancelled, not the close; keep waiting
                # so the connection still reaches the pool.
    finally:
        if not close_task.done():
            close_task.cancel()


# Maximum number of tasks stored in memory before pruning terminal tasks
MAX_TASK_STORE_SIZE = 10_000
# Prune down to this size when limit is hit
PRUNE_TARGET = 8_000

# Terminal statuses that can be pruned
_TERMINAL = frozenset({TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED})

#: The receipt's terminal reading of each terminal Run status (#849). TIMED_OUT
#: is a canonical failure: the work did not finish, which is what the receipt
#: must say. This is projection, not lifecycle — a receipt reconciled from its
#: Run takes the Run's state verbatim rather than walking the task machine.
_TERMINAL_TASK_STATUS_BY_RUN: dict[RunStatus, TaskStatus] = {
    RunStatus.COMPLETED: TaskStatus.COMPLETED,
    RunStatus.FAILED: TaskStatus.FAILED,
    RunStatus.CANCELLED: TaskStatus.CANCELLED,
    RunStatus.TIMED_OUT: TaskStatus.FAILED,
}

#: How long `drain_persistence` waits for in-flight receipt writes before
#: cancelling them. Generous: these are single-row upserts, and shutdown only
#: reaches the drain after in-flight tasks have already been settled.
PERSIST_DRAIN_TIMEOUT = 10.0


@dataclass(frozen=True)
class TaskCancellationReceipt:
    """What a task cancellation proved, in the Run spine's own vocabulary.

    ``cancelled`` is the accept/refuse answer :meth:`TaskQueue.cancel_shared`
    already gave: the canonical Run is durably fenced CANCELLED. It is not, and
    with this field beside it can no longer be read as, "the provider stopped".
    ``disposition`` carries that separate fact so a task receipt agrees with
    the Run and Conductor receipts instead of implying more than it knows
    (#1242).

    ``disposition`` is typed ``CancellationDisposition`` rather than a
    status-shaped Literal on purpose: it names evidence, not a work state, and
    reusing the Run spine's enum is what keeps the three receipts in one
    vocabulary instead of three.
    """

    task_id: str
    cancelled: bool
    disposition: CancellationDisposition
    diagnosis: str
    run_id: str | None = None

    @property
    def stop_confirmed(self) -> bool:
        """True only when no physical try is left unaccounted for."""
        return self.disposition is CancellationDisposition.STOP_CONFIRMED


def _refusal_receipt(
    task_id: str, run_id: str | None, status: TaskStatus
) -> TaskCancellationReceipt:
    """A cancellation that was refused, reported with its actual winner.

    The route renders a 400 for these and never the disposition, so the
    vocabulary here exists for logs and for callers that read the receipt
    directly: a refusal is not a stop, and saying `COMPLETION_WON` is how the
    receipt avoids implying one.
    """
    return TaskCancellationReceipt(
        task_id=task_id,
        cancelled=False,
        disposition=CancellationDisposition.COMPLETION_WON,
        run_id=run_id,
        diagnosis=(
            f"the receipt was already {status.value} when cancellation arrived; a repeat "
            "cancellation is refused and no stop is claimed"
        ),
    )


def _unevidenced_receipt(
    task_id: str, run_id: str | None, cancelled: bool, *, dispatched: bool = False
) -> TaskCancellationReceipt:
    """The bool path's honest reading, for an admitter with no receipt member.

    A refusal is reported as the refusal it is. An acceptance with no canonical
    Run behind it stopped everything *only if the work never dispatched*: an
    admitter-less queue paired with a :class:`TaskRunner` still executes — the
    runner calls the injected executor directly — so a dispatched task's
    cancellation fenced the receipt without signalling that coroutine, and
    this says `UNCERTAIN` instead of claiming a stop nobody can prove.
    An acceptance *with* a Run is only the fence: the wired admitter cannot say
    what happened to the provider, so this says `UNCERTAIN` there too, rather
    than inheriting the confidence the older response implied.
    """
    if not cancelled:
        return TaskCancellationReceipt(
            task_id=task_id,
            cancelled=False,
            disposition=CancellationDisposition.COMPLETION_WON,
            run_id=run_id,
            diagnosis="the canonical Run refused cancellation; its own outcome is the winner",
        )
    if not run_id:
        if dispatched:
            # Direct-executor tier, work already running: terminalizing the
            # receipt is not a signal the executor ever received, so the one
            # honest answer is that the stop is unproven.
            return TaskCancellationReceipt(
                task_id=task_id,
                cancelled=True,
                disposition=CancellationDisposition.UNCERTAIN,
                run_id=None,
                diagnosis=(
                    "the receipt had no canonical Run behind it, but the runner was "
                    "already executing it directly and this cancellation never "
                    "signalled that executor, so the stop is not proven"
                ),
            )
        return TaskCancellationReceipt(
            task_id=task_id,
            cancelled=True,
            disposition=CancellationDisposition.STOP_CONFIRMED,
            run_id=None,
            diagnosis=(
                "the receipt had no canonical Run behind it, so no physical invocation "
                "existed to stop"
            ),
        )
    return TaskCancellationReceipt(
        task_id=task_id,
        cancelled=True,
        disposition=CancellationDisposition.UNCERTAIN,
        run_id=run_id,
        diagnosis=(
            "the wired admitter reports no physical cancellation evidence, so only the "
            "canonical fence is proven and the stop is uncertain"
        ),
    )


def _apply_status_effects(task: TaskResponse, status: TaskStatus) -> None:
    """Timestamps and queue counters for one committed receipt transition.

    The single source of the gauges' truth (#849): `update_status`'s ordinary
    path and the canonical-refusal reconciliation both go through here, so an
    exception before a later phase cannot leak a gauge — every route to a
    terminal receipt decrements `active_tasks` exactly once, because both
    routes are fenced by the task machine (or by the reconcile guard that the
    receipt is not already terminal).
    """
    if status is TaskStatus.PLANNING:
        task.started_at = datetime.now(UTC)
    elif status in _TERMINAL:
        task.completed_at = datetime.now(UTC)
        active_tasks.dec()
        if status is TaskStatus.COMPLETED:
            tasks_completed_total.inc()
        elif status is TaskStatus.FAILED:
            tasks_failed_total.inc()


def _receipt_result_for_run(run: Any, terminal: TaskStatus) -> TaskResult | None:
    """The receipt result projected from a terminal Run's own outcome.

    The Run is the execution identity and holds what actually happened: a
    completed Run's logical result (the task's `files_changed` shape), a
    failed or timed-out Run's error, a cancellation's absence of both. Used by
    both reconciliation routes so a recovered receipt answers `GET /tasks`
    with the same content the living receipt would have carried.
    """
    if terminal is TaskStatus.COMPLETED:
        result = run.result if isinstance(run.result, dict) else {}
        files = result.get("files_changed")
        return TaskResult(files_changed=list(files) if isinstance(files, list) else [])
    if run.error:
        return TaskResult(error=run.error)
    return None


def _receipt_owner_of_run(run: Any) -> str:
    """The originating principal a task Run's admission answers for.

    The same evidence admission committed (#1057): the provenance key when it
    is present, else the user_id inside the immutable task payload. Empty
    means the Run carries no principal claim — and under the fail-closed read
    rule an empty owner matches only a caller who scopes by empty, never one
    who names a principal.
    """
    owner = run.provenance.get("user_id")
    if isinstance(owner, str) and owner:
        return owner
    payload = run.provenance.get(TASK_PAYLOAD_KEY)
    if isinstance(payload, dict):
        owner = payload.get("user_id")
        if isinstance(owner, str):
            return owner
    return ""


def _project_run_onto_receipt(receipt: TaskResponse, run: Any) -> TaskResponse:
    """One shared-read receipt, reconciled against its canonical Run (#1690).

    A replica reading a receipt it never held in memory is reading a
    projection, so the Run — the execution truth — decides what it says:

    - A terminal Run wins outright, whatever the durable row claims. A row
      that says `completed` over a Run the execution identity failed must not
      resurrect a success nobody earned; the timestamps and result come from
      the Run, verbatim, exactly as recovery's reconciliation writes them.
    - A non-terminal Run caps the receipt at non-terminal. A row that claims a
      terminal outcome over a Run still executing is stale in the dangerous
      direction, so it is demoted — to `queued` while the Run is still queued,
      to `planning` once execution is known to have begun — and its result is
      dropped. A record's finer phase (`coding`, `reviewing`) survives when it
      does not contradict the Run; the owning replica's live receipt remains
      the phase carrier while work is in flight.
    - The receipt's `run_id` is pinned to the Run's. A shared read never
      mints, renames or second-guesses an execution identity.
    """
    terminal = _TERMINAL_TASK_STATUS_BY_RUN.get(run.status)
    if terminal is not None:
        return receipt.model_copy(
            update={
                "run_id": run.run_id,
                "status": terminal,
                "phase": terminal.value,
                "started_at": run.started_at or receipt.started_at,
                "completed_at": run.finished_at or receipt.completed_at,
                "result": _receipt_result_for_run(run, terminal),
            }
        )
    projected = receipt.model_copy(update={"run_id": run.run_id})
    if projected.status in _TERMINAL:
        # Stale terminal claim over live work: demote to what the Run knows.
        demoted = TaskStatus.QUEUED if run.status is RunStatus.QUEUED else TaskStatus.PLANNING
        projected = projected.model_copy(
            update={
                "status": demoted,
                "phase": demoted.value,
                "result": None,
                "completed_at": None,
                "started_at": run.started_at or receipt.started_at,
            }
        )
    elif projected.status is TaskStatus.QUEUED and run.status is RunStatus.RUNNING:
        # Execution has demonstrably begun; "queued" would understate it. The
        # owning replica's own phase detail, when it has written one, still
        # outranks this coarse promotion — this branch only fires for reads
        # whose durable row predates the dispatch.
        projected = projected.model_copy(
            update={
                "status": TaskStatus.PLANNING,
                "phase": TaskStatus.PLANNING.value,
                "started_at": run.started_at or receipt.started_at,
            }
        )
    return projected


def _task_from_record(record: TaskRecord) -> TaskResponse:
    """Rebuild a receipt without creating a new Run or delegation.

    Used by the idempotency replay path (#1176/#1057): the durable receipt row
    carries the originating-principal evidence the claim's stored request does
    not, so a replay answered from it re-answers with the original identity.
    """
    from maistro.tasks.lanes import Lane

    actor_kind = record.actor_kind
    # Tuple membership, not a set literal: only the tuple form narrows the
    # restored ``str`` back to the Literal for the type checker, so the guard
    # and the proof stay one statement instead of drifting apart.
    if actor_kind not in ("user", "system", "service"):
        raise ValueError("invalid persisted task actor kind")
    if not isinstance(record.user_id, str) or not record.user_id.strip():
        # A malformed/partially migrated receipt must never become runnable
        # ownerless work. Migration 041 classifies pre-provenance rows as the
        # explicit system actor; this guard protects a restart during or before
        # that migration as well as hand-edited data.
        raise ValueError("persisted task has no effective actor")
    try:
        lane: Lane = Lane(record.lane)
    except ValueError:
        lane = Lane.BACKGROUND
    priority_tier = (
        record.priority_tier
        if record.priority_tier in ("P0", "P1", "P2", "P3", "P4", "P5")
        else "P2"
    )
    return TaskResponse(
        task_id=record.id,
        status=TaskStatus(record.status),
        description=record.description,
        workspace=record.workspace,
        user_id=record.user_id,
        service_principal_id=record.service_principal_id,
        delegation_id=record.delegation_id,
        actor_kind=actor_kind,
        task_type=record.task_type,
        agent_id=record.agent_id,
        capability=record.capability,
        program_context=record.program_context,
        tier=record.tier,
        lane=lane,
        priority_tier=priority_tier,
        session_id=record.session_id,
        run_id=record.run_id,
        phase=record.phase,
        progress=TaskProgress.model_validate(record.progress or {}),
        result=TaskResult.model_validate(record.result) if record.result is not None else None,
        created_at=record.created_at,
        started_at=record.started_at,
        completed_at=record.completed_at,
    )


def _task_from_run(run: Any) -> tuple[TaskResponse | None, str | None]:
    """Validate one canonical task payload, returning a visible failure reason."""
    raw = run.provenance.get(TASK_PAYLOAD_KEY)
    if raw is None:
        return None, "missing durable task payload"
    try:
        task = TaskResponse.model_validate(raw)
        if run.provenance.get(TASK_ID_KEY) != task.task_id:
            raise ValueError("task payload task_id does not match Run provenance")
        if task.status is not TaskStatus.QUEUED:
            raise ValueError("task payload is not queued")
    except Exception as exc:
        return None, f"invalid durable task payload: {exc}"
    return task.model_copy(update={"run_id": run.run_id, "status": TaskStatus.QUEUED}), None


def _reread_refused(
    row: AdmissionRecord,
    own_token: str,
    atomic: tuple[PgRootAdmissionCoordinator, Any] | None,
) -> bool:
    """Whether the post-claim reread row must be refused outright.

    The reread is evidence of the row's current state, never this caller's
    proof of ownership (#1845): ownership is the token
    ``_claim_until_resolved`` handed back. An unbound row under a different
    token is a successor's live claim — its stamps would happily verify
    against themselves in the coordinator's fences, letting this caller bind
    onto (or, on a preparation failure, release) a claim it never won. On
    the atomic tier any such substitution is refused. On the legacy tier
    only a *fresh* unbound takeover is refused: a begun row is the
    ambiguous window the queue waits out (or resolves by discovery) below,
    and its ``begin`` refuses a foreign token anyway, so it keeps the
    designed wait-out path.
    """
    foreign = not row.admitted and row.claim_token != own_token
    if atomic is not None:
        return foreign
    return foreign and not row.begun


async def _has_attempt_evidence(run_store: Any, node_runs: list[Any]) -> bool:
    """Whether any physical Attempt exists under these NodeRuns.

    A NodeRun is logical scaffolding: it says where a try would run, not that
    one ever started. The Attempt is the physical evidence — active, its lease
    is the Attempt sweep's to expire; terminal, its outcome is the
    reconciler's to re-derive. A NodeRun with no Attempt under it is an
    execution record that is incomplete rather than absent, and no sweep
    anchored on physical evidence can reach it.
    """
    for node_run in node_runs:
        if await run_store.list_attempts(node_run.node_run_id):
            return True
    return False


class TaskQueue:
    """In-memory task queue with event-based notification and async lock."""

    def __init__(
        self,
        *,
        admitter: TaskAdmitter | None = None,
        idempotency_store: TaskIdempotencyStore | None = None,
        acceptance_policy: TaskAcceptancePolicy | None = None,
    ) -> None:
        # Canonical execution identity (#41). When an admitter is wired every
        # submission creates a Run before the task is queued, and the task row
        # carries its run_id. When it is not, submission behaves as it always
        # did and `run_id` stays None — the queue does not fabricate an
        # execution identity it cannot back with a Run.
        self._admitter = admitter
        # Stable admission identity (#1176). None keeps submission exactly as
        # it was — every call mints a receipt (and a Run when the admitter is
        # wired) — which is the documented behaviour for a deployment that has
        # not grown the claim tier yet.
        self._idempotency = idempotency_store
        # Task acceptance policy (#2315). When wired, ``submit`` consults it
        # BEFORE any claim, receipt or Run exists: a denied submission leaves
        # nothing behind to reconcile. Unwired, admission is unconditional —
        # the deployment has declined enforcement, not failed a check.
        self._acceptance_policy = acceptance_policy
        self._tasks: OrderedDict[str, TaskResponse] = OrderedDict()
        self._pending: asyncio.Queue[str] = asyncio.Queue()
        self._lock = asyncio.Lock()
        self._claimed: set[str] = set()
        self._events: dict[str, asyncio.Event] = {}
        # In-flight fire-and-forget TaskRecord writes (ADR-018); referenced so
        # the event loop cannot garbage-collect them mid-write.
        self._persist_writes: set[asyncio.Task[None]] = set()
        # The most recent write per task, so the next one for that task can
        # wait on it. Independent writes with independent sessions can commit
        # in any order, and a slow `queued` merge landing after `completed`
        # would silently regress the persisted row to an older status.
        self._last_write: dict[str, asyncio.Task[None]] = {}

    def _persist(self, task: TaskResponse) -> None:
        """Schedule a best-effort TaskRecord upsert when a DB is configured.

        The snapshot is taken synchronously so it cannot race later in-memory
        mutation, and each task's writes are chained so they commit in the
        order the state actually changed.
        """
        factory = get_async_session_factory()
        if factory is None:
            return
        # Best-effort fire-and-forget (ADR-018): scheduling requires a running
        # event loop. A synchronous caller outside an async context (e.g. a
        # direct in-process `set_result`) has no loop to schedule on, so the
        # durable write is skipped rather than crashing the caller. The
        # in-memory receipt stays authoritative for this process; the durable
        # tier converges on the async paths that do run under a loop.
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        values = _record_values(task)
        previous = self._last_write.get(task.task_id)
        write = asyncio.create_task(_write_after(previous, factory, values))
        self._persist_writes.add(write)
        self._last_write[task.task_id] = write

        def _done(finished: asyncio.Task[None]) -> None:
            self._persist_writes.discard(finished)
            if self._last_write.get(task.task_id) is finished:
                self._last_write.pop(task.task_id, None)

        write.add_done_callback(_done)

    def _get_event(self, task_id: str) -> asyncio.Event:
        """Get or create an asyncio.Event for a task."""
        if task_id not in self._events:
            self._events[task_id] = asyncio.Event()
        return self._events[task_id]

    async def wait_for_update(self, task_id: str) -> None:
        """Wait until the task status or progress changes."""
        event = self._get_event(task_id)
        event.clear()
        await event.wait()

    def _notify(self, task_id: str) -> None:
        """Signal waiters that a task has been updated."""
        event = self._events.get(task_id)
        if event:
            event.set()

    def _maybe_prune(self) -> None:
        """Remove oldest terminal tasks when store exceeds max size."""
        if len(self._tasks) <= MAX_TASK_STORE_SIZE:
            return
        to_remove: list[str] = []
        for tid, task in self._tasks.items():
            if len(self._tasks) - len(to_remove) <= PRUNE_TARGET:
                break
            if task.status in _TERMINAL:
                to_remove.append(tid)
        for tid in to_remove:
            del self._tasks[tid]
            self._events.pop(tid, None)
        if to_remove:
            logger.info("task_store_pruned", removed=len(to_remove), remaining=len(self._tasks))

    async def drain_persistence(self, timeout: float = PERSIST_DRAIN_TIMEOUT) -> int:
        """Wait for in-flight TaskRecord writes to land, then give up on the rest.

        Receipt writes are fire-and-forget (ADR-018) so execution never waits on
        the database — which is exactly why shutdown must own them explicitly
        (#849): an abandoned write takes a completed transition, a result or a
        failure with it as the event loop closes, leaving a durable receipt that
        stops one write short of the truth. This drain is that ownership: the
        runner calls it from `stop()`/`drain()` and the server lifespan before
        the singleton is dropped, so a graceful shutdown completes only after
        every scheduled receipt write has been awaited or cancelled. Idempotent;
        returns how many writes did not settle (already logged).
        """
        writes = set(self._persist_writes)
        if not writes:
            return 0
        _, pending = await asyncio.wait(writes, timeout=timeout)
        if not pending:
            return 0
        # Cancelling is the honest disposition for a write that would not
        # settle: letting it run un-awaited past shutdown is the defect. The
        # gather reaps the cancellations so nothing is left mid-flight; the
        # canonical Run still holds the truth, and recovery reconciles from it.
        for write in pending:
            write.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await logger.awarning(
            "task_record_drain_incomplete",
            abandoned=len(pending),
            settled=len(writes) - len(pending),
        )
        return len(pending)

    async def submit(
        self,
        request: TaskCreate,
        *,
        user_id: str = "",
        workspace_id: str | None = None,
        service_principal_id: str | None = None,
        delegation_id: str | None = None,
        actor_kind: TaskActorKind = "user",
        idempotency_key: str | None = None,
    ) -> TaskResponse:
        """Queue one task, admitting it as a Run when an admitter is wired.

        ``workspace_id`` is the Workspace the caller submitted under, already
        authorized by whoever accepted the request (#158). It is passed to the
        admitter rather than stored on the task: scope is a binding, not a task
        field, and a task row that carried its own Workspace would be a second
        answer to a question the Run already answers. None — every caller before
        this parameter existed — means the deployment's default Workspace.

        ``idempotency_key`` is the caller's explicit admission key (#1176);
        ``request.idempotency_key`` is its other spelling, and the two must
        agree when both are given. Without one, admission derives a stable key
        from the payload: a byte-identical retry inside the replay window then
        reconciles to the original receipt and Run instead of minting a second
        one. With no idempotency store wired, the key is accepted and echoed
        but reconciles nothing — the deployment's own durability tier.

        Raises :class:`TaskPolicyDenied` before anything is minted when the
        wired acceptance policy refuses the (user, agent) pair (#2315).
        """
        self._enforce_acceptance_policy(request, user_id=user_id)
        key = normalize_idempotency_key(idempotency_key, request.idempotency_key)
        if self._idempotency is None:
            return await self._submit_once(
                request,
                user_id=user_id,
                workspace_id=workspace_id,
                service_principal_id=service_principal_id,
                delegation_id=delegation_id,
                actor_kind=actor_kind,
                idempotency_key=key,
            )
        return await self._submit_idempotent(
            request,
            key,
            user_id=user_id,
            workspace_id=workspace_id,
            service_principal_id=service_principal_id,
            delegation_id=delegation_id,
            actor_kind=actor_kind,
        )

    def _enforce_acceptance_policy(self, request: TaskCreate, *, user_id: str) -> None:
        """Consult the wired acceptance policy before any admission state exists.

        The check runs ahead of claim/receipt/Run creation, so a refusal is
        not an admission failure to clean up — nothing was created. The owner
        follows the same precedence the receipt records (the authenticated
        caller, then the request's own user field). The agent name is the
        canonical execution target — ``resolve_direct_work`` with the same
        registry admission uses — not the raw request field: policy must
        judge what will run, or ``" artificer "`` and a ``task_type`` alone
        would route around a denial that names ``artificer``.
        """
        if self._acceptance_policy is None:
            return
        owner = user_id or request.user_id or ""
        intents = getattr(self._admitter, "_intents", None)
        work = resolve_direct_work(
            description=request.description,
            task_type=request.task_type,
            agent_id=request.agent_id,
            registry=intents,
        )
        if not self._acceptance_policy.check_task_creation(owner, work.agent_name):
            raise TaskPolicyDenied(owner, work.agent_name)

    async def _scope_binding(self, workspace_id: str | None) -> tuple[str, str]:
        """Return the effective Workspace and Project for key scoping.

        The scope must name the binding a Run will actually use, not only the
        header the caller spelled. Routers resolve both values before the
        claim is written, so two Project bindings in one Workspace cannot
        accidentally reconcile one another's Runs.
        """
        admitter = self._admitter
        scope = getattr(admitter, "admission_scope", None)
        if scope is not None:
            binding = await scope(workspace_id)
            if len(binding) != 2:
                raise RuntimeError("admission_scope must return Workspace and Project")
            return str(binding[0]).strip(), str(binding[1]).strip()
        route = getattr(admitter, "admitter_for", None)
        if route is not None:
            bound = await route(workspace_id)
            return (
                str(getattr(bound, "workspace_id", workspace_id or "")).strip(),
                str(getattr(bound, "project_id", "")).strip(),
            )
        fixed = getattr(admitter, "workspace_id", None)
        workspace = (
            fixed.strip()
            if isinstance(fixed, str) and fixed.strip()
            else (workspace_id or "").strip()
        )
        project = getattr(admitter, "project_id", "")
        return workspace, project.strip() if isinstance(project, str) else ""

    async def _admission_inputs(
        self,
        request: TaskCreate,
        key: str | None,
        *,
        user_id: str,
        workspace_id: str | None,
        service_principal_id: str | None,
        delegation_id: str | None,
        actor_kind: TaskActorKind,
    ) -> tuple[str, str, str, str]:
        """Derive the stable identity a submission is admitted under.

        Returns the owner, the payload fingerprint, the scoped claim key and
        the request JSON the claim row persists. The scope must name the
        binding a Run will actually use (``_scope_binding``), so two Project
        bindings in one Workspace cannot reconcile one another's Runs; a key
        absent from the request is derived from the fingerprint so a
        byte-identical retry inside the replay window lands on the same key.
        """
        owner = user_id or request.user_id or ""
        fingerprint = request_fingerprint(request)
        textual = key if key is not None else f"{DERIVED_KEY_PREFIX}{fingerprint}"
        effective_workspace, _ = await self._scope_binding(workspace_id)
        scope_key = admission_scope_key(
            principal=owner,
            workspace_id=effective_workspace,
            action=TASK_SUBMIT_ACTION,
            key=textual,
        )
        # The request as admitted: the owner, principal evidence and explicit
        # key are persisted so restart replay reconstructs the same receipt.
        request_json = json.dumps(
            request.model_copy(
                update={
                    "user_id": owner,
                    "idempotency_key": key,
                    "service_principal_id": service_principal_id,
                    "delegation_id": delegation_id,
                    "actor_kind": actor_kind,
                }
            ).model_dump(mode="json")
        )
        return owner, fingerprint, scope_key, request_json

    async def _submit_idempotent(
        self,
        request: TaskCreate,
        key: str | None,
        *,
        user_id: str,
        workspace_id: str | None,
        service_principal_id: str | None = None,
        delegation_id: str | None = None,
        actor_kind: TaskActorKind = "user",
    ) -> TaskResponse:
        """Submit through the claim store: reconcile, or admit exactly once.

        The ordering is the contract: claim, begin, admit, complete — and
        release on any admission failure, which is what keeps a failure before
        Run creation retryable rather than pinning the key to an outcome that
        never happened. ``begin`` announces the receipt id before the Run is
        minted, so a claimant that dies between minting and recording leaves
        the one handle discovery needs: a retry resolves the minted Run by its
        provenance instead of minting a second one. A replay returns the
        recorded receipt; a pending twin is waited out, with the claim lease's
        takeover as the backstop for a twin that died mid-admission.
        """
        store = self._idempotency
        if store is None:  # pragma: no cover - guarded by the only caller
            raise RuntimeError("_submit_idempotent called without an idempotency store")
        owner, fingerprint, scope_key, request_json = await self._admission_inputs(
            request,
            key,
            user_id=user_id,
            workspace_id=workspace_id,
            service_principal_id=service_principal_id,
            delegation_id=delegation_id,
            actor_kind=actor_kind,
        )
        for _ in range(ADMISSION_REACQUIRE_ROUNDS):
            outcome = await self._claim_until_resolved(
                store,
                scope_key,
                fingerprint=fingerprint,
                request=request_json,
            )
            if isinstance(outcome, AdmissionRecord):
                await logger.ainfo(
                    "task_admission_replayed",
                    task_id=outcome.task_id,
                    run_id=outcome.run_id,
                    explicit_key=key is not None,
                )
                return await self._replay_receipt(outcome)
            claim = await store.get(scope_key)
            if claim is None:
                # Legacy admission fences its own ``begin`` with the token,
                # so a concurrent deletion remains a visible retry instead
                # of an unbound mint.
                return await self._submit_legacy(
                    request,
                    key,
                    store=store,
                    scope_key=scope_key,
                    claim_token=outcome.token,
                    user_id=user_id,
                    workspace_id=workspace_id,
                    service_principal_id=service_principal_id,
                    delegation_id=delegation_id,
                    actor_kind=actor_kind,
                )
            atomic = await self._atomic_admission(workspace_id)
            if _reread_refused(claim, outcome.token, atomic):
                # The reread is evidence of the row's current state, never
                # this caller's proof of ownership (#1845): ownership is the
                # token ``_claim_until_resolved`` handed back. An unbound row
                # under a different token is a successor's live claim — its
                # stamps would happily verify against themselves in the
                # coordinator's fences, letting this caller bind onto (or, on
                # a preparation failure, release) a claim it never won. Bind
                # nothing, release nothing, re-claim bounded.
                await logger.awarning(
                    "task_admission_row_changed",
                    scope="task_idempotency",
                    missing=False,
                )
                continue
            if atomic is None:
                return await self._submit_legacy(
                    request,
                    key,
                    store=store,
                    scope_key=scope_key,
                    claim_token=outcome.token,
                    user_id=user_id,
                    workspace_id=workspace_id,
                    service_principal_id=service_principal_id,
                    delegation_id=delegation_id,
                    actor_kind=actor_kind,
                )
            coordinator, admitter = atomic
            result = await self._admit_atomic_round(
                coordinator,
                admitter,
                request=request,
                key=key,
                scope_key=scope_key,
                claim=claim,
                owner=owner,
                service_principal_id=service_principal_id,
                delegation_id=delegation_id,
                actor_kind=actor_kind,
            )
            if isinstance(result, TaskResponse):
                return result
            # Missing or replaced: bounded re-claim, and no release — the row
            # either no longer exists or now belongs to a successor whose
            # claim this caller must not delete.
            await logger.awarning(
                "task_admission_row_changed",
                scope="task_idempotency",
                missing=isinstance(result, AdmissionRowMissing),
            )
        raise IdempotencyPendingTimeout(
            "the admission row kept changing under this submission; the bounded "
            "re-claim rounds are spent"
        )

    async def _admit_atomic_round(
        self,
        coordinator: PgRootAdmissionCoordinator,
        admitter: Any,
        *,
        request: TaskCreate,
        key: str | None,
        scope_key: str,
        claim: AdmissionRecord,
        owner: str,
        service_principal_id: str | None,
        delegation_id: str | None,
        actor_kind: TaskActorKind,
    ) -> TaskResponse | AdmissionRowMissing | AdmissionRowReplaced:
        """One atomic admission attempt for a claim this caller holds.

        Returns the published or replayed receipt, or — when the row was
        missing or taken over — the row-changed outcome the caller answers
        with a bounded re-claim. Any other failure proves nothing was
        admitted (the coordinator already resolved ambiguous commits by
        rereading the durable row), so this releases only this caller's own
        generation — the fenced release, never the plain one, which is what
        keeps a late owner from deleting a successor's fresh claim — and
        re-raises.
        """
        try:
            task, bound = await self._bind_claimed(
                coordinator,
                admitter,
                request=request,
                key=key,
                scope_key=scope_key,
                claim=claim,
                owner=owner,
                service_principal_id=service_principal_id,
                delegation_id=delegation_id,
                actor_kind=actor_kind,
            )
        except BaseException:
            with contextlib.suppress(Exception):
                await coordinator.release_claim(scope_key, claim)
            raise
        if isinstance(bound, AdmissionBound):
            return await self._publish_bound(task, bound, explicit_key=key is not None)
        if isinstance(bound, AdmissionAlreadyBound):
            await logger.ainfo(
                "task_admission_replayed",
                task_id=bound.record.task_id,
                run_id=bound.record.run_id,
                explicit_key=key is not None,
            )
            return await self._replay_receipt(bound.record)
        return bound

    async def _submit_legacy(
        self,
        request: TaskCreate,
        key: str | None,
        *,
        store: TaskIdempotencyStore,
        scope_key: str,
        claim_token: str,
        user_id: str,
        workspace_id: str | None,
        service_principal_id: str | None,
        delegation_id: str | None,
        actor_kind: TaskActorKind,
    ) -> TaskResponse:
        """The pre-#1845 path, unchanged: claim, admit, best-effort complete.

        Still the contract for tiers without a coordinator. The two-commit
        window it carries (Run committed, binding lost) is the gap the atomic
        lane exists to close, not a behavior this refactor may silently
        change for deployments that have not grown the coordinator.
        """
        task_id = TaskResponse.new_id()
        began = await store.begin(
            scope_key,
            token=claim_token,
            task_id=task_id,
            now=datetime.now(UTC),
        )
        if not began:
            record = await self._await_outcome(store, scope_key)
            if record is not None:
                return await self._replay_receipt(record)
            raise IdempotencyPendingTimeout(
                "this idempotency claim was superseded before admission began"
            )
        try:
            task = await self._mint(
                request,
                task_id=task_id,
                user_id=user_id,
                workspace_id=workspace_id,
                service_principal_id=service_principal_id,
                delegation_id=delegation_id,
                actor_kind=actor_kind,
                idempotency_key=key,
            )
        except BaseException:
            with contextlib.suppress(Exception):
                await store.release(scope_key, token=claim_token)
            raise
        try:
            recorded = await store.complete(
                scope_key,
                token=claim_token,
                task_id=task.task_id,
                run_id=task.run_id,
            )
        except Exception as exc:
            await logger.awarning(
                "task_admission_complete_failed",
                task_id=task.task_id,
                run_id=task.run_id,
                error=str(exc),
            )
            recorded = True
        if not recorded:
            return await self._reconcile_superseded(store, scope_key, task)
        await self._enqueue(task)
        return task

    async def _resolve_ambiguous(
        self,
        store: TaskIdempotencyStore,
        scope_key: str,
        record: AdmissionRecord,
    ) -> AdmissionRecord | Claimed | None:
        """Resolve a lease-lapsed begun claim before any takeover.

        Legacy tiers announce a receipt before minting a Run. Discovery makes
        a post-mint crash replay the original Run rather than take the key
        over; a pre-mint crash may safely yield a fresh claim.
        """
        if record.task_id is None:  # pragma: no cover - ambiguous implies begun
            return None
        admitter = self._admitter
        if admitter is None:
            return await self._take_over_resolved(store, scope_key, record)
        discover = getattr(admitter, "run_for_task_receipt", None)
        if discover is None:
            return None
        run_id = await discover(record.task_id)
        if run_id is None:
            return await self._take_over_resolved(store, scope_key, record)
        with contextlib.suppress(Exception):
            await store.resolve_run(scope_key, task_id=record.task_id, run_id=run_id)
        fresh = await store.get(scope_key)
        return fresh if fresh is not None and fresh.admitted else None

    async def _take_over_resolved(
        self, store: TaskIdempotencyStore, scope_key: str, record: AdmissionRecord
    ) -> Claimed | None:
        return await store.take_over_resolved(
            scope_key,
            task_id=record.task_id or "",
            fingerprint=record.fingerprint,
            request=record.request,
            now=datetime.now(UTC),
            replay_window=DEFAULT_REPLAY_WINDOW,
        )

    async def _await_outcome(
        self, store: TaskIdempotencyStore, scope_key: str
    ) -> AdmissionRecord | None:
        for _ in range(MAX_PENDING_POLLS):
            record = await store.get(scope_key)
            if record is not None and record.admitted:
                return record
            if record is None:
                return None
            await asyncio.sleep(PENDING_POLL)
        return None

    async def _reconcile_superseded(
        self, store: TaskIdempotencyStore, scope_key: str, task: TaskResponse
    ) -> TaskResponse:
        """Cancel a late mint and return the generation that won the key."""
        await logger.awarning(
            "task_admission_superseded",
            task_id=task.task_id,
            run_id=task.run_id,
            detail="claim lost past the pending lease mid-admission; compensating",
        )
        if self._admitter is not None and task.run_id:
            with contextlib.suppress(Exception):
                await self._admitter.record_transition(task.run_id, TaskStatus.CANCELLED)
        record = await self._await_outcome(store, scope_key)
        if record is None:
            raise IdempotencyPendingTimeout(
                "this submission's claim was superseded mid-admission and the winner "
                "did not resolve within the bounded wait"
            )
        return await self._replay_receipt(record)

    async def _atomic_admission(
        self,
        workspace_id: str | None,
    ) -> tuple[PgRootAdmissionCoordinator, Any] | None:
        """The routed admitter's atomic coordinator, when this tier carries one.

        Resolved through the same routing ``_scope_workspace`` uses, so no
        second Workspace binding exists; the queue itself never sees a
        database handle — only the coordinator's call surface.
        """
        admitter = self._admitter
        if admitter is None:
            return None
        route = getattr(admitter, "admitter_for", None)
        bound = await route(workspace_id) if route is not None else admitter
        coordinator = getattr(bound, "coordinator", None)
        if coordinator is None:
            return None
        return coordinator, bound

    async def _bind_claimed(
        self,
        coordinator: PgRootAdmissionCoordinator,
        admitter: Any,
        *,
        request: TaskCreate,
        key: str | None,
        scope_key: str,
        claim: AdmissionRecord,
        owner: str,
        service_principal_id: str | None,
        delegation_id: str | None,
        actor_kind: TaskActorKind,
    ) -> tuple[TaskResponse, AdmissionOutcome]:
        """One atomic admission attempt for a claim this caller holds.

        The receipt is built here — same ``_build_unpublished_task`` helper as
        the legacy path, so the receipt's shape and identity rules do not
        fork — and the Run is prepared by the bound admitter before the
        coordinator's transaction opens. The coordinator makes the Run insert
        and the binding one commit; ``complete`` is never awaited on this
        path, because the binding is already durable when this returns. On any
        non-bound outcome the built receipt was never admitted and is
        discarded with the attempt.
        """
        task = _build_unpublished_task(
            request,
            task_id=TaskResponse.new_id(),
            created_at=datetime.now(UTC),
            user_id=owner,
            service_principal_id=service_principal_id,
            delegation_id=delegation_id,
            actor_kind=actor_kind,
            idempotency_key=key,
        )
        outcome = await coordinator.bind_admission(
            scope_key=scope_key,
            claim=claim,
            task_id=task.task_id,
            prepare_run=lambda: admitter.prepare_run(task),
        )
        return task, outcome

    async def _publish_bound(
        self,
        task: TaskResponse,
        bound: AdmissionBound,
        *,
        explicit_key: bool,
    ) -> TaskResponse:
        """The queue-side half of an atomic admission, after the joint commit.

        The Run and the binding are already one durable fact; what remains is
        the receipt's in-memory home and the best-effort TaskRecord write —
        the same tail ``_submit_once`` runs, minus the separate admitter call
        and minus ``complete``, which this path replaces with the commit
        itself.
        """
        task.run_id = bound.run_id
        async with self._lock:
            self._tasks[task.task_id] = task
            self._maybe_prune()
        self._persist(task)
        await self._pending.put(task.task_id)
        tasks_submitted_total.inc()
        active_tasks.inc()
        await logger.ainfo(
            "task_admission_bound",
            task_id=task.task_id,
            run_id=bound.run_id,
            explicit_key=explicit_key,
        )
        return task

    async def _claim_until_resolved(
        self,
        store: TaskIdempotencyStore,
        scope_key: str,
        *,
        fingerprint: str,
        request: str,
    ) -> Claimed | AdmissionRecord:
        """Claim once, waiting out a twin that is still mid-admission.

        Resolves to the twin's recorded admission (a replayable record) or to
        this call's own ``Claimed``. A pending twin's lease lapses long before
        this loop's bound, so a dead twin's claim is taken over by a later
        iteration rather than waited on forever; the bound itself is the
        caller-visible backstop (#1176).
        """
        waited = 0
        while True:
            now = datetime.now(UTC)
            outcome = await store.claim(
                scope_key,
                fingerprint=fingerprint,
                request=request,
                now=now,
                replay_window=DEFAULT_REPLAY_WINDOW,
            )
            if isinstance(outcome, Replayed):
                return outcome.record
            if isinstance(outcome, Claimed):
                return outcome
            if isinstance(outcome, Ambiguous):
                resolved = await self._resolve_ambiguous(store, scope_key, outcome.record)
                if isinstance(resolved, (AdmissionRecord, Claimed)):
                    return resolved
            waited += 1
            if waited > MAX_PENDING_POLLS:
                raise IdempotencyPendingTimeout(
                    "a concurrent submission under this idempotency key has not "
                    "resolved within the bounded wait"
                )
            await asyncio.sleep(PENDING_POLL)

    async def _replay_receipt(self, record: AdmissionRecord) -> TaskResponse:
        """The original submission's answer, without minting anything.

        The live receipt when this process still holds it; otherwise the
        durable TaskRecord row, which carries the originating-principal
        evidence (#1057) the claim's stored request does not; otherwise one
        reconstructed from the claim's stored request — which carries the
        explicit key the caller supplied, so a replay after a restart answers
        with the receipt the first call got, header key included. A
        reconstructed receipt says ``queued`` because that is what admission
        said — the Run behind it has moved on without the queue, and current
        state is read from the task/Run endpoints, not from a replay. Only the
        live receipt short-circuits: a receipt this process still holds in
        ``_tasks`` is this process's queue's to dispatch, so answering it is
        the end of the replay. The durable row and the reconstruction both
        fall through to the resume gate below — a persisted row proves the
        receipt was written, never that a live queue still holds the work.

        Reconstructing is not quite enough: a claimant can die anywhere in the
        window after the Run exists but before ``_enqueue`` lands the receipt
        in a live queue — between the mint and the QUEUED transition, or
        between ``complete`` and the enqueue. Every retry then reconciles, by
        the contract's own terms, to a Run that no queue holds: answering
        "queued" while the work sits stranded past every queue would be a
        reconciliation that loses the work silently. This process is where the
        reconciling retry landed and where a runner drains, so it is where the
        stranded admission resumes: the Run is moved to QUEUED (a Run still
        CREATED — death between mint and queue — becomes genuinely queued;
        one already QUEUED confirms), and the receipt re-materializes into
        this queue for execution. ``record_transition`` is the gate: it
        succeeds exactly when the Run is CREATED or QUEUED, and refuses a Run
        already RUNNING or terminal — somebody's live or finished work, which
        re-enqueuing would duplicate. With no spine there is no Run state to
        consult, so the receipt replays unqueued — the no-database tier's
        documented ephemerality, and the one way this path could re-run work
        that had already finished.
        """
        task: TaskResponse | None = None
        if record.task_id is not None:
            live = self._tasks.get(record.task_id)
            if live is not None:
                return live
            # The durable row answers the receipt's identity questions, but it
            # must not bypass the resume gate below. A row only proves the
            # receipt was once persisted — `_persist` lands inside `_enqueue`, a
            # process death (or a replica picking the replay up) can leave the
            # row readable while no queue anywhere holds the work. Returning it
            # here answered every later replay "queued" while the Run sat
            # stranded past every queue, exactly the loss the resume path
            # exists to stop.
            task = await self._persisted_receipt(record.task_id)
        if task is None:
            stored = TaskCreate.model_validate_json(record.request)
            if record.task_id is None:  # pragma: no cover - replayed claims are admitted
                raise RuntimeError("replayed admission claim carries no receipt id")
            task = TaskResponse(
                task_id=record.task_id,
                status=TaskStatus.QUEUED,
                description=stored.description,
                workspace=stored.workspace,
                user_id=stored.user_id or "",
                service_principal_id=stored.service_principal_id,
                delegation_id=stored.delegation_id,
                actor_kind=stored.actor_kind,
                task_type=stored.task_type,
                agent_id=stored.agent_id,
                capability=stored.capability,
                program_context=stored.program_context,
                tier=stored.tier or 2,
                lane=stored.lane,
                priority_tier=stored.priority_tier,
                session_id=stored.session_id,
                idempotency_key=stored.idempotency_key,
                run_id=record.run_id,
                phase="queued",
                progress=TaskProgress(),
                created_at=from_epoch_us(record.created_at_us),
            )
        admitter = self._admitter
        if admitter is None or task.run_id is None:
            return task
        # CREATED -> QUEUED here; refusal (already RUNNING, terminal, or the
        # Run gone) means the work is not this queue's to re-materialize. A
        # second replica racing the same replay enqueues too, and the Run
        # spine — which refuses the second QUEUED -> RUNNING — keeps one
        # executor: the loser's task fails visibly instead of duplicating.
        if not await admitter.record_transition(task.run_id, TaskStatus.QUEUED):
            return task
        await logger.ainfo(
            "task_admission_resumed",
            task_id=task.task_id,
            run_id=task.run_id,
            detail="reconciled admission was stranded outside the queue; re-enqueued",
        )
        await self._enqueue(task)
        return task

    async def _persisted_receipt(self, task_id: str) -> TaskResponse | None:
        """The durable receipt row for a replayed admission, best-effort.

        Receipt persistence is best-effort (ADR-018) and the claim store, not
        this row, is the admission contract — a missing or unreadable row is a
        fall-through to the stored-request reconstruction, never an error the
        caller's retry has to answer for.
        """
        factory = get_async_session_factory()
        if factory is None:
            return None
        try:
            async with factory() as session:
                row = await session.get(TaskRecord, task_id)
        except Exception:
            return None
        if row is None:
            return None
        try:
            return _task_from_record(row)
        except (TypeError, ValueError):
            return None

    async def _mint(
        self,
        request: TaskCreate,
        *,
        task_id: str,
        user_id: str = "",
        workspace_id: str | None = None,
        service_principal_id: str | None = None,
        delegation_id: str | None = None,
        actor_kind: TaskActorKind = "user",
        idempotency_key: str | None = None,
    ) -> TaskResponse:
        """Build one receipt and mint its Run — everything durable admission
        means, and nothing enqueue-shaped.

        The idempotent path calls this between ``begin`` and ``complete`` so
        the minted Run's provenance names an announced receipt (the discovery
        handle), and so a claim lost mid-mint can be compensated before the
        task ever reaches the queue.
        """
        created_at = datetime.now(UTC)
        task = _build_unpublished_task(
            request,
            task_id=task_id,
            created_at=created_at,
            user_id=user_id,
            service_principal_id=service_principal_id,
            delegation_id=delegation_id,
            actor_kind=actor_kind,
            idempotency_key=idempotency_key,
        )
        if self._admitter is not None:
            # Deliberately not best-effort. TaskRecord persistence may fail
            # without the task failing, because the row is a receipt; the Run
            # is the execution identity, and a task admitted without one would
            # be exactly the untracked second lifecycle #41 exists to remove.
            task.run_id = await self._admitter.admit(task, workspace_id=workspace_id)
        return task

    async def _enqueue(self, task: TaskResponse) -> None:
        """Take a minted receipt into the live queue: store, persist, hand to
        the runner, count it. The point this lands, the submission exists to
        the rest of the process; everything before it can still be unwound by
        the idempotency layer without a trace in the task list."""
        async with self._lock:
            self._tasks[task.task_id] = task
            self._maybe_prune()
        self._persist(task)
        await self._pending.put(task.task_id)
        tasks_submitted_total.inc()
        active_tasks.inc()
        await logger.ainfo(
            "task_queued",
            task_id=task.task_id,
            run_id=task.run_id,
            description=task.description[:DESCRIPTION_LOG_PREVIEW_LEN],
        )

    async def _submit_once(
        self,
        request: TaskCreate,
        *,
        user_id: str = "",
        workspace_id: str | None = None,
        service_principal_id: str | None = None,
        delegation_id: str | None = None,
        actor_kind: TaskActorKind = "user",
        idempotency_key: str | None = None,
    ) -> TaskResponse:
        """Admit and queue one submission unconditionally — the pre-#1176 path.

        No claim is consulted or written here: idempotency wraps this method,
        which stays the single place a receipt is born and a Run minted.
        """
        task = await self._mint(
            request,
            task_id=TaskResponse.new_id(),
            user_id=user_id,
            workspace_id=workspace_id,
            service_principal_id=service_principal_id,
            delegation_id=delegation_id,
            actor_kind=actor_kind,
            idempotency_key=idempotency_key,
        )
        await self._enqueue(task)
        return task

    async def recover(self, run_store: Any, *, batch_size: int = 100) -> int:
        """Rebuild task receipts from queued canonical Runs after a restart.

        The Run contains the immutable task payload and is inserted as QUEUED in
        the same durable write as admission. Rehydrating from that source closes
        both process-death windows without adding a second queue lifecycle.
        A malformed snapshot is claimed and failed on the canonical Run so it
        cannot remain an invisible QUEUED row forever. Task Runs left RUNNING
        with no physical execution evidence — the residue of a refused
        terminalization, or of a dispatch that wrote RUNNING separately from
        its Attempt, including one that died after creating a NodeRun but
        before any Attempt under it — are failed visibly for the same reason
        (#1114). Terminal task Runs whose receipt write never landed — a
        forced shutdown abandoning the fire-and-forget write (#849) — get that
        receipt written here, projected from the Run, so a completed Run can
        never be permanently missing its receipt.
        """
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        from maistro.runs.store import run_cursor_key

        recovered = 0
        after: tuple[str, str] | None = None
        while True:
            queued = await run_store.list_by_status(RunStatus.QUEUED, limit=batch_size, after=after)
            if not queued:
                break
            for run in queued:
                after = run_cursor_key(run)
                if run.provenance.get(ADMISSION_SOURCE) != TASK_QUEUE_SOURCE:
                    continue
                task, reason = _task_from_run(run)
                if reason is not None:
                    await self._fail_unrecoverable_run(run_store, run.run_id, reason)
                    continue
                assert task is not None
                async with self._lock:
                    if task.task_id in self._tasks:
                        continue
                    self._tasks[task.task_id] = task
                    self._maybe_prune()
                await self._pending.put(task.task_id)
                active_tasks.inc()
                recovered += 1
                await logger.ainfo(
                    "task_recovered",
                    task_id=task.task_id,
                    run_id=task.run_id,
                )
            if len(queued) < batch_size:
                break
        await self._terminalize_stranded_claims(run_store, batch_size=batch_size)
        await self._reconcile_terminal_receipts(run_store, batch_size=batch_size)
        return recovered

    async def _reconcile_terminal_receipts(self, run_store: Any, *, batch_size: int) -> None:
        """Write the receipts terminal task Runs finished without (#849).

        Receipt persistence is best-effort, and a forced shutdown between the
        terminal transition and the in-flight upsert loses exactly that write:
        the Run says COMPLETED (or FAILED, or CANCELLED) while no durable
        receipt does. Recovery is where the projection is repaired — from the
        canonical owner, never from memory, because memory is the thing that
        died. The scan is paged like its siblings and idempotent by construction:
        a terminal Run's payload and outcome are immutable, and a receipt row
        that already reads terminal is left untouched, so re-running recovery
        rewrites nothing and duplicates no results.
        """
        from maistro.runs.store import run_cursor_key

        reconciled = 0
        for status, terminal in _TERMINAL_TASK_STATUS_BY_RUN.items():
            after: tuple[str, str] | None = None
            while True:
                page = await run_store.list_by_status(
                    status,
                    limit=batch_size,
                    after=after,
                    admission_source=TASK_QUEUE_SOURCE,
                )
                if not page:
                    break
                for run in page:
                    after = run_cursor_key(run)
                    if await self._reconcile_terminal_receipt(run, terminal):
                        reconciled += 1
                if len(page) < batch_size:
                    break
        if reconciled:
            await logger.ainfo("task_receipts_reconciled_on_recovery", count=reconciled)

    async def _reconcile_terminal_receipt(self, run: Any, terminal: TaskStatus) -> bool:
        """Project one terminal Run onto its durable receipt; True when written.

        A malformed admission payload is logged and skipped rather than failed:
        the Run is already terminal, so the QUEUED-recovery disposition (claim
        and fail visibly) has nothing left to do — the row was disposed of when
        it terminalized, and only its receipt question remains.
        """
        task, reason = _task_from_run(run)
        if reason is not None:
            await logger.awarning(
                "task_terminal_receipt_payload_invalid",
                run_id=run.run_id,
                reason=reason,
            )
            return False
        assert task is not None
        persisted = await self._persisted_receipt(task.task_id)
        durable_is_current = persisted is not None and persisted.status in _TERMINAL
        receipt = task.model_copy(
            update={
                "status": terminal,
                "phase": terminal.value,
                "started_at": run.started_at,
                "completed_at": run.finished_at or task.completed_at,
                "result": _receipt_result_for_run(run, terminal),
            }
        )
        # Repair the durable row unless it already tells the truth — rewriting
        # a current receipt could only regress it, and equal is the common case
        # on every restart. Chained behind any write this process already
        # scheduled for the task, so ordering matches every other write.
        factory = get_async_session_factory()
        wrote = False
        if factory is not None and not durable_is_current:
            await _write_after(self._last_write.get(task.task_id), factory, _record_values(receipt))
            wrote = True
        # And the same truth for any live copy this process holds, so a
        # recovery run against a warm queue leaves one story, not two — even
        # when the durable row needed no repair. Effects first (they stamp
        # wall-clock fields), then the Run's own timestamps over the stamps.
        async with self._lock:
            live = self._tasks.get(task.task_id)
            if live is not None and live.status not in _TERMINAL:
                _apply_status_effects(live, terminal)
                live.status = terminal
                live.phase = terminal.value
                live.started_at = receipt.started_at
                live.completed_at = receipt.completed_at
                live.result = receipt.result
        if not wrote:
            return False
        await logger.ainfo(
            "task_receipt_reconciled_on_recovery",
            task_id=task.task_id,
            run_id=run.run_id,
            status=terminal.value,
        )
        return True

    async def _terminalize_stranded_claims(self, run_store: Any, *, batch_size: int) -> None:
        """Fail task Runs claiming execution with no physical evidence (#1114).

        A task Run that is RUNNING with no Attempt — with or without a NodeRun
        — has no lease and no dispatch path. A NodeRun alone is not evidence:
        one with no Attempt under it is an execution record that is incomplete
        rather than absent, left by a worker that died between creating the
        NodeRun and persisting its first Attempt. On a claiming store RUNNING
        is only ever committed together with the NodeRun and leased Attempt
        that make it true, so these states are the residue of a terminalization
        whose FAILED write was refused, of a pre-repair worker that wrote
        RUNNING before creating its evidence, or of a legacy worker mid-dispatch
        during a rolling upgrade — whose execute then fails visibly against the
        terminal Run rather than silently racing the recovering process. An
        Attempt, active or terminal, is evidence: active, the lease sweep
        (#232) owns reclaiming it; terminal, the reconciler re-derives the
        logical record from it. Failing the rest is the honest disposition, and
        every restart retries it, so it cannot outlive recovery as an immortal
        RUNNING Run.
        """
        from maistro.runs.store import run_cursor_key

        after: tuple[str, str] | None = None
        while True:
            running = await run_store.list_by_status(
                RunStatus.RUNNING, limit=batch_size, after=after
            )
            if not running:
                return
            for run in running:
                after = run_cursor_key(run)
                if run.provenance.get(ADMISSION_SOURCE) != TASK_QUEUE_SOURCE:
                    continue
                node_runs = await run_store.list_node_runs(run.run_id)
                if await _has_attempt_evidence(run_store, node_runs):
                    # Physical evidence exists — an Attempt, not a NodeRun: the
                    # Attempt lease sweep (#232) owns the active ones and the
                    # reconciler the terminal ones, not this scan.
                    continue
                try:
                    await run_store.transition_run(
                        run.run_id,
                        RunStatus.FAILED,
                        error=(
                            "task_recovery_failed: running task Run has no physical "
                            "execution evidence (stranded dispatch)"
                        ),
                    )
                    await logger.awarning(
                        "task_recovery_stranded_claim_failed",
                        run_id=run.run_id,
                    )
                except Exception:
                    await logger.awarning(
                        "task_recovery_stranded_claim_not_terminalized",
                        run_id=run.run_id,
                    )
            if len(running) < batch_size:
                return

    async def _fail_unrecoverable_run(self, run_store: Any, run_id: str, reason: str) -> None:
        """Record malformed admitted work as a terminal canonical failure."""
        try:
            await run_store.transition_run(run_id, RunStatus.RUNNING)
        except Exception:
            # A concurrent worker owns the Run, so it is not safe for recovery
            # to overwrite its outcome. The canonical claim remains the fence.
            logger.warning("task recovery lost claim", run_id=run_id, reason=reason)
            return
        try:
            await run_store.transition_run(
                run_id,
                RunStatus.FAILED,
                error=f"task_recovery_failed: {reason}",
            )
        except Exception:
            # Not terminalized this pass — but no longer invisible either: the
            # Run is now RUNNING with no NodeRun, which
            # `_terminalize_stranded_claims` re-examines on this and every
            # later restart until the FAILED write lands. Eventual, explicit
            # disposition rather than an immortal Run (#1114).
            logger.warning("task recovery failure was not terminalized", run_id=run_id)

    def get(self, task_id: str, *, user_id: str | None = None) -> TaskResponse | None:
        task = self._tasks.get(task_id)
        if task is None:
            return None
        # Fail closed: when a caller scopes by user_id, a task whose owner is
        # empty ("") must NOT match — the old `task.user_id and ...` guard
        # short-circuited on the empty string and returned ownerless tasks to
        # any caller. A caller who wants no scoping passes user_id=None.
        if user_id is not None and task.user_id != user_id:
            return None
        return task

    async def get_shared(self, task_id: str, *, user_id: str | None = None) -> TaskResponse | None:
        """Read a receipt from this process or, failing that, the shared tier.

        #1690: the in-memory store is per-process, so behind a round-robin
        load balancer a `GET /tasks/{id}` answered only from it 404s on every
        replica but the one that accepted the `POST`. This read falls through
        to what replicas share anyway — the durable TaskRecord row (ADR-018)
        and the canonical Run, which is committed before admission answers —
        and projects the Run's truth over both (see
        :func:`_project_run_onto_receipt`). The live receipt stays the fast
        path and the phase carrier; a read never promotes a foreign replica's
        projection into local memory, so a stale projection can never be
        cached into authority.

        ``user_id`` scopes exactly as :meth:`get` does — fail closed, and the
        durable lookup grants a foreign principal nothing it could not see in
        its own process.
        """
        live = self.get(task_id, user_id=user_id)
        if live is not None:
            return live
        return await self._shared_receipt(task_id, user_id=user_id)

    async def _shared_receipt(
        self, task_id: str, *, user_id: str | None = None
    ) -> TaskResponse | None:
        """The durable half of a shared read: TaskRecord row, then the Run.

        Both sources are optional by contract — the row because its writes are
        fire-and-forget (ADR-018), the Run lookup because an admitter without
        the finder contributes nothing rather than failing the read. Either
        alone serves; both together are reconciled with the Run winning.
        """
        receipt, run = await self._durable_sources(task_id, user_id=user_id)
        if receipt is None and run is None:
            return None
        if receipt is None:
            assert run is not None
            receipt, reason = _task_from_run(run)
            if reason is not None:
                await logger.awarning(
                    "task_shared_receipt_payload_invalid",
                    task_id=task_id,
                    run_id=run.run_id,
                    reason=reason,
                )
                return None
            # `_task_from_run` answers (None, reason) or (receipt, None); the
            # reason branch returned, so the receipt half is present.
            assert receipt is not None
        if run is not None:
            receipt = _project_run_onto_receipt(receipt, run)
        return receipt

    async def _durable_sources(
        self, task_id: str, *, user_id: str | None = None
    ) -> tuple[TaskResponse | None, Any | None]:
        """The shared tier's two answers for one receipt id, principal-scoped.

        Each source is refused independently when it names another owner:
        visibility is the admission's originating principal (#1057), and the
        durable lookup must not hand a foreign caller a receipt this process
        would refuse it (#1690).
        """
        receipt = await self._persisted_receipt(task_id)
        if receipt is not None and user_id is not None and receipt.user_id != user_id:
            receipt = None
        run = await self._find_task_run(task_id)
        if run is not None and user_id is not None and _receipt_owner_of_run(run) != user_id:
            run = None
        return receipt, run

    async def _find_task_run(self, task_id: str) -> Any | None:
        """The canonical Run admitted for this receipt id, best-effort.

        An admitter that cannot answer — absent, a custom implementation
        predating the finder, or a store outage — contributes nothing to the
        shared read instead of failing it: the read then answers from the
        durable row or 404s, exactly as it did before this path existed.
        """
        if self._admitter is None:
            return None
        finder = getattr(self._admitter, "find_task_run", None)
        if finder is None:
            return None
        try:
            return await finder(task_id)
        except Exception:
            await logger.awarning(
                "task_shared_run_lookup_failed",
                task_id=task_id,
                exc_info=True,
            )
            return None

    async def update_status(
        self,
        task_id: str,
        status: TaskStatus,
        *,
        result: object | None = None,
        error: str | None = None,
    ) -> bool:
        """Advance the task, and the Run behind it, together.

        ``result``/``error`` are the terminal outcome. They go to the Run rather
        than the receipt — `set_result` still owns the receipt's own copy — so a
        caller following the canonical run_id learns *how* the work ended and not
        merely that it did.
        """
        async with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                logger.warning(
                    "update_status_missing_task", task_id=task_id, requested=status.value
                )
                return False
            if not can_transition(task.status, status):
                logger.warning(
                    "invalid_state_transition",
                    task_id=task_id,
                    current=task.status.value,
                    requested=status.value,
                )
                return False

            # The Run moves first, and refusing there refuses here (#41). The
            # receipt must never record a state the execution identity rejected,
            # or the two tell different stories about the same work.
            if (
                self._admitter is not None
                and task.run_id
                and not await self._admitter.record_transition(
                    task.run_id,
                    status,
                    result=result,
                    error=error,
                    previous_status=task.status,
                )
            ):
                logger.warning(
                    "run_refused_task_transition",
                    task_id=task_id,
                    run_id=task.run_id,
                    current=task.status.value,
                    requested=status.value,
                )
                # A refusal is not a place to strand the receipt (#849). The
                # Run owns the truth; read it and reconcile the receipt to it
                # so a refused transition can never leave a QUEUED receipt
                # behind work the canonical side has already finished, failed
                # or lost.
                await self._reconcile_refused(task, requested=status)
                self._notify(task_id)
                return False

            task.status = status
            task.phase = status.value
            _apply_status_effects(task, status)

            self._persist(task)

        self._notify(task_id)
        return True

    async def _reconcile_refused(self, task: TaskResponse, *, requested: TaskStatus) -> None:
        """Reconcile a receipt whose canonical Run refused to advance (#849).

        Called with the queue lock held, immediately after `record_transition`
        refused. The receipt is a projection, so it takes the Run's actual
        state: terminal, the receipt terminalizes to match — including the
        QUEUED case, where the Run finished (or was cancelled, or was consumed
        by another worker) before this receipt ever reached PLANNING. Missing,
        the receipt records an explicit canonical error receipt instead of
        failing silently forever. Still owned and non-terminal (WAITING or
        PAUSED — a live Attempt lease or an answer-gated pause), the receipt is
        deliberately left exactly as it is: failing it would lie about work the
        canonical owner may yet finish, and the recovery scan reconciles the
        projection from the Run once the owner settles it.
        """
        try:
            run = await self._lookup_run(task.run_id or "")
        except Exception:
            # A lookup failure is not evidence about the Run. Leave the receipt
            # untouched and let a later pass reconcile it; failing the receipt
            # on a read error would fabricate a failure the Run never recorded.
            await logger.awarning(
                "task_receipt_reconcile_lookup_failed",
                task_id=task.task_id,
                run_id=task.run_id,
                exc_info=True,
            )
            return
        if run is None:
            await self._fail_receipt(
                task,
                error=(
                    "canonical error receipt: canonical Run does not exist; "
                    f"refused {requested.value}"
                ),
            )
            return
        terminal = _TERMINAL_TASK_STATUS_BY_RUN.get(run.status)
        if terminal is None:
            await logger.awarning(
                "task_receipt_reconcile_deferred_to_owner",
                task_id=task.task_id,
                run_id=task.run_id,
                run_status=run.status.value,
            )
            return
        if terminal is task.status:
            return
        task.status = terminal
        task.phase = terminal.value
        # Effects first (they stamp completed_at with wall-clock time), then the
        # Run's own timestamps over the stamps: the canonical record of when
        # this work started and ended outranks the projection's clock.
        _apply_status_effects(task, terminal)
        if run.started_at is not None:
            task.started_at = run.started_at
        task.completed_at = run.finished_at or task.completed_at
        task.result = _receipt_result_for_run(run, terminal)
        self._persist(task)
        await logger.ainfo(
            "task_receipt_reconciled_from_run",
            task_id=task.task_id,
            run_id=task.run_id,
            status=terminal.value,
            refused=requested.value,
        )

    async def _fail_receipt(self, task: TaskResponse, *, error: str) -> None:
        """Record an explicit canonical error receipt on a non-terminal task.

        The last-resort disposition (#849): every failure point from QUEUED
        onward must end in a legal terminal receipt, and a Run that does not
        exist cannot be projected from. LEGAL because QUEUED -> FAILED is a
        task-machine transition; HONEST because the error text names the
        canonical fact (the Run is gone) rather than inventing an outcome the
        work never reported.
        """
        if task.status in _TERMINAL:
            return
        if not can_transition(task.status, TaskStatus.FAILED):  # pragma: no cover - guarded
            return
        task.status = TaskStatus.FAILED
        task.phase = TaskStatus.FAILED.value
        task.completed_at = datetime.now(UTC)
        task.result = TaskResult(error=error)
        _apply_status_effects(task, TaskStatus.FAILED)
        self._persist(task)
        await logger.awarning(
            "task_receipt_failed_without_run",
            task_id=task.task_id,
            run_id=task.run_id,
            error=error,
        )

    async def _lookup_run(self, run_id: str) -> Any:
        """The canonical Run behind a receipt, via the wired admitter.

        Raises when the admitter cannot answer — callers must treat that as
        unknown, not as absent. An admitter without `lookup_run` (a custom
        implementation predating the projection contract) answers nothing, so
        reconciliation is skipped rather than guessed.
        """
        if self._admitter is None:
            raise RuntimeError("no admitter wired; canonical Run state is unknowable")
        lookup = getattr(self._admitter, "lookup_run", None)
        if lookup is None:
            raise RuntimeError("admitter does not expose canonical Run lookups")
        return await lookup(run_id)

    def update_progress(self, task_id: str, progress: TaskProgress) -> None:
        task = self._tasks.get(task_id)
        if task:
            task.progress = progress
            self._persist(task)
            self._notify(task_id)

    def set_result(self, task_id: str, result: TaskResult) -> None:
        task = self._tasks.get(task_id)
        if task:
            task.result = result
            # The runner transitions to COMPLETED/FAILED *before* attaching the
            # result, so persisting only on status change stored every finished
            # task with a NULL result — durable rows that answer neither an
            # audit nor a recovery.
            self._persist(task)
            self._notify(task_id)

    def settle_terminal_receipt(self, task_id: str, *, run: Any) -> None:
        """Copy an already-terminal Run's truth onto this replica's receipt.

        `update_status` may land on a Run that reached the target state first:
        the admitter accepts a transition whose target state already holds
        (`TaskRunAdmitter.record_transition`), so the ordinary path runs and its
        effects stamp wall-clock fields. The Run owns the truth (#849) — its
        start/finish times and outcome outrank the projection's clock, exactly
        as the refusal reconciliation would have projected them, so a caller
        that already holds the canonical Run copies it onto the terminal
        receipt and the durable row is rewritten to match.
        """
        task = self._tasks.get(task_id)
        if task is None or task.status not in _TERMINAL or task.run_id != run.run_id:
            return
        if run.started_at is not None:
            task.started_at = run.started_at
        if run.finished_at is not None:
            task.completed_at = run.finished_at
        # Absence is canonical too: a stale local outcome must not survive a
        # cancellation with no result/error, just as in refusal reconciliation.
        task.result = _receipt_result_for_run(run, task.status)
        self._persist(task)
        self._notify(task_id)

    async def cancel(self, task_id: str) -> bool:
        """Cancel the canonical Run before updating its task receipt.

        The receipt is a projection. For admitted work, cancellation must
        first reach the Run/Attempt service so an in-flight provider receives
        the same signal as a queued task that has not started yet.

        Compatibility (#1338): an admitter wired before `cancel_run` joined
        the :class:`~maistro.tasks.admission.TaskAdmitter` protocol exposes
        no canonical cancellation, and ``getattr`` is the capability check —
        the Protocol is structural, so absence is invisible to isinstance.
        For such an adapter's admitted work this method refuses (False) and
        leaves the receipt exactly as it was: the Run keeps its owner, and
        terminalizing the receipt CANCELLED while nobody signals the
        execution would make "stopped" mean "locally forgotten" (#1242).
        Work with no canonical identity behind it (no admitter, or no
        ``run_id``) never had physical execution to stop, so the
        receipt-only path stays available there and reads as exactly that.
        """
        task = self._tasks.get(task_id)
        if task is None:
            return False
        # A request that found the receipt already terminal is a repeat of an
        # old cancellation, not a new one — it stays False so the route keeps
        # mapping it to 400 (the pinned API contract).
        arrived_terminal = task.status in _TERMINAL
        if self._admitter is not None and task.run_id:
            cancel_run = getattr(self._admitter, "cancel_run", None)
            if cancel_run is None:
                # A legacy two-method admitter (#1338): physical cancellation
                # is unavailable, and pretending otherwise would either crash
                # (AttributeError) or lie (a CANCELLED receipt over a Run that
                # is still executing). Report the limitation explicitly and
                # refuse; the operator upgrades or replaces the adapter.
                await logger.awarning(
                    "task_cancel_unsupported_by_admitter",
                    task_id=task.task_id,
                    run_id=task.run_id,
                    admitter_type=type(self._admitter).__name__,
                    reason="admitter predates the TaskAdmitter.cancel_run capability; "
                    "canonical physical cancellation unavailable",
                )
                return False
            if not await cancel_run(task.run_id):
                return False
        # The canonical cancellation may already have reached the receipt: the
        # worker's cancellation handler reconciles it from the Run (#849), and
        # that reconcile can win the race against this method's own write. A
        # receipt that flipped CANCELLED *during this call* is the cancellation
        # having succeeded, not having failed — reporting False would turn a
        # win into a lie. One that already read CANCELLED on arrival is the
        # repeat case above and stays False.
        current = self._tasks.get(task_id)
        if not arrived_terminal and current is not None and current.status is TaskStatus.CANCELLED:
            return True
        return await self.update_status(task_id, TaskStatus.CANCELLED)

    async def cancel_shared(self, task_id: str, *, user_id: str | None = None) -> bool | None:
        """Cancel a task from any replica: the local receipt, else its Run.

        The local path is :meth:`cancel` unchanged. The shared path is for a
        replica that holds no receipt: it cancels the canonical Run through
        the admitter — the same authority the owning replica's own cancel
        goes through — and the owning replica's next refused transition
        reconciles its projection from that Run (#849), as does its recovery
        scan. Returns True when the task was cancelled, False when its state
        refuses cancellation, None when neither this process nor the shared
        durable tier knows the task (the route's 404).
        """
        if self.get(task_id, user_id=user_id) is not None:
            return await self.cancel(task_id)
        receipt = await self._shared_receipt(task_id, user_id=user_id)
        if receipt is None:
            return None
        if receipt.status in _TERMINAL:
            # The durable tier says the work is already settled — the same
            # answer a repeat of an old cancellation gets from the live path,
            # so the route's 400 contract holds from either replica.
            return False
        if not receipt.run_id or self._admitter is None:
            # A durable receipt with no execution identity behind it has no
            # canonical authority to cancel through; the queue does not
            # fabricate one.
            return False
        return await self._admitter.cancel_run(receipt.run_id)

    async def cancel_receipt(
        self, task_id: str, *, user_id: str | None = None
    ) -> TaskCancellationReceipt | None:
        """:meth:`cancel_shared` with the physical evidence attached (#1242).

        ``cancel_shared`` answers "was the cancellation accepted". That is the
        logical half, and it is the half the task route used to render as
        ``cancelled: true`` — which a caller reads as "the work stopped". This
        returns the same accept/refuse/unknown trichotomy (``None`` is still
        the route's 404) plus what was actually *proven* about the physical
        try, so a task receipt, a Run receipt and a Conductor receipt can all
        say requested-vs-confirmed in the same vocabulary.
        """
        task = self.get(task_id, user_id=user_id)
        if task is not None:
            return await self._local_cancel_receipt(task)
        shared = await self._shared_receipt(task_id, user_id=user_id)
        if shared is None:
            return None
        if shared.status in _TERMINAL:
            return _refusal_receipt(task_id, shared.run_id, shared.status)
        evidence = await self._run_cancel_receipt(task_id, shared.run_id)
        if evidence is not None:
            return evidence
        # No receipt capability on the wired admitter: keep the accept/refuse
        # contract byte-for-byte by falling back to the bool path, and say
        # plainly that the physical half was not established rather than
        # borrowing a confidence this process has no evidence for.
        return _unevidenced_receipt(
            task_id,
            shared.run_id,
            await self.cancel_shared(task_id, user_id=user_id) is True,
        )

    async def _local_cancel_receipt(self, task: TaskResponse) -> TaskCancellationReceipt:
        """Cancel a locally held receipt, reporting the Run's own evidence.

        Accept/refuse follows :meth:`cancel` exactly: a receipt that arrived
        terminal is still the route's 400, a Run that refused is still a
        refusal, and an accepted cancellation still terminalizes the projection
        through the one path that owns metrics and persistence. Only the
        reporting is new (#1242).
        """
        if task.status in _TERMINAL:
            return _refusal_receipt(task.task_id, task.run_id, task.status)
        # Dispatched work on the receipt-only tier is the reviewer's hole
        # (#1242): `run_id is None` plus a non-QUEUED status means the local
        # runner already called the executor, and `cancel` below never joins
        # it. Only never-dispatched work may claim no invocation existed.
        dispatched = task.status is not TaskStatus.QUEUED
        evidence = (
            await self._run_cancel_receipt(task.task_id, task.run_id) if task.run_id else None
        )
        if evidence is not None:
            if evidence.cancelled:
                # The fence is durable and `cancel` is idempotent over it, so
                # the receipt still terminalizes on its ordinary path instead
                # of a second one written here.
                await self.cancel(task.task_id)
            return evidence
        return _unevidenced_receipt(
            task.task_id,
            task.run_id,
            await self.cancel(task.task_id),
            dispatched=dispatched,
        )

    async def _run_cancel_receipt(
        self, task_id: str, run_id: str | None
    ) -> TaskCancellationReceipt | None:
        """Cancel through the admitter's receipt capability when it has one."""
        if not run_id or self._admitter is None:
            return None
        cancel_receipt = getattr(self._admitter, "cancel_run_receipt", None)
        if cancel_receipt is None:
            # Probed with ``getattr`` for the same reason ``cancel_run`` is
            # (#1338): the Protocol is structural, so a downstream adapter
            # compiled against the older shape has no visible absence to
            # isinstance. Absence degrades to UNCERTAIN, never to a borrowed
            # confidence.
            return None
        receipt: CancellationReceipt | None = await cancel_receipt(run_id)
        if receipt is None:
            return None
        return TaskCancellationReceipt(
            task_id=task_id,
            cancelled=receipt.fenced,
            disposition=receipt.disposition,
            run_id=receipt.run_id,
            diagnosis=receipt.diagnosis,
        )

    def remove(self, task_id: str) -> bool:
        """Drop a terminal task from the in-memory store (POC cleanup)."""
        task = self._tasks.get(task_id)
        if task is None:
            return False
        if task.status not in _TERMINAL:
            return False
        del self._tasks[task_id]
        self._events.pop(task_id, None)
        self._claimed.discard(task_id)
        return True

    def remove_where(self, *, status: TaskStatus | None = None) -> int:
        """Remove terminal tasks, optionally filtered by status. Returns count removed."""
        to_remove = [
            tid
            for tid, task in self._tasks.items()
            if task.status in _TERMINAL and (status is None or task.status == status)
        ]
        for tid in to_remove:
            self.remove(tid)
        return len(to_remove)

    def abandon_local_receipt(self, task_id: str) -> bool:
        """Drop this process's live receipt for a task another dispatcher owns.

        #1690, the claim-lost edge: a worker whose Attempt claim lost the
        canonical race (`ConsumerClaimLost`) will never advance the task
        again — the winner owns the execution and this process holds nothing
        but a now-unauthoritative copy of the receipt. Keeping it would leave
        a stale non-terminal answer parked in memory while the winner drives
        the Run to its outcome; dropping it routes this process's reads
        through the shared durable projection instead, so a poll answered
        here converges with the winner's truth instead of contradicting it.

        Only a present, non-terminal, locally unclaimed receipt is dropped:
        terminal receipts are already converged, and a receipt claimed by an
        in-flight local execution is nobody's to abandon here.
        """
        task = self._tasks.get(task_id)
        if task is None or task.status in _TERMINAL or task_id in self._claimed:
            return False
        del self._tasks[task_id]
        self._events.pop(task_id, None)
        return True

    async def next_task(self) -> str:
        """Block until a task is available, return its ID."""
        return await self._pending.get()

    def list_tasks(
        self,
        limit: int = 50,
        cursor: str | None = None,
        *,
        user_id: str | None = None,
    ) -> tuple[list[TaskResponse], str | None]:
        """Return a page of tasks with cursor-based pagination.

        Returns (items, next_cursor) where next_cursor is None if no more pages.
        """
        all_tasks = list(self._tasks.values())
        if user_id is not None:
            # Fail closed: exact-owner match only. The old `not t.user_id or ...`
            # leaked every ownerless ("") task into every user-scoped listing.
            all_tasks = [t for t in all_tasks if t.user_id == user_id]

        if cursor:
            found = False
            items: list[TaskResponse] = []
            for task in all_tasks:
                if not found:
                    if task.task_id == cursor:
                        found = True
                    continue
                items.append(task)
                if len(items) >= limit:
                    break
        else:
            items = all_tasks[:limit]

        next_cursor = items[-1].task_id if len(items) == limit else None
        return items, next_cursor

    @asynccontextmanager
    async def claim(self, task_id: str) -> AsyncIterator[TaskResponse]:
        """Context manager that transitions task through its lifecycle."""
        async with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise ValueError(f"Task {task_id} not found")
            if task_id in self._claimed:
                raise ValueError(f"Task {task_id} already claimed")
            self._claimed.add(task_id)
        try:
            yield task
        except BaseException as exc:
            # A cancellation is not a failure the receipt may write here
            # (#1337): `update_status(FAILED)` on a Run the cancel already
            # fenced CANCELLED is refused, and the unconditional result write
            # that followed clobbered the reconciled projection with
            # `str(CancelledError)` — an empty error — under a cancelled
            # status. The runner's CancelledError handler owns the whole
            # cancellation disposition; every other exception keeps the
            # fail-fast disposition below.
            if not isinstance(exc, asyncio.CancelledError):
                await self.update_status(task_id, TaskStatus.FAILED)
                self.set_result(task_id, TaskResult(error=str(exc)))
            await logger.aexception("task_failed", task_id=task_id)
            raise
        finally:
            self._claimed.discard(task_id)


# Singleton — replaced by DI in production
_queue: TaskQueue | None = None


def get_task_queue() -> TaskQueue:
    global _queue
    if _queue is None:
        _queue = TaskQueue()
    return _queue


def reset_task_queue() -> None:
    """Drop the process singleton, so a later lifespan can install a fresh one.

    Startup refuses to replace a queue that already accepted tasks, which is
    right — a queued task cannot be given a Run after the fact. But shutdown
    never cleared it, so any interpreter that ran the FastAPI lifespan twice
    after serving traffic (an embedded server, a TestClient reused across
    modules) could not start again. Teardown clearing the singleton is what
    makes the startup check a guard rather than a one-shot latch.
    """
    global _queue
    _queue = None


def configure_task_queue(
    *,
    admitter: TaskAdmitter | None,
    idempotency_store: TaskIdempotencyStore | None = None,
    acceptance_policy: TaskAcceptancePolicy | None = None,
) -> TaskQueue:
    """Install the process singleton with a Run admitter wired (#41).

    Call once at startup, before anything resolves `get_task_queue`. FastAPI
    routes depend on the singleton, so the admitter has to reach it here rather
    than at each call site — and it has to be installed before the first
    submission, because a task admitted without a Run cannot be given one
    afterwards without inventing its execution history. The idempotency store
    rides along for the same reason (#1176): a claim tier chosen after the
    first submission would leave those first submissions unreconcilable.
    The acceptance policy (#2315) is installed here too, for the same
    before-the-first-submission reason: a policy that arrives after traffic
    would split admissions into a pre-policy and post-policy regime.
    """
    global _queue
    if _queue is not None and _queue._tasks:
        raise RuntimeError(
            "configure_task_queue() called after tasks were submitted; the "
            "already-queued tasks have no Run and cannot be given one"
        )
    _queue = TaskQueue(
        admitter=admitter,
        idempotency_store=idempotency_store,
        acceptance_policy=acceptance_policy,
    )
    return _queue
