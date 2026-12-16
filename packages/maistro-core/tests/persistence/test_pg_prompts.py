"""The pure helpers in `maistro.persistence.pg_prompts`.

The store's own behaviour is in `test_prompt_store_conformance.py`, against a
real server. What used to be here drove `PgPromptManager` through a fake
connection and asserted the sequence of SQL strings it emitted. Those tests
passed while two unconditional failures sat in the code they covered -- a fake
enforces no keys, so neither the unusable `ON CONFLICT` arbiter nor the
primary-key collision behind it could be observed (#328).

Asserting an emitted SQL string is asserting that the code is what it is.
`_parse_config` and `_lock_key` are genuinely pure and stay here; everything
else moved to where a database can disagree with it.
"""

from __future__ import annotations

import contextlib
import hashlib
from collections.abc import AsyncIterator
from typing import Any

import pytest

import maistro.persistence.pg_prompts as pg_prompts_mod
from maistro.persistence.pg_prompts import (
    _LOCK_NAMESPACE,
    PgPromptManager,
    _lock_key,
    _parse_config,
)


class TestParseConfig:
    def test_none_is_an_empty_dict(self) -> None:
        assert _parse_config(None) == {}

    def test_a_json_string_is_parsed(self) -> None:
        assert _parse_config('{"temperature": 0.7}') == {"temperature": 0.7}

    def test_a_dict_is_copied_rather_than_aliased(self) -> None:
        original = {"temperature": 0.7}

        parsed = _parse_config(original)
        parsed["temperature"] = 0.1

        assert original == {"temperature": 0.7}

    def test_anything_else_is_an_empty_dict(self) -> None:
        assert _parse_config(42) == {}


class TestLockKey:
    def test_the_key_fits_the_signed_32_bit_argument_postgres_takes(self) -> None:
        """`pg_advisory_xact_lock(int, int)` takes `integer`, not `bigint`. A
        key outside that range is a runtime error on the lock statement -- the
        one statement in `upsert` whose failure would otherwise look like a
        deadlock."""
        for name in ("", "a", "agent.alpha", "x" * 4096, "ünïcodé.name"):
            assert -(2**31) <= _lock_key(name) < 2**31, name

    def test_one_name_always_gets_one_key(self) -> None:
        """Hashed in Python rather than by `hashtext()` because that function's
        output is not stable across PostgreSQL majors, and this repository runs
        17 and 18 against the same rows."""
        assert _lock_key("agent.alpha") == _lock_key("agent.alpha")

    def test_different_names_get_different_keys(self) -> None:
        keys = {_lock_key(f"agent.{i}") for i in range(1000)}

        assert len(keys) > 990, "collisions would serialize unrelated prompts"

    def test_lock_key_exact_4byte_blake2b_and_namespace_constant(self) -> None:
        expected = int.from_bytes(
            hashlib.blake2b(b"agent.alpha", digest_size=4).digest(), "big", signed=True
        )
        assert _lock_key("agent.alpha") == expected
        assert _LOCK_NAMESPACE == 0x70726D74


class _FakeConn:
    """In-memory stateful simulation of the prompts & prompt_labels schema."""

    def __init__(self) -> None:
        self.prompts: dict[tuple[str, int], tuple[str, str]] = {}
        self.labels: dict[tuple[str, str], int] = {}
        self.locks: list[tuple[int, int]] = []

    @contextlib.asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        yield

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        if "JOIN prompts" in sql:
            name, label = str(args[0]), str(args[1])
            ver = self.labels.get((name, label))
            if ver is None or (name, ver) not in self.prompts:
                return None
            content, cfg = self.prompts[(name, ver)]
            return {"content": content, "config": cfg}
        if "FROM prompts" in sql:
            name = str(args[0])
            vers = [v for (n, v) in self.prompts if n == name]
            if not vers:
                return None
            top = max(vers)
            content, cfg = self.prompts[(name, top)]
            return {"version": top, "content": content, "config": cfg}
        return None

    async def execute(self, sql: str, *args: Any) -> None:
        if "pg_advisory_xact_lock" in sql:
            self.locks.append((int(args[0]), int(args[1])))
            return
        if "INSERT INTO prompts" in sql:
            name, ver, content, cfg = str(args[0]), int(args[1]), str(args[2]), str(args[3])
            self.prompts[(name, ver)] = (content, cfg)
            return
        if "INSERT INTO prompt_labels" in sql:
            name, label, ver = str(args[0]), str(args[1]), int(args[2])
            if "DO NOTHING" in sql:
                self.labels.setdefault((name, label), ver)
            else:
                self.labels[(name, label)] = ver


class _FakePool:
    def __init__(self) -> None:
        self.conn = _FakeConn()

    @contextlib.asynccontextmanager
    async def acquire(self) -> AsyncIterator[_FakeConn]:
        yield self.conn


async def test_pg_prompt_manager_behavioral_contracts() -> None:
    pool = _FakePool()
    mgr = PgPromptManager(pool)  # type: ignore[arg-type]

    # Keyword-only signatures (L53, L61, L93 Mul_Div)
    with pytest.raises(TypeError):
        await mgr.get("p", "production")  # type: ignore[misc]
    with pytest.raises(TypeError):
        await mgr.get_with_config("p", "production")  # type: ignore[misc]
    with pytest.raises(TypeError):
        await mgr.upsert("p", "c", {"a": 1})  # type: ignore[misc]

    # Empty store returns ("", {})
    assert await mgr.get_with_config("missing") == ("", {})
    assert await mgr.get("missing") == ""

    # First upsert: version == 1, default config {}, default label "latest", production claimed
    await mgr.upsert("p1", "mid_body")
    assert pool.conn.locks[-1] == (_LOCK_NAMESPACE, _lock_key("p1"))
    assert pool.conn.prompts[("p1", 1)] == ("mid_body", "{}")
    assert pool.conn.labels[("p1", "latest")] == 1
    assert pool.conn.labels[("p1", "production")] == 1
    assert await mgr.get("p1", label="production") == "mid_body"
    # Unlabelled fallback returns highest version when label does not exist
    assert await mgr.get_with_config("p1", label="staging") == ("mid_body", {})

    # Idempotent retry with non-interned equal content & equal config does NOT bump version
    await mgr.upsert("p1", "".join(["mid_", "body"]), config={})
    assert max(v for (n, v) in pool.conn.prompts if n == "p1") == 1

    # Config change bumps to version 2 and moves BOTH "latest" and custom label "canary"
    await mgr.upsert("p1", "mid_body", config={"temp": 0.5}, label="canary")
    assert pool.conn.prompts[("p1", 2)] == ("mid_body", '{"temp": 0.5}')
    assert pool.conn.labels[("p1", "latest")] == 2
    assert pool.conn.labels[("p1", "canary")] == 2
    assert pool.conn.labels[("p1", "production")] == 1
    assert await mgr.get_with_config("p1", label="canary") == ("mid_body", {"temp": 0.5})

    # Idempotent retry with non-empty config keeps version == 2
    await mgr.upsert("p1", "".join(["mid_", "body"]), config={"temp": 0.5}, label="canary")
    assert max(v for (n, v) in pool.conn.prompts if n == "p1") == 2

    # Content < head ("aaa_body" < "mid_body") bumps version 2 -> 3 (kills all Add_* ops & +0/+2 & Eq_Lt/Eq_LtE)
    await mgr.upsert("p1", "aaa_body", config={"temp": 0.5})
    assert max(v for (n, v) in pool.conn.prompts if n == "p1") == 3
    # Content > head ("zzz_body" > "aaa_body") bumps version 3 -> 4 (kills Eq_Gt/Eq_GtE)
    await mgr.upsert("p1", "zzz_body", config={"temp": 0.5})
    assert max(v for (n, v) in pool.conn.prompts if n == "p1") == 4
    # Config different (same content) bumps version 4 -> 5 (kills config Eq_NotEq/IsNot/and->or)
    await mgr.upsert("p1", "zzz_body", config={"temp": 0.9})
    assert max(v for (n, v) in pool.conn.prompts if n == "p1") == 5
    # Dict comparison with same content and different config keys (kills dict Eq_Lt/Gt/LtE/GtE)
    await mgr.upsert("p1", "zzz_body", config={"other": 1})
    assert max(v for (n, v) in pool.conn.prompts if n == "p1") == 6


class TestPgPromptManagerTTLCache:
    """Bounded short-TTL in-process prompt cache behavior and invalidation."""

    async def test_cache_hit_avoids_second_db_query_and_copies_config(self) -> None:
        pool = _FakePool()
        fetch_count = 0
        orig_fetchrow = pool.conn.fetchrow

        async def _counting_fetchrow(sql: str, *args: Any) -> dict[str, Any] | None:
            nonlocal fetch_count
            fetch_count += 1
            return await orig_fetchrow(sql, *args)

        pool.conn.fetchrow = _counting_fetchrow  # type: ignore[method-assign]
        mgr = PgPromptManager(pool, cache_ttl_seconds=30.0)  # type: ignore[arg-type]
        await mgr.upsert("soul.a", "v1", config={"temp": 0.2})
        fetch_count = 0

        text1, cfg1 = await mgr.get_with_config("soul.a", label="production")
        assert text1 == "v1"
        assert cfg1 == {"temp": 0.2}
        assert fetch_count == 1

        # Mutating caller's config dict must not poison the cached entry.
        cfg1["temp"] = 999.0

        text2, cfg2 = await mgr.get_with_config("soul.a", label="production")
        assert text2 == "v1"
        assert cfg2 == {"temp": 0.2}
        assert fetch_count == 1

    async def test_upsert_and_explicit_invalidate_evict_cache_entries(self) -> None:
        pool = _FakePool()
        fetch_count = 0
        orig_fetchrow = pool.conn.fetchrow

        async def _counting_fetchrow(sql: str, *args: Any) -> dict[str, Any] | None:
            nonlocal fetch_count
            fetch_count += 1
            return await orig_fetchrow(sql, *args)

        pool.conn.fetchrow = _counting_fetchrow  # type: ignore[method-assign]
        mgr = PgPromptManager(pool, cache_ttl_seconds=60.0)  # type: ignore[arg-type]
        await mgr.upsert("soul.a", "a-v1")
        await mgr.upsert("soul.b", "b-v1")
        fetch_count = 0

        assert await mgr.get("soul.a", label="latest") == "a-v1"
        assert await mgr.get("soul.b", label="latest") == "b-v1"
        assert fetch_count == 2

        # Upserting soul.a invalidates soul.a only, leaving soul.b cached.
        await mgr.upsert("soul.a", "a-v2", label="latest")
        fetch_count = 0
        assert await mgr.get("soul.a", label="latest") == "a-v2"
        assert fetch_count == 1
        assert await mgr.get("soul.b", label="latest") == "b-v1"
        assert fetch_count == 1

        # Explicit targeted invalidate(name)
        mgr.invalidate("soul.b")
        assert await mgr.get("soul.b", label="latest") == "b-v1"
        assert fetch_count == 2

        # Explicit full invalidate()
        mgr.invalidate()
        assert await mgr.get("soul.a", label="latest") == "a-v2"
        assert await mgr.get("soul.b", label="latest") == "b-v1"
        assert fetch_count == 4

    async def test_ttl_expiration_refreshes_from_db(self, monkeypatch: pytest.MonkeyPatch) -> None:

        now = [100.0]
        monkeypatch.setattr(pg_prompts_mod.time, "monotonic", lambda: now[0])

        pool = _FakePool()
        mgr = PgPromptManager(pool, cache_ttl_seconds=10.0)  # type: ignore[arg-type]
        await mgr.upsert("soul.ttl", "v1")

        assert await mgr.get("soul.ttl", label="production") == "v1"
        # Mutate underlying DB directly (simulating another pod)
        pool.conn.prompts[("soul.ttl", 1)] = ("v1-from-other-pod", "{}")

        now[0] = 109.9
        assert await mgr.get("soul.ttl", label="production") == "v1"

        now[0] = 110.0
        assert await mgr.get("soul.ttl", label="production") == "v1-from-other-pod"

    async def test_cache_disabled_when_ttl_zero_and_env_configurable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pool = _FakePool()
        fetch_count = 0
        orig_fetchrow = pool.conn.fetchrow

        async def _counting_fetchrow(sql: str, *args: Any) -> dict[str, Any] | None:
            nonlocal fetch_count
            fetch_count += 1
            return await orig_fetchrow(sql, *args)

        pool.conn.fetchrow = _counting_fetchrow  # type: ignore[method-assign]
        mgr_off = PgPromptManager(pool, cache_ttl_seconds=0)  # type: ignore[arg-type]
        await mgr_off.upsert("soul.off", "v1")
        fetch_count = 0

        assert await mgr_off.get("soul.off") == "v1"
        assert await mgr_off.get("soul.off") == "v1"
        assert fetch_count == 2

        monkeypatch.setenv("MAISTRO_PROMPT_CACHE_TTL_SECONDS", "0")
        mgr_env_off = PgPromptManager(pool)  # type: ignore[arg-type]
        assert mgr_env_off._cache_ttl_seconds == 0.0

        monkeypatch.setenv("MAISTRO_PROMPT_CACHE_TTL_SECONDS", "45.5")
        mgr_env_custom = PgPromptManager(pool)  # type: ignore[arg-type]
        assert mgr_env_custom._cache_ttl_seconds == 45.5

    async def test_max_cache_entries_evicts_lru(self) -> None:
        pool = _FakePool()
        mgr = PgPromptManager(pool, cache_ttl_seconds=60.0, max_cache_entries=2)  # type: ignore[arg-type]
        await mgr.upsert("p1", "1")
        await mgr.upsert("p2", "2")
        await mgr.upsert("p3", "3")

        await mgr.get("p1")
        await mgr.get("p2")
        # Touch p1 so p2 becomes least-recently used
        await mgr.get("p1")
        await mgr.get("p3")

        assert ("p1", "production") in mgr._cache
        assert ("p3", "production") in mgr._cache
        assert ("p2", "production") not in mgr._cache
