# Attempt retrospective — lane L2866, job 62c8935cf559484d9b6756a13eda2775

## What I tried
- Salvage first: `git log --oneline -15` / `git diff --stat` at dispatched head 7ff03686a7 — clean tree, exactly the round-9 docs commit; no code changed since the d335fbf935 develop merge (base 5fe850ae09). Diagnosed prior "blocked" outcomes as external-dependency blockage, not tree failure — so this round is focused re-validation, not re-implementation.
- Job dir supplied no `check-*.log` files (6th consecutive round), so ran the deterministic battery fresh: `uv sync --locked --extra dev`, `uv run ruff check .`, `uv run ruff format --check .`, five focused suites, five CI-exact gates (`scripts/check-{suite-inventory,api-route-contracts,conductor-permission-matrix,route-permissions}*.py`, `check_enumerations.py` — arguments grepped from `.github/workflows/{ci,quality}.yml`), `git diff --check`.
- `git fetch origin develop` → still 5fe850ae09 (= dispatched base, 0 commits behind): no sync needed; ledger row-loss check `git diff --numstat origin/develop -- quality/` = empty; `git merge-base --is-ancestor 5fe850ae09 HEAD` = YES.
- Wrote fresh first-hand acceptance probes (`/tmp/probe2866_r10.py` + `/tmp/probe_doc_r10.json`, kept out of the tree) driving real `services.workspace_patterns`: AC-1 schema accept/refuse + three isolated typed refusals, AC-2 byte-stable round trip, AC-3 BookMaker data vs POC YAML, AC-4 structural (delta grep).
- Re-confirmed external blockers from this dispatch's own snapshot (79 sources, captured 2026-12-14T16:39Z): #2859 open/draft/merged=False; #2861/#2863/#2864/#2865 open.
- Files touched: `VALIDATION-2866.md` (Round 10 prepended, purely additive), `ATTEMPT-RETRO.md` (this file).

## What worked
- Battery green at 7ff03686a7: ruff check all-passed; format check 8021 files; focused suites **200 passed, 2 warnings in 9.63s**; suite-inventory 21 match; api-route-contracts 364 handlers 0 canned; permission matrix 52 API/23 UI; route-permissions 43 declared none new; enumerations no new gaps.
- Probes **16/16 pass** first-hand: `UnknownPackage` names `catalog.books`; `IncompatibleHostVersion` names `core.design >= 99.0.0`; `UnknownWidget` names `core.design/not.a.widget`; BookMaker import honestly refuses naming `canvas.studio`; 5 gates in issue order; seed 5474 bytes sha `b885181b5b6c423e` byte-identical to POC YAML; export byte-stable (1350 bytes, sha `63be2d55c84212e6`); raw-string import refused; delta = 9 files, 0 frontend/shell, 0 bookmaker hits in frontend trees.
- A mid-round mistake (my `write` replaced VALIDATION-2866.md wholesale, dropping rounds 8–2) was caught by `git diff --stat` and recovered by appending the older rounds from `git show HEAD:VALIDATION-2866.md` — no prohibited checkout/restore used; final diff is +11/-0.

## What didn't
- My first probe pass showed 4 FAILs — all probe-assertion bugs, not product bugs: injecting refusals into the BookMaker document hit the `canvas.studio` missing-package refusal first (validation order is correct; isolation on the importable first-party document was needed, mirroring the dedicated tests), and one gates assertion compared a sequence to a list. Fixed the probe only; `git diff --stat` after probes = empty (no product file changed).
- External blockers unchanged: AC-4 shell tokens/geometry + visual regression and the finalized-PDF DoD cannot be validated in this lane; the finalized PDF flow and graph execution remain UNVERIFIED until #2859/#2863/#2864/#2865 land.

## What might work next
- Owning lanes land #2859 (shell) and #2863/#2864/#2865 (catalog/commerce/canvas) using existing canonical authorities; do not fake module registration in BookMaker tests.
- After those land: merge develop into this branch (expect only ATTEMPT-RETRO.md to conflict), re-run the focused suites plus the integrated package suites, and validate import → approved book → finalized PDF → export/re-import losslessly against real canonical state, including shell geometry/accessibility per AC-4.
- The in-lane slice (schema, import/export doors, BookMaker data, 38 tests, inventory notes, 9-file delta) is merge-ready as a handoff; this round's durable increment is the round-10 first-hand re-validation evidence.
