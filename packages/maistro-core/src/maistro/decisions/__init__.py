"""Discriminative decision engine and preference learning (SPEC-121626-6522)."""

from maistro.decisions.linear_ts import LinearThompsonSamplingHead
from maistro.decisions.routing import DecisionRoutingCoordinator, RoutingMode
from maistro.decisions.scorer import DeterministicFallbackScorer, SidecarDecisionScorer
from maistro.decisions.types import (
    DecisionContext,
    DecisionFamily,
    DecisionPropensityRecord,
    FeedbackEvent,
    FeedbackKind,
    PreferenceHeadState,
    RoutingCandidate,
    ScoredDecision,
    ScoredOption,
)
from maistro.decisions.utility import (
    MULTIPLIER_MAX,
    MULTIPLIER_MIN,
    clamp_preference_utility,
    preference_multiplier,
)

__all__ = [
    "MULTIPLIER_MAX",
    "MULTIPLIER_MIN",
    "DecisionContext",
    "DecisionFamily",
    "DecisionPropensityRecord",
    "DecisionRoutingCoordinator",
    "DeterministicFallbackScorer",
    "FeedbackEvent",
    "FeedbackKind",
    "LinearThompsonSamplingHead",
    "PreferenceHeadState",
    "RoutingCandidate",
    "RoutingMode",
    "ScoredDecision",
    "ScoredOption",
    "SidecarDecisionScorer",
    "clamp_preference_utility",
    "preference_multiplier",
]
