"""DecisionScorer implementations."""

from __future__ import annotations

import hashlib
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
#: The sidecar answered, but the payload was not a usable scoring answer. The
#: reason is `<this>:<kind>` where `kind` is a fixed label for the class of
#: failure (`score`, `family`, `options_empty`, ...); payload contents never
#: appear in it.
SIDECAR_INVALID_PAYLOAD_REASON = f"{SIDECAR_ERROR_REASON}:invalid_payload"
#: The same, for an in-process ONNX session that overran its budget.
ONNX_TIMEOUT_REASON = "onnx_timeout"

#: The scorer's own selection is deterministic argmax over `log_odds` (ties go to
#: the earliest candidate): the same input always picks the same option. The
#: probability that the scorer picks the option it did pick is therefore exactly
#: 1.0. A softmax over the log-odds is not a selection probability here, because
#: nothing is ever sampled from it; logging one would bias every
#: inverse-propensity estimate built on the records. This is the scorer's
#: propensity only: a caller that changes the choice records its own (the routing
#: coordinator's Send trigger draws around the preference head and records the
#: probability of that draw, `maistro.decisions.propensity`).
_ARGMAX_PROPENSITY = 1.0

#: Bucket counts for the two categorical ONNX inputs.
_COMPLEXITY_BUCKETS = 7
_WIDGET_BUCKETS = 13


def _stable_bucket(text: str, buckets: int) -> int:
    """Map a categorical string to a bucket, identically in every process.

    The built-in `hash()` is salted per process (`PYTHONHASHSEED`), so the same
    context gave different ONNX inputs across workers and restarts, and a model
    could not be trained against, or replayed with, the values it was served.
    A SHA-256 digest does not depend on the process. `surrogatepass` keeps a
    lone surrogate in user-supplied text from raising where `hash()` did not.
    """
    digest = hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).digest()
    return int.from_bytes(digest[:8], "big") % buckets


def onnx_context_features(ctx: DecisionContext) -> list[float]:
    """The context features an ONNX scorer is fed, before padding to `feature_dim`.

    This is the one encoder for these values: scoring uses it, and so must any
    training, refit, or replay code that builds inputs for the same model.

    The categorical encoding changed from `hash() % n` (which was never
    reproducible, so no model could have been trained on it) to a SHA-256 bucket.
    Any ONNX model exported against the old values must be retrained or
    re-exported against this encoder before it is served.
    """
    return [
        float(ctx.word_count),
        float(len(ctx.mounted_tool_hash)),
        float(_stable_bucket(ctx.complexity_label, _COMPLEXITY_BUCKETS)),
        float(_stable_bucket(ctx.widget_fingerprint, _WIDGET_BUCKETS)),
    ]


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
    return ScoredDecision(
        family=family,
        options=options,
        chosen_id=chosen.option_id,
        propensity=_ARGMAX_PROPENSITY,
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


class _SidecarPayloadError(ValueError):
    """The sidecar answered, but not with a usable scoring payload.

    `kind` is a fixed label for the class of failure. It is all that reaches the
    fallback reason and the log: nothing from the payload is echoed.
    """

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def _finite(value: Any, kind: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise _SidecarPayloadError(kind) from None
    if not math.isfinite(number):
        raise _SidecarPayloadError(kind)
    return number


def _parse_sidecar_option(item: object) -> ScoredOption:
    if not isinstance(item, dict):
        raise _SidecarPayloadError("option_shape")
    option_id = item.get("model_id")
    if not isinstance(option_id, str) or not option_id:
        raise _SidecarPayloadError("option_id")
    reasons = item.get("reasons", ())
    if not isinstance(reasons, list | tuple):
        raise _SidecarPayloadError("option_shape")
    return ScoredOption(
        option_id=option_id,
        log_odds=_finite(item.get("log_odds"), "score"),
        confidence=_finite(item.get("confidence", 0.5), "score"),
        abstain=bool(item.get("abstain", False)),
        reasons=tuple(str(r) for r in reasons),
    )


def _parse_sidecar_decision(body: object) -> ScoredDecision:
    """Validate a sidecar answer and build the decision, or raise `_SidecarPayloadError`.

    Every way the payload can be wrong (not an object, no options, an option
    without an id or a finite score, an unknown family, a chosen id the options
    do not contain, a propensity outside (0, 1]) raises the same error, so the
    caller has one place to fall back from.
    """
    if not isinstance(body, dict):
        raise _SidecarPayloadError("body_shape")
    raw_options = body.get("options")
    if not isinstance(raw_options, list):
        raise _SidecarPayloadError("options_shape")
    if not raw_options:
        raise _SidecarPayloadError("options_empty")
    options = tuple(_parse_sidecar_option(item) for item in raw_options)
    chosen_id = body.get("chosen_id", options[0].option_id)
    if not isinstance(chosen_id, str) or chosen_id not in {o.option_id for o in options}:
        raise _SidecarPayloadError("chosen_id")
    try:
        family = DecisionFamily(body.get("family", DecisionFamily.COORDINATOR_TIER.value))
    except ValueError:
        raise _SidecarPayloadError("family") from None
    propensity = _finite(body.get("propensity", 1.0), "propensity")
    if not 0.0 < propensity <= 1.0:
        raise _SidecarPayloadError("propensity")
    return ScoredDecision(
        family=family,
        options=options,
        chosen_id=chosen_id,
        propensity=propensity,
    )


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

        # The answer is parsed inside the guarded region: a sidecar that returns
        # valid JSON with an unusable scoring payload falls back exactly as one
        # that does not answer at all.
        try:
            body = await run_with_timeout(_call, timeout_ms=self._timeout_ms)
            return _parse_sidecar_decision(body)
        except (TimeoutError, OSError, json.JSONDecodeError, KeyError, ValueError) as exc:
            # The reason travels on the decision, not only in the log: a caller
            # that records propensity can then tell a scored choice from one the
            # deterministic fallback made because the sidecar did not answer.
            if isinstance(exc, TimeoutError):
                reason = SIDECAR_TIMEOUT_REASON
            elif isinstance(exc, _SidecarPayloadError):
                reason = f"{SIDECAR_INVALID_PAYLOAD_REASON}:{exc.kind}"
            else:
                reason = f"{SIDECAR_ERROR_REASON}:{type(exc).__name__}"
            logger.warning("sidecar decision scorer failed (%s): %s", reason, exc)
            decision = await self._fallback.score(ctx, candidates)
            return replace(decision, fallback_reason=reason)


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
        features = onnx_context_features(ctx)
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
        return ScoredDecision(
            family=DecisionFamily.COORDINATOR_TIER,
            options=merged,
            chosen_id=chosen.option_id,
            propensity=_ARGMAX_PROPENSITY,
        )
