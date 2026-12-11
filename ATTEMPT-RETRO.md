# ATTEMPT-RETRO — lane L19, issue #19 epic decomposition (job 1d75d894b5e64563a8d326f38d7bfdc7)

## What I tried
- Found the worktree mid-merge on top of the prior lane's commits `471747a9c3` + `4c12cc580d`: `MERGE_HEAD` `5d9a3e73`, `AA ATTEMPT-RETRO.md`, 12 auto-merged `docs/planning` files staged. Backed everything up first to `~/Git/wt/_salvage/auto-19-19-decomposition-20261211T120018Z/`.
- Resolved in place (no reset/restore/checkout/abort): kept this lane's retro, committed merge `d09faa42b0`; `git fetch origin develop`, merged `origin/develop` `574e7ddd` (same conflict, same resolution) -> `fae260b1d9`.
- Re-verified the plan independently instead of trusting the prior retro: 14 `path:line` citations, `release.yml`/`release-installer.yml` DAG and `needs` edges, ADR-073126-c4e1 §1–§6, ADR-095, `promote_release.py` contract, tags, workflow/image inventory rows, `live-merge-boundary.json`, proof-harness docstrings.
- Re-read issue state from `dispatch-context.json` (11:58Z): #83–#90/#443 closed with the quoted closure evidence; #339/#346/#860/#564/#56/#62/#1036 open; no owner decision since the plan was written.
- `uv sync --locked --extra dev`, then doc-links, backlog, retired-guidance, `bump_version.py --check`, `check-release-consistency.py` (with and without `--releasing`), `release_guard.py` (two tags), branch-protection, workflow/image inventory, deployment-claims, shipped-surface-truth, suite-inventory, `ruff check`/`format --check`, `maistro-registry lint . --strict`, and both pytest commands from the plan.
- Corrected three plan statements and committed revision 2 as `c1504cf86a`.

## What worked
- Merge in place: after `fae260b1d9` the tree is clean and `git diff --stat origin/develop HEAD` is exactly `ATTEMPT-RETRO.md` + `docs/planning/epic-19-slices.{md,json}`.
- Every gate output quoted in the plan reproduced verbatim: guard exit 1 "has base version '1.0.0' but VERSION says '0.9.0'" and "has no '## [0.9.0]' heading"; "42 sites agree on '0.9.0'"; "21 on develop, 35 on main"; "ok: 21 suite(s) match the recorded inventory"; pytest 509 passed / 196 passed; `git ls-remote --tags origin` -> 0 refs.
- Fresh cache `board/campaign-map.json` (12:06Z) confirmed #2395/#2402/#1672 open and red, #2515 merged 2026-12-06.
- JSON contract re-checked programmatically: 7 items, keys exactly `slug,title,p`, kebab slugs, P0/P1, md headings match in order.

## What didn't
- Three prior prose claims were false as written (citations were right): "the only `replica` reference" (7 files under `scripts/` match), "#88 ... fourteen hermetic tests" (38 collected), and no "`execution.json` ... anywhere in the tree" (`quality/shell-execution.json` is tracked). Fixed in `c1504cf86a`.
- No `check-*.log` files exist in the job directory (manifest `checks: []`), so there were no driver-run checks to inspect.
- One transient `cd /home/dev/Git/wt/auto-19-19-decomposition` -> "No such file or directory" (same symptom as the prior retro); worktree healthy on re-check.
- Unverifiable here: PyPI/TestPyPI trusted publishers and the `release` environment (maintainer-only); nested-leaf PR check status is cache-sourced, not live.

## What might work next
- Supervisor: validate `docs/planning/epic-19-slices.json` and seed; re-read #339/#346/#860/#564 live before seeding and drop any closed scope.
- Owner: review the central claim (nine children closed, zero tag-driven release runs, no observed install/restore/soak evidence) and decide credit/reopen per child; the plan reopens nothing.
- Start with Slice 1 `epic-19-taggable-release-candidate`; today's guard failures are its regression oracle.
- Campaign hygiene: one root `ATTEMPT-RETRO.md` per lane conflicts on every develop sync (and a conflicted file was published as a retro on #19); a per-lane filename or a merge driver would remove the hazard.
