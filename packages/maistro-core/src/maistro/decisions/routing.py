"""Two-trigger cache-sticky routing coordinator."""

from __future__ import annotations

import hashlib
import logging
import math
import os
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING

from maistro.classifier.logging import ClassifierLogger
from maistro.decisions.linear_ts import PREFERENCE_FEATURE_DIM, LinearThompsonSamplingHead
from maistro.decisions.propensity import ExploredKey, explored_choice_probability
from maistro.decisions.scorer import DeterministicFallbackScorer, build_scored_decision
from maistro.decisions.speculative import SpeculativeBuffer
from maistro.decisions.types import (
    DecisionContext,
    DecisionFamily,
    DecisionPropensityRecord,
    RoutingCandidate,
)

if TYPE_CHECKING:
    from maistro.decisions.types import PreferenceHeadState, ScoredDecision, ScoredOption
    from maistro.protocols.decision import DecisionScorer, PreferenceStore

logger = logging.getLogger(__name__)


class RoutingMode(StrEnum):
    LIVE = "live"
    SHADOW = "shadow"


CACHE_ESCALATION_MARGIN = 0.35


def candidate_features(model_id: str, *, feature_dim: int) -> list[float]:
    """φ(o): the feature vector a preference head sees for one routing option.

    A head can only prefer one model over another if the two differ in the
    features it is evaluated on, and the context features (word count, tool
    hash, ...) are the same for every candidate. Each model id therefore maps to
    a fixed unit-length ±1/√d code. Feedback recorded on a model's own vector
    raises that model's utility more than any other model's, because another
    model's code overlaps it by less than the whole. The code comes from
    SHA-256, not ``hash()``, because a saved head must mean the same thing after
    a restart; its signs are the digest's bits read from the low end, so a
    narrower code is the leading part of a wider one.

    Two ids share the whole code with probability 2**-feature_dim, and a head
    then always rates them alike. Among n ids the chance that some pair does is
    about 1 - exp(-n(n-1) / 2**(feature_dim + 1)): about one half for 20 ids at
    8 coordinates, which is why heads are `PREFERENCE_FEATURE_DIM` wide. Codes
    that differ in a few coordinates still overlap strongly, so a pinned model's
    neighbour can reach the same capped multiplier; `_rank` gives that tie to
    the model the head rates higher.
    """
    digest = hashlib.sha256(model_id.encode("utf-8", errors="surrogatepass")).digest()
    bits = int.from_bytes(digest, "big")
    scale = feature_dim**-0.5
    return [scale if (bits >> (i % 256)) & 1 else -scale for i in range(feature_dim)]


@dataclass
class StagedRoutingSnapshot:
    chosen_model_id: str
    reason: str
    #: Probability that the policy which produced this snapshot picks `chosen_model_id`.
    propensity: float
    preference_multiplier: float
    sticky_coordinator: str | None


@dataclass(frozen=True, slots=True)
class _Ranking:
    """What `_rank` decided, and how likely its policy was to decide it."""

    chosen_id: str
    #: The scorer's own pick among the candidates, before any preference.
    scorer_choice: str
    #: The scorer's options that are candidates, in the scorer's order.
    options: tuple[ScoredOption, ...]
    multipliers: dict[str, float]
    #: Probability that this ranking picks `chosen_id`: the scorer's own when its
    #: choice stood unchanged, 1.0 for an argmax over fixed multipliers, and the
    #: probability of the exploration draw otherwise.
    propensity: float


class DecisionRoutingCoordinator:
    def __init__(
        self,
        *,
        scorer: DecisionScorer | None = None,
        head: LinearThompsonSamplingHead | None = None,
        preference_store: PreferenceStore | None = None,
        classifier_logger: ClassifierLogger | None = None,
        mode: RoutingMode | None = None,
    ) -> None:
        self._scorer: DecisionScorer = scorer or DeterministicFallbackScorer()
        self._head = head or LinearThompsonSamplingHead(feature_dim=PREFERENCE_FEATURE_DIM)
        self._preference_store = preference_store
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

    async def _load_head(self, user_id: str) -> PreferenceHeadState:
        """The caller's saved head, or the cold-start prior when there is none to read.

        A user with no saved head gets the store's cold start. A store that
        cannot be read must not stop routing: the choice falls back to the same
        prior and the failure is logged (by type only; a driver message can
        carry connection details).
        """
        if self._preference_store is None:
            return self._head.cold_start()
        try:
            return await self._preference_store.load_head(user_id)
        except Exception as exc:
            logger.warning(
                "preference head unreadable (%s); routing on the cold-start prior",
                type(exc).__name__,
            )
            return self._head.cold_start()

    @staticmethod
    def _among_candidates(
        ctx: DecisionContext, candidates: list[RoutingCandidate], decision: ScoredDecision
    ) -> tuple[list[ScoredOption], str, float]:
        """The scorer's options that are candidates, its pick among them, and that pick's propensity.

        Candidates arrive already filtered by policy and quota, so a scorer option
        outside them is dropped, and each candidate keeps the scorer's first entry
        for it. The scorer's own choice and propensity stand only when its options
        were exactly distinct candidates. Otherwise its probability describes a
        draw over options this coordinator cannot route to (or counts one twice),
        not the policy that results: every draw of a dropped option would land
        somewhere else. So the best remaining option is taken deterministically,
        with propensity 1.0. A scorer that names none of the candidates is replaced
        by the deterministic scorer, as a failing sidecar is.
        """
        eligible = {c.model_id for c in candidates}
        first: dict[str, ScoredOption] = {}
        for option in decision.options:
            if option.option_id in eligible:
                first.setdefault(option.option_id, option)
        scored = list(first.values())
        if not scored:
            scored = list(build_scored_decision(ctx, candidates, family=decision.family).options)
        elif len(scored) == len(decision.options) and decision.chosen_id in first:
            return scored, decision.chosen_id, decision.propensity
        return scored, max(scored, key=lambda o: o.log_odds).option_id, 1.0

    def _rank(
        self,
        ctx: DecisionContext,
        candidates: list[RoutingCandidate],
        decision: ScoredDecision,
        state: PreferenceHeadState,
        *,
        explore: bool,
    ) -> _Ranking:
        """The candidate the user's head ranks first, each multiplier, and its propensity.

        Only the candidates handed in can be chosen (`_among_candidates`). The
        scorer's log-odds are shifted by ln(multiplier), the bounded
        ``exp(clip(β·θᵀφ(o), ±ln 2))`` of the user's head (ADR-121626-ebe5), so a
        learned preference moves an option by at most a factor of two. ``explore``
        is a Thompson draw around the head; it is off for P0 whatever is asked,
        as the head enforces. When nothing was drawn and no multiplier departs
        from neutral, the scorer's own choice stands unchanged.

        Equal keys go to the option the head rates higher, by its own β·θᵀφ
        before the clip, and only then to the earlier option. Without that, a
        pinned model's neighbour, whose code overlaps the pinned one's, reaches
        the same capped multiplier once enough pins push both past the cap, and
        from then on the earlier-listed of the two wins every staging.

        The propensity is the probability that this ranking picks what it
        picked: the scorer's own when its choice stands, 1.0 for an argmax
        over fixed multipliers, and for a draw the exact probability over the
        same posterior (`explored_choice_probability`).
        """
        scored, scorer_choice, scorer_propensity = self._among_candidates(ctx, candidates, decision)
        features = [
            candidate_features(o.option_id, feature_dim=self._head.feature_dim) for o in scored
        ]
        moments = [
            self._head.exploration_moments(state, phi, priority=ctx.priority, explore=explore)
            for phi in features
        ]
        multipliers = {
            o.option_id: self._head.sample_multiplier(
                state, phi, priority=ctx.priority, explore=explore
            )
            for o, phi in zip(scored, features, strict=True)
        }
        drawn = any(sd > 0.0 for _mean, sd in moments)
        if not drawn and all(m == 1.0 for m in multipliers.values()):
            return _Ranking(
                scorer_choice, scorer_choice, tuple(scored), multipliers, scorer_propensity
            )
        best = max(
            range(len(scored)),
            key=lambda i: (
                scored[i].log_odds + math.log(multipliers[scored[i].option_id]),
                moments[i][0],
            ),
        )
        keys = [
            ExploredKey(base=o.log_odds, mean=mean, sd=sd)
            for o, (mean, sd) in zip(scored, moments, strict=True)
        ]
        propensity = explored_choice_probability(keys, best) if drawn else 1.0
        return _Ranking(
            scored[best].option_id, scorer_choice, tuple(scored), multipliers, propensity
        )

    @staticmethod
    def _held(ctx: DecisionContext, candidates: list[RoutingCandidate]) -> str | None:
        """The held coordinator, only while it is still among the eligible candidates.

        Candidates arrive already filtered by policy and quota. A coordinator
        that has dropped out of them was filtered out and must not be kept for
        cache warmth.
        """
        held = ctx.coordinator_tier
        return held if held in {c.model_id for c in candidates} else None

    async def on_context_change(
        self, ctx: DecisionContext, candidates: list[RoutingCandidate]
    ) -> StagedRoutingSnapshot:
        """Trigger 1 — restage before the user sends a message.

        The staged choice is a best guess the user watches and a cache is warmed
        for, so it follows the mean of the user's saved head and takes no
        exploration draw; Trigger 2 is where exploration happens.
        """
        fp = self._fingerprint(ctx)
        prior_fp = self._fingerprints.get(ctx.session_id)
        sticky = self._held(ctx, candidates)
        decision = await self._scorer.score(ctx, candidates)
        state = await self._load_head(ctx.user_id)
        ranking = self._rank(ctx, candidates, decision, state, explore=False)
        # The reasons the scorer gave for the option this ranking chose, not for
        # whichever option it happened to list first.
        lead = next(o.reasons for o in ranking.options if o.option_id == ranking.chosen_id)
        escalate = (
            prior_fp is not None and prior_fp != fp and any("high_precision" in r for r in lead)
        )
        if sticky and not escalate:
            # Keeping the held coordinator is not a draw: it is kept every time.
            chosen, propensity = sticky, 1.0
            reason = "cache_sticky_hysteresis"
        else:
            chosen, propensity = ranking.chosen_id, ranking.propensity
            if chosen != ranking.scorer_choice:
                reason = "learned_preference"
            else:
                reason = lead[0] if lead else "scored"
        self._fingerprints[ctx.session_id] = fp
        snapshot = StagedRoutingSnapshot(
            chosen_model_id=chosen,
            reason=reason,
            propensity=propensity,
            preference_multiplier=ranking.multipliers.get(chosen, 1.0),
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
        """Trigger 2 — parallel decision with cheap-only speculation.

        Off P0 the choice is a Thompson draw, so the snapshot's propensity is the
        probability of that draw picking it. A model staged by Trigger 1 counts
        only while it is still a candidate: one that policy or quota has since
        filtered out is neither kept (shadow mode) nor used as the speculation
        baseline, exactly as if nothing had been staged.
        """
        buffer = SpeculativeBuffer()
        decision = await self._scorer.score(ctx, candidates)
        state = await self._load_head(ctx.user_id)
        ranking = self._rank(ctx, candidates, decision, state, explore=True)
        chosen = ranking.chosen_id
        mult = ranking.multipliers.get(chosen, 1.0)
        staged = self._staged.get(ctx.session_id)
        if staged is not None and staged.chosen_model_id not in {c.model_id for c in candidates}:
            staged = None
        if staged and staged.chosen_model_id in cheap_model_ids:
            escalate = chosen != staged.chosen_model_id and mult > 1.0 + CACHE_ESCALATION_MARGIN
        else:
            escalate = chosen not in cheap_model_ids
        buffer.resolve(escalate)
        if self._mode is RoutingMode.SHADOW and staged is not None:
            # Keeping the staged model is not a draw, whatever chose it earlier.
            snapshot = replace(staged, propensity=1.0)
        else:
            snapshot = StagedRoutingSnapshot(
                chosen_model_id=chosen,
                reason="parallel_send_escalation" if escalate else "parallel_send_commit",
                propensity=ranking.propensity,
                preference_multiplier=mult,
                sticky_coordinator=self._held(ctx, candidates),
            )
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
