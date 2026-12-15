---
inventory-delta:
  packages/maistro-core/tests: +6
  packages/maistro-server/tests: +6
---
# grant-composition-parent-counts

Reconciliation from the workshop-authority-sync develop-sync merge (b186f8b8f5
into c826d8b738), recorded under the gate's own --update flow.

`inventory-notes/workshop-agent-grant-composition.md` (#2882) recorded its 12
grant tests against two suite keys that had no collection recipes
(`packages/maistro-core/tests/workspaces` and `packages/maistro-server/tests/api`),
which made `check-suite-inventory.py` fail closed on develop with
"recorded suites with no collection recipe". This merge registers both recipes
(+ matching SUITE-INVENTORY.md rows), seeds their baseline counts, and folds the
ledger.

These +6/+6 are the same 12 tests seen from the PARENT suites: the parents'
recipes collect `tests/workspaces/` and `tests/api/` too, but the original note
never recorded the movement against the parents — so after folding, the parents
read 6 short of their real collections (21164 vs 21170, 908 vs 914). Nothing
came and went: byte-identical reconciliation of one recording gap, no test
added or removed by this merge (its own test-file changes are annotation-only
in `tests/test_capture_baseline_provenance.py`, inside the root `tests/` suite,
which matches at 7518).
