"""Durable Workshop stores on SQLite (#2861).

The SQLite twins of the three Workshop stores: widget registrations, workspace
templates and the composition boundary. Each carries the durability contract
its in-memory reference defines — the reads that drive a render are identical
after the process that wrote them is gone, which is exactly what the
conformance suite's restart leg proves over a real file.

The revision contract lives in the write path: the composition save is one
``BEGIN IMMEDIATE`` transaction that reads the current row, refuses a stale
``expected_revision`` (the loud conflict two concurrent editors must get),
increments, writes, and reads its own row back — the "a write that did not
land is not a success" discipline, held by the database rather than by hope.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.sqlite_schema import execute_schema_script, serialized_schema_upgrade
from maistro.workshop.model import (
    CompositionLayout,
    CompositionRecord,
    CompositionScope,
    LayoutPersistenceError,
    WidgetRegistration,
    WidgetRegistrationConflict,
    WidgetResolution,
    WorkspaceTemplate,
    check_revision,
    parse_host_surface,
    version_sort_key,
)

if TYPE_CHECKING:
    import aiosqlite

_REGISTRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS workshop_widget_registrations (
    widget_id TEXT NOT NULL,
    host TEXT NOT NULL,
    title TEXT NOT NULL,
    extension_id TEXT NOT NULL,
    version TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    publisher TEXT,
    permissions TEXT NOT NULL DEFAULT '[]',
    registered_at REAL NOT NULL,
    PRIMARY KEY (widget_id, host)
);
"""

_TEMPLATES_DDL = """
CREATE TABLE IF NOT EXISTS workshop_workspace_templates (
    template_id TEXT NOT NULL,
    version TEXT NOT NULL,
    document TEXT NOT NULL,
    saved_at REAL NOT NULL,
    PRIMARY KEY (template_id, version)
);
"""

_COMPOSITIONS_DDL = """
CREATE TABLE IF NOT EXISTS workshop_compositions (
    scope_key TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    updated_at REAL NOT NULL,
    document TEXT NOT NULL
);
"""


def _timestamp(value: datetime) -> float:
    return value.timestamp()


def _from_timestamp(value: float) -> datetime:
    return datetime.fromtimestamp(value, tz=UTC)


class SqliteWidgetRegistry:
    """SQLite ``WidgetRegistry``: registrations survive restarts."""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _REGISTRATIONS_DDL)
            await _upgrade_registration_columns(self._conn)

    async def register(self, registration: WidgetRegistration) -> None:
        async with self._lock:
            cursor = await self._conn.execute(
                "SELECT title, extension_id, version, source_sha256, publisher, permissions "
                "FROM workshop_widget_registrations WHERE widget_id = ? AND host = ?",
                (registration.widget_id, registration.host),
            )
            row = await cursor.fetchone()
            if row is not None:
                if tuple(row) == (
                    registration.title,
                    registration.extension_id,
                    registration.version,
                    registration.source_sha256,
                    registration.publisher,
                    _dump_permissions(registration.permissions),
                ):
                    return
                raise WidgetRegistrationConflict(
                    f"widget {registration.widget_id!r} is already registered for "
                    f"{registration.host!r}; refusing the different declaration"
                )
            await self._conn.execute(
                "INSERT INTO workshop_widget_registrations "
                "(widget_id, host, title, extension_id, version, source_sha256, publisher, "
                "permissions, registered_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    registration.widget_id,
                    registration.host,
                    registration.title,
                    registration.extension_id,
                    registration.version,
                    registration.source_sha256,
                    registration.publisher,
                    _dump_permissions(registration.permissions),
                    _timestamp(datetime.now(UTC)),
                ),
            )
            await self._conn.commit()

    async def resolve(
        self, widget_id: str, *, host: str | None = None, version: str | None = None
    ) -> WidgetResolution:
        async with self._lock:
            if host is None:
                cursor = await self._conn.execute(
                    "SELECT widget_id, host, title, extension_id, version, source_sha256, "
                    "publisher, permissions "
                    "FROM workshop_widget_registrations WHERE widget_id = ? ORDER BY host LIMIT 1",
                    (widget_id,),
                )
            else:
                cursor = await self._conn.execute(
                    "SELECT widget_id, host, title, extension_id, version, source_sha256, "
                    "publisher, permissions "
                    "FROM workshop_widget_registrations WHERE widget_id = ? AND host = ?",
                    (widget_id, host),
                )
            row = await cursor.fetchone()
            if row is not None:
                registration = _registration_row(row)
                if version is not None and registration.version != version:
                    return WidgetResolution(
                        widget_id=widget_id, available=False, reason="version_mismatch"
                    )
                return WidgetResolution(
                    widget_id=widget_id,
                    available=True,
                    registration=registration,
                )
            cursor = await self._conn.execute(
                "SELECT 1 FROM workshop_widget_registrations WHERE widget_id = ? LIMIT 1",
                (widget_id,),
            )
            known = await cursor.fetchone()
            reason = (
                "host_mismatch" if (known is not None and host is not None) else "unknown_widget"
            )
            return WidgetResolution(widget_id=widget_id, available=False, reason=reason)

    async def registered_ids(self, *, host: str | None = None) -> list[str]:
        async with self._lock:
            if host is None:
                cursor = await self._conn.execute(
                    "SELECT DISTINCT widget_id FROM workshop_widget_registrations"
                )
            else:
                cursor = await self._conn.execute(
                    "SELECT DISTINCT widget_id FROM workshop_widget_registrations WHERE host = ?",
                    (host,),
                )
            rows = await cursor.fetchall()
            return sorted(str(row[0]) for row in rows)


def _dump_permissions(permissions: tuple[str, ...]) -> str:
    """The durable JSON form of a registration's permission tokens."""
    return json.dumps(list(permissions), separators=(",", ":"))


def _load_permissions(raw: Any) -> tuple[str, ...]:
    value = json.loads(str(raw or "[]"))
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("durable permissions must be a JSON list of strings")
    return tuple(value)


async def _upgrade_registration_columns(conn: aiosqlite.Connection) -> None:
    """Add the identity columns to a registrations table that predates them.

    ``CREATE TABLE IF NOT EXISTS`` gives a fresh database the full shape but
    leaves an older file untouched; the identity columns ride an ALTER with
    NULL/empty defaults so pre-identity rows read back as ``publisher=None``
    with no permissions — the honest "identity not attested" state — instead
    of failing every read after an upgrade.
    """
    cursor = await conn.execute("PRAGMA table_info(workshop_widget_registrations)")
    columns = {str(row[1]) for row in await cursor.fetchall()}
    if "publisher" not in columns:
        await conn.execute("ALTER TABLE workshop_widget_registrations ADD COLUMN publisher TEXT")
    if "permissions" not in columns:
        await conn.execute(
            "ALTER TABLE workshop_widget_registrations "
            "ADD COLUMN permissions TEXT NOT NULL DEFAULT '[]'"
        )


def _registration_row(row: Any) -> WidgetRegistration:
    (
        widget_id,
        host,
        title,
        extension_id,
        version,
        source_sha256,
        publisher,
        permissions,
    ) = row
    return WidgetRegistration(
        widget_id=str(widget_id),
        host=parse_host_surface(str(host)),
        title=str(title),
        extension_id=str(extension_id),
        version=str(version),
        source_sha256=str(source_sha256),
        publisher=str(publisher) if publisher is not None else None,
        permissions=_load_permissions(permissions),
    )


class SqliteWorkspaceTemplateStore:
    """SQLite ``WorkspaceTemplateStore``: versioned rows over canonical JSON.

    M1 product-local projection: Workspace
    M1 product-local projection: Template

    Stores Workshop workspace pattern envelopes keyed by ``(template_id, version)``;
    canonical Workspace and spec-template entities remain owned by ``maistro.workspaces``
    and ``maistro.builders``.
    """

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _TEMPLATES_DDL)

    async def save_template(self, template: WorkspaceTemplate) -> None:
        document = json.dumps(template.model_dump(), sort_keys=True, separators=(",", ":"))
        async with self._lock:
            await self._conn.execute(
                "INSERT INTO workshop_workspace_templates (template_id, version, document, saved_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(template_id, version) DO UPDATE SET document = excluded.document",
                (template.template_id, template.version, document, _timestamp(datetime.now(UTC))),
            )
            await self._conn.commit()

    async def get_template(
        self, template_id: str, *, version: str | None = None
    ) -> WorkspaceTemplate | None:
        async with self._lock:
            if version is not None:
                cursor = await self._conn.execute(
                    "SELECT document FROM workshop_workspace_templates "
                    "WHERE template_id = ? AND version = ?",
                    (template_id, version),
                )
                row = await cursor.fetchone()
                return _template_row(row)
            cursor = await self._conn.execute(
                "SELECT document, version FROM workshop_workspace_templates WHERE template_id = ?",
                (template_id,),
            )
            rows = await cursor.fetchall()
            if not rows:
                return None
            best = max(rows, key=lambda r: version_sort_key(str(r[1])))
            return _template_row((best[0],))

    async def list_templates(self) -> list[WorkspaceTemplate]:
        async with self._lock:
            cursor = await self._conn.execute(
                "SELECT document FROM workshop_workspace_templates ORDER BY template_id, version"
            )
            rows = await cursor.fetchall()
            templates = []
            for row in rows:
                template = _template_row(row)
                if template is not None:
                    templates.append(template)
            return templates

    async def delete_template(self, template_id: str) -> None:
        async with self._lock:
            await self._conn.execute(
                "DELETE FROM workshop_workspace_templates WHERE template_id = ?", (template_id,)
            )
            await self._conn.commit()


def _template_row(row: Any | None) -> WorkspaceTemplate | None:
    if row is None:
        return None
    parsed = json.loads(str(row[0]))
    return WorkspaceTemplate.model_validate(parsed)


class SqliteWorkspaceLayoutStore:
    """SQLite ``WorkspaceLayoutStore``: the durable composition boundary.

    M1 product-local projection: Workspace

    Persists presentation compositions keyed by Workspace/Project scope; canonical
    Workspace ownership remains in ``maistro.workspaces``.
    """

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._write_lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _COMPOSITIONS_DDL)

    async def load_layout(self, scope: CompositionScope) -> CompositionRecord | None:
        async with self._write_lock:
            cursor = await self._conn.execute(
                "SELECT schema_version, revision, updated_at, document "
                "FROM workshop_compositions WHERE scope_key = ?",
                (scope.key,),
            )
            row = await cursor.fetchone()
            return _composition_row(row)

    async def save_layout(
        self,
        scope: CompositionScope,
        layout: CompositionLayout,
        *,
        expected_revision: int | None = None,
    ) -> CompositionRecord:
        async with self._write_lock:
            # One BEGIN IMMEDIATE transaction per the module contract: take
            # SQLite's write lock before reading the revision so concurrent
            # connections cannot both read revision N and write N+1.
            await self._conn.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self._conn.execute(
                    "SELECT schema_version, revision, updated_at, document "
                    "FROM workshop_compositions WHERE scope_key = ?",
                    (scope.key,),
                )
                row = await cursor.fetchone()
                current = _composition_row(row)
                check_revision(current.revision if current is not None else 0, expected_revision)
            except BaseException:
                await self._conn.rollback()
                raise
            revision = (current.revision if current is not None else 0) + 1
            now = datetime.now(UTC)
            document = json.dumps(layout.model_dump(), sort_keys=True, separators=(",", ":"))
            await self._conn.execute(
                "INSERT INTO workshop_compositions (scope_key, schema_version, revision, updated_at, document) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(scope_key) DO UPDATE SET "
                "schema_version = excluded.schema_version, revision = excluded.revision, "
                "updated_at = excluded.updated_at, document = excluded.document",
                (scope.key, 1, revision, _timestamp(now), document),
            )
            await self._conn.commit()
            cursor = await self._conn.execute(
                "SELECT schema_version, revision, updated_at, document "
                "FROM workshop_compositions WHERE scope_key = ?",
                (scope.key,),
            )
            read_back = _composition_row(await cursor.fetchone())
            if read_back is None or read_back.layout.model_dump() != layout.model_dump():
                raise LayoutPersistenceError(
                    f"composition save for {scope.key} did not land: the stored row does "
                    "not match what was written"
                )
            return read_back


def _composition_row(row: Any | None) -> CompositionRecord | None:
    if row is None:
        return None
    schema_version, revision, updated_at, document = row
    parsed = json.loads(str(document))
    return CompositionRecord(
        schema_version=int(schema_version),
        revision=int(revision),
        updated_at=_from_timestamp(float(updated_at)),
        layout=CompositionLayout.model_validate(parsed),
    )


__all__ = [
    "SqliteWidgetRegistry",
    "SqliteWorkspaceLayoutStore",
    "SqliteWorkspaceTemplateStore",
]
