"""Typed authority evidence for capability approvals.

Approval providers may expose a human-facing resolver, but an actor string is
not authority.  The typed evidence below lets a policy boundary distinguish a
verified human decision from an untrusted provider-shaped value while keeping
workflow scope bound to one approval request.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Literal

_PROCESS_APPROVAL_SECRET = secrets.token_urlsafe(32)


@dataclass(frozen=True)
class ApprovalAuthority:
    """Authority bound to one approval request and one effect scope."""

    kind: Literal["human", "delegated"]
    principal: str
    scope: str
    evidence_id: str
    signature: str = ""


def _authority_payload(authority: ApprovalAuthority) -> bytes:
    return json.dumps(
        {
            "kind": authority.kind,
            "principal": authority.principal,
            "scope": authority.scope,
            "evidence_id": authority.evidence_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def approval_signing_secret() -> str:
    """Return the deployment key, or an ephemeral process key for local mode."""
    return os.environ.get("CONDUCTOR_APPROVAL_SIGNING_SECRET", _PROCESS_APPROVAL_SECRET)


def sign_approval_authority(authority: ApprovalAuthority, secret: str) -> str:
    """Sign authority evidence without exposing the secret to the model."""
    return hmac.new(
        secret.encode("utf-8"), _authority_payload(authority), hashlib.sha256
    ).hexdigest()


def verify_approval_authority(authority: ApprovalAuthority, secret: str) -> bool:
    """Verify cryptographically signed human or delegated authority."""
    if not secret or not authority.signature:
        return False
    expected = sign_approval_authority(authority, secret)
    return hmac.compare_digest(expected, authority.signature)


class Assurance(StrEnum):
    """Ordered authentication-assurance classes for a human decision (#2712).

    The level describes *how the person was authenticated when they decided*,
    which is a different question from *who* decided (``ApprovalAuthority.
    principal``) and from *whether the effect was allowed* (policy). Keeping it
    a separate, ordered claim is what lets a deployment require step-up for an
    irreversible effect without inventing a second authorization path.

    Ranking is deliberately coarse and monotonic:

    - ``PASSWORD`` — one-factor session, including a federated Entra/Google
      login with no step-up claim. Per #2712 that alone proves identity, never
      presence or artifact binding.
    - ``OTP`` — a second factor was presented (TOTP / push). Phishable and not
      bound to the approved payload.
    - ``MFA`` — a multi-factor session, still not bound to the artifact.
    - ``WEBAUTHN`` — a human-presence assertion over the exact approval payload
      (ADR-090726-9a4e leg 1). The only class that proves a person signed *this*
      effect.

    Anything else — an empty string, ``"email"``, a made-up tier, a non-string —
    is *not* an assurance level at all: :func:`parse_assurance` returns ``None``
    and every consumer fails closed. A default email reply is therefore refused
    by construction rather than by a denylist.
    """

    PASSWORD = "password"
    OTP = "otp"
    MFA = "mfa"
    WEBAUTHN = "webauthn"

    @property
    def rank(self) -> int:
        """Position on the ladder; higher means stronger evidence."""
        return _ASSURANCE_RANK[self]


#: Spelled out rather than derived from declaration order: reordering the enum
#: (or inserting a level) must be a deliberate edit, not a silent re-ranking.
_ASSURANCE_RANK: dict[Assurance, int] = {
    Assurance.PASSWORD: 1,
    Assurance.OTP: 2,
    Assurance.MFA: 3,
    Assurance.WEBAUTHN: 4,
}


def parse_assurance(value: object) -> Assurance | None:
    """Parse an assurance claim strictly; anything unknown is ``None``.

    No aliasing and no fuzzy matching: ``"WebAuthn "`` normalizes, ``"mfa+sms"``,
    ``"email"`` and ``None`` do not resolve to a level, and an unresolved claim
    can never satisfy a floor.
    """

    if not isinstance(value, str):
        return None
    try:
        return Assurance(value.strip().lower())
    except ValueError:
        return None


def assurance_satisfies(claim: object, floor: object) -> bool:
    """True only when *both* sides name a known level and the claim is at least

    the floor. An unknown claimed level, an unknown required level, or a weak
    one all return ``False`` — the fail-closed reading of "insufficient
    assurance" (#2712 AC-3).
    """

    claimed = parse_assurance(claim)
    required = parse_assurance(floor)
    if claimed is None or required is None:
        return False
    return claimed.rank >= required.rank


@dataclass(frozen=True)
class ApprovalEvidence:
    """A server-verifiable claim that one principal decided one payload.

    The record is *evidence about a decision*, not the decision: it names who
    (``principal``), how well (``assurance``), over which exact request
    (``request_id`` + ``request_digest``) and under which authenticator
    artifact (``evidence_id`` / ``issued_at``). ``signature`` is produced by the
    canonical approval-evidence seam over all of it, so a claim cannot be
    re-pointed at another payload, another approver or another level without
    breaking verification — the property #2712 needs and that a caller-supplied
    label cannot provide.
    """

    principal: str
    assurance: str
    request_id: str
    request_digest: str
    evidence_id: str = ""
    issued_at: str = ""
    signature: str = ""


def approval_evidence_authority(evidence: ApprovalEvidence) -> ApprovalAuthority:
    """Map assurance evidence onto the canonical ``ApprovalAuthority`` shape.

    ADR-090726-9a4e makes ``maistro.capabilities.authority`` the one evidence
    seam (the RSI promotion gate maps its bindings the same way), so the
    assurance claim is signed by the existing scheme instead of a second one:
    the scope binds request id + exact payload digest, and the evidence id
    commits every remaining binding. Replacing any field — including the
    assurance level — changes the signed payload.
    """

    bindings = json.dumps(
        {
            "assurance": evidence.assurance,
            "evidence_id": evidence.evidence_id,
            "issued_at": evidence.issued_at,
            "principal": evidence.principal,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return ApprovalAuthority(
        kind="human",
        principal=evidence.principal,
        scope=f"{evidence.request_id}#{evidence.request_digest}",
        evidence_id=hashlib.sha256(bindings).hexdigest(),
        signature=evidence.signature,
    )


def verify_approval_evidence(evidence: ApprovalEvidence, secret: str) -> tuple[bool, str]:
    """Verify an assurance claim, returning ``(valid, reason)``.

    Fails closed on every shape that proves nothing: an unnamed principal, an
    unknown assurance class, a claim not bound to a request and its digest, a
    deployment without a signing key, no signature, and a signature that does
    not cover these exact bindings. Minting a claim is the step-up ceremony's
    job (ADR-090726-9a4e phases 2-4): ``sign_approval_authority`` over
    :func:`approval_evidence_authority` under ``approval_signing_secret``.
    """

    if not evidence.principal.strip():
        return False, "unattributed_evidence"
    if parse_assurance(evidence.assurance) is None:
        return False, "unknown_assurance_level"
    if not evidence.request_id.strip() or not evidence.request_digest.strip():
        return False, "unbound_evidence"
    if not secret:
        return False, "approval_signing_unavailable"
    if not evidence.signature:
        return False, "unsigned_evidence"
    if not verify_approval_authority(approval_evidence_authority(evidence), secret):
        return False, "signature_mismatch"
    return True, ""


def _vulture_assurance_usage() -> None:
    """Keep the assurance seam visible to production-only scans (#2712).

    ``Assurance`` / ``parse_assurance`` / ``assurance_satisfies`` are read by
    consumers outside the ``packages/*/src`` Vulture surface (the Conductor HITL
    door and the step-up ceremony adapters mint and compare levels there), and
    ``sign_approval_authority`` over ``approval_evidence_authority`` is the
    documented minting composition. Non-executing reference, not a shim: it
    records the reviewed downstream consumer instead of banking real evidence
    helpers as dead code.
    """

    _ = (Assurance.WEBAUTHN.rank, parse_assurance, assurance_satisfies)


if TYPE_CHECKING:  # pragma: no cover - marker only, never executes
    _ = _vulture_assurance_usage
