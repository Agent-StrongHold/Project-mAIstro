"""Tests for maistro.auth.oauth — OAuth2 Authorization Code + PKCE (SPEC-183 / ADR-059).

Negative tests are first-class: no code path may yield a token/identity
without a verified provider response.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from maistro.auth.oauth import (
    IdentityLinker,
    InMemoryIdentityLinkStore,
    InMemoryStateStore,
    JWKSIdTokenVerifier,
    OAuth2Client,
    OAuthError,
    OAuthExchangeError,
    OAuthIdentity,
    OAuthProviderConfig,
    OAuthStateEntry,
    OAuthStateError,
    OAuthToken,
    OAuthTokenValidationError,
    _validate_oidc_claims,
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
