"""The coin-ledger billing identity and wallet contract (#827, #2889).

The coin ledger bills spend in microchips for engine work. Until now the
engine side of that integration was duck-typed (`Agent._record_outcome` handed
whatever it had to a `charge_usage` attribute), and one question had no answer
anywhere in this repository: **is the ledger's `request_id` audit correlation
or an idempotency key?** The two readings have opposite failure modes —

- dedupe on it, and any caller that repeats a correlation id drops charges
  behind it; a client reusing `X-Request-ID` could suppress every charge after
  the first; and
- merely store it, and a transport-level retry of the same logical charge
  bills twice.

This protocol ends the ambiguity by giving the two readings separate fields
with separate rules, and by fixing the billable lifecycle the idempotency key
names.

**The billable unit is the canonical Run.** Every governed admission creates a
server-generated Run — chat admission admits one Run per turn
(`maistro/runs/chat_admission.py`), direct work and graph work enter through
the same canonical Run service. The Run is the only identity in that model
that is always present at charge time, always server-controlled, and stable
across retries: retrying a NodeRun creates a new Attempt while *preserving*
`run_id` (SPEC-081226-a66b), so a Run-scoped charge key collapses every retry
of one unit of work to exactly one charge. The Attempt is therefore the retry
boundary, not the billable unit — an Attempt adds no charge. Sub-Run billing
(a per-Invocation split) belongs to the provider-quota ledger (#718), which
already records canonical Invocations; this ledger deliberately does not mint
a second, finer identity.

**`charge_key` is the idempotency field.** It names the billable unit: the
canonical Run id. The uniqueness scope is ledger-wide — at most one charge
row per key, for the whole ledger, not per org/team/session. Reporting the
same key again is the same logical charge: implementations must record
nothing new and return the original receipt. The key must be
server-controlled; the engine passes the Run id from the ambient
`ExecutionContext` and never a client-supplied value.

**`request_id` is the audit-correlation field.** It carries the request id in
the `ExecutionContext` sense — the same value `Outcome.request_id` records —
and it may be client-influenced (`X-Request-ID`). Implementations store it and
index it for audit, non-uniquely; they never dedupe on it, never enforce
uniqueness on it, and never let it stand in for a charge key.

**An absent key must never suppress a charge.** Work can execute outside any
canonical Run (a container seam that admits no Run). There the engine passes
`charge_key=None`, and the implementation records the charge unconditionally.
That is the safe direction, the same one ADR-083026-56ee chose for the
per-turn key: a doubled charge in a rare transport retry is visible and
refundable; a silently dropped charge is neither. The conformance suite in
`packages/maistro-core/tests/agents/test_coin_ledger_conformance.py` rejects
any adapter that dedupes on `request_id` or suppresses unkeyed charges.

**The receipt.** `charge_usage` returns a mapping carrying at least
`charged_microchips: int` and `pricing_version: str`. A retried report of an
already-charged key returns the original receipt, so an Outcome written after
a retry reports what the one charge cost rather than a second amount.

## The wallet (#2889)

The epic adds the money-movement half: per-principal balances, allocations
that are carved subsets of their parent's, and transfers between existing
principals — the three attenuating chains (authority, identity, money) that
one unified grant fixes all hang off this ledger's money axis. The state
types and the shared validation guards live in `maistro.types.wallet`; this
protocol declares the six operations every adapter must expose:

- `get_balance(principal_id)` — one principal's frozen snapshot
  (`PrincipalBalance`), versioned so a stale read can be detected.
- `transfer(...)` — atomic movement between two existing principals under a
  ledger-wide idempotency key, with the same safe direction as charges: an
  unkeyed transfer moves money unconditionally, because a doubled settlement
  is visible and refundable and a silently dropped one is neither.
- `allocate(...)` — mint the child principal as a carved subset of its
  parent: the amount debits the parent atomically, the child's `cap_ref` must
  derive from the parent's (`maistro.types.wallet.is_derived_cap_ref`), and
  the child id is the grant's idempotency identity — a replayed allocation is
  the same grant, never a second debit.
- `exchange_sats_for_credits(...)` — the credit-exchange loop (#3086): pay
  sats from one principal's balance at the shadow-price quote and receive
  provider credits, a token budget for one (model, tier) that model calls
  spend. The conductor is the counterparty: it holds the sats and issues the
  credits.
- `exchange_sats_for_credits(...)` — the credit-exchange loop (#3086): pay
  sats from one principal's balance at the shadow-price quote and receive
  provider credits, a token budget for one (model, tier) that model calls
  spend. The conductor is the counterparty: it holds the sats and issues the
  credits.

`charge_usage` stays the *billing* half and does not itself move balance:
which principal a Run's charge debits is the spawn seam's wiring (epic slice
3), which names the principal at the charge site. Balance reads never enter
admission or graph execution — the spine stays commercial-free
(ADR-120826-2711); the pre-admission commercial gate that refuses a
zero-balance principal lives at the commercial boundary, outside the spine.

The state types and the shared validation guards live in
`maistro.types.wallet` — a leaf module that imports nothing else in this
tree, so the money vocabulary stays importable from anywhere without
dragging the seam along. :class:`PrincipalWallet` below is the seam's own
attenuated view: one principal's scoped handle on a `CoinLedger`, which the
spawner hands a spawned subagent (epic slice 2).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from maistro.types.wallet import (
    WalletAllocation,
    is_derived_cap_ref,
    require_allocation_shape,
    require_exchange_shape,
    require_principal_id,
    require_transfer_shape,
)

if TYPE_CHECKING:
    from maistro.types.wallet import PrincipalBalance, ProviderCreditBalance


@runtime_checkable
class CoinLedger(Protocol):
    """Bills engine spend in microchips under a Run-scoped idempotency key,
    and holds the wallet: per-principal balances, allocations carved from
    parents, and transfers between principals (#2889).

    Implementations are concrete adapters (Stronghold's PostgreSQL ledger is
    the reference deployment); the persistence policy — schema, indexes,
    migrations — lives with the adapter, not here. The engine depends only on
    these methods, the two-field identity contract documented in the module
    docstring and ADR-100826-c0e1, and the wallet invariants the conformance
    suite pins (`balance-nonnegative`, `transfer-atomic`,
    `allocation-subset-of-parent`). One ledger-wide idempotency namespace
    covers every money movement — a charge and a transfer banked under the
    same key are the same unit of work, whichever operation banked it first.
    """

    async def charge_usage(
        self,
        *,
        charge_key: str | None,
        request_id: str,
        org_id: str,
        team_id: str,
        user_id: str,
        model_used: str,
        provider: str,
        input_tokens: int,
        output_tokens: int,
    ) -> dict[str, Any]:
        """Record one billable charge, at most once per `charge_key`.

        `charge_key` — the billable unit's server-controlled identity: the
        canonical Run id, or `None` when the work ran outside any Run. A
        repeated key is a retried report of one charge, not a second charge:
        record nothing new and return the original receipt. `None` is *not*
        dedupable — record the charge unconditionally, whatever the
        `request_id` says.

        `request_id` — audit correlation only. May be a client-supplied
        `X-Request-ID`; store it, index it non-uniquely, never dedupe on it.

        The remaining parameters describe what the charge was for; they are
        reportable dimensions, never identity.

        Returns a mapping with at least `charged_microchips` (int) and
        `pricing_version` (str).
        """
        ...

    async def get_balance(self, principal_id: str) -> PrincipalBalance:
        """Report one principal's current money state.

        Returns the frozen `PrincipalBalance` snapshot: the balance in
        microchips, the parent this row was allocated from (`None` for a
        chain root), the authority ref the grant hangs from, and the row's
        mutation version. Raises `KeyError` for a principal the ledger does
        not know — fail closed, because "unknown principal" and "zero
        balance" are different facts a pre-admission gate must not blur.
        """
        ...

    async def transfer(
        self,
        *,
        from_principal_id: str,
        to_principal_id: str,
        amount_microchips: int,
        charge_key: str | None,
    ) -> dict[str, Any]:
        """Move microchips between two existing principals, atomically.

        `charge_key` — the server-controlled idempotency identity of this
        unit of money movement, unique ledger-wide across charges and
        transfers alike. A repeated key is a replay of one movement: record
        nothing new and return the original receipt. `None` is *not*
        dedupable — move the money unconditionally, whatever the caller
        retried (same safe direction as `charge_usage`).

        The movement is atomic: a transfer that cannot complete — unknown
        endpoint (`KeyError`), insufficient balance, a malformed request
        (`ValueError`, via `maistro.types.wallet.require_transfer_shape`) —
        leaves both principals exactly as it found them. Balances never go
        negative; the total across the ledger is conserved by every accepted
        movement.

        Returns a mapping with at least `transferred_microchips` (int),
        `from_balance_after_microchips` (int) and `to_balance_after_microchips`
        (int).
        """
        ...

    async def allocate(
        self,
        *,
        parent_principal_id: str,
        child_principal_id: str,
        amount_microchips: int,
        cap_ref: str,
    ) -> PrincipalBalance:
        """Create the child principal as a carved subset of its parent.

        This is the money half of the unified grant: the amount debits the
        parent atomically and mints the child holding exactly that amount,
        with `allocation_parent_id` naming the parent and `cap_ref` naming
        the child's authority node — which must derive from the parent's own
        stored ref (`maistro.types.wallet.is_derived_cap_ref`), because the
        authority a principal can grant can only ever be a subset of what it
        holds, no matter how rich it gets.

        The child principal id is the grant's idempotency identity: a
        replayed allocation — same child, same parent, same amount, same cap
        ref — returns the child's current row and moves nothing more; a
        request that reuses a committed child id with different facts is a
        conflict, not a re-grant (`ValueError`). Refusals — unknown parent,
        insufficient parent balance, a cap ref outside the parent's chain —
        leave the parent untouched.

        Returns the child's `PrincipalBalance` as it now stands.
        """
        ...

    async def exchange_sats_for_credits(
        self,
        *,
        principal_id: str,
        model: str,
        tier: str,
        sats: int,
        price_sats_per_1k: float,
        charge_key: str | None,
    ) -> dict[str, Any]:
        """Exchange sats for provider credits at the counterparty's quote
        (#2889 slice `credit-exchange-loop`, #3086).

        The conductor is the counterparty: the principal pays `sats` and the
        conductor's account holds them, while the principal's provider-credit
        budget for `(model, tier)` grows by the credits the quote buys.

        `price_sats_per_1k` — the shadow-price quote, in sats per 1k tokens,
        read from the shadow-price board
        (`maistro.quota.shadow_board.ShadowPriceBoard`) by the conductor
        counterparty that executes the exchange. The ledger records the quote
        in the receipt for audit; it never re-prices and never invents one.
        The protocol takes the quote as an argument rather than importing the
        board: the money ledger stays a leaf (ADR-100826-c0e1) and the
        counterparty stays the only pricer.

        `provider_credits` — the exact floor of `sats / price_sats_per_1k *
        1000`, in tokens. An exchange that buys zero credits is refused, not
        laundered through an idempotency key: paying sats for nothing is a
        caller bug, the same direction `require_positive_microchips` takes.
        The floor's remainder — the fraction of a token the quote could not
        buy whole — stays with the counterparty; the receipt reports only
        exact integers, never a fabricated precision.

        `charge_key` — the ledger-wide idempotency identity, shared with
        charges, transfers and allocations. A repeated key is a replay of one
        exchange: record nothing new and return the original receipt. `None`
        is *not* dedupable — exchange unconditionally, same safe direction as
        `transfer`.

        The movement is atomic and conserves microchips: the principal's
        debit and the conductor's credit commit together, and a refusal —
        unknown principal (`KeyError`), insufficient balance, a malformed
        request (`ValueError`, via `maistro.types.wallet.require_exchange_shape`),
        a non-finite or non-positive quote — leaves every principal and every
        credit budget exactly as it was.

        **The exchange never touches authority.** The method carries no
        `cap_ref` because an exchange has none to grant: the principal's
        `cap_ref` and `allocation_parent_id` are unchanged after, and the
        credits are a quota budget (`ProviderCreditBalance`), not a node of
        the token chain. Balance may fall and credits may rise; what the
        principal is *allowed to do* cannot grow through an exchange.

        Returns a mapping with at least `exchanged_sats` (int, what the
        principal paid), `provider_credits` (int, tokens credited),
        `price_sats_per_1k` (float, the quote as executed),
        `balance_after_microchips` (int) and `credit_balance_tokens`
        (int, the principal's budget on this tier after the exchange), plus
        the identity fields downstream settlement needs: `principal_id`
        (str, who paid), `model` (str), `tier` (str) and `charge_key`
        (str | None, the exchange's ledger-wide idempotency identity).
        """
        ...

    async def get_provider_credits(
        self, principal_id: str, model: str, tier: str
    ) -> ProviderCreditBalance:
        """Report one principal's bought provider-credit budget for a tier.

        Returns the frozen `ProviderCreditBalance` snapshot: the exact token
        budget the ledger still owes the principal on `(model, tier)`. Raises
        `KeyError` for a principal the ledger does not know — fail closed,
        the same reading as `get_balance`; a known principal with no exchange
        on record for the tier reports a zero budget, not an error.
        """
        ...


class PrincipalWallet:
    """One principal's attenuated view over a `CoinLedger`.

    The money half of "a subagent's wallet and permissions are a subset of
    the maistro's": the view carries one principal id, refuses to move money
    for any other principal, and re-checks the allocation invariants
    client-side so an impossible grant fails before it reaches the ledger.
    The spawner hands a spawned subagent the view scoped to the child's own
    principal (epic #2889 slice 2); nothing outside the principal it names
    is reachable through it, and no admission or graph-execution path may
    hold one — a balance read is a commercial read, and the spine stays
    commercial-free (ADR-120826-2711).
    """

    def __init__(self, ledger: CoinLedger, principal_id: str) -> None:
        require_principal_id(principal_id, "principal_id")
        self._ledger = ledger
        self._principal_id = principal_id

    async def get_balance(self) -> PrincipalBalance:
        """This wallet's current snapshot."""
        return await self._ledger.get_balance(self._principal_id)

    async def transfer(
        self, to_principal_id: str, amount_microchips: int, *, charge_key: str | None
    ) -> dict[str, Any]:
        """Send microchips from this wallet's principal to another.

        Returns the ledger's receipt; a repeated `charge_key` replays the
        original receipt and moves nothing more.
        """
        require_transfer_shape(self._principal_id, to_principal_id, amount_microchips)
        return await self._ledger.transfer(
            from_principal_id=self._principal_id,
            to_principal_id=to_principal_id,
            amount_microchips=amount_microchips,
            charge_key=charge_key,
        )

    async def allocate(self, allocation: WalletAllocation) -> PrincipalBalance:
        """Carve a child principal out of this wallet's principal.

        Fail-fast on the invariants the view alone can decide — a view that
        does not own the parent side, carries no authority chain to grant
        from, or was handed a cap ref outside its own chain refuses before
        the ledger call. Solvency is left to the ledger: it recognizes a
        replayed allocation's child id before checking funds, so retrying a
        committed grant (e.g. a response lost in transit) returns the
        existing child instead of spuriously failing on the debited
        balance.
        """
        require_allocation_shape(
            allocation.parent_principal_id,
            allocation.child_principal_id,
            allocation.amount_microchips,
            allocation.cap_ref,
        )
        if allocation.parent_principal_id != self._principal_id:
            raise ValueError(
                "a wallet view can only carve allocations out of the principal it scopes"
            )
        parent = await self._ledger.get_balance(self._principal_id)
        if parent.cap_ref is None:
            raise ValueError("this principal carries no authority chain to grant from")
        if not is_derived_cap_ref(allocation.cap_ref, parent.cap_ref):
            raise ValueError(
                "an allocation's cap_ref must derive from the parent's cap_ref: "
                f"{allocation.cap_ref!r} is not derived from {parent.cap_ref!r}"
            )
        return await self._ledger.allocate(
            parent_principal_id=allocation.parent_principal_id,
            child_principal_id=allocation.child_principal_id,
            amount_microchips=allocation.amount_microchips,
            cap_ref=allocation.cap_ref,
        )

    async def exchange_sats_for_credits(
        self,
        model: str,
        tier: str,
        sats: int,
        *,
        price_sats_per_1k: float,
        charge_key: str | None,
    ) -> dict[str, Any]:
        """Buy provider credits for a model tier at the counterparty's quote.

        The agent-facing step of the self-expansion loop: pay sats this wallet
        holds, receive credits for one (model, tier). The quote is the shadow
        price the conductor counterparty read from the board — an agent that
        submits its own price is not the counterparty, and production wiring
        re-quotes at the exchange service before the ledger sees the number;
        the ledger records whatever quote it executed for audit.

        Returns the ledger's receipt; a repeated `charge_key` replays the
        original receipt and moves nothing more.
        """
        require_exchange_shape(self._principal_id, model, tier, sats)
        return await self._ledger.exchange_sats_for_credits(
            principal_id=self._principal_id,
            model=model,
            tier=tier,
            sats=sats,
            price_sats_per_1k=price_sats_per_1k,
            charge_key=charge_key,
        )

    async def get_provider_credits(self, model: str, tier: str) -> ProviderCreditBalance:
        """This wallet's bought credit budget for one model tier."""
        return await self._ledger.get_provider_credits(self._principal_id, model, tier)
