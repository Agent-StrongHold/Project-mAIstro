"""Store-level M4-B lifecycle operations on the SQLite twin (#2941, ADR-100126-8c2d).

The rules live in `maistro.memory.learnings.lifecycle` and the in-memory
twin's behavior is pinned by `tests/memory/learnings/test_learning_lifecycle_store.py`;
these tests pin the SQLite twin to the *same* semantics — same scope rules,
same floors, same merge rule — so a caller cannot tell the backends apart by
getting a different answer. The durable-specific cases (a NULL confidence
staying unmeasured, a restart carrying the moved state) are pinned too.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import aiosqlite
import pytest

from maistro.memory.exposure import MemoryExposureMode, MemoryUndeclaredModeError
from maistro.persistence.sqlite_learnings import SqliteLearningStore
from maistro.protocols.memory import LearningLifecycleStore, LearningStore
from maistro.types.memory import ANTI_PATTERN_CONFIDENCE_FLOOR, EpistemicType, Learning

pytestmark = [pytest.mark.contract("behavioral")]

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
async def store() -> Any:
    conn = await aiosqlite.connect(":memory:")
    s = SqliteLearningStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await s.ensure_schema()
    yield s
    await conn.close()


def _lr(**overrides: object) -> Learning:
    keys = overrides.pop("keys", None)
    kwargs: dict[str, object] = {
        "trigger_keys": keys or ["deploy"],
        "learning": "do X not Y",
        "org_id": "org-1",
    }
    kwargs.update(overrides)
    return Learning(**kwargs)  # type: ignore[arg-type]


class TestProtocolConformance:
    async def test_sqlite_twin_runs_the_lifecycle(self, store: SqliteLearningStore) -> None:
        assert isinstance(store, LearningStore)
        assert isinstance(store, LearningLifecycleStore)


class TestPointRead:
    async def test_get_found_and_missing(self, store: SqliteLearningStore) -> None:
        lid = await store.store(_lr())
        assert (await store.get(lid)) is not None
        assert await store.get(999) is None

    async def test_get_org_narrows_when_given(self, store: SqliteLearningStore) -> None:
        lid = await store.store(_lr(org_id="org-1"))
        assert await store.get(lid, org_id="org-2") is None
        assert await store.get(lid, org_id="org-1") is not None


class TestReinforceContradict:
    async def test_reinforce_missing_id_is_none(self, store: SqliteLearningStore) -> None:
        assert await store.reinforce(42) is None

    async def test_reinforce_moves_the_row_and_stamps_the_anchor(
        self, store: SqliteLearningStore
    ) -> None:
        lid = await store.store(_lr())
        before = await store.get(lid)
        assert before is not None
        after = await store.reinforce(lid, org_id="org-1")
        assert after is not None
        assert after.reinforcement_count == 1
        assert after.confidence == pytest.approx(before.confidence + 0.05)
        # The decay anchor: a Run-confirmed learning stops decaying from its
        # birth instant.
        assert after.last_confirmed_at is not None
        persisted = await store.get(lid)
        assert persisted is not None
        assert persisted.reinforcement_count == 1
        assert persisted.confidence == pytest.approx(after.confidence)
        assert persisted.last_confirmed_at is not None

    async def test_contradict_moves_the_row_without_stamping_the_anchor(
        self, store: SqliteLearningStore
    ) -> None:
        lid = await store.store(_lr())
        before = await store.get(lid)
        assert before is not None
        after = await store.contradict(lid, org_id="org-1")
        assert after is not None
        assert after.contradiction_count == 1
        assert after.confidence == pytest.approx(before.confidence - 0.05)
        # A contradiction is not a confirmation: the decay anchor is untouched.
        assert after.last_confirmed_at is None

    async def test_contradict_respects_org_scope(self, store: SqliteLearningStore) -> None:
        lid = await store.store(_lr(org_id="org-1"))
        assert await store.contradict(lid, org_id="org-2") is None
        row = await store.get(lid)
        assert row is not None
        assert row.contradiction_count == 0

    async def test_reinforce_respects_org_scope(self, store: SqliteLearningStore) -> None:
        lid = await store.store(_lr(org_id="org-1"))
        assert await store.reinforce(lid, org_id="org-2") is None
        row = await store.get(lid)
        assert row is not None
        assert row.reinforcement_count == 0

    async def test_unmeasured_row_stays_unmeasured(self, store: SqliteLearningStore) -> None:
        # A legacy row with a NULL confidence has never been measured. The
        # counters and the anchor still move, but the confidence stays NULL:
        # writing a value would fabricate a measurement the row never earned,
        # and a fabricated one could ride a promotion gate it did not pay for.
        await store._conn.execute(
            "INSERT INTO learnings (trigger_keys, learning, org_id) VALUES (?, ?, ?)",
            ('["deploy"]', "a legacy belief", "org-1"),
        )
        await store._conn.commit()
        cursor = await store._conn.execute(
            "SELECT id FROM learnings WHERE learning = 'a legacy belief'"
        )
        raw = await cursor.fetchone()
        assert raw is not None
        lid = int(raw[0])

        reinforced = await store.reinforce(lid, org_id="org-1")
        assert reinforced is not None
        assert reinforced.reinforcement_count == 1
        assert reinforced.confidence is None

        contradicted = await store.contradict(lid, org_id="org-1")
        assert contradicted is not None
        assert contradicted.contradiction_count == 1
        assert contradicted.confidence is None

    async def test_contradict_floors_at_the_epistemic_floor(
        self, store: SqliteLearningStore
    ) -> None:
        # Failure knowledge is structurally unforgettable (ADR-100126-8c2d):
        # an anti-pattern's confidence never falls below its floor, however
        # many contradictions land.
        anti_id = await store.store(_lr(epistemic_type=EpistemicType.ANTI_PATTERN))
        after = await store.contradict(anti_id, delta=0.5, org_id="org-1")
        assert after is not None
        assert after.contradiction_count == 1
        assert after.confidence == pytest.approx(ANTI_PATTERN_CONFIDENCE_FLOOR)

        # An empirical row has a floor of 0.0: the same contradiction runs to
        # the bottom instead of stopping at the anti-pattern floor.
        empirical_id = await store.store(_lr(keys=["test"], learning="a different lesson"))
        empirical = await store.contradict(empirical_id, delta=0.5, org_id="org-1")
        assert empirical is not None
        assert empirical.confidence == pytest.approx(0.0)


class TestSupersede:
    async def test_supersede_unknown_id_raises(self, store: SqliteLearningStore) -> None:
        with pytest.raises(KeyError):
            await store.supersede(42, _lr())

    async def test_supersede_replaces_without_folding_into_the_old_row(
        self, store: SqliteLearningStore
    ) -> None:
        # The replacement overlaps the old row's keys; dedup must not fold it
        # back into the row being replaced (dedup probes active rows only, and
        # the old row is retired first).
        old_id = await store.store(_lr(keys=["deploy", "prod"]))
        new_id = await store.supersede(
            old_id,
            _lr(keys=["deploy", "prod", "verify"], learning="v2: also verify"),
        )
        assert new_id != old_id
        old = await store.get(old_id)
        new = await store.get(new_id)
        assert old is not None and new is not None
        assert old.status == "superseded"
        assert old.superseded_by == new_id
        assert new.supersedes == old_id
        assert new.status == "active"
        assert new.learning == "v2: also verify"

    async def test_superseded_rows_stay_readable(self, store: SqliteLearningStore) -> None:
        # Institutional knowledge is retained, never deleted.
        old_id = await store.store(_lr(learning="old belief"))
        await store.supersede(old_id, _lr(learning="new belief"))
        old = await store.get(old_id)
        assert old is not None
        assert old.learning == "old belief"

    async def test_supersede_org_narrows_when_given(self, store: SqliteLearningStore) -> None:
        old_id = await store.store(_lr(org_id="org-1"))
        with pytest.raises(KeyError):
            await store.supersede(old_id, _lr(), org_id="org-2")
        old = await store.get(old_id)
        assert old is not None
        assert old.status == "active"

    async def test_supersede_is_a_gated_write(self) -> None:
        # ADR-057: an undeclared exposure mode fails closed before any row is
        # read or retired.
        conn = await aiosqlite.connect(":memory:")
        try:
            declared = SqliteLearningStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
            await declared.ensure_schema()
            lid = await declared.store(_lr())
            undeclared = SqliteLearningStore(conn)
            with pytest.raises(MemoryUndeclaredModeError):
                await undeclared.supersede(lid, _lr())
            old = await declared.get(lid)
            assert old is not None
            assert old.status == "active"
        finally:
            await conn.close()

    async def test_superseded_state_survives_a_restart(self, tmp_path: Any) -> None:
        import aiosqlite as _aiosqlite

        db = tmp_path / "learnings.db"
        async with _aiosqlite.connect(db) as conn:
            store = SqliteLearningStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
            await store.ensure_schema()
            old_id = await store.store(_lr(learning="old belief"))
            new_id = await store.supersede(old_id, _lr(learning="new belief"))

        async with _aiosqlite.connect(db) as conn:
            revived = SqliteLearningStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
            old = await revived.get(old_id)
            new = await revived.get(new_id)
        assert old is not None and new is not None
        assert old.status == "superseded"
        assert old.superseded_by == new_id
        assert new.supersedes == old_id


class TestApplyDecay:
    async def test_decay_sweep_moves_aged_rows_and_counts_them(
        self, store: SqliteLearningStore
    ) -> None:
        await store.store(_lr(created_at=NOW - timedelta(days=30)))
        assert await store.apply_decay(now=NOW) == 1

    async def test_fresh_rows_do_not_count_as_decayed(self, store: SqliteLearningStore) -> None:
        await store.store(_lr(created_at=NOW))
        assert await store.apply_decay(now=NOW) == 0

    async def test_terminal_rows_do_not_decay(self, store: SqliteLearningStore) -> None:
        old_id = await store.store(_lr(created_at=NOW - timedelta(days=30)))
        new_id = await store.supersede(old_id, _lr(created_at=NOW - timedelta(days=30)))
        superseded = await store.get(old_id)
        assert superseded is not None
        frozen = superseded.confidence
        assert await store.apply_decay(now=NOW + timedelta(days=365)) >= 1
        persisted = await store.get(old_id)
        assert persisted is not None
        assert persisted.confidence == frozen
        # ...while its replacement does decay.
        new = await store.get(new_id)
        assert new is not None
        assert new.confidence is not None and new.confidence < 0.5

    async def test_unmeasured_rows_are_not_swept(self, store: SqliteLearningStore) -> None:
        await store._conn.execute(
            "INSERT INTO learnings (trigger_keys, learning, org_id, created_at) "
            "VALUES (?, ?, ?, ?)",
            ('["deploy"]', "unmeasured belief", "org-1", NOW.isoformat()),
        )
        await store._conn.commit()
        assert await store.apply_decay(now=NOW + timedelta(days=365)) == 0


class TestConsolidate:
    # Write-time dedup (ADR-015) already folds overlapping rows, so the rows a
    # consolidation sweep actually finds are drifted ones -- rows whose trigger
    # keys changed after storing. The durable tests create that state through
    # SQL (rows are detached copies here, so there is no in-place widening).

    async def _drift(self, store: SqliteLearningStore, lid: int, keys: list[str]) -> None:
        import json as _json

        await store._conn.execute(
            "UPDATE learnings SET trigger_keys = ? WHERE id = ?",
            (_json.dumps(keys), lid),
        )
        await store._conn.commit()

    async def test_merges_same_axes_overlapping_rows(self, store: SqliteLearningStore) -> None:
        a_id = await store.store(_lr(keys=["deploy"], learning="a", success_after_use=2))
        b_id = await store.store(
            _lr(keys=["rollback"], learning="b", failure_after_use=3, hit_count=4)
        )
        # Later enrichment widens both key sets into overlap.
        await self._drift(store, a_id, ["deploy", "prod"])
        await self._drift(store, b_id, ["deploy", "prod", "rollback"])

        survivors = await store.consolidate()
        assert len(survivors) == 1
        survivor = survivors[0]
        assert survivor.id == a_id  # earliest row survives
        assert survivor.trigger_keys == ["deploy", "prod", "rollback"]
        assert survivor.success_after_use == 2
        assert survivor.failure_after_use == 3
        assert survivor.hit_count == 4
        absorbed = await store.get(b_id)
        assert absorbed is not None
        assert absorbed.status == "consolidated"
        assert absorbed.superseded_by == a_id

    async def test_does_not_merge_below_overlap_threshold(self, store: SqliteLearningStore) -> None:
        # Non-overlapping at store time (the SQL write-dedup probe would fold
        # these otherwise), then drifted to a 1/3 Jaccard overlap: below the
        # 0.5 merge threshold, so both survive the sweep.
        a_id = await store.store(_lr(keys=["a", "b"]))
        b_id = await store.store(_lr(keys=["c", "d"]))
        await self._drift(store, b_id, ["b", "c"])
        assert len(await store.consolidate()) == 2
        del a_id, b_id

    async def test_does_not_merge_across_orgs_or_tools(self, store: SqliteLearningStore) -> None:
        await store.store(_lr(keys=["deploy", "prod"], org_id="org-1"))
        await store.store(_lr(keys=["deploy", "prod"], org_id="org-2"))
        await store.store(_lr(keys=["deploy", "prod"], tool_name="other"))
        assert len(await store.consolidate()) == 3

    async def test_org_narrows_the_sweep_and_blank_sweeps_all(
        self, store: SqliteLearningStore
    ) -> None:
        one_id = await store.store(_lr(keys=["deploy"], org_id="org-1"))
        two_id = await store.store(_lr(keys=["prod"], org_id="org-1"))
        await store.store(_lr(keys=["deploy"], org_id="org-2"))
        await self._drift(store, one_id, ["deploy", "prod"])
        await self._drift(store, two_id, ["deploy", "prod"])

        # Scoped sweep: org-1's drifted pair merges, org-2's row is untouched.
        assert len(await store.consolidate(org_id="org-1")) == 1
        # (SQL list_all is org-exact — blank lists orgless rows — so the
        # orgs are read separately here; the in-memory twin's blank-list_all
        # admin sweep is a pre-existing divergence this slice does not change.)
        org1_rows = await store.list_all(org_id="org-1")
        org2_rows = await store.list_all(org_id="org-2")
        assert sorted(r.status for r in org1_rows) == ["active", "consolidated"]
        assert [r.status for r in org2_rows] == ["active"]
        # Blank org sweeps every org (admin semantics): the consolidated pair
        # contributes only its survivor, so org-1 collapses to 1 and org-2's
        # single row stays alone.
        assert len(await store.consolidate()) == 2

    async def test_consolidation_is_a_gated_write(self) -> None:
        conn = await aiosqlite.connect(":memory:")
        try:
            declared = SqliteLearningStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
            await declared.ensure_schema()
            await declared.store(_lr())
            undeclared = SqliteLearningStore(conn)
            with pytest.raises(MemoryUndeclaredModeError):
                await undeclared.consolidate()
            rows = await declared.list_all(org_id="org-1")
            assert len(rows) == 1
            assert rows[0].status == "active"
        finally:
            await conn.close()

    async def test_consolidated_state_survives_a_restart(self, tmp_path: Any) -> None:
        import aiosqlite as _aiosqlite

        db = tmp_path / "learnings.db"
        async with _aiosqlite.connect(db) as conn:
            store = SqliteLearningStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
            await store.ensure_schema()
            a_id = await store.store(_lr(keys=["deploy"], learning="a"))
            b_id = await store.store(_lr(keys=["rollback"], learning="b"))
            await store._conn.execute(
                "UPDATE learnings SET trigger_keys = ? WHERE id IN (?, ?)",
                ('["deploy", "rollback"]', a_id, b_id),
            )
            await store._conn.commit()
            survivors = await store.consolidate()
            assert len(survivors) == 1

        async with _aiosqlite.connect(db) as conn:
            revived = SqliteLearningStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
            rows = await revived.list_all(org_id="org-1")
        statuses = sorted(r.status for r in rows)
        assert statuses == ["active", "consolidated"]
