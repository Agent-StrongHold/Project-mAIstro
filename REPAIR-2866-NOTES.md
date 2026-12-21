# #2866 bounded salvage repair

## Round update (2026-12-21, develop sync + pin-geometry repair)

- Completed the preserved develop sync: resolved the interrupted merge of
  `eebe672ba` (#3186 snapshot, ATTEMPT-RETRO.md toward develop) and merged
  `origin/develop` `c0d6b2e9e` on top, resolving the two provenance-baseline
  pin conflicts; re-derived `quality/reachability-baseline.json` (1696
  production modules: the two pattern modules) and
  `quality/stale-baseline-inventory.json` via
  `scripts/capture-baseline-provenance.py --mode capture` (verify mode
  passes); `check-reachability.py` reports 78 unreachable, unchanged list.
- Repaired the last evidenced durable-import defect: installation never
  displaces kept pin geometry (`workspace_patterns.import_pattern` now sorts
  kept rows by `(position, id)` untouched and appends the pattern's rows
  after them, in the pattern's declared relative order as a dense run). A
  fresh (empty-saved) composition lands the declared layout exactly; a
  re-import reproduces the identical final ordering instead of re-shuffling
  by region id. `test_import_never_displaces_kept_geometry_and_reimport_is_stable`
  pins all three shapes; the HTTP transaction-retry test now asserts the
  pinned row's exact pre-failure position instead of disclaiming geometry.
  Regression strength probed first-hand: against the old `regions = kept +
  built` merge both tests fail (pinned row 0 -> 1, again per re-import).
  Inventory note `2866-import-keeps-pin-geometry.md` (+1 backend).
- Round battery: backend `test_workspace_patterns.py` 47 passed; focused
  adjacent battery 283 passed; full `packages/hive-conductor/backend/tests`
  5689 passed / 126 skipped; `maistro-core/tests/state` 125 passed; root
  ruff check + format clean; suite inventory 21 suites match; CI-exact
  vulture 1256 -> 1256; api-route-contracts 411/0 canned; route-permissions
  43 declared none new; stale-baselines + provenance verify ok; doc links
  resolve; `git diff --check` clean.
- Still outside this round (unchanged from the audit below): canonical
  YAML authoring/normalization, import preview, authorized snapshot
  portability, two PG nodes with different Bindings, and the BookMaker
  end-to-end PDF workflow — they need the owning module/shell/PDF
  implementations (#2863/#2864/#2865, shell #2859, #94).

## Frozen scope

Issue #2866 only, starting HEAD `77099433db581999e27a31ca00c1c33a3312769e`.
Preserve the seven incoming modified files: `routes/patterns.py`,
`services/{home_layouts,model_store,workspace_patterns}.py`,
`backend/tests/test_workspace_patterns.py`, `maistro/state.py`, and
`maistro-core/tests/state/test_persisted_store.py` (package prefixes as in git diff).
Deliver those files plus inventory note, this checkpoint, and `ATTEMPT-RETRO.md`.
Incoming patch backed up outside the worktree at `../incoming-2866.patch`.
No GitHub calls or mutation. No driver `check-*.log` files supplied.

## Diagnosis and bounded decision

Prior attempts exhausted provider/runtime budgets without committing the salvage.
The existing diff implements a useful smaller unit: one acknowledged State transaction
for the composition and its import record. It also files the idempotent template
before those rows. This is NOT a distributed transaction with the canonical template
store; a later failure leaves an unreferenced template version. Preserve the useful
repair but correct its overly broad guarantees rather than claim full acceptance.

Accepted ADR-081226-69ee, ADR-081226-9944 and ADR-120326-b51e preserve
Workspace-wide GraphTemplates, Project-scoped mutable composition and the canonical
Goal -> Graph -> Run -> NodeRun -> Attempt execution model. No new authority is added.
The captured issue's expanded canonical-format/preview/portability/PDF criteria remain
in scope for the issue but are not claimed complete by this bounded repair.

## Executed progress

- First new HTTP test run failed with `AssertionError: assert 'studio.board' ==
  'user.own'`: layouts normalize region ordering. Corrected the test to locate
  the user region by stable ID rather than assume list order. A subsequent
  complete region comparison showed `{'position': 1} != {'position': 0}` after
  successful import. RESOLVED in the round update above: installation now
  appends pattern rows after kept geometry and re-import is stable.

- Initial inherited tests: **253 passed**. Final focused backend battery:
  `uv run pytest packages/hive-conductor/backend/tests/{test_workspace_patterns,
  test_home_layout_service,test_composition_runtime,test_home_routes,
  test_module_registry,test_model_store_svc,test_dashboard_layout_durability}.py
  -x -q` (without whitespace in brace expansion): **282 passed**.
- `uv run pytest packages/maistro-core/tests/state -x -q`: **125 passed**.
- Root `uv run ruff check .` and `uv run ruff format --check .`: pass.
- `uv run python scripts/check-suite-inventory.py`: 21 suites match, 43569
  unique identities; +8 backend/+5 core note accepted. API route contracts:
  411 handlers, zero canned. Route permissions: 43 declared, none new.
- Regression strength: ran the record-fault test with a temporary in-process
  pytest plugin replacing the batch helper with independent store writes (no
  source edits). It failed at `test_workspace_patterns.py:756` because
  `persisted.get_raw(home_layouts.STORE_NAME, scope.durable_key()) is None`
  was false: revision 1 leaked. Harness asserted the expected TESTS_FAILED
  result and exited 0. The unmodified transaction test passes.
- CI-exact vulture initially failed: `state.py:777: unused method
  'put_raw_many' (60% confidence)`. The backend helper called a bound method
  obtained through `getattr`; making the backend call explicit alone still
  failed because the CI scan excludes `backend/`. Consolidated core
  `PersistedStore.put_raw` onto its batch implementation (a one-row batch),
  eliminating duplicated SQL while retaining one State writer/commit path.
  The backend also calls the method explicitly after its fail-closed
  capability check. No ledger/grant/gate changes.
- Core consolidation exposed an adjacent failure: `AttributeError:
  '_CommitFailingConnection' object has no attribute 'executemany'` in
  `test_write_acknowledgment.py:256`. The batch now uses repeated `execute`
  statements inside the same writer transaction, preserving the original
  single-row connection contract and exercising real commit-failure handling.
- Final rerun after consolidating single/batch SQL: **125 core state tests**
  and **282 backend tests** pass; vulture **1256 -> 1256**, root ruff check,
  format check, and `git diff --check` pass.
- Durable-table inventory passes (143 tables); stale-baseline and provenance
  verify pass unchanged. No quality ledger modifications.
- SQLite fault injection genuinely aborts a record statement after the layout
  statement: both rows roll back. Retry reuses template version 1 and lands layout
  revision 1. Fresh stores reopen the database to verify durable paired state.
- Scope limitations: reopening SQLite stores is not a full process restart or a
  PostgreSQL/two-node portability test. Template tests use the in-memory canonical
  template implementation and do not prove template-store crash recovery.

## Acceptance audit (captured issue, not earlier readiness claims)

| Criterion | Current evidence / disposition |
| --- | --- |
| Versioned JSON, package/version/widget rejection | Production service/HTTP tests pass with real registered core modules; version rules use registry same-major floors, not arbitrary range expressions. |
| Import/layout/export byte stability | Service and HTTP round-trip tests pass for supported core modules. Existing Workspace required; worksurfaces remain declarative. |
| BookMaker five-step graph and POC seed | Data tests prove ordered human gates and verbatim seed. Real import returns 422 naming unavailable `canvas.studio` in the mounted route. Execution UNVERIFIED. |
| Shell tokens/geometry/dictation/canonical visual regression | UNVERIFIED; no browser run or shell change. |
| Expanded native JSON/YAML, normalization/digest/migrations, nested surfaces, capabilities, assets/lock | Incomplete: routes/patterns.py accepts a dict and emits JSON; PatternDocument has identity/modules/worksurfaces/layout/graph/seed only. UNVERIFIED beyond existing JSON slice. |
| Template vs authorized snapshot, secure preview, checksum/path/permission/remapping checks | UNVERIFIED/incomplete; existing auth/schema refusals are not a snapshot/preview proof. No automatic execution added. |
| Atomic install, idempotence, stable nested revisions/pins | RESOLVED (geometry) + PARTIAL (template): composition and record batch rollback/retry proven; template remains separately committed by design (retry reuses it idempotently by content; a failed acknowledgment has unknown outcome and is never inferred as rollback). Pin geometry: install appends pattern rows after kept geometry in declared relative order — kept pinned rows keep exact positions across import and re-import (service + HTTP tests, regression-strength probed). Successful re-import still increments layout revision: honest, it replaces the pattern's rows. |
| Equivalent JSON/YAML on two clean PG nodes with different Bindings | UNVERIFIED; SQLite reopen only, not two nodes or full restart. |
| Real BookMaker Canvas/Agent/HITL durable artifact/PDF, provider/asset/package denial, restart | UNVERIFIED beyond incompatible-package and missing-package refusals. No finalized PDF or separate-node workflow. |
| Optional source export distinct/no Factory prerequisite | No Factory dependency/source export introduced; native portability remains UNVERIFIED. |
| DoD import -> finalized PDF -> lossless re-import, no BookMaker shell code | UNVERIFIED end-to-end; this repair changes no frontend code. |

Verdict: NEEDS-REPAIR. Checked 1 issue; done 1 bounded partial repair (not full
issue); skipped 0; next: integrate template installation with the canonical
transaction contract, then address expanded format/preview and obtain owning
package/shell/PDF implementations for two-node acceptance.
