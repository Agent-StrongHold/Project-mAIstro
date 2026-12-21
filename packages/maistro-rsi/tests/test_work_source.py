"""RSI's consumption of the generic Workspace work source (#50 / #98 / #100 / #101).

Every test pins one half of the acceptance: RSI draws objectives from (and
files receipts back into) the *generic* backlog through the authorized
surface — it never touches the store for claims, never widens a claimed
item's scope, and never closes an item without evidence.
"""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta

import pytest
import structlog.testing

from maistro.backlog.agent_surface import AgentBacklogSurface, AgentSurfaceError
from maistro.backlog.model import BacklogItemStatus
from maistro.backlog.store import InMemoryBacklogStore
from maistro.workspaces.backlog_history import (
    BacklogHistoryEventKind,
    InMemoryBacklogHistoryStore,
)
from maistro_rsi.work_source import (
    RSI_WORK_SOURCE,
    RsiWorkSource,
    RsiWorkSourceError,
    SourcedObjective,
    objective_instruction,
)

WS = "ws-rsi-work-source"
PROJECT = "proj-1"


def _roles(roles: dict[str, str]):
    async def authorize(actor: str, workspace_id: str, action: str):
        if workspace_id != WS:
            return None
        return roles.get(actor)

    return authorize


async def _seed(
    store: InMemoryBacklogStore,
    item_id: str,
    title: str,
    *,
    details: str = "",
    priority: int = 3,
) -> None:
    await store.create_item(
        workspace_id=WS,
        title=title,
        actor="human:owner",
        details=details,
        priority=priority,
        item_id=item_id,
    )


def _source(
    store: InMemoryBacklogStore,
    *,
    history: InMemoryBacklogHistoryStore | None = None,
) -> RsiWorkSource:
    surface = AgentBacklogSurface(store, _roles({"rsi-campaign": "editor"}))
    return RsiWorkSource(
        surface,
        history=history,
        backlog_store=store,
        project_id=PROJECT,
    )


class TestNextObjective:
    async def test_claims_highest_priority_item_through_the_authorized_surface(self):
        store = InMemoryBacklogStore()
        await _seed(store, "eng-low", "Low priority work")
        await _seed(store, "eng-high", "High priority work", priority=1, details="do the thing")
        source = _source(store)

        sourced = await source.next_objective(actor="rsi-campaign", workspace_id=WS)

        assert sourced is not None
        assert sourced.item_id == "eng-high"
        assert sourced.claimed_by == "rsi-campaign"
        # The objective is derived deterministically from the item's fields.
        assert sourced.instruction == "High priority work\n\ndo the thing"
        # The item is now claimed: the next claimant gets the other one.
        second = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
        assert second is not None and second.item_id == "eng-low"

    async def test_none_when_no_claimable_work(self):
        source = _source(InMemoryBacklogStore())
        assert await source.next_objective(actor="rsi-campaign", workspace_id=WS) is None


class TestClaimAndEvidenceReceipts:
    async def test_claim_evidence_and_closure_are_journaled_with_run_references(self):
        store = InMemoryBacklogStore()
        history = InMemoryBacklogHistoryStore()
        await _seed(store, "eng-001", "Improve the thing")
        source = _source(store, history=history)

        sourced = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
        assert sourced is not None
        await source.record_claim(sourced, actor_principal_id="human:op-1")
        await source.record_cycle_evidence(
            sourced,
            run_id="run-1",
            node_run_id="nr-1",
            attempt_id="att-1",
            summary="campaign cycle executed",
        )
        await source.close(
            sourced,
            actor="rsi-campaign",
            evidence_refs=("run:run-1",),
            run_id="run-1",
            closure_summary="improved and merged",
        )

        events = await history.history_for_item(WS, "eng-001")
        kinds = [event.kind for event in events]
        assert BacklogHistoryEventKind.CLAIM_RECORDED in kinds
        assert BacklogHistoryEventKind.RUN_EVIDENCE_RECORDED in kinds
        assert BacklogHistoryEventKind.CLOSURE_RECORDED in kinds
        evidence_event = next(
            e for e in events if e.kind is BacklogHistoryEventKind.RUN_EVIDENCE_RECORDED
        )
        # The journal carries references to canonical Run identity, not copies.
        assert evidence_event.run_refs[0].run_id == "run-1"
        assert evidence_event.run_refs[0].node_run_id == "nr-1"
        # And the store-side terminal move happened through close_item.
        item = await store.get_item("eng-001")
        assert item is not None and item.status == BacklogItemStatus.DONE

    async def test_close_refuses_to_close_without_evidence(self):
        store = InMemoryBacklogStore()
        await _seed(store, "eng-001", "Improve the thing")
        source = _source(store)
        sourced = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
        assert sourced is not None
        with pytest.raises(RsiWorkSourceError, match="evidence_refs"):
            await source.close(sourced, actor="rsi-campaign", evidence_refs=(), run_id="run-1")
        # The item stays open: a completed Run alone is not closure evidence.
        item = await store.get_item("eng-001")
        assert item is not None and item.status != BacklogItemStatus.DONE

    async def test_stale_snapshot_cannot_close_another_claimants_item(self):
        store = InMemoryBacklogStore()
        await _seed(store, "eng-001", "Improve the thing")
        surface = AgentBacklogSurface(
            store, _roles({"rsi-campaign": "editor", "agent:b": "editor"})
        )
        source = RsiWorkSource(surface, backlog_store=store, project_id=PROJECT)
        sourced = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
        assert sourced is not None

        # The RSI lease ends and agent:b claims the item; claims do not move
        # the item version, so only the authorized surface's claim check can
        # stop the campaign's stale closure.
        await source.release(sourced, actor="rsi-campaign")
        await surface.claim("eng-001", actor="agent:b")
        with pytest.raises(AgentSurfaceError, match="claimed by 'agent:b'"):
            await source.close(
                sourced,
                actor="rsi-campaign",
                evidence_refs=("run:run-1",),
                run_id="run-1",
            )
        item = await store.get_item("eng-001")
        assert item is not None and item.status != BacklogItemStatus.DONE

    async def test_close_is_refused_when_workspace_access_is_revoked(self):
        store = InMemoryBacklogStore()
        await _seed(store, "eng-001", "Improve the thing")
        # This embedder knows no rsi-campaign at all: access revoked.
        revoked_surface = AgentBacklogSurface(store, _roles({}))
        source = RsiWorkSource(revoked_surface, backlog_store=store, project_id=PROJECT)
        item = await store.get_item("eng-001")
        assert item is not None
        sourced = SourcedObjective(
            item_id=item.item_id,
            workspace_id=item.workspace_id,
            title=item.title,
            instruction="",
            claim_id="claim-gone",
            claimed_by="rsi-campaign",
            lease_expires_at=item.created_at,
            priority=item.priority,
            expected_version=item.version,
        )
        with pytest.raises(AgentSurfaceError, match="may not close"):
            await source.close(
                sourced,
                actor="rsi-campaign",
                evidence_refs=("run:run-1",),
                run_id="run-1",
            )

    async def test_release_leaves_the_item_open_for_the_next_claimant(self):
        store = InMemoryBacklogStore()
        history = InMemoryBacklogHistoryStore()
        await _seed(store, "eng-001", "Improve the thing")
        source = _source(store, history=history)
        sourced = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
        assert sourced is not None

        await source.release(sourced, actor="rsi-campaign", reason="no improvement")

        item = await store.get_item("eng-001")
        assert item is not None and item.status != BacklogItemStatus.DONE
        again = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
        assert again is not None and again.item_id == "eng-001"


class TestDiscoveredWork:
    async def test_discovered_work_is_filed_as_new_rsi_sourced_items(self):
        store = InMemoryBacklogStore()
        history = InMemoryBacklogHistoryStore()
        await _seed(store, "eng-001", "Root work")
        source = _source(store, history=history)
        sourced = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
        assert sourced is not None

        child_id = await source.propose_discovered_work(
            actor="rsi-campaign",
            workspace_id=WS,
            title="Defect found while working eng-001",
            parent_id="eng-001",
        )
        child = await store.get_item(child_id)
        assert child is not None
        assert child.source == RSI_WORK_SOURCE
        assert child.parent_id == "eng-001"
        # The parent is untouched: discovered work never widens the claimed
        # item's own scope.
        parent = await store.get_item("eng-001")
        assert parent is not None and parent.details == ""

        await source.record_discovered_work(
            sourced, child_item_ids=[child_id], discovered_by_run_id="run-1"
        )
        events = await history.history_for_item(WS, "eng-001")
        assert any(e.kind is BacklogHistoryEventKind.DISCOVERED_WORK_RECORDED for e in events)

    async def test_discovered_work_needs_the_store_and_a_title(self):
        surface_store = InMemoryBacklogStore()
        surface = AgentBacklogSurface(surface_store, _roles({"rsi-campaign": "editor"}))
        bare = RsiWorkSource(surface, project_id=PROJECT)
        with pytest.raises(RsiWorkSourceError, match="BacklogStore"):
            await bare.propose_discovered_work(actor="rsi-campaign", workspace_id=WS, title="x")
        source = _source(surface_store)
        with pytest.raises(RsiWorkSourceError, match="title"):
            await source.propose_discovered_work(actor="rsi-campaign", workspace_id=WS, title="   ")


class TestUnwiredHistory:
    async def test_store_side_changes_survive_a_missing_history_store(self):
        store = InMemoryBacklogStore()
        await _seed(store, "eng-001", "Work")
        source = _source(store)  # no history wired
        sourced = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
        assert sourced is not None
        # Release still releases; the campaign is not punished for running
        # without a journal.
        await source.release(sourced, actor="rsi-campaign", reason="done for now")
        item = await store.get_item("eng-001")
        assert item is not None and item.status != BacklogItemStatus.DONE


class TestDurableClaimFencing:
    """Claim/lease fencing composed on the durable SQLite backlog (#2952).

    Duplicate delivery admits no duplicate claim work, a lapsed lease frees
    the item to the next claimant and fences the stale holder's closure, a
    claim never moves the item's Goal linkage, and a claim outside the
    actor's Workspace refuses.
    """

    async def _durable(self, tmp_path):
        aiosqlite = pytest.importorskip("aiosqlite")
        from maistro.backlog.sqlite_store import SqliteBacklogStore

        conn = await aiosqlite.connect(str(tmp_path / "backlog.db"))
        store = SqliteBacklogStore(conn)
        await store.ensure_schema()
        return store, conn

    def _source(self, store, *, roles: dict[str, str] | None = None) -> RsiWorkSource:
        surface = AgentBacklogSurface(store, _roles(roles or {"rsi-campaign": "editor"}))
        return RsiWorkSource(surface, backlog_store=store, project_id=PROJECT)

    async def test_duplicate_delivery_while_the_lease_is_live_claims_nothing(self, tmp_path):
        store, conn = await self._durable(tmp_path)
        try:
            await store.create_item(
                workspace_id=WS, title="the only work", actor="human:owner", item_id="eng-9"
            )
            source = self._source(store)
            sourced = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
            assert sourced is not None
            # The duplicate delivery — the same actor asking again — gets no
            # work: the live lease fences the item to its first claimant.
            assert await source.next_objective(actor="rsi-campaign", workspace_id=WS) is None
            active = await store.active_claim("eng-9")
            assert active is not None and active.claim_id == sourced.claim_id
        finally:
            await conn.close()

    async def test_a_lapsed_lease_frees_the_item_and_fences_the_stale_holder(self, tmp_path):
        store, conn = await self._durable(tmp_path)
        try:
            await store.create_item(
                workspace_id=WS, title="fenced work", actor="human:owner", item_id="eng-9"
            )
            surface = AgentBacklogSurface(
                store, _roles({"rsi-campaign": "editor", "rival": "editor"})
            )
            source = RsiWorkSource(surface, backlog_store=store, project_id=PROJECT)
            # A claim whose lease has deterministically lapsed (granted in the
            # past, shorter than the elapsed real time): the store treats it
            # exactly as a crashed holder's lease.
            lapsed = await surface.claim(
                "eng-9",
                actor="rsi-campaign",
                lease_seconds=900,
                at=datetime.now(UTC) - timedelta(seconds=1800),
            )
            stale = SourcedObjective(
                item_id="eng-9",
                workspace_id=WS,
                title="fenced work",
                instruction="fenced work",
                claim_id=lapsed.claim_id,
                claimed_by=lapsed.claimed_by,
                lease_expires_at=lapsed.lease_expires_at,
                priority=3,
                expected_version=1,
            )
            # The next claimant takes the freed item over.
            takeover = await surface.claim("eng-9", actor="rival", lease_seconds=900)
            assert takeover.claim_id != lapsed.claim_id
            # The stale holder cannot close work it no longer holds.
            with pytest.raises(AgentSurfaceError, match="claimed by 'rival'"):
                await source.close(
                    stale,
                    actor="rsi-campaign",
                    evidence_refs=("run:r-1",),
                    run_id="r-1",
                )
            item = await store.get_item("eng-9")
            assert item is not None and item.status != BacklogItemStatus.DONE
        finally:
            await conn.close()

    async def test_a_claim_never_moves_the_item_goal_linkage(self, tmp_path):
        store, conn = await self._durable(tmp_path)
        try:
            await store.create_item(
                workspace_id=WS,
                title="goal-bound work",
                actor="human:owner",
                item_id="eng-9",
                goal_id="goal-9",
                goal_revision=4,
            )
            source = self._source(store)
            sourced = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
            assert sourced is not None
            assert (sourced.goal_id, sourced.goal_revision) == ("goal-9", 4)
            # The claim is coordination only: the item still points at the
            # same Goal identity/revision, owned by whoever owned it before.
            item = await store.get_item("eng-9")
            assert item is not None
            assert (item.goal_id, item.goal_revision) == ("goal-9", 4)
        finally:
            await conn.close()

    async def test_a_claim_outside_the_actors_workspace_refuses(self, tmp_path):
        store, conn = await self._durable(tmp_path)
        try:
            await store.create_item(
                workspace_id="ws-other", title="foreign work", actor="someone-else"
            )
            source = self._source(store)
            # The embedder answers no role for a workspace the actor does not
            # belong to: the surface refuses with its not-found semantics.
            with pytest.raises(AgentSurfaceError, match="may not"):
                await source.next_objective(actor="rsi-campaign", workspace_id="ws-other")
        finally:
            await conn.close()


def test_objective_instruction_is_deterministic():
    from maistro.backlog.model import BacklogItem

    def item(title: str, details: str) -> BacklogItem:
        return BacklogItem(
            item_id="x",
            workspace_id=WS,
            title=title,
            details=details,
            created_by="human:owner",
            version=1,
            priority=3,
        )

    assert objective_instruction(item("T", "D")) == "T\n\nD"
    assert objective_instruction(item("T", "  ")) == "T"
    assert objective_instruction(item("T", "D")) == objective_instruction(item("T", "D"))


@pytest.mark.asyncio
async def test_work_source_mutation_contracts() -> None:
    # 9x keyword-only parameter contracts
    for method, param in (
        (RsiWorkSource.__init__, "history"),
        (RsiWorkSource.next_objective, "actor"),
        (RsiWorkSource.record_claim, "run_id"),
        (RsiWorkSource.record_cycle_evidence, "run_id"),
        (RsiWorkSource.record_discovered_work, "child_item_ids"),
        (RsiWorkSource.propose_discovered_work, "actor"),
        (RsiWorkSource.release, "actor"),
        (RsiWorkSource.close, "actor"),
        (RsiWorkSource._record_optional, "note"),
    ):
        assert inspect.signature(method).parameters[param].kind is inspect.Parameter.KEYWORD_ONLY

    # L72 SourcedObjective frozen=True
    store = InMemoryBacklogStore()
    await _seed(store, "eng-mut-1", "Task 1")
    await _seed(store, "eng-mut-2", "Task 2")
    source = _source(store)  # unwired history so _record_optional logs notes
    s1 = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
    assert s1 is not None
    with pytest.raises(FrozenInstanceError):
        s1.item_id = "other"  # type: ignore[misc]

    # L173 record_claim note with run_id and without run_id
    with structlog.testing.capture_logs() as cap_claim:
        await source.record_claim(s1, run_id="run-99")
        await source.record_claim(s1, run_id=None)
    notes = [
        e.get("note") for e in cap_claim if e.get("event") == "rsi_work_source_history_unwired"
    ]
    assert notes == ["claim taken for canonical Run run-99", "claim taken"]

    # L284/L286 release with reason vs empty reason
    with structlog.testing.capture_logs() as cap_rel_with:
        await source.release(s1, actor="rsi-campaign", reason="paused")
    assert any(
        e.get("event") == "rsi_work_source_history_unwired"
        and e.get("note") == "claim released: paused"
        for e in cap_rel_with
    )
    assert any(e.get("event") == "rsi_work_source_released" for e in cap_rel_with)

    s1_again = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
    assert s1_again is not None
    with structlog.testing.capture_logs() as cap_rel_no:
        await source.release(s1_again, actor="rsi-campaign", reason="")
    assert any(
        e.get("event") == "rsi_work_source_history_unwired" and e.get("note") == "claim released"
        for e in cap_rel_no
    )
    assert not any(e.get("event") == "rsi_work_source_released" for e in cap_rel_no)

    # L323 close with empty closure_summary uses default non-empty summary
    s2 = await source.next_objective(actor="rsi-campaign", workspace_id=WS)
    assert s2 is not None
    seen_summaries: list[str] = []
    orig_close = source._surface.close

    async def _spy_close(*args: object, **kwargs: object) -> object:
        seen_summaries.append(str(kwargs.get("closure_summary", "")))
        return await orig_close(*args, **kwargs)  # type: ignore[arg-type]

    source._surface.close = _spy_close  # type: ignore[method-assign]
    await source.close(
        s2,
        actor="rsi-campaign",
        evidence_refs=("ev-1",),
        run_id="run-1",
        closure_summary="",
    )
    assert len(seen_summaries) == 1 and "closed by" in seen_summaries[0]
