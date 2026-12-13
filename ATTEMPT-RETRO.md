# Attempt retrospective — lane L2826 round 8 (CI-repair: vulture per-identity ledger)

## What I tried
- Re-verified every round-7 claim fresh instead of trusting it: origin/develop still at
  c2053468 with zero pack_lanes rows in base `ratchet-authorizations.json` (two-merge rule
  confirmed live); the four failing gates reproduced at head 821104d6e8 (vulture 1196→1204;
  lifecycle PackLaneState NEW; both reachability provenance gates; convergence matrix was
  already green — round 7's "four gates" list was partly stale).
- `packages/maistro-core/src/maistro/factory/pack_lanes.py`: removed the `PackLaneState`
  second work-state vocabulary — the lane's state is now the child Run's canonical
  `RunStatus` (+ `TERMINAL_RUN_STATUSES`); budget/quota truths ride `termination_reason`.
  Eliminated all 8 unauthorized vulture identities by genuine consumption: `budget_remaining`
  derives via the `budget_consumed` property, child-run reads via the `child_run` property,
  `stop()` now really reclaims lapsed-lease Attempts through the public `reclaim_attempts()`
  (its docstring already claimed it), terminal receipts emit budget units/reason/attempt ids
  to structlog, and `PackLaneAttemptRequest` gained `__post_init__` fail-fast validation.
- `scripts/check-reachability.py`: classified `maistro.factory.pack_lanes` as an
  inactive-contract-leaf in `_EXCLUDED_PACKAGE_PYTHON` per the established #1893/#2625
  precedent used for its factory siblings; pruned the candidate reachability-baseline row +
  note, the `factory-pack-lane-contract` disposition group, the 8 banked vulture rows, and
  the stale `PackLaneState` lifecycle classification (all pure deletions).
- `docs/architecture/CONVERGENCE-MATRIX.md` Shared-contracts row `few` → `none`;
  `docs/testing/inventory-notes/auto-2826-...-d821.md` delta +44 → +49 with prose;
  `2826-validation.md` round-8 addendum.

## What worked
- All gates green at the repair commit, CI-exact args: `check-vulture-baseline.py
  packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 1196→1196 (exit 0);
  `check-execution-lifecycles.py` 19→19; `check-reachability.py`,
  `check-reachability-provenance.py`, `check-reachability-dispositions(-provenance).py`,
  `check-convergence-matrix.py`, `check-ac-state.py`, `check-model-egress.py`,
  `check-ratchet-provenance.py`, `check-shipped-surface-truth.py` all exit 0.
- Root ledger-identity tests 116 passed (`test_check_convergence_matrix`,
  `test_check_execution_lifecycles`, `test_check_reachability_dispositions`,
  `test_reachability_baseline_identity` — the four that failed CI at 2d9e48cdcb).
- Factory suite 100 passed (49 in test_pack_lanes.py); full `packages/maistro-core/tests`
  19460 passed / 1420 skipped / 9 xfailed in 11m; mypy clean; ruff check + format clean;
  `check-suite-inventory.py` ok after the recorded +5 delta.

## What didn't
- Banking-only repair is mechanically impossible from this lane: the vulture gate judges new
  debt against the merge-base ledger and `load_authorizations` reads the base's grants, so
  rounds 1–7's candidate-ledger rows could never pass. This round eliminated the debt
  instead of banking it.
- Round 7's retro over-claimed: convergence-matrix and the plain dispositions gate were
  already green at 821104d6e8; its "reachability provenance gates exit 1" needed the
  no-pipe re-run to confirm (first run's exit code captured `tail`'s, not the script's).
- AC1/AC2/AC3/AC4/AC5/AC6 product criteria remain unproven — no composition root exists
  (#2831 owner scope), no landlock/seccomp execution of real work inside the spawned
  sandbox, no mid-turn token ledger, no UI/Agent/API parity harness. Code changes here do
  not manufacture that evidence.

## What might work next
- Owner decision A: land the #2831/#2823 Factory worksurface wiring (imports pack_lanes
  from a reachable module) — then prune the `_EXCLUDED_PACKAGE_PYTHON` entry per the
  #41/#1852 precedent and prove AC1/AC6 against real runners.
- Owner decision B: land trusted-base grants on develop if the library-contract posture is
  preferred for any residual identities.
- AC2: execute real Attempt work inside the spawned Blast Door sandbox (pass the sandbox
  into the wired runner path) with landlock/seccomp conformance tests; AC3: mid-turn usage
  reporting through the executor; AC5: killed-worker replay test against a durable store.
