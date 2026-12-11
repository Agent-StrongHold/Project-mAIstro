# Epic #24: self-generated curriculum — slice plan

## Frozen scope and authority

Planning only, against `47fe63e702418cf271e00f80511f27ace619173c` and the
2026-12-11 dispatch snapshot for #24. Processed issue bodies: #24, #8, #21,
#450 and #24's comments/native relations. The native sub-issue list is empty;
these slices are proposed children, not claims that existing children closed.
#116 is referenced by the epic/shared promotion ADR; its standalone body is
not supplied in the snapshot. No GitHub refresh or mutation is required.
Prior closeout comments are historical claims, not current acceptance proof.

This plan will retain the existing experimental implementation and identify
focused follow-ups. Domain, independent validator/reference evidence,
generation/evaluation budgets and rejection/abstention policy require an
approved ADR/spec before runtime work. No benchmark, model or numeric threshold
is selected by this decomposition.

## Architecture and inspected baseline

- [ADR-088](../adr/ADR-088-maistro-evolve-experimental.md): Evolve is
  experimental; canonical execution remains authoritative.
- [Graph/Node execution](../adr/ADR-081226-69ee-graph-node-execution-model.md):
  preserve `Goal -> Graph -> Run -> NodeRun -> Attempt`; reuse runtime
  cancellation, deadlines, leases and recovery, not a curriculum scheduler.
- [Governed promotion](../adr/ADR-100126-a9c4-one-governed-promotion-contract.md):
  reuse the shared evidence/constitution/self-approval/staleness/no-op fences
  and each family's sanctioned activation; no curriculum promotion store.
- [Contained validation](../adr/ADR-082926-a6ab-candidate-validation-runs-where-the-edits-do.md):
  validation must honor configured isolation or refuse, never fall back to
  executing candidate code on the host.
- [SPEC-282](../specs/SPEC-282-self-generated-curriculum.md) is **Proposed**,
  not an approved initial-domain decision. Its helpers and tests are salvage,
  not proof of the epic's production exit conditions.

### Existing evidence and gaps (not closure evidence)

Paths below are relative to the repository root.

| Inspected seam | Reuse / gap to address |
| --- | --- |
| `packages/maistro-evolve/src/maistro_evolve/curriculum.py:126-164,217-283` | `ChallengeDraft` carries a proposer-supplied verifier and reference answer; solver receives the full draft. Separate callbacks do not enforce independent authority or prevent answer access. |
| `packages/maistro-evolve/src/maistro_evolve/curriculum.py:100-119,340-433` | Validator version hashes gate names, not implementation; checker identity is a qualified name, not a behavior/content digest. `run_refs` defaults empty and accepts arbitrary nonblank strings. Retain serialization, strengthen production evidence. |
| `packages/maistro-evolve/tests/test_curriculum.py:231,512-523` | Tests explicitly admit answer-leaking drafts and accept empty Run references; they cannot prove protected feedback or canonical execution. |
| `packages/maistro-evolve/src/maistro_evolve/harness.py:106-122` and `fitness.py:95-177` | Preserve reserved-namespace refusal and external-only scoring. These string-prefix guards alone do not prove independence or stop relabeling untrusted evidence. |
| `packages/maistro-evolve/src/maistro_evolve/lane_comparison.py:204-282` and `tests/test_lane_comparison.py:150-235` | Re-scores one genome's existing evidence; cost counts are probes/score entries, not fresh external evaluations or metered resource cost. Preserve the diagnostic zero-delta report; add a real paired experiment separately. |
| `packages/maistro-core/tests/governance/test_promotion_contract.py` and `packages/maistro-evolve/tests/test_promotion_governance.py` | Existing shared/family promotion fences are adjacent regression coverage, not proof a curriculum caller uses them. |

The existing canonical integration is
`packages/hive-conductor/backend/services/evolution_graph.py:1-10,91-102,148-160`:
Evolve domain logic is adapted to durable Graph execution and attaches actual
Run/NodeRun/Attempt context to evaluation. Its adjacent tests are
`packages/hive-conductor/backend/tests/test_evolution_canonical_graph.py`.
Extend that integration pattern; do not call the standalone curriculum batch
as a second lifecycle. `PopulationStore.promote_audited` in
`packages/maistro-evolve/src/maistro_evolve/population.py:334-424` already gates
family activation and records candidate/incumbent evidence; consume it rather
than replace it. The shared promotion ADR explicitly leaves per-family
migration as follow-up: this epic must not claim all families already use its
value-layer ledger.

No `check-*.log` files were present in the supplied job directory. Validation
for this planning change must therefore be executed locally, not inferred from
the historical closeout comment. Runtime exit criteria remain future work.

## Dependency order and release boundary

All six slices are P2 (the epic's priority), ordered as in the companion JSON.

`1 -> 2 -> 3 -> 4 -> 5 -> 6`

Slice 1 can document decisions now. Runtime slices 2–6 additionally require
#450 **M4-A Gate A** (#21/#116, including independent repeated evidence and
incumbent comparison) and the canonical execution/effect/isolation substrate.
Do not infer readiness from an issue's closed state: record reachable caller
and test evidence for these prerequisites at implementation admission.
Slices 2–5 may land incrementally behind a disabled experimental lane; no
curriculum-enabled product execution is enabled until their combined security,
evidence and promotion tests pass. M5 RSI is only an optional later consumer.

### 1. `curriculum-domain-contract` — Decide initial curriculum domain

**Scope:** Record an owner-approved ADR/spec that narrows SPEC-282 to one
initial domain, defines valid/solvable versus invalid versus unverified, and
names the independent host-controlled validator/reference source. Specify
separate proposer, solver and evaluator authority, candidate/answer visibility,
content/version identity, external holdout ownership, generation/evaluation
resource budgets and rejection/abstention behavior. Reconcile the old
answer-leakage admission text explicitly, rather than silently changing gates.

**Acceptance:**
- The decision names the domain, validator trust roots, reference evidence,
  approved budget units/limits and timeout/cancellation behavior; unresolved
  choices block runtime admission rather than acquire guessed defaults.
- A fixture matrix defines a valid task, an invalid/unsolvable task, a leaking
  task, absent reference evidence and validator unavailability. Leaking or
  unverifiable tasks are rejected or explicitly unverified, never represented
  as independently valid because the solver saw the reference answer.
- An authority/data-flow table identifies protected corpus, validator and
  feedback surfaces and maps reusable outputs to the existing #21/#116
  candidate/evaluation/promotion chain. Acceptance tests and package ownership
  are specified before implementation.

**Depends on:** no runtime work; approved decision is required by all later slices.

### 2. `independent-challenge-validation` — Enforce protected challenge validity

**Scope:** Extend `maistro_evolve.curriculum` with the approved domain's
host-owned validation path. Treat proposer verifiers/answers as untrusted
candidate data, not the validity authority. Keep a solver-visible task view
separate from protected references. Version the actual trusted validator and
configuration/content, not only gate names or Python qualified names.

**Acceptance:**
- The valid fixture passes with executed independent evidence; invalid,
  unsolvable, leaking and unsupported-domain fixtures receive the recorded
  reject/unverified dispositions from slice 1. Missing inputs, crashes and
  validator unavailability cannot admit or fabricate a score.
- Adversarial tests show a malicious verifier, forged all-pass decision,
  duplicate/partial gate outcomes and proposer-selected solver/evaluator cannot
  certify a challenge through the production admission seam.
- Changing validator behavior/configuration or challenge/reference content
  changes its pinned identity; decisions bind the exact evaluated bytes and
  trusted validator version. Candidate code executes only within the selected
  existing isolation boundary, with no host fallback.

**Depends on:** 1 and verified Gate A/substrate readiness.

### 3. `canonical-curriculum-evidence` — Execute bounded curriculum on canonical Runs

**Scope:** Adapt generation, validation and solver practice into existing
Graph nodes/durable Run execution, following the Evolve adapter. Persist
challenge/evidence artifacts through existing artifact/domain projections,
not a Goal store or execution/event authority. Use canonical budgets,
deadlines, cancellation, leases and effect publication semantics.

**Acceptance:**
- A reachable, authorized experimental entry point produces real
  `Goal -> Graph -> Run -> NodeRun -> Attempt` evidence for accepted challenges.
  Artifact reads after process reconstruction retain source/generator version,
  exact content hash, validator version, validation evidence and resolvable
  evaluation Run references. Unknown, mismatched or cross-scope references
  cannot masquerade as executed validation.
- Configured generation **and** evaluation budgets are enforced before further
  paid work; exhaustion, cancellation, timeout and containment failure are
  explicit non-success dispositions, with attempted/consumed costs retained.
- Integration tests cover retry/recovery and faulted publication without
  duplicate accepted artifacts, duplicate paid effects or false success. Reuse
  canonical idempotency/fencing; do not invent curriculum retry scheduling.
- In-process helpers can remain experimental diagnostics, but empty or
  caller-invented Run strings never qualify as production exit evidence.

**Depends on:** 2; keep lane disabled pending 4 and 5.

### 4. `curriculum-feedback-isolation` — Protect references and evaluation feedback

**Scope:** Apply the existing authorization/isolation boundaries to the new
lane. Expose only approved task/practice feedback, not held-out answers,
reference solutions, validator internals or raw sensitive exception material.
Protect both stored artifacts and indirect output/log/error paths.

**Acceptance:**
- End-to-end proposer/solver requests to read or alter the protected validator,
  external corpus, held-out answers or another scope's artifacts are denied
  through actual authorization seams, not just omitted from a prompt.
- Canary-answer and prompt-injection fixtures exercise successful, failed,
  timed-out and recovered attempts; candidate-visible responses, artifacts,
  logs and feedback contain no protected answers. Trusted audit evidence stays
  available only to its existing authorized readers.
- A leaking challenge is rejected or explicitly unverified and cannot enter
  the validated practice/evaluation pool; a safe challenge still works through
  the same entry point. Any changed validation semantics get a new version.

**Depends on:** 3; isolation policy was designed in 1 and validation split in 2.

### 5. `curriculum-governed-promotion` — Fence reusable changes behind external evidence

**Scope:** Connect curriculum-derived reusable prompt/skill/template/policy/
harness changes to immutable candidates and the existing sanctioned family
promotion path. Preserve shared protected-constituent/self-approval fences and
family policy/HITL, incumbent comparison, audit and rollback semantics.
Generated challenge validity is not promotion eligibility.

**Acceptance:**
- A curriculum-only winner, relabeled generated score, missing/stale external
  evidence, failed holdout or proposer/solver self-approval cannot activate a
  reusable change. Reserved-namespace guards remain but evidence provenance,
  not a benchmark's name alone, determines external eligibility.
- A candidate attempting to change its own validator, corpus or evidence
  interpretation is refused through the shared contract/host classification;
  independent validator changes follow their own governed classification.
- An independently evaluated, sufficiently evidenced candidate can promote
  only through the existing family transition with policy/HITL approval,
  explicit candidate/incumbent comparison, immutable audit and canonical Run
  links. Rejected candidates leave active state unchanged; audit failure and
  rollback preserve the existing family's guarantees.
- Integration tests exercise the curriculum caller through promotion, not
  only manually constructed contract values. No private champion/activation
  path or new promotion ledger/store is introduced.

**Depends on:** 4 and demonstrated Gate A integration for the chosen artifact family.

### 6. `curriculum-paired-evaluation` — Measure curriculum against external-only control

**Scope:** Run a reproducible, budget-bounded paired experiment through the
canonical lane: same baseline candidate, pinned external corpus/validator,
objective, fidelity and declared sampling/seed policy, with versus without
validated practice. Re-evaluate both resulting candidates independently; any
reusable change still uses slice 5. Preserve `compare_lanes` as a diagnostic,
not a substitute for these actual external evaluation Runs.

**Acceptance:**
- A committed report/manifest identifies exact candidates, challenge and
  validator versions, corpus/objective/fidelity, budgets, seeds, independent
  evaluation Runs and measured capability, monetary/resource cost and failure
  counts for both arms, including refusals, timeouts and aborted evaluations.
  Missing measurements are marked unavailable, never zero-cost success.
- Repeat/fresh confirmation and incumbent comparison use Gate A's approved
  policy; report improvement, regression or **no improvement** without a
  positive-gain requirement. Probe counts are labeled as probes, not billed
  cost or number of external harness executions.
- Deterministic integration tests check comparable arm configuration,
  provenance completeness and no-improvement/regression/missing-evidence paths;
  a real bounded run supplies empirical results. Unavailable model/corpus or
  isolation prerequisites block that empirical claim rather than falling
  back to mocks, proxy scores or re-scoring cached evidence.
- Better generated-task performance with unchanged/failing external holdout
  demonstrably cannot trigger promotion. Report raw protected material only
  through existing trusted evidence access, not in candidate feedback.

**Depends on:** 5; experiment protocol and limits come from 1.

## Epic exit coverage and implementation validation

| Epic #24 exit evidence | Required slices / proof |
| --- | --- |
| Valid passes; invalid/unsolvable/leaking rejected or unverified | 1–2 fixture decisions, 4 end-to-end leakage test |
| Every accepted challenge retains exact identity, versions, evidence and canonical evaluation Runs | 2–3 content binding and reconstruction tests |
| No self-verdict promotion, validator edit or held-out feedback leak | 2 authority tests, 4 access/feedback tests, 5 actual promotion caller tests |
| Curriculum versus external-only capability/cost/failure comparison, including no improvement | 6 paired independent evaluation report and degenerate-path tests |
| External held-out evaluation remains the promotion gate; #21/#116 owns reuse | 5–6 failed-holdout/curriculum-winner refusal tests |

Each implementation slice that adds tests must add its own
`docs/testing/inventory-notes/<name>.md` with an `inventory-delta:` front-matter
block. This decomposition adds no tests and changes no inventory or quality
ledger. Run package-scoped pytest (Evolve, plus Core governance or Conductor
backend when touched), full Ruff lint/format checks and the relevant unchanged
CI gates; do not weaken gates to admit this plan. Owner review/seeding is the
supervisor's action, not an issue-closure or integration approval here.
