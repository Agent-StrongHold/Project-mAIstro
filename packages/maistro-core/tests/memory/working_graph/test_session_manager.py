"""Behavioral tests for bounded per-session SessionWorkingSetManager (ADR-121626-1bd9)."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from maistro.container import Container, create_container
from maistro.memory.episodic.store import InMemoryEpisodicStore
from maistro.memory.exposure import Actor, MemoryExposureMode, MemoryWriteDenied
from maistro.memory.working_graph import (
    EmbeddedGraphBackend,
    RehydrateScope,
    SessionMemoryLimitError,
    SessionWorkingSetManager,
    SessionWorkingSetStats,
)
from maistro.memory.working_graph.session_manager import (
    _BASE_SESSION_BYTES,
    _default_similarity,
    estimate_episode_bytes,
    estimate_node_bytes,
)
from maistro.memory.working_graph.types import (
    CanonicalRef,
    EdgeRelation,
    ForeignWorkspaceError,
    NodeKind,
    WorkingGraphEdge,
    WorkingGraphNode,
    WorkingMemoryError,
)
from maistro.persistence.pg_episodic import _UPSERT, PgEpisodicStore
from maistro.persistence.sqlite_episodic import SqliteEpisodicStore
from maistro.types.config import AgentConfig
from maistro.types.memory import EpisodicMemory, MemoryScope, MemoryTier


def _episode(
    memory_id: str,
    content: str,
    *,
    org_id: str = "org-a",
    user_id: str = "user-a",
    agent_id: str = "agent-a",
    project_id: str = "proj-a",
    weight: float = 0.6,
    tier: MemoryTier = MemoryTier.LESSON,
    scope: MemoryScope = MemoryScope.USER,
    context: dict[str, Any] | None = None,
) -> EpisodicMemory:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    return EpisodicMemory(
        memory_id=memory_id,
        tier=tier,
        content=content,
        weight=weight,
        org_id=org_id,
        user_id=user_id,
        agent_id=agent_id,
        scope=scope,
        project_id=project_id,
        context=dict(context or {}),
        created_at=now,
        last_accessed_at=now,
    )


def _node(workspace_id: str, node_id: str, label: str, content: str = "") -> WorkingGraphNode:
    return WorkingGraphNode(
        node_id=node_id,
        kind=NodeKind.MEMORY,
        label=label,
        content=content,
        workspace_id=workspace_id,
        ref=CanonicalRef(workspace_id=workspace_id, memory_id=node_id),
    )


def _topic_similarity(a: EpisodicMemory, b: EpisodicMemory) -> float:
    if (
        a.context.get("topic") == b.context.get("topic")
        and a.context.get("polarity") == b.context.get("polarity")
        and a.context.get("topic") is not None
    ):
        return 0.95
    return 0.0


def _topic_contradiction(a: EpisodicMemory, b: EpisodicMemory) -> bool:
    return (
        a.context.get("topic") is not None
        and a.context.get("topic") == b.context.get("topic")
        and a.context.get("polarity") != b.context.get("polarity")
    )


class _BatchRecordingStore(InMemoryEpisodicStore):
    """In-memory durable store implementing ``store_batch`` to verify 1-batch flush."""

    def __init__(
        self,
        *,
        exposure_mode: MemoryExposureMode = MemoryExposureMode.SYSTEM_MANAGED,
        fail_batches: int = 0,
        before_batch_hook: Any = None,
    ) -> None:
        super().__init__(exposure_mode=exposure_mode)
        self.batches: list[list[EpisodicMemory]] = []
        self._fail_remaining = fail_batches
        self._before_batch_hook = before_batch_hook

    async def store_batch(
        self,
        memories: Sequence[EpisodicMemory],
        *,
        actor: Actor = Actor.SYSTEM,
    ) -> list[str]:
        if self._before_batch_hook is not None:
            await self._before_batch_hook(memories)
        if self._fail_remaining > 0:
            self._fail_remaining -= 1
            raise RuntimeError("transient durable write failure")
        self.batches.append(list(memories))
        ids: list[str] = []
        for mem in memories:
            # Upsert semantics matching PgEpisodicStore / SqliteEpisodicStore.
            await self.store(mem, actor=actor)
            self._memories = [m for m in self._memories if m.memory_id != mem.memory_id]
            self._memories.append(mem)
            ids.append(mem.memory_id)
        return ids


# ---------------------------------------------------------------------------
# Validation & isolation
# ---------------------------------------------------------------------------


async def test_parameter_and_key_validation() -> None:
    with pytest.raises(ValueError, match="max_active_sessions"):
        SessionWorkingSetManager(max_active_sessions=0)
    with pytest.raises(ValueError, match="idle_ttl_seconds"):
        SessionWorkingSetManager(idle_ttl_seconds=0.0)
    with pytest.raises(ValueError, match="max_total_bytes"):
        SessionWorkingSetManager(max_total_bytes=16)
    with pytest.raises(ValueError, match="max_session_bytes"):
        SessionWorkingSetManager(max_session_bytes=16)
    with pytest.raises(ValueError, match="checkpoint_every_n_turns"):
        SessionWorkingSetManager(checkpoint_every_n_turns=-1)

    mgr = SessionWorkingSetManager()
    with pytest.raises(WorkingMemoryError, match="workspace_id"):
        await mgr.get_or_create("   ", "sess-1")
    with pytest.raises(WorkingMemoryError, match="session_id"):
        await mgr.get_or_create("ws-1", "")


@pytest.mark.contract("boundary")
@pytest.mark.ac("ADR-121626-1bd9/AC-1")
async def test_cross_session_and_cross_workspace_isolation() -> None:
    mgr = SessionWorkingSetManager()

    await mgr.record_episode(
        "ws-a",
        "sess-1",
        _episode("m-a1", "fuji x100vi camera", org_id="org-a", user_id="u1"),
    )
    await mgr.record_episode(
        "ws-a",
        "sess-2",
        _episode("m-a2", "leica q3 camera", org_id="org-a", user_id="u2"),
    )
    await mgr.record_episode(
        "ws-b",
        "sess-1",
        _episode("m-b1", "sony a7iv camera", org_id="org-b", user_id="u1"),
    )

    await mgr.upsert_node("ws-a", "sess-1", _node("ws-a", "memory:m-a1", "fuji", "x100vi"))
    await mgr.upsert_node("ws-a", "sess-2", _node("ws-a", "memory:m-a2", "leica", "q3"))
    await mgr.upsert_node("ws-b", "sess-1", _node("ws-b", "memory:m-b1", "sony", "a7iv"))

    # Foreign workspace node is structurally refused by the backend.
    with pytest.raises(ForeignWorkspaceError):
        await mgr.upsert_node("ws-a", "sess-1", _node("ws-b", "memory:bad", "foreign"))

    hits_a1 = await mgr.retrieve_episodes("ws-a", "sess-1", "camera", org_id="org-a", user_id="u1")
    hits_a2 = await mgr.retrieve_episodes("ws-a", "sess-2", "camera", org_id="org-a", user_id="u2")
    hits_b1 = await mgr.retrieve_episodes("ws-b", "sess-1", "camera", org_id="org-b", user_id="u1")

    assert [m.memory_id for m in hits_a1] == ["m-a1"]
    assert [m.memory_id for m in hits_a2] == ["m-a2"]
    assert [m.memory_id for m in hits_b1] == ["m-b1"]

    graph_a1 = await mgr.search_graph("ws-a", "sess-1", "fuji")
    graph_a2 = await mgr.search_graph("ws-a", "sess-2", "fuji")
    graph_b1 = await mgr.search_graph("ws-b", "sess-1", "sony")
    assert [n.node_id for n in graph_a1] == ["memory:m-a1"]
    assert graph_a2 == []
    assert [n.node_id for n in graph_b1] == ["memory:m-b1"]


@pytest.mark.ac("ADR-121626-1bd9/AC-1")
async def test_concurrent_hot_turns_across_sessions_do_not_contend_on_global_lock() -> None:
    """Session B completes its graph write while Session A is paused inside its own lock."""
    sess_a_entered = asyncio.Event()
    release_sess_a = asyncio.Event()

    class _GatedBackend(EmbeddedGraphBackend):
        async def upsert_node(self, node: WorkingGraphNode) -> None:
            if node.node_id == "memory:slow-a":
                sess_a_entered.set()
                await release_sess_a.wait()
            await super().upsert_node(node)

    mgr = SessionWorkingSetManager(backend_factory=_GatedBackend)

    task_a = asyncio.create_task(
        mgr.upsert_node("ws-1", "sess-a", _node("ws-1", "memory:slow-a", "slow"))
    )
    await asyncio.wait_for(sess_a_entered.wait(), timeout=2.0)

    # Session B must complete immediately without waiting for Session A's lock.
    await asyncio.wait_for(
        mgr.upsert_node("ws-1", "sess-b", _node("ws-1", "memory:fast-b", "fast")),
        timeout=1.0,
    )
    assert not task_a.done()

    release_sess_a.set()
    await asyncio.wait_for(task_a, timeout=2.0)

    assert len(await mgr.search_graph("ws-1", "sess-a", "slow")) == 1
    assert len(await mgr.search_graph("ws-1", "sess-b", "fast")) == 1


# ---------------------------------------------------------------------------
# LRU, Idle TTL + lazy rehydration, and RAM high-water mark bounds
# ---------------------------------------------------------------------------


@pytest.mark.contract("behavioral")
@pytest.mark.ac("ADR-121626-1bd9/AC-2")
async def test_lru_eviction_consolidates_and_flushes_oldest_session() -> None:
    durable = _BatchRecordingStore()
    mgr = SessionWorkingSetManager(
        durable_store=durable,
        max_active_sessions=2,
        checkpoint_every_n_turns=0,
        similarity_fn=_topic_similarity,
        contradiction_fn=_topic_contradiction,
    )

    await mgr.record_episode(
        "ws-1",
        "sess-1",
        _episode(
            "s1-m1",
            "deploy fast",
            user_id="u1",
            weight=0.6,
            context={"topic": "deploy", "polarity": "pos", "session_id": "sess-1"},
        ),
    )
    await mgr.record_episode(
        "ws-1",
        "sess-1",
        _episode(
            "s1-m2",
            "deploy quick",
            user_id="u1",
            weight=0.8,
            context={"topic": "deploy", "polarity": "pos", "session_id": "sess-1"},
        ),
    )
    await mgr.record_episode(
        "ws-1",
        "sess-2",
        _episode(
            "s2-m1",
            "billing check",
            user_id="u2",
            context={"topic": "billing", "polarity": "pos", "session_id": "sess-2"},
        ),
    )

    # Touch sess-1 so sess-2 becomes the least recently used session.
    await mgr.get_or_create("ws-1", "sess-1")
    await mgr.record_episode(
        "ws-1",
        "sess-3",
        _episode(
            "s3-m1",
            "schema migration",
            user_id="u3",
            context={"topic": "schema", "polarity": "pos", "session_id": "sess-3"},
        ),
    )

    stats = mgr.stats()
    assert isinstance(stats, SessionWorkingSetStats)
    assert stats.active_sessions == 2
    assert stats.evictions_lru == 1
    assert stats.consolidations_completed == 1
    assert not mgr.has_session("ws-1", "sess-2")
    assert mgr.has_session("ws-1", "sess-1")
    assert mgr.has_session("ws-1", "sess-3")

    # sess-2's dirty episode was durably flushed before eviction.
    persisted_s2 = await durable.list_by_scope(org_id="org-a", user_id="u2")
    assert [m.memory_id for m in persisted_s2] == ["s2-m1"]

    # Evicting sess-1 next consolidates its two similar episodes (1 live + 1 soft-deleted).
    await mgr.record_episode(
        "ws-1",
        "sess-4",
        _episode("s4-m1", "other", user_id="u4"),
    )
    assert not mgr.has_session("ws-1", "sess-1")
    assert mgr.stats().evictions_lru == 2
    persisted_s1 = await durable.list_by_scope(org_id="org-a", user_id="u1")
    assert [m.memory_id for m in persisted_s1] == ["s1-m1"]
    deleted_ids = {m.memory_id for m in durable._memories if m.deleted}
    assert "s1-m2" in deleted_ids


@pytest.mark.ac("ADR-121626-1bd9/AC-2")
async def test_idle_reaper_evicts_and_lazily_rehydrates_on_next_turn() -> None:
    now = [100.0]
    durable = _BatchRecordingStore()
    mgr = SessionWorkingSetManager(
        durable_store=durable,
        idle_ttl_seconds=30.0,
        checkpoint_every_n_turns=0,
        similarity_fn=_topic_similarity,
        contradiction_fn=_topic_contradiction,
        clock=lambda: now[0],
    )

    await mgr.record_episode(
        "ws-1",
        "sess-idle",
        _episode(
            "idle-1",
            "latency spike pos",
            user_id="u-idle",
            weight=0.7,
            context={"topic": "latency", "polarity": "pos", "session_id": "sess-idle"},
        ),
    )
    await mgr.record_episode(
        "ws-1",
        "sess-idle",
        _episode(
            "idle-2",
            "latency spike neg",
            user_id="u-idle",
            weight=0.7,
            context={"topic": "latency", "polarity": "neg", "session_id": "sess-idle"},
        ),
    )
    now[0] = 115.0
    await mgr.record_episode(
        "ws-1",
        "sess-hot",
        _episode("hot-1", "still active", user_id="u-hot", context={"session_id": "sess-hot"}),
    )

    # At t=131, sess-idle (last active 100) is idle >= 30s; sess-hot (115) is not.
    now[0] = 131.0
    reaped = await mgr.reap_idle()
    assert reaped == 1
    assert not mgr.has_session("ws-1", "sess-idle")
    assert mgr.has_session("ws-1", "sess-hot")
    assert mgr.stats().evictions_idle == 1

    # Contradiction flagged once during idle consolidation.
    persisted = {
        m.memory_id: m for m in await durable.list_by_scope(org_id="org-a", user_id="u-idle")
    }
    assert set(persisted) == {"idle-1", "idle-2"}
    assert persisted["idle-1"].flagged_for_review is True
    assert persisted["idle-2"].flagged_for_review is True
    weight_after_first = persisted["idle-1"].weight

    # Next turn lazily rehydrates from durable store with dirty=False.
    rehydrated_ws = await mgr.get_or_create(
        "ws-1",
        "sess-idle",
        rehydrate_scope=RehydrateScope(org_id="org-a", user_id="u-idle"),
    )
    assert rehydrated_ws.rehydrated is True
    assert rehydrated_ws.dirty is False
    assert mgr.stats().rehydrations_completed == 1
    recalled = await mgr.list_episodes("ws-1", "sess-idle", org_id="org-a", user_id="u-idle")
    assert {m.memory_id for m in recalled} == {"idle-1", "idle-2"}

    # Recording a new unrelated episode and closing must NOT double-penalize the already-flagged pair.
    await mgr.record_episode(
        "ws-1",
        "sess-idle",
        _episode(
            "idle-3",
            "unrelated deploy note",
            user_id="u-idle",
            weight=0.6,
            context={"topic": "deploy", "polarity": "pos", "session_id": "sess-idle"},
        ),
    )
    await mgr.close_session("ws-1", "sess-idle")
    persisted_after = {
        m.memory_id: m for m in await durable.list_by_scope(org_id="org-a", user_id="u-idle")
    }
    assert set(persisted_after) == {"idle-1", "idle-2", "idle-3"}
    assert persisted_after["idle-1"].weight == pytest.approx(weight_after_first)


async def test_background_reaper_task_runs_and_stops_cleanly() -> None:
    durable = _BatchRecordingStore()
    mgr = SessionWorkingSetManager(
        durable_store=durable,
        idle_ttl_seconds=0.05,
        checkpoint_every_n_turns=0,
    )
    mgr.start_reaper(interval_seconds=0.02)
    try:
        await mgr.record_episode("ws-1", "bg-1", _episode("bg-m1", "transient", user_id="u-bg"))
        for _ in range(50):
            if not mgr.has_session("ws-1", "bg-1"):
                break
            await asyncio.sleep(0.02)
        assert not mgr.has_session("ws-1", "bg-1")
        assert mgr.stats().evictions_idle >= 1
        rows = await durable.list_by_scope(org_id="org-a", user_id="u-bg")
        assert [r.memory_id for r in rows] == ["bg-m1"]
    finally:
        await mgr.stop_reaper()


@pytest.mark.ac("ADR-121626-1bd9/AC-2")
async def test_ram_high_water_mark_and_per_session_cap_enforcement() -> None:
    durable = _BatchRecordingStore()
    payload = "x" * 600
    sample_ep = _episode("sample", payload, user_id="u1")
    ep_size = estimate_episode_bytes(sample_ep)
    # One session with 1 payload episode fits; two sessions with 1 payload each exceed max_total_bytes.
    one_session_bytes = _BASE_SESSION_BYTES + ep_size
    max_total = int(one_session_bytes * 1.5)
    max_session = int(one_session_bytes * 1.2)

    mgr = SessionWorkingSetManager(
        durable_store=durable,
        max_active_sessions=16,
        max_total_bytes=max_total,
        max_session_bytes=max_session,
        checkpoint_every_n_turns=0,
    )

    await mgr.record_episode("ws-1", "s1", _episode("m1", payload, user_id="u1"))
    assert mgr.total_estimated_bytes <= max_total

    # Admitting s2 forces RAM eviction of s1 (flushing s1 durably first).
    await mgr.record_episode("ws-1", "s2", _episode("m2", payload, user_id="u2"))
    assert mgr.total_estimated_bytes <= max_total
    assert mgr.stats().evictions_ram >= 1
    assert not mgr.has_session("ws-1", "s1")
    assert mgr.has_session("ws-1", "s2")
    assert [m.memory_id for m in await durable.list_by_scope(org_id="org-a", user_id="u1")] == [
        "m1"
    ]

    # Second large episode inside s2 breaches max_session_bytes and raises cleanly without corrupting s2.
    with pytest.raises(SessionMemoryLimitError):
        await mgr.record_episode("ws-1", "s2", _episode("m2-big", payload, user_id="u2"))
    assert mgr.total_estimated_bytes <= max_total
    assert [
        m.memory_id for m in await mgr.list_episodes("ws-1", "s2", org_id="org-a", user_id="u2")
    ] == ["m2"]

    # Oversized single record fails fast without evicting healthy s2.
    with pytest.raises(SessionMemoryLimitError):
        await mgr.record_episode("ws-1", "s3", _episode("huge", "z" * 4096, user_id="u3"))
    assert mgr.has_session("ws-1", "s2")


# ---------------------------------------------------------------------------
# Periodic checkpoints, crash-retry idempotency, close_all(), and races
# ---------------------------------------------------------------------------


@pytest.mark.ac("ADR-121626-1bd9/AC-3")
async def test_periodic_checkpoint_and_crash_retry_idempotency() -> None:
    durable = _BatchRecordingStore(fail_batches=1)
    mgr = SessionWorkingSetManager(
        durable_store=durable,
        checkpoint_every_n_turns=2,
        similarity_fn=_topic_similarity,
        contradiction_fn=_topic_contradiction,
    )

    await mgr.record_episode(
        "ws-1",
        "s-chk",
        _episode(
            "c1",
            "same topic 1",
            user_id="u-chk",
            weight=0.6,
            context={"topic": "deploy", "polarity": "pos"},
        ),
    )
    # Turn 2 triggers periodic checkpoint, which fails once on the simulated DB outage.
    with pytest.raises(RuntimeError, match="transient durable write failure"):
        await mgr.record_episode(
            "ws-1",
            "s-chk",
            _episode(
                "c2",
                "same topic 2",
                user_id="u-chk",
                weight=0.8,
                context={"topic": "deploy", "polarity": "pos"},
            ),
        )
    assert mgr.stats().consolidations_failed == 1
    assert mgr.has_session("ws-1", "s-chk")

    # Retry via close_session succeeds, commits in 1 batch, and evicts the session.
    flushed = await mgr.close_session("ws-1", "s-chk")
    assert len(flushed) == 2
    assert len(durable.batches) == 1
    assert mgr.stats().consolidations_completed == 1
    assert not mgr.has_session("ws-1", "s-chk")

    # Duplicate close on already-closed session is a safe idempotent no-op.
    assert await mgr.close_session("ws-1", "s-chk") == []
    assert len(durable.batches) == 1

    live = await durable.list_by_scope(org_id="org-a", user_id="u-chk")
    assert [m.memory_id for m in live] == ["c1"]


@pytest.mark.ac("ADR-121626-1bd9/AC-3")
async def test_close_all_flushes_all_dirty_sessions_resiliently() -> None:
    calls = 0

    async def _fail_first(_records: Sequence[EpisodicMemory]) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("first session flush failed")

    durable = _BatchRecordingStore(before_batch_hook=_fail_first)
    mgr = SessionWorkingSetManager(durable_store=durable, checkpoint_every_n_turns=0)

    await mgr.record_episode("ws-1", "s1", _episode("m1", "one", user_id="u1"))
    await mgr.record_episode("ws-1", "s2", _episode("m2", "two", user_id="u2"))
    await mgr.record_episode("ws-1", "s3", _episode("m3", "three", user_id="u3"))

    closed = await mgr.close_all()
    assert closed == 3
    assert mgr.stats().active_sessions == 0
    assert mgr.stats().consolidations_failed == 1
    assert mgr.stats().consolidations_completed == 2
    # s2 and s3 still flushed despite s1 failing.
    assert [m.memory_id for m in await durable.list_by_scope(org_id="org-a", user_id="u2")] == [
        "m2"
    ]
    assert [m.memory_id for m in await durable.list_by_scope(org_id="org-a", user_id="u3")] == [
        "m3"
    ]


@pytest.mark.ac("ADR-121626-1bd9/AC-4")
async def test_concurrent_close_vs_new_turn_rehydration_preserves_all_records() -> None:
    close_flushing = asyncio.Event()
    allow_close_finish = asyncio.Event()
    hook_fired = False

    async def _pause_first_flush(_records: Sequence[EpisodicMemory]) -> None:
        nonlocal hook_fired
        if not hook_fired:
            hook_fired = True
            close_flushing.set()
            await allow_close_finish.wait()

    durable = _BatchRecordingStore(before_batch_hook=_pause_first_flush)
    mgr = SessionWorkingSetManager(durable_store=durable, checkpoint_every_n_turns=0)
    scope = RehydrateScope(org_id="org-a", user_id="u-race")

    await mgr.record_episode(
        "ws-1",
        "s-race",
        _episode("r1", "turn 1", user_id="u-race", context={"session_id": "s-race"}),
        rehydrate_scope=scope,
    )

    close_task = asyncio.create_task(mgr.close_session("ws-1", "s-race"))
    await asyncio.wait_for(close_flushing.wait(), timeout=2.0)

    # New turn arrives while close_session is mid-flush; per-key lock serializes them.
    turn_task = asyncio.create_task(
        mgr.record_episode(
            "ws-1",
            "s-race",
            _episode("r2", "turn 2", user_id="u-race", context={"session_id": "s-race"}),
            rehydrate_scope=scope,
        )
    )
    await asyncio.sleep(0)
    assert not turn_task.done()

    allow_close_finish.set()
    await asyncio.gather(close_task, turn_task)

    # Session lazily rehydrated r1 and recorded r2; final close leaves both in durable store.
    in_ram = await mgr.list_episodes(
        "ws-1", "s-race", org_id="org-a", user_id="u-race", rehydrate_scope=scope
    )
    assert {m.memory_id for m in in_ram} == {"r1", "r2"}

    await mgr.close_session("ws-1", "s-race")
    persisted = await durable.list_by_scope(org_id="org-a", user_id="u-race")
    assert {m.memory_id for m in persisted} == {"r1", "r2"}


async def test_graph_edges_and_node_updates_track_bytes_accurately() -> None:
    mgr = SessionWorkingSetManager()
    ws = await mgr.get_or_create("ws-1", "s-graph")
    base_bytes = ws.estimated_bytes

    n1 = _node("ws-1", "memory:n1", "node 1", "short")
    n2 = _node("ws-1", "memory:n2", "node 2", "other")
    await mgr.upsert_node("ws-1", "s-graph", n1)
    await mgr.upsert_node("ws-1", "s-graph", n2)
    after_nodes = ws.estimated_bytes
    assert after_nodes > base_bytes

    # Updating existing node adjusts delta rather than double-counting.
    await mgr.upsert_node("ws-1", "s-graph", _node("ws-1", "memory:n1", "node 1", "short"))
    assert ws.estimated_bytes == after_nodes

    edge = WorkingGraphEdge(
        edge_id="e1",
        workspace_id="ws-1",
        src_node_id="memory:n1",
        dst_node_id="memory:n2",
        relation=EdgeRelation.FOLLOWS,
    )
    await mgr.upsert_edge("ws-1", "s-graph", edge)
    assert ws.estimated_bytes > after_nodes
    assert await ws.graph.counts() == (2, 1)


# ---------------------------------------------------------------------------
# PgEpisodicStore.store_batch unit test & Container shutdown wiring test
# ---------------------------------------------------------------------------


@pytest.mark.ac("ADR-121626-1bd9/AC-3")
async def test_pg_episodic_store_batch_uses_single_transaction_and_enforces_authority() -> None:
    executed: list[tuple[str, list[tuple[Any, ...]]]] = []
    tx_count = 0

    class _FakeConn:
        @contextlib.asynccontextmanager
        async def transaction(self) -> AsyncIterator[None]:
            nonlocal tx_count
            tx_count += 1
            yield

        async def executemany(self, sql: str, rows: list[tuple[Any, ...]]) -> None:
            executed.append((sql, list(rows)))

        async def fetch(self, *_args: Any, **_kwargs: Any) -> list[Any]:
            return []

    class _FakePool:
        @contextlib.asynccontextmanager
        async def acquire(self) -> AsyncIterator[_FakeConn]:
            yield _FakeConn()

    pg_store = PgEpisodicStore(
        _FakePool(),
        exposure_mode=MemoryExposureMode.SYSTEM_MANAGED,
    )

    # ADR-057: Agent actor is denied even on empty batch, executing zero SQL.
    with pytest.raises(MemoryWriteDenied):
        await pg_store.store_batch([], actor=Actor.AGENT)
    assert executed == []
    assert tx_count == 0

    # Empty SYSTEM batch executes zero SQL.
    assert await pg_store.store_batch([], actor=Actor.SYSTEM) == []
    assert tx_count == 0

    # Non-empty batch executes one transaction with executemany(_UPSERT, rows).
    mgr = SessionWorkingSetManager(durable_store=pg_store, checkpoint_every_n_turns=0)
    await mgr.record_episode("ws-pg", "s-pg", _episode("pg-1", "first", user_id="u-pg"))
    await mgr.record_episode("ws-pg", "s-pg", _episode("pg-2", "second", user_id="u-pg"))
    await mgr.close_session("ws-pg", "s-pg")

    assert tx_count == 1
    assert len(executed) == 1
    sql, rows = executed[0]
    assert sql == _UPSERT
    assert {r[0] for r in rows} == {"pg-1", "pg-2"}


@pytest.mark.ac("ADR-121626-1bd9/AC-3")
async def test_container_wires_session_working_sets_and_flushes_on_aclose(tmp_path: Path) -> None:
    db_path = tmp_path / "container_working_sets.sqlite3"
    container = await create_container(
        AgentConfig(router_api_key="test-key", database_url=f"sqlite:///{db_path}")
    )
    assert container.session_working_sets is not None

    await container.session_working_sets.record_episode(
        "ws-container",
        "sess-shutdown",
        _episode(
            "shutdown-m1",
            "must survive container shutdown",
            org_id="org-shut",
            user_id="u-shut",
            context={"session_id": "sess-shutdown"},
        ),
    )

    # Graceful shutdown flushes dirty session working sets BEFORE closing SQLite connections.
    await container.aclose()
    assert container.session_working_sets.stats().active_sessions == 0
    assert container.session_working_sets.stats().consolidations_completed == 1

    # Re-open SQLite directly to prove durable persistence survived aclose().
    conn = await aiosqlite.connect(str(db_path))
    try:
        store = SqliteEpisodicStore(conn, exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
        rows = await store.list_by_scope(org_id="org-shut", user_id="u-shut")
        assert [r.memory_id for r in rows] == ["shutdown-m1"]
        assert rows[0].content == "must survive container shutdown"
    finally:
        await conn.close()


async def test_container_shutdown_continues_when_the_working_sets_fail_to_flush(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    db_path = tmp_path / "container_flush_failure.sqlite3"
    container = await create_container(
        AgentConfig(router_api_key="test-key", database_url=f"sqlite:///{db_path}")
    )
    assert container.session_working_sets is not None
    assert container.db_pool is not None

    async def _fail_to_flush() -> int:
        raise RuntimeError("working sets could not flush")

    monkeypatch.setattr(container.session_working_sets, "close_all", _fail_to_flush)
    with caplog.at_level(logging.ERROR, logger="maistro.container"):
        await container.aclose()

    # The failure is reported, and the rest of the shutdown still runs: the
    # container is closed and has let go of the SQLite connection it opened.
    assert any(
        "session working sets did not flush cleanly" in record.getMessage()
        for record in caplog.records
    )
    assert container.closed is True
    assert container.db_pool is None


async def test_a_container_built_without_working_sets_still_closes() -> None:
    # Assembled by hand rather than by `create_container`, as embedders and
    # narrower tests do: no working-set manager was ever wired.
    unwired: Any = None
    container = Container(
        config=unwired,
        router=unwired,
        classifier=unwired,
        quota_tracker=unwired,
        learning_store=unwired,
        learning_extractor=unwired,
        outcome_store=unwired,
        session_store=unwired,
        warden=unwired,
        gate=unwired,
        sentinel=unwired,
        context_builder=unwired,
        intent_registry=unwired,
    )
    assert container.session_working_sets is None

    await container.aclose()

    assert container.closed is True


# ---------------------------------------------------------------------------
# Checkpoints, clean closes, replacement and estimates
# ---------------------------------------------------------------------------


async def test_checkpoint_flushes_without_evicting_and_clean_sessions_write_nothing() -> None:
    durable = _BatchRecordingStore()
    mgr = SessionWorkingSetManager(durable_store=durable, checkpoint_every_n_turns=0)

    # A session that was never opened has nothing to checkpoint.
    assert await mgr.checkpoint_session("ws-1", "never-opened") == []
    assert durable.batches == []

    await mgr.record_episode("ws-1", "s-cp", _episode("cp-1", "keep me", user_id="u-cp"))
    assert mgr.active_keys() == [("ws-1", "s-cp")]

    flushed = await mgr.checkpoint_session("ws-1", "s-cp")
    assert [m.memory_id for m in flushed] == ["cp-1"]
    assert len(durable.batches) == 1
    assert mgr.has_session("ws-1", "s-cp")  # a checkpoint keeps the session in RAM
    assert mgr.stats().consolidations_completed == 1

    # Nothing changed since: a second checkpoint and the close both hand back the
    # session's episodes without another durable write.
    again = await mgr.checkpoint_session("ws-1", "s-cp")
    assert [m.memory_id for m in again] == ["cp-1"]
    closed = await mgr.close_session("ws-1", "s-cp")
    assert [m.memory_id for m in closed] == ["cp-1"]
    assert len(durable.batches) == 1
    assert mgr.stats().consolidations_completed == 1
    assert mgr.active_keys() == []


async def test_rerecording_a_memory_id_replaces_the_row_and_its_byte_charge() -> None:
    mgr = SessionWorkingSetManager(checkpoint_every_n_turns=0)
    await mgr.record_episode("ws-1", "s", _episode("m1", "short", user_id="u1"))
    before = mgr.total_estimated_bytes

    longer = "short" + "x" * 100
    await mgr.record_episode("ws-1", "s", _episode("m1", longer, user_id="u1"))
    listed = await mgr.list_episodes("ws-1", "s", org_id="org-a", user_id="u1")
    assert [(m.memory_id, m.content) for m in listed] == [("m1", longer)]
    assert mgr.total_estimated_bytes == before + 100

    # Shrinking the same row gives the bytes back instead of charging twice.
    await mgr.record_episode("ws-1", "s", _episode("m1", "short", user_id="u1"))
    listed = await mgr.list_episodes("ws-1", "s", org_id="org-a", user_id="u1")
    assert [(m.memory_id, m.content) for m in listed] == [("m1", "short")]
    assert mgr.total_estimated_bytes == before


def test_default_similarity_compares_tokens_only_within_one_owner_scope() -> None:
    base = _episode("a", "Deploy the API, carefully!")
    # Case and punctuation do not count; the token sets are identical.
    assert _default_similarity(base, _episode("b", "deploy the api carefully")) == 1.0
    # {deploy, the} shared out of {deploy, the, api, carefully, worker}.
    assert _default_similarity(base, _episode("b", "deploy the worker")) == pytest.approx(2 / 5)
    # The same words written by another user are never similar.
    other_owner = _episode("b", "Deploy the API, carefully!", user_id="user-b")
    assert _default_similarity(base, other_owner) == 0.0
    # Text with no tokens at all matches only an identical text.
    assert _default_similarity(_episode("a", "?!"), _episode("b", "?!")) == 1.0
    assert _default_similarity(_episode("a", "?!"), _episode("b", "...")) == 0.0
    assert _default_similarity(_episode("a", "?!"), _episode("b", "deploy")) == 0.0


def test_episode_byte_estimate_charges_context_by_shape_and_caps_deep_nesting() -> None:
    def cost(context: dict[str, Any]) -> int:
        return estimate_episode_bytes(_episode("m", "c", context=context))

    empty = cost({})
    key = 32 + 1  # a one-character string key
    assert cost({"k": None}) - empty == key + 16
    assert cost({"k": 7}) - empty == key + 16
    assert cost({"k": b"abc"}) - empty == key + 32 + 3
    assert cost({"k": [1, "a"]}) - empty == key + 48 + 16 + 33
    assert cost({"k": ("a",)}) - empty == key + 48 + 33
    assert cost({"k": object()}) - empty == key + 64
    # A string is charged by its length...
    assert cost({"a": "x" * 100}) - cost({"a": "x"}) == 99

    # ...but anything nested deeper than four levels costs a flat amount, so
    # the estimate stays cheap however large a deeply buried value is.
    def nested(leaf: str) -> dict[str, Any]:
        return {"a": {"a": {"a": {"a": {"a": leaf}}}}}

    assert cost(nested("x")) == cost(nested("x" * 10_000))


# ---------------------------------------------------------------------------
# Rehydration sources and bounds
# ---------------------------------------------------------------------------


async def test_rehydrate_fn_supplies_the_session_and_deleted_records_stay_out() -> None:
    calls: list[tuple[str, str]] = []

    async def _rehydrate(workspace_id: str, session_id: str) -> list[EpisodicMemory]:
        calls.append((workspace_id, session_id))
        return [
            _episode("r-live", "still true"),
            dataclasses.replace(_episode("r-gone", "retracted"), deleted=True),
        ]

    mgr = SessionWorkingSetManager(rehydrate_fn=_rehydrate)
    ws = await mgr.get_or_create("ws-1", "s-r")

    assert calls == [("ws-1", "s-r")]
    assert [m.memory_id for m in ws.episodes()] == ["r-live"]
    assert ws.rehydrated is True
    assert ws.dirty is False  # what came from durable storage is not written back
    assert mgr.stats().rehydrations_completed == 1


async def test_rehydration_stops_at_the_session_and_pod_byte_caps() -> None:
    payload = "x" * 300
    records = [_episode(f"h{i}", payload) for i in range(3)]
    size = estimate_episode_bytes(records[0])

    async def _rehydrate(_workspace_id: str, session_id: str) -> list[EpisodicMemory]:
        return records if session_id == "s-b" else []

    # Session cap with room for two of the three records.
    session_cap = _BASE_SESSION_BYTES + 2 * size + size // 2
    capped = SessionWorkingSetManager(rehydrate_fn=_rehydrate, max_session_bytes=session_cap)
    ws = await capped.get_or_create("ws-1", "s-b")
    assert [m.memory_id for m in ws.episodes()] == ["h0", "h1"]
    assert ws.estimated_bytes <= session_cap

    # Pod cap: another session already holds one record, leaving room for one more.
    pod_cap = 2 * _BASE_SESSION_BYTES + 2 * size + size // 2
    pod = SessionWorkingSetManager(
        rehydrate_fn=_rehydrate, max_total_bytes=pod_cap, checkpoint_every_n_turns=0
    )
    await pod.record_episode("ws-1", "s-a", _episode("a1", payload))
    ws_b = await pod.get_or_create("ws-1", "s-b")
    assert [m.memory_id for m in ws_b.episodes()] == ["h0"]
    assert pod.has_session("ws-1", "s-a")  # rehydration never evicts to make room
    assert pod.total_estimated_bytes <= pod_cap


async def test_durable_rehydration_needs_a_scope_and_takes_untagged_rows() -> None:
    durable = _BatchRecordingStore()
    for memory in (
        _episode("d-untagged", "no session tag", user_id="u-d"),
        _episode("d-other", "another session", user_id="u-d", context={"session_id": "elsewhere"}),
        _episode("d-mine", "this session", user_id="u-d", context={"session_id": "s-d"}),
    ):
        await durable.store(memory, actor=Actor.SYSTEM)
    mgr = SessionWorkingSetManager(durable_store=durable)

    # With no scope ever named for a session, nothing is read from durable storage.
    cold = await mgr.get_or_create("ws-1", "s-cold")
    assert cold.episodes() == []
    assert cold.rehydrated is False

    # A row tagged for another session stays out; an untagged row belongs to
    # whichever session asks for its scope.
    ws = await mgr.get_or_create(
        "ws-1", "s-d", rehydrate_scope=RehydrateScope(org_id="org-a", user_id="u-d")
    )
    assert {m.memory_id for m in ws.episodes()} == {"d-untagged", "d-mine"}


# ---------------------------------------------------------------------------
# Byte bounds with nothing left to evict
# ---------------------------------------------------------------------------


async def test_session_cap_pressure_consolidates_and_drops_absorbed_rows_from_ram() -> None:
    durable = _BatchRecordingStore()
    payload = "y" * 400
    deploy = {"topic": "deploy", "polarity": "pos"}
    first = _episode("e1", payload, user_id="u1", weight=0.6, context=deploy)
    size = estimate_episode_bytes(first)
    session_cap = _BASE_SESSION_BYTES + 2 * size + size // 2
    mgr = SessionWorkingSetManager(
        durable_store=durable,
        max_session_bytes=session_cap,
        checkpoint_every_n_turns=0,
        similarity_fn=_topic_similarity,
        contradiction_fn=_topic_contradiction,
    )
    await mgr.record_episode("ws-1", "s", first)
    await mgr.record_episode(
        "ws-1", "s", _episode("e2", payload, user_id="u1", weight=0.8, context=deploy)
    )

    # A third record does not fit beside the first two. Instead of refusing, the
    # manager consolidates: e1 and e2 merge, and the absorbed row leaves RAM.
    await mgr.record_episode(
        "ws-1",
        "s",
        _episode("e3", payload, user_id="u1", context={"topic": "billing", "polarity": "pos"}),
    )

    ws = await mgr.get_or_create("ws-1", "s")
    assert {m.memory_id for m in ws.episodes()} == {"e1", "e3"}
    assert ws.estimated_bytes <= session_cap
    # The merge was flushed before the absorbed row was dropped: durable storage
    # lists the survivor only, and e3 is still waiting for its own flush.
    assert [m.memory_id for m in await durable.list_by_scope(org_id="org-a", user_id="u1")] == [
        "e1"
    ]


async def test_growth_past_the_pod_cap_is_refused_when_no_other_session_can_be_evicted() -> None:
    payload = "p" * 500
    size = estimate_episode_bytes(_episode("m1", payload, user_id="u1"))
    mgr = SessionWorkingSetManager(
        max_total_bytes=_BASE_SESSION_BYTES + size + size // 2,
        checkpoint_every_n_turns=0,
    )
    await mgr.record_episode("ws-1", "only", _episode("m1", payload, user_id="u1"))

    with pytest.raises(SessionMemoryLimitError, match="pod working-set RAM cap exceeded"):
        await mgr.record_episode("ws-1", "only", _episode("m2", payload, user_id="u1"))

    node = _node("ws-1", "n1", "label", "c" * 500)
    assert size // 2 < estimate_node_bytes(node) < size  # fits alone, not beside m1
    with pytest.raises(SessionMemoryLimitError, match="pod working-set RAM cap exceeded"):
        await mgr.upsert_node("ws-1", "only", node)

    # Both refusals left the one session exactly as it was.
    assert mgr.has_session("ws-1", "only")
    listed = await mgr.list_episodes("ws-1", "only", org_id="org-a", user_id="u1")
    assert [m.memory_id for m in listed] == ["m1"]
    ws = await mgr.get_or_create("ws-1", "only")
    assert await ws.graph.counts() == (0, 0)


async def test_graph_items_respect_the_working_set_byte_bounds() -> None:
    mgr = SessionWorkingSetManager(max_session_bytes=1024)

    # Larger than any session may hold: refused before a session is even opened.
    with pytest.raises(SessionMemoryLimitError, match="node 'huge' exceeds working-set byte bound"):
        await mgr.upsert_node("ws-1", "s", _node("ws-1", "huge", "l", "c" * 2000))
    assert not mgr.has_session("ws-1", "s")

    await mgr.upsert_node("ws-1", "s", _node("ws-1", "n1", "l", "c" * 300))
    with pytest.raises(SessionMemoryLimitError, match="would exceed max_session_bytes"):
        await mgr.upsert_node("ws-1", "s", _node("ws-1", "n2", "l", "c" * 300))

    ws = await mgr.get_or_create("ws-1", "s")
    assert await ws.graph.counts() == (1, 0)
    assert ws.estimated_bytes <= 1024


# ---------------------------------------------------------------------------
# Busy victims, the reaper's own failures, and plain durable stores
# ---------------------------------------------------------------------------


async def test_callers_wait_for_a_busy_victim_instead_of_deadlocking_or_losing_rows() -> None:
    gate = asyncio.Event()
    entered = asyncio.Event()

    async def _hold(_records: Sequence[EpisodicMemory]) -> None:
        entered.set()
        await gate.wait()

    durable = _BatchRecordingStore(before_batch_hook=_hold)
    mgr = SessionWorkingSetManager(
        durable_store=durable, max_active_sessions=1, checkpoint_every_n_turns=0
    )
    await mgr.record_episode("ws-1", "busy", _episode("b1", "held", user_id="u-busy"))

    # "busy" is mid-flush and holds its own lock; it is the only session that
    # could give up the single slot.
    checkpoint = asyncio.create_task(mgr.checkpoint_session("ws-1", "busy"))
    await entered.wait()
    newcomers = [
        asyncio.create_task(
            mgr.record_episode("ws-1", "next", _episode("n1", "new", user_id="u-next"))
        ),
        asyncio.create_task(mgr.get_or_create("ws-1", "third")),
        asyncio.create_task(mgr.upsert_node("ws-1", "fourth", _node("ws-1", "n1", "label"))),
    ]
    await asyncio.sleep(0.05)
    assert not any(task.done() for task in newcomers)
    assert mgr.active_keys() == [("ws-1", "busy")]

    gate.set()
    await checkpoint
    await asyncio.wait_for(asyncio.gather(*newcomers), timeout=10)

    # Every caller got its turn at the single slot, one after another.
    stats = mgr.stats()
    assert stats.active_sessions == 1
    assert not mgr.has_session("ws-1", "busy")
    assert stats.evictions_lru + stats.evictions_ram == 3
    await mgr.close_all()
    for user_id, expected in (("u-busy", ["b1"]), ("u-next", ["n1"])):
        rows = await durable.list_by_scope(org_id="org-a", user_id=user_id)
        assert [m.memory_id for m in rows] == expected


async def test_growth_waits_for_a_busy_session_to_release_the_ram_it_needs() -> None:
    gate = asyncio.Event()
    entered = asyncio.Event()

    async def _hold(_records: Sequence[EpisodicMemory]) -> None:
        entered.set()
        await gate.wait()

    payload = "q" * 500
    size = estimate_episode_bytes(_episode("g1", payload, user_id="u-grow"))
    durable = _BatchRecordingStore(before_batch_hook=_hold)
    mgr = SessionWorkingSetManager(
        durable_store=durable,
        max_total_bytes=2 * _BASE_SESSION_BYTES + 2 * size + size // 2,
        checkpoint_every_n_turns=0,
    )
    # "grow" is the older session, so it is the first eviction candidate and
    # must be passed over when it is the one asking for room.
    await mgr.record_episode("ws-1", "grow", _episode("g1", payload, user_id="u-grow"))
    await mgr.record_episode("ws-1", "held", _episode("h1", payload, user_id="u-held"))

    checkpoint = asyncio.create_task(mgr.checkpoint_session("ws-1", "held"))
    await entered.wait()
    growth = asyncio.create_task(
        mgr.record_episode("ws-1", "grow", _episode("g2", payload, user_id="u-grow"))
    )
    await asyncio.sleep(0.05)
    assert not growth.done()
    assert mgr.has_session("ws-1", "held")

    gate.set()
    await checkpoint
    await asyncio.wait_for(growth, timeout=10)

    assert not mgr.has_session("ws-1", "held")
    assert mgr.stats().evictions_ram == 1
    listed = await mgr.list_episodes("ws-1", "grow", org_id="org-a", user_id="u-grow")
    assert {m.memory_id for m in listed} == {"g1", "g2"}
    assert [m.memory_id for m in await durable.list_by_scope(org_id="org-a", user_id="u-held")] == [
        "h1"
    ]


async def test_reaper_start_is_idempotent_and_a_failed_sweep_is_retried(
    caplog: pytest.LogCaptureFixture,
) -> None:
    durable = _BatchRecordingStore(fail_batches=1)
    mgr = SessionWorkingSetManager(
        durable_store=durable, idle_ttl_seconds=0.05, checkpoint_every_n_turns=0
    )
    with pytest.raises(ValueError, match="interval_seconds must be positive"):
        mgr.start_reaper(interval_seconds=0)

    def _reapers() -> list[asyncio.Task[Any]]:
        return [
            task
            for task in asyncio.all_tasks()
            if task.get_name() == "maistro-session-working-set-reaper"
        ]

    assert _reapers() == []
    mgr.start_reaper(interval_seconds=0.02)
    mgr.start_reaper(interval_seconds=0.02)
    assert len(_reapers()) == 1
    try:
        with caplog.at_level(logging.ERROR, logger="maistro.memory.working_graph.session_manager"):
            await mgr.record_episode("ws-1", "bg", _episode("bg-1", "transient", user_id="u-bg"))
            for _ in range(100):
                if not mgr.has_session("ws-1", "bg"):
                    break
                await asyncio.sleep(0.02)
        # The first sweep's flush failed and was logged; the loop kept running
        # and a later sweep flushed and evicted the session.
        assert not mgr.has_session("ws-1", "bg")
        assert any("idle reaper sweep failed" in r.getMessage() for r in caplog.records)
        assert mgr.stats().consolidations_failed == 1
        rows = await durable.list_by_scope(org_id="org-a", user_id="u-bg")
        assert [r.memory_id for r in rows] == ["bg-1"]
    finally:
        await mgr.stop_reaper()
    assert _reapers() == []


async def test_close_all_survives_a_graph_backend_that_fails_to_close(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _CloseFailsBackend(EmbeddedGraphBackend):
        async def close(self) -> None:
            raise RuntimeError("graph close failed")

    durable = _BatchRecordingStore()
    mgr = SessionWorkingSetManager(
        durable_store=durable, backend_factory=_CloseFailsBackend, checkpoint_every_n_turns=0
    )
    await mgr.record_episode("ws-1", "s1", _episode("m1", "one", user_id="u1"))
    await mgr.record_episode("ws-1", "s2", _episode("m2", "two", user_id="u2"))

    with caplog.at_level(logging.ERROR, logger="maistro.memory.working_graph.session_manager"):
        assert await mgr.close_all() == 2

    assert mgr.stats().active_sessions == 0
    assert sum("graph close failed" in r.getMessage() for r in caplog.records) == 2
    for user_id, expected in (("u1", ["m1"]), ("u2", ["m2"])):
        rows = await durable.list_by_scope(org_id="org-a", user_id=user_id)
        assert [m.memory_id for m in rows] == expected


async def test_a_durable_store_without_batching_or_an_actor_argument_still_receives_rows() -> None:
    class _PlainStore:
        def __init__(self) -> None:
            self.rows: list[EpisodicMemory] = []

        async def store(self, memory: EpisodicMemory) -> str:
            self.rows.append(memory)
            return memory.memory_id

        async def list_by_scope(self, **_filters: Any) -> list[EpisodicMemory]:
            return []

    plain = _PlainStore()
    mgr = SessionWorkingSetManager(
        durable_store=plain,  # type: ignore[arg-type]
        checkpoint_every_n_turns=0,
    )
    await mgr.record_episode("ws-1", "s", _episode("p1", "one", user_id="u1"))
    await mgr.record_episode("ws-1", "s", _episode("p2", "two", user_id="u1"))

    await mgr.close_session("ws-1", "s")
    assert [m.memory_id for m in plain.rows] == ["p1", "p2"]
