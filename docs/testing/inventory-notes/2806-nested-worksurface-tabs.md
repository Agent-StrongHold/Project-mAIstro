---
inventory-delta:
  packages/hive-conductor/backend/tests: +10
---
# 2806-nested-worksurface-tabs

Added `packages/hive-conductor/backend/tests/test_worksurface_views.py` (+10
tests, 0 removed) covering issue #2806 AC1-AC5:

- Fail-closed authorization (anonymous 401, non-member 404, foreign project 404,
  viewer 403 on writes, non-owner 403 on baseline publish).
- Idempotent legacy single-layout migration to initial `wv-overview`, stable
  `wv-*` view IDs independent of titles, missing-view 404 recovery, full view
  lifecycle (create, rename, duplicate, reorder, close/reopen, delete) without
  touching canonical resources.
- 12-column fixed/adaptive region constraints (`col_span`, `min_cols`,
  `slot_role`, `adaptive_slot`).
- Personal-by-default ownership, owner-only sanitized baseline publishing with
  diff, non-overwriting personal views, and explicit opt-in adopt.
- Lock mapped to protected pin invariant on 2 adaptive rail slots, Agent
  `compose_adaptive` refusal without eviction, and unlocked adaptive clearing.
- Stale revision 409 conflict carrying stored state, idempotency replay after
  lost response, real SQLite restart durability, and dual views over the same
  canonical resource with independent configurations.
