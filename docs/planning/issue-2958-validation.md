# Issue #2958: slice validation handoff (real-PostgreSQL and host-bridge evidence)

## Scope and decision

This checkpoint covers only `rubric-ontology-eval-spine` (#2958, part of #789),
starting at `0857318467063b6aff2433620cc0b0e6d7afc84a`.
The retired `epic-789-slices.json` at commit `e624837169` supplies the slice title,
not additional acceptance criteria. The captured issue body likewise delegates
scope to that ledger. The bounded interpretation is Rubric registration/Goal
revision binding and eval evidence on the producing Run/NodeRun/Attempt.

**Slice acceptance is implemented on `develop` and validated here; no runtime
changes were made in this lane.** The Rubric ontology kind, the ontology-backed
`RubricStore`, and eval-on-Run (`RunEvalScore` + `record_eval_score` +
`maistro.runs.eval`) all landed on `develop` via #2620 (2026-12-01), which also
carried the governing ADRs. This round upgrades the prior checkpoint's two
UNVERIFIED rows — real PostgreSQL persistence and shipped-host reachability —
with executed evidence, and records the one remaining governance item.

## Governance state (unchanged by this lane)

[ADR-092926-7a01](../adr/ADR-092926-7a01-closed-loop-design-process.md)
front matter still says `status: Proposed`, and its “Merge-blocking status”
section prohibits landing Rubric persistence or eval wiring before `Accepted`;
[ADR-093026-7a90](../adr/ADR-093026-7a90-design-process-is-a-first-class-object-graph.md)
is likewise `Proposed` with no supersession. Meanwhile the implementation those
ADRs gate is already on `develop` (landed with the ADRs themselves in #2620).
That contradiction — a Proposed ADR whose gated implementation already merged —
is a ratification/bookkeeping reconciliation for the owning contract lane
(#790, M7-A1). The ADR text forbids reaching `Accepted` in a lane that also
implements onto itself, so this lane does not flip the status; it documents the
contradiction and validates against the landed code. `scripts/check-adr-index.py`
passes: the index agrees the ADRs are Proposed.

## Executed checks (this round)

Commands run from the assigned worktree at head `488df6c7c`:

- `uv run ruff check .`: passed.
- `uv run ruff format --check .`: passed; 5,067 files already formatted.
- `uv run python scripts/check-adr-index.py`: passed.
- `uv run python scripts/check-suite-inventory.py`: passed — 21 suites match the
  recorded inventory (43,518 node IDs, 0 duplicates); the earlier deletion of
  `791-rubric-ontology.md`/`792-eval-on-run.md` deltas in #3092 left no drift.
- Dedicated PostgreSQL 18 (pgvector image, port 55459) started for this
  validation; `DATABASE_URL=…55459/maistro uv run alembic upgrade head` ran the
  full migration chain through `080` (Decision preference heads, ADR-121626-ebe5).
- `MAISTRO_TEST_PG_DSN=postgresql://maistro:…@127.0.0.1:55459/maistro uv run pytest`
  over the six slice suites (`test_rubric_model.py`, `test_rubric_contracts.py`,
  `test_design_loop_kind_fencing.py`, `test_rubric_store.py`,
  `test_eval_on_run.py`, `test_eval_on_run_pg_internals.py`):
  **104 passed, 0 skipped** (prior checkpoint: 93 passed, 11 skipped — every
  previously-skipped PostgreSQL leg now executed and green).
- `packages/maistro-design/tests/test_design_loop_proof.py` +
  `test_model_judge_governed.py` (same PG DSN): **53 passed** — the production
  `run_design_loop_proof` scenario and the governed model-judge node write and
  read `RunEvalScore` through the canonical `RunStore`.
- `packages/hive-conductor/backend/tests/test_dag_run_time_travel_routes.py`
  (bare python per suite convention): **19 passed** — includes the #1615
  acceptance that runs the real `run_design_loop_proof` (real `RubricStore` on
  `InMemoryOntology`) against the shipped product routes (time-travel
  inspection/timeline/fork), i.e. the proof Run's Goal→Rubric→eval lineage is
  readable through host route code, not only library calls.

No tests were added or modified: there is no suite inventory delta and no
inventory note is required.

## Acceptance evidence and remaining limits

| Slice requirement | Executed evidence | Limit |
| --- | --- | --- |
| First-class Rubric kind (`register_rubric_kind`) | `test_rubric_model.py`, `test_rubric_contracts.py`, kind-fencing suite passed; production call in `maistro.projects.rubric_store` | No host route mints user-facing Rubrics yet — later epic slices (#794/#795), not this slice's acceptance |
| Exact Goal/Rubric revision binding, historical recoverability | `test_rubric_store.py` passed on memory/SQLite/PostgreSQL, including revision updates and persisted `rubric_run_binding` rows | Shipped host instantiates `RubricStore` only via the backend proof-bridge test; host Goal-catalog wiring is epic-level work |
| Scores name the producing Run/NodeRun/Attempt | `RunEvalScore` requires `run_id`/`node_run_id`/`attempt_id` + Goal/Rubric revisions (`runs/model.py`); `test_eval_on_run.py` and `test_eval_on_run_pg_internals.py` passed on all three backends against migrated PG (alembic head 080) | None for library-scope acceptance |
| Re-evaluation preserves earlier evidence on the same spine | Retry and append-only cases passed, including PG legs; `open_re_eval_attempt` opens an Attempt on the same NodeRun | None for library-scope acceptance |
| Production Evaluate dispatch reaches the spine | `maistro_design.model_judge` and `maistro_design.proof` call `record_eval_score` in production; `test_design_loop_proof.py` + `test_model_judge_governed.py` (53 passed) exercise those call sites; shipped-host route bridge test passed (19 passed) | Judge method dispatch is caller-side; no UI/full-stack browser acceptance claimed |
| No competing Goal/eval authority | Kind-fencing tests passed; `eval_summary` reads only persisted Run evidence | M4 promotion and the hive `eval_judge` verdict surface are separate flows (#21, #2470), not second design loops |
| Separate contract ratification | ADRs inspected and index gate passed | NOT MET: both ADRs remain `Proposed` while their gated implementation already sits on `develop` via #2620 — reconciliation owned by the #790 contract lane, not this slice |

## Resume pointers for the owning lanes

1. Contract lane (#790): ratify/reconcile ADR-092926-7a01 and ADR-093026-7a90 —
   including the fact that #2620 already merged their gated implementation onto
   `develop` — then flip front-matter status through that lane alone.
2. Implementation lanes (#794/#795): the shipped host has no Rubric-minting
   route or persistent host Goal catalog yet; extend the host surface there,
   preserving `RubricStore`/`RunStore` contracts proven here.
3. Do not close #789 or #2958 based on this checkpoint; slice closure criteria
   are issue-ownership decisions.
