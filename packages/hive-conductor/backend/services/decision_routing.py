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
from maistro.decisions.linear_ts import PREFERENCE_FEATURE_DIM, LinearThompsonSamplingHead
from maistro.decisions.preference_store import InMemoryPreferenceStore
from maistro.decisions.routing import candidate_features
from maistro.decisions.types import DecisionFamily

_FEATURE_DIM = PREFERENCE_FEATURE_DIM
#: The tier a candidate is scored as when it arrives without one. Gateway
#: discovery reports model ids only, so every gateway candidate gets it.
_DEFAULT_TIER = "medium"
#: The staging reason when the scorer's reason would name `_DEFAULT_TIER`, a tier
#: nobody reported: the choice was made without tier information.
_NO_TIER_REASON = "no_tier_metadata"
#: The family whose choice staging makes. Heads are keyed by user only, so
#: feedback on any other family's choices must not move the head staging reads.
_STAGED_FAMILY = DecisionFamily.COORDINATOR_TIER
_preference_store = InMemoryPreferenceStore(feature_dim=_FEATURE_DIM)
# The coordinator reads the same store the feedback routes write, so a pin or
# override changes the next staging decision and not only the inspect view.
_coordinator = DecisionRoutingCoordinator(
    mode=RoutingMode.SHADOW,
    head=LinearThompsonSamplingHead(feature_dim=_FEATURE_DIM),
    preference_store=_preference_store,
)


def _family(value: str) -> DecisionFamily:
    return DecisionFamily(value)


def staging_unavailable(kind: str, message: str) -> dict[str, Any]:
    """The explicit answer when there is no gateway model to stage a choice from.

    Staging only ever names a model the configured gateway actually serves
    (SPEC-121626-6522 AC-1: no static catalog). When discovery fails or comes
    back empty the honest answer is "unavailable", never a made-up model id, so
    this carries the failure class (`kind`) and a displayable `message` and no
    `model_id` at all.
    """
    return {"available": False, "unavailable_reason": kind, "message": message}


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
            tier=str(c.get("tier", _DEFAULT_TIER)),
            provider=str(c.get("provider", "gateway")),
            quality=float(c.get("quality", 1.0)),
        )
        for c in (candidates or [])
    ]
    if not routing_candidates:
        return staging_unavailable("no_candidates", "No gateway models are available to stage.")
    untiered = {str(c["model_id"]) for c in (candidates or []) if "tier" not in c}
    snapshot = await _coordinator.on_context_change(ctx, routing_candidates)
    reason = snapshot.reason
    if snapshot.chosen_model_id in untiered and reason == f"tier_{_DEFAULT_TIER}":
        # The scorer explains its choice by a tier this service filled in, not
        # one the gateway reported; say that no tier was known instead.
        reason = _NO_TIER_REASON
    return {
        "available": True,
        "model_id": snapshot.chosen_model_id,
        "reason": reason,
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
        # Without caller-supplied features the feedback lands on the option's own
        # vector, the one routing scores that model on; it is what lets a pin of
        # one model raise that model above its siblings on the next decision.
        features=tuple(features or candidate_features(option_id, feature_dim=_FEATURE_DIM)),
        recorded_at=datetime.now(UTC),
        metadata={"workspace_id": workspace_id},
    )
    await _preference_store.append_feedback(event)
    head = await _preference_store.load_head(user_id)
    if event.family is not _STAGED_FAMILY:
        # Recorded for the nightly refit, but the head is the user's coordinator
        # preference: a delegation-model pin must not change which coordinator is
        # staged. Until the store keys heads by family, only the staged family's
        # feedback moves it.
        return {"ok": True, "head_version": head.version}

    ts = LinearThompsonSamplingHead(feature_dim=_FEATURE_DIM)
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
