"""Named tests for the Factory pack-promotion evidence gate (#2832).

The acceptance criteria map to these tests by name:

- "A promoted pack without an evidence bundle is refused"
  -> ``test_promoted_pack_without_evidence_bundle_is_refused``
  (plus ``test_evidence_bundle_with_an_empty_field_is_refused`` for each
  incomplete-bundle shape).
- "An adversarial review is recorded for every ``preferred`` promotion"
  -> ``test_preferred_promotion_without_a_recorded_review_is_refused``,
  ``test_preferred_promotion_with_a_failed_review_is_refused``,
  ``test_preferred_promotion_with_an_anonymous_review_is_refused``.
- Regression fences for the passing shapes:
  ``test_preferred_promotion_with_evidence_and_multi_model_review_passes``,
  ``test_candidate_promotion_still_requires_the_evidence_bundle``,
  ``test_unknown_tier_is_refused``.
"""

from __future__ import annotations

import pytest

from maistro.factory.promotion import (
    PREFERRED_TIER,
    PROMOTION_TIERS,
    AdversarialReviewRecord,
    EvidenceBundle,
    ScoreEntry,
    evidence_bundle_is_complete,
    promote_pack,
    review_is_recorded,
)

BUNDLE = EvidenceBundle(
    eval_hash="a" * 64,
    scores=(ScoreEntry(name="pass_rate", value=0.93),),
    seed=1729,
    model="gateway/model-a",
    cost_micros=4_200,
)

REVIEW = AdversarialReviewRecord(
    reviewers=("adversary-model-1", "adversary-model-2"),
    passed=True,
)


def test_promoted_pack_without_evidence_bundle_is_refused() -> None:
    verdict = promote_pack("pub.pack", tier=PREFERRED_TIER, evidence=None)
    assert not verdict.ok
    assert "without an evidence bundle" in verdict.reason


def test_evidence_bundle_with_an_empty_field_is_refused() -> None:
    cases = [
        EvidenceBundle(eval_hash="", scores=BUNDLE.scores, seed=1, model="m", cost_micros=1),
        EvidenceBundle(eval_hash="h", scores=(), seed=1, model="m", cost_micros=1),
        EvidenceBundle(
            eval_hash="h",
            scores=(ScoreEntry(name="", value=1.0),),
            seed=1,
            model="m",
            cost_micros=1,
        ),
        EvidenceBundle(
            eval_hash="h",
            scores=(ScoreEntry(name="s", value=float("nan")),),
            seed=1,
            model="m",
            cost_micros=1,
        ),
        EvidenceBundle(eval_hash="h", scores=BUNDLE.scores, seed=1, model="", cost_micros=1),
        EvidenceBundle(eval_hash="h", scores=BUNDLE.scores, seed=1, model="m", cost_micros=-1),
    ]
    for bundle in cases:
        verdict = evidence_bundle_is_complete(bundle)
        assert not verdict.ok, f"incomplete bundle accepted: {bundle}"
        assert "evidence" in verdict.reason


def test_candidate_promotion_still_requires_the_evidence_bundle() -> None:
    # No tier skips the bundle: the criterion is about *every* promotion.
    verdict = promote_pack("pub.pack", tier="candidate", evidence=None)
    assert not verdict.ok
    assert "without an evidence bundle" in verdict.reason
    ok = promote_pack("pub.pack", tier="candidate", evidence=BUNDLE)
    assert ok.ok


def test_preferred_promotion_without_a_recorded_review_is_refused() -> None:
    verdict = promote_pack("pub.pack", tier=PREFERRED_TIER, evidence=BUNDLE, review=None)
    assert not verdict.ok
    assert "without a recorded adversarial review" in verdict.reason


def test_preferred_promotion_with_a_failed_review_is_refused() -> None:
    verdict = promote_pack(
        "pub.pack",
        tier=PREFERRED_TIER,
        evidence=BUNDLE,
        review=AdversarialReviewRecord(reviewers=("adversary-model-1",), passed=False),
    )
    assert not verdict.ok
    assert "did not pass" in verdict.reason


def test_preferred_promotion_with_an_anonymous_review_is_refused() -> None:
    verdict = promote_pack(
        "pub.pack",
        tier=PREFERRED_TIER,
        evidence=BUNDLE,
        review=AdversarialReviewRecord(reviewers=(), passed=True),
    )
    assert not verdict.ok
    assert "must name its reviewer models" in verdict.reason


def test_preferred_promotion_with_evidence_and_multi_model_review_passes() -> None:
    verdict = promote_pack("pub.pack", tier=PREFERRED_TIER, evidence=BUNDLE, review=REVIEW)
    assert verdict.ok, verdict.reason
    assert "adversary-model-1" in verdict.reason and "adversary-model-2" in verdict.reason


def test_unknown_tier_is_refused() -> None:
    verdict = promote_pack("pub.pack", tier="best", evidence=BUNDLE, review=REVIEW)
    assert not verdict.ok
    assert "unknown promotion tier" in verdict.reason


def test_review_predicate_refuses_absent_and_failed_records() -> None:
    assert not review_is_recorded(None).ok
    assert not review_is_recorded(AdversarialReviewRecord(reviewers=("m",), passed=False)).ok
    assert not review_is_recorded(AdversarialReviewRecord(reviewers=(), passed=True)).ok
    assert review_is_recorded(REVIEW).ok


def test_tier_vocabulary_is_exactly_the_gated_set() -> None:
    assert PROMOTION_TIERS == ("candidate", "preferred")
    assert PREFERRED_TIER in PROMOTION_TIERS


@pytest.mark.parametrize("tier", PROMOTION_TIERS)
def test_every_tier_names_the_pack_it_promotes(tier: str) -> None:
    verdict = promote_pack("", tier=tier, evidence=BUNDLE, review=REVIEW)
    assert not verdict.ok
    assert "must name the pack" in verdict.reason
