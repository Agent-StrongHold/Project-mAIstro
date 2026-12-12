"""Route-seam dormancy gate regressions for the Turing cognitive surface (#54).

The #54 owner ruling of 2026-12-01 (full dormancy, Option B) disables the
Turing chat/execution surface until the M5 future-cognitive-runtime ADR is
accepted, and requires the disable to be enforced at the seam — not merely in
the UI or by omitting the deployment. These tests drive the real application
over HTTP through both postures without mocking the gate itself: the only
inputs flipped are the operator environment variables the real config module
reads.

While dormant (the default): the execution-bearing routes refuse fail-closed
with a response that names dormancy — chat execution, the producer publishing
lane (the reflection/blog/curiosity/emotion seam), and admin self-model
mutation — while the health probes, the auth lane, and every state read keep
serving. With the gate explicitly enabled, the pre-gate behaviour is
unchanged; the one monkeypatch used there stubs the LLM provider seam (the
bridge ships no client), never the gate.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from maistro.runs.model import RunStatus

pytestmark = [pytest.mark.contract("behavioral")]


def _await(coro: Any) -> Any:
    return asyncio.run(coro)


def _assert_dormant_refusal(response: Any) -> None:
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert "dormant" in detail.lower()
    assert "#54" in detail


def test_chat_refuses_fail_closed_while_dormant(authed_client, monkeypatch):
    monkeypatch.delenv("TURING_COGNITION_ENABLED", raising=False)

    provider_called = False

    async def provider(*_args: Any, **_kwargs: Any) -> str:
        nonlocal provider_called
        provider_called = True
        return "must not run"

    from ..state import get_state

    monkeypatch.setattr(get_state().provider, "acomplete", provider, raising=True)

    response = authed_client.post("/v1/chat", json={"message": "hello"})

    _assert_dormant_refusal(response)
    # The refusal happened at the seam: no provider call, no canonical Run
    # admitted, no Workspace materialized for the caller.
    assert provider_called is False
    from ..execution import get_execution_plane

    plane = get_execution_plane()
    assert plane.retained == 0
    assert _await(plane.workspace_store.list_for_user("user")) == []


def test_feed_publish_refuses_fail_closed_while_dormant(
    turing_service_client, authed_client, monkeypatch
):
    monkeypatch.delenv("TURING_COGNITION_ENABLED", raising=False)

    # Valid producer credentials (the Turing-internal service key) must not
    # bypass the seam: the publish lane is the producers' cognitive output.
    response = turing_service_client.post(
        "/v1/feed", json={"kind": "reflection", "title": "t", "body": "b"}
    )

    _assert_dormant_refusal(response)
    # Nothing was published, and the read surface still answers while dormant.
    listed = authed_client.get("/v1/feed")
    assert listed.status_code == 200
    assert listed.json()["total"] == 0


def test_admin_self_model_mutations_refuse_fail_closed_while_dormant(admin_client, monkeypatch):
    monkeypatch.delenv("TURING_COGNITION_ENABLED", raising=False)

    before = admin_client.get("/v1/admin/self-model")
    assert before.status_code == 200
    baseline = before.json()["mood"]

    mood = admin_client.patch("/v1/admin/mood", json={"valence": 0.9, "arousal": 0.9})
    _assert_dormant_refusal(mood)
    facet = admin_client.patch("/v1/admin/facet", json={"facet_id": "creativity", "score": 4.5})
    _assert_dormant_refusal(facet)

    after = admin_client.get("/v1/admin/self-model").json()["mood"]
    assert after == baseline


def test_probes_auth_and_reads_served_while_dormant(
    client, authed_client, admin_client, monkeypatch
):
    monkeypatch.delenv("TURING_COGNITION_ENABLED", raising=False)

    assert client.get("/health").status_code == 200
    # /health/ready is served while dormant — it is not a dormancy-gated
    # route. Its 200/503 is decided solely by the readiness predicate
    # (whether a governed Turing service identity is usable), so pin the
    # predicate's input through its own seam — app.state.
    # turing_service_registry, the exact attribute ready() reads — instead
    # of trusting whatever registry state earlier tests or the host
    # environment left behind. Starlette's State is a dict-backed store
    # (attribute writes ARE key writes into its _state dict), so the seam
    # is driven with plain assignment plus an explicit save/restore of the
    # exact prior shape: monkeypatch.setattr cannot restore State
    # attributes — under the locked pytest it records their old value from
    # the instance __dict__ (always absent for State), so its teardown
    # deletes instead of restoring and can abort before restoring the
    # environment. Assignment creates the key if absent; the finally block
    # restores the prior value, or removes the key when there was none. A
    # real registry built through the real config scopes serves 200; a
    # degenerate one answers 503 with the readiness payload, never the
    # dormancy refusal.
    from maistro.auth import ServiceKeyRegistry

    from ..config import TURING_SERVICE_NAME, canonical_turing_scopes
    from ..main import app

    governed = ServiceKeyRegistry()
    governed.load_dict(
        {
            TURING_SERVICE_NAME: {
                "key": "deterministic-readiness-key",
                "scopes": sorted(s.value for s in canonical_turing_scopes()),
            }
        }
    )
    original = getattr(app.state, "turing_service_registry", None)
    try:
        app.state.turing_service_registry = governed
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        ready_body = ready.json()
        assert ready_body["status"] == "ok"
        assert ready_body["service_identity"] == TURING_SERVICE_NAME

        app.state.turing_service_registry = ServiceKeyRegistry()
        unready = client.get("/health/ready")
    finally:
        if original is None:
            del app.state.turing_service_registry
        else:
            app.state.turing_service_registry = original
    assert unready.status_code == 503
    unready_body = unready.json()
    assert unready_body["status"] == "unavailable"
    assert "not configured" in unready_body["reason"]
    assert "dormant" not in unready.text.lower()
    assert "#54" not in unready.text

    whoami = authed_client.get("/v1/auth/whoami")
    assert whoami.status_code == 200
    assert whoami.json()["authenticated"] is True

    snapshot = authed_client.get("/v1/state/snapshot")
    assert snapshot.status_code == 200
    body = snapshot.json()
    assert "mood" in body and "personality" in body and "drives" in body

    feed = authed_client.get("/v1/feed")
    assert feed.status_code == 200
    assert feed.json()["total"] == 0

    assert admin_client.get("/v1/admin/self-model").status_code == 200


def test_chat_serves_when_cognition_explicitly_enabled(authed_client, monkeypatch):
    monkeypatch.setenv("TURING_COGNITION_ENABLED", "1")

    from ..state import get_state

    async def provider(*_args: Any, **_kwargs: Any) -> str:
        return "hello from turing"

    # The provider seam is stubbed (the dev bridge has no LLM client); the
    # dormancy gate under test stays entirely real.
    monkeypatch.setattr(get_state().provider, "acomplete", provider, raising=True)

    response = authed_client.post("/v1/chat", json={"message": "hey"})
    assert response.status_code == 200
    body = response.json()
    assert body["reply"] == "hello from turing"
    assert body["session_id"]
    assert body["run_id"]

    from ..execution import get_execution_plane

    run = _await(get_execution_plane().run_store.get_run(body["run_id"]))
    assert run is not None
    assert run.status is RunStatus.COMPLETED


def test_producer_and_admin_mutations_serve_when_cognition_explicitly_enabled(
    turing_service_client, admin_client, monkeypatch
):
    monkeypatch.setenv("TURING_COGNITION_ENABLED", "1")

    published = turing_service_client.post(
        "/v1/feed", json={"kind": "blog", "title": "First post", "body": "hello world"}
    )
    assert published.status_code == 201

    patched = admin_client.patch("/v1/admin/mood", json={"valence": 0.9})
    assert patched.status_code == 200
    assert patched.json()["valence"] == 0.9


def test_dormancy_gate_fails_closed_on_non_affirmative_values(authed_client, monkeypatch):
    for value in ("", "0", "yes", "on"):
        monkeypatch.setenv("TURING_COGNITION_ENABLED", value)
        response = authed_client.post("/v1/chat", json={"message": "hello"})
        _assert_dormant_refusal(response)


def test_cognition_enabled_config_default_off(monkeypatch):
    from ..config import cognition_enabled

    monkeypatch.delenv("TURING_COGNITION_ENABLED", raising=False)
    assert cognition_enabled() is False
    monkeypatch.setenv("TURING_COGNITION_ENABLED", "1")
    assert cognition_enabled() is True
    monkeypatch.setenv("TURING_COGNITION_ENABLED", "true")
    assert cognition_enabled() is True
    monkeypatch.setenv("TURING_COGNITION_ENABLED", "0")
    assert cognition_enabled() is False
