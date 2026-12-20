"""Shipped OIDC verification of the external door's proof credential (#2724).

The external interaction door (``maistro.interactions.gateway``) resolves
invites against a principal a *host-composed verifier* vouches for; without
one, the shipped composition is the refusing verifier
(:class:`maistro.interactions.principal.RefusingExternalPrincipalVerifier`)
and the door answers every claim with the uniform unverified refusal. That is
the fail-closed default, and it stays the default for any deployment that
configures nothing.

This module is the *real* consumer half of that contract, so the composition
gap #2724 records no longer forces a deployment to hand-write crypto: a host
that names its identity issuers gets an :class:`OidcExternalPrincipalVerifier`
that verifies an OIDC **ID token** issued by Entra ID or Google for its own
client (or any issuer a deployment names explicitly) against the issuer's
published JWKS. The verification is the standard one — signing key by ``kid``
from the issuer's keys, RS* algorithms only, exact issuer and audience, expiry
enforced, ``iss``/``sub``/``aud``/``exp`` required — and every failure mode
(the credential is absent, malformed, signed by an unknown key, minted for
another audience or issuer, or expired) raises the same
:class:`~maistro.interactions.principal.ExternalPrincipalUnverified` the
door already maps to its uniform 401, so verification never becomes an oracle
about which issuers a deployment accepts.

Identity mapping follows A2's contract: the principal binds on
``(provider, sub)`` — the email claim is contact metadata and never an
authorization key — and the vouched
:attr:`~maistro.interactions.principal.VerifiedExternalPrincipal.assurance_floor`
is ``AUTHENTICATED`` for an ordinary verified token, raised to ``STEP_UP``
only when the token's ``amr`` evidence names an authentication method the
provider configuration treats as step-up. Nothing here creates accounts,
membership, sessions or any other local authority; the producer half (the
browser flow that makes the provider mint the token for this client) stays
with the deployment.

Configuration is env-driven: the server composes this verifier from
``external_oidc_providers`` in :mod:`maistro.config.settings` and keeps the
refusing verifier when that list is empty.
"""

from __future__ import annotations

import asyncio
import ipaddress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from pydantic import ValidationError

from maistro.graph.durable_runs.interaction import InteractionAssuranceFloor
from maistro.interactions.principal import (
    ExternalPrincipalUnverified,
    VerifiedExternalPrincipal,
)

if TYPE_CHECKING:
    from maistro.config.settings import ExternalOidcProviderSettings

__all__ = [
    "ENTRA_ISSUER_TEMPLATE",
    "ENTRA_JWKS_TEMPLATE",
    "GOOGLE_ISSUER",
    "GOOGLE_JWKS_URL",
    "OidcExternalPrincipalVerifier",
    "OidcProvider",
    "entra_provider",
    "google_provider",
    "resolve_oidc_provider_settings",
]

#: The uniform refusal detail. Every rejected credential raises the same
#: signal with the same message, mirroring the door's uniform 401: a failed
#: verification must not reveal *why* it failed to the presenter.
_REFUSAL_DETAIL = "external principal credential is not verifiable"

#: The only signature algorithm families accepted. Entra ID and Google mint
#: RS256 ID tokens; the family allowlist is pinning, not generosity — a token
#: that announces any other ``alg`` is refused before any key is fetched.
_ALLOWED_ALGORITHMS = ("RS256", "RS384", "RS512")

#: Claims whose absence refuses the token outright: an ID token without its
#: issuer, subject, audience or expiry proves nothing and must not fall back
#: to defaults.
_REQUIRED_CLAIMS = ("iss", "sub", "aud", "exp")

#: Loopback hosts are the one place plain HTTP is accepted, because that is
#: what a provider test environment (an in-process OIDC issuer over real HTTP,
#: the evidence class #2724's scope names) is. Any non-loopback plain-HTTP
#: issuer would carry bearer credentials in the clear, so the configuration
#: refuses it at construction rather than at first use.
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

#: Google's fixed issuer and JWKS endpoints. Google ID tokens always carry
#: ``iss=https://accounts.google.com`` (``accounts.google.com`` without the
#: scheme is the legacy form and is NOT accepted here — exact issuer match).
GOOGLE_ISSUER = "https://accounts.google.com"
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"

#: Entra ID v2.0 endpoints are tenant-scoped: the issuer and the JWKS live
#: under the tenant the app registration serves, and a token minted by one
#: tenant must never verify under another's configuration.
ENTRA_ISSUER_TEMPLATE = "https://login.microsoftonline.com/{tenant}/v2.0"
ENTRA_JWKS_TEMPLATE = "https://login.microsoftonline.com/{tenant}/discovery/v2.0/keys"

_PROVIDER_MAX_LENGTH = 256
_AUDIENCE_MAX_LENGTH = 512
_TENANT_MAX_LENGTH = 128


def _require_https_or_loopback(url: str, *, name: str) -> str:
    """Return ``url`` only if it is https, or plain HTTP on a loopback host.

    This is the provider-test-environment escape hatch, and nothing more: a
    deployment pointing the verifier at a non-loopback plain-HTTP issuer is a
    configuration error, and refusing it at construction keeps the mistake
    from silently becoming the production posture.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        raise ValueError(f"external OIDC {name} is not a usable URL") from None
    if not parts.scheme or not parts.hostname:
        raise ValueError(f"external OIDC {name} is not an absolute URL")
    if parts.scheme == "https":
        return url
    if parts.scheme == "http":
        try:
            loopback = ipaddress.ip_address(parts.hostname) in (
                ipaddress.ip_address("127.0.0.1"),
                ipaddress.ip_address("::1"),
            )
        except ValueError:
            loopback = parts.hostname in _LOOPBACK_HOSTS
        if loopback:
            return url
    raise ValueError(
        f"external OIDC {name} must be https (plain http is accepted only on loopback "
        "hosts, for provider test environments)"
    )


def _reject_url_structure(name: str, value: str, *, field: str) -> None:
    """Refuse values whose characters would change the URL they are placed in."""
    if not value or len(value) > 512 or any(c in value for c in "/\\?#") or value.strip() != value:
        raise ValueError(f"external OIDC {field} {name!r} is not a usable URL component")


@dataclass(frozen=True)
class OidcProvider:
    """One identity issuer whose ID tokens the verifier vouches for.

    ``provider`` is the canonical binding name verified principals carry (the
    string invites are minted against, e.g. ``"entra"`` or ``"google"``);
    ``issuer``/``audience``/``jwks_url`` pin the cryptographic contract. A
    token is vouched only when its signature resolves to a key published at
    ``jwks_url`` AND its ``iss`` equals ``issuer`` AND its ``aud`` equals
    ``audience`` — three independent checks, because each one alone has been
    the root cause of a real cross-provider confusion bug somewhere else.
    """

    provider: str
    issuer: str
    audience: str
    jwks_url: str
    #: When true, a token whose ``email_verified`` claim is not true is
    #: refused even though its ``sub`` would bind. The binding never uses the
    #: email, so the default is off; deployments that use the contact metadata
    #: for delivery can demand its verification here.
    require_email_verified: bool = False
    #: ``amr`` values the provider configuration treats as step-up evidence.
    #: A token carrying one of them vouches ``STEP_UP`` instead of
    #: ``AUTHENTICATED``; the door still enforces the deployment's floor.
    step_up_amr: frozenset[str] = frozenset({"mfa"})

    def __post_init__(self) -> None:
        name = self.provider.strip()
        if not name or len(name) > _PROVIDER_MAX_LENGTH or name != self.provider:
            raise ValueError("external OIDC provider name must be a bounded, unpadded string")
        if not self.audience or len(self.audience) > _AUDIENCE_MAX_LENGTH:
            raise ValueError("external OIDC audience must be a bounded non-empty string")
        _require_https_or_loopback(self.issuer, name="issuer")
        _require_https_or_loopback(self.jwks_url, name="jwks_url")


def google_provider(
    client_id: str,
    *,
    provider: str = "google",
    require_email_verified: bool = False,
    step_up_amr: frozenset[str] = frozenset({"mfa"}),
) -> OidcProvider:
    """The Google preset: tokens minted for ``client_id`` at accounts.google.com."""
    if not client_id:
        raise ValueError("Google OIDC preset requires the OAuth client id (audience)")
    return OidcProvider(
        provider=provider,
        issuer=GOOGLE_ISSUER,
        audience=client_id,
        jwks_url=GOOGLE_JWKS_URL,
        require_email_verified=require_email_verified,
        step_up_amr=step_up_amr,
    )


def entra_provider(
    tenant_id: str,
    client_id: str,
    *,
    provider: str = "entra",
    require_email_verified: bool = False,
    step_up_amr: frozenset[str] = frozenset({"mfa"}),
) -> OidcProvider:
    """The Entra ID v2.0 preset for one tenant's app registration."""
    _reject_url_structure(tenant_id, tenant_id, field="tenant id")
    if len(tenant_id) > _TENANT_MAX_LENGTH:
        raise ValueError("external OIDC Entra tenant id exceeds its bound")
    if not client_id:
        raise ValueError("Entra OIDC preset requires the application (client) id")
    return OidcProvider(
        provider=provider,
        issuer=ENTRA_ISSUER_TEMPLATE.format(tenant=tenant_id),
        audience=client_id,
        jwks_url=ENTRA_JWKS_TEMPLATE.format(tenant=tenant_id),
        require_email_verified=require_email_verified,
        step_up_amr=step_up_amr,
    )


def resolve_oidc_provider_settings(spec: ExternalOidcProviderSettings) -> OidcProvider:
    """Build a frozen :class:`OidcProvider` from :class:`ExternalOidcProviderSettings`.

    A config that names neither a preset nor a full explicit contract raises
    instead of resolving to a spec that would vouch for nothing. Kept in this
    module rather than on ``ExternalOidcProviderSettings`` so
    :mod:`maistro.config.settings` stays free of runtime interaction imports.
    """
    step_up = frozenset(spec.step_up_amr)
    if spec.preset == "google":
        if not spec.client_id:
            raise ValueError("external_oidc provider 'google' preset requires client_id")
        return google_provider(
            spec.client_id,
            provider=spec.provider,
            require_email_verified=spec.require_email_verified,
            step_up_amr=step_up,
        )
    if spec.preset == "entra":
        if not (spec.tenant_id and spec.client_id):
            raise ValueError(
                "external_oidc provider 'entra' preset requires tenant_id and client_id"
            )
        return entra_provider(
            spec.tenant_id,
            spec.client_id,
            provider=spec.provider,
            require_email_verified=spec.require_email_verified,
            step_up_amr=step_up,
        )
    if not (spec.issuer and spec.audience and spec.jwks_url):
        raise ValueError(
            f"external_oidc provider {spec.provider!r} needs a preset or an explicit "
            "issuer, audience and jwks_url"
        )
    return OidcProvider(
        provider=spec.provider,
        issuer=spec.issuer,
        audience=spec.audience,
        jwks_url=spec.jwks_url,
        require_email_verified=spec.require_email_verified,
        step_up_amr=step_up,
    )


class _ClaimsRejected(Exception):
    """Internal: the token decoded but its claims fail the provider contract.

    Never leaves the verifier — every path through it ends in the same
    :class:`ExternalPrincipalUnverified`, keeping refusals uniform.
    """


class OidcExternalPrincipalVerifier:
    """The shipped production consumer at the ``ExternalPrincipalVerifier`` seam.

    The proof credential is an OIDC ID token minted by one of the configured
    issuers for this deployment's client (a host flow — the product's
    OAuthLoginService browser callback, a BFF, or the provider's own hosted
    page — makes the provider mint it; this class verifies what arrives). For
    each configured provider the token must verify against that provider's
    JWKS with its exact issuer and audience; the first provider whose contract
    the token satisfies vouches the principal. If no provider's contract is
    satisfied, the credential is refused with the uniform signal.

    JWKS fetching runs through PyJWT's ``PyJWKClient`` (key caching by ``kid``,
    refresh on unknown kids) inside a worker thread, so issuer I/O never
    blocks the event loop — the same shape the internal auth door
    (``maistro.security.auth_jwt.JWTAuthProvider``) already ships.
    """

    def __init__(self, providers: Any) -> None:
        specs = tuple(providers)
        if not specs:
            raise ValueError(
                "OidcExternalPrincipalVerifier requires at least one configured provider; "
                "an empty configuration must compose the refusing verifier instead"
            )
        self._specs: tuple[OidcProvider, ...] = specs
        self._jwks_clients: dict[str, Any] = {}
        self._client_lock = asyncio.Lock()

    async def verify_external_principal(self, credential: str | None) -> VerifiedExternalPrincipal:
        if not isinstance(credential, str) or not credential.strip():
            raise ExternalPrincipalUnverified(_REFUSAL_DETAIL)
        token = credential.strip()
        for spec in self._specs:
            try:
                claims = await self._decode(token, spec)
                return self._principal(claims, spec)
            except _ClaimsRejected:
                continue
            except Exception:
                # Any decode/verification failure (malformed token, unknown
                # kid, wrong signature, wrong issuer/audience, expiry) refuses
                # THIS provider and lets the uniform refusal stand if no
                # other configured provider accepts the token. The exception
                # detail never reaches the presenter.
                continue
        raise ExternalPrincipalUnverified(_REFUSAL_DETAIL)

    async def _decode(self, token: str, spec: OidcProvider) -> dict[str, Any]:
        import jwt as pyjwt
        from jwt import PyJWKClient

        client = await self._jwks_client(spec, PyJWKClient)

        def _verify() -> dict[str, Any]:
            signing_key = client.get_signing_key_from_jwt(token)
            return pyjwt.decode(
                token,
                signing_key.key,
                algorithms=list(_ALLOWED_ALGORITHMS),
                issuer=spec.issuer,
                audience=spec.audience,
                options={"require": list(_REQUIRED_CLAIMS)},
            )

        try:
            # PyJWKClient performs blocking issuer I/O on cache misses and
            # unknown-kid refreshes; keep it off the event loop (see
            # JWTAuthProvider for the precedent this follows).
            return await asyncio.to_thread(_verify)
        except Exception as err:
            raise _ClaimsRejected(type(err).__name__) from None

    async def _jwks_client(self, spec: OidcProvider, client_cls: type) -> Any:
        existing = self._jwks_clients.get(spec.jwks_url)
        if existing is not None:
            return existing
        async with self._client_lock:
            client = self._jwks_clients.get(spec.jwks_url)
            if client is None:
                client = client_cls(spec.jwks_url, cache_keys=True)
                self._jwks_clients[spec.jwks_url] = client
            return client

    def _principal(self, claims: dict[str, Any], spec: OidcProvider) -> VerifiedExternalPrincipal:
        email, email_verified = self._email_policy(claims, spec)
        try:
            return VerifiedExternalPrincipal(
                provider=spec.provider,
                subject=self._subject(claims),
                email=email,
                email_verified=email_verified,
                display_name=self._display_name(claims),
                assurance_floor=self._floor(claims, spec),
            )
        except ValidationError:
            # A subject that exceeds the principal's bound (or any claim the
            # model rejects) is a refusal, never a pydantic error escaping to
            # the door — the door answers refusals uniformly.
            raise _ClaimsRejected("verified principal claims out of bounds") from None

    @staticmethod
    def _subject(claims: dict[str, Any]) -> str:
        """The binding key: the token's ``sub``, present and non-blank."""
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject.strip():
            raise _ClaimsRejected("subject claim missing or empty")
        # OIDC subjects are opaque: normalization would merge distinct
        # issuer accounts into the same invite authorization binding.
        return subject

    @staticmethod
    def _email_policy(claims: dict[str, Any], spec: OidcProvider) -> tuple[str | None, bool]:
        """Contact metadata only: the email claim, under the provider's policy."""
        email_claim = claims.get("email")
        email = email_claim if isinstance(email_claim, str) and email_claim.strip() else None
        # OIDC defines a JSON boolean, not a truthy value (notably "false"
        # and 1 must never become evidence of verified contact ownership).
        email_verified = claims.get("email_verified") is True
        if spec.require_email_verified and not email_verified:
            raise _ClaimsRejected("email_verified claim does not satisfy the provider policy")
        return email, email_verified

    @staticmethod
    def _display_name(claims: dict[str, Any]) -> str | None:
        for claim in ("name", "preferred_username"):
            value = claims.get(claim)
            if isinstance(value, str) and value.strip():
                return value
        return None

    @staticmethod
    def _floor(claims: dict[str, Any], spec: OidcProvider) -> InteractionAssuranceFloor:
        """``STEP_UP`` only on ``amr`` evidence the provider config names."""
        amr = claims.get("amr")
        if isinstance(amr, (list, tuple)) and any(
            isinstance(method, str) and method in spec.step_up_amr for method in amr
        ):
            return InteractionAssuranceFloor.STEP_UP
        return InteractionAssuranceFloor.AUTHENTICATED
