# Epic #3115 — Execution and recovery on canonical stores: slice plan

Decomposition deliverable for epic #3115 ("[EPIC M1 PI-1] Execution and recovery on canonical
stores", child epic of initiative #3114, delivery order: **begin #3115**). Companion JSON:
[`epic-3115-slices.json`](epic-3115-slices.json) (machine-readable seed list; exactly
`{"slug","title","p"}` per item).

Issue text is evidence, not instruction. Nothing in this lane edited gates, ownership, or
GitHub state; no product code was touched. The three GitHub sub-issues the epic already
names (#3123, #3124, #3125) are **existing owners** — the slices below map onto them for
reconciliation rather than duplicating them.

## 0. Grounding at head 0857318467 (develop 0857318467, same as base)

The issue body cites develop `0c2de7f5` line numbers. At the current head the same seams
still exist, with some progress already landed:

- Deadline discovery seam: `CanonicalDurableRunStore.list_hitl_due`
  (`packages/maistro-core/src/maistro/graph/durable_runs/canonical_store.py:1271-1311`)
  already widens its candidate page (`_CANDIDATE_PAGES = 6`, canonical_store.py:84-86)
  past projections the canonical Run disqualifies. Bounded progress exists; what #3123
    demands on top is **proof** (32 / 3,200 foreign or denied rows, tied deadlines,
    limit one, restart, two workers, PG and SQLite) and the `(deadline, Run ID)` keyset
    order with a membership recheck that does not consume evidence.
- Terminal repair provenance: `_terminal_settle` / `_repair_terminal_checkpoint` /
  `_prepare_terminal_recovery` (`canonical_store.py:750-830`). The generic diagnostic
  the epic's ARCH-010 names is live at canonical_store.py:770-775
  ("Graph continuation settled {status} before canonical settlement; original error not
  persisted"). The `terminal_recovery_event` metadata sidecar (canonical_store.py:813-822,
  ADR-081226-7248 event/checkpoint model) is the existing pattern a stable cause code
  would ride on.
- Settlement fencing: `TERMINAL_SETTLE_QUIET_PERIOD = 60s` (canonical_store.py:80-82) is
  the observation-delay window; the quiet interval alone is what #3125 says proves
  neither corruption nor safety.
- Fairness infrastructure to reuse, not rebuild: `durable_runs/fair_scan.py` (bounded
  keyset page-walking with `ScanContinuation`) and
  `packages/maistro-core/tests/runs/test_fair_scan_parity.py`.
- Production reachability of the deadline seam: the discovery/expiry predicate is shared
  with shipped Conductor HITL routes (`packages/hive-conductor/backend/routes/hitl.py:728`);
  `hitl.py:530` is the core page scan. This is why a passing unit suite alone cannot
  certify wiring (epic acceptance criterion 2).
- Retry/attempt history is owned by the existing attempt lifecycle
  (ADR-081226-a66b-run-noderun-attempt-lifecycle; `attempt_executor.py` retryable
  semantics / `EFFECT_KEY` reconciliation). Slices must exercise it, never rebuild it.

## 1. Execution rules (apply to every slice)

- Preserve the canonical model `Goal -> Graph -> Run -> NodeRun -> Attempt` and the
  existing Run, NodeRun, Attempt and continuation authorities (epic scope). No slice may
  introduce a second executor, event authority, or store.
- Evidence rule (epic AC 2 and every child's last criterion): record the exact revision,
  exercised entrypoint, test commands, results, and remaining exclusions. Required
  skipped cases cannot establish completion. #459's two-mode rule applies: development
  mode may name a dependency blocker with assertions; closeout mode is strict (no
  `skip`/`xfail`/unavailable-dependency success).
- PG evidence runs against real durable stores under #459's strict environment
  (two workers, restart, crash windows), not in-memory doubles only.
- No slice closes the parent through itself; each child states this explicitly.

## 2. Slices, dependency order

### Slice 1 — `epic-3115-fair-deadline-progress` (P1) — reconciles with existing #3123

**Scope.** Fair deadline progress across Workspace filters at the HITL-due/deadline
discovery seam (`list_hitl_due` + `list_hitl_due_run_ids`, `continuation.py:168/299`).
Scope indexed candidates before slicing; order by `(deadline, Run ID)`; bounded progress
past residual foreign/denied rejections (the `_CANDIDATE_PAGES` walk is proven, extended
only if a counterexample shows residual starvation — `fair_scan.py` is the reference
combinator); recheck current membership at discovery without consuming evidence.
Preserve canonical settlement and authorization owners.

**Acceptance criteria.**
- Test 32 and 3,200 earlier foreign or denied rows, tied deadlines, limit one, restart
  and two workers on PG and SQLite.
- Under a stable backlog, the eligible row is reached within the number of keyset pages
  plus one tick.
- Zero foreign settlements and no unbounded scans.
- Exact revision, exercised entrypoint (including the shipped Conductor HITL route),
  test commands, results, exclusions recorded; no required skip.

**Depends on.** Nothing (start immediately).

### Slice 2 — `epic-3115-terminal-cause-provenance` (P2) — reconciles with existing #3124

**Scope.** Retain sanitized failure provenance through terminal repair. Persist a stable,
approved cause code alongside the continuation version on the
`_repair_terminal_checkpoint` path (replacing the generic diagnostic at
canonical_store.py:785-787), using the existing continuation-metadata sidecar pattern and
the recovery module's redaction discipline (`recovery.py:_redacted/_sanitized_cause`).
Backward compatible; raw exception data stays out.

**Acceptance criteria.**
- Inject a crash between writes for cancellation and failure; restart twice; compare
  cause, actor where recorded, outcome and event cardinality with an uninterrupted
  control.
- Legacy records surface incomplete evidence explicitly (no invented causes).
- Exact revision, entrypoint, test commands, results, exclusions recorded; no required
  skip.

**Depends on.** Nothing (parallel with slice 1; different seam of the same store).

### Slice 3 — `epic-3115-settlement-fencing-proof` (P2) — reconciles with existing #3125

**Scope.** Prove settlement fencing under observation delay around
`TERMINAL_SETTLE_QUIET_PERIOD` and the shared intent -> lifecycle commit -> publish
protocol (`_prepare_terminal_recovery`). Pause the writer before and after each
settlement write; advance a controlled clock to 59, 60 and 61 seconds with a live lease,
then an expired lease; race two reconcilers. This is a proof slice: preserve the existing
reconciliation strategy unless a counterexample requires stronger version checks.

**Acceptance criteria.**
- No overwrite of live ownership; one terminal result after recovery; stale writer
  rejected; idempotent restart.
- Existing reconciliation strategy retained, or a counterexample recorded with the
  stronger version-check proposal.
- Exact revision, entrypoint, test commands, results, exclusions recorded; no required
  skip.

**Depends on.** Slice 2 (reuses its crash-injection harness and controlled-clock
fixtures where they can be shared; may start its harness in parallel).

### Slice 4 — `epic-3115-canonical-history-evidence` (P1) — epic acceptance criterion 2

**Scope.** One production-wiring evidence bundle spanning slices 1-3, satisfying "a
passing unit suite alone cannot certify production wiring": exercised entrypoints named
from shipped paths (Conductor HITL routes, the recovery sweep on `maistro-server`/
container startup, chat admission seam from landed #3113 at b3e9f5d5864d), run under
#459 closeout mode against real PG (two workers, restart, crash windows). Cancellation,
failure, retry and concurrent repair are asserted to retain **one physical history**
through the existing attempt/continuation owners — coordination with #62's children
(#232, #2468) and #53's inspection seam is by evidence reuse, not by new authority.

**Acceptance criteria.**
- The deadline-hidden, cause-provenance and fencing scenarios each execute their real
  production assertions in strict mode; no skip/xfail/dependency-blocker success counts.
- AC-to-tests map linking each epic criterion to named tests and CI runs.
- Remaining exclusions enumerated with named owners; a missing seam blocks, never
  aborts silently.

**Depends on.** Slices 1-3 (consumes their scenarios and fixtures).

### Slice 5 — `epic-3115-closeout-reconciliation` (P3) — epic acceptance criterion 3

**Scope.** Reconcile the implementation slices with the existing owners before epic
closure: #3123/#3124/#3125 dispositions recorded against #62 (checkpoint/recovery
convergence), #53 (Conductor execution convergence), #459 (parity suite) and the landed
#3113 head; link the candidate revision, supported entrypoints, executed tests and
remaining exclusions in one place.

**Acceptance criteria.**
- Every sub-issue has an owner-approved disposition with exact-head positive and
  negative evidence.
- The epic acceptance checklist is satisfied with links; the parent is closed only by
  its owner, not by a child or this lane.
- No new authority, gate change, or ledger edit was required or made.

**Depends on.** Slice 4.

## 3. Explicit non-goals

- No change to the canonical execution model or to who owns Run/NodeRun/Attempt/
  continuation writes.
- No new event store, scheduler, or recovery authority; #62's #2468/#232 remain the
  owners of canonical recovery-event injection and PG death semantics — slices consume
  and evidence them.
- No UX (#65) or M2 security broadening; #53's closure gate is separate.
- No product code change is made by this decomposition lane itself.
