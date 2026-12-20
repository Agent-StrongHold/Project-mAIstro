---
inventory-delta:
  packages/maistro-core/tests: +10
---
# 3088-nightly-promotion-incumbent

Ten node IDs added to `packages/maistro-core/tests/decisions/test_nightly_refit_and_promotion.py`
(twelve collected before, twenty-two after) when the nightly refit's promotion gate stopped
comparing a candidate with its own holdout loss and began scoring the incumbent head on the
same holdout. Nothing was removed or moved between suites, and no existing test was edited.

- `test_nightly_refit_refuses_a_head_worse_than_the_incumbent` is the reported case: an
  incumbent that predicts both events exactly, and a refit whose holdout loss (0.0564) is
  past the 0.05 margin while its ECE (0.0061) is well under the cap.
- `test_nightly_refit_promotes_a_head_that_beats_the_incumbent` and
  `test_nightly_refit_promotes_a_first_head_that_beats_the_neutral_prior` guard against the
  gate refusing a genuine improvement.
- `test_nightly_refit_scores_a_first_head_against_the_neutral_prior` pins the cold-start
  rule: with no saved head the store returns the zero-theta head, which is the incumbent, so
  a first head cannot regress against it by more than the margin.
- `test_a_supplied_baseline_replaces_the_incumbent_comparison` keeps the caller-supplied
  baseline working.
- `test_evaluating_a_head_uses_the_holdout_the_refit_uses` ties `evaluate_head` to the
  refit's split and loss.
- `test_the_promotion_reason_names_the_comparison_made` pins the verdict text.
  `test_nightly_refit_logs_which_head_it_was_compared_with` (two parameters) and
  `test_nightly_refit_logs_a_supplied_baseline_as_such` pin that the nightly job logs that
  reason with the head it was compared against.
