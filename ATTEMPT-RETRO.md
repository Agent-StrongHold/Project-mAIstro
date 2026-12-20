# ATTEMPT-RETRO — lane L2940, issue #2940 (M4-B slice 4: Gauntlet-gated promoter wiring)

## What I tried
- Worktree clean at `0857318467` (ancestor of develop); fast-forwarded to the stated base
  `eebe672ba4` first. All 4 prior attempts died on provider quota before touching the tree.
- Found the never-merged PR #2803 (`pr/2803`, commits `8eb9ea6fc6`, `3704280e99`) that
  implemented this exact slice on an older develop; cherry-picked both onto develop as
  `af9762f8e3` and `b95b5d9a7e` (original author preserved), resolving only
  `ATTEMPT-RETRO.md` / inventory-note conflicts.
- Did NOT carry #2803's ledger commit (`8bb6672b33`): no ledger edits in an implementation
  round. `git diff --numstat origin/develop -- quality/` is empty.
- Touched: `container.py` (`_wire_learning_promoter`, `learning_evaluator` param,
  `Container.learning_promoter`), `types/config.py` (explicit `LearningsConfig` knobs),
  `memory/learnings/promoter.py` (Actor.SYSTEM promotion + fault containment),
  `agents/base.py` (contained turn-path passes), `protocols/memory.py` +
  `learnings/embeddings.py` + `learnings/durable_hybrid.py` (forward `actor`/`authority`),
  hive `adapters/maistro_core.py` (reads `container.learning_promoter`),
  `_vulture_whitelist.py` (stale "never instantiated in src" comment corrected),
  tests (`test_promoter_container_wiring.py` new, `test_base.py` +5, `test_durable_hybrid.py`
  extended, 3 hive stub-container tests), inventory note rewritten with this round's evidence.
- Isolated PG 18 pgvector container `maistro-pg2940` (127.0.0.1:5441), `alembic upgrade head`
  (→ 080), PG legs run via `MAISTRO_TEST_PG_DSN`.

## What worked
- Focused suites with PG DSN: learnings + agents + all `test_container_*.py` + model-egress
  composition → 1672 passed; wiring file 9/9 incl. PostgreSQL leg; 40 hive-conductor adapter
  modules → 958 passed / 37 skipped.
- Mutation kills: (A) a second `promote_learning` caller module → only-door pin fails;
  (B) Gauntlet-less promoter on the no-evaluator path → `test_without_evaluator_no_promoter_is_constructed`
  fails; (C) `authority=Actor.AGENT` swap → SYSTEM_MANAGED turn promotion test fails. Each
  reverted exactly (tree clean afterwards).
- CI-argument gates vs `RATCHET_BASE_REV=origin/develop`, all EXIT 0: ruff check/format,
  `mypy --strict packages/maistro-core/src` (988 files, after `uv sync --extra bootstrap`),
  radon-baseline 122→122, wiring-reads, agent-store-writes, owned-store-access,
  promotion-surface, shipped-surface-truth, model-egress, reachability-dispositions,
  stale-baselines (`--inventory quality/stale-baseline-inventory.json`), doc-links,
  suite-inventory (`+14` accepted), diff-coverage (all measured changed files ≥90%/80%).

## What didn't
- Three ledger ratchets EXIT 1, one root cause (debt fixed by the wiring), left for the
  exact-debt-ledger CI-repair round:
  - `check-vulture-baseline.py`: "Fixed debt must be pruned from the candidate ledger." →
    `config/settings.py::unused variable 'promotion_threshold'`,
    `types/config.py::unused variable 'promotion_threshold'`,
    `memory/learnings/promoter.py::unused class 'LearningPromoter'`.
  - `check-reachability.py` / `check-ratchet-provenance.py` /
    `capture-baseline-provenance.py --mode verify`: "3 module(s) newly REACHABLE — drop them
    from the baseline": `maistro.memory.learnings.approval`, `maistro.memory.learnings.promoter`,
    `maistro.memory.mutations` (78→75 unreachable of 1693).
- `xenon` is not installed by `uv sync --locked --extra dev`; used radon-baseline (EXIT 0)
  as the CC proxy — new/changed functions are all A-ranked (`_wire_learning_promoter` A(2)).

## What might work next
- CI-repair round (exact-debt-ledger): prune the 3 vulture rows; re-derive
  `quality/reachability-baseline.json` via `uv run python scripts/capture-baseline-provenance.py
  --mode capture` (never hand-edit `_generated_from`); prune the same 3 modules from the
  `memory-advanced-retrieval` group in `quality/reachability-dispositions.json` and reword its
  "unreachable-by-construction" rationale. Then re-run the three gates + `--mode verify`.
- Optional: a production `LearningEvaluator` (slice 3, #2939) is what actually arms the door in
  a deployment; until hive `_construct_runtime` supplies one, `container.learning_promoter`
  stays `None` (no evaluator, no door) — verify that is the intended M4-B sequencing.
- Container `maistro-pg2940` (port 5441) is still running; remove when no longer needed.
