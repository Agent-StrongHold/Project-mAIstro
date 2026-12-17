"""SQLAlchemy models and engine factory for PostgreSQL persistence (ADR-011)."""

from __future__ import annotations

import asyncio
import functools
import logging
from collections.abc import AsyncGenerator
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# pgvector is optional at runtime. 0.5.0 ships inline types (py.typed) and names
# the SQLAlchemy type VECTOR (Vector is only an alias export), so pre-annotate
# the name as Any instead of rebinding it to None, which mypy rejects as a
# type reassignment.
Vector: Any
try:
    from pgvector.sqlalchemy import Vector
except ImportError:
    Vector = None

logger = logging.getLogger(__name__)


@functools.lru_cache(maxsize=1)
def _build_engine() -> AsyncEngine | None:
    """Build the process-wide async engine, or None if no database is configured.

    Routed through `config.database.resolve_database_url` rather than reading
    `DATABASE_URL` directly (#187). This is the server's real startup path --
    `maistro_server.main` calls it -- and it was the last place the two
    configuration sources still disagreed: the shipped `docker-compose.yml`
    gives `maistro-engine` five `DB_*` variables and no `DATABASE_URL`, so
    alembic migrated the composed PostgreSQL URL while this returned `None` and
    the server ran with no engine at all.

    `to_async_url` is the other half. A bare `postgresql://` selects psycopg2,
    which an `AsyncEngine` cannot drive, so `create_async_engine` raised and the
    `except` below turned it into a silent `None` -- a configured database
    reported as no database.
    """
    from maistro.config.database import resolve_database_url, to_async_url

    url = to_async_url(resolve_database_url())
    if not url:
        return None
    try:
        return create_async_engine(url, pool_pre_ping=True)
    except Exception as exc:
        logger.warning("Failed to create database engine: %s", exc)
        return None


#: The event loop that last obtained the cached engine. asyncpg connections are
#: bound to the loop that creates them, so an engine that served one loop must
#: never hand its pooled connections to another (#2876).
_engine_loop: asyncio.AbstractEventLoop | None = None


def get_engine() -> AsyncEngine | None:
    """Return an async SQLAlchemy engine for the current event loop, or None.

    The cached engine's pooled connections belong to whichever event loop
    created them. When a second event loop asks for the engine after the first
    has closed -- the pytest-per-test-loop shape, and any embedder that tears
    down and rebuilds its loop -- reusing those pooled connections raises
    ``RuntimeError: got Future attached to a different loop`` mid-statement,
    and terminating such a connection is what spawns asyncpg's
    ``Connection._cancel`` coroutine on the *dead* loop, whose unstarted
    coroutine the garbage collector then reports (#2876).

    So this getter retires a cached engine whose owning loop has closed: its
    idle pooled connections are force-terminated synchronously (see
    :func:`_retire_stale_engine`) and a fresh engine is built for the asking
    loop. Within a single running loop the cache behaves exactly as before;
    callers outside any loop see the plain cache. When the cached engine's
    loop is still open (concurrent live loops), nothing is retired -- this
    getter changes ownership only across loop *generations*, never mid-flight.
    """
    global _engine_loop
    engine = _build_engine()
    if engine is None:
        _engine_loop = None
        return None
    loop = _running_loop()
    if (
        loop is not None
        and _engine_loop is not loop
        and (_engine_loop is None or _engine_loop.is_closed())
    ):
        _retire_stale_engine(engine)
        _build_engine.cache_clear()
        engine = _build_engine()
    if loop is not None:
        _engine_loop = loop
    return engine


def _running_loop() -> asyncio.AbstractEventLoop | None:
    """The running event loop, or None when called outside one."""
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _retire_stale_engine(engine: AsyncEngine) -> None:
    """Force-terminate the idle pooled connections of a closed-loop engine.

    Graceful termination is the hazard this avoids: closing an asyncpg
    connection that still carries a pending command makes the protocol spawn
    ``Connection._cancel`` on the connection's *own* loop via
    ``loop.create_task`` (asyncpg ``connection.py`` `_cancel_current_command`).
    On a closed loop that task can never be scheduled, the coroutine object is
    garbage-collected unstarted, and ``RuntimeWarning: coroutine
    'Connection._cancel' was never awaited`` fires at the next collection.

    asyncpg's ``terminate()`` aborts the transport synchronously without
    touching protocol waiters, so it cannot spawn that coroutine. Best-effort:
    a connection that cannot be terminated here falls back to today's
    garbage-collection path. Connections still checked out on the dead loop
    are unreachable from the pool and are left to the same path.
    """
    pool = engine.sync_engine.pool
    # AsyncAdaptedQueue lazily creates its asyncio.Queue exactly to avoid
    # binding it to the wrong loop, so an engine that never served a
    # connection has no queue yet; only walk records that exist.
    queue = getattr(getattr(pool, "_pool", None), "__dict__", {}).get("_queue")
    idle = list(getattr(queue, "_queue", ()) or ())
    for record in idle:
        # SQLAlchemy 2.x exposes the raw asyncpg connection as the record's
        # ``driver_connection``; the ``connection`` attribute is the deprecated
        # DBAPI-level name and must not be touched here.
        raw = getattr(record, "driver_connection", None)
        terminate = getattr(raw, "terminate", None)
        if not callable(terminate):
            continue
        try:
            terminate()
        except Exception:
            logger.debug("stale_pool_connection_terminate_failed", exc_info=True)
        finally:
            # A closed loop cannot run the transport's connection-lost callback
            # (abort schedules it via loop.call_soon), so the descriptor would
            # otherwise be left to the garbage collector, whose transport
            # __del__ then warns. Close the socket directly and clear the
            # transport's reference, mirroring what _call_connection_lost
            # would have done; the transport object is dead regardless.
            transport = getattr(raw, "_transport", None)
            if transport is not None:
                # ``get_extra_info("socket")`` hands out an
                # ``asyncio.trsock.TransportSocket`` wrapper whose disruptive
                # operations — ``close()`` among them — are banned (plain
                # ``AttributeError``, no ``__getattr__`` fallback), so the
                # wrapper alone cannot close the descriptor. Unwrap to the
                # transport's raw ``socket.socket`` (mirrored on the wrapper's
                # ``_sock``) and close *that*: it marks the socket object
                # closed, so no ``ResourceWarning: unclosed socket`` can fire
                # when the dead transport is eventually collected. Closing the
                # descriptor via ``os.close(fd)`` instead would close the fd
                # but leave the socket object thinking it is open.
                sock = getattr(transport, "_sock", None)
                if sock is None:
                    sock = getattr(transport.get_extra_info("socket"), "_sock", None)
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        logger.debug("stale_pool_socket_close_failed", exc_info=True)
                try:
                    transport._sock = None
                except Exception:
                    logger.debug("stale_pool_transport_clear_failed", exc_info=True)


#: The cached session factory, and the engine instance it was built for.
_session_factory: async_sessionmaker[AsyncSession] | None = None
_factory_engine: AsyncEngine | None = None


def get_async_session_factory() -> async_sessionmaker[AsyncSession] | None:
    """Return an async session factory, or None if no engine.

    Derived from :func:`get_engine` so a retired engine's factory is rebuilt
    alongside it; within one loop the factory is stable as before.
    """
    global _session_factory, _factory_engine
    engine = get_engine()
    if engine is None:
        return None
    if _session_factory is None or _factory_engine is not engine:
        _session_factory = async_sessionmaker(engine, expire_on_commit=False)
        _factory_engine = engine
    return _session_factory


def reset_engine_cache() -> None:
    """Clear the engine/factory caches — for test isolation only."""
    global _engine_loop, _session_factory, _factory_engine
    _build_engine.cache_clear()
    _engine_loop = None
    _session_factory = None
    _factory_engine = None


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency that yields an async DB session."""
    factory = get_async_session_factory()
    if factory is None:
        raise RuntimeError("No database configured")
    async with factory() as session:
        yield session


class Base(DeclarativeBase):
    pass


class TaskRecord(Base):
    """Persistent task records for durability across restarts."""

    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    # Canonical execution identity (#41). Nullable: rows predating the Run spine
    # and builds with no Run store wired still write a receipt.
    run_id: Mapped[str | None] = mapped_column(String(64), index=True)
    # Originating and service identities are durable task receipt evidence;
    # they must survive queue persistence independently of the request body.
    user_id: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    service_principal_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    delegation_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    actor_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="user")
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    workspace: Mapped[str] = mapped_column(String(500), nullable=False)
    tier: Mapped[int] = mapped_column(Integer, default=2)
    phase: Mapped[str | None] = mapped_column(String(20))
    progress: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Immutable task inputs needed to rebuild the receipt after a process
    # restart. The Run remains the execution authority; these are its receipt's
    # original dispatch inputs, not a second execution record.
    task_type: Mapped[str | None] = mapped_column(String(200))
    agent_id: Mapped[str | None] = mapped_column(String(200))
    capability: Mapped[str | None] = mapped_column(String(200))
    program_context: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    lane: Mapped[str] = mapped_column(String(20), nullable=False, default="background")
    priority_tier: Mapped[str] = mapped_column(String(2), nullable=False, default="P2")
    session_id: Mapped[str | None] = mapped_column(String(200))
    constraints: Mapped[list[Any] | None] = mapped_column(JSONB)
    branch: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MemoryEntry(Base):
    """Vector-searchable memory entries for codebase knowledge."""

    __tablename__ = "memory_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    layer: Mapped[str] = mapped_column(String(50), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # Vector embedding — 1536 dims (OpenAI ada-002 compatible)
    # Will be None if pgvector is not installed
    if Vector is not None:
        embedding: Mapped[list[float] | None] = mapped_column(Vector(1536))


class KnowledgeNode(Base):
    """Knowledge graph nodes for module/function dependency tracking."""

    __tablename__ = "knowledge_nodes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    node_type: Mapped[str] = mapped_column(String(50), nullable=False)  # module, function, class
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    depends_on: Mapped[list[Any] | None] = mapped_column(JSONB)  # list of node names
    metadata_: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_knowledge_workspace_type", "workspace", "node_type"),)
