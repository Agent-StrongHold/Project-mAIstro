"""Per-user integration credentials on maistro-server (H-39)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from maistro.credentials.store import CredentialStoreUnavailable, UserCredentialStore
from maistro.http import override_transport
from maistro.identity import Principal
from maistro_server.api import credentials
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")

SECRET = "jira-token-alice-only"
KEY = "gateway-test-key"
BASE = "http://models.example"


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _catalog() -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            if request.headers.get("Authorization") != f"Bearer {KEY}":
                return httpx.Response(401, json={"error": "denied"})
            return httpx.Response(200, json={"data": [{"id": "frontier"}, {"id": "local-small"}]})
        return httpx.Response(404)

    return httpx.MockTransport(handle)


@pytest.fixture
async def api(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    store = UserCredentialStore(tmp_path, master_key=Fernet.generate_key())
    app = FastAPI()
    app.include_router(credentials.router, prefix="/v1")
    credentials.configure_credential_door(store, tmp_path / "user-provider-config.json")

    def login(user: str, *roles: str) -> None:
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id=user, roles=frozenset(roles or ("user",))
        )

    async with _client(app) as http:
        http.login = login  # type: ignore[attr-defined]
        login("alice")
        yield http
    credentials.configure_credential_door(None, None)


async def test_save_list_and_delete_never_return_the_secret(api: httpx.AsyncClient) -> None:
    saved = await api.put("/v1/credentials/jira", json={"secret": SECRET})
    assert saved.status_code == 200
    assert SECRET not in saved.text
    listed = await api.get("/v1/credentials")
    assert listed.status_code == 200
    rows = {row["id"]: row for row in listed.json()["credentials"]}
    assert rows["jira"]["configured"] is True
    assert SECRET not in listed.text
    assert "secret" not in rows["jira"]
    deleted = await api.delete("/v1/credentials/jira")
    assert deleted.status_code == 204
    after = await api.get("/v1/credentials")
    jira = next(row for row in after.json()["credentials"] if row["id"] == "jira")
    assert jira["configured"] is False


async def test_list_surfaces_config_fields_and_round_trips_config(
    api: httpx.AsyncClient,
) -> None:
    listed = await api.get("/v1/credentials")
    rows = {row["id"]: row for row in listed.json()["credentials"]}
    airtable_fields = {field["name"] for field in rows["airtable"]["config_fields"]}
    assert airtable_fields == {"base_id", "table"}
    assert rows["airtable"]["config_values"] == {}
    saved = await api.put(
        "/v1/credentials/airtable/config",
        json={"config": {"base_id": "appABC123", "table": "Initiatives"}},
    )
    assert saved.status_code == 200
    assert saved.json()["config"] == {"base_id": "appABC123", "table": "Initiatives"}
    read = await api.get("/v1/credentials/airtable/config")
    assert read.json()["config"]["base_id"] == "appABC123"


async def test_config_rejects_unknown_oversize_and_missing_provider(
    api: httpx.AsyncClient,
) -> None:
    unknown_field = await api.put(
        "/v1/credentials/airtable/config",
        json={"config": {"hacker_field": "value", "base_id": "appX"}},
    )
    assert unknown_field.status_code == 400
    oversize = await api.put(
        "/v1/credentials/airtable/config",
        json={"config": {"base_id": "x" * 257}},
    )
    assert oversize.status_code == 400
    missing = await api.put("/v1/credentials/no-such-provider/config", json={"config": {}})
    assert missing.status_code == 404
    unread = await api.get("/v1/credentials/no-such-provider/config")
    assert unread.status_code == 404


async def test_users_cannot_see_or_delete_each_others_secrets(
    api: httpx.AsyncClient,
) -> None:
    assert (await api.put("/v1/credentials/jira", json={"secret": SECRET})).status_code == 200
    api.login("bob")  # type: ignore[attr-defined]
    listed = await api.get("/v1/credentials")
    jira = next(row for row in listed.json()["credentials"] if row["id"] == "jira")
    assert jira["configured"] is False
    assert (await api.put("/v1/credentials/jira", json={"secret": "bob-token"})).status_code == 200
    assert (await api.delete("/v1/credentials/jira")).status_code == 204
    api.login("alice")  # type: ignore[attr-defined]
    alice = await api.get("/v1/credentials")
    alice_jira = next(row for row in alice.json()["credentials"] if row["id"] == "jira")
    assert alice_jira["configured"] is True
    assert SECRET not in alice.text


async def test_openai_probe_uses_the_stored_key_without_returning_it(
    api: httpx.AsyncClient,
) -> None:
    config = {
        "display_name": "Private gateway",
        "base_url": BASE,
        "organization": "org-acme",
        "project": "proj-pm",
    }
    saved = await api.put("/v1/credentials/openai_compatible/config", json={"config": config})
    assert saved.status_code == 200
    missing_key = await api.post("/v1/credentials/openai_compatible/test", json={"config": config})
    assert missing_key.status_code == 422
    with override_transport(_catalog()):
        drafted = await api.post(
            "/v1/credentials/openai_compatible/test",
            json={"config": config, "secret": KEY},
        )
        assert drafted.status_code == 200, drafted.text
        assert drafted.json()["models"] == ["frontier", "local-small"]
        assert KEY not in drafted.text
        listed = await api.get("/v1/credentials")
        gateway = next(
            row for row in listed.json()["credentials"] if row["id"] == "openai_compatible"
        )
        assert gateway["configured"] is False
        assert (
            await api.put("/v1/credentials/openai_compatible", json={"secret": KEY})
        ).status_code == 200
        stored = await api.post("/v1/credentials/openai_compatible/test", json={"config": config})
        assert stored.status_code == 200, stored.text
        assert stored.json()["models"] == ["frontier", "local-small"]
        assert KEY not in stored.text


async def test_probe_and_delete_refusals(api: httpx.AsyncClient) -> None:
    unknown = await api.post("/v1/credentials/jira/test", json={"secret": "k"})
    assert unknown.status_code == 404
    bad_field = await api.post(
        "/v1/credentials/openai_compatible/test",
        json={"config": {"bogus": "x"}, "secret": KEY},
    )
    assert bad_field.status_code == 400
    blank = await api.post(
        "/v1/credentials/openai_compatible/test",
        json={
            "config": {"display_name": "Gateway", "base_url": BASE},
            "secret": "   ",
        },
    )
    assert blank.status_code == 422
    invalid = await api.post(
        "/v1/credentials/openai_compatible/test",
        json={
            "config": {"display_name": "bad", "base_url": "file:///etc/passwd"},
            "secret": KEY,
        },
    )
    assert invalid.status_code == 422
    missing = await api.delete("/v1/credentials/jira")
    assert missing.status_code == 404
    draft = await api.put(
        "/v1/credentials/openai_compatible/config",
        json={"config": {"display_name": "Draft", "base_url": "https://gateway.example/v1"}},
    )
    assert draft.status_code == 200
    assert (await api.delete("/v1/credentials/openai_compatible")).status_code == 204
    cleared = await api.get("/v1/credentials/openai_compatible/config")
    assert cleared.json()["config"] == {}


async def test_disabled_flag_and_reload_from_disk(
    api: httpx.AsyncClient,
    tmp_path: Path,
) -> None:
    saved = await api.put(
        "/v1/credentials/airtable/config",
        json={"config": {"base_id": "appABC123"}, "enabled": False},
    )
    assert saved.status_code == 200
    assert saved.json()["enabled"] is False
    listed = await api.get("/v1/credentials")
    airtable = next(row for row in listed.json()["credentials"] if row["id"] == "airtable")
    assert airtable["enabled"] is False
    edited = await api.put(
        "/v1/credentials/airtable/config",
        json={"config": {"table": "Initiatives"}},
    )
    assert edited.status_code == 200
    assert edited.json()["enabled"] is False
    assert edited.json()["config"]["base_id"] == "appABC123"
    store = UserCredentialStore(tmp_path, master_key=Fernet.generate_key())
    credentials.configure_credential_door(store, tmp_path / "user-provider-config.json")
    reloaded = await api.get("/v1/credentials/airtable/config")
    assert reloaded.json()["enabled"] is False
    assert reloaded.json()["config"]["base_id"] == "appABC123"


async def test_absent_principal_and_unconfigured_store(
    api: httpx.AsyncClient,
    tmp_path: Path,
) -> None:
    app = FastAPI()
    app.include_router(credentials.router, prefix="/v1")
    credentials.configure_credential_door(
        UserCredentialStore(tmp_path, master_key=Fernet.generate_key()),
        tmp_path / "other-config.json",
    )
    app.dependency_overrides[verify_api_key] = lambda: None
    async with _client(app) as http:
        denied = await http.get("/v1/credentials")
    assert denied.status_code == 401
    credentials.configure_credential_door(None, None)
    api.login("alice")  # type: ignore[attr-defined]
    down = await api.get("/v1/credentials")
    assert down.status_code == 503


async def test_empty_secret_and_unknown_provider_are_refused(api: httpx.AsyncClient) -> None:
    empty = await api.put("/v1/credentials/jira", json={"secret": "   "})
    assert empty.status_code in {400, 422}
    unknown = await api.put("/v1/credentials/no-such-provider", json={"secret": SECRET})
    assert unknown.status_code == 404
    catalog = await api.get("/v1/credentials/providers")
    assert catalog.status_code == 200
    ids = {row["id"] for row in catalog.json()["providers"]}
    assert "jira" in ids
    assert SECRET not in catalog.text


async def test_production_server_mounts_the_credential_list(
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
        listed = await http.get("/v1/credentials")
        assert listed.status_code == 200
        assert SECRET not in listed.text
        saved = await http.put("/v1/credentials/github", json={"secret": "ghp_example_token"})
        assert saved.status_code == 200
        assert "ghp_example_token" not in saved.text
        assert (tmp_path / "user_credentials.enc").is_file()


async def test_unreadable_config_starts_empty(tmp_path: Path) -> None:
    path = tmp_path / "user-provider-config.json"
    path.write_text("{", encoding="utf-8")
    store = UserCredentialStore(tmp_path, master_key=Fernet.generate_key())
    credentials.configure_credential_door(store, path)
    app = FastAPI()
    app.include_router(credentials.router, prefix="/v1")
    app.dependency_overrides[verify_api_key] = lambda: Principal(
        user_id="reader", roles=frozenset({"user"})
    )
    async with _client(app) as http:
        listed = await http.get("/v1/credentials")
    assert listed.status_code == 200
    credentials.configure_credential_door(None, None)


async def test_openai_config_validation_and_enabled_survive_later_edits(
    api: httpx.AsyncClient,
) -> None:
    missing_name = await api.put(
        "/v1/credentials/openai_compatible/config",
        json={"config": {"base_url": BASE}},
    )
    assert missing_name.status_code == 422
    long_name = await api.put(
        "/v1/credentials/openai_compatible/config",
        json={"config": {"display_name": "x" * 129, "base_url": BASE}},
    )
    assert long_name.status_code == 422
    saved = await api.put(
        "/v1/credentials/openai_compatible/config",
        json={
            "config": {"display_name": "Gateway", "base_url": BASE},
            "enabled": False,
        },
    )
    assert saved.status_code == 200
    credentials._CONFIG["alice:openai_compatible"]["organization"] = "o" * 257
    oversized = await api.post(
        "/v1/credentials/openai_compatible/test",
        json={"secret": KEY},
    )
    assert oversized.status_code == 422
    credentials._CONFIG["alice:openai_compatible"].pop("organization", None)
    edited = await api.put(
        "/v1/credentials/openai_compatible/config",
        json={"config": {"display_name": "Edited gateway", "base_url": BASE}},
    )
    assert edited.status_code == 200
    assert edited.json()["enabled"] is False
    with override_transport(_catalog()):
        rejected = await api.post(
            "/v1/credentials/openai_compatible/test",
            json={
                "config": {"display_name": "Edited gateway", "base_url": BASE},
                "secret": "wrong-key",
            },
        )
    assert rejected.status_code == 401
    assert "wrong-key" not in rejected.text

    def empty_catalog(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, json={"data": []})

    with override_transport(httpx.MockTransport(empty_catalog)):
        empty = await api.post(
            "/v1/credentials/openai_compatible/test",
            json={
                "config": {"display_name": "Edited gateway", "base_url": BASE},
                "secret": KEY,
            },
        )
    assert empty.status_code == 502


async def test_malformed_config_rows_and_store_failures(
    api: httpx.AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "user-provider-config.json"
    path.write_text('["not-an-object"]', encoding="utf-8")
    store = UserCredentialStore(tmp_path, master_key=Fernet.generate_key())
    credentials.configure_credential_door(store, path)
    listed = await api.get("/v1/credentials")
    assert listed.status_code == 200
    path.write_text(
        '{"alice:airtable": "nope", "alice:jira": {"jql": "project = X"}}', encoding="utf-8"
    )
    credentials.configure_credential_door(store, path)
    kept = await api.get("/v1/credentials/jira/config")
    assert kept.json()["config"]["jql"] == "project = X"

    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise CredentialStoreUnavailable("vault sealed")

    monkeypatch.setattr(UserCredentialStore, "list_providers_for_user", boom)
    assert (await api.get("/v1/credentials")).status_code == 503
    monkeypatch.setattr(UserCredentialStore, "delete_secret", boom)
    assert (await api.delete("/v1/credentials/jira")).status_code == 503
    monkeypatch.setattr(UserCredentialStore, "use_secret", boom)
    probed = await api.post(
        "/v1/credentials/openai_compatible/test",
        json={"config": {"display_name": "Gateway", "base_url": BASE}},
    )
    assert probed.status_code == 503


async def test_config_persist_failure_rolls_back(
    api: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom() -> None:
        raise OSError("disk full")

    monkeypatch.setattr(credentials, "_persist_config", boom)
    with pytest.raises(OSError, match="disk full"):
        await api.put(
            "/v1/credentials/airtable/config",
            json={"config": {"base_id": "appABC123"}},
        )
    read = await api.get("/v1/credentials/airtable/config")
    assert read.json()["config"] == {}
    monkeypatch.undo()
    saved = await api.put(
        "/v1/credentials/airtable/config",
        json={"config": {"base_id": "appABC123"}},
    )
    assert saved.status_code == 200
    monkeypatch.setattr(credentials, "_persist_config", boom)
    with pytest.raises(OSError, match="disk full"):
        await api.delete("/v1/credentials/airtable")
    kept = await api.get("/v1/credentials/airtable/config")
    assert kept.json()["config"]["base_id"] == "appABC123"


async def test_config_write_without_a_path_is_refused(
    api: httpx.AsyncClient,
    tmp_path: Path,
) -> None:
    store = UserCredentialStore(tmp_path, master_key=Fernet.generate_key())
    credentials.configure_credential_door(store, None)
    with pytest.raises(OSError, match="not configured"):
        await api.put(
            "/v1/credentials/airtable/config",
            json={"config": {"base_id": "appABC123"}},
        )
    credentials.configure_credential_door(store, tmp_path / "user-provider-config.json")


async def test_store_write_failure_is_unavailable(
    api: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise CredentialStoreUnavailable("vault sealed")

    monkeypatch.setattr(UserCredentialStore, "set_secret", boom)
    failed = await api.put("/v1/credentials/jira", json={"secret": SECRET})
    assert failed.status_code == 503
    assert SECRET not in failed.text


async def test_user_supplied_endpoint_stays_off_the_outbound_allowlist(
    api: httpx.AsyncClient,
) -> None:
    from maistro.security.outbound import current_outbound_policy, reset_outbound_policy

    reset_outbound_policy()
    loopback = "http://127.0.0.1:9"
    saved = await api.put(
        "/v1/credentials/openai_compatible/config",
        json={"config": {"display_name": "Local", "base_url": loopback}},
    )
    assert saved.status_code == 200
    assert current_outbound_policy().allows(loopback) is False
    probed = await api.post(
        "/v1/credentials/openai_compatible/test",
        json={
            "config": {"display_name": "Local", "base_url": loopback},
            "secret": KEY,
        },
    )
    assert probed.status_code == 422
    assert current_outbound_policy().allows(loopback) is False


def test_unreadable_config_log_omits_file_contents(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    path = tmp_path / "user-provider-config.json"
    leaked = "sk-live-should-not-be-logged"
    path.write_text('{"alice:jira": {"token": "' + leaked + '"', encoding="utf-8")
    store = UserCredentialStore(tmp_path, master_key=Fernet.generate_key())
    with caplog.at_level(logging.WARNING, logger="maistro_server.credentials"):
        credentials.configure_credential_door(store, path)
    assert leaked not in caplog.text
    assert "saved provider config could not be read" in caplog.text
    credentials.configure_credential_door(None, None)
