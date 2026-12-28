"""Subagent spawn wallet allocation — the money axis of the unified grant
(epic #2889 slice 2; ADR-100826-c0e1, ADR-120826-2711).

The epic fixes three attenuating chains — authority (`cap`), identity (the
Lightning key), money (the balance) — from one grant: a subagent's wallet and
permissions are a subset of the maistro's, which are a subset of what the
user granted. Slice 1 shipped the money state (`maistro.types.wallet`) and
the ledger operations (`maistro.protocols.coins`); this module wires them
into the two spawn seams where a child agent comes to exist:

- **The spawn funnel** (:func:`allocate_spawn_wallet`, called from
  ``maistro.agents.spawner``): a spec whose `wallet_allocation` names a grant
  is allocated on the wired ``CoinLedger`` *before* any model call, so the
  spawned agent pays from its own principal and a refused grant never runs.
  The child principal id is the grant's idempotency identity — a replayed
  spawn is the same grant, never a second debit.

- **The roster factory** (:func:`scope_agent_coin_ledger`, called from
  ``maistro.agents.factory``): an identity that names its wallet principal
  (``AgentIdentity.wallet_principal_id``) gets an attenuated
  :class:`~maistro.protocols.coins.PrincipalWallet` scoped to that principal
  and nothing else. One grant, three subsets: the factory refuses a half
  grant — a wallet principal without the identity axis, or the identity axis
  without money — because the axes travel together or the grant is not the
  epic's grant.

**The identity axis stays structural here — and is a real derivation
position.** The child's Lightning key is derived *below* its parent's
position on the ADR-021 seed path (:func:`derive_child_lightning_key_path`):
one hardened BIP32 child index, derived deterministically from the child's
wallet principal id, appended to the parent's path. That is a position
``maistro.identity.ConductorSeed.derive`` (ADR-021) can mint a key at, and
it hangs below the parent's own position — the same structural containment
the cap ref uses on the authority axis — so the parent's revocation (epic
slice 4) covers every position derived below it. The engine records the
position's fingerprint (:func:`lightning_key_fingerprint`) and never mints
keys or money of its own (ADR-120826-2711 Decision 1): the key *material*
is minted at that position by whoever holds the seed — the conductor seed
(ADR-021) or the Lightning node (#2888). (The slice text's "BIP-322
delegation" is the message-*signing* proof a wallet gives for an address,
ADR-023/ADR-024; it is not a derivation scheme. Derivation is BIP32 under
ADR-021, which is what this seam fixes; BIP-322 signing sits with #2888.)

**The billing half is slice 3.** A principal-scoped view deliberately
exposes no `charge_usage`: charging through the shared ledger would debit
whichever principal the raw adapter picks, not the view's own. The charge
site names the principal at the charge seam (epic slice 3); until then an
agent holding a scoped view fails its charge loudly instead of spending on
someone else's account. Balance reads stay out of admission and graph
execution — the spine remains commercial-free (ADR-120826-2711).
"""

from __future__ import annotations

import hashlib
import re
from typing import TYPE_CHECKING

from maistro.protocols.coins import PrincipalWallet
from maistro.types.errors import ConfigError
from maistro.types.wallet import WalletAllocation, require_principal_id

if TYPE_CHECKING:
    from maistro.agents.spec.agent_spec import AgentSpec
    from maistro.protocols.coins import CoinLedger
    from maistro.types.agent import AgentIdentity

#: A BIP32 derivation path — the master ``m`` followed by one or more numeric
#: elements, each optionally hardened (``'``, ``h`` or ``H``). This is the
#: shape bip_utils' ``DerivePath`` accepts, i.e. the shape ADR-021's
#: ``ConductorSeed.derive`` consumes; anything else names no key position and
#: is refused before it can be recorded as one.
_BIP32_PATH = re.compile(r"^m(?:/[0-9]{1,10}['hH]?)+$")

#: The hardened marker ``ConductorSeed``'s own paths use. A child position is
#: always hardened: the child's public key is then not derivable from the
#: parent's public key plus the child id — only from the parent's private key.
_HARDENED = "'"

#: BIP32 halves the child-index space; a hardened index runs over 2^31 values.
#: A child's index is the first 32 bits of its principal id's SHA-256, masked
#: into that half, so the same grant names the same position under every
#: seed. Two distinct child ids collide with probability ~n^2 / 2^32 for n
#: children under one parent (50% only at ~46k) — a collision is one position
#: for two grants, which the ledger's child-id idempotency cannot see, so the
#: minting side (#2888) must refuse a second grant at an already-minted
#: position. The revocation walk (slice 4) is per position and unaffected.
_BIP32_INDEX_MASK = (1 << 31) - 1

#: A derivation fingerprint is the leading hex of the position's SHA-256 —
#: long enough to be collision-free for every principal a deployment will
#: mint, short enough for an audit line.
LIGHTNING_FINGERPRINT_WIDTH = 32

#: The spawn-wallet seam's public surface: the funnel's allocation, the
#: factory's scoping, and the parent-side identity derivation a deployment
#: composes when it authors a subagent identity. Downstream adapters
#: (Stronghold) consume these from ``maistro.agents`` without touching the
#: modules; the names are load-bearing here because nothing inside the
#: engine calls the derivation helpers itself — the parent maistro does.
__all__ = [
    "allocate_spawn_wallet",
    "derive_child_lightning_key_path",
    "lightning_key_fingerprint",
    "scope_agent_coin_ledger",
]


def require_lightning_key_path(path: str) -> None:
    """Reject a path that is not a BIP32 derivation position.

    Only ``m/<index>['hH]?/...`` names a key position a seed can derive at.
    A blank path, a bare ``m``, a path with a non-numeric element (a label
    like ``m/44'/0'/1'/subagent-1``) or one with a dangling separator all
    name nothing: a child "minted" from it would hang from no real position
    and no seed could ever derive its key. Fail-closed, same shape as
    `maistro.types.wallet.require_cap_ref`, one axis over.
    """
    if not isinstance(path, str) or not _BIP32_PATH.match(path):
        raise ValueError(
            f"lightning key path must be a BIP32 derivation path (m/...), not {path!r}"
        )


def child_derivation_index(child_principal_id: str) -> int:
    """The child's hardened BIP32 index under any parent: a pure function of
    its wallet principal id, so the same grant names the same position under
    every seed and a replayed spawn derives the same key."""
    require_principal_id(child_principal_id, "child_principal_id")
    digest = hashlib.sha256(child_principal_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") & _BIP32_INDEX_MASK


def derive_child_lightning_key_path(parent_lightning_key_path: str, child_principal_id: str) -> str:
    """Return the child's Lightning key position: the parent's BIP32 path
    extended by one hardened index derived from the child's wallet principal.

    This is a position ``maistro.identity.ConductorSeed.derive`` (ADR-021)
    mints a key at, one level below the parent's own position — the
    structural form of "the child's key derives from its parent's, and the
    parent retains control": every key minted this way hangs off the
    parent's subtree, so revoking the parent (epic slice 4) covers the chain
    below it, and the hardened step keeps the child's public key underivable
    from the parent's public key. The engine still mints nothing: the key
    material is derived at this position by whoever holds the seed — the
    conductor (ADR-021) or the Lightning node (#2888).

    Refuses a parent path that is not a BIP32 position and a blank child id.
    """
    require_lightning_key_path(parent_lightning_key_path)
    return f"{parent_lightning_key_path}/{child_derivation_index(child_principal_id)}{_HARDENED}"


def lightning_key_fingerprint(path: str) -> str:
    """Return the deterministic fingerprint of one derivation position.

    A fingerprint names the position without pretending to be a key: the key
    material is the Lightning node's (#2888), and the fingerprint is what an
    identity records so a verifier can compare derivation positions without
    ever handling key material. Deterministic in the path — the same position
    always carries the same fingerprint, which is what makes the parent's
    revocation walk (slice 4) able to recognize its descendants.
    """
    require_lightning_key_path(path)
    return hashlib.sha256(path.encode("utf-8")).hexdigest()[:LIGHTNING_FINGERPRINT_WIDTH]


def _grant_of(spec: AgentSpec) -> WalletAllocation:
    """The spec's wire grant, as the canonical `WalletAllocation` the ledger
    enforces. The only conversion between the two shapes sits here, at the
    money boundary, so the spec envelope can stay off the promotion closure
    without a second grant vocabulary drifting from the ledger's own."""
    wire = spec.wallet_allocation
    if wire is None:
        raise ValueError("spec carries no wallet_allocation; there is nothing to allocate")
    return WalletAllocation(
        parent_principal_id=wire.parent_principal_id,
        child_principal_id=wire.child_principal_id,
        amount_microchips=wire.amount_microchips,
        cap_ref=wire.cap_ref,
    )


async def allocate_spawn_wallet(ledger: CoinLedger, spec: AgentSpec) -> PrincipalWallet:
    """Mint the spec's wallet grant on the ledger; return the child's view.

    The spec's `wallet_allocation` is the money axis of one unified grant:
    the parent-scoped view re-checks the invariants client-side (a view that
    does not own the parent side, no authority chain to grant from, a cap ref
    outside the parent's chain — all refuse before the ledger call), then the
    ledger mints the child atomically and idempotently: the child principal
    id is the grant's identity, so a replayed spawn is the same grant and
    never a second debit. The returned ``PrincipalWallet`` is scoped to the
    child principal and nothing else — the spawned agent's money handle.

    A spec without a `wallet_allocation` is a caller bug, not a no-op: the
    caller asked the funnel to allocate and the funnel refuses to silently
    run a wallet-less spawn on another principal's money.
    """
    allocation = _grant_of(spec)
    parent_view = PrincipalWallet(ledger, allocation.parent_principal_id)
    # The mint is idempotent by child principal id (a replayed spawn is the
    # same grant); the minted child's row is the ledger's report, and the
    # child's scoped view is what the spawn hands onward.
    await parent_view.allocate(allocation)
    return PrincipalWallet(ledger, allocation.child_principal_id)


def scope_agent_coin_ledger(
    ledger: CoinLedger, identity: AgentIdentity
) -> CoinLedger | PrincipalWallet:
    """Scope an agent's coin-ledger view to the principal its identity names.

    An identity with no wallet principal — every roster root and every
    maistro — keeps the raw ledger it was wired with, unchanged. A subagent
    identity that names its wallet principal gets the attenuated
    ``PrincipalWallet`` for exactly that principal: it can see and move that
    principal's money and nothing beyond it.

    The grant's axes travel together: an identity that carries the money axis
    without the identity axis (``lightning_key_fingerprint``), or the identity
    axis without money, is a half grant — and a half grant is a wiring bug,
    refused here before the agent ever runs (one grant, three subsets;
    #2889).
    """
    if not identity.wallet_principal_id:
        if identity.lightning_key_fingerprint:
            raise ConfigError(
                f"agent {identity.name!r} carries a Lightning key fingerprint but no "
                "wallet principal; one grant fixes all three subsets — refuse the half grant"
            )
        return ledger
    if not identity.lightning_key_fingerprint:
        raise ConfigError(
            f"agent {identity.name!r} carries a wallet principal but no Lightning key "
            "fingerprint; one grant fixes all three subsets — refuse the half grant"
        )
    return PrincipalWallet(ledger, identity.wallet_principal_id)
