"""Stable admission identity for task submission (#1176).

Before a Run exists, a submission is identified by nobody: every HTTP call that
arrived minted a fresh receipt and, with an admitter wired, a fresh canonical
Run. A client retrying after a timeout — the response lost, not the work —
duplicated logical work, and nothing in the admission layer could tell a retry
from a second task. This module is the admission-layer contract that makes one
logical submission reconcilable with itself:

**The key.** A submission carries an idempotency/request key, supplied
explicitly (``Idempotency-Key``, or ``TaskCreate.idempotency_key``) or derived
from the request itself. The derived key is the payload fingerprint, so a
byte-identical resubmission is a replay even when the caller never heard of
keys — and two *different* payloads can never collide on it. A client that
legitimately submits identical payloads as distinct work within the replay
window must therefore send distinct explicit keys; derivation cannot
distinguish intentions that are indistinguishable on the wire.

**The scope.** The textual key is hashed together with the authenticated
principal, the effective Workspace and Project, and the admission action
(``admission_scope_key``). The digest is length-prefixed per part, so no two
distinct tuples can produce one scope: a key cannot collide across principals,
Workspaces, or Projects, and a caller resolving a key computes a scope that
only ever names claims made under the same principal — another caller's Run is
not merely forbidden, it is unaddressable.

**The fingerprint.** Every claim records a fingerprint of the client-meaningful
payload (everything except ``user_id``, which authentication owns, and the key
itself, which would make the derived key circular). A replay under an explicit
key with a different fingerprint raises :class:`IdempotencyKeyMismatch` — the
caller asked to reconcile "submit X" against a claim that admitted Y, and the
honest answer is a visible 409, not somebody else's (or a stale) Run.

**The replay window.** A claim answers replays until ``created_at +
replay_window`` (:data:`DEFAULT_REPLAY_WINDOW`, 24 hours). Inside the window a
repeat resolves to the recorded admission — same task receipt, same ``run_id``,
no second Run. After expiry the key is free: a new submission mints a new Run,
the old Run keeps standing (it is the identity of work that really happened),
and the expired record is deletable by ``purge_expired``. The window is a
documented, deliberate bound: idempotency reconciles retries, which happen in
minutes, not a lifetime deduplication ledger.

**Concurrency.** The claim is an INSERT against a primary key, not a
check-then-set: two identical submissions racing — two tabs, two replicas —
meet at one durable row, and the loser replays the winner's outcome or waits
for it (:class:`Pending`) rather than minting a second Run.

**Claimant fencing.** Every claim carries a random ``claim_token`` minted when
the claim is won, and every claimant-owned write — ``begin``, ``complete``,
``release`` — is guarded on it. A claimant that was stalled past the pending
lease and superseded cannot stamp its outcome onto the thief's row, and cannot
release the thief's claim either: the write simply does not land, and the
superseded submitter compensates (the queue cancels the Run it minted into a
lost claim) instead of silently renaming the winner's admission.

**Failure ordering.** ``claim -> begin -> admit -> complete``, and ``release``
on any admission failure. ``begin`` announces the receipt id *before* the Run
is minted, and that announcement is what makes the ambiguous window decidable:
a claimant that dies between minting the Run and recording it leaves a begun
claim whose lease lapses, and the next submitter resolves it by *discovery* —
the Run's provenance names the announced receipt (``#41`` stamps it at admit),
so ``find_run_by_task_receipt`` finds a minted Run and ``resolve_run`` records
it on the claim (:class:`Replayed`, no duplicate), while a receipt no Run names
was never minted durably and the claim is safely taken over. A failure before
the Run exists releases the claim, so the retry mints fresh. The one window
discovery cannot see is a Run minted and then *archived* cold — hours old,
long past any retry — and a Run orphaned before its receipt was ever enqueued
remains #1114's recovery to execute; what this contract guarantees is that the
*admission* resolves to at most one standing Run.

**Not a process-local cache** (the issue's stop condition). The durable
backends — :class:`PgTaskIdempotencyStore` for a replica-shareable deployment,
:class:`SqliteTaskIdempotencyStore` for the single-conductor homelab — put the
claim in the same database tier the Run spine itself selected, so a restart or
a replica handoff resolves retries identically. Wiring asks the spine's own
question (:func:`maistro.runs.wiring.spine_is_migrated`) before landing claims
on a configured PostgreSQL pool, because a claim tier *more* durable than the
Runs it names is its own duplication hazard: a claim that survives a restart
beside an ephemeral spine replays a receipt whose Run died, and the retry
believes work was admitted that no longer exists. On a spine-ready pool the
claims table is provisioned at wire time (``ensure_schema``) — migration 038
need not have run yet — and a provisioning failure there fails the wiring
rather than degrading: beside a durable spine, process-local claims would be
the one tier that forgets, minting a second Run for the first retried
submission. The in-memory store exists for the no-database deployment,
exactly as the in-memory Run store does; there it is the deployment's
durability tier, not a cache in front of a durable one.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
import time
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol

from maistro.observability.metrics import (
    PostgresFetchRow,
    postgres_table_sample,
    publish_retention_table_health,
    registry,
    retention_health_probe_due,
    sqlite_table_sample,
)
from maistro.runs import (
    AdmissionAssessment,
    AdmissionBinding,
    CanonicalJsonObject,
    LegacyAdmissionRecord,
)
from maistro.tasks import admission_generation
from maistro.tasks.models import TaskCreate
from maistro.types.errors import ConfigError

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncpg

logger = logging.getLogger(__name__)

task_idempotency_purge_failures_total = registry.counter(
    "maistro_task_idempotency_purge_failures_total",
    "Claim-driven task_idempotency purges that raised; each is retried next interval (#325)",
)

#: Domain separation for the scope digest. Versioned: a change to the scope
#: tuple's meaning must not silently reinterpret claims recorded before it.
IDEMPOTENCY_SCOPE_DOMAIN = "maistro-task-admission:v1"

#: The admission action every task submission claims under. Part of the scope
#: so a future second admission action (chat, webhooks with their own keys)
#: cannot alias a task claim even for the same principal, Workspace and key.
TASK_SUBMIT_ACTION = "tasks.submit"

#: Prefix marking a key the admission layer derived rather than one a caller
#: supplied. Visible in logs so an operator can tell a client's key from a
#: fingerprint we derived for it.
DERIVED_KEY_PREFIX = "derived:"

#: How long a claim answers replays. Documented in the module docstring: long
#: enough that any realistic retry lands inside it, short enough that an
#: abandoned key is reusable within a day.
DEFAULT_REPLAY_WINDOW = timedelta(hours=24)

#: How long a *pending* (not yet admitted) claim blocks a second submitter
#: before that submitter may take the claim over. Bounds the wait a loser
#: spends on a winner that died mid-admission; admission itself is a few store
#: round trips, so anything this side of half a minute is a corpse.
PENDING_LEASE = timedelta(seconds=30)

#: Least monotonic time between two claim-driven purges on one store (#325).
#: Expired claims are dead weight, not wrong answers (``_assess`` already
#: ignores them), so a purge every few minutes bounds the table without adding
#: a DELETE to every admission.
IDEMPOTENCY_PURGE_INTERVAL_SECONDS = 300.0

#: Most expired claims one claim-driven purge deletes, so the admission that
#: happens to carry it pays for a bounded batch, never a whole backlog.
IDEMPOTENCY_PURGE_LIMIT = 500

#: How often a submitter waiting on a pending claim re-asks. One cheap
#: primary-key read per tick; a winner completes in milliseconds, so the usual
#: loser wait is one tick.
PENDING_POLL = 0.05

#: Longest an explicit key may be. The key is hashed before storage, so this
#: bounds admission work and log noise, not a database column.
MAX_IDEMPOTENCY_KEY_LENGTH = 200

#: Upper bound on how many poll ticks the queue spends waiting on a pending
#: claim before reporting the wait as failed. Sized past ``PENDING_LEASE`` so
#: the takeover path is reachable well before the caller gives up.
MAX_PENDING_POLLS = int(PENDING_LEASE.total_seconds() / PENDING_POLL) + 8

#: Provenance key carrying the caller's explicit key on the admitted Run.
IDEMPOTENCY_KEY_PROVENANCE = "idempotency_key"

# Every SQL statement below is a plain literal with zero interpolation —
# inlined at its call site, values bound as parameters — so the statements read
# as what they are rather than as injection surface. The SQLite and PostgreSQL
# dialects differ only in parameter spelling. Each takeover statement carries
# the write-side twin of the read-side decision in ``_assess``: the two must
# stay in agreement, because an assessed-takeover the guard refuses is merely a
# wasted round trip (the flow re-reads and re-classifies), but a guard that
# would take over a claim ``_assess`` calls a replay would mint a second Run
# for an admitted submission. The behavioral tests exercise both sides on
# every backend.


class InvalidIdempotencyKey(ValueError):
    """A key the admission layer refuses to carry: conflicting sources, or one
    over the length bound. Visible at the API as 422, never a silent rename."""


class IdempotencyKeyMismatch(ValueError):
    """A replay under an explicit key whose payload differs from the claim's.

    The issue's fourth acceptance box: the caller must not be handed an
    unrelated prior Run because a key got reused. Surfaces as HTTP 409.
    """


class IdempotencyPendingTimeout(RuntimeError):
    """A concurrent twin held the pending claim past every bounded wait.

    Not the takeover path — that fires at ``PENDING_LEASE`` — but a twin that
    kept re-claiming through it, or a superseded submitter whose winner never
    recorded an outcome. Raising is the honest answer; the caller's retry
    reconciles against whatever the twin actually admitted.
    """


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = timedelta(microseconds=1)


def _to_us(moment: datetime) -> int:
    """An aware datetime as microseconds since the epoch, exactly.

    Integer microseconds, not float seconds: claim comparison is the purge
    query's WHERE clause and the takeover guard, and a value that rounds is a
    window that drifts. Naive datetimes are refused rather than assumed UTC —
    assuming is how a server-local midnight becomes a different day.
    """
    if moment.tzinfo is None:
        raise ValueError("idempotency timestamps must be timezone-aware")
    return (moment - _EPOCH) // _MICROSECOND


def from_epoch_us(micros: int) -> datetime:
    """The inverse of :func:`_to_us`, public because replays need it: a stored
    claim's ``created_at`` is what a reconstructed receipt reports."""
    return _EPOCH + timedelta(microseconds=micros)


def request_fingerprint(request: TaskCreate) -> str:
    """The SHA-256 of the client-meaningful payload, canonicalized.

    ``user_id`` is excluded because authentication owns it — the scope already
    carries the principal, and the API overwrites whatever a client sent.
    ``idempotency_key`` is excluded because a derived key must not depend on
    the key slot, or supplying an explicit key would change the fingerprint
    that explicit keys are checked against.
    """
    payload: dict[str, Any] = request.model_dump(mode="json")
    payload.pop("user_id", None)
    payload.pop("idempotency_key", None)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def admission_scope_key(
    *,
    principal: str,
    workspace_id: str,
    action: str,
    key: str,
) -> str:
    """The storage key one submission claims under, and the collision answer.

    Every scope component is length-prefixed before the join, so the tuple ->
    digest mapping is injective: no choice of principal, Workspace, action or
    key can produce another tuple's digest, which is what makes cross-tenant
    collision structural rather than merely unlikely. The principal inside the
    digest is also what keeps another caller from *resolving* a claim it did
    not make — it computes a different scope and finds nothing, and the Run
    behind someone else's claim is reachable only through its owner-scoped read
    paths. This v1 tuple is a durable replay contract: a Run's Project is
    provenance, not a new admission-scope component.
    """
    parts = (
        IDEMPOTENCY_SCOPE_DOMAIN,
        principal,
        workspace_id,
        action,
        key,
    )
    framed = "\x1f".join(f"{len(part)}:{part}" for part in parts)
    return hashlib.sha256(framed.encode("utf-8")).hexdigest()


def normalize_idempotency_key(*candidates: str | None) -> str | None:
    """Resolve the supplied key from possibly-several spellings, or refuse.

    Sources that agree (including several ``None``) collapse to the key; two
    *different* non-empty sources is a request carrying two answers to one
    identity question, and is refused rather than resolved by precedence —
    which source wins would otherwise be an implementation detail a retry
    through a different client could flip. Whitespace-only means absent, not
    "a key made of spaces".
    """
    resolved: str | None = None
    for candidate in candidates:
        if candidate is None:
            continue
        stripped = candidate.strip()
        if not stripped:
            continue
        if resolved is not None and resolved != stripped:
            raise InvalidIdempotencyKey(
                "conflicting idempotency keys: the header and the request body "
                "carry different values"
            )
        if len(stripped) > MAX_IDEMPOTENCY_KEY_LENGTH:
            raise InvalidIdempotencyKey(
                f"idempotency key exceeds {MAX_IDEMPOTENCY_KEY_LENGTH} characters"
            )
        resolved = stripped
    return resolved


@dataclass(frozen=True)
class AdmissionRecord:
    """One durable claim: who admitted what, under which outcome, until when.

    ``request`` is the canonical TaskCreate JSON as admitted (owner and, when
    the caller supplied one, the explicit key filled in), which is what lets a
    replay reconstruct the original receipt after a restart has emptied the
    queue's in-memory tasks. ``claim_token`` fences the claimant-owned writes;
    ``task_id`` is announced by ``begin`` *before* the Run is minted, and
    ``completed_at_us`` is stamped once by an outcome writer — ``complete``,
    ``resolve_run``, or the joint-commit bind — its presence, not ``task_id``'s,
    is what makes an outcome final and replayable.
    """

    claim_token: str
    fingerprint: str
    request: str
    task_id: str | None
    run_id: str | None
    completed_at_us: int
    created_at_us: int
    expires_at_us: int
    lease_expires_at_us: int

    @property
    def begun(self) -> bool:
        """Whether the receipt id was announced (``begin`` landed).

        A begun claim names the receipt its owner is minting — the handle the
        ambiguous-window discovery resolves a Run by — but the outcome is not
        final until ``complete`` lands.
        """
        return self.task_id is not None

    @property
    def admitted(self) -> bool:
        """Whether the admission this claim reserves has produced its outcome.

        ``completed_at_us`` is written only by the outcome writers —
        ``complete``, ``resolve_run``, and the joint-commit bind — so its
        presence is the claim's own record that the outcome is final and
        replayable — a receipt (``task_id``) and, when the spine is wired, the
        Run behind it.
        """
        return self.completed_at_us != 0


@dataclass(frozen=True)
class Claimed:
    """This caller owns the admission: proceed, then ``complete`` or ``release``.

    ``token`` is the claimant fence every subsequent write must present; a
    claimant superseded past the pending lease holds a token the row no longer
    answers to.
    """

    token: str


@dataclass(frozen=True)
class Replayed:
    """A prior identical admission exists inside the window; return its outcome."""

    record: AdmissionRecord


@dataclass(frozen=True)
class Pending:
    """Another caller's claim is mid-admission; wait, then ask again."""

    record: AdmissionRecord


@dataclass(frozen=True)
class Ambiguous:
    """A begun claim whose lease lapsed: its owner may have died anywhere.

    This is the one outcome the store cannot classify alone. The receipt was
    announced (``begin``) but the outcome never landed, so the owner died
    either before minting the Run — safe to take the claim over — or after,
    in which case minting again would duplicate logical work. The caller
    resolves the ambiguity by discovery (does any Run name the announced
    receipt?) and then either ``resolve_run`` or ``take_over_resolved``.
    """

    record: AdmissionRecord


_AssessmentKind = Literal["mismatch", "replayed", "pending", "ambiguous", "takeover"]


def _assess(record: AdmissionRecord, *, fingerprint: str, now_us: int) -> _AssessmentKind:
    """Classify an existing claim for one arriving submission.

    Takes a record, never None: the caller reads the row first and answers the
    absent case by inserting. The read-side half of the claim protocol; the
    takeover statements are its write-side twins, and every branch here has a
    mirrored one there. Order matters: the fingerprint contract is checked
    *before* expiry, because a mismatch inside the window must stay a visible
    409 even when the window is one microsecond from closing.
    """
    expired = record.expires_at_us <= now_us
    if record.fingerprint != fingerprint:
        # A reused key with a different payload: the issue's visible failure —
        # unless the window is over, in which case the key is simply free.
        return "takeover" if expired else "mismatch"
    if expired:
        return "takeover"
    if record.admitted:
        return "replayed"
    if record.lease_expires_at_us <= now_us:
        # A pending claim with no announced receipt whose lease lapsed means a
        # dead owner that never got as far as minting: take it over. A *begun*
        # claim is ambiguous — the owner may have died after minting — and the
        # caller must resolve that by discovery, not by takeover.
        return "ambiguous" if record.begun else "takeover"
    return "pending"


def _generation_read_verdict(
    record: AdmissionRecord, *, fingerprint: str, now_us: int
) -> _AssessmentKind | None:
    """The #1852 replay-generation classifier's verdict for one live claim row.

    Stage-1 consumption wiring of the M1-B1 coordination contract
    (``docs/coordination/41-draft.md``): the identity vocabulary published from
    :mod:`maistro.runs` (#1851) and the read-side classifier in
    :mod:`maistro.tasks.admission_generation` (#1852) become the claim loop's
    first reader of an existing row, without changing one live decision. The
    row is decoded into the exact :class:`LegacyAdmissionRecord` shape — every
    shipped claim is a pre-generation row, so the classifier sees the legacy
    record it governs — and its verdict is returned only where it provably
    coincides with :func:`_assess`:

    - ``REPLACE_EXPIRED`` (inclusive expiry, whatever the payload) is the live
      ``"takeover"``: the write-side guard owns the takeover, the classifier
      only agrees the row is over;
    - ``MISMATCH`` (unexpired, different payload) is the live 409 class;
    - ``REPLAYED`` (unexpired, matching payload, ``task_id``/``run_id`` pair)
      is the live ``"replayed"``: every writer that completes that pair —
      ``complete``, ``resolve_run``, and the joint-commit bind
      (``pg_admission``'s ``_BIND_SQL``) — stamps ``completed_at`` in the same
      write, so a decoded bound row is exactly the row ``_assess`` calls
      admitted.

    Everything else — ``None`` here — defers to :func:`_assess`. The legacy
    lease-state domain (pending, lapsed unbound, begun ambiguous) stays the
    live flow's until the #1845 fence repair makes unbound rows
    generation-fenced; the classifier deliberately answers
    ``LEGACY_UNRESOLVED`` there, which today must not change any verdict. A
    row the exact DTO constructors refuse (a shape #1851 does not describe,
    e.g. a request string that is not one JSON object) also defers: the claim
    flow gains no new failure mode from a row it already serves. Only the
    classifier's documented ``ValueError`` is caught; anything else is a bug
    and surfaces.

    This is a read-side thread only. No takeover, release, binding or expiry
    write consults this function, no generation or owner token is minted or
    compared here, and the canonical Run remains the authoritative
    post-admission state.
    """
    try:
        binding: AdmissionBinding | None = None
        if record.task_id is not None and record.run_id is not None:
            binding = AdmissionBinding(run_id=record.run_id, receipt_id=record.task_id)
        legacy = LegacyAdmissionRecord(
            fingerprint=record.fingerprint,
            request_snapshot=CanonicalJsonObject(record.request),
            created_at_us=record.created_at_us,
            expires_at_us=record.expires_at_us,
            lease_expires_at_us=record.lease_expires_at_us,
            binding=binding,
        )
        assessment = admission_generation._assess(legacy, fingerprint=fingerprint, now_us=now_us)
    except ValueError:
        # Not a row the #1851 vocabulary describes, or input the classifier's
        # contract refuses: the live assessment is the only authority here.
        return None
    if assessment is AdmissionAssessment.REPLACE_EXPIRED:
        return "takeover"
    if assessment is AdmissionAssessment.MISMATCH:
        return "mismatch"
    if assessment is AdmissionAssessment.REPLAYED:
        return "replayed"
    return None


def _takeover_guard_holds(record: AdmissionRecord, now_us: int) -> bool:
    """The in-memory twin of the takeover statements' WHERE clause — one
    predicate, spelled twice because one runs in SQL and one in Python. The
    behavioral tests exercise both; a divergence shows up as a backend that
    replays where the other takes over. The guard permits a lapsed claim whose
    outcome never landed, *begun or not*; safety for the begun case comes from
    the caller having resolved the ambiguity by discovery first — the guard
    cannot run discovery, so it refuses nothing the caller has decided.
    """
    return record.expires_at_us <= now_us or (
        record.completed_at_us == 0 and record.lease_expires_at_us <= now_us
    )


class TaskIdempotencyStore(Protocol):
    """Where admission claims live. Protocol, like ``RunStore``: the queue
    wires whichever tier the deployment selected and cannot see the difference."""

    async def claim(
        self,
        scope_key: str,
        *,
        fingerprint: str,
        request: str,
        now: datetime,
        replay_window: timedelta = DEFAULT_REPLAY_WINDOW,
    ) -> Claimed | Replayed | Pending | Ambiguous:
        """Reserve the admission named by ``scope_key``.

        Raises :class:`IdempotencyKeyMismatch` when an unexpired claim under
        this scope names a different payload.
        """
        ...

    async def begin(self, scope_key: str, *, token: str, task_id: str, now: datetime) -> bool:
        """Announce the receipt id this claimant is about to admit.

        Written *before* the Run is minted so a claimant that dies mid-admission
        leaves behind the handle discovery resolves a minted Run by. False when
        the fence refuses: the claim was superseded or already begun.
        """
        ...

    async def complete(
        self, scope_key: str, *, token: str, task_id: str, run_id: str | None
    ) -> bool:
        """Record the admitted outcome on this caller's own claim.

        False when the fence refuses — a superseded claimant's outcome must
        never stamp another claimant's row — or when an outcome already landed.
        """
        ...

    async def resolve_run(self, scope_key: str, *, task_id: str, run_id: str) -> bool:
        """Record a Run found by ambiguous-window discovery onto its claim.

        Not claimant-fenced deliberately: discovery proved the Run names this
        claim's announced receipt, so recording it is writing down a fact, not
        a claimant acting. False when the claim moved on meanwhile.
        """
        ...

    async def release(self, scope_key: str, *, token: str) -> bool:
        """Give a failed admission's claim back: the submission stays retryable.

        Allowed until the outcome lands — a begun admission that failed before
        the Run exists releases too — and refused for a superseded claimant.
        """
        ...

    async def take_over_resolved(
        self,
        scope_key: str,
        *,
        task_id: str,
        fingerprint: str,
        request: str,
        now: datetime,
        replay_window: timedelta = DEFAULT_REPLAY_WINDOW,
    ) -> Claimed | None:
        """Take over an ambiguous claim whose discovery resolved to no Run.

        The caller has proven — discovery found no Run naming the announced
        receipt, or there is no spine to discover under — that the receipt was
        never minted durably, so minting fresh duplicates nothing. Fenced on
        the announced ``task_id``: a row that moved on is not ours to take, and
        None is the answer.
        """
        ...

    async def get(self, scope_key: str) -> AdmissionRecord | None: ...

    async def purge_expired(self, *, now: datetime, limit: int = 500) -> int:
        """Delete up to ``limit`` expired claims; the window's garbage collector."""
        ...


class _ClaimFlow:
    """The claim protocol every backend shares, over storage primitives.

    Subclasses provide insert/read/take-over/resolve/begin/complete/release/
    purge for their dialect; this class owns the check-conflict-classify-take-
    over loop so the three backends cannot drift on what a racing retry does.
    The loop is bounded because a guard the ``_assess`` twin disagrees with
    would otherwise spin forever: every refusal to take over is followed by a
    fresh read, and a bounded number of those is enough for any correct guard.
    """

    #: Read-modify-write rounds before giving up and reporting Pending.
    _RACE_ROUNDS = 4

    def __init__(self) -> None:
        self._purge_lock = asyncio.Lock()
        # The first purge comes one interval after construction, not on the
        # first claim: a fresh process's first admission stays one INSERT.
        self._last_purge = time.monotonic()
        self._purge_backlog = False

    async def claim(
        self,
        scope_key: str,
        *,
        fingerprint: str,
        request: str,
        now: datetime,
        replay_window: timedelta = DEFAULT_REPLAY_WINDOW,
    ) -> Claimed | Replayed | Pending | Ambiguous:
        # Before the claim, not after: a request cancelled mid-purge must not
        # leave behind a pending claim it already won and nobody will release.
        await self._maybe_purge(now)
        return await self._claim(
            scope_key,
            fingerprint=fingerprint,
            request=request,
            now=now,
            replay_window=replay_window,
        )

    def _purge_due(self) -> bool:
        return (
            self._purge_backlog
            or time.monotonic() - self._last_purge >= IDEMPOTENCY_PURGE_INTERVAL_SECONDS
        )

    async def _maybe_purge(self, now: datetime) -> None:
        """Drive ``purge_expired`` from admission, the one path every claim takes.

        At most one purge per store per interval, unless the last one filled its
        batch, and never queued behind one in flight. A failure is logged and
        counted (``maistro_task_idempotency_purge_failures_total``), not
        raised: housekeeping must not turn into a refused submission.
        """
        if not self._purge_due() or self._purge_lock.locked():
            return
        async with self._purge_lock:
            # Stamped before the attempt, so a failing database is retried once
            # per interval rather than once per admission.
            self._last_purge = time.monotonic()
            self._purge_backlog = False
            try:
                purged = await self.purge_expired(now=now, limit=IDEMPOTENCY_PURGE_LIMIT)
            except Exception:
                task_idempotency_purge_failures_total.inc()
                logger.warning(
                    "task_idempotency purge failed; retrying next interval", exc_info=True
                )
                return
            # A full batch means a backlog: the next claim purges again rather
            # than waiting out the interval. Each claim adds at most one row, so
            # while a backlog stands deletion outpaces insertion.
            self._purge_backlog = purged >= IDEMPOTENCY_PURGE_LIMIT

    async def _claim(
        self,
        scope_key: str,
        *,
        fingerprint: str,
        request: str,
        now: datetime,
        replay_window: timedelta,
    ) -> Claimed | Replayed | Pending | Ambiguous:
        now_us = _to_us(now)
        fresh = AdmissionRecord(
            claim_token=uuid.uuid4().hex,
            fingerprint=fingerprint,
            request=request,
            task_id=None,
            run_id=None,
            completed_at_us=0,
            created_at_us=now_us,
            expires_at_us=_to_us(now + replay_window),
            lease_expires_at_us=_to_us(now + PENDING_LEASE),
        )
        if await self._insert(scope_key, fresh):
            return Claimed(fresh.claim_token)
        for _ in range(self._RACE_ROUNDS):
            record = await self._read(scope_key)
            if record is None:
                # Released (or taken over) between our refused insert and this
                # read. The slot is free again; try to win it.
                if await self._insert(scope_key, fresh):
                    return Claimed(fresh.claim_token)
                continue
            classified = self._classify_claim(record, fingerprint=fingerprint, now_us=now_us)
            if classified is not None:
                return classified
            if await self._take_over(scope_key, fresh, now_us, expected=record):
                return Claimed(fresh.claim_token)
        # The guard kept refusing, which for a correct backend means the row
        # moved under us every round. Report what is there now; a pending
        # answer keeps the caller's own retry loop (and its takeover) armed.
        record = await self._read(scope_key)
        return Pending(record) if record is not None else Pending(fresh)

    def _classify_claim(
        self, record: AdmissionRecord, *, fingerprint: str, now_us: int
    ) -> Replayed | Pending | Ambiguous | None:
        """Read-side assessment of an existing claim row.

        The one assessment this does not answer is ``takeover`` — that verdict
        belongs to the write-side guard, so it returns ``None`` and the caller
        proceeds to ``_take_over``. The #1852 generation classifier reads the
        row first (_generation_read_verdict); where it governs the row its
        verdict is the live one, and everything it defers is answered exactly
        as before.
        """
        kind = _generation_read_verdict(record, fingerprint=fingerprint, now_us=now_us)
        if kind is None:
            kind = _assess(record, fingerprint=fingerprint, now_us=now_us)
        if kind == "mismatch":
            raise IdempotencyKeyMismatch(
                "this idempotency key already admitted a different request payload; "
                "a replay must repeat the original payload or use a new key"
            )
        if kind == "replayed":
            return Replayed(record)
        if kind == "pending":
            return Pending(record)
        if kind == "ambiguous":
            # The caller resolves this by discovery; handing back the claim
            # is the store saying "beyond my sight", not an answer.
            return Ambiguous(record)
        return None

    async def _insert(self, scope_key: str, record: AdmissionRecord) -> bool:
        raise NotImplementedError

    async def _read(self, scope_key: str) -> AdmissionRecord | None:
        raise NotImplementedError

    async def _take_over(
        self,
        scope_key: str,
        record: AdmissionRecord,
        now_us: int,
        *,
        expected: AdmissionRecord,
    ) -> bool:
        raise NotImplementedError

    async def begin(self, scope_key: str, *, token: str, task_id: str, now: datetime) -> bool:
        raise NotImplementedError

    async def complete(
        self, scope_key: str, *, token: str, task_id: str, run_id: str | None
    ) -> bool:
        raise NotImplementedError

    async def resolve_run(self, scope_key: str, *, task_id: str, run_id: str) -> bool:
        raise NotImplementedError

    async def release(self, scope_key: str, *, token: str) -> bool:
        raise NotImplementedError

    async def take_over_resolved(
        self,
        scope_key: str,
        *,
        task_id: str,
        fingerprint: str,
        request: str,
        now: datetime,
        replay_window: timedelta = DEFAULT_REPLAY_WINDOW,
    ) -> Claimed | None:
        raise NotImplementedError

    async def get(self, scope_key: str) -> AdmissionRecord | None:
        raise NotImplementedError

    async def purge_expired(self, *, now: datetime, limit: int = 500) -> int:
        raise NotImplementedError


class InMemoryTaskIdempotencyStore(_ClaimFlow):
    """Claims in one process's memory — the no-database deployment's tier.

    The lowest tier, and honest about it: when the Run spine beside it is also
    in memory, a restart loses claims and Runs together, which is the
    deployment's existing durability, unchanged. Bounded like every in-memory
    store here: past :data:`_MAX_ENTRIES` expired claims go first, then the
    oldest — evicting an expired claim is merely early window expiry, and
    evicting the oldest is the same bound the in-memory Run store applies.
    """

    _MAX_ENTRIES = 10_000

    def __init__(self) -> None:
        super().__init__()
        self._rows: dict[str, AdmissionRecord] = {}
        # One event loop, check-then-act under one lock: the claim protocol's
        # cross-process half comes from the primary key on the durable tiers;
        # this tier's callers are coroutines, which the lock serializes.
        self._lock = asyncio.Lock()

    async def _insert(self, scope_key: str, record: AdmissionRecord) -> bool:
        async with self._lock:
            if scope_key in self._rows:
                return False
            self._rows[scope_key] = record
            self._enforce_bound()
            return True

    def _enforce_bound(self) -> None:
        if len(self._rows) <= self._MAX_ENTRIES:
            return
        now_us = _to_us(datetime.now(UTC))
        expired = sorted(
            (key for key, row in self._rows.items() if row.expires_at_us <= now_us),
            key=lambda key: self._rows[key].created_at_us,
        )
        for key in expired:
            del self._rows[key]
            if len(self._rows) <= self._MAX_ENTRIES:
                return
        oldest = sorted(self._rows, key=lambda key: self._rows[key].created_at_us)
        for key in oldest:
            del self._rows[key]
            if len(self._rows) <= self._MAX_ENTRIES:
                return

    async def _read(self, scope_key: str) -> AdmissionRecord | None:
        async with self._lock:
            return self._rows.get(scope_key)

    async def _take_over(
        self,
        scope_key: str,
        record: AdmissionRecord,
        now_us: int,
        *,
        expected: AdmissionRecord,
    ) -> bool:
        async with self._lock:
            existing = self._rows.get(scope_key)
            if (
                existing is None
                or existing.claim_token != expected.claim_token
                or existing.fingerprint != expected.fingerprint
                or not _takeover_guard_holds(existing, now_us)
            ):
                return False
            if existing.expires_at_us <= now_us:
                # A genuinely expired replay window opens a new generation:
                # the arriving claim's stamps are the new one's.
                self._rows[scope_key] = record
            else:
                # Inside the fixed window a takeover rotates the owner fence
                # only (#1845): the generation's created_at, expiry,
                # fingerprint and request stay the original claim's; the
                # outcome columns reset and the new owner gets its own lease.
                self._rows[scope_key] = replace(
                    existing,
                    claim_token=record.claim_token,
                    task_id=None,
                    run_id=None,
                    completed_at_us=0,
                    lease_expires_at_us=record.lease_expires_at_us,
                )
            return True

    async def begin(self, scope_key: str, *, token: str, task_id: str, now: datetime) -> bool:
        async with self._lock:
            record = self._rows.get(scope_key)
            if record is None or record.claim_token != token or record.begun or record.admitted:
                return False
            self._rows[scope_key] = replace(
                record,
                task_id=task_id,
                # The mint gets its own lease window: the announcement marks the
                # start of the dangerous stretch, so the fence is measured from
                # it, not from the claim.
                lease_expires_at_us=_to_us(now + PENDING_LEASE),
            )
            return True

    async def complete(
        self, scope_key: str, *, token: str, task_id: str, run_id: str | None
    ) -> bool:
        async with self._lock:
            record = self._rows.get(scope_key)
            if record is None or record.claim_token != token or record.admitted:
                return False
            self._rows[scope_key] = replace(
                record,
                task_id=task_id,
                run_id=run_id,
                completed_at_us=_to_us(datetime.now(UTC)),
            )
            return True

    async def resolve_run(self, scope_key: str, *, task_id: str, run_id: str) -> bool:
        async with self._lock:
            record = self._rows.get(scope_key)
            if record is None or record.admitted or record.task_id != task_id:
                return False
            self._rows[scope_key] = replace(
                record, run_id=run_id, completed_at_us=_to_us(datetime.now(UTC))
            )
            return True

    async def release(self, scope_key: str, *, token: str) -> bool:
        async with self._lock:
            record = self._rows.get(scope_key)
            if record is None or record.claim_token != token or record.admitted:
                return False
            del self._rows[scope_key]
            return True

    async def take_over_resolved(
        self,
        scope_key: str,
        *,
        task_id: str,
        fingerprint: str,
        request: str,
        now: datetime,
        replay_window: timedelta = DEFAULT_REPLAY_WINDOW,
    ) -> Claimed | None:
        now_us = _to_us(now)
        async with self._lock:
            existing = self._rows.get(scope_key)
            if (
                existing is None
                or existing.task_id != task_id
                or existing.admitted
                or existing.lease_expires_at_us > now_us
            ):
                return None
            expired = existing.expires_at_us <= now_us
            fresh = AdmissionRecord(
                claim_token=uuid.uuid4().hex,
                # A lease takeover inside the unexpired window rotates the
                # owner only (#1845): the announced generation's window and
                # stored request survive; past the window this is a new
                # generation and the arriving stamps apply.
                fingerprint=fingerprint if expired else existing.fingerprint,
                request=request if expired else existing.request,
                task_id=None,
                run_id=None,
                completed_at_us=0,
                created_at_us=now_us if expired else existing.created_at_us,
                expires_at_us=_to_us(now + replay_window) if expired else existing.expires_at_us,
                lease_expires_at_us=_to_us(now + PENDING_LEASE),
            )
            self._rows[scope_key] = fresh
            return Claimed(fresh.claim_token)

    async def get(self, scope_key: str) -> AdmissionRecord | None:
        async with self._lock:
            return self._rows.get(scope_key)

    async def purge_expired(self, *, now: datetime, limit: int = 500) -> int:
        now_us = _to_us(now)
        async with self._lock:
            doomed = sorted(
                (key for key, row in self._rows.items() if row.expires_at_us <= now_us),
                key=lambda key: self._rows[key].created_at_us,
            )[:limit]
            for key in doomed:
                del self._rows[key]
            return len(doomed)


class SqliteTaskIdempotencyStore(_ClaimFlow):
    """Claims beside the SQLite Run spine: they survive a restart of one
    conductor, which is the durability the homelab tier signs up for.

    One aiosqlite connection, so — exactly as ``SqliteRunStore`` documents —
    every check-then-act pair is serialized on a lock rather than trusting
    interleaving. Cross-*process* safety needs no lock: the primary key on
    ``scope_key`` refuses the second claimant's INSERT at the file, and the
    loser falls into the shared read-and-classify path.
    """

    def __init__(self, conn: Any) -> None:
        # `Any` rather than aiosqlite.Connection: the import is TYPE_CHECKING
        # in every store that takes a connection, and the container hands this
        # one over untyped the same way it hands `db_pool` to the spine.
        super().__init__()
        self._conn = conn
        self._write_lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        await self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS task_idempotency (
                scope_key TEXT PRIMARY KEY,
                claim_token TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                request TEXT NOT NULL,
                task_id TEXT,
                run_id TEXT,
                completed_at INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                lease_expires_at INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS ix_task_idempotency_expires
                ON task_idempotency(expires_at);
            """
        )
        await self._conn.commit()

    async def _insert(self, scope_key: str, record: AdmissionRecord) -> bool:
        async with self._write_lock:
            try:
                await self._conn.execute(
                    """
                    INSERT INTO task_idempotency
                        (scope_key, claim_token, fingerprint, request, task_id, run_id,
                         completed_at, created_at, expires_at, lease_expires_at)
                    VALUES (?, ?, ?, ?, NULL, NULL, 0, ?, ?, ?)
                    """,
                    (
                        scope_key,
                        record.claim_token,
                        record.fingerprint,
                        record.request,
                        record.created_at_us,
                        record.expires_at_us,
                        record.lease_expires_at_us,
                    ),
                )
            except sqlite3.IntegrityError:
                # Rolled back before returning: the refused INSERT opened a
                # transaction, and leaving it for the next caller would commit
                # an unrelated write inside it (the trap `SqliteRunStore`
                # documents on the same kind of conflict).
                await self._conn.rollback()
                return False
            await self._conn.commit()
            return True

    async def _read(self, scope_key: str) -> AdmissionRecord | None:
        async with self._conn.execute(
            """
            SELECT scope_key, claim_token, fingerprint, request, task_id, run_id,
                   completed_at, created_at, expires_at, lease_expires_at
            FROM task_idempotency WHERE scope_key = ?
            """,
            (scope_key,),
        ) as cursor:
            row = await cursor.fetchone()
        return _row_of(row) if row is not None else None

    async def _take_over(
        self,
        scope_key: str,
        record: AdmissionRecord,
        now_us: int,
        *,
        expected: AdmissionRecord,
    ) -> bool:
        # Guard = expired window, or a claim whose lease lapsed with no outcome
        # recorded. A begun row passes this guard too; safety for that case is
        # the caller's discovery resolution, which this statement cannot run.
        # The token and fingerprint fence the row this caller classified, so a
        # successor that already opened a new generation is not overwritten.
        # Inside the unexpired window the SET rotates the owner fence only
        # (#1845): the row's own created_at, expiry, fingerprint and request
        # survive (the CASEs fall to the row's columns); past the window the
        # arriving claim's stamps open the new generation.
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                UPDATE task_idempotency
                SET claim_token = ?,
                    fingerprint = CASE WHEN expires_at <= ? THEN ? ELSE fingerprint END,
                    request = CASE WHEN expires_at <= ? THEN ? ELSE request END,
                    task_id = NULL, run_id = NULL, completed_at = 0,
                    created_at = CASE WHEN expires_at <= ? THEN ? ELSE created_at END,
                    expires_at = CASE WHEN expires_at <= ? THEN ? ELSE expires_at END,
                    lease_expires_at = ?
                WHERE scope_key = ?
                  AND claim_token = ?
                  AND fingerprint = ?
                  AND (expires_at <= ? OR (completed_at = 0 AND lease_expires_at <= ?))
                """,
                (
                    record.claim_token,
                    now_us,
                    record.fingerprint,
                    now_us,
                    record.request,
                    now_us,
                    record.created_at_us,
                    now_us,
                    record.expires_at_us,
                    record.lease_expires_at_us,
                    scope_key,
                    expected.claim_token,
                    expected.fingerprint,
                    now_us,
                    now_us,
                ),
            )
            changed = bool(cursor.rowcount == 1)
            await self._conn.commit()
            return changed

    async def begin(self, scope_key: str, *, token: str, task_id: str, now: datetime) -> bool:
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                UPDATE task_idempotency
                SET task_id = ?, lease_expires_at = ?
                WHERE scope_key = ? AND claim_token = ?
                  AND task_id IS NULL AND completed_at = 0
                """,
                (task_id, _to_us(now + PENDING_LEASE), scope_key, token),
            )
            changed = bool(cursor.rowcount == 1)
            await self._conn.commit()
            return changed

    async def complete(
        self, scope_key: str, *, token: str, task_id: str, run_id: str | None
    ) -> bool:
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                UPDATE task_idempotency SET task_id = ?, run_id = ?, completed_at = ?
                WHERE scope_key = ? AND claim_token = ? AND completed_at = 0
                """,
                (task_id, run_id, _to_us(datetime.now(UTC)), scope_key, token),
            )
            changed = bool(cursor.rowcount == 1)
            await self._conn.commit()
            return changed

    async def resolve_run(self, scope_key: str, *, task_id: str, run_id: str) -> bool:
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                UPDATE task_idempotency SET run_id = ?, completed_at = ?
                WHERE scope_key = ? AND task_id = ? AND completed_at = 0
                """,
                (run_id, _to_us(datetime.now(UTC)), scope_key, task_id),
            )
            changed = bool(cursor.rowcount == 1)
            await self._conn.commit()
            return changed

    async def release(self, scope_key: str, *, token: str) -> bool:
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                DELETE FROM task_idempotency
                WHERE scope_key = ? AND claim_token = ? AND completed_at = 0
                """,
                (scope_key, token),
            )
            changed = bool(cursor.rowcount == 1)
            await self._conn.commit()
            return changed

    async def take_over_resolved(
        self,
        scope_key: str,
        *,
        task_id: str,
        fingerprint: str,
        request: str,
        now: datetime,
        replay_window: timedelta = DEFAULT_REPLAY_WINDOW,
    ) -> Claimed | None:
        # Fenced on the announced receipt: the caller resolved this exact begun
        # claim by discovery (no Run names it), so the takeover must not land
        # on a row that has meanwhile moved to a different announcement. The
        # SET keeps the announced generation's window and request while the
        # window stands (#1845); past it, the arriving stamps apply.
        now_us = _to_us(now)
        token = uuid.uuid4().hex
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                UPDATE task_idempotency
                SET claim_token = ?,
                    fingerprint = CASE WHEN expires_at <= ? THEN ? ELSE fingerprint END,
                    request = CASE WHEN expires_at <= ? THEN ? ELSE request END,
                    task_id = NULL, run_id = NULL, completed_at = 0,
                    created_at = CASE WHEN expires_at <= ? THEN ? ELSE created_at END,
                    expires_at = CASE WHEN expires_at <= ? THEN ? ELSE expires_at END,
                    lease_expires_at = ?
                WHERE scope_key = ? AND task_id = ?
                  AND completed_at = 0 AND lease_expires_at <= ?
                """,
                (
                    token,
                    now_us,
                    fingerprint,
                    now_us,
                    request,
                    now_us,
                    now_us,
                    now_us,
                    _to_us(now + replay_window),
                    _to_us(now + PENDING_LEASE),
                    scope_key,
                    task_id,
                    now_us,
                ),
            )
            changed = bool(cursor.rowcount == 1)
            await self._conn.commit()
            if not changed:
                return None
            return Claimed(token)

    async def get(self, scope_key: str) -> AdmissionRecord | None:
        return await self._read(scope_key)

    async def purge_expired(self, *, now: datetime, limit: int = 500) -> int:
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                DELETE FROM task_idempotency WHERE scope_key IN (
                    SELECT scope_key FROM task_idempotency WHERE expires_at <= ?
                    ORDER BY created_at
                    LIMIT ?
                )
                """,
                (_to_us(now), limit),
            )
            changed = int(cursor.rowcount)
            await self._conn.commit()
        await self._publish_table_health()
        return changed

    async def _publish_table_health(self) -> None:
        """Publish the claim table's stored volume after a purge (#325).

        The replay window is swept by every claim, so a stalled sweeper here
        is invisible in delete counts — claims stop, deletes stop, and the
        rate looks healthy. The stored level is what still shows the table
        holding every claim ever made. Throttled per store by the publisher.
        """
        if not retention_health_probe_due("idempotency:sqlite"):
            return
        sample = await sqlite_table_sample(
            self._conn, "task_idempotency", "created_at", oldest_unit="unix_us"
        )
        if sample is not None:
            publish_retention_table_health(
                "idempotency:sqlite", "sqlite", [sample], min_interval_s=0.0
            )


def _row_of(row: Any) -> AdmissionRecord:
    """One positional row — the columns in each SELECT's order, ``scope_key``
    first — as its record. Indexed, not mapped: both drivers hand positionals
    here, and the select spells its column order directly above the call."""
    return AdmissionRecord(
        claim_token=row[1],
        fingerprint=row[2],
        request=row[3],
        task_id=row[4],
        run_id=row[5],
        completed_at_us=row[6],
        created_at_us=row[7],
        expires_at_us=row[8],
        lease_expires_at_us=row[9],
    )


class PgTaskIdempotencyStore(_ClaimFlow):
    """Claims in PostgreSQL beside the PG spine: the tier that makes a retry
    reconcilable across replicas, which is the shape of ambiguous failure the
    issue is actually about — one replica times out on a client, another
    answers the retry."""

    def __init__(self, pool: Any) -> None:
        super().__init__()
        self._pool = pool

    async def ensure_schema(self) -> None:
        """Provision the claim table on the pool, idempotently.

        Migration 034 creates this table through Alembic, but wiring does not
        wait for it: a spine-ready pool whose 034 has not run yet gets the
        table right here (the same self-provisioning the SQLite tier has
        always done), so a restart reconciles retries instead of minting a
        second Run. The DDL mirrors the migration's column set exactly, so
        the later ``alembic upgrade head`` finds the shape it expects. A pool
        that refuses this DDL fails the wiring (``ConfigError`` from
        :func:`wire_task_idempotency`): beside a durable spine, a claims tier
        that forgets on restart mints a second Run for the first retried
        submission, and starting without it is not on offer.
        """
        conn: asyncpg.Connection
        async with self._pool.acquire() as conn:
            await conn.execute(  # nosec B608 — literal DDL, no interpolation
                """
                CREATE TABLE IF NOT EXISTS task_idempotency (
                    scope_key TEXT PRIMARY KEY,
                    claim_token TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    request TEXT NOT NULL,
                    task_id TEXT,
                    run_id TEXT,
                    completed_at BIGINT NOT NULL DEFAULT 0,
                    created_at BIGINT NOT NULL,
                    expires_at BIGINT NOT NULL,
                    lease_expires_at BIGINT NOT NULL
                )
                """
            )
            await conn.execute(  # nosec B608 — literal DDL, no interpolation
                """
                CREATE INDEX IF NOT EXISTS ix_task_idempotency_expires
                    ON task_idempotency(expires_at)
                """
            )

    async def _insert(self, scope_key: str, record: AdmissionRecord) -> bool:
        conn: asyncpg.Connection
        async with self._pool.acquire() as conn:
            tag: str = await conn.execute(  # nosec B608 — literal SQL, bound params
                """
                INSERT INTO task_idempotency
                    (scope_key, claim_token, fingerprint, request, task_id, run_id,
                     completed_at, created_at, expires_at, lease_expires_at)
                VALUES ($1, $2, $3, $4, NULL, NULL, 0, $5, $6, $7)
                ON CONFLICT (scope_key) DO NOTHING
                """,
                scope_key,
                record.claim_token,
                record.fingerprint,
                record.request,
                record.created_at_us,
                record.expires_at_us,
                record.lease_expires_at_us,
            )
        # asyncpg reports a command tag ("INSERT 0 1"), not a rowcount — the
        # same parse `PgScheduleStore.delete` makes.
        return tag.rsplit(" ", 1)[-1] == "1"

    async def _read(self, scope_key: str) -> AdmissionRecord | None:
        conn: asyncpg.Connection
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT scope_key, claim_token, fingerprint, request, task_id, run_id,
                       completed_at, created_at, expires_at, lease_expires_at
                FROM task_idempotency WHERE scope_key = $1
                """,
                scope_key,
            )
        return _row_of(row) if row is not None else None

    async def _take_over(
        self,
        scope_key: str,
        record: AdmissionRecord,
        now_us: int,
        *,
        expected: AdmissionRecord,
    ) -> bool:
        conn: asyncpg.Connection
        async with self._pool.acquire() as conn:
            tag: str = await conn.execute(  # nosec B608 — literal SQL, bound params
                # Guard = expired window, or a lease-lapsed claim with no
                # outcome. A begun row passes; the caller's discovery resolved
                # that case before reaching here. The token and fingerprint
                # fence the row this caller classified, so a successor that
                # already opened a new generation is not overwritten. Inside
                # the unexpired window the SET rotates the owner fence only
                # (#1845): the row's own created_at, expiry, fingerprint and
                # request survive (the CASEs fall to the row's columns); past
                # the window the arriving claim's stamps open the new generation.
                """
                UPDATE task_idempotency
                SET claim_token = $2,
                    fingerprint = CASE WHEN expires_at <= $8 THEN $3 ELSE fingerprint END,
                    request = CASE WHEN expires_at <= $8 THEN $4 ELSE request END,
                    task_id = NULL, run_id = NULL, completed_at = 0,
                    created_at = CASE WHEN expires_at <= $8 THEN $5 ELSE created_at END,
                    expires_at = CASE WHEN expires_at <= $8 THEN $6 ELSE expires_at END,
                    lease_expires_at = $7
                WHERE scope_key = $1
                  AND claim_token = $9
                  AND fingerprint = $10
                  AND (expires_at <= $8 OR (completed_at = 0 AND lease_expires_at <= $8))
                """,
                scope_key,
                record.claim_token,
                record.fingerprint,
                record.request,
                record.created_at_us,
                record.expires_at_us,
                record.lease_expires_at_us,
                now_us,
                expected.claim_token,
                expected.fingerprint,
            )
        return tag.rsplit(" ", 1)[-1] == "1"

    async def begin(self, scope_key: str, *, token: str, task_id: str, now: datetime) -> bool:
        conn: asyncpg.Connection
        async with self._pool.acquire() as conn:
            tag: str = await conn.execute(  # nosec B608 — literal SQL, bound params
                """
                UPDATE task_idempotency
                SET task_id = $2, lease_expires_at = $3
                WHERE scope_key = $1 AND claim_token = $4
                  AND task_id IS NULL AND completed_at = 0
                """,
                scope_key,
                task_id,
                _to_us(now + PENDING_LEASE),
                token,
            )
        return tag.rsplit(" ", 1)[-1] == "1"

    async def complete(
        self, scope_key: str, *, token: str, task_id: str, run_id: str | None
    ) -> bool:
        conn: asyncpg.Connection
        async with self._pool.acquire() as conn:
            tag: str = await conn.execute(  # nosec B608 — literal SQL, bound params
                """
                UPDATE task_idempotency SET task_id = $2, run_id = $3, completed_at = $4
                WHERE scope_key = $1 AND claim_token = $5 AND completed_at = 0
                """,
                scope_key,
                task_id,
                run_id,
                _to_us(datetime.now(UTC)),
                token,
            )
        return tag.rsplit(" ", 1)[-1] == "1"

    async def resolve_run(self, scope_key: str, *, task_id: str, run_id: str) -> bool:
        conn: asyncpg.Connection
        async with self._pool.acquire() as conn:
            tag: str = await conn.execute(  # nosec B608 — literal SQL, bound params
                """
                UPDATE task_idempotency SET run_id = $2, completed_at = $3
                WHERE scope_key = $1 AND task_id = $4 AND completed_at = 0
                """,
                scope_key,
                run_id,
                _to_us(datetime.now(UTC)),
                task_id,
            )
        return tag.rsplit(" ", 1)[-1] == "1"

    async def release(self, scope_key: str, *, token: str) -> bool:
        conn: asyncpg.Connection
        async with self._pool.acquire() as conn:
            tag: str = await conn.execute(  # nosec B608 — literal SQL, bound params
                """
                DELETE FROM task_idempotency
                WHERE scope_key = $1 AND claim_token = $2 AND completed_at = 0
                """,
                scope_key,
                token,
            )
        return tag.rsplit(" ", 1)[-1] == "1"

    async def take_over_resolved(
        self,
        scope_key: str,
        *,
        task_id: str,
        fingerprint: str,
        request: str,
        now: datetime,
        replay_window: timedelta = DEFAULT_REPLAY_WINDOW,
    ) -> Claimed | None:
        # Fenced on the announced receipt: the caller resolved this exact begun
        # claim by discovery (no Run names it), so the takeover must not land
        # on a row that has meanwhile moved to a different announcement. The
        # SET keeps the announced generation's window and request while the
        # window stands (#1845); past it, the arriving stamps apply.
        now_us = _to_us(now)
        token = uuid.uuid4().hex
        conn: asyncpg.Connection
        async with self._pool.acquire() as conn:
            tag: str = await conn.execute(  # nosec B608 — literal SQL, bound params
                """
                UPDATE task_idempotency
                SET claim_token = $2,
                    fingerprint = CASE WHEN expires_at <= $9 THEN $3 ELSE fingerprint END,
                    request = CASE WHEN expires_at <= $9 THEN $4 ELSE request END,
                    task_id = NULL, run_id = NULL, completed_at = 0,
                    created_at = CASE WHEN expires_at <= $9 THEN $5 ELSE created_at END,
                    expires_at = CASE WHEN expires_at <= $9 THEN $6 ELSE expires_at END,
                    lease_expires_at = $7
                WHERE scope_key = $1 AND task_id = $8
                  AND completed_at = 0 AND lease_expires_at <= $9
                """,
                scope_key,
                token,
                fingerprint,
                request,
                now_us,
                _to_us(now + replay_window),
                _to_us(now + PENDING_LEASE),
                task_id,
                now_us,
            )
        if tag.rsplit(" ", 1)[-1] != "1":
            return None
        return Claimed(token)

    async def get(self, scope_key: str) -> AdmissionRecord | None:
        return await self._read(scope_key)

    async def purge_expired(self, *, now: datetime, limit: int = 500) -> int:
        conn: asyncpg.Connection
        async with self._pool.acquire() as conn:
            # The outer `expires_at` re-check is what READ COMMITTED re-evaluates
            # on a row another replica's claim took over after the subquery
            # picked it: the renewed claim survives instead of being deleted.
            tag: str = await conn.execute(  # nosec B608 — literal SQL, bound params
                """
                DELETE FROM task_idempotency WHERE scope_key IN (
                    SELECT scope_key FROM task_idempotency WHERE expires_at <= $1
                    ORDER BY created_at
                    LIMIT $2
                ) AND expires_at <= $1
                """,
                _to_us(now),
                limit,
            )
        await self._publish_table_health()
        return int(tag.rsplit(" ", 1)[-1])

    async def _publish_table_health(self) -> None:
        """Publish the claim table's stored volume after a purge (#325).

        Same contract as the SQLite tier's probe, plus the table size only
        PostgreSQL can measure. Throttled per store by the publisher.
        """
        if not retention_health_probe_due("idempotency:postgres"):
            return
        async with self._pool.acquire() as conn:
            fetchrow: PostgresFetchRow = conn.fetchrow
            sample = await postgres_table_sample(
                fetchrow, "task_idempotency", "created_at", oldest_unit="unix_us"
            )
        if sample is not None:
            publish_retention_table_health(
                "idempotency:postgres", "postgres", [sample], min_interval_s=0.0
            )


async def wire_task_idempotency(conn: Any, *, pg_pool: Any = None) -> TaskIdempotencyStore:
    """The claim store on the backend the Run spine chose.

    "Chose" is decided, not assumed: a configured PostgreSQL pool is asked the
    spine's own question (:func:`maistro.runs.wiring.spine_is_migrated`), and
    the claim tier follows the answer — the container's promise that claims
    sit "beside the Runs they reconcile" is true by construction, not by
    coincidence of two wirings that could drift.

    - **Spine-ready pool → durable claims.** ``ensure_schema`` provisions the
      table at wiring time, so migration 038 need not have run yet. A
      provisioning failure on this pool — a role without CREATE on a
      hand-provisioned database, say — raises :class:`ConfigError` and the
      process does not start: the spine is durable right there, so falling
      back to process-local claims would mint a second Run for the first
      retried submission after a restart, and a warning would not stop it.
    - **A pool the spine refused → claims follow the spine down.** An
      unmigrated pool gets no claim table: durable claims beside Runs that
      die on restart would make a restart-retry replay a receipt whose Run no
      longer exists — a false reconciliation, work silently lost. The SQLite
      file or the in-memory tier takes the claims, loudly, beside the probe's
      own warning about the spine's tier.
    - **No pool → the SQLite file when there is one**, else the in-memory
      tier for the no-database deployment, where claims and Runs lose
      durability together, as they always have.
    """
    # Deferred import: runs.wiring imports tasks.admission, which imports this
    # module — a module-level import would close a cycle.
    from maistro.runs.wiring import spine_is_migrated

    if pg_pool is not None:
        if not await spine_is_migrated(pg_pool):
            logger.warning(
                "task_idempotency_follows_spine_tier: the configured PostgreSQL "
                "pool does not host the canonical spine, so task admission "
                "claims take the spine's own tier instead of the pool — durable "
                "claims beside Runs that die on restart would replay receipts "
                "whose Runs no longer exist (#1176)."
            )
        else:
            store = PgTaskIdempotencyStore(pg_pool)
            try:
                await store.ensure_schema()
            except Exception as exc:
                raise ConfigError(
                    "the PostgreSQL pool hosts the canonical spine but could not "
                    f"provision the task-idempotency claims table ({exc}); grant "
                    "CREATE on the schema or run `alembic upgrade head` — task "
                    "admission will not start on process-local claims (#1176)"
                ) from exc
            return store
    if conn is not None:
        sqlite_store = SqliteTaskIdempotencyStore(conn)
        await sqlite_store.ensure_schema()
        return sqlite_store
    return InMemoryTaskIdempotencyStore()


__all__ = [
    "DEFAULT_REPLAY_WINDOW",
    "DERIVED_KEY_PREFIX",
    "IDEMPOTENCY_KEY_PROVENANCE",
    "IDEMPOTENCY_PURGE_INTERVAL_SECONDS",
    "IDEMPOTENCY_PURGE_LIMIT",
    "IDEMPOTENCY_SCOPE_DOMAIN",
    "MAX_IDEMPOTENCY_KEY_LENGTH",
    "MAX_PENDING_POLLS",
    "PENDING_LEASE",
    "PENDING_POLL",
    "TASK_SUBMIT_ACTION",
    "AdmissionRecord",
    "Ambiguous",
    "Claimed",
    "IdempotencyKeyMismatch",
    "IdempotencyPendingTimeout",
    "InMemoryTaskIdempotencyStore",
    "InvalidIdempotencyKey",
    "Pending",
    "PgTaskIdempotencyStore",
    "Replayed",
    "SqliteTaskIdempotencyStore",
    "TaskIdempotencyStore",
    "admission_scope_key",
    "from_epoch_us",
    "normalize_idempotency_key",
    "request_fingerprint",
    "wire_task_idempotency",
]
