---
inventory-delta:
  packages/hive-conductor/backend/tests: +2
---
# #3148 canonical Run widget ownership follow-up

Adds two API regression cases to `test_project_widget_resource_scope.py` using
real canonical Run admission, scoped readers, Project stores, projection writes,
and composition/widget routes (in-memory Container; not a Postgres/browser proof).

A Run admitted into Project B must deny on sibling A and read on B even when
its correlated Conductor projection is stamped with A or has no Project stamp.
Canonical Run ownership, not the presentation row, decides the widget scope.

The stale-stamp case failed against starting revision `cfb6e1b172`:
`assert 'ok' == 'denied'` at the widget API assertion. The repair overlays the
canonical admission Project alongside canonical lifecycle facts in the existing
inspection seam; no additional authorization path or store is introduced.

Accepted ADR-081426-b1d3 downward ancestor visibility remains unchanged. This
receipt supplements #2557 conformance evidence; it does not establish complete
#3148 acceptance: browser/Postgres, action/expand/stream/Agent discovery,
revoked Project grants, and all indirect-resource payloads remain unverified.

Validation in this worktree:
- `uv run pytest packages/hive-conductor/backend/tests -x -q`: 5,694 passed,
  126 skipped (including the two new regression cases).
- `uv run ruff check .` and `uv run ruff format --check .`: passed.
- `uv run python scripts/check-suite-inventory.py --suite
  packages/hive-conductor/backend/tests`: passed, 5,820 collected identities.
- `git diff --check`: passed.

Two existing Run test doubles were updated with the required canonical
`project_id` attribute; no assertions or gates were relaxed.
