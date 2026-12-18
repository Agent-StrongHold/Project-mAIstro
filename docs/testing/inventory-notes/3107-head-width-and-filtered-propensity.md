---
inventory-delta:
  packages/maistro-core/tests: +5
---
# 3107-head-width-and-filtered-propensity

Five node IDs added under `packages/maistro-core/tests/decisions/` when the persisted preference
stores began restarting a head saved at another feature width from the prior, and the routing
coordinator stopped logging a scorer's own propensity once it had narrowed that scorer's options.
Nothing was removed or moved between suites.

- `test_preference_store_twins.py` (two node IDs):
  `test_a_head_saved_at_another_width_restarts_from_the_prior` on the SQLite and PostgreSQL stores
  (the in-memory store keeps no rows across widths). A head saved at width two loads at width four
  as the prior, with the stored version and promoted revision kept, and the next update saves over
  it at that version. The PostgreSQL node skips without `MAISTRO_TEST_PG_DSN`, as the file's other
  PostgreSQL nodes do.
- `test_routing_eligibility_and_preferences.py` (three node IDs):
  `test_a_scorer_draw_over_options_it_cannot_route_to_is_logged_as_certain`, with the scorer having
  drawn an eligible option, an ineligible one, or a repeated one. Each time the coordinator routes to
  the best remaining option with probability 1.0 on staging and on Send, not the scorer's 0.6.
