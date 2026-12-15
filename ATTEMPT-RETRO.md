# ATTEMPT-RETRO — #2866 round 16 (L2866): develop sync to #2898 + stale-baseline gate reconciliation + fresh battery

## What I tried
- Frozen scope: issue #2866 at 8d3bf68b79, assigned develop base 330ca84812; verifier+writer role, no driver `check-*.log` supplied (11th round with `checks: []`) → fresh battery.
- Re-proved external blockers first: `git merge-base --is-ancestor 9fbbb8cf0e8d origin/develop` → exit 1 (#2859 still draft/unmerged); dispatch snapshot 2026-12-15T01:56Z shows #2861/#2863/#2864/#2865 open; develop's only new commit is #2898 quality tooling.
- Develop sync: `git merge origin/develop` → single conflict in `ATTEMPT-RETRO.md`; resolved per house pattern (lane primary, #2884 round-2 retro as appendix), committed `607c04bf60`. `git diff --numstat origin/develop -- quality/` = empty post-merge.
- Reconciled the NEW #2898 stale-baseline gate: `--mode verify` failed with `_generated_from is '1628 production modules', walk says '1630 production modules'` because this branch adds two reachable production modules (`services/workspace_patterns.py`, `routes/patterns.py`). Confirmed `check-reachability.py` green with the identical 75-module unreachable debt set (no new debt, no floor/grant change), then ran the designed fail-closed re-baseline `capture-baseline-provenance.py --mode capture` — diff is exactly the count 1628→1630 plus the row sha256.
- Fresh battery at the merged head: ruff check + format (8035 files), 204 focused tests, 5 prior CI-exact gates, 2 new #2898 gates (CI argv), `check-reachability-dispositions.py`, 9/9 functional probes (out-of-tree `/tmp/probe2866_r11.py`, re-read in full first), `git diff --check`.

## What worked
- The capture tool's fail-closed design: verify pinpointed the exact stale field; capture rewrote only the generated half (editorial comment preserved; unreachable list byte-identical). `git diff` = 2 files, 2 lines.
- Post-capture, all reachability-family gates green: `check-stale-baselines.py --inventory quality/stale-baseline-inventory.json` → "ok: 3 artifact(s)"; `--mode verify` → all three reproduce; `check-reachability.py` → 1630 modules / 75 unreachable; dispositions OK.
- Battery green and stable across rounds: 204 focused tests (identical count to rounds 11–15), probes byte-stable 1336 B sha `67ac7dbd5cd2db0b`, seed sha `b885181b5b6c423e`, honest `UnknownPackage('canvas.studio')` refusal.
- Merge-conflict pattern from prior rounds (lane-primary retro) applied without loss of either side.

## What didn't
- Product DoD still externally blocked: live BookMaker HTTP import answers 422 naming `canvas.studio` (test_workspace_patterns.py:724–732) because canvas.studio/catalog.books/commerce.fulfillment are not registered; #2859 shell design reference remains unmerged, so AC-4 (shell tokens/geometry + visual regression) and the finalized-PDF flow stay UNVERIFIED.
- No amount of battery re-running can register absent modules; fabricating registration is forbidden by the lane brief.

## What might work next
- Owning lanes land #2859 (shell design reference) and #2861/#2863/#2864/#2865 (core protocols, catalog, commerce, canvas) — then this lane merges develop, re-runs the battery, and validates import → five approvals → finalized PDF → lossless export/re-import against real canonical state.
- Worksurface materialization (workspace_patterns.py:59–68) is the first in-lane item to implement once the shell authority exists.
- If develop adds more production modules before this branch merges, re-run `uv run python scripts/capture-baseline-provenance.py --mode capture` (designed flow, fail-closed) and commit the regenerated rows — never hand-edit `quality/reachability-baseline.json`.

## Historical appendices (full text preserved in git history)
- **#2884 implement round 2** (`330ca84812`, develop side of this merge): stale-baseline capture tooling, production inventory (3 artifacts), CI wiring, 37 new tests; full battery green at `2fd7ea7b42`.
- **#2866 rounds 1–15**: preserved in VALIDATION-2866.md below and in git history (`683040f48a` / `8bb5b86db7` / `08d1d18c98` / earlier).
