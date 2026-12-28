"""Subagent spawn with wallet allocation (#2889 slice 2, `subagent-wallet-spawn`).

Exercises the two seams where a spawned child comes to hold money of its own:

- the spawn funnel (`Spawner.spawn`): a spec carrying `wallet_allocation` is
  allocated on the wired `CoinLedger` *before* any model call; every refusal
  (no ledger, overdrawn parent, cap ref outside the parent's chain) fails the
  spawn without a model call and without minting anything; a replayed spawn
  is the same grant, never a second debit; and a spec without an allocation
  never touches the ledger;
- the roster factory (`scope_agent_coin_ledger`): a subagent identity gets a
  `PrincipalWallet` scoped to the principal it names, half grants are
  refused, roster roots keep the raw ledger, and a scoped identity fails its
  charge loudly rather than billing through the shared ledger (the charge
  seam names the principal in slice 3);
- the identity axis stays structural: the child's Lightning key position is
  the parent's path extended by one clean segment, and its fingerprint is
  deterministic in the path.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from pydantic import ValidationError

from maistro.agents.base import Agent
from maistro.agents.spawner.spawner import Spawner
from maistro.agents.spec.agent_spec import AgentRole, AgentSpec, ErrorType, SpawnWalletAllocation
from maistro.agents.strategies.direct import DirectStrategy
from maistro.agents.wallet_spawn import (
    allocate_spawn_wallet,
    child_derivation_index,
    derive_child_lightning_key_path,
    lightning_key_fingerprint,
    scope_agent_coin_ledger,
)
from maistro.protocols.coins import PrincipalWallet
from maistro.types.agent import AgentIdentity
from maistro.types.errors import ConfigError
from maistro.types.wallet import WalletAllocation

from .._coin_ledger import (
    WALLET_ROOT_BALANCE,
    WALLET_ROOT_CAP_REF,
    WALLET_ROOT_PRINCIPAL,
    MemoryCoinLedger,
)

#: The epic's AC-1 shape: a maistro holding half of the root, and the
#: subagent holding half of *that* — two strict carves down one chain.
MAISTRO_PRINCIPAL = "maistro-1"
MAISTRO_CAP_REF = f"{WALLET_ROOT_CAP_REF}/maistro-1"
MAISTRO_BALANCE = WALLET_ROOT_BALANCE // 2
SUBAGENT_PRINCIPAL = "subagent-1"
SUBAGENT_CAP_REF = f"{MAISTRO_CAP_REF}/subagent-1"
#: The maistro's Lightning key position: ADR-021's hot-wallet path (Lightning
#: is a Bitcoin-layer network, so the secp256k1 half of the seed).
MAISTRO_LIGHTNING_PATH = "m/44'/0'/1'"
#: The BIP32 shape the positions must have, spelled independently of the
#: module under test so a loosened guard cannot pass unnoticed.
_BIP32_PATH = re.compile(r"^m(?:/[0-9]{1,10}['hH]?)+$")


class FakeLLM:
    """Records model calls so refusals are provable by absence of a call."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def call(self, system, user, *, model, temperature, max_tokens, tier, lane):
        self.calls.append({"model": model})
        return {"content": "ok", "model": model, "usage": {"total": 5}}


class _ChargeResult:
    """Just what `Agent._record_outcome` reads off a turn result."""

    input_tokens = 10
    output_tokens = 20

    def __init__(self) -> None:
        self.tool_history: list[dict[str, Any]] = []


def _child_identity(**overrides: Any) -> AgentIdentity:
    defaults: dict[str, Any] = {
        "name": "subagent-1",
        "wallet_principal_id": SUBAGENT_PRINCIPAL,
        # The identity axis as the parent authors it: the fingerprint of the
        # child's real derivation position, not of its cap ref.
        "lightning_key_fingerprint": lightning_key_fingerprint(
            derive_child_lightning_key_path(MAISTRO_LIGHTNING_PATH, SUBAGENT_PRINCIPAL)
        ),
    }
    defaults.update(overrides)
    return AgentIdentity(**defaults)


class _RecordingOutcomeStore:
    """Accepts the Outcome `Agent._record_outcome` persists after charging."""

    def __init__(self) -> None:
        self.recorded: list[Any] = []

    async def record(self, outcome: Any) -> None:
        self.recorded.append(outcome)


async def _carve_maistro(ledger: MemoryCoinLedger) -> None:
    """Give the maistro its own half of the root (the slice-1 operation)."""
    root = PrincipalWallet(ledger, WALLET_ROOT_PRINCIPAL)
    await root.allocate(
        WalletAllocation(
            parent_principal_id=WALLET_ROOT_PRINCIPAL,
            child_principal_id=MAISTRO_PRINCIPAL,
            amount_microchips=MAISTRO_BALANCE,
            cap_ref=MAISTRO_CAP_REF,
        )
    )


def _wallet_spec(**overrides: Any) -> AgentSpec:
    """A spawn request that demands the subagent grant: half the maistro."""
    defaults: dict[str, Any] = {
        "role": AgentRole.CODER,
        "task_id": "t1",
        "subtask_id": "s1",
        "description": "do the thing on my own money",
        "wallet_allocation": SpawnWalletAllocation(
            parent_principal_id=MAISTRO_PRINCIPAL,
            child_principal_id=SUBAGENT_PRINCIPAL,
            amount_microchips=MAISTRO_BALANCE // 2,
            cap_ref=SUBAGENT_CAP_REF,
        ),
    }
    defaults.update(overrides)
    return AgentSpec(**defaults)


async def _funded_maistro_ledger() -> MemoryCoinLedger:
    ledger = MemoryCoinLedger()
    await _carve_maistro(ledger)
    return ledger


async def _spawned(ledger: MemoryCoinLedger, spec: AgentSpec) -> tuple[Any, list[dict[str, Any]]]:
    llm = FakeLLM()
    spawner = Spawner(llm, coin_ledger=ledger)
    return await spawner.spawn(spec), llm.calls


class TestSpawnAllocatesTheWalletGrant:
    """Spawning with `wallet_allocation` mints the child on the ledger first."""

    async def test_mints_child_at_half_of_maistro_with_strict_cap_subset(self) -> None:
        # AC-1 (slice-2 half): 50% of the maistro's balance and a cap ref
        # strictly below the maistro's — both hold after one spawn.
        ledger = await _funded_maistro_ledger()
        output, calls = await _spawned(ledger, _wallet_spec())

        assert output.success is True, output.error
        assert calls, "a funded spawn must reach the model"
        child = await ledger.get_balance(SUBAGENT_PRINCIPAL)
        assert child.balance_microchips == MAISTRO_BALANCE // 2
        assert child.allocation_parent_id == MAISTRO_PRINCIPAL
        assert child.cap_ref == SUBAGENT_CAP_REF
        maistro = await ledger.get_balance(MAISTRO_PRINCIPAL)
        assert maistro.balance_microchips == MAISTRO_BALANCE - MAISTRO_BALANCE // 2
        # The cap is a strict subset: the child's ref extends the maistro's.
        assert child.cap_ref != maistro.cap_ref
        assert child.cap_ref.startswith(maistro.cap_ref + "/")

    async def test_replayed_spawn_is_one_grant_never_two_debits(self) -> None:
        ledger = await _funded_maistro_ledger()
        spec = _wallet_spec()

        first, _ = await _spawned(ledger, spec)
        second, _ = await _spawned(ledger, spec)

        assert first.success and second.success
        child = await ledger.get_balance(SUBAGENT_PRINCIPAL)
        assert child.balance_microchips == MAISTRO_BALANCE // 2
        maistro = await ledger.get_balance(MAISTRO_PRINCIPAL)
        assert maistro.balance_microchips == MAISTRO_BALANCE - MAISTRO_BALANCE // 2

    async def test_direct_seam_returns_view_scoped_to_the_child(self) -> None:
        ledger = await _funded_maistro_ledger()
        view = await allocate_spawn_wallet(ledger, _wallet_spec())

        assert isinstance(view, PrincipalWallet)
        assert await view.get_balance() == await ledger.get_balance(SUBAGENT_PRINCIPAL)


class TestSpawnRefusalsFailClosed:
    """Every refused grant fails before the model call and mints nothing."""

    async def test_no_wired_ledger_refuses_a_spec_that_demands_a_wallet(self) -> None:
        ledger = await _funded_maistro_ledger()
        llm = FakeLLM()
        spawner = Spawner(llm)  # no coin_ledger wired
        output = await spawner.spawn(_wallet_spec())

        assert output.success is False
        assert output.error_type is ErrorType.DEPENDENCY_FAILED
        assert "no CoinLedger" in (output.error or "")
        assert llm.calls == [], "a refused spawn must not reach the model"
        with pytest.raises(KeyError):
            await ledger.get_balance(SUBAGENT_PRINCIPAL)

    async def test_overdrawn_parent_is_refused_and_untouched(self) -> None:
        ledger = await _funded_maistro_ledger()
        spec = _wallet_spec(
            wallet_allocation=SpawnWalletAllocation(
                parent_principal_id=MAISTRO_PRINCIPAL,
                child_principal_id=SUBAGENT_PRINCIPAL,
                amount_microchips=MAISTRO_BALANCE + 1,
                cap_ref=SUBAGENT_CAP_REF,
            )
        )

        output, calls = await _spawned(ledger, spec)

        assert output.success is False
        assert "wallet allocation refused" in (output.error or "")
        assert calls == []
        with pytest.raises(KeyError):
            await ledger.get_balance(SUBAGENT_PRINCIPAL)
        assert (await ledger.get_balance(MAISTRO_PRINCIPAL)).balance_microchips == MAISTRO_BALANCE

    async def test_cap_ref_outside_the_parents_chain_is_refused(self) -> None:
        ledger = await _funded_maistro_ledger()
        spec = _wallet_spec(
            wallet_allocation=SpawnWalletAllocation(
                parent_principal_id=MAISTRO_PRINCIPAL,
                child_principal_id=SUBAGENT_PRINCIPAL,
                amount_microchips=MAISTRO_BALANCE // 2,
                cap_ref=f"{WALLET_ROOT_CAP_REF}/sibling-chain",
            )
        )

        output, calls = await _spawned(ledger, spec)

        assert output.success is False
        assert calls == []
        with pytest.raises(KeyError):
            await ledger.get_balance(SUBAGENT_PRINCIPAL)

    async def test_walletless_spec_never_touches_the_ledger(self) -> None:
        ledger = await _funded_maistro_ledger()
        allocations_before = len(ledger.allocation_rows)
        spec = AgentSpec(role=AgentRole.CODER, task_id="t1", subtask_id="s1", description="d")

        output, calls = await _spawned(ledger, spec)

        assert output.success is True
        assert calls, "the plain funnel still runs"
        assert len(ledger.allocation_rows) == allocations_before, (
            "no spawn allocation without a grant"
        )


class TestFactoryScopesTheChildLedger:
    """A subagent identity sees only its own principal's wallet."""

    async def test_child_identity_gets_a_view_scoped_to_its_principal(self) -> None:
        ledger = await _funded_maistro_ledger()
        # Mint the child first: the identity's principal must exist for the
        # scoped view to see its row (the spawn seam's job, exercised above).
        await allocate_spawn_wallet(ledger, _wallet_spec())
        view = scope_agent_coin_ledger(ledger, _child_identity())

        assert isinstance(view, PrincipalWallet)
        assert (await view.get_balance()).principal_id == SUBAGENT_PRINCIPAL
        # The view moves the child's money and nothing beyond it.
        receipt = await view.transfer(WALLET_ROOT_PRINCIPAL, 1, charge_key="child-spend")
        assert receipt["transferred_microchips"] == 1

    def test_roots_keep_the_raw_ledger_unchanged(self) -> None:
        ledger = MemoryCoinLedger()
        assert scope_agent_coin_ledger(ledger, AgentIdentity(name="root-agent")) is ledger

    async def test_money_axis_without_the_identity_axis_is_refused(self) -> None:
        ledger = await _funded_maistro_ledger()
        with pytest.raises(ConfigError, match="half grant"):
            scope_agent_coin_ledger(
                ledger, AgentIdentity(name="s1", wallet_principal_id=SUBAGENT_PRINCIPAL)
            )

    async def test_identity_axis_without_money_is_refused(self) -> None:
        ledger = MemoryCoinLedger()
        with pytest.raises(ConfigError, match="half grant"):
            scope_agent_coin_ledger(
                ledger,
                AgentIdentity(name="s1", lightning_key_fingerprint="a" * 32),
            )


class TestScopedAgentCannotBillThroughTheSharedLedger:
    """The wallet half moves money; the billing half names the principal (slice 3)."""

    def _agent(self, coin_ledger: Any) -> Agent:
        return Agent(
            identity=AgentIdentity(name="scoped-child"),
            strategy=DirectStrategy(),
            llm=object(),
            context_builder=object(),
            prompt_manager=object(),
            warden=object(),
            outcome_store=_RecordingOutcomeStore(),
            coin_ledger=coin_ledger,
        )

    async def test_scoped_view_refuses_to_bill(self) -> None:
        ledger = await _funded_maistro_ledger()
        agent = self._agent(scope_agent_coin_ledger(ledger, _child_identity()))

        with pytest.raises(RuntimeError, match="principal-scoped wallet view"):
            await agent._record_outcome(
                _ChargeResult(),
                auth=None,
                model="m",
                session_id=None,
                org_id="",
                team_id="",
                tool_had_failures=False,
            )

    async def test_the_raw_ledger_still_bills(self) -> None:
        ledger = await _funded_maistro_ledger()
        agent = self._agent(ledger)

        await agent._record_outcome(
            _ChargeResult(),
            auth=None,
            model="m",
            session_id=None,
            org_id="",
            team_id="",
            tool_had_failures=False,
        )
        assert ledger.rows, "the unscoped charge path is unchanged"
        assert agent._outcome_store.recorded, "the Outcome still persists"


class TestLightningKeyDerivation:
    """The identity axis is a real derivation position below the parent's."""

    def test_child_path_extends_the_parents_path_by_one_hardened_segment(self) -> None:
        parent = MAISTRO_LIGHTNING_PATH
        child = derive_child_lightning_key_path(parent, SUBAGENT_PRINCIPAL)

        index = child_derivation_index(SUBAGENT_PRINCIPAL)
        assert child == f"{parent}/{index}'"
        assert 0 <= index < (1 << 31)
        assert _BIP32_PATH.match(child), child
        grandchild = derive_child_lightning_key_path(child, "subagent-2")
        assert grandchild.startswith(child + "/")
        assert _BIP32_PATH.match(grandchild), grandchild

    def test_the_position_is_a_pure_function_of_the_child_id(self) -> None:
        # Same grant -> same position under any parent; a different id -> a
        # different position (2000 ids, 2000 indices).
        assert child_derivation_index("subagent-1") == child_derivation_index("subagent-1")
        assert derive_child_lightning_key_path(MAISTRO_LIGHTNING_PATH, "a") == (
            derive_child_lightning_key_path(MAISTRO_LIGHTNING_PATH, "a")
        )
        indices = {child_derivation_index(f"subagent-{i}") for i in range(2000)}
        assert len(indices) == 2000

    def test_the_child_position_mints_a_key_below_the_parent_under_the_adr_021_seed(
        self,
    ) -> None:
        # The slice's "child receives derived Lightning key": the position
        # the engine fixes is one ADR-021's ConductorSeed can actually derive
        # at (the salvage's label form `.../subagent-1` is refused by bip_utils
        # with `Bip32PathError: Invalid path element`), and it is *below* the
        # parent's position — the structural form of "parent retains control".
        bip_utils = pytest.importorskip("bip_utils")  # noqa: F841 — the identity extra
        from maistro.identity import ConductorSeed

        child = derive_child_lightning_key_path(MAISTRO_LIGHTNING_PATH, SUBAGENT_PRINCIPAL)
        seed = ConductorSeed.generate()

        key = seed.derive(child)

        assert key.path == child
        assert key.curve == "secp256k1"
        assert key.public_key
        assert child.startswith(MAISTRO_LIGHTNING_PATH + "/")
        # Deterministic in (seed, position): a replayed spawn derives the same key.
        assert seed.derive(child).public_key == key.public_key
        # The material is the seed's, not minted by the engine: another seed
        # derives a different key at the same position.
        assert ConductorSeed.generate().derive(child).public_key != key.public_key
        # A sibling id is a different position and a different key.
        sibling = derive_child_lightning_key_path(MAISTRO_LIGHTNING_PATH, "subagent-2")
        assert sibling != child
        assert seed.derive(sibling).public_key != key.public_key
        # The parent's own position derives too — the chain is continuous.
        assert seed.derive(MAISTRO_LIGHTNING_PATH).public_key

    def test_fingerprint_is_deterministic_and_position_bound(self) -> None:
        parent = MAISTRO_LIGHTNING_PATH
        first = lightning_key_fingerprint(derive_child_lightning_key_path(parent, "a"))
        second = lightning_key_fingerprint(derive_child_lightning_key_path(parent, "a"))
        other = lightning_key_fingerprint(derive_child_lightning_key_path(parent, "b"))
        assert first == second
        assert first != other
        assert len(first) == 32
        int(first, 16)  # hex

    @pytest.mark.parametrize(
        "path",
        [
            "",
            "m",
            "m/",
            # The label form this seam used to mint: names no BIP32 position.
            f"{MAISTRO_LIGHTNING_PATH}/subagent-1",
            # A cap ref is an authority ref, not a key position.
            SUBAGENT_CAP_REF,
            f"{MAISTRO_LIGHTNING_PATH}/",
            "M/44'/0'",
        ],
    )
    def test_refuses_positions_that_name_no_key(self, path: str) -> None:
        with pytest.raises(ValueError, match="BIP32 derivation path"):
            lightning_key_fingerprint(path)
        with pytest.raises(ValueError, match="BIP32 derivation path"):
            derive_child_lightning_key_path(path, SUBAGENT_PRINCIPAL)

    def test_refuses_a_child_without_a_principal_id(self) -> None:
        with pytest.raises(ValueError, match="child_principal_id"):
            derive_child_lightning_key_path(MAISTRO_LIGHTNING_PATH, "")
        with pytest.raises(ValueError, match="child_principal_id"):
            derive_child_lightning_key_path(MAISTRO_LIGHTNING_PATH, "   ")

    async def test_allocate_refuses_a_spec_without_a_grant(self) -> None:
        ledger = await _funded_maistro_ledger()
        with pytest.raises(ValueError, match="no wallet_allocation"):
            await allocate_spawn_wallet(
                ledger,
                AgentSpec(role=AgentRole.CODER, task_id="t", subtask_id="s", description="d"),
            )


class TestUnknownParentIsADependencyFailure:
    """An allocation naming a parent the ledger does not know is a refused
    grant like any other: the funnel answers with its result envelope, never
    an exception.

    `PrincipalWallet.allocate` reads the parent's row first
    (`CoinLedger.get_balance`), whose documented failure for an unknown
    principal is `KeyError` — not `ValueError` like the other refusals. Left
    uncaught it escaped `spawn()` and aborted callers that branch on the
    envelope (PR #2906 review, P2).
    """

    async def test_unknown_parent_is_refused_as_a_dependency_failure(self) -> None:
        ledger = await _funded_maistro_ledger()
        spec = _wallet_spec(
            wallet_allocation=SpawnWalletAllocation(
                parent_principal_id="maistro-nobody-funded",
                child_principal_id=SUBAGENT_PRINCIPAL,
                amount_microchips=MAISTRO_BALANCE // 2,
                cap_ref=SUBAGENT_CAP_REF,
            )
        )

        output, calls = await _spawned(ledger, spec)  # must not raise

        assert output.success is False
        assert output.error_type is ErrorType.DEPENDENCY_FAILED
        assert "wallet allocation refused" in (output.error or "")
        assert calls == [], "a refused spawn must not reach the model"
        with pytest.raises(KeyError):
            await ledger.get_balance(SUBAGENT_PRINCIPAL)

    async def test_the_direct_seam_surfaces_the_ledger_s_own_refusal(self) -> None:
        ledger = await _funded_maistro_ledger()
        spec = _wallet_spec(
            wallet_allocation=SpawnWalletAllocation(
                parent_principal_id="maistro-nobody-funded",
                child_principal_id=SUBAGENT_PRINCIPAL,
                amount_microchips=MAISTRO_BALANCE // 2,
                cap_ref=SUBAGENT_CAP_REF,
            )
        )

        # The seam keeps the ledger's failure type; converting it into the
        # envelope is the funnel's job (the test above), not the seam's.
        with pytest.raises(KeyError, match="unknown wallet principal"):
            await allocate_spawn_wallet(ledger, spec)


class TestWireAmountsAreExactIntegers:
    """The wire mirror refuses any `amount_microchips` that is not an exact
    integer, before Pydantic can coerce it.

    `require_positive_microchips` rejects `bool` and `float` at the money
    boundary (`type(value) is not int`), but a coercing `int` field would have
    laundered `true` and `1.0` into a valid grant of 1 microchip before that
    guard ever saw them (PR #2906 review, P2). The mirror is a `StrictInt`,
    which refuses the same shapes on the Python and the JSON wire.
    """

    @staticmethod
    def _refusal(exc: ValidationError) -> dict[str, Any]:
        errors = exc.errors()
        assert len(errors) == 1, errors
        (error,) = errors
        # Structural, not a message: pydantic's strict-integer refusal, on the
        # one field, under the grant.
        assert error["type"] == "int_type"
        assert error["loc"] == ("wallet_allocation", "amount_microchips")
        return error

    @pytest.mark.parametrize("amount", [True, False, 1.0, 250.5, "500", None])
    def test_non_integer_amounts_never_validate(self, amount: Any) -> None:
        with pytest.raises(ValidationError) as exc_info:
            _wallet_spec(
                wallet_allocation={
                    "parent_principal_id": MAISTRO_PRINCIPAL,
                    "child_principal_id": SUBAGENT_PRINCIPAL,
                    "amount_microchips": amount,
                    "cap_ref": SUBAGENT_CAP_REF,
                }
            )
        self._refusal(exc_info.value)

    @pytest.mark.parametrize("payload", ["true", "1.0", "1e3", '"500"'])
    def test_the_json_wire_cannot_smuggle_a_coercion_through(self, payload: str) -> None:
        body = (
            '{"role":"coder","task_id":"t1","subtask_id":"s1",'
            '"description":"d","wallet_allocation":{'
            f'"parent_principal_id":"{MAISTRO_PRINCIPAL}",'
            f'"child_principal_id":"{SUBAGENT_PRINCIPAL}",'
            f'"amount_microchips":{payload},'
            f'"cap_ref":"{SUBAGENT_CAP_REF}"}}}}'
        )

        with pytest.raises(ValidationError) as exc_info:
            AgentSpec.model_validate_json(body)
        self._refusal(exc_info.value)

    def test_a_validated_amount_is_a_plain_int_for_the_money_boundary(self) -> None:
        # The guard downstream is `type(value) is not int`; a strict annotation
        # must not hand it a subclass instance it would then refuse.
        grant = SpawnWalletAllocation(
            parent_principal_id=MAISTRO_PRINCIPAL,
            child_principal_id=SUBAGENT_PRINCIPAL,
            amount_microchips=500,
            cap_ref=SUBAGENT_CAP_REF,
        )
        assert type(grant.amount_microchips) is int
        assert grant.amount_microchips == 500

    async def test_an_exact_integer_grant_still_mints(self) -> None:
        # The guard is narrow: the canonical integer shape is unaffected end
        # to end, through validation *and* the funnel.
        ledger = await _funded_maistro_ledger()
        spec = _wallet_spec(
            wallet_allocation={
                "parent_principal_id": MAISTRO_PRINCIPAL,
                "child_principal_id": SUBAGENT_PRINCIPAL,
                "amount_microchips": MAISTRO_BALANCE // 2,
                "cap_ref": SUBAGENT_CAP_REF,
            }
        )

        output, calls = await _spawned(ledger, spec)

        assert output.success is True, output.error
        assert calls
        assert (await ledger.get_balance(SUBAGENT_PRINCIPAL)).balance_microchips == (
            MAISTRO_BALANCE // 2
        )
