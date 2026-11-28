---
inventory-delta:
  packages/maistro-core/tests: -2
---
# dot-schema-authority-1135-f504

Develop sync `c07d15f31f` into `dot/schema-authority-1135` (issue #1871,
Alembic as the canonical Event schema authority), the follow-up watermark
reconciliation commit, and the second sync to origin/develop `4cbbf425fa`
(fleet surface caps + persona swap; touches no `packages/maistro-core/tests`
case, so the delta below is unchanged).

What moved, relative to the last recorded expectation (19502):

- The sync's test restructuring nets **-3** collected cases in
  `packages/maistro-core/tests`: the #2506-era rework consolidated
  parametrizations inside the event suites (`test_pg_event_envelope.py` kept
  the same test functions with different case counts, `test_wiring.py` and
  `test_container_pg_durable_events.py` took both sides' additions while the
  branch's schema-authority variants replaced two develop-named legs). All
  suites collect cleanly: the merged tree collects 19,500 cases in this
  package with zero collection errors (verified via
  `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1 uv run pytest
  packages/maistro-core/tests --collect-only -q`).
- This branch's repair adds **+1** back:
  `test_pg_event_schema_authority.py::test_preflight_requires_only_insert_privileges_used_by_append`
  gains the `no_watermark_grant` leg, proving readiness refuses a pool with
  full `canonical_event_log` DML but no grant on the new
  `canonical_event_stream_watermarks` (migration 075) — readiness must fail
  before the first append dies mid-transaction, not after.

No test moved to another suite; the duplicate-evidence report stays at zero.
