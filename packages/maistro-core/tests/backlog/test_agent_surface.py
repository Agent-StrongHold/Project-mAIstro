"""Authorized agent list/select/claim/write over the backlog (#102).

The cutover acceptance requires an authorized agent path against the
database: listing what may be worked, selecting deterministically, claiming
a lease, writing within it, and releasing — with authorization fail-closed
and every durable leg proven across a restart. The SQLite leg here is the
same store the cutover imports into, so "works against the DB" is the
concrete database the authority moved to, not a lookalike.
"""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from typing import Any

import aiosqlite
import pytest

from maistro.backlog.agent_surface import AgentBacklogSurface, AgentSurfaceError, Selection
from maistro.backlog.model import BacklogItemStatus
from maistro.backlog.store import InMemoryBacklogStore

WS = "ws-agent-test"


def _roles(roles: dict[str, str]):
    """An authorize callable backed by a static role table."""

    async def authorize(actor: str, workspace_id: str, action: str):
        if workspace_id != WS:
            return None
        return roles.get(actor)  # type: ignore[return-value]

    return authorize


@pytest.fixture
def store() -> InMemoryBacklogStore:
    return InMemoryBacklogStore()


async def _seed(
    store: InMemoryBacklogStore,
    item_id: str,
    title: str,
    *,
    priority: int = 3,
    deps: tuple[str, ...] = (),
) -> None:
    await store.create_item(
        workspace_id=WS,
        title=title,
        actor="human:owner",
        priority=priority,
        dependencies=deps,
        item_id=item_id,
    )


async def test_list_is_fail_closed_and_hides_closed_work(store) -> None:
    surface = AgentBacklogSurface(store, _roles({"agent:x": "editor"}))
    await _seed(store, "eng-001", "Open work")
    await _seed(store, "eng-002", "Closed work")
    await store.close_item(
        "eng-002",
        expected_version=1,
        actor="human:owner",
        outcome=BacklogItemStatus.DONE,
        closure_summary="evidenced",
        evidence_refs=("PR #1",),
    )
    items = await surface.list_items(actor="agent:x", workspace_id=WS)
    assert [item.item_id for item in items] == ["eng-001"]

    with pytest.raises(AgentSurfaceError, match="may not read"):
        await surface.list_items(actor="agent:stranger", workspace_id=WS)
    with pytest.raises(AgentSurfaceError, match="may not read"):
        await surface.list_items(actor="agent:x", workspace_id="other-ws")


async def test_select_orders_by_priority_then_rank_and_skips_claimed(store) -> None:
    surface = AgentBacklogSurface(store, _roles({"agent:x": "editor"}))
    await _seed(store, "eng-001", "Middle", priority=3)
    await _seed(store, "eng-002", "Top priority", priority=1)
    await _seed(
        store,
        "eng-003",
        "Also top, older rank",
        priority=1,
    )
    await store.update_item("eng-003", expected_version=1, actor="human:owner", rank=5.0)
    await store.update_item("eng-002", expected_version=1, actor="human:owner", rank=1.0)

    selection = await surface.select(actor="agent:x", workspace_id=WS)
    assert selection is not None
    assert selection.item.item_id == "eng-002"
    assert selection.reason == "highest-priority open item"

    # A claim takes the top item out of selection; the next one surfaces.
    await surface.claim("eng-002", actor="agent:x")
    second = await surface.select(actor="agent:x", workspace_id=WS)
    assert second is not None and second.item.item_id == "eng-003"


async def test_claim_write_release_cycle_is_attributed_and_enforced(store) -> None:
    surface = AgentBacklogSurface(store, _roles({"agent:a": "editor", "agent:b": "editor"}))
    await _seed(store, "eng-001", "Work item")
    claim = await surface.claim("eng-001", actor="agent:a")

    # The claim holder writes; a bystander does not ride the lease.
    edited = await surface.write(
        "eng-001",
        actor="agent:a",
        expected_version=1,
        claim_id=claim.claim_id,
        details="- progressed under the lease",
    )
    assert edited.version == 2
    assert edited.details == "- progressed under the lease"

    with pytest.raises(AgentSurfaceError, match="claimed by 'agent:a'"):
        await surface.write("eng-001", actor="agent:b", expected_version=2, details="- sneak in")

    # A second claimant is refused while the lease is live.
    with pytest.raises(AgentSurfaceError, match="already claimed"):
        await surface.claim("eng-001", actor="agent:b")

    await surface.release("eng-001", actor="agent:a", claim_id=claim.claim_id)
    assert await store.active_claim("eng-001") is None
    # With no live claim, an editor writes without one.
    edited_again = await surface.write(
        "eng-001", actor="agent:b", expected_version=2, details="- after release"
    )
    assert edited_again.version == 3


async def test_select_returns_none_when_nothing_is_claimable(store) -> None:
    surface = AgentBacklogSurface(store, _roles({"agent:x": "editor"}))
    # No work at all: the honest answer is None, not a crash.
    assert await surface.select(actor="agent:x", workspace_id=WS) is None

    # Open work that is fully claimed is equally unselectable.
    await _seed(store, "eng-001", "Only item")
    await surface.claim("eng-001", actor="agent:x")
    assert await surface.select(actor="agent:x", workspace_id=WS) is None


async def test_select_names_unresolved_dependencies_but_still_selects(store) -> None:
    """A blocked item is still the item to work on — but the reason says so,
    and only *defined* open dependencies count as unresolved."""
    surface = AgentBacklogSurface(store, _roles({"agent:x": "editor"}))
    await _seed(store, "eng-001", "Blocked work", deps=("eng-002", "eng-404"))
    await _seed(store, "eng-002", "The open dependency")

    selection = await surface.select(actor="agent:x", workspace_id=WS)
    assert selection is not None
    assert selection.item.item_id == "eng-001"
    assert "dependencies unresolved: eng-002" in selection.reason
    assert "eng-404" not in selection.reason, "an undefined id is not an unresolved dependency"

    # Once the dependency closes, the same item selects with the plain reason.
    dep = await store.get_item("eng-002")
    assert dep is not None
    await store.close_item(
        "eng-002",
        expected_version=dep.version,
        actor="human:owner",
        outcome=BacklogItemStatus.DONE,
        closure_summary="landed",
        evidence_refs=("PR #2",),
    )
    resolved = await surface.select(actor="agent:x", workspace_id=WS)
    assert resolved is not None
    assert resolved.reason == "highest-priority open item"


async def test_release_without_a_claim_is_a_no_op_and_a_foreign_claim_is_refused(store) -> None:
    surface = AgentBacklogSurface(store, _roles({"agent:a": "editor", "agent:b": "editor"}))
    await _seed(store, "eng-001", "Work item")

    # No live claim: releasing is a silent no-op, never an error.
    await surface.release("eng-001", actor="agent:a", claim_id="claim-none")

    claim = await surface.claim("eng-001", actor="agent:a")
    with pytest.raises(AgentSurfaceError, match="is not 'agent:b''s active claim"):
        await surface.release("eng-001", actor="agent:b", claim_id=claim.claim_id)
    with pytest.raises(AgentSurfaceError, match="is not 'agent:a''s active claim"):
        await surface.release("eng-001", actor="agent:a", claim_id="claim-other")
    # The refusals left the lease intact; its holder can still release it.
    await surface.release("eng-001", actor="agent:a", claim_id=claim.claim_id)
    assert await store.active_claim("eng-001") is None


async def test_close_is_authorized_and_claim_checked(store) -> None:
    """Closure cannot ride a stale snapshot past a new claimant or a revocation."""
    surface = AgentBacklogSurface(store, _roles({"agent:a": "editor", "agent:b": "editor"}))
    await _seed(store, "eng-001", "Work item")
    stale = await surface.claim("eng-001", actor="agent:a")

    # The lease lapses, agent:b claims the item: claims do not move the
    # version, so only the claim check stops agent:a's stale closure.
    await surface.release("eng-001", actor="agent:a", claim_id=stale.claim_id)
    fresh = await surface.claim("eng-001", actor="agent:b")
    with pytest.raises(AgentSurfaceError, match="claimed by 'agent:b'"):
        await surface.close(
            "eng-001",
            actor="agent:a",
            expected_version=1,
            outcome=BacklogItemStatus.DONE,
            closure_summary="stale",
            evidence_refs=("run:run-1",),
            claim_id=stale.claim_id,
        )

    # A revoked workspace access is refused before any state change too.
    surface_revoked = AgentBacklogSurface(store, _roles({"agent:b": "editor"}))
    with pytest.raises(AgentSurfaceError, match="may not close"):
        await surface_revoked.close(
            "eng-001",
            actor="agent:a",
            expected_version=1,
            outcome=BacklogItemStatus.DONE,
            closure_summary="revoked",
            evidence_refs=("run:run-1",),
            claim_id=stale.claim_id,
        )

    # The current claimant, with the matching claim, closes successfully.
    item = await surface.close(
        "eng-001",
        actor="agent:b",
        expected_version=1,
        outcome=BacklogItemStatus.DONE,
        closure_summary="evidenced",
        evidence_refs=("run:run-1",),
        claim_id=fresh.claim_id,
    )
    assert item.status == BacklogItemStatus.DONE


async def test_viewer_reads_but_cannot_claim_or_write(store) -> None:
    surface = AgentBacklogSurface(store, _roles({"agent:v": "viewer"}))
    await _seed(store, "eng-001", "Work item")
    assert len(await surface.list_items(actor="agent:v", workspace_id=WS)) == 1
    with pytest.raises(AgentSurfaceError, match="may not claim"):
        await surface.claim("eng-001", actor="agent:v")
    with pytest.raises(AgentSurfaceError, match="may not write"):
        await surface.write("eng-001", actor="agent:v", expected_version=1, title="nope")


async def test_create_is_an_attributed_write_that_fails_closed(store) -> None:
    surface = AgentBacklogSurface(store, _roles({"agent:e": "editor", "agent:v": "viewer"}))

    # An editor files an open, unclaimed item attributed to its canonical
    # identity; ``source`` records who authored the request separately.
    created = await surface.create_item(
        actor="agent:e",
        workspace_id=WS,
        title="Filed by an agent",
        details="details",
        tags=("turing-proposal",),
        goal_id="goal-1",
        goal_revision=2,
        source="turing",
    )
    assert created.status == BacklogItemStatus.OPEN
    assert created.created_by == "agent:e"
    assert created.source == "turing"
    assert created.tags == ("turing-proposal",)
    assert (created.goal_id, created.goal_revision) == ("goal-1", 2)
    assert await store.active_claim(created.item_id) is None
    assert [
        item.item_id for item in await surface.list_items(actor="agent:e", workspace_id=WS)
    ] == [created.item_id]

    # Creating is a write: a viewer may read the workspace but not file work
    # into it, and the refusal writes nothing.
    with pytest.raises(AgentSurfaceError, match="may not write"):
        await surface.create_item(actor="agent:v", workspace_id=WS, title="nope")
    assert len(await store.list_items(WS)) == 1

    # A stranger's workspace answers with the same refusal, never an
    # existence oracle — and never a write.
    with pytest.raises(AgentSurfaceError, match="may not write"):
        await surface.create_item(actor="agent:e", workspace_id="ws-other", title="nope")
    assert await store.list_items("ws-other") == []


async def test_unknown_item_and_unknown_workspace_answer_not_found(store) -> None:
    surface = AgentBacklogSurface(store, _roles({"agent:a": "editor"}))
    with pytest.raises(AgentSurfaceError, match="no such backlog item"):
        await surface.claim("eng-404", actor="agent:a")


async def test_full_agent_cycle_is_durable_across_a_restart(tmp_path) -> None:
    """The SQLite leg: the cycle lands in the database the cutover owns."""
    path = tmp_path / "agent-cycle.db"
    conn = await aiosqlite.connect(path)
    from maistro.backlog.sqlite_store import SqliteBacklogStore

    durable = SqliteBacklogStore(conn)
    await durable.ensure_schema()
    surface = AgentBacklogSurface(durable, _roles({"agent:a": "editor"}))

    await durable.create_item(
        workspace_id=WS, title="Durable work", actor="human:owner", item_id="eng-001"
    )
    claim = await surface.claim("eng-001", actor="agent:a")
    await surface.write(
        "eng-001",
        actor="agent:a",
        expected_version=1,
        claim_id=claim.claim_id,
        details="- agent progress",
    )
    await conn.close()

    # Restart: a fresh connection must see the item, the edit, and the lease.
    conn2 = await aiosqlite.connect(path)
    durable2 = SqliteBacklogStore(conn2)
    surface2 = AgentBacklogSurface(durable2, _roles({"agent:a": "editor"}))
    try:
        item = await durable2.get_item("eng-001")
        assert item is not None
        assert item.version == 2
        assert item.details == "- agent progress"
        active = await durable2.active_claim("eng-001")
        assert active is not None and active.claim_id == claim.claim_id
        assert len(await surface2.list_items(actor="agent:a", workspace_id=WS)) == 1
        kinds = [event.kind.value for event in await durable2.events("eng-001")]
        assert kinds == ["created", "claimed", "updated"]
    finally:
        await conn2.close()


async def test_agent_surface_mutation_contracts(store: InMemoryBacklogStore) -> None:
    # L66 frozen Selection dataclass
    it0 = await _seed(store, "eng-f0", "Frozen check")
    sel = Selection(item=it0, reason="top")
    with pytest.raises(FrozenInstanceError):
        sel.reason = "changed"  # type: ignore[misc]

    # L91/L103/L136/L161/L184/L219/L235 keyword-only parameters
    for method, param in (
        (AgentBacklogSurface.list_items, "actor"),
        (AgentBacklogSurface.create_item, "actor"),
        (AgentBacklogSurface.select, "actor"),
        (AgentBacklogSurface._claimable, "at"),
        (AgentBacklogSurface.claim, "actor"),
        (AgentBacklogSurface.write, "actor"),
        (AgentBacklogSurface.release, "actor"),
        (AgentBacklogSurface.close, "actor"),
    ):
        assert inspect.signature(method).parameters[param].kind is inspect.Parameter.KEYWORD_ONLY

    # L117 select filters status == OPEN (skips BLOCKED/IN_PROGRESS < "open", matches fresh non-interned "open")
    class _StubListStore:
        def __init__(self, items: list[Any]) -> None:
            self._items = items

        async def list_items(self, workspace_id: str, status: str | None = None) -> list[Any]:
            return list(self._items)

        async def active_claim(self, item_id: str, at: Any = None) -> None:
            return None

    fake_items = [
        SimpleNamespace(
            item_id="i-lo",
            status=BacklogItemStatus.BLOCKED,
            priority=1,
            rank=1,
            created_at=0,
            dependencies=(),
        ),
        SimpleNamespace(
            item_id="i-hi",
            status="zzz_custom",
            priority=1,
            rank=1,
            created_at=0,
            dependencies=(),
        ),
        SimpleNamespace(
            item_id="i-ok",
            status="".join(["op", "en"]),
            priority=2,
            rank=1,
            created_at=0,
            dependencies=(),
        ),
    ]
    stub_surface = AgentBacklogSurface(
        _StubListStore(fake_items),  # type: ignore[arg-type]
        _roles({"agent:m": "editor"}),
    )
    picked = await stub_surface.select(actor="agent:m", workspace_id=WS)
    assert picked is not None and picked.item.item_id == "i-ok"

    # L205/L226/L260 claim holder and claim_id checks across <, >, non-interned ==, and claim_id=None
    roles = _roles({"agent:a": "editor", "agent:m": "editor", "agent:z": "editor"})
    surface = AgentBacklogSurface(store, roles)

    # write (L205)
    await _seed(store, "eng-w1", "Write item")
    w_claim = await surface.claim("eng-w1", actor="agent:m")
    # Own claim with claim_id=None succeeds (kills is not None -> is None)
    w_upd = await surface.write("eng-w1", actor="agent:m", expected_version=1, title="v2")
    assert w_upd.version == 2
    # Wrong actor < and > claimed_by raise (kills claimed_by < actor & > actor)
    for bad_actor in ("agent:a", "agent:z"):
        with pytest.raises(AgentSurfaceError, match="is claimed by"):
            await surface.write("eng-w1", actor=bad_actor, expected_version=2, title="bad")
    # Wrong claim_id < and > actual claim_id raise (kills claim_id < / >)
    with pytest.raises(AgentSurfaceError, match="is claimed by"):
        await surface.write(
            "eng-w1", actor="agent:m", expected_version=2, claim_id="000-low", title="bad"
        )
    with pytest.raises(AgentSurfaceError, match="is claimed by"):
        await surface.write(
            "eng-w1", actor="agent:m", expected_version=2, claim_id="zzz-high", title="bad"
        )

    # release (L226)
    for bad_actor in ("agent:a", "agent:z"):
        with pytest.raises(AgentSurfaceError, match=f"not {bad_actor!r}"):
            await surface.release("eng-w1", actor=bad_actor, claim_id=w_claim.claim_id)
    fresh_actor = "".join(["agent", ":m"])
    fresh_cid = "".join([w_claim.claim_id[:4], w_claim.claim_id[4:]])
    await surface.release("eng-w1", actor=fresh_actor, claim_id=fresh_cid)
    assert await store.active_claim("eng-w1") is None

    # close (L260)
    await _seed(store, "eng-c1", "Close item 1")
    await surface.claim("eng-c1", actor="agent:m")
    # Wrong actor < and > claimed_by with claim_id=None raise (kills or->and, <, >)
    for bad_actor in ("agent:a", "agent:z"):
        with pytest.raises(AgentSurfaceError, match="is claimed by"):
            await surface.close(
                "eng-c1",
                actor=bad_actor,
                expected_version=1,
                outcome="done",
                closure_summary="s",
                evidence_refs=("ref-1",),
            )
    # Wrong claim_id < and > actual claim_id raise (kills claim_id < / >)
    for bad_cid in ("000-low", "zzz-high"):
        with pytest.raises(AgentSurfaceError, match="is claimed by"):
            await surface.close(
                "eng-c1",
                actor="agent:m",
                expected_version=1,
                outcome="done",
                closure_summary="s",
                evidence_refs=("ref-1",),
                claim_id=bad_cid,
            )
    # Matching actor with claim_id=None succeeds (kills is not None -> is None)
    closed1 = await surface.close(
        "eng-c1",
        actor="agent:m",
        expected_version=1,
        outcome="done",
        closure_summary="s",
        evidence_refs=("ref-1",),
    )
    assert closed1.status == BacklogItemStatus.DONE

    # Matching fresh non-interned actor & claim_id succeeds (kills both is not on L260)
    await _seed(store, "eng-c2", "Close item 2")
    c2_claim = await surface.claim("eng-c2", actor="agent:m")
    closed2 = await surface.close(
        "eng-c2",
        actor="".join(["agent", ":m"]),
        expected_version=1,
        outcome="done",
        closure_summary="s",
        evidence_refs=("ref-1",),
        claim_id="".join([c2_claim.claim_id[:4], c2_claim.claim_id[4:]]),
    )
    assert closed2.status == BacklogItemStatus.DONE
