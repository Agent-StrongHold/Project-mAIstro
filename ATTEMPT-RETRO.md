# ATTEMPT-RETRO — issue #2866 (pattern schema + BookMaker as importable data), round 3

## What I tried
- Diagnosed the failure chain: the last five attempts (4598ce…8737ac) died in ≤2 min to provider/rate-limit errors before running any command — head untouched at 639367a224. Strategy: re-prove every load-bearing claim fresh rather than repeat implementation work.
- Re-proved document claims live: bookmaker.json seed sha256 prefix `b885181b5b6c423e` (5474 B) byte-identical to `packages/maistro-canvas/frontend/server/templates/dragons_new_friend.yaml`; 10-node graph with five `human` gates in Story→Style→Character→Storyboard→Pages order; requires_modules = canvas.studio/catalog.books/commerce.fulfillment.
- develop had moved 48254f8d24→c8580af36f (#2839 fusion, #2878 docs, #2880 backup isolation); merged origin/develop into the branch (5037f65ac7), resolving the single ATTEMPT-RETRO.md conflict to this lane per the 1d649e56f0/e14735f65d convention.
- Ran the full battery at the merged head: ruff check + format --check (8016 files), focused suites, FULL backend suite, mypy CI-exact argv, five CI gate scripts, git diff --check.
- Updated VALIDATION-2866.md with a Round 3 entry; confirmed the branch delta touches no frontend/shell file.

## What worked
- Focused suites: **200 passed** (38 pattern + 162 adjacent) at the merged head.
- Full `packages/hive-conductor/backend/tests`: **5463 passed, 125 skipped** (7m48s; +12 = develop's incoming backup-isolation tests — merge is coherent).
- mypy CI-exact ten-package argv: **Success: no issues found in 1224 source files**.
- Gates: check-suite-inventory (21 suites), check-api-route-contracts (364 handlers, 0 canned), check_enumerations (no new gaps), check-conductor-permission-matrix (52 API/23 UI), check-route-permissions (43 declared, none new) — all green; git diff --check clean.
- The schema-refusal, import-authority, byte-stable-export, HTTP-422 and per-Workspace template claims from earlier rounds all reproduced — nothing was stale.

## What didn't
- AC-4 and the finalized-PDF DoD remain externally blocked: #2859 is draft/unmerged and #2861/#2863/#2864/#2865 are open (dispatch snapshot). Real BookMaker import honestly refuses 422 naming `canvas.studio` (test_bookmaker_refuses_to_import_until_its_packages_register) — correct schema behavior, not a bug.
- No worksurface-tab entity is materialized (AC-2 PARTIAL) — the issue's shell/tab work belongs to other lanes.

## What might work next
- Land #2859 shell and the #2863/#2864/#2865 package integrations in their owning lanes; then validate import → approved book → finalized PDF → export/re-import losslessly against canonical state.
- After those land, re-run this branch's focused battery plus the new packages' suites and the visual-regression checks named by AC-4.
- No ledger/grant edits were made; no legacy migration attempted (old import records keep stored template IDs, cross-Workspace legacy references refuse as drift).
