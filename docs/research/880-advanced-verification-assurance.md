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

## Graduation transfer — #2972 (2026-12-21)

This is the `m8a-graduation-transfer` slice, not all-leaf synthesis or epic
closeout. Source dispositions were checked directly in the
[#882 record](882-invocation-effect-idempotency-stateful-testing.md#disposition)
and [#893 record](893-stateful-api-workflows.md#disposition): both remain
**GRADUATE at their recorded scope**. The other leaves' ledger and live-finding
routing remain separate work; their completion is not assumed here.

### Canonical implementation and evidence owners

Ownership below is a maintenance handoff to existing domains, not a new M8
implementation lane. The named accountable maintainer is **@BlakeMatthews-dev**
(the accepted lifecycle and Capability/Invocation ADR owner); the subsystem
roles are those in the [convergence matrix](../architecture/CONVERGENCE-MATRIX.md).
M1 is the earliest owning milestone because these are Invocation/effect and
canonical Run-admission contracts, not deferred M8 research adoption. No new
personal assignment or GitHub issue state is asserted.

| GRADUATE leaf | Implementation owner / earliest milestone | Existing standing evidence to retain | Adoption issue status and bounded next work |
| --- | --- | --- | --- |
| #882 | M1 capability/invocation maintenance (`maistro.capabilities`), accountable maintainer @BlakeMatthews-dev; formal-conformance maintainers retain the I31 evidence registration | `formal/models/test_invocation_effect_idempotency.py`, registered as I31 in `formal/INVARIANTS.md`; do not copy its model into another suite | **PENDING — implementation follow-up not filed/verified by this lane.** Maintainer to file under M1: extend this same model to durable SQLite/PostgreSQL claims with real connection races and the governed wrapper's policy/approval paths; separately pin the single-layer UNKNOWN guard gap recorded by #882. Include a reviewed invocation-mutant evidence plan with the mutation-policy owner (#894). #882 is the research provenance, not a substitute implementation ticket. |
| #893 | M1 canonical admission/lifecycle maintenance (`maistro.tasks`, `maistro.runs`) with `maistro-server` API maintainers; accountable maintainer @BlakeMatthews-dev | `packages/maistro-server/tests/api/test_stateful_workflow_api.py`; retain the existing workflow machine and schema contract probe, not a second model | **PENDING — implementation follow-up not filed/verified by this lane.** Maintainer to file under M1: extend this machine to SQLite/PostgreSQL spine legs and workspace-HMAC/delegation rules. Evaluate native Schemathesis only if response links/inference become available; add Goal/schedule rules only when those HTTP surfaces ship. No missing HTTP surface is implemented or promised by this transfer. |

Pending filing is explicit rather than an invented issue number. No GitHub
mutations were performed. The transfer records ownership and filing requirements;
it does not claim those extensions, durable-store guarantees, or maintainer
acceptance have already shipped.

### What the owners must keep enforcing

- **#882 / I31:** COMPLETED logical effects never dispatch twice;
  CREATED/RUNNING/UNKNOWN refuse automatic repetition; only FAILED with
  not-applied evidence retries; logical identity survives fresh physical
  Attempts (and logical-effect NodeRun switches) while ordinary effects remain
  NodeRun-scoped; terminal records carry timestamps; two workers sharing a
  ledger dispatch one fresh logical effect at most once. Keep the yielding
  resolver/executor and independent per-identity outcome model: removing the
  interleaving window makes the race evidence vacuous. This is service-level
  evidence over `InMemoryInvocationStore`, **not** durable-store or governed
  approval conformance. Production constructs this service under
  `maistro.capabilities.effect_context` and wraps it in
  `GovernedInvocationExecutionService`; the model does not replace either.
- **#893:** explicit/derived idempotency keys reconcile to the original
  receipt/Run; changed payloads conflict without minting work; terminal replay
  retains identity; task-route and run-route cancellation agree on terminal
  truth and their distinct repeat-cancel contracts; receipts remain
  actor-scoped, Run reads membership-scoped, and Run cancellation owner/admin
  scoped. Retain stale-ID non-enumeration, paginated listing isolation,
  unproved workspace-header rejection and oversized-key rejection. The fixture
  drives production routers using `wire_execution_spine` and
  `RunStoreBoundary`, with two plain Workspace members and one shared scope
  store, as wired by `maistro_server.main`. Auth is dependency-overridden;
  no live identity provider, worker, durable database or external provider is
  exercised. The OpenAPI-no-links probe is a reassessment trigger, not an
  instruction to freeze the API forever.

**CI and escalation:** `.github/workflows/formal-conformance.yml`, job
`formal-conformance`, already runs `pytest formal/models/ -v --timeout=300
--hypothesis-seed=0` on PRs/merge groups and protected-branch pushes. Keep I31
collected there and keep `formal/INVARIANTS.md` current. A minimized I31 failure
escalates to the M1 Invocation owner; an oracle/harness defect goes to the
formal maintainers, not into production semantics. Preserve
`scripts/check-formal-oracle-independence.py` and separate implementation from
oracle changes where its contract requires it.

`.github/workflows/ci.yml`, job `test`, already runs `uv run pytest
packages/maistro-server/tests -v --tb=short` with `REQUIRE_AUTH=false` and
`MAISTRO_DRY_RUN=1`, which collects #893. A minimized workflow failure goes to
the API maintainer plus the owning M1 admission/lifecycle or authorization
maintainer according to the failing relation; schema/fixture bugs remain
suite-maintenance work. Use `MAISTRO_STATEFUL_API_EXAMPLES` and
`MAISTRO_STATEFUL_API_STEPS` for deeper reproduction, not a parallel CI
execution authority. No new nightly job or branch-protection setting is
claimed by this note. Neither escalation may silence a failure by deleting,
skipping or weakening the standing assertions.

### Owned promotion proposals — not promotions

| Candidate / current disposition | Owner and prerequisites before any GRADUATE decision |
| --- | --- |
| #883 **INCUBATE** ([source](../testing/failpoint-matrix-evidence.md#disposition-incubate)) | M1 durable-run/task-checkpoint maintainers with testing-surface and quality-ratchet maintainers; accountable maintainer @BlakeMatthews-dev. Keep `packages/maistro-core/tests/failpoints/` as the existing evidence location. Proposed cross-package `maistro.testing` move requires demonstrated consumer demand from sibling #881/#882/#888, checkpoint/shutdown-settlement evidence, and an explicit comparative promotion decision. If the move needs vulture/reachability authorization, the grant must land first in a separate change; then wire a declared entry point and prove ratchet compliance. No move, grant, or promotion is authorized here. |
| #892 **INCUBATE** ([source](../testing/conformance-suite-evidence.md#disposition-incubate)) | M1 capability/invocation and durable-approval maintainers with conformance/CI maintainers; accountable maintainer @BlakeMatthews-dev. Keep `packages/maistro-core/tests/conformance/` and its contract/leg split and teeth. First route and resolve F3/F6 and decide F2/F5 error mapping with canonical owners; retire strict xfails only on proven repairs (F1/F4 already recorded retired). Fold subsumed per-implementation bodies into that matrix without losing backend-specific locking/DDL coverage; run its PostgreSQL column in CI with a real service and `MAISTRO_REQUIRE_PG_LEGS`; extend the split to another multi-implementation protocol. Existing Workshop reuse alone does not satisfy all these prerequisites. |

Reconciliation: #892's conditions paragraph groups F2/F5 under durable
approval, but its detailed finding assigns **F2 to capability/invocation**
(duplicate `invocation_id`) and **F5 to durable approval** (duplicate
`request_id`). This transfer follows those actual domain boundaries, not a
new error-mapping decision. Neither proposal is a filed implementation issue
or an assertion that prerequisite repairs/CI coverage are complete.

### Executed transfer acceptance evidence

Validated against `a2d6ae9cb11ac42732b809d9faa7c58a61f70ec9` plus this
documentation-only change (local pytest elapsed times, not CI estimates):

- `uv sync --locked --extra dev` succeeded.
- `uv run pytest formal/models/test_invocation_effect_idempotency.py -x -q`
  → **3 passed**, 4.96 s; this drives the real Invocation service.
- `uv run pytest packages/maistro-server/tests/api/test_stateful_workflow_api.py
  -x -q` → **2 passed**, 10.89 s; production ASGI routers and canonical spine,
  not a response stub. These runs revalidate the bounded graduated evidence,
  not the historical mutant-yield measurements.
- `uv run pytest packages/maistro-core/tests/conformance
  packages/maistro-core/tests/failpoints -x -q` → **143 passed, 54 skipped,
  2 xfailed**, 3.61 s. Skipped real-backend legs are **not evidence** of the
  #892 promotion prerequisite; the strict findings were not removed.
- Grep audit of all 11 `packages/*/src` trees: **zero references** to imports
  from `formal`, `formal/models/` or `formal/fixtures/` paths, the 54 formal
  Python files' module stems (excluding `__init__`/`conftest`), all 26
  `packages/*/tests/**/*_research.py` stems, the named M8 matrix/API workflow
  modules, or imports of failpoint/conformance test packages. Reproduce with
  `rg -n --glob '*.py' <pattern> packages/*/src`, where `<pattern>` is the
  alternation of those module stems, `\b(from\s+formal(\.|\s)|import\s+formal\b)`,
  `formal/(models|fixtures)/`, and
  `\b(from|import)\s+[\w.]*(tests\.(failpoints|conformance))\b`.
  Exit 1 means no matches. Broad prose-word matches for “formal” and a
  whitelist comment were inspected, not mistaken for imports. This is static
  import/reference evidence, not a proof about arbitrary computed imports.
- `uv run ruff check .` and `uv run ruff format --check .` passed (5068
  formatted files); existing invalid-`noqa` warnings were not changed.
  `uv run python scripts/check-doc-links.py` scanned 903 Markdown files with
  zero broken relative links. `git diff --check` passed.
- `uv run python scripts/check-formal-oracle-independence.py --base
  a2d6ae9cb11ac42732b809d9faa7c58a61f70ec9` and `uv run python
  scripts/check-retired-guidance.py` passed; no oracle or retired-guidance
  policy was changed.

The only change is this note: no product code, tests, gate, grant or quality
ledger changed; no test inventory delta is needed. Both transfers name an
owner, an explicitly pending implementation ticket and the existing standing
suite; both proposals preserve their INCUBATE disposition and prerequisites.
Accepted ADR-081226-6b46, ADR-081226-a66b and ADR-081426-1f7c retain
`Goal -> Graph -> Run -> NodeRun -> Attempt` and the canonical Invocation
boundary. ADR-083126-5e62 keeps research evidence out of the trusted-judge
seat. **No M8-A artifact is imported as production execution or authorization
authority** in the audited source trees; passing randomized tests is not
mathematical proof. Remaining all-leaf synthesis and implementation filing
are not declared complete by #2972.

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
| Defects, false positives, CI cost, complexity, maintenance | Snapshot defect, red/green cases and suite costs above. Per-leaf measurement completeness **UNVERIFIED**. |
| Additional failure class | Helper/table enforcement mismatch and evidence mutation documented; neither is a proof of distributed execution semantics. |
| Terminal disposition per leaf | Precursor remains INCUBATE; other leaves' dispositions and their supporting evidence **UNVERIFIED** in this round. |
| Route live defects to M0–M7 owner | No live product defect established here; research-only snapshot defect repaired in #880. No GitHub mutations. |
| Ranked matrix across eight criteria when leaves complete | Scorer exercises all eight axes; population is six historical baseline rows plus one precursor, **not** a completed all-leaf comparative output. |

Accepted ADRs `ADR-081226-a66b` and `ADR-081426-1f7c` retain canonical domain
lifecycle ownership; `ADR-083126-5e62` separates evidence from the trusted
judge. Reconciliation: M8 scores and dispositions are advisory only, never
execution, authorization, event or quality-gate authority. A shared-table
model is not called independent, and randomized passing runs are not proofs.
The epic still needs a separately validated, current all-leaf synthesis;
this repair is a partial handoff, not integration approval or issue closure.

## Findings→owner routing ledger (slice #2971, `m8a-finding-owner-routing`)

Records completion of the epic's common experiment contract item 7 and initiative #879 guardrail 4 as a
*record*: every live finding M8-A surfaced has a named canonical owner, an explicit status,
and a marker-retirement condition. Filing or reopening the owning issues is a human GitHub
action — this ledger records the requirement and mutates no GitHub state (dispatch contract;
no `Closes` claims). Routed at base `a2d6ae9cb11`; every "live at this head" claim below was
re-verified empirically at that head, not carried forward from the source notes.

Dependency reconciliation: slice 1 (`m8a-leaf-evidence-ledger`) owns the all-leaf evidence
ledger; the findings routed here are enumerated from the leaf records that exist at this head
(`docs/research/88*.md`, `docs/research/89*.md`, `docs/testing/conformance-suite-evidence.md`),
so this lane does not wait on slice 1 and does not duplicate its acceptance.

| Finding | Source record | Canonical owner (milestone/initiative, issue ref) | Status at this head | Marker/filing retirement condition |
| --- | --- | --- | --- | --- |
| #892 F3 — in-memory `claim` returns live priors instead of refusing (`UnsafeEffectRetry`) | `test_invocation_store_conformance.py:39-52` non-strict xfail; `conformance-suite-evidence.md:109-116` | capability/invocation maintenance — M1 Invocation seam (upstream repair precedent: M1-B2 #1326). **Not yet filed**; filing required | open with owner (service-masked; single-process leniency possibly deliberate) | Either the repair lands (marker is non-strict; flip to XPASS then delete the marker) or the owner ratifies the in-memory leniency as deliberate leg contract in `conformance-suite-evidence.md`, at which point the marker is retired with the ratification recorded |
| #892 F6 — in-memory `list_effect` drops the `(created_at, invocation_id)` tiebreak | `test_invocation_store_conformance.py:54-67` strict xfail; `conformance-suite-evidence.md:132-139` | capability/invocation maintenance — M1 (precedent #1326). **Not yet filed**; filing required | open with owner (strict xfail: repair flips to XPASS and fails the suite until retired) | Repair `InMemoryInvocationStore.list_effect` to `ORDER BY (created_at, invocation_id)`; XPASS retirement, the suite retiring its own finding as designed |
| #892 F2 — duplicate-`invocation_id` error mapping diverges (reference `ValueError` vs durable `UnsafeEffectRetry`) | `conformance-suite-evidence.md:140-143` | capability/invocation maintenance — M1. **Not yet filed**; filing required (it is a canonical error-mapping *decision*, not a repair) | open with owner (suite pins only the portable refusal property) | Owner ratifies the canonical type and records it in `conformance-suite-evidence.md`; the portable pin stays, any type change becomes a reviewed contract change |
| #892 F5 — durable approval stores leak driver errors (`sqlite3.IntegrityError`, `asyncpg.UniqueViolationError`) on duplicate `request_id` | `conformance-suite-evidence.md:144-150` | durable-approval maintenance (owner identity per the evidence record; milestone not named by the source — filing requirement includes naming it). **Not yet filed**; filing required | open with owner | Durable twins translate primary-key collisions into domain errors (matching the effect-identity mapping), or the owner ratifies the leak as contract in the evidence record |
| #892 F1/F4 — PostgreSQL terminal dedup; SQLite Run-scoped claim (retired exemplars) | `test_invocation_store_conformance.py:25-38` comments; `conformance-suite-evidence.md:85-131` | capability/invocation maintenance — M1-B2 | **repaired upstream and retired** at the M1-B2 merge (#1326, MERGED); retirement re-verified against a real PostgreSQL 18 server per the evidence record | None — recorded as the disposition loop working end to end |
| #890 — paid-overage dominance invariant unenforced for negative overage rates: `compute_effective_cost` returns `OVER_QUOTA_FLOOR + avg_rate` with no rate validation | `890-crosshair-symbolic-execution-pure-invariants.md:115,255-258` | router/scarcity owner (M0–M7 routing surface; no filed issue). **Not yet filed**; filing required | open with owner — **live at this head**: `ProviderConfig` (`maistro/types/model.py:61`) validates nothing; repro `compute_effective_cost(1.0, ProviderConfig(overage_cost_per_1k_input=-9.0, overage_cost_per_1k_output=2.0))` = −1.057 < `OVER_QUOTA_FLOOR` 2.443 (`router/scarcity.py:52,77`), i.e. a paying provider outranks every free in-budget provider | Production validation (or model-level constraint) rejects negative overage rates; a pinned test asserts the paid-overage floor holds for every accepted config |
| #890 — `/30.0` daily-budget rate unpinned | `890-crosshair-symbolic-execution-pure-invariants.md:255-258` (quota owner, #1205) | quota owner — M6, #1205 (CLOSED) | **research-only / already pinned** — superseded by the note's own corrected E3 battery (`:224-233`): `formal` I21 + `tests/quota` catch the `/30.0 → /31.0` mutant; pins exist at this head (`tests/quota/test_tracker.py:41`, `formal/models/test_billing_cycle.py:77`) | None on the suite side; if the quota owner reopens #1205 for docstring/formula drift, this row converts to a normal owner row |
| #896 — deeply nested JSON (`[[[…`, 20 000 deep) escapes `_parse_document` as `RecursionError`; a third outcome the fail-closed manifest contract does not admit | `896-coverage-guided-fuzzing-parser-surfaces.md:110-118` | extensions-manifest surface — M9-B2 (#953, CLOSED — closure did not cover this outcome). **Not yet filed**; filing required against the M9-B2 owner | open with owner — **live at this head**: `_parse_document` (`extensions/manifest.py:235`) catches only `(UnicodeDecodeError, json.JSONDecodeError)`; repro `json.loads` on a 20 000-deep array raises `RecursionError` | `_parse_document` converts the escape into the documented rejection (`ValueError`), or the fail-closed contract is extended to admit+handle deep recursion explicitly; parser test pins the deep-array input |
| #896 — GitAgent `import_gitagent` escapes its documented `ValueError` rejection type: container corruption as `zipfile.BadZipFile`, unsupported compression/flag bytes as `NotImplementedError` | `896-coverage-guided-fuzzing-parser-surfaces.md:127-138` | agent store GitAgent import/export surface (no filed issue). **Not yet filed**; filing required | open with owner — **live at this head**: `agents/store.py:198` opens `zipfile.ZipFile` without translating errors; repro garbage bytes → `zipfile.BadZipFile`; unsupported compression method 99 → `NotImplementedError` | `import_gitagent` translates container-level corruption into the documented `ValueError`; unit pins for both escape classes |
| #894 — deny-all fallback, fail-safe capability default, and grant liveness unpinned in the trust-boundary zone | `894-critical-zone-mutation-strategy.md:114-150,218-225` | security test hardening on `packages/maistro-core` (trust-boundary zone owner) | **repaired upstream and retired** — verified at this head by killing the hand-verified survivors against the current suite: deny-all flip (`trust_boundary.py:116`) → 1 failed; `can_execute` default flip (`:42`) → 1 failed; TTL sign flip (`:148`) → 4 failed, all via `tests/security/test_trust_boundary.py` (20 passed on the clean tree) | None on the suite side; the critical-zone policy itself is slice-independent and remains INCUBATE |
| #882 — single-layer-M2 defense-in-depth coverage gap: retry blocking is load-bearing across two guard layers but unverifiable one layer at a time | `882-invocation-effect-idempotency-stateful-testing.md:94-100,156` | canonical Invocation owner — M1. **Not yet filed**; filing required | open with owner (WATCH-class hardening, not a live defect: no wrong behavior observed) | A pin (model rule or unit test) makes removal of one layer's UNKNOWN handling fail loudly; filed against the Invocation owner with the model path (`formal/models/test_invocation_effect_idempotency.py`) as the evidence surface |
| #889 — router selection tie-break inside the rounding window is insertion-order sensitive (`_fallback` first-max) | `889-metamorphic-testing.md:151-160,207` | router owner (no filed issue). **Not yet filed** as an owner decision item; filing required if the owner wants the change | research-only WATCH note — explicitly *not live defects*: documented consequence of `round(score, 4)` + stable sort, pinned by `tests/research/test_m8a9_metamorphic_research.py` | The router owner records a decision: adopt the total order on `(score, model_id)` (one-line product change this leaf deliberately does not make) or ratify the current documented behavior; the WATCH note retires with that decision |
| #889 — working-memory projection coherence (raw-store write does not update a hot projection) | `889-metamorphic-testing.md:161-163` | working-memory owner (informational only) | research-only — the source record requests no change (`dispose`/re-hydration is the documented boundary) | None; converts to an owner row only if a "write via store, read via manager" caller appears |
| #890 — in-budget scarcity contract omitted `billing_cycle ∈ SUPPORTED_BILLING_CYCLES` from its precondition | `890-crosshair-symbolic-execution-pure-invariants.md:110-113` | research contract owner (this leaf's own artifact, not production) | research-only — production raises `UnknownBillingCycleError` correctly; the gap was in the research contract, repaired in the leaf | None; kept so the ledger shows why this counterexample is not a production finding |

Verification at the routing head (no tree changes beyond this ledger and the marker citations):

- `uv run pytest packages/maistro-core/tests/conformance -q` → **120 passed, 54 skipped, 2 xfailed**; `-rx` shows both xfails are exactly the #892 F3/F6 markers. The count growth versus the decomposition-base figure (`60 passed, 25 skipped, 2 xfailed`, recorded at `e9457ee8da`) is the Workshop composition suite adoption recorded in `conformance-suite-evidence.md:217+` (89 additional nodes under `test_workshop_conformance.py`), not a change by this slice.
- `uv run pytest packages/maistro-core/tests/failpoints -q` → **23 passed** (failpoint matrix green).
- Negative-overage repro, manifest `RecursionError` repro, and GitAgent `BadZipFile`/`NotImplementedError` repros: executed at this head (commands recorded in the lane evidence; results quoted in the table above).
- #894 mutant kills: executed by overlaying the three hand-verified survivors onto `security/trust_boundary.py` and running `tests/security/test_trust_boundary.py` (results quoted above; clean tree restored and verified).

No production semantics, gate, xfail strictness, skip, or `quality/*.json` ledger is changed by
this slice: the code-side delta is owner citations beside the two open markers, and the suite
retires its own findings only when the named owners' repairs land.
