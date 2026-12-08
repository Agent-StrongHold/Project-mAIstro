"""Tests for the authoritative referral credit settlement ledger (#2723).

Acceptance criteria:
    AC1: Concurrent retries / replayed billing events issue one reward.
    AC2: Refund / chargeback reversal reconciles.
    AC3: Balances and lifetime progression follow ratified policy.
    AC4: Provider quota ledger remains distinct.
    AC5: Cross-repo conformance — commercial logic outside core graph runtime.
"""

from __future__ import annotations

import asyncio

import pytest
from models.referral import ReferralConversionTier, SettlementStatus
from services import referral_ledger

# --------------------------------------------------------------------------- #
# AC1: Exactly-once settlement — concurrent retries issue one reward
# --------------------------------------------------------------------------- #


class TestExactlyOnceSettlement:
    """Concurrent retries and replayed billing events collapse to one reward."""

    @pytest.mark.asyncio
    async def test_single_settlement_creates_record(self) -> None:
        rec = await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-001",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        assert rec.status == SettlementStatus.SETTLED
        assert (
            rec.credit_amount
            == referral_ledger.CREDIT_POLICY[ReferralConversionTier.FULL_MONTH_PAID]
        )
        assert rec.idempotency_key == "ref-settle:5:alice:evt-001"
        assert rec.referrer_id == "alice"
        assert rec.referee_id == "bob"
        assert rec.settled_at is not None

    @pytest.mark.asyncio
    async def test_duplicate_settlement_returns_same_record(self) -> None:
        """Replaying the same billing event returns the existing record."""
        rec1 = await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-001",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        rec2 = await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-001",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        assert rec1.settlement_id == rec2.settlement_id
        assert rec1.credit_amount == rec2.credit_amount
        # Only one record in the store.
        assert len(referral_ledger.settlements) == 1

    @pytest.mark.asyncio
    async def test_concurrent_settlements_issue_one_reward(self) -> None:
        """10 concurrent calls with the same key settle exactly once."""
        results = await asyncio.gather(
            *(
                referral_ledger.settle_referral_credit(
                    referrer_id="alice",
                    referee_id="bob",
                    conversion_event_id="evt-concurrent",
                    conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
                )
                for _ in range(10)
            )
        )
        # All return the same settlement_id.
        ids = {r.settlement_id for r in results}
        assert len(ids) == 1
        # Exactly one record stored.
        assert len(referral_ledger.settlements) == 1

    @pytest.mark.asyncio
    async def test_different_events_settle_independently(self) -> None:
        """Different conversion_event_ids produce distinct settlements."""
        rec1 = await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-a",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        rec2 = await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="carol",
            conversion_event_id="evt-b",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        assert rec1.settlement_id != rec2.settlement_id
        assert len(referral_ledger.settlements) == 2

    @pytest.mark.asyncio
    async def test_same_event_different_referrers_settle_independently(self) -> None:
        """Same event ID but different referrers = distinct idempotency keys."""
        rec1 = await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="dave",
            conversion_event_id="evt-shared",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        rec2 = await referral_ledger.settle_referral_credit(
            referrer_id="bob",
            referee_id="dave",
            conversion_event_id="evt-shared",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        assert rec1.settlement_id != rec2.settlement_id
        assert rec1.idempotency_key != rec2.idempotency_key

    @pytest.mark.asyncio
    async def test_idempotency_key_survives_delimiter_in_identifiers(self) -> None:
        """Distinct pairs that join to the same naive string stay distinct.

        Regression for the delimiter-collision review finding: the key is
        length-prefixed, so ``('alice:team', 'evt-1')`` and
        ``('alice', 'team:evt-1')`` produce different keys and independent
        settlements instead of the second pair silently receiving the
        first pair's settlement record.
        """
        rec1 = await referral_ledger.settle_referral_credit(
            referrer_id="alice:team",
            referee_id="bob",
            conversion_event_id="evt-1",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        rec2 = await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="carol",
            conversion_event_id="team:evt-1",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        assert rec1.idempotency_key == "ref-settle:10:alice:team:evt-1"
        assert rec2.idempotency_key == "ref-settle:5:alice:team:evt-1"
        assert rec1.idempotency_key != rec2.idempotency_key
        assert rec1.referrer_id == "alice:team"
        assert rec2.referrer_id == "alice"
        assert len(referral_ledger.settlements) == 2
        assert referral_ledger.get_balance("alice").settled_count == 1
        assert referral_ledger.get_balance("alice:team").settled_count == 1


# --------------------------------------------------------------------------- #
# AC2: Refund / chargeback reversal reconciles
# --------------------------------------------------------------------------- #


class TestReversalReconciliation:
    """Refund/chargeback creates a reversal; original settlement is preserved."""

    @pytest.mark.asyncio
    async def test_reversal_debits_balance(self) -> None:
        rec = await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-rev",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        rev = await referral_ledger.reverse_settlement(
            settlement_id=rec.settlement_id,
            reason="refund",
        )
        assert rev.credit_amount == rec.credit_amount
        assert rev.referrer_id == "alice"

        bal = referral_ledger.get_balance("alice")
        assert bal.total_reversed == rec.credit_amount
        assert bal.net_balance == 0.0

    @pytest.mark.asyncio
    async def test_reversal_preserves_original_settlement(self) -> None:
        """The settlement row stays in the log; reversal is append-only."""
        rec = await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-audit",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        await referral_ledger.reverse_settlement(
            settlement_id=rec.settlement_id,
            reason="chargeback",
        )
        # Settlement still exists.
        stored = referral_ledger.get_settlement(rec.idempotency_key)
        assert stored is not None
        assert stored.status == SettlementStatus.REVERSED
        # Reversal is a separate record.
        revs = referral_ledger.get_reversals_for_settlement(rec.settlement_id)
        assert len(revs) == 1
        assert revs[0].reason == "chargeback"

    @pytest.mark.asyncio
    async def test_double_reversal_raises(self) -> None:
        """Reversing an already-reversed settlement is rejected."""
        rec = await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-dbl",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        await referral_ledger.reverse_settlement(
            settlement_id=rec.settlement_id,
            reason="refund",
        )
        with pytest.raises(ValueError, match="already fully reversed"):
            await referral_ledger.reverse_settlement(
                settlement_id=rec.settlement_id,
                reason="chargeback",
            )

    @pytest.mark.asyncio
    async def test_reversal_nonexistent_settlement_raises(self) -> None:
        with pytest.raises(KeyError, match="not found"):
            await referral_ledger.reverse_settlement(
                settlement_id="nonexistent-id",
                reason="fraud",
            )


# --------------------------------------------------------------------------- #
# AC3: Balances and lifetime progression follow ratified policy
# --------------------------------------------------------------------------- #


class TestBalanceProgression:
    """Derived balances are computed from settlement + reversal logs."""

    @pytest.mark.asyncio
    async def test_empty_balance(self) -> None:
        bal = referral_ledger.get_balance("nobody")
        assert bal.net_balance == 0.0
        assert bal.settled_count == 0
        assert bal.lifetime_credits == 0.0

    @pytest.mark.asyncio
    async def test_balance_increments_with_settlements(self) -> None:
        expected_credit = referral_ledger.CREDIT_POLICY[ReferralConversionTier.FULL_MONTH_PAID]
        for i in range(3):
            await referral_ledger.settle_referral_credit(
                referrer_id="alice",
                referee_id=f"user-{i}",
                conversion_event_id=f"evt-{i}",
                conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
            )
        bal = referral_ledger.get_balance("alice")
        assert bal.settled_count == 3
        assert bal.total_settled == 3 * expected_credit
        assert bal.net_balance == 3 * expected_credit
        assert bal.lifetime_credits == 3 * expected_credit

    @pytest.mark.asyncio
    async def test_lifetime_credits_never_decrease_on_reversal(self) -> None:
        """Lifetime credits are cumulative settled; reversals affect net only."""
        rec = await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-life",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="carol",
            conversion_event_id="evt-life2",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        bal_before = referral_ledger.get_balance("alice")
        assert bal_before.lifetime_credits == 2 * rec.credit_amount

        await referral_ledger.reverse_settlement(
            settlement_id=rec.settlement_id,
            reason="refund",
        )
        bal_after = referral_ledger.get_balance("alice")
        # lifetime_credits stays at 2x (cumulative settled, never decreases).
        assert bal_after.lifetime_credits == 2 * rec.credit_amount
        # But net_balance reflects the reversal.
        assert bal_after.net_balance == rec.credit_amount
        assert bal_after.reversed_count == 1

    @pytest.mark.asyncio
    async def test_balance_isolated_per_referrer(self) -> None:
        """One referrer's settlements don't affect another's balance."""
        await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-alice",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        await referral_ledger.settle_referral_credit(
            referrer_id="carol",
            referee_id="dave",
            conversion_event_id="evt-carol",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        bal_alice = referral_ledger.get_balance("alice")
        bal_carol = referral_ledger.get_balance("carol")
        assert bal_alice.settled_count == 1
        assert bal_carol.settled_count == 1
        # Neither balance sees the other's credit.
        credit = referral_ledger.CREDIT_POLICY[ReferralConversionTier.FULL_MONTH_PAID]
        assert bal_alice.net_balance == credit
        assert bal_carol.net_balance == credit


# --------------------------------------------------------------------------- #
# AC4: Provider quota ledger remains distinct
# --------------------------------------------------------------------------- #


class TestProviderQuotaSeparation:
    """The referral ledger never touches the provider quota / spend panel."""

    @pytest.mark.asyncio
    async def test_referral_ledger_does_not_import_provider_usage(self) -> None:
        """referral_ledger module has no import dependency on provider_usage."""
        import ast

        import services.referral_ledger as rl

        # Parse the module AST and verify no import statement references
        # provider_usage or httpx (LiteLLM proxy client). Docstring mentions
        # are fine — the constraint is on the dependency graph, not prose.
        source_file = rl.__file__
        assert source_file is not None
        with open(source_file) as f:
            source = f.read()
        tree = ast.parse(source)
        imported_names: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_names.append(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_names.append(node.module)
        for name in imported_names:
            assert "provider_usage" not in name, f"referral_ledger imports provider_usage: {name}"
            assert "httpx" not in name, f"referral_ledger imports httpx: {name}"

    @pytest.mark.asyncio
    async def test_settlement_does_not_modify_quota_stores(self) -> None:
        """Settling a referral credit leaves provider/quota state untouched."""
        from services import provider_usage

        # Provider panel has its own state path (HTTP calls to LiteLLM).
        # Verify no shared mutable state between the two modules.
        before_keys = set(referral_ledger.settlements.keys())
        await referral_ledger.settle_referral_credit(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-quota-check",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        # Provider panel function still works independently (no side effects).
        # We just verify the referral settlement went to the referral store.
        after_keys = set(referral_ledger.settlements.keys())
        assert len(after_keys - before_keys) == 1
        # provider_usage has no concept of referral settlements.
        assert not hasattr(provider_usage, "settlements")
        assert not hasattr(provider_usage, "referral")


# --------------------------------------------------------------------------- #
# AC5: Cross-repo conformance — commercial logic outside core graph runtime
# --------------------------------------------------------------------------- #


class TestCrossRepoConformance:
    """Commercial referral logic must not live in core graph runtime."""

    def test_no_referral_code_in_maistro_core(self) -> None:
        """maistro-core has no referral settlement logic."""
        import maistro

        core_path = maistro.__path__[0]
        # No referral module should exist in the core package.
        import os

        for root, _dirs, files in os.walk(core_path):
            for fname in files:
                if fname == "__pycache__":
                    continue
                fpath = os.path.join(root, fname)
                if fname.endswith(".py"):
                    with open(fpath) as f:
                        content = f.read()
                    # Core may mention "referral" in comments but must not
                    # define settlement or credit-award logic.
                    assert "settle_referral_credit" not in content, (
                        f"referral settlement logic found in core: {fpath}"
                    )
                    assert "referral_ledger" not in content, (
                        f"referral_ledger import found in core: {fpath}"
                    )

    def test_settlement_module_is_in_hive_conductor(self) -> None:
        """The settlement service lives in hive-conductor, not maistro-core."""
        import services.referral_ledger as rl

        assert "hive-conductor" in rl.__file__ or "packages" in rl.__file__


# --------------------------------------------------------------------------- #
# Route-level tests (via TestClient)
# --------------------------------------------------------------------------- #


class TestReferralRoutes:
    """HTTP endpoints for the referral settlement API.

    Settlement and reversal are the authoritative commercial mutations, so
    they carry the ``billing.write`` scope (``PROTECTED_OPS``): positive-path
    tests drive them as the admin/billing operator (``admin_client``) and
    ``tests/test_scope_coverage.py`` proves a zero-permission daily account
    is refused. The balance and settlement-history GETs are
    authenticated-only reads, exercised with ``authed_client``.
    """

    def test_settle_endpoint(self, admin_client) -> None:
        r = admin_client.post(
            "/v1/referrals/settle",
            json={
                "referrer_id": "alice",
                "referee_id": "bob",
                "conversion_event_id": "evt-route-1",
                "conversion_tier": "full_month_paid",
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "settled"
        assert body["credit_amount"] > 0
        assert body["is_duplicate"] is False

    def test_settle_idempotent_via_route(self, admin_client) -> None:
        payload = {
            "referrer_id": "alice",
            "referee_id": "bob",
            "conversion_event_id": "evt-route-dup",
            "conversion_tier": "full_month_paid",
        }
        r1 = admin_client.post("/v1/referrals/settle", json=payload)
        r2 = admin_client.post("/v1/referrals/settle", json=payload)
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r1.json()["settlement_id"] == r2.json()["settlement_id"]
        assert r2.json()["is_duplicate"] is True

    def test_reverse_endpoint(self, admin_client) -> None:
        settle_r = admin_client.post(
            "/v1/referrals/settle",
            json={
                "referrer_id": "alice",
                "referee_id": "bob",
                "conversion_event_id": "evt-rev-route",
                "conversion_tier": "full_month_paid",
            },
        )
        settlement_id = settle_r.json()["settlement_id"]

        rev_r = admin_client.post(
            "/v1/referrals/reverse",
            json={
                "settlement_id": settlement_id,
                "reason": "refund",
            },
        )
        assert rev_r.status_code == 200
        assert rev_r.json()["reason"] == "refund"

    def test_reverse_nonexistent_returns_404(self, admin_client) -> None:
        r = admin_client.post(
            "/v1/referrals/reverse",
            json={
                "settlement_id": "does-not-exist",
                "reason": "refund",
            },
        )
        assert r.status_code == 404

    def test_balance_endpoint(self, authed_client, admin_client) -> None:
        # Settle two credits first (billing operator writes the ledger).
        for i in range(2):
            admin_client.post(
                "/v1/referrals/settle",
                json={
                    "referrer_id": "bal-user",
                    "referee_id": f"ref-{i}",
                    "conversion_event_id": f"evt-bal-{i}",
                    "conversion_tier": "full_month_paid",
                },
            )
        r = authed_client.get("/v1/referrals/balance/bal-user")
        assert r.status_code == 200
        body = r.json()
        assert body["settled_count"] == 2
        assert body["net_balance"] > 0
        assert body["lifetime_credits"] == body["total_settled"]

    def test_balance_empty_user(self, authed_client) -> None:
        r = authed_client.get("/v1/referrals/balance/nobody")
        assert r.status_code == 200
        body = r.json()
        assert body["net_balance"] == 0.0
        assert body["settled_count"] == 0

    def test_settlements_list_endpoint(self, authed_client, admin_client) -> None:
        admin_client.post(
            "/v1/referrals/settle",
            json={
                "referrer_id": "list-user",
                "referee_id": "ref-1",
                "conversion_event_id": "evt-list-1",
                "conversion_tier": "full_month_paid",
            },
        )
        r = authed_client.get("/v1/referrals/settlements/list-user")
        assert r.status_code == 200
        body = r.json()
        assert len(body["settlements"]) == 1
        assert body["settlements"][0]["conversion_event_id"] == "evt-list-1"


# --------------------------------------------------------------------------- #
# Attribution tests
# --------------------------------------------------------------------------- #


class TestAttribution:
    def test_record_attribution_is_idempotent(self) -> None:
        attr1 = referral_ledger.record_attribution(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-attr-1",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        attr2 = referral_ledger.record_attribution(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-attr-1",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        assert attr1.attribution_id == attr2.attribution_id
        assert len(referral_ledger.attributions) == 1

    def test_different_events_create_separate_attributions(self) -> None:
        attr1 = referral_ledger.record_attribution(
            referrer_id="alice",
            referee_id="bob",
            conversion_event_id="evt-attr-a",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        attr2 = referral_ledger.record_attribution(
            referrer_id="alice",
            referee_id="carol",
            conversion_event_id="evt-attr-b",
            conversion_tier=ReferralConversionTier.FULL_MONTH_PAID,
        )
        assert attr1.attribution_id != attr2.attribution_id
        assert len(referral_ledger.attributions) == 2
