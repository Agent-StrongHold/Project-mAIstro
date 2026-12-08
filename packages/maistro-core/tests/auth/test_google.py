from __future__ import annotations

from typing import Any

import httpx
import pytest

from maistro.auth.google import (
    GoogleIdentityKey,
    GoogleIdTokenVerifier,
    build_google_provider_config,
    canonical_google_issuer,
)
from maistro.auth.oauth import OAuthProviderConfig, OAuthTokenValidationError

ISSUER = "https://accounts.google.com"
SUB = "google-sub-1234567890"
CLIENT = "google-client-id"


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


def test_build_google_provider_config_refuses_scopes_without_openid() -> None:
    with pytest.raises(ValueError, match="scopes must include openid"):
        build_google_provider_config(client_id=CLIENT, scopes=("email", "profile"))


@pytest.mark.parametrize("issuer", ["https://evil.example.com", "http://accounts.google.com", ""])
def test_canonical_google_issuer_rejects_non_admitted(issuer: str) -> None:
    with pytest.raises(OAuthTokenValidationError, match="not an admitted Google issuer"):
        canonical_google_issuer(issuer)


def test_canonical_google_issuer_accepts_short_form() -> None:
    assert canonical_google_issuer("accounts.google.com") == ISSUER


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
