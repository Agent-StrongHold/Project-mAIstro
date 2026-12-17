"""Two-trigger routing and speculative buffer AC tests."""

from __future__ import annotations

import pytest

from maistro.decisions.routing import DecisionRoutingCoordinator, RoutingMode
from maistro.decisions.speculative import SpeculativeBuffer, SpeculativeOutcome
from maistro.decisions.types import DecisionContext, RoutingCandidate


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
    assert second.chosen_model_id == first.chosen_model_id
    assert "cache_sticky" in second.reason or second.chosen_model_id == ctx.coordinator_tier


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


def test_asymmetric_speculation_only_cheap_tier_buffer() -> None:
    buf = SpeculativeBuffer(buffer_ms=50.0)
    buf.push_token("x")
    assert buf.resolve(escalate=False) in {
        SpeculativeOutcome.COMMIT,
        SpeculativeOutcome.TIMEOUT_COMMIT,
    }
