"""Workshop decision staging and preference feedback (SPEC-121626-d7f3)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from maistro.decisions import (
    DecisionContext,
    DecisionRoutingCoordinator,
    FeedbackEvent,
    FeedbackKind,
    RoutingCandidate,
    RoutingMode,
)
from maistro.decisions.preference_store import InMemoryPreferenceStore
from maistro.decisions.types import DecisionFamily

_coordinator = DecisionRoutingCoordinator(mode=RoutingMode.SHADOW)
_preference_store = InMemoryPreferenceStore(feature_dim=8)


def _family(value: str) -> DecisionFamily:
    return DecisionFamily(value)


async def staging_snapshot(
    *,
    user_id: str,
    workspace_id: str,
    session_id: str,
    mounted_tool_hash: str = "",
    widget_fingerprint: str = "",
    word_count: int = 0,
    complexity_label: str = "simple",
    priority: str = "P2",
    coordinator_tier: str | None = None,
    candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ctx = DecisionContext(
        user_id=user_id,
        workspace_id=workspace_id,
        session_id=session_id,
        mounted_tool_hash=mounted_tool_hash,
        widget_fingerprint=widget_fingerprint,
        word_count=word_count,
        complexity_label=complexity_label,
        priority=priority,
        coordinator_tier=coordinator_tier,
    )
    routing_candidates = [
        RoutingCandidate(
            model_id=str(c["model_id"]),
            litellm_id=str(c.get("litellm_id", c["model_id"])),
            tier=str(c.get("tier", "medium")),
            provider=str(c.get("provider", "gateway")),
            quality=float(c.get("quality", 1.0)),
        )
        for c in (candidates or [])
    ]
    if not routing_candidates:
        routing_candidates = [
            RoutingCandidate("default", "default", "small", "gateway", quality=0.8),
        ]
    snapshot = await _coordinator.on_context_change(ctx, routing_candidates)
    return {
        "model_id": snapshot.chosen_model_id,
        "reason": snapshot.reason,
        "propensity": snapshot.propensity,
        "preference_multiplier": snapshot.preference_multiplier,
        "shadow_mode": _coordinator.mode is RoutingMode.SHADOW,
    }


async def record_feedback(
    *,
    user_id: str,
    workspace_id: str,
    session_id: str,
    option_id: str,
    kind: str,
    reward: float,
    propensity: float,
    features: list[float] | None = None,
    family: str = DecisionFamily.COORDINATOR_TIER.value,
) -> dict[str, Any]:
    event = FeedbackEvent(
        user_id=user_id,
        session_id=session_id,
        family=_family(family),
        option_id=option_id,
        kind=FeedbackKind(kind),
        reward=reward,
        propensity=propensity,
        features=tuple(features or (1.0, 0.0)),
        recorded_at=datetime.now(UTC),
        metadata={"workspace_id": workspace_id},
    )
    await _preference_store.append_feedback(event)
    head = await _preference_store.load_head(user_id)
    from maistro.decisions.linear_ts import LinearThompsonSamplingHead

    ts = LinearThompsonSamplingHead(feature_dim=8)
    updated = ts.rank1_update(head, list(event.features), reward=reward)
    await _preference_store.save_head(user_id, updated, expected_version=head.version)
    return {"ok": True, "head_version": updated.version}


async def inspect_preferences(user_id: str) -> dict[str, Any]:
    head = await _preference_store.load_head(user_id)
    events = await _preference_store.list_feedback_since(user_id, limit=50)
    return {
        "theta": head.theta,
        "version": head.version,
        "feedback_count": len(events),
        "promoted_revision": head.promoted_revision,
    }


async def reset_preferences(user_id: str) -> dict[str, Any]:
    await _preference_store.reset_user(user_id)
    return {"ok": True}
