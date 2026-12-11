# ATTEMPT-RETRO — lane `L22` (m4b-gauntlet-promoter-pr-4), epic #22 slice 4 — verification/repair round

## What I tried
- Verified the committed slice-4 branch (8eb9ea6fc67c) against the slice-plan acceptance criteria rather than trusting prior claims: read the full diff (`container.py` `_wire_learning_promoter` + `learning_evaluator` param + `Container.learning_promoter`, `promoter.py` `Actor.SYSTEM` promotion + per-candidate containment, `agents/base.py` `_run_promotion_pass`/`_run_anti_pattern_capture`, `LearningsConfig` gauntlet knobs, hive bridge read-through, protocol `actor`/`authority` params) and mapped each criterion to its test.
- Reproduced the known prior finding first: `uv run python scripts/check-ratchet-provenance.py` EXIT 1 — `memory-advanced-retrieval` still dispositioned `maistro.memory.learnings.approval`/`.promoter`/`maistro.memory.mutations`, pruned from `reachability-baseline.json` by the wiring. Confirmed via the scan that all three became reachable (promoter wired in shipped composition; 72 unreachable of 1611).
- Repaired `quality/reachability-dispositions.json`: pruned the 3 stale rows, recorded the slice-4 event in the rationale. Gate re-run EXIT 0 (72 dispositioned = 72 unreachable).
- Ran every CI gate with its exact workflow arguments: vulture (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`, 1196→1193, EXIT 0), shipped-surface-truth, suite-inventory, radon baseline (124→124), xenon (124 = baseline, module/average clean), mypy --strict (915 files clean), pyright ratchet, ruff check/format — all EXIT 0.
- Ran tests: the new wiring file (16 passed + postgres leg 1 passed on real migrated PG 18 via `auto-22-slice4-pg`, port 15944, alembic head), `test_base.py` (95), `test_durable_hybrid.py`, `test_stage_grants_no_authority.py` (3), sqlite/pg learning-lifecycle persistence (47), hive `test_effective_gateway_key.py` + `test_maistro_core_adapter.py` + `test_materialized_model_authority.py` (57), then both full suites.
- Updated `docs/testing/inventory-notes/22-m4b-gauntlet-promoter-wiring.md` with the independent verification record (no inventory-delta change: still +11).

## What worked
- The disposition prune is exactly what the provenance gate demanded ("prune the disposition"); removals need no authorization, only shape consistency — EXIT 0 immediately after the edit.
- Pyright reproduces the retro consensus: before `uv sync --locked --all-extras` it reported 24 errors (> baseline 23) from 3 `reportMissingImports` in the incomplete venv; after CI's sync-then-install ordering, 22 ≤ 23, EXIT 0. Not a branch regression.
- Full maistro-core suite: 19417 passed / 1416 skipped / 9 xfailed (4 skipped-for-implementer tests ran with the local service stack up — zero failures either way). Full hive-conductor backend suite: 5298 passed / 121 skipped, matching the note exactly.

## What didn't
- The job directory contained no `check-*.log` files despite the brief saying to inspect them; all validation was re-run from scratch.
- First xenon attempt reported 0 violations because xenon was absent from the venv and the workflow's `|| true` masks that; installed xenon and re-ran to get the real 124 = baseline 124.

## What might work next
- Slice 3 (`m4b-canonical-trial-evaluator`, P1) is the natural follow-up: the container door accepts any `LearningEvaluator`; a production evaluator makes shipped promotion actually fire. Slices 5-7 (lifecycle wiring, effect traceability, closeout evidence) follow per `docs/planning/epic-22-slices.md`.
- No code changes were needed in this round beyond the ledger repair; the branch diff vs develop is review-ready on the evidence above.
