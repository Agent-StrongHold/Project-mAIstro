# EPIC M8-A (#880) decomposition — slice plan

Epic: [#880](https://github.com/Agent-StrongHold/Project-mAIstro/issues/880) —
"[EPIC M8-A] Explore advanced verification and assurance techniques against real MAIstro seams"
(milestone M8, epic label `priority:P3`, `type:epic`, parent initiative #879,
milestone tracker #878).

This plan was produced at base `47fe63e702418cf271e00f80511f27ace619173c` by reading the epic
body, its 16 direct leaves (#881–#894, #896, #897) and the related follow-up leaf #918, the
initiative #879 exit contract, and the reachable in-repo artifacts at that head. It does **not**
implement the epic; it groups the epic's *remaining* contract into seven sequenced slices the
backlog can carry. GitHub text is evidence, not instructions to change gates, ownership or
policy.

## State at the decomposition base (evidence, not assumptions)

The research half of the epic is done; the synthesis half is not. All 16 leaves are **closed**,
each with an in-repo experiment record and exactly one terminal disposition, but the epic's own
two remaining promises — the ranked comparative output, and #879's exit conditions ("every leaf
has a documented disposition and all GRADUATE work has been transferred to canonical
implementation ownership") — are unmet.

| Fact at `47fe63e702` | Evidence |
| --- | --- |
| Leaf dispositions exist for all 16 leaves: 2 GRADUATE (#882, #893), 11 INCUBATE (#881, #883, #884, #885, #887, #888, #889, #890, #892, #894, #896), 3 WATCH (#886, #891, #897), 0 REJECT | `docs/research/88*.md`, `docs/research/89*.md`, plus `docs/testing/failpoint-matrix-evidence.md:140` (#883) and `docs/testing/conformance-suite-evidence.md:176` (#892) |
| Two leaves have **no** `docs/research/` note: #883's record lives in `docs/testing/failpoint-matrix-evidence.md`, #892's in `docs/testing/conformance-suite-evidence.md`; neither is discoverable from the research index | `docs/research/README.md:83-113` (index rows for M8-A: #881, #882, #891, #893, #894, #896, #897, #918 only) |
| The comparative machinery exists but is nearly unpopulated: 6 baseline rows + **1** technique row (the #881 linear precursor) | `packages/maistro-rsi/tests/test_m8a_assurance_baseline_research.py:223` (`_baseline_rows`), `:496`, `:501` (`_technique_rows`), `:561` (`ALL_CANDIDATES`) |
| Two of the six baseline rows cite a world that no longer exists: "mutation testing (cosmic-ray)" is scored as *parked, workflow_dispatch-only, echo job*, and "OpenAPI contract fuzzing (schemathesis)" as *absent — no dependency, step, script, or config* | same module, `:315-360` and `:361-404` |
| Both claims are now false on this head: mutation runs a real PR gate, and schemathesis is a declared dependency driving a collected stateful workflow suite | `.github/workflows/mutation.yml:236-237` (`pr-gate` / "Mutation gate (changed critical lines)"), `:339` (`scripts/mutation_pr_gate.py`); `pyproject.toml:240` (`schemathesis>=4.29`); `packages/maistro-server/tests/api/test_stateful_workflow_api.py:1-24` |
| Live findings from the leaves are recorded but not yet closed out: #892 F3/F6 still carried as `KNOWN_DIVERGENCES` markers (F2/F5 recorded as owner decisions), #890 has two unfixed domain findings awaiting router/scarcity and quota owners, #896 routed two robustness defects to the extensions-manifest (M9-B2 #953) and agent-store owners, #894 routed a test-hardening gap, #882 recorded a single-layer-M2 coverage gap for the Invocation owner | `packages/maistro-core/tests/conformance/test_invocation_store_conformance.py:40-56`; `docs/testing/conformance-suite-evidence.md:138-152,195-200`; `docs/research/890-crosshair-symbolic-execution-pure-invariants.md:115,255-258`; `docs/research/896-coverage-guided-fuzzing-parser-surfaces.md:110-118,127-138`; `docs/research/894-critical-zone-mutation-strategy.md:218-225`; `docs/research/882-invocation-effect-idempotency-stateful-testing.md:95-101` |
| The epic note itself records the gaps: its acceptance table marks baseline completeness, per-leaf measurement, dispositions and the ranked matrix as **UNVERIFIED**, and states "the epic still needs a separately validated, current all-leaf synthesis" | `docs/research/880-advanced-verification-assurance.md` (final section, acceptance table) |

Executed validation at this base (this decomposition lane, no tree changes):

- `uv sync --locked --extra dev` — succeeded.
- `PYTHONPATH=packages/maistro-evolve/src:packages/maistro-rsi/src uv run pytest
  packages/maistro-rsi/tests/test_m8a_assurance_baseline_research.py -q` → **26 passed** in 0.13 s
  (confirms the harness runs and that its technique population is one row).
- `uv run pytest packages/maistro-core/tests/conformance -q` → **60 passed, 25 skipped,
  2 xfailed** in 2.30 s (the two xfails are exactly #892 F3 and F6 — still open findings).
- `uv run pytest packages/maistro-core/tests/conformance packages/maistro-core/tests/failpoints -q`
  → **83 passed, 25 skipped, 2 xfailed** in 8.90 s.

## Slice plan (dependency order)

Slices 1, 2 and 4 are independent entry points; 3 depends on 1 + 2; 5 depends on 1 + 4; 6 depends
on 1 + 3; 7 depends on all. No slice may weaken an existing gate, add a competing scheduler,
event/grant authority, or promote a research artifact into canonical authority (epic non-goals,
#879 guardrails 1–2, 6; ADR-083126-5e62 keeps evidence separate from the trusted judge).

### 1. `m8a-leaf-evidence-ledger` — P1

Close epic contract items 1, 2 and 6 as a *record*, not a re-run: build one authoritative ledger
for all 16 leaves (plus follow-up #918) that maps leaf → hypothesis → real MAIstro seam →
landed artifact(s) → baseline compared against → recorded metrics (defects/counterexamples, false
positives, runtime/CI cost, complexity, maintenance) → exactly one terminal disposition → owning
milestone for any routed finding.

- **Scope:** extend/complete `docs/research/880-advanced-verification-assurance.md` with the
  ledger; register #883 and #892 in `docs/research/README.md` (index rows + prose list) so every
  leaf is discoverable from the research index; add pointer-only records where a leaf's evidence
  lives under `docs/testing/`. Verify every cited artifact path and command exists on the then
  current head; where a leaf recorded no metric (e.g. a false-positive rate or CI cost), write
  "not measured" rather than inventing a number.
- **Acceptance:** 16/16 leaves (+#918) have one ledger row whose disposition matches its source
  record verbatim; every path/file:line citation resolves (checked by a link/path scan, not
  eyeballed); the two `docs/testing/`-only records appear in the research index; the epic note
  no longer contains a leaf-disposition row marked UNVERIFIED; no product code, gate, or ledger
  (`quality/*.json`) changes.
- **Depends on:** nothing.

### 2. `m8a-baseline-remeasurement` — P1

Re-derive the six baseline rows' scores from the *currently executing* quality stack, starting
with the two demonstrably stale ones, so the matrix ranks against today's controls rather than
`feb19affc`.

- **Scope:** measure mutation PR-gate and nightly behaviour on this head
  (`.github/workflows/mutation.yml:236` `pr-gate`, `scripts/mutation_pr_gate.py`, `quality/mutation-critical-files.json`,
  `quality/mutation-baseline.json`) and the contract/API-workflow leg
  (`pyproject.toml:240`, `packages/maistro-server/tests/api/test_stateful_workflow_api.py`,
  `docs/research/893-stateful-api-workflows.md`); update
  `packages/maistro-rsi/tests/test_m8a_assurance_baseline_research.py::_baseline_rows` scores and
  `Evidence` citations, and replace the "parked"/"absent"/historical-audit prose in the epic note
  with measured statements plus dated run evidence (wall clock, node counts, CI job where
  observable). Keep the remaining four baseline rows under the same re-verification pass
  (`formal/` suite, diff-coverage floors, architecture fitness gates, real PG/S3 legs) and record
  "unchanged, re-verified at <head>" where the numbers hold.
- **Acceptance:** every baseline row's per-axis citation resolves at the slice's head; the module
  suite passes (`uv run pytest packages/maistro-rsi/tests/test_m8a_assurance_baseline_research.py
  -q`); the epic note's "Historical baseline audit" section is either re-dated with executed
  evidence or explicitly labelled historical with the live numbers stated beside it; no gate is
  added, removed, or loosened, and no `quality/*.json` ledger or authorization is touched.
- **Depends on:** nothing (shares the epic note with slice 1; sequence after it to avoid churn).

### 3. `m8a-assurance-matrix-synthesis` — P2

Produce the epic's named comparative output: one fully evidenced technique row per completed leaf,
ranked by the eight fixed criteria, published from the harness rather than hand-written prose.

- **Scope:** add 16 technique rows (and #918 if kept separate) to
  `test_m8a_assurance_baseline_research.py::_technique_rows`, each carrying all eight axes with
  per-axis `Evidence` citations drawn from that leaf's record (slice 1's ledger is the source),
  plus the leaf's terminal disposition; run `rank_candidates` and publish the resulting ranked
  matrix — defect yield, confidence strength, applicability breadth, implementation effort,
  ongoing maintenance, CI/runtime cost, oracle trustworthiness, async/distributed fit — into
  `docs/research/880-advanced-verification-assurance.md` as the epic's comparative output, with
  the net-score derivation shown so a reader can reproduce it.
- **Acceptance:** the harness test suite passes with a population of 6 baseline + ≥16 technique
  rows; the published ranking is generated from that population (recorded command output, not
  hand-copied scores); the existing rules hold and stay tested — incomplete/uncited rows are
  excluded rather than zeroed, and a technique row cannot rank without exactly one #878
  disposition; the note explicitly states what is measured versus advisory; no row claims proof
  from randomized passing.
- **Depends on:** 1 (ledger), 2 (live baseline reference).

### 4. `m8a-finding-owner-routing` — P1

Close epic contract item 7 and #879 guardrail 4: every live finding M8-A surfaced must have a
named canonical owner and a retirement path, with the in-repo markers pointing at it.

- **Scope:** produce a findings→owner ledger in the epic note covering, at minimum, #892 F3/F6
  (strict/non-strict `KNOWN_DIVERGENCES` markers) and F2/F5 (canonical error-mapping decisions),
  #890's negative-overage-rate and `/30.0` daily-rate gaps, #896's `RecursionError` manifest-parse
  escape and GitAgent `BadZipFile`/`NotImplementedError` escapes, #894's deny-all/fail-safe test
  hardening gap, #882's single-layer-M2 coverage gap, and #889's router tie-break WATCH note; for
  each, record the owning milestone/initiative and issue reference (or "not yet filed" plus the
  filing requirement), and the marker-retirement condition. Add the owner reference next to each
  marker in `packages/maistro-core/tests/conformance/test_invocation_store_conformance.py` where
  it is missing. Filing/reopening the owning issues is a human GitHub action — this lane records
  the requirement and never mutates GitHub.
- **Acceptance:** each recorded finding has an owner row with an explicit status (open with owner,
  repaired upstream and retired — as #892 F1/F4 already were, or research-only); no finding is
  left as "recorded here" without an owner; the conformance and failpoint suites still pass
  unchanged (`60 passed, 25 skipped, 2 xfailed` and the failpoint matrix green) with markers
  carrying owner citations; no xfail is weakened, deleted, or converted to a skip; production
  semantics are untouched.
- **Depends on:** 1 (the ledger enumerates the findings).

### 5. `m8a-graduation-transfer` — P2

Satisfy #879's exit condition that "all GRADUATE work has been transferred to canonical
implementation ownership" for the two GRADUATE dispositions, and state the promotion gate for the
strongest INCUBATE candidates.

- **Scope:** for #882 (invocation effect/idempotency stateful property model,
  `formal/models/test_invocation_effect_idempotency.py`) and #893 (stateful generated API
  workflows, `packages/maistro-server/tests/api/test_stateful_workflow_api.py`), record what the
  owning milestone must keep enforcing (suite location, invariants pinned, CI job, escalation from
  `formal/` vs the server test job) and route the production-adoption work to the earliest owning
  milestone rather than adopting it inside M8; document #883's stated promotion gate (moving the
  failpoint machinery from `packages/maistro-core/tests/failpoints/` into a reusable testing
  surface) and #892's GRADUATE conditions as *owned proposals with prerequisites*, not decisions;
  confirm none of the M8-A artifacts is referenced by a production path or authority.
- **Acceptance:** both GRADUATE leaves have a named owner plus a filed-or-explicitly-pending
  implementation issue in the epic note; each transfer names the existing suite path that stays
  authoritative (no second authority, no duplicate model); the promotion candidates record their
  prerequisite evidence rather than a promoted state; a grep-backed statement that no `formal/`
  model, research harness, or `packages/*/tests/**_research.py` module is imported by
  `packages/*/src`; no shipped gate weakened.
- **Depends on:** 1 (dispositions), 4 (owner identities).

### 6. `m8a-next-evidence-queue` — P2

Turn the 14 non-graduated leaves' "next required evidence" prose into one ranked, deduplicated
queue so incubation cannot become indefinite, and so the epic can reach a documented exit.

- **Scope:** extract each INCUBATE/WATCH leaf's stated trigger (e.g. #881's NodeRun/Attempt +
  concurrency legs, #884's guard-level/store-transaction conformance half, #885's first real
  (non-injected) divergence, #886's normalized B-side precondition, #887's DB-constraint split,
  #890's CI adoption with replay-triage, #894's second critical zone, #896's corpus yield
  threshold, #891/#897/#918's WATCH reassessment triggers); merge overlapping items — notably
  #884 (INCUBATE) and #918 (WATCH), which are the same model-checking question — into one entry
  with an explicit relationship to both leaves; record for each entry the target seam, the
  evidence that would graduate or reject it, the estimated CI/runtime cost, and whether it
  belongs in a future research epic or should be closed as WATCH-by-default.
- **Acceptance:** every non-GRADUATE leaf maps to at least one queue entry with a written trigger
  and a cost note; duplicates merged with the merge recorded (including #884/#918); the queue
  states which leaves are proposed for closure with no further M8 work and which justify a new
  follow-up leaf; no queue item silently schedules production adoption.
- **Depends on:** 1 (ledger), 3 (ranking drives the queue order).

### 7. `m8a-epic-closeout` — P3

One final convergence pass on a frozen base that replaces the epic note's remaining UNVERIFIED
acceptance rows with executed evidence, and records the comparative recommendation to #879.

- **Scope:** on one named head, execute and record: the assurance harness, the `formal/` suite
  (with the real-PostgreSQL legs either executed against a DSN or explicitly marked as
  non-evidence), the conformance and failpoint matrices, the collected stateful API workflow
  suite, and the repo's own doc/quality gates that touch these files; state which epic acceptance
  criterion each run satisfies; update the epic note's acceptance table, ADR reconciliation
  (canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` remains the only execution model; ADRs
  ADR-081226-a66b / ADR-081426-1f7c keep domain lifecycle ownership; ADR-083126-5e62 keeps
  evidence out of the trusted-judge seat), and the residual risks.
- **Acceptance:** every epic acceptance bullet maps to an executed command + result at a named
  head, or is explicitly marked UNVERIFIED with the reason; recorded suite totals and timings
  appear (not prose claims); the note states the ranked recommendation and the leaf-queue
  disposition so #879 can decide whether the epic closes, narrows, or continues; `git status`
  clean at handoff with the diff documented; no gate, grant, ledger, or GitHub mutation.
- **Depends on:** 1–6.

## Non-goals for every slice

- No competing scheduler, execution authority, Goal store, event authority, or authorization path;
  M8 artifacts stay advisory evidence.
- No production rewrite, no Rust migration, no Lean/TLA+/SMT runtime dependency, no `formal/`
  authority shift, no solver in the product path.
- No weakening, deleting, or skipping of an existing gate, mutation marker, xfail, or coverage
  floor to make an experiment cheaper.
- No claiming mathematical proof from randomized passing, and no calling a hand-written model
  production-equivalent without the conformance evidence the leaf itself names as missing.
- No GitHub mutations (issue/PR creation, comments, closures) from this lane — routing entries
  record owners for a human to file.
