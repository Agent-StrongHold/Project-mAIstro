# ATTEMPT-RETRO — lane `L22` (m4b-gauntlet-promoter-pr-4), epic #22 slice `m4b-gauntlet-promoter-production-wiring`

## What I tried
- Salvaged the uncommitted slice-4 work found in the worktree (container promoter wiring): backed it up to `../incoming-22-gauntlet-promoter.patch` before anything else; verified every changed module against its callers/stores (protocol `actor`/`authority` kwargs already exist on InMemory/SQLite/PG stores).
- Resolved the develop-sync block in place: `git merge origin/develop` fast-forwarded `3213547f` -> `28e0b3edf` (declared base; docs-only, no conflict, no uncommitted file overlapped).
- Reproduced the note's PG claim myself: reused the prior attempt's `auto-22-slice4-pg` container (pgvector/pg18, port 15944, alembic head `076`), set `MAISTRO_TEST_PG_DSN`, ran the postgres parametrization — passed.
- Ran the CI-exact gates: `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (EXIT 0; the 3-row ledger prune is the "fixed debt must be pruned" direction), `check-reachability.py` (EXIT 0), `check-wiring-reads.py` (EXIT 0), `check-suite-inventory.py` (EXIT 0 — the +11 note delta matches the new file's 11 nodes), pyright after `uv sync --locked --all-extras` + `uv pip install pyright` (22 errors <= baseline 23, none in changed files), mypy `--strict packages/maistro-core/src` (only pre-existing `maistro_bootstrap.cli` import-not-found, env-only), ruff check/format (clean), `check-doc-links.py` (clean).
- Ran suites: `packages/maistro-core/tests` (19413 passed/1420 skipped/9 xfailed), `packages/hive-conductor/backend/tests` (first run: 2 failed), container wiring tests (125 passed), adapter tests (35 passed).
- Root-caused the 2 failures: `adapters/maistro_core.py:221` reads `container.learning_promoter` directly (required by the wiring-reads ratchet — `getattr` would not count as an `ast.Attribute` Load), but two `SimpleNamespace` stubs in `test_effective_gateway_key.py` lacked the field. Fixed the stubs (`learning_promoter=None`), reran the file (22 passed) and the full hive suite (5298 passed).

## What worked
- The salvage was sound: full maistro-core suite green (19413), full hive-conductor suite green after the stub fix (5298), all ratchets EXIT 0 under CI-exact arguments, PG leg passes on real migrated PG 18.
- The fast-forward develop sync unblocked the branch without touching the salvage.

## What didn't
- First hive run failed `TestNoPlaceholderCredential` (2 tests) with `AttributeError: 'types.SimpleNamespace' object has no attribute 'learning_promoter'` at `adapters/maistro_core.py:221` — the salvage updated three stub tests but missed these two, while its comment wrongly claimed a "tolerant read".
- `uv sync --locked --all-extras` prunes pip-installed pyright (CI installs it after sync); my first pyright attempt produced an empty report ("Failed to spawn: `pyright`").

## What might work next
- Supervisor/PR review: the net branch diff vs `origin/develop` is the slice-4 promoter wiring (container `_wire_learning_promoter` + `learning_evaluator` param + `Container.learning_promoter`, `Actor.SYSTEM` Gauntlet promotion, turn-path containment in `agents/base.py`, `LearningsConfig` gauntlet knobs, hive bridge read-through) + 11 new test nodes + inventory note + the 3-row vulture/reachability ledger prunes (scan-verified).
- Slice 3 (`m4b-canonical-trial-evaluator`, P1) is the natural follow-up: the container door accepts any `LearningEvaluator` caller-supplied object; a shipped production evaluator is still open.
- If CI pyright disagrees locally: remember `PYRIGHT_BASELINE: 23` and the install-after-sync ordering in `quality.yml`.
