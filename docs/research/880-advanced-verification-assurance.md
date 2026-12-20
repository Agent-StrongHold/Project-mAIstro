# M8-A research note — advanced verification and assurance against real MAIstro seams

Epic: #880. Leaves: #881, #882, #883, #884, #885, #886, #887, #888, #889, #890,
#891, #892, #893, #894, #896, #897. Initiative: #879. Milestone tracker: #878.

## Scope and freshness

This is a **partial epic artifact**, not completion evidence for all 16 leaves.
The baseline audit and its six harness rows are historical observations at
`feb19affc`, not live probes of the current tree. Citation strings and numerical
scores are review judgments, not independently verified measurements. In
particular, mutation and Schemathesis are no longer absent: develop now has
`scripts/mutation_pr_gate.py` wired in `mutation.yml` and generated API workflow
tests in `packages/maistro-server/tests/api/test_stateful_workflow_api.py`.
Their current defect yield and CI cost have **not** been remeasured here.

The per-leaf record is consolidated in the
[16-leaf evidence ledger](#16-leaf-evidence-ledger-consolidated-at-a2d6ae9c)
below: one row per leaf (#881–#894, #896, #897, plus follow-up #918) with its
seam, artifacts, baseline, recorded metrics and exactly one terminal
disposition, each read from the leaf's own record. The ledger is a record,
not a re-run: it does not re-measure the baseline (the next slice), publish
the ranked matrix (the slice after), or route findings to owners.

The linear helper prototype below predates the richer PostgreSQL experiment in
[leaf #881's own note](881-execution-lifecycle-state-machines.md). Do not read
its narrow assurance-matrix row as a ranking of that entire leaf. Fresh local
validation and the remaining epic acceptance gaps are recorded at the end.

## Research question

Which advanced verification and assurance techniques materially improve
confidence in MAIstro beyond the existing quality stack, at acceptable
engineering and CI cost?

## Historical baseline audit (epic contract item 2, at feb19affc)

The epic text credits the existing stack with "property testing, mutation
testing, OpenAPI contract fuzzing, strict typing, architecture fitness
functions, coverage gates, real PostgreSQL/S3 integration legs, and a
`formal/` Hypothesis suite". The leaves' experiments must compare against what
those controls *actually do*, not what the quality workflow's header says they
do. Audited at `feb19affc`:

| Claimed control | State at the audited revision | Evidence |
| --- | --- | --- |
| `formal/` Hypothesis suite | **Executing.** Invariants I1–I29 against real `maistro.security`/`auth` code; PR-gated plus nightly profile. Executed locally: `uv run pytest formal -q` → **663 passed, 1 skipped** (I29 `PgRunStore` skips without `MAISTRO_TEST_PG_DSN`, `formal/models/test_run_lease_fence.py:114`), ≈56 s wall clock on the CI profile. | `formal/README.md`, `.github/workflows/formal-conformance.yml` |
| Property testing in packages | Partial. `hypothesis` is a declared dev dependency of `hive-conductor`, `maistro-design`, and `formal/` only; leaf #881 now ships a collected `Run` lifecycle state machine, while Invocation effects (#882) still have none. | `packages/*/pyproject.toml`, `formal/models/test_execution_lifecycle.py` |
| Mutation testing | **Parked.** `.github/workflows/mutation.yml` is `workflow_dispatch`-only on self-hosted runners and its only job echoes a deferral notice; nothing mutates on PRs or schedules. The machinery (`scripts/mutation_*.py`, `quality/mutation-baseline.json`, `quality/mutation-history.json`) is present but idle. The `quality.yml:8` comment "cosmic-ray on changed files only" describes no executing step. | `.github/workflows/mutation.yml:1-33` |
| OpenAPI contract fuzzing | **Absent.** "schemathesis" occurs exactly once in the tree — the `quality.yml:9` header comment. No dependency, workflow step, script, or config exists. The `quality-gate` job names itself "Pillars 1–4, 7, 8" (`quality.yml:707`): pillar 6 (contract) is not among them. | repo-wide grep; `.github/workflows/quality.yml:9,707` |
| Strict typing | Executing: mypy strict across `packages/*/src` plus advisory pyright. | `AGENTS.md` typecheck command; `quality.yml` |
| Architecture fitness functions | Executing: 75 `scripts/check-*.py` gates and 40 `quality/*.json` per-identity ledgers (vulture, radon, reachability, promotion surface, direct effects) with merge-base grant provenance (`scripts/ratchet_provenance.py`). | `scripts/`, `quality/` |
| Coverage gates | Executing, at **per-file floors of 90 % lines / 80 % branch arcs** (`scripts/check-diff-coverage.py:320-322`) — not the "≥95 % on touched files" the `quality.yml:1` header claims. | `scripts/check-diff-coverage.py`, `quality.yml:695-703` |
| Real PostgreSQL/S3 legs | Executing in CI: postgres service matrix (17, 18) and a vendored-toolchain MinIO leg; `ac_outcome_plugin` counts a skip as no evidence. Locally the real-store legs need a DSN/service. | `ci.yml:304-310,404-424` |

Two of the eight claimed pillars — mutation and contract fuzzing — therefore do
not execute at this head. This is recorded, not repaired here: restoring
mutation runners is a CI-capacity decision owned outside M8, and standing up
the contract-fuzzing leg is precisely leaf #893's experiment. No gate was
weakened to reach this conclusion (the epic's non-goals), and neither gap
invalidates an M0–M7 acceptance criterion that cited those pillars as
executing — but any leaf or roadmap text that treats "mutation testing" or
"contract fuzzing" as live baselines is contradicted by this audit and should
cite it.

## Canonical seams (leaf map)

Each leaf targets one canonical seam and one failure class the current gates
do not reach. Seam ownership per the accepted ADRs (`Goal -> Graph -> Run ->
NodeRun -> Attempt` remains the only execution model; nothing below proposes a
second authority):

| Leaf | Canonical seam | Failure class today's gates miss |
| --- | --- | --- |
| #881 Hypothesis state machines over the execution lifecycle | `maistro.graph` executor/`NodeRun` transitions | interleaved lifecycle sequences (unit tests fix one path) |
| #882 Invocation effect/idempotency state machines | Invocation ledger + effect application | duplicate/replayed effects under retry |
| #883 deterministic crash/failpoint testing | durable-run checkpoint/restore seams | partial-write/crash-between-step states |
| #884 TLA+/Apalache-style model checking | execution concurrency protocol | counterexamples across *all* interleavings, not sampled ones |
| #885 differential reference-model testing | canonical state machines vs. an independent model | oracle gaps where both implementation and test share a bug |
| #886 Workspace noninterference | workspace/project scoping (`ProjectScopeStore`, membership) | cross-workspace leakage through composed operations |
| #887 real PostgreSQL race/invariant testing | `PgRunStore`/persistence under concurrency | lost updates/serialization anomalies (only I29 touches this today) |
| #888 replay/checkpoint/determinism | durable_runs replay path | divergence between replayed and original state |
| #889 metamorphic testing | retrieval/AI/provider/Graph behavior | absent fixed oracle; only invariant *relations* hold |
| #890 CrossHair symbolic execution | pure Python invariants (policies, builders) | path-sensitive violations random search rarely reaches |
| #891 direct Z3/SMT modeling | constraint-heavy decisions (routing, tiers) | constraint-interaction bugs across decision dimensions |
| #892 conformance suites | store/provider/adapter protocols | a conforming-looking implementation failing one operation's contract |
| #893 stateful Schemathesis workflows | OpenAPI surface (`maistro_server`) | multi-step API state corruption (baseline audit: leg absent) |
| #894 critical-zone mutation policy | architecture-critical modules | surviving mutants in zones coverage cannot judge (machinery parked) |
| #896 coverage-guided fuzzing (Atheris) | parsers/untrusted-input attack surface | structured-input crashes beyond grammar-guided cases |
| #897 Lean/Rust/Aeneas correctness kernel | tiny kernel candidate | proof-grade guarantees (feasibility question only) |

## 16-leaf evidence ledger (consolidated at a2d6ae9c)

One row per M8-A leaf — the 16 leaves #881–#894, #896, #897 — plus the related
follow-up leaf #918, closed as a *record*, not a re-run (slice
`m8a-leaf-evidence-ledger`, #2968; epic contract items 1, 2 and 6). Every cell
is read from the leaf's own record; nothing here re-measures, re-scores or
re-routes. Where a leaf recorded no metric for an axis, the cell says **not
measured** rather than inventing a number. Two leaves have no note under
`docs/research/` because their records live beside their suites under
`docs/testing/`; pointer notes now register them in the research index
(`docs/research/883-deterministic-crash-failpoint-testing.md`,
`docs/research/892-adapter-store-provider-conformance-suites.md`). The index's
prose list had also skipped #886 outright; it is linked there now. Those three
were the only leaves not reachable from `docs/research/README.md` at the
previous head — the kind of gap the path scan below exists to make loud.

Every `path` and `path:line` citation in this section is resolved by a scan,
not by eye: `packages/maistro-rsi/tests/test_m8a_leaf_evidence_ledger.py`
fails if a cited path or line does not exist at the head it runs on, if a leaf
row is missing or duplicated in either table, if the two tables disagree on a
leaf, or if a ledger disposition differs from the single terminal disposition
the cited source line states. Inventory notes some leaf records name
(`883-crash-failpoint-matrix`, `885-m8a5-differential-harness`,
`887-m8a7-pg-race-harness`) have since been folded into
`docs/testing/inventory/baseline.json` and are cited that way here.

### Experiment record

| Leaf | Hypothesis / research question (as filed) | Real MAIstro seam | Landed artifact(s) | Baseline compared against |
| --- | --- | --- | --- | --- |
| #881 | Bounded `RuleBasedStateMachine` runs over the real Run → NodeRun → Attempt lifecycle find sequencing defects the example-based and security-focused property suites do not, at a CI cost the repo will pay. | `PgRunStore` over a migrated PostgreSQL: lifecycle tables, earned completion (#43/#241), cascade settlement, #1335 fence, closed-Run guards. | `formal/models/test_execution_lifecycle_state.py` — the machine plus two deterministic witnesses (three collected nodes). | Pointwise contract tests in `packages/maistro-core/tests/runs/` (spine conformance, #1335/#241 regressions) and I29 `formal/models/test_run_lease_fence.py`. |
| #882 | The Invocation/effect boundary is a high-value target for generated histories because correctness depends on prior outcomes, retries, cancellation and stable logical effect identity. | `maistro.capabilities.invocation` — `InvocationExecutionService` over `InMemoryInvocationStore`, plus the store's atomic `claim` (ADR-081226-6b46). | `formal/models/test_invocation_effect_idempotency.py`, registered as I31 in `formal/INVARIANTS.md`. | 63 tests in four conformance files and 708 `packages/maistro-core/tests/capabilities` tests; no stateful generator at this seam. |
| #883 | Force one deterministic crash at every commit boundary of a durable-state machine, then recover through the canonical halves and judge the whole timeline. | Task dispatch path (`packages/maistro-core/src/maistro/tasks/execution.py`) and Invocation provider dispatch (`packages/maistro-core/src/maistro/capabilities/invocation.py`), recovered by `reclaim_expired_attempts` + `AttemptLifecycleReconciler`. | `packages/maistro-core/tests/failpoints/` — `_failpoints.py` lab, execution-spine matrix (10 cells), invocation matrix (7 cells), 5 machinery guards; 22 node IDs. | `packages/maistro-core/tests/runs/test_crash_window_invariants.py` (5 named spine windows), `packages/maistro-core/tests/runs/test_recovery_evidence_pack.py`, `packages/maistro-core/tests/capabilities/test_invocation_reconciliation.py` (one crash-after-effect case). |
| #884 | A bounded state-machine model checker can expose unsafe interleavings in claim → admit → execute → cancel → crash → recover → retry protocols that randomized async tests may never schedule. | Consumer-claim / execution-lease lifecycle of one node's work: `maistro.runs.consumer_claim`, `maistro.runs.execution`, `maistro.runs.lifecycle`, and the durable recovery walk in `maistro.graph.durable_runs.attempt_executor`. | `scripts/model_check_consumer_claim.py`; `docs/research/models/884-execution-lease/ConsumerClaimLease.tla` (+ `docs/research/models/884-execution-lease/ConsumerClaimLease.cfg`, hand-checked, not executed); `tests/test_model_check_consumer_claim.py` (27 tests). | I29 `formal/models/test_run_lease_fence.py`; `packages/maistro-core/tests/runs/test_spine_conformance.py`; `packages/maistro-core/tests/runs/test_crash_window_invariants.py`. |
| #885 | A deliberately simple reference model can serve as an independent oracle for production state machines and expose semantic drift ordinary assertions miss — at what maintenance cost. | `maistro.runs.lifecycle` (pure Run/NodeRun/Attempt transitions, earned completion, acceptance/supersession, #1335 fence, lease reclaim) in `packages/maistro-core/src/maistro/runs/lifecycle.py`. | `packages/maistro-core/tests/runs/test_m8a5_differential_reference_model_research.py` (+31 node IDs): AST-pinned `maistro`-free `ReferenceModel`, differential driver, ten semantic mutants, 12-assertion control group. | The 12-assertion ordinary-assertion control group, matched to the existing lifecycle suite's coverage at that head. |
| #886 | Cross-Workspace isolation is better tested as a global noninterference property (`observable(B)_after == observable(B)_before`) than as scattered endpoint assertions. | The `maistro.workspaces` authority and the hive-conductor scoping owners (`authorized_workspace_ids`, `workspace_agents`, `OwnedStore`, the delete cascade) through the product HTTP API. | `packages/hive-conductor/backend/tests/test_m8a6_workspace_noninterference_research.py` (~700 lines: 64-step fixed-seed sequence over a 19-entry vocabulary, sensitivity controls, per-family attribution tests). | Scattered per-surface endpoint assertions (`test_schedule_workspace_scope.py`, `test_dag_run_scope.py`, `test_workspace_scoped_submission.py`). |
| #887 | Process-local asyncio locks and ordinary integration tests cannot establish distributed invariants across workers; concurrent transactions against real PostgreSQL expose races in claims, idempotency, ordering and terminal-state transitions. | Real PostgreSQL 18.6 under independent sessions: `claim_consumer_run`, `claim_run_by_effect`, `transition_attempt(COMPLETED)`, `PgInvocationStore.claim`, `PgConsumerCursorStore`, durable event appends. | `packages/maistro-core/tests/runs/test_m8a7_pg_race_harness.py` — 9 races, thread-per-actor with one private `asyncpg` pool each. | Shared-pool / one-event-loop race tests: `packages/maistro-core/tests/runs/test_consumer_claim_recovery.py`, `packages/maistro-core/tests/runs/test_pg_result_repair_lock_order.py`, `packages/maistro-core/tests/scheduling/test_pg_admission.py`. |
| #888 | Replay equivalence and idempotent recovery properties can detect correctness failures that line coverage and endpoint tests cannot. | Offline-pure durable seams: `TaskCheckpoint` / `replay()` (`maistro.tasks.checkpoint`, `maistro.tasks.replay`), `process_events` (`maistro.events.processing`), `CanonicalRecoveryEventSink` / `disposition_of` (`maistro.runs.recovery_events`), `maistro.runs.lifecycle`. | `packages/maistro-core/tests/tasks/test_m8a8_replay_equivalence_research.py` (+38 node IDs; AST-pinned import allowlist). | No live-service experiment existed; synthetic histories (duplicate delivery, restart halfway, repeated replay, checkpoint-at-different-prefix) over the real offline-pure seams. |
| #889 | Where MAIstro lacks a single exact expected output, metamorphic relations can still test semantic stability and catch regressions in retrieval, provider selection, memory and Graph behavior. | `WorkingMemoryRecall.recall` (`maistro.memory.working.recall`), `RouterEngine.select_with_usage` (`maistro.router.selector`), `validate_dag` (`maistro.graph.dag_validator`). | `packages/maistro-core/tests/research/test_m8a9_metamorphic_research.py` — relations MR-A1/B1/B2/C1, the reusable pattern, the evidence battery. | Conventional example/property tests under `packages/maistro-core/tests/` (memory, router, graph) that pin specific inputs to outputs. |
| #890 | CrossHair can find counterexamples in deterministic, side-effect-light Python logic without translation to another language — valuable for small MAIstro policy and transformation functions. | `expand_scopes` (`maistro.auth._types`); `normalized_daily_budget`, `validate_billing_cycle` (`maistro.types.model`); `BudgetRule.evaluate`, `ForbiddenPairRule.evaluate` (`maistro.policy.rules`); `compute_effective_cost` (`maistro.router.scarcity`); `cycle_key` (`maistro.quota.billing`). | `packages/maistro-rsi/tests/test_m8a_crosshair_research.py` — 17 contracts over five seams; `crosshair-tool` as a dev-group dependency. | Formal I7 (`formal/models/test_auth_scopes.py`) and I21 (`formal/models/test_billing_cycle.py`); `packages/maistro-core/tests/policy` (12 hand-written tests); no symbolic execution in the repo before this leaf. |
| #891 | Direct SMT modeling is valuable where MAIstro asks satisfiability/assignment questions rather than executing arbitrary application code. | The schedule fire/skip core of `maistro.scheduling.engine.evaluate` — overlap policy × active-run × max_runs exhaustion over a due-occurrence vector. | `packages/maistro-core/tests/scheduling/_z3_fire_contract.py` and `packages/maistro-core/tests/scheduling/test_engine_z3_conformance.py` (13 node IDs); full record `docs/testing/z3-smt-decisions-evidence.md`. | `packages/maistro-core/tests/scheduling/test_engine.py` — 21 hand-written tests, two property-shaped; samples, never the whole space. |
| #892 | A conforming-looking implementation can fail one operation's contract; an implementation-agnostic conformance suite over protocols with several production implementations catches cross-implementation drift that per-implementation suites cannot see. | Capability `InvocationStore` / `EffectClaimStore` and durable `ApprovalStore` protocols, each over the three wired implementations (in-memory, SQLite via aiosqlite, PostgreSQL via asyncpg); later the Workshop composition stack. | `packages/maistro-core/tests/conformance/` — `_invocation_contract.py`, `_approval_contract.py`, `_legs.py`, the matrices, `packages/maistro-core/tests/conformance/test_conformance_teeth.py` (72 collected nodes at the record; the Workshop leg added later). | Per-implementation files only: `packages/maistro-core/tests/capabilities/test_invocation_store.py`, `packages/maistro-core/tests/capabilities/test_pg_invocation_store.py`, `packages/maistro-core/tests/capabilities/test_durable_approval.py`, `packages/maistro-core/tests/capabilities/test_pg_approval_store.py` (the two PG files against fake pools). |
| #893 | API testing gains more from exploring legal and adversarial multi-step workflows (creation chains, cross-principal access, idempotent retries, stale identifiers) than from independent stateless OpenAPI requests. | The `maistro-server` HTTP surface (`POST /tasks`, `GET/DELETE /tasks/{id}`, `GET /runs/{id}`, `POST /runs/{id}/cancel`, the workspace project tree) over the in-memory canonical Run spine (`wire_execution_spine`). | `packages/maistro-server/tests/api/test_stateful_workflow_api.py` — 14 rules plus one global invariant; schemathesis positive-mode strategies; runs in the server test job. | ~1000 stateless tests (server 581 + core tasks 523); a stateless schemathesis CLI run whose dominant yield was undocumented-429 noise; native Schemathesis stateful testing impossible (no response `links`, pinned by a contract probe). |
| #894 | Does mutation testing provide more value concentrated on high-consequence invariant code than uniformly maximizing the score — and is a near-zero-survivor policy practical for selected invariant code? | `packages/maistro-core/src/maistro/security/trust_boundary.py` (123 LOC: grant expiry, resource-scope globs, execute capability gate, deny-all fallback) with its mirror suite `packages/maistro-core/tests/security/test_trust_boundary.py` (17 tests). | The harness under `packages/maistro-rsi/tests/test_m8a14_critical_zone_mutation_research.py`: `classify_zone`, the selection criteria, the operator semantic-risk taxonomy and the survivor taxonomy. | A cosmic-ray 8.7.0 local-distributor run at the record: 103 mutants, 53 killed (51.5 % raw), 50 survived; 67.9 % among meaningful (non-equivalent) mutants. |
| #896 | Can coverage-guided fuzzing add value where MAIstro accepts raw or parser-heavy untrusted inputs, beyond what the existing Hypothesis baseline covers more maintainably? | `maistro.extensions.manifest.inspect_manifest` (raw bytes → snapshot or `ManifestRejected`) in `packages/maistro-core/src/maistro/extensions/manifest.py`; `InMemoryAgentStore.import_gitagent` in `packages/maistro-core/src/maistro/agents/store.py`. | `packages/maistro-core/tests/research/_fuzzlab.py` (a PEP 669-equivalent lab) and `packages/maistro-core/tests/research/test_m8a15_fuzz_research.py` (12 tests). | The existing unit suites (well-formed containers only) plus measured Hypothesis arms (`st.binary`, recursive JSON documents; 250 examples each) under the same coverage monitor. |
| #897 | Can Lean — via a Leanstral autoformalization accelerator, or mechanically through Rust + Charon/Aeneas — provide materially stronger assurance for a tiny deterministic correctness kernel at credible fidelity? | The execution-state transition-legality kernel: `RUN_TRANSITIONS` / `ATTEMPT_TRANSITIONS` and the pure predicates in `packages/maistro-core/src/maistro/runs/lifecycle.py`, with the status enums in `packages/maistro-core/src/maistro/runs/model.py`. | `packages/maistro-rsi/tests/test_m8a16_lean_rust_kernel_research.py` — mechanical (AST/text) extraction of the kernel tables every CI run, and the embedded `LEAN_KERNEL` Lean 4 proof sketch, labelled as a sketch. | The `formal/` Hypothesis models (#410 suite), #882's stateful model and #918's explicit-state checker (comparison table in the record). |
| #918 (follow-up) | Can lightweight concurrency bugs in MAIstro's core be detected early using TLA+ or Apalache model checking, focusing on race conditions existing testing misses? | A hand-written abstract model of the canonical seam's exactly-once contract (occurrence claiming, duplicate-claim consumption, cursor-after-run discipline); the candidate seams are named in the record but not abstracted. | `packages/maistro-rsi/tests/test_m8a_tlaplus_model_checking_research.py` — an explicit-state checker (reachability, safety with shortest traces, leads-to liveness, abstraction with spuriousness replay; 41 checks). | `formal/` remains the canonical in-tree model suite; the harness shares nothing with it and modifies nothing in it. |

### Evidence and terminal disposition

| Leaf | Defects / counterexamples | False positives | Runtime / CI cost | Complexity / maintenance | Terminal disposition | Source record (disposition line) | Routed findings → owning milestone |
| --- | --- | --- | --- | --- | --- | --- | --- |
| #881 | None; 6/6 one-line mutants caught (M2 by the deterministic witness only — the machine missed it at the PR budget). | Zero failures across seeds 0–3 (four runs, small sample; not a measured rate). | 3.9–7.5 s at the PR budget against pgvector:pg18; 13.5–17.6 s at 60 examples. | Moderate and bounded: six documented contracts encoded against two imported tables, in one file. | **INCUBATE** | `docs/research/881-execution-lifecycle-state-machines.md:146` | None — no defect found. |
| #882 | Zero production counterexamples (100 CI-profile + 1000-example runs); unique yield 2/5 mutants (M1, M5) beyond the 708-test suite. | Three during development, all model or oracle bugs; none in the implementation. | ~4.8 s CI profile (3 collected tests), ~5 s marginal CI inside the already-required formal-conformance job; 44.3 s at 1000 examples. | One file following the formal-model conventions; the oracle encodes the documented #1194 admission-identity contract. | **GRADUATE** | `docs/research/882-invocation-effect-idempotency-stateful-testing.md:136` | Single-layer-M2 defence-in-depth gap (UNKNOWN retryable in one guard layer survives every suite) → canonical Invocation owner; recorded, not fixed; no live defect. |
| #883 | No new production defect; the layering boundary (at-least-once work, exactly-once external effects) is the finding kept; one in-memory-tier receipt gap documented as existing behaviour (#849). | None; a predicate-rejection test pins that a rejected call does not spend the armed failpoint. | ~1.5 s wall for all 22 cells; one more directory in an existing collected suite, no new job. | Reusable core ~230 lines; a new seam is one `Failpoint` entry; a new boundary needs ~100 lines of scenario scaffolding. | **INCUBATE** | `docs/testing/failpoint-matrix-evidence.md:140` | Nothing to route. |
| #884 | None new: the unguarded variant rediscovered #1335's window and ADR-082426-e3ff's stale acceptance (BFS-minimal, depths 5–6); guarded protocol 11,784 states / 32,420 edges / 0 violations. | Not measured. | 0.6–1.5 s per exploration; ~2.5 s for the full both-variant run; not wired as a gate. | 854-line checker + 284-line TLA+ + 612 lines of tests (~1:1 with the spine modelled); residual cost is guard restatement. | **INCUBATE** | `docs/research/884-tla-plus-model-checking-execution-concurrency.md:10` | None. |
| #885 | Zero real drift over ~7,000 driven operations; injected-drift yield 10/10 differential vs 6/10 for the control group (M4, M6, M7, M8 differential-only). | Not measured. | ~2 s. | Oracle ~330 lines against ~560 implementation lines; recurring cost is the itemized transcription-judgment list. | **INCUBATE** | `docs/research/885-differential-reference-model-testing.md:189` | None — no implementation defect found. |
| #886 | 0 unique isolation defects; two mutation classes caught with pinpoint attribution (sensitivity controls). | 3 documented exception classes from legitimate global state (persona-feedback aggregation, lazy chat-session seeding, restart side effects), each pinned by a behaviour test. | ~14 s (re-validated 18.96 s); deterministic, fixed seed, no credentials or database. | One self-contained module on existing fixtures; engine-backed and durable-store legs are outside the vocabulary. | **WATCH** | `docs/research/886-workspace-noninterference.md:236` | None — no defect to route. |
| #887 | Zero product defects (all six candidate invariants held); 3/3 surgical mutations detected. | Five harness drafts failed for researcher-induced reasons (harness bugs fixed before any verdict); zero flakes across four runs post-repair; none a product defect. | 2.17–2.39 s for 9 races; 9 skips in ~1.1 s without `MAISTRO_TEST_PG_DSN`; runs in the `coverage (PostgreSQL)` CI job. | One module; evidence is single-version (PostgreSQL ≤ 16 UNVERIFIED); thread-per-actor is a bounded stand-in for process-like workers. | **INCUBATE** | `docs/research/887-postgresql-concurrency-race-harness.md:184` | Nothing to route. |
| #888 | Zero live defects; three latent seam constraints found and recorded (duplicate `SPEND_UPDATE`, WAITING→PAUSED with a carried acceptance, the recovery tally). | Not measured. | ~4 s for 38 cases in CI conditions; the live-store crash-injection harness does not exist yet. | Four nondeterminism sources controlled, all already injectable (`at=`, explicit ids, frozen containers); no production field changed. | **INCUBATE** | `docs/research/888-replay-checkpoint-equivalence.md:181` | The three latent constraints → their owners only if they become reachable (checkpoint-producer owner; the WAITING→PAUSED writer's owner; the ensemble owner for the recovery tally). |
| #889 | 0 live defects; 9/9 seeded mutants caught (7 record-level probes + 2 production-path regressions). | 0 across all generated and fixed cases on the unmutated seams. | ~2 s for the whole module (2.0–2.2 s wall); the fixed battery ~2 ms; bounded by a smoke assertion. | Low but non-zero: pure-function oracles; the seam adapters are the maintenance surface (the recorded vacuity incident is the risk). | **INCUBATE** | `docs/research/889-metamorphic-testing.md:184` | Router tie-break inside the `round(score, 4)` window and `_fallback` order sensitivity → WATCH note for the router owner (not a live defect); working-memory raw-store/projection coherence recorded, no change requested. |
| #890 | No unique defect: the same 3/4 battery mutants the suites catch (M4 missed vacuously); two domain findings surfaced. | 1 deterministic false positive in 4 reported counterexamples — every counterexample needs replay triage. | ~7 s CI profile (per-path budget 5 s); full session set ~1 min; per-module scan ~1 s. | 17 contracts ≈ 90 lines for five seams, each restating an existing docstring or #1205 statement. | **INCUBATE** | `docs/research/890-crosshair-symbolic-execution-pure-invariants.md:235` | Negative-overage dominance invariant in `compute_effective_cost` → router/scarcity owner; no test pins the documented `/30.0` daily-budget rate → quota owner (#1205). |
| #891 | No production defect; 336-cell bounded grid certified (conformance + uniqueness); 2/2 teeth mutations detected with witnesses. | Three during development, all in the experiment's own machinery, each caught by the differential. | 0.60 s per conformance + uniqueness walk; ~3 s wall for the +13-node suite. | ~330 lines machinery + ~230 lines tests; `z3-solver` kept dev-only by source and manifest scans. | **WATCH** | `docs/research/891-z3-smt-fire-decision.md:97` | Nothing to route. |
| #892 | Six cross-implementation divergences (F1–F6) in the first run; F1 and F4 repaired upstream (#1326) with their strict markers retired; teeth: 7 drifts each trip exactly the expected check. | Not measured (the teeth pin strictness: an honest in-memory leg violates exactly the recorded findings). | ~2.4 s for the 72-node matrix with `MAISTRO_TEST_DATABASE_URL`; the PostgreSQL leg skips honestly without one. | Contract/leg split: a fourth backend leg is a ~60-line `_legs.py` builder; finding-numbered xfail markers self-retire on repair. | **INCUBATE** | `docs/testing/conformance-suite-evidence.md:176` | F3 (in-memory claim never refuses) and F6 (history ignores the tiebreak) → capability/invocation maintenance, strict xfails still open; F2 / F5 (error-mapping divergences) → capability/invocation and durable-approval owners as recorded decisions; F1 / F4 retired upstream. |
| #893 | 2/4 relation mutants invisible to the stateless battery; caught a real production semantic change at the develop sync (run-cancel receipt projection) that no stateless test expressed; two model defects during development (not production). | Zero production false positives across 11 recorded runs. | ~8 s per PR inside the already-required server test job. | One test module over public `maistro_server` / `maistro` seams; one declared dev dependency (`schemathesis>=4.29`). | **GRADUATE** | `docs/research/893-stateful-api-workflows.md:277` | None — the production follow-up is ordinary maintenance of the committed suite (durable legs, HMAC/delegation variants are recorded extensions). |
| #894 | A test-suite gap, not a product defect: 19 actionable findings; the two hand-verified survivors (deny-all fallback, fail-safe capability default) are one-line killer tests away. | Not measured (equivalent-by-construction noise is classified, not scored as a rate). | 3 m 59 s wall for 103 mutants (~2.3 s/mutant serial); baseline 17 passed in 2.48 s. | Selection criteria and taxonomies codified and tested; no triage owner stood up; generation-time equivalent exclusion still missing. | **INCUBATE** | `docs/research/894-critical-zone-mutation-strategy.md:243` | Deny-all / fail-safe / grant-liveness test hardening on `packages/maistro-core` → earliest owning milestone (guardrail 4); not fixed in M8. |
| #896 | Two real contract escapes: `RecursionError` on 20,000-deep JSON arrays (directed probe; 0 from byte-level mutation) and 801 `BadZipFile` + 13 `NotImplementedError` escapes on `import_gitagent` (first at exec 0); traversal guards held. | Impossible by oracle construction (a finding is only an exception outside the documented rejection types); the inverse risk — blind spots on hostile *accepted* structure — is recorded. | ≈1.6 s for the full experiment (both campaigns + 3 Hypothesis arms + probes); ~7 s for the 12-test suite. | One test-tree module (~470 lines) + one lab module; seed-validity guards run before any campaign. | **INCUBATE** | `docs/research/896-coverage-guided-fuzzing-parser-surfaces.md:169` | `RecursionError` escape → extensions manifest surface (M9-B2, #953 owners); `BadZipFile` / `NotImplementedError` escapes → agent-store GitAgent import/export surface owner. |
| #897 | None — nothing ran beyond the equivalence machinery (no Lean check, no Rust crate, no Aeneas translation). | Not measured. | ~0.4 s for the one test module. | 2 artifact edits per table edit (drift fails loudly); proof repair unmeasured; no Lean artifact is a release dependency. | **WATCH** | `docs/research/897-lean-leanstral-rust-aeneas-correctness-kernel.md:186` | None; reassessment triggers recorded (`elan` in CI → INCUBATE; yield over an evolution window → GRADUATE; no yield → REJECT). |
| #918 (follow-up) | None claimed — no TLA+/Apalache run and no real-subsystem abstraction; the checker rediscovered the second-Run race and the cursor-stamped-without-Run skip only on the hand-checked model with guards dropped. | Not measured (spuriousness replay is demonstrated on a deliberately over-coarse abstraction). | Not measured. | One test module with no `maistro` imports; the Hypothesis-integration step is future work. | **WATCH** | `docs/research/918-concurrency-model-checking-tla-apalache.md:79` | None. |

Totals at this head: **2 GRADUATE** (#882, #893), **11 INCUBATE** (#881, #883, #884,
#885, #887, #888, #889, #890, #892, #894, #896), **3 WATCH** (#886, #891, #897)
and **0 REJECT** across the 16 leaves; follow-up #918 holds WATCH. Each leaf's
terminal disposition is owned by its own record; this ledger repeats it and
never overrides it. What is measured here is what each record measured — mutant
and drift batteries, state-space sizes, wall clock — and what is *not* measured
is labelled as such; a clean randomized run is not a proof, and a hand-written
model is not called production-equivalent. The live findings listed in the
owner column are recorded, not routed: naming owners for every marker is slice
`m8a-finding-owner-routing`, and the baseline re-measurement (`slice
`m8a-baseline-remeasurement`) and the ranked eight-criterion matrix (slice
`m8a-assurance-matrix-synthesis`) remain open at this head.

Recorded discrepancies, left for the owning notes: the #918 record's header
reads "Leaf: #884" while the index and this ledger file it as leaf #918; and
line anchors quoted inside older leaf records (for example
`packages/maistro-core/src/maistro/extensions/manifest.py:147`, cited as the
`_parse_document` call site in the #896 record, now a blank line) have
drifted from the current files, which is why this ledger cites those files
without line numbers.

## Historical audit record

The initial artifact reported only the baseline audit and comparative machinery;
it ran no leaf experiment and added no product code, flag, or authority (M8
guardrails 1–2). Evidence recorded at feb19affc (not revalidated as current):

1. **formal/ suite run** (procedure above): 663 passed, 1 skipped, ≈56 s — the
   matrix's anchor row for "what already executes".
2. **mutation workflow inspection**: `mutation.yml` defers everything to a
   self-hosted `workflow_dispatch`; the PR-blocking quality gate contains no
   mutation step.
3. **schemathesis absence**: repo-wide grep finds the name only in the
   `quality.yml:9` comment.
4. **coverage floor measurement**: the enforcing gate defaults are 90/80
   per file (`check-diff-coverage.py:320-322`); the 95 % figure appears only
   in the workflow header prose.

The comparative output machinery — the epic's promised ranked assurance
matrix — is implemented as an evidence-only research harness:
`packages/maistro-rsi/tests/test_m8a_assurance_baseline_research.py` (test
module only; imports nothing from `maistro`, so it cannot become an authority
by accident). It fixes the eight criteria the epic names as a closed axis
vocabulary (four benefit, four cost), requires every score to carry a
citation, excludes unmeasured candidates from ranking instead of scoring them
zero, requires a `technique` row to carry exactly one #878 terminal
disposition before it can rank, and ranks with a transparent unweighted
net (mean benefit − mean cost), name-tiebroken for determinism. The measured
baseline rows from the audit above ship in that module as the reference
population; leaves append evidenced rows and rank against them.

## Historical #881 precursor: linear Run helper state machine

As part of leaf #881, we created a Hypothesis state machine to test the
execution lifecycle of a `Run` object. The state machine models the `Run`
status transitions (CREATED → QUEUED → RUNNING → WAITING → PAUSED →
COMPLETED/FAILED/CANCELLED/TIMED_OUT) and checks that the internal model
matches the `Run`'s status at every step.

### Experiment details

- **Target seam**: in-memory `maistro.runs.lifecycle.transition_run`
- **Failure class targeted**: sequential helper enforcement diverging from its
  transition table (not concurrent, persisted, NodeRun or Attempt behavior)
- **Experimental artifact**: `formal/models/test_execution_lifecycle.py`
- **Procedure**: We defined a `RuleBasedStateMachine` that creates a minimal
  `Graph` and `Run` instance, then defines rules for each possible transition
  and invariants to ensure the model matches the `Run` status and that
  terminal states have no outgoing transitions.

### Results

The state machine is now collected and executed by pytest via the
`TestExecutionLifecycleMachine = ExecutionLifecycleMachine.TestCase`
assignment at module scope (the same pattern the other formal models use), so
it runs in the formal-conformance leg instead of sitting uncollected. Each
step calls the production `transition_run` helper from
`maistro.runs.lifecycle` rather than mirroring the status by hand, so a
divergence between the documented `RUN_TRANSITIONS` table and the helper's
enforcement surfaces as a failed property. The invariants (model matches the
Run status, terminal statuses have no outgoing transitions, and the in-memory
status is in the table's domain) hold across the CI profile's example budget;
no counterexample has been found so far. Both oracle and implementation read
`RUN_TRANSITIONS`, so a wrong table entry can pass both. These properties do
not establish oracle independence or the full execution contract.

### Evidence

- Source: `formal/models/test_execution_lifecycle.py`
- Executed in this round: `uv run pytest formal -x -q` (with core/evolve/rsi
  source paths) includes the collected machine. The module's second test is an
  empty placeholder, not additional behavioral evidence.

### Disposition

The collection blocker is resolved and the state machine now runs as a real
property test, so leaf #881 moves from **WATCH** to **INCUBATE**: the
technique is runnable and exercises production transition logic, but it
still covers only the linear `Run` lifecycle (not `NodeRun`/`Attempt`, and
no concurrency or crash interleaving). It should graduate only after those
seams are modeled and a defect-finding yield is observed.

## Assurance matrix — historical baseline plus linear precursor

Rubric: each row scores the epic's eight criteria 0–3, every score cited;
net = mean(benefit) − mean(cost); unevidenced rows excluded, not zeroed.
Baseline ranking (from the harness population): architecture fitness
functions and the formal/ suite lead the executing controls; the real
PostgreSQL/S3 legs trade breadth and runtime cost for the strongest oracle;
diff coverage adds breadth, not depth; mutation and contract fuzzing rank
last as non-executing controls.

The `linear Run transition helper (#881 precursor)` row has these advisory
scores, matching the harness (not a measurement of the PostgreSQL leaf):

- defect_yield: 0 (no counterexamples observed)
- confidence_strength: 2 (collected machine calls the production helper)
- applicability_breadth: 1 (only Run helper transitions)
- oracle_trustworthiness: 1 (shared production table, not an independent oracle)
- implementation_effort: 1 (small existing machine)
- maintenance_burden: 1 (depends on lifecycle table and Run construction)
- ci_runtime_cost: 1 (runs in the existing formal suite)
- async_distributed_friction: 1 (only sequential, in-memory transitions)

Net score: (0+2+1+1)/4 - (1+1+1+1)/4 = 0.0.
Disposition: INCUBATE. This row cannot support a current, all-leaf ranking.

## Independent repair and acceptance check (2026-11-26)

Frozen develop base: `7926d9ab4dda6a699a80536c6d03a59eab205725`.
The preserved merge conflict was completed without dropping either side's
unique conflicting changelog entries, then that base was merged. No quality
ledger or grant differs from that base.

A concrete defect in the epic's comparative machinery was reproduced: frozen
`AssuranceCandidate` objects retained mutable score/evidence dictionaries.
Clearing a caller-owned dictionary could remove an already-recorded row from
ranking; assignment through a candidate could rewrite scores or citations.
Four regression cases failed against the old harness and now pass after
copying both inputs into read-only snapshots. This is a **research artifact
defect**, owned and repaired in #880, not a live M0–M7 product defect. It was
found by inspection plus deterministic witnesses, not by the #881 state machine.
No false positive was observed in these four cases; this is not a measured
false-positive rate for any technique. Maintenance cost is two mapping copies
and four cases in the existing test module, with no new dependency or CI job.

Executed validation (job `ad341667e2e24753b26f0486edd200d6`; logs named
`check-*.log` in that job directory):

- `uv sync --locked --extra dev` succeeded.
- `uv run ruff check .` and `uv run ruff format --check .` passed (3678 files).
- With `PYTHONPATH=packages/maistro-evolve/src:packages/maistro-rsi/src`,
  `uv run pytest packages/maistro-rsi/tests -x -q` passed: **1819 passed,
  4 skipped**, 101.82 s, including all 26 matrix tests.
- With core/evolve/rsi source paths, `uv run pytest formal -x -q` passed:
  **668 passed, 4 skipped**, 56.37 s. The PostgreSQL lifecycle and lease/fence
  tests skipped without a DSN; they are **not acceptance evidence** in this run.
- Standalone matrix run: `uv run pytest
  packages/maistro-rsi/tests/test_m8a_assurance_baseline_research.py -x -q`
  passed **26 tests**, 0.06 s (local pytest time, not a CI latency estimate).
  `check-test-duplicates.py` also passed: 1844 unique files, no duplicates.
- Suite inventory matched **1823 RSI / 672 formal** collected nodes, including
  the new `packages/maistro-rsi/tests: +4` delta.
- Formal-oracle-independence against the frozen base, execution-lifecycles
  (19 classified vocabularies), and release-consistency gates passed.

| Epic acceptance requirement | Evidence / remaining gap |
| --- | --- |
| Real MAIstro target | Linear precursor calls production `transition_run`; persisted execution and other leaf seams not reverified here. |
| Current baseline | Historical audit preserved and explicitly dated; formal and RSI suites freshly executed. Current all-control cost/yield comparison **UNVERIFIED**. |
| Bounded prototype | Existing test-only matrix and collected helper machine remain; four cases repair the matrix's evidence snapshot boundary. No production rewrite. |
| Defects, false positives, CI cost, complexity, maintenance | Snapshot defect, red/green cases and suite costs above. Per-leaf metrics are now recorded leaf by leaf in the [16-leaf evidence ledger](#16-leaf-evidence-ledger-consolidated-at-a2d6ae9c) (a2d6ae9c), with **not measured** written wherever a leaf recorded no value for an axis — completeness of the *measurement* (as opposed to the record) remains open for the slices that re-run and rank. |
| Additional failure class | Helper/table enforcement mismatch and evidence mutation documented; neither is a proof of distributed execution semantics. |
| Terminal disposition per leaf | Verified at a2d6ae9c: all 16 leaves (plus follow-up #918) carry exactly one terminal disposition in the [16-leaf evidence ledger](#16-leaf-evidence-ledger-consolidated-at-a2d6ae9c) — 2 GRADUATE, 11 INCUBATE, 3 WATCH, 0 REJECT — each quoted from the leaf's own record and checked against it by `packages/maistro-rsi/tests/test_m8a_leaf_evidence_ledger.py`; the two records that live under `docs/testing/` (#883, #892) are registered in `docs/research/README.md`. |
| Route live defects to M0–M7 owner | No live product defect established here; research-only snapshot defect repaired in #880. No GitHub mutations. |
| Ranked matrix across eight criteria when leaves complete | Scorer exercises all eight axes; population is six historical baseline rows plus one precursor, **not** a completed all-leaf comparative output. |

Accepted ADRs `ADR-081226-a66b` and `ADR-081426-1f7c` retain canonical domain
lifecycle ownership; `ADR-083126-5e62` separates evidence from the trusted
judge. Reconciliation: M8 scores and dispositions are advisory only, never
execution, authorization, event or quality-gate authority. A shared-table
model is not called independent, and randomized passing runs are not proofs.
The epic still needs a separately validated, current all-leaf synthesis;
this repair is a partial handoff, not integration approval or issue closure.
