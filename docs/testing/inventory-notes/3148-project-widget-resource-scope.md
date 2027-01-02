---
inventory-delta:
  packages/hive-conductor/backend/tests: +10
---
# 3148-project-widget-resource-scope

Added `packages/hive-conductor/backend/tests/test_project_widget_resource_scope.py`
(+10 tests, 0 removed) covering issue #3148 AC1–AC3 — Project-bound widget
resources authorized at the canonical scope boundary:

- Sibling-Project and foreign-Workspace bindings deny without data (Goal and
  Run readers), while own-Project, ancestor and one-shared-resource/two-host
  bindings still read — including through the real canonical Goal store and
  projection seams.
- An unauthorized host Project (missing/foreign, the #1150 no-oracle shape)
  and an unanswerable canonical scope store fail the read closed before any
  canonical reader is dispatched; membership still checked first.
- Tampered bindings saved through the real write path render denied; stale
  (removed) and never-held instances answer 404 on both Project widget-data
  doors (flat composition and nested worksurface view); Workspace membership
  revoked after layout save denies with no existence oracle.
- Home without a host Project stays Workspace-wide (same row ok on Home,
  denied through a Project host); negative control proves dropping the
  Project predicate leaks, so the suite fails if it is removed.
