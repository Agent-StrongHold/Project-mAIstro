---
inventory-delta:
  packages/maistro-design/tests: +5
---
# 2960-public-proof-lineage

Verification round for slice #2960 (`public-proof-lineage`, epic #789 / #795):
the M7-A6 proof Run with inspectable Goal-Rubric-Explore-Execute-Evaluate-Refine
lineage. The proof (`maistro_design.proof.run_design_loop_proof`), the lineage
read model (`maistro.runs.lineage`), and `test_design_loop_proof.py` already
existed at the starting head; every acceptance criterion was re-run against
reachable behavior rather than trusted from the retired ledger. One criterion
was proven only by a non-discriminating test, and that is what this change
fixes. No production code changed.

Added to `packages/maistro-design/tests/test_design_loop_proof.py` (+5 tests,
0 removed), all in `TestRunNeverAdvancesWithoutDecision` plus one module-level
tripwire:

- `test_parked_run_refuses_resume_until_a_person_answers[memory|sqlite]` drives
  the real durable executor to the `evaluate.accept` fence and asserts the
  parked record is a canonical human pause with `kind: "hitl"` and
  `resume_at: None`; that `resume_durable_graph` without an answer raises
  `HITL run must receive an answer before resume` and leaves the record at the
  same version with no `hitl_answers`; that the person's redirect is what moves
  it to the refine fence (again a human pause, one decision on record); and that
  the second fence refuses an unanswered resume the same way.
- `test_lineage_carries_every_attempt_of_every_node_run[memory|sqlite]` pins the
  exact per-NodeRun Attempt ordinals (explore x1 each, execute x1, evaluate
  [1, 2], refine [1, 2, 3]; nine total) and that the re-evaluation Attempt's
  durable result names `awaiting_human_review` at the fence.
- `test_proof_driver_imports_no_timer_primitives` AST-parses `proof.py` and
  refuses any `asyncio`/`time` import or `sleep`/`call_later`/`call_at`/
  `call_soon`/`wait_for`/`Timer` call.

Why these are meaningful: the pre-existing `test_proof_advances_only_on_decisions`
only asserted `run.finished_at is not None` and `answered_at` truthy, which a
timer-driven driver would also satisfy. Each new test was shown to fail against
the regression it names (scratch mutation run): the tripwire fails on an
injected `import time` and on a bare `sleep()`; the refusal test fails with
`DID NOT RAISE ValueError` against an executor that returns the record instead
of refusing; the lineage test fails when one Attempt is dropped from the
projection.

Acceptance evidence (this round): `test_design_loop_proof.py` 47 passed on
`[memory]`/`[sqlite]`; `packages/maistro-core/tests/runs/test_run_lineage.py`
15 passed, 0 skipped, with the `[postgres]` leg executed against a migrated
pgvector/pg18 (`alembic upgrade head` -> 080); `scripts/check-reachability.py`
exit 0 with `maistro_design.proof` in the reachable set.
