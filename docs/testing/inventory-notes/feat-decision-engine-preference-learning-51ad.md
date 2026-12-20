---
inventory-delta:
  formal/: +1
  packages/hive-conductor/backend/tests: +17
  packages/maistro-core/tests: +82
---
# Decision engine and preference learning

All three deltas are additions; no test was removed or renamed.

`packages/maistro-core/tests` (+82): the five new modules under
`tests/decisions/` (58 cases: scorer contract and timeout fallback, the
Thompson-sampling head, refit and promotion, two-trigger routing and the
speculative buffer, and the preference-store conformance suite, which runs
each of six assertions against the memory, SQLite and PostgreSQL stores);
19 cases in `tests/router/test_scorer.py` pinning the bounded preference
multiplier; and 5 in `tests/classifier/test_complexity_helpers.py` for short
prompts no longer being forced to `simple`.

The six PostgreSQL conformance cases need `MAISTRO_TEST_PG_DSN` and skip
without it. They are collected either way, so the count does not depend on
whether a server is present.

`packages/hive-conductor/backend/tests` (+17): `test_decision_routing_routes.py`
— staging access, the profile inspect/reset round trip, the feedback route,
nine rejected request bodies, three accepted decision families, the 404 a
permitted non-member gets, and staging over a supplied candidate list.

`formal/` (+1): the property that the preference multiplier stays inside its
bounds for any finite utility.
