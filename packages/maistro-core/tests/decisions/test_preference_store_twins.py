"""In-memory, SQLite and PostgreSQL preference store parity."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.decisions.preference_store import InMemoryPreferenceStore, SqlitePreferenceStore
from maistro.decisions.types import (
    DecisionFamily,
    FeedbackEvent,
    FeedbackKind,
    PreferenceHeadState,
)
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
@pytest.mark.parametrize("seeded", [False, True], ids=["no-row-yet", "existing-row"])
async def test_two_interleaved_writers_holding_one_version_cannot_both_win(
    store: PreferenceStore, seeded: bool
) -> None:
    """The version check and the write are one step, not a read then a write.

    Two writers that loaded the same head and save it at once: exactly one
    wins, and what is stored is the winner's head, not whichever write landed
    last. A check that reads the version, awaits, and then upserts lets both
    pass the check. Several users race together so a server that only
    sometimes interleaves still gets caught.
    """
    users = [f"user-{n}" for n in range(6)]
    expected = 0
    if seeded:
        for user in users:
            base = await store.load_head(user)
            base.theta = [0.5, 0.0, 0.0, 0.0]
            base.version = 1
            assert await store.save_head(user, base, expected_version=0)
        expected = 1

    writers: dict[str, list[PreferenceHeadState]] = {}
    for user in users:
        writers[user] = []
        for theta in ([1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0]):
            head = await store.load_head(user)
            head.theta = theta
            head.version = expected + 1
            writers[user].append(head)

    results = await asyncio.gather(
        *(
            store.save_head(user, head, expected_version=expected)
            for user in users
            for head in writers[user]
        )
    )

    for n, user in enumerate(users):
        pair = results[2 * n : 2 * n + 2]
        assert sorted(pair) == [False, True], user
        winner = writers[user][pair.index(True)]
        stored = await store.load_head(user)
        assert (stored.version, stored.theta) == (expected + 1, winner.theta), user


@pytest.mark.asyncio
async def test_reset_forgets_that_users_consolidated_sessions_and_only_theirs(
    store: PreferenceStore,
) -> None:
    """A session that closed before a reset can consolidate again afterwards.

    Without this the old marker (version 2) hides the new learning (version 1)
    and the consolidation reports success while saving nothing. The marker is
    per user and session, so another user's same-named session keeps its own.
    """
    before = await store.load_head("user-a")
    before.theta = [2.0, 0.0, 0.0, 0.0]
    before.version = 2
    assert await store.consolidate_session("user-a", "s", before)
    bystander = await store.load_head("user-b")
    bystander.theta = [3.0, 0.0, 0.0, 0.0]
    bystander.version = 2
    assert await store.consolidate_session("user-b", "s", bystander)

    await store.reset_user("user-a")

    relearned = await store.load_head("user-a")
    assert relearned.version == 0
    relearned.theta = [0.0, 0.0, 4.0, 0.0]
    relearned.version = 1
    assert await store.consolidate_session("user-a", "s", relearned)
    saved = await store.load_head("user-a")
    assert (saved.version, saved.theta) == (1, [0.0, 0.0, 4.0, 0.0])

    # The other user's session is still recorded as consolidated at version 2:
    # closing it again at that version rewrites nothing.
    replay = await store.load_head("user-b")
    replay.theta = [9.0, 9.0, 9.0, 9.0]
    assert await store.consolidate_session("user-b", "s", replay)
    kept = await store.load_head("user-b")
    assert (kept.version, kept.theta) == (2, [3.0, 0.0, 0.0, 0.0])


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


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
async def test_a_head_saved_at_another_width_restarts_from_the_prior(
    backend: str, tmp_path: Any, pg_pool: Any
) -> None:
    """A durable head saved before the feature width changed is not applied to
    today's features: it loads as the prior at the stored version, takes an
    update at the new width, and the next save replaces the old row."""
    from maistro.decisions.linear_ts import LinearThompsonSamplingHead

    async def check(old: PreferenceStore, new: PreferenceStore) -> None:
        saved = await old.load_head("user-a")
        saved.theta = [0.5, -0.5]
        saved.version = 3
        saved.promoted_revision = 2
        assert await old.save_head("user-a", saved, expected_version=0)

        loaded = await new.load_head("user-a")
        assert loaded.theta == [0.0] * 4
        assert loaded.precision == [1.0] * 4
        assert loaded.global_prior == [0.0] * 4
        assert (loaded.version, loaded.promoted_revision) == (3, 2)

        updated = LinearThompsonSamplingHead(feature_dim=4).rank1_update(
            loaded, [0.5, 0.5, 0.5, 0.5], reward=1.0
        )
        updated.version = loaded.version + 1
        assert await new.save_head("user-a", updated, expected_version=loaded.version)
        assert len((await new.load_head("user-a")).theta) == 4

    if backend == "sqlite":
        import aiosqlite

        async with aiosqlite.connect(tmp_path / "pref.db") as conn:
            await check(
                SqlitePreferenceStore(conn, feature_dim=2),
                SqlitePreferenceStore(conn, feature_dim=4),
            )
        return
    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    from maistro.persistence.pg_decision_preferences import PgPreferenceStore

    await check(
        PgPreferenceStore(pg_pool, feature_dim=2), PgPreferenceStore(pg_pool, feature_dim=4)
    )
