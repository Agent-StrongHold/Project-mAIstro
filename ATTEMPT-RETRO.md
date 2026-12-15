# ATTEMPT-RETRO — #2866 round 17 (L2866): verifier+writer re-validation at head 27a2b927be

## What I tried
- Frozen scope: issue #2866 at 27a2b927be, assigned develop base 330ca84812; verifier+writer role, no driver `check-*.log` supplied (12th consecutive round) → fresh battery, no prior claim adopted without re-proof.
- Read repository instructions; extracted issue body from the supplied dispatch snapshot (4 checkboxes + DoD); re-proved external blockers first: `git fetch origin develop` → origin/develop = 330ca84812 = merge-base (no sync needed); `git merge-base --is-ancestor 9fbbb8cf0e8d origin/develop` → NOT contained (#2859 open/draft); snapshot confirms #2861/#2863/#2864/#2865 open, none with a PR.
- Ran the full battery: ruff check + format (8035 files); 204 focused tests (`test_workspace_patterns test_module_registry test_home_layout_service test_composition_runtime test_home_routes` + `test_unattended_effect_approval_refusal`); CI-exact gates (argv from `.github/workflows/{ci,quality}.yml`): suite-inventory, api-route-contracts, conductor-permission-matrix, route-permissions, check_enumerations, check-reachability, check-reachability-dispositions, check-stale-baselines (`--inventory quality/stale-baseline-inventory.json`), capture-baseline-provenance `--mode verify`; `git diff --check`.
- Re-ran 9/9 functional probes from out-of-tree `/tmp/probe2866_r11.py` (re-read in full first, run from /tmp); re-ran the AC-4 structural proof (delta frontend/shell file count, frontend `git grep -il bookmaker`); re-read the mounted HTTP refusal test and the worksurface-deferral docstring (workspace_patterns.py:59–68).
- Updated VALIDATION-2866.md (Round 17 entry) and this retro; no product change invented, no inventory note change (no test added/removed/renamed — suite-inventory gate confirms 21 suites match).

## What worked
- Battery green and byte-stable across rounds: 204 tests identical to rounds 11–16; probes 9/9 with export sha `67ac7dbd5cd2db0b` (1336 B) and seed sha `b885181b5b6c423e` (5466 chars) identical to rounds 11–16; tree clean after probes.
- All ten CI-exact gates green at the merged head, including the round-16 #2898 stale-baseline re-baseline (1630 modules / 75 unreachable, dispositions 28 groups, all three artifacts reproduce provenance).
- Honest-refusal architecture holds end-to-end: schema refusals name the offending package/version/widget; live BookMaker import refuses `UnknownPackage('canvas.studio')`; the mounted HTTP test asserts 422 naming canvas.studio (test_workspace_patterns.py:724–732).

## What didn't
- Product DoD remains externally blocked, unchanged from rounds 11–16: canvas.studio/catalog.books/commerce.fulfillment are not registered (owned by open #2863/#2864/#2865, no PRs), so BookMaker import cannot proceed past the designed 422; #2859 (shell design) is unmerged so worksurface-tab entities (workspace_patterns.py:59–68), shell CSS tokens/geometry, visual regression and the finalized-PDF flow stay UNVERIFIED. AC-2's "registers widgets/persists worksurfaces" is therefore PARTIAL by documented reconciliation.
- No battery re-run can register absent modules; fabricating registration in tests is forbidden by the lane brief and prior consensus.

## What might work next
- Owning lanes land #2859 and #2861/#2863/#2864/#2865 → this lane merges develop (re-running `capture-baseline-provenance.py --mode capture` if module count changes — never hand-edit), implements worksurface materialization, then validates import → five approvals → finalized PDF → lossless export/re-import.
- Until then this lane is a handoff, not integration approval; do not repeat round-17's re-validation without a develop change or an owning-lane landing.
- Historical appendices: full round-by-round evidence lives in VALIDATION-2866.md and git history (rounds 1–16, e.g. `607c04bf60`, `8d3bf68b79`, `9d5854aef1`).
