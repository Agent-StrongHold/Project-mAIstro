# ATTEMPT-RETRO — epic #552 implement lane (slice `rsi-activation-contract`, L552)

## What I tried
- Read the dispatch snapshot (issue body, 145 comments, 8 linked PRs) and the
  in-tree slice plan (`docs/planning/epic-552-slices.md`); branch name maps to
  slice 1 (P0) — implemented ONLY that slice. Derived the 20-child set
  {#50,108,109,111,114,302-309,342,347,356,359,392,509,820} from the capture.
- New `packages/hive-conductor/backend/services/rsi_activation.py`: operator-recorded
  activation contract (setting `rsi_activation_contract_file`); required decisions
  backend/topology/cancellation/restart/report_trust as exact tokens, bounded
  `expires_at`, unknown contract versions refuse; refusals ride `RsiPolicyError`.
- Wired the gate: `routes/rsi.py::start_run` (both modes) and the review route's
  `approve` verb (the merge path) refuse without it; `services/rsi.py::status()`
  reports truthful `activation` state; `config.py` default unset = disabled.
- Quarantine evidence digest-bound: `quarantine.py` stamps `diff_sha256` on every
  verdict; `selfbranch.py` ships only presence AND cleared AND digest-match;
  `_default_pr_body` states the shipped evidence; `SPEC.md` selfbranch-5 + semantic
  conformance tests with absence-as-pass substitution battery extended.
- `sensitive_paths.py` +v3: `services/rsi_activation.py` escalates (closes the
  promotion-surface gap my module opened; no ledger edit).
- Docs: `docs/planning/epic-552-child-reconciliation.md` (entry-path enumeration +
  all-20-children slice mapping and dispositions) and
  `docs/testing/inventory-notes/552-rsi-activation-contract.md` (+18/+28 deltas).

## What worked
- Full validation, first-hand: maistro-rsi suite **1906 collected (1902 passed,
  4 skipped)**; Conductor backend suite **5447 (5326 passed, 121 skipped)** incl.
  the new 28-test activation battery; ruff check/format, doc-links,
  check-enumerations, suite-inventory (both suites reconcile), radon (124==124,
  **no ledger edit** — restructured `run_self_branch_attempt` to stay at the
  baselined C(13)), xenon (124==124), vulture CI-exact (1196==1196),
  promotion-surface (ok), reachability, interrogate (70.3% ≥ 64%).

## What didn't
- No `check-*.log` files exist in the job directory (fourth consecutive round);
  all validation re-executed locally.
- My first refactor dropped `run_self_branch_attempt` to C(12): radon failed with
  "Complexity improvements not banked in candidate ledger ... lower it to 12".
  Ledger edits are prohibited in ordinary implementation PRs, so I kept the
  baselined C(13) by removing a log-line ternary instead (the log now records the
  actual shipping decision, `quarantine_attests_shipped_diff`).
- The greenfield refusal test first hit a 422 (repo_path is a required body
  field), and `authorized_repo` had to be duplicated locally (per-file fixture,
  not in conftest) — both fixed in the test file.
- Adding the unavailable-check test, one edit's oldText anchor matched the
  malformed-verdict test's header and clobbered it (its body became unreachable
  code inside the new test, so the suite still "passed"). Caught by the
  unchanged collect count vs HEAD; both tests restored separately, collect
  1906, inventory re-reconciled before the final commit.

## What might work next
- Slice 2 (`rsi-canonical-containment`): real Tier 2+ backend receipts, image
  canary build, Tier 3-only refusal — the plan's Tier 3 dispatch reconciliation.
- Slices 3–7 per the plan's dependency order; slice 7 needs owner-reviewed
  activation evidence before any re-enable (the contract gates ships, it does not
  approve containment).
- Supervisor: seed the seven slices into the backlog (3/3 prior retros) and
  review `epic-552-child-reconciliation.md`; #50 remains the one open child.
