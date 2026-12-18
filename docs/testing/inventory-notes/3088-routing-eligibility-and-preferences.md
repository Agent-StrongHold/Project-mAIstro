---
inventory-delta:
  packages/hive-conductor/backend/tests: +3
  packages/maistro-core/tests: +17
---
# 3088-routing-eligibility-and-preferences

Seventeen node IDs added in the new
`packages/maistro-core/tests/decisions/test_routing_eligibility_and_preferences.py`, and three to
`packages/hive-conductor/backend/tests/test_decision_routing_routes.py` (twenty-eight collected
before, thirty-one after), when the routing coordinator stopped keeping a held coordinator that is
no longer among its candidates and began routing on the user's saved preference head instead of a
fresh cold-start one. Nothing was removed or moved between suites, and no existing test was
edited in either file.

- Held coordinator (four core tests): a held model absent from the candidates is dropped on both
  triggers, `sticky_coordinator` reports `None` for it, and one still among the candidates keeps
  being held. This is the reported case, `coordinator_tier="removed"` with only `allowed` passed.
- Saved head (eleven core tests): a pin recorded in the store wins the next call on the staged and
  the send trigger, at P0 as a learned mean and off P0 as exploration around that mean; another
  user's head, an empty store, an unreadable store (fails open, logs the error type only), a
  preferred model that is not a candidate, a large quality gap, and a neutral head that must not
  override the scorer's own choice are each pinned. Two more assert the staged choice and P0 take
  no exploration draw.
- `candidate_features` (two core tests): unit length, a literal expected code so the vector stays
  fixed across processes, and text that is not valid Unicode.
- Hive service (three node IDs): `test_a_pin_changes_the_next_staging_decision_and_reset_undoes_it`
  runs feedback, staging and reset through the service end to end;
  `test_the_pinned_model_wins_whichever_it_is_and_wherever_it_is_listed` has two parameters, one
  per model, because a feedback vector that is not the pinned model's own helps or hurts it by
  accident of its hash.
