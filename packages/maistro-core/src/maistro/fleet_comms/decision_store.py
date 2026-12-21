"""Durable decision-stream storage: one SQLite file, one stream (#2828).

The registry's memory store keeps a decision stream alive for one process.
Surfaces that do not share a process — two CLI invocations, two composition
roots, a restart — need the stream to outlive them: the same SQLite file
opened by every surface *is* the one decision stream, because the
``(kind, subject, revision)`` uniqueness is enforced by the database, not by
a dictionary that only one process can see.

The decide transaction mirrors
:class:`~maistro.fleet_comms.decision_stream.MemoryDecisionStreamStore`
exactly — first decision wins, later decisions echo it, a decision at a new
revision ends the earlier approval and writes an audit event for both — but
it runs inside one ``BEGIN IMMEDIATE`` transaction, so two processes racing
to decide the same ask cannot both win: the UNIQUE constraint decides, the
loser re-reads the winner's row and learns it was already decided.

Nothing here grants, auto-approves, or rewrites: it records decisions and
keeps their audit trail replayable after a restart.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

from maistro.fleet_comms.decision_stream import (
    APPROVAL_INVALIDATED,
    DECISION_RECORDED,
    DecideOutcome,
    DecisionAuditEvent,
    DecisionRecord,
    DecisionStreamId,
)

#: Column order of ``decision_stream_records``; every SELECT names the columns
#: explicitly so a schema change cannot silently reorder positional reads.
_RECORD_COLUMNS = (
    "kind, subject, revision, lane, outcome, reason, approved_revision, "
    "decided_at, decision_id, invalidated_by_revision"
)

#: Prebuilt SELECT literals: a constant column list, a constant table, and only
#: ``?`` placeholders for data. Built once here rather than f-stringed at each
#: call site -- the statements are literals, so there is nothing for a SQL
#: construction scanner (B608) to flag and no path for caller data to reach
#: identifier position.
_SELECT_DECISION_SQL = (
    "SELECT " + _RECORD_COLUMNS + " FROM decision_stream_records "
    "WHERE kind = ? AND subject = ? AND revision = ?"
)
_SELECT_STALE_APPROVALS_SQL = (
    "SELECT " + _RECORD_COLUMNS + " FROM decision_stream_records "
    "WHERE kind = ? AND subject = ? AND revision <> ? "
    "AND outcome = 'approved' AND invalidated_by_revision = ''"
)

#: Constant DDL literal: no identifier, no interpolation, nothing
#: user-controlled. Every data-bearing statement is parameterized
#: (? placeholders with bound params), as in the capability approval store.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_stream_records (
    decision_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    revision TEXT NOT NULL,
    lane TEXT NOT NULL,
    outcome TEXT NOT NULL,
    reason TEXT NOT NULL,
    approved_revision TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    invalidated_by_revision TEXT NOT NULL DEFAULT '',
    UNIQUE (kind, subject, revision)
);
CREATE TABLE IF NOT EXISTS decision_stream_audit (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    revision TEXT NOT NULL,
    detail TEXT NOT NULL,
    at TEXT NOT NULL,
    decision_id TEXT NOT NULL DEFAULT ''
);
"""


def _row_dict(cursor: sqlite3.Cursor, row: tuple[Any, ...]) -> dict[str, Any]:
    """Column-name dict for one row, via ``cursor.description``.

    Same rule as the other SQLite stores in this package (sqlite_learnings,
    referral_attribution, the extension metering ledger): rows come back as
    column-name dicts built from the cursor's own description, not via a
    ``row_factory`` assignment — the ``sqlite3.Row`` shortcut mints a vulture
    debt identity for the assignment it never sees a read of, and the ledger
    gate is per-identity.
    """
    names = [column[0] for column in cursor.description]
    return dict(zip(names, row, strict=True))


class SqliteDecisionStreamStore:
    """SQLite persistence for the decision stream: decisions and audit trail
    survive process restarts, and every surface that opens the same file
    decides against the same rows."""

    def __init__(self, path: str | Path) -> None:
        self._conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        # WAL lets one process decide while another reads the same stream;
        # busy_timeout makes a concurrent writer wait instead of failing with
        # "database is locked", which would turn a shared ask into two
        # records on the surfaces that lost the race.
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._lock = threading.Lock()
        self._conn.executescript(_SCHEMA)

    def decide(
        self,
        *,
        lane: str,
        kind: str,
        subject: str,
        revision: str,
        outcome: str,
        reason: str,
        decided_at: str,
    ) -> DecideOutcome:
        """One serialized decide transaction; the first decision wins."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing_cursor = self._conn.execute(
                    _SELECT_DECISION_SQL,
                    (kind, subject, revision),
                )
                existing_row = existing_cursor.fetchone()
                if existing_row is not None:
                    self._conn.execute("COMMIT")
                    return DecideOutcome(
                        record=self._record_from_row(_row_dict(existing_cursor, existing_row)),
                        already_decided=True,
                    )
                self._invalidate_stale_approvals(
                    kind=kind, subject=subject, revision=revision, at=decided_at
                )
                decision_id = uuid4().hex
                self._conn.execute(
                    "INSERT INTO decision_stream_records "
                    "(kind, subject, revision, lane, outcome, reason, approved_revision, "
                    "decided_at, decision_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        kind,
                        subject,
                        revision,
                        lane,
                        outcome,
                        reason,
                        revision,
                        decided_at,
                        decision_id,
                    ),
                )
                self._append_audit(
                    event_type=DECISION_RECORDED,
                    kind=kind,
                    subject=subject,
                    revision=revision,
                    detail=f"Decision {outcome} for {kind}/{subject}@{revision} by {lane}",
                    at=decided_at,
                    decision_id=decision_id,
                )
                record = DecisionRecord(
                    stream_id=DecisionStreamId(
                        lane=lane, kind=kind, subject=subject, revision=revision
                    ),
                    outcome=outcome,
                    reason=reason,
                    approved_revision=revision,
                    decided_at=decided_at,
                    decision_id=decision_id,
                )
                self._conn.execute("COMMIT")
                return DecideOutcome(record=record, already_decided=False)
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def get(self, kind: str, subject: str, revision: str) -> DecisionRecord | None:
        """The decision record for one ask, or ``None`` when not yet decided."""
        with self._lock:
            cursor = self._conn.execute(
                _SELECT_DECISION_SQL,
                (kind, subject, revision),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            return self._record_from_row(_row_dict(cursor, row))

    def audit_events(self) -> tuple[DecisionAuditEvent, ...]:
        """The stream's audit trail, in committed write order."""
        with self._lock:
            cursor = self._conn.execute(
                "SELECT seq, event_type, kind, subject, revision, detail, at, decision_id "
                "FROM decision_stream_audit ORDER BY seq"
            )
            return tuple(
                DecisionAuditEvent(
                    event_id=f"audit-{int(row['seq'])}",
                    event_type=str(row["event_type"]),
                    kind=str(row["kind"]),
                    subject=str(row["subject"]),
                    revision=str(row["revision"]),
                    detail=str(row["detail"]),
                    at=str(row["at"]),
                    decision_id=str(row["decision_id"]),
                )
                for row in (_row_dict(cursor, item) for item in cursor.fetchall())
            )

    def _append_audit(
        self,
        *,
        event_type: str,
        kind: str,
        subject: str,
        revision: str,
        detail: str,
        at: str,
        decision_id: str = "",
    ) -> DecisionAuditEvent:
        cursor = self._conn.execute(
            "INSERT INTO decision_stream_audit "
            "(event_type, kind, subject, revision, detail, at, decision_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (event_type, kind, subject, revision, detail, at, decision_id),
        )
        seq = int(cursor.lastrowid or 0)
        return DecisionAuditEvent(
            event_id=f"audit-{seq}",
            event_type=event_type,
            kind=kind,
            subject=subject,
            revision=revision,
            detail=detail,
            at=at,
            decision_id=decision_id,
        )

    def _invalidate_stale_approvals(
        self, *, kind: str, subject: str, revision: str, at: str
    ) -> None:
        """End every still-valid approval of this subject at another revision.

        Same contract as the memory store: the artifact changed, so an
        approval bound to the old revision no longer applies — the record is
        stamped (history kept, nothing rewritten) and the invalidation is
        audited, inside the same transaction as the decision that superseded
        it.
        """
        stale_cursor = self._conn.execute(
            _SELECT_STALE_APPROVALS_SQL,
            (kind, subject, revision),
        )
        for stale_tuple in stale_cursor.fetchall():
            stale = _row_dict(stale_cursor, stale_tuple)
            stale_revision = str(stale["revision"])
            self._conn.execute(
                "UPDATE decision_stream_records SET invalidated_by_revision = ? "
                "WHERE decision_id = ? AND invalidated_by_revision = ''",
                (revision, str(stale["decision_id"])),
            )
            self._append_audit(
                event_type=APPROVAL_INVALIDATED,
                kind=kind,
                subject=subject,
                revision=stale_revision,
                detail=(
                    f"Approval of {stale_revision} superseded by the decision at revision "
                    f"{revision}; the approval no longer applies"
                ),
                at=at,
            )

    def _record_from_row(self, row: dict[str, Any]) -> DecisionRecord:
        return DecisionRecord(
            stream_id=DecisionStreamId(
                lane=str(row["lane"]),
                kind=str(row["kind"]),
                subject=str(row["subject"]),
                revision=str(row["revision"]),
            ),
            outcome=str(row["outcome"]),
            reason=str(row["reason"]),
            approved_revision=str(row["approved_revision"]),
            decided_at=str(row["decided_at"]),
            decision_id=str(row["decision_id"]),
            invalidated_by_revision=str(row["invalidated_by_revision"]),
        )
