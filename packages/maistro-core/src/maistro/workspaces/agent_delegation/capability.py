"""Signed Workshop Agent capability chain for delegated admission (#2882).

Implements the in-process identity primitive of ADR-121426-c8e1 section 2: a
signed capability-token chain, ``{iss}.{sub}.{cap}.{exp}`` with expiry and
revocation, walking ``iss`` to a known user root. The user root key is the
user's Ed25519 key on the conductor seed path (ADR-021 / ADR-028,
``m/44'/9000'/<user-index>'``); an agent link carries ``iss`` = the parent
key and ``sub`` = the agent's own key. Signature, expiry and attenuation are
checked on every link inside the Run write (:mod:`maistro.runs.store_boundary`).

Every link is bound to exactly one durable grant (``grant_id``), so a chain
minted for a revoked grant never authorizes a later grant to the same agent.
Every possession proof names the exact request it authorizes and is spent on
first use by the grant store.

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
be replayed as authority for a new admission. The runtime continues an
already-admitted Run under the chain recorded at its admission, re-checking
that chain's root, bindings and expiry each time.

This module requires the ``identity`` extra (PyNaCl), like
``maistro.identity``; it is imported lazily by the boundary so the core runs
without it, and it is NOT re-exported from ``maistro.workspaces.agent_delegation``
``__init__`` for the same reason.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

try:
    from nacl.exceptions import BadSignatureError
    from nacl.signing import VerifyKey
except ModuleNotFoundError as exc:  # pragma: no cover - same guard as identity
    raise ImportError(
        f"maistro.workspaces.agent_delegation.capability requires the 'identity' extra "
        f"(missing: {exc.name}). Install it with:  pip install 'maistro-core[identity]'"
    ) from exc

from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic_core import to_jsonable_python

from maistro.runs.evidence_json import encode_evidence
from maistro.workspaces.agent_delegation.model import (
    ACTION_INSPECT_HOOK,
    ACTION_PREPARE_HOOK,
    ACTION_PROPOSE_HOOK,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from datetime import datetime

    from maistro.graph.definitions import Graph
    from maistro.runs.model import RunStatus

#: Domain tag for every signed byte string: a capability signature never
#: verifies against a message minted by another protocol (or vice versa).
_CAPABILITY_DOMAIN = "maistro.capability.v2"

#: The M1 delegated authority vocabulary: what a Workshop Agent link may ask
#: for at the Run admission seam. Everything else exceeds the parent and is
#: refused at verification (attenuation, ADR-121426 section 1/2).
CAP_RUN = "run"
#: Reading a graph hook's versions and proposing a candidate graph are
#: delegated separately from running work (ADR-122826-8b40).
CAP_HOOK_INSPECT = "hook.inspect"
CAP_HOOK_PROPOSE = "hook.propose"
ROOT_CAPABILITIES: frozenset[str] = frozenset({CAP_RUN, CAP_HOOK_INSPECT, CAP_HOOK_PROPOSE})

#: How long a possession signature stays fresh. A proof older than this
#: window no longer authenticates the caller.
POSSESSION_MAX_AGE_SECONDS = 300

#: Actions a possession signature may bind, so an admission proof cannot be
#: replayed as a resumption proof (and vice versa).
ACTION_ADMIT_RUN = "admit-run"
ACTION_RESUME_RUN = "resume-run"


#: Graph hook operations that create no Run, and the capability each needs.
HOOK_ACTION_CAPABILITIES: Mapping[str, str] = MappingProxyType(
    {
        ACTION_PREPARE_HOOK: CAP_RUN,
        ACTION_INSPECT_HOOK: CAP_HOOK_INSPECT,
        ACTION_PROPOSE_HOOK: CAP_HOOK_PROPOSE,
    }
)


class CapabilityChainRefused(ValueError):
    """A presented capability chain or possession proof did not verify."""


def _canonical(kind: str, fields: Mapping[str, Any]) -> bytes:
    """Unambiguous JSON encoding, so no field value can bleed into another."""
    return json.dumps(
        {"domain": _CAPABILITY_DOMAIN, "kind": kind, **fields},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()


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

    The grant, Workspace and agent-principal bindings are the #2882 admission
    ties: a link is authority for exactly one durable grant in one Workspace
    and names exactly the principal its ``sub`` key acts as, so a chain cannot
    be transplanted across grants, Workspaces or principals.
    """

    iss: str
    sub: str
    cap: frozenset[str]
    grant_id: str
    workspace_id: str
    agent_principal_id: str
    exp: int
    signature: bytes = b""

    def canonical_form(self) -> bytes:
        return _canonical("link", self.public_dict())

    def public_dict(self) -> dict[str, object]:
        """The link's public identity for Run provenance — never a secret.

        Deliberately omits the signature: provenance answers who acted under
        whose authority; it is not a re-presentable credential.
        """
        return {
            "iss": self.iss,
            "sub": self.sub,
            "cap": sorted(self.cap),
            "grant_id": self.grant_id,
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
    grant_id: str,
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
        grant_id=grant_id,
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
    provenance and never authenticates anyone. ``nonce`` makes each proof
    distinct, so two identical requests in the same second are two proofs.
    """

    chain: tuple[SignedCapabilityLink, ...]
    possession: bytes
    possession_issued_at: int
    nonce: str


def admission_digest(
    graph: Graph,
    *,
    parent_run_id: str | None = None,
    parent_node_run_id: str | None = None,
    allow_cross_project: bool = False,
    persona_id: str | None = None,
    provenance: Mapping[str, Any] | None = None,
    retention_expires_at: datetime | None = None,
    initial_status: RunStatus | None = None,
    goal_id: str | None = None,
    goal_revision: int | None = None,
) -> str:
    """Digest of exactly what one delegated admission will create.

    Covers the whole Graph and every admission parameter, so a proof minted
    for one request cannot admit a different Graph or the same Graph under
    different parameters.
    """
    from maistro.runs.model import RunStatus as _RunStatus

    status = initial_status if initial_status is not None else _RunStatus.CREATED
    request = {
        "graph": graph,
        "parent_run_id": parent_run_id,
        "parent_node_run_id": parent_node_run_id,
        "allow_cross_project": allow_cross_project,
        "persona_id": persona_id,
        "provenance": dict(provenance or {}),
        "retention_expires_at": (
            retention_expires_at.isoformat() if retention_expires_at is not None else None
        ),
        "initial_status": status.value,
        "goal_id": goal_id,
        "goal_revision": goal_revision,
    }
    normalized = to_jsonable_python(request, inf_nan_mode="constants")
    return hashlib.sha256(_canonical("admission", encode_evidence(normalized))).hexdigest()


def hook_request_digest(action: str, request: Mapping[str, Any]) -> str:
    """Digest of one graph hook operation that creates no Run.

    Its own encoding kind keeps it apart from :func:`admission_digest`.
    """
    normalized = to_jsonable_python(
        {"action": action, "request": dict(request)}, inf_nan_mode="constants"
    )
    return hashlib.sha256(_canonical("hook-request", encode_evidence(normalized))).hexdigest()


def require_capability(cap: Collection[str], required: str) -> None:
    """Refuse unless the terminal link's capabilities include ``required``."""
    if required not in cap:
        raise CapabilityChainRefused(f"terminal link does not grant {required!r}")


def possession_message(
    *,
    action: str,
    grant_id: str,
    workspace_id: str,
    project_id: str,
    agent_principal_id: str,
    run_id: str | None,
    request_digest: str | None,
    issued_at: int,
    nonce: str,
) -> bytes:
    """The exact byte string a possession signature covers.

    Binds the proof to one action, grant, Workspace, Project, agent principal
    and either the admission request digest or the exact Run being resumed,
    plus the issuance moment and a per-proof nonce.
    """
    return _canonical(
        "possession",
        {
            "action": action,
            "grant_id": grant_id,
            "workspace_id": workspace_id,
            "project_id": project_id,
            "agent_principal_id": agent_principal_id,
            "run_id": run_id,
            "request_digest": request_digest,
            "issued_at": issued_at,
            "nonce": nonce,
        },
    )


def build_capability_proof(
    signer: Callable[[bytes], bytes],
    chain: Sequence[SignedCapabilityLink],
    *,
    action: str,
    project_id: str,
    run_id: str | None = None,
    request_digest: str | None = None,
    now: int | None = None,
) -> CapabilityProof:
    """Sign a fresh single-use proof with an injected agent-key signer.

    The grant, Workspace and agent principal come from the terminal link.
    """
    terminal = chain[-1]
    issued_at = int(time.time()) if now is None else int(now)
    nonce = secrets.token_hex(16)
    message = possession_message(
        action=action,
        grant_id=terminal.grant_id,
        workspace_id=terminal.workspace_id,
        project_id=project_id,
        agent_principal_id=terminal.agent_principal_id,
        run_id=run_id,
        request_digest=request_digest,
        issued_at=issued_at,
        nonce=nonce,
    )
    return CapabilityProof(
        chain=tuple(chain),
        possession=bytes(signer(message)),
        possession_issued_at=issued_at,
        nonce=nonce,
    )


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


def _require_link_shape(
    link: SignedCapabilityLink, index: int, grant_id: str, workspace_id: str
) -> None:
    """Every link is bound to exactly this grant and Workspace with a non-empty cap."""
    if not link.workspace_id or link.workspace_id != workspace_id:
        raise CapabilityChainRefused(f"link {index} is not bound to Workspace {workspace_id!r}")
    if not link.grant_id or link.grant_id != grant_id:
        raise CapabilityChainRefused(f"link {index} is not bound to the live grant")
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
    parent: SignedCapabilityLink,
) -> None:
    """A child link issues from the previous subject and attenuates it."""
    if issuer_key != _decode_key(parent.sub, f"link {index - 1} sub"):
        raise CapabilityChainRefused(f"link {index} issuer is not the previous link's subject")
    if not link.cap <= parent.cap:
        raise CapabilityChainRefused(f"link {index} capabilities exceed its parent link")
    if link.exp > parent.exp:
        raise CapabilityChainRefused(f"link {index} outlives its parent link")


def _verify_link_signature(link: SignedCapabilityLink, index: int, issuer_key: bytes) -> None:
    """The link's signature is by its issuer key."""
    try:
        VerifyKey(issuer_key).verify(link.canonical_form(), link.signature)
    except (BadSignatureError, ValueError, TypeError):
        raise CapabilityChainRefused(f"link {index} signature did not verify") from None


def _walk_chain(
    chain: Sequence[SignedCapabilityLink],
    *,
    trusted_root_keys: Collection[bytes],
    grant_id: str,
    workspace_id: str,
    agent_principal_id: str,
    allowed_root_cap: frozenset[str],
    now: int,
    signed: bool,
) -> bytes:
    if not chain:
        raise CapabilityChainRefused("no capability chain presented")
    moment = int(now)
    trusted = frozenset(trusted_root_keys)
    parent: SignedCapabilityLink | None = None
    for index, link in enumerate(chain):
        _require_link_shape(link, index, grant_id, workspace_id)
        issuer_key = _decode_key(link.iss, f"link {index} iss")
        _decode_key(link.sub, f"link {index} sub")
        if parent is None:
            _verify_root_link(link, issuer_key, trusted, allowed_root_cap)
        else:
            _verify_child_link(link, index, issuer_key, parent)
        if signed:
            _verify_link_signature(link, index, issuer_key)
        if moment >= link.exp:
            raise CapabilityChainRefused(f"link {index} expired at {link.exp}")
        parent = link
    terminal = chain[-1]
    if terminal.agent_principal_id != agent_principal_id:
        raise CapabilityChainRefused(
            "terminal link does not name the delegated Workshop Agent principal"
        )
    return _decode_key(terminal.sub, "terminal sub")


def verify_capability_chain(
    chain: Sequence[SignedCapabilityLink],
    *,
    trusted_root_keys: Collection[bytes],
    grant_id: str,
    workspace_id: str,
    agent_principal_id: str,
    allowed_root_cap: frozenset[str] = ROOT_CAPABILITIES,
    now: int,
) -> bytes:
    """Verify a presented chain against trusted roots; return the terminal key.

    Checks, per ADR-121426 sections 1-2: the chain is non-empty; every link
    is bound to exactly this grant and Workspace; the first link's issuer is
    a trusted user root; links are continuous (each issuer is the previous
    subject); every link's signature verifies (signed by its ``iss`` key);
    every link is unexpired and expires no later than its parent; every
    link's capability set attenuates (root link ⊆ the root authority this
    seam delegates, child ⊆ parent); and the terminal link names exactly
    ``agent_principal_id``. The returned bytes are the terminal ``sub`` key —
    the acting agent's public key.
    """
    return _walk_chain(
        chain,
        trusted_root_keys=trusted_root_keys,
        grant_id=grant_id,
        workspace_id=workspace_id,
        agent_principal_id=agent_principal_id,
        allowed_root_cap=allowed_root_cap,
        now=now,
        signed=True,
    )


def verify_capability_possession(
    proof: CapabilityProof,
    *,
    terminal_public_key: bytes,
    action: str,
    grant_id: str,
    workspace_id: str,
    project_id: str,
    agent_principal_id: str,
    run_id: str | None = None,
    request_digest: str | None = None,
    now: int,
) -> str:
    """Verify the proof's live possession signature; return its single-use id.

    The signature must cover the exact action, grant, Workspace, Project,
    agent principal and request the caller is asking for, and must be fresh:
    not future-dated and no older than :data:`POSSESSION_MAX_AGE_SECONDS`.
    The returned id is a digest of the signed message, which the grant store
    records so the same proof is accepted once.
    """
    if not isinstance(proof.nonce, str) or not proof.nonce:
        raise CapabilityChainRefused("possession proof has no nonce")
    message = possession_message(
        action=action,
        grant_id=grant_id,
        workspace_id=workspace_id,
        project_id=project_id,
        agent_principal_id=agent_principal_id,
        run_id=run_id,
        request_digest=request_digest,
        issued_at=proof.possession_issued_at,
        nonce=proof.nonce,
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
    return hashlib.sha256(message).hexdigest()


def chain_provenance(chain: Sequence[SignedCapabilityLink]) -> list[dict[str, object]]:
    """Public, JSON-safe delegation-chain record for an admitted Run."""
    return [link.public_dict() for link in chain]


class _RecordedLink(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    iss: str
    sub: str
    cap: list[str]
    grant_id: str
    workspace_id: str
    agent_principal_id: str
    exp: int


def _recorded_link(entry: object) -> SignedCapabilityLink:
    try:
        link = _RecordedLink.model_validate(entry)
    except ValidationError:
        raise CapabilityChainRefused("recorded capability chain is malformed") from None
    return SignedCapabilityLink(
        iss=link.iss,
        sub=link.sub,
        cap=frozenset(link.cap),
        grant_id=link.grant_id,
        workspace_id=link.workspace_id,
        agent_principal_id=link.agent_principal_id,
        exp=link.exp,
    )


def verify_recorded_chain(
    record: object,
    *,
    trusted_root_keys: Collection[bytes],
    grant_id: str,
    workspace_id: str,
    agent_principal_id: str,
    now: int,
    required: str = CAP_RUN,
) -> None:
    """Re-check the chain an admitted Run recorded before continuing that Run.

    The record was written by the admission boundary after it verified the
    signatures, so this re-applies every other check: the root is still
    trusted, every link is still bound to this grant and Workspace,
    attenuates its parent and has not expired.
    """
    if not isinstance(record, list):
        raise CapabilityChainRefused("recorded capability chain is malformed")
    links = [_recorded_link(entry) for entry in record]
    _walk_chain(
        links,
        trusted_root_keys=trusted_root_keys,
        grant_id=grant_id,
        workspace_id=workspace_id,
        agent_principal_id=agent_principal_id,
        allowed_root_cap=ROOT_CAPABILITIES,
        now=now,
        signed=False,
    )
    require_capability(links[-1].cap, required)


__all__ = [
    "ACTION_ADMIT_RUN",
    "ACTION_INSPECT_HOOK",
    "ACTION_PREPARE_HOOK",
    "ACTION_PROPOSE_HOOK",
    "ACTION_RESUME_RUN",
    "CAP_HOOK_INSPECT",
    "CAP_HOOK_PROPOSE",
    "CAP_RUN",
    "HOOK_ACTION_CAPABILITIES",
    "POSSESSION_MAX_AGE_SECONDS",
    "ROOT_CAPABILITIES",
    "CapabilityChainRefused",
    "CapabilityProof",
    "InMemoryTrustedUserRoots",
    "SignedCapabilityLink",
    "TrustedUserRoots",
    "admission_digest",
    "build_capability_proof",
    "chain_provenance",
    "hook_request_digest",
    "issue_capability_link",
    "possession_message",
    "require_capability",
    "verify_capability_chain",
    "verify_capability_possession",
    "verify_recorded_chain",
]
