"""DecisionScorer implementations."""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from maistro.decisions.executor import run_with_timeout
from maistro.decisions.types import (
    DecisionContext,
    DecisionFamily,
    RoutingCandidate,
    ScoredDecision,
    ScoredOption,
)

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_MS = 100.0

#: `ScoredDecision.fallback_reason` values the sidecar scorer sets when the
#: deterministic scorer answered in its place.
SIDECAR_TIMEOUT_REASON = "sidecar_timeout"
SIDECAR_ERROR_REASON = "sidecar_error"
#: The same, for an in-process ONNX session that overran its budget.
ONNX_TIMEOUT_REASON = "onnx_timeout"


def _deterministic_score(ctx: DecisionContext, candidate: RoutingCandidate) -> ScoredOption:
    """Heuristic log-odds from tier, complexity, and tool mount pressure."""
    tier_rank = {"small": 0.0, "medium": 0.35, "large": 0.7, "frontier": 1.0}.get(
        candidate.tier, 0.2
    )
    complexity_boost = {"simple": 0.0, "moderate": 0.25, "complex": 0.5}.get(
        ctx.complexity_label, 0.0
    )
    tool_boost = 0.4 if ctx.mounted_tool_hash else 0.0
    short_hard = 0.15 if ctx.word_count < 15 and complexity_boost > 0 else 0.0
    log_odds = (
        tier_rank
        + complexity_boost
        + tool_boost
        + short_hard
        + math.log(max(candidate.quality, 0.05))
    )
    confidence = min(0.99, 0.5 + abs(log_odds) / 4.0)
    reasons: list[str] = []
    if tool_boost:
        reasons.append("high_precision_tool_pack")
    if short_hard:
        reasons.append("short_prompt_semantic_escalation")
    if complexity_boost:
        reasons.append(f"complexity_{ctx.complexity_label}")
    reasons.append(f"tier_{candidate.tier}")
    return ScoredOption(
        option_id=candidate.model_id,
        log_odds=log_odds,
        confidence=confidence,
        reasons=tuple(reasons),
    )


def build_scored_decision(
    ctx: DecisionContext,
    candidates: list[RoutingCandidate],
    *,
    family: DecisionFamily = DecisionFamily.COORDINATOR_TIER,
    fallback_reason: str | None = None,
) -> ScoredDecision:
    if not candidates:
        raise ValueError("candidates required")
    options = tuple(_deterministic_score(ctx, c) for c in candidates)
    chosen = max(options, key=lambda o: o.log_odds)
    # Softmax propensity for logging / IPS
    logits = [o.log_odds for o in options]
    max_l = max(logits)
    exps = [math.exp(v - max_l) for v in logits]
    total = sum(exps)
    propensity = exps[options.index(chosen)] / total if total > 0 else 1.0
    return ScoredDecision(
        family=family,
        options=options,
        chosen_id=chosen.option_id,
        propensity=propensity,
        fallback_reason=fallback_reason,
    )


class DeterministicFallbackScorer:
    """Always-available CPU scorer (also used on timeout)."""

    async def score(
        self,
        ctx: DecisionContext,
        candidates: list[RoutingCandidate],
    ) -> ScoredDecision:
        return build_scored_decision(ctx, candidates)


class SidecarDecisionScorer:
    """HTTP sidecar scorer with timeout fallback."""

    def __init__(
        self,
        *,
        post_json: Callable[[str, dict[str, Any]], dict[str, Any]],
        endpoint: str,
        timeout_ms: float = DEFAULT_TIMEOUT_MS,
        fallback: DeterministicFallbackScorer | None = None,
    ) -> None:
        self._post_json = post_json
        self._endpoint = endpoint
        self._timeout_ms = timeout_ms
        self._fallback = fallback or DeterministicFallbackScorer()

    async def score(
        self,
        ctx: DecisionContext,
        candidates: list[RoutingCandidate],
    ) -> ScoredDecision:
        payload = {
            "user_id": ctx.user_id,
            "workspace_id": ctx.workspace_id,
            "candidates": [
                {
                    "model_id": c.model_id,
                    "tier": c.tier,
                    "quality": c.quality,
                    "provider": c.provider,
                }
                for c in candidates
            ],
            "context": {
                "mounted_tool_hash": ctx.mounted_tool_hash,
                "complexity": ctx.complexity_label,
                "word_count": ctx.word_count,
                "priority": ctx.priority,
            },
        }

        def _call() -> dict[str, Any]:
            return self._post_json(self._endpoint, payload)

        try:
            body = await run_with_timeout(_call, timeout_ms=self._timeout_ms)
        except (TimeoutError, OSError, json.JSONDecodeError, KeyError, ValueError) as exc:
            # The reason travels on the decision, not only in the log: a caller
            # that records propensity can then tell a scored choice from one the
            # deterministic fallback made because the sidecar did not answer.
            reason = (
                SIDECAR_TIMEOUT_REASON
                if isinstance(exc, TimeoutError)
                else f"{SIDECAR_ERROR_REASON}:{type(exc).__name__}"
            )
            logger.warning("sidecar decision scorer failed (%s): %s", reason, exc)
            decision = await self._fallback.score(ctx, candidates)
            return replace(decision, fallback_reason=reason)
        options = tuple(
            ScoredOption(
                option_id=str(item["model_id"]),
                log_odds=float(item["log_odds"]),
                confidence=float(item.get("confidence", 0.5)),
                abstain=bool(item.get("abstain", False)),
                reasons=tuple(str(r) for r in item.get("reasons", ())),
            )
            for item in body.get("options", [])
        )
        chosen_id = str(body.get("chosen_id", options[0].option_id if options else ""))
        propensity = float(body.get("propensity", 1.0))
        return ScoredDecision(
            family=DecisionFamily(body.get("family", DecisionFamily.COORDINATOR_TIER.value)),
            options=options,
            chosen_id=chosen_id,
            propensity=propensity,
        )


@dataclass(frozen=True, slots=True)
class OnnxCpuDecisionScorer:
    """Fixture-friendly ONNX wrapper; session injected for tests."""

    session_runner: Callable[[list[float]], list[float]]
    feature_dim: int = 8
    timeout_ms: float = DEFAULT_TIMEOUT_MS

    async def score(
        self,
        ctx: DecisionContext,
        candidates: list[RoutingCandidate],
    ) -> ScoredDecision:
        features = [
            float(ctx.word_count),
            float(len(ctx.mounted_tool_hash)),
            float(hash(ctx.complexity_label) % 7),
            float(hash(ctx.widget_fingerprint) % 13),
        ]
        while len(features) < self.feature_dim:
            features.append(0.0)
        model_input = features[: self.feature_dim]

        def _infer() -> list[float]:
            return self.session_runner(model_input)

        # Inference is CPU-bound: it runs on the executor, under the same
        # budget as the sidecar, so a slow session cannot stall the event loop.
        try:
            logits = await run_with_timeout(_infer, timeout_ms=self.timeout_ms)
        except TimeoutError:
            logger.warning("onnx decision scorer exceeded %.0f ms", self.timeout_ms)
            return build_scored_decision(ctx, candidates, fallback_reason=ONNX_TIMEOUT_REASON)
        options: list[ScoredOption] = []
        for idx, candidate in enumerate(candidates):
            log_odds = logits[idx] if idx < len(logits) else 0.0
            options.append(
                ScoredOption(
                    option_id=candidate.model_id,
                    log_odds=float(log_odds),
                    confidence=0.75,
                    reasons=("onnx_cpu",),
                )
            )
        merged = tuple(
            ScoredOption(
                option_id=options[i].option_id,
                log_odds=options[i].log_odds,
                confidence=options[i].confidence,
                reasons=options[i].reasons,
            )
            for i in range(len(options))
        )
        chosen = max(merged, key=lambda o: o.log_odds)
        logits_vals = [o.log_odds for o in merged]
        max_l = max(logits_vals)
        exps = [math.exp(v - max_l) for v in logits_vals]
        total = sum(exps)
        propensity = exps[merged.index(chosen)] / total if total > 0 else 1.0
        return ScoredDecision(
            family=DecisionFamily.COORDINATOR_TIER,
            options=merged,
            chosen_id=chosen.option_id,
            propensity=propensity,
        )
