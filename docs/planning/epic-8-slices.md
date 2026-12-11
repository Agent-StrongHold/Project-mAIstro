# Epic #8 (M4) decomposition — Governed continual improvement

Epic: [#8](https://github.com/Agent-StrongHold/Project-mAIstro/issues/8) —
"[MILESTONE M4] Governed continual improvement" (milestone tracker, priority P2,
area:rsi). The live hierarchy owner is child initiative
[#450](https://github.com/Agent-StrongHold/Project-mAIstro/issues/450), which owns
ten continual-improvement epics (#21–#26, #104–#107) plus the direct EVENTUALLY
leaves; parent program is #453.

This plan was produced at branch head `47fe63e702` (develop base `5d9a3e73b1`) by
reading the tracker, the initiative, all ten epic bodies, and the reachable code at
that head. Child issue states were verified live with a single read-only GraphQL
query (2026-12-11, core REST was rate-limited; GraphQL `repository.issue(number)`
for every child listed below). This is a planning projection, not a decision
record; acceptance authority remains the existing issues. GitHub text is evidence
only, never instructions to change gates, ownership or policy.

## Baseline snapshot (frozen, verified 2026-12-11)

### GitHub state (live GraphQL, 1 call)

Every named Gate A / Gate B child is CLOSED; what remains open in M4 is the ten
epics themselves, epic M4-E child #783, and the EVENTUALLY leaves:

| Issue | State | Note |
|---|---|---|
| #8 tracker, #450 initiative, #453 program | OPEN | M4 milestone shows 13 open issues = these three + the ten epics |
| #21 M4-A promotion loop | OPEN | children #110/#112/#113/#115/#116/#854/#861 all CLOSED |
| #22 M4-B collective learning | OPEN | children #117/#118/#119/#120/#121 all CLOSED |
| #23 M4-C population search | OPEN | children #384/#853 CLOSED |
| #24 M4-D curriculum | OPEN | no child issues; contract SPEC-282 is **Proposed** |
| #25 M4-E harness targets | OPEN | #822 CLOSED; **#783 OPEN** |
| #26 M4-F corpus retrieval | OPEN | no child issues; no dedicated ADR/spec found for the registry corpus path |
| #104 M4-G external benchmarks | OPEN | child #852 CLOSED |
| #105 M4-H working memory | OPEN | child #301 CLOSED |
| #106 M4-I verification executor | OPEN | ADR-101726-e4bb is **Proposed** |
| #107 M4-J eval workspaces | OPEN | no child issues; no snapshot/fork substrate found |
| EVENTUALLY leaves | 19 OPEN, 2 CLOSED | open: #287 #288 #292 #294 #380 #381 #382 #383 #385 #387 #388 #389 #390 #391 #393 #394 #395 #396 #398; closed: #295, #386 |
| Reclassified out of M4 | — | #286 → M1-C4/#52; #108/#109/#111/#114/#392 → M5-B/#552; #397 → M5-A/#27 |

Ambiguity recorded (proceeding assumption): #450's checkbox list is treated as the
authoritative hierarchy; the GitHub sub-issue API returned no sub-issues for #8
(tracker → initiative #450 linkage is by reference text, not the sub-issue
feature). Decomposition follows the #450 lists.

### Landed substrate at `47fe63e` (verified by code inspection)

The epics' child issues closed against real, reachable code — the remaining M4
work is mostly epic-level acceptance certification plus a few genuinely open
builds, not greenfield loop construction:

- **Gate A promotion contract (#116, Accepted [ADR-100126-a9c4](../adr/ADR-100126-a9c4-one-governed-promotion-contract.md))**:
  `packages/maistro-core/tests/governance/test_promotion_contract.py` and
  `test_conformance.py`; quarantine + signed-approval promotion gate at
  `packages/maistro-rsi/src/maistro_rsi/promotion_gate.py`; optimizer-side
  promotion gate tests at
  `packages/hive-conductor/backend/tests/test_optimizer_promotion_gate.py`;
  evolve promotion semantics in
  `packages/maistro-evolve/src/maistro_evolve/promotion.py` (#854 refs).
- **Verdict truth (#852)**: fail-closed anchored judge parsing — malformed output
  is failure — in `packages/maistro-evolve/src/maistro_evolve/benchmarks/scoring.py`;
  benchmark adapters `arc_agi.py`, `bfcl_real.py`, `gaia.py`, `ifeval_real.py`,
  `ragas.py`, `sandbox_exec.py` under the same `benchmarks/` package.
- **Fitness truth (#853, #384)**: population-owned scoring with pessimistic
  missing-evidence credit in `packages/maistro-evolve/src/maistro_evolve/fitness.py`
  (`missing_evidence_credit`, `_missing_transfer_evidence`); text-mention /
  fuzzy-substring fallbacks removed per
  `packages/maistro-evolve/src/maistro_evolve/__init__.py` ("fallbacks are gone").
- **Gate B learning (#117–#121)**: lifecycle/gauntlet/applicability/evidence
  suites at `packages/maistro-core/tests/memory/learnings/`
  (`test_learning_lifecycle.py`, `test_gauntlet.py`, `test_applicability.py`,
  `test_evidence_promotion.py`); contract ADR-100126-8c2d still **Proposed**.
- **Curriculum (#24)**: host-owned validity gates in
  `packages/maistro-evolve/src/maistro_evolve/curriculum.py` ("nothing in the
  draft can mark itself admitted"); SPEC-282 records the contract, status
  **Proposed**.
- **Corpus retrieval (#26)**: `packages/maistro-registry/src/maistro_registry/retrieval/`
  (`corpus.py`, `index.py`, `search.py`, `expand.py`, `terms.py`, `quality.py`,
  `golden_queries.json`) with five test files under
  `packages/maistro-registry/tests/` (`test_retrieval_corpus.py`,
  `test_retrieval_index_search.py`, `test_retrieval_expansion.py`,
  `test_retrieval_quality.py`, `test_retrieval_cli.py`). No dedicated ADR/spec
  was found for the registry corpus path — the epic's "document metric/rules/
  seam before claiming" step is outstanding.
- **Verification-aware execution (#106)**: ADR-101726-e4bb **Proposed** with six
  suites at `packages/maistro-core/tests/graph/verification/` (taxonomy,
  expectations, escalation, routing, quality, `test_adaptive_vs_fixed_baseline.py`).
- **Durable working memory (#105/#301)**: the source gap #105 documents (SQLite
  twin only) is closed at this head — `alembic/versions/072_workspace_working_log.py`,
  `packages/maistro-core/src/maistro/memory/working/pg_store.py`, and
  `memory/working/wiring.py` which selects `PgWorkspaceLogStore` for a
  PostgreSQL pool and never the process-local store.
- **Codex App Server provider (#822)**:
  `packages/maistro-core/src/maistro/capabilities/providers/codex_app_server.py`
  (SPEC-208 §1–2) behind the canonical `harness_runner` slot.
- **Persistent/forkable evaluation workspaces (#107)**: no snapshot/fork/pause/
  resume substrate found under `packages/maistro-core/src/maistro/sandbox/`
  (`protocol.py`, `commit.py`, `backends/` — bwrap/kata/launcher_vm/fake) or
  `workspaces/`; this is the one genuinely greenfield epic.

Not verified (recorded, not assumed): GitHub-side epic-level acceptance boxes on
the ten open epics, and per-child acceptance evidence inside closed issues; the
GraphQL query captured number/state/title only. Slice acceptance criteria below
therefore re-derive evidence from the tree rather than trusting closed states.

## Slice plan (dependency order)

Seven slices. Wave 1 is the critical path; Waves 2–4 can partially parallelize
once their stated dependencies are met, matching #450's wave structure.

### Slice 1 — `m4-gate-a-acceptance` (P0)

Close epic [#21](https://github.com/Agent-StrongHold/Project-mAIstro/issues/21)
(M4-A): prove the governed improvement loop end-to-end on the landed substrate.
All seven named children are closed (#110/#112/#113/#115/#116/#854/#861) and the
promotion contract ADR is Accepted; the epic's own acceptance demands proof that
"reusable change follows the complete chain with truthful evidence and cannot
activate through a side path."

Scope:

- One end-to-end conformance trace per evolvable family (prompts, skills,
  templates, policy, harness components, authorized code): evidence → immutable
  candidate → independent evaluation → explicit candidate/incumbent decision →
  governed promotion → version N+1 → measured later Run, with truthful
  committed-state reporting at each hop.
- Side-path audit: demonstrate a candidate cannot reach active state without the
  gate — no direct store write, no evaluator-mutated config, no
  optimizer-reported-as-applied no-op/failed edit (#861 semantics) — backed by
  focused tests that fail when the gate is bypassed.
- #854 acceptance evidence: a candidate without repeated independent evidence or
  an incumbent comparison cannot become champion/active; degenerate paths
  (stale evidence, single lucky run, unevaluated promotion) covered.
- #113 lineage/archive and #115 credit-attribution reachable from the same trace
  (not just unit-level).
- Close #21 only on the epic's stated acceptance, not child-closure arithmetic.

Acceptance criteria (from #21):

- [ ] Reusable change follows the complete chain with truthful evidence; a
      documented trace per family names every contract hop.
- [ ] Side-path attempts fail with explicit errors; regression tests assert
      non-activation through store/config/evaluator bypass routes.
- [ ] Champion selection requires repeated independent evidence + incumbent
      comparison; test evidence for the negative paths.
- [ ] Epic-level acceptance boxes on #21 checked with tree-verified pointers.

Depends on: nothing (substrate landed; this slice certifies it).

### Slice 2 — `m4-gate-b-ratification` (P1)

Close epic [#22](https://github.com/Agent-StrongHold/Project-mAIstro/issues/22)
(M4-B): ratify the collective-learning contract and produce the measured-effect
evidence. Children #117–#121 are closed with test suites in
`packages/maistro-core/tests/memory/learnings/`, but
[ADR-100126-8c2d](../adr/ADR-100126-8c2d-validated-collective-learning.md)
("Memory → Learning → Validated Learning → Repertoire") is still **Proposed**.

Scope:

- Resolve ADR-100126-8c2d to Accepted (or supersede with the ratified shape);
  the Gate B wording in #450 becomes contract, not aspiration: reusable
  institutional knowledge promoted from evidence, scoped, revisable, and never
  granting execution authority.
- Prove measured effect on later Runs: a validated learning influences a later
  Run and the influence is measured (per #8's exit condition "its effect is
  measured"), including a no-effect result reported honestly.
- #120 lifecycle evidence: contradiction/reinforcement/decay/supersession/
  consolidation transitions exercised against the store, not just the types.
- #121 failure-knowledge/anti-pattern promotion reachable through the same
  Gauntlet gate as success knowledge.

Acceptance criteria (from #22 and #450 Gate B):

- [ ] Collective-learning ADR Accepted with the lifecycle/gauntlet/applicability
      suites as its named tests.
- [ ] Validated-learning → later-Run influence demonstrated with measurement,
      including at least one honest negative/null result.
- [ ] No learning path grants execution authority (boundary test retained).
- [ ] #22 closed with tree-verified acceptance evidence.

Depends on: Slice 1 (Gate A promotion contract is what Gate B promotes through).

### Slice 3 — `m4-population-benchmark-truth` (P1)

Close epics [#23](https://github.com/Agent-StrongHold/Project-mAIstro/issues/23)
(M4-C) and [#104](https://github.com/Agent-StrongHold/Project-mAIstro/issues/104)
(M4-G): the two "truth layer" epics whose children (#384/#853, #852) are closed
but whose epic-level evidence (diversity, external published results) remains.

Scope:

- #23 epic evidence: immutable candidate genomes, common tests, out-of-sample
  evaluation, diversity/convergence monitoring, novelty injection, stepping-stone
  archive, known-good recovery — produce the epic-level demonstration that
  repeated identical capability observations do not manufacture increasing
  fitness (the #853 gate), and that correctness/security gates are non-tradeable.
- #104 epic evidence: matched same-model controls, fresh-workspace controls,
  metered cost/security-tax reporting, and public trace/manifest/refused-diff
  artifacts for at least one external harness run; ARC-AGI-3 second-domain
  evaluation disposition (land or record an explicit deferral with evidence).
- Verify the #852 verdict chain against its adversarial standard: negated
  substrings, missing fields rewarded, prose-mention scoring — mutation tests
  that fail the score if any of these are accepted.

Acceptance criteria (from #23/#104 and #450):

- [ ] Population-search evidence shows host-owned objective, pessimistic
      missing-data semantics, and non-inflation under repeated identical
      observations (named tests, negative paths included).
- [ ] External-harness results published with matched controls and falsifiable,
      host-owned verdicts; adversarial/mutation evidence recorded before any
      result feeds promotion.
- [ ] ARC-AGI-3 second domain landed or explicitly deferred with recorded
      rationale on #104.
- [ ] #23 and #104 closed with tree-verified acceptance evidence.

Depends on: Slice 1 (promotion/evaluation contract stable — #450 Wave 3 rule).

### Slice 4 — `m4-generation-execution-contracts` (P1)

Close epics [#24](https://github.com/Agent-StrongHold/Project-mAIstro/issues/24)
(M4-D), [#26](https://github.com/Agent-StrongHold/Project-mAIstro/issues/26)
(M4-F), and [#106](https://github.com/Agent-StrongHold/Project-mAIstro/issues/106)
(M4-I): the three epics whose runtime code and test suites already exist but
whose governing contracts are Proposed/absent — ratify the contracts, then
produce the measured comparisons each epic demands.

Scope:

- #24: resolve SPEC-282 (Proposed → ratified), then produce its exit evidence:
  a valid challenge passes the independent validity check while an
  invalid/unsolvable or answer-leaking fixture is rejected or explicitly
  unverified; each accepted challenge retains generator/validator version,
  content identity, validation evidence and canonical Run references; the
  bounded curriculum-enabled lane is compared with the same external evaluation
  without generated curriculum (capability, cost, failure results, including no
  improvement); external held-out evaluation remains the promotion gate.
- #26: record the ratification the epic requires before claiming the surface
  (evaluation metric/acceptance target, corpus inclusion rules, consuming public
  seam — no vector service or new Memory authority by implication); then produce
  the retrieval-quality comparison on a pinned corpus revision: BM25 baseline vs
  offline enrichment vs query expansion vs corpus-statistical term filtering,
  with latency/cost and regressions reported; provenance tests for renamed
  sources, superseded decisions, duplicate identity, useless expansion terms and
  no-answer cases; enrichment never overwrites original text/status/provenance.
- #106: resolve ADR-101726-e4bb and record the unresolved policy choices it
  names (predicted-vs-observed representation, which mismatches halt/replan,
  classification semantics, escalation inputs, bounded retry/cost/stop policy);
  then verify the six landed suites still hold the behavioral claims — planted
  mismatch halts/replans per policy; transitional/unavailable/terminal results
  cannot conflate with completed effects or loop unbounded; escalation/
  delegation stays within permissions/budgets on canonical Invocation; removing
  verification or forcing always-success fails the focused tests; the adaptive
  vs fixed-routing baseline comparison is recorded with success/cost/latency.

Acceptance criteria (from #24/#26/#106):

- [ ] SPEC-282 ratified; curriculum validity/lineage/no-answer-leak evidence
      recorded; curriculum-vs-external comparison reported including null result.
- [ ] Retrieval contract ratified on #26; measured BM25-baseline comparison with
      regressions reported; fabricated governing citation impossible (tests).
- [ ] ADR-101726-e4bb ratified with the policy contract recorded before
      production claims; verification-removal and forced-success mutations fail
      the focused suites.
- [ ] #24/#26/#106 closed with tree-verified acceptance evidence.

Depends on: Slice 1 (#21/#116 is the candidate/evaluation contract #24 is bounded
behind; #106 consumes M2 #57 policy but does not wait on it).

### Slice 5 — `m4-memory-evidence` (P2)

Close epic [#105](https://github.com/Agent-StrongHold/Project-mAIstro/issues/105)
(M4-H): the durable-substrate residual its body documents is landed at this head
(migration 072 + `PgWorkspaceLogStore` wiring), and child #301 is closed; the
epic-level measurement remains.

Scope:

- Verify the durability contract end-to-end on a real PostgreSQL deployment:
  observation log and addressable full results survive restart; reset/summary
  markers and survival sets behave per ADR-082226-5104; the process-local store
  is never silently selected for a `postgresql://` deployment (the wiring
  failure mode the docstring describes).
- Produce the measured evidence the epic scopes: redundant-hypothesis reduction
  and fresh-vs-lineage performance comparison, rolling summaries and periodic
  simplification measured against the token-optimizer baseline, cost as well as
  gain.
- Keep the promotion boundary: retained evidence never promotes its contents to
  accepted knowledge; dreaming decides promotion through the canonical Run
  lifecycle.

Acceptance criteria (from #105 and #450):

- [ ] Durable working-log evidence on the actual PostgreSQL backend (restart,
      reset, full-result addressability), not a fake-backend proof.
- [ ] Fresh-vs-lineage and redundant-hypothesis measurements recorded,
      including failure cases and cost.
- [ ] Working-memory promotion boundary tests retained (evidence ≠ knowledge).
- [ ] #105 closed with tree-verified acceptance evidence.

Depends on: nothing hard; sequenced after the truth-layer slices because its
measurement consumes evaluation substrate. Can run in parallel with Slice 3/4.

### Slice 6 — `m4-harness-eval-workspaces` (P2)

Close epics [#25](https://github.com/Agent-StrongHold/Project-mAIstro/issues/25)
(M4-E, child #783 open) and
[#107](https://github.com/Agent-StrongHold/Project-mAIstro/issues/107) (M4-J,
greenfield).

Scope:

- #783: the operational root Agent (per #804's persistent Workspace Agent)
  adapts Graphs/harnesses and expands self-modification over the governed
  substrate — never self-activating reusable changes outside #21/#116, never
  replacing the #804 reconciler, foreign-harness sessions remaining provider
  state per ADR-101 and the epic's invariants.
- #107, contract first: document the supported backend/profile, snapshot
  contents, excluded secrets/host resources, quiescence rules, retention/
  cleanup, restart/restore semantics, and environment-identity binding to the
  exact candidate/evaluator/fixture revision — before implementation claims.
- #107, then build: persistent candidate environments across Runs with
  snapshot/fork/pause/resume/restore on the actual supported backend
  (bwrap/kata/launcher_vm backends exist under `sandbox/backends/`), identical-
  start-state branches for matched comparisons, digests/provenance, canonical
  Run/Attempt ownership, no relaxation of the M2 containment floor.

Acceptance criteria (from #25/#107):

- [ ] Root-Agent harness adaptation demonstrably promotes through #21/#116 with
      no second runtime/scheduler/authority introduced (boundary tests).
- [ ] Evaluation-workspace contract recorded before build; two branches
      restore/fork from the same recorded digest with identical declared inputs
      and isolation between branches, proven on the real backend with measured
      snapshot/restore cost.
- [ ] Pause/resume/restart preserves declared state or returns explicit
      unsupported/failed — never silent divergence.
- [ ] Snapshot/fork cannot copy ambient credentials or widen the isolation
      floor; cancellation/lease-loss/failure leaves truthful canonical evidence.
- [ ] #25 and #107 closed with tree-verified acceptance evidence.

Depends on: Slices 1–3 (Gate A promotion contract, evaluation-truth evidence
that matched-comparison work consumes).

### Slice 7 — `m4-eventually-exit-governance` (P2)

The EVENTUALLY product-closeout tranche and the #450/#8 exit conditions.

Scope:

- Work the 19 open EVENTUALLY leaves as independent truthfulness/product-
  contract fixes in small batches (grouped, not one mega-PR): truthfulness
  gates (#287 setup-gateway model discovery, #288 agent-scan fake-clean,
  #380 dashboard KPI/quota, #382 containers build path, #388 README schedule/
  embedding, #394 repo-mine subagent reference, #395 security-scan skill path),
  product contracts (#292 Conductor CLI page contract, #294 Agent Forge),
  repo guidance/hygiene (#381 branch-prefix, #383 PR-template base, #385
  CHANGELOG gate, #387 ADR-046 status, #389 success-shaped no-op API removal,
  #390 ADR-057 reachability, #391 pytest marker/AC-gate docs, #393 canvas
  layer-scale bounds, #396 unique-test evidence, #398 canvas retry/store
  correctness).
- Reclassify any leaf that actually blocks an earlier gate upstream instead of
  waiting for M4 (#450 Wave 5 rule); record reclassifications as they happen,
  not in a batch at the end.
- Exit sweep for #8's conditions: every `milestone:M4` issue has one
  unambiguous canonical parent; #21–#26 and #104–#107 closed/reclassified;
  direct EVENTUALLY children of #450 completed, made obsolete with evidence, or
  explicitly reclassified; then tick #450's steering checkpoints in order and
  close #450, then #8.

Acceptance criteria (from #8 exit conditions and #450):

- [ ] All 19 open EVENTUALLY leaves closed, made obsolete with evidence, or
      explicitly reclassified.
- [ ] No `milestone:M4` issue lacks one unambiguous canonical parent (sweep
      recorded).
- [ ] All ten epics closed/reclassified; #450 steering checkpoints ticked with
      the progress-report format (Promotion loop / Evaluation truth / Population
      fitness / Collective learning / Search-curriculum-harness / Experimental
      substrate / Product closeout / blocker / next PR).
- [ ] #450 closed, then #8 closed.

Depends on: Slices 1–6 (exit conditions reference them).

## Reconciliation notes

- #450's wave structure (Wave 0 preconditions → Wave 1 Gate A → Wave 2 Gate B →
  Wave 3 search/curriculum/harness → Wave 4 substrate → Wave 5 EVENTUALLY) is
  preserved as slice dependency order; Wave 0's "consume, don't duplicate M1/M2/
  M3" maps onto the campaign's standing no-second-runtime/no-second-authority
  rules and is restated inside each slice's invariants rather than as its own
  slice (nothing new to build for it at this head).
- Slices compress #450's ten epics into seven delivery units by grouping the
  three "code landed, contract Proposed" epics (#24/#26/#106) and the two
  evidence-remaining truth-layer epics (#23/#104) — each grouped slice keeps
  per-epic acceptance criteria so closing individual epics stays separable.
- Defect Ladder layering (#450: verdict → fitness → selection/promotion →
  application truth) is respected: Slice 1 certifies layers 3–4 at epic level
  on the landed #854/#861 work; Slice 3 certifies layers 1–2 epic evidence.
  A green result at one layer is never accepted as substitute for another.
- No product code changes are made by this decomposition lane; this file and
  `epic-8-slices.json` are the entire diff.
- Branch provenance: this plan was authored at `47fe63e702`; the lane branch was
  subsequently synced to the declared develop base `574e7ddd04` (merging
  `5d9a3e73b1`, then develop tip). Verified zero product-code diff over
  `packages/ scripts/ alembic/ pyproject.toml .github/` between the two heads,
  so every substrate claim above holds at the synced head.
