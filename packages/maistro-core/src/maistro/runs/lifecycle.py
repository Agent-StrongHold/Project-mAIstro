from __future__ import annotations

from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Any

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

RUN_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.CREATED: frozenset({RunStatus.QUEUED, RunStatus.CANCELLED}),
    RunStatus.QUEUED: frozenset({RunStatus.RUNNING, RunStatus.CANCELLED, RunStatus.TIMED_OUT}),
    RunStatus.RUNNING: frozenset(
        {
            RunStatus.WAITING,
            RunStatus.PAUSED,
            RunStatus.COMPLETED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
            RunStatus.TIMED_OUT,
        }
    ),
    RunStatus.WAITING: frozenset(
        {
            RunStatus.QUEUED,
            RunStatus.RUNNING,
            RunStatus.PAUSED,
            RunStatus.CANCELLED,
            RunStatus.TIMED_OUT,
        }
    ),
    RunStatus.PAUSED: frozenset({RunStatus.QUEUED, RunStatus.CANCELLED, RunStatus.TIMED_OUT}),
    RunStatus.COMPLETED: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
    RunStatus.TIMED_OUT: frozenset(),
}


def transition_path(current: RunStatus, target: RunStatus) -> tuple[RunStatus, ...]:
    """Return the shortest legal sequence of moves from ``current`` to ``target``.

    A caller that knows only where a Run or NodeRun *is* and where it *must
    end up* -- a store reconciling a record it did not author, most of all --
    would otherwise either invent an illegal jump or overwrite the status,
    and overwriting is how a lifecycle table stops meaning anything. Ordering
    the search by status value keeps the answer deterministic where two
    shortest paths exist, so two processes reconciling the same gap agree.

    Returns the empty tuple when there is nothing to do, and raises when no
    legal path exists -- a terminal status is genuinely unreachable from
    another, and silently doing nothing there would hide a real disagreement.
    """
    if current is target:
        return ()
    frontier: deque[tuple[RunStatus, tuple[RunStatus, ...]]] = deque([(current, ())])
    seen = {current}
    while frontier:
        status, path = frontier.popleft()
        for candidate in sorted(RUN_TRANSITIONS[status], key=lambda item: item.value):
            if candidate in seen:
                continue
            walked = (*path, candidate)
            if candidate is target:
                return walked
            seen.add(candidate)
            frontier.append((candidate, walked))
    raise ValueError(f"no legal transition path from {current.value!r} to {target.value!r}")


ATTEMPT_TRANSITIONS: dict[AttemptStatus, frozenset[AttemptStatus]] = {
    AttemptStatus.CREATED: frozenset({AttemptStatus.RUNNING, AttemptStatus.CANCELLED}),
    AttemptStatus.RUNNING: frozenset(
        {
            AttemptStatus.COMPLETED,
            AttemptStatus.FAILED,
            AttemptStatus.CANCELLED,
            AttemptStatus.TIMED_OUT,
            AttemptStatus.YIELDED,
        }
    ),
    AttemptStatus.COMPLETED: frozenset(),
    AttemptStatus.FAILED: frozenset(),
    AttemptStatus.CANCELLED: frozenset(),
    AttemptStatus.TIMED_OUT: frozenset(),
    AttemptStatus.YIELDED: frozenset(),
}

_ACCEPTANCE_SUPERSEDING_TRANSITIONS = frozenset(
    {
        RunStatus.QUEUED,
        RunStatus.RUNNING,
        RunStatus.CANCELLED,
        RunStatus.TIMED_OUT,
    }
)


class InvalidLifecycleTransition(ValueError):
    pass


def _now(value: datetime | None) -> datetime:
    return value if value is not None else datetime.now(UTC)


def _validate_run_transition(current: RunStatus, target: RunStatus) -> None:
    if target not in RUN_TRANSITIONS[current]:
        raise InvalidLifecycleTransition(f"illegal transition: {current.value} -> {target.value}")


def _logical_values(
    record: Run | NodeRun,
    target: RunStatus,
    *,
    at: datetime | None,
    result: object | None,
    error: str | None,
) -> dict[str, Any]:
    _validate_run_transition(record.status, target)
    timestamp = _now(at)
    values = record.model_dump(mode="python")
    values["status"] = target
    values["updated_at"] = timestamp
    values["result"] = result
    values["error"] = error
    if target is RunStatus.RUNNING and record.started_at is None:
        values["started_at"] = timestamp
    if target in TERMINAL_RUN_STATUSES:
        values["finished_at"] = timestamp
    return values


def transition_run(
    run: Run,
    target: RunStatus,
    *,
    at: datetime | None = None,
    result: object | None = None,
    error: str | None = None,
) -> Run:
    return Run.model_validate(_logical_values(run, target, at=at, result=result, error=error))


def _migrate_legacy_completed_node_run(
    node_run: NodeRun,
    target: RunStatus,
    accepted_outcome: AcceptedNodeOutcome | None,
) -> NodeRun | None:
    """Install matching accepted evidence on a legacy completed NodeRun."""
    if node_run.status is not RunStatus.COMPLETED or target is not RunStatus.COMPLETED:
        return None
    if node_run.accepted_outcome is not None or accepted_outcome is None:
        raise InvalidLifecycleTransition("illegal transition: completed -> completed")
    if accepted_outcome.logical_status is not RunStatus.COMPLETED:
        raise InvalidLifecycleTransition(
            "legacy completed NodeRun requires a completed accepted outcome"
        )
    if not evidence_values_equal(node_run.result, accepted_outcome.result):
        raise InvalidLifecycleTransition("legacy completed NodeRun result differs from outcome")
    if node_run.error != accepted_outcome.error:
        raise InvalidLifecycleTransition("legacy completed NodeRun error differs from outcome")
    values = node_run.model_dump(mode="python")
    values["accepted_outcome"] = accepted_outcome
    return NodeRun.model_validate(values)


def transition_node_run(
    node_run: NodeRun,
    target: RunStatus,
    *,
    at: datetime | None = None,
    result: object | None = None,
    error: str | None = None,
    accepted_outcome: AcceptedNodeOutcome | None = None,
) -> NodeRun:
    # Compatibility migration for rows completed before AcceptedNodeOutcome
    # existed. This is not a lifecycle transition: it only installs matching
    # authoritative evidence onto an already-terminal logical record while
    # preserving its original lifecycle timestamps.
    migrated = _migrate_legacy_completed_node_run(node_run, target, accepted_outcome)
    if migrated is not None:
        return migrated

    # A newly successful logical node must name the physical completed Attempt
    # whose evidence was accepted. `result=None` is a valid no-output success,
    # but absence of AcceptedNodeOutcome is not evidence that such a success
    # happened. Keep legacy hydration permissive above so old rows can still be
    # read and repaired, while making every new success transition structural.
    if target is RunStatus.COMPLETED and accepted_outcome is None:
        raise InvalidLifecycleTransition(
            "completed NodeRun requires an AcceptedNodeOutcome from a completed Attempt"
        )

    values = _logical_values(node_run, target, at=at, result=result, error=error)
    if (
        node_run.accepted_outcome is not None
        and node_run.status in {RunStatus.WAITING, RunStatus.PAUSED}
        and target in _ACCEPTANCE_SUPERSEDING_TRANSITIONS
    ):
        values["accepted_outcome"] = None
    if accepted_outcome is not None:
        values["accepted_outcome"] = accepted_outcome
    return NodeRun.model_validate(values)


class UnearnedRunCompletion(InvalidLifecycleTransition):
    """A Run claimed COMPLETED while the spine recorded otherwise (#241)."""

    def __init__(self, node_id: str, node_run_id: str, status: RunStatus) -> None:
        self.node_id = node_id
        self.node_run_id = node_run_id
        self.status = status
        super().__init__(
            f"Run cannot complete: its latest NodeRun for node {node_id!r} "
            f"({node_run_id}) is {status.value!r}, not completed"
        )


def latest_node_runs(node_runs: list[NodeRun]) -> dict[str, NodeRun]:
    """The newest NodeRun for each node_id, by ordinal.

    A node can hold more than one NodeRun. A *retry* is a new Attempt under the
    same NodeRun, but a re-execution — a cycle, a resumed frontier — calls
    `execute_node` again and gets a new NodeRun with a higher ordinal for the
    same node. So a node that failed and then succeeded has two, and only the
    newest states its outcome.

    Folding every NodeRun instead would make "this node failed once, long ago"
    permanently fatal to its Run, which would break every retry-after-failure
    path in the repository. This is the same rule the fence needs one level
    down (ADR-082426-e3ff): the newest record for an identity is the one that
    counts.
    """
    newest: dict[str, NodeRun] = {}
    for node_run in node_runs:
        current = newest.get(node_run.node_id)
        if current is None or node_run.ordinal > current.ordinal:
            newest[node_run.node_id] = node_run
    return newest


def check_completion_is_earned(target: RunStatus, node_runs: list[NodeRun]) -> None:
    """Refuse a COMPLETED Run that contradicts a NodeRun's recorded outcome.

    Two deliberate narrowings, and both are the decision rather than an
    oversight.

    **Only COMPLETED is checked.** The rule is asymmetric because success is
    the only claim that has to be earned. A Run may terminalize as FAILED,
    CANCELLED or TIMED_OUT over nodes that each completed: those outcomes come
    from outside any node — a caller cancelled the work (#230/#233), a deadline
    expired, the fold between nodes raised — and refusing them would leave a
    domain unable to report what actually happened.

    **A paused human NodeRun blocks completion.** ``PAUSED`` is the human wait
    itself — a person is owed an answer — not a side flag beside the spine and
    not an abandoned node the completion cascade may cancel (#48). Completing
    the Run would report the work finished and settle that NodeRun to
    CANCELLED in the same write, so the parent would look finished while the
    human wait was still non-terminal. The newest NodeRun for the node is the
    one that counts, same as every other outcome here: a later visit that has
    already finished does not stay condemned by an earlier pause.

    **Other open NodeRuns are still cascaded.** A latest NodeRun that is
    RUNNING, WAITING, QUEUED or CREATED is ADR-082426-a47f's case: that ADR
    decided such a node is cascaded to CANCELLED by the transition being
    validated here, because a graph may abandon a node whose result it no
    longer needs. The residual stands for those statuses only: a Run can still
    complete over a node it cancelled in the same breath, but not over a human
    wait.

    What is also refused is the contradiction: a Run reporting success while
    the spine holds a *finished* node that failed, was cancelled, or timed out.
    That is the combination #43's fourth criterion calls impossible, and it
    needs no race to produce — the ordinary path produces it.

    A node with no NodeRun at all is not consulted: a Graph node that never ran
    is the ordinary outcome of a conditional branch, not a missing result.
    """
    if target is not RunStatus.COMPLETED:
        return
    for node_id, node_run in sorted(latest_node_runs(node_runs).items()):
        if node_run.status is RunStatus.COMPLETED:
            continue
        if node_run.status in TERMINAL_RUN_STATUSES or node_run.status is RunStatus.PAUSED:
            raise UnearnedRunCompletion(node_id, node_run.node_run_id, node_run.status)


#: What a reclaimed Attempt records. Not FAILED and not TIMED_OUT: the work did
#: not fail and did not exceed its own deadline — its *worker* stopped proving
#: it was alive. CANCELLED carries that without inventing an outcome the
#: Attempt never had, and it is the status ADR-082426-f170's RECOVERED cause
#: already parks a NodeRun for retry from.
RECLAIMED_ATTEMPT_STATUS = AttemptStatus.CANCELLED


#: The fixed head of every reclaimed Attempt's ``error``. Shared with
#: `reclaimed_attempt_error` so the lifecycle marker has one canonical spelling.
RECLAIMED_ATTEMPT_ERROR_PREFIX = "lease expired; holder "


def reclaimed_attempt_error(holder: str) -> str:
    """Why an Attempt was reclaimed, naming the holder that stopped renewing.

    The holder is the whole value here: without it a reclaimed Attempt is
    indistinguishable from one a user cancelled, which is the distinction
    ADR-082426-f170 exists to keep.
    """
    return (
        f"{RECLAIMED_ATTEMPT_ERROR_PREFIX}{holder!r} stopped renewing before the Attempt finished"
    )


def is_reclaimed_attempt(attempt: Attempt) -> bool:
    """Whether crash recovery, not an outcome or a person, settled this Attempt.

    The status alone cannot say: CANCELLED is also what a requested
    cancellation records. The persisted cancellation cause is authoritative;
    error text is descriptive evidence for operators, never a recovery branch.
    """
    return (
        attempt.status is RECLAIMED_ATTEMPT_STATUS
        and attempt.cancellation_cause is CancellationCause.RECOVERED
    )


def lease_is_expired(attempt: Attempt, now: datetime) -> bool:
    """Whether this Attempt's lease has lapsed as of ``now``.

    An Attempt with no lease, or a lease with no ``expires_at``, is **never**
    expired. That is deliberate and it is what makes lease expiry additive: a
    caller that never asks for a TTL keeps exactly today's behaviour, and no
    existing Attempt becomes reclaimable because this shipped.

    A terminal Attempt is never expired either — it already finished, and
    reclaiming it would overwrite a real outcome with a recovery artefact.
    """
    if attempt.status in TERMINAL_ATTEMPT_STATUSES:
        return False
    lease = attempt.execution_lease
    if lease is None or lease.expires_at is None:
        return False
    return lease.expires_at <= now


def has_live_execution_lease(attempts: list[Attempt], now: datetime) -> bool:
    """Whether any of these Attempts still holds an unexpired execution lease.

    The crash-recovery sweeps' "is anyone still executing this?" predicate, in
    one place: a non-terminal Attempt carrying a lease that has not lapsed as
    of ``now``. A terminal Attempt holds nothing, and a lease-less Attempt is
    never treated as live -- the same additive stance ``lease_is_expired``
    takes -- so a deployment that never asked for a TTL keeps exactly today's
    behaviour.
    """
    return any(
        attempt.status not in TERMINAL_ATTEMPT_STATUSES
        and attempt.execution_lease is not None
        and not lease_is_expired(attempt, now)
        for attempt in attempts
    )


def renewed_lease(lease: ExecutionLease, *, at: datetime, ttl: timedelta) -> ExecutionLease:
    """The same lease, alive for another ``ttl`` from ``at``.

    Epoch, holder and fencing token are unchanged: renewal proves the *existing*
    holder is still alive, and is not a new claim. Minting a new token on
    renewal would invalidate the fence its own holder is carrying
    (ADR-082426-e3ff), which is the opposite of what renewal means.
    """
    if ttl <= timedelta(0):
        raise ValueError("lease ttl must be positive")
    return lease.model_copy(update={"expires_at": at + ttl})


class StaleLeaseRenewal(ValueError):
    """A renewal presented a token that is not this Attempt's (ADR-082426-e3ff)."""

    def __init__(self, attempt_id: str) -> None:
        self.attempt_id = attempt_id
        super().__init__(
            f"Attempt {attempt_id!r} cannot be renewed with a token it does not hold; "
            "renewal proves the current holder is alive, it does not claim the lease"
        )


def renew_attempt_lease(
    attempt: Attempt,
    *,
    fencing_token: str,
    ttl: timedelta,
    at: datetime | None = None,
) -> Attempt:
    """Renew a still-live lease held by the presented fencing token.

    Renewal proves the current holder remained alive continuously. Once the
    expiry boundary has passed, the holder lost the lease and may not resurrect
    it with the old token while recovery is reclaiming the Attempt.
    """
    lease = attempt.execution_lease
    if lease is None:
        raise StaleLeaseRenewal(attempt.attempt_id)
    if lease.fencing_token != fencing_token:
        raise StaleLeaseRenewal(attempt.attempt_id)
    if attempt.status in TERMINAL_ATTEMPT_STATUSES:
        raise InvalidLifecycleTransition(
            f"cannot renew the lease of a {attempt.status.value} Attempt"
        )
    moment = _now(at)
    if lease.expires_at is not None and lease.expires_at <= moment:
        raise InvalidLifecycleTransition(
            f"cannot renew expired lease for Attempt {attempt.attempt_id!r}"
        )
    return attempt.model_copy(update={"execution_lease": renewed_lease(lease, at=moment, ttl=ttl)})


def refuse_lease_renewal_under_cancelled_run(attempt_id: str, run_status: str | None) -> None:
    """Stop a remote holder from extending a lease after the Run is cancelled (#3348).

    The heartbeat treats this refusal as definitive, so the owner stops within
    one renewal interval. Other terminal Run statuses stay with their own
    settlement paths.
    """
    if run_status == "cancelled":
        raise InvalidLifecycleTransition(
            f"cannot renew the lease of Attempt {attempt_id!r} after its Run was cancelled"
        )


def reclaim_attempt(attempt: Attempt, *, at: datetime | None = None) -> Attempt:
    """Settle one Attempt whose finite lease lapsed, as CANCELLED+RECOVERED (#2354).

    This is the first authorized RECOVERED writer (#232 P2a): an expired
    canonical lease under active CREATED/RUNNING. Live leases, leaseless
    Attempts, infinite leases (``expires_at is None``), and already-terminal
    rows are refused here so a caller cannot invent recovery evidence. The
    dedicated orphan/prelaunch writers are separate leaves; generic
    ``transition_attempt`` still must not accept ``RECOVERED``.

    Physical ``result`` and ``metrics`` are preserved: reclaim closes the
    worker proof, it does not erase evidence the Attempt already recorded.
    """
    moment = _now(at)
    if attempt.status in TERMINAL_ATTEMPT_STATUSES:
        raise InvalidLifecycleTransition(
            f"cannot reclaim a {attempt.status.value} Attempt "
            f"({attempt.attempt_id!r}); terminal rows already have an outcome"
        )
    lease = attempt.execution_lease
    if lease is None:
        raise InvalidLifecycleTransition(
            f"cannot reclaim Attempt {attempt.attempt_id!r} with no execution lease; "
            "leaseless orphan recovery is a dedicated writer, not lease reclaim"
        )
    if lease.expires_at is None:
        raise InvalidLifecycleTransition(
            f"cannot reclaim Attempt {attempt.attempt_id!r} with an infinite lease; "
            "a lease without expires_at never lapses"
        )
    if lease.expires_at > moment:
        raise InvalidLifecycleTransition(
            f"cannot reclaim Attempt {attempt.attempt_id!r} while its lease is still live "
            f"(expires_at={lease.expires_at.isoformat()}, at={moment.isoformat()})"
        )

    # Status/error/finished_at via the shared transition table, then stamp
    # RECOVERED outside ``transition_attempt`` so the generic path never grows
    # a RECOVERED argument (parent #232: only None or REQUESTED there).
    settled = transition_attempt(
        attempt,
        RECLAIMED_ATTEMPT_STATUS,
        at=moment,
        result=attempt.result,
        error=reclaimed_attempt_error(lease.holder),
        metrics=attempt.metrics,
    )
    values = settled.model_dump(mode="python")
    values["cancellation_cause"] = CancellationCause.RECOVERED
    return Attempt.model_validate(values)


def compensate_unlaunched_attempt(
    attempt: Attempt,
    *,
    at: datetime | None = None,
    result: object | None = None,
    error: str | None = None,
) -> Attempt:
    """Settle the executor's own CREATED prelaunch failure as CANCELLED+RECOVERED (#2369).

    Third authorized RECOVERED writer (#232 P2d): only CREATED with
    ``started_at is None`` and no prior ``cancellation_cause``. This is
    compensation for work that never launched — not a death inference and not
    a requested stop. RUNNING, already-terminal, launched (``started_at`` set),
    or already-caused rows are refused so a race winner's cause is never
    rewritten. Generic ``transition_attempt`` still must not accept
    ``RECOVERED``.
    """
    moment = _now(at)
    if attempt.status is not AttemptStatus.CREATED:
        raise InvalidLifecycleTransition(
            f"cannot compensate a {attempt.status.value} Attempt "
            f"({attempt.attempt_id!r}); prelaunch compensation requires CREATED"
        )
    if attempt.started_at is not None:
        raise InvalidLifecycleTransition(
            f"cannot compensate Attempt {attempt.attempt_id!r} after it started; "
            "started_at marks a launched Attempt outside the prelaunch leaf"
        )
    if attempt.cancellation_cause is not None:
        raise InvalidLifecycleTransition(
            f"cannot compensate Attempt {attempt.attempt_id!r} that already carries "
            f"cancellation_cause={attempt.cancellation_cause.value}"
        )

    settled = transition_attempt(
        attempt,
        RECLAIMED_ATTEMPT_STATUS,
        at=moment,
        result=attempt.result if result is None else result,
        error=error,
        metrics=attempt.metrics,
    )
    values = settled.model_dump(mode="python")
    values["cancellation_cause"] = CancellationCause.RECOVERED
    return Attempt.model_validate(values)


def recover_leaseless_orphaned_attempt(
    attempt: Attempt,
    *,
    at: datetime | None = None,
    error: str | None = None,
) -> Attempt:
    """Settle a lease-less active Attempt under explicit resume as CANCELLED+RECOVERED.

    Dedicated orphan writer (#232 / ADR-082826-08f0): resume of the owning
    record asserts process death for leaseless work that cannot outlive its
    process. Live leases belong to ``reclaim_attempt``; prelaunch CREATED with
    no ``started_at`` belongs to ``compensate_unlaunched_attempt``. Generic
    ``transition_attempt`` still must not accept ``RECOVERED``.
    """
    moment = _now(at)
    if attempt.status in TERMINAL_ATTEMPT_STATUSES:
        raise InvalidLifecycleTransition(
            f"cannot recover a {attempt.status.value} Attempt "
            f"({attempt.attempt_id!r}); terminal rows already have an outcome"
        )
    if attempt.status not in {AttemptStatus.CREATED, AttemptStatus.RUNNING}:
        raise InvalidLifecycleTransition(
            f"cannot recover Attempt {attempt.attempt_id!r} in "
            f"{attempt.status.value!r}; leaseless orphan recovery requires "
            "CREATED or RUNNING"
        )
    if attempt.execution_lease is not None:
        raise InvalidLifecycleTransition(
            f"cannot recover Attempt {attempt.attempt_id!r} that still holds a "
            "lease; use reclaim_attempt after expiry"
        )
    if attempt.cancellation_cause is not None:
        raise InvalidLifecycleTransition(
            f"cannot recover Attempt {attempt.attempt_id!r} that already carries "
            f"cancellation_cause={attempt.cancellation_cause.value}"
        )

    settled = transition_attempt(
        attempt,
        RECLAIMED_ATTEMPT_STATUS,
        at=moment,
        result=attempt.result,
        error=error or "orphaned physical Attempt recovered after process loss",
        metrics=attempt.metrics,
    )
    values = settled.model_dump(mode="python")
    values["cancellation_cause"] = CancellationCause.RECOVERED
    return Attempt.model_validate(values)


#: Default ``error`` for an explicit owning-record orphan recovery. Shared with
#: Graph resume so durable disposition tests recognise the artefact by text
#: without inventing a second spelling of the same leaf (#2417 / #232 P3b).
ORPHANED_ATTEMPT_ERROR = "orphaned physical Attempt recovered after process loss"


def recover_orphaned_attempt(
    attempt: Attempt,
    *,
    at: datetime | None = None,
    error: str | None = None,
) -> Attempt:
    """Settle a leaseless active Attempt as CANCELLED+RECOVERED (#2417 / #232 P3b).

    Second authorized RECOVERED writer: only CREATED/RUNNING with
    ``execution_lease is None`` and no prior ``cancellation_cause``. The
    owning-record resume assertion is the death proof — a sweep must never
    call this leaf, and a still-leased Attempt is refused so live ownership
    cannot be stolen. Generic ``transition_attempt`` still must not accept
    ``RECOVERED``.
    """
    moment = _now(at)
    status_label = getattr(attempt.status, "value", attempt.status)
    if attempt.status in TERMINAL_ATTEMPT_STATUSES:
        raise InvalidLifecycleTransition(
            f"cannot recover a {status_label} Attempt "
            f"({attempt.attempt_id!r}) as an orphan; terminal rows already have an outcome"
        )
    if attempt.status not in {AttemptStatus.CREATED, AttemptStatus.RUNNING}:
        raise InvalidLifecycleTransition(
            f"cannot recover a {status_label} Attempt "
            f"({attempt.attempt_id!r}) as an orphan; only CREATED/RUNNING are active"
        )
    if attempt.execution_lease is not None:
        raise InvalidLifecycleTransition(
            f"cannot recover Attempt {attempt.attempt_id!r} that still carries an "
            "execution lease; leased death proof is reclaim_attempt, not orphan recovery"
        )
    if attempt.cancellation_cause is not None:
        raise InvalidLifecycleTransition(
            f"cannot recover Attempt {attempt.attempt_id!r} that already carries "
            f"cancellation_cause={attempt.cancellation_cause.value}"
        )

    settled = transition_attempt(
        attempt,
        RECLAIMED_ATTEMPT_STATUS,
        at=moment,
        result=attempt.result,
        error=ORPHANED_ATTEMPT_ERROR if error is None else error,
        metrics=attempt.metrics,
    )
    values = settled.model_dump(mode="python")
    values["cancellation_cause"] = CancellationCause.RECOVERED
    return Attempt.model_validate(values)


#: What an open NodeRun settles to when its Run terminalizes (ADR-082426-a47f).
#:
#: Not the Run's own terminal status. The node did not succeed, fail or time
#: out — something outside it ended the work, and marking it `failed` under a
#: failed Run would invent a physical outcome it never had and count one failure
#: twice for anyone measuring node failures.
CASCADED_NODE_RUN_STATUS = RunStatus.CANCELLED


def cascaded_node_run_error(run_target: RunStatus) -> str:
    """Why an open NodeRun was settled, naming the Run's own outcome.

    The distinction is the whole value of the field here: without it a cascade
    is indistinguishable from six nodes that were each cancelled individually.
    """
    return f"cancelled because its Run terminalized as {run_target.value}"


def settle_open_node_run(
    node_run: NodeRun,
    run_target: RunStatus,
    *,
    at: datetime | None = None,
) -> NodeRun:
    """Settle one non-terminal NodeRun because its Run is terminalizing.

    Every non-terminal status has an edge to CANCELLED, so this cannot fail on
    a NodeRun the caller has already established is open.

    A paused node's accepted outcome is superseded rather than carried over,
    which `transition_node_run` already does for this target. That is not a
    choice available here: `NodeRun` validates that its status *is* its accepted
    outcome's `logical_status`, because an acceptance states the node's current
    logical disposition rather than recording a past one. A cancelled node whose
    acceptance still read `paused` would be a record claiming both. What the
    paused node was paused for survives where it was written, on the Attempt.
    """
    return transition_node_run(
        node_run,
        CASCADED_NODE_RUN_STATUS,
        at=at,
        error=cascaded_node_run_error(run_target),
    )


def refuse_completion_under_terminal_run(run_status: RunStatus, attempt_id: str) -> None:
    """Refuse a COMPLETED Attempt whose Run is already terminal (#1335).

    The executor's durable Run fence (`_settle_provider_success`) reads the
    Run and then writes the Attempt -- two awaits with a window between them
    that a concurrent cancellation can fill: the Run lands CANCELLED, and the
    stale success used to land as a COMPLETED row underneath it. The
    Attempt-level transition table cannot see the parent Run, so every store
    now re-reads the parent *inside the same write lock / transaction that
    writes the Attempt* and calls this -- the atomicity `transition_run`
    already gives its own cascade (ADR-082426-a47f).

    Only COMPLETED is refused. FAILED and TIMED_OUT record physical outcomes
    that stay true after the Run terminalized (a sibling failure, the run
    watchdog), and CANCELLED is how a run-level cancel and crash reclamation
    settle the Attempts they find -- refusing those would turn true records
    into raised errors inside the very handlers unwinding a cancellation.
    """
    if run_status in TERMINAL_RUN_STATUSES:
        raise InvalidLifecycleTransition(
            f"cannot complete Attempt {attempt_id!r} under a terminal Run ({run_status.value})"
        )


def _refuse_generic_recovered_cause(cancellation_cause: CancellationCause | None) -> None:
    """Generic transition may not stamp RECOVERED (#2421 / #232 P3c)."""
    if cancellation_cause is CancellationCause.RECOVERED:
        raise InvalidLifecycleTransition(
            "generic transition_attempt cannot stamp RECOVERED; "
            "use reclaim_attempt / compensate_unlaunched_attempt / recover_orphaned_attempt"
        )
    if cancellation_cause is not None and cancellation_cause is not CancellationCause.REQUESTED:
        raise InvalidLifecycleTransition(
            f"generic transition_attempt rejects cancellation_cause={cancellation_cause.value}"
        )


def _refuse_illegal_requested_stamp(
    attempt: Attempt,
    target: AttemptStatus,
    cancellation_cause: CancellationCause | None,
) -> None:
    """REQUESTED is CANCELLED-only and never rewrites an existing cause."""
    if cancellation_cause is None:
        return
    if target is not AttemptStatus.CANCELLED:
        raise InvalidLifecycleTransition(
            f"cancellation_cause requires target CANCELLED, not {target.value}"
        )
    if attempt.cancellation_cause is not None:
        raise InvalidLifecycleTransition(
            f"cannot rewrite cancellation_cause={attempt.cancellation_cause.value} "
            f"on Attempt {attempt.attempt_id!r}"
        )


def transition_attempt(
    attempt: Attempt,
    target: AttemptStatus,
    *,
    at: datetime | None = None,
    result: object | None = None,
    error: str | None = None,
    metrics: dict[str, object] | None = None,
    cancellation_cause: CancellationCause | None = None,
) -> Attempt:
    """Advance an Attempt's status; optionally stamp REQUESTED on CANCELLED.

    Generic callers may pass only ``None`` or ``REQUESTED``. ``RECOVERED`` is
    refused here — reclaim / compensate / orphan writers own that leaf (#2421 /
    #232 P3c). An already-caused Attempt refuses a rewrite.
    """
    if target not in ATTEMPT_TRANSITIONS[attempt.status]:
        raise InvalidLifecycleTransition(
            f"illegal transition: {attempt.status.value} -> {target.value}"
        )
    _refuse_generic_recovered_cause(cancellation_cause)
    _refuse_illegal_requested_stamp(attempt, target, cancellation_cause)

    timestamp = _now(at)
    values = attempt.model_dump(mode="python")
    values["status"] = target
    values["result"] = result
    values["error"] = error
    if metrics is not None:
        values["metrics"] = metrics
    if target is AttemptStatus.RUNNING and attempt.started_at is None:
        values["started_at"] = timestamp
    if target in TERMINAL_ATTEMPT_STATUSES:
        values["finished_at"] = timestamp
    settled = Attempt.model_validate(values)
    if cancellation_cause is CancellationCause.REQUESTED:
        stamped = settled.model_dump(mode="python")
        stamped["cancellation_cause"] = CancellationCause.REQUESTED
        return Attempt.model_validate(stamped)
    return settled


__all__ = [
    "ATTEMPT_TRANSITIONS",
    "CASCADED_NODE_RUN_STATUS",
    "ORPHANED_ATTEMPT_ERROR",
    "RECLAIMED_ATTEMPT_ERROR_PREFIX",
    "RECLAIMED_ATTEMPT_STATUS",
    "RUN_TRANSITIONS",
    "InvalidLifecycleTransition",
    "StaleLeaseRenewal",
    "UnearnedRunCompletion",
    "cascaded_node_run_error",
    "check_completion_is_earned",
    "compensate_unlaunched_attempt",
    "is_reclaimed_attempt",
    "latest_node_runs",
    "lease_is_expired",
    "reclaim_attempt",
    "reclaimed_attempt_error",
    "recover_leaseless_orphaned_attempt",
    "recover_orphaned_attempt",
    "refuse_completion_under_terminal_run",
    "renew_attempt_lease",
    "renewed_lease",
    "settle_open_node_run",
    "transition_attempt",
    "transition_node_run",
    "transition_path",
    "transition_run",
]
