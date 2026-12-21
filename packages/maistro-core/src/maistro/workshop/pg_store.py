"""Durable Workshop stores on PostgreSQL (#2861).

The PostgreSQL twins of the three Workshop stores. Same contract, same
revision discipline, database-enforced: the composition save is one
transaction that reads the current row, refuses a stale ``expected_revision``,
increments, writes, and reads its own row back — the "a write that did not
land is not a success" rule held by the database rather than by hope.

Schema comes from ``ensure_schema`` (the capabilities-store contract: the
runtime creates the schema it needs), not from a parallel migration owner;
the deployment migration that formalizes the tables rides the same names.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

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
    import asyncpg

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
    registered_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (widget_id, host)
);
"""

_REGISTRATIONS_UPGRADE_DDL = """
ALTER TABLE workshop_widget_registrations ADD COLUMN IF NOT EXISTS publisher TEXT;
ALTER TABLE workshop_widget_registrations
    ADD COLUMN IF NOT EXISTS permissions TEXT NOT NULL DEFAULT '[]';
"""

_TEMPLATES_DDL = """
CREATE TABLE IF NOT EXISTS workshop_workspace_templates (
    template_id TEXT NOT NULL,
    version TEXT NOT NULL,
    document JSONB NOT NULL,
    saved_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (template_id, version)
);
"""

_COMPOSITIONS_DDL = """
CREATE TABLE IF NOT EXISTS workshop_compositions (
    scope_key TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL,
    revision BIGINT NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    document JSONB NOT NULL
);
"""


def _timestamp(value: datetime) -> float:
    return value.timestamp()


def _from_timestamp(value: float) -> datetime:
    return datetime.fromtimestamp(value, tz=UTC)


class PgWidgetRegistry:
    """PostgreSQL ``WidgetRegistry``: registrations survive restarts."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def ensure_schema(self) -> None:
        async with self._pool.acquire() as connection, connection.transaction():
            await connection.execute(_REGISTRATIONS_DDL)
            await connection.execute(_REGISTRATIONS_UPGRADE_DDL)

    async def register(self, registration: WidgetRegistration) -> None:
        async with self._pool.acquire() as connection, connection.transaction():
            existing = await connection.fetchrow(
                "SELECT title, extension_id, version, source_sha256, publisher, permissions "
                "FROM workshop_widget_registrations WHERE widget_id = $1 AND host = $2",
                registration.widget_id,
                registration.host,
            )
            if existing is not None:
                if tuple(existing) == (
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
            await connection.execute(
                "INSERT INTO workshop_widget_registrations "
                "(widget_id, host, title, extension_id, version, source_sha256, publisher, "
                "permissions, registered_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
                registration.widget_id,
                registration.host,
                registration.title,
                registration.extension_id,
                registration.version,
                registration.source_sha256,
                registration.publisher,
                _dump_permissions(registration.permissions),
                _timestamp(datetime.now(UTC)),
            )

    async def resolve(
        self, widget_id: str, *, host: str | None = None, version: str | None = None
    ) -> WidgetResolution:
        async with self._pool.acquire() as connection:
            if host is None:
                row = await connection.fetchrow(
                    "SELECT widget_id, host, title, extension_id, version, source_sha256, "
                    "publisher, permissions "
                    "FROM workshop_widget_registrations WHERE widget_id = $1 ORDER BY host LIMIT 1",
                    widget_id,
                )
            else:
                row = await connection.fetchrow(
                    "SELECT widget_id, host, title, extension_id, version, source_sha256, "
                    "publisher, permissions "
                    "FROM workshop_widget_registrations WHERE widget_id = $1 AND host = $2",
                    widget_id,
                    host,
                )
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
            known = host is not None and await connection.fetchval(
                "SELECT 1 FROM workshop_widget_registrations WHERE widget_id = $1 LIMIT 1",
                widget_id,
            )
            reason = "host_mismatch" if known else "unknown_widget"
            return WidgetResolution(widget_id=widget_id, available=False, reason=reason)

    async def registered_ids(self, *, host: str | None = None) -> list[str]:
        async with self._pool.acquire() as connection:
            if host is None:
                rows = await connection.fetch(
                    "SELECT DISTINCT widget_id FROM workshop_widget_registrations"
                )
            else:
                rows = await connection.fetch(
                    "SELECT DISTINCT widget_id FROM workshop_widget_registrations WHERE host = $1",
                    host,
                )
            return sorted(str(row[0]) for row in rows)


def _dump_permissions(permissions: tuple[str, ...]) -> str:
    """The durable JSON form of a registration's permission tokens."""
    return json.dumps(list(permissions), separators=(",", ":"))


def _load_permissions(raw: Any) -> tuple[str, ...]:
    value = json.loads(str(raw or "[]"))
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("durable permissions must be a JSON list of strings")
    return tuple(value)


def _registration_row(row: asyncpg.Record) -> WidgetRegistration:
    return WidgetRegistration(
        widget_id=str(row["widget_id"]),
        host=parse_host_surface(str(row["host"])),
        title=str(row["title"]),
        extension_id=str(row["extension_id"]),
        version=str(row["version"]),
        source_sha256=str(row["source_sha256"]),
        publisher=str(row["publisher"]) if row["publisher"] is not None else None,
        permissions=_load_permissions(row["permissions"]),
    )


class PgWorkspaceTemplateStore:
    """PostgreSQL ``WorkspaceTemplateStore``: versioned rows over JSONB.

    M1 product-local projection: Workspace
    M1 product-local projection: Template

    Stores Workshop workspace pattern envelopes keyed by ``(template_id, version)``;
    canonical Workspace and spec-template entities remain owned by ``maistro.workspaces``
    and ``maistro.builders``.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def ensure_schema(self) -> None:
        async with self._pool.acquire() as connection, connection.transaction():
            await connection.execute(_TEMPLATES_DDL)

    async def save_template(self, template: WorkspaceTemplate) -> None:
        document = json.dumps(template.model_dump(), sort_keys=True, separators=(",", ":"))
        async with self._pool.acquire() as connection, connection.transaction():
            await connection.execute(
                "INSERT INTO workshop_workspace_templates (template_id, version, document, saved_at) "
                "VALUES ($1, $2, $3::jsonb, $4) "
                "ON CONFLICT(template_id, version) DO UPDATE SET document = excluded.document",
                template.template_id,
                template.version,
                document,
                _timestamp(datetime.now(UTC)),
            )

    async def get_template(
        self, template_id: str, *, version: str | None = None
    ) -> WorkspaceTemplate | None:
        async with self._pool.acquire() as connection:
            if version is not None:
                row = await connection.fetchrow(
                    "SELECT document FROM workshop_workspace_templates "
                    "WHERE template_id = $1 AND version = $2",
                    template_id,
                    version,
                )
                return _template_row(row)
            rows = await connection.fetch(
                "SELECT document, version FROM workshop_workspace_templates WHERE template_id = $1",
                template_id,
            )
            if not rows:
                return None
            best = max(rows, key=lambda r: version_sort_key(str(r["version"])))
            return _template_row((best["document"],))

    async def list_templates(self) -> list[WorkspaceTemplate]:
        async with self._pool.acquire() as connection:
            rows = await connection.fetch(
                "SELECT document FROM workshop_workspace_templates ORDER BY template_id, version"
            )
            templates = []
            for row in rows:
                template = _template_row((row["document"],))
                if template is not None:
                    templates.append(template)
            return templates

    async def delete_template(self, template_id: str) -> None:
        async with self._pool.acquire() as connection, connection.transaction():
            await connection.execute(
                "DELETE FROM workshop_workspace_templates WHERE template_id = $1", template_id
            )


def _template_row(row: Any | None) -> WorkspaceTemplate | None:
    if row is None:
        return None
    document = row[0]
    if isinstance(document, str):
        parsed: Any = json.loads(document)
    else:
        parsed = json.loads(json.dumps(document))
    return WorkspaceTemplate.model_validate(parsed)


class PgWorkspaceLayoutStore:
    """PostgreSQL ``WorkspaceLayoutStore``: the durable composition boundary.

    M1 product-local projection: Workspace

    Persists presentation compositions keyed by Workspace/Project scope; canonical
    Workspace ownership remains in ``maistro.workspaces``.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def ensure_schema(self) -> None:
        async with self._pool.acquire() as connection, connection.transaction():
            await connection.execute(_COMPOSITIONS_DDL)

    async def load_layout(self, scope: CompositionScope) -> CompositionRecord | None:
        async with self._pool.acquire() as connection:
            row = await connection.fetchrow(
                "SELECT schema_version, revision, updated_at, document "
                "FROM workshop_compositions WHERE scope_key = $1",
                scope.key,
            )
            return _composition_row(row)

    async def save_layout(
        self,
        scope: CompositionScope,
        layout: CompositionLayout,
        *,
        expected_revision: int | None = None,
    ) -> CompositionRecord:
        async with self._pool.acquire() as connection, connection.transaction():
            # Serialize writers per scope: the revision read-check-write below is
            # only atomic if no two transactions interleave. A row lock
            # (SELECT .. FOR UPDATE) cannot cover the initially-absent-row case,
            # so use a transaction-scoped advisory lock keyed on the scope.
            await connection.execute("SELECT pg_advisory_xact_lock(hashtext($1))", scope.key)
            row = await connection.fetchrow(
                "SELECT schema_version, revision, updated_at, document "
                "FROM workshop_compositions WHERE scope_key = $1",
                scope.key,
            )
            current = _composition_row(row)
            check_revision(current.revision if current is not None else 0, expected_revision)
            revision = (current.revision if current is not None else 0) + 1
            now = datetime.now(UTC)
            document = json.dumps(layout.model_dump(), sort_keys=True, separators=(",", ":"))
            await connection.execute(
                "INSERT INTO workshop_compositions (scope_key, schema_version, revision, updated_at, document) "
                "VALUES ($1, $2, $3, $4, $5::jsonb) "
                "ON CONFLICT(scope_key) DO UPDATE SET "
                "schema_version = excluded.schema_version, revision = excluded.revision, "
                "updated_at = excluded.updated_at, document = excluded.document",
                scope.key,
                1,
                revision,
                _timestamp(now),
                document,
            )
            read_back = await connection.fetchrow(
                "SELECT schema_version, revision, updated_at, document "
                "FROM workshop_compositions WHERE scope_key = $1",
                scope.key,
            )
        landed = _composition_row(read_back)
        if landed is None or landed.layout.model_dump() != layout.model_dump():
            raise LayoutPersistenceError(
                f"composition save for {scope.key} did not land: the stored row does "
                "not match what was written"
            )
        return landed


def _composition_row(row: Any | None) -> CompositionRecord | None:
    if row is None:
        return None
    document = row["document"]
    if isinstance(document, str):
        parsed: Any = json.loads(document)
    else:
        parsed = json.loads(json.dumps(document))
    return CompositionRecord(
        schema_version=int(row["schema_version"]),
        revision=int(row["revision"]),
        updated_at=_from_timestamp(float(row["updated_at"])),
        layout=CompositionLayout.model_validate(parsed),
    )


__all__ = [
    "PgWidgetRegistry",
    "PgWorkspaceLayoutStore",
    "PgWorkspaceTemplateStore",
]
