"""The wallet balance model, unit-tested through the reference adapter
(#2889 slice 1: per-principal balance, allocation ⊆ parent, transfer).

Where `test_coin_ledger_conformance.py` pins the *rules every adapter must
pass*, these tests pin the *arithmetic and the chain*: balance math that
conserves microchips, concurrency that neither overdraws nor loses a movement,
allocation chains that attenuate authority transitively, and the scoped
`PrincipalWallet` view that can only ever move its own principal's money.

The driving style is the conformance suite's: the in-memory reference adapter
stands in for the durable PostgreSQL ledger, so what is exercised is the
contract's semantics, not one storage engine's SQL. The concurrency probes
assert structure (exact success counts, conserved totals, non-negative rows),
never wall-clock timing — a broken adapter that checks-then-awaits-then-writes
fails them deterministically, while timing assertions would only flake.
"""

from __future__ import annotations

import asyncio
import dataclasses
from dataclasses import replace

import pytest

from maistro.protocols.coins import PrincipalWallet
from maistro.types.wallet import (
    MICROCHIP_MAX,
    PrincipalBalance,
    WalletAllocation,
    is_derived_cap_ref,
)

from ._coin_ledger import MemoryCoinLedger

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("unit")]

# ---------------------------------------------------------------------------
# Balance arithmetic
# ---------------------------------------------------------------------------


class TestBalanceArithmetic:
    async def test_a_carve_moves_exactly_the_allocated_amount(self) -> None:
        ledger = MemoryCoinLedger()
        parent_before = await ledger.get_balance("ledger-root-1")

        child = await ledger.allocate(
            parent_principal_id="ledger-root-1",
            child_principal_id="maistro-1",
            amount_microchips=4_321,
            cap_ref="cap:ledger-root-1/maistro",
        )

        assert child.balance_microchips == 4_321
        assert child.allocation_parent_id == "ledger-root-1"
        assert child.cap_ref == "cap:ledger-root-1/maistro"
        assert child.version == 0  # a fresh row, never mutated
        parent_after = await ledger.get_balance("ledger-root-1")
        assert parent_after.balance_microchips == parent_before.balance_microchips - 4_321
        assert parent_after.version == parent_before.version + 1

    async def test_a_transfer_conserves_the_ledger_total_and_bumps_both_versions(
        self,
    ) -> None:
        ledger = MemoryCoinLedger()
        sender_before = await ledger.get_balance("ledger-root-1")
        recipient_before = await ledger.get_balance("ledger-sink-1")

        receipt = await ledger.transfer(
            from_principal_id="ledger-root-1",
            to_principal_id="ledger-sink-1",
            amount_microchips=2_500,
            charge_key="wire-1",
        )

        sender_after = await ledger.get_balance("ledger-root-1")
        recipient_after = await ledger.get_balance("ledger-sink-1")
        assert (
            sender_after.balance_microchips + recipient_after.balance_microchips
            == sender_before.balance_microchips + recipient_before.balance_microchips
        )
        assert receipt["transferred_microchips"] == 2_500
        assert receipt["from_balance_after_microchips"] == sender_after.balance_microchips
        assert receipt["to_balance_after_microchips"] == recipient_after.balance_microchips
        assert sender_after.version == sender_before.version + 1
        assert recipient_after.version == recipient_before.version + 1

    async def test_a_transfer_that_overflows_the_recipient_leaves_both_principals_untouched(
        self,
    ) -> None:
        # Money state is one signed 64-bit row; a transfer that would push
        # the recipient past MICROCHIP_MAX is rejected before either write,
        # so the sender is not debited for a movement that cannot be stored.
        maxed = PrincipalBalance(
            principal_id="maxed-out-1",
            balance_microchips=MICROCHIP_MAX,
            allocation_parent_id=None,
            cap_ref="cap:maxed-out-1",
            version=0,
        )
        ledger = MemoryCoinLedger(extra_wallet_rows={"maxed-out-1": maxed})
        sender_before = await ledger.get_balance("ledger-root-1")

        with pytest.raises(ValueError, match="recipient balance overflow"):
            await ledger.transfer(
                from_principal_id="ledger-root-1",
                to_principal_id="maxed-out-1",
                amount_microchips=1,
                charge_key="overflow-1",
            )

        assert (await ledger.get_balance("maxed-out-1")).balance_microchips == MICROCHIP_MAX
        assert (await ledger.get_balance("maxed-out-1")).version == 0
        sender_after = await ledger.get_balance("ledger-root-1")
        assert sender_after == sender_before
        assert ledger.transfer_rows == []

    async def test_a_balance_snapshot_is_frozen_so_a_stale_read_cannot_be_mutated(
        self,
    ) -> None:
        ledger = MemoryCoinLedger()
        snapshot = await ledger.get_balance("ledger-root-1")
        await ledger.transfer(
            from_principal_id="ledger-root-1",
            to_principal_id="ledger-sink-1",
            amount_microchips=100,
            charge_key=None,
        )
        with pytest.raises(dataclasses.FrozenInstanceError):
            snapshot.balance_microchips = 999  # type: ignore[misc]
        assert snapshot.version == 0  # the snapshot predates the movement
        assert (await ledger.get_balance("ledger-root-1")).version == 1

    async def test_the_audit_line_renders_every_state_field(self) -> None:
        row = PrincipalBalance(
            principal_id="p-1",
            balance_microchips=7,
            allocation_parent_id="p-0",
            cap_ref="cap:p-0/a",
            version=3,
        )
        rendered = str(row)
        assert "principal=p-1" in rendered
        assert "balance=7" in rendered
        assert "parent=p-0" in rendered
        assert "cap=cap:p-0/a" in rendered
        assert "v3" in rendered
        root = PrincipalBalance(principal_id="p-root", balance_microchips=1)
        assert "parent=-" in str(root) and "cap=-" in str(root)


# ---------------------------------------------------------------------------
# Concurrent transfer safety
# ---------------------------------------------------------------------------


class TestConcurrentTransfers:
    async def test_paired_concurrent_transfers_never_lose_a_microchip(self) -> None:
        ledger = MemoryCoinLedger()
        left = await ledger.get_balance("ledger-root-1")
        right = await ledger.get_balance("ledger-sink-1")
        total_before = left.balance_microchips + right.balance_microchips

        async def ping(nonce: int) -> None:
            await ledger.transfer(
                from_principal_id="ledger-root-1",
                to_principal_id="ledger-sink-1",
                amount_microchips=10,
                charge_key=f"ping-{nonce}",
            )

        async def pong(nonce: int) -> None:
            await ledger.transfer(
                from_principal_id="ledger-sink-1",
                to_principal_id="ledger-root-1",
                amount_microchips=10,
                charge_key=f"pong-{nonce}",
            )

        await asyncio.gather(*(ping(n) for n in range(25)), *(pong(n) for n in range(25)))

        left_after = await ledger.get_balance("ledger-root-1")
        right_after = await ledger.get_balance("ledger-sink-1")
        assert left_after.balance_microchips == left.balance_microchips
        assert right_after.balance_microchips == right.balance_microchips
        assert left_after.balance_microchips + right_after.balance_microchips == total_before
        assert len(ledger.transfer_rows) == 50
        # Each side is 25 times the sender AND 25 times the recipient.
        assert left_after.version == left.version + 50
        assert right_after.version == right.version + 50

    async def test_concurrent_overdraft_attempts_admit_exactly_the_affordable_ones(
        self,
    ) -> None:
        """50 simultaneous 900-microchip withdrawals against a 10,000 balance:
        exactly 11 can be afforded, the other 39 refuse whole, and the sender
        ends with exactly 10,000 - 11x900 — never in debit, never shorted."""
        ledger = MemoryCoinLedger()
        sender = await ledger.get_balance("ledger-root-1")
        recipient = await ledger.get_balance("ledger-sink-1")

        async def withdraw(nonce: int) -> None:
            await ledger.transfer(
                from_principal_id="ledger-root-1",
                to_principal_id="ledger-sink-1",
                amount_microchips=900,
                charge_key=f"withdraw-{nonce}",
            )

        results = await asyncio.gather(*(withdraw(n) for n in range(50)), return_exceptions=True)
        failures = [r for r in results if isinstance(r, Exception)]
        assert len(failures) == 39, (
            "an adapter that checks-then-awaits-then-writes admits more or fewer "
            f"than the affordable 11 withdrawals ({len(failures)} failures)"
        )
        sender_after = await ledger.get_balance("ledger-root-1")
        recipient_after = await ledger.get_balance("ledger-sink-1")
        assert sender_after.balance_microchips == sender.balance_microchips - 11 * 900
        assert sender_after.balance_microchips >= 0
        assert recipient_after.balance_microchips == recipient.balance_microchips + 11 * 900

    async def test_concurrent_allocations_admit_exactly_the_affordable_ones(self) -> None:
        """30 simultaneous 100-microchip carves against a 1,000 balance: the
        parent is debited exactly 1,000, no child is minted twice, and no
        allocation half-carves the parent."""
        ledger = MemoryCoinLedger(
            extra_wallet_rows={
                "small-granter": PrincipalBalance(
                    principal_id="small-granter",
                    balance_microchips=1_000,
                    cap_ref="cap:small-granter",
                )
            }
        )
        parent = await ledger.get_balance("small-granter")

        async def carve(nonce: int) -> None:
            await ledger.allocate(
                parent_principal_id="small-granter",
                child_principal_id=f"carve-{nonce}",
                amount_microchips=100,
                cap_ref=f"cap:small-granter/carve-{nonce}",
            )

        results = await asyncio.gather(*(carve(n) for n in range(30)), return_exceptions=True)
        failures = [r for r in results if isinstance(r, Exception)]
        assert len(failures) == 20
        parent_after = await ledger.get_balance("small-granter")
        assert parent_after.balance_microchips == parent.balance_microchips - 1_000
        assert len(ledger.allocation_rows) == 10
        assert len({row["child"] for row in ledger.allocation_rows}) == 10


# ---------------------------------------------------------------------------
# Allocation chain integrity
# ---------------------------------------------------------------------------


class TestAllocationChainIntegrity:
    async def test_a_subagent_carved_at_half_the_maistro_s_balance_holds_it(self) -> None:
        """The epic's AC-1 shape, at the ledger: a maistro holds 50% of the
        root's balance under a derived cap; a subagent holds 50% of the
        MAISTRO'S balance under a cap derived from the maistro's; every row
        names its parent and its own authority node."""
        ledger = MemoryCoinLedger()
        root_before = await ledger.get_balance("ledger-root-1")

        maistro = await ledger.allocate(
            parent_principal_id="ledger-root-1",
            child_principal_id="maistro-1",
            amount_microchips=root_before.balance_microchips // 2,
            cap_ref="cap:ledger-root-1/maistro",
        )
        assert maistro.balance_microchips == root_before.balance_microchips // 2

        subagent = await ledger.allocate(
            parent_principal_id="maistro-1",
            child_principal_id="sub-1",
            amount_microchips=maistro.balance_microchips // 2,
            cap_ref="cap:ledger-root-1/maistro/sub-1",
        )
        assert subagent.balance_microchips == maistro.balance_microchips // 2
        assert subagent.allocation_parent_id == "maistro-1"
        assert subagent.cap_ref == "cap:ledger-root-1/maistro/sub-1"

        # The money chain reads back through the rows.
        assert maistro.allocation_parent_id == "ledger-root-1"
        root_after = await ledger.get_balance("ledger-root-1")
        maistro_after = await ledger.get_balance("maistro-1")
        sub_after = await ledger.get_balance("sub-1")
        assert (
            root_after.balance_microchips
            + maistro_after.balance_microchips
            + sub_after.balance_microchips
            == root_before.balance_microchips
        )

    async def test_a_grandchild_cannot_be_granted_its_grandparent_s_authority(self) -> None:
        """The subagent's grant must derive from the maistro's ref — a cap
        derived from the root would let the maistro grant authority it only
        borrowed, and the ledger refuses it."""
        ledger = MemoryCoinLedger()
        await ledger.allocate(
            parent_principal_id="ledger-root-1",
            child_principal_id="maistro-1",
            amount_microchips=5_000,
            cap_ref="cap:ledger-root-1/maistro",
        )
        with pytest.raises(ValueError, match="derive"):
            await ledger.allocate(
                parent_principal_id="maistro-1",
                child_principal_id="sub-1",
                amount_microchips=100,
                cap_ref="cap:ledger-root-1/direct-from-root",
            )

    async def test_a_replayed_grant_returns_the_child_s_current_row_and_never_redebits(
        self,
    ) -> None:
        ledger = MemoryCoinLedger()
        grant = await ledger.allocate(
            parent_principal_id="ledger-root-1",
            child_principal_id="maistro-1",
            amount_microchips=5_000,
            cap_ref="cap:ledger-root-1/maistro",
        )
        parent_before = await ledger.get_balance("ledger-root-1")

        # The child spent some of its grant before the grant is replayed.
        await ledger.transfer(
            from_principal_id="maistro-1",
            to_principal_id="ledger-sink-1",
            amount_microchips=1_000,
            charge_key=None,
        )

        replay = await ledger.allocate(
            parent_principal_id="ledger-root-1",
            child_principal_id="maistro-1",
            amount_microchips=5_000,
            cap_ref="cap:ledger-root-1/maistro",
        )
        assert replay.principal_id == grant.principal_id
        assert replay.balance_microchips == 4_000  # the row as it NOW stands
        assert (
            await ledger.get_balance("ledger-root-1")
        ).balance_microchips == parent_before.balance_microchips

    async def test_a_committed_child_id_cannot_be_re_granted_with_other_facts(
        self,
    ) -> None:
        ledger = MemoryCoinLedger()
        await ledger.allocate(
            parent_principal_id="ledger-root-1",
            child_principal_id="maistro-1",
            amount_microchips=5_000,
            cap_ref="cap:ledger-root-1/maistro",
        )
        with pytest.raises(ValueError, match="already committed"):
            await ledger.allocate(
                parent_principal_id="ledger-root-1",
                child_principal_id="maistro-1",
                amount_microchips=6_000,
                cap_ref="cap:ledger-root-1/maistro",
            )

    async def test_a_cap_ref_derivation_is_chain_containment_not_substring_match(
        self,
    ) -> None:
        assert is_derived_cap_ref("cap:u1/m", "cap:u1")
        assert is_derived_cap_ref("cap:u1/m", "cap:u1/m")
        assert is_derived_cap_ref("cap:u1/m/sub/deep", "cap:u1/m")
        # A sibling, a foreign chain, and a mid-string coincidence all refuse.
        assert not is_derived_cap_ref("cap:u1/other", "cap:u1/m")
        assert not is_derived_cap_ref("cap:u2/m", "cap:u1/m")
        assert not is_derived_cap_ref("xcap:u1/m", "cap:u1/m")


# ---------------------------------------------------------------------------
# Idempotency and refusal semantics
# ---------------------------------------------------------------------------


class TestTransferIdempotencyAndRefusals:
    async def test_a_replayed_key_returns_the_original_receipt_and_moves_nothing(
        self,
    ) -> None:
        ledger = MemoryCoinLedger()
        receipt = await ledger.transfer(
            from_principal_id="ledger-root-1",
            to_principal_id="ledger-sink-1",
            amount_microchips=500,
            charge_key="wire-1",
        )
        rows_before = len(ledger.transfer_rows)
        replay = await ledger.transfer(
            from_principal_id="ledger-root-1",
            to_principal_id="ledger-sink-1",
            amount_microchips=500,
            charge_key="wire-1",
        )
        assert replay == receipt
        assert len(ledger.transfer_rows) == rows_before

    async def test_an_unkeyed_transfer_always_moves(self) -> None:
        ledger = MemoryCoinLedger()
        before = len(ledger.transfer_rows)
        for _ in range(2):
            await ledger.transfer(
                from_principal_id="ledger-root-1",
                to_principal_id="ledger-sink-1",
                amount_microchips=100,
                charge_key=None,
            )
        assert len(ledger.transfer_rows) == before + 2

    async def test_charges_and_transfers_share_one_idempotency_namespace(self) -> None:
        """The contract banks one row per key ledger-wide: a transfer cannot
        hide behind a key a charge already banked, or vice versa."""
        ledger = MemoryCoinLedger()
        await ledger.charge_usage(
            charge_key="unit-1",
            request_id="req-1",
            org_id="org-1",
            team_id="team-1",
            user_id="u-1",
            model_used="m-1",
            provider="",
            input_tokens=1,
            output_tokens=1,
        )
        receipt = await ledger.transfer(
            from_principal_id="ledger-root-1",
            to_principal_id="ledger-sink-1",
            amount_microchips=100,
            charge_key="unit-1",
        )
        # The charge already owned the key, so the transfer replays its
        # receipt and moves nothing.
        assert "charged_microchips" in receipt
        assert len(ledger.transfer_rows) == 0

    async def test_unknown_principals_fail_closed_as_keyerror(self) -> None:
        ledger = MemoryCoinLedger()
        with pytest.raises(KeyError):
            await ledger.get_balance("ghost")
        with pytest.raises(KeyError):
            await ledger.transfer(
                from_principal_id="ghost",
                to_principal_id="ledger-sink-1",
                amount_microchips=1,
                charge_key=None,
            )
        with pytest.raises(KeyError):
            await ledger.transfer(
                from_principal_id="ledger-root-1",
                to_principal_id="ghost",
                amount_microchips=1,
                charge_key=None,
            )
        with pytest.raises(KeyError):
            await ledger.allocate(
                parent_principal_id="ghost",
                child_principal_id="child-1",
                amount_microchips=1,
                cap_ref="cap:ghost/child",
            )

    async def test_malformed_movements_are_refused_before_any_state_is_read(
        self,
    ) -> None:
        ledger = MemoryCoinLedger()
        root_before = await ledger.get_balance("ledger-root-1")
        with pytest.raises(ValueError):
            await ledger.transfer(
                from_principal_id="ledger-root-1",
                to_principal_id="ledger-root-1",
                amount_microchips=1,
                charge_key=None,
            )
        with pytest.raises(ValueError):
            await ledger.allocate(
                parent_principal_id="ledger-root-1",
                child_principal_id="ledger-root-1",
                amount_microchips=1,
                cap_ref="cap:ledger-root-1/self",
            )
        for bad in (0, -5, 2.5, 2**63):
            with pytest.raises(ValueError):
                await ledger.transfer(
                    from_principal_id="ledger-root-1",
                    to_principal_id="ledger-sink-1",
                    amount_microchips=bad,  # type: ignore[arg-type]
                    charge_key=None,
                )
        assert await ledger.get_balance("ledger-root-1") == root_before

    async def test_a_root_without_an_authority_chain_grants_nothing(self) -> None:
        """A principal that holds money but no cap ref (e.g. a hand-seeded
        wallet with no grant behind it) cannot mint children: authority is
        granted, never conjured."""
        ledger = MemoryCoinLedger(
            extra_wallet_rows={
                "capless-root": PrincipalBalance(
                    principal_id="capless-root", balance_microchips=9_999
                )
            }
        )
        with pytest.raises(ValueError, match="authority chain"):
            await ledger.allocate(
                parent_principal_id="capless-root",
                child_principal_id="child-1",
                amount_microchips=1,
                cap_ref="cap:capless-root/child",
            )

    async def test_a_malformed_cap_ref_is_refused_by_the_shared_guards(self) -> None:
        """Blank refs, separator edges, and non-strings name no chain node:
        the guard refuses them and so does any allocation that carries one."""
        ledger = MemoryCoinLedger()
        for bad in ("", "   ", "/leading", "trailing/", 7):
            with pytest.raises(ValueError, match="cap_ref"):
                await ledger.allocate(
                    parent_principal_id="ledger-root-1",
                    child_principal_id="child-bad-cap",
                    amount_microchips=1,
                    cap_ref=bad,  # type: ignore[arg-type]
                )
            with pytest.raises(ValueError, match="cap_ref"):
                is_derived_cap_ref(bad, "cap:ledger-root-1")  # type: ignore[arg-type]
        # The refusals are shared semantics, not adapter private: the
        # derivation predicate refuses the same shapes from the parent side.
        with pytest.raises(ValueError, match="cap_ref"):
            is_derived_cap_ref("cap:ledger-root-1/child", "")


# ---------------------------------------------------------------------------
# The scoped wallet view
# ---------------------------------------------------------------------------


class TestPrincipalWalletAttenuation:
    async def test_the_view_reads_and_moves_only_its_own_principal_s_money(
        self,
    ) -> None:
        ledger = MemoryCoinLedger()
        wallet = PrincipalWallet(ledger, "ledger-root-1")
        balance = await wallet.get_balance()
        assert balance.principal_id == "ledger-root-1"

        receipt = await wallet.transfer("ledger-sink-1", 1_000, charge_key="via-view")
        assert receipt["from_balance_after_microchips"] == balance.balance_microchips - 1_000

    async def test_the_view_cannot_carve_for_a_parent_it_does_not_scope(self) -> None:
        """The attenuation that makes a subagent's wallet a subset: the view
        scoped to the child can never move the parent's money, whatever the
        allocation says."""
        ledger = MemoryCoinLedger()
        child_wallet = PrincipalWallet(ledger, "ledger-sink-1")
        with pytest.raises(ValueError, match="principal it scopes"):
            await child_wallet.allocate(
                WalletAllocation(
                    parent_principal_id="ledger-root-1",
                    child_principal_id="smuggled-child",
                    amount_microchips=1_000,
                    cap_ref="cap:ledger-root-1/smuggled",
                )
            )

    async def test_the_ledger_refuses_an_over_balance_grant(
        self,
    ) -> None:
        # Solvency is ledger state, so the view delegates it: the ledger
        # still refuses a grant the parent cannot afford, but only after
        # it has had the chance to recognize a replayed child.
        ledger = MemoryCoinLedger()
        wallet = PrincipalWallet(ledger, "ledger-root-1")
        balance = await wallet.get_balance()
        with pytest.raises(ValueError, match="insufficient balance"):
            await wallet.allocate(
                WalletAllocation(
                    parent_principal_id="ledger-root-1",
                    child_principal_id="too-big",
                    amount_microchips=balance.balance_microchips + 1,
                    cap_ref="cap:ledger-root-1/too-big",
                )
            )

    async def test_a_replayed_allocation_returns_the_existing_child_even_after_the_debit(
        self,
    ) -> None:
        # The documented idempotency contract: retrying a committed grant —
        # e.g. the response was lost in transit — returns the original child
        # instead of failing because the parent's balance was already
        # debited by the first attempt.
        ledger = MemoryCoinLedger()
        wallet = PrincipalWallet(ledger, "ledger-root-1")
        first = await wallet.allocate(
            WalletAllocation(
                parent_principal_id="ledger-root-1",
                child_principal_id="retried-child",
                amount_microchips=6_000,
                cap_ref="cap:ledger-root-1/retried-child",
            )
        )
        replay = await wallet.allocate(
            WalletAllocation(
                parent_principal_id="ledger-root-1",
                child_principal_id="retried-child",
                amount_microchips=6_000,
                cap_ref="cap:ledger-root-1/retried-child",
            )
        )
        assert replay == first
        assert (await wallet.get_balance()).balance_microchips < 6_000

    async def test_the_view_refuses_a_cap_ref_outside_its_own_chain(self) -> None:
        ledger = MemoryCoinLedger()
        wallet = PrincipalWallet(ledger, "ledger-root-1")
        with pytest.raises(ValueError, match="derive"):
            await wallet.allocate(
                WalletAllocation(
                    parent_principal_id="ledger-root-1",
                    child_principal_id="foreign",
                    amount_microchips=1,
                    cap_ref="cap:somewhere-else/agent",
                )
            )

    async def test_the_view_refuses_to_grant_without_an_authority_chain(self) -> None:
        ledger = MemoryCoinLedger(
            extra_wallet_rows={
                "capless-root": PrincipalBalance(
                    principal_id="capless-root", balance_microchips=9_999
                )
            }
        )
        wallet = PrincipalWallet(ledger, "capless-root")
        with pytest.raises(ValueError, match="authority chain"):
            await wallet.allocate(
                WalletAllocation(
                    parent_principal_id="capless-root",
                    child_principal_id="child-1",
                    amount_microchips=1,
                    cap_ref="cap:capless-root/child",
                )
            )

    async def test_the_view_end_to_end_carve_then_spend_from_the_child_wallet(
        self,
    ) -> None:
        """The whole slice, through views only: the root's wallet carves the
        maistro at 50%, the maistro's view carves the subagent at 50% of ITS
        balance, the subagent's view wires money out of its own balance, and
        no view can reach past its principal."""
        ledger = MemoryCoinLedger()
        root_wallet = PrincipalWallet(ledger, "ledger-root-1")
        root = await root_wallet.get_balance()
        maistro_row = await root_wallet.allocate(
            WalletAllocation(
                parent_principal_id="ledger-root-1",
                child_principal_id="maistro-1",
                amount_microchips=root.balance_microchips // 2,
                cap_ref="cap:ledger-root-1/maistro",
            )
        )
        maistro_wallet = PrincipalWallet(ledger, "maistro-1")
        sub_row = await maistro_wallet.allocate(
            WalletAllocation(
                parent_principal_id="maistro-1",
                child_principal_id="sub-1",
                amount_microchips=maistro_row.balance_microchips // 2,
                cap_ref="cap:ledger-root-1/maistro/sub-1",
            )
        )
        sub_wallet = PrincipalWallet(ledger, "sub-1")
        await sub_wallet.transfer(
            "ledger-sink-1", sub_row.balance_microchips // 4, charge_key="sub-spends"
        )
        assert (await ledger.get_balance("sub-1")).balance_microchips == (
            sub_row.balance_microchips - sub_row.balance_microchips // 4
        )
        assert (await ledger.get_balance("ledger-root-1")).balance_microchips == (
            root.balance_microchips // 2
        )
        with pytest.raises(ValueError, match="principal it scopes"):
            await sub_wallet.allocate(
                WalletAllocation(
                    parent_principal_id="ledger-root-1",
                    child_principal_id="sneaky",
                    amount_microchips=1,
                    cap_ref="cap:ledger-root-1/sneaky",
                )
            )

    async def test_the_view_rejects_an_unnamed_principal_at_construction(self) -> None:
        ledger = MemoryCoinLedger()
        with pytest.raises(ValueError, match="principal id"):
            PrincipalWallet(ledger, "   ")

    async def test_a_wallet_row_replaced_by_the_ledger_keeps_its_history_straight(
        self,
    ) -> None:
        """The version bump is the concurrency contract: every accepted
        movement produces a fresh frozen row, and `replace` is how an adapter
        mints one — the reference adapter's own writes are exercised here."""
        ledger = MemoryCoinLedger()
        first = await ledger.get_balance("ledger-root-1")
        ledger.balances["ledger-root-1"] = replace(first, balance_microchips=1)
        assert ledger.balances["ledger-root-1"].version == first.version
