# Repair notes — issue #2554, develop-sync round (job b99b54df874e48acbfcde377682e1934)

Starting head `d591e7c4d5a1689ad885da2c0546751ed5826f96` (prior round handed off MERGE-READY
at this head against develop base `d1364b9b3`); develop moved to `41a75f853` (#2666, #2667).

## What this round did

1. **Completed the preserved develop sync.** The worktree held an unfinished merge of
   `d1364b9b3` with conflict markers left in `packages/hive-conductor/backend/services/home_layouts.py`
   (the root cause of the 41 collection errors and the ruff/pytest failures in `check-*.log`).
   Resolution keeps BOTH layers at each write door:
   - `save_layout`: HEAD's `resolved = _resolved_layout(layout)` (#2554 module-resolution write
     path) + develop's `_validate_module_kinds(layout.regions)` (#2552 registry governance).
   - `compose_adaptive_scope`: HEAD's `resolved = _resolve_regions(...)` + `scope_key` +
     develop's `_validate_module_kinds(adaptive_regions)`.
   Committed as `94de51a62`.
2. **Merged origin/develop tip `41a75f853`** (conflicts: `main.py` router mounts — kept both;
   `authorization.py` carve-out — adopted develop's test-pinned `_per_member_presentation_carveout`
   helper (PUT/POST-only; #2667 explicitly pins "deletes are never carved"; no test on this
   branch exercises DELETE remove routes, so nothing of ours breaks); `types.gen.ts` —
   regenerated from the merged backend via `scripts/dump-hive-openapi.py` + `npm run gen:api`,
   which is how CI consumes it.

## Central finding at head 67f8562e9 (RESOLVED in Round 3 — see the last section): two Project-composition authorities

The develop tip carries the #2556 lane (`routes/project_widgets.py` +
`services/project_composition.py`), which overlaps our #2554 `routes/composition.py` on three
Project paths — GET/PUT `{ws}/projects/{p}/composition` and POST `.../regions/{rid}/pin` —
and on the Agent compose (develop: `POST .../composition/adaptive` + chat tool
`_tool_compose_project_adaptive` → `project_composition.compose_adaptive`; ours:
`POST .../composition/adaptive/compose` → `home_layouts.compose_adaptive_scope`).

Differences that cannot be merged by a repair worker without a product contract call:

| Concern | #2554 (`home_layouts` scopes) | #2556 (`project_composition`) |
|---|---|---|
| Durable rows | `home_layouts` store, key `project:{ws}:{pid}` | `project_layouts` store, key `{ws}:{pid}` |
| Untouched default | six default regions (`default_layout()`) | empty ("nothing is presumed for it") |
| Module vocabulary | `composition_modules` registry + `_validate_module_kinds` (#2552) | `PROJECT_MODULES` manifest, `_validate_module_bindings` |
| GET payload | layout only | layout + module manifest + preferences |
| 409 detail | stored composition | `{revision}` |
| Chat parity | (no project chat tool on this branch) | chat tool wired to `project_composition` |

Both sides are test-pinned (ours: `test_project_composition_routes.py`,
`test_composition_runtime.py`; develop: `test_project_composition.py` 944 lines,
`test_project_widget_routes.py` 383 lines, chat parity test, SPEC-120326-b51f).

**Reconciliation chosen this round** (mount order in `main.py`): develop's
`project_widgets.router` is mounted BEFORE our `composition.router`, so develop's
chat-wired, spec-backed surface answers the three duplicated paths; our router keeps the
granular surface develop lacks (Home granular controls; Project add/configure/move/resize/
remove/widget-data; workspace-level `GET /composition/modules`).

**Residual (requires a product decision, recorded for deep review):** the merged tree has
two live Project layout stores (`home_layouts/project:*` rows behind the granular routes,
`project_layouts/{ws}:{pid}` rows behind GET/PUT/pin/adaptive + chat tool). A user who PUTs
the composition and then granular-edits it talks to two stores. Unifying means either
delegating `project_composition`'s layout ops to `home_layouts` scope functions (flipping
develop's pinned empty-default + manifest vocabulary) or re-pointing our granular routes to
`project_composition` (adding granular ops there, duplicating pinned-refusal logic). Both
directions rewrite a delivered lane's pinned contract; issue #2554's "No parallel
authoritative store" criterion is therefore NOT fully proven in the merged tree and is the
round's headline residual.

## Gate evidence (this round, all executed locally at 48dc5a188)

- Backend suite (both lanes'): `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1 pytest packages/hive-conductor/backend/tests -q` → **4993 passed, 120 skipped** (includes develop's test_project_composition.py, test_project_widget_routes.py, test_module_registry.py and this branch's composition suites)
- Composition-surface suites specifically: **152 passed** (test_project_composition_routes 36, test_project_widget_routes, test_composition_runtime, test_project_composition, test_module_registry)
- Root gates tree (coverage producer's selection): `MAISTRO_PROD_PROBE_DOCKER=0 RATCHET_BASE_REV=origin/develop pytest tests/ tests/test_model_check_consumer_claim.py packages/maistro-core/tests/extensions/test_lifecycle_proof.py --timeout=30 -q` → **7026 passed, 144 skipped, 32 subtests**; `check-shipped-surface-truth.py` → "matrix is complete"; test_shipped_surface_truth.py 45 passed
- Package suites: maistro-core governed contracts + server + turing + ext-sdk → **1364 passed, 18 skipped**; mypy (AGENTS.md tree list) → **Success: no issues in 999 source files**
- exact-debt-ledger leg: `check-ratchet-provenance.py` exit 0 (55 consumers), `check-shipped-surface-truth.py` complete, `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → **1208 reviewed → 1208 findings, exact match** vs base 41a75f853
- Suite inventory: `check-suite-inventory.py` → **ok: 21 suites match the recorded inventory** (test edits changed no counts; no inventory note required)
- ruff check . → clean; ruff format --check . → 7693 files formatted
- **hive-conductor-e2e-ui (the named failing gate): `docker compose -f docker-compose.test.yml --profile test up --build --abort-on-container-exit --exit-code-from e2e-tests e2e-tests` → 262 passed (4.0m), exit 0**, stack torn down afterwards
- OpenAPI/types: regenerated from the merged backend (`scripts/dump-hive-openapi.py` + `npm run gen:api`) — 277 paths, 165 schemas; committed types match (CI gen-diff clean)

## Residual risks

- **Project composition dual authority (headline, needs a product decision):** see the finding table above. Issue #2554's "No parallel authoritative store" criterion is not provable in the merged tree: `home_layouts` project-scope rows (granular routes) and `project_composition` `project_layouts` rows (GET/PUT/pin/adaptive + chat tool) coexist, with disjoint module vocabularies (#2552 registry ids vs #2556 manifest ids; only `note` is common). Unifying rewrites one lane's pinned contract.
- `POST .../adaptive/compose` (ours) and `POST .../composition/adaptive` (develop's) are two doors to the same operation backed by different stores; the chat tool uses develop's.
- OpenAPI generation logs duplicate-operation-id warnings for the shadowed composition.py Project routes (harmless: doc + types are deterministic and committed); removing the shadowed handlers is a follow-up cleanup once the authority question is decided.


## Round 3 — dual authority resolved (job fee4cc3a44fb4ec6a0b4964444439a6c)

The Round-2 block (NEEDS-DEEP-REVIEW) was the two live Project-layout
authorities. This round removes the second one rather than escalating it
again:

1. **One durable store.** `services/project_composition` no longer registers
   a `project_layouts` JsonStore. Its `load` / `effective` / `save_layout` /
   `set_region_pinned` / `compose_adaptive` are now scope-keyed delegations to
   `services.home_layouts` (`CompositionScope(host="project", …)` →
   `project:{ws}:{pid}` rows in the one `home_layouts` store). One lock, one
   revision counter, one writer-settle read-back. Module preferences keep
   their own store (`project_module_preferences`), which is a distinct
   concern, not a layout authority.
2. **One module vocabulary.** `PROJECT_MODULES` is now a filtered view of
   `services.composition_modules` (#2552): `goal-list`, `backlog-list`,
   `run-list`, `run-card`, `design-surface`, `chat-sessions`,
   `attention-inbox`, `note`. The #2556 aliases (`goal-tracker`,
   `backlog-board`, `approval-queue`, `creative-studio`, `run-lens`,
   `conversation`, `attention`) are gone from code, tests and the chat tool
   descriptions; a row composed by Home, the #2554 granular controls or the
   Agent now names the same identity with no translation layer.
3. **One HTTP path per operation.** The shadowed Project `GET`/`PUT`/`pin`
   handlers in `routes/composition.py` are deleted; `routes/project_widgets.py`
   owns them. Both routers now register disjoint paths, and both write through
   `project_composition` → `home_layouts`. `project_widgets` reuses Home's wire
   bodies (`HomeLayoutBody` / `AdaptiveComposeBody` / `RegionPinBody`) so a
   composition round-trips without schema loss; OpenAPI now documents the
   handlers that actually serve the request (the shadowed `PUT` used to emit
   `HomeLayoutBody` while `project_widgets` answered with its narrower body).
4. **Project default is still empty.** `home_layouts.default_layout_for(scope)`
   makes an untouched Project empty (not Home's six default regions) for
   `effective_scope`, `_visible_for_write` and `compose_adaptive_scope`; Home's
   default is unchanged. The compose refusal now keys off `stored.revision`, so
   an untouched Project remains composable while an explicitly emptied or
   fully pinned Project is not.
5. **Matrix/types.** The two stale composition.py entries are removed from
   `quality/shipped-surface-truth.json`; the surviving Project writes name
   `stores.home_layouts`. `types.gen.ts` is regenerated from the merged
   backend (277 paths, 161 schemas).

The Round-2 residual bullets below are historical; the dual store and the
disjoint vocabularies they describe no longer exist in the tree.

## Round 4 (this round, job 65058e7553b347d38d01f03cadc7b58b): hosted coverage gate repaired

Starting head `85ec3e2d` (the develop `6d23cdcf` merge already landed on the
branch; PR #2665 base now `6d23cdcf`). The named failing gate from the last
merge-queue evaluation — `Coverage gate (publish-set floor + diff coverage)`
at head `64345416b`, job 144854047165 — failed in its LAST step
(`check-diff-coverage.py`), not the floor: the fetched log names four
composition-runtime files below the per-file floors against the then-base
`41a75f853`. All four are new files or wholly-new blocks, so the same line
sets are in scope against the new base. Every uncovered line is an
honest-failure contract point #2554 demands, so the repair is tests, not
exemptions: 12 new tests (`1129ee627`; inventory delta in
`docs/testing/inventory-notes/auto-2554-diff-coverage-repair.md`).

Proof at this head, CI-exact commands:

- `coverage run --branch --source=packages/hive-conductor/backend -m pytest
  packages/hive-conductor/backend/tests --timeout=30 -q` → **5007 passed,
  120 skipped** (the `coverage-hive` producer command verbatim);
- `coverage xml` + `scripts/check-diff-coverage.py coverage.xml --base
  6d23cdcf` → **ok: every measured file ≥ 90% lines / ≥ 80% branch arcs**
  (previously: FAIL with the four files named above);
- driver battery: ruff check clean, ruff format clean, targeted composition
  suites **178 passed**, `check-suite-inventory.py --suite
  packages/hive-conductor/backend/tests` → **ok (5127 = 5115 + 12)**.

The publish-set floor is not perturbed: the phase-1 producers measure only
the maistro publish trees (core/canvas/evolve/rsi/bootstrap), and this round
adds test files under `packages/hive-conductor/backend/tests`, outside every
measured tree — no production line changed (`git diff --stat` against
`85ec3e2d`: two test files + one inventory note).

Acceptance spot-checks re-verified at this head (deep-review residuals from
the Codex review at `41b0a41aa` — all six already resolved in the tree):
pinned positions survive a compose byte-for-byte
(`compose_adaptive_scope` free-slot assignment); `HomeRegionBody` accepts
module/module_version/representation/config; the renderer renders saved note
text; the backlog reader confines answers to the requested Workspace;
`add_region` answers a full composition with `LayoutError` (422), not a
validator leak; and `checkHostedInstance` refuses unrecognized
module@version/representation before rendering. The hosted `exact-debt-ledger`
and all Quality checks were green at `85ec3e2d`; no ledger amendment was
needed (no production code changed).
