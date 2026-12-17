"""Two-trigger cache-sticky routing coordinator."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from maistro.classifier.logging import ClassifierLogger
from maistro.decisions.linear_ts import LinearThompsonSamplingHead
from maistro.decisions.scorer import DeterministicFallbackScorer
from maistro.decisions.speculative import SpeculativeBuffer
from maistro.decisions.types import (
    DecisionContext,
    DecisionFamily,
    DecisionPropensityRecord,
    RoutingCandidate,
)

if TYPE_CHECKING:
    from maistro.protocols.decision import DecisionScorer


class RoutingMode(StrEnum):
    LIVE = "live"
    SHADOW = "shadow"


CACHE_ESCALATION_MARGIN = 0.35


@dataclass
class StagedRoutingSnapshot:
    chosen_model_id: str
    reason: str
    propensity: float
    preference_multiplier: float
    sticky_coordinator: str | None


class DecisionRoutingCoordinator:
    def __init__(
        self,
        *,
        scorer: DecisionScorer | None = None,
        head: LinearThompsonSamplingHead | None = None,
        classifier_logger: ClassifierLogger | None = None,
        mode: RoutingMode | None = None,
    ) -> None:
        self._scorer: DecisionScorer = scorer or DeterministicFallbackScorer()
        self._head = head or LinearThompsonSamplingHead(feature_dim=8)
        raw_mode = os.environ.get("DECISION_ROUTING_MODE", RoutingMode.LIVE.value)
        self._mode = mode or RoutingMode(
            raw_mode if raw_mode in RoutingMode._value2member_map_ else RoutingMode.LIVE.value
        )
        self._logger = classifier_logger or ClassifierLogger()
        self._staged: dict[str, StagedRoutingSnapshot] = {}
        self._fingerprints: dict[str, str] = {}

    @property
    def mode(self) -> RoutingMode:
        return self._mode

    def _fingerprint(self, ctx: DecisionContext) -> str:
        return "|".join(
            (
                ctx.mounted_tool_hash,
                ctx.widget_fingerprint,
                ctx.workspace_id,
            )
        )

    def _features(self, ctx: DecisionContext) -> list[float]:
        return [
            float(ctx.word_count),
            float(len(ctx.mounted_tool_hash)),
            {"simple": 0.0, "moderate": 0.5, "complex": 1.0}.get(ctx.complexity_label, 0.0),
            1.0 if ctx.priority == "P0" else 0.0,
        ] + [0.0] * 4

    async def on_context_change(
        self, ctx: DecisionContext, candidates: list[RoutingCandidate]
    ) -> StagedRoutingSnapshot:
        """Trigger 1 — restage before the user sends a message."""
        fp = self._fingerprint(ctx)
        prior_fp = self._fingerprints.get(ctx.session_id)
        sticky = ctx.coordinator_tier
        decision = await self._scorer.score(ctx, candidates)
        features = self._features(ctx)
        cold = self._head.cold_start()
        mult = self._head.sample_multiplier(cold, features, priority=ctx.priority)
        escalate = (
            prior_fp is not None
            and prior_fp != fp
            and any("high_precision" in r for r in decision.options[0].reasons)
        )
        if sticky and not escalate:
            chosen = sticky
            reason = "cache_sticky_hysteresis"
        else:
            chosen = decision.chosen_id
            reason = decision.options[0].reasons[0] if decision.options else "scored"
        self._fingerprints[ctx.session_id] = fp
        snapshot = StagedRoutingSnapshot(
            chosen_model_id=chosen,
            reason=reason,
            propensity=decision.propensity,
            preference_multiplier=mult,
            sticky_coordinator=sticky,
        )
        self._staged[ctx.session_id] = snapshot
        self._log_propensity(ctx, snapshot, decision.family)
        return snapshot

    async def on_send(
        self,
        ctx: DecisionContext,
        candidates: list[RoutingCandidate],
        *,
        cheap_model_ids: set[str],
    ) -> tuple[StagedRoutingSnapshot, SpeculativeBuffer]:
        """Trigger 2 — parallel decision with cheap-only speculation."""
        buffer = SpeculativeBuffer()
        decision = await self._scorer.score(ctx, candidates)
        features = self._features(ctx)
        cold = self._head.cold_start()
        mult = self._head.sample_multiplier(cold, features, priority=ctx.priority)
        staged = self._staged.get(ctx.session_id)
        chosen = decision.chosen_id
        if staged and staged.chosen_model_id in cheap_model_ids:
            escalate = chosen != staged.chosen_model_id and mult > 1.0 + CACHE_ESCALATION_MARGIN
        else:
            escalate = chosen not in cheap_model_ids
        buffer.resolve(escalate)
        snapshot = StagedRoutingSnapshot(
            chosen_model_id=chosen
            if self._mode is RoutingMode.LIVE or escalate
            else (staged.chosen_model_id if staged else chosen),
            reason="parallel_send_escalation" if escalate else "parallel_send_commit",
            propensity=decision.propensity,
            preference_multiplier=mult,
            sticky_coordinator=ctx.coordinator_tier,
        )
        if self._mode is RoutingMode.SHADOW and staged:
            snapshot = staged
        self._staged[ctx.session_id] = snapshot
        self._log_propensity(ctx, snapshot, decision.family)
        return snapshot, buffer

    def _log_propensity(
        self,
        ctx: DecisionContext,
        snapshot: StagedRoutingSnapshot,
        family: DecisionFamily,
    ) -> None:
        from datetime import UTC, datetime

        record = DecisionPropensityRecord(
            timestamp=datetime.now(UTC),
            user_id=ctx.user_id,
            workspace_id=ctx.workspace_id,
            family=family,
            chosen_id=snapshot.chosen_model_id,
            propensity=snapshot.propensity,
            reasons=(snapshot.reason,),
            feature_attribution={"preference_multiplier": snapshot.preference_multiplier},
            shadow_mode=self._mode is RoutingMode.SHADOW,
        )
        self._logger.log_decision_propensity(record)
