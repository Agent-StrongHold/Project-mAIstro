# ATTEMPT-RETRO — lane L19, issue #19 epic decomposition (job bf3eb7d7de0e49069f3f9580bcfaf433)

## What I tried
- Read the dispatch snapshot (`dispatch-context.json`, 101 sources) programmatically: epic #19, its nine direct children (#83–#90, #443), comments and timeline. Never read the 7.9 MB file linearly.
- Resolved nested-leaf state (#339, #346, #860, #564, #56, #62, #1036) from the local supervisor cache `/home/dev/maistro/board/campaign-map.json` (generated 2026-12-11T07:51Z). No `gh`/API calls — the API is rate-limited.
- Verified claims against the tree at `47fe63e702`: ran `bump_version.py --check`, `check-release-consistency.py`, `release_guard.py` (two tags), `check-branch-protection.py`, `check-workflow-inventory.py`, `check-image-inventory.py`, `check-deployment-claims.py`, `check-shipped-surface-truth.py`, `check-doc-links.py`, `check-backlog-consistency.py`, `check-suite-inventory.py`, `maistro-registry lint . --strict`; ran targeted pytest (509 passed, then 196 passed).
- Read ADR-073126-c4e1 (release process), `release.yml` DAG/`needs` edges, `promote_release.py` soak contract, `quality.yml` synthetic-bundle step, backup/restore scripts, #1820 support-matrix evidence, existing `docs/planning/epic-*-slices.{md,json}` for format.
- Wrote `docs/planning/epic-19-slices.md` (459 lines) and `docs/planning/epic-19-slices.json` (7 items); committed as `471747a9c3` (docs only). This file is a separate commit.

## What worked
- Treating "closed" children as unproven was confirmed by evidence, not assumption: `git ls-remote --tags origin` returns zero tag refs; `.github/workflows/release.yml:33` says "NOT YET EXERCISED"; `release_guard.py --tag v1.0.0-rc1` exits 1 (VERSION 0.9.0) and `--tag v0.9.0-rc1` exits 1 (no `## [0.9.0]` heading).
- Every `path:line` citation in the plan was script-checked (14 resolve) and spot-read; md headings match the JSON slugs and priorities in order.
- All offline gates exit 0 at this head with my files present; `check-suite-inventory.py` → "ok: 21 suite(s) match the recorded inventory".

## What didn't
- First `uv run` (with `UV_FROZEN=1`) created a bare base-deps `.venv`, so `python scripts/check-suite-inventory.py` exited 1: "One or more suites failed to collect" for `extensions/reference-*` and `packages/maistro-ext-harness/tests`. Cause was the venv, not the tree. Fixed by `uv sync --locked --extra dev` (exit 0, `uv.lock` unchanged); re-run exit 0.
- One `cd /home/dev/Git/wt/auto-19-19-decomposition` failed transiently ("No such file or directory") inside a compound command; the worktree was healthy on re-check (`git status` clean, HEAD unchanged).
- Could not verify from inside the repo whether PyPI/TestPyPI trusted publishers and the `release` environment exist (maintainer-only setup). Recorded as UNVERIFIED; Slice 3 verifies by read-back.
- Nested-leaf state is cache-sourced, not live. Recorded as ambiguity 3 in the plan: re-read before seeding.

## What might work next
- Supervisor: validate `docs/planning/epic-19-slices.json` against the contract (done locally: 7 items, keys exactly `slug,title,p`, kebab slugs, P0/P1) and seed; re-read #339/#346/#860/#564 first and drop closed scope.
- Owner: review the plan's central claim — all nine children are closed yet no tag-driven release run, observed installed-proof bundle, restore drill or soak evidence exists — and decide credit/reopen per child (the plan deliberately reopens nothing).
- Start with Slice 1 (`epic-19-taggable-release-candidate`): it is fully offline-provable and today's failing guard outputs are its regression oracle.
- If a future lane needs live issue state, budget API calls or refresh `board/campaign-map.json` before dispatch; `gh` was rate-limited this round.
