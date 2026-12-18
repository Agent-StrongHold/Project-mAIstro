"""Shared types for decision routing and preference learning."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class DecisionFamily(StrEnum):
    COORDINATOR_TIER = "coordinator_tier"
    DELEGATION_MODEL = "delegation_model"
    NOUL = "noul"


class FeedbackKind(StrEnum):
    OVERRIDE = "override"
    PIN = "pin"
    NOT_THIS = "not_this"
    SILENT_APPROVAL = "silent_approval"


@dataclass(frozen=True, slots=True)
class RoutingCandidate:
    """Gateway-discovered model descriptor (no static catalog)."""

    model_id: str
    litellm_id: str
    tier: str
    provider: str
    quality: float = 1.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DecisionContext:
    user_id: str
    workspace_id: str
    session_id: str
    mounted_tool_hash: str
    widget_fingerprint: str
    word_count: int
    complexity_label: str
    priority: str
    coordinator_tier: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ScoredOption:
    option_id: str
    log_odds: float
    confidence: float
    abstain: bool = False
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ScoredDecision:
    family: DecisionFamily
    options: tuple[ScoredOption, ...]
    chosen_id: str
    #: Probability that the scorer's own selection picked `chosen_id`. The
    #: in-process scorers select by deterministic argmax, so theirs is 1.0. A
    #: caller that changes the choice (the routing coordinator) logs its own.
    propensity: float
    fallback_reason: str | None = None


@dataclass
class PreferenceHeadState:
    """Per-user Linear-TS residual on top of global prior."""

    theta: list[float]
    precision: list[float]
    version: int
    global_prior: list[float]
    updated_at: datetime
    promoted_revision: int = 0


@dataclass(frozen=True, slots=True)
class FeedbackEvent:
    user_id: str
    session_id: str
    family: DecisionFamily
    option_id: str
    kind: FeedbackKind
    reward: float
    propensity: float
    features: tuple[float, ...]
    recorded_at: datetime
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DecisionPropensityRecord:
    timestamp: datetime
    user_id: str
    workspace_id: str
    family: DecisionFamily
    chosen_id: str
    propensity: float
    reasons: tuple[str, ...]
    feature_attribution: dict[str, float]
    shadow_mode: bool = False
