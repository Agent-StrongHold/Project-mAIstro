"""In-memory and SQLite preference store parity."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from maistro.decisions.preference_store import InMemoryPreferenceStore, SqlitePreferenceStore
from maistro.decisions.types import DecisionFamily, FeedbackEvent, FeedbackKind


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
