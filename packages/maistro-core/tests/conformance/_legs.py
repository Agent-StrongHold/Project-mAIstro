"""Backend legs for the generalized conformance suites (#892).

A *leg* is one production implementation of a protocol, plus the knowledge
the contract checks must not have: how to build it, how to simulate a
process restart over the same durable state, and how to close it. A check
that only uses ``leg.store()`` and ``await leg.restart()`` runs unchanged on
every leg — that is the whole experiment.

The PostgreSQL leg follows the repo's established honest-skip discipline
(``tests/events/test_durable_store_conformance.py``): it runs against a real
server named by ``MAISTRO_TEST_DATABASE_URL`` and *skips* without one, unless
``MAISTRO_REQUIRE_PG_LEGS`` is set, in which case a missing URL is a
misconfiguration and must fail loudly. A skipped leg is untested, not
passing — which is exactly the kind of gap this suite exists to make loud.

Legs isolate their rows by namespace (every check mints a fresh token into
its ids) rather than by truncating tables, so the suite never depends on
exclusive ownership of the database it points at.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

import pytest

#: Environment variable naming the PostgreSQL server the durable leg runs
#: against. Same contract as the events durable-store conformance suite;
#: ``MAISTRO_TEST_PG_DSN`` is also honored for CI jobs (such as
#: ``quality-acceptance``) that export the DSN under that name.
PG_URL_ENV = "MAISTRO_TEST_DATABASE_URL"
PG_DSN_ENV = "MAISTRO_TEST_PG_DSN"

#: When this is set, an empty ``PG_URL_ENV`` is a CI misconfiguration, not a
#: skip: the leg must run and must not silently go green.
PG_REQUIRE_ENV = "MAISTRO_REQUIRE_PG_LEGS"


def require_postgres_url() -> str:
    """The durable-test server URL, or a skip unless a server is guaranteed."""
    url = os.environ.get(PG_URL_ENV, "") or os.environ.get(PG_DSN_ENV, "")
    if url:
        return url
    if os.environ.get(PG_REQUIRE_ENV):
        msg = (
            f"{PG_REQUIRE_ENV} is set but neither {PG_URL_ENV} nor {PG_DSN_ENV} is set: "
            "the PostgreSQL leg cannot run and must not be silently skipped"
        )
        raise RuntimeError(msg)
    pytest.skip(f"{PG_URL_ENV}/{PG_DSN_ENV} is unset; the PostgreSQL leg needs a real server")


@dataclass
class ConformanceLeg:
    """One protocol implementation under test, plus its lifecycle handles."""

    name: str
    """Backend identifier used in node IDs and the xfail matrix."""

    durable: bool
    """Whether state survives ``restart()`` — and must, per the contract."""

    _store: Any = field(repr=False, default=None)
    _restart: Any = field(repr=False, default=None)
    _close: Any = field(repr=False, default=None)

    def store(self) -> Any:
        return self._store

    async def restart(self) -> Any:
        """Reopen the store over the same durable state (a no-op in memory)."""
        if self._restart is None:
            return self._store
        return await self._restart()

    async def aclose(self) -> None:
        if self._close is not None:
            await self._close()


async def _sqlite_invocation_leg(tmp_path: Any) -> ConformanceLeg:
    import aiosqlite

    from maistro.capabilities.invocation_store import SqliteInvocationStore

    path = tmp_path / "conformance-invocations.db"
    conn = await aiosqlite.connect(path)
    store = SqliteInvocationStore(conn)
    await store.ensure_schema()

    async def restart() -> SqliteInvocationStore:
        nonlocal conn
        await conn.close()
        conn = await aiosqlite.connect(path)
        fresh = SqliteInvocationStore(conn)
        await fresh.ensure_schema()
        return fresh

    async def close() -> None:
        await conn.close()

    return ConformanceLeg("sqlite", durable=True, _store=store, _restart=restart, _close=close)


async def _postgres_invocation_leg() -> ConformanceLeg:
    import asyncpg

    from maistro.capabilities.pg_invocation_store import PgInvocationStore

    pool = await asyncpg.create_pool(require_postgres_url(), min_size=1, max_size=2)
    store = PgInvocationStore(pool)
    await store.ensure_schema()
    # Rows are isolated by namespace, so no truncate: the leg must not assume
    # it owns the database (setup-cost evidence for the experiment record).
    return ConformanceLeg("postgres", durable=True, _store=store, _close=pool.close)


async def _sqlite_approval_leg(tmp_path: Any) -> ConformanceLeg:
    import aiosqlite

    from maistro.capabilities.approval_store import SqliteApprovalStore

    path = tmp_path / "conformance-approvals.db"
    conn = await aiosqlite.connect(path)
    store = SqliteApprovalStore(conn)
    await store.ensure_schema()

    async def restart() -> SqliteApprovalStore:
        nonlocal conn
        await conn.close()
        conn = await aiosqlite.connect(path)
        fresh = SqliteApprovalStore(conn)
        await fresh.ensure_schema()
        return fresh

    async def close() -> None:
        await conn.close()

    return ConformanceLeg("sqlite", durable=True, _store=store, _restart=restart, _close=close)


async def _postgres_approval_leg() -> ConformanceLeg:
    import asyncpg

    from maistro.capabilities.approval_store import PgApprovalStore

    pool = await asyncpg.create_pool(require_postgres_url(), min_size=1, max_size=2)
    store = PgApprovalStore(pool)
    await store.ensure_schema()
    return ConformanceLeg("postgres", durable=True, _store=store, _close=pool.close)


def in_memory_invocation_leg() -> ConformanceLeg:
    from maistro.capabilities.invocation import InMemoryInvocationStore

    return ConformanceLeg("memory", durable=False, _store=InMemoryInvocationStore())


def in_memory_approval_leg() -> ConformanceLeg:
    from maistro.capabilities.approval_store import InMemoryApprovalStore

    return ConformanceLeg("memory", durable=False, _store=InMemoryApprovalStore())


async def build_invocation_leg(backend: str, tmp_path: Any) -> ConformanceLeg:
    """Build the InvocationStore leg named by *backend*."""
    if backend == "memory":
        return in_memory_invocation_leg()
    if backend == "sqlite":
        return await _sqlite_invocation_leg(tmp_path)
    if backend == "postgres":
        return await _postgres_invocation_leg()
    raise ValueError(f"unknown InvocationStore backend {backend!r}")


async def build_approval_leg(backend: str, tmp_path: Any) -> ConformanceLeg:
    """Build the ApprovalStore leg named by *backend*."""
    if backend == "memory":
        return in_memory_approval_leg()
    if backend == "sqlite":
        return await _sqlite_approval_leg(tmp_path)
    if backend == "postgres":
        return await _postgres_approval_leg()
    raise ValueError(f"unknown ApprovalStore backend {backend!r}")


# ---------------------------------------------------------------------------
# The Workshop composition stack (#2861)
#
# The Workshop legs are bundles, not single stores: the composition runtime,
# the importer and the exporter are real consumers wired over the three
# durable stores, and the contract below checks them through that wiring —
# the way the host will run them. A restart rebuilds the whole bundle over
# the same durable substrate (the same file, the same database), which is
# what the durability checks read through.
# ---------------------------------------------------------------------------


@dataclass
class WorkshopBundle:
    """One wired Workshop stack: the three stores and their consumers."""

    registry: Any
    templates: Any
    layouts: Any
    runtime: Any
    importer: Any
    exporter: Any


def _wire_workshop_bundle(
    registry: Any,
    templates: Any,
    layouts: Any,
) -> WorkshopBundle:
    from maistro.workshop.exporter import WorkspaceTemplateExporter
    from maistro.workshop.importer import WorkspaceTemplateImporter
    from maistro.workshop.runtime import WorkshopCompositionRuntime

    runtime = WorkshopCompositionRuntime(layouts, registry)
    return WorkshopBundle(
        registry=registry,
        templates=templates,
        layouts=layouts,
        runtime=runtime,
        importer=WorkspaceTemplateImporter(templates, runtime, registry),
        exporter=WorkspaceTemplateExporter(templates, runtime),
    )


def _memory_workshop_bundle() -> WorkshopBundle:
    from maistro.workshop.registry import InMemoryWidgetRegistry
    from maistro.workshop.stores import InMemoryWorkspaceLayoutStore, InMemoryWorkspaceTemplateStore

    return _wire_workshop_bundle(
        InMemoryWidgetRegistry(),
        InMemoryWorkspaceTemplateStore(),
        InMemoryWorkspaceLayoutStore(),
    )


def in_memory_workshop_leg() -> ConformanceLeg:
    return ConformanceLeg("memory", durable=False, _store=_memory_workshop_bundle())


async def _sqlite_workshop_leg(tmp_path: Any) -> ConformanceLeg:
    import aiosqlite

    from maistro.workshop.sqlite_store import (
        SqliteWidgetRegistry,
        SqliteWorkspaceLayoutStore,
        SqliteWorkspaceTemplateStore,
    )

    path = tmp_path / "conformance-workshop.db"
    conn_ref: list[Any] = []

    async def open_bundle() -> WorkshopBundle:
        conn = await aiosqlite.connect(path)
        conn_ref.clear()
        conn_ref.append(conn)
        registry = SqliteWidgetRegistry(conn)
        templates = SqliteWorkspaceTemplateStore(conn)
        layouts = SqliteWorkspaceLayoutStore(conn)
        await registry.ensure_schema()
        await templates.ensure_schema()
        await layouts.ensure_schema()
        return _wire_workshop_bundle(registry, templates, layouts)

    async def reopen() -> WorkshopBundle:
        # Durability means the reopened file reproduces what was written —
        # registrations, templates and compositions alike.
        if conn_ref:
            await conn_ref[0].close()
        return await open_bundle()

    async def close() -> None:
        if conn_ref:
            await conn_ref[0].close()
            conn_ref.clear()

    bundle = await open_bundle()
    return ConformanceLeg("sqlite", durable=True, _store=bundle, _restart=reopen, _close=close)


async def _postgres_workshop_leg() -> ConformanceLeg:
    import asyncpg

    from maistro.workshop.pg_store import (
        PgWidgetRegistry,
        PgWorkspaceLayoutStore,
        PgWorkspaceTemplateStore,
    )

    pool_ref: list[Any] = []

    async def open_pool() -> Any:
        pool = await asyncpg.create_pool(require_postgres_url(), min_size=1, max_size=2)
        pool_ref.clear()
        pool_ref.append(pool)
        return pool

    async def open_bundle(pool: Any) -> WorkshopBundle:
        registry = PgWidgetRegistry(pool)
        templates = PgWorkspaceTemplateStore(pool)
        layouts = PgWorkspaceLayoutStore(pool)
        await registry.ensure_schema()
        await templates.ensure_schema()
        await layouts.ensure_schema()
        return _wire_workshop_bundle(registry, templates, layouts)

    async def reopen() -> WorkshopBundle:
        if pool_ref:
            await pool_ref[0].close()
            pool_ref.clear()
        pool = await open_pool()
        return await open_bundle(pool)

    async def close() -> None:
        if pool_ref:
            await pool_ref[0].close()
            pool_ref.clear()

    pool = await open_pool()
    bundle = await open_bundle(pool)
    return ConformanceLeg("postgres", durable=True, _store=bundle, _restart=reopen, _close=close)


async def build_workshop_leg(backend: str, tmp_path: Any) -> ConformanceLeg:
    """Build the Workshop composition-stack leg named by *backend*."""
    if backend == "memory":
        return in_memory_workshop_leg()
    if backend == "sqlite":
        return await _sqlite_workshop_leg(tmp_path)
    if backend == "postgres":
        return await _postgres_workshop_leg()
    raise ValueError(f"unknown Workshop backend {backend!r}")
