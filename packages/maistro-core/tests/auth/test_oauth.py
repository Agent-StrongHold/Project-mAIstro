"""Tests for maistro.auth.oauth — OAuth2 Authorization Code + PKCE (SPEC-183 / ADR-059).

Negative tests are first-class: no code path may yield a token/identity
without a verified provider response.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from dataclasses import FrozenInstanceError
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from maistro.auth.oauth import (
    IdentityLinker,
    IdentityLinkStore,
    IdTokenVerifier,
    InMemoryIdentityLinkStore,
    InMemoryStateStore,
    JWKSIdTokenVerifier,
    OAuth2Client,
    OAuthError,
    OAuthExchange,
    OAuthExchangeError,
    OAuthIdentity,
    OAuthProviderConfig,
    OAuthStateEntry,
    OAuthStateError,
    OAuthToken,
    OAuthTokenValidationError,
    StateStore,
    _validate_oidc_claims,
    begin_login,
    complete_login,
    default_id_token_verifier,
)

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

ISSUER = "https://idp.example.com"
CLIENT_ID = "maistro-client"
TOKEN_URL = "https://idp.example.com/token"
JWKS_URL = "https://idp.example.com/jwks"
USERINFO_URL = "https://idp.example.com/userinfo"
AUTHZ_URL = "https://idp.example.com/authorize"
REDIRECT_URI = "https://conductor.local/v1/auth/oauth/test/callback"

_RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_KID = "test-key-1"
# Second signing key: lets tests prove key-rotation semantics — a JWKS that
# has moved on must refuse tokens signed by the retired key.
_RSA_KEY_2 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_KID_2 = "test-key-2"


def _jwks_for(key: Any, kid: str) -> dict[str, Any]:
    pub = key.public_key().public_numbers()

    def b64(n: int, length: int) -> str:
        return base64.urlsafe_b64encode(n.to_bytes(length, "big")).rstrip(b"=").decode()

    return {
        "keys": [
            {
                "kty": "RSA",
                "kid": kid,
                "use": "sig",
                "alg": "RS256",
                "n": b64(pub.n, 256),
                "e": b64(pub.e, 3),
            }
        ]
    }


def _jwks() -> dict[str, Any]:
    return _jwks_for(_RSA_KEY, _KID)


def make_id_token(**overrides: Any) -> str:
    now = int(time.time())
    key = overrides.pop("_key", _RSA_KEY)
    kid = overrides.pop("_kid", _KID)
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": "sub-123",
        "exp": now + 300,
        "iat": now,
        "email": "alice@example.com",
        "email_verified": True,
        "name": "Alice",
    }
    claims.update(overrides)
    return pyjwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


def provider_config(**overrides: Any) -> OAuthProviderConfig:
    kwargs: dict[str, Any] = {
        "name": "test",
        "authorization_url": AUTHZ_URL,
        "token_url": TOKEN_URL,
        "client_id": CLIENT_ID,
        "jwks_url": JWKS_URL,
        "userinfo_url": USERINFO_URL,
        "issuer": ISSUER,
    }
    kwargs.update(overrides)
    return OAuthProviderConfig(**kwargs)


class FakeIdP:
    """MockTransport handler simulating the provider's token/jwks/userinfo endpoints."""

    def __init__(self) -> None:
        self.valid_codes: dict[str, dict[str, Any]] = {}  # code -> token response
        self.userinfo: dict[str, Any] = {"sub": "sub-123", "name": "Alice"}
        self.refresh_response: dict[str, Any] | None = None
        self.token_requests: list[dict[str, str]] = []
        self.jwks_status = 200
        self.jwks: dict[str, Any] = _jwks()  # swappable: key-rotation tests

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == JWKS_URL:
            return httpx.Response(self.jwks_status, json=self.jwks)
        if url == USERINFO_URL:
            return httpx.Response(200, json=self.userinfo)
        if url == TOKEN_URL:
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_requests.append(form)
            if form.get("grant_type") == "refresh_token":
                if self.refresh_response is None:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(200, json=self.refresh_response)
            code = form.get("code", "")
            body = self.valid_codes.pop(code, None)  # codes are single-use
            if body is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json=body)
        return httpx.Response(404)


def make_client(
    idp: FakeIdP,
    *,
    config: OAuthProviderConfig | None = None,
    state_store: InMemoryStateStore | None = None,
    secret: str | None = "shh-client-secret",
    verifier: Any = None,
    events: list[tuple[str, dict[str, Any]]] | None = None,
    state_ttl: float = 600.0,
    clock: Any = time.monotonic,
) -> OAuth2Client:
    cfg = config or provider_config()
    http = httpx.AsyncClient(transport=httpx.MockTransport(idp.handler))
    return OAuth2Client(
        providers={cfg.name: cfg},
        state_store=state_store or InMemoryStateStore(),
        http=http,
        secret_resolver=lambda name: secret,
        id_token_verifier=verifier or JWKSIdTokenVerifier(),
        event_emitter=(lambda name, payload: events.append((name, payload)))
        if events is not None
        else None,
        state_ttl_seconds=state_ttl,
        clock=clock,
    )


async def start_flow(client: OAuth2Client, provider: str = "test") -> tuple[str, str, str]:
    """Run authorize_url; return (state, nonce_from_url, challenge)."""
    url, state = await client.authorize_url(provider, REDIRECT_URI)
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    return state, q["nonce"], q["code_challenge"]


# ---------------------------------------------------------------------------
# authorize_url — state + PKCE S256
# ---------------------------------------------------------------------------


async def test_authorize_url_has_pkce_s256_state_and_nonce() -> None:
    store = InMemoryStateStore()
    client = make_client(FakeIdP(), state_store=store)
    url, state = await client.authorize_url("test", REDIRECT_URI)
    parsed = urlparse(url)
    q = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    assert url.startswith(AUTHZ_URL + "?")
    assert q["response_type"] == "code"
    assert q["client_id"] == CLIENT_ID
    assert q["redirect_uri"] == REDIRECT_URI
    assert q["state"] == state
    assert q["code_challenge_method"] == "S256"
    assert q["scope"] == "openid profile email"
    # the challenge must be S256(verifier) of the server-side stored verifier
    entry = await store.consume(state)
    assert entry is not None
    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(entry.code_verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    assert q["code_challenge"] == expected
    assert 43 <= len(entry.code_verifier) <= 128  # RFC 7636
    assert q["nonce"] == entry.nonce


async def test_authorize_url_unknown_provider_raises() -> None:
    client = make_client(FakeIdP())
    with pytest.raises(OAuthError):
        await client.authorize_url("nope", REDIRECT_URI)


async def test_authorize_url_states_are_unique() -> None:
    client = make_client(FakeIdP())
    _, s1 = await client.authorize_url("test", REDIRECT_URI)
    _, s2 = await client.authorize_url("test", REDIRECT_URI)
    assert s1 != s2


# ---------------------------------------------------------------------------
# exchange_code — happy path
# ---------------------------------------------------------------------------


async def test_exchange_code_happy_path_returns_verified_identity() -> None:
    idp = FakeIdP()
    events: list[tuple[str, dict[str, Any]]] = []
    client = make_client(idp, events=events)
    state, nonce, _ = await start_flow(client)
    idp.valid_codes["good-code"] = {
        "access_token": "at-secret",
        "token_type": "Bearer",
        "expires_in": 3600,
        "refresh_token": "rt-secret",
        "id_token": make_id_token(nonce=nonce),
    }
    exchange = await client.exchange_code("test", "good-code", state, REDIRECT_URI)
    assert exchange.identity == OAuthIdentity(
        provider="test",
        sub="sub-123",
        email="alice@example.com",
        email_verified=True,
        display_name="Alice",
    )
    assert exchange.token.access_token == "at-secret"
    assert exchange.token.refresh_token == "rt-secret"
    assert exchange.token.expires_in == 3600
    # PKCE verifier and secret were sent to the token endpoint
    form = idp.token_requests[-1]
    assert form["grant_type"] == "authorization_code"
    assert "code_verifier" in form
    assert form["client_secret"] == "shh-client-secret"
    # audit event emitted, and no token material in any event payload
    assert ("auth.oauth.login", {"provider": "test", "sub": "sub-123"}) in events
    dumped = json.dumps([p for _, p in events])
    assert "at-secret" not in dumped and "rt-secret" not in dumped


async def test_exchange_code_without_id_token_falls_back_to_userinfo() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    state, _, _ = await start_flow(client)
    idp.userinfo = {"id": "gh-42", "name": "Bob", "email": "bob@example.com"}
    idp.valid_codes["c"] = {"access_token": "at", "token_type": "bearer"}
    exchange = await client.exchange_code("test", "c", state, REDIRECT_URI)
    assert exchange.identity.sub == "gh-42"
    assert exchange.identity.display_name == "Bob"
    assert exchange.identity.email_verified is False


async def test_exchange_code_rejects_missing_required_id_token() -> None:
    idp = FakeIdP()
    client = make_client(idp, config=provider_config(require_id_token=True))
    state, _, _ = await start_flow(client)
    idp.valid_codes["c"] = {"access_token": "at", "token_type": "bearer"}
    with pytest.raises(OAuthTokenValidationError, match="required id_token"):
        await client.exchange_code("test", "c", state, REDIRECT_URI)


async def test_exchange_code_no_sub_anywhere_raises() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    state, _, _ = await start_flow(client)
    idp.userinfo = {"name": "Nameless"}
    idp.valid_codes["c"] = {"access_token": "at", "token_type": "bearer"}
    with pytest.raises(OAuthExchangeError, match="no stable subject"):
        await client.exchange_code("test", "c", state, REDIRECT_URI)


# ---------------------------------------------------------------------------
# exchange_code — negative: bad/replayed code or state -> raises, NO token
# ---------------------------------------------------------------------------


async def test_unknown_state_raises_and_never_contacts_provider() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    with pytest.raises(OAuthStateError):
        await client.exchange_code("test", "any-code", "forged-state", REDIRECT_URI)
    assert idp.token_requests == []  # no token POST was even attempted


async def test_replayed_state_raises_second_time() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    state, nonce, _ = await start_flow(client)
    body = {
        "access_token": "at",
        "token_type": "Bearer",
        "id_token": make_id_token(nonce=nonce),
    }
    idp.valid_codes["c1"] = dict(body)
    await client.exchange_code("test", "c1", state, REDIRECT_URI)
    idp.valid_codes["c2"] = dict(body)
    with pytest.raises(OAuthStateError):
        await client.exchange_code("test", "c2", state, REDIRECT_URI)


async def test_expired_state_ttl_raises() -> None:
    fake_now = [1000.0]
    store = InMemoryStateStore(clock=lambda: fake_now[0])
    idp = FakeIdP()
    client = make_client(idp, state_store=store, state_ttl=60.0, clock=lambda: fake_now[0])
    state, _, _ = await start_flow(client)
    fake_now[0] += 61.0  # past TTL
    with pytest.raises(OAuthStateError):
        await client.exchange_code("test", "c", state, REDIRECT_URI)
    assert idp.token_requests == []


async def test_state_provider_mismatch_raises() -> None:
    idp = FakeIdP()
    other = provider_config(name="other")
    cfg = provider_config()
    http = httpx.AsyncClient(transport=httpx.MockTransport(idp.handler))
    client = OAuth2Client(
        providers={"test": cfg, "other": other},
        state_store=InMemoryStateStore(),
        http=http,
        secret_resolver=lambda name: None,
    )
    state, _, _ = await start_flow(client, provider="test")
    with pytest.raises(OAuthStateError):
        await client.exchange_code("other", "c", state, REDIRECT_URI)


async def test_state_redirect_uri_mismatch_raises() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    state, _, _ = await start_flow(client)
    with pytest.raises(OAuthStateError):
        await client.exchange_code("test", "c", state, "https://evil.example.com/cb")
    assert idp.token_requests == []


async def test_bad_code_provider_rejection_raises_no_token() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    state, _, _ = await start_flow(client)
    with pytest.raises(OAuthExchangeError, match="invalid_grant"):
        await client.exchange_code("test", "wrong-code", state, REDIRECT_URI)


async def test_replayed_code_raises_no_token() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    s1, n1, _ = await start_flow(client)
    idp.valid_codes["once"] = {
        "access_token": "at",
        "token_type": "Bearer",
        "id_token": make_id_token(nonce=n1),
    }
    await client.exchange_code("test", "once", s1, REDIRECT_URI)
    s2, _, _ = await start_flow(client)  # fresh state, replayed code
    with pytest.raises(OAuthExchangeError):
        await client.exchange_code("test", "once", s2, REDIRECT_URI)


async def test_token_response_missing_access_token_raises() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    state, _, _ = await start_flow(client)
    idp.valid_codes["c"] = {"token_type": "Bearer"}
    with pytest.raises(OAuthExchangeError, match="no access_token"):
        await client.exchange_code("test", "c", state, REDIRECT_URI)


async def test_unknown_provider_exchange_raises() -> None:
    client = make_client(FakeIdP())
    with pytest.raises(OAuthError):
        await client.exchange_code("nope", "c", "s", REDIRECT_URI)


# ---------------------------------------------------------------------------
# OIDC id_token validation failures
# ---------------------------------------------------------------------------


async def _exchange_with_id_token(idp: FakeIdP, client: OAuth2Client, id_token: str) -> None:
    state, _, _ = await start_flow(client)
    idp.valid_codes["c"] = {"access_token": "at", "token_type": "Bearer", "id_token": id_token}
    await client.exchange_code("test", "c", state, REDIRECT_URI)


async def test_id_token_bad_signature_raises() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    wrong_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    bad = pyjwt.encode(
        {"iss": ISSUER, "aud": CLIENT_ID, "sub": "s", "exp": int(time.time()) + 300},
        wrong_key,
        algorithm="RS256",
        headers={"kid": _KID},
    )
    with pytest.raises(OAuthTokenValidationError):
        await _exchange_with_id_token(idp, client, bad)


async def test_id_token_tampered_payload_raises() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    state, nonce, _ = await start_flow(client)
    token = make_id_token(nonce=nonce)
    h, p, s = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
    claims["sub"] = "attacker"
    p2 = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    idp.valid_codes["c"] = {
        "access_token": "at",
        "token_type": "Bearer",
        "id_token": f"{h}.{p2}.{s}",
    }
    with pytest.raises(OAuthTokenValidationError):
        await client.exchange_code("test", "c", state, REDIRECT_URI)


async def test_id_token_wrong_issuer_raises() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    with pytest.raises(OAuthTokenValidationError):
        await _exchange_with_id_token(idp, client, make_id_token(iss="https://evil.example.com"))


async def test_id_token_issuer_alias_admitted_through_real_jwks_delegate() -> None:
    """``extra_issuers`` admits a documented alternate ``iss`` spelling in the
    cryptographic path (PyJWT issuer check + claim check), not around it."""
    idp = FakeIdP()
    client = make_client(idp, config=provider_config(extra_issuers=("idp.example.com",)))
    state, nonce, _ = await start_flow(client)
    idp.valid_codes["c"] = {
        "access_token": "at",
        "token_type": "Bearer",
        "id_token": make_id_token(iss="idp.example.com", nonce=nonce),
    }
    exchange = await client.exchange_code("test", "c", state, REDIRECT_URI)
    assert exchange.identity.sub == "sub-123"
    assert exchange.identity.provider == "test"


async def test_id_token_issuer_alias_not_configured_is_still_rejected() -> None:
    """Without ``extra_issuers`` the alternate spelling fails closed — the
    default behavior is unchanged for every existing provider."""
    idp = FakeIdP()
    client = make_client(idp)
    with pytest.raises(OAuthTokenValidationError, match="Invalid issuer"):
        await _exchange_with_id_token(idp, client, make_id_token(iss="idp.example.com"))


async def test_id_token_issuer_outside_admitted_set_is_rejected() -> None:
    """Extra issuers widen admission to exactly issuer + aliases; anything
    else — including a near-miss of an alias — is still refused, in the
    cryptographic verification itself."""
    idp = FakeIdP()
    client = make_client(idp, config=provider_config(extra_issuers=("idp.example.com",)))
    for forged in ("https://evil.example.com", "idp.example.com.evil.com", "oidp.example.com"):
        with pytest.raises(OAuthTokenValidationError, match="Invalid issuer"):
            await _exchange_with_id_token(idp, client, make_id_token(iss=forged))


# ---------------------------------------------------------------------------
# issuer=None — a provider pinned by its JWKS URL alone
#
# ``OAuthProviderConfig.issuer`` has always been optional: without it the
# provider is pinned by its JWKS URL and ``iss`` is not consulted, in PyJWT
# (``verify_iss`` off) and in the claim checks alike. ``_admitted_issuers``
# keeps that contract (``None`` = skip) and ``extra_issuers`` does not change
# it. These tests drive that branch through the production JWKS verifier so
# the skip is a tested contract, not an untested default.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("iss", [ISSUER, "idp.example.com", "https://unrelated.example.net"])
async def test_id_token_unpinned_issuer_admits_jwks_signed_token_whatever_the_iss(iss: str) -> None:
    """``issuer=None`` pins the provider by its JWKS URL alone: a token signed by
    the served key is admitted without consulting ``iss`` — not for the
    canonical-looking spelling, the bare host, or a foreign issuer string."""
    idp = FakeIdP()
    client = make_client(idp, config=provider_config(issuer=None))
    state, nonce, _ = await start_flow(client)
    idp.valid_codes["c"] = {
        "access_token": "at",
        "token_type": "Bearer",
        "id_token": make_id_token(iss=iss, nonce=nonce),
    }
    exchange = await client.exchange_code("test", "c", state, REDIRECT_URI)
    assert exchange.identity.sub == "sub-123"
    assert exchange.identity.provider == "test"


async def test_id_token_unpinned_issuer_still_enforces_every_other_check() -> None:
    """Skipping ``iss`` for an unpinned provider skips only ``iss``: the
    signature, audience, expiry, nonce and subject checks are each still
    mandatory on the same code path."""
    idp = FakeIdP()
    client = make_client(idp, config=provider_config(issuer=None))
    for forged, reason in (
        # PyJWT enforces aud/exp/sub itself ("Audience doesn't match",
        # "Signature has expired"); the nonce check is ours.
        ({"aud": "someone-else"}, "(?i)audience"),
        ({"exp": int(time.time()) - 60}, "expired"),
        ({"nonce": "stolen-different-nonce"}, "nonce"),
        ({"sub": None}, "subject|sub"),
    ):
        with pytest.raises(OAuthTokenValidationError, match=reason):
            await _exchange_with_id_token(idp, client, make_id_token(iss=ISSUER, **forged))
    wrong_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(OAuthTokenValidationError, match="verification failed"):
        await _exchange_with_id_token(idp, client, make_id_token(_key=wrong_key))


async def test_id_token_aliases_without_a_canonical_issuer_are_not_a_pin() -> None:
    """``extra_issuers`` widens a configured ``issuer``; it is not a pin by
    itself. With no canonical form the provider stays unpinned (an ``iss``
    outside the aliases is admitted) rather than silently admitting exactly
    the aliases — the product layer's refusal to build a generic provider
    without ``issuer`` is the fence that keeps this shape library-only."""
    idp = FakeIdP()
    client = make_client(
        idp, config=provider_config(issuer=None, extra_issuers=("idp.example.com",))
    )
    # Admitted: the JWKS signature is the trust anchor; the alias list alone
    # constrains nothing. The identity is still built from the verified token.
    state, nonce, _ = await start_flow(client)
    idp.valid_codes["c"] = {
        "access_token": "at",
        "token_type": "Bearer",
        "id_token": make_id_token(iss="https://other.example.org", nonce=nonce),
    }
    exchange = await client.exchange_code("test", "c", state, REDIRECT_URI)
    assert exchange.identity.sub == "sub-123"


def test_claim_check_refuses_an_unadmitted_issuer_independently_of_pyjwt() -> None:
    """The shared claim check is a second issuer fence, independent of PyJWT's.

    Through ``JWKSIdTokenVerifier`` PyJWT rejects a mismatched ``iss`` first, so
    the claim check's own refusal is the one arc the public path never reaches
    while the crypto layer does its job. It is driven directly so that fence is
    a tested contract: were ``verify_iss`` ever switched off or the crypto
    library replaced, the claim check alone would still admit exactly
    ``issuer + extra_issuers`` and fail closed on anything else — including a
    near-miss of an alias and a non-string ``iss`` — without raising TypeError.
    An unpinned provider (``issuer=None``) skips the check at this layer too."""
    now = time.time()
    pinned = provider_config(extra_issuers=("idp.example.com",))
    claims = {"aud": CLIENT_ID, "exp": now + 60, "sub": "sub-123", "nonce": "n"}

    for iss in (ISSUER, "idp.example.com"):
        _validate_oidc_claims({**claims, "iss": iss}, pinned, "n", now)  # admitted: no raise

    for iss in (
        "https://evil.example.com",
        "idp.example.com.evil.com",
        "https://idp.example.com/",
        None,
        ["https://idp.example.com"],
    ):
        with pytest.raises(OAuthTokenValidationError, match="issuer mismatch"):
            _validate_oidc_claims({**claims, "iss": iss}, pinned, "n", now)

    # Unpinned: the claim check skips ``iss`` (the JWKS URL is the pin), and
    # the remaining checks still apply — a wrong nonce is still refused.
    _validate_oidc_claims(
        {**claims, "iss": "https://unrelated.example.net"}, provider_config(issuer=None), "n", now
    )
    with pytest.raises(OAuthTokenValidationError, match="nonce"):
        _validate_oidc_claims(
            {**claims, "iss": "https://unrelated.example.net"},
            provider_config(issuer=None),
            "other",
            now,
        )


async def test_id_token_wrong_audience_raises() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    with pytest.raises(OAuthTokenValidationError):
        await _exchange_with_id_token(idp, client, make_id_token(aud="someone-else"))


async def test_id_token_expired_raises() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    with pytest.raises(OAuthTokenValidationError):
        await _exchange_with_id_token(idp, client, make_id_token(exp=int(time.time()) - 60))


async def test_id_token_nonce_mismatch_raises() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    with pytest.raises(OAuthTokenValidationError):
        await _exchange_with_id_token(idp, client, make_id_token(nonce="stolen-different-nonce"))


async def test_id_token_requires_stable_subject_claim() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    with pytest.raises(OAuthTokenValidationError, match=r"subject|sub"):
        await _exchange_with_id_token(idp, client, make_id_token(sub=None))


async def test_id_token_unknown_kid_raises() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    token = pyjwt.encode(
        {"iss": ISSUER, "aud": CLIENT_ID, "sub": "s", "exp": int(time.time()) + 300},
        _RSA_KEY,
        algorithm="RS256",
        headers={"kid": "not-in-jwks"},
    )
    with pytest.raises(OAuthTokenValidationError):
        await _exchange_with_id_token(idp, client, token)


async def test_jwks_fetch_failure_raises() -> None:
    idp = FakeIdP()
    idp.jwks_status = 500
    client = make_client(idp)
    with pytest.raises(OAuthTokenValidationError, match="JWKS"):
        await _exchange_with_id_token(idp, client, make_id_token())


async def test_jwks_verifier_requires_jwks_url() -> None:
    idp = FakeIdP()
    client = make_client(idp, config=provider_config(jwks_url=None))
    with pytest.raises(OAuthTokenValidationError, match="no jwks_url"):
        await _exchange_with_id_token(idp, client, make_id_token())


# ---------------------------------------------------------------------------
# #856 — mandatory verification: no unverified fallback anywhere
# ---------------------------------------------------------------------------


async def test_id_token_not_yet_valid_nbf_raises() -> None:
    """A token whose nbf is in the future must be refused (#856: expiry /
    not-before validation is mandatory on every provider)."""
    idp = FakeIdP()
    client = make_client(idp)
    with pytest.raises(OAuthTokenValidationError):
        await _exchange_with_id_token(idp, client, make_id_token(nbf=int(time.time()) + 300))


async def test_id_token_key_rotation_rejects_retired_key_and_accepts_new() -> None:
    """After the provider rotates its signing keys, a token from the retired
    key must be refused even though it was verifiable before the rotation,
    and a token from the new key must succeed (JWKS re-fetch per verify)."""
    idp = FakeIdP()
    client = make_client(idp)

    # Pre-rotation: the original key is still served and accepted.
    state, nonce, _ = await start_flow(client)
    idp.valid_codes["pre"] = {
        "access_token": "at",
        "token_type": "Bearer",
        "id_token": make_id_token(nonce=nonce),
    }
    exchange = await client.exchange_code("test", "pre", state, REDIRECT_URI)
    assert exchange.identity.sub == "sub-123"

    # Rotation: the provider's JWKS now serves only the new key.
    idp.jwks = _jwks_for(_RSA_KEY_2, _KID_2)

    state, nonce, _ = await start_flow(client)
    idp.valid_codes["old-key"] = {
        "access_token": "at",
        "token_type": "Bearer",
        "id_token": make_id_token(nonce=nonce),  # signed by retired key-1
    }
    with pytest.raises(OAuthTokenValidationError):
        await client.exchange_code("test", "old-key", state, REDIRECT_URI)

    state, nonce, _ = await start_flow(client)
    idp.valid_codes["new-key"] = {
        "access_token": "at",
        "token_type": "Bearer",
        "id_token": make_id_token(nonce=nonce, _key=_RSA_KEY_2, _kid=_KID_2),
    }
    exchange = await client.exchange_code("test", "new-key", state, REDIRECT_URI)
    assert exchange.identity.sub == "sub-123"


async def test_id_token_malformed_payload_not_json_raises() -> None:
    """A syntactically JWT-shaped token whose payload is not JSON must be
    refused — never parsed for claims."""
    idp = FakeIdP()
    client = make_client(idp)
    header = (
        base64.urlsafe_b64encode(json.dumps({"alg": "RS256", "kid": _KID}).encode())
        .rstrip(b"=")
        .decode()
    )
    garbage = base64.urlsafe_b64encode(b"this is not json at all").rstrip(b"=").decode()
    with pytest.raises(OAuthTokenValidationError):
        await _exchange_with_id_token(idp, client, f"{header}.{garbage}.sig")


async def test_id_token_malformed_payload_not_an_object_raises() -> None:
    """A payload that decodes to valid JSON but not a claims object must be
    refused."""
    idp = FakeIdP()
    client = make_client(idp)
    header = (
        base64.urlsafe_b64encode(json.dumps({"alg": "RS256", "kid": _KID}).encode())
        .rstrip(b"=")
        .decode()
    )
    array = base64.urlsafe_b64encode(b"[]").rstrip(b"=").decode()
    with pytest.raises(OAuthTokenValidationError):
        await _exchange_with_id_token(idp, client, f"{header}.{array}.sig")


async def test_id_token_alg_none_rejected() -> None:
    """The classic alg=none downgrade attack: an unsigned token must be
    refused by the algorithm allowlist, never accepted as claims (#856)."""
    idp = FakeIdP()
    client = make_client(idp)
    now = int(time.time())
    header = (
        base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode())
        .rstrip(b"=")
        .decode()
    )
    payload = (
        base64.urlsafe_b64encode(
            json.dumps(
                {
                    "iss": ISSUER,
                    "aud": CLIENT_ID,
                    "sub": "attacker",
                    "exp": now + 300,
                    "iat": now,
                }
            ).encode()
        )
        .rstrip(b"=")
        .decode()
    )
    with pytest.raises(OAuthTokenValidationError):
        await _exchange_with_id_token(idp, client, f"{header}.{payload}.")


def test_no_unverified_claims_validator_on_any_auth_path() -> None:
    """#856 stop condition: the unverified-claims validator must not exist on
    any authentication path — not in the module, not in the package exports,
    and the default verifier must be the cryptographic JWKS one."""
    import maistro.auth as auth_pkg
    import maistro.auth.oauth as oauth_mod

    assert not hasattr(oauth_mod, "UnverifiedJWTClaimsValidator")
    assert not hasattr(auth_pkg, "UnverifiedJWTClaimsValidator")
    assert "UnverifiedJWTClaimsValidator" not in getattr(auth_pkg, "__all__", ())
    assert isinstance(default_id_token_verifier(), JWKSIdTokenVerifier)


# ---------------------------------------------------------------------------
# refresh
# ---------------------------------------------------------------------------


async def test_refresh_returns_new_token() -> None:
    idp = FakeIdP()
    idp.refresh_response = {
        "access_token": "new-at",
        "token_type": "Bearer",
        "expires_in": 1800,
        "refresh_token": "new-rt",
    }
    events: list[tuple[str, dict[str, Any]]] = []
    client = make_client(idp, events=events)
    token = await client.refresh("test", "old-rt")
    assert token == OAuthToken(
        access_token="new-at", token_type="Bearer", expires_in=1800, refresh_token="new-rt"
    )
    assert idp.token_requests[-1]["refresh_token"] == "old-rt"
    assert ("auth.oauth.refresh", {"provider": "test"}) in events
    assert "new-at" not in json.dumps([p for _, p in events])


async def test_refresh_rejected_raises() -> None:
    idp = FakeIdP()  # refresh_response=None -> invalid_grant
    client = make_client(idp)
    with pytest.raises(OAuthExchangeError):
        await client.refresh("test", "revoked-rt")


# ---------------------------------------------------------------------------
# InMemoryStateStore semantics
# ---------------------------------------------------------------------------


def _entry(expires_at: float) -> OAuthStateEntry:
    return OAuthStateEntry(
        provider="test",
        code_verifier="v" * 43,
        redirect_uri=REDIRECT_URI,
        nonce="n",
        expires_at=expires_at,
    )


async def test_state_store_consume_is_single_use() -> None:
    store = InMemoryStateStore()
    await store.put("s", _entry(time.monotonic() + 60))
    assert await store.consume("s") is not None
    assert await store.consume("s") is None


async def test_state_store_expired_entry_is_none_and_gone() -> None:
    now = [100.0]
    store = InMemoryStateStore(clock=lambda: now[0])
    await store.put("s", _entry(150.0))
    now[0] = 150.0  # exactly at expiry -> expired
    assert await store.consume("s") is None
    assert await store.consume("s") is None


async def test_state_store_bounds_abandoned_starts() -> None:
    store = InMemoryStateStore(max_entries=2)
    await store.put("oldest", _entry(time.monotonic() + 10))
    await store.put("middle", _entry(time.monotonic() + 20))
    await store.put("newest", _entry(time.monotonic() + 30))

    assert await store.consume("oldest") is None
    assert await store.consume("middle") is not None
    assert await store.consume("newest") is not None


def test_state_store_rejects_an_unbounded_zero_capacity() -> None:
    with pytest.raises(ValueError, match="positive"):
        InMemoryStateStore(max_entries=0)


# ---------------------------------------------------------------------------
# Identity linking (Phase 2)
# ---------------------------------------------------------------------------


def identity(sub: str = "sub-123", email: str | None = "alice@example.com") -> OAuthIdentity:
    return OAuthIdentity(
        provider="test", sub=sub, email=email, email_verified=True, display_name="Alice"
    )


async def test_known_link_resolves_to_that_user() -> None:
    store = InMemoryIdentityLinkStore()
    await store.link("test", "sub-123", "hive-user-7")
    linker = IdentityLinker(store=store)
    assert await linker.resolve_user(identity()) == "hive-user-7"


async def test_unknown_identity_without_open_registration_is_none() -> None:
    linker = IdentityLinker(store=InMemoryIdentityLinkStore(), open_registration=False)
    assert await linker.resolve_user(identity()) is None


async def test_unknown_identity_with_registration_but_no_provisioner_is_none() -> None:
    linker = IdentityLinker(store=InMemoryIdentityLinkStore(), open_registration=True)
    assert await linker.resolve_user(identity()) is None


async def test_first_time_identity_provisioned_as_plain_user_no_admin() -> None:
    """First-time identity gets a role='user', empty-permissions record; the
    provisioner receives only the identity — no role/permission escalation
    surface exists for core to grant admin."""
    created: list[OAuthIdentity] = []
    users: dict[str, dict[str, Any]] = {}

    async def provision(ident: OAuthIdentity) -> str:
        created.append(ident)
        uid = f"u-{len(users) + 1}"
        users[uid] = {"role": "user", "permissions": []}  # product contract
        return uid

    store = InMemoryIdentityLinkStore()
    events: list[tuple[str, dict[str, Any]]] = []
    linker = IdentityLinker(
        store=store,
        provision_user=provision,
        open_registration=True,
        event_emitter=lambda n, p: events.append((n, p)),
    )
    uid = await linker.resolve_user(identity())
    assert uid == "u-1"
    assert users[uid] == {"role": "user", "permissions": []}
    assert created == [identity()]
    # link persisted: second login resolves without provisioning again
    assert await linker.resolve_user(identity()) == "u-1"
    assert len(created) == 1
    assert ("auth.oauth.link", {"provider": "test", "sub": "sub-123", "user_id": "u-1"}) in events


async def test_email_is_never_the_join_key() -> None:
    """Same email, different (provider, sub) must NOT resolve to the linked user."""
    store = InMemoryIdentityLinkStore()
    await store.link("test", "sub-123", "victim-user")
    linker = IdentityLinker(store=store)
    attacker = identity(sub="attacker-sub", email="alice@example.com")
    assert await linker.resolve_user(attacker) is None
    # and different provider with the same sub is also distinct
    assert await store.resolve("other-provider", "sub-123") is None


async def test_explicit_link_current_user() -> None:
    store = InMemoryIdentityLinkStore()
    events: list[tuple[str, dict[str, Any]]] = []
    linker = IdentityLinker(store=store, event_emitter=lambda n, p: events.append((n, p)))
    await linker.link_current_user(identity(sub="gh-9"), "hive-user-3")
    assert await store.resolve("test", "gh-9") == "hive-user-3"
    assert await linker.resolve_user(identity(sub="gh-9")) == "hive-user-3"
    assert ("auth.oauth.link", {"provider": "test", "sub": "gh-9", "user_id": "hive-user-3"}) in (
        events
    )


# ---------------------------------------------------------------------------
# Package exports
# ---------------------------------------------------------------------------


def test_oauth_exports_available_from_maistro_auth() -> None:
    import maistro.auth as auth_pkg

    assert auth_pkg.OAuth2Client is OAuth2Client
    assert auth_pkg.OAuthProviderConfig is OAuthProviderConfig
    assert auth_pkg.IdentityLinker is IdentityLinker


# ---------------------------------------------------------------------------
# Mutation-hardening boundary & contract tests
# ---------------------------------------------------------------------------


def test_oauth_dataclasses_frozen_defaults_and_runtime_checkable_protocols() -> None:
    cfg = provider_config()
    tok = OAuthToken(access_token="a", token_type="Bearer")
    ident = OAuthIdentity(provider="p", sub="s")
    ex = OAuthExchange(identity=ident, token=tok)
    st = _entry(10.0)

    assert ident.email_verified is False
    assert IdentityLinker(store=InMemoryIdentityLinkStore()).open_registration is False
    for obj, attr in (
        (cfg, "name"),
        (tok, "access_token"),
        (ident, "sub"),
        (ex, "identity"),
        (st, "provider"),
    ):
        with pytest.raises(FrozenInstanceError):
            setattr(obj, attr, "mutated")

    assert isinstance(InMemoryStateStore(), StateStore)
    assert isinstance(JWKSIdTokenVerifier(), IdTokenVerifier)
    assert isinstance(InMemoryIdentityLinkStore(), IdentityLinkStore)


async def test_state_store_default_capacity_exact_expiry_and_eviction_boundaries() -> None:
    # max_entries=1 is allowed (kills < 1 -> < 2 and <= 1)
    one = InMemoryStateStore(max_entries=1)
    await one.put("a", _entry(time.monotonic() + 60))
    assert await one.consume("a") is not None

    # Default max_entries is exactly 1024 (kills 1024 -> 1023 / 1025)
    now = [100.0]
    default_store = InMemoryStateStore(clock=lambda: now[0])
    for i in range(1024):
        await default_store.put(f"k-{i}", _entry(200.0 + i))
    assert "k-0" in default_store._entries
    await default_store.put("k-1024", _entry(2000.0))
    assert "k-0" not in default_store._entries
    assert len(default_store._entries) == 1024

    # Exact expiry (now == expires_at) and past expiry (now > expires_at) are pruned on put
    store = InMemoryStateStore(clock=lambda: now[0], max_entries=2)
    await store.put("past", _entry(99.0))
    await store.put("exact", _entry(100.0))
    await store.put("live", _entry(101.0))
    assert "past" not in store._entries
    assert "exact" not in store._entries
    assert "live" in store._entries

    # Over-capacity store (> max_entries) still evicts oldest on new state (kills >= -> == / is)
    store._entries["extra-1"] = _entry(102.0)
    store._entries["extra-2"] = _entry(103.0)
    assert len(store._entries) == 3
    await store.put("fresh", _entry(104.0))
    assert "live" not in store._entries


def test_validate_oidc_claims_issuer_aud_list_exp_sub_and_nonce_boundaries() -> None:
    cfg = provider_config(issuer="https://m.example.com", client_id="cid")
    # issuer=None skips issuer comparison (kills L203 AddNot and IsNot -> Is)
    no_iss_cfg = provider_config(issuer=None, client_id="cid")
    _validate_oidc_claims(
        {"iss": "https://anything.example", "aud": ["other", "cid"], "exp": 200, "sub": "u1"},
        no_iss_cfg,
        nonce=None,
        now=100.0,
    )
    # Non-interned matching issuer + list aud + matching nonce succeed (kills != -> is, L208 AddNot)
    non_interned_iss = "".join(list("https://m.example.com"))
    assert id(non_interned_iss) != id(cfg.issuer)
    _validate_oidc_claims(
        {"iss": non_interned_iss, "aud": ["cid"], "exp": 200, "sub": "u1", "nonce": "mmm"},
        cfg,
        nonce="mmm",
        now=100.0,
    )
    # Issuer mismatch both < and > config.issuer raises (kills != -> > / <)
    for bad_iss in ("https://a.example.com", "https://z.example.com"):
        with pytest.raises(OAuthTokenValidationError, match="issuer"):
            _validate_oidc_claims(
                {"iss": bad_iss, "aud": "cid", "exp": 200, "sub": "u1"},
                cfg,
                nonce=None,
                now=100.0,
            )
    # exp exact boundary (now == exp), past (now > exp), and non-numeric exp (kills >= -> >, ==, is, or -> and)
    for bad_exp, now_val in ((100, 100.0), (99, 100.0), ("bad", 100.0)):
        with pytest.raises(OAuthTokenValidationError, match=r"expired|exp"):
            _validate_oidc_claims(
                {"iss": cfg.issuer, "aud": "cid", "exp": bad_exp, "sub": "u1"},
                cfg,
                nonce=None,
                now=now_val,
            )
    # Non-str truthy sub raises (kills L215 or -> and)
    with pytest.raises(OAuthTokenValidationError, match="subject"):
        _validate_oidc_claims(
            {"iss": cfg.issuer, "aud": "cid", "exp": 200, "sub": 12345},
            cfg,
            nonce=None,
            now=100.0,
        )
    # Nonce mismatch both < and > expected nonce raises (kills != -> >)
    for bad_nonce in ("aaa", "zzz"):
        with pytest.raises(OAuthTokenValidationError, match="nonce"):
            _validate_oidc_claims(
                {"iss": cfg.issuer, "aud": "cid", "exp": 200, "sub": "u1", "nonce": bad_nonce},
                cfg,
                nonce="mmm",
                now=100.0,
            )


async def test_jwks_kid_selection_order_no_kid_and_verify_iss_option(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key_a = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_z = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk_a = _jwks_for(key_a, "kid-a")["keys"][0]
    jwk_z = _jwks_for(key_z, "kid-z")["keys"][0]
    jwk_m = _jwks_for(_RSA_KEY, "kid-m")["keys"][0]
    jwk_m_bad = _jwks_for(_RSA_KEY_2, "kid-m")["keys"][0]

    # Put kid-a (< kid-m) and kid-z (> kid-m) BEFORE kid-m, plus a bad duplicate kid-m AFTER kid-m.
    # Kills == -> >=, <=, is not AND break -> continue!
    idp = FakeIdP()
    idp.jwks = {"keys": [jwk_a, jwk_z, jwk_m, jwk_m_bad]}

    seen_options: list[dict[str, Any]] = []
    real_decode = pyjwt.decode

    def spy_decode(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen_options.append(dict(kwargs.get("options", {})))
        return real_decode(*args, **kwargs)

    monkeypatch.setattr(pyjwt, "decode", spy_decode)

    client = make_client(idp)
    state, nonce, _ = await start_flow(client)
    tok = make_id_token(nonce=nonce, _key=_RSA_KEY, _kid="kid-m")
    idp.valid_codes["c-kid"] = {"access_token": "at", "token_type": "Bearer", "id_token": tok}
    ex = await client.exchange_code("test", "c-kid", state, REDIRECT_URI)
    assert ex.identity.sub == "sub-123"
    assert seen_options[-1]["verify_iss"] is True

    # Token with NO kid header matches first JWK (kills L272 AddNot and is -> is not)
    idp.jwks = _jwks()
    no_kid_cfg = provider_config(issuer=None)
    client_no_iss = make_client(idp, config=no_kid_cfg)
    state2, nonce2, _ = await start_flow(client_no_iss)
    now = int(time.time())
    no_kid_tok = pyjwt.encode(
        {"aud": CLIENT_ID, "sub": "sub-nk", "exp": now + 300, "nonce": nonce2},
        _RSA_KEY,
        algorithm="RS256",
    )
    idp.valid_codes["c-nk"] = {
        "access_token": "at",
        "token_type": "Bearer",
        "id_token": no_kid_tok,
    }
    ex2 = await client_no_iss.exchange_code("test", "c-nk", state2, REDIRECT_URI)
    assert ex2.identity.sub == "sub-nk"
    assert seen_options[-1]["verify_iss"] is False


async def test_client_defaults_outbound_policy_token_parsing_and_error_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registered_urls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        "maistro.auth.oauth.configure_outbound_policy",
        lambda *urls: registered_urls.append(urls),
    )

    class _CustomVerifier:
        async def verify(
            self,
            id_token: str,
            config: OAuthProviderConfig,
            http: httpx.AsyncClient,
            nonce: str | None,
        ) -> dict[str, Any]:
            return {"sub": "custom-sub"}

    custom_v = _CustomVerifier()
    now = [500.0]
    store = InMemoryStateStore(clock=lambda: now[0])
    idp = FakeIdP()
    http = httpx.AsyncClient(transport=httpx.MockTransport(idp.handler))
    cfg = provider_config()
    client = OAuth2Client(
        providers={cfg.name: cfg},
        state_store=store,
        http=http,
        secret_resolver=lambda _n: None,
        id_token_verifier=custom_v,
        clock=lambda: now[0],
    )
    # Outbound policy received jwks_url and userinfo_url (kills L344/L345 or -> and)
    assert JWKS_URL in registered_urls[-1]
    assert USERINFO_URL in registered_urls[-1]
    # Custom verifier retained (kills L352 or -> and)
    assert client._verifier is custom_v

    # Default state TTL is 600.0 and token lengths match 32 / 64 / 16 random bytes
    _, state = await begin_login(client, "test", REDIRECT_URI)
    entry = await store.consume(state)
    assert entry is not None
    assert entry.expires_at == 1100.0
    assert len(state) == 43
    assert len(entry.code_verifier) == 86
    assert len(entry.nonce) == 22

    # _token_post keyword-only event (kills L404 *, -> /,)
    with pytest.raises(TypeError):
        await client._token_post(cfg, {}, "exchange")  # type: ignore[misc]

    # Network error during token POST raises OAuthExchangeError with network audit
    events: list[tuple[str, dict[str, Any]]] = []

    def _boom(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable")

    err_client = OAuth2Client(
        providers={cfg.name: cfg},
        state_store=InMemoryStateStore(),
        http=httpx.AsyncClient(transport=httpx.MockTransport(_boom)),
        secret_resolver=lambda _n: None,
        event_emitter=lambda e, p: events.append((e, p)),
    )
    with pytest.raises(OAuthExchangeError, match="token request"):
        await err_client.refresh("test", "rt")
    assert events[-1] == (
        "auth.oauth.failed",
        {"provider": "test", "stage": "refresh", "reason": "network"},
    )

    # _parse_token_response edge cases: non-JSON (L425), status 199 & 201, non-dict JSON, non-str access_token
    for resp in (
        httpx.Response(200, content=b"not-json"),
        httpx.Response(199, json={"access_token": "at"}),
        httpx.Response(201, json={"access_token": "at"}),
        httpx.Response(200, json=["not-a-dict"]),
        httpx.Response(200, json={"access_token": "at", "error": "bad"}),
        httpx.Response(200, json={"access_token": 999}),
    ):
        with pytest.raises(OAuthExchangeError):
            client._parse_token_response(resp, cfg, "exchange")

    # Userinfo returning invalid JSON wraps ValueError into OAuthExchangeError (kills L512)
    def _bad_userinfo(req: httpx.Request) -> httpx.Response:
        if str(req.url) == USERINFO_URL:
            return httpx.Response(200, content=b"not-json")
        return httpx.Response(404)

    ui_client = OAuth2Client(
        providers={cfg.name: cfg},
        state_store=InMemoryStateStore(),
        http=httpx.AsyncClient(transport=httpx.MockTransport(_bad_userinfo)),
        secret_resolver=lambda _n: None,
    )
    with pytest.raises(OAuthExchangeError, match="userinfo fetch"):
        await ui_client._fetch_userinfo(cfg, OAuthToken(access_token="at", token_type="Bearer"))

    # id_token sub succeeds even when userinfo has no sub (kills L483 or -> and)
    no_ui_cfg = provider_config(userinfo_url=None)
    idp2 = FakeIdP()
    client2 = make_client(idp2, config=no_ui_cfg, verifier=custom_v)
    s_ok, _, _ = await start_flow(client2)
    idp2.valid_codes["c-sub"] = {"access_token": "at", "token_type": "Bearer", "id_token": "tok"}
    # Non-interned provider and redirect_uri pass (kills L456 != -> is not)
    ex_ok = await client2.exchange_code(
        "".join(["te", "st"]), "c-sub", s_ok, "".join(list(REDIRECT_URI))
    )
    assert ex_ok.identity.sub == "custom-sub"

    # Provider/redirect_uri mismatch in BOTH directions (< and >) raises OAuthStateError (kills L456 > / <)
    p_mid = provider_config(name="mmm")
    p_low = provider_config(name="aaa")
    p_high = provider_config(name="zzz")
    multi_client = OAuth2Client(
        providers={"mmm": p_mid, "aaa": p_low, "zzz": p_high},
        state_store=InMemoryStateStore(),
        http=httpx.AsyncClient(transport=httpx.MockTransport(idp2.handler)),
        secret_resolver=lambda _n: None,
    )
    for bad_prov in ("aaa", "zzz"):
        _, s_m = await multi_client.authorize_url("mmm", "https://m.example/cb")
        with pytest.raises(OAuthStateError):
            await multi_client.exchange_code(bad_prov, "c", s_m, "https://m.example/cb")
    for bad_uri in ("https://a.example/cb", "https://z.example/cb"):
        _, s_u = await multi_client.authorize_url("mmm", "https://m.example/cb")
        with pytest.raises(OAuthStateError):
            await multi_client.exchange_code("mmm", "c", s_u, bad_uri)


async def test_complete_login_kwonly_and_require_verified_email_truth_table() -> None:
    idp = FakeIdP()
    client = make_client(idp)
    link_store = InMemoryIdentityLinkStore()
    await link_store.link("test", "sub-123", "local-u1")
    linker = IdentityLinker(store=link_store)

    # Keyword-only enforcement (kills L617 *, -> /,)
    with pytest.raises(TypeError):
        await complete_login(client, linker, "test", "c", "s", REDIRECT_URI)  # type: ignore[misc]

    async def _run(
        *, email: str | None, email_verified: bool, require_verified: bool | None
    ) -> str | None:
        state, nonce, _ = await start_flow(client)
        tok = make_id_token(nonce=nonce, email=email, email_verified=email_verified)
        idp.valid_codes["c"] = {"access_token": "at", "token_type": "Bearer", "id_token": tok}
        kwargs: dict[str, Any] = {
            "provider": "test",
            "code": "c",
            "state": state,
            "redirect_uri": REDIRECT_URI,
        }
        if require_verified is not None:
            kwargs["require_verified_email"] = require_verified
        uid, _ = await complete_login(client, linker, **kwargs)
        return uid

    # Default require_verified_email=False allows unverified email (kills L622, L633 AddNot / second and->or)
    assert await _run(email="a@b.com", email_verified=False, require_verified=None) == "local-u1"
    # require_verified_email=True blocks unverified email (kills L633 IsNot->Is, Delete_Not)
    assert await _run(email="a@b.com", email_verified=False, require_verified=True) is None
    # require_verified_email=True allows verified email (kills L633 first and->or, Delete_Not)
    assert await _run(email="a@b.com", email_verified=True, require_verified=True) == "local-u1"
    # require_verified_email=True allows missing email (email=None) (kills L633 IsNot->Is and both and->or)
    assert await _run(email=None, email_verified=False, require_verified=True) == "local-u1"
