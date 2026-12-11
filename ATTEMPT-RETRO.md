# ATTEMPT-RETRO — lane `L22` (m4b-gauntlet-promoter-pr-4), epic #22 slice 4 — develop-sync + verification round

## What I tried
- Resolved the preserved develop-sync block: completed the in-progress merge of `origin/develop` (`f53fbc9612`, epic-552 decomposition docs) into this branch; sole conflict was `ATTEMPT-RETRO.md` (both-modified vs the L552 lane's retro). Resolved in place to this lane's committed retro content (no destructive git), commit `f53d29b629`. `git diff 8bb6672b33..HEAD -- '*.py'` is empty — merge is docs-only.
- Verified the job directory had no `check-*.log` verifier files (confirmed again this round); re-ran the full deterministic battery locally at the merged head.
- Re-ran every CI gate with CI's exact arguments: `check-ratchet-provenance.py` (reachability-dispositions 75→72, 72/1611 unreachable, no candidate-approved expansion), `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (1196→1193), shipped-surface-truth, suite-inventory (21 suites), ruff check + format (7938 files), doc-links, backlog-consistency (167 items), mypy strict (915 files), pyright ratchet with CI's sync-then-install ordering (`uv sync --locked --all-extras` then `uv pip install pyright`, 22 ≤ 23), xenon exact scan (124 block = baseline 124, 0 module, 0 average).
- Re-ran the meaningful tests: wiring file 6/6 including the PostgreSQL leg against the real migrated PG 18 (`auto-22-slice4-pg`, 127.0.0.1:15944, `alembic_version` 076 = in-tree head `076_referral_attribution`); `test_base.py` 95; stage-grants + durable-hybrid 19 passed/1 skipped (skip = PG leg without DSN); hive adapter trio 57; learning lifecycle/promoter/gauntlet/evidence suites 112 with PG DSN.
- Spot-checked reachable production behavior: `container.py:2703` `_wire_learning_promoter` builds `ChainedGauntlet(IndependentTrialsGauntlet(evaluator, run_store), OutcomeEvidenceGauntlet())` only when an evaluator exists, else `None`; called at `container.py:3597`; hive bridge `adapters/maistro_core.py:221` forwards `container.learning_promoter`; `promoter.py:223` promotes as `Actor.SYSTEM`.
- Appended the post-sync verification record to `docs/testing/inventory-notes/22-m4b-gauntlet-promoter-wiring.md` (inventory-delta unchanged: +11).

## What worked
- Both previously-failing gates hold at the merged head: provenance EXIT 0 (the 8bb6672b33 disposition prune is real, 72 dispositioned = 72 unreachable) and vulture EXIT 0 (ledger 1193 = scan; no unbanked identities, so no ledger amendment was needed this round).
- Pyright reproduces the retro consensus: with CI's ordering, 22 ≤ 23 EXIT 0; the pre-existing findings are the documented baseline debt (workflow comment at `quality.yml:3002-3005`).
- The PG wiring leg passed against a genuinely migrated backend — container DB at alembic head 076, matching the inventory note's claim.

## What didn't
- No `check-*.log` verifier files exist in the job directory despite the dispatch naming them (third consecutive round); all validation re-executed locally.
- `ATTEMPT-RETRO.md` conflicts on every sibling-lane merge (fourth occurrence across lanes); resolved again this round.
- xenon/pyright are not in the locked dev venv — both needed explicit `uv pip install`; the xenon workflow's `|| true` would otherwise mask absence.

## What might work next
- Slice 3 (`m4b-canonical-trial-evaluator`, P1): the door accepts any `LearningEvaluator`; a production evaluator makes shipped promotion actually fire. Slices 5-7 per `docs/planning/epic-22-slices.md` follow.
- Branch is merge-clean vs `origin/develop` (net diff: slice-4 wiring + ledger repair + inventory note + this retro); supervisor review can proceed on the recorded evidence.
- Per-lane retro filenames (e.g. `ATTEMPT-RETRO-<lane>.md`) would stop the recurring cross-lane conflict.
