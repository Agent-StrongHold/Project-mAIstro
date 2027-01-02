"""RunStore-compatible lifecycle view over durable Graph persistence.

The durable Graph record carries projections of canonical Run/NodeRun/Attempt
rows. When a canonical RunStore is wired, identity and physical lifecycle live
there; this adapter keeps the graph checkpoint synchronized without minting a
second execution universe.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from maistro.runs.lifecycle import (
    InvalidLifecycleTransition,
    compensate_unlaunched_attempt,
    lease_is_expired,
    reclaim_attempt,
    recover_leaseless_orphaned_attempt,
    recover_orphaned_attempt,
    renew_attempt_lease,
    renewed_lease,
    transition_attempt,
    transition_node_run,
    transition_run,
)
from maistro.runs.model import (
    TERMINAL_ATTEMPT_STATUSES,
    TERMINAL_RUN_STATUSES,
    AcceptedNodeOutcome,
    Attempt,
    AttemptStatus,
    CancellationCause,
    ExecutionLease,
    NodeRun,
    Run,
    RunStatus,
    evidence_values_equal,
)
from maistro.runs.recovered_disposition import (
    materialize_recovered_disposition_plan,
    plan_recovered_attempt_disposition,
)
from maistro.runs.store import (
    DEFAULT_RECLAIM_BATCH,
    ActiveAttemptExists,
    AttemptNotFound,
    RunIntegrityError,
    RunStore,
    StaleExecutionFence,
    attempt_fence_for_node_transition,
)

from .protocol import DurableRunStore
from .types import DurableRunRecord


def _supplies_new_evidence(
    node_run: NodeRun,
    *,
    accepted_outcome: AcceptedNodeOutcome | None,
) -> bool:
    """Whether a same-status transition call carries evidence the row lacks (#1334).

    A same-status call that carries nothing new must stay a no-op: the store's
    own validator refuses a completed->completed transition outright, so
    re-deriving an idempotent replay through it would turn every replay into a
    failure. An accepted outcome the canonical row does not hold yet is the
    one same-status call the store can still adjudicate -- the legacy
    migration the reconciler performs on a pre-acceptance COMPLETED NodeRun
    -- and skipping the store there silently dropped the accepted outcome
    from both the canonical row and this record's projection. The store's
    migration validator -- not this adapter -- decides whether the
    attachment is a repair or a disagreement.

    A differing ``result`` or ``error`` text is deliberately not evidence.
    The lifecycle table has no same-status edges, so outside that one
    migration the canonical store can never accept a same-status move: the
    call could not repair anything, only convert the idempotent replay into
    a guaranteed failure. The race every in-flight cancellation runs (#1332's
    regression) is exactly that replay: `RunExecutionService.cancel_run`
    fences the Run through the canonical store, whose cascade settles open
    NodeRuns with the cascade's own error narrative; the walk's registered
    executor then replays the cancellation through this adapter over a
    projection that still reads running and a caller-supplied error text.
    `RunStore._refuse_under_terminal_run` rightly freezes that closed history
    -- so the adapter must not ask. The replay below converges the projection
    to the canonical row instead of raising.
    """
    held = node_run.accepted_outcome
    return accepted_outcome is not None and not _same_accepted_facts(held, accepted_outcome)


def _refuse_superseded_attempt(
    record: DurableRunRecord,
    node_run_id: str,
    *,
    expected_current_attempt_id: str | None,
    accepted_outcome: AcceptedNodeOutcome | None,
) -> None:
    fence = attempt_fence_for_node_transition(expected_current_attempt_id, accepted_outcome)
    if fence is None:
        return
    attempts = [attempt for attempt in record.attempts if attempt.node_run_id == node_run_id]
    current = max(attempts, key=lambda attempt: attempt.ordinal, default=None)
    if current is not None and current.attempt_id != fence:
        raise RunIntegrityError(f"Attempt {fence!r} was superseded by {current.attempt_id!r}")


def _same_accepted_facts(
    held: AcceptedNodeOutcome | None,
    supplied: AcceptedNodeOutcome,
) -> bool:
    """Compare accepted logical facts while ignoring acceptance wall-clock time."""
    if held is None:
        return False
    return (
        held.node_run_id == supplied.node_run_id
        and held.attempt_result == supplied.attempt_result
        and held.logical_status is supplied.logical_status
        and evidence_values_equal(held.result, supplied.result)
        and held.error == supplied.error
    )


def _require_same_creation_contract(
    candidate: Attempt,
    *,
    runtime_id: str,
    executor_id: str,
    deadline_at: datetime | None,
    resume_checkpoint_id: str | None,
    lease_holder: str | None,
) -> None:
    """Refuse to adopt an Attempt that was created for a different request.

    Adoption is only safe while the unmirrored row is the one this call would
    have made. An Attempt created with a different runtime, executor, deadline,
    resume checkpoint or holder is somebody else's physical work, and taking it
    would make this caller's retry report an execution it never asked for.
    """
    lease = candidate.execution_lease
    holder = lease.holder if lease is not None else None
    if (
        candidate.runtime_id != runtime_id
        or candidate.executor_id != executor_id
        or candidate.deadline_at != deadline_at
        or candidate.resume_checkpoint_id != resume_checkpoint_id
        or holder != lease_holder
    ):
        raise RunIntegrityError(
            f"unmirrored canonical Attempt {candidate.attempt_id!r} does not match "
            "the retried creation contract"
        )


class DurableRunExecutionStore:
    """Expose canonical execution lifecycle operations for one durable Run."""

    def __init__(
        self,
        store: DurableRunStore,
        *,
        run_id: str,
        run_store: RunStore | None = None,
    ) -> None:
        self._store = store
        self._run_id = run_id
        self._run_store = run_store
        self._lock = asyncio.Lock()

    async def get_run(self, run_id: str) -> Run | None:
        if run_id != self._run_id:
            return None
        record = await self._store.get(self._run_id)
        return record.run.model_copy(deep=True) if record is not None else None

    async def transition_run(
        self,
        run_id: str,
        target: RunStatus,
        *,
        at: datetime | None = None,
        result: object | None = None,
        error: str | None = None,
    ) -> Run:
        self._require_run_id(run_id)
        if self._run_store is not None:
            canonical = await self._run_store.get_run(run_id)
            if canonical is None:
                raise RunIntegrityError(f"Run {run_id!r} does not exist")
            if canonical.status is not target:
                canonical = await self._run_store.transition_run(
                    run_id,
                    target,
                    at=at,
                    result=result,
                    error=error,
                )
            updated = await self._mutate(
                lambda record: record.model_copy(update={"run": canonical})
            )
            return updated.run.model_copy(deep=True)
        updated = await self._mutate(
            lambda record: record.model_copy(
                update={
                    "run": transition_run(
                        record.run,
                        target,
                        at=at,
                        result=result,
                        error=error,
                    )
                }
            )
        )
        return updated.run.model_copy(deep=True)

    async def get_node_run(self, node_run_id: str) -> NodeRun | None:
        record = await self._get_record()
        node_run = next(
            (item for item in record.node_runs if item.node_run_id == node_run_id),
            None,
        )
        return node_run.model_copy(deep=True) if node_run is not None else None

    async def list_node_runs(self, run_id: str) -> list[NodeRun]:
        self._require_run_id(run_id)
        record = await self._get_record()
        return [node_run.model_copy(deep=True) for node_run in record.node_runs]

    async def transition_node_run(
        self,
        node_run_id: str,
        target: RunStatus,
        *,
        at: datetime | None = None,
        result: object | None = None,
        error: str | None = None,
        accepted_outcome: AcceptedNodeOutcome | None = None,
        expected_current_attempt_id: str | None = None,
    ) -> NodeRun:
        def update(record: DurableRunRecord) -> DurableRunRecord:
            _refuse_superseded_attempt(
                record,
                node_run_id,
                expected_current_attempt_id=expected_current_attempt_id,
                accepted_outcome=accepted_outcome,
            )
            node_runs = list(record.node_runs)
            for index, node_run in enumerate(node_runs):
                if node_run.node_run_id != node_run_id:
                    continue
                node_runs[index] = transition_node_run(
                    node_run,
                    target,
                    at=at,
                    result=result,
                    error=error,
                    accepted_outcome=accepted_outcome,
                )
                return record.model_copy(update={"node_runs": tuple(node_runs)})
            raise RunIntegrityError(f"NodeRun {node_run_id!r} does not exist")

        if self._run_store is not None:
            canonical_node = await self._run_store.get_node_run(node_run_id)
            if canonical_node is None:
                raise RunIntegrityError(f"NodeRun {node_run_id!r} does not exist")
            if canonical_node.status is not target or _supplies_new_evidence(
                canonical_node,
                accepted_outcome=accepted_outcome,
            ):
                canonical_node = await self._run_store.transition_node_run(
                    node_run_id,
                    target,
                    at=at,
                    result=result,
                    error=error,
                    accepted_outcome=accepted_outcome,
                    expected_current_attempt_id=(
                        accepted_outcome.attempt_result.attempt_id
                        if expected_current_attempt_id is None and accepted_outcome is not None
                        else expected_current_attempt_id
                    ),
                )
            updated = await self._mutate(
                lambda record: self._replace_node_run(record, canonical_node)
            )
        else:
            updated = await self._mutate(update)
        node_run = next(item for item in updated.node_runs if item.node_run_id == node_run_id)
        return node_run.model_copy(deep=True)

    @staticmethod
    def _replace_node_run(record: DurableRunRecord, updated: NodeRun) -> DurableRunRecord:
        node_runs = list(record.node_runs)
        for index, node_run in enumerate(node_runs):
            if node_run.node_run_id == updated.node_run_id:
                node_runs[index] = updated
                return record.model_copy(update={"node_runs": tuple(node_runs)})
        raise RunIntegrityError(f"NodeRun {updated.node_run_id!r} does not exist")

    async def create_attempt(
        self,
        node_run_id: str,
        *,
        runtime_id: str = "python",
        executor_id: str = "",
        deadline_at: datetime | None = None,
        resume_checkpoint_id: str | None = None,
        lease_holder: str | None = None,
        lease_ttl: timedelta | None = None,
    ) -> Attempt:
        """Create or adopt exactly one Attempt under the requested NodeRun.

        A canonical create can commit before the graph checkpoint that mirrors
        it. Retrying that boundary must adopt the store-owned identity rather
        than ask the store to mint ordinal N+1 while ordinal N is still active.
        """
        if self._run_store is not None:
            record = await self._get_record()
            existing = self._require_creatable(record, node_run_id)
            expected_ordinal = max((attempt.ordinal for attempt in existing), default=0) + 1
            adopted = await self._adoptable_canonical_attempt(
                record,
                node_run_id,
                expected_ordinal=expected_ordinal,
                runtime_id=runtime_id,
                executor_id=executor_id,
                deadline_at=deadline_at,
                resume_checkpoint_id=resume_checkpoint_id,
                lease_holder=lease_holder,
            )
            if adopted is not None:
                await self._mutate(
                    lambda current: current.model_copy(
                        update={"attempts": (*current.attempts, adopted)}
                    )
                )
                return adopted.model_copy(deep=True)

            created = await self._run_store.create_attempt(
                node_run_id,
                runtime_id=runtime_id,
                executor_id=executor_id,
                deadline_at=deadline_at,
                resume_checkpoint_id=resume_checkpoint_id,
                lease_holder=lease_holder,
                lease_ttl=lease_ttl,
            )
            await self._mutate(
                lambda current: current.model_copy(
                    update={"attempts": (*current.attempts, created)}
                )
            )
            return created.model_copy(deep=True)

        minted: Attempt | None = None

        def update(record: DurableRunRecord) -> DurableRunRecord:
            nonlocal minted
            existing = self._require_creatable(record, node_run_id)
            ordinal = max((attempt.ordinal for attempt in existing), default=0) + 1
            minted = Attempt(
                node_run_id=node_run_id,
                ordinal=ordinal,
                runtime_id=runtime_id,
                executor_id=executor_id,
                deadline_at=deadline_at,
                resume_checkpoint_id=resume_checkpoint_id,
            )
            if lease_holder is not None:
                lease = ExecutionLease(
                    node_run_id=node_run_id,
                    attempt_id=minted.attempt_id,
                    lease_epoch=ordinal,
                    holder=lease_holder,
                )
                if lease_ttl is not None:
                    lease = renewed_lease(lease, at=lease.issued_at, ttl=lease_ttl)
                minted = Attempt.model_validate(
                    {**minted.model_dump(mode="python"), "execution_lease": lease}
                )
            return record.model_copy(update={"attempts": (*record.attempts, minted)})

        await self._mutate(update)
        assert minted is not None
        return minted.model_copy(deep=True)

    async def _adoptable_canonical_attempt(
        self,
        record: DurableRunRecord,
        node_run_id: str,
        *,
        expected_ordinal: int,
        runtime_id: str,
        executor_id: str,
        deadline_at: datetime | None,
        resume_checkpoint_id: str | None,
        lease_holder: str | None,
    ) -> Attempt | None:
        """Return the one canonical Attempt a failed checkpoint omitted."""
        assert self._run_store is not None
        projected_ids = {attempt.attempt_id for attempt in record.attempts}
        canonical = await self._run_store.list_attempts(node_run_id)
        missing = [attempt for attempt in canonical if attempt.attempt_id not in projected_ids]
        if not missing:
            return None
        missing.sort(key=lambda attempt: attempt.ordinal)
        candidate = missing[0]
        if candidate.ordinal != expected_ordinal or len(missing) != 1:
            raise RunIntegrityError(
                f"canonical Attempt history for NodeRun {node_run_id!r} is not a one-row "
                f"continuation of durable ordinal {expected_ordinal - 1}"
            )
        if candidate.status not in {AttemptStatus.CREATED, AttemptStatus.RUNNING}:
            raise RunIntegrityError(
                f"unmirrored canonical Attempt {candidate.attempt_id!r} is already "
                f"{candidate.status.value!r}"
            )
        _require_same_creation_contract(
            candidate,
            runtime_id=runtime_id,
            executor_id=executor_id,
            deadline_at=deadline_at,
            resume_checkpoint_id=resume_checkpoint_id,
            lease_holder=lease_holder,
        )
        return candidate

    @staticmethod
    def _require_creatable(record: DurableRunRecord, node_run_id: str) -> list[Attempt]:
        node_run = next(
            (item for item in record.node_runs if item.node_run_id == node_run_id),
            None,
        )
        if node_run is None:
            raise RunIntegrityError(f"NodeRun {node_run_id!r} does not exist")
        if node_run.status in TERMINAL_RUN_STATUSES:
            raise RunIntegrityError("cannot create Attempt under a terminal NodeRun")
        existing = [attempt for attempt in record.attempts if attempt.node_run_id == node_run_id]
        if any(
            attempt.status in {AttemptStatus.CREATED, AttemptStatus.RUNNING} for attempt in existing
        ):
            raise ActiveAttemptExists(f"NodeRun {node_run_id!r} already has an active Attempt")
        return existing

    async def renew_lease(
        self,
        attempt_id: str,
        *,
        fencing_token: str,
        ttl: timedelta,
        at: datetime | None = None,
    ) -> Attempt:
        if self._run_store is not None:
            canonical = await self._run_store.renew_lease(
                attempt_id, fencing_token=fencing_token, ttl=ttl, at=at
            )
            await self._mutate(lambda record: self._replace_attempt(record, canonical))
            return canonical.model_copy(deep=True)

        renewed: Attempt | None = None

        def update(record: DurableRunRecord) -> DurableRunRecord:
            nonlocal renewed
            attempts = list(record.attempts)
            for index, attempt in enumerate(attempts):
                if attempt.attempt_id != attempt_id:
                    continue
                if record.run.status is RunStatus.CANCELLED:
                    raise InvalidLifecycleTransition(
                        "cannot renew the lease of Attempt "
                        f"{attempt_id!r} after its Run was cancelled"
                    )
                renewed = renew_attempt_lease(attempt, fencing_token=fencing_token, ttl=ttl, at=at)
                attempts[index] = renewed
                return record.model_copy(update={"attempts": tuple(attempts)})
            raise AttemptNotFound(f"Attempt {attempt_id!r} does not exist")

        await self._mutate(update)
        assert renewed is not None
        return renewed.model_copy(deep=True)

    async def compensate_unlaunched_attempt(
        self,
        attempt_id: str,
        *,
        fencing_token: str,
        at: datetime | None = None,
        result: object | None = None,
        error: str | None = None,
    ) -> Attempt:
        """Settle CREATED prelaunch failure as CANCELLED+RECOVERED (#2369 / #232 P2d).

        When a canonical RunStore is wired, that store is the write authority;
        this view mirrors the settled Attempt into the durable graph projection.
        Local-only mode applies the same lifecycle leaf under the run lock.
        """
        if self._run_store is not None:
            canonical = await self._run_store.compensate_unlaunched_attempt(
                attempt_id,
                fencing_token=fencing_token,
                at=at,
                result=result,
                error=error,
            )
            await self._mutate(lambda record: self._replace_attempt(record, canonical))
            return canonical.model_copy(deep=True)

        settled: Attempt | None = None

        def update(record: DurableRunRecord) -> DurableRunRecord:
            nonlocal settled
            attempts = list(record.attempts)
            for index, attempt in enumerate(attempts):
                if attempt.attempt_id != attempt_id:
                    continue
                self._validate_fence(attempt, fencing_token)
                settled = compensate_unlaunched_attempt(attempt, at=at, result=result, error=error)
                attempts[index] = settled
                return record.model_copy(update={"attempts": tuple(attempts)})
            raise AttemptNotFound(f"Attempt {attempt_id!r} does not exist")

        await self._mutate(update)
        assert settled is not None
        return settled.model_copy(deep=True)

    async def recover_leaseless_orphaned_attempt(
        self,
        attempt_id: str,
        *,
        at: datetime | None = None,
        error: str | None = None,
    ) -> Attempt:
        """Stamp CANCELLED+RECOVERED for a lease-less orphan under explicit resume.

        Durable-graph local writer for ADR-082826-08f0's leaseless-under-resume
        row. Leased work uses ``reclaim_expired_attempt``; prelaunch CREATED uses
        ``compensate_unlaunched_attempt``.
        """
        settled_local: Attempt | None = None

        def update(record: DurableRunRecord) -> DurableRunRecord:
            nonlocal settled_local
            attempts = list(record.attempts)
            for index, attempt in enumerate(attempts):
                if attempt.attempt_id != attempt_id:
                    continue
                settled_local = recover_leaseless_orphaned_attempt(attempt, at=at, error=error)
                attempts[index] = settled_local
                return record.model_copy(update={"attempts": tuple(attempts)})
            raise AttemptNotFound(attempt_id)

        await self._mutate(update)
        assert settled_local is not None
        return settled_local.model_copy(deep=True)

    async def recover_orphaned_attempt(
        self,
        attempt_id: str,
        *,
        owning_run_id: str,
        at: datetime | None = None,
        error: str | None = None,
    ) -> Attempt:
        """Settle a leaseless active Attempt under Graph resume (#2417 / #232 P3b).

        When a canonical RunStore is wired, that store is the write authority and
        enforces ``owning_run_id`` lineage; this view mirrors the settled Attempt.
        Local-only mode applies the same lifecycle leaf under the run lock after
        verifying the durable record's run_id matches ``owning_run_id``.
        """
        if self._run_store is not None:
            canonical = await self._run_store.recover_orphaned_attempt(
                attempt_id,
                owning_run_id=owning_run_id,
                at=at,
                error=error,
            )
            await self._mutate(lambda record: self._replace_attempt(record, canonical))
            return canonical.model_copy(deep=True)

        settled: Attempt | None = None

        def update(record: DurableRunRecord) -> DurableRunRecord:
            nonlocal settled
            if record.run.run_id != owning_run_id:
                raise RunIntegrityError(
                    f"Attempt {attempt_id!r} belongs to Run {record.run.run_id!r}, "
                    f"not owning_run_id={owning_run_id!r}"
                )
            attempts = list(record.attempts)
            for index, attempt in enumerate(attempts):
                if attempt.attempt_id != attempt_id:
                    continue
                settled = recover_orphaned_attempt(attempt, at=at, error=error)
                attempts[index] = settled
                return record.model_copy(update={"attempts": tuple(attempts)})
            raise AttemptNotFound(f"Attempt {attempt_id!r} does not exist")

        await self._mutate(update)
        assert settled is not None
        return settled.model_copy(deep=True)

    async def reclaim_expired_attempts(
        self,
        *,
        now: datetime | None = None,
        limit: int = DEFAULT_RECLAIM_BATCH,
    ) -> list[Attempt]:
        """Settle only this Run's expired Attempts, canonically when wired."""
        moment = now if now is not None else datetime.now(UTC)
        if self._run_store is not None:
            return await self._reclaim_canonical_attempts(moment=moment, limit=limit)

        reclaimed: list[Attempt] = []

        def update(record: DurableRunRecord) -> DurableRunRecord:
            reclaimed.clear()
            attempts = list(record.attempts)
            doomed = sorted(
                (attempt for attempt in attempts if lease_is_expired(attempt, moment)),
                key=lambda attempt: (
                    attempt.execution_lease.expires_at,  # type: ignore[union-attr]
                    attempt.attempt_id,
                ),
            )[:limit]
            if not doomed:
                return record
            by_id = {attempt.attempt_id for attempt in doomed}
            for index, attempt in enumerate(attempts):
                if attempt.attempt_id not in by_id:
                    continue
                settled = reclaim_attempt(attempt, at=moment)
                attempts[index] = settled
                reclaimed.append(settled)
            return record.model_copy(update={"attempts": tuple(attempts)})

        await self._mutate(update)
        return [item.model_copy(deep=True) for item in reclaimed]

    async def _reclaim_canonical_attempts(
        self,
        *,
        moment: datetime,
        limit: int,
    ) -> list[Attempt]:
        """Reclaim exact canonical identities without sweeping unrelated Runs.

        Safety relies on the shared renewal rule refusing to resurrect an
        already-expired lease. Once this view observes expiry at ``moment``, the
        fencing token can therefore settle that exact Attempt without a global
        RunStore sweep racing a late renewal.
        """
        assert self._run_store is not None
        record = await self._get_record()
        doomed = sorted(
            (attempt for attempt in record.attempts if lease_is_expired(attempt, moment)),
            key=lambda attempt: (
                attempt.execution_lease.expires_at,  # type: ignore[union-attr]
                attempt.attempt_id,
            ),
        )[:limit]
        if not doomed:
            return []

        replacements: dict[str, Attempt] = {}
        reclaimed: list[Attempt] = []
        for projected in doomed:
            canonical, settled = await self._settle_one_canonically(projected, moment=moment)
            replacements[projected.attempt_id] = canonical
            if settled:
                reclaimed.append(canonical)

        def update(current: DurableRunRecord) -> DurableRunRecord:
            attempts = [replacements.get(item.attempt_id, item) for item in current.attempts]
            return current.model_copy(update={"attempts": tuple(attempts)})

        await self._mutate(update)
        return [item.model_copy(deep=True) for item in reclaimed]

    async def _settle_one_canonically(
        self,
        projected: Attempt,
        *,
        moment: datetime,
    ) -> tuple[Attempt, bool]:
        """Settle one lapsed canonical Attempt, or report what it actually is.

        Exact-ID reclaim under the RunStore lock (#2366 / #232 P3a) is the only
        write path: ``reclaim_expired_attempt`` commits CANCELLED+RECOVERED
        together via ``reclaim_attempt``. A generic ``transition_attempt`` must
        never carry this leaf — it would drop the cause. Already terminal or
        still live: nothing new is written; the projection is repaired from
        canonical truth. CANCELLED winners (including a concurrent reclaim)
        still count as reclaimed for the returned list; COMPLETED/FAILED/etc.
        do not.
        """
        assert self._run_store is not None
        try:
            written = await self._run_store.reclaim_expired_attempt(
                projected.attempt_id, now=moment
            )
        except AttemptNotFound as exc:
            raise RunIntegrityError(
                f"canonical Attempt {projected.attempt_id!r} disappeared during reclaim"
            ) from exc
        if written is not None:
            return written, True

        canonical = await self._run_store.get_attempt(projected.attempt_id)
        if canonical is None:
            raise RunIntegrityError(
                f"canonical Attempt {projected.attempt_id!r} disappeared during reclaim"
            )
        if canonical.status in TERMINAL_ATTEMPT_STATUSES:
            return canonical, canonical.status is AttemptStatus.CANCELLED
        return canonical, False

    async def get_attempt(self, attempt_id: str) -> Attempt | None:
        record = await self._get_record()
        attempt = next(
            (item for item in record.attempts if item.attempt_id == attempt_id),
            None,
        )
        return attempt.model_copy(deep=True) if attempt is not None else None

    async def list_attempts(self, node_run_id: str) -> list[Attempt]:
        record = await self._get_record()
        if not any(item.node_run_id == node_run_id for item in record.node_runs):
            raise RunIntegrityError(f"NodeRun {node_run_id!r} does not exist")
        return [
            attempt.model_copy(deep=True)
            for attempt in record.attempts
            if attempt.node_run_id == node_run_id
        ]

    async def _apply_local_recovered_disposition(
        self,
        attempt_id: str,
        *,
        at: datetime | None,
    ) -> tuple[NodeRun, Run]:
        """In-record recovered parking when no canonical RunStore is wired."""
        record = await self._get_record()
        attempt = next(
            (item for item in record.attempts if item.attempt_id == attempt_id),
            None,
        )
        if attempt is None:
            raise AttemptNotFound(attempt_id)
        node_run = next(
            (item for item in record.node_runs if item.node_run_id == attempt.node_run_id),
            None,
        )
        if node_run is None:
            raise RunIntegrityError(f"NodeRun {attempt.node_run_id!r} does not exist")
        attempts_by_node_run: dict[str, list[Attempt]] = {
            nr.node_run_id: [item for item in record.attempts if item.node_run_id == nr.node_run_id]
            for nr in record.node_runs
        }
        plan = plan_recovered_attempt_disposition(
            attempt=attempt,
            run=record.run,
            node_run=node_run,
            all_node_runs=list(record.node_runs),
            attempts_by_node_run=attempts_by_node_run,
        )
        settled_node, settled_run = materialize_recovered_disposition_plan(
            plan, run=record.run, node_run=node_run, attempt=attempt, at=at
        )

        def update(current: DurableRunRecord) -> DurableRunRecord:
            updated = current
            if plan.park_node_run:
                updated = self._replace_node_run(updated, settled_node)
            if plan.park_run:
                updated = updated.model_copy(update={"run": settled_run})
            return updated

        await self._mutate(update)
        return settled_node.model_copy(deep=True), settled_run.model_copy(deep=True)

    async def apply_recovered_attempt_disposition(
        self,
        attempt_id: str,
        *,
        at: datetime | None = None,
    ) -> tuple[NodeRun, Run]:
        """Park NodeRun/Run for one already-persisted RECOVERED Attempt (#232 P4a).

        When a canonical RunStore is wired, the disposition write is that
        store's atomic method; this adapter mirrors the resulting NodeRun/Run
        into the durable Graph record so AttemptLifecycleReconciler can use
        DurableRunExecutionStore as AttemptLifecycleStore (mypy / #2425).
        """
        if self._run_store is None:
            return await self._apply_local_recovered_disposition(attempt_id, at=at)

        settled_node, settled_run = await self._run_store.apply_recovered_attempt_disposition(
            attempt_id, at=at
        )
        self._require_run_id(settled_run.run_id)

        def mirror(record: DurableRunRecord) -> DurableRunRecord:
            updated = self._replace_node_run(record, settled_node)
            return updated.model_copy(update={"run": settled_run})

        await self._mutate(mirror)
        return settled_node.model_copy(deep=True), settled_run.model_copy(deep=True)

    async def transition_attempt(
        self,
        attempt_id: str,
        target: AttemptStatus,
        *,
        at: datetime | None = None,
        result: object | None = None,
        error: str | None = None,
        metrics: dict[str, object] | None = None,
        fencing_token: str | None = None,
        cancellation_cause: CancellationCause | None = None,
    ) -> Attempt:
        if self._run_store is not None:
            canonical = await self._run_store.transition_attempt(
                attempt_id,
                target,
                at=at,
                result=result,
                error=error,
                metrics=metrics,
                fencing_token=fencing_token,
                cancellation_cause=cancellation_cause,
            )
            await self._mutate(lambda record: self._replace_attempt(record, canonical))
            return canonical.model_copy(deep=True)

        def update(record: DurableRunRecord) -> DurableRunRecord:
            attempts = list(record.attempts)
            for index, attempt in enumerate(attempts):
                if attempt.attempt_id != attempt_id:
                    continue
                self._validate_fence(attempt, fencing_token)
                attempts[index] = transition_attempt(
                    attempt,
                    target,
                    at=at,
                    result=result,
                    error=error,
                    metrics=metrics,
                    cancellation_cause=cancellation_cause,
                )
                return record.model_copy(update={"attempts": tuple(attempts)})
            raise RunIntegrityError(f"Attempt {attempt_id!r} does not exist")

        updated = await self._mutate(update)
        attempt = next(item for item in updated.attempts if item.attempt_id == attempt_id)
        return attempt.model_copy(deep=True)

    @staticmethod
    def _replace_attempt(record: DurableRunRecord, updated: Attempt) -> DurableRunRecord:
        attempts = list(record.attempts)
        for index, attempt in enumerate(attempts):
            if attempt.attempt_id == updated.attempt_id:
                attempts[index] = updated
                return record.model_copy(update={"attempts": tuple(attempts)})
        raise RunIntegrityError(f"Attempt {updated.attempt_id!r} does not exist")

    @staticmethod
    def _validate_fence(attempt: Attempt, fencing_token: str | None) -> None:
        lease = attempt.execution_lease
        if lease is not None and fencing_token != lease.fencing_token:
            raise StaleExecutionFence(
                f"Attempt {attempt.attempt_id!r} update rejected by execution fence"
            )

    async def _get_record(self) -> DurableRunRecord:
        record = await self._store.get(self._run_id)
        if record is None:
            raise RunIntegrityError(f"Run {self._run_id!r} does not exist")
        return record

    async def _mutate(
        self,
        mutate: Callable[[DurableRunRecord], DurableRunRecord],
    ) -> DurableRunRecord:
        async with self._lock:
            current = await self._get_record()
            changed = mutate(current)
            candidate = changed.model_copy(update={"version": current.version + 1})
            return await self._store.update(candidate)

    def _require_run_id(self, run_id: str) -> None:
        if run_id != self._run_id:
            raise RunIntegrityError(
                f"execution store is bound to Run {self._run_id!r}, not {run_id!r}"
            )


__all__ = ["DurableRunExecutionStore"]
