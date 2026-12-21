"""Durable wait/wake registry for deduplicated prerequisites (#3104).

When two workers need the same scoped prerequisite, the dedupe layer
(:mod:`maistro.backlog.prerequisites`) admits one claim and one canonical
admission. Everyone else — and the leader itself — needs to be *woken* when
the prerequisite lands, holding evidence recorded exactly once and delivered
to every waiter. This module is that registry: the durable record that a
waiter exists, and the wake it will consume.

The contract has three safety properties, each one an acceptance line of
#3104:

- **Shared evidence.** One ``wake_item`` call fans out to every open wait on
  the item, and every woken wait cites the *same* evidence refs — the two
  wakes reference one verified artifact, not two copies of prose about it.
- **Stale actors are fenced.** Only the waiter that declared a wait may
  consume its wake; a stale actor is refused, never served.
- **Superseded Goal updates are fenced.** A wait records the Goal revision it
  was declared under, and a wake delivers only evidence produced under that
  exact revision. Anything else transitions the wait to ``fenced`` — the
  waiter re-declares against the Goal that actually moved, rather than
  resuming work a newer Goal revision already superseded.

Waits and wakes are durable rows (in-memory reference here; SQLite and
PostgreSQL twins beside this file), so a worker that dies before its wake is
delivered still finds it after restart — death between admission and wake
delivery loses coordination state, not the wake.

This module owns no scheduling: it records who waits and what woke them. The
canonical execution model ``Goal -> Graph -> Run -> NodeRun -> Attempt`` is
untouched; nothing here creates, leases, or drives Runs.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: The provenance source stamped on waits this registry files.
PREREQ_GATE_SOURCE = "maistro.backlog.prereq_gate"

PrereqWaitStatus = Literal["open", "woken", "fenced", "consumed"]


class PrereqWait(BaseModel):
    """One waiter's durable record on one prerequisite item.

    ``goal_revision`` is the revision the waiter declared under; wakes only
    deliver evidence recorded under that exact revision (the superseded-Goal
    fence). ``evidence_refs`` are populated at wake time and are identical
    for every wait woken by one ``wake_item`` call.
    """

    model_config = ConfigDict(extra="forbid")

    wait_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    workspace_id: str
    item_id: str
    waiter: str
    goal_id: str
    goal_revision: int = Field(ge=1)
    subject: str
    status: PrereqWaitStatus = "open"
    evidence_refs: tuple[str, ...] = ()
    declared_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    woken_at: datetime | None = None
    consumed_at: datetime | None = None

    def __init__(self, **data: object) -> None:
        super().__init__(**data)
        # Field-level and cross-field invariants, enforced on every
        # construction path (``PrereqWait(...)`` and ``model_validate`` both
        # route here). Kept out of a ``model_validator`` so the invariant lives
        # in code every construction executes, not in a hook a reader can
        # overlook.
        for name in ("declared_at", "woken_at", "consumed_at"):
            value = getattr(self, name)
            if value is not None and value.tzinfo is None:
                object.__setattr__(self, name, value.replace(tzinfo=UTC))
        if self.status in ("open", "fenced") and self.evidence_refs:
            raise ValueError(
                f"a {self.status} wait carries no evidence; evidence arrives with the wake"
            )
        if self.status in ("woken", "consumed") and not self.evidence_refs:
            raise ValueError(f"a {self.status} wait carries the evidence its wake delivered")
        if self.status in ("open", "fenced") and (
            self.woken_at is not None or self.consumed_at is not None
        ):
            raise ValueError(f"a {self.status} wait has no wake or consumption timestamp")
        if self.status == "woken" and (self.woken_at is None or self.consumed_at is not None):
            raise ValueError("a woken wait has a wake timestamp and no consumption timestamp")
        if self.status == "consumed" and (self.woken_at is None or self.consumed_at is None):
            raise ValueError("a consumed wait has both wake and consumption timestamps")

    @field_validator("workspace_id", "item_id", "waiter", "goal_id", "subject")
    @classmethod
    def _require_non_blank_identity(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value


class PrereqWaitError(RuntimeError):
    """The registry was asked for something it cannot do or may not do."""


class PrereqWaitNotFound(PrereqWaitError, KeyError):
    """No wait exists under the referenced id."""


class StaleWaiterRefused(PrereqWaitError):
    """A wake was consumed by an actor that did not declare the wait.

    The fence keeps a stale actor from consuming (and thereby hiding) a wake
    addressed to the waiter that still needs it.
    """

    def __init__(self, wait_id: str, waiter: str, actor: str) -> None:
        super().__init__(
            f"wait {wait_id} belongs to waiter {waiter!r}; actor {actor!r} is stale and "
            "may not consume it"
        )
        self.wait_id = wait_id
        self.waiter = waiter
        self.actor = actor


class WakeAlreadyDelivered(PrereqWaitError):
    """A producer re-announced a landing that was already delivered.

    The first landed announcement is authoritative; a retry (a crashed
    producer's duplicate wake) is refused rather than re-delivered, so one
    landing cannot wake the same waiter twice with different evidence.
    """

    def __init__(self, item_id: str, wait_id: str) -> None:
        super().__init__(
            f"wait {wait_id} on item {item_id} was already woken; the first landed "
            "announcement is authoritative and a retry delivers nothing"
        )
        self.item_id = item_id
        self.wait_id = wait_id


class SupersededGoalFenced(PrereqWaitError):
    """The wake's Goal revision does not match what the wait declared.

    Raised only when *every* wait on the item was fenced by the revision — a
    fan-out that woke nobody is a failed landing for the producer, not a
    silent one.
    """

    def __init__(self, item_id: str, goal_revision: int, fenced: tuple[str, ...]) -> None:
        super().__init__(
            f"wake on item {item_id} under goal revision {goal_revision} fenced every wait "
            f"({', '.join(fenced)}): the waits were declared under a different Goal revision, "
            "so the update is superseded for them"
        )
        self.item_id = item_id
        self.goal_revision = goal_revision
        self.fenced = fenced


class WakeFanout(BaseModel):
    """What one ``wake_item`` call did, item by item."""

    model_config = ConfigDict(extra="forbid")

    item_id: str
    evidence_refs: tuple[str, ...]
    woken: tuple[str, ...] = ()
    fenced: tuple[str, ...] = ()

    @field_validator("item_id")
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value


@runtime_checkable
class PrereqGateStore(Protocol):
    """The one wait/wake contract every backend implements.

    The in-memory reference below defines it; the SQLite and PostgreSQL twins
    beside this file are read against the same conformance suite.
    """

    async def declare_wait(
        self,
        *,
        workspace_id: str,
        item_id: str,
        waiter: str,
        goal_id: str,
        goal_revision: int,
        subject: str,
        wait_id: str | None = None,
        at: datetime | None = None,
    ) -> PrereqWait:
        """Record (or return the existing pending) wait of one waiter on an item.

        A waiter's pending wait is one that is still open or whose wake is
        woken but not yet consumed; redeclaring returns it instead of forking
        a second wake. A consumed or fenced wait no longer pends, so a
        redeclare after one of those starts a new wait.
        """
        ...

    async def wake_item(
        self,
        item_id: str,
        *,
        evidence_refs: tuple[str, ...],
        goal_revision: int,
        actor: str,
        at: datetime | None = None,
    ) -> WakeFanout:
        """Fan one landing out to every open wait on the item.

        All woken waits cite the same ``evidence_refs``. Waits declared under
        a different ``goal_revision`` are fenced, never woken. Waking an
        already-woken wait is refused (:class:`WakeAlreadyDelivered`) — the
        first landing is authoritative.
        """
        ...

    async def consume_wake(
        self, wait_id: str, *, waiter: str, at: datetime | None = None
    ) -> PrereqWait:
        """Consume one wake; only its own waiter may do that."""
        ...

    async def wait(self, wait_id: str) -> PrereqWait | None: ...

    async def waits_for_item(self, item_id: str) -> list[PrereqWait]: ...

    async def open_wait(self, item_id: str, waiter: str) -> PrereqWait | None: ...


class InMemoryPrereqGate:
    """The reference. The other two stores are read against it.

    Check-then-set transitions run with no ``await`` between, which is what
    the single event loop turns into atomicity; the durable twins do it in
    one transaction (SQLite ``BEGIN IMMEDIATE``, PostgreSQL ``SELECT ...
    FOR UPDATE``).
    """

    def __init__(self) -> None:
        self._waits: dict[str, PrereqWait] = {}
        self._lock = asyncio.Lock()

    async def declare_wait(
        self,
        *,
        workspace_id: str,
        item_id: str,
        waiter: str,
        goal_id: str,
        goal_revision: int,
        subject: str,
        wait_id: str | None = None,
        at: datetime | None = None,
    ) -> PrereqWait:
        async with self._lock:
            now = at if at is not None else datetime.now(UTC)
            existing = self._pending(item_id, waiter)
            if existing is not None:
                for field, value in (
                    ("goal_id", goal_id),
                    ("goal_revision", goal_revision),
                    ("subject", subject),
                ):
                    if getattr(existing, field) != value:
                        raise PrereqWaitError(
                            f"waiter {waiter!r} already holds a pending wait on item {item_id} "
                            f"declared under {field}={getattr(existing, field)!r}; redeclaring "
                            f"it under {field}={value!r} would fork one waiter's wait"
                        )
                return existing.model_copy(deep=True)
            wait = PrereqWait(
                workspace_id=workspace_id,
                item_id=item_id,
                waiter=waiter,
                goal_id=goal_id,
                goal_revision=goal_revision,
                subject=subject,
                **{"wait_id": wait_id} if wait_id is not None else {},
                declared_at=now,
            )
            if any(w.wait_id == wait.wait_id for w in self._waits.values()):
                raise PrereqWaitError(f"wait id {wait.wait_id!r} already exists")
            self._waits[wait.wait_id] = wait
            return wait.model_copy(deep=True)

    async def wake_item(
        self,
        item_id: str,
        *,
        evidence_refs: tuple[str, ...],
        goal_revision: int,
        actor: str,
        at: datetime | None = None,
    ) -> WakeFanout:
        if not actor.strip():
            raise PrereqWaitError("wake actor must be a non-empty string")
        if not evidence_refs:
            raise PrereqWaitError(
                "a wake delivers evidence; waking with no evidence refs would claim a "
                "verified artifact that does not exist"
            )
        async with self._lock:
            now = at if at is not None else datetime.now(UTC)
            woken: list[str] = []
            fenced: list[str] = []
            for wait in list(self._waits.values()):
                if wait.item_id != item_id:
                    continue
                if wait.status != "open":
                    raise WakeAlreadyDelivered(item_id, wait.wait_id)
                if wait.goal_revision != goal_revision:
                    fenced_wait = wait.model_copy(
                        update={"status": "fenced"},
                    )
                    fenced_wait = PrereqWait.model_validate(fenced_wait.model_dump())
                    self._waits[wait.wait_id] = fenced_wait
                    fenced.append(fenced_wait.wait_id)
                    continue
                woken_wait = PrereqWait.model_validate(
                    wait.model_dump()
                    | {
                        "status": "woken",
                        "evidence_refs": tuple(evidence_refs),
                        "woken_at": now,
                    }
                )
                self._waits[wait.wait_id] = woken_wait
                woken.append(woken_wait.wait_id)
            fanout = WakeFanout(
                item_id=item_id,
                evidence_refs=tuple(evidence_refs),
                woken=tuple(woken),
                fenced=tuple(fenced),
            )
            if not woken and fenced:
                raise SupersededGoalFenced(item_id, goal_revision, fanout.fenced)
            return fanout

    async def consume_wake(
        self, wait_id: str, *, waiter: str, at: datetime | None = None
    ) -> PrereqWait:
        async with self._lock:
            wait = self._waits.get(wait_id)
            if wait is None:
                raise PrereqWaitNotFound(wait_id)
            if wait.waiter != waiter:
                raise StaleWaiterRefused(wait_id, wait.waiter, waiter)
            if wait.status != "woken":
                raise PrereqWaitError(
                    f"wait {wait_id} is {wait.status}; only a woken wake can be consumed"
                )
            now = at if at is not None else datetime.now(UTC)
            consumed = PrereqWait.model_validate(
                wait.model_dump() | {"status": "consumed", "consumed_at": now}
            )
            self._waits[wait.wait_id] = consumed
            return consumed.model_copy(deep=True)

    async def wait(self, wait_id: str) -> PrereqWait | None:
        found = self._waits.get(wait_id)
        return found.model_copy(deep=True) if found is not None else None

    async def waits_for_item(self, item_id: str) -> list[PrereqWait]:
        return [w.model_copy(deep=True) for w in self._waits.values() if w.item_id == item_id]

    async def open_wait(self, item_id: str, waiter: str) -> PrereqWait | None:
        found = self._open(item_id, waiter)
        return found.model_copy(deep=True) if found is not None else None

    def _open(self, item_id: str, waiter: str) -> PrereqWait | None:
        for wait in self._waits.values():
            if wait.item_id == item_id and wait.waiter == waiter and wait.status == "open":
                return wait
        return None

    def _pending(self, item_id: str, waiter: str) -> PrereqWait | None:
        """The waiter's still-pending wait: open, or woken but not yet consumed."""
        for wait in self._waits.values():
            if (
                wait.item_id == item_id
                and wait.waiter == waiter
                and wait.status in ("open", "woken")
            ):
                return wait
        return None


__all__ = [
    "PREREQ_GATE_SOURCE",
    "InMemoryPrereqGate",
    "PrereqGateStore",
    "PrereqWait",
    "PrereqWaitError",
    "PrereqWaitNotFound",
    "PrereqWaitStatus",
    "StaleWaiterRefused",
    "SupersededGoalFenced",
    "WakeAlreadyDelivered",
    "WakeFanout",
]
