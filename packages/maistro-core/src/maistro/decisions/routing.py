"""Two-trigger cache-sticky routing coordinator."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum

from maistro.classifier.logging import ClassifierLogger
from maistro.decisions.linear_ts import LinearThompsonSamplingHead
from maistro.decisions.scorer import DeterministicFallbackScorer
from maistro.decisions.speculative import SpeculativeBuffer
from maistro.decisions.types import (
    DecisionContext,
    DecisionFamily,
    DecisionPropensityRecord,
    PreferenceHeadState,
    RoutingCandidate,
)
from maistro.decisions.utility import preference_multiplier
from maistro.types.config import RoutingConfig
from maistro.types.model import ModelCandidate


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
        scorer: DeterministicFallbackScorer | None = None,
        head: LinearThompsonSamplingHead | None = None,
        classifier_logger: ClassifierLogger | None = None,
        mode: RoutingMode | None = None,
    ) -> None:
        self._scorer = scorer or DeterministicFallbackScorer()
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

    def apply_preference_to_router_score(
        self,
        base_score: float,
        ctx: DecisionContext,
        state_theta: list[float] | None = None,
    ) -> float:
        cold = self._head.cold_start()
        theta = state_theta or cold.theta
        features = self._features(ctx)
        utility_state = PreferenceHeadState(
            theta=list(theta),
            precision=list(cold.precision),
            version=cold.version,
            global_prior=list(cold.global_prior),
            updated_at=cold.updated_at,
        )
        mult = preference_multiplier(1.0, self._head.utility(utility_state, features))
        return base_score * mult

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


def score_with_preference(
    *,
    model_id: str,
    model_cfg: object,
    provider_cfg: object,
    intent: object,
    routing_cfg: RoutingConfig,
    usage_pct: float,
    preference_multiplier_value: float = 1.0,
) -> ModelCandidate | None:
    """Score via router/scorer with optional bounded personalization multiplier."""
    # Imported here, not at module top: maistro.router.scorer reads its
    # multiplier bounds from maistro.decisions.utility, and importing that runs
    # this package's __init__, which imports this module.
    from maistro.router.scorer import score_candidate

    return score_candidate(
        model_id=model_id,
        model_cfg=model_cfg,  # type: ignore[arg-type]
        provider_cfg=provider_cfg,  # type: ignore[arg-type]
        intent=intent,  # type: ignore[arg-type]
        routing_cfg=routing_cfg,
        usage_pct=usage_pct,
        preference_multiplier=preference_multiplier_value,
    )
