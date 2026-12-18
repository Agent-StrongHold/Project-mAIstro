"""Tests for memory engine wiring (ADR-011)."""

from __future__ import annotations

import logging

import pytest

from maistro.memory.store import (
    _env_bool,
    get_async_session_factory,
    get_db_session,
    get_engine,
    reset_engine_cache,
)


class TestEngine:
    def setup_method(self) -> None:
        reset_engine_cache()

    def teardown_method(self) -> None:
        reset_engine_cache()

    def test_get_engine_no_url_returns_none(self, monkeypatch) -> None:
        monkeypatch.setenv("DATABASE_URL", "")
        engine = get_engine()
        assert engine is None

    def test_get_engine_idempotent(self, monkeypatch) -> None:
        monkeypatch.setenv("DATABASE_URL", "")
        e1 = get_engine()
        e2 = get_engine()
        assert e1 is e2

    def test_reset_cache_clears_singleton(self, monkeypatch) -> None:
        monkeypatch.setenv("DATABASE_URL", "")
        e1 = get_engine()
        reset_engine_cache()
        e2 = get_engine()
        # Both are None but the lru_cache was reset — a new call was made
        assert e1 is None and e2 is None  # both None when no URL

    def test_session_factory_none_without_engine(self, monkeypatch) -> None:
        monkeypatch.setenv("DATABASE_URL", "")
        factory = get_async_session_factory()
        assert factory is None

    def test_get_engine_creation_failure_returns_none(self, monkeypatch) -> None:
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://bad")

        def _boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("driver not installed")

        monkeypatch.setattr("maistro.memory.store.create_async_engine", _boom)
        assert get_engine() is None

    def test_get_engine_success_returns_engine(self, monkeypatch) -> None:
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://example/db")
        engine = get_engine()
        assert engine is not None

    def test_get_engine_applies_default_pool_sizing_and_disables_pre_ping(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://example/db")
        monkeypatch.delenv("MAISTRO_SA_POOL_SIZE", raising=False)
        monkeypatch.delenv("MAISTRO_SA_MAX_OVERFLOW", raising=False)
        monkeypatch.delenv("MAISTRO_SA_POOL_RECYCLE", raising=False)
        monkeypatch.delenv("MAISTRO_SA_POOL_PRE_PING", raising=False)
        captured: dict[str, object] = {}

        def _capture(url: str, **kwargs: object) -> object:
            captured["url"] = url
            captured.update(kwargs)
            return object()

        monkeypatch.setattr("maistro.memory.store.create_async_engine", _capture)
        assert get_engine() is not None
        assert captured["pool_size"] == 5
        assert captured["max_overflow"] == 10
        assert captured["pool_recycle"] == 1800
        assert captured["pool_pre_ping"] is False

    def test_get_engine_honors_sa_pool_env_overrides(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://example/db")
        monkeypatch.setenv("MAISTRO_SA_POOL_SIZE", "8")
        monkeypatch.setenv("MAISTRO_SA_MAX_OVERFLOW", "20")
        monkeypatch.setenv("MAISTRO_SA_POOL_RECYCLE", "900")
        monkeypatch.setenv("MAISTRO_SA_POOL_PRE_PING", "true")
        captured: dict[str, object] = {}

        def _capture(url: str, **kwargs: object) -> object:
            captured.update(kwargs)
            return object()

        monkeypatch.setattr("maistro.memory.store.create_async_engine", _capture)
        assert get_engine() is not None
        assert captured["pool_size"] == 8
        assert captured["max_overflow"] == 20
        assert captured["pool_recycle"] == 900
        assert captured["pool_pre_ping"] is True

    def test_get_engine_ignores_unusable_pool_settings_and_says_so(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://example/db")
        monkeypatch.setenv("MAISTRO_SA_POOL_SIZE", "many")
        monkeypatch.setenv("MAISTRO_SA_MAX_OVERFLOW", "-3")
        monkeypatch.setenv("MAISTRO_SA_POOL_RECYCLE", "   ")
        monkeypatch.setenv("MAISTRO_SA_POOL_PRE_PING", "maybe")
        captured: dict[str, object] = {}

        def _capture(url: str, **kwargs: object) -> object:
            captured.update(kwargs)
            return object()

        monkeypatch.setattr("maistro.memory.store.create_async_engine", _capture)
        with caplog.at_level(logging.WARNING, logger="maistro.memory.store"):
            assert get_engine() is not None

        # Not a number, negative, blank and not-a-boolean all fall back.
        assert captured["pool_size"] == 5
        assert captured["max_overflow"] == 10
        assert captured["pool_recycle"] == 1800
        assert captured["pool_pre_ping"] is False
        assert any(
            "MAISTRO_SA_POOL_SIZE='many'" in record.getMessage() for record in caplog.records
        )

    @pytest.mark.parametrize(
        ("raw", "default", "expected"),
        [
            ("off", True, False),
            (" No ", True, False),
            ("0", True, False),
            ("FALSE", True, False),
            ("on", False, True),
            ("maybe", True, True),
            ("maybe", False, False),
            ("", True, True),
        ],
    )
    def test_boolean_settings_accept_the_usual_spellings_and_keep_the_default_otherwise(
        self, monkeypatch: pytest.MonkeyPatch, raw: str, default: bool, expected: bool
    ) -> None:
        monkeypatch.setenv("MAISTRO_SA_POOL_PRE_PING", raw)
        assert _env_bool("MAISTRO_SA_POOL_PRE_PING", default) is expected

    def test_get_engine_omits_pg_pool_kwargs_for_sqlite(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
        captured: dict[str, object] = {}

        def _capture(url: str, **kwargs: object) -> object:
            captured.update(kwargs)
            return object()

        monkeypatch.setattr("maistro.memory.store.create_async_engine", _capture)
        assert get_engine() is not None
        assert "pool_size" not in captured
        assert "max_overflow" not in captured
        assert "pool_recycle" not in captured
        assert captured["pool_pre_ping"] is False

    def test_get_async_session_factory_success(self, monkeypatch) -> None:
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://example/db")
        factory = get_async_session_factory()
        assert factory is not None

    async def test_get_db_session_raises_without_database(self, monkeypatch) -> None:
        monkeypatch.setenv("DATABASE_URL", "")
        with pytest.raises(RuntimeError, match="No database configured"):
            async for _ in get_db_session():
                pass

    async def test_get_db_session_yields_session(self, monkeypatch) -> None:
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://example/db")
        sessions = []
        async for session in get_db_session():
            sessions.append(session)
        assert len(sessions) == 1


def test_vector_is_none_when_pgvector_unavailable(monkeypatch) -> None:
    """Simulate pgvector being absent at import time — the module falls
    back to Vector = None so MemoryEntry.embedding is skipped entirely."""
    import importlib
    import sys

    monkeypatch.setitem(sys.modules, "pgvector.sqlalchemy", None)
    import maistro.memory.store as store_module

    try:
        importlib.reload(store_module)
        assert store_module.Vector is None
    finally:
        importlib.reload(store_module)
