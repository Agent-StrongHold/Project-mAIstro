from __future__ import annotations

from typing import Any

import httpx
import pytest
from services.entra_oauth import ProductIdTokenVerifier, entra_tenant_from_provider_config

from maistro.auth.entra import build_entra_provider_config
from maistro.auth.google import build_google_provider_config
from maistro.auth.oauth import OAuthProviderConfig, OAuthTokenValidationError

TENANT = "11111111-2222-3333-4444-555555555555"
OBJECT = "99999999-8888-7777-6666-555555555555"
CLIENT = "maistro-enterprise-client"


class StubVerifier:
    def __init__(self, claims: dict[str, Any]) -> None:
        self.claims = claims
        self.calls: list[str] = []

    async def verify(
        self,
        id_token: str,
        config: OAuthProviderConfig,
        http: httpx.AsyncClient,
        nonce: str | None,
    ) -> dict[str, Any]:
        self.calls.append(config.name)
        return dict(self.claims)


def _entra() -> OAuthProviderConfig:
    return build_entra_provider_config(tenant_id=TENANT, client_id=CLIENT)


def test_product_config_extracts_only_concrete_matching_entra_tenant() -> None:
    assert entra_tenant_from_provider_config(_entra()) == TENANT


@pytest.mark.parametrize(
    "config",
    [
        OAuthProviderConfig(
            name="entra",
            authorization_url="https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
            token_url="https://login.microsoftonline.com/common/oauth2/v2.0/token",
            client_id=CLIENT,
            jwks_url="https://login.microsoftonline.com/common/discovery/v2.0/keys",
            issuer="https://login.microsoftonline.com/common/v2.0",
            require_id_token=True,
        ),
        OAuthProviderConfig(
            name="entra",
            authorization_url=f"https://evil.example/{TENANT}/oauth2/v2.0/authorize",
            token_url=f"https://evil.example/{TENANT}/oauth2/v2.0/token",
            client_id=CLIENT,
            jwks_url=f"https://evil.example/{TENANT}/discovery/v2.0/keys",
            issuer=f"https://evil.example/{TENANT}/v2.0",
            require_id_token=True,
        ),
    ],
)
def test_multitenant_alias_or_non_microsoft_entra_issuer_is_rejected(
    config: OAuthProviderConfig,
) -> None:
    with pytest.raises(OAuthTokenValidationError):
        entra_tenant_from_provider_config(config)


def test_cross_tenant_endpoint_mix_is_rejected() -> None:
    config = _entra()
    mixed = OAuthProviderConfig(
        **{
            **config.__dict__,
            "token_url": "https://login.microsoftonline.com/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/oauth2/v2.0/token",
        }
    )

    with pytest.raises(OAuthTokenValidationError, match="endpoints"):
        entra_tenant_from_provider_config(mixed)


def test_entra_userinfo_endpoint_is_rejected_to_keep_identity_on_verified_id_token() -> None:
    config = _entra()
    with_userinfo = OAuthProviderConfig(
        **{**config.__dict__, "userinfo_url": "https://graph.microsoft.com/oidc/userinfo"}
    )

    with pytest.raises(OAuthTokenValidationError, match="verified id_token"):
        entra_tenant_from_provider_config(with_userinfo)


@pytest.mark.asyncio
async def test_generic_provider_uses_generic_verifier_unchanged() -> None:
    generic = StubVerifier({"sub": "ordinary-subject"})
    verifier = ProductIdTokenVerifier(generic=generic)
    config = OAuthProviderConfig(
        name="oidc",
        authorization_url="https://idp.example/authorize",
        token_url="https://idp.example/token",
        client_id="client",
        jwks_url="https://idp.example/jwks",
        issuer="https://idp.example",
        require_id_token=True,
    )

    async with httpx.AsyncClient() as http:
        claims = await verifier.verify("token", config, http, "nonce")

    assert generic.calls == ["oidc"]
    assert claims["sub"] == "ordinary-subject"


@pytest.mark.asyncio
async def test_entra_provider_dispatches_verified_claims_to_tid_oid_normalization() -> None:
    generic = StubVerifier(
        {
            "sub": "pairwise-subject",
            "tid": TENANT,
            "oid": OBJECT,
            "email": "person@example.test",
        }
    )
    verifier = ProductIdTokenVerifier(generic=generic)

    async with httpx.AsyncClient() as http:
        claims = await verifier.verify("token", _entra(), http, "nonce")

    assert generic.calls == ["entra"]
    assert claims["sub"] == f"{TENANT}:{OBJECT}"
    assert claims["email"] == "person@example.test"


@pytest.mark.asyncio
async def test_entra_wrong_tid_is_denied_after_generic_crypto_verification() -> None:
    generic = StubVerifier(
        {
            "sub": "pairwise-subject",
            "tid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            "oid": OBJECT,
        }
    )
    verifier = ProductIdTokenVerifier(generic=generic)

    async with httpx.AsyncClient() as http:
        with pytest.raises(OAuthTokenValidationError, match="tenant is not admitted"):
            await verifier.verify("token", _entra(), http, "nonce")

    assert generic.calls == ["entra"]


# --- Google dispatch (#2706) -------------------------------------------------
#
# The hosted-domain mapping is the dispatch authority for the Google
# specialization, exactly as the config is for Entra's tenant. Google's issuer
# is one constant for every Workspace, so `hd` is a deployment's only
# permitted-tenant control; a flagged provider that fell through to the generic
# verifier would lose it silently.

GOOGLE_ISSUER = "https://accounts.google.com"
GOOGLE_SUB = "google-sub-1234567890"


def _google(name: str = "google") -> OAuthProviderConfig:
    return build_google_provider_config(client_id=CLIENT, name=name)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_name", ["google", "googlecorp", "workspace-idp"])
async def test_flagged_google_provider_dispatches_by_mapping_not_by_name(
    provider_name: str,
) -> None:
    generic = StubVerifier({"sub": GOOGLE_SUB, "iss": GOOGLE_ISSUER, "hd": "other.example"})
    verifier = ProductIdTokenVerifier(
        generic=generic, google_allowed_hosted_domains={provider_name: "corp.example"}
    )

    async with httpx.AsyncClient() as http:
        with pytest.raises(OAuthTokenValidationError, match="hosted domain is not admitted"):
            await verifier.verify("token", _google(provider_name), http, "nonce")

    # Crypto verification ran first (delegate is always consulted), then the
    # Google admission refused the foreign hosted domain.
    assert generic.calls == [provider_name]


@pytest.mark.asyncio
async def test_flagged_google_provider_normalizes_iss_sub_under_any_name() -> None:
    generic = StubVerifier(
        {"sub": GOOGLE_SUB, "iss": GOOGLE_ISSUER, "hd": "corp.example", "email": "p@corp.example"}
    )
    verifier = ProductIdTokenVerifier(
        generic=generic, google_allowed_hosted_domains={"googlecorp": "corp.example"}
    )

    async with httpx.AsyncClient() as http:
        claims = await verifier.verify("token", _google("googlecorp"), http, "nonce")

    assert claims["sub"] == f"{GOOGLE_ISSUER}|{GOOGLE_SUB}"
    assert claims["email"] == "p@corp.example"
    assert generic.calls == ["googlecorp"]


@pytest.mark.asyncio
async def test_unmapped_provider_named_google_is_not_google_specialized() -> None:
    """The name alone selects nothing: without a mapping entry the generic
    verifier's claims pass through untouched (no re-keying of an existing
    generic ``google`` provider's already-linked subjects)."""
    generic = StubVerifier({"sub": "generic-subject", "iss": "https://idp.example"})
    verifier = ProductIdTokenVerifier(generic=generic)

    async with httpx.AsyncClient() as http:
        claims = await verifier.verify("token", _google("google"), http, "nonce")

    assert generic.calls == ["google"]
    assert claims["sub"] == "generic-subject"


@pytest.mark.asyncio
async def test_mapped_google_provider_without_hosted_domain_is_unconstrained() -> None:
    generic = StubVerifier({"sub": GOOGLE_SUB, "iss": GOOGLE_ISSUER, "hd": "anywhere.example"})
    verifier = ProductIdTokenVerifier(
        generic=generic, google_allowed_hosted_domains={"googlecorp": None}
    )

    async with httpx.AsyncClient() as http:
        claims = await verifier.verify("token", _google("googlecorp"), http, "nonce")

    assert claims["sub"] == f"{GOOGLE_ISSUER}|{GOOGLE_SUB}"
