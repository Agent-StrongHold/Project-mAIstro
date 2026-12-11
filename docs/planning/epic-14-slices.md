# Epic #14 (M1-C) decomposition — Pull existing products onto the canonical spine

Decomposition lane output for [EPIC M1-C #14](https://github.com/Agent-StrongHold/Project-mAIstro/issues/14)
(parent initiative #446, milestone tracker #5). This is a planning projection, not a
decision record; acceptance authority remains the existing issues, and GitHub text is
evidence only. Companion machine-readable plan: [`epic-14-slices.json`](epic-14-slices.json)
(the supervisor seeds these slices into the backlog).

The epic's own standard governs every slice below (2026-09-02 closure-safety rule): a
product is converged only when its **shipped, reachable composition consumes the canonical
seam** and retained product state cannot contradict canonical identity/lifecycle truth.
A canonical adapter that is merely importable or tested is not convergence.

## Baseline snapshot (frozen)

Frozen from the dispatch capture of 2026-12-11T06:48Z (117 API calls,
`complete_for_scope: true`), at branch head `47fe63e702418cf271e00f80511f27ace619173c`
and develop base `e6248371695cf74b5a49ad37cff892db4810a895`. No live GitHub read was
issued in this lane: the previous round's block was a `gh` API rate limit, and the frozen
capture is complete for scope, so child states are as of that capture. Every file path
and line cited below was re-read on this tree, and the commands under "Validation in
this lane" were executed on it.

The develop base is three commits ahead of the head, all `docs/planning/` commits for
epics #789/#2704/#909; none carries an epic-14 plan, so these two files do not overlap
landed work.

**Re-verified at the implementing head of the dispatch round captured 2026-12-11T14:15Z
(120 API calls, `complete_for_scope: true`):** branch `auto-14-14-decomposition` at
`5aa31a9f5df601f30` (the merge of develop `444e6f4a5dc6` into this branch's plan commit
`8f68807742d5`). `git diff 8f68807742d5 5aa31a9f5df60` shows that delta touches only
other epics' `docs/planning/` files (#2704/#789/#909/#945) — no product code — so every
slice statement below still holds at this head. The checks under "Validation in this
lane" were re-executed at `5aa31a9f5df60` with the outcomes recorded there.

### Child state at snapshot

Direct children of #14 (the GitHub sub-issue API returns none; the epic body's list is
treated as authoritative, as in the sibling [epic #15 plan](epic-15-slices.md)):

| Child | State at snapshot | Note |
|---|---|---|
| #49 Builders → canonical Graph/Run | CLOSED 2026-11-30 (#744, #2267) | Production-composition proof now lives in #459's BUILDERS family |
| #51 Evolve cycles/tournaments | OPEN (P2) | "Certification pass required"; children #1064 OPEN P1, #1867 OPEN P2 |
| #52 Canvas/Design execution | CLOSED 2026-11-30 (#1620, #1638, #2234, #2406) | Nested #735 still OPEN |
| #53 Conductor/Hive → Conduit + canonical Runs | CLOSED 2026-12-03 (PR #2633, verified at `22a01826727e`) | Nested #1036 still OPEN |
| #54 reachable Turing paths | OPEN (P2) | Owner ruling 2026-11-30: full dormancy (Option B) |
| #129 PM-Fleet POC retirement | CLOSED 2026-09-03 | `usePmPoc`: 0 references in shipped frontend source at this head |
| #326 design_projects scope identities | CLOSED | — |
| #413 design-system follow-ups | CLOSED | — |
| #418 Agent Builder Scan contract | CLOSED | — |
| #465 truthful-surface audit | OPEN (P2) | Owner dispatch order 2026-12-02: execution-based truth sweep |

Nested and closeout dependencies:

| Issue | State at snapshot | Note |
|---|---|---|
| #735 Canvas generation jobs (under #52) | OPEN P0 | "VERIFICATION, not reimplementation"; post-audit fixes #1527/#1531/#1560/#2333/#2406 landed |
| #1036 Conductor Run inspection/control (under #53) | OPEN P0 | Historical-row hold lifted by owner decision 2026-11-30 |
| #1064 Evolve replay-safe recovery (under #51) | OPEN P1 | Durable ledger landed (#2497); distinct-process PG proof not evidenced on the issue |
| #1867 Evolve background actor (under #51) | OPEN P2 | Charter landed as ADR-113026 (Accepted 2026-12-01); issue awaits verification/closure |
| #459 cross-product spine parity (under #446) | OPEN P1 | Named in the epic's own acceptance; scenario work owned by #1069 per #459 |
| #190, #293, #286, #815, #736, #840, #1037, #2311, #2464, #2466 | CLOSED | — |
| #35 superseded universal owners | CLOSED 2026-11-30 | The epic's last acceptance box re-cites its final authority census |

### What moved since the 2026-11-21 closeout blocker summary

That summary is the only substantive comment on #14 and is partly superseded at this
snapshot. Recorded as a delta, not repeated as blockers:

- #53 was reclosed 2026-12-03 with PR #2633; its P0 child #2466 (cancellation mutation
  authorization) closed via #2471, and #736 (shipped DAG Run button) closed 2026-11-30.
- #2311 (Canvas AssetInstance cutover) reclosed 2026-12-03 with PR #2623; #2464 (Canvas
  Invocation scope) closed via #2475.
- Owner decisions on 2026-11-30 / 12-01 / 12-02 unblocked the three held items: #1036's
  historical projection-only disposition (retain/demote; hold lifted), #1867's background
  actor (`svc-evolution-cadence`, capability-enumerated), and #465's dispatch order.
- #49's "SQLite + deterministic TurnRunner only" note is stale in one direction: the
  parity BUILDERS/SCHEDULE/EVOLVE/GOLDEN families now execute real producers — but still
  only on the SQLite spine (see Slice 6).

## Code-verified residuals at this head (evidence, not claims)

**Conductor inspection (#1036).** Landed at this head: `require_run_mutation` on the
cancel route (`packages/hive-conductor/backend/routes/dag_runs.py:183`) with
`RunNotVisible` → non-disclosing 404 and spine-unavailable → 503 (`:184-190`); canonical-only
by-ID lookup and recent-list discovery over the scoped canonical reader
(`packages/hive-conductor/backend/services/dag_run_inspection.py` module docstring,
`_recent_canonical_runs`, `_canonical_only_detail`); the HTTP writer's terminality contract
(`packages/hive-conductor/backend/routes/dags.py:134`, `:188-192`); a WebSocket writer that
validates `RunStatus` and no longer coerces missing status to `failed`
(`packages/hive-conductor/backend/services/dag_run_live.py:104-129`). **Residual:**
`_readable_canonical_runs` catches every exception and returns `{}` (`services/dag_run_inspection.py:85-99`),
after which the reviewed fallback serves the projection row's stored lifecycle — the
docstring itself says it "can serve stale lifecycle metadata until the spine answers
again" (`:44-52`), and no served field marks such a row noncanonical or stale. That is
#1036's closure condition (2).

**Canvas generation jobs (#735).** Present: a finite canonical Attempt lease
(`packages/maistro-canvas/src/maistro_canvas/canvas/canonical_execution.py:41-44`, passed as
`lease_ttl` at `:114`); exhausted receipts are left `running` until canonical
reconciliation succeeds (`packages/maistro-canvas/src/maistro_canvas/canvas/store.py:940-975`);
PgCanvasStore-composing tests exist (`packages/maistro-canvas/tests/test_canonical_execution.py`,
`test_job_runner_lifecycle.py`, `test_runner_concurrency.py`;
`packages/maistro-server/tests/api/test_canvas_scope_postgres.py`). **To verify:** budgeted
expired leases are still requeued inside the reaper's own statement before any canonical
inspection (`canvas/store.py:987-989`, `SET status = 'pending'`), and no `guard_job` symbol
exists under `packages/maistro-canvas` (the issue's "existing source row owns scheduling
exclusion" shape). Whether that requeue is safe depends on stage admission sharing the
generation guard — an oracle to run, not a defect to assert.

**Evolve (#51 / #1064 / #1867).** Present: the chartered cadence actor with an exhaustive
grant set, resolved per tick and forwarded — never `None` (`packages/hive-conductor/backend/services/evolution.py:33`,
`:38`, `:790`, `:897`), pinned by `packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py`
and by [ADR-113026](../adr/ADR-113026-8c41-evolution-background-actor-and-runtime-ownership.md)
(Accepted 2026-12-01; the in-tree text is the reworked charter, so it agrees with the owner
ruling and the earlier draft is what was "rejected as written"); durable domain store
selection with `PgEvolveDomainStore` (`services/evolution.py:241-278`) and
`restore_or_initialize_domain_state` (`:509`); evaluation and battle publication journal and
finalize markers with cross-process truth (`packages/hive-conductor/backend/services/evolution_graph.py:325-360`,
`:556`, `:810-850`; `packages/hive-conductor/backend/services/evolve_domain_store.py:157-179`);
a shipped `_recovery_resolver` (`services/evolution_graph.py:1520`); the admission-time
executor provenance marker `"executor": "durable_graph"` (`:1462`); restart-replay suites
including `test_evolution_restart_replay_pg.py` and `test_evolution_executor_provenance.py`.
**Residual:** the `EvolveRecoveryBlocked` docstring still says domain state is process-local
with "no durable cross-process domain state" (`services/evolution_graph.py:57-70`),
contradicting `_recovery_resolver`'s docstring (`:1520-1545`) — drift to reconcile during
certification. #1064's close conditions (distinct-process launch, fault injection at each
publication boundary, multi-replica fencing, #947 review-thread disposition) are not yet
evidenced on the issues.

**Turing (#54).** `TuringChatSession` exists at
`packages/maistro-turing/src/maistro_turing/runtime/__init__.py:172`; no module outside
`packages/maistro-turing` imports `maistro_turing.runtime` or `TuringChatSession`; no shipped
route mounts it; [ADR-081426-fb9f](../adr/ADR-081426-fb9f-turing-future-cognitive-runtime-capability-and-activation-gate.md)
is `status: Proposed`. **Residual:** no test pins dormancy (no dormant/disabled/unreachable
test in `packages/maistro-turing/tests`), so "the disabled gate must be enforced at the seam"
holds by absence today, not by proof.

**Shipped-surface truth (#465).** `quality/shipped-surface-truth.json` carries 302 backend +
67 frontend surfaces with six `production_enabled=true, disposition=unresolved` rows. The live
handlers are already truthful at this head — `routes/containers.py:300` → 501,
`routes/mcp.py:301` → 501, `routes/mcp.py:236` → 501, `routes/memory.py:128` → durable
`owned.update(...)`, `routes/settings.py:175` → `settings_store.reload()` with 503 — while the
matrix rows still describe the old fake success. `scripts/check-shipped-surface-truth.py --require-clean`
**exits 1 on this head** naming exactly those six rows (flag at `:19`, `strict=args.require_clean`
at `:33`), and `.github/workflows/vulture-ratchet.yml:79` runs it without the flag.

**Strict cross-product parity (#459).** All four families execute real producers
(`tests/cross_product_parity/test_cross_product_parity.py`: BUILDERS `:869`, SCHEDULE `:164`, EVOLVE `:607`,
GOLDEN `:801`; registered at `:1157-1180`) and strict-mode self-tests exist (`:1425-1627`).
But `open_durable_profile` is SQLite-only (`tests/cross_product_parity/harness.py:603-606`,
`aiosqlite.connect`), the profile test is named "is_real_sqlite_and_survives_restart" (`:1184`),
`release.yml::m1-closeout` (`.github/workflows/release.yml:241-256`) provisions no PostgreSQL
service, `cross-product-parity-strict.yml` is `workflow_dispatch` only, and neither a
`LINEAGE_AND_RESTART` nor a `NEGATIVE_ORACLE` family is registered under
`tests/cross_product_parity/`.

## Ambiguities recorded (assumption stated, then proceed)

- **#459 is not a listed child of #14.** It sits under initiative #446, but the epic's
  acceptance names "#459 strict closeout" directly and #51/#1036 both depend on it. Treated
  as an in-scope closeout dependency owned by its existing issue (scenario work by #1069 per
  #459's own text); the plan does not renumber or re-own it.
- **Open nested children under closed parents** (#735 under #52; #1036 under #53). The
  parents were reclosed by the M1 certification matrix; the nested issues remain the owners
  of the residual contracts. This plan does not reopen the parents.
- **#465 is labelled P2** (2026-08-22) but Gate D cannot close while the strict checker is
  red, and the epic's last acceptance box depends on Gate D. Its slice is set P1.
- **Stale issue premises.** #1036, #1064 and #51 describe gaps that are largely implemented
  at this head (evidence above). Per the #1199 precedent an AC count is not certification,
  so their slices are verification-first and reimplement only on a red oracle.
- **ADR-045** (Canvas AssetInstance cutover) is `status: Proposed` in-tree while #2311 cites
  "ADR-045 cutover" as its certified contract. Recorded for the owner's status
  reconciliation; an ADR front-matter edit is outside this lane and outside Slice 2's code
  boundary.

## Slice plan (dependency order)

Slices 1–3 are independent of one another and may run in parallel (one writer per
worktree). Slice 6 starts when 1 and 3 have landed (2 recommended). Slices 4 and 5 depend on
nothing here and may float; both must land before Slice 7. Slice 7 is last.

### Slice 1 — `epic-14-c5-conductor-run-inspection-closeout` (P0, owner issue #1036)

Why first: every other product's "visible and controllable through Conductor" proof is read
through this seam, and #459 consumes it "only after actual runtime assertions pass".

Scope:
- Keep what landed: `require_run_mutation` on cancel, 404/503 mapping, canonical-only by-ID
  lookup, recent-list discovery, HTTP and WebSocket terminality contracts.
- Choose and implement reader-failure semantics for a projection row whose canonical Run
  cannot be read (record absent vs. reader raising vs. cross-Workspace link): fail closed, or
  serve the row with an explicit noncanonical/stale marker in the response shape. A stored
  projection terminal status is never presented as verified live canonical truth.
- Replay WAITING → recovered → terminal on PostgreSQL: project a WAITING Run, reopen both
  stores, resume through the canonical recovery seam
  (`packages/maistro-core/src/maistro/graph/durable_runs/recovery.py`, one disposition table
  per [ADR-082826-08f0](../adr/ADR-082826-08f0-interrupted-run-recovery-disposition.md)),
  reconnect the Conductor client, and assert the current canonical winner is what is shown.
- Membership revoked mid-SSE stops streaming (preserve the existing periodic rechecks).
- Record the #2466 (closed via #2471) and #736 (closed) dispositions in the closeout
  evidence, in `packages/hive-conductor/backend/services/dag_run_inspection.py`,
  `routes/dag_runs.py`, `routes/dags.py`, `routes/ws.py` and their existing test modules only.

Acceptance criteria (from #1036's 2026-11-21 repair contract):
- [ ] Same-Workspace peer can GET but not cancel another member's Run; initiator/admin can;
      foreign, unknown and cross-linked targets answer an indistinguishable 404 with no
      Run/NodeRun/Attempt write (real PostgreSQL, exact head).
- [ ] Canonical-only and valid projection-linked list/detail/events identify identical
      Run/NodeRun/Attempt after a real store reopen and a process restart.
- [ ] With the canonical reader raising, no response presents a stored terminal status as
      live canonical truth: a test drives the raising reader and asserts the explicit marker
      or the fail-closed status.
- [ ] HTTP and WebSocket paths preserve CREATED/QUEUED/RUNNING/WAITING/PAUSED with null
      nonterminal `finished_at` (five statuses × two writers, persisted and reopened).
- [ ] No second Run store, no Goal/reconciliation UX (M3 #65), no Evolve UI pull-forward.

### Slice 2 — `epic-14-c4-canvas-generation-job-recert` (P0, owner issue #735)

Certification of the 2026-11-21/22 audit contract at the exact head. Reimplement only what a
red oracle names.

Scope:
- Replay each audit oracle with real `PgCanvasStore` + `PgRunStore` on independent
  pools/replicas: stage-admission versus requeue ordering; same worker id with a stale
  generation; next reference stage after an empty active-set read; source-live/
  canonical-recovered and source-expired/canonical-live; no-lease/unknown refusal; a healthy
  later candidate after a refused prefix; crash after physical commit, logical commit and
  before receipt commit; losing captured output, empty-hero completion, final-failure and
  cancel projection; synchronous `run_job` multi-stage heartbeat/deadline parity.
- Where an oracle is red, implement inside the #735 collision boundary only
  (`packages/maistro-canvas/**`): one job-row/generation guard shared by stage admission and
  every receipt→PENDING writer; reaper selection as nomination only (inspect/settle canonical
  truth before PENDING or exhausted policy); actual-winner projection in `cancel_job`, result
  and final-policy paths; explicit supported configuration for the finite canonical lease
  (today a module constant at `canonical_execution.py:44`) rather than a silently chosen
  duration.
- If a fix needs `maistro-core/src/maistro/runs/**`, `container.py`,
  `graph/durable_runs/**`, `alembic/versions/**` or `maistro-design/**`: stop and record the
  missing seam against #232/#1151. Do not cross the boundary.

Acceptance criteria (from #735):
- [ ] A failed-then-retried Canvas generation leaves two inspectable Attempts under one
      NodeRun, visible as one canonical Run.
- [ ] Guarded stage admission versus reaper requeue: no duplicate provider dispatch under
      either ordering, forced by two independent PostgreSQL owners.
- [ ] A live canonical lease is never reclaimed because Canvas's external lease expired; a
      REQUESTED or COMPLETED winner is never relabelled.
- [ ] Captured output from a losing generation never overrides the persisted non-COMPLETED
      winner; a stale empty `reference.hero` completion is rejected.
- [ ] `run_job(job_id, org_id)` keeps synchronous behaviour with the same heartbeat,
      deadline and fencing as the dispatched path.
- [ ] No forbidden path in the diff; a suite-inventory note accompanies any new test.

### Slice 3 — `epic-14-c3-evolve-restart-replay-certification` (P1, owner issues #51, #1064, #1867)

Certify #51's acceptance list against the landed durable-ledger and charter work. The
issues' "in-memory only" premise is stale at this head, so verification precedes any new
design.

Scope:
- Run the restart-replay suites at the exact head on PostgreSQL
  (`test_evolution_restart_replay_pg.py`, `test_evolution_restart_replay.py`,
  `test_evolution_recovery_cadence.py`, `test_evolve_domain_store.py`) and add the missing
  proof shape: a **distinct process** launch (not in-process reconstruction) that kills the
  worker after `record_battle_publication` and after each cull/breed/migrate/self-improve/
  finalize boundary, then recovers on a new process over fresh connections.
- Multi-replica fencing: two recoverers with a stale lease/fence cannot publish the same
  NodeRun's effects; divergent membership refuses without effects.
- Executor provenance: `executor: "durable_graph"` is recorded at admission and reads
  identically through #1036 and the #459 EVOLVE scenario after restart.
- Cadence: execute the ADR-113026 decision table through real charter rows (no
  actor-injecting autouse fixtures, no admission bypass) and confirm manual independence;
  close #1867 on that evidence.
- Reconcile documentation drift between the `EvolveRecoveryBlocked` docstring
  (`evolution_graph.py:57-70`) and the shipped durable design; disposition every unresolved
  #947 review thread; confirm the #1065 (frozen membership) and #1066 (truthful availability)
  boxes.
- A genuine new cycle after recovery is not suppressed by recovery keys; a blocked recovery
  has honest diagnostics and is never presented as replay success.

Acceptance criteria (from #51 / #1064 / #1867):
- [ ] Fault after the Elo mutation, before the Attempt terminal write, recovered on another
      process: exactly one battle, outcome, win/loss and Elo update.
- [ ] Byte/semantic match of uninterrupted versus process-kill+resume population,
      tournament, lineage and canonical Run evidence over fresh PostgreSQL connections.
- [ ] No false COMPLETED and no permanent opaque QUEUED for a blocked recovery.
- [ ] A manual cycle with a human actor works with and without a charter; the unattended
      cadence admits only as `svc-evolution-cadence` with the three enumerated grants;
      revoked authority yields no Run and an honest status.
- [ ] The exact-head strict Evolve→Conductor scenario runs on the durable store (feeds
      Slice 6).
- [ ] No Evolve-private execution authority, no fabricated actor, no task-service identity
      reuse.

### Slice 4 — `epic-14-c6-turing-dormancy-inventory-seam-gate` (P2, owner issue #54)

Owner ruling (2026-11-30): the Turing chat/execution surface stays disabled until the M5
cognitive-runtime ADR is accepted. The acceptance target is proof of dormancy, not
convergence of an active path.

Scope:
- Inventory every Turing entry point at the implementation revision
  (`maistro_turing.runtime.TuringChatSession`, the bridges in
  `packages/maistro-turing/src/maistro_turing/bridge.py`, producers,
  `packages/maistro-core/src/maistro/integrations/turing.py`), each with its production
  caller or an explicit unreachable/disabled disposition.
- Enforce the gate at the seam: a regression test that fails if any production module
  outside `packages/maistro-turing` imports or mounts the Turing runtime or bridge chat path,
  and a test that the retained #753 canonical bridge code is unreachable from shipped routes.
- Preserve cognitive/self-model data as domain state; delete nothing; activate nothing.
- The inventory test is the repeatable artefact for the ruling's "dormancy re-audit at each
  M1 closeout round".

Acceptance criteria (from #54):
- [ ] The inventory lists each entry point with its caller or disabled disposition; the
      reachable set is empty by disposition.
- [ ] A seam-level test proves no shipped route or service constructs `TuringChatSession`;
      enabling the gate in a test makes that test fail.
- [ ] No Turing-owned execution/recovery/event/authorization model is reachable.
- [ ] ADR-081426-fb9f remains `Proposed`; nothing here consents to M5 activation
      (#27/#858/#859).

### Slice 5 — `epic-14-truthful-surface-matrix-gate-d` (P1, owner issue #465)

Smallest repair first, then the owner's 2026-12-02 execution-based sweep.

Scope:
- Reconcile the six stale `production_enabled=true, disposition=unresolved` rows in
  `quality/shipped-surface-truth.json` to their observed contracts (501/501/501/durable
  update/503), keeping explicit disabled/unimplemented semantics; reclassify
  `RSI.tsx:timer-status-simulation` by tightening only `_timer_success_signal` in the existing
  detector plus its fixture. Do not turn an honest 501 into a promised M4 feature (#389).
- Route-level proof through supported clients: unsupported routes answer 501 (not 2xx);
  `contradict_entry` changes the stored entry and survives restart; `reload_settings` reads an
  out-of-band durable revision or answers 503.
- Strict closeout receipt: run `scripts/check-shipped-surface-truth.py --require-clean` on
  the candidate head and on exact merged develop with zero production-enabled unresolved
  rows; coordinate the strict invocation with #446/#459 while the PR-time job stays in
  development mode. Use the existing `scripts/shipped_surface_truth.py` validator, JSON
  inventory and CI job — no second checker, no ratchet relaxation.
- Execution-based sweep per the 2026-12-02 dispatch order: for each inventoried surface
  (including the known 501 family from #2628), state its claim, execute the claim at the
  current SHA, and record truthful / partially-truthful / zombie / dormant-by-ruling. Zombies
  and partials file as P1 issues with a repro; truthful surfaces are certified and
  skip-listed until the surface changes. Only execution counts — greps and syntax gates are
  not evidence.

Acceptance criteria (from #465):
- [ ] `--require-clean` exits 0 on the candidate head with zero stale classifications and
      zero production-enabled unresolved rows.
- [ ] A deliberately reintroduced fake success, or a newly discovered undisposed route,
      fails the existing checker (fixture in `tests/test_shipped_surface_truth.py`).
- [ ] A status-timer re-arm over backend-owned state is not reported as a frontend
      fake-success surface.
- [ ] Every shipped execution-claiming surface has a matrix disposition; the Gate D
      closure condition is recorded on #446.

### Slice 6 — `epic-14-m1-strict-parity-supported-profile` (P0, owner issue #459; scenario work per #1069)

The epic's own criterion: "#459 strict closeout executes the required cross-product
scenarios against real supported stores/product boundaries with zero abstentions."

Scope:
- Add the supported PostgreSQL profile beside the SQLite one in
  `tests/cross_product_parity/harness.py` and provision a PostgreSQL service in
  `release.yml::m1-closeout`; keep `scripts/run-m1-closeout.py` as the single strict
  invocation (`MAISTRO_PARITY_MODE=m1-closeout`, `MAISTRO_PARITY_STRICT=1`). No competing
  flag, runner or workflow.
- Real shipped application-lifespan producer → Conductor for BUILDERS, SCHEDULE and EVOLVE
  on PostgreSQL, with DB close/reopen **and worker-process death / new process** replay.
- Register the missing families: LINEAGE_AND_RESTART (Workspace/Project/Graph/Run/NodeRun/
  Attempt/Invocation/Event/artifact identity identical across producer and observer and
  unchanged after reopen) and NEGATIVE_ORACLE (a second Run id, contradictory private
  terminality, broken lineage or mismatched scope must fail the oracle).
- Signed scope/authorization negatives through the parity seam: a peer member can view but
  not cancel (#2466 contract), cross-tenant Binding/Invocation agreement (#2464 contract),
  physical cancellation versus logical requested state (#1242).
- Independent golden observations (#463, with #458 ontology) rather than fixture
  self-comparison; a fixed scenario ledger with executed assertions and canonical IDs;
  sanitized diagnostics; JUnit and a nonzero exit when blocked.

Acceptance criteria (from #459):
- [ ] One named CI job runs the suite on PostgreSQL, and `m1-closeout` cannot pass without
      the service.
- [ ] Every required family records executed assertions and real canonical IDs; zero skip,
      xfail, abstention or blocker-only passes.
- [ ] Self-tests: removing a result, marking one unavailable, skip/xfail, substituting the
      golden fixture's example, or corrupting an id each fails strict mode.
- [ ] The strict closeout report (candidate/profile manifest, ledger rows, JUnit) is
      published on failure as well as success.

### Slice 7 — `epic-14-epic-acceptance-evidence-pass` (P0, owner epic #14)

Scope:
- Execute all nine "Product-convergence acceptance" boxes at one exact head with commands
  and results, cross-referencing the slice that supplied each.
- Builders (#49, closed): confirm the production composition — not test-only construction —
  builds and uses the canonical Builders executor; the BUILDERS parity family is the runtime
  evidence.
- Hive (#53/#736/#1037, closed): confirm repeated conversation-only chat turns keep the
  stable Workspace Agent identity while using distinct canonical Runs
  ([ADR-092326-7ed7](../adr/ADR-092326-7ed7-workspace-agent-identity.md)).
- PM-Fleet and other historical authorities (#129/#35, closed): `usePmPoc` is absent from
  shipped frontend source (0 references at this head); re-run the #35 final authority census
  (`scripts/check-convergence-matrix.py --census`, `scripts/check-reachability.py`) and
  confirm it agrees with the shipped paths.
- Gate D (#465): the strict receipt from Slice 5. "#465 Gate D and #35 final authority
  census agree with the actual shipped paths."
- "No shipped product reports success/completion from client timers, product-local terminal
  state, or an unconsumed canonical bridge": sample each product's shipped success path and
  tie it to a canonical record or an explicit truthful non-execution contract.

Acceptance criteria (the epic's boxes):
- [ ] Every shipped/reachable in-scope execution entry point creates/links canonical
      Workspace/Project/Graph/Run/NodeRun/Attempt identity.
- [ ] Builders, Evolve, Canvas/Design and Hive use the spine while retaining only domain or
      projection state that cannot override canonical lifecycle truth.
- [ ] Hive DAG execution and conversation-only chat satisfy #53/#736/#1037 with stable
      Workspace Agent identity across distinct canonical Runs.
- [ ] Conductor Run inspection/control satisfies #1036 and inspects/controls Builders,
      schedule and Evolve Runs by the same canonical IDs; M3 #65 keeps the richer experience.
- [ ] PM-Fleet and historical product-specific authorities are retired/demoted per #129/#35,
      not hidden behind compatibility names.
- [ ] #459 strict closeout and #465 Gate D reports are attached for the same head.

## Cross-slice invariants (carried from the epic and accepted ADRs)

- `Goal -> Graph -> Run -> NodeRun -> Attempt` is the only execution model
  ([ADR-081226-a66b](../adr/ADR-081226-a66b-run-noderun-attempt-lifecycle.md),
  [ADR-081226-9944](../adr/ADR-081226-9944-canonical-product-hierarchy-and-ownership.md)). Product
  receipts, caches, history records and UI projections may remain only when they cannot
  terminalize, resurrect or rename generic execution over canonical truth.
- One disposition table for interrupted work
  ([ADR-082826-08f0](../adr/ADR-082826-08f0-interrupted-run-recovery-disposition.md)); Canvas
  and Evolve recovery map onto its rows and never vote on it.
- `RunStore` is the sole system of record; `DurableRunStore` is a projection
  ([ADR-082826-d9f5](../adr/ADR-082826-d9f5-durable-graph-store-as-canonical-projection.md)).
  No second Run store in Conductor, Canvas or Evolve; `list_by_status` is not a recent-run
  discovery API.
- Authorization is Workspace membership plus canonical `require_run_mutation` /
  `resolve_project_authorization` (deny-wins). Service actors are chartered,
  capability-enumerated and task-scoped per the ADR-113026 lattice; no invented principal,
  no task-service identity reuse.
- Scope rides on every durable object — Workspace and Project
  ([ADR-081226-9944](../adr/ADR-081226-9944-canonical-product-hierarchy-and-ownership.md));
  a Binding/Invocation's authorized scope must agree with the owning Run (#2464).
- An AC count is not certification (#1199 precedent): each slice closes on exact-head
  evidence with a failing-before/passing-after oracle where code changed.

## Explicitly out of scope (per epic)

- RSI convergence and containment (#552/#50 under M5-B); only shared non-RSI substrate is
  in scope here.
- M3 #65 rich Goal/Workspace/reconciliation inspection UX; M3 voice completion (#440).
- M4 feature work behind the honest 501s (#389 and closed #292/#294/#295/#382). A 501 does
  not become a feature to satisfy Gate D.
- Evolution UI (v1.2 per the ratified roadmap) and Turing activation (M5;
  ADR-081426-fb9f stays Proposed).
- #62 (M1-E checkpoint/recovery convergence) and #61: coordinate on the disposition table;
  not owned here.
- Ledger/grant edits beyond the six surface-truth matrix rows named in Slice 5, workflow
  relaxations, or any competing checker, harness, scheduler, Goal store, event authority or
  authorization path.

## Validation in this lane (docs-only; no product code changed)

- `uv run python scripts/check-shipped-surface-truth.py --require-clean` → exit 1 on this
  head, naming the six production-enabled unresolved rows listed under Slice 5.
- Every file path and line range cited above was checked to exist on this tree.
- `epic-14-slices.json` parses as a JSON array of 7 objects with exactly the keys
  `slug`, `title`, `p`; priorities drawn from P0–P3; slugs unique and kebab-case
  (re-checked at `5aa31a9f5df60`).
- `uv run python scripts/check-doc-links.py` → exit 0, 0 broken relative links across
  3975 markdown files (re-run at `5aa31a9f5df60`).
- `uv run ruff check .` → "All checks passed!"; `uv run ruff format --check .` →
  "7930 files already formatted" (re-run at `5aa31a9f5df60`).
