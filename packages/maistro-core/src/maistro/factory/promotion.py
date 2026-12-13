"""Pack promotion is eval-gated and evidence-carrying (#2832).

The Factory's job is promotion, and promotion is where trust is minted, so
the quality practice that made the fleet trustworthy applies here
(#2832, adopting the CodeSaber practice without porting CodeSaber):

- **An evidence bundle rides with every promoted pack** — eval hash, scores,
  seed, model and cost. A score in prose is a claim; a bundle is a
  falsifiable artifact (the same reasoning that made benchmark publication a
  manifest, not a table: :mod:`maistro_evolve.evidence_manifest`). A pack
  promoted without one is refused — there is no tier that skips it.
- **A ``preferred`` promotion additionally carries a recorded multi-model
  adversarial review.** ``preferred`` is the tier the fleet routes work to,
  so it is exactly the tier an anonymous or absent review must not reach.
  The record names the reviewer models and whether the review passed;
  certification already refuses anonymous verification for the same reason
  (:class:`maistro.factory.certification.AdversarialVerify`).

Pure predicates over evidence records, like the rest of this package: no
runtime wiring, no competing execution authority. Canonical execution remains
``Goal -> Graph -> Run -> NodeRun -> Attempt``; promotion reads evidence that
spine produced and never schedules, owns, or replays it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from maistro.factory.verdicts import Verdict

#: The eval-gated promotion tiers. ``preferred`` is the tier a fleet routes
#: work to; it carries the adversarial-review requirement on top of the
#: evidence bundle every tier needs.
PROMOTION_TIERS: tuple[str, ...] = ("candidate", "preferred")
#: The tier that requires a recorded adversarial review before promotion.
PREFERRED_TIER = "preferred"


@dataclass(frozen=True, slots=True)
class ScoreEntry:
    """One named score from the eval run behind the bundle."""

    name: str
    value: float


@dataclass(frozen=True, slots=True)
class EvidenceBundle:
    """The measured evidence a promotion carries (issue #2832).

    Every field is the record of one real eval run: which corpus (``eval_hash``,
    the run's content hash), what it measured (``scores``), how to replay it
    (``seed``), which model produced it (``model``), and what the run cost
    (``cost_micros``, the same reporting column :class:`EvalOutcome` uses —
    a column, never a penalty). Nothing here is optional after construction:
    a bundle with an empty field is an incomplete bundle, and the refusal
    rules below read incompleteness as absence.
    """

    eval_hash: str
    scores: tuple[ScoreEntry, ...]
    seed: int
    model: str
    cost_micros: int


@dataclass(frozen=True, slots=True)
class AdversarialReviewRecord:
    """One recorded adversarial review, attributed to named reviewer models.

    ``reviewers`` is the accountable actor set — a multi-model review names
    every model that attacked the candidate. An empty tuple is an anonymous
    review, and an anonymous review is no review, the same rule
    :class:`~maistro.factory.certification.AdversarialVerify` enforces for
    certification.
    """

    reviewers: tuple[str, ...]
    passed: bool


def evidence_bundle_is_complete(bundle: EvidenceBundle | None) -> Verdict:
    """A promotion carries evidence only when the bundle is whole.

    ``None`` is the absent bundle — the refusal the acceptance criterion
    names. A present bundle with an unnamed corpus, no scores, no replayable
    seed, an unnamed model, or a negative cost is the same refusal with the
    defect named: an incomplete bundle cannot tell a reviewer what the
    promotion was measured by.
    """
    if bundle is None:
        return Verdict(ok=False, reason="a promoted pack without an evidence bundle is refused")
    if not bundle.eval_hash:
        return Verdict(ok=False, reason="evidence bundle must name the eval hash of its run")
    if not bundle.scores:
        return Verdict(ok=False, reason="evidence bundle must carry the eval run's scores")
    for score in bundle.scores:
        if not score.name:
            return Verdict(ok=False, reason="every evidence score must carry its metric name")
        if not math.isfinite(score.value):
            return Verdict(
                ok=False,
                reason=f"evidence score {score.name!r} must be a finite number",
            )
    if not bundle.model:
        return Verdict(ok=False, reason="evidence bundle must name the model that ran the eval")
    if bundle.cost_micros < 0:
        return Verdict(ok=False, reason="evidence bundle cost must not be negative")
    return Verdict(
        ok=True,
        reason=(
            f"eval {bundle.eval_hash} on {bundle.model} "
            f"({len(bundle.scores)} scores, seed {bundle.seed})"
        ),
    )


def review_is_recorded(review: AdversarialReviewRecord | None) -> Verdict:
    """A ``preferred`` promotion needs a passing review by named reviewers.

    Absent, failed, or anonymous (no reviewer model named) each refuse: the
    acceptance criterion is that an adversarial review *is recorded*, and a
    record nobody signed is not a record.
    """
    if review is None:
        return Verdict(
            ok=False,
            reason="a preferred promotion without a recorded adversarial review is refused",
        )
    if not review.passed:
        return Verdict(ok=False, reason="the recorded adversarial review did not pass")
    if not review.reviewers:
        return Verdict(
            ok=False,
            reason="a recorded adversarial review must name its reviewer models",
        )
    return Verdict(
        ok=True,
        reason=f"adversarial review passed ({', '.join(review.reviewers)})",
    )


def promote_pack(
    pack_id: str,
    *,
    tier: str,
    evidence: EvidenceBundle | None,
    review: AdversarialReviewRecord | None = None,
) -> Verdict:
    """Promote a pack only when its evidence (and, for ``preferred``, its
    adversarial review) is on record.

    Refusal order mirrors what each tier owes: an unnamed pack is refused
    first, an unknown tier next (a tier outside the gated set would be a
    promotion that bypassed the gate by spelling), then the evidence bundle
    every tier needs, then — only for ``preferred`` — the recorded
    multi-model adversarial review.
    """
    if not pack_id:
        return Verdict(ok=False, reason="promotion must name the pack it promotes")
    if tier not in PROMOTION_TIERS:
        return Verdict(
            ok=False,
            reason=f"unknown promotion tier {tier!r}; known tiers are {PROMOTION_TIERS}",
        )
    evidence_verdict = evidence_bundle_is_complete(evidence)
    if not evidence_verdict.ok:
        return evidence_verdict
    if tier == PREFERRED_TIER:
        review_verdict = review_is_recorded(review)
        if not review_verdict.ok:
            return review_verdict
        return Verdict(
            ok=True,
            reason=(
                f"pack {pack_id!r} promoted to {tier} on {evidence_verdict.reason}; "
                f"{review_verdict.reason}"
            ),
        )
    return Verdict(
        ok=True, reason=f"pack {pack_id!r} promoted to {tier} on {evidence_verdict.reason}"
    )


__all__ = [
    "PREFERRED_TIER",
    "PROMOTION_TIERS",
    "AdversarialReviewRecord",
    "EvidenceBundle",
    "ScoreEntry",
    "evidence_bundle_is_complete",
    "promote_pack",
    "review_is_recorded",
]
