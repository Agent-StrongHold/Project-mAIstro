# Attempt retrospective — lane L22 / job 27ec0b0d02de4ae79679a34b9fd99215 (epic #22 decomposition)

## What I tried
- Read the dispatch snapshot (`dispatch-context.json`: epic #22, comments, timeline, children #117-#121, PR #1743, milestone #8, initiative #450) and the repo's slice-doc conventions (`docs/planning/epic-15-slices.*`, `epic-948-slices.*`, `epic-946-slices.json`).
- Read the landed M4-B code at head `47fe63e702`: `memory/learnings/{store,lifecycle,gauntlet,promoter,evidence,approval}.py`, `persistence/{pg,sqlite}_learnings.py`, `agents/base.py`, `agents/context_builder.py`, `container.py`, `memory/exposure.py`, `governance/promotion.py`, plus ADR-103, ADR-100126-8c2d, ADR-100126-a9c4, SPEC-283.
- Traced production reachability with whole-package greps (`LearningPromoter`, `learning_promoter`, `LearningEvaluator`, `InMemoryLearningLifecycle`, `effectiveness`, promotion entry points) across `packages/*/src`, server and Hive backend.
- Executed: `uv run pytest packages/maistro-core/tests/memory/learnings ... -q` (358 passed); a `issubclass` protocol-membership script over the five store classes; a script reproducing two in-memory store defects (dedup overwriting a VALIDATED row; supersede at capacity).
- Wrote `docs/planning/epic-22-slices.md` (7 slices, dependency order) and `docs/planning/epic-22-slices.json` (7 items).
- Validated: shape/order/dependency script over both files; cited `path:line` resolution script; `scripts/check-doc-links.py`; `uv run ruff check .`; `uv run ruff format --check .`; `scripts/check-backlog-consistency.py`.
- No product code, test, ledger or backlog file was touched.

## What worked
- Baseline green: `358 passed, 1 warning in 5.73s` for the learnings + learning persistence suites.
- Protocol membership proved the gap: `PgLearningStore`, `SqliteLearningStore`, `DurableHybridLearningStore`, `HybridLearningStore` -> `LearningLifecycleStore` **False**; only `InMemoryLearningStore` True.
- Reachability greps: zero non-test constructions of `LearningPromoter` / `InMemoryLearningLifecycle`; zero `LearningEvaluator` implementers; `learning_promoter` appears only at `agents/base.py:247,270,510,511,623,631` and `agents/factory.py:604,639` (never injected by `container.py:3527`).
- Defect reproduction output: `after dedup overwrite: validated | text: 'totally different claim B' | validated_by: gauntlet-x` and `supersede at capacity: old row readable: False`.
- Gates: doc-links `broken relative links: 0` (3973 files); ruff `All checks passed!`; format `7928 files already formatted`; backlog `OK: 167 backlog items parse`.
- Deliverable validation: `slices: 7 | priorities: ['P1','P1','P1','P0','P1','P1','P2']`, `RESULT: OK`.

## What didn't
- First membership script failed: `ImportError: cannot import name 'EmbeddedLearningStore' from 'maistro.memory.learnings.embeddings'` — the class is `HybridLearningStore`; re-ran with the correct name.
- An `&&`-chained grep short-circuited on a no-match (exit 1) and skipped later greps; re-ran them with `;` separators.
- My citation checker regex only parsed full-path cites (6) and single-range short cites; comma-separated cites (`container.py:4131-4144`, `promotion.py:263,391`, `test_stage_grants_no_authority.py:46,58,90`) were verified by hand from earlier grep output, not by script.
- No PG-backed test was executed (not needed for a docs-only lane; Docker was available but unused).

## What might work next
- Supervisor: validate `docs/planning/epic-22-slices.json` and seed the 7 slugs; owner reviews Slice 4's ADR-057 principal decision (independent Gauntlet as `Actor.SYSTEM`) and Slice 6's `PromotionScope` decision gate before any lane starts.
- Slice 2 implementer: start from the executed defect script (dedup-overwrite of a VALIDATED row, supersede at capacity) as the failing regression tests; append the alembic migration after the current head, never renumbering landed revisions.
- Slice 3 implementer: lift `CanonicalTrialEvaluator` from `tests/memory/learnings/test_gauntlet.py:799` into `src`, replace the constant-success trial with a measured baseline-vs-conditioned comparison, and reuse the container's canonical `RunStore`.
- Slice 4 implementer: add a container-level test per backend and a `SYSTEM_MANAGED` turn test proving a promotion denial never reaches `handle()`'s catch-all.
- If a PG round-trip is wanted during planning review: `DOCKER_HOST=unix:///var/run/docker.sock docker compose up -d` the pgvector service, then `uv run pytest packages/maistro-core/tests/persistence/test_pg_learning_stage.py -q`.
