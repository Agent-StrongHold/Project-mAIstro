"""The coin-ledger billing identity and wallet contract, conformed (#827, #2889).

The contract (module docstring of `maistro.protocols.coins`) separates two
identity fields — `charge_key` (idempotency, Run-scoped, server-controlled)
and `request_id` (audit correlation, possibly client-influenced) — and fixes
the billable unit at the canonical Run. It now also carries the wallet: the
per-principal balances, parent-carved allocations and atomic transfers of the
agent wallet economy (#2889). These tests are the executable half: a
*conforming reference adapter* must pass every rule, and deliberately broken
adapters must fail the specific rule they violate, so the suite cannot pass
vacuously.

The rules live here rather than in product code because nothing in `src`
drives them: an engine-side conformance runner no production path calls is
exactly the unevidenced surface this repo's dead-code gates exist to surface.
A downstream adapter (Stronghold's PostgreSQL ledger) ports these rules into
its own suite; the spec names them so the port is checkable.

The rules, named:

- `canonical-retry-charges-once` — reporting one Run's key twice is one
  charge. The engine's retries preserve `run_id` (SPEC-081226-a66b), so this
  is the "canonical retries charge exactly once" guarantee.
- `client-request-id-cannot-collide` — two different Runs whose audit
  `request_id` is the same client-reused value both charge. An adapter that
  dedupes on `request_id` fails here; that adapter is exactly the
  charge-suppression defect this contract exists to make unshippable.
- `unkeyed-charge-never-suppressed` — `charge_key=None` charges
  unconditionally, whatever the client's request id says. Work outside any
  canonical Run has no idempotency identity, and absence of one must bill,
  not skip.
- `balance-nonnegative` — no accepted movement ever leaves a principal in
  debit: an over-balance transfer is refused whole, a zero or negative amount
  is refused outright, and a refused movement leaves both sides exactly as
  it found them.
- `transfer-atomic` — a transfer moves everything or nothing under its
  ledger-wide idempotency key: the receipt reports the balances that actually
  hold, a replayed key moves nothing more, an unkeyed transfer always moves,
  and a transfer that fails for any reason (unknown endpoint, insufficient
  funds) must not have half-happened.
- `allocation-subset-of-parent` — an allocation carves the child out of the
  parent: the amount debits the parent atomically, the child's cap ref must
  derive from the parent's stored ref (the structural form of "authority can
  only be granted, never exceed what the granter holds"), the child id is
  the grant's idempotency identity (a replay is the same grant, never a
  second debit), and the chain composes — a grandchild is carved from its
  parent's remaining balance and authority, not from an ancestor it skips.

The agent-level tests drive the real `Agent.handle` against the reference
adapter, because what is under test is the values the agent hands the ledger:
the same driving style as `test_outcome_names_its_session.py` and `test_base.py`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest

from maistro.agents.base import Agent, drain_background_tasks
from maistro.observability.correlation import bind_execution_context
from maistro.protocols import CoinLedger
from maistro.types.agent import AgentIdentity, ReasoningResult
from maistro.types.wallet import PrincipalBalance

from ._coin_ledger import (
    WALLET_ROOT_BALANCE,
    WALLET_ROOT_CAP_REF,
    WALLET_ROOT_PRINCIPAL,
    WALLET_SINK_PRINCIPAL,
    MemoryCoinLedger,
)

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("unit")]


# ---------------------------------------------------------------------------
# The conformance rules. Each probe asserts one rule; a violation raises
# AssertionError whose message starts with the rule's name.
# ---------------------------------------------------------------------------


def _charge(**overrides: Any) -> dict[str, Any]:
    """One charge request, shaped exactly as the engine sends it."""
    kwargs: dict[str, Any] = {
        "charge_key": "run-1",
        "request_id": "req-client-1",
        "org_id": "org-1",
        "team_id": "team-1",
        "user_id": "u-1",
        "model_used": "m-1",
        "provider": "",
        "input_tokens": 10,
        "output_tokens": 20,
    }
    kwargs.update(overrides)
    return kwargs


async def _probe_canonical_retry_charges_once(ledger: Any) -> None:
    first = await ledger.charge_usage(**_charge())
    second = await ledger.charge_usage(**_charge())
    assert len(ledger.rows) == 1, "canonical-retry-charges-once: retried report wrote twice"
    # The contract requires the *original* receipt on a retry, and the agent
    # persists both named fields into the Outcome — a matching amount is not
    # enough if the pricing version drifted.
    for field in ("charged_microchips", "pricing_version"):
        assert second[field] == first[field], (
            "canonical-retry-charges-once: the retry returned a recomputed receipt, not "
            f"the original (receipt {field} changed: {first[field]!r} -> {second[field]!r})"
        )


async def _probe_client_request_id_cannot_collide(ledger: Any) -> None:
    await ledger.charge_usage(**_charge(charge_key="run-a", request_id="same-client-value"))
    await ledger.charge_usage(**_charge(charge_key="run-b", request_id="same-client-value"))
    keys = [row["charge_key"] for row in ledger.rows]
    assert keys == ["run-a", "run-b"], (
        "client-request-id-cannot-collide: the second Run's charge was dropped behind "
        f"a reused client request id (rows keyed {keys})"
    )


async def _probe_unkeyed_charge_never_suppressed(ledger: Any) -> None:
    await ledger.charge_usage(**_charge(charge_key=None, request_id="same-client-value"))
    await ledger.charge_usage(**_charge(charge_key=None, request_id="same-client-value"))
    assert len(ledger.rows) == 2, (
        "unkeyed-charge-never-suppressed: a charge with no canonical identity was "
        "suppressed (both attempts carried the same client request id)"
    )


async def _require_wallet_fixture(ledger: Any) -> None:
    """The wallet rules read the canonical root through the protocol, so a
    factory that seeds nothing fails here, with the fix in the message."""
    try:
        root = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
    except KeyError as exc:
        raise AssertionError(
            "wallet fixture missing: make_ledger() must seed the canonical root "
            f"{WALLET_ROOT_PRINCIPAL!r} (balance {WALLET_ROOT_BALANCE}, cap ref "
            f"{WALLET_ROOT_CAP_REF!r}) and sink {WALLET_SINK_PRINCIPAL!r} — see the "
            "fixture constants in _coin_ledger.py"
        ) from exc
    assert root.balance_microchips == WALLET_ROOT_BALANCE, (
        f"wallet fixture missing: the seeded root must hold {WALLET_ROOT_BALANCE} microchips"
    )


async def _carve(
    ledger: Any, parent: str, child: str, amount: int, cap_ref: str
) -> PrincipalBalance:
    return await ledger.allocate(
        parent_principal_id=parent,
        child_principal_id=child,
        amount_microchips=amount,
        cap_ref=cap_ref,
    )


async def _probe_balance_nonnegative(ledger: Any) -> None:
    await _require_wallet_fixture(ledger)
    root = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
    await _carve(
        ledger, WALLET_ROOT_PRINCIPAL, "wallet-probe-child", 4_000, f"{WALLET_ROOT_CAP_REF}/probe"
    )
    root_after_carve = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
    assert root_after_carve.balance_microchips == root.balance_microchips - 4_000, (
        "balance-nonnegative: an allocation did not debit the parent by exactly the carved amount"
    )

    # An over-balance transfer must be refused whole: no debit, no credit, no
    # negative row, whatever the adapter's internal ordering is.
    try:
        await ledger.transfer(
            from_principal_id=WALLET_ROOT_PRINCIPAL,
            to_principal_id="wallet-probe-child",
            amount_microchips=root_after_carve.balance_microchips + 1,
            charge_key="wallet-probe-overdraft",
        )
    except ValueError:
        pass
    else:
        raise AssertionError(
            "balance-nonnegative: a transfer larger than the sender's balance "
            "was accepted; balances must never go negative"
        )
    after_refusal = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
    assert after_refusal == root_after_carve, (
        "balance-nonnegative: a refused transfer changed the sender's balance"
    )
    child_after_refusal = await ledger.get_balance("wallet-probe-child")
    assert child_after_refusal.balance_microchips == 4_000, (
        "balance-nonnegative: a refused transfer changed the recipient's balance"
    )

    # Zero and negative amounts are caller bugs, refused outright.
    for bad_amount in (0, -1):
        try:
            await ledger.transfer(
                from_principal_id=WALLET_ROOT_PRINCIPAL,
                to_principal_id="wallet-probe-child",
                amount_microchips=bad_amount,
                charge_key=None,
            )
        except ValueError:
            pass
        else:
            raise AssertionError(
                f"balance-nonnegative: a transfer of {bad_amount} microchips was "
                "accepted; only positive exact movements exist"
            )


async def _probe_transfer_atomic(ledger: Any) -> None:
    await _require_wallet_fixture(ledger)
    await _carve(
        ledger, WALLET_ROOT_PRINCIPAL, "wallet-probe-child", 4_000, f"{WALLET_ROOT_CAP_REF}/probe"
    )
    root_before = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
    child_before = await ledger.get_balance("wallet-probe-child")
    total_before = root_before.balance_microchips + child_before.balance_microchips

    receipt = await ledger.transfer(
        from_principal_id=WALLET_ROOT_PRINCIPAL,
        to_principal_id="wallet-probe-child",
        amount_microchips=1_500,
        charge_key="wire-1",
    )
    root_after = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
    child_after = await ledger.get_balance("wallet-probe-child")
    assert root_after.balance_microchips + child_after.balance_microchips == total_before, (
        "transfer-atomic: a transfer changed the ledger total; movement must conserve microchips"
    )
    assert (
        receipt["from_balance_after_microchips"] == root_after.balance_microchips
        and receipt["to_balance_after_microchips"] == child_after.balance_microchips
    ), "transfer-atomic: the receipt reports balances that do not actually hold"
    assert (
        root_after.version > root_before.version and child_after.version > child_before.version
    ), "transfer-atomic: an accepted movement left the row versions unmoved"

    replay = await ledger.transfer(
        from_principal_id=WALLET_ROOT_PRINCIPAL,
        to_principal_id="wallet-probe-child",
        amount_microchips=1_500,
        charge_key="wire-1",
    )
    assert replay == receipt, (
        "transfer-atomic: a replayed key returned a different receipt than the original movement"
    )
    root_after_replay = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
    assert root_after_replay == root_after, (
        "transfer-atomic: a replayed key moved money a second time"
    )

    # An unkeyed transfer has no identity to replay: it always moves (the
    # same safe direction as unkeyed charges).
    moved_rows = len(ledger.transfer_rows)
    await ledger.transfer(
        from_principal_id="wallet-probe-child",
        to_principal_id=WALLET_SINK_PRINCIPAL,
        amount_microchips=100,
        charge_key=None,
    )
    await ledger.transfer(
        from_principal_id="wallet-probe-child",
        to_principal_id=WALLET_SINK_PRINCIPAL,
        amount_microchips=100,
        charge_key=None,
    )
    assert len(ledger.transfer_rows) == moved_rows + 2, (
        "transfer-atomic: an unkeyed transfer was suppressed; absence of an "
        "idempotency key must move money, not skip it"
    )

    # A transfer that fails must not have half-happened: an unknown recipient
    # is refused with the sender exactly as it stood.
    sender_before_failure = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
    try:
        await ledger.transfer(
            from_principal_id=WALLET_ROOT_PRINCIPAL,
            to_principal_id="wallet-probe-missing",
            amount_microchips=100,
            charge_key="wire-fails",
        )
    except KeyError:
        pass
    else:
        raise AssertionError("transfer-atomic: a transfer to an unknown principal was accepted")
    sender_after_failure = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
    assert sender_after_failure == sender_before_failure, (
        "transfer-atomic: a refused transfer changed the sender's balance; a "
        "movement that cannot complete must not half-happen"
    )


async def _probe_allocation_subset_of_parent(ledger: Any) -> None:
    await _require_wallet_fixture(ledger)
    root = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
    maistro_cap = f"{WALLET_ROOT_CAP_REF}/maistro"
    child = await _carve(ledger, WALLET_ROOT_PRINCIPAL, "wallet-probe-maistro", 5_000, maistro_cap)
    assert child.balance_microchips == 5_000, (
        "allocation-subset-of-parent: the carved child did not hold exactly the allocated amount"
    )
    assert child.allocation_parent_id == WALLET_ROOT_PRINCIPAL, (
        "allocation-subset-of-parent: the child row does not name the parent it was carved from"
    )
    assert child.cap_ref == maistro_cap, (
        "allocation-subset-of-parent: the child row does not carry the granted cap ref"
    )
    root_after = await ledger.get_balance(WALLET_ROOT_PRINCIPAL)
    assert root_after.balance_microchips == root.balance_microchips - 5_000, (
        "allocation-subset-of-parent: the parent's balance did not drop by "
        "exactly the carved amount"
    )

    # The chain composes: a grandchild is carved from the maistro's remaining
    # balance under a cap ref derived from the MAISTRO's ref.
    subagent_cap = f"{maistro_cap}/sub-agent"
    grandchild = await _carve(
        ledger, "wallet-probe-maistro", "wallet-probe-sub", 2_500, subagent_cap
    )
    assert grandchild.balance_microchips == 2_500, (
        "allocation-subset-of-parent: the grandchild was not carved from the "
        "intermediate principal's balance"
    )
    assert grandchild.allocation_parent_id == "wallet-probe-maistro", (
        "allocation-subset-of-parent: the grandchild row names the wrong parent"
    )

    # A grant that skips the chain — authority the maistro does not hold — is
    # refused, however well funded the child is.
    skipping_cap = f"{WALLET_ROOT_CAP_REF}/direct"
    try:
        await _carve(ledger, "wallet-probe-maistro", "wallet-probe-skips", 1, skipping_cap)
    except ValueError:
        pass
    else:
        raise AssertionError(
            "allocation-subset-of-parent: a cap ref outside the allocating "
            "principal's chain was granted; authority may only narrow"
        )

    # A foreign chain is refused on the root itself.
    try:
        await _carve(
            ledger, WALLET_ROOT_PRINCIPAL, "wallet-probe-foreign", 1, "cap:somewhere-else/agent"
        )
    except ValueError:
        pass
    else:
        raise AssertionError(
            "allocation-subset-of-parent: a cap ref from another chain was granted from this root"
        )

    # A grant larger than the granter's balance is refused whole.
    maistro_now = await ledger.get_balance("wallet-probe-maistro")
    try:
        await _carve(
            ledger,
            "wallet-probe-maistro",
            "wallet-probe-over",
            maistro_now.balance_microchips + 1,
            f"{maistro_cap}/over",
        )
    except ValueError:
        pass
    else:
        raise AssertionError(
            "allocation-subset-of-parent: an allocation larger than the "
            "granter's balance was accepted"
        )
    maistro_after = await ledger.get_balance("wallet-probe-maistro")
    assert maistro_after == maistro_now, (
        "allocation-subset-of-parent: a refused allocation changed the granter's balance"
    )

    # The child id is the grant's identity: a replayed grant is one grant —
    # the same row comes back and the parent is not debited again.
    maistro_before_replay = await ledger.get_balance("wallet-probe-maistro")
    replay = await _carve(ledger, "wallet-probe-maistro", "wallet-probe-sub", 2_500, subagent_cap)
    assert replay == grandchild or replay.balance_microchips == grandchild.balance_microchips, (
        "allocation-subset-of-parent: a replayed grant minted different money than the original"
    )
    maistro_after_replay = await ledger.get_balance("wallet-probe-maistro")
    assert maistro_after_replay == maistro_before_replay, (
        "allocation-subset-of-parent: a replayed grant debited the parent a second time"
    )


#: Every rule a conforming adapter passes, with the probe that gives it teeth.
CONFORMANCE_RULES: tuple[tuple[str, Callable[[Any], Awaitable[None]]], ...] = (
    ("canonical-retry-charges-once", _probe_canonical_retry_charges_once),
    ("client-request-id-cannot-collide", _probe_client_request_id_cannot_collide),
    ("unkeyed-charge-never-suppressed", _probe_unkeyed_charge_never_suppressed),
    ("balance-nonnegative", _probe_balance_nonnegative),
    ("transfer-atomic", _probe_transfer_atomic),
    ("allocation-subset-of-parent", _probe_allocation_subset_of_parent),
)


async def run_coin_ledger_conformance(make_ledger: Callable[[], Any]) -> list[str]:
    """Return the names of the rules `make_ledger()`'s adapter violates.

    Empty list means the adapter conforms to the billing identity contract.
    Each rule runs against a fresh ledger, so a violation in one rule cannot
    mask another.
    """
    violated: list[str] = []
    for name, probe in CONFORMANCE_RULES:
        try:
            await probe(make_ledger())
        except AssertionError as exc:
            message = str(exc)
            violated.append(message.split(":")[0] if message.startswith(name) else name)
    return violated


class TestAdapterConformance:
    async def test_the_reference_adapter_conforms(self) -> None:
        assert await run_coin_ledger_conformance(MemoryCoinLedger) == []

    async def test_a_ledger_that_dedupes_on_the_request_id_fails_named(self) -> None:
        """The charge-suppression defect, as an adapter: dedupe on the
        client's audit field. The suite must name the violated rule."""

        class DedupesOnRequestId(MemoryCoinLedger):
            def __init__(self) -> None:
                super().__init__()
                self.seen_requests: dict[str, dict[str, Any]] = {}

            async def charge_usage(self, **kwargs: Any) -> dict[str, Any]:
                prior = self.seen_requests.get(kwargs["request_id"])
                if prior is not None:
                    return dict(prior)
                self.seen_requests[kwargs["request_id"]] = {
                    "charged_microchips": 7,
                    "pricing_version": "v1",
                }
                return await super().charge_usage(**kwargs)

        # Two rules fail, and both are named. Deduping on request_id drops
        # the second keyed charge behind a reused client id, and it also
        # drops the second unkeyed charge — the unkeyed probe repeats one
        # client-chosen request id on purpose (AC-4: repeating it must
        # suppress nothing), so this adapter violates that rule too.
        assert await run_coin_ledger_conformance(DedupesOnRequestId) == [
            "client-request-id-cannot-collide",
            "unkeyed-charge-never-suppressed",
        ]

    async def test_a_ledger_that_recomputes_a_retry_receipt_fails_named(self) -> None:
        """Dedupes on the charge key but re-mints the receipt on the retry —
        same amount, drifted pricing version, as after a redeploy with new
        pricing. The contract requires the original receipt, and the agent
        persists what it gets, so this must fail named."""

        class RecomputesRetryReceipt(MemoryCoinLedger):
            async def charge_usage(self, **kwargs: Any) -> dict[str, Any]:
                rows_before = len(self.rows)
                receipt = await super().charge_usage(**kwargs)
                if len(self.rows) == rows_before:  # deduped: a retried report
                    return {**receipt, "pricing_version": "v2"}
                return receipt

        assert await run_coin_ledger_conformance(RecomputesRetryReceipt) == [
            "canonical-retry-charges-once"
        ]

    async def test_a_ledger_that_suppresses_unkeyed_charges_fails_named(self) -> None:
        """The other forbidden direction: no canonical identity, no charge."""

        class SuppressesUnkeyed(MemoryCoinLedger):
            async def charge_usage(self, **kwargs: Any) -> dict[str, Any]:
                if kwargs["charge_key"] is None:
                    return {"charged_microchips": 0, "pricing_version": ""}
                return await super().charge_usage(**kwargs)

        assert await run_coin_ledger_conformance(SuppressesUnkeyed) == [
            "unkeyed-charge-never-suppressed"
        ]

    async def test_a_ledger_that_overdrafts_fails_named(self) -> None:
        """The wallet's oldest defect: spend beyond the balance."""

        class AllowsOverdraft(MemoryCoinLedger):
            async def transfer(self, **kwargs: Any) -> dict[str, Any]:
                # Honors the idempotency key and resolves both endpoints like
                # the reference adapter, but skips the solvency check: the
                # debit lands regardless of what the sender holds.
                if kwargs["charge_key"] is not None:
                    prior = self.by_key.get(kwargs["charge_key"])
                    if prior is not None:
                        return dict(prior)
                sender = await self.get_balance(kwargs["from_principal_id"])
                recipient = await self.get_balance(kwargs["to_principal_id"])
                amount = kwargs["amount_microchips"]
                self.balances[sender.principal_id] = replace(
                    sender,
                    balance_microchips=sender.balance_microchips - amount,
                    version=sender.version + 1,
                )
                self.balances[recipient.principal_id] = replace(
                    recipient,
                    balance_microchips=recipient.balance_microchips + amount,
                    version=recipient.version + 1,
                )
                self.transfer_rows.append(
                    {
                        "charge_key": kwargs["charge_key"],
                        "from_principal_id": sender.principal_id,
                        "to_principal_id": recipient.principal_id,
                        "amount_microchips": amount,
                    }
                )
                receipt = {
                    "transferred_microchips": amount,
                    "from_balance_after_microchips": sender.balance_microchips - amount,
                    "to_balance_after_microchips": recipient.balance_microchips + amount,
                }
                if kwargs["charge_key"] is not None:
                    self.by_key[kwargs["charge_key"]] = receipt
                return receipt

        assert await run_coin_ledger_conformance(AllowsOverdraft) == ["balance-nonnegative"]

    async def test_a_ledger_that_half_writes_a_failing_transfer_fails_named(self) -> None:
        """Debit first, resolve the recipient second: the classic torn write.
        The refused movement must not leave the sender debited."""

        class WritesThenRefuses(MemoryCoinLedger):
            async def transfer(self, **kwargs: Any) -> dict[str, Any]:
                sender = await self.get_balance(kwargs["from_principal_id"])
                # The debit commits before the recipient is even resolved —
                # an await boundary (a lock, a round trip) sits between the
                # write and the check, so a failure tears the movement.
                self.balances[sender.principal_id] = replace(
                    sender,
                    balance_microchips=sender.balance_microchips - kwargs["amount_microchips"],
                )
                return await super().transfer(**kwargs)

        assert await run_coin_ledger_conformance(WritesThenRefuses) == [
            "balance-nonnegative",
            "transfer-atomic",
        ]

    async def test_a_ledger_that_grants_caps_outside_the_chain_fails_named(self) -> None:
        """The authority hole the epic exists to close: a child granted a cap
        ref its parent does not hold. Rich and unauthorized at once."""

        class GrantsForeignCaps(MemoryCoinLedger):
            async def allocate(self, **kwargs: Any) -> PrincipalBalance:
                # Skips the is_derived_cap_ref containment check; anything
                # well-formed is granted from anyone.
                parent = await self.get_balance(kwargs["parent_principal_id"])
                child = PrincipalBalance(
                    principal_id=kwargs["child_principal_id"],
                    balance_microchips=kwargs["amount_microchips"],
                    allocation_parent_id=parent.principal_id,
                    cap_ref=kwargs["cap_ref"],
                )
                self.balances[parent.principal_id] = replace(
                    parent,
                    balance_microchips=parent.balance_microchips - kwargs["amount_microchips"],
                )
                self.balances[child.principal_id] = child
                return child

        assert await run_coin_ledger_conformance(GrantsForeignCaps) == [
            "allocation-subset-of-parent"
        ]

    async def test_a_ledger_that_redebits_a_replayed_grant_fails_named(self) -> None:
        """The grant replayed must stay one grant: an adapter that re-carves
        on every allocate call debits the parent twice for one child."""

        class ReallocatesOnReplay(MemoryCoinLedger):
            async def allocate(self, **kwargs: Any) -> PrincipalBalance:
                parent = await self.get_balance(kwargs["parent_principal_id"])
                child = PrincipalBalance(
                    principal_id=kwargs["child_principal_id"],
                    balance_microchips=kwargs["amount_microchips"],
                    allocation_parent_id=parent.principal_id,
                    cap_ref=kwargs["cap_ref"],
                )
                self.balances[parent.principal_id] = replace(
                    parent,
                    balance_microchips=parent.balance_microchips - kwargs["amount_microchips"],
                )
                self.balances[child.principal_id] = child
                self.allocation_rows.append(
                    {
                        "parent": parent.principal_id,
                        "child": child.principal_id,
                        "amount_microchips": kwargs["amount_microchips"],
                        "cap_ref": kwargs["cap_ref"],
                    }
                )
                return child

        assert await run_coin_ledger_conformance(ReallocatesOnReplay) == [
            "allocation-subset-of-parent"
        ]

    @pytest.mark.ac("SPEC-100826-c0e1/AC-1")
    async def test_a_ledger_missing_charge_usage_is_not_a_coin_ledger(self) -> None:
        assert isinstance(MemoryCoinLedger(), CoinLedger)

        class NotALedger:
            pass

        assert not isinstance(NotALedger(), CoinLedger)


# ---------------------------------------------------------------------------
# The agent hands the ledger the contract's fields.
# ---------------------------------------------------------------------------


class _Verdict:
    clean = True
    flags: tuple[str, ...] = ()


class _Warden:
    async def scan(self, text: str, _surface: str) -> _Verdict:
        del text
        return _Verdict()


class _ContextBuilder:
    async def build(
        self, messages: list[dict[str, Any]], _identity: Any, **_kwargs: Any
    ) -> tuple[list[dict[str, Any]], list[int]]:
        return messages, []


class _PromptManager:
    async def get(self, _name: str) -> str:
        return ""


class _Strategy:
    async def reason(self, *_args: Any, **_kwargs: Any) -> ReasoningResult:
        return ReasoningResult(response="done", input_tokens=10, output_tokens=20)


class _OutcomeStore:
    def __init__(self) -> None:
        self.recorded: list[Any] = []

    async def record(self, outcome: Any) -> None:
        self.recorded.append(outcome)


class _Auth:
    user_id = "u1"
    org_id = "org-1"
    team_id = "team-1"


def _agent(ledger: CoinLedger, outcomes: _OutcomeStore) -> Agent:
    return Agent(
        identity=AgentIdentity(name="tester", model="test-model"),
        strategy=_Strategy(),
        llm=object(),
        context_builder=_ContextBuilder(),
        prompt_manager=_PromptManager(),
        warden=_Warden(),
        outcome_store=outcomes,
        coin_ledger=ledger,
    )


async def _turn(agent: Agent) -> None:
    await agent.handle(
        messages=[{"role": "user", "content": "hello"}], auth=_Auth(), session_id="sess-1"
    )
    # The ledger is charged after the reply is returned; wait for the charge
    # so the assertions read the finished turn.
    await drain_background_tasks()


class TestTheAgentChargesUnderTheContract:
    @pytest.mark.ac("SPEC-100826-c0e1/AC-2")
    async def test_a_canonical_retry_charges_exactly_once(self) -> None:
        """Retrying the same canonical Run reports the same charge key; the
        conforming ledger records one charge and both outcomes carry the
        original amount."""
        ledger = MemoryCoinLedger()
        outcomes = _OutcomeStore()
        agent = _agent(ledger, outcomes)
        for _ in range(2):  # the first execution, then its canonical retry
            with bind_execution_context(run_id="run-1", request_id="req-9"):
                await _turn(agent)

        assert len(ledger.rows) == 1
        first, second = outcomes.recorded
        assert first.charged_microchips == second.charged_microchips == 7
        assert first.pricing_version == second.pricing_version == "v1"

    @pytest.mark.ac("SPEC-100826-c0e1/AC-3")
    async def test_a_reused_client_request_id_charges_every_run(self) -> None:
        """A client resending one `X-Request-ID` on two different Runs cannot
        make the second charge disappear."""
        ledger = MemoryCoinLedger()
        agent = _agent(ledger, _OutcomeStore())
        for run_id in ("run-1", "run-2"):
            with bind_execution_context(run_id=run_id, request_id="same-client-value"):
                await _turn(agent)

        assert [row["charge_key"] for row in ledger.rows] == ["run-1", "run-2"]
        assert {row["request_id"] for row in ledger.rows} == {"same-client-value"}

    @pytest.mark.ac("SPEC-100826-c0e1/AC-4")
    async def test_a_turn_with_no_run_charges_under_no_key(self) -> None:
        """Outside any canonical Run there is no server-controlled identity,
        so there is no dedup key — and the charge still lands."""
        ledger = MemoryCoinLedger()
        agent = _agent(ledger, _OutcomeStore())
        with bind_execution_context(request_id="client-chosen-id"):
            await _turn(agent)

        assert ledger.rows[0]["charge_key"] is None
        assert ledger.rows[0]["request_id"] == "client-chosen-id"
        assert ledger.rows[0]["input_tokens"] == 10
