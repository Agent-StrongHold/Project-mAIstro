"""Durable audit read, export, retention, and append on maistro-server (H-44)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import datetime

import httpx
import pytest
from fastapi import FastAPI

from maistro.identity import Principal
from maistro.security.sentinel.audit import InMemoryAuditLog
from maistro.types.security import AuditEntry
from maistro_server.api import audit as audit_api
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def api() -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    app.include_router(audit_api.router, prefix="/v1")
    app.include_router(audit_api.settings_router, prefix="/v1")
    audit_api.configure_audit_door(InMemoryAuditLog())

    def login(user: str, *roles: str) -> None:
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id=user, roles=frozenset(roles)
        )

    async with _client(app) as http:
        http.login = login  # type: ignore[attr-defined]
        login("admin", "admin")
        yield http
    audit_api.configure_audit_door(None)


async def test_append_then_list_returns_the_stamped_entry(api: httpx.AsyncClient) -> None:
    created = await api.post(
        "/v1/audit",
        json={"action": "settings_update", "boundary": "settings", "detail": "theme"},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["user_id"] == "admin"
    assert body["action"] == "settings_update"
    assert body["boundary"] == "settings"
    listed = await api.get("/v1/audit")
    assert listed.status_code == 200
    assert listed.json()["entries"][0]["id"] == body["id"]
    assert listed.json()["entries"][0]["user_id"] == "admin"


async def test_caller_cannot_forge_the_audit_actor(api: httpx.AsyncClient) -> None:
    refused = await api.post(
        "/v1/audit",
        json={"action": "login", "user_id": "someone-else"},
    )
    assert refused.status_code == 422
    listed = await api.get("/v1/audit")
    assert listed.json()["entries"] == []


async def test_pages_are_bounded_and_cursor_continues(api: httpx.AsyncClient) -> None:
    for index in range(3):
        created = await api.post("/v1/audit", json={"action": f"step-{index}"})
        assert created.status_code == 201
    first = await api.get("/v1/audit", params={"limit": 2})
    assert first.status_code == 200
    assert len(first.json()["entries"]) == 2
    assert first.json()["next_cursor"]
    second = await api.get(
        "/v1/audit",
        params={"limit": 2, "cursor": first.json()["next_cursor"]},
    )
    assert len(second.json()["entries"]) == 1
    assert second.json()["next_cursor"] is None
    ids = [row["id"] for row in first.json()["entries"] + second.json()["entries"]]
    assert len(set(ids)) == 3


async def test_malformed_cursor_is_400(api: httpx.AsyncClient) -> None:
    refused = await api.get("/v1/audit", params={"cursor": "not-a-cursor"})
    assert refused.status_code == 400


async def test_export_streams_ndjson(api: httpx.AsyncClient) -> None:
    await api.post("/v1/audit", json={"action": "export-me", "boundary": "settings"})
    exported = await api.get("/v1/audit/export")
    assert exported.status_code == 200
    assert "ndjson" in exported.headers["content-type"]
    lines = [line for line in exported.text.splitlines() if line]
    assert len(lines) == 1
    assert "export-me" in lines[0]


async def test_retention_names_the_bounds_and_durability(api: httpx.AsyncClient) -> None:
    retention = await api.get("/v1/audit/retention")
    assert retention.status_code == 200
    body = retention.json()
    assert body["default_page_size"] == 50
    assert body["max_page_size"] == 200
    assert body["export_max_entries"] == 10_000
    assert body["corpus_purge"] == "none"
    assert body["durable"] is False


async def test_settings_audit_reads_the_same_store(api: httpx.AsyncClient) -> None:
    await api.post("/v1/audit", json={"action": "save", "boundary": "settings_update"})
    await api.post("/v1/audit", json={"action": "login", "boundary": "auth"})
    trail = await api.get("/v1/settings/audit")
    assert trail.status_code == 200
    assert [row["boundary"] for row in trail.json()] == ["settings_update"]
    await api.post("/v1/audit", json={"action": "reload", "boundary": "settings_reload"})
    capped = await api.get("/v1/settings/audit", params={"limit": 1})
    assert len(capped.json()) == 1


async def test_non_admin_cannot_read_or_append(api: httpx.AsyncClient) -> None:
    api.login("user", "user")  # type: ignore[attr-defined]
    assert (await api.get("/v1/audit")).status_code == 403
    assert (await api.get("/v1/audit/export")).status_code == 403
    assert (await api.post("/v1/audit", json={"action": "login"})).status_code == 403
    assert (await api.get("/v1/settings/audit")).status_code == 403


async def test_anonymous_audit_read_is_401(api: httpx.AsyncClient) -> None:
    app = api._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[verify_api_key] = lambda: None
    assert (await api.get("/v1/audit")).status_code == 401


async def test_unconfigured_door_is_503(api: httpx.AsyncClient) -> None:
    audit_api.configure_audit_door(None)
    assert (await api.get("/v1/audit")).status_code == 503


async def test_failed_append_is_503(api: httpx.AsyncClient) -> None:
    class BrokenLog(InMemoryAuditLog):
        async def log(self, entry: object) -> None:
            raise OSError("audit store unavailable")

    audit_api.configure_audit_door(BrokenLog())
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.post("/v1/audit", json={"action": "login"})
    assert failed.status_code == 503
    listed = await api.get("/v1/audit")
    assert listed.json()["entries"] == []


async def test_export_and_settings_audit_walk_more_than_one_page(
    api: httpx.AsyncClient,
) -> None:
    for index in range(201):
        created = await api.post(
            "/v1/audit",
            json={"action": f"settings-{index}", "boundary": "settings_update"},
        )
        assert created.status_code == 201
    exported = await api.get("/v1/audit/export", params={"boundary": "settings_update"})
    assert len([line for line in exported.text.splitlines() if line]) == 201
    trail = await api.get("/v1/settings/audit", params={"limit": 1000})
    assert len(trail.json()) == 201


async def test_append_returns_its_own_row_when_another_write_lands_first(
    api: httpx.AsyncClient,
) -> None:
    store = InMemoryAuditLog()

    class RacingLog(InMemoryAuditLog):
        async def log(self, entry: AuditEntry) -> None:
            await store.log(entry)
            await store.log(
                AuditEntry(
                    boundary=entry.boundary,
                    user_id=entry.user_id,
                    principal_id=entry.principal_id,
                    action="interloper",
                    detail="other request",
                )
            )

        async def get_page(self, **kwargs: object) -> object:
            return await store.get_page(**kwargs)  # type: ignore[arg-type]

    audit_api.configure_audit_door(RacingLog())
    created = await api.post(
        "/v1/audit",
        json={"action": "mine", "boundary": "operator", "detail": "this write"},
    )
    assert created.status_code == 201
    assert created.json()["action"] == "mine"
    assert created.json()["detail"] == "this write"


async def test_settings_audit_reads_existing_settings_boundaries(
    api: httpx.AsyncClient,
) -> None:
    store = InMemoryAuditLog()
    audit_api.configure_audit_door(store)
    await store.log(
        AuditEntry(boundary="settings_update", user_id="system", action="settings_update")
    )
    await store.log(
        AuditEntry(
            boundary="profile_preference_set",
            user_id="system",
            action="profile_preference_set",
        )
    )
    await store.log(AuditEntry(boundary="unrelated", user_id="system", action="login"))
    trail = await api.get("/v1/settings/audit")
    assert trail.status_code == 200
    assert {row["boundary"] for row in trail.json()} == {
        "settings_update",
        "profile_preference_set",
    }


async def test_reads_and_export_keep_verification_evidence(api: httpx.AsyncClient) -> None:
    created = await api.post("/v1/audit", json={"action": "prove", "detail": "keep"})
    assert created.status_code == 201
    body = created.json()
    assert body["signing_key_id"]
    assert body["proof_type"]
    assert body["principal_id"] == "admin"
    listed = await api.get("/v1/audit")
    row = listed.json()["entries"][0]
    assert row["signing_key_id"] == body["signing_key_id"]
    exported = await api.get("/v1/audit/export")
    exported_row = json.loads(exported.text.splitlines()[0])
    store = audit_api._AUDIT_LOG
    rebuilt = AuditEntry(
        timestamp=datetime.fromisoformat(exported_row["timestamp"]),
        boundary=exported_row["boundary"],
        user_id=exported_row["user_id"],
        org_id=exported_row["org_id"],
        team_id=exported_row["team_id"],
        agent_id=exported_row["agent_id"],
        tool_name=exported_row["tool_name"],
        action=exported_row["action"],
        principal_id=exported_row["principal_id"],
        detail=exported_row["detail"],
        verdict=exported_row["verdict"],
        trace_id=exported_row["trace_id"],
        request_id=exported_row["request_id"],
        policy_snapshot=exported_row["policy_snapshot"],
        payload=exported_row["payload"],
        inputs_hash=exported_row["inputs_hash"],
        signature=exported_row["signature"],
        signing_key_id=exported_row["signing_key_id"],
        proof_type=exported_row["proof_type"],
    )
    assert store.verify(rebuilt) is True


async def test_list_keeps_a_sentinel_integrity_envelope(api: httpx.AsyncClient) -> None:
    from maistro.persistence.audit_pages import AuditPage
    from maistro.security.integrity_types import DecisionSignature

    class ProofLog(InMemoryAuditLog):
        async def get_page(self, **kwargs: object) -> AuditPage:
            return AuditPage(
                [
                    (
                        7,
                        AuditEntry(
                            boundary="operator",
                            user_id="admin",
                            action="prove",
                            integrity=DecisionSignature(
                                key_id="k1",
                                algorithm="ed25519",
                                signature="sig",
                                public_key="pub",
                            ),
                        ),
                    )
                ],
                None,
            )

    audit_api.configure_audit_door(ProofLog())
    listed = await api.get("/v1/audit")
    assert listed.json()["entries"][0]["integrity"] == {
        "key_id": "k1",
        "algorithm": "ed25519",
        "signature": "sig",
        "public_key": "pub",
    }


async def test_append_is_503_when_confirmation_pages_run_out(
    api: httpx.AsyncClient,
) -> None:
    from maistro.persistence.audit_pages import AuditPage

    class EndlessLog(InMemoryAuditLog):
        async def log(self, entry: AuditEntry) -> None:
            return None

        async def get_page(self, **kwargs: object) -> AuditPage:
            return AuditPage(
                [(1, AuditEntry(boundary="operator", user_id="admin", request_id="other"))],
                "bmV4dA",
            )

    audit_api.configure_audit_door(EndlessLog())
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.post("/v1/audit", json={"action": "mine"})
    assert failed.status_code == 503


async def test_settings_audit_stops_at_the_requested_limit(api: httpx.AsyncClient) -> None:
    await api.post("/v1/audit", json={"action": "one", "boundary": "settings_update"})
    await api.post("/v1/audit", json={"action": "two", "boundary": "settings_update"})
    trail = await api.get("/v1/settings/audit", params={"limit": 1})
    assert len(trail.json()) == 1


async def test_append_confirmation_walks_past_a_newer_page(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audit_api, "MAX_PAGE_SIZE", 1)
    store = InMemoryAuditLog()

    class RacingLog(InMemoryAuditLog):
        async def log(self, entry: AuditEntry) -> None:
            await store.log(entry)
            await store.log(
                AuditEntry(
                    boundary=entry.boundary,
                    user_id=entry.user_id,
                    action="interloper",
                )
            )

        async def get_page(self, **kwargs: object) -> object:
            return await store.get_page(**kwargs)  # type: ignore[arg-type]

    audit_api.configure_audit_door(RacingLog())
    created = await api.post("/v1/audit", json={"action": "mine", "detail": "this write"})
    assert created.status_code == 201
    assert created.json()["action"] == "mine"


async def test_export_stops_at_the_declared_cap(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audit_api, "EXPORT_MAX_ENTRIES", 1)
    await api.post("/v1/audit", json={"action": "one"})
    await api.post("/v1/audit", json={"action": "two"})
    exported = await api.get("/v1/audit/export")
    assert len([line for line in exported.text.splitlines() if line]) == 1


async def test_append_is_503_when_the_store_returns_no_row(api: httpx.AsyncClient) -> None:
    class SilentLog(InMemoryAuditLog):
        async def get_page(self, **kwargs: object) -> object:
            from maistro.persistence.audit_pages import AuditPage

            return AuditPage([], None)

    audit_api.configure_audit_door(SilentLog())
    app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as raw:
        failed = await raw.post("/v1/audit", json={"action": "login"})
    assert failed.status_code == 503


async def test_retention_reports_a_durable_store(api: httpx.AsyncClient) -> None:
    class DurableLog(InMemoryAuditLog):
        async def ensure_schema(self) -> None:
            return None

    audit_api.configure_audit_door(DurableLog())
    retention = await api.get("/v1/audit/retention")
    assert retention.json()["durable"] is True


async def test_blank_principal_is_refused(api: httpx.AsyncClient) -> None:
    app = api._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[verify_api_key] = lambda: Principal(
        user_id="", roles=frozenset({"admin"})
    )
    assert (await api.get("/v1/audit")).status_code == 401


async def test_production_server_mounts_the_audit_door(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maistro_server.main import app, lifespan

    monkeypatch.setenv("ROUTER_API_KEY", "test-router-key")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for key in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    async with _client(app) as http, lifespan(app):
        listed = await http.get("/v1/audit")
        retention = await http.get("/v1/audit/retention")
    assert listed.status_code in {200, 401, 403}
    assert retention.status_code in {200, 401, 403}
