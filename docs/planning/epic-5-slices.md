# Epic #5 slice plan — [MILESTONE M1] Full architecture convergence

Planning projection for [#5](https://github.com/Agent-StrongHold/Project-mAIstro/issues/5),
parent program #453. Initiative #446 remains the live hierarchy/dependency control plane;
#12–#16 and their existing children retain implementation and acceptance ownership.
These slices are work batches, not new hierarchy parents or runtime authorities.
Machine-readable seed order: [epic-5-slices.json](epic-5-slices.json).

## Frozen evidence and reconciliation

- Dispatch snapshot: 2026-12-11T11:03:19Z, 159 local sources; assigned head
  `1a0342fd016c6d99804218c94fed8bc085afa37d`, supplied develop base
  `e9457ee8da95be367ef8783f4ec5afa8a50cea51`. No GitHub refresh is required.
- Preserve prior plan commit `30e2ec994e`. Its historical bug descriptions are not proof
  that the same defects remain at this head. The snapshot itself mixes closed child
  states (for example #37) with reopened epic/audit checkboxes. Treat these as acceptance
  reconciliation, not permission to rebuild landed fixes or re-close issues.
- The one-hop snapshot does not contain every nested issue body. References such as
  #1150/#1151 inherit scope from their captured parent, not independently verified child
  state. Each implementation batch must reconcile its original ACs before changing code.
- No driver `check-*.log` exists; the manifest has `checks: []`. Local checks below are
  fresh evidence, not inherited verification claims. This plan does **not** certify M1.

### Local architecture/test anchors (inspected at the assigned head)

| Seam | Actual evidence | Planning consequence |
|---|---|---|
| Workspace admission | `packages/maistro-core/src/maistro/tasks/admission.py::WorkspaceRoutingAdmitter.admitter_for` re-resolves Root on cache hits; `projects/pg_scope_store.py::create_root_in` checks/locks canonical Workspace | Credit the fence; verify cache/race/restart acceptance rather than adding it again. PG oracle: `packages/maistro-core/tests/persistence/test_workspace_scope_fence_pg.py`. |
| Template runtime state | `packages/maistro-core/src/maistro/graph/definitions.py::_execution_record_shape` already rejects status-plus-evidence records | `RUNTIME_STATE_UNENFORCEABLE` still exists but is not by itself a missing implementation. Verify `tests/graph/test_template_runtime_record_shape.py` within maistro-core and legitimate historical definitions. |
| Recovery Event injection | `packages/maistro-core/src/maistro/container.py::_recovery_events` is used by both abandoned-Attempt recovery and terminal replay | #2468's old bare-bus wiring description is historical; retain `tests/runs/test_recovery_event_seam.py` and `test_pg_recovery_disposition_events.py` as evidence anchors. |
| Cancellation truth | `packages/maistro-core/tests/runs/test_cancellation_receipt_1242.py::test_remote_owner_cancel_is_fenced_but_not_reported_as_stopped` exercises real Run service | A fenced CANCELLED Run is not a confirmed physical stop; retain pending/uncertain receipts and require remote-worker proof. |
| Cross-product proof | `tests/cross_product_parity/test_cross_product_parity.py` has real `_schedule_conductor_scenario` and `_evolve_conductor_scenario` callbacks using SQLite; `_golden_scenario` still abstains | Credit those callbacks, extend supported PostgreSQL/process proof, and replace only missing observation. Grepping `ScenarioAbstained` also finds deliberate negative tests/timeouts, not just scaffolds. |
| Release oracle | `.github/workflows/release.yml::m1-closeout` runs `scripts/run-m1-closeout.py`, gates wheels/images, and has no PostgreSQL service | Preserve fail-closed mode; provisioning and executed evidence remain terminal closeout work, not a waiver. |

### Governing boundaries

Accepted ADRs [ownership](../adr/ADR-081226-9944-canonical-product-hierarchy-and-ownership.md),
[lifecycle](../adr/ADR-081226-a66b-run-noderun-attempt-lifecycle.md),
[templates](../adr/ADR-081226-bb3a-template-object-provenance-semantics.md),
[effects](../adr/ADR-081226-6b46-capability-provider-binding-invocation.md), and
[Events](../adr/ADR-081226-7248-event-checkpoint-model.md) govern these batches.
Preserve `Goal -> Graph -> Run -> NodeRun -> Attempt`: Goal desired-state/accountability
is distinct from execution, can use zero/one/many Runs, and is not a new scheduler/store.
ExecutionRuntime owns physical mechanics only; product receipts cannot terminalize Runs.
Canonical Event persistence/Workspace sequencing precedes fanout; effects resolve
Binding/authorization before dispatch and record Invocation identity/usage.

The structural Template implementation references
[ADR-120226-b0d9](../adr/ADR-120226-b0d9-execution-record-shape-closes-r12.md), whose status
is **Proposed**, not Accepted. Credit the code without treating that proposal's fragment
exception as an approved weakening of Accepted template semantics; unresolved R12
interpretation belongs with #40/#556 and the owner.

[ROADMAP.md](../../ROADMAP.md) and the
[Workspace cutover plan](../architecture/WORKSPACE-CUTOVER-PLAN.md) govern shipping.
A historical Conductor route need not be reintroduced to satisfy an old issue: prove the
minimum canonical contract on the shipped Workspaces/API composition. M2 hardens the same
Invocation door; M3 owns rich inspection/Goal reconciliation; RSI convergence is M5.
Reachable Turing substrate may converge without activating autonomous cognition.
The narrow Jira/Airtable #1195 deferral recorded on #55 remains explicitly owned and
ledger-visible; it does not authorize other bypasses.

## Slices in dependency order

Order follows #446: ownership → execution → products → effects → Events/recovery →
retirement/proof. Stable slugs are preserved from the prior plan; S3/S4 split Wave 2.
Each slice credits already-landed behavior and repairs only reproduced gaps. For each
criterion, record candidate SHA, shipped consumer, exact command/result, and sanitized
canonical IDs. Required PostgreSQL legs must execute, not silently skip.

### S1 — `m1-ownership-integrity` (P0, Wave 0; #12)

**Depends on:** none.

**Scope:** Reconcile #37/#38 Workspace/Root lifecycle, migration #1419, Project acting-authority
write races (#1150), #39 Persona ownership, and #40/#556 immutable Template/catalog/provenance
semantics. Credit canonical existence locks/cache refresh and the existing FK/migration tests;
do not infer an absent FK from the old Alembic 019 deferral. Include #12's reachable Turing
private Workspace-store tail with #54/#753/#859/#2209 owners, without cognitive activation.

**Acceptance:**
- Unknown/deleted Workspace admission fails before any new Project/Run, including warm cache,
  concurrent revocation, multiple PG connections and restart; legacy orphan disposition is explicit.
- Interrupted import/lost local journal/restart cannot resurrect canonical deletion or revoked
  membership. Project mutation authorization and write are race-safe on supported backends.
- Persona/catalog has one owner; Template versions are immutable, dependencies pinned/embedded,
  copy provenance survives edits, and structural runtime-state rejection preserves legitimate
  HTTP status/deadline schemas and persisted definitions. Record any R12 interpretation decision.
- Reachable Turing paths use canonical scope rather than a private Workspace authority; any
  dormant path has a truthful disposition, not an activated replacement runtime.

**Excludes:** new Workspace UX, M2 hardening, speculative Turing objects.

### S2 — `m1-execution-universe-closeout` (P0, Wave 1; #13)

**Depends on:** S1.

**Scope:** #41/#1845 admission claim fencing, #42/#232/#1242 physical execution/recovery/cancel,
#46/#1199/#2467 durable schedules. Reconcile #43/#44/#45/#47/#48/#132 and nested acceptance
against current terminalization, graph traversal, lease, delegation and HITL implementations.
Preserve joint PG Run+binding admission and landed #835 Graph-runner demotion.

**Acceptance:**
- Two-process PG faults cannot replace the original claim owner between claim/reread, accept a
  foreign generation after unknown COMMIT, or extend the original 24h replay window on takeover.
- Worker death/new-process replay preserves logical Run/NodeRun identity without duplicate active
  Attempts or effects. Remote physical stop is observed; pending/uncertain cancellation is never
  advertised as confirmed merely because Run is fenced or an expired lease is reclaimed.
- Schedule create/update/delete crash and startup-backfill tests prove canonical cursor/tombstone
  authority, no overwritten edits, no recreated deleted schedule, and no duplicate rearming.
- Shipped ingress, graph, delegation and HITL producers create/link canonical evidence, enforce
  legal outcomes, and never give queue/schedule/projection records a competing execution lifecycle.

**Excludes:** new scheduler, retry product features, reimplementation of landed execution foundations.

### S3 — `m1-conductor-run-inspection` (P1, Wave 2; #1036 under #14/#53)

**Depends on:** S2.

**Scope:** Minimum shared canonical Run list/detail/control on the shipped composition, #2466
cancel authorization and cross-Workspace projection integrity. Apply the 2026-11-30 owner ruling:
projection-only history is retained/demoted, never fabricated as canonical or controllable.
Credit existing `dag_run_inspection` consumers; repair only missing route/lifespan integration.

**Acceptance:**
- Builders, schedule and Evolve Runs are discoverable/inspectable by the same canonical IDs;
  out-of-scope/RunNotVisible reads produce non-disclosing 404, unavailable readers produce sanitized 503.
- A principal who may view but not cancel cannot mutate a Run; controls invoke the canonical service
  and expose physical cancellation truth, with signed principal/scope negative tests.
- Projections cannot rename, resurrect or independently terminalize execution after restart/restore;
  historical read-only records grant no canonical control. Do not rebuild retired legacy UI routes.

**Excludes:** M3 #65 rich Goal/Workspace inspection and reconciliation UX.

### S4 — `m1-product-truthful-execution` (P1, Wave 2; #14)

**Depends on:** S3.

**Scope:** Reconcile every reachable producer: Builders #49, Evolve #51/#1064, Canvas/Design
#52/#286/#735/#2311/#2464, Hive #53/#736/#1037, Agent factory #840, Turing #54,
PM-Fleet retirement #129, and product identity/read-contract leaves #326/#413/#418.
Credit merged adapters/domain ledgers; repair reproduced production fabrications only.
The #465 truth sweep is completed in S7, not replaced by greps here.

**Acceptance:**
- Real shipped Builders composition constructs/uses the canonical executor; Agent factory materializes
  the declared roster and authorized canonical tool seam rather than a stub/unreachable factory.
- Hive DAG and conversation-only turns create canonical Run/NodeRun/Attempt evidence; repeated turns
  retain the stable Workspace Agent but distinct Runs. Current no-tools containment stays intact.
- Design execute/render paths execute canonical work or truthfully report non-execution, never timer
  success. Canvas output is actually retrievable where promised and Run/Binding/Invocation scope agrees
  (#2311/#2464); shared effect implementation changes are owned by S5.
- Evolve real process restart restores canonical recovery/domain publication state without fabricated
  progress or duplicate publication. Other product receipts remain domain/projection-only; PM-Fleet
  cannot regain lifecycle/Agent ownership. Reachable Turing paths remain non-autonomous.

**Excludes:** M3 product polish (#292/#294/#295/#382), RSI activation, cognition activation.

### S5 — `m1-effect-door-egress-tails` (P1, Wave 3; #15)

**Depends on:** S4.

**Scope:** Consume the existing canonical EventStore; its recovery proof belongs to S6.
#1084 non-default Hive scope/Deployment Binding attribution and #1088 evaluator/probe
model egress, plus #55/#56/#58/#328/#1133/#1196/#718 seam recertification. Keep leaf details in
[epic-15-slices.md](epic-15-slices.md); its November status is historical, not a new owner or
proof of a current defect. Reconcile `quality/direct-effect-call-sites.json` and `model-egress.json`
without weakening ratchets or introducing a second effect service.

**Acceptance:**
- Real non-default Workspace ASGI→PG chat proves policy-approved Run/Attempt/Binding/Invocation/usage
  linkage or fails closed; Binding-derived Invocation fields cannot silently misattribute work.
- Live evaluator/probe egress uses governed Invocation or has an evidence-backed non-product disposition;
  a negative test rejects use of the retired raw builder on migrated product routes.
- Binding/current authorization precedes physical dispatch; credentials resolve just in time;
  Invocation identity/idempotency, approvals, quota admission and actual usage survive restart/replica
  races. Fallback cannot widen scope or bypass quota/usage. Raw clients stay below the governed seam.
- Both effect inventories have zero unowned reachable bypasses; #1195 retains its narrow disposition.
  Existing CI rejects a new unowned product caller; no ledger/grant relaxation is a completion strategy.

**Excludes:** M2 #57/#59/#60/#66 security hardening or a parallel tool-only Invocation path.

### S6 — `m1-recovery-event-plane` (P0, Wave 4; #16)

**Depends on:** S5.

**Scope:** Reconcile #61/#62/#2468 production canonical-first injection, #1151's five stranded-RUNNING
crash windows, #1162 poisoned outbox, #1163 replay progress, #1164 payload bounds, and #1133
backend-selected EventStore. Include canonical correlation/provenance #63/#64 and supported memory,
session/pool/history durability leaves #188/#327/#335/#337. Already-landed features receive proof,
not duplicate stores or a Workspace-private recovery layer.

**Acceptance:**
- Real Container recovery/replay persists through the selected canonical sink before legacy delivery;
  PG restart/idempotency and append-failure recovery preserve Workspace sequence and stable event IDs.
- Terminal NodeRun settlement, Graph frontier/checkpoint, continuation mirroring, successful Attempt
  persistence and early-resume crash windows all remain discoverable/recoverable; no stranded RUNNING
  Run. Resume uses a new Attempt, preserving Run/NodeRun identity.
- Poisoned outbox rows cannot starve later delivery; replay progress is durable; payload bounds hold
  without making historical reads unrecoverable. No private EventStore/sequence authority survives.
- Request→Run→NodeRun→Attempt→Invocation correlation reaches real consumers; Memory/Artifacts/Sessions
  retain canonical provenance but never own Run lifecycle. Scoped durable recall, atomic session appends,
  pool lifecycle and durable history (or truthful removal) satisfy their supported-backend contracts.

**Excludes:** complete telemetry maturity, M3 #804 Goal reconciliation, M6 archive/scale tiers #133/#273.

### S7 — `m1-strict-closeout-proof` (P0, Wave 5; #446 cross-cutting owners)

**Depends on:** S1–S6; terminal gate, never a substitute for seam repairs.

**Scope:** Under existing #459/#1069, extend real Builders/Scheduler/Evolve callbacks to supported PG
and process/replica boundaries, replace the missing golden observation, and cover every required manifest
product including Canvas/Conductor. Provision PG for `release.yml::m1-closeout` without changing its
fail-closed policy. Execute #465's owner-dispatched shipped-surface truth sweep; reconcile #35 authority
census, corrected #34/#838 reachability, #458 Goal semantics, and #2503 hierarchy evidence. Include #446's
direct governance/evidence children #267/#268/#319/#343/#345 rather than assuming closure from status.

**Acceptance:**
- Run `uv run python scripts/run-m1-closeout.py` against real supported stores/lifespans with every
  required scenario executed: zero skips, xfails, blocker-only/dependency-unavailable successes or
  abstentions. Real DB close/reopen and worker death/new-process replay execute where promised.
- Observed golden behavior is independent of fixtures, not self-comparison. Signed scope negatives,
  remote cancellation and identity consistency cover producer→spine→observer/control. Fixed scenario
  ledger records exact SHA, service profile, logs, sanitized IDs and post-restart outcomes.
- Every shipped route/job has claim→executed observation→truthful/partial/zombie/dormant-by-ruling
  evidence (#465, including #2628 known dead ends); partial/zombie repros go to existing owners for
  explicit disposition, never silent exclusion. This lane performs no GitHub mutations.
- Corrected reachability requires deployed/read/called consumers for CONNECT, including #840;
  no import-only bridge counts. Census covers typed and free-text owners: survivors are CANONICAL,
  DOMAIN/PROJECTION/RECEIPT or RETIRED, zero unexplained competing CONVERGE authorities, and no
  predecessor regains authority after fallback/restart/restore. Goal contracts remain distinct/usable.
- Every direct/nested #446 child has exact-head acceptance evidence, evidence-backed obsolescence or
  owner-approved milestone reclassification. Every M1 issue has exactly one canonical hierarchy parent;
  Related/Depends-on/audit links do not re-parent it. No issue is closed by this plan.

**Excludes:** competing parity harnesses, weaker strict policy, unilateral reclassification or grants.

## Epic exit-condition coverage

Numbers follow the frozen #5 body; landed foundations still require current-head receipts in S7.

| Exit | Required invariant | Batch owning implementation/evidence |
|---|---|---|
| 1 | Canonical ownership; no compatibility resurrection | S1; S7 census |
| 2 | Every shipped producer creates/links canonical execution | S2, S4; S7 parity |
| 3 | Real Builders composition, no local lifecycle | S4; S7 Builders observation |
| 4 | Evolve/Design/Hive and other products use one spine | S4; S7 product scenarios |
| 5 | Conversation-only canonical chat, stable Workspace Agent | S4; S5 scope; S7 receipts |
| 6 | Minimum shared canonical Run inspection/control | S3; S7 observer/control proof |
| 7 | One authorized durable Capability→Provider→Binding→Invocation door | S5; S7 effects evidence |
| 8 | One consumed Event/recovery/correlation/provenance plane | S6; S7 restart evidence |
| 9 | Real Agent product construction (#840) | S4; S7 reachable consumer |
| 10 | Corrected reachability/CONNECT consumption (#838) | S7 |
| 11 | Typed/free-text authority census; zero competing owners | S7 |
| 12 | Strict supported-store cross-product scenarios, no abstentions | S7 |
| 13 | Truthful shipped behavior, no fabricated execution | S4; S7 #465 sweep |
| 14 | Retired/demoted duplicates cannot regain authority | S1–S6 per seam; S7 census |
| 15 | All direct/nested children dispositioned by evidence/owner | S7 |
| 16 | Exactly one canonical hierarchy parent for every M1 issue | S7 |

## Validation and handoff boundary

This deliverable is only seven ordered slices with scopes and executable acceptance criteria.
JSON/schema, document links, lint/format and focused existing seam tests validate the plan's
structure and code anchors. They do not establish epic completion: PG/process proofs, the shipped
surface sweep and strict M1 success remain **UNVERIFIED** until their batches execute them.
No product code/tests or inventory counts change here; no inventory-delta note is needed.

Fresh local results at the assigned code head (documentation changes only):
- JSON/document assertions passed: seven unique exact-schema entries, matching Markdown order and
  priorities, backward-only dependencies, 16 exit rows, existing local links, docs-only branch scope.
- `uv run ruff check .` passed; `uv run ruff format --check .`: 7929 files already formatted.
- `uv run pytest` scoped to maistro-core's `tasks/test_workspace_routing.py`,
  `graph/test_template_runtime_record_shape.py`, `runs/test_recovery_event_seam.py`, and
  `runs/test_cancellation_receipt_1242.py` with `-x -q`: **91 passed, 6 skipped**; not PG proof.
- `uv run python scripts/check-convergence-matrix.py` and
  `uv run python scripts/check-backlog-consistency.py` passed.
- `uv run python scripts/run-m1-closeout.py`: **exit 1, 2 failed, 24 passed**. Builders, Scheduler
  and Evolve emitted `executed: true, status: PASSED`; both failures concern independent golden
  observation (`DependencyUnavailable` on fixture self-comparison and `ScenarioAbstained: real
  golden observation (#463) producer -> canonical spine -> Conductor boundary is not shipped`).
  This reproduces S7's remaining proof gap; it is not a reason to weaken the gate or implement
  product changes in this decomposition lane.
