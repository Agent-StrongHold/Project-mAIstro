"""Discriminative decision engine protocols (ADR-121626-ebe5)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from maistro.decisions.types import (
        DecisionContext,
        DecisionPropensityRecord,
        FeedbackEvent,
        PreferenceHeadState,
        RoutingCandidate,
        ScoredDecision,
    )


@runtime_checkable
class ContextEncoder(Protocol):
    """Maps routing context to a fixed feature vector for personalization."""

    def encode(self, ctx: DecisionContext) -> list[float]:
        """Return feature vector φ(s)."""
        ...


@runtime_checkable
class DecisionScorer(Protocol):
    """Non-autoregressive scorer over runtime model candidates."""

    async def score(
        self,
        ctx: DecisionContext,
        candidates: list[RoutingCandidate],
    ) -> ScoredDecision:
        """Score candidates; may abstain or timeout to fallback upstream."""
        ...


@runtime_checkable
class PreferenceStore(Protocol):
    """Durable per-user Thompson-sampling head state."""

    async def load_head(self, user_id: str) -> PreferenceHeadState: ...

    async def save_head(
        self,
        user_id: str,
        state: PreferenceHeadState,
        *,
        expected_version: int,
    ) -> bool:
        """Optimistic concurrency; return False on version conflict."""
        ...

    async def append_feedback(self, event: FeedbackEvent) -> None: ...

    async def consolidate_session(
        self, user_id: str, session_id: str, state: PreferenceHeadState
    ) -> bool: ...

    async def reset_user(self, user_id: str) -> None: ...

    async def list_feedback_since(
        self, user_id: str, *, limit: int = 500
    ) -> list[FeedbackEvent]: ...


@runtime_checkable
class DecisionAuditSink(Protocol):
    """Structured propensity logging for offline replay."""

    def log_propensity(self, record: DecisionPropensityRecord) -> None: ...
