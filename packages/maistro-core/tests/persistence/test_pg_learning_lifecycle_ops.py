"""Store-level M4-B lifecycle operations on the PostgreSQL twin (#2941, ADR-100126-8c2d).

The rules live in `maistro.memory.learnings.lifecycle` and the in-memory
twin's behavior is pinned by `tests/memory/learnings/test_learning_lifecycle_store.py`;
these tests pin the PostgreSQL twin to the *same* semantics — same scope rules,
same floors, same merge rule — against a real migrated database (set
``MAISTRO_TEST_PG_DSN``; without one every test here skips, like the other
``test_pg_*.py`` modules).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.memory.exposure import MemoryExposureMode, MemoryUndeclaredModeError
from maistro.persistence.pg_learnings import PgLearningStore
from maistro.protocols.memory import LearningLifecycleStore, LearningStore
from maistro.types.memory import ANTI_PATTERN_CONFIDENCE_FLOOR, EpistemicType, Learning

from .conftest import requires_postgres

pytestmark = [pytest.mark.contract("behavioral"), requires_postgres]

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
async def store(pg_pool: Any) -> Any:
    assert pg_pool is not None
    store = PgLearningStore(pg_pool, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await store.ensure_schema()
    return store


def _lr(**overrides: object) -> Learning:
    keys = overrides.pop("keys", None)
    kwargs: dict[str, object] = {
        "trigger_keys": keys or ["deploy"],
        "learning": "do X not Y",
        "org_id": "org-1",
    }
    kwargs.update(overrides)
    return Learning(**kwargs)  # type: ignore[arg-type]


async def _legacy_row(store: PgLearningStore, *, confidence: float | None) -> int:
    """A row written below the store's INSERT, so its columns are raw."""
    pool = store._pool
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "INSERT INTO learnings (trigger_keys, learning, tool_name, org_id, confidence) "
            "VALUES ($1, $2, $3, $4, $5) RETURNING id",
            '["deploy"]',
            "a legacy belief",
            "bash",
            "org-1",
            confidence,
        )
        assert row is not None
        return int(row["id"])


async def _drift(store: PgLearningStore, lid: int, keys: list[str]) -> None:
    """Widen a stored row's trigger keys the way later enrichment would."""
    import json

    pool = store._pool
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE learnings SET trigger_keys = $2 WHERE id = $1",
            lid,
            json.dumps(keys),
        )


class TestProtocolConformance:
    async def test_pg_twin_runs_the_lifecycle(self, store: PgLearningStore) -> None:
        assert isinstance(store, LearningStore)
        assert isinstance(store, LearningLifecycleStore)


class TestPointRead:
    async def test_get_found_and_missing(self, store: PgLearningStore) -> None:
        lid = await store.store(_lr())
        assert (await store.get(lid)) is not None
        assert await store.get(999999) is None

    async def test_get_org_narrows_when_given(self, store: PgLearningStore) -> None:
        lid = await store.store(_lr(org_id="org-1"))
        assert await store.get(lid, org_id="org-2") is None
        assert await store.get(lid, org_id="org-1") is not None


class TestReinforceContradict:
    async def test_reinforce_missing_id_is_none(self, store: PgLearningStore) -> None:
        assert await store.reinforce(424242) is None

    async def test_reinforce_moves_the_row_and_stamps_the_anchor(
        self, store: PgLearningStore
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
        self, store: PgLearningStore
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

    async def test_scope_rules(self, store: PgLearningStore) -> None:
        lid = await store.store(_lr(org_id="org-1"))
        assert await store.contradict(lid, org_id="org-2") is None
        assert await store.reinforce(lid, org_id="org-2") is None
        row = await store.get(lid)
        assert row is not None
        assert row.contradiction_count == 0
        assert row.reinforcement_count == 0

    async def test_unmeasured_row_stays_unmeasured(self, store: PgLearningStore) -> None:
        # A legacy row with a NULL confidence has never been measured. The
        # counters and the anchor still move, but the confidence stays NULL:
        # writing a value would fabricate a measurement the row never earned,
        # and a fabricated one could ride a promotion gate it did not pay for.
        lid = await _legacy_row(store, confidence=None)

        reinforced = await store.reinforce(lid, org_id="org-1")
        assert reinforced is not None
        assert reinforced.reinforcement_count == 1
        assert reinforced.confidence is None

        contradicted = await store.contradict(lid, org_id="org-1")
        assert contradicted is not None
        assert contradicted.contradiction_count == 1
        assert contradicted.confidence is None

    async def test_contradict_floors_at_the_epistemic_floor(self, store: PgLearningStore) -> None:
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
    async def test_supersede_unknown_id_raises(self, store: PgLearningStore) -> None:
        with pytest.raises(KeyError):
            await store.supersede(424242, _lr())

    async def test_supersede_replaces_without_folding_into_the_old_row(
        self, store: PgLearningStore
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

    async def test_superseded_rows_stay_readable(self, store: PgLearningStore) -> None:
        # Institutional knowledge is retained, never deleted.
        old_id = await store.store(_lr(learning="old belief"))
        await store.supersede(old_id, _lr(learning="new belief"))
        old = await store.get(old_id)
        assert old is not None
        assert old.learning == "old belief"

    async def test_supersede_org_narrows_when_given(self, store: PgLearningStore) -> None:
        old_id = await store.store(_lr(org_id="org-1"))
        with pytest.raises(KeyError):
            await store.supersede(old_id, _lr(), org_id="org-2")
        old = await store.get(old_id)
        assert old is not None
        assert old.status == "active"

    async def test_supersede_is_a_gated_write(self, pg_pool: Any) -> None:
        # ADR-057: an undeclared exposure mode fails closed before any row is
        # read or retired.
        assert pg_pool is not None
        declared = PgLearningStore(pg_pool, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        await declared.ensure_schema()
        lid = await declared.store(_lr())
        undeclared = PgLearningStore(pg_pool)
        with pytest.raises(MemoryUndeclaredModeError):
            await undeclared.supersede(lid, _lr())
        old = await declared.get(lid)
        assert old is not None
        assert old.status == "active"


class TestApplyDecay:
    async def test_decay_sweep_moves_aged_rows_and_counts_them(
        self, store: PgLearningStore
    ) -> None:
        await store.store(_lr(created_at=NOW - timedelta(days=30)))
        assert await store.apply_decay(now=NOW) == 1

    async def test_fresh_rows_do_not_count_as_decayed(self, store: PgLearningStore) -> None:
        await store.store(_lr(created_at=NOW))
        assert await store.apply_decay(now=NOW) == 0

    async def test_terminal_rows_do_not_decay(self, store: PgLearningStore) -> None:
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

    async def test_unmeasured_rows_are_not_swept(self, store: PgLearningStore) -> None:
        lid = await _legacy_row(store, confidence=None)
        pool = store._pool
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE learnings SET created_at = $2 WHERE id = $1",
                lid,
                NOW,
            )
        assert await store.apply_decay(now=NOW + timedelta(days=365)) == 0


class TestConsolidate:
    # Write-time dedup (ADR-015) already folds overlapping rows, so the rows a
    # consolidation sweep actually finds are drifted ones -- rows whose trigger
    # keys changed after storing.

    async def test_merges_same_axes_overlapping_rows(self, store: PgLearningStore) -> None:
        a_id = await store.store(_lr(keys=["deploy"], learning="a", success_after_use=2))
        b_id = await store.store(
            _lr(keys=["rollback"], learning="b", failure_after_use=3, hit_count=4)
        )
        # Later enrichment widens both key sets into overlap.
        await _drift(store, a_id, ["deploy", "prod"])
        await _drift(store, b_id, ["deploy", "prod", "rollback"])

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

    async def test_does_not_merge_below_overlap_threshold(self, store: PgLearningStore) -> None:
        # Non-overlapping at store time (the write-dedup probe would fold
        # these otherwise), then drifted to a 1/3 Jaccard overlap: below the
        # 0.5 merge threshold, so both survive the sweep.
        await store.store(_lr(keys=["a", "b"]))
        b_id = await store.store(_lr(keys=["c", "d"]))
        await _drift(store, b_id, ["b", "c"])
        assert len(await store.consolidate()) == 2

    async def test_does_not_merge_across_orgs_or_tools(self, store: PgLearningStore) -> None:
        await store.store(_lr(keys=["deploy", "prod"], org_id="org-1"))
        await store.store(_lr(keys=["deploy", "prod"], org_id="org-2"))
        await store.store(_lr(keys=["deploy", "prod"], tool_name="other"))
        assert len(await store.consolidate()) == 3

    async def test_org_narrows_the_sweep_and_blank_sweeps_all(self, store: PgLearningStore) -> None:
        one_id = await store.store(_lr(keys=["deploy"], org_id="org-1"))
        two_id = await store.store(_lr(keys=["prod"], org_id="org-1"))
        await store.store(_lr(keys=["deploy"], org_id="org-2"))
        await _drift(store, one_id, ["deploy", "prod"])
        await _drift(store, two_id, ["deploy", "prod"])

        # Scoped sweep: org-1's drifted pair merges, org-2's row is untouched.
        assert len(await store.consolidate(org_id="org-1")) == 1
        org1_rows = await store.list_all(org_id="org-1")
        org2_rows = await store.list_all(org_id="org-2")
        assert sorted(r.status for r in org1_rows) == ["active", "consolidated"]
        assert [r.status for r in org2_rows] == ["active"]
        # Blank org sweeps every org (admin semantics).
        assert len(await store.consolidate()) == 2

    async def test_consolidation_is_a_gated_write(self, pg_pool: Any) -> None:
        assert pg_pool is not None
        declared = PgLearningStore(pg_pool, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        await declared.ensure_schema()
        await declared.store(_lr())
        undeclared = PgLearningStore(pg_pool)
        with pytest.raises(MemoryUndeclaredModeError):
            await undeclared.consolidate()
        rows = await declared.list_all(org_id="org-1")
        assert len(rows) == 1
        assert rows[0].status == "active"
