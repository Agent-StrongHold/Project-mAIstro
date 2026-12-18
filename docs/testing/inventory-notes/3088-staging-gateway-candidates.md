---
inventory-delta:
  packages/hive-conductor/backend/tests: +11
---
# 3088-staging-gateway-candidates

Eleven node IDs added to `packages/hive-conductor/backend/tests/test_decision_routing_routes.py`
(seventeen collected before, twenty-eight after) when `GET /v1/workspaces/{id}/decision/staging`
stopped inventing a `default` model and started staging only models the configured gateway
serves. Nothing was removed or moved between suites, so no compensating change is hidden in
this number; one existing test, `test_decision_staging_requires_workspace_member`, was
edited in place to serve a fake gateway catalog and does not change the count.

- `test_staging_only_names_a_model_the_gateway_serves` and
  `test_staging_picks_among_the_gateways_models` pin that the staged id comes from the
  discovered catalog.
- `test_staging_is_unavailable_when_the_gateway_gives_no_catalog` (four parameters: empty,
  auth, server, malformed), `test_staging_is_unavailable_when_the_gateway_is_unreachable`,
  `test_staging_does_not_stage_the_stored_default_when_no_gateway_is_configured` and
  `test_staging_is_unavailable_when_discovery_itself_raises` pin the explicit
  `available: false` answer, which carries no `model_id`.
- `test_staging_with_no_candidates_is_unavailable_not_a_made_up_model` (two parameters)
  pins the service-level refusal to fabricate a candidate.

The frontend badge tests in `packages/hive-conductor/frontend/tests/decisionStagingBadge.test.ts`
run under `node --test`, which no inventory suite collects, so they carry no delta.
