"""SQLite GraphTemplate registry (#145).

The homelab twin of `PgGraphTemplateStore`. Every other store in this codebase
comes in all three backends, and a registry that existed only in memory and in
PostgreSQL would mean a SQLite deployment silently lost its templates on
restart — with the schedules that name them still pointing at nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from maistro.graph.definitions import GraphTemplate, NodeTemplate, TemplateLifecycle
from maistro.graph.templates import (
    SHARED_TEMPLATE_READ_ONLY,
    GraphTemplateConflict,
    GraphTemplateNotFound,
    NodeTemplateConflict,
    NodeTemplateNotFound,
    refuse_shared_template_write,
    revalidated,
)
from maistro.sqlite_schema import execute_schema_script, serialized_schema_upgrade

if TYPE_CHECKING:  # pragma: no cover - typing only
    import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS graph_templates (
    template_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    workspace_id TEXT NOT NULL,
    name TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (template_id, version)
);

CREATE INDEX IF NOT EXISTS idx_graph_templates_workspace
    ON graph_templates (workspace_id, name);
"""

_NODE_SCHEMA = """
CREATE TABLE IF NOT EXISTS node_templates (
    template_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    workspace_id TEXT NOT NULL,
    name TEXT NOT NULL,
    node_type TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (template_id, version)
);

CREATE INDEX IF NOT EXISTS idx_node_templates_workspace
    ON node_templates (workspace_id, name);
"""


class SqliteGraphTemplateStore:
    """Durable registry resolving `graph_template_id` to a GraphTemplate."""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn

    async def ensure_schema(self) -> None:
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _SCHEMA)
            await execute_schema_script(self._conn, _NODE_SCHEMA)

    async def put(self, template: GraphTemplate) -> GraphTemplate:
        """Register one version, idempotently for identical content.

        One conditional upsert. This used to be a read followed by a write,
        justified as "this store shares one serialised connection, so the check
        cannot race" -- which is not what a shared connection buys. `aiosqlite`
        serialises individual statements; a read-then-write pair spanning an
        `await` is two of them, and two coroutines publishing different content
        under one `(template_id, version)` could both see no row before either
        wrote. The second `INSERT OR REPLACE` then destroyed the first version
        silently, which is the one outcome this store exists to prevent
        (Codex, #563).

        See `SqliteNodeTemplateStore.put` for why the trailing `SELECT` is
        there: `changes()` cannot distinguish "the predicate rejected it" from
        "nothing needed changing".
        """
        existing = await self.get(template.template_id, version=template.version)
        family_shared = await self._family_shared(template.template_id)
        refuse_shared_template_write(template, existing=existing, family_shared=family_shared)
        content = revalidated(template).model_dump_json()
        await self._conn.execute(
            """INSERT INTO graph_templates
                   (template_id, version, workspace_id, name, content_hash, payload)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT (template_id, version) DO UPDATE
                   SET workspace_id = excluded.workspace_id,
                       name         = excluded.name,
                       payload      = json_set(
                                          excluded.payload,
                                          '$.lifecycle',
                                          COALESCE(
                                              json_extract(graph_templates.payload, '$.lifecycle'),
                                              'active'
                                          )
                                      )
                   WHERE graph_templates.content_hash = excluded.content_hash""",
            (
                template.template_id,
                template.version,
                template.workspace_id,
                template.name,
                template.content_hash,
                content,
            ),
        )
        cursor = await self._conn.execute(
            "SELECT content_hash FROM graph_templates WHERE template_id = ? AND version = ?",
            (template.template_id, template.version),
        )
        row = await cursor.fetchone()
        if row is None or row[0] != template.content_hash:
            await self._conn.rollback()
            raise GraphTemplateConflict(
                f"GraphTemplate {template.template_id!r} version {template.version} already "
                "exists with different content; register a new version instead"
            )
        await self._conn.commit()
        return template

    async def mark_shared(self, template_id: str, version: int) -> GraphTemplate:
        """Promote a previously persisted built-in seed to a shared template."""
        found = await self.get(template_id, version=version)
        if found is None:
            raise GraphTemplateNotFound(
                f"no GraphTemplate {template_id!r} version {version} is registered"
            )
        if found.shared:
            return found
        await self._conn.execute(
            """UPDATE graph_templates
                   SET payload = json_set(payload, '$.shared', json('true'))
               WHERE template_id = ? AND version = ?""",
            (template_id, version),
        )
        await self._conn.commit()
        promoted = await self.get(template_id, version=version)
        if promoted is None or not promoted.shared:
            raise GraphTemplateNotFound(
                f"no GraphTemplate {template_id!r} version {version} is registered"
            )
        return promoted

    async def set_lifecycle(
        self, template_id: str, version: int, lifecycle: TemplateLifecycle
    ) -> None:
        """The raw transition. `promote_audited` is the sanctioned path.

        `json_set` rather than a rewritten payload, for the reason the
        PostgreSQL twin records: the lifecycle is the only thing moving, and
        rewriting the whole document to change one key would let an in-flight
        model change ride along with a promotion.
        """
        found = await self.get(template_id, version=version)
        if found is not None and found.shared:
            raise GraphTemplateConflict(SHARED_TEMPLATE_READ_ONLY)
        cursor = await self._conn.execute(
            """UPDATE graph_templates
                   SET payload = json_set(payload, '$.lifecycle', ?)
               WHERE template_id = ? AND version = ?""",
            (lifecycle, template_id, version),
        )
        if cursor.rowcount == 0:
            await self._conn.rollback()
            raise GraphTemplateNotFound(
                f"no GraphTemplate {template_id!r} version {version} to promote"
            )
        await self._conn.commit()

    async def lifecycle_of(self, template_id: str, version: int) -> TemplateLifecycle:
        """Absent reads as `active`, matching the PostgreSQL twin.

        Rows written before ADR-082926-65bf carry no `lifecycle` key and are
        every one of them active reusable definitions.
        """
        cursor = await self._conn.execute(
            "SELECT json_extract(payload, '$.lifecycle') FROM graph_templates "
            "WHERE template_id = ? AND version = ?",
            (template_id, version),
        )
        row = await cursor.fetchone()
        if row is None:
            raise GraphTemplateNotFound(
                f"no GraphTemplate {template_id!r} version {version} is registered"
            )
        if row[0] == "candidate":
            return "candidate"
        if row[0] == "promoting":
            return "promoting"
        return "active"

    async def get(self, template_id: str, *, version: int | None = None) -> GraphTemplate | None:
        """Unversioned resolution returns the latest *active* version.

        `COALESCE(..., 'active') = 'active'`: `json_extract` yields NULL for a
                row written before the lifecycle existed, and every such row *is* an
                active definition, so a bare comparison would silently empty the
                registry. Coalescing first keeps them and excludes both `candidate`
                and the transitional `promoting` -- which an `IS NOT 'candidate'`
                test would have let through.
        """
        if version is not None:
            cursor = await self._conn.execute(
                "SELECT payload FROM graph_templates WHERE template_id = ? AND version = ?",
                (template_id, version),
            )
        else:
            cursor = await self._conn.execute(
                """SELECT payload FROM graph_templates
                   WHERE template_id = ?
                     AND COALESCE(json_extract(payload, '$.lifecycle'), 'active') = 'active'
                   ORDER BY version DESC
                   LIMIT 1""",
                (template_id,),
            )
        row = await cursor.fetchone()
        return GraphTemplate.model_validate_json(row[0]) if row is not None else None

    async def list_for_workspace(self, workspace_id: str) -> list[GraphTemplate]:
        cursor = await self._conn.execute(
            """SELECT payload FROM graph_templates
               WHERE workspace_id = ?
                  OR COALESCE(json_extract(payload, '$.shared'), 0) IN (1, 'true')
               ORDER BY name, template_id, version""",
            (workspace_id,),
        )
        return [GraphTemplate.model_validate_json(row[0]) for row in await cursor.fetchall()]

    async def versions(self, template_id: str) -> list[int]:
        cursor = await self._conn.execute(
            "SELECT version FROM graph_templates WHERE template_id = ? ORDER BY version",
            (template_id,),
        )
        return [int(row[0]) for row in await cursor.fetchall()]

    async def _family_shared(self, template_id: str) -> bool:
        cursor = await self._conn.execute(
            """SELECT 1 FROM graph_templates
               WHERE template_id = ?
                 AND COALESCE(json_extract(payload, '$.shared'), 0) IN (1, 'true')
               LIMIT 1""",
            (template_id,),
        )
        return await cursor.fetchone() is not None


class SqliteNodeTemplateStore:
    """Durable NodeTemplate registry for a SQLite deployment (#556).

    Present for the reason its GraphTemplate sibling is: every other store in
    this codebase comes in all three backends, and a registry that existed only
    in memory and in PostgreSQL would mean a homelab deployment silently lost
    its NodeTemplates on restart -- with every Node that cites one still
    recording provenance for a template nothing can resolve.
    """

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn

    async def ensure_schema(self) -> None:
        async with serialized_schema_upgrade(self._conn):
            await execute_schema_script(self._conn, _NODE_SCHEMA)

    async def put(self, template: NodeTemplate) -> NodeTemplate:
        """Register one version, idempotently for identical content.

        **One conditional upsert, not a read followed by a write.** The check
        and the insert must be one decision: `aiosqlite` serialises individual
        statements, not a read-then-write pair spanning an `await`, so two
        coroutines publishing different content under the same
        `(template_id, version)` could both observe no row and the second
        `INSERT OR REPLACE` would silently overwrite the first -- destroying
        the immutable historical version this store exists to keep, and doing
        it without raising (Codex, #563).

        `ON CONFLICT DO UPDATE ... WHERE` makes the conflict decision inside
        one statement, exactly as the PostgreSQL twin does. `changes()` is 0
        when the predicate rejected the row, and a row already present with a
        matching hash is re-affirmed rather than skipped, so 0 means one thing:
        a redefinition. The `SELECT` afterwards distinguishes "no row changed
        because the content differs" from "no row changed because nothing
        needed changing", which the row count alone cannot say.

        The GraphTemplate twin carries the same defect and the same claim in
        its docstring; it is fixed here too rather than left as the older of
        two implementations of one rule.
        """
        content = revalidated(template).model_dump_json()
        await self._conn.execute(
            """INSERT INTO node_templates
                   (template_id, version, workspace_id, name, node_type, content_hash, payload)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (template_id, version) DO UPDATE
                   SET workspace_id = excluded.workspace_id,
                       name         = excluded.name,
                       node_type    = excluded.node_type,
                       payload      = json_set(
                                          excluded.payload,
                                          '$.lifecycle',
                                          COALESCE(
                                              json_extract(node_templates.payload, '$.lifecycle'),
                                              'active'
                                          )
                                      )
                   WHERE node_templates.content_hash = excluded.content_hash""",
            (
                template.template_id,
                template.version,
                template.workspace_id,
                template.name,
                template.node_type,
                template.content_hash,
                content,
            ),
        )
        cursor = await self._conn.execute(
            "SELECT content_hash FROM node_templates WHERE template_id = ? AND version = ?",
            (template.template_id, template.version),
        )
        row = await cursor.fetchone()
        if row is None or row[0] != template.content_hash:
            await self._conn.rollback()
            raise NodeTemplateConflict(
                f"NodeTemplate {template.template_id!r} version {template.version} already "
                "exists with different content; register a new version instead"
            )
        await self._conn.commit()
        return template

    async def set_lifecycle(
        self, template_id: str, version: int, lifecycle: TemplateLifecycle
    ) -> None:
        """The raw transition. `promote_audited` is the sanctioned path."""
        cursor = await self._conn.execute(
            """UPDATE node_templates
                   SET payload = json_set(payload, '$.lifecycle', ?)
               WHERE template_id = ? AND version = ?""",
            (lifecycle, template_id, version),
        )
        if cursor.rowcount == 0:
            await self._conn.rollback()
            raise NodeTemplateNotFound(
                f"no NodeTemplate {template_id!r} version {version} to promote"
            )
        await self._conn.commit()

    async def lifecycle_of(self, template_id: str, version: int) -> TemplateLifecycle:
        """Absent reads as `active`, matching the PostgreSQL twin."""
        cursor = await self._conn.execute(
            "SELECT json_extract(payload, '$.lifecycle') FROM node_templates "
            "WHERE template_id = ? AND version = ?",
            (template_id, version),
        )
        row = await cursor.fetchone()
        if row is None:
            raise NodeTemplateNotFound(
                f"no NodeTemplate {template_id!r} version {version} is registered"
            )
        if row[0] == "candidate":
            return "candidate"
        if row[0] == "promoting":
            return "promoting"
        return "active"

    async def get(self, template_id: str, *, version: int | None = None) -> NodeTemplate | None:
        """Unversioned resolution returns the latest *active* version.

        Same rule and same NULL-tolerant predicate as its GraphTemplate sibling.
        """
        if version is not None:
            cursor = await self._conn.execute(
                "SELECT payload FROM node_templates WHERE template_id = ? AND version = ?",
                (template_id, version),
            )
        else:
            cursor = await self._conn.execute(
                """SELECT payload FROM node_templates
                   WHERE template_id = ?
                     AND COALESCE(json_extract(payload, '$.lifecycle'), 'active') = 'active'
                   ORDER BY version DESC
                   LIMIT 1""",
                (template_id,),
            )
        row = await cursor.fetchone()
        return NodeTemplate.model_validate_json(row[0]) if row is not None else None

    async def list_for_workspace(self, workspace_id: str) -> list[NodeTemplate]:
        cursor = await self._conn.execute(
            """SELECT payload FROM node_templates
               WHERE workspace_id = ?
               ORDER BY name, template_id, version""",
            (workspace_id,),
        )
        return [NodeTemplate.model_validate_json(row[0]) for row in await cursor.fetchall()]

    async def versions(self, template_id: str) -> list[int]:
        cursor = await self._conn.execute(
            "SELECT version FROM node_templates WHERE template_id = ? ORDER BY version",
            (template_id,),
        )
        return [int(row[0]) for row in await cursor.fetchall()]


__all__ = ["SqliteGraphTemplateStore", "SqliteNodeTemplateStore"]
