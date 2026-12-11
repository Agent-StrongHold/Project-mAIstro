"""Verified external principal seam (epic #2703 A2 composed for #2724).

The external interaction door must never authorize on a *self-asserted*
identity claim. Before this seam, the shipped HTTP door trusted the
``X-External-Identity`` header verbatim, so anyone who obtained a forwarded
invite link and knew the intended recipient's contact string could reveal and
settle someone else's interaction
(``test_forwarded_link_cannot_impersonate_recipient_by_header`` pinned that
hole as a strict expected failure). This module is the composition contract
that closes it:

* :class:`VerifiedExternalPrincipal` is the only identity evidence the door
  accepts. It is produced by an identity verifier the host composes at
  startup — an OIDC code exchange against Entra or Google (the product's
  ``OAuthLoginService.authenticate_external_principal``), or any other
  reviewed authority — never by the request itself.
* :class:`ExternalPrincipalVerifier` is the seam the host implements. The
  shipped server composes :class:`RefusingExternalPrincipalVerifier` until a
  host installs a real one, so an uncomposed deployment fails closed instead
  of regressing to header trust.
* :func:`canonical_binding` is the canonical comparable identity key. It uses
  the same injective length-prefixed form as the product invitation service's
  ``RecipientIdentity.binding`` (``packages/hive-conductor/backend/services/
  interaction_invitations.py``), so an invite minted for a verified principal
  and a principal verified at the door compare without a second binding
  dialect. Email is delivery metadata and is never part of the key, matching
  the A2 rule that the binding must survive a rename.

The seam adds no authority of its own: a verifier proves *identity only*. It
cannot mint a session, a membership, a workspace grant, or an invite — those
remain the canonical member and HITL boundaries.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from maistro.graph.durable_runs.interaction import (
    InteractionAssuranceFloor,
    assurance_floor_at_least,
)

__all__ = [
    "ExternalPrincipalUnverified",
    "ExternalPrincipalVerifier",
    "RefusingExternalPrincipalVerifier",
    "VerifiedExternalPrincipal",
    "assurance_floor_at_least",
    "canonical_binding",
    "is_canonical_binding",
]

_PROVIDER_MAX_LENGTH = 256
_SUBJECT_MAX_LENGTH = 512


class ExternalPrincipalUnverified(ValueError):
    """The presented credential is absent, malformed, expired, or untrusted.

    Uniform refusal signal: callers answer it with the same response a forged
    token gets, so a failed verification never becomes an oracle about the
    invite the credential was presented against.
    """


def canonical_binding(provider: str, subject: str) -> str:
    """The canonical comparable form of a verified principal's identity key.

    Injective because of the length prefix: ``("1:a:b", "c")`` and ``("1:a",
    "b:c")`` render differently, so two providers cannot collide on one
    string. This is the same form the product invitation service binds
    recipients with, which is what lets an invite minted for a verified
    principal and a principal verified at the door be compared directly.
    """
    for name, value in (("provider", provider), ("subject", subject)):
        if not value.strip():
            raise ExternalPrincipalUnverified(f"verified principal requires a {name}")
    if len(provider) > _PROVIDER_MAX_LENGTH:
        raise ExternalPrincipalUnverified("verified principal provider exceeds its bound")
    if len(subject) > _SUBJECT_MAX_LENGTH:
        raise ExternalPrincipalUnverified("verified principal subject exceeds its bound")
    return f"{len(provider)}:{provider}:{subject}"


def is_canonical_binding(value: str) -> bool:
    """Whether ``value`` parses as a canonical binding (never throws)."""
    parts = value.split(":", 2)
    if len(parts) != 3:
        return False
    prefix, provider, subject = parts
    if not prefix.isdigit():
        return False
    if int(prefix) != len(provider) or not provider or not subject:
        return False
    return len(provider) <= _PROVIDER_MAX_LENGTH and len(subject) <= _SUBJECT_MAX_LENGTH


class VerifiedExternalPrincipal(BaseModel):
    """Identity evidence produced by a composed verifier, never by a request.

    ``binding`` is the only authorization-relevant value: the external door
    resolves an invite by comparing the invite's ``external_identity`` with
    this key. ``email`` and ``display_name`` are delivery/contact metadata;
    ``assurance_floor`` is the evidence level the verifier vouches it checked
    (an OIDC verifier that confirmed a verified email maps to
    ``AUTHENTICATED``; one that additionally verified step-up or signed
    assertions maps higher) — the door enforces the floor a deployment's
    policy demands, and a weaker factor is refused rather than degraded.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str = Field(min_length=1, max_length=_PROVIDER_MAX_LENGTH)
    subject: str = Field(min_length=1, max_length=_SUBJECT_MAX_LENGTH)
    email: str | None = Field(default=None, max_length=512)
    email_verified: bool = False
    display_name: str | None = Field(default=None, max_length=256)
    assurance_floor: InteractionAssuranceFloor = InteractionAssuranceFloor.AUTHENTICATED

    @property
    def binding(self) -> str:
        """The canonical identity key this principal resolves invites by."""
        return canonical_binding(self.provider, self.subject)

    def satisfies(self, minimum: InteractionAssuranceFloor | None) -> bool:
        """Whether this principal's vouched evidence meets ``minimum``.

        ``None`` (an invite or deployment that demands no floor) is satisfied
        by any *verified* principal: the door never resolves an invite with an
        unverified claim at all, so the only question left is the floor.
        """
        if minimum is None:
            return True
        return assurance_floor_at_least(self.assurance_floor, minimum)


@runtime_checkable
class ExternalPrincipalVerifier(Protocol):
    """The seam a host implements to make the external door usable.

    ``credential`` is whatever bearer proof the deployment's verification
    flow issues to a verified external principal (an OIDC code pair at the
    callback, an interaction-scoped verified session token, a redemption
    receipt the host can revalidate). The protocol deliberately does not name
    its format: the verifier owns that dialect, and the door only requires
    that it either vouches a :class:`VerifiedExternalPrincipal` or raises
    :class:`ExternalPrincipalUnverified`.
    """

    async def verify_external_principal(
        self, credential: str | None
    ) -> VerifiedExternalPrincipal: ...


class RefusingExternalPrincipalVerifier:
    """The fail-closed composition the server ships with.

    Until a host installs a real identity verifier, every external claim is
    refused: an uncomposed deployment must answer the external door with the
    uniform unverified refusal rather than silently regressing to trusting a
    self-asserted header. The class is also the honest default for tests that
    pin the uncomposed posture.
    """

    async def verify_external_principal(self, credential: str | None) -> VerifiedExternalPrincipal:
        raise ExternalPrincipalUnverified(
            "no external principal verifier is composed for this deployment"
        )
