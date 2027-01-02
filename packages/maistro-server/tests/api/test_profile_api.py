"""Profile read and update on maistro-server (H-42)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from maistro.identity import Principal
from maistro_server.api import profile
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def api(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    app.include_router(profile.router, prefix="/v1")
    profile.configure_profile_door(tmp_path / "user-profiles.json")

    def login(user: str, *roles: str) -> None:
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id=user, roles=frozenset(roles)
        )

    async with _client(app) as http:
        http.login = login  # type: ignore[attr-defined]
        http.store = tmp_path / "user-profiles.json"  # type: ignore[attr-defined]
        login("alice", "user")
        yield http
    profile.configure_profile_door(None)


async def test_absent_profile_reads_empty_and_stores_nothing(api: httpx.AsyncClient) -> None:
    response = await api.get("/v1/profile")
    assert response.status_code == 200
    body = response.json()
    assert body["preferences"] == {}
    assert body["revision"] == 0
    assert body["durable"] is True
    store = api.store  # type: ignore[attr-defined]
    assert not store.exists() or "alice" not in json.loads(store.read_text(encoding="utf-8"))


async def test_put_patch_and_delete_round_trip(api: httpx.AsyncClient) -> None:
    saved = await api.put("/v1/profile", json={"preferences": {"name": "Alice", "focus": "graphs"}})
    assert saved.status_code == 200
    assert saved.json()["preferences"]["name"] == "Alice"
    assert saved.json()["revision"] == 1
    patched = await api.patch("/v1/profile", json={"field": "focus", "value": "runs"})
    assert patched.json()["preferences"] == {"name": "Alice", "focus": "runs"}
    assert patched.json()["revision"] == 2
    loaded = await api.get("/v1/profile")
    assert loaded.json()["preferences"]["focus"] == "runs"
    deleted = await api.delete("/v1/profile")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    empty = await api.get("/v1/profile")
    assert empty.json()["preferences"] == {}
    assert empty.json()["revision"] == 0
    again = await api.delete("/v1/profile")
    assert again.json()["deleted"] is False


async def test_profiles_are_scoped_to_the_caller(api: httpx.AsyncClient) -> None:
    await api.put("/v1/profile", json={"preferences": {"name": "Alice"}})
    api.login("bob", "user")  # type: ignore[attr-defined]
    other = await api.get("/v1/profile")
    assert other.json()["preferences"] == {}
    await api.put("/v1/profile", json={"preferences": {"name": "Bob"}})
    api.login("alice", "user")  # type: ignore[attr-defined]
    mine = await api.get("/v1/profile")
    assert mine.json()["preferences"] == {"name": "Alice"}


async def test_anonymous_profile_is_refused(api: httpx.AsyncClient) -> None:
    app_override = api._transport.app  # type: ignore[attr-defined]
    app_override.dependency_overrides[verify_api_key] = lambda: None
    refused = await api.get("/v1/profile")
    assert refused.status_code == 401


async def test_persist_failure_is_503(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(profile, "_persist", boom)
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.put("/v1/profile", json={"preferences": {"name": "Alice"}})
    assert failed.status_code == 503
    loaded = await api.get("/v1/profile")
    assert loaded.json()["preferences"] == {}


async def test_newer_schema_refuses_to_load(api: httpx.AsyncClient) -> None:
    store = api.store  # type: ignore[attr-defined]
    store.write_text(
        json.dumps(
            {
                "alice": {
                    "schema_version": 2,
                    "user_id": "alice",
                    "revision": 1,
                    "preferences": {"name": "Alice"},
                }
            }
        ),
        encoding="utf-8",
    )
    profile.configure_profile_door(store)
    refused = await api.get("/v1/profile")
    assert refused.status_code == 503


async def test_unconfigured_door_and_reload(api: httpx.AsyncClient) -> None:
    await api.put("/v1/profile", json={"preferences": {"name": "Alice"}})
    store = api.store  # type: ignore[attr-defined]
    profile.configure_profile_door(None)
    missing = await api.get("/v1/profile")
    assert missing.status_code == 503
    profile.configure_profile_door(store)
    loaded = await api.get("/v1/profile")
    assert loaded.json()["preferences"]["name"] == "Alice"


async def test_unreadable_store_and_bad_records_refuse(api: httpx.AsyncClient) -> None:
    store = api.store  # type: ignore[attr-defined]
    store.write_text("{", encoding="utf-8")
    profile.configure_profile_door(store)
    assert (await api.get("/v1/profile")).status_code == 503
    store.write_text("[]", encoding="utf-8")
    profile.configure_profile_door(store)
    assert (await api.get("/v1/profile")).status_code == 503
    store.write_text(
        json.dumps({"alice": {"schema_version": 1, "preferences": "no", "revision": 1}}),
        encoding="utf-8",
    )
    profile.configure_profile_door(store)
    assert (await api.get("/v1/profile")).status_code == 503
    store.write_text(
        json.dumps({"alice": {"schema_version": 1, "preferences": {}, "revision": "1"}, "skip": 1}),
        encoding="utf-8",
    )
    profile.configure_profile_door(store)
    assert (await api.get("/v1/profile")).status_code == 503


async def test_failed_update_and_delete_keep_the_previous_record(
    api: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await api.put("/v1/profile", json={"preferences": {"name": "Alice"}})

    def boom() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(profile, "_persist", boom)
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.put("/v1/profile", json={"preferences": {"name": "Other"}})
        deleted = await raw.delete("/v1/profile")
    assert failed.status_code == 503
    assert deleted.status_code == 503
    api.login("bob", "user")  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        missing = await raw.delete("/v1/profile")
    assert missing.status_code == 503
    api.login("alice", "user")  # type: ignore[attr-defined]
    monkeypatch.undo()
    loaded = await api.get("/v1/profile")
    assert loaded.json()["preferences"] == {"name": "Alice"}


async def test_read_back_mismatch_is_503(
    api: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(profile.json, "loads", lambda _text: {})
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.put("/v1/profile", json={"preferences": {"name": "Alice"}})
    assert failed.status_code == 503


async def test_blank_principal_is_refused(api: httpx.AsyncClient) -> None:
    app = api._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[verify_api_key] = lambda: Principal(
        user_id="", roles=frozenset({"user"})
    )
    refused = await api.get("/v1/profile")
    assert refused.status_code == 401


async def test_write_keeps_a_record_saved_by_another_process(api: httpx.AsyncClient) -> None:
    await api.put("/v1/profile", json={"preferences": {"name": "Alice"}})
    store = api.store  # type: ignore[attr-defined]
    payload = json.loads(store.read_text(encoding="utf-8"))
    payload["bob"] = {
        "schema_version": 1,
        "user_id": "bob",
        "revision": 1,
        "updated_at": "2026-12-31T00:00:00+00:00",
        "preferences": {"name": "Bob"},
    }
    store.write_text(json.dumps(payload), encoding="utf-8")
    api.login("bob", "user")  # type: ignore[attr-defined]
    seen = await api.get("/v1/profile")
    assert seen.status_code == 200
    assert seen.json()["preferences"] == {"name": "Bob"}
    api.login("alice", "user")  # type: ignore[attr-defined]
    updated = await api.put("/v1/profile", json={"preferences": {"name": "Alice", "focus": "runs"}})
    assert updated.status_code == 200
    saved = json.loads(store.read_text(encoding="utf-8"))
    assert saved["bob"]["preferences"] == {"name": "Bob"}
    assert saved["alice"]["preferences"]["focus"] == "runs"


async def test_read_back_failure_after_replace_does_not_serve_the_old_record(
    api: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await api.put("/v1/profile", json={"preferences": {"name": "Old"}})
    store = api.store  # type: ignore[attr-defined]
    real_read = Path.read_text
    failed_once = {"done": False}

    def flaky(self: Path, *args: object, **kwargs: object) -> str:
        text = real_read(self, *args, **kwargs)
        if self == store and '"New"' in text and not failed_once["done"]:
            failed_once["done"] = True
            raise OSError("read-back failed")
        return text

    monkeypatch.setattr(Path, "read_text", flaky)
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.put("/v1/profile", json={"preferences": {"name": "New"}})
    assert failed.status_code == 503
    monkeypatch.undo()
    disk = json.loads(store.read_text(encoding="utf-8"))
    assert disk["alice"]["preferences"]["name"] == "New"
    loaded = await api.get("/v1/profile")
    if loaded.status_code == 200:
        assert loaded.json()["preferences"]["name"] == "New"
    else:
        assert loaded.status_code == 503


async def test_reload_refuses_a_store_corrupted_after_startup(api: httpx.AsyncClient) -> None:
    await api.put("/v1/profile", json={"preferences": {"name": "Alice"}})
    store = api.store  # type: ignore[attr-defined]
    store.write_text("{", encoding="utf-8")
    refused = await api.get("/v1/profile")
    assert refused.status_code == 503


async def test_unconfirmed_write_marks_the_store_unavailable_when_reread_fails(
    api: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await api.put("/v1/profile", json={"preferences": {"name": "Old"}})
    store = api.store  # type: ignore[attr-defined]
    real_read = Path.read_text

    def flaky(self: Path, *args: object, **kwargs: object) -> str:
        text = real_read(self, *args, **kwargs)
        if self == store and '"New"' in text:
            raise OSError("store unreadable")
        return text

    monkeypatch.setattr(Path, "read_text", flaky)
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.put("/v1/profile", json={"preferences": {"name": "New"}})
        refused = await raw.get("/v1/profile")
    assert failed.status_code == 503
    assert refused.status_code == 503


def test_profile_handlers_run_off_the_event_loop() -> None:
    import inspect

    for handler in (
        profile.get_profile,
        profile.put_profile,
        profile.patch_profile,
        profile.delete_profile,
    ):
        assert not inspect.iscoroutinefunction(handler)


def test_profile_module_does_not_import_fcntl_at_load() -> None:
    assert "fcntl" not in profile.__dict__
    assert "msvcrt" not in profile.__dict__


def test_profile_windows_lock_helpers_use_msvcrt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    calls: list[int] = []

    class FakeMsvcrt:
        LK_LOCK = 1
        LK_UNLCK = 2

        @staticmethod
        def locking(_fd: int, mode: int, _nbytes: int) -> None:
            calls.append(mode)

    monkeypatch.setattr(profile.os, "name", "nt")
    monkeypatch.setitem(sys.modules, "msvcrt", FakeMsvcrt)
    empty = tmp_path / "empty.lock"
    filled = tmp_path / "filled.lock"
    filled.write_text("0", encoding="utf-8")
    with empty.open("a+", encoding="utf-8") as handle:
        profile._lock_exclusive(handle)
        profile._unlock_exclusive(handle)
    with filled.open("a+", encoding="utf-8") as handle:
        profile._lock_exclusive(handle)
        profile._unlock_exclusive(handle)
    assert calls == [1, 2, 1, 2]


async def test_production_server_mounts_the_profile_door(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from maistro_server.main import app, lifespan

    monkeypatch.setenv("MAISTRO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    async with _client(app) as http, lifespan(app):
        listed = await http.get("/v1/profile")
    assert listed.status_code in {200, 401}
