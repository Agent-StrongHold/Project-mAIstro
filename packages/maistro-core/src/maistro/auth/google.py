"""Google OIDC specialization for canonical external-principal authentication.

Google remains an external authentication source only. MAIstro keeps its own
canonical authorization model. The durable external account key is the
immutable pair ``(iss, sub)`` rather than email, name, or any mutable profile
field.

The generic :mod:`maistro.auth.oauth` client still owns Authorization Code +
PKCE, state/nonce validation, token exchange, and JWKS signature verification.
This module contributes only Google-specific provider metadata and verified
identity normalization.

Recipient binding must never rely on email alone: callers bind to the verified
``(iss, sub)`` subject surfaced by this verifier.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from maistro.auth.oauth import (
    IdTokenVerifier,
    JWKSIdTokenVerifier,
    OAuthProviderConfig,
    OAuthTokenValidationError,
)

GOOGLE_PROVIDER_NAME = "google"
# Google documents both issuer forms; verification must accept only an admitted one.
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
_DEFAULT_ISSUER = "https://accounts.google.com"
_DEFAULT_AUTHORIZATION_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_DEFAULT_TOKEN_URL = "https://oauth2.googleapis.com/token"
_DEFAULT_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
_DEFAULT_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
_DEFAULT_SCOPES = ("openid", "profile", "email")


def canonical_google_issuer(issuer: str) -> str:
    """Normalize and validate a Google issuer to the canonical HTTPS form."""
    if not isinstance(issuer, str):
        raise OAuthTokenValidationError("Google id_token has no valid iss claim")
    if issuer == "accounts.google.com":
        return _DEFAULT_ISSUER
    if issuer == _DEFAULT_ISSUER:
        return _DEFAULT_ISSUER
    raise OAuthTokenValidationError("Google id_token issuer is not an admitted Google issuer")


def _nonempty_str_claim(claims: dict[str, Any], claim: str) -> str:
    value = claims.get(claim)
    if not isinstance(value, str) or not value or value.strip() != value:
        raise OAuthTokenValidationError(f"Google id_token has no valid {claim} claim")
    return value


@dataclass(frozen=True)
class GoogleIdentityKey:
    """Canonical immutable external identity for one Google account."""

    issuer: str
    subject: str

    @property
    def stable_subject(self) -> str:
        """Injective string representation usable by generic identity-link stores."""
        return f"{self.issuer}|{self.subject}"

    @classmethod
    def from_claims(cls, claims: dict[str, Any]) -> GoogleIdentityKey:
        return cls(
            issuer=canonical_google_issuer(_nonempty_str_claim(claims, "iss")),
            subject=_nonempty_str_claim(claims, "sub"),
        )


def build_google_provider_config(
    *,
    client_id: str,
    scopes: tuple[str, ...] = _DEFAULT_SCOPES,
    name: str = GOOGLE_PROVIDER_NAME,
    allowed_hosted_domain: str | None = None,
) -> OAuthProviderConfig:
    """Build the Google OIDC provider configuration.

    ``allowed_hosted_domain`` is validated at verification time (not encoded in
    the URL) because it is an admission constraint on the verified identity.
    It is accepted here only so callers can keep config construction cohesive;
    the verifier enforces it.
    """
    client = client_id.strip()
    if not client:
        raise ValueError("Google client_id must not be blank")
    if "openid" not in scopes:
        raise ValueError("Google scopes must include openid")
    if allowed_hosted_domain is not None:
        hd = allowed_hosted_domain.strip().lower()
        if not hd or " " in hd or "/" in hd or "@" in hd:
            raise ValueError("Google allowed_hosted_domain must be a bare domain")
    return OAuthProviderConfig(
        name=name,
        authorization_url=_DEFAULT_AUTHORIZATION_URL,
        token_url=_DEFAULT_TOKEN_URL,
        client_id=client,
        jwks_url=_DEFAULT_JWKS_URL,
        # ``issuer`` is the canonical form identities normalize to;
        # ``extra_issuers`` admits Google's documented bare-host spelling so a
        # real token signed with it passes generic issuer validation (PyJWT and
        # the claim checks both admit exactly issuer + extra_issuers) and is
        # then canonicalized by GoogleIdentityKey.from_claims below. Anything
        # else still fails closed.
        issuer=_DEFAULT_ISSUER,
        extra_issuers=tuple(i for i in GOOGLE_ISSUERS if i != _DEFAULT_ISSUER),
        userinfo_url=_DEFAULT_USERINFO_URL,
        scopes=scopes,
        require_id_token=True,
    )


class GoogleIdTokenVerifier:
    """JWKS verifier that normalizes verified Google ``iss`` + ``sub`` identity.

    The delegate verifies signature, issuer, audience, expiry, nonce and the
    ordinary OIDC subject first. Only then do we inspect Google claims. The
    returned ``sub`` is replaced by the injective canonical ``iss|sub`` key so
    the existing ``IdentityLinkStore(provider, sub)`` persists the stable
    external identity without making the generic store Google-aware.

    Email is never used as the identity key. When an allowed hosted domain is
    configured, the verified ``hd`` claim must match it; absence or mismatch
    fails closed. This is the Google analogue of Entra's permitted-tenant check.
    """

    def __init__(
        self,
        *,
        allowed_hosted_domain: str | None = None,
        delegate: IdTokenVerifier | None = None,
    ) -> None:
        hd = allowed_hosted_domain.strip().lower() if allowed_hosted_domain else None
        if allowed_hosted_domain is not None and not hd:
            raise ValueError("allowed_hosted_domain must not be blank")
        self._allowed_hd = hd
        self._delegate = delegate or JWKSIdTokenVerifier()

    async def verify(
        self,
        id_token: str,
        config: OAuthProviderConfig,
        http: httpx.AsyncClient,
        nonce: str | None,
    ) -> dict[str, Any]:
        claims = await self._delegate.verify(id_token, config, http, nonce)
        identity = GoogleIdentityKey.from_claims(claims)

        if self._allowed_hd is not None:
            hd = claims.get("hd")
            if not isinstance(hd, str) or hd.strip().lower() != self._allowed_hd:
                raise OAuthTokenValidationError("Google id_token hosted domain is not admitted")

        normalized = dict(claims)
        # Stable key is (iss, sub). Email remains a contact field only.
        normalized["sub"] = identity.stable_subject
        normalized["iss"] = identity.issuer
        return normalized


__all__ = [
    "GOOGLE_ISSUERS",
    "GOOGLE_PROVIDER_NAME",
    "GoogleIdTokenVerifier",
    "GoogleIdentityKey",
    "build_google_provider_config",
    "canonical_google_issuer",
]
