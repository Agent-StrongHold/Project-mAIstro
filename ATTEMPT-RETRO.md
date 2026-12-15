# Attempt retrospective — lane L2866, job b113ccfcd6074ab8824263134f9bc16e

## What I tried
- Salvage first: `git log --oneline -20` / `git diff --stat` / `git status` at dispatched head 76bce5aa9f — clean tree, exactly round 13's docs commit; prior attempt 085c1b5 died ~1 s in on a provider rate limit (`groq/qwen/qwen3.8-27b` 413 ITPM 7000) with zero work done. Diagnosed prior outcomes as external-dependency blockage, not tree failure → this round is fresh verification, not re-implementation.
- Job dir supplied **no `check-*.log` files** (10th consecutive round; manifest `checks: []`) → battery executed fresh at 76bce5aa9f: `uv sync --locked --extra dev` (467 resolved, clean); `uv run ruff check .` (All checks passed!); `uv run ruff format --check .` (8028 files); focused suites (5 pattern-adjacent files + `test_unattended_effect_approval_refusal.py`) → **204 passed, 2 warnings in 6.43 s**; CI-exact gates (args grepped from workflows): check-suite-inventory (21 match), check-api-route-contracts (364 handlers, 0 canned), check-conductor-permission-matrix (52/23), check-route-permissions (43 none new), check_enumerations (no gaps), `git diff --check` clean — all green.
- develop check: `git fetch origin develop` → origin/develop = 09ad85d61e = the assigned base (0 commits behind). Blockers re-proven first-hand: `git merge-base --is-ancestor 9fbbb8cf0e8d origin/develop` → NOT contained (#2859 still open/draft); this round's dispatch snapshot (2026-12-15T00:29Z, 109 API calls) shows #2861/#2863/#2864/#2865 all open. No sync needed.
- First-hand probes `/tmp/probe2866_r11.py` (re-read in full before use, out of tree): **9/9 pass**, exit 0, tree clean after. Byte-shas identical to rounds 11/12/13 (export 1336 B `67ac7dbd5cd2db0b`; seed 5466 chars `b885181b5b6c423e`).
- AC-4 structural proof re-run: delta vs base = exactly the 9 manifest surfaces, 0 frontend/shell files, `git grep -il bookmaker` over both frontend trees = no matches.
- VALIDATION-2866.md prepended with Round 14 (purely additive); inventory notes unchanged — no tests added/removed/renamed (suite-inventory gate confirms 21 suites match).

## What worked
- The in-lane slice (workspace_patterns service, patterns routes, bookmaker.json seed, 38 tests) held up under another fully independent re-verification: battery green, gates green, 9/9 probes pass with byte-identical digests to rounds 11–13.
- Probing through the real authorities (home_layouts store, GraphTemplate store, record store) reproduces the byte-stability claims live and shows the BookMaker import honestly refusing `UnknownPackage('canvas.studio')`.
- The surviving round-11 probe script ran bug-free again; re-reading it before use cost nothing and validated the assertions.

## What didn't
- Nothing product-side failed. AC-4 (shell CSS tokens/geometry + visual regression from #2859) and the finalized-PDF DoD remain **UNVERIFIED**: #2859 head 9fbbb8cf0e8d is not an ancestor of origin/develop and canvas/catalog/commerce modules (#2861/#2863/#2864/#2865) still don't register (proven live by probe 9's honest `UnknownPackage('canvas.studio')` refusal). Cannot be closed from this lane without faking module registration, which the lane brief forbids.

## What might work next
- Owning lanes land #2859 (shell design reference) and #2861/#2863/#2864/#2865 (catalog/commerce/canvas packages) using existing canonical authorities; do not fake module registration in BookMaker tests.
- Once those register, re-run the same 9-probe battery — probes 5 (import) and 9 (refusal) flip from refusal to success, and the finalized-PDF round trip becomes testable end to end.
- If a future round again finds no `check-*.log`, budget ~25–30 min for the fresh battery before touching anything else; reuse `/tmp/probe2866_r11.py` after reading it, since it encodes the round-10/11 assertion fixes.
