"""Tests for the referral credit settlement adapter (#2723).

Acceptance criteria:
    AC1: Concurrent retries / replayed billing events issue one reward.
    AC2: Refund / chargeback reversal reconciles.
    AC3: Balances follow ratified policy; lifetime progression awaits D3.
    AC4: Provider quota ledger remains distinct.
    AC5: Cross-repo conformance — the adapter consumes the core qualification
        contract and keeps commercial logic outside core graph runtime.

Every regression here names the finding it closes: restart replay minting a
second reward, client-supplied ids suppressing/duplicating settlements, a
concurrency test insensitive to its mechanism, hard-coded reward amounts,
mutable "immutable" records, cross-principal balance reads, and replayed
refunds answered with 409 instead of the original receipt.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from models.referral import SettlementRecord
from services import referral_ledger
from services.model_store import JsonStore

from maistro.referral.qualification import BillingEvent, evaluate_referral_qualification

# ADR-120826-5aba "Contract evidence boundary": the accepting revision for
# #2723 declares `behavioral` in the same change as the marker. Every test in
# this suite carries one clause of the settlement behavior the ADR settles:
# accrual only on a settled, non-reversed full paid month; one credit per
# distinct referred customer under the idempotent server-generated charge_key
# (concurrent retries and restart replays included); self-referral refused
# before any store is touched; a post-vesting chargeback debits the credited
# amount, a replayed refund returns the original receipt, a different reversal
# event is refused; the amount comes from the reward policy port and no engine
# code banks it.
pytestmark = [pytest.mark.contract("behavioral")]

T0 = datetime(2026, 3, 15, 12, tzinfo=UTC)
MONTH_END = T0 + timedelta(days=30)
QUALIFIED_AT = MONTH_END


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #


def _settled(event_id: str = "p1", *, amount: int = 999, **period: datetime) -> BillingEvent:
    kwargs: dict[str, Any] = {
        "payment_id": f"pay-{event_id}",
        "amount_paid_minor": amount,
        "period_start": T0,
        "period_end": MONTH_END,
    }
    kwargs.update(period)
    return BillingEvent(
        event_id=event_id, kind="payment_settled", occurred_at=T0, currency="USD", **kwargs
    )


def _chargeback(event_id: str, at: datetime, target: str = "pay-p1") -> BillingEvent:
    return BillingEvent(
        event_id=event_id, kind="chargeback", occurred_at=at, reverses_payment_id=target
    )


def _terminated(event_id: str, at: datetime) -> BillingEvent:
    return BillingEvent(event_id=event_id, kind="membership_terminated", occurred_at=at)


QUALIFIED_EVENTS = [_settled(period_start=T0, period_end=MONTH_END)]


class _FixedPolicy:
    """Deterministic reward policy: resolves a fixed minor amount per referrer."""

    def __init__(self, minor: int = 1250, currency: str = "USD", *, yield_first: bool = False):
        self.minor, self.currency, self.yield_first = minor, currency, yield_first
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, referrer_id: str, qualification: Any) -> tuple[int, str]:
        self.calls.append((referrer_id, qualification.qualifying_event_id))
        if self.yield_first:
            await asyncio.sleep(0)
        return self.minor, self.currency


@pytest.fixture
def reward_policy(monkeypatch: pytest.MonkeyPatch) -> _FixedPolicy:
    policy = _FixedPolicy()
    monkeypatch.setattr(referral_ledger, "_reward_resolver", policy)
    return policy


class _FakePersisted:
    """Durable backend double: ``ON CONFLICT DO NOTHING`` over a dict."""

    def __init__(self, *, conflict_safe: bool = True) -> None:
        self.rows: dict[tuple[str, str], str] = {}
        self.conflict_safe = conflict_safe
        self.insert_once_calls = 0

    def put_raw(self, store_name: str, key: str, raw: str) -> None:
        self.rows[(store_name, key)] = raw

    def put_raw_if_absent(self, store_name: str, key: str, raw: str) -> bool:
        self.insert_once_calls += 1
        if (store_name, key) in self.rows:
            return False
        self.rows[(store_name, key)] = raw
        return True

    def get_raw(self, store_name: str, key: str) -> str | None:
        return self.rows.get((store_name, key))

    def list_all_raw(self, store_name: str):
        return [(k, raw) for (s, k), raw in self.rows.items() if s == store_name]

    def delete(self, store_name: str, key: str) -> None:
        self.rows.pop((store_name, key), None)


def _bind_stores(monkeypatch: pytest.MonkeyPatch, backend: Any, *, reload: bool) -> None:
    """Point the ledger at fresh store objects over ``backend`` (a 'restart')."""
    for attr, name in (
        ("settlements", "referral_settlements"),
        ("reversals", "referral_reversals"),
        ("_referee_claims", "referral_referee_claims"),
        ("_settlement_reversal", "referral_settlement_reversal_pointers"),
    ):
        store = JsonStore(name, persisted=backend)
        if reload:
            store.initialize()
        monkeypatch.setattr(referral_ledger, attr, store)


async def _settle(**overrides: Any) -> tuple[Any, bool]:
    kwargs: dict[str, Any] = {
        "referrer_id": "alice",
        "referee_id": "bob",
        "billing_events": QUALIFIED_EVENTS,
        "evaluated_at": QUALIFIED_AT,
    }
    kwargs.update(overrides)
    return await referral_ledger.settle_referral_credit(**kwargs)


# --------------------------------------------------------------------------- #
# AC1: Exactly-once settlement
# --------------------------------------------------------------------------- #


class TestExactlyOnceSettlement:
    @pytest.mark.asyncio
    async def test_single_settlement_creates_record(self, reward_policy: _FixedPolicy) -> None:
        rec, inserted = await _settle(request_id="req-1", evidence={"source": "webhook"})
        assert inserted is True
        assert rec.status == referral_ledger.SettlementStatus.SETTLED
        assert rec.credit_minor == 1250 and rec.currency == "USD"
        assert rec.charge_key == "ref-settle:5:alice:3:bob:p1"
        assert rec.qualifying_event_id == "p1"
        assert rec.month_start == T0 and rec.month_end == MONTH_END
        assert rec.request_id == "req-1"
        assert rec.evidence() == {"source": "webhook"}
        assert reward_policy.calls == [("alice", "p1")]

    @pytest.mark.asyncio
    async def test_replayed_billing_events_return_the_original_settlement(
        self, reward_policy: _FixedPolicy
    ) -> None:
        replayed = [*QUALIFIED_EVENTS, *QUALIFIED_EVENTS]  # provider replayed p1
        rec1, inserted1 = await _settle()
        rec2, inserted2 = await _settle(billing_events=replayed, request_id="later")
        assert (inserted1, inserted2) == (True, False)
        assert rec2.settlement_id == rec1.settlement_id
        assert len(referral_ledger.settlements) == 1

    @pytest.mark.asyncio
    async def test_concurrent_settlements_issue_one_reward(
        self, reward_policy: _FixedPolicy
    ) -> None:
        results = await asyncio.gather(*(_settle() for _ in range(10)))
        assert len({rec.settlement_id for rec, _ in results}) == 1
        assert sum(inserted for _, inserted in results) == 1
        assert len(referral_ledger.settlements) == 1

    @pytest.mark.asyncio
    async def test_insert_once_not_the_lock_is_the_load_bearing_mechanism(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """>1 settlement id without insert-once; exactly one with it, lock removed."""

        class _NoLock:
            async def __aenter__(self) -> _NoLock:
                return self

            async def __aexit__(self, *exc: object) -> None:
                return None

        monkeypatch.setattr(referral_ledger, "_get_lock", lambda key: _NoLock())
        monkeypatch.setattr(referral_ledger, "_reward_resolver", _FixedPolicy(yield_first=True))
        real_put = referral_ledger.settlements.put_if_absent
        data = referral_ledger.settlements._data

        # Control: a ledger that writes unconditionally mints a new identity per caller.
        monkeypatch.setattr(
            referral_ledger.settlements,
            "put_if_absent",
            lambda key, doc: (data.__setitem__(key, doc), True)[1],
        )
        racy = await asyncio.gather(*(_settle() for _ in range(10)))
        assert len({rec.settlement_id for rec, _ in racy}) > 1

        referral_ledger.reset_ledger()
        monkeypatch.setattr(referral_ledger.settlements, "put_if_absent", real_put)
        guarded = await asyncio.gather(*(_settle() for _ in range(10)))
        assert len({rec.settlement_id for rec, _ in guarded}) == 1

    @pytest.mark.asyncio
    async def test_restart_replay_returns_the_original_settlement(
        self, monkeypatch: pytest.MonkeyPatch, reward_policy: _FixedPolicy
    ) -> None:
        """Durable backend's conflict decision, not the process cache, dedupes."""
        backend = _FakePersisted()
        _bind_stores(monkeypatch, backend, reload=False)
        rec1, inserted1 = await _settle()
        assert inserted1 is True

        # Restart with a warm cache (initialize reloads rows) ...
        _bind_stores(monkeypatch, backend, reload=True)
        rec2, inserted2 = await _settle()
        assert (rec2.settlement_id, inserted2) == (rec1.settlement_id, False)

        # ... and a second process with a cold cache: only the backend decides.
        _bind_stores(monkeypatch, backend, reload=False)
        rec3, inserted3 = await _settle()
        assert (rec3.settlement_id, inserted3) == (rec1.settlement_id, False)
        rows = [raw for (store, _), raw in backend.rows.items() if store == "referral_settlements"]
        assert len(rows) == 1

    @pytest.mark.asyncio
    async def test_claim_interrupted_by_a_crash_pays_once_and_refuses_a_second_attribution(
        self, reward_policy: _FixedPolicy
    ) -> None:
        """A crash after the durable referee claim but before the settlement
        insert leaves a claim row with no settlement. The original
        attribution's replay self-heals — it finds its own claim — and pays
        exactly once; a *different* attribution for the same customer stays
        refused with nothing recorded. Fail-closed is deliberate: the
        insert-once claim cannot distinguish a crash from a concurrent
        writer, so it refuses rather than risk a second reward."""
        key = referral_ledger.charge_key_for("alice", "bob", "p1")
        assert referral_ledger._referee_claims.put_if_absent("bob", key)
        assert len(referral_ledger.settlements) == 0  # crashed before the insert

        rec, inserted = await _settle()
        assert (rec.charge_key, inserted) == (key, True)
        assert len(referral_ledger.settlements) == 1

        with pytest.raises(referral_ledger.AlreadyRewardedError):
            await _settle(referrer_id="carol")
        assert len(referral_ledger.settlements) == 1
        assert all(
            doc.get("referrer_id") == "alice" for doc in referral_ledger.settlements.values()
        )

    @pytest.mark.asyncio
    async def test_non_conflict_safe_backend_fails_closed(
        self, monkeypatch: pytest.MonkeyPatch, reward_policy: _FixedPolicy
    ) -> None:
        backend = _FakePersisted()
        backend.put_raw_if_absent = None  # type: ignore[method-assign]  a backend that cannot decide conflicts
        _bind_stores(monkeypatch, backend, reload=False)
        with pytest.raises(RuntimeError, match="conflict-safe inserts"):
            await _settle()
        assert backend.rows == {}
        assert len(referral_ledger.settlements) == 0


class TestClientInfluencedIds:
    """Slice AC3: client-influenced ids cannot suppress or duplicate a settlement."""

    @pytest.mark.asyncio
    async def test_same_qualifying_event_for_other_customers_never_suppresses_a_reward(
        self, reward_policy: _FixedPolicy
    ) -> None:
        alice_bob, _ = await _settle()
        alice_carol, _ = await _settle(referee_id="carol")
        assert alice_bob.charge_key != alice_carol.charge_key
        assert alice_bob.settlement_id != alice_carol.settlement_id
        assert len(referral_ledger.settlements) == 2

    @pytest.mark.asyncio
    async def test_request_id_is_audit_correlation_only(self, reward_policy: _FixedPolicy) -> None:
        rec1, inserted1 = await _settle(request_id="req-A")
        rec2, inserted2 = await _settle(request_id="req-B")
        assert (inserted1, inserted2) == (True, False)
        assert rec2.settlement_id == rec1.settlement_id
        assert rec2.request_id == "req-A"  # the original record is returned unchanged

    @pytest.mark.asyncio
    async def test_second_referrer_for_the_same_customer_is_refused(
        self, reward_policy: _FixedPolicy
    ) -> None:
        await _settle()
        with pytest.raises(referral_ledger.AlreadyRewardedError, match="bob"):
            await _settle(referrer_id="carol")
        assert referral_ledger.get_balance("carol").settled_count == 0

    @pytest.mark.asyncio
    async def test_one_customer_earns_once_across_distinct_qualifying_events(
        self, reward_policy: _FixedPolicy
    ) -> None:
        await _settle()
        later = [_settled("p2", period_start=MONTH_END, period_end=MONTH_END + timedelta(days=30))]
        with pytest.raises(referral_ledger.AlreadyRewardedError):
            await _settle(billing_events=later, evaluated_at=MONTH_END + timedelta(days=30))
        assert len(referral_ledger.settlements) == 1

    def test_charge_key_components_do_not_collide_on_delimiters(self) -> None:
        k1 = referral_ledger.charge_key_for("alice:team", "bob", "p1")
        k2 = referral_ledger.charge_key_for("alice", "team:bob", "p1")
        k3 = referral_ledger.charge_key_for("alice", "team", "bob:p1")
        assert len({k1, k2, k3}) == 3

    @pytest.mark.asyncio
    async def test_self_referral_is_refused_before_any_store_is_touched(
        self, reward_policy: _FixedPolicy
    ) -> None:
        with pytest.raises(referral_ledger.SelfReferralError):
            await _settle(referee_id="alice")
        assert len(referral_ledger.settlements) == 0
        assert len(referral_ledger._referee_claims) == 0
        assert reward_policy.calls == []


# --------------------------------------------------------------------------- #
# Eligibility: only full-month paid conversions (B6 contract)
# --------------------------------------------------------------------------- #


class TestEligibility:
    @pytest.mark.asyncio
    async def test_initial_payment_alone_never_qualifies(self, reward_policy: _FixedPolicy) -> None:
        with pytest.raises(referral_ledger.NotQualifiedError) as excinfo:
            await _settle(evaluated_at=MONTH_END - timedelta(seconds=1))
        assert excinfo.value.qualification.reasons == ("qualifying_month_not_complete",)
        assert len(referral_ledger.settlements) == 0

    @pytest.mark.asyncio
    async def test_revoked_qualification_is_refused(self, reward_policy: _FixedPolicy) -> None:
        events = [*QUALIFIED_EVENTS, _chargeback("cb-1", MONTH_END + timedelta(days=5))]
        with pytest.raises(referral_ledger.NotQualifiedError, match="revoked") as excinfo:
            await _settle(billing_events=events, evaluated_at=MONTH_END + timedelta(days=10))
        assert excinfo.value.qualification.month_completed is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("label", "events"),
        [
            (
                "reversed_before_completion",
                [*QUALIFIED_EVENTS, _chargeback("cb-1", T0 + timedelta(days=10))],
            ),
            ("terminated_early", [*QUALIFIED_EVENTS, _terminated("tm", T0 + timedelta(days=10))]),
            (
                "trial_only",
                [BillingEvent(event_id="t", kind="trial_started", occurred_at=T0)],
            ),
            ("fully_discounted", [_settled(amount=0)]),
        ],
    )
    async def test_ineligible_conversions_are_refused(
        self, reward_policy: _FixedPolicy, label: str, events: list[BillingEvent]
    ) -> None:
        with pytest.raises(referral_ledger.NotQualifiedError):
            await _settle(billing_events=events, evaluated_at=MONTH_END + timedelta(days=10))
        assert len(referral_ledger.settlements) == 0, label

    def test_caller_cannot_assert_a_verdict_or_tier(self) -> None:
        from routes.referrals import SettleRequest

        assert not {"conversion_tier", "qualifies", "verdict", "qualified", "tier"} & set(
            SettleRequest.model_fields
        )


# --------------------------------------------------------------------------- #
# Reward policy: no engine code computes a dollar amount (ADR-120826-5aba)
# --------------------------------------------------------------------------- #


class TestRewardPolicy:
    @pytest.mark.asyncio
    async def test_unconfigured_policy_fails_closed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(referral_ledger, "_reward_resolver", None)
        with pytest.raises(referral_ledger.RewardPolicyUnconfiguredError):
            await _settle()
        assert len(referral_ledger.settlements) == 0

    @pytest.mark.asyncio
    async def test_policy_failure_records_no_claim_so_a_corrected_attribution_can_win(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression: the durable referee claim used to precede the policy
        check, so an operator retrying with the policy wired (or a corrected
        attribution) found the customer permanently blocked with zero
        settlements — the docstring promised nothing is recorded."""
        backend = _FakePersisted()
        _bind_stores(monkeypatch, backend, reload=True)
        monkeypatch.setattr(referral_ledger, "_reward_resolver", None)
        with pytest.raises(referral_ledger.RewardPolicyUnconfiguredError):
            await _settle()
        assert len(referral_ledger._referee_claims) == 0
        assert backend.rows == {}

        monkeypatch.setattr(referral_ledger, "_reward_resolver", _FixedPolicy())
        rec, inserted = await _settle(referrer_id="carol")
        assert inserted is True
        assert rec.referrer_id == "carol"
        assert referral_ledger.get_settlements_for_referrer("carol") != []

    @pytest.mark.asyncio
    async def test_zero_credit_is_a_forfeiture_not_a_settlement(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(referral_ledger, "_reward_resolver", _FixedPolicy(minor=0))
        with pytest.raises(referral_ledger.RewardNotPayableError, match="forfeited"):
            await _settle()
        assert len(referral_ledger.settlements) == 0
        assert len(referral_ledger._referee_claims) == 0

    @pytest.mark.asyncio
    async def test_zero_credit_forfeiture_records_no_claim(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression: a forfeited (zero-credit) resolution used to leave the
        durable referee claim behind, blocking any later reward for that
        customer."""
        backend = _FakePersisted()
        _bind_stores(monkeypatch, backend, reload=True)
        monkeypatch.setattr(referral_ledger, "_reward_resolver", _FixedPolicy(minor=0))
        with pytest.raises(referral_ledger.RewardNotPayableError):
            await _settle()
        assert backend.rows == {}
        monkeypatch.setattr(referral_ledger, "_reward_resolver", _FixedPolicy())
        _rec, inserted = await _settle()
        assert inserted is True

    @pytest.mark.asyncio
    async def test_amount_comes_from_the_policy_not_from_code(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(referral_ledger, "_reward_resolver", _FixedPolicy(4321, "EUR"))
        rec, _ = await _settle()
        assert (rec.credit_minor, rec.currency) == (4321, "EUR")

    def test_no_reward_amount_is_banked_in_production_code(self) -> None:
        """No money-named assignment or keyword carries a numeric literal.

        ADR-120826-5aba / epic-2704 slice 1: reward amounts are decision-record
        territory; the ledger resolves them through the policy port only.
        """
        import models.referral as models_module

        money = ("credit", "reward", "amount", "minor", "price", "payout", "tier", "policy")
        for module in (referral_ledger, models_module):
            tree = ast.parse(Path(inspect.getsourcefile(module)).read_text(encoding="utf-8"))
            parents = {
                child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)
            }
            for node in ast.walk(tree):
                if not (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, (int, float))
                    and not isinstance(node.value, bool)
                    and node.value != 0  # zero is the empty sum, not a banked amount
                ):
                    continue
                parent = parents.get(node)
                named = ""
                if isinstance(parent, (ast.Assign, ast.AnnAssign)) and parent.value is node:
                    targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
                    named = " ".join(ast.unparse(t) for t in targets)
                elif isinstance(parent, ast.Dict) and node in parent.values:
                    named = " ".join(k.unparse() if k is not None else "" for k in parent.keys)
                elif isinstance(parent, ast.keyword) and parent.value is node:
                    named = parent.arg
                if named and any(m in named.lower() for m in money):
                    raise AssertionError(
                        f"money-named numeric literal banked in {module.__name__}: "
                        f"line {node.lineno} ({named} = {node.value!r})"
                    )
        assert not hasattr(referral_ledger, "CREDIT_POLICY")


# --------------------------------------------------------------------------- #
# Immutability
# --------------------------------------------------------------------------- #


class TestImmutability:
    @pytest.mark.asyncio
    async def test_settlement_record_is_frozen(self, reward_policy: _FixedPolicy) -> None:
        rec, _ = await _settle()
        with pytest.raises(Exception, match="frozen"):
            rec.credit_minor = 9999  # type: ignore[misc]

    @pytest.mark.asyncio
    async def test_evidence_is_a_copy_not_the_stored_mapping(
        self, reward_policy: _FixedPolicy
    ) -> None:
        caller_dict = {"paid": True}
        rec, _ = await _settle(evidence=caller_dict)
        caller_dict["paid"] = False  # the caller's dict is not the record's
        rec.evidence()["paid"] = False  # a read returns a fresh copy
        stored = referral_ledger.get_settlement(rec.charge_key)
        assert stored is not None and stored.evidence() == {"paid": True}


# --------------------------------------------------------------------------- #
# AC2: Reversal reconciliation
# --------------------------------------------------------------------------- #


class TestReversalReconciliation:
    @pytest.mark.asyncio
    async def test_reversal_debits_the_full_credited_amount(
        self, reward_policy: _FixedPolicy
    ) -> None:
        rec, _ = await _settle()
        rev, inserted = await referral_ledger.reverse_settlement(
            settlement_id=rec.settlement_id, reversal_event_id="cb-1", reason="chargeback"
        )
        assert inserted is True
        assert (rev.credit_minor, rev.currency) == (rec.credit_minor, rec.currency)
        bal = referral_ledger.get_balance("alice")
        assert (bal.total_settled_minor, bal.total_reversed_minor, bal.net_minor) == (
            1250,
            1250,
            0,
        )

    @pytest.mark.asyncio
    async def test_reversal_preserves_the_original_settlement_row(
        self, reward_policy: _FixedPolicy
    ) -> None:
        rec, _ = await _settle()
        await referral_ledger.reverse_settlement(
            settlement_id=rec.settlement_id, reversal_event_id="cb-1", reason="refund"
        )
        stored = referral_ledger.get_settlement(rec.charge_key)
        assert stored is not None
        assert stored.status == referral_ledger.SettlementStatus.REVERSED
        assert (stored.settlement_id, stored.credit_minor, stored.settled_at) == (
            rec.settlement_id,
            rec.credit_minor,
            rec.settled_at,
        )
        revs = referral_ledger.get_reversals_for_settlement(rec.settlement_id)
        assert [r.reason for r in revs] == ["refund"]

    @pytest.mark.asyncio
    async def test_replayed_reversal_event_returns_the_original_receipt(
        self, reward_policy: _FixedPolicy
    ) -> None:
        rec, _ = await _settle()
        rev1, inserted1 = await referral_ledger.reverse_settlement(
            settlement_id=rec.settlement_id, reversal_event_id="cb-1", reason="refund"
        )
        rev2, inserted2 = await referral_ledger.reverse_settlement(
            settlement_id=rec.settlement_id, reversal_event_id="cb-1", reason="refund"
        )
        assert (inserted1, inserted2) == (True, False)
        assert rev2.reversal_id == rev1.reversal_id
        assert len(referral_ledger.reversals) == 1

    @pytest.mark.asyncio
    async def test_a_different_reversal_event_is_refused(self, reward_policy: _FixedPolicy) -> None:
        rec, _ = await _settle()
        await referral_ledger.reverse_settlement(
            settlement_id=rec.settlement_id, reversal_event_id="cb-1", reason="refund"
        )
        with pytest.raises(referral_ledger.DuplicateReversalError):
            await referral_ledger.reverse_settlement(
                settlement_id=rec.settlement_id, reversal_event_id="cb-2", reason="chargeback"
            )
        assert len(referral_ledger.reversals) == 1

    @pytest.mark.asyncio
    async def test_second_reversal_event_is_refused_across_a_warm_boot(
        self, monkeypatch: pytest.MonkeyPatch, reward_policy: _FixedPolicy
    ) -> None:
        """Regression: the already-reversed decision used to scan cache-only
        ``reversals.values()``. A second store instance warm-booted over the
        same durable backend after the settlement but before the first
        reversal saw neither row, passed the scan, and appended a second
        correction — two durable debits, one settlement, a negative balance."""
        backend = _FakePersisted()
        _bind_stores(monkeypatch, backend, reload=True)
        rec, _ = await _settle()

        attrs = (
            "settlements",
            "reversals",
            "_referee_claims",
            "_settlement_reversal",
        )
        stores_a = tuple(getattr(referral_ledger, attr) for attr in attrs)

        # Worker B warm-boots now: it reads the settlement but no reversal.
        _bind_stores(monkeypatch, backend, reload=True)
        stores_b = tuple(getattr(referral_ledger, attr) for attr in attrs)
        assert len(referral_ledger.reversals) == 0

        # Worker A reverses with cb-1; only A's cache and the backend know.
        for attr, store in zip(attrs, stores_a, strict=True):
            monkeypatch.setattr(referral_ledger, attr, store)
        _rev, inserted = await referral_ledger.reverse_settlement(
            settlement_id=rec.settlement_id, reversal_event_id="cb-1", reason="refund"
        )
        assert inserted is True

        # Worker B, whose cache predates that receipt, answers a different
        # event: the durable pointer must refuse it, not double-reverse.
        for attr, store in zip(attrs, stores_b, strict=True):
            monkeypatch.setattr(referral_ledger, attr, store)
        with pytest.raises(referral_ledger.DuplicateReversalError):
            await referral_ledger.reverse_settlement(
                settlement_id=rec.settlement_id, reversal_event_id="cb-2", reason="chargeback"
            )

        # Exactly one durable debit; a cold boot reconciles the balance to zero.
        _bind_stores(monkeypatch, backend, reload=True)
        rows = [key for (store, key) in backend.rows if store == "referral_reversals"]
        assert len(rows) == 1
        bal = referral_ledger.get_balance("alice")
        assert (bal.total_settled_minor, bal.total_reversed_minor, bal.net_minor) == (
            1250,
            1250,
            0,
        )

    @pytest.mark.asyncio
    async def test_same_event_replay_completes_a_receipt_interrupted_before_write(
        self, reward_policy: _FixedPolicy
    ) -> None:
        """A crash between the pointer claim and the receipt write leaves the
        correction identity taken but no receipt row; a replay of the same
        reversal event must finish the receipt, and a different event stays
        refused — the pointer decides the identity, not the receipt row."""
        rec, _ = await _settle()
        key = referral_ledger.reversal_key_for(rec.settlement_id, "cb-1")
        assert referral_ledger._settlement_reversal.put_if_absent(rec.settlement_id, key)
        assert len(referral_ledger.reversals) == 0  # crashed before the receipt

        rev, inserted = await referral_ledger.reverse_settlement(
            settlement_id=rec.settlement_id, reversal_event_id="cb-1", reason="refund"
        )
        assert inserted is True
        assert rev.reversal_key == key
        assert len(referral_ledger.reversals) == 1
        with pytest.raises(referral_ledger.DuplicateReversalError):
            await referral_ledger.reverse_settlement(
                settlement_id=rec.settlement_id, reversal_event_id="cb-2", reason="chargeback"
            )

    @pytest.mark.asyncio
    async def test_status_reads_derive_from_the_durable_reversal_receipts(
        self, monkeypatch: pytest.MonkeyPatch, reward_policy: _FixedPolicy
    ) -> None:
        """Closeout box (b), derivation half: the receipt and the stored
        status projection are separate writes, so a crash between them must
        not leave a stale settled status *readable*. The status every read
        projection reports is derived from the durable reversal receipts —
        the same authoritative log the balance derives from — so no read can
        retain stale settled status even with no replay at all."""
        backend = _FakePersisted()
        _bind_stores(monkeypatch, backend, reload=False)
        rec, _ = await _settle()
        other, _ = await _settle(referee_id="carol", billing_events=[_settled("p2")])

        def _crashed_before_projection(charge_key: str) -> None:
            raise RuntimeError("crashed between the receipt and the status projection")

        monkeypatch.setattr(referral_ledger, "_project_reversal_status", _crashed_before_projection)
        with pytest.raises(RuntimeError, match="status projection"):
            await referral_ledger.reverse_settlement(
                settlement_id=rec.settlement_id, reversal_event_id="cb-1", reason="refund"
            )

        # Reads report the derived status: a receipt exists for `rec` only.
        stored = referral_ledger.get_settlement(rec.charge_key)
        assert stored is not None
        assert stored.status == referral_ledger.SettlementStatus.REVERSED
        by_id = referral_ledger.get_settlement_by_id(rec.settlement_id)
        assert by_id is not None
        assert by_id.status == referral_ledger.SettlementStatus.REVERSED
        statuses = {
            s.settlement_id: s.status for s in referral_ledger.get_settlements_for_referrer("alice")
        }
        assert statuses == {
            rec.settlement_id: referral_ledger.SettlementStatus.REVERSED,
            other.settlement_id: referral_ledger.SettlementStatus.SETTLED,
        }
        assert referral_ledger.get_balance("alice").net_minor == 1250

        # A cold boot reloads the receipts from the durable backend and the
        # derivation still holds — the stale stored projection never shows.
        _bind_stores(monkeypatch, backend, reload=True)
        after_boot = referral_ledger.get_settlement_by_id(rec.settlement_id)
        assert after_boot is not None
        assert after_boot.status == referral_ledger.SettlementStatus.REVERSED

    @pytest.mark.asyncio
    async def test_same_event_replay_repairs_a_projection_interrupted_after_the_receipt(
        self, monkeypatch: pytest.MonkeyPatch, reward_policy: _FixedPolicy
    ) -> None:
        """Closeout box (b), recovery half: a crash after the durable receipt
        but before the stored status projection leaves the settlement row
        stale "settled". The replay of the same reversal event — the retry a
        billing provider always sends — returns the original receipt *and*
        re-applies the interrupted projection, converging the stored row
        itself; no second correction identity is minted."""
        real_projection = referral_ledger._project_reversal_status
        crashed: list[None] = []

        def _crash_on_first_projection(charge_key: str) -> None:
            if not crashed:
                crashed.append(None)
                raise RuntimeError("crashed between the receipt and the status projection")
            real_projection(charge_key)

        monkeypatch.setattr(referral_ledger, "_project_reversal_status", _crash_on_first_projection)
        rec, _ = await _settle()
        with pytest.raises(RuntimeError, match="status projection"):
            await referral_ledger.reverse_settlement(
                settlement_id=rec.settlement_id, reversal_event_id="cb-1", reason="refund"
            )
        # The receipt is durable; only the projection write was lost.
        assert len(referral_ledger.reversals) == 1
        assert referral_ledger.settlements.get(rec.charge_key)["status"] == "settled"

        rev, inserted = await referral_ledger.reverse_settlement(
            settlement_id=rec.settlement_id, reversal_event_id="cb-1", reason="refund"
        )
        assert inserted is False
        assert rev.reversal_event_id == "cb-1"
        assert len(referral_ledger.reversals) == 1
        # The stored row itself converged — asserted against the raw store,
        # not a derived read, so the repair is what this case proves.
        assert (
            referral_ledger.settlements.get(rec.charge_key)["status"]
            == referral_ledger.SettlementStatus.REVERSED.value
        )

    @pytest.mark.asyncio
    async def test_unknown_settlement_raises(self) -> None:
        with pytest.raises(referral_ledger.SettlementNotFoundError):
            await referral_ledger.reverse_settlement(
                settlement_id="does-not-exist", reversal_event_id="cb-1", reason="refund"
            )


# --------------------------------------------------------------------------- #
# AC3: Derived balances; lifetime progression awaits D3 (#2710)
# --------------------------------------------------------------------------- #


class TestBalances:
    @pytest.mark.asyncio
    async def test_balance_is_derived_from_the_logs(self, reward_policy: _FixedPolicy) -> None:
        for i in range(3):
            await _settle(referee_id=f"cust-{i}", billing_events=[_settled(f"p{i}")])
        bal = referral_ledger.get_balance("alice")
        assert (bal.settled_count, bal.total_settled_minor, bal.net_minor) == (3, 3750, 3750)
        # Nothing but charge_key-keyed settlement rows exist; no stored balance.
        assert all(doc.get("charge_key") for doc in referral_ledger.settlements.values())

    @pytest.mark.asyncio
    async def test_reversal_changes_net_not_gross(self, reward_policy: _FixedPolicy) -> None:
        await _settle()
        rec2, _ = await _settle(referee_id="carol", billing_events=[_settled("p2")])
        await referral_ledger.reverse_settlement(
            settlement_id=rec2.settlement_id, reversal_event_id="cb-1", reason="refund"
        )
        bal = referral_ledger.get_balance("alice")
        assert (bal.total_settled_minor, bal.total_reversed_minor, bal.net_minor) == (
            2500,
            1250,
            1250,
        )

    @pytest.mark.asyncio
    async def test_balance_isolated_per_referrer(self, reward_policy: _FixedPolicy) -> None:
        await _settle()
        await _settle(referrer_id="carol", referee_id="dave", billing_events=[_settled("p2")])
        assert referral_ledger.get_balance("alice").net_minor == 1250
        assert referral_ledger.get_balance("carol").net_minor == 1250

    def test_no_lifetime_progression_is_asserted_while_d3_is_open(self) -> None:
        import models.referral as models_module

        fields = set(models_module.ReferralBalance.model_fields)
        assert not {"lifetime_credits", "tier", "lifetime_tier"} & fields


# --------------------------------------------------------------------------- #
# AC4: Provider quota ledger remains distinct
# --------------------------------------------------------------------------- #


class TestProviderQuotaSeparation:
    def test_referral_ledger_does_not_import_provider_usage(self) -> None:
        source = Path(inspect.getsourcefile(referral_ledger)).read_text(encoding="utf-8")
        imported: list[str] = []
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                imported += [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
        for name in imported:
            assert "provider_usage" not in name and "httpx" not in name, name

    @pytest.mark.asyncio
    async def test_settlement_leaves_quota_state_untouched(
        self, reward_policy: _FixedPolicy
    ) -> None:
        from services import provider_usage

        before = {k: dict(v) for k, v in provider_usage.__dict__.items() if isinstance(v, dict)}
        await _settle()
        after = {k: dict(v) for k, v in provider_usage.__dict__.items() if isinstance(v, dict)}
        assert before == after
        assert not hasattr(provider_usage, "settlements")


# --------------------------------------------------------------------------- #
# AC5: Cross-repo conformance
# --------------------------------------------------------------------------- #


CORE_ROOT = Path(evaluate_referral_qualification.__code__.co_filename).parents[1]


class TestCrossRepoConformance:
    def test_adapter_consumes_the_core_qualification_contract(self) -> None:
        # Same fold object as the B6 contract: the ledger re-derives, never trusts.
        assert referral_ledger.evaluate_referral_qualification is evaluate_referral_qualification
        assert {"charge_key", "request_id"} <= set(SettlementRecord.model_fields)  # ADR-100826-c0e1

    def test_core_graph_runtime_contains_no_settlement_logic(self) -> None:
        forbidden = ("settle_referral", "reverse_settlement", "referral_ledger", "reward_resolver")
        for path in sorted(CORE_ROOT.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    name = node.name.lower()
                    assert not any(f in name for f in forbidden), f"{path}: {node.name}"
                if isinstance(node, ast.ImportFrom) and node.module:
                    assert not node.module.startswith(("services", "routes", "hive")), path
            if path.parent.name != "referral":
                text = path.read_text(encoding="utf-8")
                assert "referral_ledger" not in text, path

    def test_core_qualification_module_is_an_evaluator_not_a_ledger(self) -> None:
        qualification_dir = CORE_ROOT / "referral"
        for path in sorted(qualification_dir.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    assert not any(
                        f in node.name.lower()
                        for f in ("settle_referral", "reverse_", "ledger", "reward")
                    ), f"{path}: {node.name}"


# --------------------------------------------------------------------------- #
# Route-level tests
# --------------------------------------------------------------------------- #


def _event_json(event_id: str = "p1") -> dict[str, Any]:
    return {
        "event_id": event_id,
        "kind": "payment_settled",
        "occurred_at": T0.isoformat(),
        "payment_id": f"pay-{event_id}",
        "period_start": T0.isoformat(),
        "period_end": MONTH_END.isoformat(),
        "amount_paid_minor": 999,
        "currency": "USD",
    }


def _settle_body(referrer: str = "alice", referee: str = "bob", **extra: Any) -> dict[str, Any]:
    return {
        "referrer_id": referrer,
        "referee_id": referee,
        "billing_events": [_event_json()],
        **extra,
    }


class TestReferralRoutes:
    """Mutations are billing.write (``test_scope_coverage.py`` proves refusal);
    reads are owner-or-operator."""

    def test_settle_endpoint(self, admin_client, reward_policy: _FixedPolicy) -> None:
        r = admin_client.post("/v1/referrals/settle", json=_settle_body(request_id="req-1"))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "settled"
        assert (body["credit_minor"], body["currency"]) == (1250, "USD")
        assert body["charge_key"] == "ref-settle:5:alice:3:bob:p1"
        assert body["is_duplicate"] is False

    def test_settle_replay_via_route(self, admin_client, reward_policy: _FixedPolicy) -> None:
        r1 = admin_client.post("/v1/referrals/settle", json=_settle_body())
        r2 = admin_client.post("/v1/referrals/settle", json=_settle_body())
        assert (r1.status_code, r2.status_code) == (200, 200)
        assert r1.json()["settlement_id"] == r2.json()["settlement_id"]
        assert (r1.json()["is_duplicate"], r2.json()["is_duplicate"]) == (False, True)

    def test_settle_unqualified_returns_409(
        self, admin_client, reward_policy: _FixedPolicy
    ) -> None:
        # The route evaluates as-of now: a month that has not elapsed yet.
        started = datetime.now(UTC) - timedelta(days=1)
        body = _settle_body()
        body["billing_events"][0].update(
            {
                "occurred_at": started.isoformat(),
                "period_start": started.isoformat(),
                "period_end": (started + timedelta(days=30)).isoformat(),
            }
        )
        r = admin_client.post("/v1/referrals/settle", json=body)
        assert r.status_code == 409
        assert "not qualified" in r.json()["detail"]

    def test_settle_self_referral_returns_422(
        self, admin_client, reward_policy: _FixedPolicy
    ) -> None:
        r = admin_client.post("/v1/referrals/settle", json=_settle_body(referee="alice"))
        assert r.status_code == 422

    def test_settle_with_naive_datetime_returns_422(
        self, admin_client, reward_policy: _FixedPolicy
    ) -> None:
        body = _settle_body()
        body["billing_events"][0]["occurred_at"] = "2026-03-15T12:00:00"  # no timezone
        r = admin_client.post("/v1/referrals/settle", json=body)
        assert r.status_code == 422

    def test_settle_without_reward_policy_returns_503(
        self, admin_client, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(referral_ledger, "_reward_resolver", None)
        r = admin_client.post("/v1/referrals/settle", json=_settle_body())
        assert r.status_code == 503
        assert len(referral_ledger.settlements) == 0

    def test_reverse_endpoint_and_replay(self, admin_client, reward_policy: _FixedPolicy) -> None:
        settlement_id = admin_client.post("/v1/referrals/settle", json=_settle_body()).json()[
            "settlement_id"
        ]
        body = {"settlement_id": settlement_id, "reversal_event_id": "cb-1", "reason": "refund"}
        r1 = admin_client.post("/v1/referrals/reverse", json=body)
        r2 = admin_client.post("/v1/referrals/reverse", json=body)
        assert (r1.status_code, r2.status_code) == (200, 200)
        assert r1.json()["reversal_id"] == r2.json()["reversal_id"]
        assert (r1.json()["is_duplicate"], r2.json()["is_duplicate"]) == (False, True)
        assert r1.json()["credit_minor"] == 1250

    def test_reverse_with_a_second_event_returns_409(
        self, admin_client, reward_policy: _FixedPolicy
    ) -> None:
        settlement_id = admin_client.post("/v1/referrals/settle", json=_settle_body()).json()[
            "settlement_id"
        ]
        admin_client.post(
            "/v1/referrals/reverse",
            json={"settlement_id": settlement_id, "reversal_event_id": "cb-1", "reason": "refund"},
        )
        r = admin_client.post(
            "/v1/referrals/reverse",
            json={
                "settlement_id": settlement_id,
                "reversal_event_id": "cb-2",
                "reason": "chargeback",
            },
        )
        assert r.status_code == 409

    def test_reverse_unknown_settlement_returns_404(self, admin_client) -> None:
        r = admin_client.post(
            "/v1/referrals/reverse",
            json={"settlement_id": "nope", "reversal_event_id": "cb-1", "reason": "refund"},
        )
        assert r.status_code == 404

    def test_owner_reads_own_balance_and_history(
        self, authed_client, admin_client, reward_policy: _FixedPolicy
    ) -> None:
        # The zero-permission session is principal "user" (conftest).
        admin_client.post("/v1/referrals/settle", json=_settle_body(referrer="user"))
        bal = authed_client.get("/v1/referrals/balance/user")
        hist = authed_client.get("/v1/referrals/settlements/user")
        assert (bal.status_code, hist.status_code) == (200, 200)
        assert bal.json()["net_minor"] == 1250
        assert [s["referee_id"] for s in hist.json()["settlements"]] == ["bob"]

    def test_other_principals_balance_is_forbidden(
        self, authed_client, admin_client, reward_policy: _FixedPolicy
    ) -> None:
        admin_client.post("/v1/referrals/settle", json=_settle_body(referrer="alice"))
        assert authed_client.get("/v1/referrals/balance/alice").status_code == 403
        assert authed_client.get("/v1/referrals/settlements/alice").status_code == 403

    def test_operator_reads_any_balance(self, admin_client, reward_policy: _FixedPolicy) -> None:
        admin_client.post("/v1/referrals/settle", json=_settle_body(referrer="alice"))
        assert admin_client.get("/v1/referrals/balance/alice").status_code == 200
        assert admin_client.get("/v1/referrals/settlements/alice").status_code == 200

    def test_empty_owner_balance(self, authed_client) -> None:
        r = authed_client.get("/v1/referrals/balance/user")
        assert r.status_code == 200
        assert r.json()["net_minor"] == 0 and r.json()["settled_count"] == 0
