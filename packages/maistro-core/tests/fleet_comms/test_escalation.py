"""Escalation contract: which lane states page the owner vs self-heal.

The acceptance core of SPEC-286: any lane escalation reaches the owner
within one poll cycle. These tests fail if a page can survive two polls, a
ruling-request condition self-heals, or a self-heal budget is unbounded.
"""

from __future__ import annotations

import pytest

from maistro.fleet_comms.escalation import (
    PAGE_CONDITIONS,
    SELF_HEAL_CONDITIONS,
    EscalationAction,
    EscalationPolicy,
    LaneCondition,
    LaneSignal,
    OwnerRelay,
)

pytestmark = pytest.mark.contract("behavioral")

T0 = "2026-12-02T08:00:00"
T1 = "2026-12-02T08:05:00"
T2 = "2026-12-02T08:10:00"


def _signal(condition: LaneCondition, **overrides: object) -> LaneSignal:
    kwargs: dict[str, object] = {"lane": "L1572", "condition": condition}
    kwargs.update(overrides)
    return LaneSignal(**kwargs)  # type: ignore[arg-type]


@pytest.mark.ac("SPEC-286/AC-2")
def test_working_lanes_escalate_nothing() -> None:
    relay = OwnerRelay()
    for condition in (LaneCondition.HEALTHY, LaneCondition.IN_PROGRESS):
        decision, page = relay.route(_signal(condition), now=T0)
        assert decision.action is EscalationAction.NONE
        assert page is None
    assert relay.poll() == ()
    assert relay.pending_count() == 0


@pytest.mark.parametrize(
    ("condition", "rule"),
    [
        (LaneCondition.NEEDS_DEEP_REVIEW, "needs-deep-review-pages-owner"),
        (LaneCondition.BLOCKED, "blocked-without-recovery-pages-owner"),
    ],
)
@pytest.mark.ac("SPEC-286/AC-2")
def test_ruling_requests_and_hard_blocks_page_immediately(
    condition: LaneCondition, rule: str
) -> None:
    relay = OwnerRelay()
    decision, page = relay.route(_signal(condition), now=T0)
    assert decision.action is EscalationAction.PAGE_OWNER
    assert decision.rule == rule
    assert page is not None
    assert page.lane == "L1572"
    assert page.paged_at == T0
    assert relay.pending_count() == 1


@pytest.mark.ac("SPEC-286/AC-3")
def test_deep_review_never_self_heals_even_under_budget() -> None:
    relay = OwnerRelay()
    decision, page = relay.route(
        _signal(LaneCondition.NEEDS_DEEP_REVIEW, recovery_attempts=99), now=T0
    )
    assert decision.action is EscalationAction.PAGE_OWNER
    assert page is not None


def test_attention_threshold_pages_at_the_crossing() -> None:
    policy = EscalationPolicy(attention_page_threshold=3)
    relay = OwnerRelay(policy)
    decision, page = relay.route(
        _signal(LaneCondition.ATTENTION_THRESHOLD, attention_events=3), now=T0
    )
    assert decision.action is EscalationAction.PAGE_OWNER
    assert "3 recent attention events" in decision.reason
    assert page is not None


@pytest.mark.ac("SPEC-286/AC-3")
def test_blocked_recovery_self_heals_within_budget_then_pages() -> None:
    relay = OwnerRelay(EscalationPolicy(max_self_heal_attempts=3))
    for attempt in range(3):
        decision, page = relay.route(
            _signal(LaneCondition.BLOCKED_RECOVERY, recovery_attempts=attempt), now=T0
        )
        assert decision.action is EscalationAction.SELF_HEAL, attempt
        assert page is None
    decision, page = relay.route(
        _signal(LaneCondition.BLOCKED_RECOVERY, recovery_attempts=3), now=T1
    )
    assert decision.action is EscalationAction.PAGE_OWNER
    assert decision.rule == "self-heal-budget-exhausted-pages-owner"
    assert page is not None


@pytest.mark.ac("SPEC-286/AC-3")
def test_no_artifact_cycles_share_the_self_heal_budget() -> None:
    relay = OwnerRelay(EscalationPolicy(max_self_heal_attempts=1))
    decision, page = relay.route(_signal(LaneCondition.NO_ARTIFACT, recovery_attempts=0), now=T0)
    assert decision.action is EscalationAction.SELF_HEAL
    assert page is None
    decision, page = relay.route(_signal(LaneCondition.NO_ARTIFACT, recovery_attempts=1), now=T1)
    assert decision.action is EscalationAction.PAGE_OWNER
    assert page is not None


def test_every_lane_condition_is_covered_by_the_rule_tables() -> None:
    assert not (SELF_HEAL_CONDITIONS & PAGE_CONDITIONS)
    covered = (
        SELF_HEAL_CONDITIONS
        | PAGE_CONDITIONS
        | {
            LaneCondition.HEALTHY,
            LaneCondition.IN_PROGRESS,
        }
    )
    assert covered == set(LaneCondition)


@pytest.mark.ac("SPEC-286/AC-2")
def test_one_poll_cycle_delivers_every_pending_page() -> None:
    """The acceptance guarantee: a page recorded at poll N is delivered by
    poll N+1; no page survives two polls and no second path is needed."""
    relay = OwnerRelay()
    relay.route(_signal(LaneCondition.BLOCKED), now=T0)
    relay.route(_signal(LaneCondition.NEEDS_DEEP_REVIEW), now=T0)
    first = relay.poll()
    assert {page.condition for page in first} == {
        LaneCondition.BLOCKED,
        LaneCondition.NEEDS_DEEP_REVIEW,
    }
    assert relay.poll() == ()
    assert relay.pending_count() == 0


def test_decision_log_cursor_sees_only_newer_decisions() -> None:
    relay = OwnerRelay(EscalationPolicy(max_self_heal_attempts=0))
    relay.route(_signal(LaneCondition.BLOCKED_RECOVERY), now=T0)
    relay.route(_signal(LaneCondition.BLOCKED), now=T1)
    assert [logged.stamp for logged in relay.decisions_since(None)] == [T0, T1]
    newer = relay.decisions_since(T0)
    assert [logged.stamp for logged in newer] == [T1]
    assert newer[0].decision.condition is LaneCondition.BLOCKED
    assert relay.decisions_since(T2) == ()
