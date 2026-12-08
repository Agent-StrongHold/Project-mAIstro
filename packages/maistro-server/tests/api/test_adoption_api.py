"""Adoption surface API tests (#2725): capability routes fail closed and honest.

Covers the deployment-facing behavior of the trial-offer flow: unconfigured
key material disables the surface (503), settlement registration is
shared-secret guarded, receipts answer regardless of trial state, promotion
off yields no offer body at all (204), decisions enforce consent and
provisioning, and the full end-to-end flow composes.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from maistro.adoption import ProvisionedAccount
from maistro.config.settings import Settings, get_settings
from maistro_server.api import adoption
from maistro_server.main import app

_SETTLEMENT_SECRET = "settlement-shared-secret"
_RECEIPT_SECRET = "receipt-token-secret"
_PSEUDONYM_SALT = "pseudonym-salt"


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "require_auth": False,
        "adoption_receipt_token_secret": _RECEIPT_SECRET,
        "adoption_settlement_secret": _SETTLEMENT_SECRET,
        "adoption_pseudonym_salt": _PSEUDONYM_SALT,
    }
    values.update(overrides)
    return Settings(**values)


def _client(settings: Settings | None = None) -> TestClient:
    app.dependency_overrides[get_settings] = lambda: settings or _settings()
    return TestClient(app)


def _wipe_index() -> None:
    adoption._settlements = adoption.InMemorySettlementIndex()
    adoption._decisions = adoption.InMemoryTrialDecisionStore()


class FakeProvisioner:
    """Fake #2714 seam wired through dependency override."""

    def __init__(self) -> None:
        self.calls = 0

    async def provision_trial_account(
        self, *, verified_identity_ref: str, consent_text_version: str, settlement_id: str
    ) -> ProvisionedAccount:
        self.calls += 1
        return ProvisionedAccount(account_workspace_id="ws-api-personal")


@pytest.fixture(autouse=True)
def _fresh_state() -> None:
    _wipe_index()
    yield
    app.dependency_overrides.pop(get_settings, None)
    app.dependency_overrides.pop(adoption.get_account_provisioner, None)


def _register(client: TestClient, settlement_id: str, promotion_mode: str) -> str:
    response = client.post(
        "/v1/adoption/settlements",
        json={
            "settlement_id": settlement_id,
            "interaction_ref": f"int-{settlement_id}",
            "outcome": "approved",
            "settled": True,
            "promotion_mode": promotion_mode,
        },
        headers={"X-Adoption-Settlement-Secret": _SETTLEMENT_SECRET},
    )
    assert response.status_code == 200, response.text
    return response.json()["receipt_token"]


class TestFailClosed:
    def test_unconfigured_secret_disables_participant_routes(self) -> None:
        client = _client(_settings(adoption_receipt_token_secret=""))
        response = client.get("/v1/adoption/receipts/whatever")
        assert response.status_code == 503

    def test_unconfigured_settlement_secret_disables_registration(self) -> None:
        client = _client(_settings(adoption_settlement_secret=""))
        response = client.post(
            "/v1/adoption/settlements",
            json={
                "settlement_id": "stl-x",
                "interaction_ref": "int-x",
                "outcome": "approved",
                "settled": True,
                "promotion_mode": "opt_in",
            },
        )
        assert response.status_code == 503

    def test_wrong_settlement_secret_rejected(self) -> None:
        client = _client()
        response = client.post(
            "/v1/adoption/settlements",
            json={
                "settlement_id": "stl-x",
                "interaction_ref": "int-x",
                "outcome": "approved",
                "settled": True,
                "promotion_mode": "opt_in",
            },
            headers={"X-Adoption-Settlement-Secret": "not-the-secret"},
        )
        assert response.status_code == 401


class TestSettlementRegistrationAndReceipt:
    def test_register_returns_capability_token(self) -> None:
        client = _client()
        token = _register(client, "stl-reg-1", "opt_in")
        assert token

    def test_unsettled_registration_conflicts(self) -> None:
        client = _client()
        response = client.post(
            "/v1/adoption/settlements",
            json={
                "settlement_id": "stl-unsettled",
                "interaction_ref": "int-unsettled",
                "outcome": "approved",
                "settled": False,
                "promotion_mode": "opt_in",
            },
            headers={"X-Adoption-Settlement-Secret": _SETTLEMENT_SECRET},
        )
        assert response.status_code == 409

    def test_receipt_answers_and_unknown_token_404s(self) -> None:
        client = _client()
        token = _register(client, "stl-reg-2", "opt_in")
        response = client.get(f"/v1/adoption/receipts/{token}")
        assert response.status_code == 200
        receipt = response.json()
        assert receipt["settlement_id"] == "stl-reg-2"
        assert receipt["outcome"] == "approved"
        assert receipt["receipt_token"] == token
        assert client.get("/v1/adoption/receipts/no-such-token").status_code == 404


class TestOfferSurface:
    def test_opt_in_offer_served(self) -> None:
        client = _client()
        token = _register(client, "stl-offer-1", "opt_in")
        response = client.get(f"/v1/adoption/receipts/{token}/offer")
        assert response.status_code == 200
        offer = response.json()
        assert offer["settlement_id"] == "stl-offer-1"
        assert offer["consent_text_version"]
        # No entitlement economics on the offer (#2708/#2715 own those).
        assert not any(key in offer for key in ("duration", "credits", "limits", "expiry"))

    def test_promotion_off_serves_no_offer_body(self) -> None:
        """The restricted surface contains no promotion payload (204, empty)."""
        client = _client()
        token = _register(client, "stl-offer-2", "off")
        response = client.get(f"/v1/adoption/receipts/{token}/offer")
        assert response.status_code == 204
        assert response.content == b""


class TestDecisionSurface:
    def test_decline_records_and_receipt_stays(self) -> None:
        client = _client()
        token = _register(client, "stl-dec-1", "opt_in")
        before = client.get(f"/v1/adoption/receipts/{token}").json()
        response = client.post(
            f"/v1/adoption/receipts/{token}/decision",
            json={"kind": "declined"},
        )
        assert response.status_code == 200
        decision = response.json()["decision"]
        assert decision["kind"] == "declined"
        assert decision["account_workspace_id"] is None
        after = client.get(f"/v1/adoption/receipts/{token}").json()
        # AC1: receipt byte-identical modulo the derivation timestamp.
        for key in ("receipt_token", "settlement_id", "evidence_digest", "outcome"):
            assert after[key] == before[key]
        # Idempotent replay returns the same decision.
        replay = client.post(
            f"/v1/adoption/receipts/{token}/decision",
            json={"kind": "declined"},
        )
        assert replay.json()["decision"] == decision

    def test_conflicting_decision_conflicts(self) -> None:
        client = _client()
        token = _register(client, "stl-dec-2", "opt_in")
        assert (
            client.post(
                f"/v1/adoption/receipts/{token}/decision", json={"kind": "declined"}
            ).status_code
            == 200
        )
        response = client.post(
            f"/v1/adoption/receipts/{token}/decision",
            json={
                "kind": "accepted",
                "consent_acknowledged": True,
                "consent_text_version": "adoption-trial-consent-v1",
                "verified_identity_ref": "fed-id-x",
            },
        )
        assert response.status_code == 409

    def test_acceptance_requires_consent(self) -> None:
        client = _client()
        token = _register(client, "stl-dec-3", "opt_in")
        response = client.post(
            f"/v1/adoption/receipts/{token}/decision",
            json={"kind": "accepted", "verified_identity_ref": "fed-id-x"},
        )
        assert response.status_code == 422

    def test_acceptance_without_provisioner_fails_closed(self) -> None:
        client = _client()
        token = _register(client, "stl-dec-4", "opt_in")
        response = client.post(
            f"/v1/adoption/receipts/{token}/decision",
            json={
                "kind": "accepted",
                "consent_acknowledged": True,
                "consent_text_version": "adoption-trial-consent-v1",
                "verified_identity_ref": "fed-id-x",
            },
        )
        assert response.status_code == 503

    def test_prohibited_acceptance_forbidden(self) -> None:
        client = _client()
        token = _register(client, "stl-dec-5", "off")
        response = client.post(
            f"/v1/adoption/receipts/{token}/decision",
            json={
                "kind": "accepted",
                "consent_acknowledged": True,
                "consent_text_version": "adoption-trial-consent-v1",
                "verified_identity_ref": "fed-id-x",
            },
        )
        assert response.status_code == 403

    def test_acceptance_with_wired_provisioner_provisions_once(self) -> None:
        client = _client()
        provisioner = FakeProvisioner()
        app.dependency_overrides[adoption.get_account_provisioner] = lambda: provisioner
        token = _register(client, "stl-dec-6", "opt_in")
        response = client.post(
            f"/v1/adoption/receipts/{token}/decision",
            json={
                "kind": "accepted",
                "consent_acknowledged": True,
                "consent_text_version": "adoption-trial-consent-v1",
                "verified_identity_ref": "fed-id-2725",
            },
        )
        assert response.status_code == 200, response.text
        decision = response.json()["decision"]
        assert decision["kind"] == "accepted"
        assert decision["account_workspace_id"] == "ws-api-personal"
        # Privacy-safe: no originating interaction or raw identity in the record.
        assert "fed-id-2725" not in response.text
        assert "int-stl-dec-6" not in response.text
        # Replay provisions nothing further.
        replay = client.post(
            f"/v1/adoption/receipts/{token}/decision",
            json={
                "kind": "accepted",
                "consent_acknowledged": True,
                "consent_text_version": "adoption-trial-consent-v1",
                "verified_identity_ref": "fed-id-2725",
            },
        )
        assert replay.status_code == 200
        assert provisioner.calls == 1


class TestEndToEndFlow:
    def test_register_receipt_offer_accept_decline_mix(self) -> None:
        """AC4: full positive flow, then a second settlement declined."""
        client = _client()
        provisioner = FakeProvisioner()
        app.dependency_overrides[adoption.get_account_provisioner] = lambda: provisioner

        accept_token = _register(client, "stl-e2e-accept", "opt_in")
        receipt = client.get(f"/v1/adoption/receipts/{accept_token}").json()
        offer = client.get(f"/v1/adoption/receipts/{accept_token}/offer").json()
        accepted = client.post(
            f"/v1/adoption/receipts/{accept_token}/decision",
            json={
                "kind": "accepted",
                "consent_acknowledged": True,
                "consent_text_version": offer["consent_text_version"],
                "verified_identity_ref": "fed-id-e2e",
            },
        )
        assert accepted.status_code == 200
        assert accepted.json()["decision"]["account_workspace_id"] == "ws-api-personal"
        # The receipt still answers after acceptance, same binding digest.
        after = client.get(f"/v1/adoption/receipts/{accept_token}").json()
        assert after["evidence_digest"] == receipt["evidence_digest"]

        decline_token = _register(client, "stl-e2e-decline", "opt_in")
        declined = client.post(
            f"/v1/adoption/receipts/{decline_token}/decision",
            json={"kind": "declined"},
        )
        assert declined.status_code == 200
        assert declined.json()["decision"]["account_workspace_id"] is None
        assert client.get(f"/v1/adoption/receipts/{decline_token}").status_code == 200


def test_settings_expose_adoption_fields() -> None:
    """Adoption key material defaults to empty: every route fails closed."""
    settings = Settings()
    assert settings.adoption_receipt_token_secret == ""
    assert settings.adoption_settlement_secret == ""
    assert settings.adoption_pseudonym_salt == ""
