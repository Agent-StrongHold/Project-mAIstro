---
inventory-delta:
  packages/hive-conductor/backend/tests: +4
  packages/maistro-core/tests: +24
  packages/maistro-server/tests: +1
---
# 2808-github-worksurface-proof

Added unit, integration, and route tests for issue #2808 (live GitHub `issue -> PR -> checks` worksurface proof):

- `packages/maistro-core/tests` (+24): `tests/tools/git/test_github_worksurface.py` covering repository slug validation, trusted web URL enforcement, untrusted text redaction, truthful check-run aggregation (`no_checks` never passing), paginated issues, explicit vs heuristic PR linkage, fork PR detection, stale head-SHA quarantine, upstream error classification, and read-only MCP tool contracts.
- `packages/maistro-server/tests` (+1): `tests/api/test_webhooks.py::TestGitHubWebhookSignature::test_duplicate_delivery_id_is_ignored` covering `X-GitHub-Delivery` replay deduplication.
- `packages/hive-conductor/backend/tests` (+4): `tests/test_github_worksurface.py` covering fail-closed authorization, unbound/unconfigured degraded states, live-shaped `issue -> PR -> checks` projection and `widget-data/{instance_id}`, typed read-only adaptive requests (region reuse, complementary visibility, write/merge refusal), Project cache isolation, stale cached fallback on rate limit, webhook delivery dedup, head-SHA quarantine, and binding revocation.
