"""Locating a real PostgreSQL for the conformance suites.

Lives in `maistro.testing` rather than a conftest because three suites need it —
persistence (#122), the execution spine (#132), and the container wiring — and
they sit in sibling test directories that cannot import each other's conftest.
A helper duplicated per directory would be several definitions of "is there a
database", which is the drift the conformance suites exist to catch.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

#: Environment variable naming a *migrated* PostgreSQL to test against. CI runs
#: a `postgres` service and `alembic upgrade head` before pytest; unset locally,
#: the PostgreSQL cases of each backend-parametrized suite skip.
POSTGRES_DSN_ENV = "MAISTRO_TEST_PG_DSN"


def postgres_dsn() -> str:
    """The configured DSN, or ``""`` when no server is available."""
    return os.getenv(POSTGRES_DSN_ENV, "").strip()


@asynccontextmanager
async def temp_postgres_database(
    dsn: str, *, name_hint: str = "maistro_test"
) -> AsyncIterator[str]:
    """Create a throwaway database on the server ``dsn`` names; yield its DSN.

    The conformance suites run against a *migrated* database; the
    self-provisioning legs (#3244) need the opposite — a database holding
    nothing, exactly what a bare CI service container or a deployment
    mid-cutover presents to container wiring. The database is created over a
    maintenance connection (``CREATE DATABASE`` cannot run inside a
    transaction, hence a dedicated connection rather than a pool
    transaction) and dropped ``WITH (FORCE)`` on exit so a crashed run cannot
    leak it. The yielded DSN keeps the input's server and credentials and
    swaps only the database name.
    """
    import asyncpg

    parsed = urlsplit(dsn)
    if not parsed.scheme or not parsed.netloc:
        msg = "temp_postgres_database needs a URL-shaped DSN"
        raise ValueError(msg)
    name = f"{name_hint}_{uuid4().hex[:10]}"
    admin = await asyncpg.connect(dsn)
    try:
        await admin.execute(f'CREATE DATABASE "{name}"')
    finally:
        await admin.close()
    try:
        yield urlunsplit(parsed._replace(path=f"/{name}"))
    finally:
        admin = await asyncpg.connect(dsn)
        try:
            await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        finally:
            await admin.close()


async def provision_workspace(pool: Any, workspace_id: str) -> None:
    """Give a PG fixture the canonical Workspace its Root Project needs (#37).

    The admission fence makes ``create_root`` refuse a Workspace id nothing
    canonical owns, which is exactly what every scratch id a suite mints is
    until provisioned. Production never hits this — the container provisions
    its configured Workspace at startup and Hive's imports provision theirs —
    so fixtures provision the same way, through ``PgWorkspaceStore.create``.

    Idempotent on purpose: workspace rows are durable and deliberately not in
    the scratch-truncate list, so a suite re-run meets the id it wrote last
    time. The pool is shared with the caller; nothing here closes it.
    """
    from maistro.projects.pg_scope_store import PgProjectScopeStore
    from maistro.workspaces.pg_store import PgWorkspaceStore

    store = PgWorkspaceStore(pool, project_store=PgProjectScopeStore(pool))
    if await store.get(workspace_id) is None:
        await store.create(creator_user_id="test", name=workspace_id, workspace_id=workspace_id)


__all__ = ["POSTGRES_DSN_ENV", "postgres_dsn", "provision_workspace", "temp_postgres_database"]
