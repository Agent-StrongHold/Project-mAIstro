"""Acceptance evidence for trial & promotional entitlement policies (#2715).

One test per acceptance-criterion face:

- idempotent allocation and expiry,
- concurrent signup / retry cannot duplicate a trial (see the concurrency
  module for the OS-process race),
- authorization enforced independently of allocation bookkeeping,
- paid upgrade and cancellation lifecycle, positive and negative.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from maistro.quota.entitlements import (
    ElevatedLimit,
    EntitlementDecision,
    EntitlementEvidenceConflict,
    EntitlementGrant,
    EntitlementPolicy,
    budgets_for_grant,
)
from maistro.quota.invocation_quota import QuotaEstimate, QuotaEvidenceConflict
from maistro.quota.sqlite_entitlements import SqliteEntitlementStore
from maistro.quota.sqlite_invocation_quota import SqliteInvocationQuota

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("unit")]


class TickClock:
    """An explicit clock the tests advance: expiry is behavior, not latency."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += seconds


def trial_policy(**overrides: Any) -> EntitlementPolicy:
    fields: dict[str, Any] = {
        "policy_id": "trial-d1",
        "kind": "trial",
        "term_seconds": 14 * 86_400,
        "credits_microchips": 5_000_000,
        "elevated_limits": (ElevatedLimit(unit="tokens", limit=1_000_000),),
        "source_decision": "decision:D1-ratified",
    }
    fields.update(overrides)
    return EntitlementPolicy(**fields)


@pytest_asyncio.fixture
async def store(tmp_path: Path, clock: TickClock) -> SqliteEntitlementStore:
    result = SqliteEntitlementStore(tmp_path / "entitlements.sqlite", clock=clock)
    await result.ensure_schema()
    return result


@pytest.fixture
def clock() -> TickClock:
    return TickClock()


@pytest_asyncio.fixture
async def ratified(store: SqliteEntitlementStore) -> EntitlementPolicy:
    policy = trial_policy()
    await store.register_policy(policy)
    return policy


async def allocate(
    store: SqliteEntitlementStore, subject: str, key: str, policy_id: str = "trial-d1"
) -> Any:
    return await store.allocate(subject, policy_id=policy_id, allocation_key=key)


async def test_retrying_the_same_signup_returns_the_original_grant(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    first = await allocate(store, "acct-1", "signup:acct-1:attempt-1")
    assert first.created is True
    assert first.grant.policy_id == ratified.policy_id
    retried = await allocate(store, "acct-1", "signup:acct-1:attempt-1")
    assert retried.created is False
    assert retried.grant == first.grant
    assert first.grant.grant_id == retried.grant.grant_id
    assert len(await store.grants_for("acct-1")) == 1


async def test_a_concurrent_signup_under_a_different_key_hits_one_trial(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    first = await allocate(store, "acct-1", "signup:acct-1:attempt-1")
    second = await allocate(store, "acct-1", "signup:acct-1:attempt-2")
    assert first.created is True
    assert second.created is False
    assert second.grant.grant_id == first.grant.grant_id
    assert second.grant.allocation_key == "signup:acct-1:attempt-1"


async def test_a_new_policy_version_cannot_rearm_a_spent_trial(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    """One trial per subject, ever — even under a newly ratified policy."""
    await store.register_policy(trial_policy(policy_id="trial-d1-v2", term_seconds=30 * 86_400))
    original = await allocate(store, "acct-1", "signup:acct-1:v1")
    rearme = await allocate(store, "acct-1", "signup:acct-1:v2", policy_id="trial-d1-v2")
    assert rearme.created is False
    assert rearme.grant.grant_id == original.grant.grant_id
    assert rearme.grant.policy_id == ratified.policy_id


async def test_promotional_campaigns_are_idempotent_per_key_and_distinct_per_campaign(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    promo = trial_policy(
        policy_id="promo-spring",
        kind="promotional",
        term_seconds=7 * 86_400,
        credits_microchips=1_000_000,
        elevated_limits=(),
    )
    await store.register_policy(promo)
    first = await allocate(store, "acct-1", "promo:spring:acct-1", policy_id="promo-spring")
    replay = await allocate(store, "acct-1", "promo:spring:acct-1", policy_id="promo-spring")
    second_campaign = await allocate(
        store, "acct-1", "promo:summer:acct-1", policy_id="promo-spring"
    )
    assert first.created is True and replay.created is False
    assert replay.grant == first.grant
    assert second_campaign.created is True
    assert second_campaign.grant.grant_id != first.grant.grant_id
    assert len(await store.grants_for("acct-1")) == 2


async def test_expiry_bites_at_read_time_even_if_no_sweeper_ever_ran(
    store: SqliteEntitlementStore, clock: TickClock, ratified: EntitlementPolicy
) -> None:
    await allocate(store, "acct-1", "signup:acct-1")
    decision = await store.authorize("acct-1")
    assert decision.allowed is True
    clock.advance(14 * 86_400 + 1)
    # No expire_due call: authorization must not depend on the sweeper.
    expired = await store.authorize("acct-1")
    assert expired.allowed is False
    assert "expired" in expired.reason


async def test_expire_due_is_bookkeeping_that_never_resurrects_or_extends(
    store: SqliteEntitlementStore, clock: TickClock, ratified: EntitlementPolicy
) -> None:
    receipt = await allocate(store, "acct-1", "signup:acct-1")
    clock.advance(14 * 86_400 + 1)
    first_pass = await store.expire_due()
    assert [grant.grant_id for grant in first_pass] == [receipt.grant.grant_id]
    second_pass = await store.expire_due()
    assert second_pass == ()
    rows = await store.grants_for("acct-1")
    assert rows[0].state == "expired"
    # Rewinding the clock INTO the original window must not make the expired
    # grant live again: the terminal state denies authorization even where
    # the timestamp check alone would still honor the grant (rewinding to
    # before ``starts_at`` would only exercise the timestamp check).
    clock.advance(-(86_400 + 1))
    decision = await store.authorize("acct-1")
    assert decision.allowed is False
    assert decision.evaluated_at < rows[0].expires_at
    assert decision.evaluated_at >= rows[0].starts_at
    assert "expired" in decision.reason


def test_an_expired_state_is_terminal_even_inside_its_original_window() -> None:
    """``live_at`` treats a sweeper-decided ``expired`` state as terminal.

    Regression guard: a clock that moves back into a grant's original window
    after ``expire_due`` stamped it must not resurrect the grant — deny by
    the terminal state, not only by the timestamp comparison.
    """
    fields: dict[str, Any] = {
        "grant_id": "grant-x",
        "subject_id": "acct-1",
        "policy_id": "trial-d1",
        "kind": "trial",
        "state": "allocated",
        "allocation_key": "signup:acct-1",
        "starts_at": 1_000,
        "expires_at": 1_100,
        "credits_microchips": 0,
        "elevated_limits": (),
        "source_decision": "decision:D1",
    }
    # Control: the identical facts are live inside the window while allocated.
    assert EntitlementGrant(**fields).live_at(1_050) is True
    # Sweeper stamped ``expired``; a clock rewound to mid-window denies.
    expired = EntitlementGrant(**{**fields, "state": "expired"})
    assert expired.live_at(1_050) is False
    assert expired.live_at(1_099) is False
    assert expired.live_at(1_100) is False
    # The other terminal states never revive inside the window either.
    assert EntitlementGrant(**{**fields, "state": "superseded"}).live_at(1_050) is False
    assert EntitlementGrant(**{**fields, "state": "cancelled"}).live_at(1_050) is False


async def test_a_second_upgrade_in_the_same_integer_second_reports_only_the_grants_it_ended(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    """A lifecycle result identifies grants by identity, not by timestamp.

    Two transitions inside one integer second share a ``decided_at``, so a
    readback keyed on that stamp would report the first operation's leaves
    as part of the second. The readback selects the grant IDs captured
    before the update, so each result names exactly what its own call ended.
    """
    trial = await allocate(store, "acct-1", "signup:acct-1")
    first = await store.apply_paid_upgrade("acct-1", plan_id="plan:pro-monthly")
    assert [grant.grant_id for grant in first] == [trial.grant.grant_id]
    # A fresh promotional campaign lands in the same integer second, then a
    # second upgrade under a different plan.
    promo = trial_policy(policy_id="promo-same-second", kind="promotional", term_seconds=60)
    await store.register_policy(promo)
    campaign = await allocate(
        store, "acct-1", "promo:same-second:acct-1", policy_id="promo-same-second"
    )
    assert campaign.created is True
    second = await store.apply_paid_upgrade("acct-1", plan_id="plan:enterprise")
    assert [grant.grant_id for grant in second] == [campaign.grant.grant_id]
    assert second[0].state == "superseded"
    assert second[0].superseded_by == "plan:enterprise"
    # The trial keeps its original plan: the second upgrade never re-stamped it.
    rows = {grant.grant_id: grant for grant in await store.grants_for("acct-1")}
    assert rows[trial.grant.grant_id].state == "superseded"
    assert rows[trial.grant.grant_id].superseded_by == "plan:pro-monthly"


async def test_a_second_cancellation_in_the_same_integer_second_reports_only_the_grants_it_ended(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    """The cancellation readback names exactly the grants this call cancelled."""
    trial = await allocate(store, "acct-1", "signup:acct-1")
    promo = trial_policy(policy_id="promo-cancel-second", kind="promotional", term_seconds=60)
    await store.register_policy(promo)
    campaign = await allocate(
        store, "acct-1", "promo:cancel-second:acct-1", policy_id="promo-cancel-second"
    )
    first = await store.apply_cancellation("acct-1")
    assert {grant.grant_id for grant in first} == {
        trial.grant.grant_id,
        campaign.grant.grant_id,
    }
    # Another campaign lands in the same integer second; the second
    # cancellation must report only the grant it ended itself.
    later = trial_policy(policy_id="promo-later-second", kind="promotional", term_seconds=60)
    await store.register_policy(later)
    replay = await allocate(
        store, "acct-1", "promo:later-second:acct-1", policy_id="promo-later-second"
    )
    assert replay.created is True
    second = await store.apply_cancellation("acct-1")
    assert [grant.grant_id for grant in second] == [replay.grant.grant_id]
    assert second[0].state == "cancelled"


async def test_an_expiring_promotional_grant_does_not_shield_the_window(
    store: SqliteEntitlementStore, clock: TickClock, ratified: EntitlementPolicy
) -> None:
    promo = trial_policy(policy_id="promo-flash", kind="promotional", term_seconds=60)
    await store.register_policy(promo)
    await allocate(store, "acct-1", "promo:flash:acct-1", policy_id="promo-flash")
    clock.advance(61)
    decision = await store.authorize("acct-1")
    assert decision.allowed is False
    assert decision.credits_microchips == 0


async def test_authorization_reports_the_ratified_receipt_while_live(
    store: SqliteEntitlementStore, clock: TickClock, ratified: EntitlementPolicy
) -> None:
    receipt = await allocate(store, "acct-1", "signup:acct-1")
    decision: EntitlementDecision = await store.authorize("acct-1")
    assert decision.allowed is True
    assert decision.reason == ""
    assert [grant.grant_id for grant in decision.active_grants] == [receipt.grant.grant_id]
    assert decision.credits_microchips == ratified.credits_microchips
    assert decision.evaluated_at == int(clock.now)


async def test_never_enrolled_subjects_are_denied_with_an_honest_reason(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    decision = await store.authorize("stranger")
    assert decision.allowed is False
    assert decision.reason == "no entitlement allocated"
    assert decision.credits_microchips == 0


async def test_paid_upgrade_supersedes_the_trial_and_authorization_agrees(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    receipt = await allocate(store, "acct-1", "signup:acct-1")
    ended = await store.apply_paid_upgrade("acct-1", plan_id="plan:pro-monthly")
    assert [grant.grant_id for grant in ended] == [receipt.grant.grant_id]
    assert ended[0].state == "superseded"
    assert ended[0].superseded_by == "plan:pro-monthly"
    decision = await store.authorize("acct-1")
    assert decision.allowed is False
    assert "superseded" in decision.reason


async def test_paid_upgrade_is_idempotent_and_never_restamps(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    await allocate(store, "acct-1", "signup:acct-1")
    first = await store.apply_paid_upgrade("acct-1", plan_id="plan:pro-monthly")
    again = await store.apply_paid_upgrade("acct-1", plan_id="plan:pro-monthly")
    other_plan = await store.apply_paid_upgrade("acct-1", plan_id="plan:enterprise")
    assert len(first) == 1 and again == () and other_plan == ()
    rows = await store.grants_for("acct-1")
    assert rows[0].superseded_by == "plan:pro-monthly"


async def test_cancellation_terminates_every_living_grant(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    promo = trial_policy(policy_id="promo-x", kind="promotional", term_seconds=60)
    await store.register_policy(promo)
    await allocate(store, "acct-1", "signup:acct-1")
    await allocate(store, "acct-1", "promo:x:acct-1", policy_id="promo-x")
    ended = await store.apply_cancellation("acct-1")
    assert len(ended) == 2
    decision = await store.authorize("acct-1")
    assert decision.allowed is False
    assert "cancelled" in decision.reason


async def test_cancellation_is_idempotent_and_never_rearms_a_trial(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    await allocate(store, "acct-1", "signup:acct-1")
    assert len(await store.apply_cancellation("acct-1")) == 1
    assert await store.apply_cancellation("acct-1") == ()
    # A post-cancellation signup must not mint a fresh trial.
    again = await allocate(store, "acct-1", "signup:acct-1:after-cancel")
    assert again.created is False
    assert again.grant.state == "cancelled"
    assert (await store.authorize("acct-1")).allowed is False


async def test_cancellation_after_a_paid_upgrade_still_denies(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    await allocate(store, "acct-1", "signup:acct-1")
    await store.apply_paid_upgrade("acct-1", plan_id="plan:pro-monthly")
    ended = await store.apply_cancellation("acct-1")
    assert len(ended) == 1
    assert ended[0].state == "cancelled"
    assert (await store.authorize("acct-1")).allowed is False


async def test_an_unregistered_policy_allocates_nothing(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    """No ratified decision, no entitlement: the mechanism stays dormant."""
    with pytest.raises(ValueError, match="unknown entitlement policy"):
        await allocate(store, "acct-1", "signup:acct-1", policy_id="never-ratified")
    assert await store.grants_for("acct-1") == ()
    assert (await store.authorize("acct-1")).allowed is False


async def test_a_promotional_policy_rejects_the_trial_only_fast_path(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    """The subject-level trial collapse must never swallow a promotional key."""
    promo = trial_policy(policy_id="promo-y", kind="promotional", term_seconds=60)
    await store.register_policy(promo)
    await allocate(store, "acct-1", "signup:acct-1")
    promo_grant = await allocate(store, "acct-1", "promo:y:acct-1", policy_id="promo-y")
    assert promo_grant.created is True
    assert promo_grant.grant.kind == "promotional"


async def test_a_replayed_key_for_another_subject_is_an_evidence_conflict(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    await allocate(store, "acct-1", "signup:attempt-shared")
    with pytest.raises(EntitlementEvidenceConflict, match="different subject"):
        await allocate(store, "acct-2", "signup:attempt-shared")
    assert await store.grants_for("acct-2") == ()


async def test_policy_identity_is_immutable(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    await store.register_policy(ratified)
    with pytest.raises(EntitlementEvidenceConflict, match="immutable"):
        await store.register_policy(replace(ratified, credits_microchips=1))
    await store.register_policy(ratified)  # identical terms remain a no-op


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"term_seconds": 0}, "term_seconds must be positive"),
        ({"term_seconds": -5}, "term_seconds"),
        ({"credits_microchips": -1}, "credits_microchips"),
        ({"source_decision": ""}, "source_decision"),
        (
            {
                "elevated_limits": (
                    ElevatedLimit(unit="tokens", limit=10),
                    ElevatedLimit(unit="tokens", limit=20),
                )
            },
            "must not repeat a quota unit",
        ),
        ({"kind": "blackout"}, "unknown entitlement kind"),
        ({"policy_id": " "}, "policy_id"),
    ],
)
def test_a_policy_refuses_to_encode_an_unratified_or_incoherent_decision(
    overrides: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        trial_policy(**overrides)


def test_an_elevated_limit_refuses_an_unknown_unit() -> None:
    with pytest.raises(ValueError, match="unknown quota unit"):
        ElevatedLimit(unit="messages", limit=10)
    with pytest.raises(ValueError, match="limit"):
        ElevatedLimit(unit="tokens", limit=-1)


def test_a_grant_receipt_refuses_an_impossible_window() -> None:
    with pytest.raises(ValueError, match="expires_at must be after starts_at"):
        EntitlementGrant(
            grant_id="grant-x",
            subject_id="acct-1",
            policy_id="trial-d1",
            kind="trial",
            state="allocated",
            allocation_key="signup:acct-1",
            starts_at=2_000,
            expires_at=1_000,
            credits_microchips=0,
            elevated_limits=(),
            source_decision="decision:D1",
        )


async def test_a_per_subject_trial_never_mints_two_rows_under_one_store(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    for attempt in range(5):
        receipt = await allocate(store, "acct-1", f"signup:acct-1:{attempt}")
    # The fifth attempt, under its own fresh key, still lands on the one grant.
    assert receipt.created is False
    rows = await store.grants_for("acct-1")
    assert len({grant.grant_id for grant in rows}) == 1


async def test_granted_limits_materialize_as_canonical_quota_budgets(
    store: SqliteEntitlementStore,
    tmp_path: Path,
    clock: TickClock,
    ratified: EntitlementPolicy,
) -> None:
    """Elevated limits are enforced by the Invocation-quota ledger, not here."""
    receipt = await allocate(store, "acct-1", "signup:acct-1")
    grants: tuple[EntitlementGrant, ...] = await store.grants_for("acct-1")
    budgets = budgets_for_grant(grants[0])
    assert [budget.unit for budget in budgets] == ["tokens"]
    budget = budgets[0]
    assert budget.limit == 1_000_000
    assert budget.period_start == receipt.grant.starts_at
    assert budget.period_end == receipt.grant.expires_at
    assert budget.coverage_ref == "decision:D1-ratified"
    assert budget.principal_id == "acct-1"
    # The canonical quota store accepts and identity-checks them: the
    # entitlement hands enforcement to the existing authority.
    quota = SqliteInvocationQuota(tmp_path / "quota.sqlite", estimate=_estimate, clock=clock)
    await quota.ensure_schema()
    await quota.register_budget(budget)
    with pytest.raises(QuotaEvidenceConflict, match="immutable"):
        await quota.register_budget(replace(budget, limit=budget.limit + 1))
    await quota.register_budget(budget)


def _estimate(_invocation: Any, _binding: Any) -> QuotaEstimate:
    return QuotaEstimate(principal_id="principal-a", tokens=60, micro_usd=50_000)


async def test_policy_read_back_round_trips_and_names_unknown_policies(
    store: SqliteEntitlementStore, ratified: EntitlementPolicy
) -> None:
    read_back = await store.policy(ratified.policy_id)
    assert read_back == ratified
    with pytest.raises(ValueError, match="never-ratified"):
        await store.policy("never-ratified")


async def test_a_tampered_policy_definition_is_refused_as_an_evidence_conflict(
    store: SqliteEntitlementStore, tmp_path: Path, ratified: EntitlementPolicy
) -> None:
    """A definition rewritten underneath its identity cannot masquerade."""
    import sqlite3

    with sqlite3.connect(tmp_path / "entitlements.sqlite") as conn:
        row = conn.execute(
            "SELECT definition FROM entitlement_policies WHERE policy_id = ?",
            (ratified.policy_id,),
        ).fetchone()
        forged = row[0].replace(ratified.policy_id, "trial-forged")
        conn.execute(
            "UPDATE entitlement_policies SET definition = ? WHERE policy_id = ?",
            (forged, ratified.policy_id),
        )
    with pytest.raises(EntitlementEvidenceConflict, match="does not match its identity"):
        await store.policy(ratified.policy_id)


def test_a_grant_receipt_refuses_an_unknown_vocabulary_or_impossible_window() -> None:
    fields: dict[str, Any] = {
        "grant_id": "grant-x",
        "subject_id": "acct-1",
        "policy_id": "trial-d1",
        "kind": "trial",
        "state": "allocated",
        "allocation_key": "signup:acct-1",
        "starts_at": 1_000,
        "expires_at": 2_000,
        "credits_microchips": 0,
        "elevated_limits": (),
        "source_decision": "decision:D1",
    }
    with pytest.raises(ValueError, match="unknown entitlement kind"):
        EntitlementGrant(**{**fields, "kind": "blackout"})
    with pytest.raises(ValueError, match="unknown entitlement state"):
        EntitlementGrant(**{**fields, "state": "forgotten"})
    with pytest.raises(ValueError, match="expires_at must be after starts_at"):
        EntitlementGrant(**{**fields, "expires_at": 999})
    with pytest.raises(ValueError, match="grant_id"):
        EntitlementGrant(**{**fields, "grant_id": " "})


def test_entitlements_require_an_explicit_shared_file() -> None:
    with pytest.raises(ValueError, match="explicit shared SQLite file"):
        SqliteEntitlementStore(":memory:", clock=TickClock())
    with pytest.raises(ValueError, match="explicit shared SQLite file"):
        SqliteEntitlementStore("  ", clock=TickClock())
