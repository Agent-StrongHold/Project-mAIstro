"""Two-trigger routing and speculative buffer AC tests."""

from __future__ import annotations

import pytest

from maistro.classifier.logging import ClassifierLogger
from maistro.decisions.routing import DecisionRoutingCoordinator, RoutingMode
from maistro.decisions.speculative import SpeculativeBuffer, SpeculativeOutcome
from maistro.decisions.types import DecisionContext, DecisionFamily, RoutingCandidate

pytestmark = [pytest.mark.contract("behavioral")]


def _ctx(**kwargs: object) -> DecisionContext:
    base = {
        "user_id": "u",
        "workspace_id": "w",
        "session_id": "sess",
        "mounted_tool_hash": "",
        "widget_fingerprint": "tabs",
        "word_count": 12,
        "complexity_label": "simple",
        "priority": "P2",
        "coordinator_tier": "cheap",
    }
    base.update(kwargs)
    return DecisionContext(**base)  # type: ignore[arg-type]


def _candidates() -> list[RoutingCandidate]:
    return [
        RoutingCandidate("cheap", "cheap", "small", "p", quality=0.7),
        RoutingCandidate("heavy", "heavy", "large", "p", quality=0.99),
    ]


@pytest.mark.asyncio
async def test_trigger1_sticky_when_fingerprint_unchanged() -> None:
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE)
    ctx = _ctx()
    first = await coord.on_context_change(ctx, _candidates())
    second = await coord.on_context_change(ctx, _candidates())
    assert first.chosen_model_id == "cheap"
    assert second.chosen_model_id == "cheap"
    assert second.reason == "cache_sticky_hysteresis"
    assert second.sticky_coordinator == "cheap"


@pytest.mark.asyncio
async def test_trigger1_stays_sticky_when_only_the_widget_changes() -> None:
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE)
    await coord.on_context_change(_ctx(), _candidates())
    moved = await coord.on_context_change(_ctx(widget_fingerprint="board"), _candidates())
    assert moved.chosen_model_id == "cheap"
    assert moved.reason == "cache_sticky_hysteresis"


@pytest.mark.asyncio
async def test_trigger1_restages_when_a_tool_pack_is_mounted() -> None:
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE)
    await coord.on_context_change(_ctx(), _candidates())
    mounted = await coord.on_context_change(_ctx(mounted_tool_hash="tools-v2"), _candidates())
    assert mounted.chosen_model_id == "heavy"
    assert mounted.reason == "high_precision_tool_pack"


@pytest.mark.asyncio
async def test_each_trigger_writes_a_propensity_record() -> None:
    logger = ClassifierLogger()
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE, classifier_logger=logger)
    # No held coordinator and P0 (no exploration draw): the scorer's own choice.
    ctx = _ctx(coordinator_tier=None, priority="P0")
    staged = await coord.on_context_change(ctx, _candidates())
    sent, _buffer = await coord.on_send(ctx, _candidates(), cheap_model_ids={"cheap"})

    records = logger.get_propensity_records()
    assert len(records) == 2
    for record, snapshot in zip(records, (staged, sent), strict=True):
        assert record.chosen_id == snapshot.chosen_model_id == "heavy"
        assert record.propensity == snapshot.propensity
        # The scorer selects by argmax, so the chosen option's propensity is 1.0.
        assert record.propensity == 1.0
        assert record.reasons == (snapshot.reason,)
        assert record.family is DecisionFamily.COORDINATOR_TIER
        assert (record.user_id, record.workspace_id) == ("u", "w")
        assert record.feature_attribution == {"preference_multiplier": 1.0}
        assert record.shadow_mode is False
    assert logger.get_propensity_records(limit=1) == records[-1:]

    logger.disable_audit()
    await coord.on_context_change(ctx, _candidates())
    assert len(logger.get_propensity_records()) == 2


@pytest.mark.asyncio
async def test_shadow_mode_keeps_the_staged_model_on_send() -> None:
    logger = ClassifierLogger()
    coord = DecisionRoutingCoordinator(mode=RoutingMode.SHADOW, classifier_logger=logger)
    ctx = _ctx(priority="P0")
    staged = await coord.on_context_change(ctx, _candidates())
    sent, _buffer = await coord.on_send(ctx, _candidates(), cheap_model_ids={"cheap"})
    assert staged.chosen_model_id == "cheap"
    assert sent == staged
    assert all(r.shadow_mode for r in logger.get_propensity_records())


@pytest.mark.asyncio
async def test_speculative_abort_no_flushed_tokens() -> None:
    coord = DecisionRoutingCoordinator(mode=RoutingMode.LIVE)
    ctx = _ctx(mounted_tool_hash="tools-v2", complexity_label="complex")
    await coord.on_context_change(ctx, _candidates())
    snapshot, buf = await coord.on_send(
        ctx,
        _candidates(),
        cheap_model_ids={"cheap"},
    )
    buf.push_token("should-not-appear")
    buf.queue_tool("danger")
    outcome = buf.resolve(escalate=True)
    tokens, tools = buf.abort()
    assert outcome is SpeculativeOutcome.ABORT_ESCALATE
    assert tokens == []
    assert tools == []
    assert snapshot.chosen_model_id


def test_aborted_buffer_releases_nothing_afterwards() -> None:
    buf = SpeculativeBuffer(buffer_ms=50.0)
    buf.push_token("partial")
    buf.queue_tool("write_file")
    assert buf.resolve(escalate=True) is SpeculativeOutcome.ABORT_ESCALATE
    # Nothing buffered before the abort survives it, and nothing is accepted after.
    assert buf.flush() == ([], [])
    buf.push_token("late")
    buf.queue_tool("late_tool")
    assert buf.flush() == ([], [])
    assert buf.abort() == ([], [])


def test_committed_buffer_releases_what_it_held_in_order() -> None:
    buf = SpeculativeBuffer(buffer_ms=50.0)
    buf.push_token("a")
    buf.push_token("b")
    buf.queue_tool("search")
    assert buf.resolve(escalate=False) is SpeculativeOutcome.COMMIT
    assert buf.flush() == (["a", "b"], ["search"])
    # Once released, the buffer takes nothing more.
    buf.push_token("c")
    buf.queue_tool("again")
    assert buf.flush() == (["a", "b"], ["search"])


def test_buffer_past_its_window_commits_as_a_timeout() -> None:
    buf = SpeculativeBuffer(buffer_ms=0.0)
    buf.push_token("x")
    assert buf.resolve(escalate=False) is SpeculativeOutcome.TIMEOUT_COMMIT
    assert buf.flush() == (["x"], [])


def test_asymmetric_speculation_only_cheap_tier_buffer() -> None:
    buf = SpeculativeBuffer(buffer_ms=50.0)
    buf.push_token("x")
    assert buf.resolve(escalate=False) in {
        SpeculativeOutcome.COMMIT,
        SpeculativeOutcome.TIMEOUT_COMMIT,
    }
