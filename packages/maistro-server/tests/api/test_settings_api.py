"""Settings read, update, preview, features, and reload on maistro-server (H-43)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from maistro.identity import Principal
from maistro_server.api import settings as settings_api
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")

_SECRET = "sk-abcdefghijklmnopqrstuvwxyz123456"

#: Assembled from segments so no source line carries a contiguous Slack token
#: literal for a secret scanner to flag.
_SLACK_BOT_TOKEN = "-".join(["xoxb", "123456789012", "123456789012", "abcdefghijklmnopqrstuvwx"])


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def api(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    app.include_router(settings_api.router, prefix="/v1")
    settings_api.configure_settings_door(tmp_path / "settings.json")

    def login(user: str, *roles: str) -> None:
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id=user, roles=frozenset(roles)
        )

    async with _client(app) as http:
        http.login = login  # type: ignore[attr-defined]
        http.store = tmp_path / "settings.json"  # type: ignore[attr-defined]
        login("admin", "admin")
        yield http
    settings_api.configure_settings_door(None)


async def test_read_returns_defaults_and_stores_nothing(api: httpx.AsyncClient) -> None:
    response = await api.get("/v1/settings")
    assert response.status_code == 200
    body = response.json()
    assert body["theme"] == "system"
    assert body["default_model"] == ""
    store = api.store  # type: ignore[attr-defined]
    assert not store.exists()
    record = await api.get("/v1/settings/record")
    assert record.json()["revision"] == 0
    assert record.json()["durable"] is True


async def test_put_and_patch_return_the_stored_record(api: httpx.AsyncClient) -> None:
    saved = await api.put(
        "/v1/settings",
        json={
            "theme": "dark",
            "default_model": "chosen-model",
            "temperature": 0.4,
            "max_tokens": 1024,
            "stream_responses": False,
            "notifications_enabled": True,
            "auto_save_sessions": False,
            "telemetry_enabled": False,
            "log_level": "info",
        },
    )
    assert saved.status_code == 200
    assert saved.json()["theme"] == "dark"
    assert saved.json()["default_model"] == "chosen-model"
    patched = await api.patch("/v1/settings", json={"theme": "light"})
    assert patched.status_code == 200
    assert patched.json()["theme"] == "light"
    assert patched.json()["default_model"] == "chosen-model"
    loaded = await api.get("/v1/settings")
    assert loaded.json()["theme"] == "light"
    patched_all = await api.patch(
        "/v1/settings",
        json={
            "default_model": "other-model",
            "temperature": 0.5,
            "max_tokens": 2048,
            "stream_responses": True,
            "theme": "system",
            "notifications_enabled": False,
            "auto_save_sessions": True,
            "telemetry_enabled": True,
            "log_level": "warn",
        },
    )
    assert patched_all.status_code == 200
    assert patched_all.json()["default_model"] == "other-model"
    assert patched_all.json()["log_level"] == "warn"
    kept = await api.patch("/v1/settings", json={"log_level": "error"})
    assert kept.json()["theme"] == "system"
    assert kept.json()["log_level"] == "error"
    record = await api.get("/v1/settings/record")
    assert record.json()["revision"] == 4


async def test_unconfirmed_write_is_503(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(settings_api, "_persist", boom)
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.put("/v1/settings", json={"theme": "dark"})
    assert failed.status_code == 503
    loaded = await api.get("/v1/settings")
    assert loaded.json()["theme"] == "system"


async def test_stale_revision_is_409(api: httpx.AsyncClient) -> None:
    first = await api.put("/v1/settings", json={"theme": "dark"})
    assert first.status_code == 200
    conflict = await api.put(
        "/v1/settings",
        params={"expected_revision": 0},
        json={"theme": "light"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["current_revision"] == 1
    loaded = await api.get("/v1/settings")
    assert loaded.json()["theme"] == "dark"


async def test_secret_material_is_refused_without_echo(api: httpx.AsyncClient) -> None:
    refused = await api.put("/v1/settings", json={"default_model": _SECRET})
    assert refused.status_code == 400
    assert _SECRET not in refused.text
    loaded = await api.get("/v1/settings")
    assert loaded.json()["default_model"] == ""


async def test_invalid_theme_is_refused(api: httpx.AsyncClient) -> None:
    refused = await api.patch("/v1/settings", json={"theme": "neon"})
    assert refused.status_code == 422


async def test_volatile_preview_does_not_change_the_durable_record(
    api: httpx.AsyncClient,
) -> None:
    preview = await api.put("/v1/settings/volatile", json={"theme": "dark"})
    assert preview.status_code == 200
    assert preview.json()["durable"] is False
    assert preview.json()["values"]["theme"] == "dark"
    durable = await api.get("/v1/settings")
    assert durable.json()["theme"] == "system"
    cleared = await api.delete("/v1/settings/volatile")
    assert cleared.json()["values"] == {}
    again = await api.get("/v1/settings/volatile")
    assert again.json() == {"durable": False, "values": {}}


async def test_reload_reads_an_out_of_band_write(api: httpx.AsyncClient) -> None:
    await api.put("/v1/settings", json={"theme": "dark"})
    store = api.store  # type: ignore[attr-defined]
    payload = json.loads(store.read_text(encoding="utf-8"))
    payload["revision"] = 4
    payload["values"]["theme"] = "light"
    store.write_text(json.dumps(payload), encoding="utf-8")
    reloaded = await api.post("/v1/settings/reload")
    assert reloaded.status_code == 200
    assert reloaded.json()["revision"] == 4
    assert reloaded.json()["values"]["theme"] == "light"


async def test_reload_of_an_unreadable_store_is_503(api: httpx.AsyncClient) -> None:
    store = api.store  # type: ignore[attr-defined]
    store.write_text("{", encoding="utf-8")
    failed = await api.post("/v1/settings/reload")
    assert failed.status_code == 503


async def test_features_follow_the_durable_record(api: httpx.AsyncClient) -> None:
    await api.put("/v1/settings", json={"notifications_enabled": True, "stream_responses": False})
    features = await api.get("/v1/settings/features")
    assert features.status_code == 200
    assert features.json() == {
        "stream_responses": False,
        "notifications_enabled": True,
        "auto_save_sessions": True,
        "telemetry_enabled": False,
    }


async def test_writes_require_admin_and_reads_require_auth(api: httpx.AsyncClient) -> None:
    api.login("user", "user")  # type: ignore[attr-defined]
    readable = await api.get("/v1/settings")
    assert readable.status_code == 200
    refused = await api.put("/v1/settings", json={"theme": "dark"})
    assert refused.status_code == 403
    app = api._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[verify_api_key] = lambda: None
    anonymous = await api.get("/v1/settings")
    assert anonymous.status_code == 401


async def test_unconfigured_door_is_503(api: httpx.AsyncClient) -> None:
    settings_api.configure_settings_door(None)
    missing = await api.get("/v1/settings")
    assert missing.status_code == 503


async def test_unreadable_settings_shapes_refuse(api: httpx.AsyncClient) -> None:
    store = api.store  # type: ignore[attr-defined]
    store.write_text("[]", encoding="utf-8")
    settings_api.configure_settings_door(store)
    assert (await api.get("/v1/settings")).status_code == 503
    store.write_text(
        json.dumps({"schema_version": 2, "revision": 1, "values": {}}),
        encoding="utf-8",
    )
    settings_api.configure_settings_door(store)
    assert (await api.get("/v1/settings")).status_code == 503
    store.write_text(
        json.dumps({"schema_version": 1, "revision": "1", "values": {}}),
        encoding="utf-8",
    )
    settings_api.configure_settings_door(store)
    assert (await api.get("/v1/settings")).status_code == 503


async def test_reload_failure_keeps_later_reads_unavailable(api: httpx.AsyncClient) -> None:
    store = api.store  # type: ignore[attr-defined]
    store.write_text("{", encoding="utf-8")
    assert (await api.post("/v1/settings/reload")).status_code == 503
    assert (await api.get("/v1/settings")).status_code == 503
    assert (await api.get("/v1/settings/volatile")).status_code == 503


async def test_volatile_preview_refuses_an_invalid_value(api: httpx.AsyncClient) -> None:
    refused = await api.put("/v1/settings/volatile", json={"theme": "neon"})
    assert refused.status_code == 422
    assert (await api.get("/v1/settings")).json()["theme"] == "system"


async def test_read_back_mismatch_is_503(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings_api.json, "loads", lambda _text: {})
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.put("/v1/settings", json={"theme": "dark"})
    assert failed.status_code == 503


async def test_blank_principal_is_refused(api: httpx.AsyncClient) -> None:
    app = api._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[verify_api_key] = lambda: Principal(
        user_id="", roles=frozenset({"admin"})
    )
    assert (await api.get("/v1/settings")).status_code == 401


def test_missing_record_cannot_be_persisted(tmp_path: Path) -> None:
    settings_api.configure_settings_door(tmp_path / "settings.json")
    with pytest.raises(OSError, match="settings record is missing"):
        settings_api._persist()
    settings_api.configure_settings_door(None)


async def test_non_secret_scan_hits_do_not_block_a_write(api: httpx.AsyncClient) -> None:
    saved = await api.put("/v1/settings", json={"default_model": "ops@example.com"})
    assert saved.status_code == 200
    assert saved.json()["default_model"] == "ops@example.com"


async def test_unconfirmed_write_marks_the_store_unavailable_when_reread_fails(
    api: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await api.put("/v1/settings", json={"theme": "dark"})
    store = api.store  # type: ignore[attr-defined]
    real_read = Path.read_text

    def flaky(self: Path, *args: object, **kwargs: object) -> str:
        text = real_read(self, *args, **kwargs)
        if self == store and '"light"' in text:
            raise OSError("store unreadable")
        return text

    monkeypatch.setattr(Path, "read_text", flaky)
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.put("/v1/settings", json={"theme": "light"})
        refused = await raw.get("/v1/settings")
    assert failed.status_code == 503
    assert refused.status_code == 503


async def test_committed_write_survives_a_failed_confirmation(
    api: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await api.put("/v1/settings", json={"theme": "dark"})
    store = api.store  # type: ignore[attr-defined]
    real_read = Path.read_text
    failed_once = {"done": False}

    def flaky(self: Path, *args: object, **kwargs: object) -> str:
        text = real_read(self, *args, **kwargs)
        if self == store and '"light"' in text and not failed_once["done"]:
            failed_once["done"] = True
            raise OSError("read-back failed")
        return text

    monkeypatch.setattr(Path, "read_text", flaky)
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.put("/v1/settings", json={"theme": "light"})
    assert failed.status_code == 503
    monkeypatch.undo()
    loaded = await api.get("/v1/settings")
    assert loaded.json()["theme"] == "light"


def test_save_without_values_is_refused(tmp_path: Path) -> None:
    from fastapi import HTTPException

    settings_api.configure_settings_door(tmp_path / "settings.json")
    with pytest.raises(HTTPException) as caught:
        settings_api._save(None, None)
    assert caught.value.status_code == 422
    settings_api.configure_settings_door(None)


async def test_scanner_credential_types_are_refused(api: httpx.AsyncClient) -> None:
    samples = (
        _SLACK_BOT_TOKEN,
        "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        "secret=supersecretvalue",
    )
    for sample in samples:
        refused = await api.put("/v1/settings", json={"default_model": sample})
        assert refused.status_code == 400
        assert sample not in refused.text
    loaded = await api.get("/v1/settings")
    assert loaded.json()["default_model"] == ""


async def test_reload_recovers_after_the_store_is_repaired(api: httpx.AsyncClient) -> None:
    store = api.store  # type: ignore[attr-defined]
    store.write_text("{", encoding="utf-8")
    assert (await api.post("/v1/settings/reload")).status_code == 503
    store.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "revision": 2,
                "updated_at": "2026-12-31T00:00:00+00:00",
                "values": {"theme": "dark"},
            }
        ),
        encoding="utf-8",
    )
    reloaded = await api.post("/v1/settings/reload")
    assert reloaded.status_code == 200
    assert reloaded.json()["values"]["theme"] == "dark"
    assert (await api.get("/v1/settings")).json()["theme"] == "dark"


async def test_lock_setup_failure_is_503(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(self: Path, *args: object, **kwargs: object) -> None:
        raise OSError("data directory is not writable")

    monkeypatch.setattr(Path, "mkdir", boom)
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.put("/v1/settings", json={"theme": "dark"})
        listed = await raw.get("/v1/settings")
    assert failed.status_code == 503
    assert listed.status_code == 503


def test_settings_module_does_not_import_fcntl_at_load() -> None:
    assert "fcntl" not in settings_api.__dict__
    assert "msvcrt" not in settings_api.__dict__


def test_settings_windows_lock_helpers_use_msvcrt(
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

    monkeypatch.setattr(settings_api.os, "name", "nt")
    monkeypatch.setitem(sys.modules, "msvcrt", FakeMsvcrt)
    empty = tmp_path / "empty.lock"
    filled = tmp_path / "filled.lock"
    filled.write_text("0", encoding="utf-8")
    with empty.open("a+", encoding="utf-8") as handle:
        settings_api._lock_exclusive(handle)
        settings_api._unlock_exclusive(handle)
    with filled.open("a+", encoding="utf-8") as handle:
        settings_api._lock_exclusive(handle)
        settings_api._unlock_exclusive(handle)
    assert calls == [1, 2, 1, 2]


async def test_production_server_mounts_the_settings_door(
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
        listed = await http.get("/v1/settings")
    assert listed.status_code in {200, 401}
