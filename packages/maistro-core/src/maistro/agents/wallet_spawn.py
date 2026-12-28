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

**The identity axis stays structural here.** The child's Lightning key is
derived *below* its parent's position on the ADR-021 seed path
(:func:`derive_child_lightning_key_path`), the same structural containment
the cap ref uses on the authority axis: the parent's revocation (epic slice
4) covers every position derived below it. The key *material* is minted by
the conductor seed or the Lightning node (#2888); the engine records the
position's fingerprint (:func:`lightning_key_fingerprint`) and never mints
keys or money of its own (ADR-120826-2711 Decision 1).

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
from typing import TYPE_CHECKING

from maistro.protocols.coins import PrincipalWallet
from maistro.types.errors import ConfigError
from maistro.types.wallet import WalletAllocation

if TYPE_CHECKING:
    from maistro.agents.spec.agent_spec import AgentSpec
    from maistro.protocols.coins import CoinLedger
    from maistro.types.agent import AgentIdentity

#: The one separator a Lightning key derivation path uses to extend its
#: parent's path — the same structural containment `is_derived_cap_ref`
#: applies to the authority axis, applied to the identity axis.
LIGHTNING_PATH_SEPARATOR = "/"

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
    """Reject derivation paths that name no position on a seed.

    A blank path, or one that begins or ends with its separator, derives
    nothing: a child minted from it would hang from no parent's position and
    no revocation above it could ever reach it. Same fail-closed shape as
    `maistro.types.wallet.require_cap_ref`, one axis over.
    """
    if not isinstance(path, str) or not path.strip() or path != path.strip():
        raise ValueError("lightning key path must be a non-blank derivation path")
    if path.startswith(LIGHTNING_PATH_SEPARATOR) or path.endswith(LIGHTNING_PATH_SEPARATOR):
        raise ValueError("lightning key path must not begin or end with its separator")


def derive_child_lightning_key_path(parent_lightning_key_path: str, child_principal_id: str) -> str:
    """Return the child's Lightning key position: the parent's path extended
    by one segment named by the child's wallet principal.

    The structural form of "the child's key derives from its parent's, and
    the parent retains control": every position minted this way is reachable
    by walking down from the parent's path, so revoking the parent (epic
    slice 4) covers the chain below it. The path is a derivation *contract* —
    the key material itself is minted at that position by the conductor seed
    (ADR-021) or the Lightning node (#2888), never by this engine.

    Refuses a blank or separator-edged parent path and a child principal id
    that could not serve as one clean segment.
    """
    require_lightning_key_path(parent_lightning_key_path)
    if not isinstance(child_principal_id, str) or not child_principal_id.strip():
        raise ValueError("child_principal_id must be a non-empty principal id")
    if (
        LIGHTNING_PATH_SEPARATOR in child_principal_id
        or child_principal_id != child_principal_id.strip()
    ):
        raise ValueError(
            f"child_principal_id must be one clean path segment, not {child_principal_id!r}"
        )
    return f"{parent_lightning_key_path}{LIGHTNING_PATH_SEPARATOR}{child_principal_id}"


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
