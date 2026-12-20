"""Durable Graph Proposal records over the deployment's SQLite database.

Same convention as ``goals/sqlite_store.py`` and ``users/sqlite_store.py``: an
injected ``aiosqlite`` connection, plain typed columns for everything that
filters or orders, a JSON payload column the model round-trips through, and
an ``ensure_schema()`` under the shared ``serialized_schema_upgrade``
discipline. The PostgreSQL table comes from Alembic migration
``082_graph_proposals``; this store owns the SQLite DDL, and the schema
parity is held by the conformance suite running both twins against the
reference.

The lifecycle is a guarded ``UPDATE ... WHERE proposal_id = ? AND status IN
(<open states>)`` inside the operation lock: the refusal condition is the
row's state, not only the lock's turn order, so a write whose view went stale
between read and write still lands only if the row still allows it.
"""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from maistro.graph.editing import GraphEditMode, GraphEditScope
from maistro.graph.proposals import (
    InvalidProposalTransition,
    Proposal,
    ProposalBaseStale,
    ProposalError,
    ProposalEvidence,
    ProposalEvidenceMissing,
    ProposalNotFound,
    ProposalStatus,
    ProposalStore,
    _new_id,
)
from maistro.runs.evidence_json import json_of, model_of_json
from maistro.sqlite_schema import execute_schema_script, serialized_schema_upgrade

if TYPE_CHECKING:  # pragma: no cover - typing only
    import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS canonical_graph_proposals (
    proposal_id TEXT PRIMARY KEY,
    graph_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_graph_proposals_graph
    ON canonical_graph_proposals (workspace_id, graph_id, created_at);
CREATE INDEX IF NOT EXISTS idx_graph_proposals_open
    ON canonical_graph_proposals (workspace_id, status)
    WHERE status IN ('proposed', 'approved');
"""


def _integrity_error() -> type[Exception]:
    err: type[Exception] = sqlite3.IntegrityError
    return err


def _now() -> datetime:
    return datetime.now(UTC)


_APPROVE_SQL = """UPDATE canonical_graph_proposals
                  SET status = 'approved', payload = ?
                  WHERE proposal_id = ? AND status = 'proposed'"""
_REJECT_SQL = """UPDATE canonical_graph_proposals
                 SET status = 'rejected', payload = ?
                 WHERE proposal_id = ? AND status IN ('proposed', 'approved')"""
_SUPERSEDE_SQL = """UPDATE canonical_graph_proposals
                    SET status = 'superseded', payload = ?
                    WHERE proposal_id = ? AND status IN ('proposed', 'approved')"""
_APPLY_SQL = """UPDATE canonical_graph_proposals
                SET status = 'applied', payload = ?
                WHERE proposal_id = ? AND status = 'approved'"""


class SqliteProposalStore(ProposalStore):
    """The durable twin over one ``aiosqlite`` connection."""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _SCHEMA)
            await self._conn.commit()

    async def propose(
        self,
        *,
        graph_id: str,
        workspace_id: str,
        project_id: str,
        base_version: int,
        base_content_hash: str,
        candidate_json: str,
        candidate_content_hash: str,
        mode: GraphEditMode,
        proposed_by: str,
        scope: GraphEditScope = GraphEditScope.WORKSPACE,
        goal_id: str | None = None,
        grant_ref: str = "",
        evidence: ProposalEvidence | None = None,
        rationale: str = "",
        proposal_id: str | None = None,
    ) -> Proposal:
        proposal = Proposal(
            proposal_id=proposal_id or _new_id(),
            graph_id=graph_id,
            workspace_id=workspace_id,
            project_id=project_id,
            base_version=base_version,
            base_content_hash=base_content_hash,
            candidate_json=candidate_json,
            candidate_content_hash=candidate_content_hash,
            mode=mode,
            scope=scope,
            goal_id=goal_id,
            proposed_by=proposed_by,
            grant_ref=grant_ref,
            evidence=evidence or ProposalEvidence(),
            rationale=rationale,
        )
        async with self._lock:
            try:
                await self._conn.execute(
                    """INSERT INTO canonical_graph_proposals
                           (proposal_id, graph_id, workspace_id, status, created_at, payload)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        proposal.proposal_id,
                        proposal.graph_id,
                        proposal.workspace_id,
                        str(proposal.status),
                        proposal.created_at.isoformat(),
                        json_of(proposal),
                    ),
                )
            except _integrity_error() as exc:
                if "proposal_id" in str(exc) or "UNIQUE" in str(exc):
                    raise ProposalError(
                        f"proposal {proposal.proposal_id!r} already exists"
                    ) from exc
                raise
            await self._conn.commit()
        return proposal

    async def get(self, proposal_id: str) -> Proposal | None:
        async with self._lock:
            return await self._read_one(proposal_id)

    async def _read_one(self, proposal_id: str) -> Proposal | None:
        """Read one row without taking the operation lock.

        Used by ``_guarded`` while it already holds the lock: re-reading after
        a zero rowcount must not try to acquire the same non-reentrant lock.
        """
        cursor = await self._conn.execute(
            "SELECT payload FROM canonical_graph_proposals WHERE proposal_id = ?",
            (proposal_id,),
        )
        row = await cursor.fetchone()
        return None if row is None else model_of_json(Proposal, row[0])

    async def list_for_graph(
        self, graph_id: str, *, workspace_id: str, limit: int = 100, offset: int = 0
    ) -> list[Proposal]:
        if limit < 0 or offset < 0:
            raise ValueError("limit and offset must be non-negative")
        async with self._lock:
            cursor = await self._conn.execute(
                """SELECT payload FROM canonical_graph_proposals
                   WHERE graph_id = ? AND workspace_id = ?
                   ORDER BY created_at DESC, proposal_id DESC LIMIT ? OFFSET ?""",
                (graph_id, workspace_id, limit, offset),
            )
            rows = await cursor.fetchall()
        return [model_of_json(Proposal, r[0]) for r in rows]

    async def list_open(self, workspace_id: str) -> list[Proposal]:
        async with self._lock:
            cursor = await self._conn.execute(
                """SELECT payload FROM canonical_graph_proposals
                   WHERE workspace_id = ? AND status IN ('proposed', 'approved')
                   ORDER BY created_at, proposal_id""",
                (workspace_id,),
            )
            rows = await cursor.fetchall()
        return [model_of_json(Proposal, r[0]) for r in rows]

    async def approve(self, proposal_id: str, *, approved_by: str, note: str = "") -> Proposal:
        current = await self._require(proposal_id)
        if current.evidence.is_empty:
            raise ProposalEvidenceMissing(
                f"proposal {proposal_id} has no evidence; the editor would refuse it "
                "(MissingEvidence), so approval refuses it first"
            )
        updated = current.with_status(
            ProposalStatus.APPROVED,
            approved_by=approved_by,
            approved_at=_now(),
            resolution_note=note,
        )
        return await self._guarded(_APPROVE_SQL, proposal_id, updated)

    async def reject(self, proposal_id: str, *, rejected_by: str, note: str = "") -> Proposal:
        current = await self._require(proposal_id)
        updated = current.with_status(
            ProposalStatus.REJECTED, resolution_note=f"{rejected_by}: {note}".strip(": ")
        )
        return await self._guarded(_REJECT_SQL, proposal_id, updated)

    async def mark_applied(
        self, proposal_id: str, *, applied_version: int, current_base_version: int
    ) -> Proposal:
        current = await self._require(proposal_id)
        if current_base_version != current.base_version:
            raise ProposalBaseStale(
                f"proposal {proposal_id} targets base version {current.base_version} but the "
                f"graph is at {current_base_version}; supersede it instead"
            )
        if applied_version != current.base_version + 1:
            raise ProposalError(
                f"applied_version {applied_version} is not base+1 "
                f"({current.base_version + 1}); the editor mints exactly the next version"
            )
        updated = current.with_status(
            ProposalStatus.APPLIED,
            applied_version=applied_version,
            resolution_note=f"applied as version {applied_version}",
        )
        return await self._guarded(_APPLY_SQL, proposal_id, updated)

    async def supersede(self, proposal_id: str, *, by_proposal_id: str) -> Proposal:
        current = await self._require(proposal_id)
        if by_proposal_id == proposal_id:
            raise ProposalError("a proposal cannot supersede itself")
        updated = current.with_status(ProposalStatus.SUPERSEDED, superseded_by=by_proposal_id)
        return await self._guarded(_SUPERSEDE_SQL, proposal_id, updated)

    # -- internals ---------------------------------------------------------

    async def _require(self, proposal_id: str) -> Proposal:
        proposal = await self.get(proposal_id)
        if proposal is None:
            raise ProposalNotFound(proposal_id)
        return proposal

    async def _guarded(self, sql: str, proposal_id: str, updated: Proposal) -> Proposal:
        """One lifecycle UPDATE under its status guard, inside the lock.

        ``with_status`` refused an illegal move for the state we read; the
        WHERE clause refuses it for the state the row is in now. A zero
        rowcount re-derives the refusal from a fresh read.
        """
        async with self._lock:
            cursor = await self._conn.execute(sql, (json_of(updated), proposal_id))
            await self._conn.commit()
            if cursor.rowcount == 0:
                fresh = await self._read_one(proposal_id)
                if fresh is None:
                    raise ProposalNotFound(proposal_id)
                if not fresh.may_transition_to(updated.status):
                    raise InvalidProposalTransition(
                        f"proposal {proposal_id} is {fresh.status} and cannot become "
                        f"{updated.status}"
                    )
                raise ProposalError(f"proposal {proposal_id} was concurrently modified")
        return updated


__all__ = ["SqliteProposalStore"]
