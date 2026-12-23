"""PostgreSQL persistence for Graph Proposals.

The durable twin of ``sqlite_proposals.py`` and of ``InMemoryProposalStore``,
run against the same conformance suite. For a managed deployment the table
comes from Alembic migration ``082_graph_proposals``; ``ensure_proposal_schema``
mirrors that DDL for tests and single-command dev runs — the same contract
the Goal, User and event stores ship.

Layout follows the other canonical stores: the columns every read filters or
orders on are real columns (``graph_id``, ``workspace_id``, ``status``,
``created_at``), and the whole record rides in ``payload JSONB`` so a new
Proposal field is a model change, not a migration.

The lifecycle is a **guarded** ``UPDATE ... WHERE proposal_id = $1 AND status
IN (<open states the move allows>)``. That is the whole concurrency story:
two approvers racing both issue the UPDATE, the row moves once, and exactly
one of them gets a rowcount of 1. The loser's zero rowcount is re-derived
from a fresh read so it is the same typed refusal a sequential caller gets
(``ProposalNotFound`` vs ``InvalidProposalTransition``) — never a silent
no-op and never a 500. ``mark_applied`` additionally guards on
``base_version``: a proposal whose base the graph has moved past cannot claim
a version it did not produce, which is the data-side mirror of the editor's
own compare-and-set.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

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
)
from maistro.runs.evidence_json import json_of, model_of

if TYPE_CHECKING:  # pragma: no cover - typing only
    import asyncpg

#: The table the PostgreSQL Proposal store answers through. Migration 082 owns
#: its DDL for managed deployments; ``_PG_SCHEMA`` below mirrors it.
PROPOSAL_PG_TABLES: Final = ("canonical_graph_proposals",)

PROPOSAL_PK_CONSTRAINT = "canonical_graph_proposals_pkey"

#: The Proposal table's DDL, mirroring ``alembic/versions/082_graph_proposals.py``
#: statement for statement (same discipline as goals/pg_store.py).
_PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS canonical_graph_proposals (
    proposal_id TEXT PRIMARY KEY,
    graph_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    payload JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_graph_proposals_graph
    ON canonical_graph_proposals (workspace_id, graph_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_graph_proposals_open
    ON canonical_graph_proposals (workspace_id, status)
    WHERE status IN ('proposed', 'approved');
"""

_SCHEMA_LOCK_KEY = 0x7072_6F70  # "prop"


async def ensure_proposal_schema(pool: asyncpg.Pool) -> None:
    """Create the Proposal table when the database does not have it.

    Idempotent and safe to call concurrently (advisory-locked, released on
    transaction end). Migration 082 is the managed path; this is what lets a
    Container come up on a database that never ran the chain.
    """
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock($1)", _SCHEMA_LOCK_KEY)
        await conn.execute(_PG_SCHEMA)


def _unique_violation() -> type[Exception]:
    from asyncpg.exceptions import UniqueViolationError

    violation: type[Exception] = UniqueViolationError
    return violation


#: ``$1`` is always the proposal id. The status guard lives in the WHERE, so
#: the refusal condition is the row, not only the lock's turn order.
_APPROVE_SQL = """UPDATE canonical_graph_proposals
                  SET status = 'approved', payload = $2::text::jsonb
                  WHERE proposal_id = $1 AND status = 'proposed'"""
_REJECT_SQL = """UPDATE canonical_graph_proposals
                 SET status = 'rejected', payload = $2::text::jsonb
                 WHERE proposal_id = $1 AND status IN ('proposed', 'approved')"""
_SUPERSEDE_SQL = """UPDATE canonical_graph_proposals
                    SET status = 'superseded', payload = $2::text::jsonb
                    WHERE proposal_id = $1 AND status IN ('proposed', 'approved')"""
#: ``$3`` is the graph's current version: the compare-and-set on the base.
_APPLY_SQL = """UPDATE canonical_graph_proposals
                SET status = 'applied', payload = $2::text::jsonb
                WHERE proposal_id = $1 AND status = 'approved'"""


class PgProposalStore(ProposalStore):
    """The PostgreSQL Proposal store. One pool; the lifecycle is enforced by
    guarded statements, not by a check-then-write."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def ensure_schema(self) -> None:
        await ensure_proposal_schema(self._pool)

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
        from maistro.graph.proposals import _new_id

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
        async with self._pool.acquire() as conn:
            try:
                await conn.execute(
                    """INSERT INTO canonical_graph_proposals
                           (proposal_id, graph_id, workspace_id, status, created_at, payload)
                       VALUES ($1, $2, $3, $4, $5, $6::text::jsonb)""",
                    proposal.proposal_id,
                    proposal.graph_id,
                    proposal.workspace_id,
                    str(proposal.status),
                    proposal.created_at,
                    json_of(proposal),
                )
            except _unique_violation() as exc:
                constraint = str(getattr(exc, "constraint_name", "") or "")
                if constraint == PROPOSAL_PK_CONSTRAINT:
                    raise ProposalError(
                        f"proposal {proposal.proposal_id!r} already exists"
                    ) from exc
                raise
        return proposal

    async def get(self, proposal_id: str) -> Proposal | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT payload FROM canonical_graph_proposals WHERE proposal_id = $1",
                proposal_id,
            )
        return None if row is None else model_of(Proposal, row["payload"])

    async def list_for_graph(
        self, graph_id: str, *, workspace_id: str, limit: int = 100, offset: int = 0
    ) -> list[Proposal]:
        if limit < 0 or offset < 0:
            raise ValueError("limit and offset must be non-negative")
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT payload FROM canonical_graph_proposals
                   WHERE graph_id = $1 AND workspace_id = $2
                   ORDER BY created_at DESC, proposal_id DESC LIMIT $3 OFFSET $4""",
                graph_id,
                workspace_id,
                limit,
                offset,
            )
        return [model_of(Proposal, r["payload"]) for r in rows]

    async def list_open(self, workspace_id: str) -> list[Proposal]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT payload FROM canonical_graph_proposals
                   WHERE workspace_id = $1 AND status IN ('proposed', 'approved')
                   ORDER BY created_at, proposal_id""",
                workspace_id,
            )
        return [model_of(Proposal, r["payload"]) for r in rows]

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
            approved_at=datetime.now(UTC),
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
        """Run one lifecycle UPDATE under its status guard.

        ``with_status`` already refused an illegal move for the state we read;
        the WHERE clause refuses it for the state the row is in *now*. A zero
        rowcount means another writer moved it between the two, so the
        refusal is re-derived from a fresh read: gone is ``ProposalNotFound``,
        and a now-illegal move is ``InvalidProposalTransition``.
        """
        async with self._pool.acquire() as conn:
            rowcount = await conn.execute(sql, proposal_id, json_of(updated))
        if rowcount.split()[-1] == "0":
            fresh = await self.get(proposal_id)
            if fresh is None:
                raise ProposalNotFound(proposal_id)
            if not fresh.may_transition_to(updated.status):
                raise InvalidProposalTransition(
                    f"proposal {proposal_id} is {fresh.status} and cannot become {updated.status}"
                )
            raise ProposalError(f"proposal {proposal_id} was concurrently modified")
        return updated


__all__ = ["PROPOSAL_PG_TABLES", "PgProposalStore", "ensure_proposal_schema"]
