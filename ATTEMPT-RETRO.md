# ATTEMPT-RETRO — issue #2865 (salvage + verification round 3)

## What I tried
- Salvaged the mid-merge state found at start head `59fea5a3`: an in-progress merge of develop base `48254f8d` (MERGE_HEAD present, only `ATTEMPT-RETRO.md` conflicted). No reset/clean/restore used; resolved the per-lane scratch conflict by keeping this lane's version and committed the merge as `d7f1251633` (brings the #2867 design-pack cohort from develop; canvas/server #2865 surfaces diff-identical pre/post merge, verified `git diff --stat 59fea5a3 HEAD` scoped to canvas/server = empty).
- Re-ran the whole gate battery on the merged head with CI argv: `ruff check .` + `ruff format --check .` clean; canvas suite under CI coverage argv 686 passed/79 skipped; server suite 888 passed/1 flaky/20 skipped; `check-diff-coverage.py coverage.xml --base 48254f8d` exit 0; `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exit 0 (1196→1194, no ledger edit); migration pins 4 passed/9 skipped; maistro-design 782 passed/1 skipped; hive `test_design_packs_route.py` 5 passed; `check-suite-inventory.py` full tree ok (21 suites), canvas/server suites ok.
- Verified acceptance criteria against reachable behavior: repair tests at `test_asset_executor_and_tool.py:351` (rig-binding round trip) and `:404` (fail-closed TypeError) exist and pass; `coverage report -m` on asset_tool.py shows 95% with missing `107->106, 109, 131-138` — hosted-failure lines 295/310/311 now covered.
- Re-deriving the lane brief's `integration-scope: failure` from captured check-runs (`dispatch-context.json`, commit 783ea8c4): integration-scope = **success**, all six required legs success; the sole hosted failure was the Coverage gate, repaired by this branch.

## What worked
- Merge salvage via conflict resolution + `git commit` preserved all uncommitted work; post-merge tree passes every locally runnable gate.
- Diff-coverage gate exit 0 at the merged head with base `48254f8d` (= `git merge-base HEAD origin/develop`, so CI's merge-queue base matches my local argv).
- The flaky `test_api_workflow_statefulness` (Schemathesis state machine) passes standalone twice — not a merge regression; merged files (maistro-design/hive) don't touch its surfaces.

## What didn't
- One server-suite failure in the full run: `test_stateful_workflow_api.py::test_api_workflow_statefulness` (1 failed, 888 passed) — property-test nondeterminism, green in isolation (2 runs). Not reproducible as a deterministic failure; left untouched per "CI failures are often not yours".
- Criterion 4 (manifest layer widgets) and the BookMaker DoD remain deferred to open #2861/#2866 per ADR-121326-2865 — cannot close them here without creating the parallel contribution authority the ADR forbids.

## What might work next
- Push branch `auto-2865-...characterrig` at `d7f1251633` to PR #2872 (hosted action; not allowed from this lane) and re-run the merge-queue: expect Coverage gate to pass (local proof, same base/argv) and integration-scope to stay green.
- After #2861 lands `ExtensionManifest.ui` + `WidgetRegistry`, contribute layer panel/storyboard/composite-viewport/refine-panel widgets against the shipped page routes.
- Optionally thicken the flaky stateful API test with an explicit hypothesis profile/seed to reduce merge-queue noise (pre-existing, separate issue).
