"""Explicit progressive account conversion for external principals (M7/B1 #2714).

Every test here drives the real callback with a signed RS256 ``id_token``
through the fake identity provider in ``test_oauth_product_wiring`` — there is
no way to reach the conversion with an identity the server did not verify.

The invariant under test: a verified-but-unlinked identity is held server-side
behind an opaque, single-use, browser-bound ticket, and only that ticket can
consent to an account. A client can assert no identity field at all, so it can
neither create an account for a subject it did not prove nor pre-link one.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import jwt as pyjwt
import pytest
import routes.auth as auth_routes
import services.oauth_login as oauth_login
import stores
from config import get_settings
from fastapi.testclient import TestClient
from models.schemas import HiveAccount
from services import default_workspace, registration_policy, username_registry
from services.oauth_login import (
    EXTERNAL_CONVERSION_PASSWORD_HASH,
    OAUTH_CONVERSION_TTL_SECONDS,
    HiveIdentityLinkStore,
    OAuthLoginDenied,
    OAuthLoginService,
    PendingConversionStore,
    oauth_conversion_cookie_name,
)
from services.workspace_authority import list_views_for_user

from maistro.auth.oauth import InMemoryStateStore
from maistro.security.auth_throttle import AuthLimits, AuthThrottle

_TESTS = Path(__file__).resolve().parent
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

import test_oauth_product_wiring as idp  # noqa: E402

_PROVIDER = idp._PROVIDER
_COOKIE = oauth_conversion_cookie_name(_PROVIDER)
_CONVERT_PATH = f"/v1/auth/oauth/{_PROVIDER}/convert"
_SUBJECT = "external-subject-1"


class _Clock:
    """A monotonic clock the test advances by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class Harness:
    """The fake IdP, a service bound to it, and a hand-set clock."""

    idp: idp.FakeIdentityProvider
    http: httpx.AsyncClient
    links: HiveIdentityLinkStore
    clock: _Clock
    service: OAuthLoginService


def _account(
    user_id: str, username: str, *, role: str = "user", active: bool = True
) -> HiveAccount:
    return HiveAccount(
        id=user_id,
        username=username,
        password_hash="!test",
        role=role,
        is_active=active,
        permissions=[] if role == "user" else ["*"],
        did=None,
        created_at=datetime.now(UTC),
    )


def _restore(store: Any, snapshot: dict[str, Any]) -> None:
    for key in list(store.keys()):
        store.pop(key, None)
    for key, value in snapshot.items():
        store[key] = value


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> Iterator[Harness]:
    """The fake-IdP OAuth harness (as in test_oauth_product_wiring) plus the
    stores conversion touches: username claims and registration state."""
    snapshots = {
        name: dict(getattr(stores, name).items())
        for name in (
            "users",
            "sessions",
            "audit_log",
            "oauth_identity_links",
            "username_claims",
            "registration_invitations",
        )
    }
    stores.oauth_identity_links.clear()
    # Audit assertions are exact, so start from an empty log rather than from
    # whatever earlier modules left in the process-global store.
    stores.audit_log.clear()

    monkeypatch.setenv("OAUTH_PROVIDERS", json.dumps(idp._provider_document()))
    monkeypatch.setenv("OAUTH_PUBLIC_ORIGIN", idp._PUBLIC_ORIGIN)
    monkeypatch.setenv("OAUTH_SUCCESS_PATH", idp._SUCCESS_PATH)
    get_settings.cache_clear()
    for name in ("_OAUTH_START_THROTTLE", "_OAUTH_CALLBACK_THROTTLE"):
        monkeypatch.setattr(auth_routes, name, AuthThrottle(auth_routes._OAUTH_START_LIMITS))

    provider = idp.FakeIdentityProvider()
    http = httpx.AsyncClient(transport=httpx.MockTransport(provider.handler))
    links = HiveIdentityLinkStore()
    clock = _Clock()
    monkeypatch.setattr(idp.oauth_login, "resolve_secret", lambda name: idp._VAULT_VALUE)
    harness = Harness(
        idp=provider,
        http=http,
        links=links,
        clock=clock,
        service=OAuthLoginService(
            get_settings(),
            http=http,
            link_store=links,
            clock=clock,
            state_store=InMemoryStateStore(clock=clock),
            conversions=PendingConversionStore(clock),
        ),
    )
    monkeypatch.setattr(auth_routes, "get_oauth_login_service", lambda: harness.service)
    yield harness

    asyncio.run(http.aclose())
    for name, snapshot in snapshots.items():
        _restore(getattr(stores, name), snapshot)
    registration_policy.reset()
    get_settings.cache_clear()


@pytest.fixture
def open_registration(harness: Harness) -> Iterator[str]:
    """An `open` policy with bootstrap complete, exactly as `/register` needs."""
    username_registry.create_users([_account("bootstrap-owner", "bootstrap-owner", role="admin")])
    registration_policy.set_mode("open", actor="test:conversion")
    yield registration_policy.MODE_OPEN


def _id_token(nonce: str, *, subject: str, name: str, email: str) -> str:
    now = int(time.time())
    return pyjwt.encode(
        {
            "iss": idp._ISSUER,
            "aud": idp._CLIENT_ID,
            "sub": subject,
            "exp": now + 300,
            "iat": now,
            "nonce": nonce,
            "name": name,
            "email": email,
            "email_verified": True,
        },
        idp._SIGNING_KEY,
        algorithm="RS256",
        headers={"kid": idp._KID},
    )


def _unlinked_callback(
    client: TestClient,
    harness: Harness,
    *,
    subject: str = _SUBJECT,
    name: str = "Ada Lovelace",
    email: str = "ada@example.test",
) -> httpx.Response:
    """A genuine provider login for an identity no local account is linked to."""
    state, nonce, _ = idp._begin(client)
    code = f"code-{subject}"
    harness.idp.codes[code] = {
        "access_token": idp._ACCESS_VALUE,
        "token_type": "Bearer",
        "id_token": _id_token(nonce, subject=subject, name=name, email=email),
    }
    return idp._callback(client, code, state)


def _offered_ticket(response: httpx.Response) -> str:
    assert response.status_code == 401
    body = response.json()
    assert body["detail"] == "OAuth authentication failed"
    assert body["conversion_expires_in"] == OAUTH_CONVERSION_TTL_SECONDS
    ticket = body["conversion_ticket"]
    assert isinstance(ticket, str) and 16 <= len(ticket) <= 128
    return ticket


def _convert(client: TestClient, ticket: str, **extra: Any) -> httpx.Response:
    return client.post(_CONVERT_PATH, json={"ticket": ticket, **extra})


def _links_for(subject: str) -> list[dict[str, Any]]:
    return [
        record
        for record in stores.oauth_identity_links.values()
        if isinstance(record, dict) and record.get("subject") == subject
    ]


def _audit(action: str) -> list[dict[str, Any]]:
    return [
        entry
        for entry in stores.audit_log.values()
        if isinstance(entry, dict) and entry.get("action") == action
    ]


def _workspaces_of(user_id: str) -> list[str]:
    return [view.id for view in asyncio.run(list_views_for_user(user_id))]


class TestConversionTicketIsOfferedOnlyForAVerifiedUnlinkedIdentity:
    def test_unlinked_callback_offers_an_opaque_ticket_and_sets_the_browser_cookie(
        self, harness: Harness, open_registration: str
    ) -> None:
        client = idp._client()
        sessions_before = set(stores.sessions.keys())

        response = _unlinked_callback(client, harness)

        ticket = _offered_ticket(response)
        # No account, no session: the callback itself still refuses.
        assert set(stores.sessions.keys()) == sessions_before
        assert "hive_session=" not in response.headers.get("set-cookie", "")
        assert _links_for(_SUBJECT) == []
        assert client.cookies.get(_COOKIE) == ticket
        # The identity stays server-side; only the handle exists, and the
        # response is uncacheable and referrer-free like every OAuth answer.
        set_cookie = response.headers["set-cookie"]
        assert f"{_COOKIE}={ticket}" in set_cookie
        assert f"Max-Age={OAUTH_CONVERSION_TTL_SECONDS}" in set_cookie
        assert "HttpOnly" in set_cookie and "Secure" in set_cookie and "SameSite=lax" in set_cookie
        assert "Domain=" not in set_cookie
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert harness.service._conversions.pending_count() == 1
        failed = [
            e for e in _audit("auth.oauth.failed") if e["detail"]["reason"] == "unlinked_identity"
        ]
        assert failed and failed[-1]["detail"]["subject"] == _SUBJECT

    def test_closed_registration_offers_nothing_and_leaves_no_pending_identity(
        self, harness: Harness
    ) -> None:
        client = idp._client()

        response = _unlinked_callback(client, harness)

        assert response.json() == {"detail": "OAuth authentication failed"}
        # Any stale ticket cookie is cleared rather than left behind.
        assert f'{_COOKIE}=""' in response.headers["set-cookie"]
        assert harness.service._conversions.pending_count() == 0

    def test_ticket_expires_with_the_login_window(
        self, harness: Harness, open_registration: str
    ) -> None:
        client = idp._client()
        claims_before = set(stores.username_claims.keys())
        ticket = _offered_ticket(_unlinked_callback(client, harness))
        harness.clock.now += OAUTH_CONVERSION_TTL_SECONDS + 1

        response = _convert(client, ticket)

        assert response.status_code == 401
        assert response.json() == {"detail": "Conversion failed"}
        assert set(stores.username_claims.keys()) == claims_before
        assert _links_for(_SUBJECT) == []

    def test_pending_tickets_are_bounded_and_expire(self) -> None:
        clock = _Clock()
        store = PendingConversionStore(clock, max_entries=2)
        identity = oauth_login.OAuthIdentity(provider=_PROVIDER, sub="s")
        first = store.issue(_PROVIDER, identity)
        clock.now += 1
        second = store.issue(_PROVIDER, identity)
        clock.now += 1
        third = store.issue(_PROVIDER, identity)  # evicts the oldest
        assert store.pending_count() == 2
        assert store.consume(first, _PROVIDER) is None
        assert store.consume(third, "other") is None  # other provider: gone too
        assert store.consume(third, _PROVIDER) is None
        assert store.consume(second, _PROVIDER) == identity
        assert store.consume(second, _PROVIDER) is None
        assert store.consume("", _PROVIDER) is None
        assert store.consume("x" * 129, _PROVIDER) is None
        with pytest.raises(ValueError):
            PendingConversionStore(clock, max_entries=0)


class TestConversionRequiresTheServerVerifiedTicket:
    def test_convert_creates_an_isolated_account_link_default_workspace_and_session(
        self, harness: Harness, open_registration: str
    ) -> None:
        client = idp._client()
        users_before = set(stores.users.keys())
        sessions_before = set(stores.sessions.keys())
        ticket = _offered_ticket(_unlinked_callback(client, harness))

        response = _convert(client, ticket)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is True
        user = body["user"]
        assert user["username"] == "Ada-Lovelace"
        assert user["role"] == "user"
        assert user["permissions"] == []
        assert body["workspace_created"] is True
        assert body["workspace_id"]

        # One new account, role=user, no permissions, provider-only sign-in.
        account = username_registry.get_user(user["id"])
        assert account is not None and account.is_active
        assert account.password_hash == EXTERNAL_CONVERSION_PASSWORD_HASH
        assert set(stores.users.keys()) - users_before == {user["id"]}

        # The verified identity — and nothing the client chose — is linked.
        links = _links_for(_SUBJECT)
        assert [link["local_user_id"] for link in links] == [user["id"]]
        assert links[0]["provider"] == _PROVIDER

        # One isolated personal Workspace, owned by the new account alone, and
        # it is the account's canonical default: asking again yields the same one.
        views = asyncio.run(list_views_for_user(user["id"]))
        assert [view.id for view in views] == [body["workspace_id"]]
        assert [(m.user_id, m.role) for m in views[0].members] == [(user["id"], "owner")]
        again = asyncio.run(default_workspace.resolve_default_workspace(user["id"]))
        assert again.id == body["workspace_id"]

        # One ordinary session, issued through the canonical boundary; the
        # spent ticket's cookie is cleared in the same response.
        assert set(stores.sessions.keys()) - sessions_before == {client.cookies.get("hive_session")}
        set_cookie = response.headers["set-cookie"]
        assert "hive_session=" in set_cookie
        assert f"{_COOKIE}=" in set_cookie and "Max-Age=0" in set_cookie
        assert client.get("/v1/auth/whoami").json()["user"]["id"] == user["id"]
        assert response.headers["cache-control"] == "no-store"
        assert harness.service._conversions.pending_count() == 0

        # Audit: the conversion is reconstructible without token material.
        converted = _audit("auth.external.convert")
        assert [entry["detail"]["reason"] for entry in converted] == ["converted"]
        detail = converted[0]["detail"]
        assert detail["provider"] == _PROVIDER
        assert detail["subject"] == _SUBJECT
        assert detail["local_user_id"] == user["id"]
        assert detail["workspace_id"] == body["workspace_id"]
        assert detail["registration_mode"] == "open"
        assert "access_token" not in str(detail) and "id_token" not in str(detail)
        linked = _audit("auth.oauth.link")
        assert [entry["detail"]["reason"] for entry in linked] == ["linked"]
        assert linked[0]["detail"]["local_user_id"] == user["id"]
        assert _audit("auth.external.convert.failed") == []

    def test_client_asserted_subject_cannot_create_or_pre_link_an_account(
        self, harness: Harness, open_registration: str
    ) -> None:
        """The pre-hijack regression: no OAuth, just a victim's subject in the body."""
        users_before = set(stores.users.keys())
        sessions_before = set(stores.sessions.keys())

        attacker = idp._client()
        asserted = attacker.post(
            _CONVERT_PATH,
            json={"subject": _SUBJECT, "display_name": "Mallory", "email_verified": True},
        )
        forged = _convert(attacker, "forged-ticket-value", subject=_SUBJECT)
        forged_cookie = idp._client().post(
            _CONVERT_PATH,
            json={"ticket": "forged-ticket-value"},
            headers={"cookie": f"{_COOKIE}=forged-ticket-value"},
        )

        for response in (asserted, forged, forged_cookie):
            assert response.status_code in (401, 422), response.text
            assert "hive_session=" not in response.headers.get("set-cookie", "")
        assert set(stores.users.keys()) == users_before
        assert set(stores.sessions.keys()) == sessions_before
        assert _links_for(_SUBJECT) == []

        # The real principal's genuine login is still an unlinked refusal —
        # it did not land in an account someone else made off their subject.
        victim = idp._client()
        login = _unlinked_callback(victim, harness)
        _offered_ticket(login)
        assert set(stores.sessions.keys()) == sessions_before
        assert "hive_session=" not in login.headers.get("set-cookie", "")

    def test_ticket_is_browser_bound(self, harness: Harness, open_registration: str) -> None:
        client = idp._client()
        ticket = _offered_ticket(_unlinked_callback(client, harness))
        users_before = set(stores.users.keys())

        # The handle alone, from a client that did not complete the callback.
        stolen = idp._client().post(_CONVERT_PATH, json={"ticket": ticket})
        # The right cookie with the wrong body value.
        mismatched = client.post(_CONVERT_PATH, json={"ticket": "another-value"})
        # A cookie for a different provider than the one in the path.
        cross_provider = client.post(
            "/v1/auth/oauth/other/convert",
            json={"ticket": ticket},
            headers={"cookie": f"{oauth_conversion_cookie_name('other')}={ticket}"},
        )

        for response in (stolen, mismatched, cross_provider):
            assert response.status_code in (401, 403), response.text
            assert "hive_session=" not in response.headers.get("set-cookie", "")
        assert set(stores.users.keys()) == users_before
        assert _links_for(_SUBJECT) == []
        # Nothing about the attempt leaked the handle into the audit log.
        assert ticket not in str(list(stores.audit_log.values()))

    def test_ticket_is_single_use(self, harness: Harness, open_registration: str) -> None:
        client = idp._client()
        ticket = _offered_ticket(_unlinked_callback(client, harness))
        assert _convert(client, ticket).status_code == 200
        users_after_first = set(stores.users.keys())

        replay = idp._client().post(
            _CONVERT_PATH, json={"ticket": ticket}, headers={"cookie": f"{_COOKIE}={ticket}"}
        )

        assert replay.status_code == 401
        assert set(stores.users.keys()) == users_after_first
        assert len(_links_for(_SUBJECT)) == 1


class TestConversionAdmissionIsTheRegistrationPolicy:
    def test_policy_is_re_evaluated_when_the_ticket_is_presented(
        self, harness: Harness, open_registration: str
    ) -> None:
        client = idp._client()
        ticket = _offered_ticket(_unlinked_callback(client, harness))
        registration_policy.set_mode("closed", actor="test:conversion")
        users_before = set(stores.users.keys())

        response = _convert(client, ticket)

        assert response.status_code == 403
        assert response.json() == {"detail": "Registration is closed on this hive."}
        assert set(stores.users.keys()) == users_before
        assert _links_for(_SUBJECT) == []
        refused = _audit("auth.external.convert.refused")
        assert [entry["detail"]["registration_reason"] for entry in refused] == ["closed"]
        assert [_audit("auth.external.convert.failed")[-1]["detail"]["reason"]] == [
            "registration_refused"
        ]
        # The attempt spent the ticket: the policy answer is not a retry loop.
        assert harness.service._conversions.pending_count() == 0

    def test_an_invitation_admits_conversion_once_the_policy_tightened(
        self, harness: Harness, open_registration: str
    ) -> None:
        # Tickets are offered while registration is open; the policy can
        # tighten before the person answers, and is re-evaluated on presentation.
        # Each browser holds only its own callback's ticket.
        browsers = [idp._client() for _ in range(3)]
        tickets = [
            _offered_ticket(_unlinked_callback(browser, harness, subject=f"external-subject-{n}"))
            for n, browser in enumerate(browsers, start=1)
        ]
        invitation = registration_policy.issue_invitation(actor="admin:test")
        registration_policy.set_mode("closed", actor="test:conversion")
        users_before = set(stores.users.keys())

        without_token = _convert(browsers[0], tickets[0])
        assert without_token.status_code == 403
        assert without_token.json() == {"detail": "Registration is closed on this hive."}

        with_token = _convert(browsers[1], tickets[1], invitation_token=invitation["token"])
        assert with_token.status_code == 200, with_token.text
        user_id = with_token.json()["user"]["id"]
        assert set(stores.users.keys()) - users_before == {user_id}
        assert [link["local_user_id"] for link in _links_for("external-subject-2")] == [user_id]
        converted = _audit("auth.external.convert")
        assert converted[-1]["detail"]["registration_mode"] == "closed"
        assert converted[-1]["detail"]["reason"] == "converted"

        # The token is spent exactly once, as on /register.
        reused = _convert(browsers[2], tickets[2], invitation_token=invitation["token"])
        assert reused.status_code == 403
        assert reused.json() == {"detail": "Invalid or expired invitation."}
        assert _links_for("external-subject-3") == []
        assert set(stores.users.keys()) - users_before == {user_id}


class TestConversionIsUniqueAndDeterministicUnderRaces:
    def test_a_taken_username_is_a_refusal_not_a_suffixed_second_account(
        self, harness: Harness, open_registration: str
    ) -> None:
        # A case-variant of the derived name is the same claim (#1248).
        username_registry.create_users([_account("someone-else", "ada-lovelace")])
        client = idp._client()
        ticket = _offered_ticket(_unlinked_callback(client, harness))
        users_before = set(stores.users.keys())

        response = _convert(client, ticket)

        assert response.status_code == 409
        assert response.json() == {"detail": "Conversion failed: username_allocation_failed"}
        assert set(stores.users.keys()) == users_before
        assert _links_for(_SUBJECT) == []
        failed = _audit("auth.external.convert")
        assert failed[-1]["detail"]["reason"] == "username_allocation_failed"
        assert failed[-1]["detail"]["username"] == "Ada-Lovelace"

    def test_concurrent_conversion_of_one_principal_makes_exactly_one_account(
        self, harness: Harness, open_registration: str
    ) -> None:
        # Two genuine logins by the same person (two devices) leave two live
        # tickets; both are presented at once, and the second one twice.
        first = _offered_ticket(_unlinked_callback(idp._client(), harness))
        second = _offered_ticket(_unlinked_callback(idp._client(), harness))
        users_before = set(stores.users.keys())
        service = harness.service

        async def race() -> list[Any]:
            return await asyncio.gather(
                service.convert_external_principal(provider=_PROVIDER, ticket=first),
                service.convert_external_principal(provider=_PROVIDER, ticket=second),
                service.convert_external_principal(provider=_PROVIDER, ticket=second),
                return_exceptions=True,
            )

        outcomes = asyncio.run(race())

        created = set(stores.users.keys()) - users_before
        assert len(created) == 1, outcomes
        (user_id,) = created
        assert [link["local_user_id"] for link in _links_for(_SUBJECT)] == [user_id]
        results = [o for o in outcomes if isinstance(o, oauth_login.OAuthLoginResult)]
        refusals = [o for o in outcomes if isinstance(o, OAuthLoginDenied)]
        assert len(results) + len(refusals) == 3
        assert all(
            isinstance(o, (oauth_login.OAuthLoginResult, OAuthLoginDenied)) for o in outcomes
        )
        # Whoever got there first converted; the other live ticket resolved to
        # the same account or was refused with a named, deterministic reason.
        assert results and all(r.user.id == user_id for r in results)
        reasons = sorted(o.reason for o in refusals)
        assert "invalid" in reasons  # the replayed ticket
        assert set(reasons) <= {"invalid", "username_allocation_failed", "link_conflict"}
        assert [
            e["detail"]["reason"]
            for e in _audit("auth.external.convert")
            if e["detail"]["subject"] == _SUBJECT
        ].count("converted") == 1
        assert len(_workspaces_of(user_id)) == 1

    def test_a_second_live_ticket_for_a_converted_principal_returns_the_same_account(
        self, harness: Harness, open_registration: str
    ) -> None:
        # Two devices each completed a callback before either answered.
        phone, laptop = idp._client(), idp._client()
        phone_ticket = _offered_ticket(_unlinked_callback(phone, harness))
        laptop_ticket = _offered_ticket(_unlinked_callback(laptop, harness))
        first = _convert(phone, phone_ticket)
        assert first.status_code == 200
        users_after_first = set(stores.users.keys())

        second = _convert(laptop, laptop_ticket)

        assert second.status_code == 200, second.text
        assert second.json()["user"]["id"] == first.json()["user"]["id"]
        # Nothing new was created: the second device is signed into the one
        # account and reports no Workspace of its own.
        assert second.json()["workspace_created"] is False
        assert second.json()["workspace_id"] is None
        assert set(stores.users.keys()) == users_after_first
        assert len(_workspaces_of(first.json()["user"]["id"])) == 1
        assert [e["detail"]["reason"] for e in _audit("auth.external.convert")] == [
            "converted",
            "already_linked",
        ]
        # Both devices now hold a session for that one account, and an
        # ordinary later login needs no ticket at all: the identity is linked,
        # so the callback resolves it directly.
        whoami = laptop.get("/v1/auth/whoami").json()
        assert whoami["user"]["id"] == first.json()["user"]["id"]
        login = _unlinked_callback(idp._client(), harness)
        assert login.status_code == 303
        assert "hive_session=" in login.headers["set-cookie"]

    def test_losing_the_link_race_adopts_the_winners_account_and_rolls_back(
        self, harness: Harness, open_registration: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        winner = _account("race-winner", "race-winner")
        username_registry.create_users([winner])
        original_link = harness.links.link
        users_before = set(stores.users.keys())

        async def racing_link(provider: str, sub: str, user_id: str) -> None:
            # A concurrent login wins the identity between our resolve and link.
            await original_link(provider, sub, winner.id)
            raise oauth_login.IdentityLinkConflictError("identity is already linked")

        monkeypatch.setattr(harness.links, "link", racing_link)
        client = idp._client()
        ticket = _offered_ticket(_unlinked_callback(client, harness))

        response = _convert(client, ticket)

        assert response.status_code == 200, response.text
        assert response.json()["user"]["id"] == winner.id
        assert set(stores.users.keys()) == users_before  # the loser's account was rolled back
        assert [link["local_user_id"] for link in _links_for(_SUBJECT)] == [winner.id]
        assert (
            _audit("auth.external.convert")[-1]["detail"]["reason"] == "superseded_by_existing_link"
        )

    def test_losing_the_link_race_to_an_inactive_account_refuses(
        self, harness: Harness, open_registration: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        disabled = _account("disabled-holder", "disabled-holder", active=False)
        username_registry.create_users([disabled])
        original_link = harness.links.link
        users_before = set(stores.users.keys())

        async def racing_link(provider: str, sub: str, user_id: str) -> None:
            await original_link(provider, sub, disabled.id)
            raise oauth_login.IdentityLinkConflictError("identity is already linked")

        monkeypatch.setattr(harness.links, "link", racing_link)
        client = idp._client()
        ticket = _offered_ticket(_unlinked_callback(client, harness))

        response = _convert(client, ticket)

        assert response.status_code == 409
        assert response.json() == {"detail": "Conversion failed: link_conflict"}
        assert set(stores.users.keys()) == users_before
        assert "hive_session=" not in response.headers.get("set-cookie", "")


class TestConversionLeavesNoPartialStateAndNothingGatesOnAdoption:
    def test_workspace_failure_rolls_back_the_account_and_the_link(
        self, harness: Harness, open_registration: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        users_before = set(stores.users.keys())
        claims_before = set(stores.username_claims.keys())
        client = idp._client()
        ticket = _offered_ticket(_unlinked_callback(client, harness))

        async def unavailable(user_id: str) -> None:
            raise RuntimeError("workspace authority unavailable")

        monkeypatch.setattr(oauth_login, "resolve_default_workspace", unavailable)
        response = _convert(client, ticket)

        assert response.status_code == 503
        assert response.json() == {"detail": "Conversion could not complete; please retry."}
        assert set(stores.users.keys()) == users_before
        assert set(stores.username_claims.keys()) == claims_before
        assert _links_for(_SUBJECT) == []
        assert "hive_session=" not in response.headers.get("set-cookie", "")
        reasons = [entry["detail"]["reason"] for entry in _audit("auth.external.convert")]
        assert "workspace_creation_failed" in reasons
        # The rolled-back link is on the record too.
        assert [e["detail"]["reason"] for e in _audit("auth.oauth.link")] == ["linked", "unlinked"]

    def test_unlink_never_removes_a_link_another_account_won(
        self, harness: Harness, open_registration: str
    ) -> None:
        holder = _account("holder", "holder")
        username_registry.create_users([holder])
        asyncio.run(harness.links.link(_PROVIDER, _SUBJECT, holder.id))

        assert asyncio.run(harness.links.unlink(_PROVIDER, _SUBJECT, "someone-else")) is False
        assert _links_for(_SUBJECT)  # untouched
        assert asyncio.run(harness.links.unlink(_PROVIDER, _SUBJECT, holder.id)) is True
        assert asyncio.run(harness.links.unlink(_PROVIDER, _SUBJECT, holder.id)) is False
        assert _links_for(_SUBJECT) == []

    def test_opting_out_leaves_the_completed_interaction_untouched(
        self, harness: Harness, open_registration: str
    ) -> None:
        """Declining is simply never presenting the ticket; nothing else happens."""
        client = idp._client()
        users_before = set(stores.users.keys())
        sessions_before = set(stores.sessions.keys())
        claims_before = set(stores.username_claims.keys())
        _unlinked_callback(client, harness)
        audit_before = len(stores.audit_log)

        harness.clock.now += OAUTH_CONVERSION_TTL_SECONDS + 1  # the offer lapses

        assert harness.service._conversions.pending_count() == 0
        assert set(stores.users.keys()) == users_before
        assert set(stores.sessions.keys()) == sessions_before
        assert set(stores.username_claims.keys()) == claims_before
        assert _links_for(_SUBJECT) == []
        assert len(stores.audit_log) == audit_before  # no conversion, so no conversion audit
        assert (
            _audit("auth.external.convert") == [] and _audit("auth.external.convert.failed") == []
        )
        # And the interaction that completed — the provider login — remains
        # exactly as refused: a later login by the same person is offered again.
        assert _offered_ticket(_unlinked_callback(client, harness))

    def test_converted_account_inherits_no_membership_roles_or_interactions(
        self, harness: Harness, open_registration: str
    ) -> None:
        # An existing privileged account is neither joined to nor copied
        # from: the new account gets no role, permission, Workspace or session
        # beyond the isolated ones conversion creates (#491: email is a
        # contact, never an identity key).
        neighbour = _account("same-email-neighbour", "neighbour-admin", role="admin")
        username_registry.create_users([neighbour])
        neighbour_workspaces_before = _workspaces_of(neighbour.id)
        client = idp._client()
        ticket = _offered_ticket(_unlinked_callback(client, harness))

        response = _convert(client, ticket)

        assert response.status_code == 200, response.text
        user = response.json()["user"]
        assert user["id"] != neighbour.id
        assert user["role"] == "user" and user["permissions"] == []
        assert _workspaces_of(neighbour.id) == neighbour_workspaces_before
        views = asyncio.run(list_views_for_user(user["id"]))
        assert [m.user_id for view in views for m in view.members] == [user["id"]]
        kept = username_registry.get_user(neighbour.id)
        assert kept is not None and kept.role == "admin" and kept.permissions == ["*"]


class TestConversionBoundary:
    def test_attempts_are_throttled_at_the_anonymous_boundary(
        self, harness: Harness, open_registration: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A tight per-client budget with no progressive delay, so the refusal
        # is reached deterministically and quickly.
        monkeypatch.setattr(
            auth_routes,
            "_OAUTH_CALLBACK_THROTTLE",
            AuthThrottle(
                AuthLimits(
                    per_client=3, per_account=512, global_failures=512, max_delay_seconds=0.0
                )
            ),
        )
        client = idp._client()
        statuses = [_convert(client, "no-such-ticket").status_code for _ in range(4)]
        # Three anonymous attempts are charged; the fourth is refused before
        # any ticket work. Like the callback boundary, the throttle refusal is
        # not audited (no amplification), and the handle is never logged.
        assert statuses == [401, 401, 401, 429]
        failures = _audit("auth.external.convert.failed")
        assert [entry["detail"]["reason"] for entry in failures] == ["invalid"] * 3
        assert "no-such-ticket" not in str(list(stores.audit_log.values()))

    def test_unknown_provider_is_refused_by_the_middleware_first(
        self, harness: Harness, open_registration: str
    ) -> None:
        client = idp._client()
        response = client.post("/v1/auth/oauth/unknown/convert", json={"ticket": "x"})
        assert response.status_code == 401  # not public: the middleware refuses first
        assert response.json() == {"detail": "Authentication required"}

    def test_unexpected_service_failure_is_a_sanitized_500(
        self, harness: Harness, open_registration: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = idp._client()
        ticket = _offered_ticket(_unlinked_callback(client, harness))

        async def explode(
            *, provider: str, ticket: str, invitation_token: str | None = None
        ) -> None:
            raise RuntimeError("sentinel-internal-detail")

        monkeypatch.setattr(harness.service, "convert_external_principal", explode)
        response = _convert(client, ticket)

        assert response.status_code == 500
        assert response.json() == {"detail": "Conversion failed"}
        assert "sentinel-internal-detail" not in response.text
        assert "hive_session=" not in response.headers.get("set-cookie", "")
        assert _audit("auth.external.convert.failed")[-1]["detail"]["reason"] == "internal_error"
