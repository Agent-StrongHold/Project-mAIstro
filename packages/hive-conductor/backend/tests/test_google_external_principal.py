"""Focused tests for #2706: Google OIDC provider wiring + non-member external principal.

These tests prove:
- Google provider config derives canonical endpoints (no manual endpoint drift).
- A verified Google identity can be resolved as an external principal WITHOUT
  creating a Hive account, linking an identity, or issuing a session.
- Email is not used as the identity key/binding (stable key is iss|sub).
- Unknown/unlinked external identity does NOT create account/member/admin.
- The Google specialization (and its hosted-domain admission) is selected by
  the settings flags under ANY provider name, and never by the name alone.
"""

from __future__ import annotations

import asyncio
import base64
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt as pyjwt
import pytest
import stores
from config import OAuthProviderSettings, Settings
from cryptography.hazmat.primitives.asymmetric import rsa
from models.schemas import HiveAccount
from pydantic import ValidationError
from services.oauth_login import (
    HiveIdentityLinkStore,
    OAuthLoginDenied,
    OAuthLoginService,
)

from maistro.auth.oauth import OAuthError

_ISSUER = "https://accounts.google.com"
_AUTHZ = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN = "https://oauth2.googleapis.com/token"
_JWKS = "https://www.googleapis.com/oauth2/v3/certs"
_USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
_ORIGIN = "https://conductor.example.test"
_CLIENT_ID = "google-client"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_KID = "g1"
# A deployment may name its Google provider anything; the literal "google" is
# not what selects the specialization.
_CORP = "googlecorp"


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
    nonce: str,
    *,
    sub: str = "sub-1",
    email: str = "person@example.com",
    hd: str | None = None,
    iss: str = _ISSUER,
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": iss,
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


def _provider_document(*, hd: str | None = None, flagged: bool = True) -> dict[str, object]:
    provider: dict[str, object] = {"client_id": _CLIENT_ID}
    if flagged:
        provider["google_provider"] = True
    if hd is not None:
        provider["google_allowed_hosted_domain"] = hd
    return provider


def _settings(
    *,
    hd: str | None = None,
    name: str = "google",
    provider: dict[str, object] | None = None,
) -> Settings:
    return Settings(
        _env_file=None,
        oauth_providers={name: provider if provider is not None else _provider_document(hd=hd)},
        oauth_public_origin=_ORIGIN,
        oauth_success_path="/oauth/complete",
    )


def _build_service(settings: Settings) -> tuple[OAuthLoginService, FakeGoogle]:
    # No client_secret_vault_key is configured, so the secret resolver is never
    # consulted and nothing needs patching.
    fake = FakeGoogle()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    return OAuthLoginService(settings, http=http, link_store=HiveIdentityLinkStore()), fake


def _start(svc: OAuthLoginService, provider: str = "google") -> tuple[str, str]:
    url, state = asyncio.run(svc.start(provider))
    nonce = parse_qs(urlparse(url).query)["nonce"][0]
    return state, nonce


def _external(svc: OAuthLoginService, provider: str, code: str, state: str):
    return asyncio.run(
        svc.authenticate_external_principal(
            provider=provider, code=code, state=state, browser_state=state
        )
    )


@pytest.fixture
def google_service():
    # isolate stores
    users_before = dict(stores.users.items())
    links_before = dict(stores.oauth_identity_links.items())
    stores.oauth_identity_links.clear()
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
            stores.users.pop(k, None)


def test_google_provider_derives_canonical_endpoints(google_service) -> None:
    svc, _ = google_service
    url, _state = asyncio.run(svc.start("google"))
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

    principal = _external(svc, "google", "code-1", state)

    assert principal.provider == "google"
    assert principal.subject == f"{_ISSUER}|google-sub-777"
    # no account created
    assert set(stores.users.keys()) == users_before
    # no identity link created
    assert dict(stores.oauth_identity_links.items()) == links_before
    # email is contact metadata only, not the binding key
    assert principal.email == "external@example.com"
    assert "external@example.com" not in principal.subject
    # no provider token leaves the exchange
    assert not hasattr(principal, "token")
    assert principal.email_verified is True


def test_external_principal_rejects_wrong_hosted_domain(google_service) -> None:
    fake = FakeGoogle()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    svc = OAuthLoginService(
        _settings(hd="example.com"), http=http, link_store=HiveIdentityLinkStore()
    )
    users_before = set(stores.users.keys())
    links_before = dict(stores.oauth_identity_links.items())
    try:
        state, nonce = _start(svc)
        fake.codes["code-2"] = {
            "access_token": "at",
            "id_token": _id_token(nonce, sub="s2", email="p@other.com", hd="other.com"),
            "token_type": "Bearer",
        }
        with pytest.raises(OAuthLoginDenied) as exc:
            _external(svc, "google", "code-2", state)
        assert exc.value.stage == "token_validation"
        # no side effects: nothing was created, and the foreign identity is not linked
        assert set(stores.users.keys()) == users_before
        assert dict(stores.oauth_identity_links.items()) == links_before
    finally:
        asyncio.run(http.aclose())


@pytest.mark.parametrize("provider_name", ["google", _CORP, "workspace-idp"])
def test_hosted_domain_admission_holds_under_any_provider_name(provider_name: str) -> None:
    """Regression: the verifier must dispatch on the flagged provider, not on the
    literal name ``google``. Google's issuer is one constant for every Workspace,
    so the ``hd`` check is the deployment's only permitted-tenant control; a
    flagged provider that fell through to the generic verifier lost it silently.
    """
    svc, fake = _build_service(_settings(name=provider_name, hd="corp.example"))
    users_before = set(stores.users.keys())
    links_before = dict(stores.oauth_identity_links.items())
    try:
        state, nonce = _start(svc, provider_name)
        fake.codes["c-foreign"] = {
            "access_token": "at",
            "id_token": _id_token(
                nonce, sub="sub-foreign", email="attacker@evil-corp.example", hd="evil-corp.example"
            ),
            "token_type": "Bearer",
        }
        with pytest.raises(OAuthLoginDenied) as exc:
            _external(svc, provider_name, "c-foreign", state)
        assert exc.value.stage == "token_validation"
        assert set(stores.users.keys()) == users_before
        assert dict(stores.oauth_identity_links.items()) == links_before
    finally:
        asyncio.run(svc._http.aclose())


def test_missing_hosted_domain_claim_is_denied_when_admission_is_configured() -> None:
    """A consumer ``@gmail.com`` token carries no ``hd``; it must not pass a
    Workspace-restricted deployment (absence is not wildcard)."""
    svc, fake = _build_service(_settings(name=_CORP, hd="corp.example"))
    try:
        state, nonce = _start(svc, _CORP)
        fake.codes["c-nohd"] = {
            "access_token": "at",
            "id_token": _id_token(nonce, sub="sub-nohd", email="someone@gmail.com", hd=None),
            "token_type": "Bearer",
        }
        with pytest.raises(OAuthLoginDenied) as exc:
            _external(svc, _CORP, "c-nohd", state)
        assert exc.value.stage == "token_validation"
    finally:
        asyncio.run(svc._http.aclose())


@pytest.mark.parametrize("provider_name", [_CORP, "workspace-idp"])
def test_flagged_provider_yields_stable_iss_sub_subject_under_any_name(provider_name: str) -> None:
    """Positive path: a flagged provider under a non-literal name is verified by
    the Google specialization and carries the ``iss|sub`` stable key."""
    svc, fake = _build_service(_settings(name=provider_name, hd="corp.example"))
    try:
        state, nonce = _start(svc, provider_name)
        fake.codes["c-ok"] = {
            "access_token": "at",
            "id_token": _id_token(
                nonce, sub="google-sub-9", email="person@corp.example", hd="CORP.example"
            ),
            "token_type": "Bearer",
        }
        principal = _external(svc, provider_name, "c-ok", state)
        assert principal.provider == provider_name
        assert principal.subject == f"{_ISSUER}|google-sub-9"
        assert "person@corp.example" not in principal.subject
        assert len(stores.oauth_identity_links.items()) == 0
    finally:
        asyncio.run(svc._http.aclose())


def test_unconstrained_flagged_provider_still_normalizes_the_stable_subject() -> None:
    """``google_provider`` without a hosted domain admits any Google account but
    still resolves identity to ``iss|sub`` (never the raw pairwise ``sub``)."""
    svc, fake = _build_service(_settings(name=_CORP))
    try:
        state, nonce = _start(svc, _CORP)
        fake.codes["c-open"] = {
            "access_token": "at",
            "id_token": _id_token(nonce, sub="open-sub", hd="anywhere.example"),
            "token_type": "Bearer",
        }
        principal = _external(svc, _CORP, "c-open", state)
        assert principal.subject == f"{_ISSUER}|open-sub"
    finally:
        asyncio.run(svc._http.aclose())


def test_provider_named_google_without_flags_keeps_generic_explicit_endpoints() -> None:
    """Backward compatibility: the specialization is opt-in through settings
    flags, never through the name. A pre-existing generic OIDC provider that
    happens to be named ``google`` keeps its explicit endpoints and is not
    silently re-keyed or re-routed to Google's canonical endpoints."""
    explicit = {
        "client_id": "c",
        "authorization_url": "https://idp.example.test/a",
        "token_url": "https://idp.example.test/t",
        "jwks_url": "https://idp.example.test/j",
        "issuer": "https://idp.example.test",
    }
    svc = OAuthLoginService(_settings(name="google", provider=explicit), http=httpx.AsyncClient())
    config = svc._client._provider("google")
    assert config.authorization_url == explicit["authorization_url"]
    assert config.token_url == explicit["token_url"]
    assert config.jwks_url == explicit["jwks_url"]
    assert config.issuer == explicit["issuer"]


def test_external_principal_replay_state_fails_closed(google_service) -> None:
    svc, fake = google_service
    state, nonce = _start(svc)
    fake.codes["code-3"] = {
        "access_token": "at",
        "id_token": _id_token(nonce, sub="s3"),
        "token_type": "Bearer",
    }
    first = _external(svc, "google", "code-3", state)
    assert first.subject.endswith("|s3")
    # replay: state already consumed
    with pytest.raises(OAuthLoginDenied) as exc:
        _external(svc, "google", "code-3", state)
    assert exc.value.stage == "state"


def test_external_principal_browser_state_mismatch_fails_closed(google_service) -> None:
    """The callback's state must match the browser-bound cookie value. A forged
    binding is refused *before* the state is consumed, so the legitimate browser
    can still complete its own flow afterwards."""
    svc, fake = google_service
    state, nonce = _start(svc)
    fake.codes["code-4"] = {
        "access_token": "at",
        "id_token": _id_token(nonce, sub="s4"),
        "token_type": "Bearer",
    }
    with pytest.raises(OAuthLoginDenied) as exc:
        asyncio.run(
            svc.authenticate_external_principal(
                provider="google", code="code-4", state=state, browser_state="forged"
            )
        )
    assert exc.value.stage == "browser_state"
    # the code was never sent to the provider by the refused attempt, and the
    # state is still live for the browser that actually started the login
    assert "code-4" in fake.codes
    assert _external(svc, "google", "code-4", state).subject == f"{_ISSUER}|s4"
    assert len(stores.oauth_identity_links.items()) == 0


def test_external_principal_unknown_provider_is_refused(google_service) -> None:
    svc, _fake = google_service
    with pytest.raises(OAuthLoginDenied) as exc:
        _external(svc, "not-configured", "code", "state")
    assert exc.value.stage == "provider"
    assert exc.value.reason == "unknown_provider"


def test_external_principal_provider_failure_fails_closed(google_service) -> None:
    svc, _fake = google_service
    state, _nonce = _start(svc)
    # no code queued -> token endpoint returns invalid_grant
    users_before = set(stores.users.keys())
    links_before = dict(stores.oauth_identity_links.items())
    with pytest.raises(OAuthLoginDenied) as exc:
        _external(svc, "google", "missing", state)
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
    p1 = _external(svc, "google", "c-a", state1)
    p2 = _external(svc, "google", "c-b", state2)
    assert p1.subject != p2.subject
    assert p1.subject == f"{_ISSUER}|sub-a"
    assert p2.subject == f"{_ISSUER}|sub-b"
    assert p1.email == p2.email == "same@example.com"  # same email does not collapse identity
    assert len(stores.oauth_identity_links.items()) == 0


class TestGoogleProviderSettings:
    """Configuration contract for the Google specialization (#2706)."""

    def test_a_google_provider_needs_only_a_client_id_and_the_flag(self) -> None:
        provider = OAuthProviderSettings(client_id=_CLIENT_ID, google_provider=True)
        assert provider.google_provider is True
        assert provider.google_allowed_hosted_domain is None
        assert provider.entra_tenant_id is None

    def test_hosted_domain_alone_selects_the_specialization_and_is_normalized(self) -> None:
        provider = OAuthProviderSettings(
            client_id=_CLIENT_ID, google_allowed_hosted_domain=" Corp.Example "
        )
        assert provider.google_allowed_hosted_domain == "corp.example"
        assert provider.google_provider is False

    def test_a_google_provider_may_not_also_pin_endpoints(self) -> None:
        with pytest.raises(ValidationError, match="do not also set"):
            OAuthProviderSettings(
                client_id=_CLIENT_ID,
                google_provider=True,
                authorization_url=_AUTHZ,
                token_url=_TOKEN,
                jwks_url=_JWKS,
                issuer=_ISSUER,
            )

    def test_google_options_are_not_valid_for_an_entra_provider(self) -> None:
        with pytest.raises(ValidationError, match="not valid for Entra"):
            OAuthProviderSettings(
                client_id=_CLIENT_ID,
                entra_tenant_id="11111111-2222-3333-4444-555555555555",
                google_provider=True,
            )

    @pytest.mark.parametrize(
        "hd",
        ["", "   ", "corp example", "corp/example", "user@corp.example", "localhost"],
    )
    def test_hosted_domain_must_be_a_bare_domain(self, hd: str) -> None:
        with pytest.raises(ValidationError, match="bare domain"):
            OAuthProviderSettings(client_id=_CLIENT_ID, google_allowed_hosted_domain=hd)

    def test_a_provider_named_google_is_still_generic_without_the_flags(self) -> None:
        """The name alone selects nothing: explicit endpoints remain required and
        are honoured, so an existing generic ``google`` provider is unchanged."""
        with pytest.raises(ValidationError, match="are required unless entra_tenant_id"):
            OAuthProviderSettings(client_id=_CLIENT_ID)
        provider = OAuthProviderSettings(
            client_id=_CLIENT_ID,
            authorization_url="https://idp.example.test/a",
            token_url="https://idp.example.test/t",
            jwks_url="https://idp.example.test/j",
            issuer="https://idp.example.test",
        )
        assert provider.google_provider is False

    def test_a_derived_google_provider_refuses_an_explicit_userinfo_url(self) -> None:
        """userinfo_url is an endpoint URL: a derived Google provider must not
        silently discard a configured one (it would disagree with the canonical
        endpoints the verifier admits). Refused, not resolved."""
        with pytest.raises(ValidationError, match="do not also set"):
            OAuthProviderSettings(
                client_id=_CLIENT_ID,
                google_provider=True,
                userinfo_url="https://custom.example/userinfo",
            )

    def test_a_derived_entra_provider_refuses_an_explicit_userinfo_url(self) -> None:
        with pytest.raises(ValidationError, match="do not also set"):
            OAuthProviderSettings(
                client_id=_CLIENT_ID,
                entra_tenant_id="11111111-2222-3333-4444-555555555555",
                userinfo_url="https://custom.example/userinfo",
            )


def test_google_external_principal_links_and_authenticates_with_consistent_iss_sub(
    google_service,
) -> None:
    """AC4 account linking: the stable ``iss|sub`` key surfaced by
    ``authenticate_external_principal`` is the same key the explicit link flow
    persists and the same key ordinary ``authenticate`` resolves -- and it stays
    stable when the contact email changes (email is never the identity key)."""
    svc, fake = google_service

    # 1. Verified external principal: no account, no link.
    state1, nonce1 = _start(svc)
    fake.codes["c-ext"] = {
        "access_token": "at",
        "id_token": _id_token(nonce1, sub="link-sub", email="person@example.com"),
        "token_type": "Bearer",
    }
    principal = _external(svc, "google", "c-ext", state1)
    assert principal.subject == f"{_ISSUER}|link-sub"
    assert len(stores.oauth_identity_links.items()) == 0

    # 2. An existing local user explicitly links the verified identity.
    stores.users["user-link"] = HiveAccount(
        id="user-link",
        username="google-link-alice",
        password_hash="unused",
        role="user",
        is_active=True,
        permissions=[],
        did=None,
        created_at=datetime.now(UTC),
    )
    state2, nonce2 = _start(svc)
    fake.codes["c-link"] = {
        "access_token": "at",
        "id_token": _id_token(nonce2, sub="link-sub", email="person@example.com"),
        "token_type": "Bearer",
    }
    linked = asyncio.run(
        svc.link_authenticated_user(
            provider="google",
            code="c-link",
            state=state2,
            browser_state=state2,
            user_id="user-link",
        )
    )
    assert linked.subject == principal.subject
    assert linked.user.id == "user-link"
    assert len(stores.oauth_identity_links.items()) == 1

    # 3. Ordinary login resolves the same stable key to the linked user, even
    #    though the contact email changed between exchanges.
    state3, nonce3 = _start(svc)
    fake.codes["c-login"] = {
        "access_token": "at",
        "id_token": _id_token(nonce3, sub="link-sub", email="changed@example.com"),
        "token_type": "Bearer",
    }
    result = asyncio.run(
        svc.authenticate(provider="google", code="c-login", state=state3, browser_state=state3)
    )
    assert result.subject == principal.subject
    assert result.user.id == "user-link"
    assert "changed@example.com" not in result.subject


def test_external_principal_admits_short_google_issuer_form(google_service) -> None:
    """Google signs real id_tokens under both documented issuer spellings. A
    token carrying the bare-host ``iss`` must authenticate end-to-end through
    the production path and produce the SAME durable iss|sub key as the
    canonical HTTPS form (Codex review, PR #2742)."""
    svc, fake = google_service
    users_before = set(stores.users.keys())
    links_before = dict(stores.oauth_identity_links.items())

    state, nonce = _start(svc)
    fake.codes["code-short"] = {
        "access_token": "at",
        "id_token": _id_token(nonce, sub="short-iss-sub", iss="accounts.google.com"),
        "token_type": "Bearer",
    }
    principal = _external(svc, "google", "code-short", state)

    assert principal.provider == "google"
    # Canonicalized: the durable key is identical to the canonical spelling's.
    assert principal.subject == f"{_ISSUER}|short-iss-sub"
    # Still interaction-scoped only: no account, no identity link.
    assert set(stores.users.keys()) == users_before
    assert dict(stores.oauth_identity_links.items()) == links_before


@pytest.mark.parametrize(
    "forged_iss",
    [
        "https://evil.example.com",
        "http://accounts.google.com",
        "accounts.google.com.evil.com",
        "evil.accounts.google.com",
    ],
    ids=["other_host", "scheme_downgrade", "suffix_forgery", "prefix_forgery"],
)
def test_external_principal_rejects_forged_issuer_forms(google_service, forged_iss: str) -> None:
    """Only Google's two documented issuer spellings are admitted; every other
    ``iss`` fails closed in the cryptographic verification path, with no side
    effects."""
    svc, fake = google_service
    users_before = set(stores.users.keys())
    links_before = dict(stores.oauth_identity_links.items())

    state, nonce = _start(svc)
    fake.codes["code-forged"] = {
        "access_token": "at",
        "id_token": _id_token(nonce, sub="forged-sub", iss=forged_iss),
        "token_type": "Bearer",
    }
    with pytest.raises(OAuthLoginDenied) as exc:
        _external(svc, "google", "code-forged", state)
    assert exc.value.stage == "token_validation"
    assert set(stores.users.keys()) == users_before
    assert dict(stores.oauth_identity_links.items()) == links_before


def test_partial_provider_endpoints_fail_closed_at_configuration() -> None:
    """Defense in depth: a provider whose endpoints were not derived and are
    not fully explicit is refused at configuration time with
    ``stage=configuration`` — even if settings validation were bypassed
    (``model_construct``), the service never builds a half-configured client."""
    broken = OAuthProviderSettings.model_construct(
        client_id="broken-client",
        authorization_url="https://idp.example.test/authorize",
        token_url=None,
        jwks_url=None,
        issuer=None,
    )
    with pytest.raises(OAuthLoginDenied) as exc:
        OAuthLoginService._core_provider("broken", broken)
    assert exc.value.stage == "configuration"
    assert exc.value.reason == "missing"


def test_unresolvable_client_secret_fails_closed(google_service) -> None:
    """A vault key that resolves to nothing must deny the exchange with
    ``secret_unavailable`` — never fall back to an unauthenticated client."""
    fake = FakeGoogle()
    provider_doc = _provider_document(hd=None)
    provider_doc["client_secret_vault_key"] = "MAISTRO_TEST_UNRESOLVABLE_KEY"
    settings = Settings(
        _env_file=None,
        oauth_providers={"google": provider_doc},
        oauth_public_origin=_ORIGIN,
        oauth_success_path="/oauth/complete",
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    try:
        svc = OAuthLoginService(settings, http=http, link_store=HiveIdentityLinkStore())
        state, nonce = _start(svc)
        fake.codes["code-secret"] = {
            "access_token": "at",
            "id_token": _id_token(nonce, sub="s-secret"),
            "token_type": "Bearer",
        }
        with pytest.raises(OAuthLoginDenied) as exc:
            _external(svc, "google", "code-secret", state)
        assert exc.value.stage == "configuration"
        assert exc.value.reason == "secret_unavailable"
        # nothing was created or linked by the denied exchange
        assert len(stores.oauth_identity_links.items()) == 0
    finally:
        asyncio.run(http.aclose())


@pytest.mark.parametrize(
    "raised",
    [
        OAuthError("generic provider failure"),
        RuntimeError("unexpected internal error"),
    ],
    ids=["oauth_error", "unexpected_error"],
)
def test_exchange_failures_map_to_provider_rejected_without_side_effects(
    google_service, monkeypatch, raised: Exception
) -> None:
    """The catch-all mappings in ``authenticate_external_principal`` must turn
    any provider-stage failure — the generic OAuthError or an unexpected
    exception — into a fail-closed OAuthLoginDenied, creating no account and no
    identity link."""
    svc, fake = google_service
    state, nonce = _start(svc)
    fake.codes["code-boom"] = {
        "access_token": "at",
        "id_token": _id_token(nonce, sub="s-boom"),
        "token_type": "Bearer",
    }

    async def explode(*args: object, **kwargs: object) -> object:
        raise raised

    monkeypatch.setattr(svc._client, "exchange_code", explode)
    users_before = set(stores.users.keys())
    links_before = dict(stores.oauth_identity_links.items())
    with pytest.raises(OAuthLoginDenied) as exc:
        _external(svc, "google", "code-boom", state)
    assert exc.value.stage == "provider"
    assert exc.value.reason == "provider_rejected"
    assert set(stores.users.keys()) == users_before
    assert dict(stores.oauth_identity_links.items()) == links_before
