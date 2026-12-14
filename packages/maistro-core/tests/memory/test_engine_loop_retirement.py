"""The engine cache serves one event loop per engine (#2876).

asyncpg connections belong to the loop that created them. A process-wide
engine whose pool outlives a loop must never hand those connections to the
next loop: reusing them fails mid-statement (``RuntimeError: got Future
attached to a different loop``), and terminating such a connection spawns
asyncpg's ``Connection._cancel`` on the connection's *own* (dead) loop — the
unstarted coroutine the garbage collector reported in the #41 admission
battery. ``get_engine`` therefore retires a cached engine whose owning loop
has closed: its idle pooled connections are force-terminated synchronously
and a fresh engine is built for the asking loop.

These pins cover that loop-generation logic structurally — identity churn
across closed loops, stability within one loop, the no-loop build, factory
rebuild, and (live-PostgreSQL) force-termination of the stale engine's idle
connections — without any garbage-collection or timing dependence.
"""

from __future__ import annotations

import asyncio
import os

import pytest
from sqlalchemy import text

from maistro.memory.store import (
    get_async_session_factory,
    get_engine,
    reset_engine_cache,
)

_FAKE_URL = "postgresql+asyncpg://example/db"


@pytest.fixture(autouse=True)
def _clean_cache() -> None:
    reset_engine_cache()
    yield
    reset_engine_cache()


def _pool_idle_raw_connections(engine: object) -> list[object]:
    """The raw asyncpg connections sitting idle in ``engine``'s pool."""
    pool = engine.sync_engine.pool  # type: ignore[attr-defined]
    queue = pool._pool.__dict__.get("_queue")  # type: ignore[attr-defined]
    idle_records = list(getattr(queue, "_queue", ()) or ())
    raws: list[object] = []
    for record in idle_records:
        raw = getattr(record, "driver_connection", None)
        if raw is not None:
            raws.append(raw)
    return raws


def test_calls_within_one_loop_share_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """No churn while the loop lives: retirement is generational, not per call."""
    monkeypatch.setenv("DATABASE_URL", _FAKE_URL)

    async def under_one_loop() -> tuple[object, object]:
        first = get_engine()
        second = get_engine()
        return first, second

    first, second = asyncio.run(under_one_loop())
    assert first is not None
    assert first is second


def test_a_closed_loop_never_lends_its_engine_to_the_next_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The second loop's engine is fresh, never the first loop's engine."""
    monkeypatch.setenv("DATABASE_URL", _FAKE_URL)

    async def first_generation() -> object:
        return get_engine()

    stale = asyncio.run(first_generation())
    assert stale is not None

    async def second_generation() -> object:
        return get_engine()

    fresh = asyncio.run(second_generation())
    assert fresh is not None
    assert fresh is not stale


def test_an_engine_built_without_a_loop_is_retired_for_the_first_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sync-context build is loop-neutral; the first loop gets its own."""
    monkeypatch.setenv("DATABASE_URL", _FAKE_URL)

    sync_built = get_engine()
    assert sync_built is not None

    async def under_loop() -> object:
        return get_engine()

    loop_built = asyncio.run(under_loop())
    assert loop_built is not None
    assert loop_built is not sync_built


def test_the_session_factory_is_rebuilt_with_the_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A retired engine's factory is never handed to the next loop."""
    monkeypatch.setenv("DATABASE_URL", _FAKE_URL)

    async def first_generation() -> tuple[object, object]:
        return get_engine(), get_async_session_factory()

    stale_engine, stale_factory = asyncio.run(first_generation())
    assert stale_factory is not None

    async def second_generation() -> tuple[object, object]:
        return get_engine(), get_async_session_factory()

    fresh_engine, fresh_factory = asyncio.run(second_generation())
    assert fresh_engine is not stale_engine
    assert fresh_factory is not stale_factory


def test_retirement_terminates_the_stale_engine_s_idle_connections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A live idle connection is force-terminated, not left for the GC.

    This is the shape the admission battery leaves behind: one idle pooled
    connection created on a loop that has closed. Left alone, its eventual
    garbage-collection termination is what spawns the unawaited
    ``Connection._cancel`` coroutine (#2876). Retirement terminates it
    deterministically instead.
    """
    dsn = os.environ.get("MAISTRO_TEST_PG_DSN", "")
    if not dsn:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    monkeypatch.setenv("DATABASE_URL", dsn)

    async def first_generation() -> tuple[object, list[object]]:
        engine = get_engine()
        assert engine is not None
        # Open and release one real connection so the pool holds exactly the
        # idle, loop-bound connection a battery test leaves behind.
        async with engine.connect() as conn:  # type: ignore[union-attr]
            await conn.execute(text("SELECT 1"))
        raws = _pool_idle_raw_connections(engine)
        assert len(raws) == 1
        assert not raws[0].is_closed()
        return engine, raws

    stale_engine, stale_raws = asyncio.run(first_generation())
    assert stale_raws

    async def second_generation() -> object:
        fresh = get_engine()
        assert fresh is not None and fresh is not stale_engine
        return fresh

    asyncio.run(second_generation())

    # Retirement force-terminated the stale engine's idle connections.
    assert stale_raws[0].is_closed()
