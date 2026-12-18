---
inventory-delta:
  packages/hive-conductor/backend/tests: +8
  packages/maistro-core/tests: +10
---
# 3088-review-pin-ties-and-feedback

Ten node IDs added under `packages/maistro-core/tests/decisions/` and eight to
`packages/hive-conductor/backend/tests/test_decision_routing_routes.py` (thirty-one collected before,
thirty-nine after) for the fixes an adversarial review of the 3088 changes asked for. Nothing was
removed or moved between suites. Existing tests edited in place do not change the count: three
promotion-gate tests now call `judge_promotion` because `should_promote` was deleted, the routing
tests read the default head width instead of a literal 8, and
`test_staging_scores_the_candidates_it_is_given` also checks the staged reason.

- `test_exploration_propensity.py` (eight collected before, thirteen after; five node IDs): a
  `capped-twins-the-later-preferred` key configuration for the two existing parametrized tests,
  where ties at the cap go to the later key because the head rates it higher; and
  `test_a_tie_at_the_cap_goes_to_the_option_the_head_rates_higher` (three parameters: later rated
  higher, earlier rated higher, rated alike).
- `test_routing_eligibility_and_preferences.py` (twenty-six collected before, thirty after; four
  node IDs): a pinned model keeps the tie once its one-coordinate neighbour reaches the same capped
  multiplier; a pin tells apart two ids whose 8-coordinate codes coincide; explored Sends log the
  tie rule they rank by, against four thousand seeded draws; and the staged reason is the one the
  scorer gave for the chosen option.
- `test_nightly_refit_and_promotion.py` (twenty-six collected before, twenty-seven after; one node
  ID): a refit that loses the conditional save to a concurrent writer is not reported as promoted.
- `test_decision_routing_routes.py` (eight node IDs): discovery runs off the event loop; a
  not_this sent without a reward counts against the rejected model; a not_this with a reward of
  zero or more is refused (two new parameters of the existing validation test); staging does not
  name a tier the gateway never reported; feedback on another family leaves the staged coordinator
  alone; and repeated pins keep the pinned gateway model staged (two parameters: ids whose
  8-coordinate codes differ in one coordinate, and ids whose codes are the same).
