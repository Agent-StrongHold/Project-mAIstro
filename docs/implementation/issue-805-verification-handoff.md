# Issue #805 verification handoff — [M3-D1] Reconcile canonical Goals through the persistent Workspace Agent

Lane L805, job `b05df1f481324c958803703a65317880`, phase implement (verification writer).
Assigned head `c5e070d97d07800464972ee2c026a4d525ffbb21` (branch `auto-805`, clean at start);
develop base `7ad2e42df33e0916b9bae6136f9ad267b9ec868b` (= origin/develop tip, 2026-12-02).
No `check-*.log` files were supplied in the job directory; every check below was executed fresh.

## Lane-head situation (the governing fact)

The assigned head `c5e070d` **predates the entire #805/#806/#1572 substrate**:

- No `maistro.goals` package exists at `c5e070d` (`git ls-tree HEAD packages/maistro-core/src/maistro/`).
  The only Goal references are the interop ontology concepts
  (`packages/maistro-core/src/maistro/interop/contract.py:312-316`, `"maistro.goals"` / `goal_id` /
  `goal_revision`).
- PR #1575 ("feat(goals): canonical Goal store, append-only revisions, Subgoal lineage (#1572,
  partial)") was **closed unmerged**; the substrate landed on develop later (notably via the M3
  milestone drop #2529, commit `14acce617`, which introduced
  `packages/maistro-core/src/maistro/goals/` incl. `reconciliation/production.py` — the #805
  production decide-half).
- `develop` tip (`7ad2e42`) is 1171 commits ahead of the assigned head. The owner decision on
  #805 (2026-09-25) says #805 consumes the #1572 Goal store and "does not define it", and is
  blocked until #1572 lands. #1572 landed only after this head. Implementing #805 at `c5e070d`
  would therefore mean rebuilding already-merged upstream work on a stale base — rejected.

All acceptance verification below is consequently run against the **develop base `7ad2e42`**
(the code that would ship), in a detached read-only scratch worktree
(`/home/dev/Git/worktrees/verify-805-develop`). No commits were made there.

## Executed validation (develop base `7ad2e42`, exit 0 unless noted)

| Command | Result |
| --- | --- |
| `uv sync --locked --extra dev` | clean install |
| `uv run pytest packages/maistro-core/tests/goals -q` | **182 passed**, 24 skipped (PG-env skips) |
| `uv run pytest packages/hive-conductor/backend/tests/test_brief_commit.py packages/hive-conductor/backend/tests/test_canonical_recovery_cadence.py -q` | **25 passed**, 37 skipped |
| `RATCHET_BASE_REV=c5e070d... uv run python scripts/check-execution-lifecycles.py` | OK: 19 work-state vocabularies, all classified (3 CANONICAL) — no unclassified second execution lifecycle vs the lane base |

## Acceptance ledger (against reachable behavior at `7ad2e42`)

| # | Criterion | Verdict | Evidence |
| --- | --- | --- | --- |
| 1 | Enumerate owned active Goals without a chat session | **CONDITIONAL — see F1** | `GoalReconciler.sweep/recover` enumerate from the durable control store (`reconciler.py:195-231`, `due_goals`/`non_terminal_goals`); operator cadence ticks `reconcile_goals` in production (`hive-conductor/backend/services/canonical_recovery.py:55`); `test_recover_enumerates_from_durable_facts_only`, `test_goal_committed_with_no_wake_fact_is_sweep_due`. But only manually-enrolled control rows are visible (F1). |
| 2 | Decision consumes exact Goal revision + canonical Run/Event/HITL state | MET | `GoalAdmission.revision` recorded (`reconciliation/model.py`); admitter binds canonical current revision into the Run (`test_an_admission_is_fulfilled_as_a_bound_queued_run`, `goal_context_of` keys); fail-closed on missing revision (`test_a_goal_without_its_current_revision_refuses_fail_closed`). |
| 3 | One Goal, multiple Graph versions / Runs, identity stable | MET | `test_pursuit_runs_across_a_revision_bump_keep_their_own_language` (two Runs, distinct per-revision Graph language, same `goal_id`). |
| 4 | Success vs success/stop conditions, not latest Run status | MET | Policy never sets `PolicyDecision.complete` (`production.py` docstring + branches); `test_a_run_outcome_never_moves_goal_state` (canonical `SATISFIED` only via authorized transition, legality table `test_transition_legality_table`); stop-condition settle fences everything (`test_stop_condition_settles_the_goal_and_fences_everything_after`). |
| 5 | Failed/inadequate Run → new plan/Run, prior evidence preserved | **PARTIAL — see F4** | Mechanism tested at wake level (`test_a_replayed_wake_yields_the_same_key_and_a_new_wake_replans`, `test_a_goal_revision_bump_replans_under_a_new_decision_key`; `run.terminal` is an unblocking wake in `GOAL_WAKE_PATTERNS`). No test drives a FAILED Run through reconciliation into a later success. |
| 6 | Goal/Subgoal delegation preserves lineage, explicit accountability | **PARTIAL (documented deferral) — see F3** | Store level MET: `test_subgoal_lineage_preserves_parent_goal_and_project`, `test_agent_reassignment_is_an_explicit_recorded_transition`. Reconciliation level: production admitter refuses `subgoal` admissions loudly (`GoalDelegationUnsupported`, `test_a_subgoal_admission_refuses_instead_of_minting_an_empty_goal`); decomposition declared planner-owned (issue-7-handoff Round 16). |
| 7 | Wait/block without starting a Run | MET | `test_a_goal_in_pursuit_with_no_new_change_waits_wake_driven`; `TestBlockedGoalsSleep` (`test_hitl_blocked_goal_consumes_no_decisions_until_resolution`, non-unblocking wakes never shorten sleep); budget gate `test_an_exhausted_budget_gates_the_goal`. |
| 8 | Revision change → newest revision; historical Runs keep theirs | MET | Append-only revision chain (`test_goal_revision_chain_is_append_only_with_one_cas_winner`); binding immutable post-admission (`test_the_binding_is_immutable_after_admission`); replan binds rev 2 (`test_a_goal_revision_bump_replans_under_a_new_decision_key`). |
| 9 | No authorization broadening | MET | `ScopedGoalStore` rides the one `WorkspaceAuthorizer` (`goals/authorization.py`, #1150); `test_goal_discovery_uses_the_existing_workspace_authority`, `test_two_principals_cannot_reach_each_other_s_goals`, `test_a_chosen_identity_is_no_authorization_bypass`; admissions ride the same `admit_direct_work` seam as tasks/chat. |
| 10 | No OrchestratorRun/GoalRun/AgentJob/second executor | MET | `check-execution-lifecycles` OK (3 CANONICAL vocabularies); `test_control_records_carry_no_execution_lifecycle`, `test_store_never_creates_runs_itself`. |
| 11 | Required scenarios | **PARTIAL — see F3/F4** | covered: blocked Goal, human wait, revision-during-active-work, one-Run pursuit through `Goal -> Graph -> Run -> NodeRun -> Attempt` (`test_the_consumer_drives_the_admitted_pursuit_through_the_lineage`); SATISFIED at store level; **not demonstrated end-to-end: failed Run → replan → later success; delegated Subgoal at the decision level.** |
| 12 | #1823 Goal and canonical-service Goal enter the same decision path | **NOT MET in production behavior — see F1** | `brief_commit.py` (#1823) writes the canonical Goal through `ScopedGoalStore` (`brief_commit.py:669`) but nothing writes the matching reconciliation control row; every test enrolls by hand (e.g. `test_goal_reconciliation_production.py` `await container.goal_reconciliation_store.create_goal(...)`, `test_canonical_recovery_cadence.py::_durable_goal`). |
| 13 | Decision records exact consumed revision; stale decision cannot admit against superseded revision | MET | Admission carries `revision` + `decision_key` + `fence_epoch`; stale-holder fencing (`TestStaleHolderFenced`, `test_stale_reconciler_process_cannot_start_a_later_run`); dedupe-before-fence collapses replays (`test_decision_key_replayed_after_restart_admits_once`). |
| 14 | Real canonical state + deterministic fixture + shipped composition; no in-memory production enumeration | **PARTIAL — see F1/F2** | Tests use the real canonical store + composed SQLite Container; shipped composition exists (`container.py:3045-3054`: `wire_goal_reconciliation` + `FactDrivenReconciliationPolicy` + `GoalRunAdmitter`). On PostgreSQL the control plane answers `InMemoryGoalStore` with a loud warning (`reconciliation/wiring.py::wire_goal_reconciliation`) — documented #806 follow-up. |

## Findings

- **F1 — canonical→control enrollment gap (the main open defect).** No production code path
  writes a `goal_reconciliation_store` control row for a canonical Goal: `brief_commit.py:669`
  (#1823) commits the canonical Goal only; `GOAL_WAKE_PATTERNS` has no goal-creation event;
  `EventWakeBridge.handle` would refuse un-enrolled Goals anyway (`record_wake` unknown-goal
  refusal); `Container.reconcile_goals` sweeps only existing control rows. Production effect:
  a Goal created through #1823 or the canonical service is never enumerated or reconciled —
  acceptance 1 and 12 are unmet outside tests. Suggested repair (develop base): enroll the
  control row in the canonical commit path or a bounded cadence discovery half, plus a test
  proving an interview-created Goal enters the same decision path without manual enrollment.
- **F2 — PostgreSQL deployments get an in-memory reconciliation control plane**
  (`wire_goal_reconciliation` docstring: "tracked durable-backend follow-up for #806").
  Intake criterion "do not satisfy production enumeration with a hand-built in-memory Goal
  list" is not met on PG. SQLite (the default hive backend) is durable and fenced.
- **F3 — delegated-Subgoal decision semantics deferred** (planner-owned decomposition;
  loud `GoalDelegationUnsupported` refusal otherwise). Defensible and documented, but the
  issue's required test list includes "delegated Subgoal", demonstrated today only at the
  canonical store level.
- **F4 — no end-to-end "failed Run -> replan -> later success" scenario test**; the replan
  mechanism is covered with revision-bump/wake-replay fixtures instead.
- **F5 — wake bridge deliberately unwired**: `EventWakeBridge` (`reconciliation/wiring.py:72`)
  has no production constructor; documented in `docs/implementation/issue-7-handoff.md`
  Round 16 as unreachable until canonical event producers for `run.terminal`/`goal.changed`/…
  exist. Until then, reconciliation progresses via discovery + bounded sweep only, and a
  crashed post-Run window is repaired by sweep (`test_reopened_container_sweep_repairs_the_lapsed_physical_admission`).

## Recommended verdict and next actions

Verdict for this lane: **NEEDS-DEEP-REVIEW** (not MERGE-READY: acceptance 1/12 and parts of
5/6/11/14 are unproven in reachable production behavior; not a normal in-lane repair: the
assigned head predates the substrate the issue consumes).

Next actions for the campaign:
1. Re-route #805 to a lane based on the develop base (`7ad2e42` or later); the substance
   (decide-half + admitter + mechanics) already landed there — remaining work is F1 (enrollment),
   plus the F3/F4 scenario tests, and F2/F5 as tracked follow-ups with their own issues.
2. Until F1 lands, treat "Workspace Agent reconciles its Goals" as deterministically proven
   only for manually-enrolled control rows (SQLite), not for goals created through #1823 or
   the canonical service in a live deployment.

Scratch verification worktree `/home/dev/Git/worktrees/verify-805-develop` (detached at
`7ad2e42`, read-only, no commits) may be pruned after review.

## Round 2 (2026-12-02, lane head 2447d95 + develop merge 71811a6d) — F1/F4 resolved

The prescribed develop-sync resolution was executed: `origin/develop` (exactly the declared
base `71811a6d39df`) merged into `auto-805` with zero conflicts (merge commit `df0b28839`),
bringing the landed `maistro.goals` + reconciliation substrate into the lane. The findings
were then re-validated against the merged tree and repaired in place:

- **F1 (enrollment gap) — RESOLVED.** New production writer of reconciliation control rows:
  `maistro/goals/reconciliation/enrollment.py` (`enroll_goal` adopt-not-overwrite idempotent
  mirror + `EnrollingGoalStore` transparent `GoalStore` wrapper), composed once in
  `create_container` over the wired `goal_store`. Every creation route — the #1823 interview
  boundary via `goal_reader` (`ScopedGoalStore` over the wrapper; the engine resolves exactly
  this), the canonical service, direct writers — now lands the control row, so #1823 Goals
  and canonical-service Goals enter the same reconciliation decision path. Authorization is
  unchanged (the wrapper sits beneath `ScopedGoalStore`/WorkspaceAuthorizer and carries the
  canonical Goal's own lineage, never caller-supplied identity).
- **F4 (failed-Run scenario) — RESOLVED.** `test_a_failed_run_replans_and_a_later_run_earns_success`
  in `test_goal_reconciliation_production.py`: claim lineage + spine disposition FAILED ->
  `run.terminal` wake -> replan on the same Goal identity with prior evidence intact -> the
  replanned Run executed by the real consumer tick to earned completion -> no Run outcome
  moves Goal state.
- **F2 (PG control-plane twin) — unchanged, #806-owned** (wiring warns loudly; documented
  tracked follow-up). **F3 (delegated-Subgoal decomposition) — unchanged, deliberately
  deferred with a loud refusal** (`GoalDelegationUnsupported`; decomposition is the planner's
  desired-state language, store-level lineage/ accountability fully tested). **F5 (wake
  bridge production wiring) — unchanged, #806-owned** pending canonical event producers.

Evidence (all executed at the merged head): goals suite 192 passed/24 skipped; runs suite
1692 passed; events suite 480 passed; hive-conductor backend 4769 passed (3 cadence tests
updated to drop now-obsolete manual control-row writes); ruff check/format clean repo-wide;
mypy clean (980 files); `check-execution-lifecycles.py` OK (19 lifecycles, 3 CANONICAL,
unchanged vs base); `check-suite-inventory.py` OK with the new note
`docs/testing/inventory-notes/805-goal-reconciliation-enrollment.md` (+10 node IDs);
`check-durable-table-inventory.py` OK.

## Round 3 (2026-12-02, repair at lane head c57d68b9 → repair commit) — reconcile with the develop tip

The two develop-sync conflict resolutions on the lane (`1a67b3e0a`, `c57d68b9`) destroyed the
very files they meant to reconcile: `container.py` was left as an 8-line import stub (4756
lines of DI composition gone — `Container`/`create_container` unimportable), and
`test_container_pg_durable_events.py` / `test_goal_reconciliation_production.py` were gutted
(92 ruff errors incl. F821 undefined names; both suites failed collection). Round 2's F1
resolution (the `EnrollingGoalStore` wrapper) was also overtaken by events: the develop tip
`8f7cbf77c` (#2629 epic) landed the same production enrollment as the **#804 activation
seam** (`CanonicalGoalChangeBridge`, `goals/reconciliation/discovery.py`) — enrollment of
every committed canonical Goal change (explicitly including "Goals created outside chat",
#805), deduplicated durable wakes keyed by deterministic canonical event ids, persisted
`goal.changed` Events, and canonical terminal projections — composed once in
`create_container`, with its own coverage (`test_goal_discovery_bridge.py`,
`test_goal_container_wiring.py::test_create_container_activates_the_goal_change_seam`, the
activated-seam cadence tests).

Repair executed (this round):

- Restored from `origin/develop` (`8f7cbf77c`) verbatim: `container.py`,
  `tests/events/test_container_pg_durable_events.py`,
  `hive-conductor/backend/tests/test_canonical_recovery_cadence.py` (develop's version is
  the superset — the lane's only deltas there had regressed it), and
  `tests/goals/test_goal_reconciliation_production.py` as the base.
- Removed `goals/reconciliation/enrollment.py` and `tests/goals/test_goal_enrollment.py`:
  superseded by the #804 bridge. Keeping both would be two competing production writers of
  reconciliation control rows; keeping the wrapper unwired would be dead code (the vulture
  per-identity ledger already flagged `enrollment.py::canonical_store` as unbanked new debt).
- Kept the lane's one genuine production delta: the terminal-Goal fence in
  `GoalRunAdmitter.admit` (`production.py`) — a control row trailing a canonical terminal
  transition can no longer admit a pursuit Run (`GoalPursuitUnresolvable`), closing the
  crash-window hole the issue's "stale decision cannot admit work" criterion leaves open.
- Ported the two tests that carry that fence and the failed-Run acceptance scenario onto the
  restored test module (`test_a_terminal_canonical_goal_refuses_physical_admission`,
  `test_a_failed_run_replans_and_a_later_run_earns_success`); inventory note rewritten
  (+2, `docs/testing/inventory-notes/805-goal-reconciliation-enrollment.md`).

Evidence for this round is in the validation log below (ruff, targeted pytest, both
suite-inventory gates, vulture per-identity ledger at CI's exact arguments, execution
lifecycles).

## Round 4 — independent recertification at `da299f058` (2026-12-02)

Verifier-driver checks all green (ruff check/format, 21 production tests, suite
inventory). Fresh re-execution of every gate at this exact head, including the
negative proof the verifier could not run:

- develop tip fully merged: `git merge-base HEAD origin/develop` = `8f7cbf77c`
  (= origin/develop tip) — the PR-conflict block is resolved; lane diff vs develop
  is exactly the 4 surface files, `quality/` numstat-empty vs develop.
- `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'` (CI's exact quality.yml:1691 argv): 1210 == 1210, exit 0 —
  the `exact-debt-ledger` failure is confirmed fixed with no ledger amendment.
- radon 124 == 124; reachability 1545/79 with 27 disposition groups OK; wiring
  reads ledger matches; execution lifecycles 19 (3 CANONICAL); promotion surface
  ok; durable tables 131; OwnedStore + agent store-write gates ok; both
  suite-inventory gates (maistro-core/tests, hive-conductor/backend/tests) ok;
  mypy clean on `packages/maistro-core/src/maistro/goals`.
- Suites: goals 223 passed / 24 skipped; production module 21 passed; cadence
  16 passed; subgoal/lineage selection 10 passed / 1 skipped.
- Negative proof (not assumed from Round 3, re-executed): with the terminal fence
  block removed from `GoalRunAdmitter.admit`,
  `test_a_terminal_canonical_goal_refuses_physical_admission` FAILS; restored
  byte-identical (cp backup, `git diff` empty) and the full 21 pass again.
- Production composition re-read at this head: `container.py:3049-3058` wires the
  durable store + `FactDrivenReconciliationPolicy` + `GoalRunAdmitter`;
  `container.py:3393` wraps the canonical store in `CanonicalGoalChangeBridge`
  below `ScopedGoalStore` — enrollment of every committed Goal change (chat or
  not) with authorization unchanged.

Inventory note unchanged this round (delta stays +2; no test added or removed).

## Round 5 — develop-tip resync at merge `57a43fd11` (2026-12-02)

Develop advanced past the Round-4 base (`8f7cbf77c` -> tip `0644857f`: #2636
fleet-comms, #2639 CI coverage topology, #2640 Attempt -> ExecutionRuntime),
re-opening the PR conflict and invalidating the ledger recert. This round:

- Merged `origin/develop` into the lane: no overlapping paths (comm verified
  empty), merge auto-resolved, commit `57a43fd11` with parents `01403f678` and
  `0644857f`; `git merge-base HEAD origin/develop` = `0644857f` — the
  PR-conflict block is resolved again. `quality/` numstat-empty vs develop
  (no row loss through the merge); lane diff stays exactly the 4 surface files.
- The named CI failure, `exact-debt-ledger`, re-run at CI's exact
  quality.yml:1995 argv at the merge head: 1210 reviewed identities ==
  1210 findings, base resolves to `0644857f`, exit 0 — develop's new code
  (fleet-comms, ExecutionRuntime) is fully banked and the lane adds nothing
  unbanked.
- Post-merge battery: ruff check + format ok; production module 21 passed;
  goals suite 223 passed / 24 skipped; suite inventory ok at 19828 (= develop's
  recorded baseline + the lane's documented +2); execution-lifecycles 19/19
  (3 CANONICAL); reachability ok; promotion surface ok.
- Negative proof re-executed at the merge head: fence removed ->
  `test_a_terminal_canonical_goal_refuses_physical_admission` FAILS; restored
  byte-identical (`git diff` empty).

Inventory note unchanged this round (delta stays +2; no test added or removed).

## Round 6 — develop-tip resync at merge `956b557fe` (2026-12-02)

Develop advanced past the Round-5 base (`0644857f` -> tip `a51b1ad3a`: #2641 M1-E1
canonical Event envelope convergence), re-opening the PR conflict. This round:

- Merged `origin/develop` into the lane: zero overlapping paths (comm verified
  empty), merge auto-resolved, commit `956b557fe` with parents `754494a13` and
  `a51b1ad3a`; `git merge-base HEAD origin/develop` = `a51b1ad3a` (= develop
  tip) — the PR-conflict block is resolved. `git diff --numstat origin/develop
  -- quality/` is empty (no ledger rows gained or lost through the merge); the
  lane diff vs develop stays exactly the 4 surface files.
- The named CI failure, `exact-debt-ledger`, re-run at CI's exact
  vulture-ratchet.yml argv (`packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'`) at the merge head: 1210 reviewed identities == 1210
  findings, unclassified 0, never_allowlist 0, base resolves to `a51b1ad3a`,
  exit 0 — no ledger amendment required. The job's other two steps also exit 0
  (`check-ratchet-provenance.py`: 0 lifecycle violations, 55 provenance
  consumers; `check-shipped-surface-truth.py`: matrix complete).
- Post-merge battery: ruff check + format ok (7621 files); production module
  21 passed; goals suite 223 passed / 24 skipped (unchanged vs Round 5);
  develop's newly merged event suites pass on the merged tree
  (`test_recovery_sink_wiring.py` + `test_container_wiring.py`: 83 passed /
  1 skipped); suite inventory ok at 19836 (= develop tip's recorded count
  including #2641's note deltas + the lane's documented +2);
  execution-lifecycles 19/19 (3 CANONICAL).
- Negative proof re-executed at the merge head with the correct node id:
  fence removed -> `test_a_terminal_canonical_goal_refuses_physical_admission`
  FAILS; restored byte-identical (`git diff --quiet`) and the test passes
  again.
- Adjacency check for #2641: the reconciliation plane composes canonical
  events (`discovery.py`/`wiring.py` consume the canonical event publisher);
  the goals suite passing unchanged across the event-envelope merge is the
  cross-plane evidence.

Inventory note unchanged this round (delta stays +2; no test added or removed).

## Round 7 — independent re-verification at `55dea736d` (2026-12-02)

The merge-queue evaluation still reported `exact-debt-ledger: failure` against
PR #2642's pushed head `5c0793693` — a head the lane outlived three repair
rounds ago (workers cannot push, so the PR ref trails the local branch). This
round re-proves every claim at the current head against the *current* develop
tip, without assuming any earlier round's word:

- Develop has not moved: `origin/develop` tip is still `a51b1ad3a` and
  `git merge-base HEAD origin/develop` = `a51b1ad3a` — the Round-6 merge
  (`956b557fe`) already resolved the conflict block; no new merge needed.
- `exact-debt-ledger` re-run at CI's exact vulture-ratchet.yml/quality.yml
  argv (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`)
  at `55dea736d`: exit 0, 1210 reviewed identities == 1210 findings,
  unclassified 0, never_allowlist 0, base resolves to `a51b1ad3a`.
  `git diff --numstat origin/develop -- quality/` empty (no ledger delta).
  No amendment required; the failure verdict is stale relative to the branch.
- Salvage review of the prior block ("worker left uncommitted work"): the only
  untracked artifact is the prior worker's driver-facing `final_result.json`
  (mirrored verbatim in job `4841754e`'s `result.json`). It is not repo work;
  preserved untracked, not committed.
- Full goals suite re-run: 223 passed / 24 skipped. Seam + lineage +
  reconciliation-decision tests re-run explicitly (container seam, subgoal
  lineage, decision suite): 103 passed / 1 skipped.
- Negative proof re-executed at this head: terminal fence removed in
  `production.py` -> `test_a_terminal_canonical_goal_refuses_physical_admission`
  FAILS; restored byte-identical (sha256 `125dc4aa…` before == after,
  `git status` clean) -> 21 passed.
- `check-execution-lifecycles.py`: 19/19 classified (3 CANONICAL), exit 0 —
  no second execution lifecycle; the `GoalRun*` grep hits are the admission
  port `GoalRunAdmitter`, not a lifecycle vocabulary.
- Enrollment seam re-confirmed: `CanonicalGoalChangeBridge` composed at
  `packages/maistro-core/src/maistro/container.py:3393` beneath the scoped
  canonical Goal store; `test_create_container_activates_the_goal_change_seam`
  passing.

Inventory note unchanged this round (delta stays +2; no test added or removed).

## Round 8 — resync onto develop tip `e8576fac1` and gate re-certification (2026-12-02)

Develop moved past the Round-6 merge base: `origin/develop` tip became
`e8576fac1` ([M7-A16] Design Studio time-travel, #2638) — matching the repair
lane's stated develop base. This round synced and re-proved everything at the
new head without assuming any earlier round's word:

- Merge `origin/develop` (`e8576fac1`) into `auto-805` → merge commit
  `0720569d6`, resolved with zero conflicts (disjoint file sets: the develop
  commit touches `hive-conductor` time-travel routes/services, the
  `durable_runs` timeline, `quality/shipped-surface-truth.json` (+10 rows) and
  its own test files; this lane touches only the goals reconciliation fence,
  its tests, and docs). Per the quality-JSON row-loss rule:
  `git diff --numstat origin/develop -- quality/` is empty — no ledger rows
  lost in the auto-merge.
- `exact-debt-ledger` re-run at CI's exact
  `.github/workflows/vulture-ratchet.yml` argv at `0720569d6` with
  `RATCHET_BASE_REV=origin/develop`: `check-ratchet-provenance.py` exit 0
  (all 9 ratchets, base resolves to `e8576fac1`), `check-shipped-surface-truth.py`
  exit 0, `check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` exit 0 — 1210 reviewed identities == 1210
  findings, unclassified 0, never_allowlist 0. No ledger amendment required;
  the lane adds no vulture debt and `quality/` is byte-identical to develop.
- Validation battery at `0720569d6`: `ruff check .` exit 0; `ruff format
  --check .` exit 0 (7631 files); full goals suite 223 passed / 24 skipped;
  seam + lineage + conformance suites 55 passed / 13 skipped;
  `scripts/check-suite-inventory.py` full tree exit 0 (21 suites match the
  recorded inventory, including the suites the merge brought in).
- Negative proof re-executed at the merged head: terminal fence in
  `production.py` `admit()` disabled (`if False and …`) →
  `test_a_terminal_canonical_goal_refuses_physical_admission` FAILS (exit 1);
  restored from backup — sha256 `125dc4aa61373b8736e56741668404c7e0fcba10da13d13c74f01c52c4c2ddae`
  before == after, `git status` clean.
- The eleven acceptance-named tests re-run explicitly at this head, 15 passed
  / 2 skipped (parametrizations): settle-without-decision (already-satisfied),
  HITL-blocked consumes no decisions, bound-queued admission (one-Run
  success), failed-Run → replan → later success, no-change waits wake-driven,
  Subgoal lineage, revision-bump language isolation, fail-closed missing
  revision, container goal-change seam, authorized-member seam path, composed
  container reconciles into a canonical Run.
- `check-execution-lifecycles.py`: 19/19 classified (3 CANONICAL), exit 0 —
  the merge introduced no new execution lifecycle.
- Enrollment seam unchanged by the merge: `CanonicalGoalChangeBridge` still
  composed at `container.py:3393` beneath the scoped canonical Goal store.

Inventory note unchanged this round (delta stays +2; no test added or removed;
the merge's new suites arrived with their own notes from develop).

## Round 9 — CI-repair re-certification: exact-debt-ledger green at `23fc2f0df`;
failure verdict is anchored to the stale pushed ref (2026-12-02)

The merge-queue evaluation still reports `exact-debt-ledger: failure` for this
lane. This round re-proved the gate at the assigned head with CI's exact
`.github/workflows/vulture-ratchet.yml` argv and diagnosed why the verdict is
stale rather than a content defect:

- The three job steps were re-run at `23fc2f0df` with `RATCHET_BASE_REV`
  semantics identical to the PR path (base resolves to `origin/develop`
  `e8576fac1`):
  `check-ratchet-provenance.py` exit 0 (all 9 ratchets incl. vulture
  provenance; base `e8576fac123d`), `check-shipped-surface-truth.py` exit 0,
  `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'` exit 0 — **1210 reviewed identities == 1210 findings,
  unclassified 0, never_allowlist 0**. No ledger amendment is required or
  permitted at this head: `git diff --numstat origin/develop -- quality/` is
  empty, i.e. `quality/` is byte-identical to develop (vulture-baseline.json
  12 rules both sides).
- Root cause of the stale verdict: the pushed ref `origin/auto-805` trails at
  `5c0793693` — 12 commits behind the assigned head. That head predates the
  terminal-admission fence (`8f0fe6fb9`), both develop resync merges, and the
  Round-4..8 certification commits; CI evaluated a synthetic base+candidate
  merge built from that superseded tree. All later rounds prove green at the
  current head. The remedy is a branch push, which lane workers are prohibited
  from performing — the driver must push `auto-805` at `23fc2f0df` (or later)
  for the failing check to re-run against current content.
- Acceptance battery re-executed at `23fc2f0df` (not assumed from Round 8):
  full goals suite **223 passed / 24 skipped**; the acceptance-named tests
  re-run explicitly via `-k` (settle-without-decision, HITL-blocked
  consumes-no-decisions, bound-queued one-Run success, failed-Run → replan →
  later success, wake-driven wait, Subgoal lineage, revision-bump language
  isolation, fail-closed missing revision, container goal-change seam,
  terminal fence, stop-condition settle+fence, replayed decision key,
  composed-container reconcile): **17 passed / 1 skipped**;
  `check-execution-lifecycles.py` exit 0 (19/19 classified, 3 CANONICAL).
- Negative proof re-executed at this head: disabling the terminal fence in
  `production.py` (`admit()`, `if False and goal.status in
  TERMINAL_GOAL_STATUSES:`) makes
  `test_a_terminal_canonical_goal_refuses_physical_admission` FAIL; the file
  was restored in the same command — sha256
  `125dc4aa61373b8736e56741668404c7e0fcba10da13d13c74f01c52c4c2ddae` before ==
  after, `git status` clean, test passes again.
- Enrollment seam re-confirmed: `CanonicalGoalChangeBridge` composed at
  `packages/maistro-core/src/maistro/container.py:3393` beneath the scoped
  canonical Goal store (import at line 42, docstring anchor at 3034).
- Salvage review of the repeated "worker left uncommitted work" block: the
  only untracked path is the prior worker's driver-facing `final_result.json`
  (Round-8 verdict record). It is not repo work; preserved untracked, not
  committed — same disposition as Rounds 6–8.

No test was added or removed this round (inventory delta stays +2; no
inventory-note change required). No `quality/*.json` row was added, removed,
or amended.

## Round 10 — verification-only recert at `b955517ab` (2026-12-02)

Re-executed every acceptance check at the assigned head without assuming any
earlier round's word; no content change was needed this round (the tree was
already clean at `b955517ab`; the only untracked path remains the prior
worker's driver-facing `final_result.json`, preserved untracked).

- The named CI failure, `exact-debt-ledger`, re-proven green at CI's exact
  `vulture-ratchet.yml` argv at `b955517ab`:
  `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'` exit 0 — **1210 reviewed identities == 1210 findings,
  unclassified 0, never_allowlist 0**; both sibling steps exit 0
  (`check-ratchet-provenance.py`: 0 violations, 55 provenance consumers;
  `check-shipped-surface-truth.py`: matrix complete). The merge-queue failure
  verdict remains anchored to the stale pushed ref `origin/auto-805` at
  `5c0793693` (workers cannot push); develop tip `e8576fac1` is still the
  merge-base, so no sync conflict exists at the branch head.
- `quality/` is byte-identical to develop (`git diff --numstat origin/develop
  -- quality/` empty) — no row loss or amendment; the lane diff vs develop is
  exactly 4 files: the terminal fence (+11 lines in
  `goals/reconciliation/production.py`), its tests (+144), the handoff doc,
  and the inventory note.
- Gates re-executed at this head: `ruff check .` exit 0; `ruff format
  --check .` exit 0 (7631 files); `scripts/check-suite-inventory.py` exit 0
  (21 suites match the recorded inventory, 39061 unique identities);
  `check-execution-lifecycles.py` exit 0 (19/19 classified, 3 CANONICAL — no
  second execution lifecycle; grep confirms no `OrchestratorRun`/`GoalRun`/
  `AgentJob` vocabulary in production src).
- Suites: full goals suite 223 passed / 24 skipped; production module 21
  passed. Acceptance-named tests re-run explicitly with fresh selections:
  `TestTerminalProjection` 10 passed (already-satisfied settles without a
  reconciler decision; cancel/failed/superseded withdraw); scoped identity +
  container goal-change seam 11 passed; HITL / blocked / wait 4 passed;
  stop-condition + replayed-decision-key + HITL selection 6 passed; failed-Run
  → replan → later success + revision-bump replans + lineage + composed
  container 4 passed; subgoal lineage / transition legality / immutable
  binding 2 passed, 1 skipped.
- Negative proof re-executed at this head: disabling the terminal fence in
  `production.py` `admit()` (`if False and goal.status in
  TERMINAL_GOAL_STATUSES:`) makes
  `test_a_terminal_canonical_goal_refuses_physical_admission` FAIL; restored
  byte-identical — sha256 `125dc4aa61373b8736e56741668404c7e0fcba10da13d13c74f01c52c4c2ddae`
  before == after, `git status` clean on the file, test passes again.
- Production seam re-read at this head: `CanonicalGoalChangeBridge` composed
  once in `create_container` (`container.py:3393`) beneath the scoped
  canonical Goal store — every committed Goal change (any creator, chat or
  not) enrolls its control row, records the durable wake, and persists the
  canonical `goal.changed` Event; `GoalRunAdmitter` keeps the raw authority.
  Authorization unchanged (`ScopedGoalStore`/`WorkspaceAuthorizer` above the
  bridge; `test_a_chosen_identity_is_no_authorization_bypass` passing).

No test was added or removed this round (inventory delta stays +2; no
inventory-note change required). No `quality/*.json` row was added, removed,
or amended.

## Round 11 — verification-only recert at `d13f6bc27` (2026-12-02)

Re-executed the acceptance battery at the assigned head `d13f6bc27` (exact
starting head of this round) without assuming any earlier round's word,
including the driver's own five deterministic checks (`check-0..4.log`, all
green: `uv sync --locked --extra dev` ok, `ruff check .` ok, `ruff format
--check .` 7631 files ok, production module 21 passed, suite inventory ok).
No content change was needed; the repo tree was already clean at this head.

- The previous block ("worker left uncommitted work") resolves as: the only
  untracked path is the prior worker's driver-facing `final_result.json`,
  reviewed and preserved untracked — it is not repo work. `git status` is
  otherwise clean; every repo change is committed.
- The named CI failure, `exact-debt-ledger`, re-proven green at CI's exact
  `vulture-ratchet.yml` argv at `d13f6bc27`: `check-vulture-baseline.py
  packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exit 0 —
  **1210 reviewed identities == 1210 findings, unclassified 0,
  never_allowlist 0**; both sibling steps exit 0 (`check-ratchet-provenance.py`:
  0 violations, 55 provenance consumers; `check-shipped-surface-truth.py`:
  matrix complete). The failure verdict remains anchored to the stale pushed
  ref `origin/auto-805` at `5c0793693` (workers cannot push); `git fetch`
  confirms develop tip `e8576fac1` is still the merge-base, so no sync
  conflict exists at the branch head.
- `quality/` and `docs/testing/inventory/baseline.json` are byte-identical to
  develop (`git diff --numstat origin/develop -- quality/` empty; no ledger
  amendment was needed — the gate passes without one).
- Acceptance-named tests re-run explicitly at this head with fresh selections:
  full goals suite 223 passed / 24 skipped; per-criterion selection 19 passed
  (bound queued Run admission, failed-Run → replan → later success,
  revision-bump replans ×2, composed-container reconciliation, subgoal
  refusal, fail-closed missing revision, `TestTerminalProjection` 10,
  create-enrolls-wakes-and-publishes); wait/blocked/wake/authorization
  selection 28 passed (`TestBlockedGoalsSleep`, `TestBoundedSafetySweep`,
  `TestCanonicalTriggersWake`, wake-driven wait, chosen-identity-no-bypass);
  container-wiring seam selection 3 passed (goal-change seam activation,
  fenced-and-idempotent composed admission, production decide-half).
- Negative proof re-executed at this head: disabling the terminal fence in
  `production.py` `admit()` (`if False and goal.status in
  TERMINAL_GOAL_STATUSES:`) makes
  `test_a_terminal_canonical_goal_refuses_physical_admission` FAIL; restored
  byte-identical — sha256
  `125dc4aa61373b8736e56741668404c7e0fcba10da13d13c74f01c52c4c2ddae`
  before == after, test passes again.
- No-second-executor re-proven: word-boundary grep for `OrchestratorRun`/
  `GoalRun`/`AgentJob` over `packages/*/src` finds no source match;
  `check-execution-lifecycles.py` exit 0 (19/19 classified, 3 CANONICAL).

No test was added or removed this round (inventory delta stays +2; no
inventory-note change required). No `quality/*.json` row was added, removed,
or amended.

## Round 12 — CI-gate repair + a real test-precision defect (`ff46ccf31` → this commit)

Two things, one confirming the named gate and one fixing genuine work.

### 1. `exact-debt-ledger` — reproduced the failure, and proved where it lives

The gate was not taken on faith. It was run at both refs, with CI's exact
`vulture-ratchet.yml` argv (`packages/*/src --min-confidence 60 --exclude
'*/third_party/*'`, `.github/workflows/vulture-ratchet.yml:80-83`):

- at the **pushed** PR head `5c0793693` (in a throwaway detached worktree, so
  the lane tree was never touched): **exit 1** —
  `1210 reviewed identities -> 1211 findings`, unbanked identity
  `packages/maistro-core/src/maistro/goals/reconciliation/enrollment.py:92:
  unused property 'canonical_store' (60% confidence)`, with the checker's own
  verdict "New Vulture debt is not authorized by the trusted base."
- at the **lane head**: **exit 0** — 1210 == 1210, `unclassified: 0`,
  `never_allowlist: 0`, no ledger delta.

The unbanked identity was a property of `enrollment.py`, the lane's own
superseded enrollment wrapper. It was **removed as genuinely dead** in
`da299f058` (develop tip already ships the enrollment as the #804 activation
seam `CanonicalGoalChangeBridge`), which is the fix the gate asks for — not a
ledger amendment. No `quality/*.json` row was added, removed, or amended this
round; `git diff --numstat origin/develop -- quality/` is empty. Sibling steps
also re-run green at the lane head: `check-ratchet-provenance.py` exit 0,
`check-shipped-surface-truth.py` exit 0.

So the branch content is gate-green and conflict-free (develop tip
`e8576fac1` is the merge-base). The CI verdict can only belong to the pushed
ref, which is 22 commits behind and which a worker cannot advance. This is a
handoff fact, not a code defect — recorded rather than argued.

### 2. The terminal-fence test passed for the wrong reason — fixed

The negative proof was re-run, and this time it was read instead of
celebrated. With the fence disabled (`if False:` in
`GoalRunAdmitter.admit`),
`test_a_terminal_canonical_goal_refuses_physical_admission` did fail — but not
because no Run was created. It failed with:

```
maistro.runs.store.RunIntegrityError: Graph Project 'proj-goal-production'
does not exist in canonical Project scope
```

The test created its Goal with `_canonical_goal(goals)`, whose default
`project_id=PROJECT` is a module literal the `spine` fixture never registers —
`spine` returns a freshly minted project id. So the Run store's own scope
validation (`runs/store.py:_validate_graph_scope`) raised a
`GoalReconciliationError`-shaped refusal *before* the fence mattered. The
`pytest.raises(..., match="cancelled")` only passed because the fence short
circuited first; the companion assertion "no pursuit Run exists" was
unreachable either way. A fence narrowed to a subset of terminal statuses, or
moved after `admit_direct_work`, would have kept that test green.

Fixed in the test, not the gate:

- `test_a_terminal_canonical_goal_refuses_physical_admission` now files the
  Goal under `spine`'s real `project_id` and **admits a live pursuit Run
  first**, then cancels the Goal and refuses the second admission. The
  assertion is now exact — the Goal's Runs are `[live_run_id]`, i.e. the live
  phase earned one Run and the terminal phase admits none. Terminal status is
  the only variable between the two admissions.
- New `test_every_terminal_status_refuses_physical_admission` walks the whole
  `TERMINAL_GOAL_STATUSES` vocabulary (`cancelled`, `failed`, `satisfied`,
  `superseded`) instead of only `cancelled`, asserting both the refusal and
  the absence of a pursuit Run per status. `satisfied` is the case a
  single-status test could not see: the authority completed the Goal on
  evidence, and a trailing control row must not start a fresh pursuit.
- Two sibling refusal tests gained the same precision:
  `test_an_unknown_canonical_goal_refuses_loudly` (`match="does not exist"`)
  and `test_a_goal_without_its_current_revision_refuses_fail_closed`
  (`match="has no revision 1 to pursue"`), so neither can be satisfied by an
  unrelated error.

Negative proof re-executed with the corrected tests, at
`probe-805b` (detached worktree at the pre-repair head, fence disabled):
**both** terminal tests fail with `Failed: DID NOT RAISE
GoalPursuitUnresolvable` — the refusal, not a scope accident, is what they
assert. Restored fence, both pass.

### Validation executed this round

- `uv run pytest packages/maistro-core/tests/goals -q` → **224 passed, 24
  skipped** (223 → 224: the new per-status test).
- `uv run pytest packages/maistro-core/tests/runs packages/maistro-core/tests/events -q`
  → 2178 passed, 537 skipped.
- `uv run pytest packages/maistro-core/tests -q -k "cadence or enrollment or
  reconcile or goal_change or recovery_cadence"` → 128 passed, 11 skipped.
- `uv run pytest packages/hive-conductor/backend/tests/test_brief_commit.py
  test_brief_commit_startup_recovery.py test_canonical_recovery_cadence.py` →
  14 passed / 37 skipped and 16 passed (the #1823 commit boundary and the
  operator tick that drives `reconcile_goals`).
- `uv run ruff check .` → All checks passed. `uv run ruff format --check .` →
  7631 files already formatted. `uv run mypy` with CI's exact package list
  (`ci.yml:117-127`) → **no issues in 1066 source files**. (A narrower
  `mypy packages/maistro-core/src` alone reports
  `cli/_install.py: Cannot find implementation ... maistro_bootstrap` — an
  artifact of that invocation dropping `packages/maistro-bootstrap/src` from
  the search path, not a defect: CI's argv includes it and is clean.)
- `python scripts/check-suite-inventory.py` → ok, 21 suites (inventory note
  updated `+2` → `+3`).
- Ratchet gates re-run green: `check-vulture-baseline.py` (CI argv) 1210==1210,
  `check-ratchet-provenance.py`, `check-shipped-surface-truth.py`,
  `check-radon-baseline.py` 124==124, `check-execution-lifecycles.py` 19/19 (3
  CANONICAL), `check-reachability.py` + `check-reachability-dispositions.py`,
  `check-promotion-surface.py`, `check-agent-store-writes.py`,
  `check-durable-table-inventory.py` 131 tables, `check-backlog-consistency.py`.
- No `OrchestratorRun`/`GoalRun`/`AgentJob` identifier exists in `packages/*/src`.
- The shipped-composition requirement was read rather than assumed: the
  scenario tests build their Container with `create_container(...)` (the
  production composition root), never a hand-assembled one, and the scenario
  Goal is created with a **pre-minted** `goal_id` through
  `container.goal_store` — the same `#1823` commit-boundary protocol
  `hive-conductor/backend/services/brief_commit.py:669` uses via
  `goal_reader.create_goal(goal_id=...)`. Both creators land on the one
  `CanonicalGoalChangeBridge` wired at `container.py:3393`, below
  `ScopedGoalStore`, so identity choice stays "no authorization bypass"
  (`authorization.py:66-70`) and one decision path serves both.
- `final_result.json` (a prior worker's driver-facing result record, written
  outside the repository contract) was preserved byte-identical — sha256
  `5228bcca6f23ad4858635a0771ade2b70c5925559a3ebf5a89d52762813e76eb` — to
  `salvage-final_result-805-round11.json` in this job's directory and removed
  from the worktree. Rounds 9-11 left it in place and were re-blocked for
  "uncommitted work" every time; relocating it preserves the artifact while
  finally making `git status` empty.

No `quality/*.json` change was made or needed. Test delta this round: +1
(`test_every_terminal_status_refuses_physical_admission`), recorded in
`docs/testing/inventory-notes/805-goal-reconciliation-enrollment.md`.
