---
inventory-delta:
  packages/maistro-core/tests: +18
---
# 3088-routing-explored-propensity

Eighteen node IDs added under `packages/maistro-core/tests/decisions/` when the routing coordinator
began logging the probability of the choice its Send trigger actually makes (an exploration draw off
P0) instead of the scorer's 1.0, stopped returning a staged model in shadow mode once it is no
longer a candidate, and stopped letting a scorer's out-of-bounds option through when the head is
neutral. Nothing was removed or moved between suites. These are counted here only; the
`3088-routing-eligibility-and-preferences` note's seventeen are the tests that file had before.

- `test_routing_eligibility_and_preferences.py` (seventeen collected before, twenty-six after; nine
  node IDs): a shadow-mode Send over candidates that no longer include the staged model; a scorer
  option outside the candidates on a neutral and on a learned head (two parameters); a scorer that
  names no candidate at all; the logged probability of an explored Send against the closed form for
  cold-start twins, and against the selection frequency of four thousand seeded draws over three
  candidates; a repeated scorer option counted once; the paths that take no draw (scorer choice
  standing, held coordinator, learned argmax, shadow reuse); and a pin raising the pinned model's
  chance on an explored Send. One existing test in this file was renamed in place, from
  `test_a_pin_applies_to_the_send_trigger_too` to `test_a_pin_applies_to_the_send_trigger_at_p0`,
  because it runs at P0; that does not change the count.
- `test_exploration_propensity.py` (new; eight node IDs): two tests over four parametrized key
  configurations (ties at a shared clip point, a key that is not drawn, a nearly certain key, a key
  that can never win), checking that the probabilities over every option sum to one and that each
  matches how often seeded sampling of the same keys picks it.
- `test_linear_ts_personalization.py` (five collected before, six after; one node ID):
  `test_exploration_moments_describe_the_draws_sample_multiplier_takes` ties the head's exploration
  moments to its own draws, per-coordinate precision included.
