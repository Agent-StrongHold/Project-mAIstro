# ATTEMPT-RETRO — lane L2826, issue #2826 (pack-driven lanes), CI-repair round 2

## What I tried
- Salvaged the inherited state: an uncommitted merge of develop (b51b303) was in progress with a
  conflicted ATTEMPT-RETRO.md. Resolved in place (took ours; other side preserved at b51b303),
  committed the sync (5d25a790ee). Verified via `git diff 2d9e48cdcb -- quality/ docs/testing/`
  that the merge lost no ledger rows.
- Reproduced the CI failures locally and fixed the branch-fixable ones (42c388d9f2):
  - `quality/reachability-dispositions.json`: appended LIBRARY group `factory-pack-lane-contract`
    for `maistro.factory.pack_lanes` (owner prose names #2831/#2823 wiring).
  - `quality/execution-lifecycles.json`: classified `PackLaneState` PROJECTION (child-Run
    receipt projection; canonical spine authoritative) — candidate ledger half complete.
  - `docs/architecture/CONVERGENCE-MATRIX.md`: Shared-contracts Unreachable cell `none`→`few`.
- Ran the full local battery: ruff check/format, mypy (1036 files), reachability, dispositions,
  convergence matrix, suite inventory (21 suites), model-egress, and `check-ac-state.py
  --run-tests --ratchet` against a real dedicated pgvector container (alembic head, then green).
- 42 pack-lane tests pass; 115/116 of the four CI-failing gate-test files now pass.

## What worked
- Every gate that is branch-locally fixable is green with the gate's own mechanics:
  `check-reachability-dispositions.py` exit 0 (29 groups / 76 modules),
  `check-convergence-matrix.py` exit 0, `check-reachability.py` exit 0,
  `check-suite-inventory.py` exit 0, `check-model-egress.py` exit 0,
  `check-ac-state.py --run-tests --ratchet` exit 0 (wrote gitignored quality/ac-state.json),
  mypy + ruff exit 0, `uv run pytest packages/maistro-core/tests/factory/test_pack_lanes.py` 42 passed.
- The candidate side of both remaining gates is complete: vulture's 8 pack_lanes stable keys are
  banked (no "candidate bookkeeping" complaints), PackLaneState is classified — only the
  trusted-base authorization half still fails.

## What didn't
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
  → exit 1, authorization-only: "New Vulture debt is not authorized by the trusted base. Running
  --update in this branch cannot authorize it; land a reviewed grant first."
- `scripts/check-execution-lifecycles.py` → exit 1, authorization-only: "NEW work-state vocabulary
  is absent from the trusted base and has no already-landed authorization."
- Both read grants from the merge base (ratchet_provenance.load_authorizations); no branch-local
  edit can clear them, and grant edits are prohibited here. check-reachability-provenance.py and
  check-reachability-dispositions-provenance.py fail identically (same identity, same rule).

## What might work next
- Land ONE grant merge on develop (owner/issue/reason per entry), then re-merge develop here:
  `reachability: {"maistro.factory.pack_lanes": ...}` (also clears both reachability provenance
  gates and the dispositions row), `execution-lifecycles: {"maistro.factory.pack_lanes::PackLaneState": ...}`,
  and `vulture:` the 8 stable keys `packages/maistro-core/src/maistro/factory/pack_lanes.py::unused
  {variable 'budget_consumed', variable 'termination_reason', variable 'attempt_ids', variable
  'attempt_index', variable 'permission_gate', method 'reclaim_attempts', property 'child_run',
  property 'budget_consumed'}`. All 8 are test-consumed contract surface (receipt fields,
  PackLaneAttemptRequest, reclaim seam) — genuinely retained, not dead.
- Then the substantive AC work: Blast Door landlock/seccomp integration tests, composition-root
  wiring of PackLaneAttemptRunner to RunExecutionService.execute_node, UI/Agent/API parity.
