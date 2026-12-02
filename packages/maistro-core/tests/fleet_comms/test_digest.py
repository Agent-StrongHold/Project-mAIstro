"""The single owner-facing daily digest.

SPEC-286 acceptance: the owner gets ONE daily digest covering what moved,
what's blocked, and what needs a ruling. These tests fail if a second build
for the same day double-drains the relay or double-counts, or if a section
lies about what the ledgers hold.
"""

from __future__ import annotations

from datetime import date

import pytest

from maistro.fleet_comms.attention import AttentionEvent, AttentionLedger
from maistro.fleet_comms.decision_relay import DecisionLedger, RelayVerdict, Ruling
from maistro.fleet_comms.digest import OwnerDigest, OwnerDigestBuilder
from maistro.fleet_comms.escalation import EscalationPolicy, LaneCondition, LaneSignal, OwnerRelay
from maistro.fleet_comms.handoffs import (
    DependencyDeclaration,
    HandoffBoard,
    HandoffRecord,
    PrerequisiteLanded,
)

pytestmark = pytest.mark.contract("behavioral")

DAY = date(2026, 12, 2)


def _builder(**overrides: object) -> OwnerDigestBuilder:
    kwargs: dict[str, object] = {
        "relay": OwnerRelay(EscalationPolicy(max_self_heal_attempts=1)),
        "attention": AttentionLedger(),
        "decisions": DecisionLedger(),
        "board": HandoffBoard(),
    }
    kwargs.update(overrides)
    return OwnerDigestBuilder(**kwargs)  # type: ignore[arg-type]


def _populate(builder: OwnerDigestBuilder) -> None:
    builder.board.publish_handoff(
        HandoffRecord(
            handoff_id="H-1",
            from_lane="A",
            to_lane="B",
            work_id="W-100",
            artifacts=("a.py",),
            note="seam ready",
            handed_at="2026-12-02T08:00:00",
        )
    )
    builder.relay.route(
        LaneSignal(
            lane="L1572",
            condition=LaneCondition.BLOCKED_RECOVERY,
            detail="conflict",
            recovery_attempts=0,
        ),
        now="2026-12-02T08:30:00",
    )
    builder.relay.route(
        LaneSignal(lane="L2627", condition=LaneCondition.NEEDS_DEEP_REVIEW),
        now="2026-12-02T08:40:00",
    )
    builder.attention.record(
        AttentionEvent(lane="L2311", kind="surface-overlap", subject="pkg/x"),
        at="2026-12-02T08:50:00",
    )


@pytest.mark.ac("SPEC-286/AC-1")
def test_one_daily_digest_is_structural() -> None:
    builder = _builder()
    _populate(builder)
    first = builder.build(DAY)
    again = builder.build(DAY)
    assert again is first  # the same object, not a rebuilt copy
    assert builder.relay.poll() == ()  # the relay was drained exactly once


@pytest.mark.ac("SPEC-286/AC-1")
def test_digest_sections_carry_the_day() -> None:
    builder = _builder()
    _populate(builder)
    digest = builder.build(DAY)
    assert digest.day == DAY
    assert len(digest.moved) == 1
    assert "A handed W-100 to B" in digest.moved[0]
    assert len(digest.blocked) == 2  # the self-heal decision and the page
    assert any("self-heal" in line for line in digest.blocked)
    assert len(digest.needs_ruling) == 1
    assert "[L2627]" in digest.needs_ruling[0]
    assert len(digest.attention) == 1
    assert digest.attention[0].occurrences == 1
    assert digest.suppressed_attention == 0


def test_working_lanes_appear_nowhere() -> None:
    builder = _builder()
    builder.relay.route(
        LaneSignal(lane="L1", condition=LaneCondition.HEALTHY), now="2026-12-02T08:00:00"
    )
    digest = builder.build(DAY)
    assert digest.moved == ()
    assert digest.blocked == ()
    assert digest.needs_ruling == ()


def test_cursor_advances_between_days() -> None:
    builder = _builder()
    _populate(builder)
    builder.build(DAY)
    builder.board.publish_handoff(
        HandoffRecord(
            handoff_id="H-2",
            from_lane="B",
            to_lane="C",
            work_id="W-101",
            artifacts=(),
            note="",
            handed_at="2026-12-02T23:00:00",
        )
    )
    next_day = builder.build(date(2026, 12, 3))
    assert len(next_day.moved) == 1
    assert "W-101" in next_day.moved[0]
    assert next_day.blocked == ()  # yesterday's decisions stay yesterday's
    assert next_day.needs_ruling == ()


def test_owner_must_post_rulings_and_outbound_relays_surface() -> None:
    builder = _builder()
    builder.decisions.record(
        Ruling(
            decision_id="D-1",
            text="raise the coverage gate",
            owner="BlakeMatthews-dev",
            issue="#2627",
            scopes=("gates",),
            decided_at="2026-12-02T09:00:00",
        )
    )
    builder.decisions.record(
        Ruling(
            decision_id="D-2",
            text="rename the module",
            owner="BlakeMatthews-dev",
            issue="#2625",
            scopes=("status",),
            decided_at="2026-12-02T09:05:00",
        )
    )
    digest = builder.build(DAY)
    assert len(digest.needs_ruling) == 1  # the gates ruling waits for the owner
    assert "D-1" in digest.needs_ruling[0]
    assert len(digest.outbound) == 1  # the relayable ruling is queued
    assert "D-2" in digest.outbound[0]
    assert builder.decisions.verdict_for("D-1") is RelayVerdict.OWNER_MUST_POST


@pytest.mark.ac("SPEC-286/AC-1")
def test_suppressed_attention_is_visible_in_render() -> None:
    builder = _builder()
    for index in range(7):
        builder.attention.record(
            AttentionEvent(lane="L-noisy", kind="overlap", subject=f"s{index}"),
            at="2026-12-02T08:00:00",
        )
    digest = builder.build(DAY)
    assert digest.suppressed_attention == 2  # 5 stored, 2 over the lane cap
    rendered = digest.render()
    assert "suppressed (over cap): 2" in rendered
    assert "# Owner digest" in rendered
    assert "## What moved" in rendered
    assert "## What's blocked" in rendered
    assert "## What needs a ruling" in rendered


def test_empty_digest_renders_nothing_markers() -> None:
    digest = OwnerDigest(
        day=DAY,
        moved=(),
        blocked=(),
        needs_ruling=(),
        outbound=(),
        attention=(),
        suppressed_attention=0,
    )
    rendered = digest.render()
    assert rendered.count("- (nothing)") == 4
    assert "suppressed (over cap): 0" in rendered


def test_dependencies_landing_show_up_as_movement() -> None:
    builder = _builder()
    builder.board.declare_dependency(
        DependencyDeclaration(work_id="W-9", dependent_lane="B", declared_at="2026-12-02T08:00:00")
    )
    builder.board.announce_prerequisite(
        PrerequisiteLanded(
            announcement_id="A-1",
            work_id="W-9",
            producer_lane="A",
            evidence_ref="PR #2600",
            landed_at="2026-12-02T09:00:00",
        )
    )
    digest = builder.build(DAY)
    assert len(digest.moved) == 1
    assert "A landed W-9" in digest.moved[0]
    assert "PR #2600" in digest.moved[0]
