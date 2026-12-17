"""SQLAlchemy models and engine factory for PostgreSQL persistence (ADR-011)."""

from __future__ import annotations

import functools
import logging
import os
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

from maistro.config.database import resolve_database_url, to_async_url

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

DEFAULT_SA_POOL_SIZE = 5
DEFAULT_SA_MAX_OVERFLOW = 10
DEFAULT_SA_POOL_RECYCLE = 1800
DEFAULT_SA_POOL_PRE_PING = False


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        logger.warning("Ignoring invalid integer for %s=%r; using default %d", name, raw, default)
        return default
    return value if value >= 0 else default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default


@functools.lru_cache(maxsize=1)
def get_engine() -> AsyncEngine | None:
    """Return an async SQLAlchemy engine, or None if no database is configured.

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
    url = to_async_url(resolve_database_url())
    if not url:
        return None
    engine_kwargs: dict[str, Any] = {
        "pool_pre_ping": _env_bool("MAISTRO_SA_POOL_PRE_PING", DEFAULT_SA_POOL_PRE_PING),
    }
    if not url.startswith("sqlite"):
        engine_kwargs["pool_size"] = _env_int("MAISTRO_SA_POOL_SIZE", DEFAULT_SA_POOL_SIZE)
        engine_kwargs["max_overflow"] = _env_int("MAISTRO_SA_MAX_OVERFLOW", DEFAULT_SA_MAX_OVERFLOW)
        engine_kwargs["pool_recycle"] = _env_int("MAISTRO_SA_POOL_RECYCLE", DEFAULT_SA_POOL_RECYCLE)
    try:
        return create_async_engine(url, **engine_kwargs)
    except Exception as exc:
        logger.warning("Failed to create database engine: %s", exc)
        return None


@functools.lru_cache(maxsize=1)
def get_async_session_factory() -> async_sessionmaker[AsyncSession] | None:
    """Return an async session factory, or None if no engine."""
    engine = get_engine()
    if engine is None:
        return None
    return async_sessionmaker(engine, expire_on_commit=False)


def reset_engine_cache() -> None:
    """Clear the engine/factory caches — for test isolation only."""
    get_engine.cache_clear()
    get_async_session_factory.cache_clear()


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
