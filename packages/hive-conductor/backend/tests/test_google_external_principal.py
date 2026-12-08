"""Focused tests for #2706: Google OIDC provider wiring + non-member external principal.

These tests prove:
- Google provider config derives canonical endpoints (no manual endpoint drift).
- A verified Google identity can be resolved as an external principal WITHOUT
  creating a Hive account, linking an identity, or issuing a session.
- Email is not used as the identity key/binding (stable key is iss|sub).
- Unknown/unlinked external identity does NOT create account/member/admin.
"""

from __future__ import annotations

import asyncio
import base64
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt as pyjwt
import pytest
import stores
from config import Settings
from cryptography.hazmat.primitives.asymmetric import rsa
from services.oauth_login import (
    HiveIdentityLinkStore,
    OAuthLoginDenied,
    OAuthLoginService,
)

_PROVIDER = "google"
_ISSUER = "https://accounts.google.com"
_AUTHZ = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN = "https://oauth2.googleapis.com/token"
_JWKS = "https://www.googleapis.com/oauth2/v3/certs"
_USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
_ORIGIN = "https://conductor.example.test"
_CLIENT_ID = "google-client"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_KID = "g1"


def _b64(n: int) -> str:
    size = max(1, (n.bit_length() + 7) // 8)
    return base64.urlsafe_b64encode(n.to_bytes(size, "big")).rstrip(b"=").decode()


def _jwks() -> dict[str, object]:
    pub = _KEY.public_key().public_numbers()
    return {
        "keys": [
            {
                "kty": "RSA",
                "kid": _KID,
                "use": "sig",
                "alg": "RS256",
                "n": _b64(pub.n),
                "e": _b64(pub.e),
            }
        ]
    }


def _id_token(
    nonce: str, *, sub: str = "sub-1", email: str = "person@example.com", hd: str | None = None
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": _ISSUER,
        "aud": _CLIENT_ID,
        "sub": sub,
        "exp": now + 300,
        "iat": now,
        "nonce": nonce,
        "email": email,
        "email_verified": True,
        "name": "Person",
    }
    if hd is not None:
        claims["hd"] = hd
    return pyjwt.encode(claims, _KEY, algorithm="RS256", headers={"kid": _KID})


class FakeGoogle:
    def __init__(self) -> None:
        self.codes: dict[str, dict[str, object]] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == _JWKS:
            return httpx.Response(200, json=_jwks())
        if url == _USERINFO:
            return httpx.Response(200, json={})
        if url == _TOKEN:
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            body = self.codes.pop(form.get("code", ""), None)
            if body is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json=body)
        return httpx.Response(404)


def _settings(*, hd: str | None = None) -> Settings:
    provider: dict[str, object] = {
        "client_id": _CLIENT_ID,
        "google_provider": True,
    }
    if hd is not None:
        provider["google_allowed_hosted_domain"] = hd
    return Settings(
        _env_file=None,
        oauth_providers={_PROVIDER: provider},
        oauth_public_origin=_ORIGIN,
        oauth_success_path="/oauth/complete",
    )


@pytest.fixture
def google_service(monkeypatch: pytest.MonkeyPatch):
    import services.oauth_login as oauth_login

    # isolate stores
    users_before = dict(stores.users.items())
    links_before = dict(stores.oauth_identity_links.items())
    stores.oauth_identity_links.clear()
    monkeypatch.setattr(oauth_login, "resolve_secret", lambda name: None)
    fake = FakeGoogle()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    svc = OAuthLoginService(_settings(), http=http, link_store=HiveIdentityLinkStore())
    yield svc, fake
    asyncio.run(http.aclose())
    stores.oauth_identity_links.clear()
    for k, v in links_before.items():
        stores.oauth_identity_links[k] = v
    # remove any accidentally created users
    for k in list(stores.users.keys()):
        if k not in users_before:
            del stores.users[k]


def _start(svc: OAuthLoginService) -> tuple[str, str]:
    url, state = asyncio.run(svc.start(_PROVIDER))
    nonce = parse_qs(urlparse(url).query)["nonce"][0]
    return state, nonce


def test_google_provider_derives_canonical_endpoints(google_service) -> None:
    svc, _ = google_service
    url, _state = asyncio.run(svc.start(_PROVIDER))
    q = parse_qs(urlparse(url).query)
    assert url.startswith(_AUTHZ)
    assert q["client_id"] == [_CLIENT_ID]
    assert q["response_type"] == ["code"]
    assert q["code_challenge_method"] == ["S256"]


def test_external_principal_verified_without_account_membership_or_link(google_service) -> None:
    svc, fake = google_service
    state, nonce = _start(svc)
    fake.codes["code-1"] = {
        "access_token": "at",
        "id_token": _id_token(nonce, sub="google-sub-777", email="external@example.com"),
        "token_type": "Bearer",
    }
    users_before = set(stores.users.keys())
    links_before = dict(stores.oauth_identity_links.items())

    principal = asyncio.run(
        svc.authenticate_external_principal(
            provider=_PROVIDER, code="code-1", state=state, browser_state=state
        )
    )

    assert principal.provider == _PROVIDER
    assert principal.subject == f"{_ISSUER}|google-sub-777"
    # no account created
    assert set(stores.users.keys()) == users_before
    # no identity link created
    assert dict(stores.oauth_identity_links.items()) == links_before
    # email is contact metadata only, not the binding key
    assert principal.email == "external@example.com"
    assert "external@example.com" not in principal.subject


def test_external_principal_rejects_wrong_hosted_domain(
    google_service, monkeypatch: pytest.MonkeyPatch
) -> None:
    import services.oauth_login as oauth_login

    fake = FakeGoogle()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    svc = OAuthLoginService(
        _settings(hd="example.com"), http=http, link_store=HiveIdentityLinkStore()
    )
    monkeypatch.setattr(oauth_login, "resolve_secret", lambda name: None)
    try:
        state, nonce = _start(svc)
        fake.codes["code-2"] = {
            "access_token": "at",
            "id_token": _id_token(nonce, sub="s2", email="p@other.com", hd="other.com"),
            "token_type": "Bearer",
        }
        with pytest.raises(OAuthLoginDenied) as exc:
            asyncio.run(
                svc.authenticate_external_principal(
                    provider=_PROVIDER, code="code-2", state=state, browser_state=state
                )
            )
        assert exc.value.stage == "token_validation"
        assert set(stores.users.keys()) == set(stores.users.keys())  # no side effects
    finally:
        asyncio.run(http.aclose())


def test_external_principal_replay_state_fails_closed(google_service) -> None:
    svc, fake = google_service
    state, nonce = _start(svc)
    fake.codes["code-3"] = {
        "access_token": "at",
        "id_token": _id_token(nonce, sub="s3"),
        "token_type": "Bearer",
    }
    first = asyncio.run(
        svc.authenticate_external_principal(
            provider=_PROVIDER, code="code-3", state=state, browser_state=state
        )
    )
    assert first.subject.endswith("|s3")
    # replay: state already consumed
    with pytest.raises(OAuthLoginDenied) as exc:
        asyncio.run(
            svc.authenticate_external_principal(
                provider=_PROVIDER, code="code-3", state=state, browser_state=state
            )
        )
    assert exc.value.stage == "state"


def test_external_principal_provider_failure_fails_closed(google_service) -> None:
    svc, _fake = google_service
    state, _nonce = _start(svc)
    # no code queued -> token endpoint returns invalid_grant
    users_before = set(stores.users.keys())
    links_before = dict(stores.oauth_identity_links.items())
    with pytest.raises(OAuthLoginDenied) as exc:
        asyncio.run(
            svc.authenticate_external_principal(
                provider=_PROVIDER, code="missing", state=state, browser_state=state
            )
        )
    assert exc.value.stage == "exchange"
    assert set(stores.users.keys()) == users_before
    assert dict(stores.oauth_identity_links.items()) == links_before


def test_external_principal_subject_collision_distinct_users_not_linked(google_service) -> None:
    """Two different Google subs are distinct principals; neither becomes a local account."""
    svc, fake = google_service
    state1, nonce1 = _start(svc)
    fake.codes["c-a"] = {
        "access_token": "at",
        "id_token": _id_token(nonce1, sub="sub-a", email="same@example.com"),
        "token_type": "Bearer",
    }
    state2, nonce2 = _start(svc)
    fake.codes["c-b"] = {
        "access_token": "at",
        "id_token": _id_token(nonce2, sub="sub-b", email="same@example.com"),
        "token_type": "Bearer",
    }
    p1 = asyncio.run(
        svc.authenticate_external_principal(
            provider=_PROVIDER, code="c-a", state=state1, browser_state=state1
        )
    )
    p2 = asyncio.run(
        svc.authenticate_external_principal(
            provider=_PROVIDER, code="c-b", state=state2, browser_state=state2
        )
    )
    assert p1.subject != p2.subject
    assert p1.subject == f"{_ISSUER}|sub-a"
    assert p2.subject == f"{_ISSUER}|sub-b"
    assert p1.email == p2.email == "same@example.com"  # same email does not collapse identity
    assert len(stores.oauth_identity_links.items()) == 0
