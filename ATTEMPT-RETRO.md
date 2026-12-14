# Attempt retrospective — lane L2866, job 49200ce20fc04601a07089876a4e9e1f

## What I tried
- Salvage first: `git log --oneline -15` / `git status` at dispatched head 3ff416eb43 — clean tree, exactly the round-11 docs commit; prior attempt 8e47b9e7 died on a provider error after ~4s (gemini/gemini-4-hydrogen 400, "Function call is missing a thought_signature"), zero work done. Diagnosed prior outcomes as external-dependency blockage, not tree failure → this round is fresh verification + develop sync, not re-implementation.
- Job dir supplied **no `check-*.log` files** (8th consecutive round; manifest `checks: []`) → battery executed fresh at merged head 6efaec5949: `uv sync --locked --extra dev`; `uv run ruff check .`; `uv run ruff format --check .`; focused suites (`test_workspace_patterns test_module_registry test_home_layout_service test_composition_runtime test_home_routes` + `test_unattended_effect_approval_refusal`) → **204 passed**; CI-exact gates (`check-suite-inventory` 21 match, `check-api-route-contracts` 364 handlers 0 canned, `check-conductor-permission-matrix` 52/23, `check-route-permissions` 43 none new, `check_enumerations` no gaps, `git diff --check` clean) — all green.
- develop sync: origin/develop advanced 0d811a23 → 09ad85d6 (#2895 docs-only); merge conflict in ATTEMPT-RETRO.md resolved to this lane's retro via `git show HEAD:ATTEMPT-RETRO.md` (no destructive checkout); merge committed 6efaec5949; `git diff --numstat origin/develop -- quality/` empty.
- First-hand probes `/tmp/probe2866_r11.py` (out of tree) at 6efaec5949: **9/9 pass**, byte-shas identical to round 11 (1336 B `67ac7dbd5cd2db0b`; seed 5466 chars `b885181b5b6c423e`); tree clean after probes.
- External blockers re-proven: `git merge-base --is-ancestor 9fbbb8cf0e8d origin/develop` → NOT contained (#2859 unmerged); snapshot shows #2861/#2863/#2864/#2865 open; 0 frontend/shell files in delta, 0 source-level bookmaker hits in frontend trees.
- VALIDATION-2866.md prepended with Round 12 (purely additive); inventory notes unchanged — no tests added/removed (suite-inventory gate confirms 21 suites match).

## What worked
- The in-lane slice (workspace_patterns service, patterns routes, bookmaker.json seed, 38 tests) held up under a fully independent re-verification at the merged head: battery green, gates green, 9/9 first-hand probes pass.
- Probing through the real authorities (home_layouts store, GraphTemplate store, record store) reproduces the byte-stability claims live and shows the BookMaker import honestly refusing `UnknownPackage('canvas.studio')`.
- The surviving round-11 probe script in /tmp ran bug-free this round (round 10/11's probe-assertion lessons were already baked in).

## What didn't
- Nothing product-side failed. AC-4 (shell CSS tokens/geometry + visual regression from #2859) and the finalized-PDF DoD remain **UNVERIFIED**: #2859 head 9fbbb8cf0e8d is not an ancestor of origin/develop and canvas/catalog/commerce modules (#2863/#2864/#2865) still don't register (proven live by probe 9). Cannot be closed from this lane without faking module registration, which the lane brief forbids.

## What might work next
- Owning lanes land #2859 (shell design reference) and #2861/#2863/#2864/#2865 (catalog/commerce/canvas packages) using existing canonical authorities; do not fake module registration in BookMaker tests.
- Once those register, re-run the same 9-probe battery — probes 5 (import) and 9 (refusal) flip from refusal to success, and the finalized-PDF round trip becomes testable end to end.
- If a future round again finds no `check-*.log`, budget ~30 min for the fresh battery before touching anything else (this round took ~25 min end to end).
