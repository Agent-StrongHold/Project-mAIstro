"""Which Workspace store each backend actually yields (#516).

`wire_workspace_store` is the only thing standing between a `postgresql://`
deployment and Workspaces that vanish on restart, and the way that goes wrong
is silent: the selection falls back and everything still works, until the
process restarts. So the selection is asserted rather than assumed.

Every test here used to pair an `InMemoryProjectScopeStore` with a SQLite or
PostgreSQL Workspace store and assert that was correct -- constructing, in the
suite itself, the split this issue's acceptance criteria forbid: "so a
deployment cannot end up with its Workspaces in one database and their Root
Projects in another". One test asserted the fallback *by name*. The tests
encoded the defect, which is why the defect survived them (Codex, #516).

Each backend is now exercised against its own Project store, and the pairs
that cannot be honoured are asserted to be refused rather than silently split.
"""

from __future__ import annotations

import inspect
import logging
import os

import pytest

from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.testing.postgres import postgres_dsn
from maistro.types.errors import ConfigError
from maistro.workspaces import wiring as wiring_mod
from maistro.workspaces.pg_store import PgWorkspaceStore
from maistro.workspaces.store import InMemoryWorkspaceStore, WorkspaceStore
from maistro.workspaces.wiring import WORKSPACE_PG_TABLES, wire_workspace_store


async def test_no_backend_yields_the_in_memory_reference() -> None:
    store = await wire_workspace_store(None, project_store=InMemoryProjectScopeStore())

    assert isinstance(store, InMemoryWorkspaceStore)


async def test_a_sqlite_project_store_yields_the_sqlite_store_with_its_schema(tmp_path) -> None:
    import aiosqlite

    from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
    from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

    conn = await aiosqlite.connect(tmp_path / "wired.db")
    try:
        project_store = SqliteProjectScopeStore(conn)
        await project_store.ensure_schema()
        store = await wire_workspace_store(conn, project_store=project_store)

        assert isinstance(store, SqliteWorkspaceStore)
        # `ensure_schema` ran: the tables exist without the caller doing anything.
        # `canonical_workspace_deletions` is #37's tombstone — deletion is a
        # recorded fact, not an absent row.
        async with conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'canonical_workspace%'"
        ) as cursor:
            tables = {row[0] for row in await cursor.fetchall()}
        assert tables == {
            "canonical_workspaces",
            "canonical_workspace_memberships",
            "canonical_workspace_deletions",
        }
    finally:
        await conn.close()


async def test_the_selected_store_files_root_projects_in_the_store_it_was_given() -> None:
    """The reason this takes `project_store` rather than resolving one.

    A Workspace whose Root Project is filed in a different database is a
    Workspace whose Runs cannot be filed, and nothing about the Workspace row
    would show it.
    """
    scope_store = InMemoryProjectScopeStore()
    store = await wire_workspace_store(None, project_store=scope_store)

    workspace = await store.create(creator_user_id="someone", name="Wired")

    assert store.project_store is scope_store
    assert (await scope_store.root_for_workspace(workspace.workspace_id)).is_root


def _pg_projects():
    """A real `PgProjectScopeStore`, which needs no live pool to construct.

    A hand-written double was the first attempt and it was wrong: named
    `_PgProjectStoreDouble`, it did not match the prefix the selector reads, so
    every refusal test passed the selector a store it classified as in-memory
    and asserted a refusal that never came. The real class costs nothing here --
    `__init__` only stores the pool -- and cannot drift from what the selector
    actually sees.
    """
    from maistro.projects.pg_scope_store import PgProjectScopeStore

    return PgProjectScopeStore(None)  # type: ignore[arg-type]


def _sqlite_projects():
    """Likewise: `__init__` binds the connection and performs no I/O."""
    from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore

    return SqliteProjectScopeStore(None)  # type: ignore[arg-type]


class _UnmigratedPool:
    """A pool whose database has none of the Workspace tables."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    async def fetchval(self, _query: str, argument: str) -> bool:
        self.asked.append(argument)
        return False


async def test_an_unmigrated_postgres_pool_is_refused_rather_than_split(caplog) -> None:
    """The old behaviour here was the defect, and this test asserted it.

    It fell back to the in-memory store and warned. But the Projects are in
    PostgreSQL either way, so the "fallback" filed Workspaces in one place and
    their Root Projects in another -- and unlike a warning, that is not fixed
    by restarting with the right configuration, because the rows are already
    split.
    """
    pool = _UnmigratedPool()

    with (
        caplog.at_level(logging.WARNING, logger="maistro.workspaces.wiring"),
        pytest.raises(ConfigError, match="alembic upgrade head"),
    ):
        await wire_workspace_store(None, project_store=_pg_projects(), pg_pool=pool)

    assert pool.asked == [f"public.{table}" for table in WORKSPACE_PG_TABLES]
    for table in WORKSPACE_PG_TABLES:
        assert table in caplog.text


async def test_postgres_projects_without_a_pool_are_refused() -> None:
    with pytest.raises(ConfigError, match="no pool reached"):
        await wire_workspace_store(None, project_store=_pg_projects())


async def test_sqlite_projects_without_a_connection_are_refused() -> None:
    """Otherwise Workspaces are in-process while their Root Projects persist."""
    with pytest.raises(ConfigError, match="no connection reached"):
        await wire_workspace_store(None, project_store=_sqlite_projects())


async def test_a_migrated_postgres_pool_yields_the_postgres_store() -> None:
    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            msg = (
                "MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: "
                "the PostgreSQL selection cannot be checked and must not be "
                "silently skipped"
            )
            raise RuntimeError(msg)
        pytest.skip("set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database")

    asyncpg = pytest.importorskip("asyncpg")
    from maistro.projects.pg_scope_store import PgProjectScopeStore

    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=2)
    try:
        store = await wire_workspace_store(
            None, project_store=PgProjectScopeStore(pool), pg_pool=pool
        )

        assert isinstance(store, PgWorkspaceStore)
    finally:
        await pool.close()


def test_every_implementation_satisfies_the_protocol() -> None:
    """`WorkspaceStore` is a runtime-checkable Protocol, so this is a real
    structural check rather than a declaration of intent."""
    from maistro.projects.pg_scope_store import PgProjectScopeStore
    from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
    from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

    implementations = [
        InMemoryWorkspaceStore(project_store=InMemoryProjectScopeStore()),
        SqliteWorkspaceStore(None, project_store=SqliteProjectScopeStore(None)),  # type: ignore[arg-type]
        PgWorkspaceStore(None, project_store=PgProjectScopeStore(None)),  # type: ignore[arg-type]
    ]

    assert [isinstance(store, WorkspaceStore) for store in implementations] == [True] * 3


def test_a_durable_store_refuses_a_project_store_that_cannot_join_its_transaction() -> None:
    """#1121: a Workspace and its Root Project are one transaction, and a
    Project store with no transaction to join (the in-memory reference) would
    put the two writes back on either side of a crash boundary. The wiring
    never pairs them, so the pairing is refused where it would be made rather
    than served by a compensating path that cannot keep the promise."""
    from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

    with pytest.raises(TypeError, match="#1121"):
        SqliteWorkspaceStore(None, project_store=InMemoryProjectScopeStore())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="#1121"):
        PgWorkspaceStore(None, project_store=InMemoryProjectScopeStore())  # type: ignore[arg-type]


def test_the_container_requires_the_workspace_tables_of_a_postgres_deployment() -> None:
    """Otherwise a `postgresql://` deployment that skipped `alembic upgrade
    head` learns about it from the fallback warning, in a log, after the fact."""
    from maistro.container import _REQUIRED_PG_TABLES

    assert set(WORKSPACE_PG_TABLES) <= set(_REQUIRED_PG_TABLES)


class _MigratedPool:
    def __init__(self) -> None:
        self.asked: list[str] = []

    async def fetchval(self, _query: str, argument: str) -> bool:
        self.asked.append(argument)
        return True


async def test_migrated_postgres_pool_stub_selects_pg_store_and_kwonly_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sig = inspect.signature(wire_workspace_store)
    assert sig.parameters["project_store"].kind is inspect.Parameter.KEYWORD_ONLY

    pool = _MigratedPool()
    store = await wire_workspace_store(None, project_store=_pg_projects(), pg_pool=pool)
    assert isinstance(store, PgWorkspaceStore)
    assert pool.asked == [f"public.{table}" for table in WORKSPACE_PG_TABLES]

    # Non-interned backend strings must compare by value (==), not identity (is),
    # and unknown backends greater than "sqlite" must still fall through to memory.
    non_interned_pg = "".join(["post", "gres"])
    assert non_interned_pg == "postgres" and non_interned_pg is not "postgres"  # noqa: F632
    monkeypatch.setattr(wiring_mod, "backend_of", lambda _ps: non_interned_pg)
    store_pg = await wire_workspace_store(None, project_store=_pg_projects(), pg_pool=pool)
    assert isinstance(store_pg, PgWorkspaceStore)

    non_interned_sq = "".join(["sq", "lite"])
    assert non_interned_sq == "sqlite" and non_interned_sq is not "sqlite"  # noqa: F632
    monkeypatch.setattr(wiring_mod, "backend_of", lambda _ps: non_interned_sq)
    with pytest.raises(ConfigError, match="no connection reached"):
        await wire_workspace_store(None, project_store=_sqlite_projects())

    monkeypatch.setattr(wiring_mod, "backend_of", lambda _ps: "zzz_custom")
    fallback = await wire_workspace_store(None, project_store=InMemoryProjectScopeStore())
    assert isinstance(fallback, InMemoryWorkspaceStore)
