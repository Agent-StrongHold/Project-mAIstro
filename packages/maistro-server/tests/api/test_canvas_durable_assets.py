"""Default Canvas asset wiring is durable and scoped (#2311, #857)."""

from __future__ import annotations

import os

import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import create_async_engine

import maistro_server.main as main_module
from maistro_canvas.canvas.asset_store import InMemoryAssetStore
from maistro_canvas.layers import AssetDefinition, LayerKind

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
    finally:
        from sqlalchemy import text

        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM asset_definitions WHERE asset_id = :asset_id"),
                {"asset_id": "durable-farmhouse"},
            )
        await engine.dispose()


def test_asset_routes_without_a_database_do_not_serve_process_memory() -> None:
    app = FastAPI()
    assert main_module._wire_canvas_ability(app, None) is False
    assert getattr(app.state, "canvas_asset_store", None) is None
    assert getattr(app.state, "canvas_asset_tool", None) is None
