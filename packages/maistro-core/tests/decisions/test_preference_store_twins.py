"""In-memory, SQLite and PostgreSQL preference store parity."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.decisions.preference_store import InMemoryPreferenceStore, SqlitePreferenceStore
from maistro.decisions.types import DecisionFamily, FeedbackEvent, FeedbackKind
from maistro.protocols.decision import PreferenceStore

pytestmark = [pytest.mark.contract("behavioral")]


@pytest.mark.asyncio
async def test_in_memory_optimistic_version_conflict() -> None:
    store = InMemoryPreferenceStore(feature_dim=4)
    state = await store.load_head("user-a")
    state.version = 1
    assert await store.save_head("user-a", state, expected_version=0)
    assert not await store.save_head("user-a", state, expected_version=0)


@pytest.mark.asyncio
async def test_reset_user_clears_head() -> None:
    store = InMemoryPreferenceStore(feature_dim=4)
    state = await store.load_head("user-a")
    state.version = 1
    await store.save_head("user-a", state, expected_version=0)
    await store.reset_user("user-a")
    fresh = await store.load_head("user-a")
    assert fresh.version == 0


@pytest.mark.asyncio
async def test_sqlite_twin_matches_memory_protocol(tmp_path: pytest.TempPath) -> None:
    import aiosqlite

    path = tmp_path / "pref.db"
    async with aiosqlite.connect(path) as conn:
        store = SqlitePreferenceStore(conn, feature_dim=4)
        event = FeedbackEvent(
            user_id="u",
            session_id="s",
            family=DecisionFamily.COORDINATOR_TIER,
            option_id="m",
            kind=FeedbackKind.OVERRIDE,
            reward=1.0,
            propensity=0.4,
            features=(1.0,),
            recorded_at=datetime.now(UTC),
        )
        await store.append_feedback(event)
        events = await store.list_feedback_since("u")
        assert len(events) == 1
        assert events[0].option_id == "m"


# ── One behaviour, three backends ────────────────────────────────────────────


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def store(
    request: pytest.FixtureRequest, tmp_path: Any, pg_pool: Any
) -> AsyncIterator[PreferenceStore]:
    """Each backend behind the one protocol.

    The PostgreSQL leg needs a migrated server (``MAISTRO_TEST_PG_DSN``) and is
    skipped without one; the other two always run.
    """
    if request.param == "memory":
        yield InMemoryPreferenceStore(feature_dim=4)
        return
    if request.param == "sqlite":
        import aiosqlite

        async with aiosqlite.connect(tmp_path / "pref.db") as conn:
            yield SqlitePreferenceStore(conn, feature_dim=4)
        return
    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    from maistro.persistence.pg_decision_preferences import PgPreferenceStore

    yield PgPreferenceStore(pg_pool, feature_dim=4)


_T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _feedback(user_id: str, option_id: str, *, minutes: int, **overrides: Any) -> FeedbackEvent:
    fields: dict[str, Any] = {
        "user_id": user_id,
        "session_id": "sess-1",
        "family": DecisionFamily.COORDINATOR_TIER,
        "option_id": option_id,
        "kind": FeedbackKind.OVERRIDE,
        "reward": 1.0,
        "propensity": 0.4,
        "features": (1.0, 0.5),
        "recorded_at": _T0 + timedelta(minutes=minutes),
        "metadata": {"workspace_id": "ws-1"},
    }
    fields.update(overrides)
    return FeedbackEvent(**fields)


def test_every_backend_satisfies_the_protocol(store: PreferenceStore) -> None:
    assert isinstance(store, PreferenceStore)


@pytest.mark.asyncio
async def test_unknown_user_loads_the_global_prior(store: PreferenceStore) -> None:
    head = await store.load_head("nobody")
    assert head.version == 0
    assert head.theta == [0.0] * 4
    assert head.theta == head.global_prior
    assert head.promoted_revision == 0
    assert await store.list_feedback_since("nobody") == []


@pytest.mark.asyncio
async def test_saved_head_reads_back_and_a_stale_writer_is_refused(
    store: PreferenceStore,
) -> None:
    head = await store.load_head("user-a")
    head.theta = [0.25, -0.5, 0.0, 1.5]
    head.version = 1
    head.promoted_revision = 1
    assert await store.save_head("user-a", head, expected_version=0)

    stored = await store.load_head("user-a")
    assert stored.theta == [0.25, -0.5, 0.0, 1.5]
    assert stored.precision == [1.0] * 4
    assert (stored.version, stored.promoted_revision) == (1, 1)
    assert stored.updated_at == head.updated_at

    # A writer still holding version 0 loses, and what it lost to is intact.
    late = await store.load_head("user-b")
    late.theta = [9.0, 9.0, 9.0, 9.0]
    late.version = 1
    assert not await store.save_head("user-a", late, expected_version=0)
    assert (await store.load_head("user-a")).theta == [0.25, -0.5, 0.0, 1.5]

    # The holder of the current version wins.
    stored.theta = [0.5, 0.0, 0.0, 0.0]
    stored.version = 2
    assert await store.save_head("user-a", stored, expected_version=1)
    assert (await store.load_head("user-a")).version == 2


@pytest.mark.asyncio
async def test_feedback_reads_back_per_user_oldest_first(store: PreferenceStore) -> None:
    first = _feedback("user-a", "small-model", minutes=0)
    second = _feedback(
        "user-a",
        "large-model",
        minutes=1,
        kind=FeedbackKind.NOT_THIS,
        reward=-1.0,
        propensity=0.125,
        features=(0.0, 2.0, 3.5),
        metadata={"workspace_id": "ws-2", "note": "too slow"},
    )
    third = _feedback("user-a", "small-model", minutes=2, kind=FeedbackKind.SILENT_APPROVAL)
    other = _feedback("user-b", "small-model", minutes=1, family=DecisionFamily.DELEGATION_MODEL)
    for event in (first, other, second, third):
        await store.append_feedback(event)

    assert await store.list_feedback_since("user-a") == [first, second, third]
    assert await store.list_feedback_since("user-b") == [other]
    # The limit keeps the newest, still oldest-first.
    assert await store.list_feedback_since("user-a", limit=2) == [second, third]


@pytest.mark.asyncio
async def test_reset_returns_one_user_to_the_prior_and_leaves_the_rest(
    store: PreferenceStore,
) -> None:
    for user in ("user-a", "user-b"):
        head = await store.load_head(user)
        head.theta = [1.0, 1.0, 1.0, 1.0]
        head.version = 3
        assert await store.save_head(user, head, expected_version=0)
        await store.append_feedback(_feedback(user, "small-model", minutes=0))

    await store.reset_user("user-a")

    cleared = await store.load_head("user-a")
    assert cleared.version == 0
    assert cleared.theta == cleared.global_prior == [0.0] * 4
    assert await store.list_feedback_since("user-a") == []

    kept = await store.load_head("user-b")
    assert (kept.version, kept.theta) == (3, [1.0, 1.0, 1.0, 1.0])
    assert len(await store.list_feedback_since("user-b")) == 1
    # Resetting someone with nothing stored is not an error.
    await store.reset_user("user-never-seen")


@pytest.mark.asyncio
async def test_consolidating_a_session_draft_is_idempotent(store: PreferenceStore) -> None:
    draft = await store.load_head("user-a")
    draft.theta = [1.0, 0.0, 0.0, 0.0]
    draft.version = 1
    assert await store.consolidate_session("user-a", "sess-1", draft)
    assert (await store.load_head("user-a")).theta == [1.0, 0.0, 0.0, 0.0]

    # The same session closing again at the same version rewrites nothing.
    replay = await store.load_head("user-a")
    replay.theta = [9.0, 9.0, 9.0, 9.0]
    assert await store.consolidate_session("user-a", "sess-1", replay)
    assert (await store.load_head("user-a")).theta == [1.0, 0.0, 0.0, 0.0]

    # A later draft from that session is saved.
    replay.version = 2
    assert await store.consolidate_session("user-a", "sess-1", replay)
    saved = await store.load_head("user-a")
    assert (saved.version, saved.theta) == (2, [9.0, 9.0, 9.0, 9.0])


@pytest.mark.asyncio
async def test_timestamps_stored_without_a_zone_read_back_as_utc(tmp_path: Any) -> None:
    import json

    import aiosqlite

    from maistro.decisions.linear_ts import LinearThompsonSamplingHead
    from maistro.decisions.preference_store import _deserialize_state

    naive = "2026-12-01T12:00:00"
    head = _deserialize_state(
        json.dumps(
            {
                "theta": [0.5],
                "precision": [1.0],
                "version": 3,
                "global_prior": [0.0],
                "updated_at": naive,
            }
        ),
        head=LinearThompsonSamplingHead(feature_dim=1),
    )
    assert head.updated_at == datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    # A head written before promoted_revision existed reads as never promoted.
    assert head.promoted_revision == 0

    async with aiosqlite.connect(tmp_path / "pref.db") as conn:
        sqlite_store = SqlitePreferenceStore(conn, feature_dim=1)
        await sqlite_store.ensure_schema()
        await conn.execute(
            """INSERT INTO decision_feedback_events
               (event_id, user_id, session_id, family, option_id, kind, reward,
                propensity, features_json, recorded_at, metadata_json)
               VALUES ('e1', 'user-a', 's', 'coordinator_tier', 'm', 'pin', 1.0, 0.5,
                       '[1.0]', ?, '{}')""",
            (naive,),
        )
        await conn.commit()
        (event,) = await sqlite_store.list_feedback_since("user-a")
    assert event.recorded_at == datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    assert event.kind is FeedbackKind.PIN
