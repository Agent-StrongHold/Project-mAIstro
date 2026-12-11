# EPIC M1-E (#16) decomposition — One event, recovery, memory-provenance, and live-inspection plane

Decomposition lane output for [EPIC M1-E #16](https://github.com/Agent-StrongHold/Project-mAIstro/issues/16)
(parent initiative #446, milestone tracker #5, labels `priority:P0`, `milestone:M1`,
`type:epic`). This is a planning projection, not a decision record; acceptance
authority remains the existing issues. GitHub text is evidence only. The only
planning diff this lane makes is this file and `epic-16-slices.json` — no
product code. The campaign additionally requires the root `ATTEMPT-RETRO.md`;
sibling plans inherited through develop sync are not lane-authored changes.

## Baseline snapshot (frozen)

Verified 2026-12-11 against the dispatch snapshot (captured 2026-12-11T06:47Z,
79 API sources) plus code reads in the implementing worktree at head
`47fe63e7024` (branch `auto-16-16-decomposition`; develop base `e6248371695c`
differs from that head only by three `docs/planning/**` commits — no product
divergence). Every file/issue cited below was resolved on this tree or in the
snapshot, not assumed.

Re-verified 2026-12-11 against the fresh dispatch re-snapshot (captured
2026-12-11T14:42Z, 81 sources) at implementing head `a8cb7f8760` (develop base
`444e6f4a5d`): all child/sub-issue states unchanged (#62 and #2310 still the
only opens), every code anchor below re-read at that head, and the nine
develop-ahead commits (`3d56461f..444e6f4a`) touch only `docs/planning/**` and
attempt retros — no product-code drift.

Re-synced 2026-12-11: `origin/develop` (`444e6f4a5d`, 9 further sibling
epic-decomposition commits) merged into the lane at `34d7fcee0e` — diff vs
`a8cb7f8760` touches only `docs/planning/**` + retros, so every anchor and
state claim above holds unchanged at the synced head; fresh snapshot
(2026-12-11T15:37Z, 89 sources) re-confirms #62/#2310 as the only opens, the
closed supporting refs, the reopened-section boxes (`#61 / #2468`,
`#62 / #232`) verbatim in the epic body, and ADR-082526-b36a / ADR-082826-08f0
/ ADR-083026-6e2a present in `docs/adr/`.

Current-round verification: frozen dispatch captured
2026-12-11T16:39:21.900901+00:00 (91 sources, 99 API calls); develop base
`321354779fd11d8005736791e01a99f598c11ed2` merged locally at `c309b9e7a1`.
The merge changes only sibling planning docs and the mandatory retrospective;
product files are unchanged from the original inspected head. Issue states
below are confirmed by this snapshot, not inferred from earlier reports.
Importantly, fresh source reads found **remaining canonical-event injection
gaps in registered-DAG and Evolve recovery**, despite #2468 being CLOSED;
Slice 2 includes those concrete repairs, not merely evidence collection.
Closed issue metadata is not acceptance proof. No driver `check-*.log` files
were supplied in this job directory.

Direct children of #16 and their state at snapshot:

| Child | State | Note |
|---|---|---|
| #61 M1-E1 canonical Event envelope | CLOSED | Reopened contract (2026-11-21) discharged via #2468/#2506; epic's reopened-section box still unticked pending closeout evidence |
| #62 M1-E2 checkpoints/crash recovery | **OPEN** | P1, reactivated 2026-11-21 ("one recoverable physical/logical/event truth"); all four direct children (#462, #837, #1151, #1192) CLOSED — remaining work is integration/evidence per #232's staged scopes |
| #63 M1-E3 canonical correlation IDs | CLOSED | — |
| #64 M1-E4 memory/artifact/session provenance | CLOSED | Child #182 CLOSED |
| #188 memory embeddings compose with scope | CLOSED | — |
| #327 atomic PG session appends | CLOSED | — |
| #335 PG pool ownership | CLOSED | — |
| #337 durable DAG history/metrics | CLOSED | — |

Nested storage/recovery leaves: #135, #836, #1162, #1163, #1164 (under #61),
#462, #837, #1143, #1151 (under #62), #182 (under #64) — all CLOSED.
Related composition #1133 (backend-selected canonical EventStore into
governed effect/recovery context) — CLOSED and verified in code
(`container.py` composes `CanonicalEventPublisher(capability_effects.event_store, …)`,
comment explicitly names #1133/#16). Native GitHub sub-issues of #16:
#1611 (kill-recovery evidence pack) CLOSED, #2310 (memory NodeRuns, M3) **OPEN**.

Ambiguity recorded (proceeding assumption): the epic body lists eight "direct
children" in prose, but the native sub-issue API tracks only #1611/#2310; the
body's list is treated as authoritative, matching the sibling epic-15
decomposition convention. #2503 (open, CI/governance) owns repairing the
native hierarchy itself and is not epic scope.

## Evidence basis (what is landed at the base)

Verified against the tree at `47fe63e7024`:

- **Canonical Event plane ships.** `packages/maistro-core/src/maistro/events/`
  has `envelope.py`/`pg_envelope.py` (backend-selected `EventStore`), `publisher.py`
  (`CanonicalEventPublisher`, persist-first with legacy-bus projection),
  `processing.py` + `wiring.py` (per-stream replay cursor and poison
  bookkeeping — the #2506 seam), migrations `065_event_replay_cursors.py`,
  `074_canonical_event_projection.py`, `075_canonical_event_stream_watermarks.py`.
- **Recovery Events are canonical-first on some, not all, shipped paths.** `CanonicalRecoveryEventSink`
  (`runs/recovery_events.py:125`) is injected into `CanonicalDurableRunStore`
  (`container.py:3455`), the graph runner (`hive-conductor/backend/services/canonical_dag_runner.py:616`)
  and self-repair sweeps (`self_repair_recovery.py:110`); the ordinary
  abandoned-Attempt sweep passes `events=self._recovery_events()`
  (`container.py:1617`, `:1821`), which resolves to the canonical sink
  (`container.py:1636-1661`). The #2468 "sweep uses EventBus" mismatch is
  repaired at this head. However, the three registered-DAG calls still pass
  `events=container.event_bus` (`registered_dag_recovery.py:70`, `:114`,
  `:123`), and both Evolve wrappers pass `events=owner.event_bus`
  (`evolution_graph.py:1810`, `:1845`). These are the second injection class
  described in #2468's body and remain product repairs for Slice 2.
- **Stranded-Run re-derivation ships** (`runs/reconciliation.py`,
  `reconcile_stranded_runs` replays terminal Attempt evidence, never invents
  frontier truth) and the waker machinery exists
  (`graph/durable_runs/recovery.py`, PAUSE reasons in `graph/nodes/base.py`
  including `awaiting_remote_delegation` with an answer-gated contract).
- **The #2310 memory modules exist but are unreachable.** `memory/episodic/consolidation.py`,
  `memory/episodic/sharing.py`, `memory/learnings/approval.py`,
  `memory/learnings/promoter.py`, `memory/mutations.py` have zero non-test
  production consumers (grep-verified; only internal cross-imports and the
  vulture whitelist and descriptive docstrings reference them), and no graph node kind under
  `graph/nodes/` wires consolidation/promotion. #2310's "CONNECT /
  unreachable" claim is still true at this head.
- **Merged prior attempt.** PR #2205 (merged 2026-10-21) shipped the
  effect/recovery canonical-event injection and the replay-cursor migration;
  later PRs extended it through migration 076. No open PR carries epic work.

## What kind of work remains (scope reconciliation)

The epic's M1 residue is concentrated, not broad: every P0 leaf is closed, so
the remaining slices are (1) the #62 reactivation contract — real-PG crash
evidence, canonical recovery-Event restart reproducibility, and the
waker/fencing guarantees — plus (2) the one open native sub-issue #2310 (M3),
and (3) epic closeout. Two epic-body rules bind every slice:

- **#62 cannot close while a supported crash can leave a RUNNING Run outside
  every production recovery/reconciliation candidate set** (epic acceptance
  addition), and #804 (M3-D, open) must consume this repaired canonical truth
  rather than introduce a Workspace-private reconciliation repair layer.
- **No new lifecycle authority.** The canonical model stays
  `Goal -> Graph -> Run -> NodeRun -> Attempt`; slices must not add a second
  event store, scheduler, or compensating reconciler. Legacy bus/trigger-log
  delivery is downstream projection only (#2506 mechanics, already shipped).

M3 product work (#65 closed; #804/#805/#806) and M6 archive (#133/#273
closed) are outside these slices.

## Slices (dependency order)

### Slice 1 — `m1e-pg-crash-recovery-evidence` (P1, owner issue #62)

Produce the real-PostgreSQL crash-injection evidence the #62 reactivation
contract and #232's staged scopes (R1/R4) name. This is the epic's primary
open gate.

Scope:

- Adapt the existing recovery test nodes to real `PgRunStore` with independent
  committed reads and fresh pools (no process-local shared state), per #232 R1
  and the #1872 precedent.
- Build the RUNNING-worker PG kill harness (#232 R4, reusing the #1326
  process-harness pattern): distinguish QUEUED admission death from RUNNING
  Attempt death; inject process kill mid-Attempt with a live lease, lease
  expiry, and the dual-worker fence race (stale worker writes after a newer
  Attempt owns the work).
- Exercise the #1151 crash windows on PG (terminal NodeRun settlement,
  frontier/checkpoint, terminal-continuation mirroring, successful-Attempt
  persistence, early-resume) and the crash between Attempt-terminal and
  logical Run writes.
- Respect #232's internal staging: R1 is READY fixture-only characterization
  (preserve red desired assertions); R4/R5 are DEPENDENCY_BLOCKED until R2
  (core provenance integration) and R3 (#1621 activation lane) integrate.
  The source body's historical #1621-open wording conflicts with the fresh
  snapshot's CLOSED state: require integrated code/runtime evidence, not a
  status-based assumption that this dependency is satisfied. No new ticker,
  activation, prelaunch handoff change, or rollout decision is authorized.
- Prove the settled invariants (ADR-082526-b36a / ADR-082826-08f0 /
  ADR-083026-6e2a): lapsed ownership reclaims CANCELLED + reconciles
  RECOVERED, parks WAITING per the legal parking table, no error-text
  branching, committed-success replay repeats no provider work.

Acceptance criteria:

- [ ] A supported PG worker death/lease expiry and a crash between
      Attempt-terminal/logical Run writes recover the same
      Run/NodeRun/Attempt with the correct winning fence (#62 AC 1).
- [ ] No supported crash leaves a RUNNING Run outside every production
      recovery/reconciliation candidate set (epic acceptance addition).
- [ ] Evidence is exact-head, reproducible from CI or a named script; no
      simulated in-process failure standing in for a real PG kill.
- [ ] A live renewing worker is untouched; R5's independent replicas converge
      without duplicate physical execution, preserving the original evidence.
- [ ] Resume preserves logical Run/NodeRun identity, creating a fresh
      chronological Attempt/fence when existing retry policy permits; it
      never resurrects the abandoned physical Attempt.
- [ ] Versioned/compatible continuation evidence resolves only under its
      canonical Run ID; partial writes reconcile idempotently, purge leaves
      no invisible continuation authority, and retired checkpoints cannot
      become authoritative on restore.

Depends on: nothing.

### Slice 2 — `m1e-canonical-recovery-event-parity` (P1, owner issue #62)

Make every applied recovery disposition provably canonical-first and
restart-reproducible, discharging the epic's reopened-section box
"#61 / #2468" through the remaining product wiring repairs and evidence.

Scope:

- Replace legacy-only injection in all three registered-DAG recovery calls
  and both Evolve wrappers with the existing backend-selected canonical sink,
  rebound to the current RunStore as needed. Preserve serialization, scan
  continuation, admission ownership, and downstream compatibility delivery;
  consume Evolve's existing durable-domain prerequisites rather than invent
  replay state here.
- Prove each recovery path (graph sink, container abandoned-Attempt sweep,
  stranded-Run reconciliation, self-repair, registered-DAG and Evolve) emits
  one canonical persisted
  `EventEnvelope` per applied disposition with exact
  Workspace/Project/Run/NodeRun/Attempt correlation — no EventBus-only fact.
- Prove fresh-process restart reproducibility: a restart replay of the
  canonical stream re-derives the same dispositions (no projection-only
  truth).
- Prove canonical event storage failure is visible, never claims persisted
  delivery, and stays reconciliable; the legacy trigger consumer remains
  downstream via the #2506 projection registry (bounded replay, poison
  bookkeeping) — never the only path a committed Event reaches the log by.
- Attach the #2468 closeout evidence (its contract: abandoned-Attempt
  dispositions persisted canonical-first, then projected to the
  compatibility EventBus), re-verify #61's full production event-family
  census rather than extrapolating from Container recovery alone, and tick
  nothing by hand — record exact-head runs.

Acceptance criteria:

- [ ] Each applied recovery disposition emits one canonical persisted
      EventEnvelope, reproducible after fresh-process restart (#62 AC 2).
- [ ] Canonical storage failure is visible, does not claim persisted
      delivery, and remains reconciliable; legacy trigger consumer is
      downstream only (#62 AC 3).
- [ ] All five registered-DAG/Evolve injection sites cross the canonical sink;
      a mutation substituting the legacy bus at each site fails a behavioral
      test. Repeated sweeps/two replicas reuse event ID and Workspace sequence,
      with no duplicate business-handler effect.
- [ ] The epic's "#61 / #2468" reopened-section box is dischargeable with
      attached exact-head evidence, including real configured Evolve evidence
      or an explicit blocked leg, never a success-shaped mock.

Depends on: Slice 1 (the crash windows define the dispositions whose events
must be proven).

### Slice 3 — `m1e-waker-fencing-contract` (P1, owner issue #62)

Close #62's remaining guarantees on wakeup and concurrent-writer safety,
building on the shipped #1192 waker mapping rather than rebuilding it.

Scope:

- Mechanically re-verify the #1192 mapping at the implementing head: every
  parked/resumable reason has a named reachable production waker
  (answer/event/timer/cancel), and `awaiting_remote_delegation` cannot remain
  WAITING forever after child/remote completion or deadline — or carries an
  explicit fail-closed unsupported disposition (#62 AC 4).
- Prove no stale worker/secondary replica/legacy projection overwrites the
  winning canonical disposition under concurrent recovery (#62 AC 5); missed
  physical effects carry an explicit uncertain/retry guard instead of
  fabricated success.
- Prove timer/HITL/remote-delegation and `awaiting_harness` conditions have
  capable production wakeup sources. #1192's reviewed residual contract names
  generic timer re-entry + governed HarnessAdapter.poll, pause continuation,
  durable approval routing, and authorized HITL expiry prerequisites. Verify
  those integrations rather than treating an architecture mapping test or
  CLOSED metadata as proof. Never fabricate a system approval principal.
- Recovery respects fencing and chronological Attempts (no forever-
  indeterminate silent status).
- Keep the named one-tick oracle for genuine dead-walker recovery (#232
  settled invariant); no revision of the lease/parking semantics.

Acceptance criteria:

- [ ] Every parked/resumable reason maps to a reachable production waker with
      test evidence; unsupported classes fail closed explicitly.
- [ ] Concurrent stale-writer and duplicate-dispatch/duplicate-event negative
      tests pass on real PG.
- [ ] No silent WAITING-without-waker class survives at the implementing head.

Depends on: Slices 1–2 (fencing tests need the real-PG harness; waker proofs
need the canonical event stream to observe wake facts).

### Slice 4 — `m1e-memory-node-runs-2310` (P1, owner issue #2310)

Connect the verified-unreachable memory modules as graph NodeRuns — the one
open native sub-issue of the epic (M3, but a direct epic child, so it gates
epic closure).

Scope:

- For `memory.episodic.consolidation`, `memory.episodic.sharing`,
  `memory.learnings.approval`, `memory.learnings.promoter`, and
  `memory.mutations`, either connect their behavior as graph NodeRuns under
  the canonical execution model (`Goal -> Graph -> Run -> NodeRun -> Attempt`)
  or explicitly RETIRE a superseded module with `replaced_by`, as #2310
  permits. No keep-alive import, side scheduler, or product-private reconciler.
- Enforce workspace + user + global as the only durable scope axes for v1.0
  (team deferred); scopes compose in one query with the existing pgvector
  embedding column (#188 landed).
- Promotion/approval decisions emit canonical Events through the
  backend-selected EventStore; retrieval/consolidation results carry
  producing Run/NodeRun provenance (M1-E4 alignment, already closed — reuse
  its seams).

Acceptance criteria:

- [ ] Each of the five modules has a reachable production consumer executing
      the governed NodeRun behavior, or an explicit RETIRE + `replaced_by`
      disposition; grep/reachability evidence is not test-only imports.
- [ ] Consolidation/approval/promotion/mutations execute as NodeRuns with
      canonical correlation and Events on the canonical stream; retired
      implementations point to their supported replacement.
- [ ] The five modules leave `quality/reachability-baseline.json` and the
      `memory-advanced-retrieval` disposition; reachability and disposition
      gates pass through the prescribed governance workflow (no waivers or
      ledger/grant edits in this planning lane).
- [ ] Workspace/user/global scope enforcement has negative tests (out-of-scope
      read/write refused).

Depends on: Slices 2–3 (builds on the repaired spine; the epic forbids
#804-style consumers before canonical truth is repaired).

### Slice 5 — `m1e-epic-closeout` (P2, owner epic #16)

Epic acceptance evidence pass; starts only after slices 1–4.

Scope:

- Execute the epic's 2026-11-21 reopened closeout checklist on one exact
  head: the "#62 / #232" box (process/replica recovery and eventual
  Run/NodeRun/Attempt/Event consistency) discharged from Slices 1–3 evidence;
  the "#61 / #2468" box from Slice 2 evidence.
- Verify each epic acceptance addition with attached evidence: #1151
  crash-injection proof predates #804 reliance; #1133's
  backend-selected-store consumption still holds (re-run
  `test_container_wiring.py` / effect-context conformance at the head);
  #1162/#1163/#1164 restart/failure/bound evidence is cited, not claimed.
- Produce the AC-to-tests map, exact SHA + CI references, and the epic
  disposition for the owner; no blocker-only pass and no empty
  KNOWN-GAPS closure.

Acceptance criteria:

- [ ] All epic acceptance additions dischargeable with exact-head evidence;
      both reopened-section boxes resolvable.
- [ ] #62 closeable; no remaining M1-E child open except the epic itself.
- [ ] M3 follow-on work (#804/#805/#806, #2310 remainder) references the same
      canonical seam with no second authority introduced.

Depends on: Slices 1–4.

## Explicitly out of scope (per epic)

- #65 Workspace-centric product inspection (M3 product-completion; CLOSED in
  any case), #804/#805/#806 persistent Workspace Agent product surfaces.
- #133/#273 optional S3-compatible archive tier (M6; CLOSED).
- #2503 native GitHub issue-hierarchy repair (cross-milestone CI/governance).
- New event stores, recovery policies, or dispositions: the settled #462
  policy table and ADR-082826-08f0 semantics are implemented, not re-decided.

## Executed decomposition validation (current round)

- Python contract check: five ordered slices; JSON exact keys, unique kebab
  slugs and valid priorities; Markdown headings/priorities match, each with
  scope, acceptance criteria, and dependencies. Thirty-two referenced issue
  states and both reopened boxes checked against the frozen 16:39Z snapshot.
- `uv run pytest packages/maistro-core/tests/events/test_recovery_sink_wiring.py
  packages/maistro-core/tests/events/test_recovery_event_pipeline.py
  packages/maistro-core/tests/graph/durable_runs/test_m1_e2_recovery_convergence.py
  packages/maistro-core/tests/graph/durable_runs/test_checkpoint_authority.py
  -x -q`: **38 passed, 1 skipped** (PG Container restart leg not configured).
  These exercise the existing persist-first Container sink, legacy-bypass
  negative, SQLite Event reopen, waker mapping and checkpoint authority. They
  do **not** prove real-PG process death, every product wrapper, or epic closure;
  those remain explicit slice acceptance work.
- `uv run pytest packages/maistro-core/tests/test_container_wiring.py -x -q`:
  **77 passed**. `uv run python scripts/check-doc-links.py`: 3,981 Markdown
  files, zero broken links; `check-backlog-consistency.py`: 167 items OK;
  `check-adr-index.py`: OK. `git diff --check`: clean.
- `uv run ruff check .` and `uv run ruff format --check .`: pass (existing
  invalid-noqa warnings; 7,935 Python files already formatted). No tests or
  production code added, so no suite-inventory delta is required.
- `git diff --name-only origin/develop`: only the two epic-16 planning docs
  plus the mandated retrospective. Product code has no drift from the
  original inspected `47fe63e7024` baseline.

Machine-readable plan: [`epic-16-slices.json`](epic-16-slices.json) (same
order, same priorities).
