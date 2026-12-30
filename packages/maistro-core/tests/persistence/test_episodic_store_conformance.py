"""SPEC-083026-ba26: episodic memory against stores that actually persist.

`episodic_memories` had a table, an index and no code. The only `EpisodicStore`
was a list on the heap, and the container wired it whatever the database URL
said — so ADR-080's seven tiers, its reinforcement counts and its weight floors
were all properties of one process's uptime (#710).

These drive the real stores. The PostgreSQL cases refuse to run against
anything but a real server: a fake connection enforces no unique constraint and
no column type, so it cannot fail on the upsert or on a field the migration
forgot, which is most of what is under test here.

"Survives a restart" is shown by a *second store on a second connection* — a
new pool for PostgreSQL, a reopened file for SQLite. Re-reading through the same
object would prove only that the object remembers.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import pytest

from maistro.memory.episodic.store import InMemoryEpisodicStore
from maistro.memory.episodic.tiers import clamp_weight
from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.scopes import MemoryAccess
from maistro.persistence.episodic_rows import COLUMNS
from maistro.persistence.pg_episodic import PgEpisodicStore
from maistro.types.memory import (
    REINFORCE_DELTA,
    EpisodicMemory,
    MemoryOwnerRequired,
    MemoryProvenance,
    MemoryScope,
    MemoryTier,
)

from .conftest import postgres_dsn

pytest.importorskip("aiosqlite")
import aiosqlite

pytestmark = [pytest.mark.contract("behavioral")]

_LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)
ACCESS = MemoryAccess(agent_id="agent-1", principal_id="agent-1")


def _memory(memory_id: str, **fields: Any) -> EpisodicMemory:
    fields.setdefault("content", f"a note about {memory_id}")
    fields.setdefault("org_id", "org-a")
    fields.setdefault("agent_id", "agent-1")
    fields.setdefault("scope", MemoryScope.ORGANIZATION)
    return EpisodicMemory(memory_id=memory_id, **fields)


async def _sqlite_store(path: str) -> tuple[Any, Any]:
    from maistro.persistence.sqlite_episodic import SqliteEpisodicStore

    conn = await aiosqlite.connect(path)
    store = SqliteEpisodicStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await store.ensure_schema()
    return store, conn


@pytest.fixture
async def sqlite_file(tmp_path: Any) -> AsyncIterator[str]:
    yield str(tmp_path / "episodic.sqlite3")


@pytest.fixture(params=["sqlite", "postgres"])
async def durable_store(
    request: pytest.FixtureRequest, pg_pool: Any, sqlite_file: str
) -> AsyncIterator[Any]:
    """One durable store per backend. Skips PostgreSQL when none is configured."""
    if request.param == "sqlite":
        store, conn = await _sqlite_store(sqlite_file)
        try:
            yield store
        finally:
            await conn.close()
        return
    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    store = PgEpisodicStore(pg_pool, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await store.ensure_schema()
    yield store


class TestAMemoryOutlivesItsProcess:
    @pytest.mark.ac("SPEC-083026-ba26/AC-1")
    async def test_a_sqlite_memory_is_there_after_a_reopen(self, sqlite_file: str) -> None:
        store, conn = await _sqlite_store(sqlite_file)
        await store.store(_memory("m1", tier=MemoryTier.LESSON, weight=0.7, reinforcement_count=3))
        await store.reinforce("m1", delta=0.05)
        await conn.close()

        reopened, conn2 = await _sqlite_store(sqlite_file)
        try:
            [found] = await reopened.list_by_scope(access=ACCESS)
        finally:
            await conn2.close()

        assert found.memory_id == "m1"
        assert found.tier is MemoryTier.LESSON
        assert found.reinforcement_count == 4
        assert found.weight == pytest.approx(0.75)

    @pytest.mark.ac("SPEC-083026-ba26/AC-1")
    async def test_a_postgres_memory_is_there_on_another_pool(self, pg_pool: Any) -> None:
        if pg_pool is None:
            pytest.skip("MAISTRO_TEST_PG_DSN is not set")
        asyncpg = pytest.importorskip("asyncpg")
        store = PgEpisodicStore(pg_pool, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        await store.ensure_schema()
        await store.store(_memory("m1", tier=MemoryTier.WISDOM, weight=0.9))
        await store.reinforce("m1", delta=0.02)

        other = await asyncpg.create_pool(postgres_dsn(), min_size=1, max_size=2)
        try:
            [found] = await PgEpisodicStore(
                other, exposure_mode=MemoryExposureMode.AGENT_MANAGED
            ).list_by_scope(access=ACCESS)
        finally:
            await other.close()

        assert found.memory_id == "m1"
        assert found.tier is MemoryTier.WISDOM
        assert found.reinforcement_count == 1

    async def test_storing_the_same_id_twice_leaves_one_row(self, durable_store: Any) -> None:
        """`memory_id` is unique on the table, so the second store is an upsert.
        `InMemoryEpisodicStore` appends and would hold two — a difference worth
        pinning, because every other method here addresses a memory by that id
        and two rows would make "the" memory ambiguous."""
        await durable_store.store(_memory("m1", content="first"))
        await durable_store.store(_memory("m1", content="second"))

        found = await durable_store.list_by_scope(access=ACCESS)
        assert [m.content for m in found] == ["second"]


class TestTheRowHoldsTheRecord:
    @pytest.mark.ac("SPEC-083026-ba26/AC-2")
    async def test_the_four_added_fields_survive_the_round_trip(self, durable_store: Any) -> None:
        """`project_id`, `decay_rate`, `shared` and `flagged_for_review` were on
        the dataclass and absent from the table until migration 025."""
        await durable_store.store(
            _memory(
                "m1",
                project_id="proj-1",
                decay_rate=0.5,
                shared=True,
                flagged_for_review=True,
                context={"why": "because"},
                source="a-test",
            )
        )
        [found] = await durable_store.list_by_scope(
            access=MemoryAccess(agent_id="agent-1", principal_id="agent-1", project_id="proj-1")
        )

        assert found.project_id == "proj-1"
        assert found.decay_rate == pytest.approx(0.5)
        assert found.shared is True
        assert found.flagged_for_review is True
        assert found.context == {"why": "because"}
        assert found.source == "a-test"

    @pytest.mark.ac("SPEC-083026-ba26/AC-2")
    async def test_a_memory_stored_with_none_of_them_reads_back_as_the_defaults(
        self, durable_store: Any
    ) -> None:
        await durable_store.store(_memory("m1"))
        [found] = await durable_store.list_by_scope(access=ACCESS)

        assert found.project_id == ""
        assert found.shared is False
        assert found.flagged_for_review is False
        assert found.context == {}
        assert found.decay_rate == pytest.approx(EpisodicMemory().decay_rate)

    async def test_the_timestamps_come_back_aware(self, durable_store: Any) -> None:
        """`tick_decay` subtracts `last_accessed_at` from an aware `now`; a naive
        value there raises. SQLite stores text and has no idea it is a moment,
        so the mapping is where this has to be settled."""
        await durable_store.store(_memory("m1", last_accessed_at=_LONG_AGO))
        [found] = await durable_store.list_by_scope(access=ACCESS)

        assert found.last_accessed_at.tzinfo is not None
        assert found.last_accessed_at == _LONG_AGO

    async def test_a_project_filter_selects_without_a_scope(self, durable_store: Any) -> None:
        await durable_store.store(_memory("m1", project_id="proj-1"))
        await durable_store.store(_memory("m2", project_id="proj-2"))

        found = await durable_store.list_by_scope(
            access=MemoryAccess(agent_id="agent-1", principal_id="agent-1", project_id="proj-1")
        )
        assert [m.memory_id for m in found] == ["m1"]


class TestScopeFilteringIsTheServersWork:
    @pytest.mark.ac("SPEC-083026-ba26/AC-4")
    async def test_the_plan_applies_the_scope_predicate(self, pg_pool: Any) -> None:
        """`EXPLAIN` on the query that actually runs, built by
        `_scoped_list_query` — the property is that the server filters, and that
        is only visible in a plan. A hand-copied query would prove nothing about
        the one the store issues (#188)."""
        if pg_pool is None:
            pytest.skip("MAISTRO_TEST_PG_DSN is not set")
        from maistro.persistence.pg_episodic import _scoped_list_query

        sql, params = _scoped_list_query(
            access=MemoryAccess(agent_id="a1", principal_id="a1"),
            min_weight=0.0,
            limit=50,
        )
        async with pg_pool.acquire() as conn:
            plan = "\n".join(
                row["QUERY PLAN"] for row in await conn.fetch(f"EXPLAIN {sql}", *params)
            )

        assert "agent_id" in plan

    @pytest.mark.ac("SPEC-083026-ba26/AC-4")
    async def test_a_memory_outside_the_scope_is_never_returned(self, durable_store: Any) -> None:
        await durable_store.store(_memory("mine", org_id="org-a"))
        await durable_store.store(_memory("theirs", agent_id="agent-2", org_id="org-b"))
        await durable_store.store(
            _memory("their-global", agent_id="agent-2", org_id="org-b", scope=MemoryScope.GLOBAL)
        )

        found = await durable_store.list_by_scope(access=ACCESS)
        assert [m.memory_id for m in found] == ["mine"]


class TestTheDecayLadderIsDurable:
    @pytest.mark.ac("SPEC-083026-ba26/AC-5")
    async def test_a_sweep_reports_what_the_in_memory_sweep_reports(
        self, durable_store: Any
    ) -> None:
        """Counted against `InMemoryEpisodicStore`, not against numbers written
        into the test. `DecaySweep` distinguishes "decayed" from "at_floor", and
        a memory already resting on its floor is swept without moving — a
        distinction hard-coded expectations get wrong (this test did, first
        time round) and the reference store cannot."""
        volatile = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        corpus = [
            _memory("observation", tier=MemoryTier.OBSERVATION, weight=0.5),
            _memory("wisdom", tier=MemoryTier.WISDOM, weight=0.9),
            _memory("lesson", tier=MemoryTier.LESSON, weight=0.8),
        ]
        for memory in corpus:
            await volatile.store(memory)
            await durable_store.store(memory)
        moment = datetime.now(UTC) + timedelta(hours=10)

        mine = await durable_store.apply_decay(now=moment)
        theirs = await volatile.apply_decay(now=moment)

        assert mine == theirs
        assert (mine.scanned, mine.decayed, mine.at_floor) == (3, 2, 1)

    @pytest.mark.ac("SPEC-083026-ba26/AC-5")
    async def test_the_decayed_weights_are_still_there_for_the_next_reader(
        self, durable_store: Any
    ) -> None:
        memory = _memory("observation", tier=MemoryTier.OBSERVATION, weight=0.5)
        moment = memory.last_accessed_at + timedelta(hours=10)
        await durable_store.store(memory)

        await durable_store.apply_decay(now=moment)

        [found] = await durable_store.list_by_scope(access=ACCESS)
        assert found.weight == pytest.approx(0.4)
        assert found.last_accessed_at == moment

    @pytest.mark.ac("SPEC-083026-ba26/AC-5")
    async def test_a_wisdom_memory_does_not_fall_below_its_floor(self, durable_store: Any) -> None:
        """The wisdom floor is ADR-080's "structurally unforgettable" promise.
        Making it a property of the database rather than of one process's uptime
        is what #710 is for."""
        floor = clamp_weight(MemoryTier.WISDOM, float("-inf"))
        await durable_store.store(
            _memory("wisdom", tier=MemoryTier.WISDOM, weight=0.9, last_accessed_at=_LONG_AGO)
        )

        sweep = await durable_store.apply_decay()

        [found] = await durable_store.list_by_scope(access=ACCESS)
        assert found.weight == pytest.approx(floor)
        assert sweep.at_floor == 1

    async def test_a_deleted_memory_is_not_swept(self, durable_store: Any) -> None:
        await durable_store.store(_memory("gone", deleted=True))
        assert (await durable_store.apply_decay()).scanned == 0


class TestTheThreeStoresAgree:
    @pytest.mark.ac("SPEC-083026-ba26/AC-6")
    async def test_retrieve_and_list_return_the_same_memories(self, durable_store: Any) -> None:
        volatile = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        corpus = [
            _memory("alpha", content="postgres notes on indexes", weight=0.8),
            _memory("beta", content="notes on decay", weight=0.6),
            _memory("gamma", content="unrelated", weight=0.4),
            _memory("delta", content="postgres decay notes", weight=0.2),
        ]
        for memory in corpus:
            await volatile.store(memory)
            await durable_store.store(memory)

        assert [
            m.memory_id for m in await durable_store.retrieve("postgres notes", access=ACCESS)
        ] == [m.memory_id for m in await volatile.retrieve("postgres notes", access=ACCESS)]
        assert [m.memory_id for m in await durable_store.list_by_scope(access=ACCESS)] == [
            m.memory_id for m in await volatile.list_by_scope(access=ACCESS)
        ]

    @pytest.mark.ac("SPEC-083026-ba26/AC-6")
    async def test_reinforce_moves_the_weight_the_same_way(self, durable_store: Any) -> None:
        volatile = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        memory = _memory("m1", tier=MemoryTier.OPINION, weight=0.5)
        await volatile.store(memory)
        await durable_store.store(memory)

        await volatile.reinforce("m1", delta=0.2)
        await durable_store.reinforce("m1", delta=0.2)

        [mine] = await durable_store.list_by_scope(access=ACCESS)
        [theirs] = await volatile.list_by_scope(access=ACCESS)
        assert mine.weight == pytest.approx(theirs.weight)
        assert mine.reinforcement_count == theirs.reinforcement_count

    async def test_reinforcing_a_memory_that_is_not_there_is_not_an_error(
        self, durable_store: Any
    ) -> None:
        """`InMemoryEpisodicStore.reinforce` walks its list and falls off the
        end. The durable stores must do the same rather than raise: the caller
        is a feedback path, and a missing memory is not its failure."""
        await durable_store.reinforce("never-stored", delta=0.1)

    async def test_a_min_weight_floor_selects_the_same_set(self, durable_store: Any) -> None:
        volatile = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        for memory in (_memory("heavy", weight=0.8), _memory("light", weight=0.1)):
            await volatile.store(memory)
            await durable_store.store(memory)

        assert [
            m.memory_id for m in await durable_store.list_by_scope(access=ACCESS, min_weight=0.5)
        ] == [m.memory_id for m in await volatile.list_by_scope(access=ACCESS, min_weight=0.5)]


def _named_columns(statement: str) -> list[str]:
    """The column list of an `INSERT INTO … ( … ) VALUES` statement."""
    body = re.search(r"\(([^)]*)\)\s*VALUES", statement, re.S)
    assert body is not None, "statement is not an INSERT … VALUES"
    return [name.strip() for name in body.group(1).split(",")]


class TestTheLiteralUpsertsMatchTheColumnList:
    """The upserts are written out rather than assembled from `COLUMNS`.

    Bandit's B608 flags SQL built by string formatting and this repo runs it at
    a strict zero baseline, so the literal is the honest answer rather than a
    `# nosec` on an injection warning. What the assembled version bought was
    that the statement could not drift from `COLUMNS`; these tests buy it back.
    """

    def test_the_postgres_upsert_names_every_column_in_order(self) -> None:
        from maistro.persistence.pg_episodic import _UPSERT

        assert _named_columns(_UPSERT) == list(COLUMNS)
        assert _UPSERT.count(f"${len(COLUMNS)}") == 1
        assert f"${len(COLUMNS) + 1}" not in _UPSERT

    def test_the_sqlite_upsert_names_every_column_in_order(self) -> None:
        from maistro.persistence.sqlite_episodic import _UPSERT

        assert _named_columns(_UPSERT) == list(COLUMNS)
        assert _UPSERT.count("?") == len(COLUMNS)

    def test_every_column_but_the_key_is_updated_on_conflict(self) -> None:
        """A column missing from the SET clause keeps its first-stored value
        forever — a silent half-update, which is worse than a failed one."""
        from maistro.persistence.pg_episodic import _UPSERT as pg_upsert
        from maistro.persistence.sqlite_episodic import _UPSERT as sqlite_upsert

        for statement, keyword in ((pg_upsert, "EXCLUDED"), (sqlite_upsert, "excluded")):
            updated = statement.split("DO UPDATE SET", 1)[1]
            assert [
                name for name in COLUMNS[1:] if f"{name} = {keyword}.{name}" in updated
            ] == list(COLUMNS[1:])
            assert f"memory_id = {keyword}.memory_id" not in updated


class TestAMemoryHasAnIdentityOfItsOwn:
    """`EpisodicMemory.memory_id` used to default to `""`.

    `TuringMemoryBridge.store_episode` constructs one without an id, so every
    episode shared that default. The in-memory store appended them all and only
    the ids were wrong; `ON CONFLICT (memory_id)` turned the same gap into each
    episode overwriting the last (Codex, #710).
    """

    async def test_two_memories_stored_without_an_id_are_two_memories(
        self, durable_store: Any
    ) -> None:
        first = EpisodicMemory(
            content="first", org_id="org-a", agent_id="agent-1", scope=MemoryScope.ORGANIZATION
        )
        second = EpisodicMemory(
            content="second", org_id="org-a", agent_id="agent-1", scope=MemoryScope.ORGANIZATION
        )

        await durable_store.store(first)
        await durable_store.store(second)

        found = await durable_store.list_by_scope(access=ACCESS)
        assert sorted(m.content for m in found) == ["first", "second"]
        assert first.memory_id != second.memory_id

    async def test_the_store_returns_the_id_it_filed_the_memory_under(
        self, durable_store: Any
    ) -> None:
        memory = EpisodicMemory(
            content="x", org_id="org-a", agent_id="agent-1", scope=MemoryScope.ORGANIZATION
        )

        memory_id = await durable_store.store(memory)

        await durable_store.reinforce(memory_id)
        [found] = await durable_store.list_by_scope(access=ACCESS)
        assert found.reinforcement_count == 1


class TestTwoWorkersReinforcingTheSameMemory:
    @pytest.mark.ac("SPEC-083026-ba26/AC-1")
    async def test_neither_feedback_event_is_lost(self, pg_pool: Any) -> None:
        """The read-modify-write is under a row lock. Without it both workers
        compute `count + 1` from one snapshot and one event disappears — and a
        durable store is exactly where two workers share a memory (Codex, #710).
        """
        if pg_pool is None:
            pytest.skip("MAISTRO_TEST_PG_DSN is not set")
        asyncpg = pytest.importorskip("asyncpg")
        store = PgEpisodicStore(pg_pool, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        await store.ensure_schema()
        memory_id = await store.store(_memory("shared", tier=MemoryTier.OPINION, weight=0.3))

        other = await asyncpg.create_pool(postgres_dsn(), min_size=2, max_size=4)
        try:
            await asyncio.gather(
                store.reinforce(memory_id, delta=0.1),
                PgEpisodicStore(other, exposure_mode=MemoryExposureMode.AGENT_MANAGED).reinforce(
                    memory_id, delta=0.1
                ),
            )
        finally:
            await other.close()

        [found] = await store.list_by_scope(access=ACCESS)
        assert found.reinforcement_count == 2
        assert found.weight == pytest.approx(0.5)

    async def test_a_reinforcement_default_is_the_shared_constant(self, durable_store: Any) -> None:
        """ADR-013: `REINFORCE_DELTA` is defined once and store implementations
        import it rather than re-spelling `0.05` (Codex, #710)."""
        memory_id = await durable_store.store(_memory("m1", tier=MemoryTier.OPINION, weight=0.4))

        await durable_store.reinforce(memory_id)

        [found] = await durable_store.list_by_scope(access=ACCESS)
        assert found.weight == pytest.approx(0.4 + REINFORCE_DELTA)


class TestEqualWeightsOrderTheSameEverywhere:
    @pytest.mark.ac("SPEC-083026-ba26/AC-6")
    async def test_the_three_stores_break_ties_the_same_way(self, durable_store: Any) -> None:
        """Every new memory defaults to weight 0.3, so `limit` cuts through an
        equal-weight group constantly. A stable sort on weight alone returns
        insertion order, which no SQL query reproduces (Codex, #710)."""
        volatile = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        for memory_id in ("gamma", "alpha", "beta"):
            memory = _memory(memory_id, weight=0.3)
            await volatile.store(memory)
            await durable_store.store(memory)

        mine = [m.memory_id for m in await durable_store.list_by_scope(access=ACCESS)]
        theirs = [m.memory_id for m in await volatile.list_by_scope(access=ACCESS)]
        assert mine == theirs == ["alpha", "beta", "gamma"]

    async def test_a_limit_through_a_tie_keeps_the_same_memories(self, durable_store: Any) -> None:
        volatile = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        for memory_id in ("gamma", "alpha", "beta"):
            memory = _memory(memory_id, weight=0.3)
            await volatile.store(memory)
            await durable_store.store(memory)

        mine = await durable_store.list_by_scope(access=ACCESS, limit=2)
        theirs = await volatile.list_by_scope(access=ACCESS, limit=2)
        assert [m.memory_id for m in mine] == [m.memory_id for m in theirs]


class TestTheContextSurvivesAsItselfOnAnyPool:
    _RICH: ClassVar[dict[str, Any]] = {
        "attempt": 2,
        "ok": True,
        "nested": {"a": [1, 2]},
        "note": "text",
    }

    @pytest.mark.ac("SPEC-083026-ba26/AC-2")
    async def test_values_keep_their_types(self, durable_store: Any) -> None:
        """`EpisodicMemory.context` is `dict[str, Any]` and the in-memory store
        keeps what it was handed, so a durable store that coerced to `str` would
        answer differently (Codex, #710)."""
        volatile = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        memory = _memory("m1", context=dict(self._RICH))
        await volatile.store(memory)
        await durable_store.store(memory)

        [mine] = await durable_store.list_by_scope(access=ACCESS)
        [theirs] = await volatile.list_by_scope(access=ACCESS)
        assert mine.context == self._RICH
        assert mine.context == theirs.context

    @pytest.mark.ac("SPEC-083026-ba26/AC-2")
    async def test_a_pool_without_the_json_codecs_can_still_write(self) -> None:
        """`create_container` accepts a caller-supplied pool, which need not
        carry the codecs `get_pool` registers. Handing asyncpg a `dict` there
        raises `DataError: expected str, got dict`; the statement binds text and
        casts server-side instead (Codex, #710).

        The stored value must be a JSON *object*, not a JSON string: passing the
        text uncast to a pool that *does* have the codecs would `json.dumps` it
        again, and `->>` would read nothing.
        """
        if not postgres_dsn():
            pytest.skip("MAISTRO_TEST_PG_DSN is not set")
        asyncpg = pytest.importorskip("asyncpg")

        raw = await asyncpg.create_pool(postgres_dsn(), min_size=1, max_size=2)
        try:
            store = PgEpisodicStore(raw, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
            await store.ensure_schema()
            async with raw.acquire() as conn:
                await conn.execute("TRUNCATE episodic_memories")
            await store.store(_memory("m1", context=dict(self._RICH)))

            [found] = await store.list_by_scope(access=ACCESS)
            async with raw.acquire() as conn:
                kind = await conn.fetchval("SELECT jsonb_typeof(context) FROM episodic_memories")
                attempt = await conn.fetchval("SELECT context->>'attempt' FROM episodic_memories")
        finally:
            await raw.close()

        assert found.context == self._RICH
        assert kind == "object"
        assert attempt == "2"

    @pytest.mark.ac("SPEC-083026-ba26/AC-2")
    async def test_a_pool_with_the_json_codecs_stores_an_object_not_a_string(
        self, pg_pool: Any
    ) -> None:
        """The other half, and the reason the parameter is cast rather than
        merely serialized: `get_pool` registers `encoder=json.dumps`, so text
        bound straight to a `jsonb` parameter is encoded a second time and the
        column holds a JSON *string* that `->>` reads nothing out of.

        `jsonb_typeof` is the assertion because a tolerant reader hides this:
        `json.loads` of the double-encoded value returns the original text, and
        this module's `_context` then parses that back into the right mapping.
        The record looks correct and the column is wrong.
        """
        if pg_pool is None:
            pytest.skip("MAISTRO_TEST_PG_DSN is not set")
        store = PgEpisodicStore(pg_pool, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        await store.ensure_schema()
        await store.store(_memory("m1", context=dict(self._RICH)))

        async with pg_pool.acquire() as conn:
            kind = await conn.fetchval("SELECT jsonb_typeof(context) FROM episodic_memories")
            attempt = await conn.fetchval("SELECT context->>'attempt' FROM episodic_memories")

        [found] = await store.list_by_scope(access=ACCESS)
        assert found.context == self._RICH
        assert kind == "object"
        assert attempt == "2"


async def _orphan(store: Any, memory_id: str) -> None:
    """Leave a stored row ownerless, the state migration 084 keeps for legacy rows."""
    conn = getattr(store, "_conn", None)
    if conn is not None:
        await conn.execute(
            "UPDATE episodic_memories SET agent_id = NULL WHERE memory_id = ?",
            (memory_id,),
        )
        await conn.commit()
        return
    async with store._pool.acquire() as pg:
        await pg.execute(
            "UPDATE episodic_memories SET agent_id = NULL WHERE memory_id = $1",
            memory_id,
        )


class TestMaintenanceOwnership:
    async def test_claim_makes_an_ownerless_row_readable(self, durable_store: Any) -> None:
        await durable_store.store(_memory("orphan", content="needs an owner"))
        await _orphan(durable_store, "orphan")

        assert await durable_store.list_owned("agent-1") == []
        assert await durable_store.claim_unowned("agent-1") == 1
        [found] = await durable_store.list_owned("agent-1")
        assert found.memory_id == "orphan"
        assert found.agent_id == "agent-1"
        assert found.content == "needs an owner"

    async def test_claim_refuses_a_blank_owner(self, durable_store: Any) -> None:
        with pytest.raises(MemoryOwnerRequired):
            await durable_store.claim_unowned("")

    async def test_delete_contributions_keeps_the_record(self, durable_store: Any) -> None:
        await durable_store.store(
            _memory(
                "shared",
                content="team note",
                provenance=MemoryProvenance(contributors=["u1", "u2"], evidence_refs=["ev-1"]),
            )
        )

        assert await durable_store.delete_contributions("u1") == 1
        [found] = await durable_store.list_owned("agent-1")
        assert found.content == "team note"
        assert found.provenance.contributors == ["u2"]
        assert found.provenance.evidence_refs == ["ev-1"]

    async def test_delete_contributions_refuses_a_blank_principal(self, durable_store: Any) -> None:
        with pytest.raises(ValueError, match="principal id must not be blank"):
            await durable_store.delete_contributions(" ")
