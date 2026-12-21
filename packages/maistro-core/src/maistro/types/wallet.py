"""Wallet money state: per-principal balances, allocations, and the guards
that keep them honest (#2889, ADR-100826-c0e1, ADR-120826-2711).

The wallet economy gives every principal — user, maistro, subagent — a
balance in microchips (the CoinLedger's unit, one sat each), and makes every
child's money a carved subset of its parent's: the money axis of the one
unified grant whose three attenuating subsets the epic fixes (authority
`cap`, identity key, balance). `balance` may grow through earnings; the
authority a principal can grant never can — an allocation's `cap_ref` must
derive from its parent's, so a rich subagent with a read-only grant is still
read-only.

**What this module owns.** The state contract and its invariants. A principal
is anyone the ledger knows; balances are exact integers, never floats; every
mutation reports the post-state; and the guards below are the shared
validation semantics both the in-repo reference adapter (the conformance
suite in ``packages/maistro-core/tests/agents/``) and downstream adapters
(Stronghold's PostgreSQL ledger, the reference deployment) must apply before
any money moves. The durable store itself is Stronghold's — the engine mints
no second money ledger (ADR-120826-2711 Decision 1); it declares the seam,
the types, and the rules the adapters conform to.

**The authority chain rides along by reference.** A `cap_ref` names one node
of the token-chain authority (#2882) as a derivation path: a child's ref is
its parent's ref extended by one segment. The ledger never interprets what a
cap *means* — that is the authority chain's job — it only enforces the
structural containment a grant needs: :func:`is_derived_cap_ref`. Opaque refs
could not be checked; frozensets of permissions would drag authority content
into the money ledger; a derivation path does neither.

**Optimistic concurrency.** `PrincipalBalance.version` counts accepted
mutations of one principal's row. A durable adapter bumps it under its
transaction; a reader that fetched a balance can detect that the row moved
underneath it before it commits a decision. The engine reads balances only
through adapter responses to protocol calls (ADR-120826-2711 Decision 3) —
never inside admission or graph execution, which stay commercial-free.

**The system conductor wallet** (#2893, #3087). Every conductor fee lands in
one dedicated principal, `system-conductor`: a chain root — nobody's subset,
so no revocation above it can freeze the platform's own operating funds —
carrying the platform-operations cap ref. :class:`SystemWallet` is its typed
form, and :class:`AdminAuthorization` is what a withdrawal of platform revenue
to cold storage must carry: the engine fixes that a withdrawal is an authorized
operator act naming who authorized it, and the adapter verifies the signature
against its admin registry (ADR-120826-2711 keeps money movement Stronghold's).
"""

from __future__ import annotations

from dataclasses import dataclass

#: Microchip amounts are exact integers bounded by one signed 64-bit row —
#: the same shape the invocation-quota ledger uses for spend counters. A
#: float balance is a rounding bug waiting for a settlement.
MICROCHIP_MAX = (1 << 63) - 1

#: The one separator a cap ref uses to extend its parent's ref. A ref that
#: does not parse as ``<ancestor><separator><segment>`` for the claimed
#: ancestor grants nothing.
CAP_REF_SEPARATOR = "/"

#: The system conductor wallet: the platform's own principal, where every
#: conductor fee accumulates (#2893, #3087). A dedicated principal rather
#: than an account on some user's chain, so platform revenue is one balance
#: an operator can read and withdraw, and never a subset of anyone's grant.
SYSTEM_CONDUCTOR_PRINCIPAL_ID = "system-conductor"

#: The authority the system conductor wallet acts under: platform operations
#: (crediting fees, withdrawing revenue). Elevated by construction — a root
#: ref, derived from no one's — and never granted downward through the wallet.
SYSTEM_CONDUCTOR_CAP_REF = "cap:system-conductor"


def require_positive_microchips(value: int, name: str) -> None:
    """Reject anything that is not an exact in-range microchip amount, zero
    included.

    Money state is bounded by one signed 64-bit row — the same shape the
    invocation-quota ledger uses for spend counters; a float balance is a
    rounding bug waiting for a settlement. A zero-amount movement is not a
    no-op waiting to happen; it is a caller bug (a pricing table that
    produced nothing), and the ledger refuses it rather than laundering it
    through an idempotency key.
    """
    if type(value) is not int or not 0 < value <= MICROCHIP_MAX:
        raise ValueError(f"{name} must be an integer in (0, {MICROCHIP_MAX}] microchips")


def require_principal_id(value: str, name: str) -> None:
    """Reject blank or non-string principal ids."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty principal id")


def require_cap_ref(value: str) -> None:
    """Reject cap refs that name no node of an authority chain.

    Every principal the ledger grants *from* carries a `cap_ref`; an empty
    one would let an allocation mint authority from nothing.
    """
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError("cap_ref must be a non-blank authority-chain reference")
    if value.startswith(CAP_REF_SEPARATOR) or value.endswith(CAP_REF_SEPARATOR):
        raise ValueError("cap_ref must not begin or end with its separator")


def is_derived_cap_ref(child_cap_ref: str, parent_cap_ref: str) -> bool:
    """True when the child's authority ref is derived from the parent's.

    The structural form of "strict subset": the child's ref is either the
    parent's (the grant passes the parent's own authority through unchanged)
    or the parent's ref extended by one or more segments. Anything else — a
    sibling ref, a ref from another chain, a ref that merely *contains* the
    parent's text mid-string — is not a grant from this parent, and the
    ledger refuses to mint it.
    """
    require_cap_ref(child_cap_ref)
    require_cap_ref(parent_cap_ref)
    return child_cap_ref == parent_cap_ref or child_cap_ref.startswith(
        parent_cap_ref + CAP_REF_SEPARATOR
    )


def require_transfer_shape(
    from_principal_id: str, to_principal_id: str, amount_microchips: int
) -> None:
    """Validate a transfer request before any money moves.

    Shared by the reference adapter, the scoped wallet view, and downstream
    adapters: both endpoints must be named, distinct principals and the
    amount a positive exact integer. Existence and solvency are ledger state
    and stay with the adapter.
    """
    require_principal_id(from_principal_id, "from_principal_id")
    require_principal_id(to_principal_id, "to_principal_id")
    if from_principal_id == to_principal_id:
        raise ValueError("a transfer cannot have the same principal on both sides")
    require_positive_microchips(amount_microchips, "amount_microchips")


def require_allocation_shape(
    parent_principal_id: str, child_principal_id: str, amount_microchips: int, cap_ref: str
) -> None:
    """Validate an allocation request before any money moves.

    The child must be a fresh identity (it is the idempotency identity of the
    grant — a replayed allocation is the same grant, never a second debit),
    the amount a positive exact integer, and the cap ref well-formed. Whether
    the parent *has* the funds and whether the cap ref derives from the
    parent's chain are ledger state and stay with the adapter.
    """
    require_principal_id(parent_principal_id, "parent_principal_id")
    require_principal_id(child_principal_id, "child_principal_id")
    if parent_principal_id == child_principal_id:
        raise ValueError("an allocation cannot mint a principal that is its own parent")
    require_positive_microchips(amount_microchips, "amount_microchips")
    require_cap_ref(cap_ref)


@dataclass(frozen=True)
class PrincipalBalance:
    """One principal's money state, as the ledger reports it.

    Frozen on purpose: a balance a caller holds is a snapshot value, not a
    live handle into the ledger. Concurrency is detected, not hidden —
    `version` bumps on every accepted mutation of the row, so a decision made
    against a stale snapshot can be caught before it commits.

    `allocation_parent_id` is the principal this row was carved from, or
    `None` for a chain root (the principal a deposit creates — the deposit
    seam itself is Stronghold's product surface, not the engine's). `cap_ref`
    names the authority node this principal's grant hangs from.
    """

    principal_id: str
    balance_microchips: int
    allocation_parent_id: str | None = None
    cap_ref: str | None = None
    version: int = 0

    def __str__(self) -> str:
        """Render the audit line: who, how much, granted from whom, by what authority."""
        return (
            f"principal={self.principal_id} "
            f"balance={self.balance_microchips} microchips "
            f"parent={self.allocation_parent_id or '-'} "
            f"cap={self.cap_ref or '-'} "
            f"v{self.version}"
        )


@dataclass(frozen=True)
class SystemWallet:
    """The dedicated platform principal as the ledger reports it (#3087).

    Two invariants make a balance row *the* system wallet rather than a row
    that happens to be named like one: it is the canonical principal
    (`SYSTEM_CONDUCTOR_PRINCIPAL_ID`), and it is a chain root holding the
    platform-operations cap ref — `allocation_parent_id` is `None` because the
    platform's operating funds are nobody's subset, and `cap_ref` is
    `SYSTEM_CONDUCTOR_CAP_REF` because the authority to move them derives from
    no user's grant. A row that breaks either is not the system wallet, and a
    caller that treats it as one would be reading platform revenue off a
    user's balance.

    Build it from a ledger snapshot with :meth:`from_balance`; the frozen
    `snapshot` is a `PrincipalBalance` value, as that type documents.
    """

    snapshot: PrincipalBalance

    def __post_init__(self) -> None:
        if self.snapshot.principal_id != SYSTEM_CONDUCTOR_PRINCIPAL_ID:
            raise ValueError(
                "a system wallet is the canonical principal "
                f"{SYSTEM_CONDUCTOR_PRINCIPAL_ID!r}, not {self.snapshot.principal_id!r}"
            )
        if self.snapshot.allocation_parent_id is not None:
            raise ValueError(
                "the system wallet is a chain root: it is allocated from no principal, "
                f"not {self.snapshot.allocation_parent_id!r}"
            )
        if self.snapshot.cap_ref != SYSTEM_CONDUCTOR_CAP_REF:
            raise ValueError(
                "the system wallet acts under the platform-operations cap ref "
                f"{SYSTEM_CONDUCTOR_CAP_REF!r}, not {self.snapshot.cap_ref!r}"
            )

    @classmethod  # noqa: V105 - typed reading of a ledger snapshot, exercised in tests/protocols
    def from_balance(cls, snapshot: PrincipalBalance) -> SystemWallet:
        """The typed reading of a ledger snapshot, or `ValueError` if the row
        is not the system wallet's."""
        return cls(snapshot=snapshot)

    @property
    def balance_microchips(self) -> int:
        """Platform revenue currently held, in microchips (one sat each)."""
        return self.snapshot.balance_microchips

    @property
    def version(self) -> int:
        """The row's mutation version, so a revenue decision can detect that
        the wallet moved between the read and the withdrawal."""
        return self.snapshot.version


@dataclass(frozen=True)
class AdminAuthorization:
    """An operator's authorization of one treasury movement (#3087).

    Withdrawing platform revenue to cold storage is an admin act, never a
    caller's whim: the request must name the admin principal and carry that
    admin's signature over the withdrawal. The engine fixes the shape and the
    rule — no authorization, no withdrawal — and treats the signature as
    opaque; verifying it against the admin's registered key is the adapter's
    (ADR-120826-2711: money movement and its operator registry are
    Stronghold's). The signature is never logged or echoed into a receipt.
    """

    admin_principal_id: str
    signature: str

    def __post_init__(self) -> None:
        require_principal_id(self.admin_principal_id, "admin_principal_id")
        if not isinstance(self.signature, str) or not self.signature.strip():
            raise ValueError("an admin authorization must carry a non-blank signature")


@dataclass(frozen=True)
class WalletAllocation:
    """One grant's money axis: a carve-out request from parent to child.

    The child principal id is the grant's identity — allocating twice for the
    same child is one grant replayed, not two debits (the conformance suite's
    `allocation-subset-of-parent` rule pins that). `cap_ref` is the child's
    authority node and must derive from the parent's. The scoped view that
    submits one to a ledger is :class:`maistro.protocols.coins.PrincipalWallet`.
    """

    parent_principal_id: str
    child_principal_id: str
    amount_microchips: int
    cap_ref: str
