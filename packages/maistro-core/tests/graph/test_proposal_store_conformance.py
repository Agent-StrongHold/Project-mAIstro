"""The Proposal store contract, run identically against every backend.

Same discipline as the Goal, User and Session suites: one parametrized fixture
runs the in-memory reference and the durable twins through the same cases, so
"the durable stores behave like the reference" is a comparison, not an
assertion in a docstring.

The cases are the three rules the Proposal exists to enforce, each the
data-side mirror of a rule ``maistro.graph.editing`` already enforces at the
mutation boundary:

- **compare-and-set on the base version** — a proposal whose base the graph
  has moved past is ``ProposalBaseStale`` and must be superseded, never
  applied;
- **evidence before approval, not before proposal** — hollow proposals may be
  recorded, never approved (``ProposalEvidenceMissing`` mirrors the editor's
  ``MissingEvidence``);
- **a legal lifecycle** — ``proposed → approved → applied`` with ``rejected``
  and ``superseded`` reachable from the open states, and nothing reachable
  from a terminal one.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any
from uuid import uuid4

import pytest

from maistro.graph.editing import GraphEditMode
from maistro.graph.proposals import (
    InMemoryProposalStore,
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
from maistro.testing.postgres import postgres_dsn


class _MemoryBackend:
    durable = False

    def __init__(self) -> None:
        self._store = InMemoryProposalStore()

    async def store(self) -> ProposalStore:
        return self._store

    async def close(self) -> None:
        return None


class _SqliteBackend:
    durable = True

    def __init__(self, tmp_path) -> None:
        self._path = tmp_path / "proposals.db"
        self._connections: list = []

    async def store(self) -> ProposalStore:
        import aiosqlite

        from maistro.graph.sqlite_proposals import SqliteProposalStore

        conn = await aiosqlite.connect(self._path)
        self._connections.append(conn)
        store = SqliteProposalStore(conn)
        await store.ensure_schema()
        return store

    async def close(self) -> None:
        for conn in self._connections:
            await conn.close()


class _PostgresBackend:
    durable = True

    def __init__(self, pool) -> None:
        self._pool = pool

    async def store(self) -> ProposalStore:
        from maistro.graph.pg_proposals import PgProposalStore, ensure_proposal_schema

        await ensure_proposal_schema(self._pool)
        return PgProposalStore(self._pool)

    async def close(self) -> None:
        return None


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def backend(request, tmp_path):
    if request.param == "memory":
        yield _MemoryBackend()
        return
    if request.param == "sqlite":
        made = _SqliteBackend(tmp_path)
        yield made
        await made.close()
        return
    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            msg = (
                "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: "
                "the PostgreSQL Proposal-store leg cannot run and must not be silently skipped"
            )
            raise RuntimeError(msg)
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")
    asyncpg = pytest.importorskip("asyncpg")
    pool = await asyncpg.create_pool(dsn, min_size=2, max_size=4)
    try:
        yield _PostgresBackend(pool)
    finally:
        await pool.close()


def _evidence() -> ProposalEvidence:
    return ProposalEvidence(objective_score=0.82, baseline_score=0.61, eval_verdict="accepted")


async def _propose(backend, **overrides: Any) -> Proposal:
    store = await backend.store()
    args: dict[str, Any] = {
        "graph_id": f"g-{uuid4().hex[:8]}",
        "workspace_id": f"ws-{uuid4().hex[:6]}",
        "project_id": "prj-1",
        "base_version": 1,
        "base_content_hash": "hash-base",
        "candidate_json": '{"nodes": []}',
        "candidate_content_hash": "hash-candidate",
        "mode": GraphEditMode.DIRECT,
        "proposed_by": "workshop-agent",
        "grant_ref": "grant-1",
        "evidence": _evidence(),
    }
    args.update(overrides)
    return await store.propose(**args)


# ---------------------------------------------------------------------------
# Record and read
# ---------------------------------------------------------------------------


async def test_propose_records_a_proposed_proposal_that_round_trips(backend) -> None:
    p = await _propose(backend, rationale="swap the summarizer model")
    assert p.status is ProposalStatus.PROPOSED
    assert p.is_open and not p.is_terminal
    assert p.approved_by is None and p.applied_version is None

    reopened = await backend.store()
    assert await reopened.get(p.proposal_id) == p


async def test_proposal_id_may_be_pinned_and_is_never_duplicated(backend) -> None:
    pid = f"p-{uuid4().hex}"
    await _propose(backend, proposal_id=pid)
    store = await backend.store()
    with pytest.raises(ProposalError):
        await _propose(backend, proposal_id=pid)
    assert (await store.get(pid)) is not None


async def test_get_missing_is_none(backend) -> None:
    store = await backend.store()
    assert await store.get(f"missing-{uuid4().hex}") is None


async def test_list_for_graph_is_workspace_bound_and_newest_first(backend) -> None:
    store = await backend.store()
    ws = f"ws-{uuid4().hex[:6]}"
    graph = f"g-{uuid4().hex[:6]}"
    a = await _propose(backend, graph_id=graph, workspace_id=ws)
    b = await _propose(backend, graph_id=graph, workspace_id=ws)
    # A proposal for the same graph id in another Workspace is invisible here:
    # the Workspace is part of the key, not a post-read filter.
    await _propose(backend, graph_id=graph, workspace_id=f"other-{ws}")

    listed = await store.list_for_graph(graph, workspace_id=ws)
    assert [p.proposal_id for p in listed] == [b.proposal_id, a.proposal_id]
    assert await store.list_for_graph(graph, workspace_id=f"other-{ws}") != []
    assert await store.list_for_graph(f"nope-{uuid4().hex}", workspace_id=ws) == []
    assert await store.list_for_graph(graph, workspace_id=ws, limit=1) == [b]
    assert await store.list_for_graph(graph, workspace_id=ws, offset=2) == []
    for bad in ({"limit": -1}, {"offset": -1}):
        with pytest.raises(ValueError):
            await store.list_for_graph(graph, workspace_id=ws, **bad)


async def test_list_open_returns_only_undecided_proposals_for_the_workspace(backend) -> None:
    store = await backend.store()
    ws = f"ws-{uuid4().hex[:6]}"
    still_proposed = await _propose(backend, workspace_id=ws)
    approved = await _propose(backend, workspace_id=ws)
    await store.approve(approved.proposal_id, approved_by="alice")
    rejected = await _propose(backend, workspace_id=ws)
    await store.reject(rejected.proposal_id, rejected_by="alice")
    await _propose(backend, workspace_id=f"other-{ws}")

    open_ids = {p.proposal_id for p in await store.list_open(ws)}
    assert open_ids == {still_proposed.proposal_id, approved.proposal_id}


# ---------------------------------------------------------------------------
# Evidence before approval
# ---------------------------------------------------------------------------


async def test_hollow_proposal_may_be_recorded_but_not_approved(backend) -> None:
    store = await backend.store()
    p = await _propose(backend, evidence=None)
    assert p.evidence.is_empty

    with pytest.raises(ProposalEvidenceMissing):
        await store.approve(p.proposal_id, approved_by="alice")
    # Still proposed: the refusal changed nothing.
    assert (await store.get(p.proposal_id)).status is ProposalStatus.PROPOSED


async def test_notes_alone_count_as_evidence(backend) -> None:
    """The Agent's reasoning is evidence. A store that required a number
    would silently refuse every qualitative judgement."""
    store = await backend.store()
    p = await _propose(backend, evidence=ProposalEvidence(notes="eval judge flagged step 3"))
    assert not p.evidence.is_empty
    approved = await store.approve(p.proposal_id, approved_by="alice")
    assert approved.status is ProposalStatus.APPROVED


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


async def test_full_happy_path_proposed_approved_applied(backend) -> None:
    store = await backend.store()
    p = await _propose(backend, base_version=3)
    approved = await store.approve(p.proposal_id, approved_by="alice", note="lgtm")
    assert approved.status is ProposalStatus.APPROVED
    assert approved.approved_by == "alice" and approved.approved_at is not None

    applied = await store.mark_applied(p.proposal_id, applied_version=4, current_base_version=3)
    assert applied.status is ProposalStatus.APPLIED
    assert applied.applied_version == 4
    assert applied.is_terminal and not applied.is_open
    assert applied.resolved_at is not None


async def test_apply_refuses_a_stale_base(backend) -> None:
    """The compare-and-set: the graph moved on while the proposal was open."""
    store = await backend.store()
    p = await _propose(backend, base_version=2)
    await store.approve(p.proposal_id, approved_by="alice")

    with pytest.raises(ProposalBaseStale):
        await store.mark_applied(p.proposal_id, applied_version=5, current_base_version=4)
    assert (await store.get(p.proposal_id)).status is ProposalStatus.APPROVED


async def test_apply_refuses_a_version_that_is_not_base_plus_one(backend) -> None:
    """The editor mints exactly the next version; a caller claiming otherwise
    is misreporting what the editor did."""
    store = await backend.store()
    p = await _propose(backend, base_version=2)
    await store.approve(p.proposal_id, approved_by="alice")
    with pytest.raises(ProposalError):
        await store.mark_applied(p.proposal_id, applied_version=9, current_base_version=2)


async def test_only_an_approved_proposal_may_be_applied(backend) -> None:
    store = await backend.store()
    p = await _propose(backend)
    with pytest.raises(InvalidProposalTransition):
        await store.mark_applied(p.proposal_id, applied_version=2, current_base_version=1)


async def test_reject_is_reachable_from_both_open_states_and_terminal(backend) -> None:
    store = await backend.store()
    fresh = await _propose(backend)
    r1 = await store.reject(fresh.proposal_id, rejected_by="bob", note="no")
    assert r1.status is ProposalStatus.REJECTED and r1.is_terminal

    approved = await _propose(backend)
    await store.approve(approved.proposal_id, approved_by="alice")
    r2 = await store.reject(approved.proposal_id, rejected_by="bob")
    assert r2.status is ProposalStatus.REJECTED

    with pytest.raises(InvalidProposalTransition):
        await store.reject(r2.proposal_id, rejected_by="bob")


async def test_supersede_names_the_replacement_and_is_terminal(backend) -> None:
    store = await backend.store()
    old = await _propose(backend)
    new = await _propose(backend)
    s = await store.supersede(old.proposal_id, by_proposal_id=new.proposal_id)
    assert s.status is ProposalStatus.SUPERSEDED
    assert s.superseded_by == new.proposal_id
    assert s.is_terminal
    with pytest.raises(ProposalError):
        await store.supersede(new.proposal_id, by_proposal_id=new.proposal_id)


async def test_terminal_states_accept_no_further_transitions(backend) -> None:
    store = await backend.store()
    p = await _propose(backend)
    await store.approve(p.proposal_id, approved_by="alice")
    await store.mark_applied(p.proposal_id, applied_version=2, current_base_version=1)

    with pytest.raises(InvalidProposalTransition):
        await store.approve(p.proposal_id, approved_by="alice")
    with pytest.raises(InvalidProposalTransition):
        await store.reject(p.proposal_id, rejected_by="alice")
    with pytest.raises(InvalidProposalTransition):
        await store.supersede(p.proposal_id, by_proposal_id="x")
    with pytest.raises(InvalidProposalTransition):
        await store.mark_applied(p.proposal_id, applied_version=2, current_base_version=1)


async def test_every_mutation_on_a_missing_proposal_is_not_found(backend) -> None:
    store = await backend.store()
    missing = f"missing-{uuid4().hex}"
    with pytest.raises(ProposalNotFound):
        await store.approve(missing, approved_by="a")
    with pytest.raises(ProposalNotFound):
        await store.reject(missing, rejected_by="a")
    with pytest.raises(ProposalNotFound):
        await store.mark_applied(missing, applied_version=2, current_base_version=1)
    with pytest.raises(ProposalNotFound):
        await store.supersede(missing, by_proposal_id="x")


async def test_concurrent_approve_leaves_the_first_approver_as_the_fact(backend) -> None:
    """Approval is a decision; two approvers racing must leave exactly one
    recorded decision, not a merged one."""
    store = await backend.store()
    p = await _propose(backend)

    async def attempt(approver: str) -> str:
        try:
            await store.approve(p.proposal_id, approved_by=approver)
            return "won"
        except InvalidProposalTransition:
            return "lost"

    results = await asyncio.gather(attempt("alice"), attempt("bob"))
    assert sorted(results) == ["lost", "won"], results
    final = await store.get(p.proposal_id)
    assert final.approved_by in {"alice", "bob"}
