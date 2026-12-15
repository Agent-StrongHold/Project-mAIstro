# ATTEMPT-RETRO — #2866 round 18 (L2866): verifier+writer re-validation at head 1c8a9e080a

## What I tried
- Frozen scope: issue #2866 at 1c8a9e080a, assigned develop base 330ca84812; verifier+writer role, no driver `check-*.log` supplied (13th consecutive round) → fresh battery, no prior claim adopted without re-proof. Prior job af6133f681 died ~40 s in on a gemini 429 — no work to salvage.
- Re-proved external blockers first: `git fetch origin develop` → origin/develop = 330ca84812 = merge-base (nothing to merge — the requested block is NOT a develop-sync conflict); `git merge-base --is-ancestor 9fbbb8cf0e8d origin/develop` → NOT contained (#2859 open/draft); `grep -rn 'canvas\.studio|catalog\.books|commerce\.fulfillment' packages/*/src` → no matches (modules unregistered); snapshot confirms #2861/#2863/#2864/#2865 open.
- Ran the full battery first-hand: ruff check + format (8035 files); 204 focused tests (`test_workspace_patterns test_module_registry test_home_layout_service test_composition_runtime test_home_routes` + `test_unattended_effect_approval_refusal`); CI-exact gates (argv confirmed in `.github/workflows/{ci,quality}.yml`): suite-inventory, api-route-contracts, conductor-permission-matrix, route-permissions, check_enumerations, check-reachability, check-reachability-dispositions, check-stale-baselines, capture-baseline-provenance `--mode verify`, `git diff --check`.
- Re-ran 9/9 functional probes from out-of-tree `/tmp/probe2866_r11.py` (re-read in full, run via `uv run python` — bare `python3` fails on `maistro.branding` import, an environment not a product issue); re-ran the AC-4 structural proof; re-verified inventory-note arithmetic (38 collected = +34 note + +4 note).
- Updated VALIDATION-2866.md (Round 18 entry) and this retro; no product change invented, no inventory note changed (no test added/removed/renamed).

## What worked
- Battery green and byte-stable across rounds: 204 tests identical to rounds 11–17; probes 9/9 with export sha `67ac7dbd5cd2db0b` (1336 B) and seed sha `b885181b5b6c423e` (5466 chars) identical to rounds 11–17; tree clean after probes.
- All ten CI-exact gates green at the merged head (1630 modules / 75 unreachable / 28 dispositions / 3 artifacts reproduce provenance / 364 handlers / 21 suites / 52 API + 23 UI / 43 declared).
- Honest-refusal architecture holds end-to-end: typed refusals name the offending package/version/widget; live BookMaker import refuses `UnknownPackage('canvas.studio')`; inventory notes reconcile exactly (+34 + +4 = 38 collected).

## What didn't
- Product DoD remains externally blocked, unchanged from rounds 11–17: canvas.studio/catalog.books/commerce.fulfillment are not registered (owned by open #2863/#2864/#2865, no PRs), so BookMaker import cannot proceed past the designed 422; #2859 (shell design) is unmerged so worksurface-tab entities (workspace_patterns.py:59–68), shell CSS tokens/geometry, visual regression and the finalized-PDF flow stay UNVERIFIED. AC-2's "registers widgets/persists worksurfaces" is therefore PARTIAL by documented reconciliation.
- No battery re-run can register absent modules; fabricating registration in tests is forbidden by the lane brief and prior consensus.

## What might work next
- Owning lanes land #2859 and #2861/#2863/#2864/#2865 → this lane merges develop (re-running `capture-baseline-provenance.py --mode capture` if module count changes — never hand-edit), implements worksurface materialization, then validates import → five approvals → finalized PDF → lossless export/re-import.
- Until then this lane is a handoff, not integration approval; do not repeat round-18's re-validation without a develop change or an owning-lane landing.
- Historical appendices: full round-by-round evidence lives in VALIDATION-2866.md and git history (rounds 1–17, e.g. `27a2b927be`, `607c04bf60`, `8d3bf68b79`).
