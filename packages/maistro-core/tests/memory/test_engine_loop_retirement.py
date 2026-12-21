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
import socket
import types

import pytest
from sqlalchemy import text

from maistro.memory.store import (
    _retire_stale_engine,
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


class _BannedCloseSocket:
    """Stands in for ``asyncio.trsock.TransportSocket``.

    asyncio's wrapper exposes ``fileno()`` but deliberately bans the
    disruptive operations — ``close()`` is simply not there, with no
    ``__getattr__`` fallback, so ``wrapper.close()`` raises ``AttributeError``.
    """

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock

    def fileno(self) -> int:
        return self._sock.fileno()


class _DeadLoopTransport:
    """The shape a closed loop leaves behind: raw socket + banned wrapper.

    asyncio builds the ``TransportSocket`` wrapper once, at transport
    construction, and caches it in ``transport._extra["socket"]``; it keeps
    wrapping the live socket even after ``transport._sock`` is cleared.
    """

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._cached_wrapper = _BannedCloseSocket(sock)

    def get_extra_info(self, name: str, default: object = None) -> object:
        if name == "socket":
            return self._cached_wrapper
        return default


def _stale_engine_record(
    transport: _DeadLoopTransport,
) -> tuple[types.SimpleNamespace, types.SimpleNamespace]:
    raw = types.SimpleNamespace(_transport=transport, terminated=False)

    def terminate() -> None:
        raw.terminated = True  # type: ignore[attr-defined]
        # asyncpg ``terminate()`` on a closed loop: ``abort()`` touches the
        # selector before closing the socket and the loop is already gone.
        raise RuntimeError("Event loop is closed")

    raw.terminate = terminate
    record = types.SimpleNamespace(driver_connection=raw)
    # _retire_stale_engine walks: engine.sync_engine.pool -> ._pool
    # (QueuePool-like) -> .__dict__["_queue"] (asyncio.Queue-like) -> ._queue
    # (the idle record deque).
    asyncio_queue_like = types.SimpleNamespace(_queue=[record])
    queue_pool_like = types.SimpleNamespace(_queue=asyncio_queue_like)
    engine_like = types.SimpleNamespace(
        sync_engine=types.SimpleNamespace(pool=types.SimpleNamespace(_pool=queue_pool_like))
    )
    return engine_like, raw


def test_retirement_closes_the_stale_transports_raw_socket() -> None:
    """The dead-loop fallback closes the *raw* socket, not just the protocol.

    On the pythons this repo runs, ``transport.get_extra_info("socket")``
    returns the ``TransportSocket`` wrapper that bans ``close()``; an earlier
    fallback called ``close()`` on that wrapper, swallowed the resulting
    ``AttributeError``, and left the descriptor open for the garbage collector.
    Retirement must unwrap to ``transport._sock`` and close that object —
    ``socket.close()`` marks it closed, so no ``ResourceWarning: unclosed
    socket`` can surface when the transport is finally collected.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    fd = sock.fileno()
    transport = _DeadLoopTransport(sock)
    engine_like, raw = _stale_engine_record(transport)

    _retire_stale_engine(engine_like)  # type: ignore[arg-type]

    assert raw.terminated  # terminate was attempted despite the dead loop
    assert sock._closed  # type: ignore[attr-defined]  # socket object marked closed
    with pytest.raises(OSError):
        os.fstat(fd)  # descriptor actually closed at the OS level
    assert transport._sock is None  # transport's reference cleared


def test_retirement_unwraps_the_cached_wrapper_when_the_raw_socket_is_gone() -> None:
    """Even when only the cached wrapper is reachable, the socket closes.

    asyncio caches the ``TransportSocket`` wrapper in ``transport._extra`` at
    construction, so after a first pass clears ``transport._sock`` a re-walk
    of the same record still finds a live socket — reachable only through the
    wrapper's own ``_sock``. Unwrapping must close that same descriptor;
    nothing is left for the garbage collector.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    fd = sock.fileno()
    transport = _DeadLoopTransport(sock)
    engine_like, _raw = _stale_engine_record(transport)

    _retire_stale_engine(engine_like)  # type: ignore[arg-type]
    del transport._sock  # first pass cleared the direct reference

    _retire_stale_engine(engine_like)  # type: ignore[arg-type]

    assert sock._closed  # type: ignore[attr-defined]
    with pytest.raises(OSError):
        os.fstat(fd)


def _engine_with_records(
    records: list[types.SimpleNamespace],
) -> types.SimpleNamespace:
    """An engine-like walk target whose idle pool holds ``records``."""
    asyncio_queue_like = types.SimpleNamespace(_queue=list(records))
    queue_pool_like = types.SimpleNamespace(_queue=asyncio_queue_like)
    return types.SimpleNamespace(
        sync_engine=types.SimpleNamespace(pool=types.SimpleNamespace(_pool=queue_pool_like))
    )


def test_retirement_skips_a_connection_without_a_usable_terminate() -> None:
    """A record without a callable ``terminate`` is skipped, not crashed on.

    The retirement walk covers whatever the pool holds. A schema drift in
    SQLAlchemy — a record that stops exposing a callable
    ``driver_connection.terminate`` — must not break retirement of the engine
    or abort the walk over its remaining idle connections: the record is
    skipped and nothing touches a socket for a connection it could not
    terminate.
    """
    no_driver_connection = types.SimpleNamespace()
    terminate_not_callable = types.SimpleNamespace(
        driver_connection=types.SimpleNamespace(terminate="not-callable")
    )
    engine_like = _engine_with_records([no_driver_connection, terminate_not_callable])

    _retire_stale_engine(engine_like)  # type: ignore[arg-type]


def test_retirement_tolerates_a_connection_without_a_transport() -> None:
    """A terminated connection with no transport needs no socket handling.

    ``terminate()`` succeeds and there is no ``_transport`` to unwind: the
    fallback must close nothing, clear nothing, and leave the record alone
    rather than raising on the missing attribute.
    """
    raw = types.SimpleNamespace(terminated=False)

    def terminate() -> None:
        raw.terminated = True  # type: ignore[attr-defined]

    raw.terminate = terminate  # type: ignore[attr-defined]
    engine_like = _engine_with_records([types.SimpleNamespace(driver_connection=raw)])

    _retire_stale_engine(engine_like)  # type: ignore[arg-type]

    assert raw.terminated  # terminate was attempted despite the missing transport


def test_retirement_tolerates_a_transport_without_a_socket() -> None:
    """A transport that hides no socket is unwound as far as it goes.

    Neither ``transport._sock`` nor the cached wrapper's ``_sock`` exist: the
    fallback must skip the close, still clear the transport's reference, and
    not raise — a half-shaped transport is a degenerate record, not a
    retirement failure.
    """

    class _BareTransport:
        """No ``_sock`` attribute; ``get_extra_info`` hides no socket either."""

        def get_extra_info(self, name: str, default: object = None) -> object:
            return default

    transport = _BareTransport()
    raw = types.SimpleNamespace(_transport=transport, terminated=False)

    def terminate() -> None:
        raw.terminated = True  # type: ignore[attr-defined]
        # The dead-loop shape: asyncpg ``terminate()`` touches the selector
        # before closing the socket and the loop is already gone.
        raise RuntimeError("Event loop is closed")

    raw.terminate = terminate  # type: ignore[attr-defined]
    engine_like = _engine_with_records([types.SimpleNamespace(driver_connection=raw)])

    _retire_stale_engine(engine_like)  # type: ignore[arg-type]

    assert raw.terminated  # terminate attempted despite the socket-less transport
    assert transport._sock is None  # type: ignore[attr-defined]  # reference cleared


def test_the_session_factory_is_stable_within_one_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Within one loop the factory is derived once and then reused.

    Retirement is generational: rebuilding the factory on every call would
    hand out fresh ``async_sessionmaker`` objects mid-flight. Two calls on the
    same loop with the same engine must return the identical factory.
    """
    monkeypatch.setenv("DATABASE_URL", _FAKE_URL)

    async def under_loop() -> tuple[object, object]:
        first = get_async_session_factory()
        second = get_async_session_factory()
        return first, second

    first, second = asyncio.run(under_loop())
    assert first is not None
    assert first is second


def test_the_factory_is_none_without_an_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No DATABASE_URL: the factory is None, never a stale sessionmaker."""
    monkeypatch.delenv("DATABASE_URL", raising=False)

    assert get_async_session_factory() is None
