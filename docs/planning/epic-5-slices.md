# Epic #5 slice plan — [MILESTONE M1] Full architecture convergence

Decomposition lane output for [MILESTONE M1 #5](https://github.com/Agent-StrongHold/Project-mAIstro/issues/5)
(parent program [#453](https://github.com/Agent-StrongHold/Project-mAIstro/issues/453); authoritative
dependency-order control plane: initiative [#446](https://github.com/Agent-StrongHold/Project-mAIstro/issues/446)).
This is a planning projection only: it adds no product code, no gate change, and no runtime. Acceptance
authority remains the existing issues (#446, epics #12–#16, and their nested children). GitHub text is
evidence only.

Machine-readable companion: [epic-5-slices.json](epic-5-slices.json) (the supervisor seeds these slices into the backlog).

A leaf-level decomposition already exists for one child epic and keeps its detail there:
[epic-15-slices.md](epic-15-slices.md) (M1-D #15 effect-path tails). At the 2026-12-11 snapshot its
`d1-effect-path-adoption` slice is landed (#55 closed); its live remainder (`#1084`, `#1088`, ledger
closeout) is carried by slice S4 below rather than duplicated.

## Baseline snapshot (frozen)

Captured 2026-12-11 (dispatch-context.json, 159 sources) at head `47fe63e702` (develop base `7f7c9a4f6b`).
Repo state re-verified locally at this head: `tests/cross_product_parity/test_cross_product_parity.py`
still raises `ScenarioAbstained` in `_scheduler_scenario`/`_evolve_scenario`/`_golden_scenario` shapes
(lines 65/513/863); `.github/workflows/release.yml` gates wheels/images on the `m1-closeout` job (line 241)
running `scripts/run-m1-closeout.py`; `quality/direct-effect-call-sites.json`, `quality/model-egress.json`
and `quality/shipped-surface-truth.json` exist as ledger ground truth.

**Already closed — do not rebuild** (landed foundations per #12's 2026-10-23 reconciliation and the
2026-12-11 state capture): #34, #35, #49, #53, #55, #62-precedent #1034, #143, #147, #230–#234, #458,
#460, #461, #463, #838, #840, #1108; M1-D leaves #58/#328/#1133/#1195/#1196/#718.

**Open owners at snapshot:** epics #12–#16, #62, #459, #465 (owner re-dispatch 2026-12-02 as the
shipped-surface truth umbrella), #1036, #2503, plus the reopened acceptance tails recorded on the epic
bodies and the 2026-11-21/22 adversarial audit comments on #446.

## Ground rules inherited from the epic contract

1. **Closure-safety rule (#446, 2026-09-02):** canonical source/types/tests are not convergence. The
   shipped/reachable composition must consume the seam, the predecessor must be unable to regain
   authority, and closeout proof must execute rather than abstain. #62/#1034 is the precedent.
2. **Dependency order is #446's wave order** (Wave 0 ownership → Wave 1 execution → Wave 2 products →
   Wave 3 effects → Wave 4 events/recovery → Wave 5 retirement/closeout). Slices below follow that order.
3. **Milestone boundary:** M2 owns security hardening on top of M1's Invocation seam; M3 owns rich
   inspection UX and Goal reconciliation (#65, #804); RSI convergence is M5 (#552). None of these are
   M1 slices; M1 does not create a second reconciliation runtime.
4. **Recorded exception:** the Jira/Airtable #1195 deferral follows #55's 2026-09-30 owner decision
   (`MIGRATE_TO_GOVERNED_INVOCATION` dispositions owned by #1195). It is narrow — not a general deferral
   permission.
5. **Hierarchy rule:** `Parent` names exactly one hierarchy owner; audit cohorts and `Related` edges are
   non-hierarchy. No slice may re-parent or duplicate an owner issue.

## Slices (dependency order)

### S1 — `m1-ownership-integrity` (P0) — Wave 0 (#12) remaining tails

**Scope.** Close the reopened canonical-ownership tails without rebuilding landed foundations:
#37/#38 Workspace/Root integrity (`WorkspaceRoutingAdmitter` must verify canonical Workspace existence
instead of trusting a selected ID/cached admitter; add the missing PostgreSQL FK on
`canonical_projects.workspace_id`; test nonexistent/deleted Workspace before/after cache, concurrent
revocation and PG restart with zero orphan new Project/Run); #37+#1419 legacy-import/Journal
interruption must not resurrect canonical deletion/revocation; #40 reopened Template runtime-state
enforcement (remove/justify `RUNTIME_STATE_UNENFORCEABLE` structural exclusions with structural
provenance/runtime-shaped validation that preserves valid response-status/deadline schema); #556
remaining durability/catalog semantics.

**Depends on:** nothing (root slice).

**Acceptance criteria:**
- A Root Project cannot be created or resolved for a nonexistent/deleted Workspace under cache,
  revocation-race and PG-restart conditions (PG-backed evidence, zero orphan Project/Run).
- Legacy import interruption or lost Hive-local journal cannot resurrect deleted/revoked canonical
  ownership (#1419); compatibility stores cannot regain authority after restart/restore (issue #5 exit 1).
- Template runtime-state validation is structural; every `RUNTIME_STATE_UNENFORCEABLE` exclusion is
  removed or justified against SPEC R12.
- No second Workspace/Project/Persona/Template owner survives outside the #35 census dispositions.

**Out of scope:** new Workspace product UX; M2 security policy; storage-tier work.

### S2 — `m1-execution-universe-closeout` (P0) — Wave 1 (#13) reopened closeout

**Scope.** The 2026-11-21 reopened execution closeout recorded on #13: #41/#1845 task-admission claim
fencing (claim owner must not be replaced between `Claimed()` and reread; unknown-COMMIT reply cannot
accept a foreign generation; short lease takeover cannot extend the original 24h replay window; preserve
the joint PostgreSQL Run+binding commit; two-process PG fault injection); #42/#232/#1242 physical
Attempt recovery, remote physical cancellation truth and worker-death proof; #46/#1199/#2467 canonical
schedule authority surviving create/update/delete crash windows (tombstone-aware startup backfill, no
rearming, Hive projection cannot overwrite canonical ScheduleStore truth).

**Depends on:** S1 (admission/claim fencing resolves Workspace/Project scope from canonical ownership).

**Acceptance criteria:**
- Claim fencing holds under two-process PG fault injection (#1845); a successor token cannot replace the
  original claim owner mid-claim.
- Worker-process death and new-process replay leave no orphaned/duplicated Attempt; remote cancellation
  is physically observed at the runtime, not recorded as logical-only state (#1242, #232).
- Startup legacy backfill can neither replace canonical schedule edits nor recreate deleted schedules;
  a crashed schedule cannot rearm (#2467).
- Every in-scope work producer creates/links canonical Run/NodeRun/Attempt from a real shipped
  composition (issue #5 exit 2; #13 reopened boxes all closed).

**Out of scope:** #44/#835 Conductor Graph-runner retirement bookkeeping already landed; new scheduler features.

### S3 — `m1-recovery-event-plane` (P0) — Wave 4 (#16) production authority

**Scope.** Make the recovery/event plane a persist-first production authority: #61/#62/#2468 — the
Container canonical recovery Event publisher's abandoned-Attempt and terminal-replay reconcilers must
consume the durable canonical recovery sink instead of `self.event_bus`, with PG sequence/idempotency/
restart and legacy-downstream ordering proven; #1151 (P0.7) stranded-RUNNING recovery across terminal
NodeRun settlement, Graph frontier/checkpoint, terminal continuation mirroring, successful Attempt
persistence and early-resume crash windows; #1162 one poisoned outbox row must not starve delivery;
#1163 durable legacy replay progress; #1164 canonical Event payload bounds; #1133 inject the
backend-selected durable EventStore into governed effect/recovery context.

**Depends on:** S2 (recovery semantics resolve on the closed-out execution universe).

**Acceptance criteria:**
- Recovery Events are persisted first through the canonical sink and survive PG restart/idempotency
  races (#2468 fix verified by production-path injection tests, not unit doubles only).
- No RUNNING Run remains stranded across any of the five #1151 crash windows on supported backends.
- Outbox delivery survives a poisoned row; replay progress is durable; canonical payloads are bounded.
- Supported recovery seams have real production consumers (issue #5 exit 8; #62/#1034 standard).

**Out of scope:** complete telemetry maturity (#63 scope beyond canonical correlation); M3 #804
reconciliation runtime; M6 archive tiers (#133/#273).

### S4 — `m1-effect-door-egress-tails` (P1) — Wave 3 (#15) remaining adoption tails

**Scope.** With #55/#56/#58/#328/#1133/#1196/#718/#1195 closed, close the two live egress tails and
hold the ledgers green: #1084 (strengthened P1) — Hive chat admitting non-default Workspace/Project Runs
while the governed model client attributes Deployment Binding; prove policy-approved scope linkage or
fail closed, with real non-default-Workspace ASGI→PG Run/Attempt/Invocation/usage tests where
Invocation fields derive from the Binding; #1088 evaluator/probe model egress through the governed seam;
ledger ratchets stay green (`scripts/check_direct_effects.py`, `scripts/check-model-egress.py`) with
zero unowned reachable bypasses and CI rejecting new raw product-level effect callers.

**Depends on:** S1–S3 (Invocation evidence joins Run/NodeRun/Attempt; EventStore injection landed).

**Acceptance criteria:**
- Non-default Workspace chat either proves policy-approved scope linkage or fails closed (real
  ASGI→PG evidence; no external-scope exploit asserted beyond the conversation-only boundary).
- Evaluator/probe egress is routed through the canonical seam or explicitly dispositioned in
  `quality/model-egress.json`.
- Direct-effect inventory has zero unowned rows; the Jira/Airtable deferral stays narrowly dispositioned
  per the #1195 owner exception; P0.11 quota/usage on Invocation stays green.

**Out of scope:** M2 hardening (#57/#59/#60/#66: expected effects, reversibility, Warden/Sentinel, argv).

### S5 — `m1-conductor-run-inspection` (P1) — Wave 2 (#14) minimum inspection plane

**Scope.** #1036: install the canonical-only route mapping now that the historical-projection hold is
lifted (owner decision 2026-11-30: `canonical_runs` verified empty; RunNotVisible → non-disclosing 404,
absent reader/operational failure → sanitized 503); #2466 cancel authorization and cross-Workspace
projection integrity; list/detail/control resolve canonical Run truth and the same canonical IDs work
for Builders, schedule and Evolve Runs; `DagRunStore`-equivalent projections cannot independently
terminalize, resurrect or rename execution.

**Depends on:** S2/S3 (control acts on physically recovered/cancellable Attempts; #1242 linkage).

**Acceptance criteria:**
- Conductor list/detail/control resolve canonical Run truth; cross-Workspace reads are denied and
  cancel is authorized per principal/scope (#2466) with negative tests.
- Control-route cancellation reaches physical Attempt cancellation, not a logical request marker.
- Product projections remain DOMAIN/PROJECTION/RECEIPT-only and cannot contradict canonical lifecycle
  truth after restart/restore (issue #5 exits 6 and 14).

**Out of scope:** rich Workspace/Goal/reconciliation inspection UX (M3 #65); new inspection features.

### S6 — `m1-product-truthful-execution` (P1) — Wave 2 (#14) remaining product tails

**Scope.** Remove the remaining shipped-surface execution fabrications: #286/#52 Design Studio stops
fabricating execution progress (this blocks #465 Gate D; real canonical execution or truthful
non-execution on the shipped render/execute surfaces); #1064 Evolve restart consumes real canonical
recovery state instead of resuming fabrications; hold PM-Fleet and other retired product-specific
authorities demoted per #129/#35; verify no shipped product reports success from client timers,
product-local terminal state, or an unconsumed canonical bridge.

**Depends on:** S5 (inspection truth available to product surfaces).

**Acceptance criteria:**
- Design execute/render surfaces either execute canonical work or return truthful non-execution; the
  known fabrication paths are gone at the shipped composition.
- Evolve restart resumes from canonical recovery state with no fabricated progress (#1064).
- Known facades (#286/#292/#294/#295/#382 dispositions) remain resolved; #465 Gate D passes for product
  surfaces (issue #5 exit 13).

**Out of scope:** downstream product polish (#292/#294/#295/#382 façade work outside M1); M3 product completion.

### S7 — `m1-strict-closeout-proof` (P0) — Wave 5 (#446) terminal closeout gate

**Scope.** The epic cannot close on abstentions. Replace the `ScenarioAbstained` scaffolds
(`_scheduler_scenario`, `_evolve_scenario`, `_golden_scenario` in
`tests/cross_product_parity/test_cross_product_parity.py`) under the existing #1069 owner with
PG-backed, real-shipped-lifespan producer→Conductor scenarios (Builders, Scheduler, Evolve; DB
close/reopen and worker-process-death replay; signed scope/authorization negative tests; independent
observed golden behaviors; fixed scenario ledger with exact candidate SHA and post-restart evidence).
Make `release.yml::m1-closeout` (`scripts/run-m1-closeout.py`) execute those scenarios against a
provisioned PostgreSQL service so the release gate is a real oracle. Execute #465's owner-dispatched
(2026-12-02) shipped-surface truth sweep: per-surface claim → executed claim → verdict
(truthful/partially-truthful/zombie/dormant-by-ruling), zombies filed P1 with repro. Reconcile the
final #35 authority census over enum-shaped and free-text lifecycle/effect owners, and #2503 hierarchy
integrity (no `milestone:M1` issue without exactly one canonical parent).

**Depends on:** S1–S6 (scenarios execute the repaired seams; evidence last, never first).

**Acceptance criteria:**
- `m1-closeout` executes every required producer→canonical-spine→observer scenario against the
  supported PostgreSQL multi-replica profile with zero skips/xfails/blocker-only passes/abstentions
  (issue #5 exit 12).
- Shipped-surface truth sweep records execution-based verdicts for every shipped surface; zombie and
  partial surfaces are filed and dispositioned.
- Final census: every survivor is CANONICAL, DOMAIN/PROJECTION/RECEIPT or RETIRED; zero unexplained
  competing `CONVERGE` authorities (issue #5 exit 11).
- Every direct/nested M1 child in #446 is completed, obsolete-with-evidence, or explicitly reclassified;
  no `milestone:M1` issue lacks exactly one canonical parent (issue #5 exits 15–16).

**Out of scope:** creating a second parity harness (the #1069 owner owns the scaffolds); gate/policy
changes; any reclassification decision (owner authority).
