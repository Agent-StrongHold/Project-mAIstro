"""Canvas adapter onto the canonical Run -> NodeRun -> Attempt spine (#735).

Canvas owns generation receipts, assets, layer state, queue claims and retry
policy. It does not own a second execution history. This adapter binds Canvas to
one already-authorized Workspace/Project and records physical provider work in
the public canonical RunStore without teaching core anything about Canvas.
"""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar, cast

from maistro.graph.definitions import Edge, Graph, Node
from maistro.observability.correlation import bind_execution_context
from maistro.runs.lifecycle import transition_path
from maistro.runs.model import (
    TERMINAL_ATTEMPT_STATUSES,
    TERMINAL_RUN_STATUSES,
    Attempt,
    AttemptStatus,
    CancellationCause,
    NodeRun,
    Run,
    RunStatus,
)
from maistro.runs.reconciliation import AttemptLifecycleReconciler
from maistro.runs.service import RunExecutionService
from maistro.runs.sources import ADMISSION_SOURCE
from maistro.runs.store import RunCursor, RunIntegrityError, RunStore, run_cursor_key
from maistro.runtime import ExecutionRuntime, PythonExecutionRuntime

_CANONICAL_RUN_PARAM = "canonical_run_id"
_CANVAS_SOURCE = "canvas_generation"
_CANVAS_EXECUTOR_ID = "canvas_job_runner"
_CANVAS_OPERATION_KEY = "canvas_operation_id"
_CANVAS_RECEIPT = "canvas_receipt"
_CANVAS_ORG = "canvas_org_id"
#: Finite canonical Attempt lease so dead-worker fencing can use the
#: authorized ``reclaim_expired_attempt`` writer (CANCELLED+RECOVERED) rather
#: than a generic CANCELLED that P4b typed reconciliation refuses (#232 / #735).
_CANVAS_ATTEMPT_LEASE_TTL = timedelta(seconds=300)

T = TypeVar("T")


def canonical_run_id(params: dict[str, object]) -> str | None:
    """Return the canonical Run correlated into a Canvas job's JSON params."""

    value = params.get(_CANONICAL_RUN_PARAM)
    return value if isinstance(value, str) and value else None


def correlate_run(params: dict[str, object], run_id: str) -> None:
    """Persist a Run correlation in the job's already-durable JSON payload."""

    params[_CANONICAL_RUN_PARAM] = run_id


def _stages(action: str) -> tuple[str, ...]:
    if action == "reference":
        return (
            "reference.hero",
            "reference.side",
            "reference.back",
            "reference.three-quarter",
        )
    return (action,)


def _node_id(job_id: str, stage: str) -> str:
    return f"canvas:{job_id}:{stage}"


def _acting_principal_id(run: Run) -> str:
    """The principal the Run acts for (#2464).

    ``acting_principal_id`` is what accounting attributes to; the model
    backfills it from ``actor_principal_id`` on rows that only carried the
    latter. Blank means the Run named no principal, and the effect files as
    "system" rather than guessing an identity.
    """
    return run.acting_principal_id or run.actor_principal_id or ""


class CanvasCanonicalExecution:
    """Record Canvas physical execution in one bound canonical scope.

    The Workspace/Project are constructor bindings supplied by the caller after
    authorization. Canvas never derives either from ``org_id``, a canvas id, a
    layer id, or a standalone placeholder.
    """

    def __init__(
        self,
        run_store: RunStore,
        *,
        workspace_id: str,
        project_id: str,
        runtime: ExecutionRuntime | None = None,
    ) -> None:
        if not workspace_id.strip():
            raise ValueError("workspace_id must be a non-empty string")
        if not project_id.strip():
            raise ValueError("project_id must be a non-empty string")
        self._runs = run_store
        self._workspace_id = workspace_id
        self._project_id = project_id
        self._service = RunExecutionService(
            store=run_store,
            runtime=runtime or PythonExecutionRuntime(),
            lease_ttl=_CANVAS_ATTEMPT_LEASE_TTL,
        )
        # Canvas's own worker lease remains the product death signal; the
        # canonical Attempt lease is finite so recovered fencing can use the
        # authorized reclaim writer (#735 / #232 P4b) instead of inventing
        # RECOVERED after a generic CANCELLED.
        self._reconciler = AttemptLifecycleReconciler(run_store)

    async def admit(
        self,
        *,
        job_id: str,
        canvas_id: str,
        layer_id: str,
        action: str,
        actor_principal_id: str | None,
        operation_id: str | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> str:
        """Create or recover exactly one canonical Run for one Canvas operation.

        The Run is the durable admission intent. It is inserted directly in
        ``QUEUED`` state, so there is no second lifecycle commit between Run
        admission and receipt creation. The receipt is a separate projection;
        if the process dies before it is written, ``reconcile_admissions``
        rebuilds it from this durable provenance.

        The pre-admission lookup below is a scan, not a lock: two workers
        racing the same ``Idempotency-Key`` can both pass it before either
        inserts. What makes admission atomic anyway is ``canvas_job_id``
        itself -- deterministic from ``(org_id, operation_id)`` before this
        is ever called -- carrying a real unique claim on every backend
        (migration 039 for PostgreSQL/SQLite; the in-memory store's own claim
        dict for tests and the homelab). The loser's insert is refused, and
        it re-reads the durable scan to adopt the winner instead of leaving a
        second, orphaned Run behind.
        """

        existing = await self._find_admitted(job_id=job_id, operation_id=operation_id)
        if existing is not None:
            return self._adopt_or_reject(
                existing, receipt=receipt, operation_id=operation_id, job_id=job_id
            )

        stages = _stages(action)
        nodes = [
            Node(
                node_id=_node_id(job_id, stage),
                node_type=f"canvas.{stage}",
                name=f"Canvas {stage}",
                parameters={"canvas_id": canvas_id, "layer_id": layer_id},
                metadata={"canvas_stage": stage},
            )
            for stage in stages
        ]
        edges: list[Edge] = []
        if action == "reference":
            hero = _node_id(job_id, "reference.hero")
            edges = [Edge(from_node=hero, to_node=_node_id(job_id, stage)) for stage in stages[1:]]
        graph = Graph(
            graph_id=f"canvas:{job_id}",
            workspace_id=self._workspace_id,
            project_id=self._project_id,
            name=f"Canvas generation {job_id}",
            nodes=nodes,
            edges=edges,
            metadata={"canvas_job_id": job_id},
        )
        provenance: dict[str, Any] = {
            ADMISSION_SOURCE: _CANVAS_SOURCE,
            "canvas_job_id": job_id,
            "canvas_id": canvas_id,
            "layer_id": layer_id,
            "canvas_action": action,
        }
        if operation_id is not None:
            provenance[_CANVAS_OPERATION_KEY] = operation_id
        receipt_org = provenance.get(_CANVAS_ORG)
        if receipt_org is None and isinstance(receipt, dict):
            candidate_org = receipt.get("org_id")
            if isinstance(candidate_org, str):
                provenance[_CANVAS_ORG] = candidate_org
        if receipt is not None:
            # This is the recovery record, not an execution result. Keeping
            # admission inputs in canonical provenance makes the Run alone
            # sufficient to reconstruct a missing Canvas receipt.
            provenance[_CANVAS_RECEIPT] = dict(receipt)
        try:
            run = await self._service.create_run(
                graph,
                actor_principal_id=actor_principal_id,
                provenance=provenance,
                initial_status=RunStatus.QUEUED,
            )
        except Exception:
            # The durable canvas_job_id claim (migration 039) refused a
            # concurrent winner's insert, or the in-memory store's mirror of
            # it did. Re-read rather than assume: a genuine, unrelated
            # failure has no winner to find and re-raises unchanged.
            winner = await self._find_admitted(job_id=job_id, operation_id=operation_id)
            if winner is None:
                raise
            return self._adopt_or_reject(
                winner, receipt=receipt, operation_id=operation_id, job_id=job_id
            )
        return run.run_id

    @staticmethod
    def _adopt_or_reject(
        existing: Run,
        *,
        receipt: dict[str, Any] | None,
        operation_id: str | None,
        job_id: str,
    ) -> str:
        """Reuse an already-admitted Run, or refuse a conflicting retry.

        Shared by the pre-admission lookup and the post-conflict re-read, so
        the two answer a retried operation identically whichever path found it.
        """
        recorded = existing.provenance.get(_CANVAS_RECEIPT)
        if receipt is not None and recorded is not None and recorded != receipt:
            raise RunIntegrityError(
                f"Canvas operation {operation_id or job_id!r} was retried with different inputs"
            )
        return existing.run_id

    async def _find_admitted(
        self,
        *,
        job_id: str,
        operation_id: str | None,
    ) -> Run | None:
        """Find an earlier durable admission without an in-memory index."""
        candidates: list[Run] = []
        for status in RunStatus:
            candidates.extend(
                await self._runs.list_by_status(status, limit=10_000, project_id=self._project_id)
            )
        for run in candidates:
            provenance = run.provenance
            if provenance.get(ADMISSION_SOURCE) != _CANVAS_SOURCE:
                continue
            if provenance.get("canvas_job_id") == job_id:
                return run
            if operation_id is not None and provenance.get(_CANVAS_OPERATION_KEY) == operation_id:
                return run
        return None

    async def reconcile_admissions(self, canvas_store: Any, *, limit: int = 100) -> list[Any]:
        """Repair Canvas receipts from canonical admission facts after restart.

        The canonical Run is deliberately scanned, not a process-local map. A
        missing receipt is recreated only from immutable admission provenance;
        a completed Run is projected as successful only when completed Attempt
        evidence supplies its result paths. Thus a recovery tick cannot invent
        a successful Canvas result.

        The store's own ``admission_source`` filter is pushed into the query,
        so a page is Canvas-admitted rows only -- never crowded out by other
        sources' Runs in the same status. And within one status this walks
        every matching page via the store's oldest-first cursor (mirroring
        `Container.execute_admitted_runs`), not only the first: a fixed
        ``limit``-sized read of just the first page left a missing receipt
        past it permanently unreconciled once enough older, already-healthy
        rows sat ahead of it (#666-shaped starvation).
        """
        if limit <= 0:
            raise ValueError("limit must be positive")
        seen: set[str] = set()
        repaired: list[Any] = []
        for status in RunStatus:
            after: RunCursor | None = None
            while True:
                runs = await self._runs.list_by_status(
                    status,
                    limit=limit,
                    project_id=self._project_id,
                    admission_source=_CANVAS_SOURCE,
                    after=after,
                )
                if not runs:
                    break
                for run in runs:
                    after = run_cursor_key(run)
                    if run.run_id in seen:
                        continue
                    seen.add(run.run_id)
                    job = await self._reconcile_admission(run, canvas_store)
                    if job is not None:
                        repaired.append(job)
                if len(runs) < limit:
                    break
        return repaired

    async def _reconcile_admission(self, run: Run, canvas_store: Any) -> Any | None:
        """Rebuild or terminally project one receipt named by a canonical Run."""
        from maistro_canvas.types import GenerationJobRecord, JobStatus

        provenance = run.provenance
        job_id = provenance.get("canvas_job_id")
        org_id = provenance.get(_CANVAS_ORG)
        receipt = provenance.get(_CANVAS_RECEIPT)
        if not isinstance(job_id, str) or not isinstance(org_id, str):
            # Old Canvas Runs predate the recovery payload. They remain visible
            # to canonical recovery, but cannot be safely fabricated as a job.
            return None
        job = await canvas_store.get_job(job_id, org_id=org_id)
        if job is None:
            if not isinstance(receipt, dict):
                return None
            params = dict(receipt.get("params", {}))
            correlate_run(params, run.run_id)
            job = GenerationJobRecord(
                id=job_id,
                layer_id=str(provenance.get("layer_id", "")),
                canvas_id=str(provenance.get("canvas_id", "")),
                action=str(receipt.get("action", provenance.get("canvas_action", "generate"))),
                status=JobStatus.PENDING,
                model_id=str(receipt.get("model_id", "")),
                prompt=str(receipt.get("prompt", "")),
                params=params,
                org_id=org_id,
            )
            if run.status in {RunStatus.FAILED, RunStatus.TIMED_OUT}:
                job.status = JobStatus.FAILED
                job.error_message = run.error or "Canonical Canvas Run failed during admission"
            elif run.status is RunStatus.CANCELLED:
                job.status = JobStatus.CANCELLED
            elif run.status is RunStatus.COMPLETED:
                # A missing receipt cannot prove the domain result. Retire the
                # projection as failed rather than claiming Canvas succeeded.
                job.status = JobStatus.FAILED
                job.error_message = "Canvas receipt was missing after canonical completion"
            try:
                return await canvas_store.create_job(job, org_id=org_id)
            except Exception:
                # Another recovery worker may have won the insert. Re-read the
                # durable identity and let the next branch reconcile it.
                job = await canvas_store.get_job(job_id, org_id=org_id)
                if job is None:
                    raise

        correlated = canonical_run_id(job.params)
        if correlated != run.run_id:
            raise RunIntegrityError(
                f"Canvas job {job.id!r} correlates {correlated!r}, expected {run.run_id!r}"
            )
        return await self._project_receipt(job, run, canvas_store)

    async def _project_receipt(  # noqa: C901 - terminal projection is an explicit state table
        self, job: Any, run: Run, canvas_store: Any
    ) -> Any:
        from maistro_canvas.types import JobLeaseLostError, JobStatus

        # The projection is computed from a detached read; the write is a
        # compare-and-set on what was read. Without it a stale copy (read
        # before a reap and re-claim) could put the receipt back to an older
        # status and attempt count over a live claim (Codex #1560).
        read_status, read_attempts = job.status, job.attempts
        changed = False
        if run.status in {RunStatus.FAILED, RunStatus.TIMED_OUT}:
            target = JobStatus.FAILED
            if job.error_message != (run.error or "Canonical Canvas Run failed"):
                job.error_message = run.error or "Canonical Canvas Run failed"
                changed = True
        elif run.status is RunStatus.CANCELLED:
            target = JobStatus.CANCELLED
        elif run.status is RunStatus.COMPLETED:
            paths = await self._completed_paths(run.run_id)
            if paths is None:
                target = JobStatus.FAILED
                job.error_message = "Canonical completion has no completed Canvas Attempt evidence"
            else:
                target = JobStatus.DONE
                if job.result_paths != paths:
                    job.result_paths = paths
                    changed = True
        elif (
            job.status == JobStatus.RUNNING
            and job.lease_expires_at is not None
            and job.lease_expires_at > datetime.now(UTC)
        ):
            # A worker can hold a live RUNNING lease while its canonical Run
            # is still momentarily QUEUED/CREATED -- the narrow window before
            # `_execute_stage` advances it. Flipping the receipt back to
            # PENDING here, without checking the lease, is exactly what would
            # let `claim_next_pending` hand the same job to a second worker
            # and dispatch the provider twice. Only the lease reaper
            # (`reap_expired_leases`) may decide a worker is lost; recovery
            # leaves a live lease alone. (Compared with `==`, not `is`:
            # `JobStatus` is a StrEnum and a store that hydrates the column
            # as a plain string must still take this branch -- found live in
            # the #93 two-worker race, where the guard silently never fired.)
            target = job.status
        elif (
            job.status == JobStatus.RUNNING
            and run.status in {RunStatus.CREATED, RunStatus.QUEUED}
            and job.attempts >= job.max_attempts
        ):
            # A lost worker at its retry ceiling: requeueing it would let the
            # next claim run the provider past ``max_attempts``. Hand it to
            # the lease reaper instead -- no holder, an expired lease stamp --
            # whose exhausted branch fails it through canonical reconciliation.
            target = job.status
            if job.leased_by is not None:
                job.leased_by = None
                changed = True
            if job.lease_expires_at is None:
                job.lease_expires_at = datetime.now(UTC)
                changed = True
        else:
            # Only CREATED/QUEUED are admission states. Once canonical work is
            # RUNNING, recovery must not turn an owned Canvas lease back into
            # PENDING and create a duplicate provider dispatch.
            target = (
                JobStatus.PENDING
                if run.status in {RunStatus.CREATED, RunStatus.QUEUED}
                else job.status
            )
            if run.status is RunStatus.QUEUED and job.status == JobStatus.RUNNING:
                changed = True
        if job.status != target:
            job.status = target
            changed = True
        if target in {JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED}:
            if job.completed_at is None:
                job.completed_at = datetime.now(UTC)
                changed = True
            if job.leased_by is not None or job.lease_expires_at is not None:
                job.leased_by = None
                job.lease_expires_at = None
                changed = True
        if changed:
            try:
                return await canvas_store.update_job(
                    job,
                    org_id=job.org_id,
                    expected_status=read_status,
                    expected_attempts=read_attempts,
                )
            except JobLeaseLostError:
                # A newer writer moved the receipt; the next tick re-projects
                # from its current state.
                return await canvas_store.get_job(job.id, org_id=job.org_id)
        return job

    async def project_receipt(self, job: Any, canvas_store: Any) -> Any | None:
        """Re-project one non-terminal receipt from its Run's terminal truth.

        ``cancel`` is a durable no-op once the Run is terminal, so a receipt
        that still reads PENDING/RUNNING while its bound Run already completed
        or failed cannot learn that from ``cancel`` itself. This projects the
        receipt through the same state table admission recovery uses, so the
        receipt adopts the Run's terminal state instead of being relabelled
        over it (#735). Returns ``None`` when the Run is not terminal or the
        receipt carries no Run correlation; the caller then keeps its own
        disposition.
        """
        run_id = canonical_run_id(job.params)
        if run_id is None:
            return None
        run = await self._require_run(run_id)
        if run.status not in TERMINAL_RUN_STATUSES:
            return None
        return await self._project_receipt(job, run, canvas_store)

    async def _completed_paths(self, run_id: str) -> list[str] | None:
        """Read result paths only from completed canonical Attempts."""
        paths: list[str] = []
        node_runs = await self._runs.list_node_runs(run_id)
        if not node_runs:
            return None
        for node_run in node_runs:
            attempts = await self._runs.list_attempts(node_run.node_run_id)
            completed = next(
                (
                    attempt
                    for attempt in reversed(attempts)
                    if attempt.status is AttemptStatus.COMPLETED
                ),
                None,
            )
            if completed is None or not isinstance(completed.result, list):
                return None
            if not all(isinstance(path, str) for path in completed.result):
                return None
            paths.extend(completed.result)
        return paths

    async def execute_stage(
        self,
        run_id: str,
        stage: str,
        operation: Callable[[], Awaitable[T]],
        *,
        timeout_s: float | None = None,
    ) -> T:
        """Execute or retry one Canvas stage under one canonical NodeRun.

        A stage that already completed is replayed from durable Attempt evidence,
        not sent to the provider again. A failed previous try is retried under
        the same NodeRun, leaving both Attempts inspectable.

        ``timeout_s`` is enforced by the canonical Runtime, not by cancelling
        the caller: a deadline must be recorded as a ``TIMED_OUT`` Attempt the
        NodeRun can retry. Cancelling the awaiting task instead reads as a
        *requested* cancellation, which terminalizes the NodeRun and the Run
        and breaks every remaining Canvas retry (Codex #1560).
        """

        run = await self._require_run(run_id)
        node_id = self._stage_node_id(run, stage)
        node_run = await self._node_run(run_id, node_id)

        if node_run is not None and node_run.status is RunStatus.COMPLETED:
            attempts = await self._runs.list_attempts(node_run.node_run_id)
            completed = next(
                (
                    attempt
                    for attempt in reversed(attempts)
                    if attempt.status is AttemptStatus.COMPLETED
                ),
                None,
            )
            if completed is None:
                raise RunIntegrityError(
                    f"completed Canvas NodeRun {node_run.node_run_id!r} has no completed Attempt"
                )
            return await self._project_stage_result(run_id, stage, cast(T, completed.result))

        # The Run row is the attribution authority for everything this stage
        # files (#2464): bind its durable Workspace/Project onto the ambient
        # execution context from the record just read — never from this
        # composition's configuration. A job claimed by a differently-scoped
        # worker then cannot attribute its provider effects to the worker's
        # scope: the governed image client resolves its Binding against this
        # context and refuses a mismatch before any provider dispatch. The
        # Run's acting principal rides along for the same reason: quota and
        # audit attribute the physical effect to the identity the Run was
        # admitted for, not to the worker process.
        with bind_execution_context(
            workspace_id=run.workspace_id,
            project_id=run.project_id,
            actor_id=_acting_principal_id(run),
        ):
            await self._resume_for_execution(run_id)
            captured: list[T] = []

            async def _execute(_work_item: object, _context: object) -> T:
                result = await operation()
                captured.append(result)
                return result

            context = {"run_id": run_id, "node_id": node_id, "canvas_stage": stage}
            if node_run is None:
                _node_run_record, attempt = await self._service.execute_node(
                    run_id,
                    node_id,
                    None,
                    context,
                    executor=_execute,
                    executor_id=_CANVAS_EXECUTOR_ID,
                    timeout_s=timeout_s,
                )
            else:
                attempts = await self._runs.list_attempts(node_run.node_run_id)
                active = next(
                    (
                        item
                        for item in reversed(attempts)
                        if item.status not in TERMINAL_ATTEMPT_STATUSES
                    ),
                    None,
                )
                if active is not None:
                    # The Canvas lease was reclaimed but the physical Attempt can
                    # still say RUNNING after a dead worker. Settle/fence it first;
                    # then re-enter from persisted truth. If the old worker actually
                    # completed in the race, the recursive read returns that result
                    # instead of issuing a duplicate provider effect.
                    await self._settle_abandoned_attempt(
                        active,
                        error="Canvas worker lease was reclaimed before retry",
                        cancellation=CancellationCause.RECOVERED,
                    )
                    return await self.execute_stage(run_id, stage, operation, timeout_s=timeout_s)
                attempt = await self._service.retry_node(
                    node_run.node_run_id,
                    None,
                    context,
                    executor=_execute,
                    executor_id=_CANVAS_EXECUTOR_ID,
                    timeout_s=timeout_s,
                )
            if captured:
                return await self._project_late_captured_output(run_id, stage, attempt, captured)
            if attempt.status is AttemptStatus.COMPLETED:
                return await self._project_stage_result(run_id, stage, cast(T, attempt.result))
            raise RunIntegrityError(
                f"Canvas stage {stage!r} returned without a completed Attempt result"
            )

    async def _project_late_captured_output(
        self,
        run_id: str,
        stage: str,
        attempt: Attempt,
        captured: list[T],
    ) -> T:
        """Project the executor's captured output only behind a COMPLETED Attempt.

        Captured output is local evidence, not the fence (#735): an Attempt
        reclaimed (or fenced) while the provider call was in flight settles
        CANCELLED, and that persisted record outranks the late output.
        Projecting it would return stale provider work as the stage result --
        or, for an empty hero list, complete the Run.
        """
        if attempt.status is not AttemptStatus.COMPLETED:
            raise RunIntegrityError(
                f"Canvas stage {stage!r} captured output but its Attempt is "
                f"{attempt.status.value!r}; persisted evidence refuses "
                "the late projection"
            )
        return await self._project_stage_result(run_id, stage, captured[0])

    async def cancel(self, run_id: str) -> RunStatus:
        """Cancel live physical work and terminalize observed logical work.

        Returns the Run's terminal status after the call: ``CANCELLED`` when
        this cancel won (or an earlier cancel had already committed), or the
        already-committed terminal status of a different winner — a terminal
        failure that landed while this cancel was in flight — so the caller
        can project the receipt onto the winner instead of relabelling it
        cancelled over committed canonical truth (#2820).
        """

        run = await self._require_run(run_id)
        if run.status in TERMINAL_RUN_STATUSES:
            return run.status
        for node_run in await self._runs.list_node_runs(run_id):
            attempts = await self._runs.list_attempts(node_run.node_run_id)
            active = next(
                (
                    item
                    for item in reversed(attempts)
                    if item.status not in TERMINAL_ATTEMPT_STATUSES
                ),
                None,
            )
            if active is not None:
                await self._settle_abandoned_attempt(
                    active,
                    error="Canvas generation cancelled",
                    cancellation=CancellationCause.REQUESTED,
                )

        # A failed Attempt is intentionally parked while Canvas still owns a
        # retry decision. User cancellation *is* that decision: don't retry.
        # Terminalize every observed unfinished NodeRun so the canonical logical
        # record does not keep saying WAITING after the receipt says CANCELLED.
        await self._terminalize_observed_nodes(
            run_id,
            RunStatus.CANCELLED,
            error="Canvas generation cancelled",
        )
        refreshed = await self._require_run(run_id)
        if refreshed.status not in TERMINAL_RUN_STATUSES:
            await self._runs.transition_run(run_id, RunStatus.CANCELLED)
            return RunStatus.CANCELLED
        return refreshed.status

    async def fail(self, run_id: str, error: str) -> RunStatus:
        """Terminalize a job whose Canvas retry budget is exhausted.

        A worker can disappear while its canonical Attempt is still RUNNING. On
        the final Canvas lease there will be no subsequent retry to fence that
        stale Attempt, so settle it as recovered physical cancellation first.
        The Canvas retry policy then changes the current NodeRun from parked to
        FAILED before terminalizing the Run, making "no more retry" canonical at
        both logical levels.

        Returns the Run's terminal status after the call: ``FAILED`` when this
        failure reconciliation won, or the already-committed terminal status
        of a different winner — a cancel or completion that landed while the
        receipt lagged — so the caller projects the receipt onto that winner
        rather than fabricating a failure over it (#2820).
        """

        run = await self._require_run(run_id)
        if run.status in TERMINAL_RUN_STATUSES:
            return run.status
        await self._abandon_active_attempts(run_id, error)
        run = await self._require_run(run_id)
        if run.status in TERMINAL_RUN_STATUSES:
            return run.status
        if run.status is not RunStatus.RUNNING:
            await self._resume_for_execution(run_id)
        await self._terminalize_observed_nodes(run_id, RunStatus.FAILED, error=error)
        failed = await self._runs.transition_run(run_id, RunStatus.FAILED, error=error)
        return failed.status

    async def _project_stage_result(self, run_id: str, stage: str, result: T) -> T:
        """Apply Canvas-only completion policy after physical evidence is durable.

        Reference generation intentionally stops after the hero call when the
        provider returns no URL. That is existing Canvas behavior and a completed
        job receipt, not a request to execute three impossible refine stages.
        Generic Run reconciliation cannot infer that conditional short-circuit
        from the Graph alone, so Canvas closes the Run explicitly while leaving
        the unexecuted stages absent rather than fabricating NodeRuns/Attempts.
        """

        if stage != "reference.hero" or result != []:
            return result
        run = await self._require_run(run_id)
        if run.status is RunStatus.RUNNING:
            await self._runs.transition_run(run_id, RunStatus.COMPLETED, result=[])
        elif run.status is not RunStatus.COMPLETED:
            raise RunIntegrityError(
                f"Canvas reference short-circuit cannot complete Run from {run.status.value!r}"
            )
        return result

    async def _terminalize_observed_nodes(
        self,
        run_id: str,
        target: RunStatus,
        *,
        error: str,
    ) -> None:
        """Apply Canvas's final retry/cancel decision to materialized NodeRuns."""

        if target not in {RunStatus.FAILED, RunStatus.CANCELLED}:
            raise ValueError("Canvas terminal node projection must be failed or cancelled")
        for node_run in await self._runs.list_node_runs(run_id):
            if node_run.status in TERMINAL_RUN_STATUSES:
                continue
            current = node_run
            for status in transition_path(current.status, target):
                current = await self._runs.transition_node_run(
                    current.node_run_id,
                    status,
                    error=error if status is target else None,
                )

    async def _abandon_active_attempts(self, run_id: str, error: str) -> None:
        """Fence Canvas-worker-loss Attempts before terminal receipt failure."""

        for node_run in await self._runs.list_node_runs(run_id):
            attempts = await self._runs.list_attempts(node_run.node_run_id)
            active = next(
                (
                    attempt
                    for attempt in reversed(attempts)
                    if attempt.status not in TERMINAL_ATTEMPT_STATUSES
                ),
                None,
            )
            if active is not None:
                await self._settle_abandoned_attempt(
                    active,
                    error=error,
                    cancellation=CancellationCause.RECOVERED,
                )

    async def _race_or_require_terminal(self, attempt_id: str) -> Attempt:
        raced = await self._runs.get_attempt(attempt_id)
        if raced is None or raced.status not in TERMINAL_ATTEMPT_STATUSES:
            raise RunIntegrityError(
                f"Canvas Attempt {attempt_id!r} could not be settled to a terminal status"
            )
        return raced

    async def _reclaim_recovered_attempt(self, persisted: Attempt) -> Attempt:
        """Fence a dead-worker Attempt via authorized CANCELLED+RECOVERED reclaim."""
        lease = persisted.execution_lease
        if lease is None:
            raise RunIntegrityError(
                f"active Canvas Attempt {persisted.attempt_id!r} has no execution lease"
            )
        moment = datetime.now(UTC)
        if lease.expires_at is not None and lease.expires_at > moment:
            moment = lease.expires_at + timedelta(microseconds=1)
        try:
            terminal = await self._runs.reclaim_expired_attempt(persisted.attempt_id, now=moment)
        except Exception:
            return await self._race_or_require_terminal(persisted.attempt_id)
        if terminal is None:
            return await self._race_or_require_terminal(persisted.attempt_id)
        return terminal

    async def _settle_abandoned_attempt(
        self,
        attempt: Attempt,
        *,
        error: str,
        cancellation: CancellationCause,
    ) -> None:
        """Best-effort stop, then durably fence one stale physical Attempt."""

        with contextlib.suppress(Exception):
            await self._service.cancel_attempt(attempt.attempt_id)

        persisted = await self._runs.get_attempt(attempt.attempt_id)
        if persisted is None:
            raise RunIntegrityError(f"Canvas Attempt {attempt.attempt_id!r} disappeared")
        if persisted.status in TERMINAL_ATTEMPT_STATUSES:
            await self._reconciler.reconcile(persisted, cancellation=cancellation)
            return

        lease = persisted.execution_lease
        if lease is None:
            raise RunIntegrityError(
                f"active Canvas Attempt {persisted.attempt_id!r} has no execution lease"
            )

        if cancellation is CancellationCause.RECOVERED:
            # Authorized P2a writer — no generic CANCELLED (#232 Codex P1 / #735).
            terminal = await self._reclaim_recovered_attempt(persisted)
            await self._reconciler.reconcile(terminal, cancellation=cancellation)
            return

        try:
            terminal = await self._runs.transition_attempt(
                persisted.attempt_id,
                AttemptStatus.CANCELLED,
                error=error,
                fencing_token=lease.fencing_token,
            )
        except Exception:
            # The old worker may have won the terminal write after our read. Do
            # not turn that benign race into a second effect; accept only a
            # persisted terminal answer and re-raise every other failure.
            raced = await self._runs.get_attempt(persisted.attempt_id)
            if raced is None or raced.status not in TERMINAL_ATTEMPT_STATUSES:
                raise
            terminal = raced
        await self._reconciler.reconcile(terminal, cancellation=cancellation)

    async def _require_run(self, run_id: str) -> Run:
        run = await self._runs.get_run(run_id)
        if run is None:
            raise RunIntegrityError(f"Canvas canonical Run {run_id!r} does not exist")
        return run

    async def _resume_for_execution(self, run_id: str) -> None:
        run = await self._require_run(run_id)
        if run.status is RunStatus.CREATED:
            await self._runs.transition_run(run_id, RunStatus.QUEUED)
            run = await self._require_run(run_id)
        if run.status in {RunStatus.QUEUED, RunStatus.WAITING}:
            await self._runs.transition_run(run_id, RunStatus.RUNNING)
            return
        if run.status is RunStatus.RUNNING:
            return
        if run.status in TERMINAL_RUN_STATUSES:
            raise RunIntegrityError(
                f"Canvas canonical Run {run_id!r} is terminal ({run.status.value})"
            )
        raise RunIntegrityError(
            f"Canvas canonical Run {run_id!r} cannot execute from {run.status.value!r}"
        )

    @staticmethod
    def _stage_node_id(run: Run, stage: str) -> str:
        graph = run.graph.materialize()
        matches = [
            node.node_id for node in graph.nodes if node.metadata.get("canvas_stage") == stage
        ]
        if len(matches) != 1:
            raise RunIntegrityError(
                f"Canvas Run has {len(matches)} nodes for stage {stage!r}; expected exactly one"
            )
        return matches[0]

    async def _node_run(self, run_id: str, node_id: str) -> NodeRun | None:
        matches = [
            node_run
            for node_run in await self._runs.list_node_runs(run_id)
            if node_run.node_id == node_id
        ]
        if len(matches) > 1:
            raise RunIntegrityError(
                f"Canvas Run {run_id!r} has duplicate NodeRuns for node {node_id!r}"
            )
        return matches[0] if matches else None


__all__ = [
    "CanvasCanonicalExecution",
    "canonical_run_id",
    "correlate_run",
]
