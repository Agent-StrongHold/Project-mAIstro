"""PostgreSQL persistence for Canvas export history (#94).

The schema is created by Alembic revision 081.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from maistro_canvas.canvas.publishing import ExportVersion, ExportVersionExistsError


def _record(row: Any) -> dict[str, Any]:
    record = row[0]
    body = json.loads(record) if isinstance(record, str) else dict(record)
    body["created_at"] = datetime.fromisoformat(body["created_at"])
    return body


def _version(row: Any) -> ExportVersion:
    return ExportVersion(**_record(row), content=bytes(row[1]))


def _metadata(row: Any) -> ExportVersion:
    """History rows omit artifact bytes. Downloads load those through ``get``."""
    return ExportVersion(**_record(row), content=b"")


class PgExportStore:
    """Append-only ``ExportStore`` over PostgreSQL."""

    def __init__(self, engine: Any) -> None:
        self._engine = engine

    async def put_content(self, data: bytes) -> str:
        ref = hashlib.sha256(data).hexdigest()
        async with AsyncSession(self._engine) as session:
            await session.execute(
                text(
                    "INSERT INTO canvas_export_contents (sha256, data) VALUES (:ref, :data) "
                    "ON CONFLICT (sha256) DO NOTHING"
                ),
                {"ref": ref, "data": data},
            )
            await session.commit()
        return ref

    async def get_content(self, ref: str) -> bytes | None:
        async with AsyncSession(self._engine) as session:
            found = (
                await session.execute(
                    text("SELECT data FROM canvas_export_contents WHERE sha256 = :ref"),
                    {"ref": ref},
                )
            ).scalar_one_or_none()
        return None if found is None else bytes(found)

    async def save(self, version: ExportVersion) -> ExportVersion:
        ref = await self.put_content(version.content)
        async with AsyncSession(self._engine) as session:
            inserted = (
                await session.execute(
                    text(
                        "INSERT INTO canvas_exports (export_id, canvas_id, org_id, "
                        "invocation_id, content_ref, record, created_at) VALUES (:id, :canvas, "
                        ":org, :invocation, :ref, CAST(:record AS jsonb), :created) "
                        "ON CONFLICT DO NOTHING RETURNING export_id"
                    ),
                    {
                        "id": version.export_id,
                        "canvas": version.canvas_id,
                        "org": version.org_id,
                        "invocation": version.invocation_id,
                        "ref": ref,
                        "record": json.dumps(version.to_dict()),
                        "created": version.created_at,
                    },
                )
            ).scalar_one_or_none()
            await session.commit()
        if inserted is None:
            raise ExportVersionExistsError(
                f"export version {version.export_id!r} already exists; "
                "export versions are append-only"
            )
        return version

    async def get(self, canvas_id: str, export_id: str, *, org_id: str) -> ExportVersion | None:
        async with AsyncSession(self._engine) as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT e.record, c.data FROM canvas_exports e "
                        "JOIN canvas_export_contents c ON c.sha256 = e.content_ref "
                        "WHERE e.export_id = :id AND e.canvas_id = :canvas AND e.org_id = :org"
                    ),
                    {"id": export_id, "canvas": canvas_id, "org": org_id},
                )
            ).all()
        found = [_version(row) for row in rows]
        return found[0] if found else None

    async def list_for_canvas(self, canvas_id: str, *, org_id: str) -> list[ExportVersion]:
        async with AsyncSession(self._engine) as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT e.record FROM canvas_exports e "
                        "WHERE e.canvas_id = :canvas AND e.org_id = :org "
                        "ORDER BY e.created_at, e.export_id"
                    ),
                    {"canvas": canvas_id, "org": org_id},
                )
            ).all()
        return [_metadata(row) for row in rows]

    async def find_by_invocation(self, invocation_id: str) -> ExportVersion | None:
        async with AsyncSession(self._engine) as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT e.record, c.data FROM canvas_exports e "
                        "JOIN canvas_export_contents c ON c.sha256 = e.content_ref "
                        "WHERE e.invocation_id = :invocation"
                    ),
                    {"invocation": invocation_id},
                )
            ).all()
        found = [_version(row) for row in rows]
        return found[0] if found else None


__all__ = ["PgExportStore"]
