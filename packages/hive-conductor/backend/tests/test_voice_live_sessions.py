"""The latching hands-free live voice session authority answers only what it
can establish, releases on every terminal event, and never leaks across
users, Workspaces or Projects (#2810).

The mode is a *credential and lifecycle* authority, not a second execution
path: spoken turns run through the canonical chat admission exactly like
typed ones. What must hold here is everything #2810's control plate depends
on — unset means closed, consent is affirmative, credentials are scoped and
expiring, release is audited, and the same 404 covers a missing session and
a foreign one.
"""

from __future__ import annotations

import pathlib
import sys
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

import stores  # noqa: E402
from main import app  # noqa: E402
from services import conversation_sessions, voice_live, workspace_authority  # noqa: E402

# ADR-121226-9f2e declares `contracts: [behavioral]`, and ADR-032's cross-check
# (`scripts/check-contract-markers.py`) requires the claim to name a test that
# carries the marker. This module exercises the wire behaviour of the live
# session authority — consent, credentials, release, telemetry — against the
# real routes, which is the behavioural half of what the ADR claims.
pytestmark = [pytest.mark.contract("behavioral")]

BOB_ID = "user-bob-2810"
BOB_USERNAME = "bob-2810"
BOB_PASSWORD = "bob-password-2810"

MANIFEST = "/v1/voice/live/manifest"
START = "/v1/voice/live/sessions"
REPORT = "/v1/voice/live/report"


def _run(coro: Any) -> Any:
    import asyncio

    return asyncio.run(coro)


def _session_path(live_id: str) -> str:
    return f"/v1/voice/live/sessions/{live_id}"


class FakeNativeProvider:
    """A native-duplex provider double: deterministic, never touches a network."""

    name = "fake-native"
    kind = "native-duplex"
    display_name = "Fake native duplex"
    endpoint = "wss://fake.example/v1/realtime"
    model = "fake-realtime-1"
    supports_barge_in = True
    destination = "Fake: mic audio streams to the fake endpoint."
    retention = "Fake retention statement."
    transcript_policy = "Fake transcript policy."
    metering = "Fake metering."

    def __init__(self) -> None:
        self.issued = 0
        self.fail = False

    async def create_ephemeral_session(self) -> voice_live.ProviderEphemeral:
        if self.fail:
            raise voice_live.ProviderFailure("provider refused (fake)")
        self.issued += 1
        return voice_live.ProviderEphemeral(
            credential=f"ephemeral-{self.issued}-not-a-real-credential",
            expires_at=None,
            endpoint=self.endpoint,
        )


@pytest.fixture(autouse=True)
def _clear_live():
    voice_live.reset_for_tests()
    yield
    voice_live.reset_for_tests()


@pytest.fixture(autouse=True)
def _empty_chat_store():
    for key in list(stores.chat_sessions.keys()):
        stores.chat_sessions.pop(key, None)
    conversation_sessions.reset_for_tests()
    yield
    for key in list(stores.chat_sessions.keys()):
        stores.chat_sessions.pop(key, None)
    conversation_sessions.reset_for_tests()


@pytest.fixture
def provider() -> FakeNativeProvider:
    return FakeNativeProvider()


@pytest.fixture
def registered(provider: FakeNativeProvider, monkeypatch: pytest.MonkeyPatch) -> FakeNativeProvider:
    monkeypatch.setattr(voice_live, "registered_provider", lambda: provider)
    return provider


@pytest.fixture
def bob() -> Any:
    from maistro.security.passwords import hash_password

    stores.users[BOB_ID] = stores.users._model_class(
        id=BOB_ID,
        username=BOB_USERNAME,
        password_hash=hash_password(BOB_PASSWORD),
        role="user",
        is_active=True,
        permissions=[],
        created_at=datetime.now(UTC),
    )
    client = TestClient(app)
    response = client.post(
        "/v1/auth/login", json={"username": BOB_USERNAME, "password": BOB_PASSWORD}
    )
    assert response.status_code == 200, response.text
    yield client
    stores.users.pop(BOB_ID, None)


def _workspace_for(user_id: str, name: str = "live ws") -> str:
    view = _run(
        workspace_authority.create_workspace(
            creator_user_id=user_id,
            name=name,
            persona_template_id="personal",
            checklist=[],
            theme_id="default",
            voice_tone_override=None,
        )
    )
    return view.id


def _chat_session(client: Any, workspace_id: str, title: str = "live chat") -> str:
    response = client.post("/v1/chat/sessions", json={"title": title, "workspace_id": workspace_id})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _full_consent(provider_name: str) -> dict[str, Any]:
    return {
        "provider": provider_name,
        "acknowledges_destination": True,
        "acknowledges_retention": True,
        "acknowledges_transcript_policy": True,
        "acknowledges_metering": True,
    }


def _start(
    client: Any,
    *,
    workspace_id: str,
    chat_session_id: str,
    provider_name: str = FakeNativeProvider.name,
    project_id: str | None = None,
    consent: dict[str, Any] | None = None,
) -> Any:
    body: dict[str, Any] = {
        "workspace_id": workspace_id,
        "chat_session_id": chat_session_id,
        "consent": consent if consent is not None else _full_consent(provider_name),
    }
    if project_id is not None:
        body["project_id"] = project_id
    return client.post(START, json=body)


class TestUnsetMeansClosed:
    def test_manifest_is_a_409_that_names_the_mode(self, authed_client: Any) -> None:
        response = authed_client.get(MANIFEST)
        assert response.status_code == 409
        assert "not configured" in response.json()["detail"]
        assert "native audio" in response.json()["detail"]

    def test_start_is_409_without_a_registered_provider(self, authed_client: Any) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        response = _start(authed_client, workspace_id=ws, chat_session_id=chat)
        assert response.status_code == 409
        assert "not configured" in response.json()["detail"]

    def test_a_half_configured_adapter_is_still_closed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Base URL + model without a resolvable key must read unavailable."""
        from config import get_settings

        monkeypatch.setenv("VOICE_LIVE_PROVIDER", "openai-realtime")
        monkeypatch.setenv("VOICE_LIVE_PROVIDER_BASE_URL", "https://realtime.example")
        monkeypatch.setenv("VOICE_LIVE_PROVIDER_MODEL", "realtime-model")
        monkeypatch.delenv("VOICE_LIVE_PROVIDER_API_KEY", raising=False)
        get_settings.cache_clear()
        try:
            assert voice_live.registered_provider() is None
        finally:
            get_settings.cache_clear()


class TestConsentIsAffirmative:
    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("provider", "wrong-provider"),
            ("acknowledges_destination", False),
            ("acknowledges_retention", False),
            ("acknowledges_transcript_policy", False),
            ("acknowledges_metering", False),
        ],
    )
    def test_any_missing_acknowledgment_is_a_refusal(
        self,
        authed_client: Any,
        registered: FakeNativeProvider,
        field: str,
        value: Any,
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        consent = _full_consent(registered.name)
        consent[field] = value
        response = _start(authed_client, workspace_id=ws, chat_session_id=chat, consent=consent)
        assert response.status_code == 422

    def test_the_manifest_carries_the_consent_sheet_copy(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        response = authed_client.get(MANIFEST)
        assert response.status_code == 200
        body = response.json()
        assert body["provider"] == registered.name
        consent = body["consent"]
        for field in ("destination", "retention", "transcript_policy", "metering"):
            assert consent[field] == getattr(registered, field)


class TestIssuedCredentialsAreScopedAndExpiring:
    def test_start_returns_both_credentials_exactly_once(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        response = _start(authed_client, workspace_id=ws, chat_session_id=chat)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "connecting"
        assert body["provider"]["endpoint"] == registered.endpoint
        # The ephemeral credential is provider-scoped, not the deployment's key.
        assert body["provider"]["credential"].startswith("ephemeral-")
        assert "expires_at" in body
        assert body["remaining_seconds"] > 0

    def test_the_control_token_is_stored_only_as_a_hash(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        body = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()
        token = body["control_token"]
        row = voice_live._LIVE[body["live_session_id"]]
        assert row.credential_hash is not None
        assert token not in str(row.credential_hash)
        assert token not in str(voice_live._LIVE)
        # The provider credential is never persisted either.
        assert body["provider"]["credential"] not in str(voice_live._LIVE)

    def test_the_control_token_is_proof_of_possession_when_presented(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        """Authentication stays with the middleware; the token binds the call.

        A token-only path is deliberately NOT available — `AuthMiddleware`
        owns authentication, and teaching it a second credential kind for
        one route would be a new authorization path. What the issued token
        adds is binding: a request that presents a Bearer token must present
        the one minted for *this* live session, or it is refused.
        """
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        body = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()
        live_id = body["live_session_id"]
        token = body["control_token"]
        got = authed_client.get(
            _session_path(live_id), headers={"Authorization": f"Bearer {token}"}
        )
        assert got.status_code == 200
        assert got.json()["live_session_id"] == live_id
        ended = authed_client.delete(
            _session_path(live_id), headers={"Authorization": f"Bearer {token}"}
        )
        assert ended.status_code == 204

    def test_a_wrong_control_token_is_rejected_not_forgiven(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        live_id = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()[
            "live_session_id"
        ]
        response = authed_client.get(
            _session_path(live_id), headers={"Authorization": "Bearer not-the-token"}
        )
        assert response.status_code == 401

    def test_a_second_start_while_latched_is_refused_until_end(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        first = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()
        # A double click must not silently rotate the latched credential.
        again = _start(authed_client, workspace_id=ws, chat_session_id=chat)
        assert again.status_code == 409
        assert "already latched" in again.json()["detail"]
        # Deliberate restart only: End, then start again.
        assert authed_client.delete(_session_path(first["live_session_id"])).status_code == 204
        assert _start(authed_client, workspace_id=ws, chat_session_id=chat).status_code == 200

    def test_a_reload_sweeps_a_stale_reservation_instead_of_409_forever(
        self,
        authed_client: Any,
        registered: FakeNativeProvider,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A client that reloads loses the live-session ID, so no terminal
        event — and no sweep-triggering access — ever arrives for the old
        session: the next start must sweep the stale reservation once it is
        past its deadlines instead of blocking every restart with 409 until
        the TTL lapses (#2810: "idle timeout ...", "deliberate restart
        only"). A reservation that is still live is never stolen."""
        from datetime import timedelta

        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        stale = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()
        # A double click while the session is live is still refused — the
        # sweep must not release a reservation that is within its windows.
        again = _start(authed_client, workspace_id=ws, chat_session_id=chat)
        assert again.status_code == 409
        # The reload: the client cannot name `stale` again, so the session
        # sits unswept past its idle deadline. Simulate the wall clock having
        # moved on; no GET or event ever touches the stale session.
        real_now = voice_live._now
        monkeypatch.setattr(voice_live, "_now", lambda: real_now() + timedelta(seconds=121))
        second = _start(authed_client, workspace_id=ws, chat_session_id=chat)
        assert second.status_code == 200
        assert second.json()["live_session_id"] != stale["live_session_id"]
        view = authed_client.get(_session_path(stale["live_session_id"])).json()
        assert view["status"] == "expired"
        assert view["end_reason"] == "idle_timeout"
        assert voice_live._ARCHIVE[stale["live_session_id"]].credential_hash is None

    def test_restart_after_end_issues_a_fresh_credential(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        first = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()
        assert authed_client.delete(_session_path(first["live_session_id"])).status_code == 204
        second = _start(authed_client, workspace_id=ws, chat_session_id=chat)
        assert second.status_code == 200
        assert second.json()["live_session_id"] != first["live_session_id"]
        assert second.json()["provider"]["credential"] != first["provider"]["credential"]

    def test_end_is_idempotent_and_releases_the_credential(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        live_id = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()[
            "live_session_id"
        ]
        assert authed_client.delete(_session_path(live_id)).status_code == 204
        # Second End is accepted (the client may retry a dropped response)…
        assert authed_client.delete(_session_path(live_id)).status_code == 204
        # …the view reports released…
        view = authed_client.get(_session_path(live_id)).json()
        assert view["status"] == "ended"
        assert view["end_reason"] == "ended"
        # …and the hash is gone, so nothing can replay the credential.
        assert voice_live._ARCHIVE[live_id].credential_hash is None
        assert live_id not in voice_live._LIVE

    def test_expiration_answers_410_and_releases(
        self,
        authed_client: Any,
        registered: FakeNativeProvider,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from config import get_settings

        monkeypatch.setenv("VOICE_LIVE_SESSION_TTL_SECONDS", "0")
        get_settings.cache_clear()
        try:
            ws = _workspace_for("user")
            chat = _chat_session(authed_client, ws)
            live_id = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()[
                "live_session_id"
            ]
            event = authed_client.post(
                f"{_session_path(live_id)}/events", json={"kind": "listening"}
            )
            assert event.status_code == 410
            view = authed_client.get(_session_path(live_id)).json()
            assert view["status"] == "expired"
        finally:
            get_settings.cache_clear()

    def test_the_idle_timeout_stops_an_abandoned_session(
        self,
        authed_client: Any,
        registered: FakeNativeProvider,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from config import get_settings

        monkeypatch.setenv("VOICE_LIVE_IDLE_TIMEOUT_SECONDS", "0")
        get_settings.cache_clear()
        try:
            ws = _workspace_for("user")
            chat = _chat_session(authed_client, ws)
            live_id = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()[
                "live_session_id"
            ]
            # The very next access sweeps it: no background task to strand.
            view = authed_client.get(_session_path(live_id)).json()
            assert view["status"] == "expired"
            assert view["end_reason"] == "idle_timeout"
        finally:
            get_settings.cache_clear()


class TestTerminalEventsStopByDefault:
    @pytest.mark.parametrize("kind", ["hidden", "disconnected", "ended"])
    def test_terminal_events_release_the_session(
        self, authed_client: Any, registered: FakeNativeProvider, kind: str
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        live_id = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()[
            "live_session_id"
        ]
        response = authed_client.post(f"{_session_path(live_id)}/events", json={"kind": kind})
        assert response.status_code == 200
        assert response.json()["status"] == "ended"
        assert response.json()["end_reason"] == kind
        assert voice_live._ARCHIVE[live_id].credential_hash is None
        # Nothing can keep listening on a released credential.
        later = authed_client.post(f"{_session_path(live_id)}/events", json={"kind": "listening"})
        assert later.status_code == 410

    def test_lifecycle_events_track_the_control_plate(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        live_id = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()[
            "live_session_id"
        ]
        path = f"{_session_path(live_id)}/events"

        listening = authed_client.post(path, json={"kind": "listening"})
        assert listening.json()["status"] == "active"

        muted = authed_client.post(path, json={"kind": "muted"})
        assert muted.json()["status"] == "paused"
        # Mute is about outgoing audio, not the visualizer (#2810).
        assert muted.json().get("status") == "paused"

        resumed = authed_client.post(path, json={"kind": "resumed"})
        assert resumed.json()["status"] == "active"

    def test_unknown_event_kinds_are_refused_not_banked(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        live_id = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()[
            "live_session_id"
        ]
        response = authed_client.post(
            f"{_session_path(live_id)}/events",
            json={"kind": "grant_admin", "payload": {"role": "admin"}},
        )
        assert response.status_code == 422
        row = voice_live._LIVE[live_id]
        assert row.events == []
        assert row.status == "connecting"

    def test_turn_committed_requires_the_canonical_run_id(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        live_id = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()[
            "live_session_id"
        ]
        path = f"{_session_path(live_id)}/events"
        missing = authed_client.post(path, json={"kind": "turn_committed"})
        assert missing.status_code == 422
        linked = authed_client.post(
            path,
            json={"kind": "turn_committed", "payload": {"run_id": "run-abc-123"}},
        )
        assert linked.status_code == 200
        kinds = [evt["kind"] for evt in voice_live._LIVE[live_id].events]
        assert "turn_committed" in kinds
        row = next(e for e in voice_live._LIVE[live_id].events if e["kind"] == "turn_committed")
        assert row["run_id"] == "run-abc-123"


class TestNothingCrossesUsersWorkspacesOrProjects:
    def test_foreign_sessions_answer_the_same_404(
        self, authed_client: Any, bob: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        live_id = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()[
            "live_session_id"
        ]
        for call in (
            bob.get(_session_path(live_id)),
            bob.post(f"{_session_path(live_id)}/events", json={"kind": "listening"}),
            bob.delete(_session_path(live_id)),
        ):
            assert call.status_code == 404

    def test_starting_on_a_foreign_chat_session_is_404(
        self, authed_client: Any, bob: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        response = _start(bob, workspace_id=ws, chat_session_id=chat)
        assert response.status_code == 404

    def test_a_workspace_mismatch_is_404_like_the_session_routes(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user", "ws one")
        other_ws = _workspace_for("user", "ws two")
        chat = _chat_session(authed_client, ws)
        response = _start(authed_client, workspace_id=other_ws, chat_session_id=chat)
        assert response.status_code == 404

    def test_an_unauthorized_project_de_scopes_instead_of_leaking(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        response = _start(
            authed_client,
            workspace_id=ws,
            chat_session_id=chat,
            project_id="project-that-does-not-exist",
        )
        assert response.status_code == 200
        assert response.json()["project_id"] is None


class TestProviderFailureLeavesNothingBehind:
    def test_a_failing_provider_is_502_and_mints_no_row(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        registered.fail = True
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        response = _start(authed_client, workspace_id=ws, chat_session_id=chat)
        assert response.status_code == 502
        assert voice_live._LIVE == {}
        assert voice_live._ACTIVE_BY_CHAT == {}
        # The failed attempt is not counted as a session in the report.
        assert authed_client.get(REPORT).json()["sessions"] == 0


class TestAC2Telemetry:
    def test_the_report_carries_distributions_and_failures(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        first = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()
        path = f"{_session_path(first['live_session_id'])}/events"
        authed_client.post(path, json={"kind": "listening"})
        authed_client.post(path, json={"kind": "first_audio", "payload": {"latency_ms": 812}})
        authed_client.post(path, json={"kind": "interrupted", "payload": {"latency_ms": 210}})
        boundary = "provider_speech_event_to_playback_stop_requests"
        response = authed_client.post(
            path,
            json={
                "kind": "interrupted",
                "payload": {"latency_ms": 6, "measurement_boundary": boundary},
            },
        )
        assert response.status_code == 200
        authed_client.post(path, json={"kind": "turn_committed", "payload": {"run_id": "run-1"}})
        authed_client.post(path, json={"kind": "ended"})

        report = authed_client.get(REPORT).json()
        assert report["sessions"] == 1
        assert report["completed"] == 1
        assert report["interruptions"] == 2
        values = [row["value"] for row in report["first_audio_ms_by_session"]]
        assert values == [812]
        interruptions = report["interruption_latency_ms_by_session"]
        assert [row["value"] for row in interruptions] == [210, 6]
        assert [row["measurement_boundary"] for row in interruptions] == [
            "unspecified",
            boundary,
        ]
        failures = report["failures"]
        # "ended" is a deliberate stop, not a failure; only real stops land here.
        assert failures == []

    def test_failures_are_listed_not_averaged_away(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        live_id = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()[
            "live_session_id"
        ]
        authed_client.post(f"{_session_path(live_id)}/events", json={"kind": "disconnected"})
        report = authed_client.get(REPORT).json()
        assert len(report["failures"]) == 1
        assert report["failures"][0]["end_reason"] == "disconnected"

    def test_placement_and_correction_counters_bank_per_event(
        self, authed_client: Any, registered: FakeNativeProvider
    ) -> None:
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        live_id = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()[
            "live_session_id"
        ]
        path = f"{_session_path(live_id)}/events"
        for kind in ("placement", "duplicate_action", "user_correction", "placement"):
            assert authed_client.post(path, json={"kind": kind}).status_code == 200
        authed_client.post(path, json={"kind": "ended"})
        report = authed_client.get(REPORT).json()
        assert report["placements"] == 2
        assert report["duplicate_actions"] == 1
        assert report["user_corrections"] == 1

    def test_the_active_count_is_this_caller_s_not_the_deployments(
        self, authed_client: Any, bob: Any, registered: FakeNativeProvider
    ) -> None:
        """`active` counts only this caller's latched sessions (#2810).

        The report is per-user evidence; a deployment-wide `len(_LIVE)` would
        leak how many other users are holding live sessions into every
        caller's telemetry read-back.
        """
        ws = _workspace_for("user")
        chat = _chat_session(authed_client, ws)
        live_id = _start(authed_client, workspace_id=ws, chat_session_id=chat).json()[
            "live_session_id"
        ]
        bob_ws = _workspace_for(BOB_ID)
        bob_chat = _chat_session(bob, bob_ws)
        _start(bob, workspace_id=bob_ws, chat_session_id=bob_chat)

        mine = authed_client.get(REPORT).json()
        theirs = bob.get(REPORT).json()
        assert mine["active"] == 1
        assert theirs["active"] == 1
        # Ending my session moves only my count, not the other user's.
        assert authed_client.delete(_session_path(live_id)).status_code == 204
        assert authed_client.get(REPORT).json()["active"] == 0
        assert bob.get(REPORT).json()["active"] == 1


class TestTheShippedAdapterSpeaksNativeDuplex:
    def test_openai_realtime_adapter_mints_an_ephemeral_credential(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from config import get_settings

        monkeypatch.setenv("VOICE_LIVE_PROVIDER", "openai-realtime")
        monkeypatch.setenv("VOICE_LIVE_PROVIDER_BASE_URL", "https://realtime.example")
        monkeypatch.setenv("VOICE_LIVE_PROVIDER_MODEL", "realtime-model")
        monkeypatch.setenv("VOICE_LIVE_PROVIDER_ENDPOINT", "wss://realtime.example/v1/realtime")
        monkeypatch.setenv("VOICE_LIVE_PROVIDER_API_KEY", "voice-live-" + "not-a-real-credential")
        get_settings.cache_clear()
        try:
            provider = voice_live.registered_provider()
            assert provider is not None
            assert provider.kind == "native-duplex"

            seen: dict[str, Any] = {}

            class StubResponse:
                status_code = 200

                def json(self) -> dict[str, Any]:
                    return {
                        "id": "sess_1",
                        "client_secret": {"value": "ephemeral-scoped", "expires_at": 1900000000},
                    }

            class StubClient:
                def __init__(self, *a: Any, **kw: Any) -> None:
                    pass

                async def __aenter__(self) -> StubClient:
                    return self

                async def __aexit__(self, *a: Any) -> None:
                    return None

                async def post(self, url: str, **kw: Any) -> StubResponse:
                    seen["url"] = url
                    seen["headers"] = kw.get("headers", {})
                    seen["json"] = kw.get("json", {})
                    return StubResponse()

            monkeypatch.setattr("httpx.AsyncClient", StubClient)
            ephemeral = _run(provider.create_ephemeral_session())
            # The server key is used server-side only…
            assert seen["headers"]["Authorization"].endswith("not-a-real-credential")
            assert seen["json"] == {"model": "realtime-model"}
            # …and the browser gets the provider's scoped secret.
            assert ephemeral.credential == "ephemeral-scoped"
            assert ephemeral.expires_at is not None
            assert ephemeral.endpoint == "wss://realtime.example/v1/realtime"
        finally:
            get_settings.cache_clear()

    def test_a_rotated_or_removed_credential_takes_effect_without_a_restart(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`registered_provider` re-resolves the long-lived key on every call
        (SPEC-003 vault-first): a vault rotation must reach the next minted
        session, and a removal must close the mode — neither waits for a
        process restart, and a cached provider must not keep serving the
        old credential."""
        from config import get_settings

        monkeypatch.setenv("VOICE_LIVE_PROVIDER", "openai-realtime")
        monkeypatch.setenv("VOICE_LIVE_PROVIDER_BASE_URL", "https://realtime.example")
        monkeypatch.setenv("VOICE_LIVE_PROVIDER_MODEL", "realtime-model")
        monkeypatch.setenv("VOICE_LIVE_PROVIDER_API_KEY", "voice-live-key-one")
        get_settings.cache_clear()
        try:
            provider = voice_live.registered_provider()
            assert provider is not None

            # Rotation: the same registered adapter, the new key.
            monkeypatch.setenv("VOICE_LIVE_PROVIDER_API_KEY", "voice-live-key-two")
            get_settings.cache_clear()
            rotated = voice_live.registered_provider()
            assert rotated is provider
            assert provider.current_api_key() == "voice-live-key-two"

            # Removal: unset means closed, on the very next read.
            monkeypatch.delenv("VOICE_LIVE_PROVIDER_API_KEY", raising=False)
            get_settings.cache_clear()
            assert voice_live.registered_provider() is None
            assert "openai-realtime" not in voice_live._PROVIDERS
        finally:
            get_settings.cache_clear()

    def test_a_provider_refusal_is_a_provider_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from config import get_settings

        monkeypatch.setenv("VOICE_LIVE_PROVIDER", "openai-realtime")
        monkeypatch.setenv("VOICE_LIVE_PROVIDER_BASE_URL", "https://realtime.example")
        monkeypatch.setenv("VOICE_LIVE_PROVIDER_MODEL", "realtime-model")
        monkeypatch.setenv("VOICE_LIVE_PROVIDER_API_KEY", "voice-live-" + "not-a-real-credential")
        get_settings.cache_clear()
        try:
            provider = voice_live.registered_provider()
            assert provider is not None

            class RefusingResponse:
                status_code = 403

                def json(self) -> dict[str, Any]:
                    return {"error": "nope"}

            class StubClient:
                def __init__(self, *a: Any, **kw: Any) -> None:
                    pass

                async def __aenter__(self) -> StubClient:
                    return self

                async def __aexit__(self, *a: Any) -> None:
                    return None

                async def post(self, url: str, **kw: Any) -> RefusingResponse:
                    return RefusingResponse()

            monkeypatch.setattr("httpx.AsyncClient", StubClient)
            with pytest.raises(voice_live.ProviderFailure):
                _run(provider.create_ephemeral_session())
        finally:
            get_settings.cache_clear()
