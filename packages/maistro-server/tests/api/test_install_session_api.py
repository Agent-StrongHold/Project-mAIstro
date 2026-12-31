"""Install-session reads and merges on maistro-server (H-54)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from maistro.identity import Principal
from maistro_server.api import install
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def api() -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    app.include_router(install.router, prefix="/v1")

    def login(*roles: str) -> None:
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id="admin", roles=frozenset(roles or ("admin", "user"))
        )

    async with _client(app) as http:
        http.login = login  # type: ignore[attr-defined]
        login("admin", "user")
        yield http


async def test_admin_reads_defaults_and_merges_partial_answers(api: httpx.AsyncClient) -> None:
    template = await api.get("/v1/install/session")
    assert template.status_code == 200
    body = template.json()
    assert body["kind"] == "maistro_install_session_template"
    assert "defaults" in body
    assert "secrets_policy" in body

    merged = await api.post(
        "/v1/install/session",
        json={"features": ["server"], "llm_gateway": "direct"},
    )
    assert merged.status_code == 200
    session = merged.json()
    assert session["kind"] == "maistro_install_session"
    assert session["answers"]["llm_gateway"] == "direct"
    assert "server" in session["answers"]["features"]


async def test_unknown_answer_key_is_refused_by_name(api: httpx.AsyncClient) -> None:
    refused = await api.post(
        "/v1/install/session",
        json={"schema_version": "1", "sandbox_profle": "developer"},
    )
    assert refused.status_code == 422
    assert "sandbox_profle" in refused.json()["detail"]
    accepted = await api.post(
        "/v1/install/session",
        json={"schema_version": "1", "sandbox_profile": "developer"},
    )
    assert accepted.status_code == 200
    assert accepted.json()["answers"]["sandbox_profile"] == "developer"


async def test_secret_answer_key_is_refused(api: httpx.AsyncClient) -> None:
    refused = await api.post("/v1/install/session", json={"api_key": "sk-test"})
    assert refused.status_code == 422
    assert "api_key" in refused.json()["detail"]
    assert "sk-test" not in refused.text


async def test_non_admin_cannot_merge_and_missing_auth_is_refused(api: httpx.AsyncClient) -> None:
    api.login("user")  # type: ignore[attr-defined]
    readable = await api.get("/v1/install/session")
    assert readable.status_code == 200
    denied = await api.post("/v1/install/session", json={"llm_gateway": "direct"})
    assert denied.status_code == 403

    app = FastAPI()
    app.include_router(install.router, prefix="/v1")
    app.dependency_overrides[verify_api_key] = lambda: None
    async with _client(app) as anonymous:
        missing = await anonymous.get("/v1/install/session")
    assert missing.status_code == 401


async def test_missing_bootstrap_answers_503(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _absent() -> tuple[object, object]:
        raise ImportError("maistro_bootstrap")

    monkeypatch.setattr(install, "_load_bootstrap", _absent)
    missing = await api.get("/v1/install/session")
    assert missing.status_code == 503
    assert missing.json()["detail"] == "maistro-bootstrap not available"
    refused = await api.post("/v1/install/session", json={"llm_gateway": "direct"})
    assert refused.status_code == 503


async def test_non_object_bootstrap_payload_answers_503(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(install, "_load_bootstrap", lambda: (lambda partial=None: ["nope"], str))
    missing = await api.get("/v1/install/session")
    assert missing.status_code == 503
    refused = await api.post("/v1/install/session", json={"llm_gateway": "direct"})
    assert refused.status_code == 503
