from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import islice
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from maistro.workspaces.store import WorkspaceStore

from maistro.archive.protocols import ArchiveStore
from maistro.archive.types import ArchiveKey
from maistro.graph.definitions import Graph
from maistro.projects.scope_store import ProjectScopeStore
from maistro.runs.access import RunAuthorization, admission_identity_fields
from maistro.runs.concurrency import (
    ACTIVE_ROOT_STATUSES,
    RunConcurrencyExceeded,
    RunConcurrencyLimits,
)
from maistro.runs.evidence_json import json_of
from maistro.runs.lifecycle import (
    check_completion_is_earned,
    compensate_unlaunched_attempt,
    lease_is_expired,
    reclaim_attempt,
    recover_orphaned_attempt,
    refuse_completion_under_terminal_run,
    refuse_lease_renewal_under_cancelled_run,
    renew_attempt_lease,
    renewed_lease,
    settle_open_node_run,
    transition_attempt,
    transition_node_run,
    transition_run,
)
from maistro.runs.model import (
    DURABLE_GRAPH_FORK_PROVENANCE,
    POST_TERMINAL_CHILD_PROVENANCE,
    TERMINAL_ATTEMPT_STATUSES,
    TERMINAL_RUN_STATUSES,
    AcceptedNodeOutcome,
    Attempt,
    AttemptResult,
    AttemptStatus,
    CancellationCause,
    ExecutionLease,
    GraphSnapshot,
    NodeRun,
    Run,
    RunEvalScore,
    RunStatus,
    evidence_values_equal,
)
from maistro.runs.recovered_disposition import (
    materialize_recovered_disposition_plan,
    plan_recovered_attempt_disposition,
)
from maistro.runs.retention_scope import (
    GlobalRetentionScope,
    RetentionScope,
    WorkspaceRetentionScope,
    run_in_purge_scope,
)
from maistro.runs.sources import (
    ADMISSION_SOURCE,
    CHAT_SOURCE,
    EPHEMERAL_ADMISSION_SOURCES,
    TASK_QUEUE_SOURCE,
    occurrence_key,
)
from maistro.runs.store_boundary import RunStoreBoundary, require_admitted_actor

#: How many lapsed Attempts one reclaim sweep settles. Bounded for the same
#: reason the retention sweep is: a recovery pass must not become a long
#: transaction that blocks the workers it is trying to unblock.
DEFAULT_RECLAIM_BATCH = 100


def matches_chat_admission_snapshot(current: Run, expected: Run) -> bool:
    """Recheck an admission snapshot while the store holds its write authority.

    NodeRun absence must be checked under the same authority by the caller.
    This is a compare-and-cancel guard, not evidence that an owner died: the
    request or existing recovery policy still decides which snapshot to offer.
    """
    return (
        current.provenance.get(ADMISSION_SOURCE) == CHAT_SOURCE
        and current.status in (RunStatus.CREATED, RunStatus.QUEUED, RunStatus.RUNNING)
        and current.status is expected.status
        and current.updated_at == expected.updated_at
    )


class RunNotFound(KeyError):
    pass


class NodeRunNotFound(KeyError):
    pass


class AttemptNotFound(KeyError):
    pass


class RunIntegrityError(ValueError):
    pass


class ArchivedPayloadUnavailable(RunIntegrityError):
    """The row says its payload is in the archive and the archive cannot answer.

    A distinct failure because it is a distinct operator mistake: the record
    exists, the tombstone is intact, and what is missing is the tier that was
    configured when it was archived. Every other answer here is worse.
    Returning `None` would be decision 6's forbidden case -- indistinguishable
    from deletion by every caller -- and raising `RunNotFound` would say the
    opposite of what is true. Reconfigure the archive URL and the read works
    again; nothing has been lost.
    """

    def __init__(self, run_id: str, archive_key: str) -> None:
        super().__init__(
            f"canonical record {run_id!r} was archived to {archive_key!r} but no archive "
            f"store is configured; the record still exists in the tier it was moved to"
        )


class ActiveAttemptExists(RunIntegrityError):
    pass


@dataclass(frozen=True)
class RunEffectClaim:
    """The canonical result of an atomic logical-effect admission."""

    run: Run
    claimed: bool


class DuplicateOccurrence(RunIntegrityError):
    """A Run already exists for this `(schedule_id, scheduled_for)` (#220).

    Distinguished from every other integrity failure because the caller's
    correct response is the opposite one: nothing is wrong. Another ticker, or
    this process before a crash, already admitted that firing, and the right
    move is to treat the occurrence as fired and carry on — not to retry it, and
    not to abandon the batch.
    """

    def __init__(self, schedule_id: str, scheduled_for: str) -> None:
        self.schedule_id = schedule_id
        self.scheduled_for = scheduled_for
        super().__init__(
            f"schedule {schedule_id!r} already has a Run for occurrence {scheduled_for!r}"
        )


def attempt_fence_for_node_transition(
    expected_current_attempt_id: str | None,
    accepted_outcome: AcceptedNodeOutcome | None,
) -> str | None:
    """The Attempt a NodeRun transition must still be current for.

    An accepted outcome names the Attempt it settles. A caller that omits
    ``expected_current_attempt_id`` still cannot commit that outcome after a
    newer Attempt has claimed the NodeRun (#3346).
    """
    if accepted_outcome is None:
        return expected_current_attempt_id
    outcome_attempt_id = accepted_outcome.attempt_result.attempt_id
    if (
        expected_current_attempt_id is not None
        and expected_current_attempt_id != outcome_attempt_id
    ):
        raise RunIntegrityError(
            "accepted outcome attempt does not match the expected current Attempt"
        )
    return outcome_attempt_id


def validate_accepted_outcome_against_attempt(
    outcome: AcceptedNodeOutcome,
    attempt: Attempt,
) -> None:
    """Require authoritative logical evidence to match one canonical persisted Attempt."""
    expected = AttemptResult.from_attempt(attempt)
    actual = outcome.attempt_result
    if (
        actual.attempt_id != expected.attempt_id
        or actual.node_run_id != expected.node_run_id
        or actual.ordinal != expected.ordinal
        or actual.status is not expected.status
        or actual.finished_at != expected.finished_at
        or actual.error != expected.error
        or not evidence_values_equal(actual.result, expected.result)
    ):
        raise RunIntegrityError("accepted outcome does not match its canonical persisted Attempt")


def validate_eval_score_spine(
    *,
    run: Run,
    node_run: NodeRun,
    attempt: Attempt,
) -> None:
    """Require one eval score's spine references to agree (M7-A3).

    An eval record names the `Run` that produced the artifact, the `NodeRun`
    whose work it scores, and the physical `Attempt` whose evidence it scored.
    All three must exist and agree, or the record would be eval evidence
    hanging off nothing — the sidecar shape the contract forbids.
    """
    if node_run.run_id != run.run_id:
        raise RunIntegrityError(
            f"eval score NodeRun {node_run.node_run_id!r} belongs to Run {node_run.run_id!r}, "
            f"not Run {run.run_id!r}"
        )
    if attempt.node_run_id != node_run.node_run_id:
        raise RunIntegrityError(
            f"eval score Attempt {attempt.attempt_id!r} belongs to NodeRun "
            f"{attempt.node_run_id!r}, not NodeRun {node_run.node_run_id!r}"
        )


def require_repairable_attempt(attempt: Attempt) -> None:
    """A repair corrects a finished record; it never touches live work."""
    if attempt.status not in TERMINAL_ATTEMPT_STATUSES:
        raise RunIntegrityError(
            f"Attempt {attempt.attempt_id!r} has not finished; only a terminal "
            "Attempt's recorded result can be repaired"
        )


def outcome_embeds_attempt(node_run: NodeRun, attempt_id: str) -> bool:
    """Whether this NodeRun's accepted outcome embeds this Attempt's evidence."""
    outcome = node_run.accepted_outcome
    return outcome is not None and outcome.attempt_result.attempt_id == attempt_id


def repaired_accepted_outcome(
    outcome: AcceptedNodeOutcome,
    attempt: Attempt,
) -> AcceptedNodeOutcome:
    """The accepted outcome that still matches an Attempt whose result moved.

    Only the embedded physical copy is rebuilt. The logical projection --
    `result`, `error`, `logical_status` -- is what the NodeRun carries and what
    a caller reads; it was never emptied, and rewriting it here would make the
    repair a second acceptance rather than a correction of the physical record.
    """
    return outcome.model_copy(update={"attempt_result": AttemptResult.from_attempt(attempt)})


class StaleExecutionFence(RunIntegrityError):
    pass


RunCursor = tuple[str, str]


def _lease_expiry(attempt: Attempt) -> datetime:
    """The expiry of an Attempt the caller has already proven has a lease.

    ``lease_is_expired`` answers False for a leaseless Attempt, so every
    Attempt reaching the sort in ``reclaim_expired_attempts`` carries one —
    but that proof lives in the filter, where a type checker cannot see it.
    A lease with no expiry at all never lapses, so it sorts last.
    """
    lease = attempt.execution_lease
    if lease is None or lease.expires_at is None:  # pragma: no cover - filtered upstream
        return datetime.max.replace(tzinfo=UTC)
    return lease.expires_at


def run_cursor_key(run: Run) -> RunCursor:
    """Stable oldest-first key using the exact durable JSON timestamp."""
    created_at = run.model_dump(mode="json")["created_at"]
    if not isinstance(created_at, str):
        raise RunIntegrityError("Run.created_at did not serialize as JSON text")
    return (created_at, run.run_id)


def _run_matches_status_scope(
    run: Run,
    *,
    status: RunStatus,
    project_id: str | None,
    workspace_id: str | None,
    admission_source: str | None = None,
) -> bool:
    """Whether one Run belongs in a status/scope/consumer listing."""
    return (
        run.status is status
        and (project_id is None or run.project_id == project_id)
        and (workspace_id is None or run.workspace_id == workspace_id)
        and (admission_source is None or run.provenance.get(ADMISSION_SOURCE) == admission_source)
    )


def refuse_child_under_terminal_parent(
    parent_status: RunStatus,
    parent_run_id: str,
    child_provenance: Mapping[str, Any] | None,
) -> None:
    """Refuse filing a child Run under an already-terminal parent (#1621).

    Two children are accepted anyway, each because its own provenance
    carries an identity-bound fact naming the very parent this child is
    filed under:

    - the durable Graph fork (ADR-062 / ADR-082826-d9f5), whose fact is
      ``DURABLE_GRAPH_FORK_PROVENANCE``; and
    - the post-terminal child (``POST_TERMINAL_CHILD_PROVENANCE``): a
      control-plane operation minted after its requesting Run terminalized
      (a benchmark judge beneath a COMPLETED Run), or retry lineage beneath
      a FAILED Run.

    A fact naming a different Run does not exempt this child — the carve-out
    is the fact's parent identity, not its presence.
    """
    if parent_status not in TERMINAL_RUN_STATUSES:
        return
    provenance = child_provenance or {}
    for key in (DURABLE_GRAPH_FORK_PROVENANCE, POST_TERMINAL_CHILD_PROVENANCE):
        fact = provenance.get(key)
        if isinstance(fact, dict) and fact.get("parent_run_id") == parent_run_id:
            return
    raise RunIntegrityError(
        f"child Run cannot be filed under a terminal Run (terminal parent, {parent_status.value})"
    )


def validate_child_scope(
    parent: Run,
    *,
    workspace_id: str,
    project_id: str,
    allow_cross_project: bool = False,
    child_provenance: Mapping[str, Any] | None = None,
) -> None:
    """Refuse a child Run that escapes its parent's scope.

    Split out of `create_run` so a caller can run the same check *before* it
    causes a side effect it cannot take back. `agent.delegate_remote` is the
    case that made this necessary: it dispatched over HTTP (or queued an
    `A2ATask`) and only then asked for a child Run, so a delegation naming a
    foreign Workspace was refused *after* the remote work had already been
    handed over — the node reported failure while unauthorized work carried on
    somewhere else, and a retry dispatched it again.

    Duplicating the two conditions at the call site would have been the smaller
    diff and the worse one: the guard and its pre-flight would drift, and the
    pre-flight is exactly the copy that must not be weaker.
    """
    if parent.workspace_id != workspace_id:
        raise RunIntegrityError("child Run cannot cross Workspace boundaries")
    if parent.project_id != project_id and not allow_cross_project:
        raise RunIntegrityError(
            "child Run cannot implicitly cross Project boundaries; "
            "caller must authorize and request the destination Project"
        )
    refuse_child_under_terminal_parent(parent.status, parent.run_id, child_provenance)


def validate_effect_claim_parent(
    parent: Run | None,
    parent_node_run: NodeRun | None,
    *,
    parent_run_id: str | None,
    parent_node_run_id: str | None,
    workspace_id: str,
    project_id: str,
    allow_cross_project: bool,
) -> None:
    """Validate optional parent evidence before admitting an effect-keyed child Run."""
    if parent_node_run_id is not None and parent_run_id is None:
        raise RunIntegrityError("parent_node_run_id requires parent_run_id")
    if parent is None:
        return
    validate_child_scope(
        parent,
        workspace_id=workspace_id,
        project_id=project_id,
        allow_cross_project=allow_cross_project,
    )
    if parent_node_run is not None and parent_node_run.run_id != parent_run_id:
        raise RunIntegrityError("parent_node_run_id does not belong to parent_run_id")


@runtime_checkable
class ContinuationPurge(Protocol):
    """The slice of a Graph continuation store that a purge needs (#1175).

    Structural, so `InMemoryRunStore` can take any backend's continuation
    store without `runs` importing `graph.durable_runs`: the durable backends
    delete continuations inside their own purge transaction, and this is the
    in-memory store's equivalent seam. Optional — a store wired without one
    leaves continuation cleanup to
    `CanonicalDurableRunStore.reconcile_persistence`, the same crash backstop
    the durable stores rely on.
    """

    async def delete(self, run_id: str) -> bool: ...


#: Most Runs one `purge_expired_runs` call may delete.
#:
#: A bound, not a tuning knob. The first sweep after a long outage would
#: otherwise be an unbounded DELETE holding row locks across the whole spine,
#: which is how a retention sweep becomes a reason to disable the retention
#: sweep. Sweeping is opportunistic (ADR-082326-c126), so a backlog larger than
#: one batch simply drains over the next several sweeps.
DEFAULT_PURGE_BATCH = 500


@dataclass(frozen=True)
class PurgeOutcome:
    """What one purge did, per class of dependent evidence (#1175).

    The count a purge used to return was the one number that made retention
    look cheaper than it is: it said nothing about which Workspace was
    authorized, and nothing about the rows hanging off each Run. Retention
    metrics read this instead, so "purged 500" can never again mean "500 Runs,
    scope unknown, dependents unaccounted".

    Dispositions, and why each is what it is:

    - ``runs`` / ``node_runs`` / ``attempts`` — owned spine rows, deleted.
    - ``continuations`` — owned resumable state in ``graph_continuations``,
      deleted. The reference is logical — no foreign key — so nothing would
      notice it dangling, and a recovery scan would pick the orphan up and try
      to resume a Run whose identity no longer exists.

    Attribution history — the Event log, task and effect receipts, session
    turns, producer provenance — is preserved and uncounted. The per-table
    policy, including what the purge does not reach, is the inventory in
    `maistro.runs.retention_scope` (``RUN_REFERENCING_TABLES``).

    ``backlog_remaining`` is the difference between "the scope is drained"
    and "the batch ran out" — the one bit a bare count could never carry, and
    the one a retention alert is actually about.
    """

    scope: RetentionScope
    runs: int = 0
    node_runs: int = 0
    attempts: int = 0
    continuations: int = 0
    backlog_remaining: bool = False

    @property
    def workspace_id(self) -> str | None:
        """The Workspace this purge was authorized for, or None if global."""
        scope = self.scope
        return scope.workspace_id if isinstance(scope, WorkspaceRetentionScope) else None

    @property
    def is_global(self) -> bool:
        """Whether this purge ran under a presented global authorization."""
        return isinstance(self.scope, GlobalRetentionScope)

    @property
    def mode(self) -> str:
        """Bounded label for metric series: ``workspace`` or ``global``.

        Deliberately the mode and never the Workspace id — metric label
        values are bounded (#818), and Workspaces are caller-created.
        """
        return "global" if self.is_global else "workspace"


def is_purgeable(run: Run, cutoff: datetime) -> bool:
    """Whether retention may delete this Run as of ``cutoff`` (ADR-082326-c126).

    Three conditions, and all three are load-bearing:

    - a deadline was set at all — `None` means "retain indefinitely", which is
      the default and therefore every Run recorded before retention existed;
    - the deadline has passed;
    - the Run is terminal. The deadline is a floor, not a ceiling: a Run past
      its deadline that is still running keeps its execution identity, because
      deleting the identity of live work is worse than the storage it reclaims.
    """
    return (
        run.retention_expires_at is not None
        and run.retention_expires_at <= cutoff
        and run.status in TERMINAL_RUN_STATUSES
    )


#: How long a Run must have been terminal before the archive sweep considers it
#: cold. A default, not a policy: ADR-082226-f436 open question 1 declined to
#: freeze a number nobody had data for, and decision 10 leaves the horizon to
#: deployment configuration. Ninety days is long enough that nothing routine is
#: archived and short enough that the tier is exercised.
DEFAULT_ARCHIVE_AFTER = timedelta(days=90)


def is_archivable(run: Run, cutoff: datetime, *, archive_after: timedelta) -> bool:
    """Whether the archive sweep may move this Run's payload (f436 decision 10).

    The mirror of :func:`is_purgeable`, and deliberately its complement on the
    first condition rather than a second date of its own:

    - **`retention_expires_at is None`** — nobody chose a deletion date, so the
      Run is kept indefinitely. A Run *with* a deadline is purge-eligible and is
      never archived; decision 2 is explicit that archiving is not a way to
      avoid deciding deletion. Because the field is either null or not, the two
      populations cannot overlap, which is the property a separate
      `archive_after` column on the Run would have destroyed.
    - **terminal** — same reason as purging. Live work keeps its payload where
      it can be read without a network round trip.
    - **terminal for longer than `archive_after`** — measured from
      `finished_at`, which a terminal Run always has (`_validate_finished_at`).
      A Run that somehow lacks one is not archived rather than being treated as
      infinitely old, because "no timestamp" is not evidence of coldness.
    - **not carrying an occurrence claim** — `(schedule_id, scheduled_for)`
      lives only in the payload (migration 015 made it an expression index
      over `payload -> 'provenance'`, deliberately no columns), so nulling the
      payload releases the claim: the row drops out of the unique index, a
      stale ticker could re-admit the firing, and `get_run_for_occurrence`
      could no longer name the winner. Archiving that row would trade storage
      for exactly the duplicate-firing the claim exists to make impossible, so
      a claiming Run stays where the claim can see it. The tier still moves
      every task and chat Run — the population that has the bytes.
    """
    if run.retention_expires_at is not None:
        return False
    if run.status not in TERMINAL_RUN_STATUSES:
        return False
    if run.finished_at is None:
        return False
    if occurrence_key(run.provenance) is not None:
        return False
    return run.finished_at <= cutoff - archive_after


#: States a Run may be created directly in — the entry states a caller can
#: honestly know at admission. Anything terminal is excluded: work that has not
#: started cannot have ended.
_ADMISSIBLE_INITIAL_STATUSES = frozenset({RunStatus.CREATED, RunStatus.QUEUED})


def admit_in_state(run: Run, initial_status: RunStatus) -> Run:
    """Apply the state a Run is created in, before it is written anywhere.

    A Run whose caller already knows it is queued used to be inserted as
    CREATED and transitioned immediately afterwards — two commits on a durable
    store, with a window where a process death left a CREATED Run whose
    provenance named a receipt that was never queued, and which no recovery
    scan looks for. Deciding the state before the single insert closes it.
    """
    if initial_status is RunStatus.CREATED:
        return run
    if initial_status not in _ADMISSIBLE_INITIAL_STATUSES:
        raise RunIntegrityError(
            f"a Run cannot be created in state {initial_status.value!r}; admissible: "
            f"{', '.join(sorted(item.value for item in _ADMISSIBLE_INITIAL_STATUSES))}"
        )
    return transition_run(run, initial_status)


@runtime_checkable
class RunStore(Protocol):
    async def create_run(
        self,
        graph: Graph,
        *,
        parent_run_id: str | None = None,
        parent_node_run_id: str | None = None,
        allow_cross_project: bool = False,
        persona_id: str | None = None,
        actor_principal_id: str | None = None,
        authorization: RunAuthorization | None = None,
        provenance: dict[str, Any] | None = None,
        retention_expires_at: datetime | None = None,
        initial_status: RunStatus = RunStatus.CREATED,
        goal_id: str | None = None,
        goal_revision: int | None = None,
    ) -> Run:
        """Admit one Run over ``graph``.

        ``goal_id``/``goal_revision`` bind the Run to the canonical Goal and
        the exact desired-state revision it was admitted against (#1572). The
        binding is provenance: written once here, carried in the Run's payload
        from then on, and accepted from no other call — every later mutation
        of the Run leaves it untouched, so a historical Run always reads with
        the revision it used. Set both or neither; the model refuses half a
        binding.

        ``authorization`` is the delegated-identity seam (#1152): when given,
        it — not the caller-supplied actor string — fixes the Run's immutable
        initiating/acting identity facts, and the acting principal must be the
        authenticated principal or an agent it owns.
        """
        ...

    async def purge_expired_runs(
        self,
        scope: RetentionScope,
        *,
        now: datetime | None = None,
        limit: int = DEFAULT_PURGE_BATCH,
    ) -> PurgeOutcome: ...

    async def has_runs_in_project(self, project_id: str) -> bool: ...

    async def list_by_status(
        self,
        status: RunStatus,
        *,
        limit: int = 100,
        offset: int = 0,
        project_id: str | None = None,
        workspace_id: str | None = None,
        admission_source: str | None = None,
        after: RunCursor | None = None,
    ) -> list[Run]: ...

    async def non_terminal_run_stats(self) -> tuple[int, datetime | None]: ...

    async def list_recent_runs(
        self, workspace_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[Run]:
        """Retained hot Runs in one Workspace, newest first (created_at, run_id).

        Filters scope before pagination. Cold archive payloads are outside
        discovery, as with list_by_status; by-id inspection remains available.
        Product readers use ScopedRunReader for authorization.
        """
        ...

    async def get_run(self, run_id: str, *, principal_id: str | None = None) -> Run | None: ...

    async def find_run_by_task_receipt(self, task_id: str) -> Run | None:
        """The Run whose provenance names one task receipt, or None.

        The task admitter stamps the receipt id into ``provenance`` at admit;
        this is the lookup that makes a minted Run discoverable from the
        receipt its admission announced (#1176). None means no Run names the
        receipt. A Run whose payload has been archived cold is outside this
        search — hours past any retry window — and there is at most one: task
        ids are minted unique, and a second Run naming the same receipt is
        exactly the duplicate admission this lookup exists to prevent.
        """
        ...

    async def find_run_by_effect(self, effect_key: str) -> Run | None: ...

    async def claim_run_by_effect(
        self,
        graph: Graph,
        *,
        effect_key: str,
        parent_run_id: str | None = None,
        parent_node_run_id: str | None = None,
        allow_cross_project: bool = False,
        persona_id: str | None = None,
        actor_principal_id: str | None = None,
        provenance: dict[str, Any] | None = None,
        retention_expires_at: datetime | None = None,
        initial_status: RunStatus = RunStatus.CREATED,
    ) -> RunEffectClaim: ...

    async def find_occurrence_run(
        self,
        provenance: Mapping[str, Any] | None,
    ) -> Run | None:
        """The Run that already claims this provenance's occurrence, if any.

        The read half of the occurrence claim (#220, #1120). A duplicate
        admission is refused by `create_run`, but the refusal does not name the
        Run that won — and the loser of a manual-fire race owes its caller the
        same receipt the winner produced, which means resolving that Run. None
        means nobody holds the claim (the common case: nothing was admitted
        twice), not that the occurrence is free to double-fire — admission
        still owns that decision. Understands both claim shapes: nominal
        occurrences resolve by `scheduled_for`, manual fires by their
        `schedule_fire_id` token.
        """
        ...

    async def get_run_for_occurrence(self, schedule_id: str, scheduled_for: str) -> Run | None:
        """Resolve the canonical Run claiming one scheduled occurrence."""
        ...

    async def get_runs_for_occurrences(
        self, schedule_id: str, scheduled_fors: Sequence[str]
    ) -> dict[str, Run]:
        """Resolve every claim among `scheduled_fors`, in one round trip.

        The batched twin of `get_run_for_occurrence` (#1533): a caller
        checking many occurrences of the same schedule at once — the
        scheduling admitter's truncated-tail recovery walk — issues one query
        instead of one per occurrence, which is the difference between a
        single lookup and tens of thousands of serial ones on a schedule
        whose enumeration cap dropped a large tail. An occurrence with no
        claim is simply absent from the result, the same "no claim"
        `get_run_for_occurrence` answers with `None`.
        """
        ...

    async def find_delegation_run(self, delegation_key: str) -> Run | None: ...

    async def find_run_by_task_id(
        self,
        task_id: str,
        *,
        admission_source: str | None = TASK_QUEUE_SOURCE,
    ) -> Run | None:
        """The Run admitted for one task receipt id (#1690), or None.

        The read half of cross-replica task visibility: the Run is committed
        before a `POST /tasks` 202 is answerable, so any process sharing this
        store can resolve a receipt id it never admitted, even when the
        accepting replica's best-effort TaskRecord write (ADR-018) never
        landed. Scoped to `admission_source` by default because the
        ``task_id`` provenance key is the task queue's own; callers reaching
        for another source must say so explicitly. None means no Run claims
        this receipt id — the same "not found" a `get_run` miss means, not an
        error.
        """
        ...

    async def attach_delegation_receipt(
        self, run_id: str, task_id: str, *, target_agent: str | None = None
    ) -> Run: ...

    async def claim_delegation_transport_attempt(self, run_id: str) -> bool: ...

    async def cancel_unstarted_chat_run(self, expected: Run, *, error: str) -> bool:
        """Cancel only an unchanged chat admission with no NodeRuns, atomically."""
        ...

    async def transition_run(
        self,
        run_id: str,
        target: RunStatus,
        *,
        at: datetime | None = None,
        result: object | None = None,
        error: str | None = None,
        principal_id: str | None = None,
    ) -> Run: ...

    async def create_node_run(
        self,
        run_id: str,
        *,
        node_id: str,
        provenance: dict[str, Any] | None = None,
    ) -> NodeRun: ...

    async def get_node_run(
        self, node_run_id: str, *, principal_id: str | None = None
    ) -> NodeRun | None: ...

    async def list_node_runs(self, run_id: str) -> list[NodeRun]: ...

    async def record_node_run_provenance(
        self, node_run_id: str, *, patch: dict[str, Any]
    ) -> NodeRun:
        """Durably merge ``patch`` into a NodeRun's provenance (top-level keys).

        Explore-wave thesis provenance (M7-A8) is written here once at NodeRun
        creation and extended afterwards only by contract-checked writers. The
        merge is a shallow top-level update: callers composing nested records
        (``explore_wave``) pass the full nested value they want stored.
        """
        ...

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
    ) -> NodeRun: ...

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
    ) -> Attempt: ...

    async def renew_lease(
        self,
        attempt_id: str,
        *,
        fencing_token: str,
        ttl: timedelta,
        at: datetime | None = None,
    ) -> Attempt: ...

    async def reclaim_expired_attempts(
        self,
        *,
        now: datetime | None = None,
        limit: int = DEFAULT_RECLAIM_BATCH,
    ) -> list[Attempt]: ...

    async def reclaim_expired_attempt(
        self,
        attempt_id: str,
        *,
        now: datetime | None = None,
    ) -> Attempt | None:
        """Settle one Attempt by id when its finite lease has lapsed (#2358 / #232 P2b).

        Re-reads under the store's authoritative mutation protection, then
        commits ``CANCELLED`` + ``cancellation_cause=RECOVERED`` +
        ``finished_at`` together via ``reclaim_attempt``. Returns the newly
        written row, or ``None`` when nothing new was written (live lease,
        already terminal, no/infinite lease). Missing ids raise
        ``AttemptNotFound`` — never invent a reclaim for an absent row.
        """
        ...

    async def compensate_unlaunched_attempt(
        self,
        attempt_id: str,
        *,
        fencing_token: str,
        at: datetime | None = None,
        result: object | None = None,
        error: str | None = None,
    ) -> Attempt:
        """Settle the executor's own CREATED prelaunch failure (#2369 / #232 P2d).

        Re-reads under authoritative mutation protection, checks the fence,
        then commits ``CANCELLED`` + ``RECOVERED`` via
        ``compensate_unlaunched_attempt``. Refuses RUNNING / terminal / stale
        fence / already-caused winners rather than rewriting them.
        """
        ...

    async def apply_recovered_attempt_disposition(
        self,
        attempt_id: str,
        *,
        at: datetime | None = None,
    ) -> tuple[NodeRun, Run]:
        """Park NodeRun/Run for one already-persisted RECOVERED Attempt (#232 P4a).

        One authoritative write: resolve lineage, lock the Run then every
        NodeRun in deterministic identity order, read Attempt facts without
        Attempt row locks, revalidate typed RECOVERED + current identity, then
        atomically commit eligible parking. Returns the settled (NodeRun, Run),
        including no-op preserves. Raises ``RecoveredDispositionRefused`` for
        requested/unknown/CREATED-QUEUED refusals; ``AttemptNotFound`` when the
        id is absent. Events stay outside this commit.
        """
        ...

    async def recover_orphaned_attempt(
        self,
        attempt_id: str,
        *,
        owning_run_id: str,
        at: datetime | None = None,
        error: str | None = None,
    ) -> Attempt:
        """Settle a leaseless active Attempt under explicit owning-record resume (#2417).

        Re-reads under authoritative mutation protection, checks
        ``owning_run_id`` lineage, then commits ``CANCELLED`` + ``RECOVERED``
        via ``recover_orphaned_attempt``. Leased / terminal / wrong-run /
        already-caused winners refuse. The sweep must not call this seam.
        """
        ...

    async def get_attempt(
        self, attempt_id: str, *, principal_id: str | None = None
    ) -> Attempt | None: ...

    async def list_attempts(self, node_run_id: str) -> list[Attempt]: ...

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
    ) -> Attempt: ...

    async def repair_attempt_result(self, attempt_id: str, *, result: object) -> Attempt: ...

    async def delete_run(self, run_id: str, *, force: bool = False) -> bool: ...

    async def record_eval_score(self, eval_score: RunEvalScore) -> RunEvalScore: ...

    async def list_eval_scores(self, run_id: str) -> list[RunEvalScore]: ...

    async def get_eval_score(self, eval_id: str) -> RunEvalScore | None: ...


#: Retention bound for the in-memory store. Not a tuning knob so much as an
#: admission that this store is used by long-lived processes: maistro-server
#: creates one Run per submitted task, and nothing else evicts them. `TaskQueue`
#: met the smaller version of this problem and answered it the same way, with
#: the same two numbers — prune terminal entries down to a target rather than
#: trimming one at a time, so the cost is amortised.
MAX_IN_MEMORY_RUNS = 10_000
RUN_PRUNE_TARGET = 8_000


class InMemoryRunStore:
    """Reference lifecycle store for canonical Run -> NodeRun -> Attempt state.

    Bounded: terminal Runs are evicted oldest-first once the store exceeds
    :data:`MAX_IN_MEMORY_RUNS`. Only terminal ones — evicting a live Run would
    delete the execution identity of work still running, which is worse than the
    memory it reclaims. A store that is entirely live at the limit therefore
    keeps growing, and that is the correct failure: it means the process has ten
    thousand unfinished Runs, which is a different problem and should look like
    one.
    """

    def __init__(
        self,
        *,
        project_store: ProjectScopeStore,
        workspace_store: WorkspaceStore | None = None,
        max_runs: int = MAX_IN_MEMORY_RUNS,
        prune_target: int = RUN_PRUNE_TARGET,
        archive_store: ArchiveStore | None = None,
        continuation_store: ContinuationPurge | None = None,
        concurrency_limits: RunConcurrencyLimits | None = None,
    ) -> None:
        if prune_target > max_runs:
            raise ValueError("prune_target cannot exceed max_runs")
        self._project_store = project_store
        self._workspace_store = workspace_store
        self._concurrency_limits = concurrency_limits or RunConcurrencyLimits.configured()
        # The same seam `archive_store` is: a capability the reference store
        # may be wired with, so a retention sweep reclaims Graph continuation
        # state along with the Run it belongs to (#1175). None — the default —
        # leaves the cleanup to `reconcile_persistence`, which is correct but
        # later; wiring it here is what makes the sweep referentially complete
        # in one call.
        self._continuation_store = continuation_store
        # None is the default and means the tier is off (f436 decision 9): no
        # archive store configured is today's behaviour unchanged, with no
        # warning, because warning on a deliberate choice is how operators
        # learn to ignore warnings.
        self._archive_store = archive_store
        # The tombstone the durable stores keep in a column. `PgRunStore`
        # selects candidates with `archive_key IS NULL`, so a Run it has
        # already archived is not a candidate again; without the same record
        # here this store would re-put identical bytes on every sweep and
        # report them as newly archived work. The put itself is idempotent
        # (keys are content-addressed) -- the count is what would lie.
        self._archived: dict[str, ArchiveKey] = {}
        self._max_runs = max_runs
        self._prune_target = prune_target
        self._runs: OrderedDict[str, Run] = OrderedDict()
        self._node_runs: dict[str, NodeRun] = {}
        self._attempts: dict[str, Attempt] = {}
        # `(schedule_id, scheduled_for)` -> run_id, for the Runs that claim an
        # occurrence (#220). Held beside the Runs rather than derived by
        # scanning them, because the check is on the hot admission path and a
        # scan would be linear in every Run the store holds.
        self._occurrences: dict[tuple[str, str], str] = {}
        # `canvas_job_id` -> run_id (#1055 review, migration 039). Same shape
        # as `_occurrences`: two workers racing the same Canvas idempotency
        # key both compute the same deterministic `canvas_job_id` before
        # either inserts, and this is the claim that refuses the second one
        # rather than leaving two Runs that agree on one job id.
        self._canvas_job_claims: dict[str, str] = {}
        # Append-only eval evidence keyed by eval_id (M7-A3). No per-run index:
        # the volume is the scored dimensions of the Runs held here, and the
        # spine maps run_id -> node_run_ids already.
        self._eval_scores: dict[str, RunEvalScore] = {}

    def _run_boundary(self) -> RunStoreBoundary:
        if self._workspace_store is None:
            from maistro.runs.scoped_reads import RunNotVisible

            raise RunNotVisible
        return RunStoreBoundary(self, self._workspace_store, self._project_store)

    def _prune_terminal_runs(self) -> None:
        """Evict the oldest terminal Runs once the store exceeds its bound.

        Ephemeral sources first (:data:`EPHEMERAL_ADMISSION_SOURCES`). Without
        that ordering this bound is source-agnostic, so a burst of chat turns
        evicts the oldest *task* Runs to make room for itself — thousands of
        task receipts left holding a `run_id` that no longer resolves, which is
        the exact cross-eviction the chat retention policy claims to prevent
        (ADR-082326-c126). The admitter's own window cannot prevent it either,
        because this runs inside `create_run`, before any admitter sees the new
        Run.
        """
        if len(self._runs) <= self._max_runs:
            return
        budget = len(self._runs) - self._prune_target
        for run_id in list(islice(self._evictable(ephemeral_only=True), budget)):
            self._forget_run(run_id)
        # Durable-source Runs are touched only if the store is *still* over its
        # hard bound — never merely to reach the softer prune target. Falling
        # through on the target would evict a task Run for every chat turn once
        # the ephemeral supply ran out, which is the same cross-eviction by a
        # slower route.
        if len(self._runs) <= self._max_runs:
            return
        remaining = len(self._runs) - self._prune_target
        for run_id in list(islice(self._evictable(ephemeral_only=False), remaining)):
            self._forget_run(run_id)

    def _evictable(self, *, ephemeral_only: bool) -> Iterator[str]:
        """Terminal Run ids in admission order, oldest first."""
        for run_id, run in self._runs.items():
            if run.status not in TERMINAL_RUN_STATUSES:
                continue
            source = run.provenance.get(ADMISSION_SOURCE)
            if ephemeral_only and source not in EPHEMERAL_ADMISSION_SOURCES:
                continue
            yield run_id

    def _release_occurrence_claim(self, forgotten: Run, run_id: str) -> None:
        """Release `forgotten`'s schedule-occurrence claim, if it held one.

        The claim goes with the Run, so a Run this store evicted or a
        retention sweep deleted stops blocking its occurrence. That is the
        right coupling: nothing is duplicated by re-admitting a firing whose
        only record has been deliberately destroyed, and keeping the claim
        would be an unreachable row asserting something no longer true.
        """
        occurrence = occurrence_key(forgotten.provenance)
        if occurrence is not None and self._occurrences.get(occurrence) == run_id:
            del self._occurrences[occurrence]

    def _release_canvas_job_claim(self, forgotten: Run, run_id: str) -> None:
        """Release `forgotten`'s Canvas job claim, if it held one.

        Same coupling as `_release_occurrence_claim`, for the Canvas
        `canvas_job_id` claim (#1055 review, migration 039).
        """
        canvas_job_id = forgotten.provenance.get("canvas_job_id")
        if (
            isinstance(canvas_job_id, str)
            and canvas_job_id
            and self._canvas_job_claims.get(canvas_job_id) == run_id
        ):
            del self._canvas_job_claims[canvas_job_id]

    def _forget_run(self, run_id: str) -> None:
        """Drop a Run and everything hanging off it.

        The NodeRuns and Attempts go with it. Leaving them would keep the larger
        half of the memory while removing the index into it — a leak that is
        also unreachable.
        """
        forgotten = self._runs.pop(run_id)
        self._release_occurrence_claim(forgotten, run_id)
        self._release_canvas_job_claim(forgotten, run_id)
        node_run_ids = {
            node_run_id
            for node_run_id, node_run in self._node_runs.items()
            if node_run.run_id == run_id
        }
        for node_run_id in node_run_ids:
            del self._node_runs[node_run_id]
        for attempt_id in [
            attempt_id
            for attempt_id, attempt in self._attempts.items()
            if attempt.node_run_id in node_run_ids
        ]:
            del self._attempts[attempt_id]
        # Eval scores are Run evidence: they die with the Run, never before it
        # and never after (M7-A3).
        for eval_id in [
            eval_id for eval_id, score in self._eval_scores.items() if score.run_id == run_id
        ]:
            del self._eval_scores[eval_id]

    async def create_run(
        self,
        graph: Graph,
        *,
        parent_run_id: str | None = None,
        parent_node_run_id: str | None = None,
        allow_cross_project: bool = False,
        persona_id: str | None = None,
        actor_principal_id: str | None = None,
        authorization: RunAuthorization | None = None,
        provenance: dict[str, Any] | None = None,
        retention_expires_at: datetime | None = None,
        initial_status: RunStatus = RunStatus.CREATED,
        goal_id: str | None = None,
        goal_revision: int | None = None,
    ) -> Run:
        identities = admission_identity_fields(
            graph,
            authorization=authorization,
            legacy_actor_principal_id=actor_principal_id,
        )
        await self._validate_graph_scope(graph)
        if parent_node_run_id is not None and parent_run_id is None:
            raise RunIntegrityError("parent_node_run_id requires parent_run_id")
        if parent_run_id is not None:
            parent = self._require_run(parent_run_id)
            validate_child_scope(
                parent,
                workspace_id=graph.workspace_id,
                project_id=graph.project_id,
                allow_cross_project=allow_cross_project,
                child_provenance=provenance,
            )
            if parent_node_run_id is not None:
                parent_node_run = self._require_node_run(parent_node_run_id)
                if parent_node_run.run_id != parent_run_id:
                    raise RunIntegrityError("parent_node_run_id does not belong to parent_run_id")
        run = Run(
            workspace_id=graph.workspace_id,
            project_id=graph.project_id,
            graph=GraphSnapshot.from_graph(graph.model_copy(deep=True)),
            parent_run_id=parent_run_id,
            parent_node_run_id=parent_node_run_id,
            persona_id=persona_id,
            actor_principal_id=identities["actor_principal_id"],
            initiating_principal_id=identities["initiating_principal_id"],
            acting_principal_id=identities["acting_principal_id"],
            provenance=dict(provenance or {}),
            retention_expires_at=retention_expires_at,
            goal_id=goal_id,
            goal_revision=goal_revision,
        )
        run = admit_in_state(run, initial_status)
        self._claim_occurrence(run)
        self._claim_canvas_job(run)
        # After the claims, so a duplicate is refused as one rather than as
        # backpressure; no await between this count and the insert below.
        self._admit_root(run)
        self._runs[run.run_id] = run
        self._prune_terminal_runs()
        return run.model_copy(deep=True)

    def _admit_root(self, run: Run) -> None:
        if run.parent_run_id is not None:
            return
        principal = run.actor_principal_id or None
        active = [
            other
            for other in self._runs.values()
            if other.parent_run_id is None and other.status in ACTIVE_ROOT_STATUSES
        ]
        try:
            self._concurrency_limits.check(
                workspace_active=sum(other.workspace_id == run.workspace_id for other in active),
                principal_active=(
                    sum(other.actor_principal_id == principal for other in active)
                    if principal is not None
                    else None
                ),
                system_active=len(active),
            )
        except RunConcurrencyExceeded:
            self._release_occurrence_claim(run, run.run_id)
            self._release_canvas_job_claim(run, run.run_id)
            raise

    def _claim_occurrence(self, run: Run) -> None:
        """Atomically claim `run`'s schedule occurrence, if it names one.

        Checked and claimed with no await between, which is what makes this
        atomic here: this store runs in one event loop, and the two halves
        cannot be interleaved by another coroutine. The durable backends get
        the same guarantee from a unique index instead (migration 015).
        """
        occurrence = occurrence_key(run.provenance)
        if occurrence is None:
            return
        if occurrence in self._occurrences:
            raise DuplicateOccurrence(*occurrence)
        self._occurrences[occurrence] = run.run_id

    def _claim_canvas_job(self, run: Run) -> None:
        """Atomically claim `run`'s Canvas job id, if it is a Canvas admission.

        Same no-await claim as `_claim_occurrence`, mirrored by a real unique
        index on the durable backends (#1055 review, migration 039). Scoped
        to `admission_source == "canvas_generation"` too: the field name
        alone is not exclusively Canvas-owned, and a Run from an unrelated
        source that happens to carry the same string in its own provenance
        must not be able to block a real admission.
        """
        canvas_job_id = run.provenance.get("canvas_job_id")
        if not (
            isinstance(canvas_job_id, str)
            and canvas_job_id
            and run.provenance.get(ADMISSION_SOURCE) == "canvas_generation"
        ):
            return
        if canvas_job_id in self._canvas_job_claims:
            raise RunIntegrityError(f"a Run already claims Canvas job {canvas_job_id!r}")
        self._canvas_job_claims[canvas_job_id] = run.run_id

    async def find_occurrence_run(
        self,
        provenance: Mapping[str, Any] | None,
    ) -> Run | None:
        occurrence = occurrence_key(dict(provenance or {}))
        if occurrence is None:
            return None
        run_id = self._occurrences.get(occurrence)
        if run_id is None:
            return None
        run = self._runs.get(run_id)
        return run.model_copy(deep=True) if run is not None else None

    def _referenced_by_children(self) -> tuple[set[str], set[str]]:
        """The Run and NodeRun ids some other Run names as its parent."""
        parent_runs = {
            run.parent_run_id for run in self._runs.values() if run.parent_run_id is not None
        }
        parent_node_runs = {
            run.parent_node_run_id
            for run in self._runs.values()
            if run.parent_node_run_id is not None
        }
        return parent_runs, parent_node_runs

    def _has_child(
        self,
        run_id: str,
        parent_runs: set[str],
        parent_node_runs: set[str],
    ) -> bool:
        if run_id in parent_runs:
            return True
        return any(
            node_run.node_run_id in parent_node_runs
            for node_run in self._node_runs.values()
            if node_run.run_id == run_id
        )

    def _purge_doomed(self, scope: RetentionScope, cutoff: datetime) -> list[Run]:
        """Expired terminal Runs inside ``scope`` that no other Run descends from."""
        parent_runs, parent_node_runs = self._referenced_by_children()
        return [
            run
            for run in self._runs.values()
            if run_in_purge_scope(run, scope)
            and is_purgeable(run, cutoff)
            and not self._has_child(run.run_id, parent_runs, parent_node_runs)
        ]

    def _spine_counts(self, selected_ids: set[str]) -> tuple[int, int]:
        """NodeRuns and Attempts that die with the selected Runs."""
        node_run_ids = {
            node_run_id
            for node_run_id, node_run in self._node_runs.items()
            if node_run.run_id in selected_ids
        }
        attempts = sum(
            1 for attempt in self._attempts.values() if attempt.node_run_id in node_run_ids
        )
        return len(node_run_ids), attempts

    async def _delete_continuations(self, selected_ids: set[str]) -> int:
        """Delete Graph continuations for the purged Runs; count what went."""
        if self._continuation_store is None:
            return 0
        continuations = 0
        for run_id in selected_ids:
            if await self._continuation_store.delete(run_id):
                continuations += 1
        return continuations

    async def purge_expired_runs(
        self,
        scope: RetentionScope,
        *,
        now: datetime | None = None,
        limit: int = DEFAULT_PURGE_BATCH,
    ) -> PurgeOutcome:
        """Delete up to ``limit`` expired terminal Runs inside ``scope``.

        Orphan-safe: a Run some other Run descends from is skipped, however
        expired. The durable backend enforces that with `ON DELETE RESTRICT`
        and this one must agree, or the same retention policy would produce a
        dangling parent pointer here and an integrity error there.

        The scope is the whole of the deletion authority (#1175): a Workspace
        sweep cannot see another Workspace's Runs, and a store-wide sweep is
        only ever an explicit `GlobalRetentionScope` — never the absence of a
        predicate, because a parameter nobody can forget is the one thing that
        makes the default honest.

        The spine forgets run without an await between them, so the sweep is
        atomic with respect to this event loop: two concurrent sweeps divide
        a backlog, and neither can double-count a Run the other deleted.
        Continuations go after the spine — this store has no transaction to
        offer a collaborator — so the window between "Run gone" and
        "continuation gone" is closed by
        `CanonicalDurableRunStore.reconcile_persistence`, the same backstop
        the durable stores keep for a crash.
        """
        if limit <= 0:
            raise ValueError("limit must be positive")
        cutoff = now if now is not None else datetime.now(UTC)
        doomed = self._purge_doomed(scope, cutoff)
        selected = doomed[:limit]
        selected_ids = {run.run_id for run in selected}
        node_runs, attempts = self._spine_counts(selected_ids)
        for run in selected:
            self._forget_run(run.run_id)
        continuations = await self._delete_continuations(selected_ids)
        return PurgeOutcome(
            scope=scope,
            runs=len(selected),
            node_runs=node_runs,
            attempts=attempts,
            continuations=continuations,
            backlog_remaining=len(doomed) > limit,
        )

    async def non_terminal_run_stats(self) -> tuple[int, datetime | None]:
        """How many Runs are non-terminal, and when the oldest one was created.

        The recovery tick's visibility (#462/#338): durable state claiming work
        is in flight is exactly what recovery exists to own, so its count and
        age must be observable without walking every Run by hand. Cheap on
        every backend — a status filter, no payload materialization beyond the
        oldest timestamp.
        """
        open_runs = [run for run in self._runs.values() if run.status not in TERMINAL_RUN_STATUSES]
        if not open_runs:
            return 0, None
        return len(open_runs), min(run.created_at for run in open_runs)

    async def archive_cold_runs(
        self,
        *,
        now: datetime | None = None,
        archive_after: timedelta = DEFAULT_ARCHIVE_AFTER,
        limit: int = DEFAULT_PURGE_BATCH,
    ) -> int:
        """Archive up to ``limit`` cold Runs. Returns how many went.

        The counterpart of :meth:`purge_expired_runs`, and deliberately not part
        of it: :func:`is_archivable` and :func:`is_purgeable` select disjoint
        populations, because f436 decision 2 refuses to let archiving stand in
        for a deletion decision.

        This store keeps the Run resident after archiving, which is not a
        shortcut. `InMemoryRunStore` is the reference implementation of the
        *protocol*, not a tier that saves bytes — it is already bounded by
        eviction. What it must prove is the contract the durable stores are held
        to: that the payload reaches the archive, and that a read afterwards
        still returns the record rather than an empty result.
        """
        if limit <= 0:
            raise ValueError("limit must be positive")
        if self._archive_store is None:
            return 0
        cutoff = now if now is not None else datetime.now(UTC)
        cold = [
            run
            for run in self._runs.values()
            if run.run_id not in self._archived
            and is_archivable(run, cutoff, archive_after=archive_after)
        ]
        for run in cold[:limit]:
            await self._archive_tree(run)
            # `json_of`, not `model_dump_json`: pydantic serialises NaN and
            # Infinity to `null`, and `evidence_json` exists precisely so the
            # three backends cannot disagree about what was recorded. Archiving
            # through the default serialiser would make the archive the one
            # place a non-finite result silently became `None`.
            self._archived[run.run_id] = await self._archive_store.put(
                json_of(run).encode("utf-8"), scope=run.project_id
            )
        return min(len(cold), limit)

    async def _archive_tree(self, run: Run) -> None:
        """Put the NodeRun and Attempt payloads under one Run.

        The whole tree goes cold together, because the Attempt evidence is what
        the tier exists to move: a Run's own payload is a graph snapshot and a
        result, while the rows underneath are one per physical try. Archiving
        the Run alone would move the index and leave the book.

        This store does not drop what it puts -- see the note above -- so what
        this proves is that the bytes reach the archive under the Run's scope,
        which is what the durable stores are held to.
        """
        assert self._archive_store is not None  # nosec B101 - caller checked
        node_runs = [n for n in self._node_runs.values() if n.run_id == run.run_id]
        for node_run in node_runs:
            for attempt in self._attempts.values():
                if attempt.node_run_id != node_run.node_run_id:
                    continue
                await self._archive_store.put(
                    json_of(attempt).encode("utf-8"), scope=run.project_id
                )
            await self._archive_store.put(json_of(node_run).encode("utf-8"), scope=run.project_id)

    async def has_runs_in_project(self, project_id: str) -> bool:
        """Whether any Run is filed in this Project.

        Consulted by `InMemoryProjectScopeStore.delete()` so a Project cannot
        be deleted out from under its Run history. PostgreSQL enforces the same
        rule with a foreign key; this is the reference store's equivalent.
        """
        return any(run.project_id == project_id for run in self._runs.values())

    async def list_by_status(
        self,
        status: RunStatus,
        *,
        limit: int = 100,
        offset: int = 0,
        project_id: str | None = None,
        workspace_id: str | None = None,
        admission_source: str | None = None,
        after: RunCursor | None = None,
    ) -> list[Run]:
        """Runs currently in ``status``, oldest first.

        The query a canonical consumer needs to find admitted work (#251),
        mirrored from `DurableRunStore.list_by_status` so the two stores stop
        diverging on query surface. Oldest-first, so a bounded tick drains a
        backlog fairly instead of starving what arrived first.

        A caller that needs to see *every* row eventually, rather than only the
        oldest page, passes ``offset`` and walks it: the resume tick does, because
        its filter is applied after the query and a standing prefix of ineligible
        rows would otherwise hide everything behind it forever (#666 review).
        """
        if limit <= 0:
            raise ValueError("limit must be positive")
        if offset < 0:
            raise ValueError("offset must not be negative")
        matching = sorted(
            (
                run
                for run in self._runs.values()
                if _run_matches_status_scope(
                    run,
                    status=status,
                    project_id=project_id,
                    workspace_id=workspace_id,
                    admission_source=admission_source,
                )
            ),
            key=run_cursor_key,
        )
        if after is not None:
            matching = [run for run in matching if run_cursor_key(run) > after]
        return [run.model_copy(deep=True) for run in matching[offset : offset + limit]]

    async def list_recent_runs(
        self, workspace_id: str, *, limit: int = 100, offset: int = 0
    ) -> list[Run]:
        if limit <= 0 or offset < 0:
            raise ValueError("limit must be positive and offset non-negative")
        matching = sorted(
            (
                run
                for run in self._runs.values()
                if run.workspace_id == workspace_id and run.run_id not in self._archived
            ),
            key=run_cursor_key,
            reverse=True,
        )
        return [run.model_copy(deep=True) for run in matching[offset : offset + limit]]

    async def get_run(self, run_id: str, *, principal_id: str | None = None) -> Run | None:
        run = self._runs.get(run_id)
        if run is None:
            return None
        if principal_id is not None:
            await self._run_boundary().require_run(run_id, principal_id=principal_id)
        return run.model_copy(deep=True)

    async def find_run_by_task_receipt(self, task_id: str) -> Run | None:
        # Insertion-order scan; a match is unique by construction (see the
        # protocol docstring). The provenance key is spelled by the task
        # admitter's TASK_ID_KEY; a literal here avoids the runs->tasks import
        # edge the constant would drag in.
        for run in self._runs.values():
            if run.provenance.get("task_id") == task_id:
                return run.model_copy(deep=True)
        return None

    async def find_run_by_effect(self, effect_key: str) -> Run | None:
        for run in self._runs.values():
            if run.provenance.get("effect_key") == effect_key:
                return run.model_copy(deep=True)
        return None

    async def claim_run_by_effect(
        self,
        graph: Graph,
        *,
        effect_key: str,
        parent_run_id: str | None = None,
        parent_node_run_id: str | None = None,
        allow_cross_project: bool = False,
        persona_id: str | None = None,
        actor_principal_id: str | None = None,
        provenance: dict[str, Any] | None = None,
        retention_expires_at: datetime | None = None,
        initial_status: RunStatus = RunStatus.CREATED,
    ) -> RunEffectClaim:
        """Atomically claim a logical effect in the reference store.

        Validation is the only await before the check and insert. The store is
        event-loop confined, so another caller cannot interleave the claim.
        Durable stores provide the same contract with a database uniqueness
        constraint.
        """
        if not effect_key:
            raise ValueError("effect_key must be non-empty")
        await self._validate_graph_scope(graph)
        for existing in self._runs.values():
            if existing.provenance.get("effect_key") == effect_key:
                return RunEffectClaim(existing.model_copy(deep=True), False)
        parent = self._require_run(parent_run_id) if parent_run_id is not None else None
        parent_node_run = (
            self._require_node_run(parent_node_run_id)
            if parent is not None and parent_node_run_id is not None
            else None
        )
        validate_effect_claim_parent(
            parent,
            parent_node_run,
            parent_run_id=parent_run_id,
            parent_node_run_id=parent_node_run_id,
            workspace_id=graph.workspace_id,
            project_id=graph.project_id,
            allow_cross_project=allow_cross_project,
        )
        run = admit_in_state(
            Run(
                workspace_id=graph.workspace_id,
                project_id=graph.project_id,
                graph=GraphSnapshot.from_graph(graph.model_copy(deep=True)),
                parent_run_id=parent_run_id,
                parent_node_run_id=parent_node_run_id,
                persona_id=persona_id,
                actor_principal_id=require_admitted_actor(actor_principal_id),
                provenance={**dict(provenance or {}), "effect_key": effect_key},
                retention_expires_at=retention_expires_at,
            ),
            initial_status,
        )
        self._runs[run.run_id] = run
        self._prune_terminal_runs()
        return RunEffectClaim(run.model_copy(deep=True), True)

    async def get_run_for_occurrence(self, schedule_id: str, scheduled_for: str) -> Run | None:
        """Resolve an occurrence through its claim index, never by scanning Runs."""
        run_id = self._occurrences.get((schedule_id, scheduled_for))
        return await self.get_run(run_id) if run_id is not None else None

    async def get_runs_for_occurrences(
        self, schedule_id: str, scheduled_fors: Sequence[str]
    ) -> dict[str, Run]:
        """The batched twin of `get_run_for_occurrence`, from the same index."""
        found: dict[str, Run] = {}
        for scheduled_for in scheduled_fors:
            run_id = self._occurrences.get((schedule_id, scheduled_for))
            if run_id is None:
                continue
            run = await self.get_run(run_id)
            if run is not None:
                found[scheduled_for] = run
        return found

    async def find_delegation_run(self, delegation_key: str) -> Run | None:
        for run in self._runs.values():
            if run.provenance.get("delegation_key") == delegation_key:
                return run.model_copy(deep=True)
        return None

    async def find_run_by_task_id(
        self,
        task_id: str,
        *,
        admission_source: str | None = TASK_QUEUE_SOURCE,
    ) -> Run | None:
        # The in-memory store is small by construction (bounded, pruned), so
        # the reference implementation scans; the durable stores answer from
        # their provenance expressions instead.
        for run in self._runs.values():
            if run.provenance.get("task_id") != task_id:
                continue
            if (
                admission_source is not None
                and run.provenance.get(ADMISSION_SOURCE) != admission_source
            ):
                continue
            return run.model_copy(deep=True)
        return None

    async def attach_delegation_receipt(
        self, run_id: str, task_id: str, *, target_agent: str | None = None
    ) -> Run:
        run = self._require_run(run_id)
        existing = str(run.provenance.get("a2a_task_id") or "")
        if existing and existing != task_id:
            raise RunIntegrityError("delegation receipt conflicts with canonical receipt")
        provenance = dict(run.provenance)
        provenance["a2a_task_id"] = task_id
        if target_agent:
            provenance["target_agent"] = target_agent
        updated = run.model_copy(update={"provenance": provenance})
        self._runs[run_id] = updated
        return updated.model_copy(deep=True)

    async def claim_delegation_transport_attempt(self, run_id: str) -> bool:
        """Claim the only allowed attempt to cross the transport boundary."""
        run = self._require_run(run_id)
        if run.provenance.get("transport_attempted"):
            return False
        provenance = dict(run.provenance)
        provenance["transport_attempted"] = True
        self._runs[run_id] = run.model_copy(update={"provenance": provenance})
        return True

    async def cancel_unstarted_chat_run(self, expected: Run, *, error: str) -> bool:
        # No await: parent comparison, child absence and cancellation are one
        # event-loop operation, serialized with create_node_run.
        current = self._require_run(expected.run_id)
        if not matches_chat_admission_snapshot(current, expected):
            return False
        if self._node_runs_of(expected.run_id):
            return False
        self._runs[expected.run_id] = transition_run(current, RunStatus.CANCELLED, error=error)
        return True

    async def transition_run(
        self,
        run_id: str,
        target: RunStatus,
        *,
        at: datetime | None = None,
        result: object | None = None,
        error: str | None = None,
        principal_id: str | None = None,
    ) -> Run:
        """Advance one Run, settling its open NodeRuns when it terminalizes.

        The cascade is ADR-082426-a47f's: a Run that says the work is over
        while a node under it still says `running` is a record nothing can
        read correctly, and every domain that terminalizes a Run does so from
        its own outcome without knowing what nodes exist.

        Every write lands together. The Run's own transition is validated
        first, so an illegal one settles nothing.
        """
        if principal_id is not None:
            await self._run_boundary().require_run(run_id, principal_id=principal_id)
        run = self._require_run(run_id)
        if target is RunStatus.COMPLETED:
            open_children = [
                child
                for child in self._runs.values()
                if child.parent_run_id == run_id and child.status not in TERMINAL_RUN_STATUSES
            ]
            if open_children:
                raise RunIntegrityError(
                    f"Run cannot complete while {len(open_children)} child Run(s) are non-terminal"
                )
        check_completion_is_earned(target, self._node_runs_of(run_id))
        updated = transition_run(run, target, at=at, result=result, error=error)
        settled = (
            [
                settle_open_node_run(node_run, target, at=at)
                for node_run in self._open_node_runs(run_id)
            ]
            if target in TERMINAL_RUN_STATUSES
            else []
        )
        self._runs[run_id] = updated
        for node_run in settled:
            self._node_runs[node_run.node_run_id] = node_run
        return updated.model_copy(deep=True)

    def _node_runs_of(self, run_id: str) -> list[NodeRun]:
        return [nr for nr in self._node_runs.values() if nr.run_id == run_id]

    def _open_node_runs(self, run_id: str) -> list[NodeRun]:
        """Every NodeRun under this Run that has not reached a terminal status.

        Ordered by ordinal so the three backends settle in one order, which is
        what lets a conformance suite compare their results directly.
        """
        return sorted(
            (
                node_run
                for node_run in self._node_runs.values()
                if node_run.run_id == run_id and node_run.status not in TERMINAL_RUN_STATUSES
            ),
            key=lambda node_run: node_run.ordinal,
        )

    async def delete_run(self, run_id: str, *, force: bool = False) -> bool:
        """Forget one terminal Run and everything hanging off it.

        False when the Run does not exist, so a retention sweep that races
        another sweep is a no-op rather than an error. Refuses a non-terminal
        Run: deleting the execution identity of work that is still running
        would leave the work itself running with nothing recording it, which is
        worse than the memory it reclaims. ``force`` is for a caller that has
        already established the Run is abandoned.
        """
        run = self._runs.get(run_id)
        if run is None:
            return False
        if run.status not in TERMINAL_RUN_STATUSES and not force:
            raise RunIntegrityError(
                f"cannot delete Run {run_id!r} in non-terminal status {run.status.value!r}"
            )
        children = [child.run_id for child in self._runs.values() if child.parent_run_id == run_id]
        if children:
            raise RunIntegrityError(
                f"cannot delete Run {run_id!r} while {len(children)} child Run(s) reference it; "
                "delete the descendants first"
            )
        self._forget_run(run_id)
        return True

    async def record_eval_score(self, eval_score: RunEvalScore) -> RunEvalScore:
        if eval_score.eval_id in self._eval_scores:
            raise RunIntegrityError(f"eval score {eval_score.eval_id!r} is already recorded")
        run = self._require_run(eval_score.run_id)
        node_run = self._require_node_run(eval_score.node_run_id)
        attempt = self._require_attempt(eval_score.attempt_id)
        validate_eval_score_spine(run=run, node_run=node_run, attempt=attempt)
        self._eval_scores[eval_score.eval_id] = eval_score.model_copy(deep=True)
        return eval_score.model_copy(deep=True)

    async def list_eval_scores(self, run_id: str) -> list[RunEvalScore]:
        self._require_run(run_id)
        scores = [
            score.model_copy(deep=True)
            for score in self._eval_scores.values()
            if score.run_id == run_id
        ]
        scores.sort(key=lambda score: (score.scored_at, score.eval_id))
        return scores

    async def get_eval_score(self, eval_id: str) -> RunEvalScore | None:
        score = self._eval_scores.get(eval_id)
        return score.model_copy(deep=True) if score is not None else None

    async def create_node_run(
        self,
        run_id: str,
        *,
        node_id: str,
        provenance: dict[str, Any] | None = None,
    ) -> NodeRun:
        run = self._require_run(run_id)
        if run.status in TERMINAL_RUN_STATUSES:
            raise RunIntegrityError("cannot create NodeRun under a terminal Run")
        graph = run.graph.materialize()
        if not any(node.node_id == node_id for node in graph.nodes):
            raise RunIntegrityError(f"node_id {node_id!r} is not present in the Run Graph snapshot")
        ordinal = 1 + sum(node_run.run_id == run_id for node_run in self._node_runs.values())
        node_run = NodeRun(
            run_id=run_id,
            node_id=node_id,
            ordinal=ordinal,
            provenance=dict(provenance or {}),
        )
        self._node_runs[node_run.node_run_id] = node_run
        return node_run.model_copy(deep=True)

    async def record_node_run_provenance(
        self, node_run_id: str, *, patch: dict[str, Any]
    ) -> NodeRun:
        node_run = self._require_node_run(node_run_id)
        self._refuse_under_terminal_run(node_run)
        merged = {**node_run.provenance, **patch}
        updated = node_run.model_copy(update={"provenance": merged})
        self._node_runs[node_run_id] = updated
        return updated.model_copy(deep=True)

    async def get_node_run(
        self, node_run_id: str, *, principal_id: str | None = None
    ) -> NodeRun | None:
        node_run = self._node_runs.get(node_run_id)
        if node_run is None:
            return None
        if principal_id is not None:
            await self._run_boundary().require_node_run(node_run_id, principal_id=principal_id)
        return node_run.model_copy(deep=True)

    async def list_node_runs(self, run_id: str) -> list[NodeRun]:
        self._require_run(run_id)
        node_runs = [
            node_run.model_copy(deep=True)
            for node_run in self._node_runs.values()
            if node_run.run_id == run_id
        ]
        node_runs.sort(key=lambda item: item.ordinal)
        return node_runs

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
        node_run = self._require_node_run(node_run_id)
        self._refuse_under_terminal_run(node_run)
        fence = attempt_fence_for_node_transition(expected_current_attempt_id, accepted_outcome)
        if fence is not None:
            attempts = [a for a in self._attempts.values() if a.node_run_id == node_run_id]
            current = max(attempts, key=lambda a: a.ordinal, default=None)
            if current is not None and current.attempt_id != fence:
                raise RunIntegrityError(
                    f"Attempt {fence!r} was superseded by {current.attempt_id!r}"
                )
        if accepted_outcome is not None:
            if accepted_outcome.node_run_id != node_run_id:
                raise RunIntegrityError("accepted outcome belongs to a different NodeRun")
            attempt = self._require_attempt(accepted_outcome.attempt_result.attempt_id)
            validate_accepted_outcome_against_attempt(accepted_outcome, attempt)
        updated = transition_node_run(
            node_run,
            target,
            at=at,
            result=result,
            error=error,
            accepted_outcome=accepted_outcome,
        )
        self._node_runs[node_run_id] = updated
        return updated.model_copy(deep=True)

    def _refuse_under_terminal_run(self, node_run: NodeRun) -> None:
        """Refuse to move a NodeRun whose Run has already finished.

        `create_node_run` has always refused under a terminal Run; without the
        same rule here a reconciliation that lands late rewrites the history of
        a closed Run, and can undo the very cascade that settled it.
        """
        # A completed row without accepted evidence predates AcceptedNodeOutcome.
        # Let it reach transition_node_run's migration validator even after the
        # parent closed; that validator permits only a matching evidence install
        # and preserves all lifecycle fields.
        if node_run.status is RunStatus.COMPLETED and node_run.accepted_outcome is None:
            return
        run = self._runs.get(node_run.run_id)
        if run is not None and run.status in TERMINAL_RUN_STATUSES:
            raise RunIntegrityError(
                f"cannot transition NodeRun {node_run.node_run_id!r}: "
                f"Run {run.run_id!r} is terminal ({run.status.value})"
            )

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
        node_run = self._require_node_run(node_run_id)
        if node_run.status in TERMINAL_RUN_STATUSES:
            raise RunIntegrityError("cannot create Attempt under a terminal NodeRun")
        existing = [
            attempt for attempt in self._attempts.values() if attempt.node_run_id == node_run_id
        ]
        if any(
            attempt.status in {AttemptStatus.CREATED, AttemptStatus.RUNNING} for attempt in existing
        ):
            raise ActiveAttemptExists(f"NodeRun {node_run_id!r} already has an active Attempt")
        ordinal = max((attempt.ordinal for attempt in existing), default=0) + 1
        attempt = Attempt(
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
                attempt_id=attempt.attempt_id,
                lease_epoch=ordinal,
                holder=lease_holder,
            )
            if lease_ttl is not None:
                lease = renewed_lease(lease, at=lease.issued_at, ttl=lease_ttl)
            attempt = Attempt.model_validate(
                {**attempt.model_dump(mode="python"), "execution_lease": lease}
            )
        self._attempts[attempt.attempt_id] = attempt
        return attempt.model_copy(deep=True)

    async def renew_lease(
        self,
        attempt_id: str,
        *,
        fencing_token: str,
        ttl: timedelta,
        at: datetime | None = None,
    ) -> Attempt:
        """Prove the holder is still alive, and push its expiry out by ``ttl``."""
        attempt = self._require_attempt(attempt_id)
        node_run = self._node_runs.get(attempt.node_run_id)
        run = self._runs.get(node_run.run_id) if node_run is not None else None
        refuse_lease_renewal_under_cancelled_run(
            attempt_id, None if run is None else run.status.value
        )
        renewed = renew_attempt_lease(attempt, fencing_token=fencing_token, ttl=ttl, at=at)
        self._attempts[attempt_id] = renewed
        return renewed.model_copy(deep=True)

    async def reclaim_expired_attempts(
        self,
        *,
        now: datetime | None = None,
        limit: int = DEFAULT_RECLAIM_BATCH,
    ) -> list[Attempt]:
        """Terminalize Attempts whose holder stopped renewing. Returns them."""
        moment = now if now is not None else datetime.now(UTC)
        doomed = sorted(
            (a for a in self._attempts.values() if lease_is_expired(a, moment)),
            key=lambda a: (_lease_expiry(a), a.attempt_id),
        )
        reclaimed: list[Attempt] = []
        for attempt in doomed[:limit]:
            # Re-check under the same dict authority the write uses: a
            # concurrent renew (or other terminalizer) can land between the
            # sort snapshot and this write. Skip, do not rewrite.
            current = self._attempts.get(attempt.attempt_id)
            if current is None or not lease_is_expired(current, moment):
                continue
            settled = reclaim_attempt(current, at=moment)
            self._attempts[attempt.attempt_id] = settled
            reclaimed.append(settled.model_copy(deep=True))
        return reclaimed

    async def reclaim_expired_attempt(
        self,
        attempt_id: str,
        *,
        now: datetime | None = None,
    ) -> Attempt | None:
        """Settle one Attempt by id when its finite lease has lapsed."""
        moment = now if now is not None else datetime.now(UTC)
        attempt = self._require_attempt(attempt_id)
        if not lease_is_expired(attempt, moment):
            return None
        settled = reclaim_attempt(attempt, at=moment)
        self._attempts[attempt_id] = settled
        return settled.model_copy(deep=True)

    async def compensate_unlaunched_attempt(
        self,
        attempt_id: str,
        *,
        fencing_token: str,
        at: datetime | None = None,
        result: object | None = None,
        error: str | None = None,
    ) -> Attempt:
        """Settle the executor's own CREATED prelaunch failure."""
        attempt = self._require_attempt(attempt_id)
        self._validate_fence(attempt, fencing_token)
        settled = compensate_unlaunched_attempt(attempt, at=at, result=result, error=error)
        self._attempts[attempt_id] = settled
        return settled.model_copy(deep=True)

    async def apply_recovered_attempt_disposition(
        self,
        attempt_id: str,
        *,
        at: datetime | None = None,
    ) -> tuple[NodeRun, Run]:
        """Park NodeRun/Run for one already-persisted RECOVERED Attempt."""
        # Memory is a no-await atomic block: dict authority is the write lock.
        attempt = self._require_attempt(attempt_id)
        node_run = self._require_node_run(attempt.node_run_id)
        run = self._require_run(node_run.run_id)
        all_node_runs = sorted(self._node_runs_of(run.run_id), key=lambda item: item.node_run_id)
        attempts_by_node_run: dict[str, list[Attempt]] = {
            nr.node_run_id: [a for a in self._attempts.values() if a.node_run_id == nr.node_run_id]
            for nr in all_node_runs
        }
        plan = plan_recovered_attempt_disposition(
            attempt=attempt,
            run=run,
            node_run=node_run,
            all_node_runs=all_node_runs,
            attempts_by_node_run=attempts_by_node_run,
        )
        settled_node, settled_run = materialize_recovered_disposition_plan(
            plan, run=run, node_run=node_run, attempt=attempt, at=at
        )
        if plan.park_node_run:
            self._node_runs[settled_node.node_run_id] = settled_node
        if plan.park_run:
            self._runs[settled_run.run_id] = settled_run
        return settled_node.model_copy(deep=True), settled_run.model_copy(deep=True)

    async def recover_orphaned_attempt(
        self,
        attempt_id: str,
        *,
        owning_run_id: str,
        at: datetime | None = None,
        error: str | None = None,
    ) -> Attempt:
        """Settle a leaseless active Attempt under explicit owning-record resume."""
        attempt = self._require_attempt(attempt_id)
        node_run = self._require_node_run(attempt.node_run_id)
        if node_run.run_id != owning_run_id:
            raise RunIntegrityError(
                f"Attempt {attempt_id!r} belongs to Run {node_run.run_id!r}, "
                f"not owning_run_id={owning_run_id!r}"
            )
        settled = recover_orphaned_attempt(attempt, at=at, error=error)
        self._attempts[attempt_id] = settled
        return settled.model_copy(deep=True)

    async def get_attempt(
        self, attempt_id: str, *, principal_id: str | None = None
    ) -> Attempt | None:
        attempt = self._attempts.get(attempt_id)
        if attempt is None:
            return None
        if principal_id is not None:
            await self._run_boundary().require_attempt(attempt_id, principal_id=principal_id)
        return attempt.model_copy(deep=True)

    async def list_attempts(self, node_run_id: str) -> list[Attempt]:
        self._require_node_run(node_run_id)
        attempts = [
            attempt.model_copy(deep=True)
            for attempt in self._attempts.values()
            if attempt.node_run_id == node_run_id
        ]
        attempts.sort(key=lambda item: item.ordinal)
        return attempts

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
        attempt = self._require_attempt(attempt_id)
        self._validate_fence(attempt, fencing_token)
        updated = transition_attempt(
            attempt,
            target,
            at=at,
            result=result,
            error=error,
            metrics=metrics,
            cancellation_cause=cancellation_cause,
        )
        if target is AttemptStatus.COMPLETED:
            # The executor's Run fence is check-then-act across two awaits
            # (#1335); this guard runs with nothing between it and the durable
            # write, so a cancellation cannot land a COMPLETED Attempt under a
            # terminal Run here.
            node_run = self._require_node_run(attempt.node_run_id)
            refuse_completion_under_terminal_run(
                self._require_run(node_run.run_id).status, attempt_id
            )
        self._attempts[attempt_id] = updated
        return updated.model_copy(deep=True)

    async def repair_attempt_result(self, attempt_id: str, *, result: object) -> Attempt:
        """Rewrite one terminal Attempt's recorded result, carrying its NodeRun.

        An operator repair, not a runtime path (ADR-083026-14c3). Attempts
        written before #566 hold ``output: {}`` where their node produced a
        typed model, and no other write path can correct that: `transition_*`
        records evidence *as* work finishes, and mirroring lifecycle never
        touches `Attempt.result`.

        When the Attempt's NodeRun accepted it, the accepted outcome embeds a
        second copy of the same evidence, and
        `validate_accepted_outcome_against_attempt` refuses a record where the
        two disagree. So both move here, in one operation, with the outcome
        derived from the repaired Attempt rather than supplied -- the invariant
        is held by the only path that can break it, not by every caller who
        uses it.

        Refuses an Attempt that is not terminal: a repair that could touch a
        running execution would be a second, unreviewed lifecycle path. Nothing
        but the result changes.
        """
        attempt = self._require_attempt(attempt_id)
        require_repairable_attempt(attempt)
        updated = attempt.model_copy(update={"result": result})
        self._attempts[attempt_id] = updated

        node_run = self._node_runs.get(attempt.node_run_id)
        if node_run is not None and outcome_embeds_attempt(node_run, attempt_id):
            assert node_run.accepted_outcome is not None  # narrowed by outcome_embeds_attempt
            self._node_runs[node_run.node_run_id] = node_run.model_copy(
                update={
                    "accepted_outcome": repaired_accepted_outcome(
                        node_run.accepted_outcome, updated
                    )
                }
            )
        return updated.model_copy(deep=True)

    @staticmethod
    def _validate_fence(attempt: Attempt, fencing_token: str | None) -> None:
        lease = attempt.execution_lease
        if lease is not None and fencing_token != lease.fencing_token:
            raise StaleExecutionFence(
                f"Attempt {attempt.attempt_id!r} update rejected by execution fence"
            )

    async def _validate_graph_scope(self, graph: Graph) -> None:
        project = await self._project_store.get(graph.project_id)
        if project is None:
            raise RunIntegrityError(
                f"Graph Project {graph.project_id!r} does not exist in canonical Project scope"
            )
        if project.workspace_id != graph.workspace_id:
            raise RunIntegrityError("Graph Project does not belong to the Graph Workspace")

    def _require_run(self, run_id: str) -> Run:
        run = self._runs.get(run_id)
        if run is None:
            raise RunNotFound(run_id)
        return run

    def _require_node_run(self, node_run_id: str) -> NodeRun:
        node_run = self._node_runs.get(node_run_id)
        if node_run is None:
            raise NodeRunNotFound(node_run_id)
        return node_run

    def _require_attempt(self, attempt_id: str) -> Attempt:
        attempt = self._attempts.get(attempt_id)
        if attempt is None:
            raise AttemptNotFound(attempt_id)
        return attempt


__all__ = [
    "ActiveAttemptExists",
    "AttemptNotFound",
    "ContinuationPurge",
    "GlobalRetentionScope",
    "InMemoryRunStore",
    "NodeRunNotFound",
    "PurgeOutcome",
    "RetentionScope",
    "RunIntegrityError",
    "RunNotFound",
    "RunStore",
    "StaleExecutionFence",
    "WorkspaceRetentionScope",
    "run_in_purge_scope",
    "validate_accepted_outcome_against_attempt",
    "validate_child_scope",
    "validate_eval_score_spine",
]
