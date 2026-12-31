"""Default Canvas asset wiring is durable and scoped (#2311, #857)."""

from __future__ import annotations

import os

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import create_async_engine

import maistro_server.main as main_module
from maistro.config.settings import Settings, get_settings
from maistro.workspaces.store import InMemoryWorkspaceStore
from maistro_canvas.canvas.asset_store import InMemoryAssetStore
from maistro_canvas.layers import AssetDefinition, LayerKind
from maistro_server.api.canvas import router as canvas_router
from maistro_server.api.workspace_access import configure_workspace_store

pytestmark = pytest.mark.contract("behavioral")


def _pg_url() -> str:
    dsn = os.getenv("MAISTRO_TEST_PG_DSN", "").strip()
    if dsn.startswith("postgresql://"):
        return "postgresql+asyncpg://" + dsn.removeprefix("postgresql://")
    return dsn


def test_default_asset_wiring_does_not_mount_an_in_memory_store() -> None:
    app = FastAPI()
    wired = main_module._wire_canvas_assetinstance(app)
    store = getattr(app.state, "canvas_asset_store", None)
    assert not isinstance(store, InMemoryAssetStore)
    if wired:
        assert store is not None
        assert type(store).__name__ != "InMemoryAssetStore"


@pytest.mark.asyncio
async def test_a_registered_asset_survives_a_new_store_on_the_same_database() -> None:
    url = _pg_url()
    if not url:
        pytest.skip("set MAISTRO_TEST_PG_DSN for durable Canvas assets")
    engine = create_async_engine(url)
    app = FastAPI()
    try:
        assert main_module._wire_canvas_ability(app, engine) is True
        store = app.state.canvas_asset_store
        assert not isinstance(store, InMemoryAssetStore)
        definition = AssetDefinition(
            asset_id="durable-farmhouse",
            kind=LayerKind.STRUCTURE,
            base_prompt="a farmhouse",
        )
        await store.register_definition(definition, org_id="org-durable")
        fresh = FastAPI()
        assert main_module._wire_canvas_ability(fresh, engine) is True
        loaded = await fresh.state.canvas_asset_store.get_definition(
            "durable-farmhouse", org_id="org-durable"
        )
        assert loaded is not None
        assert loaded.base_prompt == "a farmhouse"
        foreign = await fresh.state.canvas_asset_store.get_definition(
            "durable-farmhouse", org_id="org-other"
        )
        assert foreign is None
        from maistro_canvas.canvas.generation_hook import record_generated_image

        sheet = await record_generated_image(
            store,
            run_id="run-durable",
            workspace_id="org-durable",
            project_id="project-durable",
            prompt="a fox",
            blob_refs=["blob-durable"],
            invocation_id="inv-durable",
        )
        assert sheet.revision == 1
        replay = await record_generated_image(
            fresh.state.canvas_asset_store,
            run_id="run-durable",
            workspace_id="org-durable",
            project_id="project-durable",
            prompt="a fox",
            blob_refs=["blob-durable"],
            invocation_id="inv-durable",
        )
        assert replay.revision == 1
        assert replay.generation_params["run_id"] == "run-durable"
        foreign_sheet = await fresh.state.canvas_asset_store.get_sheet(
            "canvas-image:run-durable", org_id="org-other"
        )
        assert foreign_sheet is None
    finally:
        from sqlalchemy import text

        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM asset_definitions WHERE asset_id = :asset_id"),
                {"asset_id": "durable-farmhouse"},
            )
            await conn.execute(
                text("DELETE FROM asset_definitions WHERE asset_id = :asset_id"),
                {"asset_id": "canvas-image:run-durable"},
            )
        await engine.dispose()


@pytest.mark.asyncio
async def test_an_authorized_caller_retrieves_a_generated_asset_after_restart() -> None:
    url = _pg_url()
    if not url:
        pytest.skip("set MAISTRO_TEST_PG_DSN for durable Canvas assets")
    engine = create_async_engine(url)
    workspace_id = "restart-canvas-ws"
    workspaces = InMemoryWorkspaceStore()
    await workspaces.create(creator_user_id="dev", name="restart canvas", workspace_id=workspace_id)
    configure_workspace_store(workspaces)
    png = b"\x89PNG\r\n\x1a\nrestart-bytes"
    blob_id = ""
    try:
        first = FastAPI()
        assert main_module._wire_canvas_ability(first, engine) is True
        blob_id = await first.state.canvas_store.store_blob(
            png,
            format="image/png",
            metadata={"workspace_id": workspace_id, "project_id": "proj-restart"},
        )
        from maistro_canvas.canvas.generation_hook import record_generated_image

        await record_generated_image(
            first.state.canvas_asset_store,
            run_id="run-restart",
            workspace_id=workspace_id,
            project_id="proj-restart",
            prompt="a fox",
            blob_refs=[blob_id],
            invocation_id="inv-restart",
        )

        restarted = FastAPI()
        restarted.include_router(canvas_router)
        restarted.dependency_overrides[get_settings] = lambda: Settings(api_keys=[])
        assert main_module._wire_canvas_ability(restarted, engine) is True
        async with AsyncClient(
            transport=ASGITransport(app=restarted), base_url="http://testserver"
        ) as client:
            asset = await client.get(
                "/v2/canvas/generated-assets/canvas-image:run-restart",
                params={"workspace_id": workspace_id},
            )
            assert asset.status_code == 200, asset.text
            body = asset.json()
            assert body["run_id"] == "run-restart"
            assert body["revision"] == 1
            image = await client.get(body["image_url"])
            assert image.status_code == 200, image.text
            assert image.content == png
            foreign = await client.get(
                "/v2/canvas/generated-assets/canvas-image:run-restart",
                params={"workspace_id": "missing-workspace"},
            )
            assert foreign.status_code == 404
            guessed = await client.get(
                "/v2/canvas/generated-assets/canvas-image:missing-run",
                params={"workspace_id": workspace_id},
            )
            assert guessed.status_code == 404
    finally:
        from sqlalchemy import text

        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM asset_definitions WHERE asset_id = :asset_id"),
                {"asset_id": "canvas-image:run-restart"},
            )
            if blob_id:
                await conn.execute(
                    text("DELETE FROM canvas_blobs WHERE id = :blob_id"),
                    {"blob_id": blob_id},
                )
        configure_workspace_store(None)
        await engine.dispose()


def test_asset_routes_without_a_database_do_not_serve_process_memory() -> None:
    app = FastAPI()
    assert main_module._wire_canvas_ability(app, None) is False
    assert getattr(app.state, "canvas_asset_store", None) is None
    assert getattr(app.state, "canvas_asset_tool", None) is None
