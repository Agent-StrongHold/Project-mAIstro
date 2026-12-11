## What I tried
- Salvage first: `git log --oneline -20`, `git status`, `git diff --cached --stat`. The prior L21 run had committed the plan (`85d5e79905`); a later develop sync (`git merge 358e845776`) was left mid-merge with `ATTEMPT-RETRO.md` "both added" (develop carries other lanes' retros).
- Backed up both retro sides plus staged/unstaged patches to `~/Git/worktrees/incoming-backups/auto-21/`, resolved to this lane's copy, committed the merge (`237689d736`), then merged the declared base `574e7ddd04` (`426cd0966f`) after `git ls-remote` confirmed remote develop equals that base.
- Re-verified the plan instead of trusting revision 1: inline JSON-contract + MD parity check; all 28 cited paths; 4 ADR statuses; the `file:line` anchors `optimizer_candidates.py:660`, `test_optimizer_promotion_gate.py:20`, `population.py:440`; route ordering/params (`routes/optimizer.py:64-141`); the six-family follow-up table (`SPEC-100126-a9c4:194-203`); the asserted gaps (`promotion.py:159-163`, `population.py:22/415`, `cycle.py:229`, `attribution.py:36-38`); child-issue mapping from `dispatch-context.json`.
- Re-ran every gate and test the plan cites; updated only the MD's evidence and validation sections to revision 2. Slice structure, titles and the JSON are unchanged.

## What worked
- Merge-resolution path: tree clean; net diff vs `origin/develop` is `ATTEMPT-RETRO.md` plus the two epic-21 docs; product code identical to `47fe63e702`.
- Gates: `uv sync --locked --extra dev` in lockstep; `ruff check .` "All checks passed!"; `ruff format --check .` 7,933 files; `check-doc-links.py` 3,979 files, 0 broken; `check-backlog-consistency.py` 167 items; `git diff --check` clean.
- Tests at the synced head: core `test_promotion_contract.py` 32 passed; Evolve four suites 112 passed (+`test_eval_ema.py` 6); Conductor `test_optimizer_promotion_gate.py` + two Evolve domain suites 58 passed/4 skipped without a DSN, and 17 passed/0 skipped with `MAISTRO_TEST_PG_DSN` against local pgvector `maistro_test`.

## What didn't
- Canonical `.env` `DB_PASSWORD` is not the running container's credential: `password authentication failed for user "maistro"`. Used the container's own `POSTGRES_PASSWORD` via `docker inspect` in-process instead (never printed); `maistro_test` already existed.
- No `check-*.log` in the job directory (manifest `checks: []`), so there were no driver-run checks to inspect.
- Revision 1's recorded values were stale at the new head: `ruff format` counted 7,929 files (now 7,933) and reported "invalid `# noqa`" warnings that no longer appear. Corrected in the MD.
- Campaign-wide: `ATTEMPT-RETRO.md` collides across lanes on develop (L905 and L948 copies landed there), and three retro comments posted on #21 contain raw `<<<<<<< HEAD` markers. Every lane merge will conflict on this path.
- UNVERIFIED by design: every slice acceptance criterion. They describe runtime behavior on a supported deployment and are planning, not proof.

## What might work next
- Owner reviews `docs/planning/epic-21-slices.md` (revision 2); supervisor validates `epic-21-slices.json` (7 items) and seeds under #21. Planning handoff only; not integration or closure approval.
- Execute S1–S4 before optimizer certification (S5); S6 after S4 alongside S5; S7 proves future effects. Pin SHAs and reproduce each claimed gap before repairing it.
- Supervisor: give retros a per-lane filename (or keep the root file out of develop) to end the add/add collisions.
- The eventual PR body must say "Part of #21"/"Refs #21", never "Closes" (`scripts/check-closure-targets.py`).
