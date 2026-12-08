"""Durable SQLite entitlement allocation/authorization for trial & promotional policies (#2715).

This store allocates entitlements and answers authorization; it never enforces
a limit and never records spend. Elevated limits travel to the canonical
Invocation-quota store via :func:`maistro.quota.entitlements.budgets_for_grant`,
and credit settlement stays with the CoinLedger (ADR-100826-c0e1) — so no
second commercial authority exists here.

Concurrency contract, following :class:`SqliteInvocationQuota`: every
transaction runs on its own connection under ``BEGIN IMMEDIATE`` on one shared
database file, so concurrent signups serialize before either can observe the
other; the one-trial-per-subject partial unique index is the durable backstop.
No in-memory state participates in the idempotency decision, so retries after
a crash see exactly what a concurrent signup sees. Clock is sampled after
acquiring the write lock, so a queued admission cannot allocate into a window
the caller did not intend.

Authorization re-derives liveness from immutable timestamps and terminal
lifecycle fields at read time; the ``expire_due`` sweeper is bookkeeping only
and is never a precondition for expiry to bite.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TypeVar

from maistro.quota.entitlements import (
    ElevatedLimit,
    EntitlementDecision,
    EntitlementEvidenceConflict,
    EntitlementGrant,
    EntitlementPolicy,
    GrantReceipt,
)
from maistro.quota.invocation_quota import require_identifier

T = TypeVar("T")

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS entitlement_policies (
        policy_id TEXT PRIMARY KEY,
        definition TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS entitlement_grants (
        grant_id TEXT PRIMARY KEY,
        subject_id TEXT NOT NULL,
        policy_id TEXT NOT NULL REFERENCES entitlement_policies(policy_id),
        kind TEXT NOT NULL CHECK (kind IN ('trial', 'promotional')),
        state TEXT NOT NULL
            CHECK (state IN ('allocated', 'expired', 'superseded', 'cancelled')),
        allocation_key TEXT NOT NULL UNIQUE,
        starts_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        credits_microchips INTEGER NOT NULL CHECK (credits_microchips >= 0),
        elevated_limits TEXT NOT NULL,
        source_decision TEXT NOT NULL,
        superseded_by TEXT NOT NULL DEFAULT '',
        decided_at INTEGER NOT NULL DEFAULT 0,
        CHECK (expires_at > starts_at)
    )""",
    # One trial per subject, ever, regardless of policy version or retry key:
    # the durable guarantee behind "concurrent signup and retry cannot
    # duplicate trial" (#2715).
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_entitlement_one_trial_per_subject
        ON entitlement_grants(subject_id) WHERE kind = 'trial'""",
    """CREATE INDEX IF NOT EXISTS idx_entitlement_grants_subject
        ON entitlement_grants(subject_id)""",
)

#: Reads name every column explicitly, so a row is a plain mapping built with
#: ``zip`` — one canonical spelling of "what a grant row means" for every query.
_GRANT_COLUMNS: tuple[str, ...] = (
    "grant_id",
    "subject_id",
    "policy_id",
    "kind",
    "state",
    "allocation_key",
    "starts_at",
    "expires_at",
    "credits_microchips",
    "elevated_limits",
    "source_decision",
    "superseded_by",
    "decided_at",
)

_GRANT_SELECT = ", ".join(_GRANT_COLUMNS)

#: Allocation writes the allocation-time facts; ``superseded_by``/``decided_at``
#: carry their defaults until a lifecycle transition records who ended it.
_GRANT_INSERT = ", ".join(_GRANT_COLUMNS[:11])


# Static SQL statements only — every user value travels as a bound parameter,
# so no statement is assembled from runtime data (bandit B608 hygiene).
_SELECT_GRANT_BY_ALLOCATION = (
    f"SELECT {_GRANT_SELECT} FROM entitlement_grants WHERE allocation_key = ?"
)
_SELECT_TRIAL_GRANTS = (
    f"SELECT {_GRANT_SELECT} FROM entitlement_grants WHERE subject_id = ? AND kind = 'trial'"
)
_INSERT_GRANT = (
    f"INSERT INTO entitlement_grants ({_GRANT_INSERT}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
_SELECT_GRANTS_BY_SUBJECT = (
    f"SELECT {_GRANT_SELECT} FROM entitlement_grants WHERE subject_id = ? ORDER BY starts_at"
)
_SELECT_OVERDUE_GRANTS = (
    f"SELECT {_GRANT_SELECT} FROM entitlement_grants WHERE state = 'allocated' AND expires_at <= ?"
)


def _select_grants_by_ids(count: int) -> str:
    """SELECT for exactly ``count`` grant ids; only generated '?' placeholders."""

    marks = ", ".join("?" for _ in range(count))
    return f"SELECT {_GRANT_SELECT} FROM entitlement_grants WHERE grant_id IN ({marks}) ORDER BY starts_at"


def _json(value: object) -> str:
    """Canonical compact JSON, one spelling per stored definition."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _decode_limits(payload: str) -> tuple[ElevatedLimit, ...]:
    """Rebuild a grant's elevated limits from their stored JSON spelling."""
    return tuple(ElevatedLimit(**entry) for entry in json.loads(payload))


def _policy_from_definition(policy_id: str, definition: str) -> EntitlementPolicy:
    """Rebuild a registered policy, refusing a definition that changed identity."""
    entry = json.loads(definition)
    if entry["policy_id"] != policy_id:
        raise EntitlementEvidenceConflict("policy definition does not match its identity")
    return EntitlementPolicy(
        policy_id=entry["policy_id"],
        kind=entry["kind"],
        term_seconds=entry["term_seconds"],
        credits_microchips=entry["credits_microchips"],
        elevated_limits=tuple(ElevatedLimit(**limit) for limit in entry["elevated_limits"]),
        source_decision=entry["source_decision"],
    )


def _grant_from_row(row: Mapping[str, Any]) -> EntitlementGrant:
    """Rebuild a grant from one named row; limits decode from stored JSON."""
    return EntitlementGrant(
        grant_id=row["grant_id"],
        subject_id=row["subject_id"],
        policy_id=row["policy_id"],
        kind=row["kind"],
        state=row["state"],
        allocation_key=row["allocation_key"],
        starts_at=row["starts_at"],
        expires_at=row["expires_at"],
        credits_microchips=row["credits_microchips"],
        elevated_limits=_decode_limits(row["elevated_limits"]),
        source_decision=row["source_decision"],
        superseded_by=row["superseded_by"],
        decided_at=row["decided_at"],
    )


def _row_map(row: tuple[Any, ...]) -> dict[str, Any]:
    """Name one grant row; a width mismatch is a bug, so zip is strict."""
    return dict(zip(_GRANT_COLUMNS, row, strict=True))


def _grant_rows(cursor: sqlite3.Cursor) -> list[EntitlementGrant]:
    """Decode every grant row a cursor yields."""
    return [_grant_from_row(_row_map(row)) for row in cursor]


class SqliteEntitlementStore:
    """Durable allocation, expiry and authorization for entitlement policies.

    ``subject_id`` comes from the trusted composition root (the created
    account), never from an untrusted request field, mirroring the
    Invocation-quota principal rule.
    """

    def __init__(self, path: str | Path, *, clock: Callable[[], float] = time.time) -> None:
        """Bind one explicit shared file; in-memory databases cannot be shared."""
        if str(path) == ":memory:" or not str(path).strip():
            raise ValueError("Entitlements require an explicit shared SQLite file")
        self._path = str(path)
        self._clock = clock

    def _transaction(self, operation: Callable[[sqlite3.Connection], T]) -> T:
        """Run one operation under BEGIN IMMEDIATE on its own connection."""
        conn = sqlite3.connect(self._path, timeout=30, isolation_level=None)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("BEGIN IMMEDIATE")
            try:
                result = operation(conn)
                conn.commit()
                return result
            except BaseException:
                conn.rollback()
                raise
        finally:
            conn.close()

    async def _run(self, operation: Callable[[sqlite3.Connection], T]) -> T:
        """Run a transaction off-loop, surviving repeated cancellation."""
        # Join a started SQLite transaction even under repeated cancellation.
        worker = asyncio.create_task(asyncio.to_thread(self._transaction, operation))
        cancelled = False
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                cancelled = True
        if cancelled:
            with contextlib.suppress(Exception):
                worker.result()
            raise asyncio.CancelledError
        return worker.result()

    async def ensure_schema(self) -> None:
        """Create the policy/grant tables and the uniqueness indexes."""

        def create(conn: sqlite3.Connection) -> None:
            """Apply every schema statement in order."""
            for sql in _SCHEMA:
                conn.execute(sql)

        await self._run(create)

    async def register_policy(self, policy: EntitlementPolicy) -> None:
        """Install a ratified parameterization. Identity is immutable.

        Re-registering the identical policy is a no-op; presenting the same
        ``policy_id`` with different terms is an evidence conflict — the
        ratified decision a grant cites must keep meaning what it meant when
        the grant was allocated.
        """
        definition = _json(
            {
                "policy_id": policy.policy_id,
                "kind": policy.kind,
                "term_seconds": policy.term_seconds,
                "credits_microchips": policy.credits_microchips,
                "elevated_limits": [
                    {"unit": limit.unit, "limit": limit.limit} for limit in policy.elevated_limits
                ],
                "source_decision": policy.source_decision,
            }
        )

        def register(conn: sqlite3.Connection) -> None:
            """Insert once, then enforce identity by comparing stored terms."""
            row = conn.execute(
                "SELECT definition FROM entitlement_policies WHERE policy_id = ?",
                (policy.policy_id,),
            ).fetchone()
            if row is not None:
                if row[0] != definition:
                    raise EntitlementEvidenceConflict("entitlement policy identity is immutable")
                return
            conn.execute(
                "INSERT INTO entitlement_policies VALUES (?, ?)",
                (policy.policy_id, definition),
            )

        await self._run(register)

    async def policy(self, policy_id: str) -> EntitlementPolicy:
        """Read one registered ratified policy."""
        require_identifier(policy_id, "policy_id")

        def read(conn: sqlite3.Connection) -> EntitlementPolicy:
            """Load one policy definition or name the unknown policy."""
            row = conn.execute(
                "SELECT definition FROM entitlement_policies WHERE policy_id = ?",
                (policy_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"unknown entitlement policy: {policy_id}")
            return _policy_from_definition(policy_id, str(row[0]))

        return await self._run(read)

    async def allocate(
        self, subject_id: str, *, policy_id: str, allocation_key: str
    ) -> GrantReceipt:
        """Allocate at most once per trial subject / promotional key.

        A repeated ``allocation_key`` (retry or replay) returns the original
        grant unchanged. A trial for a subject who already holds one — from a
        concurrent signup or an earlier policy — also returns the original
        grant: one trial per subject, ever. Promotional grants key on
        ``allocation_key`` alone, so distinct ratified campaigns can each
        grant once to the same subject.

        Clock is sampled inside the write transaction: the window starts when
        the grant durably exists, not when the caller asked. Because every
        writer's whole check-then-insert runs under ``BEGIN IMMEDIATE``, a
        duplicate can never slip between the prior-check and the INSERT — the
        one-trial-per-subject index stands behind that serialization as the
        durable schema-level guarantee.
        """
        require_identifier(subject_id, "subject_id")
        require_identifier(policy_id, "policy_id")
        require_identifier(allocation_key, "allocation_key")

        def allocate(conn: sqlite3.Connection) -> GrantReceipt:
            """Serialize the whole decision under the write lock."""
            existing = conn.execute(
                _SELECT_GRANT_BY_ALLOCATION,
                (allocation_key,),
            ).fetchone()
            if existing is not None:
                keyed = _grant_from_row(_row_map(existing))
                if keyed.subject_id != subject_id:
                    raise EntitlementEvidenceConflict(
                        "allocation key belongs to a different subject"
                    )
                return GrantReceipt(grant=keyed, created=False)
            policy_row = conn.execute(
                "SELECT definition FROM entitlement_policies WHERE policy_id = ?",
                (policy_id,),
            ).fetchone()
            if policy_row is None:
                raise ValueError(f"unknown entitlement policy: {policy_id}")
            policy = _policy_from_definition(policy_id, str(policy_row[0]))
            if policy.kind == "trial":
                # One trial per subject, ever — the collapse that makes
                # concurrent signups and retries safe. Promotional grants do
                # not collapse: distinct ratified campaigns each grant once
                # under their own allocation key.
                prior = conn.execute(
                    _SELECT_TRIAL_GRANTS,
                    (subject_id,),
                ).fetchone()
                if prior is not None:
                    return GrantReceipt(
                        grant=_grant_from_row(_row_map(prior)),
                        created=False,
                    )
            now = int(self._clock())
            grant = EntitlementGrant(
                grant_id=uuid.uuid4().hex,
                subject_id=subject_id,
                policy_id=policy.policy_id,
                kind=policy.kind,
                state="allocated",
                allocation_key=allocation_key,
                starts_at=now,
                expires_at=now + policy.term_seconds,
                credits_microchips=policy.credits_microchips,
                elevated_limits=policy.elevated_limits,
                source_decision=policy.source_decision,
            )
            conn.execute(
                _INSERT_GRANT,
                (
                    grant.grant_id,
                    grant.subject_id,
                    grant.policy_id,
                    grant.kind,
                    grant.state,
                    grant.allocation_key,
                    grant.starts_at,
                    grant.expires_at,
                    grant.credits_microchips,
                    _json(
                        [
                            {"unit": limit.unit, "limit": limit.limit}
                            for limit in grant.elevated_limits
                        ]
                    ),
                    grant.source_decision,
                ),
            )
            return GrantReceipt(grant=grant, created=True)

        return await self._run(allocate)

    async def authorize(self, subject_id: str) -> EntitlementDecision:
        """What is honored for this subject right now, re-derived from facts.

        Liveness comes from ``starts_at``/``expires_at`` and terminal
        lifecycle fields only. A sweeper that never ran cannot keep an
        expired grant alive, and no allocation-side state is consulted: this
        is the enforcement seam, independent of allocation.
        """
        require_identifier(subject_id, "subject_id")

        def decide(conn: sqlite3.Connection) -> EntitlementDecision:
            """Re-derive liveness from stored facts at one sampled instant."""
            now = int(self._clock())
            rows = _grant_rows(
                conn.execute(
                    _SELECT_GRANTS_BY_SUBJECT,
                    (subject_id,),
                )
            )
            active = tuple(grant for grant in rows if grant.live_at(now))
            reason = "" if active else _denial_reason(rows, now)
            return EntitlementDecision(
                subject_id=subject_id,
                evaluated_at=now,
                active_grants=active,
                reason=reason,
            )

        return await self._run(decide)

    async def expire_due(self) -> tuple[EntitlementGrant, ...]:
        """Mark overdue grants expired. Bookkeeping, not enforcement.

        Authorization expires grants by timestamp whether or not this ran.
        Idempotent: already-expired grants do not match again, and a repeated
        call returns an empty tuple.
        """

        def expire(conn: sqlite3.Connection) -> tuple[EntitlementGrant, ...]:
            """Transition only overdue allocated grants, once each."""
            now = int(self._clock())
            overdue = _grant_rows(
                conn.execute(
                    _SELECT_OVERDUE_GRANTS,
                    (now,),
                )
            )
            if not overdue:
                return ()
            conn.execute(
                "UPDATE entitlement_grants SET state = 'expired', decided_at = ? "
                "WHERE state = 'allocated' AND expires_at <= ?",
                (now, now),
            )
            return tuple(overdue)

        return await self._run(expire)

    async def apply_paid_upgrade(
        self, subject_id: str, *, plan_id: str
    ) -> tuple[EntitlementGrant, ...]:
        """Supersede the subject's live grants because a paid plan took over.

        Idempotent: grants already superseded (by any plan) are left alone, so
        a repeated upgrade — or an upgrade racing cancellation — cannot
        resurrect or re-stamp a grant. Returns the grants as they now stand.
        """
        require_identifier(subject_id, "subject_id")
        require_identifier(plan_id, "plan_id")

        def upgrade(conn: sqlite3.Connection) -> tuple[EntitlementGrant, ...]:
            """Stamp the paid plan onto exactly the still-allocated grants."""
            now = int(self._clock())
            ids = [
                row[0]
                for row in conn.execute(
                    "SELECT grant_id FROM entitlement_grants WHERE subject_id = ? "
                    "AND state = 'allocated'",
                    (subject_id,),
                ).fetchall()
            ]
            if not ids:
                return ()
            conn.execute(
                "UPDATE entitlement_grants SET state = 'superseded', "
                "superseded_by = ?, decided_at = ? "
                "WHERE subject_id = ? AND state = 'allocated'",
                (plan_id, now, subject_id),
            )
            return tuple(
                _grant_rows(
                    conn.execute(
                        _select_grants_by_ids(len(ids)),
                        ids,
                    )
                )
            )

        return await self._run(upgrade)

    async def apply_cancellation(self, subject_id: str) -> tuple[EntitlementGrant, ...]:
        """Cancel every grant the subject still holds, live or expired.

        Cancellation is terminal and does not re-arm trial eligibility: the
        one-trial-per-subject index stays. Idempotent — a repeated call
        returns an empty tuple. Returns the grants as they now stand.
        """
        require_identifier(subject_id, "subject_id")

        def cancel(conn: sqlite3.Connection) -> tuple[EntitlementGrant, ...]:
            """Cancel every non-cancelled grant the subject holds."""
            now = int(self._clock())
            ids = [
                row[0]
                for row in conn.execute(
                    "SELECT grant_id FROM entitlement_grants WHERE subject_id = ? "
                    "AND state != 'cancelled'",
                    (subject_id,),
                ).fetchall()
            ]
            if not ids:
                return ()
            conn.execute(
                "UPDATE entitlement_grants SET state = 'cancelled', superseded_by = '', "
                "decided_at = ? WHERE subject_id = ? AND state != 'cancelled'",
                (now, subject_id),
            )
            return tuple(
                _grant_rows(
                    conn.execute(
                        _select_grants_by_ids(len(ids)),
                        ids,
                    )
                )
            )

        return await self._run(cancel)

    async def grants_for(self, subject_id: str) -> tuple[EntitlementGrant, ...]:
        """Read a subject's grants as stored — audit view, not authorization.

        Liveness questions go through :meth:`authorize`; this method reports
        bookkeeping state verbatim.
        """
        require_identifier(subject_id, "subject_id")

        def read(conn: sqlite3.Connection) -> tuple[EntitlementGrant, ...]:
            """Return the subject's rows verbatim, earliest window first."""
            rows = _grant_rows(
                conn.execute(
                    _SELECT_GRANTS_BY_SUBJECT,
                    (subject_id,),
                )
            )
            return tuple(rows)

        return await self._run(read)


def _grant_refusal(grant: EntitlementGrant, now: int) -> str:
    """Why one stored grant is not live, for the audit trail."""
    if grant.state == "cancelled":
        return f"entitlement {grant.grant_id} cancelled"
    if grant.state == "superseded":
        return f"entitlement {grant.grant_id} superseded by {grant.superseded_by or 'paid plan'}"
    # ``expired`` is a terminal override in ``live_at``: name it even when the
    # clock sits back inside the original window, so the audit trail never
    # reports a sweeper-decided grant as merely "no live entitlement".
    if grant.state == "expired":
        return f"entitlement {grant.grant_id} expired at {grant.expires_at}"
    if grant.state == "allocated" and grant.expires_at <= now:
        return f"entitlement {grant.grant_id} expired at {grant.expires_at}"
    return "no live entitlement"


def _denial_reason(grants: list[EntitlementGrant], now: int) -> str:
    """Why nothing is live, for the audit trail. No grants means never held.

    The earliest stored grant carries the explanation: grants are ordered by
    start, so the first entry is the subject's original entitlement.
    """
    if not grants:
        return "no entitlement allocated"
    return _grant_refusal(grants[0], now)
