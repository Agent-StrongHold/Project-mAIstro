# ATTEMPT RETRO — lane L22 / job f7933f27 (epic #22 decomposition, revision-2 re-verify round)

## What I tried
- Salvaged the committed revision-1 decomposition at `6ad564feb3` (`docs/planning/epic-22-slices.{md,json}`, clean tree) instead of rewriting it.
- Merged the declared develop base `d24d159c8b` into the branch. Add/add conflict on `ATTEMPT-RETRO.md` (develop carried the L948 lane's retro) resolved to this lane's version with `git show HEAD:ATTEMPT-RETRO.md > ATTEMPT-RETRO.md` — no checkout/restore/clean; merge commit `5275d67d17`.
- Proved product-code identity between the MD's first base and the synced head: `git diff --stat 47fe63e702 HEAD -- packages/ scripts/ .github/ alembic/ docs/adr docs/specs` is empty (develop changed only sibling `docs/planning/*` + `ATTEMPT-RETRO.md`).
- Re-executed, rather than trusted, every "executed" claim in the MD: `uv run pytest packages/maistro-core/tests/memory/learnings <5 persistence learning suites> -q`; `issubclass` membership table over the five stores; the finding-6 defect script; a `SYSTEM_MANAGED` denial script; `pytest --collect-only` on `test_gauntlet.py`.
- Re-read all 15 full-path and 30 short `path:line` cites against the tree (`sed`/`awk` line dumps + an in-range checker), fixed 4 imprecisions, added a citation key, and re-derived the PR↔child mapping from `git log origin/develop --grep`.
- Gates with CI arguments: `scripts/check-doc-links.py`, `scripts/check-backlog-consistency.py`, `scripts/check-adr-index.py`, `uv run ruff check .`, `uv run ruff format --check .`, JSON contract script.

## What worked
- `358 passed, 1 warning in 2.02s`; membership table reproduced exactly (only `InMemoryLearningStore` is a `LearningLifecycleStore`; `HybridLearningStore` matches none).
- Defects reproduced: `stage=validated | text='totally different claim B' | validated_by='gauntlet-x'` after dedup; `supersede at capacity: old row readable: False`.
- New executed evidence: under `SYSTEM_MANAGED`, `promote_learning` and `check_auto_promotions` with the default actor both raise `MemoryWriteDenied`; row stays `active`/`memory`.
- Gates: doc-links `broken relative links: 0` (3977 files); backlog `OK: 167 backlog items parse`; adr-index OK; ruff `All checks passed!` / `7932 files already formatted`; JSON `7 slices, exact keys`, MD headings match.
- Net diff vs `d24d159c8b` is exactly `ATTEMPT-RETRO.md` + the two planning docs; tree clean after commit.

## What didn't
- Three guessed import paths failed before the real ones were found: `ModuleNotFoundError: No module named 'maistro.memory.learnings.protocols'` (actual `maistro.protocols.memory`), `'maistro.persistence.durable_learning'` (actual `maistro.memory.learnings.durable_hybrid`), `AttributeError: module 'maistro.types.memory' has no attribute 'Actor'` (actual `maistro.memory.exposure.Actor`).
- One `cd` into the worktree transiently failed (`cd: /home/dev/Git/wt/auto-22-22-decomposition: No such file or directory`), so a grep batch ran from another cwd; I discarded those results and re-ran after confirming `pwd`, HEAD and `git status`.
- The dispatch snapshot does not evidence PR #1754/#1755/#1753 in the issue threads (only #1756 and #1751 appear); the MD's "Landed as" column is now backed by merge-commit subjects instead.

## What might work next
- Supervisor: validate `docs/planning/epic-22-slices.json` and seed the 7 slugs; owner decides Slice 4's promotion principal (independent Gauntlet as `Actor.SYSTEM`) and Slice 6's `PromotionScope` amendment before lanes start.
- Slice 2 implementer: turn the two executed in-memory defects into the failing regression tests; append the alembic migration after tip `076`, never renumbering.
- Slice 3 implementer: lift `CanonicalTrialEvaluator` (`test_gauntlet.py:799`) into `src`, replace constant-success trials with a measured comparison, reuse the container `RunStore`.
- Slice 4 implementer: start from the executed `SYSTEM_MANAGED` denial as the failing turn test.
