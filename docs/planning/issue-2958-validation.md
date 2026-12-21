# Issue #2958: bounded validation and blocked implementation handoff

## Scope and decision

This checkpoint covers only `rubric-ontology-eval-spine` (#2958, part of #789),
starting at `0857318467063b6aff2433620cc0b0e6d7afc84a`.
The retired `epic-789-slices.json` at commit `e624837169` supplies the slice title,
not additional acceptance criteria. The captured issue body likewise delegates
scope to that ledger. The bounded interpretation is Rubric registration/Goal
revision binding and eval evidence on the producing Run/NodeRun/Attempt.

**Blocked; not merge-ready implementation.**
[ADR-092926-7a01](../adr/ADR-092926-7a01-closed-loop-design-process.md)
is `Proposed`. Its “Merge-blocking status” and “Status and ratification” sections
explicitly prohibit landing Rubric persistence or eval wiring before separate
ratification on `develop`. The ADR index also lists it as Proposed.
[ADR-093026-7a90](../adr/ADR-093026-7a90-design-process-is-a-first-class-object-graph.md)
is also Proposed and declares no supersession. This lane must not accept either
ADR onto itself. Existing library implementations are preserved, not taken as
permission to bypass the gate. No runtime, ledger, grant, or test changes were made.

Prior attempt evidence records provider quota/access failures and a GitHub
preflight rate limit, not a demonstrated implementation defect. The starting
diff was clean. The supplied job directory contained no `check-*.log` files.
Captured dispatch evidence sufficed; no new GitHub requests were needed.

## Executed checks

Commands run from the assigned worktree:

- `uv sync --locked --extra dev`: passed.
- `uv run ruff check .`: passed (existing invalid-noqa warnings).
- `uv run ruff format --check .`: passed; 5,066 files already formatted.
- `uv run python scripts/check-adr-index.py`: passed; index agrees with ADR front matter.
- `git diff --check`: passed.
- `uv run pytest` with these six explicit paths and `-x -q`:
  - `packages/maistro-core/tests/ontology/test_rubric_model.py`
  - `packages/maistro-core/tests/ontology/test_rubric_contracts.py`
  - `packages/maistro-core/tests/ontology/test_design_loop_kind_fencing.py`
  - `packages/maistro-core/tests/projects/test_rubric_store.py`
  - `packages/maistro-core/tests/runs/test_eval_on_run.py`
  - `packages/maistro-core/tests/runs/test_eval_on_run_pg_internals.py`
  - Result before and after dev dependency sync: **93 passed, 11 skipped**.
    PostgreSQL fixture legs require
    `MAISTRO_TEST_PG_DSN`; skips are not acceptance evidence.

These are existing tests, not additions; there is no suite inventory delta.

## Acceptance evidence and remaining limits

| Slice requirement | Executed evidence | Limit |
| --- | --- | --- |
| First-class Rubric kind | `test_rubric_model.py`, `test_rubric_contracts.py`, kind-fencing suite passed; production registration is `maistro.ontology.rubric.register_rubric_kind` | Library boundary only; shipped host registration/adoption UNVERIFIED |
| Exact Goal/Rubric revision binding, historical recoverability | `test_rubric_store.py` passed, including revision updates and persisted Run bindings | Tests supply a Goal catalog; canonical host Goal integration UNVERIFIED |
| Scores name the producing Run/NodeRun/Attempt | `test_eval_on_run.py` passed on memory/SQLite, including foreign/missing spine rejection | Real PostgreSQL persistence UNVERIFIED |
| Re-evaluation preserves earlier evidence on the same spine | Retry and append-only cases in `test_eval_on_run.py` passed | End-to-end production Evaluate dispatch UNVERIFIED |
| No competing Goal/eval authority | Kind-fencing tests passed; no runtime changes in this lane | Does not establish host authorization or end-to-end behavior |
| Separate contract ratification before implementation | ADR and index inspected | NOT MET: ADR remains Proposed |

Production call sites already exist in `maistro_design.model_judge` and
`maistro_design.proof`; their presence alone is not proof of a reachable shipped
Goal-to-Rubric-to-eval workflow. No UI or full-stack acceptance claim is made.

## Resume after the gate

1. Have the governing contract ratified separately through the owning lane;
   reconcile the two Proposed ADRs and their overlapping specs there.
2. Preserve existing Rubric and RunStore implementations. Trace actual host Goal
   catalog/ontology wiring before deciding whether any runtime repair is needed.
3. Run the PostgreSQL fixture legs against a migrated test database and exercise
   the shipped host path. Add focused behavioral regression tests only for an
   evidenced defect, with an inventory note for any test additions.
4. Do not close #789 or #2958 based on this checkpoint.
