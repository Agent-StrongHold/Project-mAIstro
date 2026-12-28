"""Durable PostgreSQL export history (#94)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from canvas_testing.canvas_schema import CANVAS_SCHEMA_DDL
from PIL import Image

from maistro.container import create_container
from maistro.graph.hooks import GraphHooks
from maistro.testing.postgres import postgres_dsn
from maistro.types import AgentConfig
from maistro_canvas.canvas.export_hook import (
    CANVAS_EXPORT_HOOK,
    CanvasExportHook,
    CanvasExportRuntime,
)
from maistro_canvas.canvas.pg_export_store import PgExportStore, _version
from maistro_canvas.canvas.publishing import ExportVersion, ExportVersionExistsError
from maistro_canvas.canvas.store import PgCanvasStore

_MIGRATION = Path(__file__).resolve().parents[3] / "alembic" / "versions" / "081_canvas_exports.py"


def _migration_ddl() -> list[str]:
    spec = importlib.util.spec_from_file_location("canvas_exports_migration", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    statements: list[str] = []

    class _Op:
        execute = staticmethod(statements.append)

    module.op = _Op()  # type: ignore[attr-defined]
    module.upgrade()
    return statements


def _sample(**kwargs: Any) -> ExportVersion:
    content = b"\x89PNG\x00\xff"
    values: dict[str, Any] = {
        "export_id": uuid.uuid4().hex,
        "canvas_id": "c1",
        "org_id": "alice",
        "format": "png",
        "media_type": "image/png",
        "byte_size": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "state_digest": "s",
        "composite_digest": "d",
        "width": 2,
        "height": 3,
        "run_id": "r",
        "node_run_id": "n",
        "attempt_id": "a",
        "invocation_id": uuid.uuid4().hex,
        "binding_id": "b",
        "published": True,
        "content": content,
        "workspace_id": "w",
        "project_id": "p",
        "options": {"quality": 80, "scale": 2.0},
    }
    values.update(kwargs)
    return ExportVersion(**values)


def test_row_decoding_accepts_text_and_mapping() -> None:
    import json

    version = _sample()
    body = version.to_dict()
    assert _version((json.dumps(body), version.content)) == version
    assert _version((body, memoryview(version.content))) == version


@pytest.fixture
async def engine() -> AsyncIterator[Any]:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            raise RuntimeError("MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty")
        pytest.skip("MAISTRO_TEST_PG_DSN is unset")
    schema = f"canvas_exports_{uuid.uuid4().hex[:12]}"
    created = create_async_engine(
        "postgresql+asyncpg://" + dsn.split("://", 1)[1],
        connect_args={"server_settings": {"search_path": f"{schema},public"}},
    )
    async with created.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        for statement in [*CANVAS_SCHEMA_DDL.split(";"), *_migration_ddl()]:
            if statement.strip():
                await conn.execute(text(statement))
        await conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS canvas_blobs (id TEXT PRIMARY KEY, data BYTEA NOT "
                "NULL, format TEXT NOT NULL DEFAULT '', metadata JSONB NOT NULL DEFAULT '{}', "
                "created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
            )
        )
    yield created
    async with created.begin() as conn:
        await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    await created.dispose()


async def test_export_history_survives_a_new_store(engine: Any) -> None:
    writer = PgExportStore(engine)
    version = _sample()
    await writer.save(version)
    reader = PgExportStore(engine)
    assert await reader.get("c1", version.export_id, org_id="alice") == version
    assert await reader.get("c1", version.export_id, org_id="bob") is None
    listed = await reader.list_for_canvas("c1", org_id="alice")
    assert listed == [replace(version, content=b"")]
    assert listed[0].content == b""
    assert await reader.get("c1", version.export_id, org_id="alice") == version
    assert await reader.list_for_canvas("c1", org_id="bob") == []
    assert await reader.find_by_invocation(version.invocation_id) == version
    assert await reader.find_by_invocation("none") is None
    with pytest.raises(ExportVersionExistsError):
        await writer.save(replace(version, published=False))
    ref = await writer.put_content(b"abc")
    assert await writer.put_content(b"abc") == ref
    assert await reader.get_content(ref) == b"abc"
    assert await reader.get_content("missing") is None


async def test_export_hook_over_postgres_stores(engine: Any, tmp_path: Path) -> None:
    container = await create_container(
        AgentConfig(router_api_key="k", database_url=f"sqlite:///{tmp_path / 'spine.db'}")
    )
    try:
        canvases = PgCanvasStore(engine)
        canvas = await canvases.create_canvas(name="P", width=16, height=8, org_id="dev")
        buffer = io.BytesIO()
        Image.new("RGBA", (4, 4), (0, 128, 0, 255)).save(buffer, format="PNG")
        blob = await canvases.store_blob(
            buffer.getvalue(), format="image/png", metadata={"workspace_id": "default"}
        )
        layer = await canvases.add_layer(
            canvas.id, org_id="dev", name="l", layer_type="background", image_path=blob
        )
        assert layer.image_path == blob
        runtime = CanvasExportRuntime(
            canvas_store=canvases,
            export_store=PgExportStore(engine),
            effects=container.capability_effects,
        )
        container.hook_services.provide(CANVAS_EXPORT_HOOK, runtime)
        hook = CanvasExportHook(await GraphHooks.from_container(container), runtime)
        outcome = await hook.run_export(
            {"canvas_id": canvas.id, "format": "jpg"},
            workspace_id="default",
            actor_principal_id="dev",
        )
        store = PgExportStore(engine)
        history = await store.list_for_canvas(canvas.id, org_id="dev")
        assert [item.export_id for item in history] == [outcome.version.export_id]
        assert history[0].content == b""
        downloaded = await store.get(canvas.id, outcome.version.export_id, org_id="dev")
        assert downloaded == outcome.version
        assert downloaded is not None
        assert Image.open(io.BytesIO(downloaded.content)).format == "JPEG"
    finally:
        await container.aclose()
