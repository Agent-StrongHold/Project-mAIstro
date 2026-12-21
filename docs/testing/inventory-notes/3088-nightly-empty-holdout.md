---
inventory-delta:
  packages/maistro-core/tests: +4
---
# 3088-nightly-empty-holdout

Four node IDs added to `packages/maistro-core/tests/decisions/test_nightly_refit_and_promotion.py`
(twenty-two collected before, twenty-six after) when the nightly promotion gate began refusing a
candidate, and keeping the incumbent, when conflict pruning leaves fewer than two feedback events and
so an empty holdout that scores every head 0.0. Nothing was removed or moved between suites, and no
existing test was edited. The `3088-nightly-promotion-incumbent` note's ten are the tests this file
had before; these four are counted here only.

- `test_the_incumbent_is_scored_on_the_feedback_left_after_conflict_pruning` pins that the incumbent
  is scored on the pruned holdout: a NOT_THIS that withdraws an earlier label must not be charged to
  the incumbent, or a worse candidate is promoted over it.
- `test_nightly_refit_keeps_the_incumbent_when_pruned_feedback_leaves_no_holdout` (three parameters:
  no feedback, one label, three events pruned to one label) pins the refusal and its logged reason.
