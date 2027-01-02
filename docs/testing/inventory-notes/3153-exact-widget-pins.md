---
inventory-delta:
  packages/maistro-core/tests: +12
---
# #3153 — exact widget pins and worksurface host admission

Four shared Workshop contract checks, each collected on memory, SQLite, and
PostgreSQL (12 nodes). They check exact registered version/digest readback,
typed version/host/unknown refusal, renderer resolution and user/agent write
consistency, rejected imports preserving template/layout state, and Home-only
widgets refused on Project worksurfaces with a matching-host positive control.

This is a bounded compatibility repair under ADR-121326-2861, not evidence of
package activation/rollback/revocation or real BFF/UI wiring. No package lifecycle
or execution authority is added. Existing unpinned lookups remain supported;
legacy worksurfaces default to Home, the importer's existing materialization host.

Validation: 150 Workshop consumer/conformance tests passed with a real isolated
PostgreSQL 18 server, including all three backend legs. Restoring membership-only
resolution in-process made all four new memory checks fail for their intended
incompatibility. Full core suite: 21035 passed, 1510 skipped, 9 xfailed (Postgres
was enabled only for the focused Workshop run). Ruff check/format and suite
inventory check passed.

Remaining #3153 acceptance work: trusted installation identity/permissions and
representation/config/resource schemas; required-package version ranges;
#3140-owned staged activation, rollback, revocation and atomic mounted-package
reconciliation; production BFF/UI wiring and concurrency acceptance. Existing
one-row-per-widget/host storage is intentionally unchanged by this bounded slice.
