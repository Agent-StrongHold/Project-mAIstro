"""Background schedule runner — turns due schedules into canonical Runs.

Recurrence and fire semantics live in ``maistro.scheduling``.  A configured
Hive process selects due definitions from the canonical ``ScheduleStore`` and
admits each occurrence through ``ScheduleRunAdmitter`` — the same Run spine
task admission writes (``RunStore.create_run`` at ``QUEUED``, then the
canonical consumer) — for recurring ticks and manual
``POST /v1/schedules/{id}/run`` fires alike. The Hive row is a projection of
that definition, not an execution lifecycle. The historical in-process
definition/cursor adapter remains readable for compatibility. Without a core
Container its Graph call refuses; it cannot create a standalone execution (#1113).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from maistro.graph.templates import GraphTemplateNotFound
from maistro.observability.correlation import (
    bind_execution_context,
    current_execution_context,
    detached_execution_context,
)
from maistro.runs.model import TERMINAL_RUN_STATUSES
from maistro.runs.sources import canonical_occurrence_instant
from maistro.scheduling import FireDecision, OverlapPolicy, Schedule, evaluate
from maistro.scheduling.admission import ScheduleRunAdmitter
from maistro.scheduling.model import DEFAULT_CATCHUP_WINDOW_SECONDS

logger = logging.getLogger(__name__)

_SCOPE_PAUSE_REASONS = {
    "schedule has no actor principal": "membership lost: schedule has no actor",
    "schedule actor is no longer a Workspace member": "membership lost",
    "schedule names unknown Project": "project access lost",
    "schedule Project does not belong to its Workspace": "project belongs to another Workspace",
}

_DEFAULT_TIMEZONE = "UTC"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_DEFAULT_CATCHUP_WINDOW_SECONDS = DEFAULT_CATCHUP_WINDOW_SECONDS

# Cadence between live ticks. A module constant rather than a literal so a
# test can drive the real ``start_scheduler`` lifespan loop without waiting
# out the production pause between ticks.
_TICK_INTERVAL_S = 30.0

_runner: _ScheduleRunner | None = None
# Last failure that kept the scheduler from starting or killed its loop.
# /health reads this (#290): a zoneless or broken scheduler must be visible
# independently from process liveness, because the lifespan swallows
# `start_scheduler` failures by design — a Conductor that schedules nothing
# still answers requests, and without this record nothing distinguishes it
# from a healthy one.
_start_error: str | None = None


def scheduler_status() -> dict[str, Any]:
    """Scheduler liveness for the health probes (#290).

    `running` is true only while a start attempt has a live loop task; a
    task that crashed mid-loop is reported with its exception, not silently
    as healthy. `error` carries the actionable diagnostic (for a timezone
    failure, that is the zoneinfo error naming the zone that could not load).
    """
    task = _runner.task if _runner is not None else None
    task_error: str | None = None
    if task is not None and task.done():
        exc = task.exception()
        if exc is not None:
            task_error = f"{type(exc).__name__}: {exc}"
    running = _runner is not None and task is not None and not task.done()
    status: dict[str, Any] = {
        "running": running,
        "error": _start_error if _start_error is not None else task_error,
    }
    if _runner is not None and _runner._last_check is not None:
        status["last_tick_at"] = _runner._last_check.isoformat()
    try:
        from services.schedule_projection import projection_health

        # The projection half of scheduler liveness (#290, #2467): whether the
        # startup reconciliation has run, and which rows it could not vouch
        # for. A projection left unreconciled or degraded must be visible —
        # reads serving it are serving a definition canonical may refute.
        status["projection"] = projection_health()
    except Exception:  # pragma: no cover - health must never break liveness
        pass
    return status


def start_scheduler() -> None:
    global _runner, _start_error
    if _runner is not None:
        return
    _start_error = None
    try:
        _runner = _ScheduleRunner()
        _runner.task = asyncio.ensure_future(_runner.run())
    except Exception as exc:
        _runner = None
        # Record before re-raising: the lifespan logs-and-continues, so this
        # module-level record is the only durable trace of the failure.
        _start_error = f"{type(exc).__name__}: {exc}"
        raise


def stop_scheduler() -> None:
    global _runner
    if _runner is not None:
        _runner.stop()
        _runner = None


class ScheduleNotFireable(Exception):
    """A fire was asked for and could not happen. The reason is the message."""


class ScheduleAdmissionUnavailable(RuntimeError):
    """A configured Container cannot admit schedule fires.

    This is a configuration failure, not a schedule property: the core bridge
    is present but a collaborator it owes the scheduler (run, template, or
    schedule store) is missing. Manual fire fails closed here rather than
    degrade to the compatibility path, because firing through the in-process
    registry while a Container exists would make the same persisted schedule
    reachable through two execution authorities.
    """


class LegacyImportIncomplete(Exception):
    """The one-time legacy import pass finished with per-row failures.

    Carries the sids whose import failed so the caller can name them on the
    health surface and — critically — leave the migration marker unwritten,
    keeping the import pass retryable on the next startup instead of
    permanently sealing the failed legacy rows out of canonical truth.
    """

    def __init__(self, failed_sids: list[str]) -> None:
        super().__init__(f"legacy import failed for {len(failed_sids)} row(s): {failed_sids}")
        self.failed_sids = failed_sids


async def fire_now(sid: str, *, fire_id: str | None = None, requester_id: str | None = None) -> str:
    """Fire a schedule now through the one canonical admission authority.

    Configured production enters ``ScheduleRunAdmitter.admit_due(manual=True)`` —
    the same Container, canonical Workspace/Project scope, durable
    ``GraphTemplate`` resolution, occurrence claim, and cursor transaction the
    recurring loop uses — so a manual fire and a scheduled fire of one schedule are
    indistinguishable in Run history apart from their provenance.  The
    compatibility definition path below remains for processes with no core
    Container, but cannot execute new Graph work (#1113). A Container missing
    one of its admission collaborators
    raises :class:`ScheduleAdmissionUnavailable` instead of degrading.

    ``fire_id`` is the fire's occurrence identity (#1120): an opaque,
    caller-stable token — the body's ``fire_id`` or the ``Idempotency-Key``
    header at the route — so a retried or concurrent double submit of the same
    logical request reconciles to the Run the first call created instead of
    minting a fresh identity per call.  A call carrying no token gets a
    server-minted one, making each request's own deliberate firing.

    ``requester_id`` is the authenticated principal that asked for this fire
    (#1201), recorded on the Run separately from the schedule's acting
    principal: the fire consumes the actor's authority, and provenance names
    the caller that spent it.

    Takes the same per-schedule ``definition_lock`` the routes and the tick
    hold (Codex, #1199): without it, a manual fire that read the Hive row
    before a concurrent DELETE released it would still call
    ``_definition_for``, whose ``store.put`` would write the captured
    definition back and could admit a Run for a schedule already gone.
    """
    import stores

    async with definition_lock(sid):
        schedule = stores.schedules.get(sid)
        if schedule is None:
            raise ScheduleNotFireable(f"schedule {sid} does not exist")

        runner = _runner or _ScheduleRunner()
        container = runner._canonical_container()
        admitter = runner._canonical_admitter(container)
        if admitter is not None:
            assert container is not None  # for the type checker; the gate proved it
            token = fire_id if fire_id else uuid.uuid4().hex
            return await runner._fire_manual_canonical(
                sid,
                schedule,
                container=container,
                admitter=admitter,
                fire_id=token,
                requested_by=requester_id,
            )
        if container is not None:
            raise ScheduleAdmissionUnavailable(
                f"schedule {sid} cannot be fired: the configured Container is missing its "
                "run/template/schedule store wiring, so canonical schedule admission is unavailable"
            )

        store = runner._canonical_store()
        # The standalone path still fires inside the row's own scope (#1201):
        # a row created by the scoped API carries its Workspace/Project, and
        # only a truly scopeless legacy row falls back to the synthetic
        # identities this compatibility path was written with. (A configured
        # Container never reaches here: the guard above refused it.)
        scope: tuple[str, str] | None = None
        row_workspace = str(getattr(schedule, "workspace_id", "") or "").strip()
        row_project = str(getattr(schedule, "project_id", "") or "").strip()
        if row_workspace and row_project:
            scope = (row_workspace, row_project)
        # Same revocation gate the standalone automatic path applies (#1201):
        # the route proves the requester may touch the row, but the Run still
        # spends the schedule actor's authority, so an actor who has since
        # left the Workspace loses eligibility here too. A manual fire is a
        # caller holding a request, so it refuses (409) rather than skipping
        # silently like the tick can. The gate through the Run write shares
        # the membership-mutation serialization point (Codex P1-2), so a
        # completed revocation cannot be followed by a Run admitted under the
        # revoked principal.
        from services.workspace_authority import hold_hitl_membership_mutation

        async with hold_hitl_membership_mutation():
            if row_workspace:
                from services.workspace_authority import is_member

                actor = str(
                    getattr(schedule, "actor_principal_id", "")
                    or getattr(schedule, "user_id", "")
                    or ""
                ).strip()
                if not actor or not await is_member(actor, row_workspace):
                    raise ScheduleNotFireable(
                        f"schedule {sid} is no longer eligible for its Workspace"
                    )
            definition = await runner._definition_for(sid, schedule, store=store, scope=scope)
            if definition is None:
                raise ScheduleNotFireable(
                    f"schedule {sid} names no mission template, so there is nothing to run"
                )
            if definition.exhausted:
                raise ScheduleNotFireable(
                    f"schedule {sid} has used all {definition.max_runs} of its runs"
                )

            now = datetime.now(UTC)
            # Captured here, at the one call site with a trustworthy ambient context
            # (#1063): this coroutine runs inside the HTTP request RequestIDMiddleware
            # already bound an id for, so forwarding it explicitly is what keeps the
            # request/response and the resulting Run in the same trace.
            # `_fire_schedule` never reads ambient context itself -- it is also
            # reachable from the tick loop, which shares an event loop with whatever
            # else is running and cannot make the same claim.
            request_id = current_execution_context().request_id or None
            run_id = await runner._fire_schedule(
                sid,
                schedule,
                scheduled_for=now,
                catchup=False,
                request_id=request_id,
                requester_id=requester_id,
            )
        if run_id is None:
            raise ScheduleNotFireable(
                f"schedule {sid} could not create a Run; its target may not be registered"
            )

        await runner._record_fire(
            sid,
            schedule,
            definition,
            store=store,
            fire=FireDecision(scheduled_for=now, catchup=False),
            run_id=run_id,
        )
        return run_id


_definition_locks: dict[str, asyncio.Lock] = {}
_definition_lock_refs: dict[str, int] = {}


class _TrackedDefinitionLock:
    """Proxy over one sid's ``asyncio.Lock`` that evicts it once idle.

    ``_definition_locks`` is process-global and every schedule ID is a fresh
    UUID, so without this create/delete churn grows the dict (and its Lock
    objects) for the worker's lifetime (Codex, #1199). Attribute access
    (``lock._waiters``, ``lock.locked()``) and identity across concurrent
    ``async with definition_lock(sid):`` callers delegate to the one shared
    ``asyncio.Lock`` per sid, so contention behaves exactly as before; only
    the dict entry's lifetime changes. Refcounting is synchronous increment
    on construction and decrement on ``__aexit__`` with no ``await`` between
    a decrement and its eviction check, so no other coroutine can observe or
    race an in-between state on this single-threaded event loop.
    """

    __slots__ = ("_lock", "_sid")

    def __init__(self, sid: str, lock: asyncio.Lock) -> None:
        self._sid = sid
        self._lock = lock

    def __getattr__(self, name: str) -> Any:
        return getattr(self._lock, name)

    async def __aenter__(self) -> None:
        await self._lock.__aenter__()

    async def __aexit__(self, *exc_info: Any) -> None:
        try:
            await self._lock.__aexit__(*exc_info)
        finally:
            _definition_lock_refs[self._sid] -= 1
            if (
                _definition_lock_refs[self._sid] <= 0
                and _definition_locks.get(self._sid) is self._lock
            ):
                _definition_locks.pop(self._sid, None)
                _definition_lock_refs.pop(self._sid, None)


def definition_lock(sid: str) -> _TrackedDefinitionLock:
    """Serialise the writers of one schedule's canonical definition and row.

    Each writer builds the definition from the Hive row and then awaits the
    store, so without this two edits could land canonically in the opposite
    order to the row and leave the authority disagreeing with its projection.
    """
    lock = _definition_locks.setdefault(sid, asyncio.Lock())
    _definition_lock_refs[sid] = _definition_lock_refs.get(sid, 0) + 1
    return _TrackedDefinitionLock(sid, lock)


def _definition_authority() -> tuple[_ScheduleRunner, Any] | None:
    """The runner and Container that own canonical definitions, if configured.

    ``None`` is standalone mode: no Container, and the Hive row is all there
    is. A Container that cannot hold or scope a definition is a server
    misconfiguration, refused as for manual fire rather than left to diverge.
    """
    runner = _runner or _ScheduleRunner()
    container = runner._canonical_container()
    if container is None:
        return None
    if getattr(container, "schedule_store", None) is None or (
        getattr(container, "project_scope_store", None) is None
    ):
        raise ScheduleAdmissionUnavailable(
            "the configured Container is missing its schedule/project store wiring, "
            "so canonical schedule definitions cannot be written"
        )
    return runner, container


async def _scoped_definition(
    runner: _ScheduleRunner, sid: str, schedule: Any, container: Any
) -> Schedule | None:
    definition = runner._as_definition(sid, schedule)
    if definition is None:
        return None
    workspace_id, project_id = await runner._canonical_scope(schedule, container)
    return definition.model_copy(update={"workspace_id": workspace_id, "project_id": project_id})


async def put_canonical_definition(sid: str, schedule: Any) -> None:
    """Write the canonical definition a ``/v1/schedules`` row describes.

    Called before the Hive row is written, so the canonical store is the
    authority and the row its projection. ``put`` keeps recorded cursors and
    clears ``next_due_at`` only on a cron/timezone change. A row naming no
    template has no canonical definition, so any earlier one is removed —
    without a tombstone: clearing the template retains the editable Hive
    schedule, so this is a definition removal, not a deletion, and the read
    path must keep serving (and retargeting) the surviving row.
    Raises ``ValueError`` for a definition the canonical model refuses.
    """
    authority = _definition_authority()
    if authority is None:
        return
    runner, container = authority
    definition = await _scoped_definition(runner, sid, schedule, container)
    if definition is None:
        await container.schedule_store.delete(sid, tombstone=False)
        return
    await container.schedule_store.put(definition)


async def delete_canonical_definition(sid: str) -> None:
    """Remove the canonical definition before its Hive projection goes."""
    authority = _definition_authority()
    if authority is None:
        return
    await authority[1].schedule_store.delete(sid)


def hive_schedule_ids() -> list[str]:
    """The Hive schedule projection's ids (the retiring ``stores.schedules`` map).

    ``services.schedule_projection`` reaches the rows only through these
    helpers: the projection-policy module must not itself name the retiring
    surface, so the map access stays here, beside the tick loop that has
    always owned it (#1046 cutover ratchet).
    """
    import stores

    return list(stores.schedules.keys())


def hive_schedule_row(sid: str) -> Any | None:
    """One Hive projection row, or None when absent (see :func:`hive_schedule_ids`)."""
    import stores

    return stores.schedules.get(sid)


def replace_hive_schedule_row(sid: str, row: Any) -> None:
    """Write one Hive projection row (see :func:`hive_schedule_ids`)."""
    import stores

    stores.schedules[sid] = row


def drop_hive_schedule_row(sid: str) -> None:
    """Drop one Hive projection row (see :func:`hive_schedule_ids`)."""
    import stores

    stores.schedules.pop(sid, None)


async def backfill_canonical_definitions(*, degraded: list[str] | None = None) -> int:
    """Put each Hive row missing or drifted from the canonical store; return how many.

    This is the bounded *legacy import* pass of the startup reconciliation
    (#2467): production reaches it only through
    ``reconcile_schedule_projection`` while the durable migration marker is
    absent — the one-time import of pre-#1199 rows. A row with no canonical
    counterpart is a first put — created before the routes wrote canonically.
    A row that already has one is reconciled only if its definition has
    drifted: the old lazy tick wrote a canonical row only when a schedule was
    enabled, so a Hive PUT that disabled (or otherwise edited) a schedule
    before this deploy's routes existed to sync it can leave the canonical
    row stale (Codex, #1199) — exactly the orphan ``due()`` would keep
    returning that the reconciliation exists to stop. Either way
    ``ScheduleStore.put`` keeps the cursors ``record_fire`` recorded, so
    reconciling the definition never rewinds them.

    Once the marker exists, the import pass never runs again — a Hive row is
    a projection there, repaired *from* canonical truth, and a drifted or
    tombstoned row must not rewrite what canonical already acknowledged.
    A tombstoned row is skipped in every phase: its deletion is durable
    canonical truth to finish, not a schedule to import.

    A row whose put fails is logged and collected, not swallowed: after the
    pass, any failures raise :class:`LegacyImportIncomplete` so the caller
    can keep the migration marker unwritten and retry the whole pass on the
    next startup, rather than marking a partially failed import complete.
    A row the canonical scope refuses — no actor principal (#1201), a Project
    that no longer exists, a departed Workspace member — raises ``ValueError``
    and can never be imported: collecting it as a failure would keep the
    marker unwritten forever and disable the reconciliation for every other
    row. It is skipped instead — it can never fire either way — named through
    ``degraded`` (the health surface) when the caller passes a list, and left
    to the repair pass's degraded reporting after the marker exists. Only a
    store-level error (connectivity, serialization) is transient enough to
    fail the pass for retry.
    """
    import stores

    from services.schedule_projection import finish_tombstoned_row

    runner = _runner or _ScheduleRunner()
    container = runner._canonical_container()
    store = getattr(container, "schedule_store", None) if container is not None else None
    if store is None or getattr(container, "project_scope_store", None) is None:
        return 0
    written = 0
    failed: list[str] = []
    skipped: list[str] = []
    for sid in list(stores.schedules.keys()):
        try:
            async with definition_lock(sid):
                if await finish_tombstoned_row(sid, container):
                    written += 1
                    continue
                written += await _backfill_one(runner, sid, container)
        except ValueError as exc:
            # A deterministic refusal (_canonical_scope's no-actor/unknown
            # Project/departed-member checks, or the canonical model refusing
            # the definition): the put would fail identically on every retry,
            # so failing the pass would keep the marker unwritten forever.
            # The row can never fire either way (#1201) — skip it, name it.
            skipped.append(sid)
            logger.warning(
                "Legacy schedule %s cannot be imported (%s); skipped as degraded (#2467)",
                sid,
                exc,
            )
        except Exception as exc:
            failed.append(sid)
            logger.warning("Failed to backfill canonical schedule %s: %s", sid, exc)
    if degraded is not None:
        degraded.extend(skipped)
    if failed:
        raise LegacyImportIncomplete(failed)
    return written


def _hive_updates_from_canonical(definition: Schedule) -> dict[str, Any]:
    """The Hive-row fields one canonical definition projects onto (#2467).

    The inverse of ``_as_definition`` for the fields the canonical row owns.
    ``description`` has no canonical counterpart, so projection repair keeps
    whatever the existing Hive row says. Cursor fields (``last_run``,
    ``last_run_id``, ``next_run``) are carried for row construction only:
    the tick's ``_project_cursor`` is what mirrors them after every fire, so
    repair compares and writes definition truth, never cursor truth.
    """
    return {
        "user_id": str(definition.actor_principal_id or ""),
        "workspace_id": definition.workspace_id,
        "project_id": definition.project_id,
        "name": definition.name,
        "cron_expression": definition.cron,
        "mission_template_id": definition.graph_template_id,
        "enabled": definition.enabled,
        "pause_reason": definition.pause_reason,
        "timezone": definition.timezone,
        "max_runs": definition.max_runs,
        "catchup_window_seconds": definition.catchup_window_seconds,
        "last_run": definition.last_fired_at,
        "last_run_id": definition.last_run_id,
        "next_run": definition.next_due_at,
        "created_at": definition.created_at,
        "updated_at": datetime.now(UTC),
    }


#: Fields projection repair never compares and never rewrites: the stamps
#: the repair itself would move, and the fire cursors the tick's
#: ``_project_cursor`` mirrors after every fire (so a cursor-only difference
#: is tick timing, never definition drift).
_NON_DEFINITION_FIELDS = frozenset(
    {"created_at", "updated_at", "last_run", "last_run_id", "next_run"}
)


def _projected_row(definition: Schedule, current: Any) -> Any:
    """The Hive row canonical truth projects onto, as a ``stores.schedules`` row."""
    from models.schemas import Schedule as HiveSchedule

    updates = _hive_updates_from_canonical(definition)
    if current is not None:
        repair = {k: v for k, v in updates.items() if k not in _NON_DEFINITION_FIELDS}
        return current.model_copy(update=repair)
    return HiveSchedule(id=definition.schedule_id, description="", **updates)


def _projection_drifts(hive_row: Any, definition: Schedule) -> bool:
    """Whether a Hive row disagrees with the canonical row above it.

    Compares exactly the definition fields projection repair would write —
    never ``created_at`` (which the canonical import merely inherited),
    ``updated_at`` (which every write stamps), or the fire cursors (which
    ``_project_cursor`` mirrors after every fire) — so an agreeing row is
    never rewritten just to move its stamp, and a cursor a fire has not yet
    mirrored is not mistaken for definition drift.
    """
    updates = _hive_updates_from_canonical(definition)
    return any(
        getattr(hive_row, field, None) != value
        for field, value in updates.items()
        if field not in _NON_DEFINITION_FIELDS
    )


async def reconcile_schedule_projection() -> int:
    """The startup reconciliation the runner runs before its first tick (#2467).

    Thin module-level entry over
    ``services.schedule_projection.run_startup_reconciliation`` so tests can
    monkeypatch the runner's startup behavior at this seam, exactly as they
    could the import pass it replaced.
    """
    from services.schedule_projection import run_startup_reconciliation as _run

    return await _run()


def _definition_drifted(existing: Schedule, definition: Schedule) -> bool:
    """Whether a pre-migration canonical definition disagrees with its row."""
    return (
        existing.name != definition.name
        or existing.cron != definition.cron
        or existing.timezone != definition.timezone
        or existing.graph_template_id != definition.graph_template_id
        or existing.max_runs != definition.max_runs
        or existing.catchup_window_seconds != definition.catchup_window_seconds
        or existing.enabled != definition.enabled
        or existing.workspace_id != definition.workspace_id
        or existing.project_id != definition.project_id
    )


async def _backfill_one(runner: _ScheduleRunner, sid: str, container: Any) -> int:
    import stores

    schedule = stores.schedules.get(sid)
    if schedule is None:
        return 0
    definition = await _scoped_definition(runner, sid, schedule, container)
    if definition is None:
        return 0
    existing = await container.schedule_store.get(sid)
    if existing is not None:
        # During the one-time import, only a Hive edit newer than the
        # canonical row can represent pre-route legacy state. A canonical
        # write at least as new as its projection is already authoritative;
        # importing that projection would undo the crash window this policy
        # is meant to close (#2467).
        projected_at = getattr(schedule, "updated_at", None)
        if (
            projected_at is None
            or existing.updated_at >= projected_at
            or not _definition_drifted(existing, definition)
        ):
            return 0
    await container.schedule_store.put(definition)
    return 1


async def canonical_projection(sid: str) -> Any | None:
    """The Hive row as canonical truth has it, repaired in place (#2467).

    A route must not silently serve a stale projection: an edit or delete
    the canonical store acknowledged but a crash kept out of the Hive row
    would otherwise come back as the row's enabled flag, cron, or very
    existence. Under the same definition lock the routes write with, this
    reads the canonical row and repairs the projection from it — the repair
    startup backfill performs, applied at read time so healing the two-write
    window never has to wait for a restart.

    Returns None when canonical truth has no such schedule: a tombstoned
    deletion, whose stale Hive row is removed on the way out. A Hive row the
    canonical store has never seen — a legacy row not yet imported, or
    standalone mode with no canonical authority at all — is returned as-is:
    canonical truth is unknown there, not absent, and the startup import is
    what gives the row its canonical definition. A configured-but-
    unreadable authority raises :class:`ScheduleAdmissionUnavailable`, so
    the caller can give the client an honest 503 instead of silently stale
    truth.
    """
    import stores

    authority = _definition_authority()
    if authority is None:
        # Standalone mode: no canonical authority exists, so the Hive row is
        # all there is — serve it rather than answering 404 for a row that
        # exists.
        return stores.schedules.get(sid)
    container = authority[1]
    store = container.schedule_store
    async with definition_lock(sid):
        definition = await store.get(sid)
        hive_row = stores.schedules.get(sid)
        if definition is None:
            if sid in await store.tombstoned_ids():
                stores.schedules.pop(sid, None)
                return None
            return hive_row
        if definition.workspace_id.startswith("hive:schedule:"):
            return hive_row
        if hive_row is not None and not _projection_drifts(hive_row, definition):
            return hive_row
        stores.schedules[sid] = _projected_row(definition, hive_row)
        return stores.schedules[sid]


class _ScheduleRunner:
    def __init__(self) -> None:
        self._running = True
        self._last_check: datetime | None = None
        self._last_repair: datetime | None = None
        # Compatibility fallback only.  Configured production overlap is read
        # from the canonical Run named by Schedule.last_run_id.
        self._in_flight: set[str] = set()
        self.task: asyncio.Task[None] | None = None

    def stop(self) -> None:
        self._running = False

    async def run(self) -> None:
        self._last_check = datetime.now(UTC)
        await reconcile_schedule_projection()
        while self._running:
            await asyncio.sleep(_TICK_INTERVAL_S)
            try:
                await self._tick()
            except Exception as exc:
                logger.warning("Schedule tick failed: %s", exc)
            try:
                await self._self_repair_tick()
            except Exception as exc:
                logger.warning("Self-repair tick failed: %s", exc)

    async def _self_repair_tick(self) -> None:
        """Run the self_repair loop on its configured cadence (SPEC-188)."""
        from config import get_settings

        interval = get_settings().self_repair_interval_s
        if interval <= 0:
            return
        now = datetime.now(UTC)
        if self._last_repair is not None and (now - self._last_repair).total_seconds() < interval:
            return
        self._last_repair = now

        from services.capabilities_wiring import run_self_repair_once
        from services.engine import get_engine

        registry = get_engine().capabilities
        await run_self_repair_once(registry)

    async def _tick(self) -> None:
        now = datetime.now(UTC)
        container = self._canonical_container()
        admitter = self._canonical_admitter(container)
        if container is not None:
            try:
                if admitter is None:
                    raise ScheduleAdmissionUnavailable(
                        "configured Container is missing canonical schedule admission"
                    )
                await self._tick_due(now, container, admitter)
            except Exception as exc:
                # Selection and consumption are independent: a transient due
                # read failure must not strand Runs that are already QUEUED.
                logger.warning("Failed to select due canonical schedules: %s", exc)
        else:
            import stores

            for sid, schedule in list(stores.schedules.items()):
                if not getattr(schedule, "enabled", False):
                    continue
                try:
                    await self._evaluate_schedule(sid, schedule, now=now)
                except Exception as exc:
                    logger.warning("Failed to evaluate schedule %s: %s", sid, exc)

        # Admission is the submission for schedule work. The same configured
        # process owns the bounded canonical consumer tick, so a Run admitted
        # above cannot remain QUEUED merely because no task receipt exists.
        if container is not None:
            try:
                accounting = await container.execute_admitted_runs_accounting()
                if accounting.attempted or accounting.skipped:
                    # The attempted count alone could present an all-failing
                    # batch as a fully executed one (#849), so the tick's own
                    # breakdown is what gets logged.
                    logger.info(
                        "Consumed %d admitted canonical Run(s) (succeeded=%d failed=%d "
                        "parked=%d skipped=%d)",
                        accounting.attempted,
                        accounting.succeeded,
                        accounting.failed,
                        accounting.parked,
                        accounting.skipped,
                    )
            except Exception as exc:
                logger.warning("Failed to consume admitted canonical Runs: %s", exc)

        self._last_check = now

    async def _tick_due(
        self,
        now: datetime,
        container: Any,
        admitter: ScheduleRunAdmitter,
    ) -> None:
        """Admit every schedule ``ScheduleStore.due`` returns, then stop.

        The occurrence identity is the Run store's claim on
        ``(schedule_id, scheduled_for)``. A restart that finds the Run already
        admitted reconciles to it instead of creating another, and a Run left
        ``QUEUED`` is what ``execute_admitted_runs`` picks up — the schedule
        row only keeps the cursor.
        """
        for candidate in await container.schedule_store.due(now=now):
            sid = candidate.schedule_id
            try:
                # Selection can predate a route edit/delete or another fire.
                # Re-read canonical truth under the lock those callers share;
                # neither the selection snapshot nor the Hive projection may
                # resurrect a deleted row or undo a newly persisted cursor.
                async with definition_lock(sid):
                    current = await container.schedule_store.get(sid)
                    if current is None or not current.enabled:
                        continue
                    if (
                        current.next_due_at is not None
                        and current.next_due_at > now
                        and not current.pending_fires
                    ):
                        continue
                    await self._evaluate_canonical(
                        sid,
                        current,
                        now=now,
                        container=container,
                        admitter=admitter,
                        loaded=current,
                    )
            except Exception as exc:
                logger.warning("Failed to evaluate schedule %s: %s", sid, exc)

    def _as_definition(self, sid: str, schedule: Any) -> Schedule | None:
        """Project the live ``/v1/schedules`` row onto the canonical definition.

        The synthetic scope values below are retained only for the standalone
        compatibility path.  A configured Hive replaces them with the actual
        configured Workspace and its canonical Root Project before persisting
        or admitting the definition.
        """
        template_id = str(getattr(schedule, "mission_template_id", "") or "")
        if not template_id:
            return None
        return Schedule(
            schedule_id=sid,
            workspace_id=f"hive:schedule:{sid}",
            project_id=f"hive:schedule:{sid}",
            name=str(getattr(schedule, "name", "") or sid),
            cron=str(schedule.cron_expression),
            timezone=str(getattr(schedule, "timezone", None) or _DEFAULT_TIMEZONE),
            graph_template_id=template_id,
            max_runs=getattr(schedule, "max_runs", None),
            # The row's own window, bounded at the routes (#1200); rows that
            # predate the column fall back to the substrate default, exactly
            # as they do for timezone. ``is not None``, not ``or``: zero is a
            # legal window ("never backfill", which the routes admit) and a
            # falsy-value fallback would silently turn it into an hour of
            # backfill the client refused.
            catchup_window_seconds=float(
                row_window
                if (row_window := getattr(schedule, "catchup_window_seconds", None)) is not None
                else _DEFAULT_CATCHUP_WINDOW_SECONDS
            ),
            enabled=bool(getattr(schedule, "enabled", True)),
            overlap_policy=OverlapPolicy.SKIP,
            last_fired_at=getattr(schedule, "last_run", None),
            created_at=getattr(schedule, "created_at", None) or _EPOCH,
            actor_principal_id=str(getattr(schedule, "user_id", "") or "") or None,
        )

    @staticmethod
    def _canonical_container() -> Any:
        """Return the wired core Container, or None in standalone/demo tests."""
        try:
            from services.engine import get_engine

            engine = get_engine()
            return getattr(getattr(engine, "_agent_port", None), "container", None)
        except Exception:  # pragma: no cover - engine unavailable in isolation
            return None

    @staticmethod
    def _canonical_store() -> Any:
        """The Container's ScheduleStore, or None when there is no bridge."""
        container = _ScheduleRunner._canonical_container()
        return getattr(container, "schedule_store", None) if container is not None else None

    @staticmethod
    def _canonical_admitter(container: Any) -> ScheduleRunAdmitter | None:
        """Read the Container-owned schedule admission boundary.

        The Container constructs this seam once so every producer shares the
        same admission authority and its store dependencies. Reconstructing an
        admitter here would let the scheduler silently invent a second
        authority, especially when the configured seam is absent.
        """
        if container is None:
            return None
        return getattr(container, "schedule_admitter", None)

    async def _canonical_scope(self, schedule: Any, container: Any) -> tuple[str, str]:
        """Resolve real Workspace/Project ownership for a Hive schedule.

        The current product surface has no per-schedule Project selector, so a
        schedule defaults to Hive's configured Workspace and that Workspace's
        canonical Root Project — the same rule ordinary task admission uses.
        Future rows may carry explicit ``workspace_id``/``project_id`` fields;
        when present they are honored rather than overwritten.
        """
        from config import get_settings

        actor = str(
            getattr(schedule, "actor_principal_id", "") or getattr(schedule, "user_id", "") or ""
        ).strip()
        if not actor:
            # A schedule whose actor cannot be determined must not fire at
            # all (#1201): admission would stamp the Run with no principal,
            # exactly the None-actor default this surface exists to make
            # impossible.
            raise ValueError("schedule has no actor principal")
        workspace_id = str(
            getattr(schedule, "workspace_id", "") or get_settings().hive_default_workspace_id
        )
        # Membership is re-checked at every fire (#1201): persistence is not
        # an authority grant, so a schedule whose actor has since left the
        # Workspace loses eligibility here rather than at read time alone.
        workspace_store = getattr(container, "workspace_store", None)
        if workspace_store is not None:
            workspace = await workspace_store.get(workspace_id)
            membership = (
                await workspace_store.get_membership(workspace_id, user_id=actor)
                if workspace is not None
                else None
            )
            if workspace is None or membership is None:
                raise ValueError("schedule actor is no longer a Workspace member")
            # Archiving is a presentation-state flip, so the canonical
            # Workspace and memberships above stay intact (#1201). Recheck
            # the same presentation boundary the interactive DAG scope
            # enforces so an archived Workspace admits no automatic fires.
            from services import workspace_authority

            presentation = workspace_authority.presentation_store().get(workspace_id)
            if presentation is not None and presentation.active is False:
                raise ValueError("schedule Workspace is archived (inactive)")

        explicit_project = str(getattr(schedule, "project_id", "") or "")
        if explicit_project:
            project = await container.project_scope_store.get(explicit_project)
            if project is None:
                raise ValueError(f"schedule names unknown Project {explicit_project!r}")
            if project.workspace_id != workspace_id:
                raise ValueError("schedule Project does not belong to its Workspace")
            return workspace_id, explicit_project

        root = await container.project_scope_store.root_for_workspace(workspace_id)
        return workspace_id, root.project_id

    async def _pause_lost_scope(
        self,
        sid: str,
        definition: Schedule | None,
        container: Any,
        exc: ValueError,
    ) -> bool:
        """Persist a visible pause when firing lost membership or project access.

        Archived Workspaces stay enabled: reactivation resumes the owed
        occurrence. Other scope refusals used to raise before admission, which
        left the schedule enabled and retried forever.
        """
        message = str(exc)
        reason = _SCOPE_PAUSE_REASONS.get(message)
        if reason is None and message.startswith("schedule names unknown Project "):
            reason = "project access lost"
        if reason is None:
            return False
        stored = await container.schedule_store.get(sid)
        target = stored if stored is not None else definition
        if target is None:
            return False
        paused = await container.schedule_store.put(
            target.model_copy(
                update={
                    "enabled": False,
                    "pause_reason": reason,
                    "updated_at": datetime.now(UTC),
                }
            )
        )
        logger.warning("Schedule %s paused: %s (%s)", sid, reason, message)
        self._project_cursor(sid, paused)
        return True

    async def _prime_template(self, definition: Schedule, container: Any) -> None:
        """Persist the current Hive DAG descriptor as a canonical GraphTemplate.

        Reads always come from the template store afterwards.  The in-process
        registry is only a migration source for a descriptor that has not been
        written there yet; after that, a restart with an empty registry does not
        erase the scheduled target.
        """
        template_store = container.template_store
        existing = await template_store.get(
            definition.graph_template_id, version=definition.template_version
        )

        from maistro.graph.template_adapter import descriptor_to_template
        from maistro.graph.templates import template_usable_in
        from services.dag_agents import get_registry

        if existing is not None and template_usable_in(existing, definition.workspace_id):
            # A persisted template this Workspace may already fire does not
            # need the in-process registry. A restart with an empty registry
            # must keep firing that stored target.
            return
        descriptor = get_registry().get(definition.graph_template_id)
        if existing is not None:
            # A bundled seed written before templates carried `shared` is still
            # the same built-in graph. Promote that stored row when its content
            # matches the registry descriptor, so this other Workspace can fire
            # it. A private template with different content stays private.
            if (
                descriptor is not None
                and existing.content_hash
                == descriptor_to_template(
                    descriptor, workspace_id=definition.workspace_id, shared=True
                ).content_hash
            ):
                await template_store.mark_shared(existing.template_id, existing.version)
            return
        if descriptor is None:
            # ScheduleRunAdmitter will return the precise GraphTemplateNotFound
            # failure and, critically, leave the occurrence owed.
            return
        await template_store.put(
            descriptor_to_template(descriptor, workspace_id=definition.workspace_id, shared=True)
        )

    async def _definition_for(
        self,
        sid: str,
        schedule: Any,
        *,
        store: Any,
        scope: tuple[str, str] | None = None,
    ) -> Schedule | None:
        """Return the editable definition with the durable cursor overlaid.

        The canonical store is the definition authority (#2467): when a row
        already exists there it is returned as stored, and the Hive-derived
        ``definition`` is only ever a first put for a row canonical has never
        seen. The overlay is the store's own: a row returned as stored
        carries what is on disk *after* the last write, not what a read
        before it saw — a fire that landed between a read-then-put's halves
        used to be written back over by the stale copy (Codex, #1199), and a
        put from the Hive row itself would have overwritten a newer
        canonical definition the projection had not caught up with (#2467).
        """
        definition = self._as_definition(sid, schedule)
        if definition is None:
            return None
        if scope is not None:
            definition = definition.model_copy(
                update={"workspace_id": scope[0], "project_id": scope[1]}
            )
        if store is None:
            return definition
        stored: Schedule | None = await store.get(sid)
        if stored is not None:
            # A canonical row already exists, so it is the authority (#2467):
            # the Hive projection may be behind a crash — an acknowledged
            # disable, rename, or delete that landed canonically before the
            # row caught up — and re-putting the row-derived definition here
            # would revert exactly that commit, the same resurrection the
            # startup reconciliation exists to stop. Put only the first
            # definition a never-canonicalized row produces.
            return stored
        return await store.put(definition)

    async def _canonical_active_run(self, definition: Schedule, container: Any) -> bool:
        """Whether the schedule's latest Run is still non-terminal."""
        if not definition.last_run_id:
            return False
        run = await container.run_store.get_run(definition.last_run_id)
        return run is not None and run.status not in TERMINAL_RUN_STATUSES

    @staticmethod
    def _project_cursor(sid: str, recorded: Schedule) -> None:
        """Mirror canonical cursor state onto the legacy Hive response row."""
        import stores

        current = stores.schedules.get(sid)
        if current is None:
            return
        stores.schedules[sid] = current.model_copy(
            update={
                "last_run": recorded.last_fired_at,
                "last_run_id": recorded.last_run_id,
                "next_run": recorded.next_due_at,
                "enabled": recorded.enabled,
                "pause_reason": recorded.pause_reason,
                "updated_at": datetime.now(UTC),
            }
        )

    async def _audit_canonical_admission(
        self,
        sid: str,
        schedule: Schedule,
        admission: Any,
        container: Any,
    ) -> None:
        """Keep the existing Hive audit surface while core owns admission."""
        from routes.audit import log_audit

        for run_id in admission.run_ids:
            run = await container.run_store.get_run(run_id)
            provenance = dict(run.provenance) if run is not None else {}
            # GraphSnapshot is an immutable envelope (extra="forbid") that
            # carries the definition as JSON; the durable template identity
            # lives on the materialized Graph, not on the snapshot itself.
            template = run.graph.materialize().source_template if run is not None else None
            log_audit(
                "schedule_fire",
                "system",
                target=sid,
                detail={
                    "name": schedule.name,
                    "scheduled_for": provenance.get("scheduled_for"),
                    "catchup": provenance.get("catchup", False),
                },
            )
            log_audit(
                "schedule_run",
                "system",
                target=sid,
                detail={
                    "dag_id": (
                        template.template_id if template is not None else schedule.graph_template_id
                    ),
                    "run_id": run_id,
                    "status": run.status.value if run is not None else "unknown",
                    "template_version": (
                        template.template_version if template is not None else None
                    ),
                },
            )
        for exc in admission.failures:
            log_audit(
                "schedule_run",
                "system",
                target=sid,
                detail={
                    "dag_id": schedule.graph_template_id,
                    "error": type(exc).__name__,
                },
            )

    async def _definition_after_scope(
        self,
        sid: str,
        schedule: Any,
        container: Any,
        loaded: Schedule | None,
    ) -> Schedule | None:
        """Resolve scope, pausing the schedule when membership or project access is gone."""
        if loaded is None:
            try:
                scope = await self._canonical_scope(schedule, container)
            except ValueError as exc:
                if await self._pause_lost_scope(sid, None, container, exc):
                    return None
                raise
            definition = await self._definition_for(
                sid, schedule, store=container.schedule_store, scope=scope
            )
            if definition is None:
                logger.debug("Schedule %s names no mission template; nothing to run", sid)
            return definition
        # The locked definition decides what would run, but persistence is not
        # an authorization grant (#1201): the automatic tick re-runs the same
        # scope resolution the first put went through, so an actor who has
        # since lost Workspace membership loses eligibility on this path too.
        try:
            await self._canonical_scope(loaded, container)
        except ValueError as exc:
            if await self._pause_lost_scope(sid, loaded, container, exc):
                return None
            raise
        return loaded

    async def _evaluate_canonical(
        self,
        sid: str,
        schedule: Any,
        *,
        now: datetime,
        container: Any,
        admitter: ScheduleRunAdmitter,
        loaded: Schedule | None = None,
    ) -> None:
        """Configured Hive path: one canonical scheduler authority.

        ``loaded`` is canonical state re-read under the definition lock after due selection.
        When the tick has one, it is the authority and is not rebuilt from
        the Hive row — that rebuild is what let the product dictionary decide
        a schedule the store had already judged. It is still not an authority
        grant: both branches re-run ``_canonical_scope`` so the membership
        gate (#1201) holds wherever the definition came from.

        The gate, the definition write, and admission share the
        membership-mutation serialization point (Codex P1-2): the eligibility
        check awaits several times before ``create_run``, and revocation does
        not hold the definition lock, so without this a removal could complete
        in that window and still be followed by a Run admitted under the
        revoked principal. Holding the point through admission means a
        revocation either lands before the check (the tick refuses) or waits
        until the Run exists — it can never land in between.
        """
        from services.workspace_authority import hold_hitl_membership_mutation

        async with hold_hitl_membership_mutation():
            definition = await self._definition_after_scope(sid, schedule, container, loaded)
            if definition is None:
                return

            await self._prime_template(definition, container)
            admission = await admitter.admit_due(
                definition,
                now=now,
                active_run=await self._canonical_active_run(definition, container),
            )

        # Operator visibility for the bounded-work contract (#1200): a walk
        # that hit its budget or step bound ended the tick with backlog it
        # never looked at — the due cursor was left alone, so the next tick
        # re-examines it, but an operator watching backlog should see the
        # tick say so rather than read a clean "nothing due". Same for a
        # window the host clamped under the schedule's own. Read through
        # getattr: `ScheduleAdmission` always carries these fields, but a
        # host may surface a narrower admission object.
        if getattr(admission, "enumeration_incomplete", False):
            stopped_at = getattr(admission, "enumeration_stopped_at", None)
            logger.warning(
                "Schedule %s catch-up walk stopped at %s, before now=%s; the backlog past "
                "that point was not examined this tick and is re-examined on the next one",
                sid,
                stopped_at.isoformat() if stopped_at is not None else "its budget",
                now.isoformat(),
            )
        if getattr(admission, "window_clamped", False):
            logger.info(
                "Schedule %s catch-up window %ss is capped at the host bound this tick",
                sid,
                definition.catchup_window_seconds,
            )

        for skipped in admission.skipped:
            logger.info(
                "Schedule %s skipped occurrence %s: %s",
                sid,
                skipped.scheduled_for.isoformat(),
                skipped.reason.value,
            )
        for occurred in admission.already_fired:
            logger.info(
                "Schedule %s occurrence %s was already claimed by another runner",
                sid,
                occurred.isoformat(),
            )
        if admission.active_run_id is not None:
            # A live Run the pointer did not name -- a winner whose ticker died
            # before recording it (#1059). The admitter judged overlap against
            # it and, under CANCEL_OTHER, this is the Run it asked to cancel.
            logger.info(
                "Schedule %s has a live Run %s the cursor did not name (cancel requested: %s)",
                sid,
                admission.active_run_id,
                admission.cancel_active_run,
            )
        for exc in admission.failures:
            logger.warning("Schedule %s admission failed: %s", sid, exc)

        await self._audit_canonical_admission(sid, definition, admission, container)
        recorded = await container.schedule_store.get(sid)
        if recorded is not None:
            self._project_cursor(sid, recorded)

    async def _fire_manual_canonical(
        self,
        sid: str,
        schedule: Any,
        *,
        container: Any,
        admitter: ScheduleRunAdmitter,
        fire_id: str,
        requested_by: str | None = None,
    ) -> str:
        """Configured Hive manual fire: the recurring path's authority, once.

        ``_evaluate_canonical`` derives its occurrences from the cron;
        ``admit_due(manual=True)`` takes the one the caller asked for. Everything else is
        deliberately identical — canonical Workspace/Project scope via
        ``_canonical_scope`` (never the synthetic ``hive:schedule:{id}``
        identities the compatibility path used), the durable ``GraphTemplate``
        (primed from the registry exactly as a tick would prime it), the
        occurrence claim, and a cursor that moves only after the Run exists.
        #1119 retired manual fire from the compatibility path's reach because
        two firing semantics for one persisted schedule is a second execution
        authority, not an API convenience.

        The one identity difference (#1120): the occurrence claimed is
        ``(schedule_id, 'manual:' + fire_id)`` — the caller-stable token — so a
        retried or concurrent double submit carrying the same token reconciles
        to the Run the first call created: the loser is handed the winner's
        receipt, nothing is counted twice, and the reconciliation is durable
        canonical state (it survives restarts, and works across processes).

        Like the tick, the eligibility check through admission shares the
        membership-mutation serialization point (Codex P1-2): a revocation
        cannot complete between ``_canonical_scope`` and the Run write and
        still be followed by a Run stamped with the revoked actor.
        """
        from maistro.scheduling.admission import ScheduleAdmission
        from services.workspace_authority import hold_hitl_membership_mutation

        async with hold_hitl_membership_mutation():
            try:
                scope = await self._canonical_scope(schedule, container)
            except ValueError as exc:
                stored = await container.schedule_store.get(sid)
                if await self._pause_lost_scope(sid, stored, container, exc):
                    raise ScheduleNotFireable(f"schedule {sid} could not be fired: {exc}") from exc
                raise
            definition = await self._definition_for(
                sid, schedule, store=container.schedule_store, scope=scope
            )
            if definition is None:
                raise ScheduleNotFireable(
                    f"schedule {sid} names no mission template, so there is nothing to run"
                )
            # No local `exhausted` pre-check here, deliberately: the admitter asks
            # the occurrence claim before it refuses (#1120), so a retry of the
            # same fire_id reconciles to the winner's Run even when that fire
            # spent the last `max_runs` unit — a refusal ordering in this layer
            # would answer a retried caller "could not be fired" about a Run that
            # demonstrably exists.

            await self._prime_template(definition, container)
            now = datetime.now(UTC)
            try:
                admission = await admitter.admit_due(
                    definition, now=now, manual=True, fire_id=fire_id, requested_by=requested_by
                )
            except GraphTemplateNotFound as exc:
                # The durable template is the authority; the registry was only ever
                # a migration source above. Nothing was created, so the schedule's
                # state is untouched and the caller gets the same refusal the
                # compatibility path gave for an unregistered target (#265).
                self._audit_manual_failure(sid, schedule, "template_not_found")
                raise ScheduleNotFireable(
                    f"schedule {sid} could not create a Run; its target may not be registered"
                ) from exc
            except Exception as exc:
                self._audit_manual_failure(sid, schedule, type(exc).__name__)
                raise ScheduleNotFireable(f"schedule {sid} could not be fired: {exc}") from exc

        if admission.reconciled_run_id is not None:
            # Same logical request, already fired: the documented
            # reconciliation (#1120) is the first call's receipt — no second
            # Run, no second count against max_runs, and the caller's retry is
            # answered with the winner's Run rather than a refusal.
            winner_id = admission.reconciled_run_id
            logger.info(
                "Schedule %s manual fire %s reconciled to existing Run %s",
                sid,
                fire_id,
                winner_id,
            )
            # The winner's disable may live only in the durable row (its own
            # projection answered a different process), so the loser's receipt
            # reads the store — the authority — rather than assume the fire
            # left the schedule enabled.
            recorded = await container.schedule_store.get(sid)
            self._project_manual_receipt(
                sid, now, winner_id, exhausted=recorded is not None and not recorded.enabled
            )
            await self._consume_promptly(container)
            # ``str()`` because the admission crosses back from duck-typed
            # Container land into typed Hive code: re-assert the receipt at
            # the boundary rather than trust it as ``Any``.
            return str(winner_id)
        for occurred in admission.already_fired:
            # A duplicate claim whose winner could not be resolved — the claim
            # exists, so treating it as free would double-fire the request.
            raise ScheduleNotFireable(
                f"schedule {sid} occurrence at {occurred.isoformat()} was already "
                "claimed by another admission"
            )
        if not admission.run_ids:
            raise ScheduleNotFireable(
                f"schedule {sid} could not create a Run; its target may not be registered"
            )

        await self._audit_canonical_admission(
            sid,
            definition,
            ScheduleAdmission(run_ids=admission.run_ids),
            container,
        )
        recorded = await container.schedule_store.get(sid)
        if recorded is not None:
            self._project_cursor(sid, recorded)
        # The admitter moved `last_run_id` and the count, never the recurrence
        # cursor (`last_fired_at`/`next_due_at`), so `_project_cursor` above
        # mirrors a `last_run` the hand fire never touched. Project the fire's
        # own receipt — the moment it was asked for — without moving the cron's
        # fields, exactly as a manual occurrence should read (#1120).
        self._project_manual_receipt(sid, now, admission.run_ids[-1], exhausted=admission.disabled)
        # The immediate UX a manual fire promises is prompt *consumption* of the
        # admitted Run, never a bypass of admission (#1120): best-effort, since
        # an unconsumed QUEUED Run is durable, recoverable canonical state.
        await self._consume_promptly(container)
        return admission.run_ids[-1]

    @staticmethod
    def _audit_manual_failure(sid: str, schedule: Any, error: str) -> None:
        """Audit a refused manual fire without touching any schedule state."""
        from routes.audit import log_audit

        log_audit(
            "schedule_run",
            "system",
            target=sid,
            detail={"dag_id": str(schedule.mission_template_id), "error": error},
        )

    @staticmethod
    def _project_manual_receipt(
        sid: str,
        requested_at: datetime,
        run_id: str,
        *,
        exhausted: bool,
    ) -> None:
        """Mirror a manual fire's receipt onto the legacy Hive response row.

        Same projection `_record_fire` performs, minus the cursor fields a
        manual fire does not own (`next_run` reflects the cron, not the hand
        fire, unless exhaustion just cleared it).
        """
        import stores

        current = stores.schedules.get(sid)
        if current is None:
            return
        update: dict[str, Any] = {
            "last_run": requested_at,
            "last_run_id": run_id,
            "updated_at": datetime.now(UTC),
        }
        if exhausted:
            update["enabled"] = False
            update["next_run"] = None
        stores.schedules[sid] = current.model_copy(update=update)

    @staticmethod
    async def _consume_promptly(container: Any) -> None:
        """Nudge the canonical consumer so the admitted Run starts now.

        The immediate UX a manual fire promises is kept by prompt *consumption*
        of the admitted Run, never by bypassing admission (#1120).
        `execute_admitted_runs` is the same operator-scheduled tick (ADR-019)
        that consumes recurring admissions; a hand fire merely asks it to run
        once, now.  Best-effort by design: if consumption cannot proceed (no
        claim capability wired, executor construction failure), the Run stays
        QUEUED — durable, visible, recoverable canonical state, the same
        posture a recurring admission has between ticks — and the caller still
        holds its receipt.
        """
        tick = getattr(container, "execute_admitted_runs", None)
        if tick is None:
            return
        try:
            await tick()
        except Exception as exc:
            logger.warning(
                "Schedule manual fire's prompt consumption deferred to the next tick: %s", exc
            )

    async def _evaluate_schedule(self, sid: str, schedule: Any, *, now: datetime) -> None:
        container = self._canonical_container()
        admitter = self._canonical_admitter(container)
        if container is not None:
            if admitter is None:
                raise ScheduleAdmissionUnavailable(
                    "configured Container is missing its run/template/schedule store wiring; "
                    "canonical schedule admission is unavailable"
                )
            import stores

            # The tick's snapshot may predate a route edit or delete; under the
            # definition lock the current row decides, so a stale copy cannot
            # re-enable or resurrect the canonical definition.
            async with definition_lock(sid):
                current = stores.schedules.get(sid)
                if current is None or not getattr(current, "enabled", False):
                    return
                await self._evaluate_canonical(
                    sid,
                    current,
                    now=now,
                    container=container,
                    admitter=admitter,
                )
            return

        # Standalone/demo compatibility path. Production must never reach this
        # when the core bridge is configured; it exists so a scheduler unit can
        # still be exercised without constructing the entire Container.
        # Manual fire does *not* share this branch: `fire_now` fails closed on
        # a configured-but-unwired Container, because unlike the tick — which
        # can simply wait for the next one — a manual fire is a caller holding
        # a request that must either become a canonical Run or say why not.
        # Rows created by the scoped API still retain the same revocation gate
        # even when this process has no embedded core bridge (#1201), held —
        # like the canonical paths — across the gate, the definition write, and
        # the Run creation, so a completed revocation cannot be followed by a
        # newly admitted Run (Codex P1-2).
        from services.workspace_authority import hold_hitl_membership_mutation

        scoped_workspace = str(getattr(schedule, "workspace_id", "") or "").strip()
        scoped_actor = str(
            getattr(schedule, "actor_principal_id", "") or getattr(schedule, "user_id", "") or ""
        ).strip()
        async with hold_hitl_membership_mutation():
            if scoped_workspace:
                from services.workspace_authority import is_member

                if not scoped_actor or not await is_member(scoped_actor, scoped_workspace):
                    logger.info("Schedule %s is no longer eligible for its Workspace", sid)
                    return
            store = self._canonical_store()
            definition = await self._definition_for(sid, schedule, store=store)
            if definition is None:
                logger.debug("Schedule %s names no mission template; nothing to run", sid)
                return
            decision = evaluate(definition, now=now, active_run=sid in self._in_flight)

            for skipped in decision.skipped:
                logger.info(
                    "Schedule %s skipped occurrence %s: %s",
                    sid,
                    skipped.scheduled_for.isoformat(),
                    skipped.reason.value,
                )

            last_index = len(decision.fires) - 1
            for fire_index, fire in enumerate(decision.fires):
                self._in_flight.add(sid)
                try:
                    run_id = await self._fire_schedule(
                        sid, schedule, scheduled_for=fire.scheduled_for, catchup=fire.catchup
                    )
                finally:
                    self._in_flight.discard(sid)
                if run_id is None:
                    return
                await self._record_fire(
                    sid,
                    schedule,
                    definition,
                    store=store,
                    fire=fire,
                    run_id=run_id,
                    exhausted=decision.exhausted and fire_index == last_index,
                )

    async def _record_fire(
        self,
        sid: str,
        schedule: Any,
        definition: Schedule,
        *,
        store: Any,
        fire: Any,
        run_id: str,
        exhausted: bool = False,
    ) -> None:
        """Compatibility cursor advance; configured Hive uses the admitter."""
        import stores

        fired_at = fire.scheduled_for
        next_due_at = definition.next_fire_after(fired_at)
        if store is not None:
            await store.record_fire(
                sid,
                fired_at=fired_at,
                run_id=run_id,
                next_due_at=next_due_at,
                disable=exhausted,
            )
        current = stores.schedules.get(sid)
        if current is not None:
            update: dict[str, Any] = {
                "last_run": fired_at,
                "last_run_id": run_id,
                "next_run": next_due_at,
                "updated_at": datetime.now(UTC),
            }
            if exhausted:
                update["enabled"] = False
                update["next_run"] = None
            stores.schedules[sid] = current.model_copy(update=update)
        if exhausted:
            logger.info(
                "Schedule %s reached max_runs (%s) and is now disabled",
                sid,
                definition.max_runs,
            )
        logger.info("Schedule %s fired: %s (run %s)", sid, schedule.name, run_id)

    async def _fire_schedule(
        self,
        sid: str,
        schedule: Any,
        *,
        scheduled_for: datetime | None = None,
        catchup: bool = False,
        request_id: str | None = None,
        requester_id: str | None = None,
    ) -> str | None:
        """Compatibility immediate execution path, standalone/demo contexts only.

        ``fire_now`` routes configured production through
        ``_fire_manual_canonical`` and refuses a half-wired Container outright;
        this method stays reachable from the tick's no-Container branch and
        from the tests that exercise it without a Container.

        Even here the Run stays inside the row's own scope and names every
        provenance principal (#1201): the schedule's actor is the authority
        consumed, the scheduler is a service distinct from that actor, and a
        manual fire additionally names the principal that asked for it.
        """
        t = datetime.now(UTC)

        template_id = schedule.mission_template_id
        if not template_id:
            return None

        from routes.audit import log_audit

        log_audit(
            "schedule_fire",
            "system",
            target=sid,
            detail={
                "name": schedule.name,
                "scheduled_for": canonical_occurrence_instant(scheduled_for or t),
                "catchup": catchup,
            },
        )

        from services.dag_agents import get_registry, run_registered_dag

        if get_registry().get(str(template_id)) is None:
            logger.warning(
                "Schedule %s targets mission template %s, which is not registered; no Run was created.",
                sid,
                template_id,
            )
            log_audit(
                "schedule_run",
                "system",
                target=sid,
                detail={"dag_id": str(template_id), "error": "template_not_registered"},
            )
            return None

        # Real scope when the row carries one (#1201); the synthetic identity
        # remains the fallback for scopeless legacy rows only.
        scope_workspace_id = str(getattr(schedule, "workspace_id", "") or f"hive:schedule:{sid}")
        scope_project_id = str(getattr(schedule, "project_id", "") or scope_workspace_id)
        user_id = (
            str(
                getattr(schedule, "actor_principal_id", "")
                or getattr(schedule, "user_id", "")
                or ""
            )
            or None
        )
        try:
            # Always a clean slate (#1063): this path shares an event loop
            # with whatever else is running (the tick loop) and cannot tell a
            # trustworthy caller-supplied id from a stray one some unrelated
            # Attempt left bound on the same tick just by looking at ambient
            # context. `fire_now()` -- the one caller with a real HTTP
            # request behind it -- passes its own id explicitly instead;
            # a caller that passes none (the tick loop) gets a fresh root.
            with detached_execution_context():
                effective_request_id = request_id or uuid.uuid4().hex[:12]
                with bind_execution_context(request_id=effective_request_id):
                    graph, record = await run_registered_dag(
                        str(template_id),
                        workspace_id=scope_workspace_id,
                        project_id=scope_project_id,
                        user_id=user_id,
                        provenance={
                            "admission_source": "schedule",
                            "schedule_id": sid,
                            "schedule_name": schedule.name,
                            # The instant in UTC (#850): this provenance forms
                            # the occurrence claim the run stores compare as
                            # text, and a wall-clock rendering would change
                            # identity with the schedule's timezone.
                            "scheduled_for": canonical_occurrence_instant(scheduled_for or t),
                            "catchup": catchup,
                            "request_id": effective_request_id,
                            # The background service that fired this is not
                            # the principal whose authority it consumed
                            # (#1201): both facts are on the Run, distinct.
                            "scheduler_service_id": "hive-scheduler",
                            **(
                                {"manual_requesting_principal_id": requester_id}
                                if requester_id
                                else {}
                            ),
                        },
                    )
        except Exception as exc:
            logger.warning("Schedule %s run failed: %s", sid, exc)
            log_audit(
                "schedule_run",
                "system",
                target=sid,
                detail={"dag_id": str(template_id), "error": type(exc).__name__},
            )
            return None

        provenance = graph.source_template
        log_audit(
            "schedule_run",
            "system",
            target=sid,
            detail={
                "dag_id": str(template_id),
                "run_id": record.run.run_id,
                "status": str(record.run.status.value),
                "template_version": provenance.template_version if provenance else None,
            },
        )
        return str(record.run.run_id)
