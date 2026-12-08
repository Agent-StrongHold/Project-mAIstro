"""Product-level Microsoft Entra specialization for the generic OAuth service.

The core OAuth client remains provider-agnostic.  Hive selects this verifier at
the product boundary so a provider named ``entra`` receives Microsoft-specific
configuration and immutable ``tid``/``oid`` checks, while every other OIDC
provider continues through the ordinary JWKS verifier unchanged.
"""

from __future__ import annotations

from urllib.parse import urlsplit
from uuid import UUID

import httpx

from maistro.auth.entra import ENTRA_PROVIDER_NAME, EntraIdTokenVerifier
from maistro.auth.google import GoogleIdTokenVerifier
from maistro.auth.oauth import (
    IdTokenVerifier,
    JWKSIdTokenVerifier,
    OAuthProviderConfig,
    OAuthTokenValidationError,
)

_ENTRA_HOST = "login.microsoftonline.com"


def entra_tenant_from_provider_config(config: OAuthProviderConfig) -> str:
    """Validate that a provider config is one tenant-specific Microsoft v2 config.

    Selection is the caller's authority (the configured tenant mapping or the
    literal ``entra`` name in :class:`ProductIdTokenVerifier`); this function
    only validates the endpoint shape and derives the admitted directory UUID,
    so a tenant provider configured under any name is checked identically.
    """
    if config.issuer is None:
        raise OAuthTokenValidationError("Entra provider requires a tenant-specific issuer")

    parsed = urlsplit(config.issuer)
    if (
        parsed.scheme != "https"
        or parsed.hostname != _ENTRA_HOST
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise OAuthTokenValidationError("Entra issuer is not a Microsoft tenant v2 issuer")

    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) != 2 or parts[1] != "v2.0":
        raise OAuthTokenValidationError("Entra issuer must identify one concrete v2 tenant")
    try:
        tenant_id = str(UUID(parts[0]))
    except ValueError as exc:
        raise OAuthTokenValidationError("Entra issuer tenant must be a directory UUID") from exc

    base = f"https://{_ENTRA_HOST}/{tenant_id}"
    expected = {
        "authorization_url": f"{base}/oauth2/v2.0/authorize",
        "token_url": f"{base}/oauth2/v2.0/token",
        "jwks_url": f"{base}/discovery/v2.0/keys",
        "issuer": f"{base}/v2.0",
    }
    actual = {
        "authorization_url": config.authorization_url,
        "token_url": config.token_url,
        "jwks_url": config.jwks_url,
        "issuer": config.issuer,
    }
    if actual != expected:
        raise OAuthTokenValidationError(
            "Entra provider endpoints must all belong to the configured tenant"
        )
    if config.userinfo_url is not None:
        raise OAuthTokenValidationError(
            "Entra human login must derive identity from the verified id_token"
        )
    if not config.require_id_token or "openid" not in config.scopes:
        raise OAuthTokenValidationError("Entra human login requires an OIDC id_token")
    return tenant_id


class ProductIdTokenVerifier:
    """Dispatch provider-specific claim verification without changing OAuth core.

    - ``entra`` (the literal name, fail-closed) or any provider key in the
      configured ``entra_tenant_ids`` mapping: enforces the admitted tenant and
      normalizes stable identity to ``tid:oid`` (no email/UPN identity key).
      The mapping is the dispatch authority for a tenant provider configured
      under a non-literal name, exactly as the Google mapping is: the config
      builder derives tenant endpoints from ``entra_tenant_id`` regardless of
      name, so verification must admit the same providers by whatever name they
      are configured under. The literal ``entra`` name is retained as a
      fail-closed fallback so a pre-existing provider named ``entra`` keeps its
      tenant checks and already-linked ``tid:oid`` subjects.
    - any provider key in ``google_allowed_hosted_domains``: enforces Google
      issuer and the mapped hosted-domain admission (``None`` = unconstrained),
      and normalizes stable identity to ``iss|sub`` (no email identity key).
    - any other provider: generic JWKS OIDC verification only.

    The Google mapping is the dispatch authority for the same reason the Entra
    tenant is derived from the config: the verifier must admit exactly the
    providers the configuration marked, by whatever name they are configured
    under. Google's issuer is one constant for every Workspace, so the
    hosted-domain check is the *only* permitted-tenant control a Google
    deployment has; a flagged provider that fell through to the generic
    verifier would lose it silently.
    """

    def __init__(
        self,
        generic: IdTokenVerifier | None = None,
        *,
        google_allowed_hosted_domains: dict[str, str | None] | None = None,
        entra_tenant_ids: dict[str, str] | None = None,
    ) -> None:
        self._generic = generic or JWKSIdTokenVerifier()
        self._google_allowed_hosted_domains = dict(google_allowed_hosted_domains or {})
        self._entra_tenant_ids = dict(entra_tenant_ids or {})

    async def verify(
        self,
        id_token: str,
        config: OAuthProviderConfig,
        http: httpx.AsyncClient,
        nonce: str | None,
    ) -> dict[str, object]:
        mapped_tenant = self._entra_tenant_ids.get(config.name)
        if mapped_tenant is not None or config.name == ENTRA_PROVIDER_NAME:
            tenant_id = entra_tenant_from_provider_config(config)
            if mapped_tenant is not None and tenant_id != mapped_tenant:
                raise OAuthTokenValidationError(
                    "Entra provider tenant does not match the configured admitted tenant"
                )
            verifier = EntraIdTokenVerifier(tenant_id=tenant_id, delegate=self._generic)
            return await verifier.verify(id_token, config, http, nonce)
        if config.name in self._google_allowed_hosted_domains:
            verifier = GoogleIdTokenVerifier(
                allowed_hosted_domain=self._google_allowed_hosted_domains[config.name],
                delegate=self._generic,
            )
            return await verifier.verify(id_token, config, http, nonce)
        return await self._generic.verify(id_token, config, http, nonce)


__all__ = ["ProductIdTokenVerifier", "entra_tenant_from_provider_config"]
