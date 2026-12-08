"""Issue #2726 (M7-B8): HTTP adoption and qualification component evidence.

Drive the real adoption router with a TestClient and a fake #2714 provisioner.
The AC1 test then constructs billing history and invokes the production pure
evaluator *from test code*. This proves its boundary rules composed with a
recorded trial decision, not a production billing-to-credit E2E: there is no
production evaluator consumer or referral credit settlement in this checkout.
Likewise, the opt-out case proves enforcement of a supplied mode, not the
missing tenant-policy authority. The reporting cases use the production
logging sink and certify its closed privacy-safe vocabulary over HTTP.
"""

from __future__ import annotations

import calendar
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from maistro.adoption import ProvisionedAccount
from maistro.config.settings import Settings, get_settings
from maistro.referral import (
    PAYMENT_SETTLED,
    REASON_MONTH_NOT_COMPLETE,
    TRIAL_STARTED,
    BillingEvent,
    evaluate_referral_qualification,
)
from maistro_server.api import adoption
from maistro_server.main import app

_SETTLEMENT_SECRET = "b8-settlement-shared-secret"
_RECEIPT_SECRET = "b8-receipt-token-secret"
_PSEUDONYM_SALT = "b8-pseudonym-salt"
_CONSENT_VERSION = "adoption-trial-consent-v1"
_IDENTITY_REF = "fed-id-b8"


def _settings() -> Settings:
    return Settings(
        require_auth=False,
        adoption_receipt_token_secret=_RECEIPT_SECRET,
        adoption_settlement_secret=_SETTLEMENT_SECRET,
        adoption_pseudonym_salt=_PSEUDONYM_SALT,
    )


class FakeProvisioner:
    """Fake #2714 seam wired through the app's dependency override."""

    def __init__(self) -> None:
        self.calls = 0

    async def provision_trial_account(
        self, *, verified_identity_ref: str, consent_text_version: str, settlement_id: str
    ) -> ProvisionedAccount:
        self.calls += 1
        return ProvisionedAccount(account_workspace_id="ws-b8-personal")


@pytest.fixture
def client() -> TestClient:
    app.dependency_overrides[get_settings] = _settings
    adoption._settlements = adoption.InMemorySettlementIndex()
    adoption._decisions = adoption.InMemoryTrialDecisionStore()
    try:
        yield TestClient(app)
    finally:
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


def _accept_body() -> dict[str, Any]:
    return {
        "kind": "accepted",
        "consent_acknowledged": True,
        "consent_text_version": _CONSENT_VERSION,
        "verified_identity_ref": _IDENTITY_REF,
    }


def _add_one_calendar_month(moment: datetime) -> datetime:
    """The evaluator's derived-period rule, mirrored only to name the instants."""
    year = moment.year + (1 if moment.month == 12 else 0)
    month = moment.month % 12 + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


@pytest.mark.scope("integration")
@pytest.mark.contract("behavioral")
def test_ac1_production_http_funnel_proves_no_reward_before_the_full_paid_month(
    client: TestClient,
) -> None:
    """HTTP trial acceptance + test-fed billing history obey the evaluator's month boundary."""
    provisioner = FakeProvisioner()
    app.dependency_overrides[adoption.get_account_provisioner] = lambda: provisioner
    token = _register(client, "stl-b8-e2e", "opt_in")

    receipt = client.get(f"/v1/adoption/receipts/{token}")
    assert receipt.status_code == 200, receipt.text
    offer = client.get(f"/v1/adoption/receipts/{token}/offer")
    assert offer.status_code == 200, offer.text
    assert offer.json()["consent_text_version"] == _CONSENT_VERSION
    accepted = client.post(f"/v1/adoption/receipts/{token}/decision", json=_accept_body())
    assert accepted.status_code == 200, accepted.text
    decision = accepted.json()["decision"]
    assert decision["kind"] == "accepted"
    assert decision["account_workspace_id"] == "ws-b8-personal"
    assert provisioner.calls == 1

    # What the production flow recorded is the trial fact the evaluator reads.
    trial_started_at = datetime.fromisoformat(decision["decided_at"])
    assert trial_started_at.tzinfo is not None
    paid_at = (trial_started_at + timedelta(days=30)).astimezone(UTC)
    month_end = _add_one_calendar_month(paid_at)
    history = [
        BillingEvent(event_id="b8-trial", kind=TRIAL_STARTED, occurred_at=trial_started_at),
        BillingEvent(
            event_id="b8-payment",
            kind=PAYMENT_SETTLED,
            occurred_at=paid_at,
            payment_id="b8-pay",
            amount_paid_minor=1999,
            currency="USD",
        ),
    ]

    # Negative: paid activation itself, and one second short of the month.
    for evaluated_at in (trial_started_at, paid_at, month_end - timedelta(seconds=1)):
        verdict = evaluate_referral_qualification(history, evaluated_at=evaluated_at)
        assert verdict.qualifies_now is False, evaluated_at
        assert verdict.month_completed is False
        if evaluated_at >= paid_at:
            assert verdict.reasons == (REASON_MONTH_NOT_COMPLETE,)
            assert verdict.month_ends_at == month_end

    # Positive: the exclusive boundary.
    vested = evaluate_referral_qualification(history, evaluated_at=month_end)
    assert vested.qualifies_now is True
    assert vested.reasons == ()
    assert vested.qualifying_event_id == "b8-payment"

    # The receipt the participant holds is unaffected by any of this.
    assert client.get(f"/v1/adoption/receipts/{token}").json() == receipt.json()


@pytest.mark.scope("integration")
@pytest.mark.contract("behavioral")
@pytest.mark.parametrize(
    "fresh_worker",
    [
        pytest.param(False, id="same-worker"),
        pytest.param(
            True,
            id="fresh-worker",
            marks=pytest.mark.xfail(
                strict=True,
                raises=AssertionError,
                reason=(
                    "AC2 HTTP replay: api/adoption.py wires process-local decision storage. "
                    "After the same settlement is registered on a fresh worker, replaying "
                    "the same acceptance provisions twice and emits two trial_accepted "
                    "facts despite one deterministic decision_id. Durable composition "
                    "belongs to #2725/#2714; exactly-once settlement remains #2723. "
                    "Remove this marker when the default HTTP wiring converges."
                ),
            ),
        ),
    ],
)
def test_ac2_http_acceptance_replay_counts_one_conversion_across_workers(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, fresh_worker: bool
) -> None:
    """Exercise default HTTP stores, not a test-injected durable decision adapter.

    A new pair of module-global stores models another worker's isolated state;
    this is not an actual process restart or a persistent-backend recovery test.
    The settlement producer registers the same evidence on that worker before
    the participant replays the acceptance capability. Only the provisioner
    port is replaced; the service and logging sink are production dependencies.
    """
    provisioner = FakeProvisioner()
    app.dependency_overrides[adoption.get_account_provisioner] = lambda: provisioner
    token = _register(client, "stl-b8-worker-replay", "opt_in")
    url = f"/v1/adoption/receipts/{token}/decision"

    with capture_logs() as logs:
        accepted = client.post(url, json=_accept_body())
        assert accepted.status_code == 200, accepted.text
        local_replay = client.post(url, json=_accept_body())
        assert local_replay.status_code == 200, local_replay.text
        assert local_replay.json() == accepted.json()
        assert provisioner.calls == 1

        if fresh_worker:
            monkeypatch.setattr(adoption, "_settlements", adoption.InMemorySettlementIndex())
            monkeypatch.setattr(adoption, "_decisions", adoption.InMemoryTrialDecisionStore())
            assert _register(client, "stl-b8-worker-replay", "opt_in") == token

        replayed = client.post(url, json=_accept_body())
        assert replayed.status_code == 200, replayed.text
        assert (
            replayed.json()["decision"]["decision_id"] == accepted.json()["decision"]["decision_id"]
        )

    facts = [entry for entry in logs if entry.get("event") == "adoption.conversion"]
    assert (provisioner.calls, [fact["stage"] for fact in facts]) == (1, ["trial_accepted"])
    assert replayed.json() == accepted.json()


@pytest.mark.scope("e2e")
@pytest.mark.contract("behavioral")
def test_ac4_production_http_opt_out_yields_no_promotion_and_refuses_acceptance(
    client: TestClient,
) -> None:
    """A tenant-resolved ``off`` mode: no offer body, acceptance 403, decline recorded."""
    provisioner = FakeProvisioner()
    app.dependency_overrides[adoption.get_account_provisioner] = lambda: provisioner
    token = _register(client, "stl-b8-opt-out", "off")
    receipt_before = client.get(f"/v1/adoption/receipts/{token}")
    assert receipt_before.status_code == 200

    offer = client.get(f"/v1/adoption/receipts/{token}/offer")
    assert offer.status_code == 204
    assert offer.content == b""  # no promotion payload, not even a stub

    refused = client.post(f"/v1/adoption/receipts/{token}/decision", json=_accept_body())
    assert refused.status_code == 403, refused.text
    assert provisioner.calls == 0

    declined = client.post(f"/v1/adoption/receipts/{token}/decision", json={"kind": "declined"})
    assert declined.status_code == 200, declined.text
    assert declined.json()["decision"]["offer_id"] is None

    assert client.get(f"/v1/adoption/receipts/{token}").json() == receipt_before.json()


@pytest.mark.scope("integration")
@pytest.mark.contract("behavioral")
@pytest.mark.parametrize(
    ("mode", "kind", "expected_stages"),
    [
        ("opt_in", "accepted", ["offer_shown", "trial_accepted"]),
        ("off", "declined", ["trial_declined"]),
    ],
)
def test_http_funnel_emits_only_privacy_safe_conversion_facts(
    client: TestClient, mode: str, kind: str, expected_stages: list[str]
) -> None:
    """Use the production sink, not a test sink; decision replays emit no new fact."""
    provisioner = FakeProvisioner()
    app.dependency_overrides[adoption.get_account_provisioner] = lambda: provisioner
    token = _register(client, f"stl-b8-report-{mode}", mode)
    body = _accept_body() if kind == "accepted" else {"kind": "declined"}

    with capture_logs() as logs:
        offer = client.get(f"/v1/adoption/receipts/{token}/offer")
        assert offer.status_code == (200 if mode == "opt_in" else 204)
        decision = client.post(f"/v1/adoption/receipts/{token}/decision", json=body)
        assert decision.status_code == 200, decision.text
        replay = client.post(f"/v1/adoption/receipts/{token}/decision", json=body)
        assert replay.status_code == 200, replay.text
        assert replay.json() == decision.json()

    facts = [entry for entry in logs if entry.get("event") == "adoption.conversion"]
    assert [fact["stage"] for fact in facts] == expected_stages
    assert provisioner.calls == (1 if kind == "accepted" else 0)
    for fact in facts:
        assert set(fact) == {
            "event",
            "log_level",
            "stage",
            "occurred_at",
            "promotion_mode",
            "pseudonym",
        }
        assert fact["log_level"] == "info"
        assert fact["promotion_mode"] == mode
        assert datetime.fromisoformat(fact["occurred_at"]).tzinfo is not None
        assert _IDENTITY_REF not in repr(fact)
        assert token not in repr(fact)
        assert "ws-b8-personal" not in repr(fact)
        assert f"stl-b8-report-{mode}" not in repr(fact)

    assert facts[0]["pseudonym"] is None  # offer or anonymous decline
    if kind == "accepted":
        pseudonym = decision.json()["decision"]["pseudonym"]
        assert len(pseudonym) == 32
        assert facts[-1]["pseudonym"] == pseudonym
