"""Coverage for maistro.persistence.sqlite_prompts.SqlitePromptManager against a real
in-memory sqlite3 DB (via aiosqlite)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import aiosqlite
import pytest

from maistro.persistence.sqlite_prompts import SqlitePromptManager


@pytest.fixture
async def mgr() -> AsyncIterator[SqlitePromptManager]:
    conn = await aiosqlite.connect(":memory:")
    m = SqlitePromptManager(conn)
    await m.ensure_schema()
    yield m
    await conn.close()


@pytest.mark.asyncio
async def test_get_with_config_missing_prompt_returns_empty(mgr: SqlitePromptManager) -> None:
    content, config = await mgr.get_with_config("missing")
    assert content == ""
    assert config == {}


@pytest.mark.asyncio
async def test_upsert_first_version_no_label_promotes_to_latest_and_production(
    mgr: SqlitePromptManager,
) -> None:
    await mgr.upsert("greeting", "hello world", config={"x": 1})
    content, config = await mgr.get_with_config("greeting", label="production")
    assert content == "hello world"
    assert config == {"x": 1}
    latest_content, _ = await mgr.get_with_config("greeting", label="latest")
    assert latest_content == "hello world"


@pytest.mark.asyncio
async def test_upsert_with_explicit_label(mgr: SqlitePromptManager) -> None:
    await mgr.upsert("greeting", "v1")
    await mgr.upsert("greeting", "v2-staging", label="staging")
    content, _ = await mgr.get_with_config("greeting", label="staging")
    assert content == "v2-staging"
    # production label was set by the first (v1) upsert and is untouched by v2.
    prod_content, _ = await mgr.get_with_config("greeting", label="production")
    assert prod_content == "v1"


@pytest.mark.asyncio
async def test_upsert_explicit_label_clears_previous_holder_of_that_label(
    mgr: SqlitePromptManager,
) -> None:
    await mgr.upsert("greeting", "v1", label="staging")
    await mgr.upsert("greeting", "v2", label="staging")
    content, _ = await mgr.get_with_config("greeting", label="staging")
    assert content == "v2"


@pytest.mark.asyncio
async def test_get_falls_back_to_latest_version_when_label_not_found(
    mgr: SqlitePromptManager,
) -> None:
    await mgr.upsert("greeting", "v1")
    await mgr.upsert("greeting", "v2", label="staging")
    # "production" label still points at v1; request a label that's never been set.
    content = await mgr.get("greeting", label="nonexistent")
    assert content == "v2"


@pytest.mark.asyncio
async def test_get_returns_only_content_not_config(mgr: SqlitePromptManager) -> None:
    await mgr.upsert("greeting", "hello", config={"temp": 0.7})
    content = await mgr.get("greeting", label="production")
    assert content == "hello"


@pytest.mark.asyncio
async def test_upsert_first_version_with_production_label_skips_double_insert(
    mgr: SqlitePromptManager,
) -> None:
    await mgr.upsert("greeting", "hello", label="production")
    content, _ = await mgr.get_with_config("greeting", label="production")
    assert content == "hello"


@pytest.mark.asyncio
async def test_upsert_default_config_is_empty_dict(mgr: SqlitePromptManager) -> None:
    await mgr.upsert("greeting", "text")
    _, config = await mgr.get_with_config("greeting", label="production")
    assert config == {}


@pytest.mark.asyncio
async def test_version_increments_across_upserts(mgr: SqlitePromptManager) -> None:
    await mgr.upsert("greeting", "v1")
    await mgr.upsert("greeting", "v2")
    await mgr.upsert("greeting", "v3")
    content = await mgr.get_with_config("greeting", label="latest")
    assert content[0] == "v3"


@pytest.mark.asyncio
async def test_sqlite_prompts_mutation_contracts(
    mgr: SqlitePromptManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    # L72, L80, L106: keyword-only separators (*,)
    with pytest.raises(TypeError):
        await mgr.get("p", "production")  # type: ignore[misc]
    with pytest.raises(TypeError):
        await mgr.get_with_config("p", "production")  # type: ignore[misc]
    with pytest.raises(TypeError):
        await mgr.upsert("p", "c", {"k": 1})  # type: ignore[misc]

    # L112 (effective_label = label or _DEFAULT_LABEL) & L119 (moving loop updates both latest and explicit label)
    await mgr.upsert("lbl", "v1", config={"a": 1})
    await mgr.upsert("lbl", "v2", config={"a": 1}, label="staging")
    await mgr.upsert("lbl", "v3", config={"a": 1}, label="canary")
    # staging stays pinned to v2 (not fallback to highest v3!), proving prompt_labels rows exist for staging/latest/canary
    assert await mgr.get("lbl", label="staging") == "v2"
    assert await mgr.get("lbl", label="canary") == "v3"
    assert await mgr.get("lbl", label="latest") == "v3"
    assert await mgr.get("lbl", label="production") == "v1"
    cur_lbl = await mgr._conn.execute(
        "SELECT label, version FROM prompt_labels WHERE name = 'lbl' ORDER BY label"
    )
    assert await cur_lbl.fetchall() == [
        ("canary", 3),
        ("latest", 3),
        ("production", 1),
        ("staging", 2),
    ]

    # L148..153: exact version numbering (1, 2, 3), exact-retry idempotency, content/config comparison
    await mgr.upsert("ver", "zzz", config={"k": 1})
    cur = await mgr._conn.execute("SELECT version FROM prompts WHERE name = 'ver' ORDER BY version")
    assert [r[0] for r in await cur.fetchall()] == [1]

    # Exact retry with non-interned content + identical config must NOT create a new version (kills Eq_Is/Lt/Gt/etc)
    await mgr.upsert("ver", "".join(["z", "zz"]), config={"k": 1})
    cur = await mgr._conn.execute("SELECT version FROM prompts WHERE name = 'ver' ORDER BY version")
    assert [r[0] for r in await cur.fetchall()] == [1]

    # Different config on same content MUST create version 2 (kills Eq_IsNot, Eq_NotEq)
    await mgr.upsert("ver", "zzz", config={"k": 2})
    cur = await mgr._conn.execute("SELECT version FROM prompts WHERE name = 'ver' ORDER BY version")
    assert [r[0] for r in await cur.fetchall()] == [1, 2]

    # Content "aaa" < "zzz" MUST create version 3 (kills Eq_Gt, Eq_GtE, +2, <<1)
    await mgr.upsert("ver", "aaa", config={"k": 2})
    cur = await mgr._conn.execute("SELECT version FROM prompts WHERE name = 'ver' ORDER BY version")
    assert [r[0] for r in await cur.fetchall()] == [1, 2, 3]

    # Exact retry at version 3 returns 3 (kills head[1], head[-1], head[2], head[0], head[3])
    await mgr.upsert("ver", "".join(["a", "aa"]), config={"k": 2})
    cur = await mgr._conn.execute("SELECT version FROM prompts WHERE name = 'ver' ORDER BY version")
    assert [r[0] for r in await cur.fetchall()] == [1, 2, 3]
    assert await mgr.get_with_config("ver", label="latest") == ("aaa", {"k": 2})

    # L133: BaseException inside transaction triggers rollback so subsequent upsert succeeds
    orig_version_for = mgr._version_for

    async def boom_base(*_args: object, **_kwargs: object) -> int:
        raise KeyboardInterrupt("cancel mid-tx")

    monkeypatch.setattr(mgr, "_version_for", boom_base)
    with pytest.raises(KeyboardInterrupt):
        await mgr.upsert("ver", "never-committed")
    assert mgr._conn.in_transaction is False
    monkeypatch.setattr(mgr, "_version_for", orig_version_for)
    await mgr.upsert("ver", "after-rollback")
    assert await mgr.get("ver", label="latest") == "after-rollback"
