"""Signed Workshop Agent capability chain for delegated admission (#2882).

Implements the in-process identity primitive of ADR-121426-c8e1 section 2: a
signed capability-token chain, ``{iss}.{sub}.{cap}.{exp}`` with expiry and
revocation, walking ``iss`` to a known user root. The user root key is the
user's Ed25519 key on the conductor seed path (ADR-021 / ADR-028,
``m/44'/9000'/<user-index>'``); an agent link carries ``iss`` = the parent
key and ``sub`` = the agent's own key. Signature, expiry and attenuation are
checked on every link inside the Run write (:mod:`maistro.runs.store_boundary`).

This module deliberately does NOT extend ``maistro.identity.lifecycle``: that
module's DID model ("iss is an issuer DID", agent ``did:key`` identities) is
the mismatch ADR-121426 names. Here ``iss``/``sub`` are raw 32-byte Ed25519
public keys in hex — no DID, no BIP-322, no Lightning, and no ``wa_``-style
string-shape guards anywhere in the chain (the ADR withdraws prefix
admission/refusal).

Trust is never caller-supplied: verification takes a
:class:`TrustedUserRoots` resolver injected at wiring time — the deployment's
user-root custody — and a chain whose root is not one of the trusting
principal's resolved keys is refused. Production deployments have no user-root
custody wired yet (the conductor seed vault seam does not expose per-user
keys to the server), so the boundary is constructed without a resolver and
delegated admission and resumption fail closed with ``no agent authority``
until that prerequisite lands. The resolver protocol keeps the verification
independently testable in the meantime.

Revocation rides the existing durable grant store — the authority this chain
attaches to, not an alternate authority store: revoking a Workshop Agent
grant revokes every chain below it (ADR-121426 section 1), and the boundary
re-decides the grant on every admission and resumption. Per-link token
revocation for subagent chains (a durable token store) is deferred with the
subagent slice; in this slice a chain's terminal link must name the granted
principal, so a subagent chain finds no grant and fails closed.

No bearer secret is persisted: the Run records each link's public identity
(issuer and subject keys, capability set, expiry, Workspace, agent principal)
as provenance — never a signature or private key, so a recorded chain cannot
be replayed as authority; the acting agent re-presents a fresh proof (chain
plus a live possession signature by its own key) at every admission and
resumption.

This module requires the ``identity`` extra (PyNaCl), like
``maistro.identity``; it is imported lazily by the boundary so the core runs
without it, and it is NOT re-exported from ``maistro.workspaces.agent_delegation``
``__init__`` for the same reason.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol, runtime_checkable

try:
    from nacl.exceptions import BadSignatureError
    from nacl.signing import VerifyKey
except ModuleNotFoundError as exc:  # pragma: no cover - same guard as identity
    raise ImportError(
        f"maistro.workspaces.agent_delegation.capability requires the 'identity' extra "
        f"(missing: {exc.name}). Install it with:  pip install 'maistro-core[identity]'"
    ) from exc

#: Domain tag for every signed byte string: a capability signature never
#: verifies against a message minted by another protocol (or vice versa).
_CAPABILITY_DOMAIN = "maistro.capability.v1"

#: The M1 delegated authority vocabulary: what a Workshop Agent link may ask
#: for at the Run admission seam. Everything else exceeds the parent and is
#: refused at verification (attenuation, ADR-121426 section 1/2).
CAP_RUN = "run"
ROOT_CAPABILITIES: frozenset[str] = frozenset({CAP_RUN})

#: How long a possession signature stays fresh. A replayed proof older than
#: this window no longer authenticates the caller.
POSSESSION_MAX_AGE_SECONDS = 300

#: Actions a possession signature may bind, so an admission proof cannot be
#: replayed as a resumption proof (and vice versa).
ACTION_ADMIT_RUN = "admit-run"
ACTION_RESUME_RUN = "resume-run"


class CapabilityChainRefused(ValueError):
    """A presented capability chain or possession proof did not verify."""


# ---------------------------------------------------------------------------
# The signed link
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SignedCapabilityLink:
    """One attenuating link of the in-process capability chain.

    ``iss`` is the parent's 32-byte Ed25519 public key (hex); ``sub`` is the
    delegated key (hex); ``cap`` is the attenuated capability set; ``exp`` is
    the unix-second expiry. The signature is by the ``iss`` private key over
    :meth:`canonical_form` — possession of the parent key is what makes this
    link authority, so only custody holders can mint links.

    The Workspace and agent-principal bindings are the #2882 admission ties:
    a link is authority for exactly one Workspace and names exactly the
    principal its ``sub`` key acts as, so a chain cannot be transplanted
    across Workspaces or principals.
    """

    iss: str
    sub: str
    cap: frozenset[str]
    workspace_id: str
    agent_principal_id: str
    exp: int
    signature: bytes = b""

    def canonical_form(self) -> bytes:
        cap = ",".join(sorted(self.cap))
        return (
            f"{_CAPABILITY_DOMAIN}:{self.iss}.{self.sub}.{cap}.{self.exp}"
            f".{self.workspace_id}.{self.agent_principal_id}"
        ).encode()

    def public_dict(self) -> dict[str, object]:
        """The link's public identity for Run provenance — never a secret.

        Deliberately omits the signature: provenance answers who acted under
        whose authority; it is not a re-presentable credential.
        """
        return {
            "iss": self.iss,
            "sub": self.sub,
            "cap": sorted(self.cap),
            "workspace_id": self.workspace_id,
            "agent_principal_id": self.agent_principal_id,
            "exp": self.exp,
        }


def issue_capability_link(
    signer: Callable[[bytes], bytes],
    *,
    iss: str,
    sub: str,
    cap: Collection[str],
    workspace_id: str,
    agent_principal_id: str,
    exp: int,
) -> SignedCapabilityLink:
    """Mint one signed link using an injected custody signer.

    ``signer`` is the parent key's signing seam — canonical custody in
    production (the conductor seed path's Ed25519 key), the same path helper
    in tests. This module never holds or derives key material itself: no ad
    hoc keys.
    """
    link = SignedCapabilityLink(
        iss=iss,
        sub=sub,
        cap=frozenset(cap),
        workspace_id=workspace_id,
        agent_principal_id=agent_principal_id,
        exp=exp,
    )
    return replace(link, signature=bytes(signer(link.canonical_form())))


# ---------------------------------------------------------------------------
# The presented proof
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CapabilityProof:
    """What a Workshop Agent presents at the Run admission/resumption seam.

    ``chain`` is the public signed chain from the trusting user root down to
    the acting agent's key; ``possession`` is that terminal key's live
    Ed25519 signature over :func:`possession_message`, proving the caller
    holds the agent's private key *now* — the chain alone is public
    provenance and never authenticates anyone.
    """

    chain: tuple[SignedCapabilityLink, ...]
    possession: bytes
    possession_issued_at: int


def possession_message(
    *,
    action: str,
    workspace_id: str,
    project_id: str,
    agent_principal_id: str,
    run_id: str | None,
    issued_at: int,
) -> bytes:
    """The exact byte string a possession signature covers.

    Binds the proof to one action, Workspace, Project, agent principal and
    (for resumption) the exact Run, plus the issuance moment, so proofs are
    single-purpose and short-lived rather than durable bearer tokens.
    """
    run_scope = run_id if run_id is not None else "-"
    return (
        f"{_CAPABILITY_DOMAIN}:{action}:{workspace_id}:{project_id}"
        f":{agent_principal_id}:{run_scope}:{issued_at}"
    ).encode()


def build_capability_possession(
    signer: Callable[[bytes], bytes],
    *,
    action: str,
    workspace_id: str,
    project_id: str,
    agent_principal_id: str,
    run_id: str | None = None,
    now: int | None = None,
) -> tuple[bytes, int]:
    """Sign a fresh possession message with an injected agent-key signer.

    Returns ``(possession, possession_issued_at)`` for :class:`CapabilityProof`.
    """
    issued_at = int(time.time()) if now is None else int(now)
    message = possession_message(
        action=action,
        workspace_id=workspace_id,
        project_id=project_id,
        agent_principal_id=agent_principal_id,
        run_id=run_id,
        issued_at=issued_at,
    )
    return bytes(signer(message)), issued_at


# ---------------------------------------------------------------------------
# Trusted user-root resolution (never caller-supplied trust)
# ---------------------------------------------------------------------------


@runtime_checkable
class TrustedUserRoots(Protocol):
    """Resolve the trusted root public keys for a user principal.

    This is the explicit trusted protocol injected at wiring time — the
    deployment's user-root custody (the conductor seed path per ADR-021 /
    ADR-028). A chain verifies only when its first link's ``iss`` is one of
    the keys resolved here for the granting principal; anything a caller
    brings that this protocol did not resolve is refused.
    """

    def trusted_root_keys(self, principal_id: str) -> frozenset[bytes]: ...


class InMemoryTrustedUserRoots:
    """Test/dev resolver: principal id -> trusted root public keys (hex).

    Keys are registered by the composition that owns trust (tests register
    canonical conductor-seed derivations); it is never populated from
    request data.
    """

    def __init__(self, roots: Mapping[str, Collection[str | bytes]] | None = None) -> None:
        self._roots: dict[str, frozenset[bytes]] = {}
        for principal_id, keys in (roots or {}).items():
            self.register(principal_id, keys)

    def register(self, principal_id: str, keys: Collection[str | bytes]) -> None:
        decoded = frozenset(
            bytes.fromhex(key) if isinstance(key, str) else bytes(key) for key in keys
        )
        self._roots[principal_id] = self._roots.get(principal_id, frozenset()) | decoded

    def trusted_root_keys(self, principal_id: str) -> frozenset[bytes]:
        return self._roots.get(principal_id, frozenset())


# ---------------------------------------------------------------------------
# Verification (pure; independently testable)
# ---------------------------------------------------------------------------


def _decode_key(hex_key: str, field: str) -> bytes:
    try:
        raw = bytes.fromhex(hex_key)
    except ValueError:
        raise CapabilityChainRefused(f"{field} is not a hex-encoded public key") from None
    if len(raw) != 32:
        raise CapabilityChainRefused(f"{field} is not a 32-byte Ed25519 public key")
    return raw


def _require_link_shape(link: SignedCapabilityLink, index: int, workspace_id: str) -> None:
    """Every link is bound to exactly this Workspace with a non-empty cap."""
    if not link.workspace_id or link.workspace_id != workspace_id:
        raise CapabilityChainRefused(f"link {index} is not bound to Workspace {workspace_id!r}")
    if not link.cap:
        raise CapabilityChainRefused(f"link {index} delegates an empty capability set")


def _verify_root_link(
    link: SignedCapabilityLink,
    issuer_key: bytes,
    trusted_root_keys: frozenset[bytes],
    allowed_root_cap: frozenset[str],
) -> None:
    """The first link's issuer is a trusted user root, attenuated to the seam."""
    if issuer_key not in trusted_root_keys:
        raise CapabilityChainRefused("chain does not walk to a trusted user root")
    if not link.cap <= allowed_root_cap:
        raise CapabilityChainRefused("root link capabilities exceed what this seam may delegate")


def _verify_child_link(
    link: SignedCapabilityLink,
    index: int,
    issuer_key: bytes,
    previous_sub: bytes,
    parent_cap: frozenset[str],
) -> None:
    """A child link issues from the previous subject and attenuates it."""
    if issuer_key != previous_sub:
        raise CapabilityChainRefused(f"link {index} issuer is not the previous link's subject")
    if not link.cap <= parent_cap:
        raise CapabilityChainRefused(f"link {index} capabilities exceed its parent link")


def _verify_link_signature_and_expiry(
    link: SignedCapabilityLink,
    index: int,
    issuer_key: bytes,
    now: int,
) -> None:
    """The link's signature is by its issuer key and it has not expired."""
    try:
        VerifyKey(issuer_key).verify(link.canonical_form(), link.signature)
    except (BadSignatureError, ValueError, TypeError):
        raise CapabilityChainRefused(f"link {index} signature did not verify") from None
    if now >= link.exp:
        raise CapabilityChainRefused(f"link {index} expired at {link.exp}")


def verify_capability_chain(
    chain: Sequence[SignedCapabilityLink],
    *,
    trusted_root_keys: Collection[bytes],
    workspace_id: str,
    agent_principal_id: str,
    allowed_root_cap: frozenset[str] = ROOT_CAPABILITIES,
    now: int,
) -> bytes:
    """Verify a presented chain against trusted roots; return the terminal key.

    Checks, per ADR-121426 sections 1-2: the chain is non-empty; every link
    is bound to exactly this Workspace; the first link's issuer is a trusted
    user root; links are continuous (each issuer is the previous subject);
    every link's signature verifies (signed by its ``iss`` key); every link
    is unexpired; every link's capability set attenuates (root link ⊆ the
    root authority this seam delegates, child ⊆ parent); and the terminal
    link names exactly ``agent_principal_id``. The returned bytes are the
    terminal ``sub`` key — the acting agent's public key.
    """
    if not chain:
        raise CapabilityChainRefused("no capability chain presented")
    moment = int(now)
    trusted = frozenset(trusted_root_keys)
    previous_sub: bytes | None = None
    parent_cap: frozenset[str] = allowed_root_cap
    for index, link in enumerate(chain):
        _require_link_shape(link, index, workspace_id)
        issuer_key = _decode_key(link.iss, f"link {index} iss")
        subject_key = _decode_key(link.sub, f"link {index} sub")
        if previous_sub is None:
            _verify_root_link(link, issuer_key, trusted, allowed_root_cap)
        else:
            _verify_child_link(link, index, issuer_key, previous_sub, parent_cap)
        _verify_link_signature_and_expiry(link, index, issuer_key, moment)
        previous_sub = subject_key
        parent_cap = link.cap
    terminal = chain[-1]
    if terminal.agent_principal_id != agent_principal_id:
        raise CapabilityChainRefused(
            "terminal link does not name the delegated Workshop Agent principal"
        )
    return _decode_key(terminal.sub, "terminal sub")


def verify_capability_possession(
    proof: CapabilityProof,
    *,
    terminal_public_key: bytes,
    action: str,
    workspace_id: str,
    project_id: str,
    agent_principal_id: str,
    run_id: str | None = None,
    now: int,
) -> None:
    """Verify the proof's live possession signature by the terminal key.

    The signature must cover the exact action, Workspace, Project, agent
    principal and Run the caller is asking for, and must be fresh: not
    future-dated and no older than :data:`POSSESSION_MAX_AGE_SECONDS`.
    """
    message = possession_message(
        action=action,
        workspace_id=workspace_id,
        project_id=project_id,
        agent_principal_id=agent_principal_id,
        run_id=run_id,
        issued_at=proof.possession_issued_at,
    )
    try:
        VerifyKey(terminal_public_key).verify(message, proof.possession)
    except (BadSignatureError, ValueError, TypeError):
        raise CapabilityChainRefused("possession signature did not verify") from None
    age = int(now) - proof.possession_issued_at
    if age < 0:
        raise CapabilityChainRefused("possession signature is future-dated")
    if age > POSSESSION_MAX_AGE_SECONDS:
        raise CapabilityChainRefused(
            f"possession signature is older than {POSSESSION_MAX_AGE_SECONDS}s"
        )


def chain_provenance(chain: Sequence[SignedCapabilityLink]) -> list[dict[str, object]]:
    """Public, JSON-safe delegation-chain record for an admitted Run."""
    return [link.public_dict() for link in chain]


__all__ = [
    "ACTION_ADMIT_RUN",
    "ACTION_RESUME_RUN",
    "CAP_RUN",
    "POSSESSION_MAX_AGE_SECONDS",
    "ROOT_CAPABILITIES",
    "CapabilityChainRefused",
    "CapabilityProof",
    "InMemoryTrustedUserRoots",
    "SignedCapabilityLink",
    "TrustedUserRoots",
    "build_capability_possession",
    "chain_provenance",
    "issue_capability_link",
    "possession_message",
    "verify_capability_chain",
    "verify_capability_possession",
]
