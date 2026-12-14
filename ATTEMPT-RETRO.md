# Attempt retrospective — lane L2866, job ce09f99ca7754dcfb38ec37247af6e5c

## What I tried
- Salvage first: `git log --oneline -15` / `git diff --stat` at dispatched head ed3f94d180 — clean tree, rounds 3–10 already committed; diagnosed prior "blocked" outcomes as external-dependency blockage, not tree failure, so this round was fresh verification + develop sync, not re-implementation.
- Job dir supplied **no `check-*.log` files** (7th consecutive round) → deterministic battery executed fresh: `uv sync --locked --extra dev`; `uv run ruff check .`; `uv run ruff format --check .`; focused suites (`test_workspace_patterns test_module_registry test_home_layout_service test_composition_runtime test_home_routes` + upstream's new `test_unattended_effect_approval_refusal`) → **204 passed**; CI-exact gates (`check-suite-inventory`, `check-api-route-contracts`, `check-conductor-permission-matrix`, `check-route-permissions`, `check_enumerations`, `git diff --check`) all green.
- develop sync: origin/develop advanced 5fe850ae → 0d811a23 (#2897 capabilities fix); `git merge origin/develop --no-edit` → single conflict in ATTEMPT-RETRO.md (upstream landed its own root retro), resolved to this lane's retro; merge committed cfe4cc40e9; `git diff --numstat origin/develop -- quality/` empty after merge.
- First-hand probes `/tmp/probe2866_r11.py` (out of tree) re-proving AC-1/AC-2/AC-3 at the merged head: **9/9 pass**.
- External blockers re-proven from git alone: `git merge-base --is-ancestor 9fbbb8cf0e8d origin/develop` → NOT contained (#2859 unmerged); 0 frontend/shell files in delta; 0 source-level `bookmaker` hits in frontend trees.

## What worked
- The in-lane slice (workspace_patterns service 1094 LOC, patterns routes, bookmaker.json seed, 38 tests) held up under a fully independent re-verification at the merged head: battery green (204 passed), gates green, 9/9 first-hand probes pass.
- Probing through the real authorities (`home_layouts` store, `GraphTemplate` store, record store) reproduces the tests' byte-stability claims live (1336 B round trip, sha `67ac7dbd5cd2db0b`) and shows the BookMaker import honestly refusing `UnknownPackage('canvas.studio')`.
- git-only blocker proof (`merge-base --is-ancestor`) avoids depending on snapshot staleness for the #2859 claim.

## What didn't
- First probe run had 2 probe-assertion bugs (not product bugs): `graph.hitl_gates` is a **tuple** compared against a list, and a function-name typo (`ac3_bookmaker_import_refused` vs `..._refuses`) raised NameError. Same failure class as round 10's probes — fixed in the probe only.
- AC-4 (shell CSS tokens/geometry + visual regression from #2859) and the finalized-PDF DoD remain **UNVERIFIED**: #2859 head 9fbbb8cf0e8d is not an ancestor of origin/develop and the canvas/catalog/commerce modules (#2863/#2864/#2865) still don't register (proven live). Cannot be closed from this lane without faking module registration, which prior retros and the lane brief forbid.

## What might work next
- Owning lanes land #2859 (shell design reference) and #2861/#2863/#2864/#2865 (catalog/commerce/canvas packages) using existing canonical authorities; do not fake module registration in BookMaker tests.
- Once those register, re-run the same 9-probe battery — probes 5 (import) and 9 (refusal) flip from refusal to success, and the finalized-PDF round trip becomes testable end to end.
- If a future round again finds no `check-*.log`, budget ~30 min for the fresh battery before touching anything else.
