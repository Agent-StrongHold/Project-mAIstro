"""DurableAssetStore commits each call on the shared engine (#2311)."""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from maistro_canvas.canvas.asset_store import DurableAssetStore
from maistro_canvas.layers import AssetDefinition, LayerKind

pytestmark = pytest.mark.contract("behavioral")


def _pg_url() -> str:
    dsn = os.getenv("MAISTRO_TEST_PG_DSN", "").strip()
    if dsn.startswith("postgresql://"):
        return "postgresql+asyncpg://" + dsn.removeprefix("postgresql://")
    return dsn


def test_unknown_store_method_is_absent() -> None:
    store = DurableAssetStore(object())
    with pytest.raises(AttributeError):
        _ = store.delete_definition


@pytest.mark.asyncio
async def test_a_committed_definition_is_visible_to_a_new_store() -> None:
    url = _pg_url()
    if not url:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            raise RuntimeError("MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty")
        pytest.skip("MAISTRO_TEST_PG_DSN is unset")
    engine = create_async_engine(url)
    asset_id = f"durable-{uuid.uuid4().hex[:12]}"
    try:
        first = DurableAssetStore(engine)
        await first.register_definition(
            AssetDefinition(
                asset_id=asset_id,
                kind=LayerKind.STRUCTURE,
                base_prompt="a barn",
            ),
            org_id="org-durable",
        )
        second = DurableAssetStore(engine)
        loaded = await second.get_definition(asset_id, org_id="org-durable")
        assert loaded is not None
        assert loaded.base_prompt == "a barn"
        assert await second.get_definition(asset_id, org_id="org-other") is None
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM asset_definitions WHERE asset_id = :asset_id"),
                {"asset_id": asset_id},
            )
        await engine.dispose()
