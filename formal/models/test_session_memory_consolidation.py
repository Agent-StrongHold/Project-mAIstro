"""Formal conformance model for I38: per-session in-memory working set and
close-time durable memory consolidation (ADR-080 / SPEC-241 / ADR-057).

Models the per-session in-memory working-set -> close-time durable consolidation
architecture (e.g., per-session in-memory graph/working memory consolidating to
PostgreSQL/SQLite at session close without cross-session hot-path lock contention):

1. **Per-session working-set isolation:** During live execution, each active
   session writes episodes exclusively into its own in-memory working set
   (`InMemoryEpisodicStore`). No live session can observe another session's
   unconsolidated memories, nor do unconsolidated records leak into the durable
   store before close.
2. **Consolidation algebra (ADR-080 part B / SPEC-241):**
   - `consolidate(...)` never mutates input `EpisodicMemory` records.
   - Similar memories (`similarity >= threshold`) produce a merge whose
     `merged_weight` lies strictly within `[min(w), max(w)]` (no runaway weight
     amplification), and `apply_merge` soft-deletes absorbed rows (`deleted=True`)
     rather than purging them.
   - Contradicting memories lower both weights by `CONTRADICT_DELTA` clamped at
     `>= 0.0` and set `flagged_for_review=True`.
3. **Crash-retry idempotent close-time flush:** Flushing a closed session's
   consolidated working set into the durable store (`SqliteEpisodicStore`,
   sharing the exact `episodic_rows` schema & upsert contract with
   `PgEpisodicStore`) is strictly idempotent under duplicate/retried closes —
   zero duplicate rows, exact weight/flag preservation, and strict ADR-057
   write-authority enforcement (`SYSTEM_MANAGED` rejects agent writes, accepts
   system consolidation writes).
4. **Tier decay floors & scope isolation:** Running `EpisodicDecayDriver` /
   `apply_decay` on the durable store preserves tier weight floors (wisdom/regret
   floors never drop below `clamp_weight(tier, -inf)`), monotonically decays
   above-floor entries, and preserves strict `org_id` / `user_id` isolation.
5. **Concurrent multi-session storm:** 16 concurrent sessions writing in-memory
   and closing/consolidating simultaneously into a shared durable store preserve
   exact conservation with zero lost records and zero cross-tenant leakage.
"""

from __future__ import annotations

import asyncio
import dataclasses
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule
from maistro.memory.episodic.consolidation import (
    apply_contradiction,
    apply_merge,
    consolidate,
)
from maistro.memory.episodic.decay_driver import EpisodicDecayDriver
from maistro.memory.episodic.store import InMemoryEpisodicStore
from maistro.memory.episodic.tiers import clamp_weight
from maistro.memory.exposure import Actor, MemoryExposureMode, MemoryWriteDenied
from maistro.memory.types import (
    EpisodicMemory,
    MemoryScope,
    MemoryTier,
)
from maistro.memory.working_graph import (
    RehydrateScope,
    SessionMemoryLimitError,
    SessionWorkingSetManager,
)
from maistro.persistence.sqlite_episodic import SqliteEpisodicStore

_SESSIONS = ("sess-alpha", "sess-beta", "sess-gamma")
_SESSION_ORG = {
    "sess-alpha": "org-a",
    "sess-beta": "org-b",
    "sess-gamma": "org-a",
}
_TOPICS = ("deploy", "billing", "latency", "schema")
_TIERS = (
    MemoryTier.OBSERVATION,
    MemoryTier.LESSON,
    MemoryTier.WISDOM,
    MemoryTier.REGRET,
)


def _topic_similarity(a: EpisodicMemory, b: EpisodicMemory) -> float:
    """Deterministic similarity: same topic + same polarity -> 0.95, else 0.1."""
    ta = a.context.get("topic")
    tb = b.context.get("topic")
    pa = a.context.get("polarity")
    pb = b.context.get("polarity")
    if ta == tb and pa == pb:
        return 0.95
    return 0.1


def _topic_contradiction(a: EpisodicMemory, b: EpisodicMemory) -> bool:
    """Deterministic contradiction: same topic with opposite polarity."""
    return a.context.get("topic") == b.context.get("topic") and a.context.get("polarity") != b.context.get("polarity")


def _consolidate_working_set(
    memories: list[EpisodicMemory],
) -> list[EpisodicMemory]:
    """Run real ADR-080 consolidation on a session's working set without mutating inputs."""
    snapshots = [dataclasses.replace(m) for m in memories]
    res = consolidate(
        memories,
        similarity_fn=_topic_similarity,
        contradiction_fn=_topic_contradiction,
    )
    # Invariant: consolidate() must NEVER mutate caller's input list elements.
    assert memories == snapshots

    by_id: dict[str, EpisodicMemory] = {m.memory_id: m for m in memories}

    for proposal in res.merges:
        group_weights = [proposal.primary.weight, *(m.weight for m in proposal.absorbed)]
        lo, hi = min(group_weights), max(group_weights)
        assert lo - 1e-12 <= proposal.merged_weight <= hi + 1e-12
        primary, absorbed = apply_merge(proposal)
        by_id[primary.memory_id] = primary
        for item in absorbed:
            assert item.deleted is True
            by_id[item.memory_id] = item

    for flag in res.contradictions:
        a_cur = by_id[flag.a.memory_id]
        b_cur = by_id[flag.b.memory_id]
        updated_a, updated_b = apply_contradiction(dataclasses.replace(flag, a=a_cur, b=b_cur))
        assert updated_a.flagged_for_review is True
        assert updated_b.flagged_for_review is True
        assert updated_a.weight >= 0.0
        assert updated_b.weight >= 0.0
        assert updated_a.weight <= a_cur.weight + 1e-12
        assert updated_b.weight <= b_cur.weight + 1e-12
        by_id[updated_a.memory_id] = updated_a
        by_id[updated_b.memory_id] = updated_b

    return list(by_id.values())


class _SessionConsolidationMachine(RuleBasedStateMachine):
    """Stateful model: per-session in-memory working sets -> close-time durable flush."""

    def __init__(self) -> None:
        super().__init__()
        self._loop = asyncio.new_event_loop()
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_path = Path(self._tmpdir.name) / "durable_episodic.sqlite3"
        self._conn: aiosqlite.Connection | None = None
        self._durable: SqliteEpisodicStore | None = None
        self._session_stores: dict[str, InMemoryEpisodicStore] = {}
        self._session_closed: dict[str, bool] = {}
        self._session_flushed_ids: dict[str, set[str]] = {}
        self._durable_expected_live: dict[str, EpisodicMemory] = {}
        self._durable_expected_deleted: set[str] = set()
        self._seq = 0
        self._clock = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)

    def _run(self, coro: Any) -> Any:
        return self._loop.run_until_complete(coro)

    def teardown(self) -> None:
        if self._conn is not None:
            self._run(self._conn.close())
            self._conn = None
        self._loop.close()
        self._tmpdir.cleanup()

    @initialize()
    def setup_stores(self) -> None:
        async def _init() -> tuple[aiosqlite.Connection, SqliteEpisodicStore]:
            conn = await aiosqlite.connect(str(self._db_path))
            store = SqliteEpisodicStore(conn, exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
            await store.ensure_schema()
            return conn, store

        self._conn, self._durable = self._run(_init())
        for sid in _SESSIONS:
            self._session_stores[sid] = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
            self._session_closed[sid] = False
            self._session_flushed_ids[sid] = set()

    @rule(
        sid=st.sampled_from(_SESSIONS),
        topic=st.sampled_from(_TOPICS),
        polarity=st.sampled_from(("pos", "neg")),
        tier=st.sampled_from(_TIERS),
        weight=st.floats(min_value=0.05, max_value=1.0, allow_nan=False, allow_infinity=False),
    )
    def write_session_episode(
        self,
        sid: str,
        topic: str,
        polarity: str,
        tier: MemoryTier,
        weight: float,
    ) -> None:
        """Append an episode into a live session's isolated in-memory working set."""
        if self._session_closed[sid]:
            return
        self._seq += 1
        mem = EpisodicMemory(
            memory_id=f"{sid}-m{self._seq}",
            tier=tier,
            content=f"{topic}:{polarity}:step-{self._seq}",
            weight=clamp_weight(tier, weight),
            org_id=_SESSION_ORG[sid],
            user_id=f"user-{sid}",
            agent_id=f"agent-{sid}",
            scope=MemoryScope.USER,
            context={"topic": topic, "polarity": polarity, "session_id": sid},
            created_at=self._clock,
            last_accessed_at=self._clock,
        )
        self._run(self._session_stores[sid].store(mem, actor=Actor.AGENT))

    @rule(sid=st.sampled_from(_SESSIONS))
    def close_and_consolidate_session(self, sid: str) -> None:
        """Close a session and flush its consolidated working set into the durable store.

        Deliberately allows repeated invocations on already-closed sessions to
        model crash-recovery / duplicate-close retries and prove idempotency.
        """
        assert self._durable is not None
        working_records = list(self._session_stores[sid]._memories)
        consolidated = _consolidate_working_set(working_records)

        # ADR-057 contract: durable SYSTEM_MANAGED store MUST reject Agent-actor writes.
        if consolidated:
            with pytest.raises(MemoryWriteDenied):
                self._run(self._durable.store(consolidated[0], actor=Actor.AGENT))

        async def _flush() -> None:
            assert self._durable is not None
            for rec in consolidated:
                await self._durable.store(rec, actor=Actor.SYSTEM)

        self._run(_flush())
        self._session_closed[sid] = True

        for rec in consolidated:
            self._session_flushed_ids[sid].add(rec.memory_id)
            if rec.deleted:
                self._durable_expected_deleted.add(rec.memory_id)
                self._durable_expected_live.pop(rec.memory_id, None)
            else:
                self._durable_expected_live[rec.memory_id] = rec

    @rule(hours=st.integers(min_value=1, max_value=48))
    def run_durable_decay(self, hours: int) -> None:
        """Advance clock and run a real decay sweep over the durable store."""
        assert self._durable is not None
        self._clock = self._clock + timedelta(hours=hours)
        driver = EpisodicDecayDriver(self._durable, interval_s=3600.0)
        tick = self._run(driver.run_once(now=self._clock))
        assert tick is not None
        assert tick.sweep.scanned == len(self._durable_expected_live)
        assert tick.sweep.decayed <= tick.sweep.scanned
        assert tick.sweep.at_floor <= tick.sweep.scanned

        # Refresh oracle live weights from durable store while checking monotonic floor bounds.
        for sid in _SESSIONS:
            rows = self._run(
                self._durable.list_by_scope(
                    org_id=_SESSION_ORG[sid],
                    user_id=f"user-{sid}",
                    min_weight=0.0,
                    limit=500,
                )
            )
            for row in rows:
                prev = self._durable_expected_live[row.memory_id]
                floor = clamp_weight(row.tier, float("-inf"))
                assert row.weight >= floor - 1e-9
                # tick_decay clamps to the tier floor, so a row that a
                # contradiction penalty left below its floor is lifted back to
                # the floor by the sweep; every other row only ever loses weight.
                assert row.weight <= max(prev.weight, floor) + 1e-9
                self._durable_expected_live[row.memory_id] = row

    @invariant()
    def working_sets_isolated_and_durable_exact(self) -> None:
        """Verify live working-set isolation and exact durable store parity."""
        assert self._durable is not None

        # 1) Live session working sets never leak into sibling sessions or durable store.
        durable_all_ids = set(self._durable_expected_live) | self._durable_expected_deleted
        for sid in _SESSIONS:
            own_ids = {m.memory_id for m in self._session_stores[sid]._memories}
            for other in _SESSIONS:
                if other != sid:
                    other_ids = {m.memory_id for m in self._session_stores[other]._memories}
                    assert own_ids.isdisjoint(other_ids)
            if not self._session_closed[sid]:
                assert own_ids.isdisjoint(durable_all_ids)

        # 2) Durable store contains EXACTLY the expected live rows per (org, user)
        #    (no duplicates, no leaked deleted rows, no cross-org or cross-user leakage).
        observed_ids: set[str] = set()
        for sid in _SESSIONS:
            org = _SESSION_ORG[sid]
            uid = f"user-{sid}"
            rows = self._run(self._durable.list_by_scope(org_id=org, user_id=uid, min_weight=0.0, limit=500))
            ids = [r.memory_id for r in rows]
            assert len(ids) == len(set(ids)), "duplicate memory_id in durable store"
            for r in rows:
                assert r.org_id == org
                assert r.user_id == uid
                assert not r.deleted
                assert r.memory_id not in self._durable_expected_deleted
                # A contradiction penalty floors at zero, not at the tier floor
                # (apply_contradiction, pinned by the core suite's
                # test_apply_contradiction_exact_subtraction_and_zero_floor), so
                # only rows never flagged for review are held to the tier floor.
                floor = 0.0 if r.flagged_for_review else clamp_weight(r.tier, float("-inf"))
                assert r.weight >= floor - 1e-9
            observed_ids.update(ids)

        # 3) Unrelated user inside org-a sees ZERO private USER-scoped consolidated rows.
        stranger_rows = self._run(
            self._durable.list_by_scope(org_id="org-a", user_id="user-stranger", min_weight=0.0, limit=500)
        )
        assert stranger_rows == []

        assert observed_ids == set(self._durable_expected_live)


TestSessionConsolidationStateMachine = _SessionConsolidationMachine.TestCase
TestSessionConsolidationStateMachine.settings = settings(
    max_examples=30,
    stateful_step_count=25,
    deadline=None,
)


async def test_concurrent_16_session_live_writes_and_close_consolidation_storm(
    tmp_path: Path,
) -> None:
    """16 concurrent sessions write in isolated memory stores and close-flush into SQLite.

    Models per-session in-memory working sets (zero hot-path durable lock contention)
    consolidating into one shared durable store at session close, including duplicate
    retry flushes on half of the sessions.
    """
    db_path = tmp_path / "storm_episodic.sqlite3"
    conn = await aiosqlite.connect(str(db_path))
    durable = SqliteEpisodicStore(conn, exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
    await durable.ensure_schema()

    num_sessions = 16
    episodes_per_session = 6
    flush_lock = asyncio.Lock()

    async def _run_session(idx: int) -> tuple[str, str, int, int]:
        sid = f"storm-s{idx:02d}"
        org = f"org-{idx % 4}"
        working = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)

        # Phase 1: Hot live turns run exclusively in per-session RAM (no lock, no DB I/O).
        for step in range(episodes_per_session):
            topic = _TOPICS[step % len(_TOPICS)]
            polarity = "pos" if step % 3 != 0 else "neg"
            tier = _TIERS[step % len(_TIERS)]
            mem = EpisodicMemory(
                memory_id=f"{sid}-e{step}",
                tier=tier,
                content=f"{sid}:{topic}:{polarity}",
                weight=clamp_weight(tier, 0.4 + 0.05 * step),
                org_id=org,
                user_id=f"user-{sid}",
                agent_id="agent-shared",
                scope=MemoryScope.USER,
                context={"topic": topic, "polarity": polarity},
                created_at=now,
                last_accessed_at=now,
            )
            await working.store(mem, actor=Actor.AGENT)
            await asyncio.sleep(0)

        # Phase 2: Session close consolidates in RAM, then commits once (or twice on retry).
        consolidated = _consolidate_working_set(list(working._memories))
        live_count = sum(1 for m in consolidated if not m.deleted)
        deleted_count = sum(1 for m in consolidated if m.deleted)

        attempts = 2 if idx % 2 == 0 else 1
        for _ in range(attempts):
            async with flush_lock:
                for rec in consolidated:
                    await durable.store(rec, actor=Actor.SYSTEM)

        return sid, org, live_count, deleted_count

    try:
        outcomes = await asyncio.gather(*(_run_session(i) for i in range(num_sessions)))
        total_live = 0
        total_deleted = 0
        observed_total = 0
        for sid, org, live_c, del_c in outcomes:
            total_live += live_c
            total_deleted += del_c
            rows = await durable.list_by_scope(org_id=org, user_id=f"user-{sid}", min_weight=0.0, limit=500)
            assert len(rows) == live_c
            assert all(r.org_id == org and r.user_id == f"user-{sid}" and not r.deleted for r in rows)
            observed_total += len(rows)
        assert observed_total == total_live

        # Cross-user privacy inside same org: unrelated user sees zero rows.
        for idx in range(4):
            stranger = await durable.list_by_scope(
                org_id=f"org-{idx}", user_id="user-outsider", min_weight=0.0, limit=500
            )
            assert stranger == []

        # Verify soft-deleted absorbed records are preserved in DB (audit trail, never purged).
        cursor = await conn.execute("SELECT COUNT(*) FROM episodic_memories WHERE deleted = 1")
        row = await cursor.fetchone()
        assert row is not None
        assert row[0] == total_deleted
    finally:
        await conn.close()


# ---------------------------------------------------------------------------
# I38 Extension (ADR-121626-1bd9): Bounded SessionWorkingSetManager stateful model
# ---------------------------------------------------------------------------

_MANAGED_SESSIONS = ("ms-alpha", "ms-beta", "ms-gamma", "ms-delta")
_MANAGED_ORG = {
    "ms-alpha": "org-a",
    "ms-beta": "org-b",
    "ms-gamma": "org-a",
    "ms-delta": "org-b",
}
_MANAGED_WORKSPACE = {
    "ms-alpha": "ws-a",
    "ms-beta": "ws-b",
    "ms-gamma": "ws-a",
    "ms-delta": "ws-b",
}


class _ManagedSessionWorkingSetMachine(RuleBasedStateMachine):
    """I38 stateful model for bounded SessionWorkingSetManager (LRU, idle TTL, RAM cap, shutdown)."""

    def __init__(self) -> None:
        super().__init__()
        self._loop = asyncio.new_event_loop()
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_path = Path(self._tmpdir.name) / "managed_working_sets.sqlite3"
        self._conn: aiosqlite.Connection | None = None
        self._durable: SqliteEpisodicStore | None = None
        self._manager: SessionWorkingSetManager | None = None
        self._mono_clock = 1000.0
        self._wall_clock = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        self._seq = 0
        self._max_active_sessions = 2
        self._max_total_bytes = 6_000
        self._max_session_bytes = 4_000
        self._idle_ttl_seconds = 60.0
        # Track every episode ever accepted by the manager so we can prove conservation
        # across evictions, rehydrations, checkpoints, closes, and graceful shutdowns.
        self._accepted_by_session: dict[str, set[str]] = {sid: set() for sid in _MANAGED_SESSIONS}

    def _run(self, coro: Any) -> Any:
        return self._loop.run_until_complete(coro)

    def teardown(self) -> None:
        if self._manager is not None:
            self._run(self._manager.close_all())
        if self._conn is not None:
            self._run(self._conn.close())
            self._conn = None
        self._loop.close()
        self._tmpdir.cleanup()

    @initialize()
    def setup_manager(self) -> None:
        async def _init() -> tuple[aiosqlite.Connection, SqliteEpisodicStore]:
            conn = await aiosqlite.connect(str(self._db_path))
            store = SqliteEpisodicStore(conn, exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
            await store.ensure_schema()
            return conn, store

        self._conn, self._durable = self._run(_init())
        self._manager = SessionWorkingSetManager(
            durable_store=self._durable,
            max_active_sessions=self._max_active_sessions,
            idle_ttl_seconds=self._idle_ttl_seconds,
            max_total_bytes=self._max_total_bytes,
            max_session_bytes=self._max_session_bytes,
            checkpoint_every_n_turns=3,
            similarity_fn=_topic_similarity,
            contradiction_fn=_topic_contradiction,
            clock=lambda: self._mono_clock,
        )

    @rule(
        sid=st.sampled_from(_MANAGED_SESSIONS),
        topic=st.sampled_from(_TOPICS),
        polarity=st.sampled_from(("pos", "neg")),
        tier=st.sampled_from(_TIERS),
        weight=st.floats(min_value=0.05, max_value=1.0, allow_nan=False, allow_infinity=False),
        pad_len=st.integers(min_value=0, max_value=700),
    )
    def write_managed_episode(
        self,
        sid: str,
        topic: str,
        polarity: str,
        tier: MemoryTier,
        weight: float,
        pad_len: int,
    ) -> None:
        """Write an episode through SessionWorkingSetManager (may trigger LRU/RAM eviction or cap)."""
        assert self._manager is not None
        self._mono_clock += 1.0
        self._seq += 1
        mem = EpisodicMemory(
            memory_id=f"{sid}-m{self._seq}",
            tier=tier,
            content=f"{topic}:{polarity}:{self._seq}:" + ("x" * pad_len),
            weight=clamp_weight(tier, weight),
            org_id=_MANAGED_ORG[sid],
            user_id=f"user-{sid}",
            agent_id=f"agent-{sid}",
            scope=MemoryScope.USER,
            context={"topic": topic, "polarity": polarity, "session_id": sid},
            created_at=self._wall_clock,
            last_accessed_at=self._wall_clock,
        )
        scope = RehydrateScope(org_id=_MANAGED_ORG[sid], user_id=f"user-{sid}")
        try:
            self._run(
                self._manager.record_episode(
                    _MANAGED_WORKSPACE[sid],
                    sid,
                    mem,
                    rehydrate_scope=scope,
                )
            )
            self._accepted_by_session[sid].add(mem.memory_id)
        except SessionMemoryLimitError:
            # Cap refusal must leave bounds intact and never record the rejected episode.
            pass

    @rule(delta_seconds=st.floats(min_value=10.0, max_value=120.0, allow_nan=False))
    def advance_clock_and_reap_idle(self, delta_seconds: float) -> None:
        """Advance monotonic clock and run idle-TTL eviction."""
        assert self._manager is not None
        self._mono_clock += delta_seconds
        self._run(self._manager.reap_idle())

    @rule(sid=st.sampled_from(_MANAGED_SESSIONS))
    def close_managed_session(self, sid: str) -> None:
        """Close (or redundantly re-close) one session to verify idempotent consolidation."""
        assert self._manager is not None
        self._run(self._manager.close_session(_MANAGED_WORKSPACE[sid], sid))

    @rule()
    def graceful_shutdown_flush(self) -> None:
        """Flush and evict all active working sets (models pod SIGTERM -> Container.aclose())."""
        assert self._manager is not None
        self._run(self._manager.close_all())
        assert self._manager.stats().active_sessions == 0

    @rule(hours=st.integers(min_value=1, max_value=24))
    def run_durable_decay_managed(self, hours: int) -> None:
        """Run decay on durable SQLite store and verify tier floors hold."""
        assert self._durable is not None
        self._wall_clock = self._wall_clock + timedelta(hours=hours)
        driver = EpisodicDecayDriver(self._durable, interval_s=3600.0)
        tick = self._run(driver.run_once(now=self._wall_clock))
        assert tick is not None
        for sid in _MANAGED_SESSIONS:
            rows = self._run(
                self._durable.list_by_scope(
                    org_id=_MANAGED_ORG[sid],
                    user_id=f"user-{sid}",
                    min_weight=0.0,
                    limit=500,
                )
            )
            for row in rows:
                assert row.weight >= clamp_weight(row.tier, float("-inf")) - 1e-9

    @invariant()
    def bounds_isolation_and_conservation_hold(self) -> None:
        """Verify pod bounds, cross-session isolation, and exact conservation across RAM + DB."""
        assert self._manager is not None
        assert self._durable is not None
        assert self._conn is not None

        stats = self._manager.stats()
        assert stats.active_sessions <= self._max_active_sessions
        assert stats.total_estimated_bytes <= self._max_total_bytes
        assert stats.consolidations_failed == 0

        # Active sessions strictly obey per-session cap and remain mutually isolated.
        for key, ws in self._manager._sessions.items():
            assert ws.estimated_bytes <= self._max_session_bytes
            sid = key[1]
            for rec in ws.episodes():
                assert rec.org_id == _MANAGED_ORG[sid]
                assert rec.user_id == f"user-{sid}"

        # Query ALL durable rows (live + soft-deleted) to prove zero silent loss on eviction/close.
        async def _all_durable_ids() -> tuple[set[str], set[str]]:
            assert self._conn is not None
            cur = await self._conn.execute("SELECT memory_id, deleted FROM episodic_memories")
            rows = await cur.fetchall()
            live = {str(r[0]) for r in rows if not r[1]}
            deleted = {str(r[0]) for r in rows if r[1]}
            return live, deleted

        durable_live, durable_deleted = self._run(_all_durable_ids())
        durable_all = durable_live | durable_deleted

        # Every accepted episode MUST exist either in durable storage (live or soft-deleted)
        # OR in its currently-active session working set — NEVER silently dropped.
        for sid in _MANAGED_SESSIONS:
            ws_key = (_MANAGED_WORKSPACE[sid], sid)
            active_ws = self._manager._sessions.get(ws_key)
            ram_ids = {m.memory_id for m in active_ws.episodes()} if active_ws is not None else set()
            for mid in self._accepted_by_session[sid]:
                assert mid in durable_all or mid in ram_ids, f"lost accepted episode {mid}"

            # Durable scoped reads never return duplicates, deleted rows, or foreign-org rows.
            scoped = self._run(
                self._durable.list_by_scope(
                    org_id=_MANAGED_ORG[sid],
                    user_id=f"user-{sid}",
                    min_weight=0.0,
                    limit=500,
                )
            )
            scoped_ids = [r.memory_id for r in scoped]
            assert len(scoped_ids) == len(set(scoped_ids))
            for r in scoped:
                assert r.org_id == _MANAGED_ORG[sid]
                assert r.user_id == f"user-{sid}"
                assert not r.deleted
                assert r.memory_id not in durable_deleted

        # Stranger isolation in both orgs.
        for org in ("org-a", "org-b"):
            assert (
                self._run(self._durable.list_by_scope(org_id=org, user_id="user-stranger", min_weight=0.0, limit=500))
                == []
            )


TestManagedSessionWorkingSetStateMachine = _ManagedSessionWorkingSetMachine.TestCase
TestManagedSessionWorkingSetStateMachine.settings = settings(
    max_examples=25,
    stateful_step_count=25,
    deadline=None,
)


async def test_concurrent_close_and_rehydration_race_preserves_all_records(
    tmp_path: Path,
) -> None:
    """Interleaved concurrent close_session + new-turn writes preserve 100% of records in SQLite."""
    db_path = tmp_path / "race_managed.sqlite3"
    conn = await aiosqlite.connect(str(db_path))
    durable = SqliteEpisodicStore(conn, exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
    await durable.ensure_schema()

    mgr = SessionWorkingSetManager(
        durable_store=durable,
        max_active_sessions=4,
        idle_ttl_seconds=60.0,
        max_total_bytes=64 * 1024,
        max_session_bytes=16 * 1024,
        checkpoint_every_n_turns=0,
        similarity_fn=_topic_similarity,
        contradiction_fn=_topic_contradiction,
    )
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)

    async def _hammer_session(idx: int) -> tuple[str, str, set[str]]:
        sid = f"race-s{idx}"
        org = f"org-{idx % 2}"
        ws_id = f"ws-{idx % 2}"
        scope = RehydrateScope(org_id=org, user_id=f"user-{sid}")
        written: set[str] = set()

        for step in range(8):
            mid = f"{sid}-step-{step}"
            mem = EpisodicMemory(
                memory_id=mid,
                tier=_TIERS[step % len(_TIERS)],
                content=f"{sid}:unique-topic-{step}",
                weight=clamp_weight(_TIERS[step % len(_TIERS)], 0.6),
                org_id=org,
                user_id=f"user-{sid}",
                agent_id="agent-race",
                scope=MemoryScope.USER,
                context={"topic": f"unique-{step}", "polarity": "pos", "session_id": sid},
                created_at=now,
                last_accessed_at=now,
            )
            # Race a write against a concurrent close on every odd step.
            if step % 2 == 1:
                await asyncio.gather(
                    mgr.close_session(ws_id, sid),
                    mgr.record_episode(ws_id, sid, mem, rehydrate_scope=scope),
                )
            else:
                await mgr.record_episode(ws_id, sid, mem, rehydrate_scope=scope)
            written.add(mid)
        return sid, org, written

    try:
        results = await asyncio.gather(*(_hammer_session(i) for i in range(6)))
        await mgr.close_all()
        assert mgr.stats().active_sessions == 0

        for sid, org, expected_ids in results:
            rows = await durable.list_by_scope(org_id=org, user_id=f"user-{sid}", min_weight=0.0, limit=500)
            assert {r.memory_id for r in rows} == expected_ids
    finally:
        await conn.close()
