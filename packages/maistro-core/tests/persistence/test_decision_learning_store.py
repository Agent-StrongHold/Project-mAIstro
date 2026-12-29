"""General decision storage behaves alike on memory, SQLite and PostgreSQL."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from maistro.decisions.learning import DecisionRecord, FamilyHead, ResponseRecord, ScoredChoice
from maistro.decisions.learning_store import LearningStore, sqlite_learning_store
from maistro.decisions.preference_store import SqlitePreferenceStore
from maistro.decisions.types import DecisionFamily, FeedbackEvent, FeedbackKind
from maistro.persistence.pg_decision_learning import pg_learning_store

pytestmark = [pytest.mark.contract("behavioral")]
T0 = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def reopen(
    request: pytest.FixtureRequest, tmp_path: Path, pg_pool: Any
) -> AsyncIterator[Callable[[], LearningStore]]:
    """A factory; calling it again on a durable backend reads what was stored."""
    if request.param == "memory":
        store = LearningStore()
        yield lambda: store
    elif request.param == "sqlite":
        async with aiosqlite.connect(tmp_path / "l.db") as conn:
            yield lambda: sqlite_learning_store(conn)
    elif pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    else:
        yield lambda: pg_learning_store(pg_pool)


def _decision(did: str = "d1", owner: str = "ann", family: str = "a.b") -> DecisionRecord:
    options = (ScoredChoice("x", ("t",), 0.6, 0.7), ScoredChoice("y", (), 0.4, 0.3))
    return DecisionRecord(did, owner, family, options, "x", 0.8, T0, "ctx", "w", "p", ("why",))


def _response(action: str = "a1", **kw: Any) -> ResponseRecord:
    base = ResponseRecord("d1", "a.b", action, "replace", T0 + timedelta(seconds=2), -1.0, 1.0)
    return replace(base, replacement=("y", ("u",)), **kw)


HEADS = {"a.b": FamilyHead((0.5, -0.25), T0, 3, None)}


async def test_history_round_trips(reopen: Callable[[], LearningStore]) -> None:
    store, d = reopen(), _decision()
    await store.add_decision(d)
    assert await reopen().history("ann") == ([d], [])
    shown = T0 + timedelta(seconds=1)
    assert await store.mark_shown(d, shown)
    assert not await store.mark_shown(d, shown + timedelta(1))
    assert await store.add_response(d, _response())
    assert not await store.add_response(d, _response(reward=1.0))
    other = replace(_decision("d2", family="c.d"), decided_at=T0 + timedelta(hours=1))
    await store.add_decision(other)

    again = reopen()
    assert await again.history("ann") == ([replace(d, shown_at=shown), other], [_response()])
    assert await again.history("ann", family="c.d") == ([other], [])
    assert await again.history("ann", decision_id="d2") == ([other], [])
    assert await again.history("bob") == ([], [])
    assert await again.owners() == [("ann", "a.b"), ("ann", "c.d")]


async def test_heads_are_saved_conditionally(reopen: Callable[[], LearningStore]) -> None:
    store = reopen()
    await store.add_decision(_decision())
    assert await store.heads("ann") == ({}, 0)
    assert await store.save_heads("ann", HEADS, expected=0, anchor="d1")
    assert not await store.save_heads("ann", HEADS, expected=0, anchor="d1")
    newer = {"a.b": replace(HEADS["a.b"], examples=9)}
    assert await store.save_heads("ann", newer, expected=1, anchor="d1")
    assert not await store.save_heads("ann", HEADS, expected=1, anchor="d1")
    assert await reopen().heads("ann") == (newer, 2)


async def test_reset_erases_one_owner_and_blocks_late_writes(
    reopen: Callable[[], LearningStore],
) -> None:
    store, d = reopen(), _decision()
    await store.add_decision(d)
    await store.add_decision(_decision(owner="bob"))
    await store.add_response(d, _response())
    await store.save_heads("ann", HEADS, expected=0, anchor="d1")
    await store.save_heads("bob", HEADS, expected=0, anchor="d1")

    await store.reset("ann")

    assert await store.history("ann") == ([], [])
    assert await store.heads("ann") == ({}, 0)
    assert not await store.mark_shown(d, T0)
    assert not await store.add_response(d, _response("late"))
    assert not await store.save_heads("ann", HEADS, expected=0, anchor="d1")
    assert await store.owners() == [("bob", "a.b")]
    assert await store.heads("bob") == (HEADS, 1)


async def test_legacy_rows_are_left_alone_and_fully_readable(tmp_path: Path) -> None:
    async with aiosqlite.connect(tmp_path / "l.db") as conn:
        legacy = SqlitePreferenceStore(conn)
        event = FeedbackEvent(
            "ann", "s", DecisionFamily.NOUL, "o", FeedbackKind.PIN, 1.0, 1.0, (1.0,), T0
        )
        await legacy.append_feedback(event)
        await legacy.append_feedback(event)
        store = sqlite_learning_store(conn)
        await store.add_decision(_decision())
        assert await store.owners() == [("ann", "a.b")]
        await store.reset("ann")
        assert len(await legacy.list_feedback_since("ann", limit=None)) == 2
