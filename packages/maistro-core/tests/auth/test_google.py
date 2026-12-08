from __future__ import annotations

import base64
import time
from typing import Any

import httpx
import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from maistro.auth.google import (
    GOOGLE_ISSUERS,
    GoogleIdentityKey,
    GoogleIdTokenVerifier,
    build_google_provider_config,
    canonical_google_issuer,
)
from maistro.auth.oauth import JWKSIdTokenVerifier, OAuthProviderConfig, OAuthTokenValidationError

ISSUER = "https://accounts.google.com"
SUB = "google-sub-1234567890"
CLIENT = "google-client-id"

# A real RS256 key pair so the production JWKS delegate (not a stub) verifies
# signatures at the core layer, mirroring the product wiring tests.
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_FOREIGN_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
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


def _signed(
    nonce: str,
    *,
    sub: str = SUB,
    iss: str = ISSUER,
    aud: str = CLIENT,
    exp: int | None = None,
    hd: str | None = None,
    key: Any = None,
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": iss,
        "aud": aud,
        "sub": sub,
        "exp": exp if exp is not None else now + 300,
        "iat": now,
        "nonce": nonce,
        "email": "person@example.com",
        "email_verified": True,
    }
    if hd is not None:
        claims["hd"] = hd
    return pyjwt.encode(claims, key or _KEY, algorithm="RS256", headers={"kid": _KID})


def _jwks_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=_jwks()))
    )


class StubVerifier:
    def __init__(self, claims: dict[str, Any]) -> None:
        self.claims = claims
        self.calls = 0

    async def verify(
        self,
        id_token: str,
        config: OAuthProviderConfig,
        http: httpx.AsyncClient,
        nonce: str | None,
    ) -> dict[str, Any]:
        self.calls += 1
        return dict(self.claims)


def test_build_google_provider_config_uses_canonical_endpoints() -> None:
    config = build_google_provider_config(client_id=f" {CLIENT} ")
    assert config.name == "google"
    assert config.issuer == ISSUER
    assert config.authorization_url == "https://accounts.google.com/o/oauth2/v2/auth"
    assert config.token_url == "https://oauth2.googleapis.com/token"
    assert config.jwks_url == "https://www.googleapis.com/oauth2/v3/certs"
    assert config.userinfo_url == "https://openidconnect.googleapis.com/v1/userinfo"
    assert config.require_id_token is True
    assert "openid" in config.scopes
    assert config.client_id == CLIENT


def test_build_google_provider_config_refuses_blank_client() -> None:
    with pytest.raises(ValueError, match="client_id must not be blank"):
        build_google_provider_config(client_id="   ")


def test_build_google_provider_config_admits_documented_issuer_forms() -> None:
    """The config admits exactly Google's two documented issuer spellings:
    ``issuer`` is the canonical HTTPS form, ``extra_issuers`` the bare-host
    form — verified, then canonicalized — and nothing else."""
    config = build_google_provider_config(client_id=CLIENT)
    assert config.issuer == ISSUER
    assert config.extra_issuers == ("accounts.google.com",)
    assert sorted((*config.extra_issuers, config.issuer)) == sorted(GOOGLE_ISSUERS)


def test_build_google_provider_config_refuses_scopes_without_openid() -> None:
    with pytest.raises(ValueError, match="scopes must include openid"):
        build_google_provider_config(client_id=CLIENT, scopes=("email", "profile"))


@pytest.mark.parametrize("issuer", ["https://evil.example.com", "http://accounts.google.com", ""])
def test_canonical_google_issuer_rejects_non_admitted(issuer: str) -> None:
    with pytest.raises(OAuthTokenValidationError, match="not an admitted Google issuer"):
        canonical_google_issuer(issuer)


def test_canonical_google_issuer_accepts_short_form() -> None:
    assert canonical_google_issuer("accounts.google.com") == ISSUER


def test_canonical_google_issuer_rejects_non_string() -> None:
    """Claims come from untrusted provider JSON; the public normalizer fails
    closed on a non-string ``iss`` rather than misinterpreting it."""
    with pytest.raises(OAuthTokenValidationError, match="no valid iss claim"):
        canonical_google_issuer(123)


def test_build_google_provider_config_accepts_allowed_hosted_domain() -> None:
    """A valid (optionally padded, case-varied) bare domain passes builder
    validation; admission itself is enforced at verification time."""
    config = build_google_provider_config(client_id=CLIENT, allowed_hosted_domain=" Corp.Example ")
    assert config.issuer == ISSUER
    assert config.extra_issuers == ("accounts.google.com",)


@pytest.mark.parametrize(
    "bad_hd",
    ["", "   ", "a b", "a/b", "a@b"],
    ids=["empty", "blank", "space", "slash", "at_sign"],
)
def test_build_google_provider_config_refuses_invalid_allowed_hosted_domain(
    bad_hd: str,
) -> None:
    with pytest.raises(ValueError, match="must be a bare domain"):
        build_google_provider_config(client_id=CLIENT, allowed_hosted_domain=bad_hd)


def test_google_verifier_refuses_blank_allowed_hosted_domain() -> None:
    """A whitespace-only hosted domain is not a constraint — refuse it instead
    of silently treating it as unconstrained admission."""
    with pytest.raises(ValueError, match="must not be blank"):
        GoogleIdTokenVerifier(allowed_hosted_domain="   ")


@pytest.mark.asyncio
async def test_verifier_normalizes_verified_iss_sub_into_durable_subject() -> None:
    delegate = StubVerifier(
        {
            "sub": SUB,
            "iss": ISSUER,
            "email": "person@example.com",
            "email_verified": True,
        }
    )
    verifier = GoogleIdTokenVerifier(delegate=delegate)
    config = build_google_provider_config(client_id=CLIENT)

    async with httpx.AsyncClient() as http:
        claims = await verifier.verify("verified-upstream", config, http, "nonce")

    assert delegate.calls == 1
    assert claims["sub"] == f"{ISSUER}|{SUB}"
    assert claims["iss"] == ISSUER
    # email remains contact metadata, not identity key
    assert claims["email"] == "person@example.com"


@pytest.mark.asyncio
async def test_email_change_does_not_change_google_identity_key() -> None:
    delegate = StubVerifier(
        {"sub": SUB, "iss": ISSUER, "email": "old@example.com", "email_verified": True}
    )
    verifier = GoogleIdTokenVerifier(delegate=delegate)
    config = build_google_provider_config(client_id=CLIENT)
    async with httpx.AsyncClient() as http:
        first = await verifier.verify("t1", config, http, "n1")

    delegate2 = StubVerifier(
        {"sub": SUB, "iss": ISSUER, "email": "new@example.com", "email_verified": True}
    )
    verifier2 = GoogleIdTokenVerifier(delegate=delegate2)
    async with httpx.AsyncClient() as http:
        second = await verifier2.verify("t2", config, http, "n2")

    assert first["sub"] == second["sub"]
    assert first["email"] != second["email"]


@pytest.mark.asyncio
async def test_same_subject_different_issuer_cannot_collide() -> None:
    # Only canonical google issuer is admitted; a forged other issuer fails closed.
    delegate = StubVerifier({"sub": SUB, "iss": "https://evil.example.com"})
    verifier = GoogleIdTokenVerifier(delegate=delegate)
    config = build_google_provider_config(client_id=CLIENT)
    async with httpx.AsyncClient() as http:
        with pytest.raises(OAuthTokenValidationError, match="not an admitted Google issuer"):
            await verifier.verify("token", config, http, "nonce")


@pytest.mark.asyncio
async def test_missing_or_empty_sub_fails_closed() -> None:
    config = build_google_provider_config(client_id=CLIENT)
    for bad_sub in (None, "", "   ", 123):
        delegate = StubVerifier({"sub": bad_sub, "iss": ISSUER})
        verifier = GoogleIdTokenVerifier(delegate=delegate)
        async with httpx.AsyncClient() as http:
            with pytest.raises(OAuthTokenValidationError, match="no valid sub claim"):
                await verifier.verify("token", config, http, "nonce")


@pytest.mark.asyncio
async def test_missing_or_bad_iss_fails_closed() -> None:
    config = build_google_provider_config(client_id=CLIENT)
    for bad_iss in (
        None,
        "",
        "https://accounts.google.com.evil.com",
        "accounts.google.com ",
        " https://accounts.google.com",
    ):
        delegate = StubVerifier({"sub": SUB, "iss": bad_iss})
        verifier = GoogleIdTokenVerifier(delegate=delegate)
        async with httpx.AsyncClient() as http:
            with pytest.raises(OAuthTokenValidationError):
                await verifier.verify("token", config, http, "nonce")


@pytest.mark.asyncio
async def test_hosted_domain_admission_requires_matching_hd() -> None:
    config = build_google_provider_config(client_id=CLIENT)
    delegate = StubVerifier({"sub": SUB, "iss": ISSUER, "hd": "example.com"})
    verifier = GoogleIdTokenVerifier(allowed_hosted_domain="example.com", delegate=delegate)
    async with httpx.AsyncClient() as http:
        claims = await verifier.verify("token", config, http, "nonce")
    assert claims["sub"] == f"{ISSUER}|{SUB}"


@pytest.mark.asyncio
async def test_hosted_domain_mismatch_fails_closed() -> None:
    config = build_google_provider_config(client_id=CLIENT)
    delegate = StubVerifier({"sub": SUB, "iss": ISSUER, "hd": "other.com"})
    verifier = GoogleIdTokenVerifier(allowed_hosted_domain="example.com", delegate=delegate)
    async with httpx.AsyncClient() as http:
        with pytest.raises(OAuthTokenValidationError, match="hosted domain is not admitted"):
            await verifier.verify("token", config, http, "nonce")


@pytest.mark.asyncio
async def test_hosted_domain_missing_claim_fails_closed_when_required() -> None:
    config = build_google_provider_config(client_id=CLIENT)
    delegate = StubVerifier({"sub": SUB, "iss": ISSUER, "email": "person@gmail.com"})
    verifier = GoogleIdTokenVerifier(allowed_hosted_domain="example.com", delegate=delegate)
    async with httpx.AsyncClient() as http:
        with pytest.raises(OAuthTokenValidationError, match="hosted domain is not admitted"):
            await verifier.verify("token", config, http, "nonce")


def test_google_identity_key_uses_iss_sub_not_email() -> None:
    first = GoogleIdentityKey.from_claims({"iss": ISSUER, "sub": SUB, "email": "one@example.com"})
    second = GoogleIdentityKey.from_claims({"iss": ISSUER, "sub": SUB, "email": "two@example.com"})
    assert first == second
    assert first.stable_subject == f"{ISSUER}|{SUB}"
    assert "one@example.com" not in first.stable_subject


# --- Real JWKS delegate (production crypto path, no stub) --------------------


@pytest.mark.asyncio
async def test_real_jwks_delegate_verifies_signature_and_normalizes_iss_sub() -> None:
    """Exercise the production JWKSIdTokenVerifier delegate end-to-end at the
    core layer: a real RS256 id_token is signature/issuer/audience/expiry/nonce
    verified against a mocked JWKS, then normalized to the stable iss|sub key."""
    config = build_google_provider_config(client_id=CLIENT)
    verifier = GoogleIdTokenVerifier(delegate=JWKSIdTokenVerifier())
    async with _jwks_client() as http:
        claims = await verifier.verify(_signed("nonce-real"), config, http, "nonce-real")
    assert claims["sub"] == f"{ISSUER}|{SUB}"
    assert claims["iss"] == ISSUER
    assert claims["email"] == "person@example.com"


@pytest.mark.asyncio
async def test_real_jwks_delegate_admits_short_issuer_form_and_canonicalizes() -> None:
    """Google signs real id_tokens under both documented issuer spellings. The
    token carrying the bare-host form must pass the production cryptographic
    path — PyJWT issuer admission and claim checks — and normalize to the
    canonical HTTPS issuer in the durable iss|sub key (Codex review, PR #2742)."""
    config = build_google_provider_config(client_id=CLIENT)
    verifier = GoogleIdTokenVerifier(delegate=JWKSIdTokenVerifier())
    async with _jwks_client() as http:
        claims = await verifier.verify(
            _signed("n-short", iss="accounts.google.com"), config, http, "n-short"
        )
    assert claims["iss"] == ISSUER  # canonicalized after verification
    assert claims["sub"] == f"{ISSUER}|{SUB}"
    # The durable key for one Google account is identical under both spellings.
    async with _jwks_client() as http:
        long_form = await verifier.verify(_signed("n-long"), config, http, "n-long")
    assert long_form["sub"] == claims["sub"]


@pytest.mark.asyncio
async def test_real_jwks_delegate_enforces_hosted_domain_after_crypto() -> None:
    config = build_google_provider_config(client_id=CLIENT)
    verifier = GoogleIdTokenVerifier(
        allowed_hosted_domain="corp.example", delegate=JWKSIdTokenVerifier()
    )
    async with _jwks_client() as http:
        ok = await verifier.verify(_signed("n-ok", hd="corp.example"), config, http, "n-ok")
        assert ok["sub"] == f"{ISSUER}|{SUB}"
        with pytest.raises(OAuthTokenValidationError, match="hosted domain is not admitted"):
            await verifier.verify(_signed("n-bad", hd="evil.example"), config, http, "n-bad")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "token_factory",
    [
        lambda: _signed("n", aud="someone-else"),  # wrong audience
        lambda: _signed("n", exp=int(time.time()) - 10),  # expired
        lambda: _signed("other-nonce"),  # nonce mismatch
        lambda: _signed("n", key=_FOREIGN_KEY),  # signature by a foreign key
        lambda: _signed("n", iss="accounts.google.com.evil.com"),  # issuer suffix forgery
        lambda: _signed("n", iss="http://accounts.google.com"),  # issuer scheme downgrade
        lambda: _signed("n", iss="evil.accounts.google.com"),  # issuer prefix forgery
    ],
    ids=[
        "wrong_audience",
        "expired",
        "nonce_mismatch",
        "foreign_signature",
        "issuer_suffix_forgery",
        "issuer_scheme_downgrade",
        "issuer_prefix_forgery",
    ],
)
async def test_real_jwks_delegate_fails_closed(token_factory: Any) -> None:
    config = build_google_provider_config(client_id=CLIENT)
    verifier = GoogleIdTokenVerifier(delegate=JWKSIdTokenVerifier())
    async with _jwks_client() as http:
        with pytest.raises(OAuthTokenValidationError):
            await verifier.verify(token_factory(), config, http, "n")
