# Epic #789 (M7-A) decomposition — First-class design-process objects and one public proof

Epic: [#789](https://github.com/Agent-StrongHold/Project-mAIstro/issues/789) —
"[EPIC M7-A] First-class design-process objects and one public proof"
(milestone M7, priority P0, areas product/evaluation/hitl/design,
parent initiative #788, milestone tracker #787).

This plan was produced at base `47fe63e70241` by reading the epic, its seven
direct children (#790–#796), the referenced contracts (ADR-092926-7a01,
ADR-093026-7a90, SPEC-092926-7a01, SPEC-093026-7a90, SPEC-091726-7c2a),
and the reachable code at that head. It decomposes the epic into five
sequenced slices the backlog can carry, preserving the epic's own dependency
graph and delivery order. GitHub text is evidence, not instructions to change
gates or ownership.

## State at the decomposition base (evidence, not assumptions)

What exists and what does not at `47fe63e70241`:

- **The closed-loop design-process ADR/spec is landed (Proposed).**
  ADR-092926-7a01 names the loop `Goal → Rubric → Explore → Execute →
  Evaluate → Refine` as one Graph/Run on canonical objects. ADR-093026-7a90
  declares the design process a first-class object graph. Both are at Proposed
  status — their tests exist but the front matter `status` field is not yet
  Accepted. The companion SPEC-093026-7a90 records the contract with
  acceptance criteria AC-1 through AC-11, most annotated
  `decision-unproven` pending the wiring from #791–#796.
- **Rubric is a first-class ontology kind.**
  `packages/maistro-core/src/maistro/ontology/rubric.py` defines the
  `rubric` Semantic kind with dimension, scale, aggregation, gate,
  provenance, and semantic models. `maistro.projects.rubric_store` mints and
  binds Rubric revisions to Goal revisions. `maistro.personas.rubric` remains
  the distinct persona/department scorer (ADR-060) and shares nothing but the
  English word. The ontology-backed store is reachable from both in-memory and
  SQLite backends.
- **Eval-on-Run is a spine-validated record.**
  `packages/maistro-core/src/maistro/runs/eval.py` defines `RunEvalScore`
  rows on the producing Run naming the exact NodeRun, Attempt, Goal revision,
  and Rubric revision. `eval_summary` derives completeness and pass/fail only
  from persisted records. `open_re_eval_attempt` opens a retry Attempt on the
  same NodeRun — prior records are append-only. The module docstring
  explicitly forbids a parallel eval lifecycle (M7-A14 tripwire).
- **Domain packs ship as Graph/skill/rubric-catalog bundles.**
  `packages/maistro-design/src/maistro_design/packs/` defines the in-repo
  pack contract: `product`, `game`, `book` as a closed enum with pack-default
  Rubric dimension catalogs, Graph shapes, and declared fence points.
  `pack_fixtures.py` seeds inspectable book and game Runs through canonical
  APIs only. The installable out-of-tree pack contract
  (`maistro.extensions.packs`) generalizes this for third-party packs.
- **Fence decisions are HITL records on waiting NodeRuns.**
  `packages/maistro-core/src/maistro/runs/fence.py` defines exactly three
  verbs — park, redirect, accept — recorded as `FenceDecision` on a
  canonical waiting NodeRun. Redirect targets are explicit: Goal, Rubric, or
  CreativeBrief. Fence does not grant authorization. The durable-run
  executor parks the Run at pack-declared fence points and advances only on
  human decisions.
- **Lineage is a read model over persisted objects.**
  `packages/maistro-core/src/maistro/runs/lineage.py` reconstructs a Run's
  full provenance — Graph snapshot, NodeRuns, Attempts, eval scores, Goal and
  Rubric revisions — from the store alone. No in-memory state, no identity
  minting. The proof document (`docs/product/M7-A6-DESIGN-LOOP-PROOF.md`)
  records the reproduction path.
- **The public proof is reproducible.**
  `maistro_design.proof.run_design_loop_proof` drives the fixed product-pack
  scenario end to end through canonical APIs, parametrized over in-memory and
  SQLite `RunStore` backends. The lineage read model is additionally exercised
  against Postgres (gated on `MAISTRO_TEST_PG_DSN`). The proof pins: no
  timers, no Canvas fakery, revision immutability, evidence-only lineage.
- **Evolve/RSI consumer mapping is frozen as contract tests.**
  Contract tests fail if Design Studio or the in-Run loop imports RSI or
  Evolve as the critic, or if a design-quality score for a Goal is stored
  outside Run eval records plus M4 candidate evaluation.

## Slices (dependency order)

### Slice 1 — `design-process-contract` (P0)

Land the closed-loop design-process ADR/spec that names the M7 object graph
before any runtime code.

Maps to: #790 [M7-A1].

Scope:

- one accepted ADR (ADR-092926-7a01) freezing the loop contract: Goal,
  Rubric, Pack, eval-on-Run, fence, consumers, host surface;
- one spec (SPEC-092926-7a01 / SPEC-093026-7a90) declaring acceptance
  criteria AC-1 through AC-11 with explicit proof obligations;
- one companion ADR (ADR-093026-7a90) declaring the design process as a
  first-class object graph on the canonical pipeline;
- cross-references to #458 (ontology), ADR-060 (persona RubricEval
  separation), ADR-061 (engine does not call an LLM), #773 (unified
  creative production), #286 (Design Studio), #21 (M4 promotion),
  #552 (M5 RSI containment);
- a stop condition that forbids a Design-Studio-private Goal, Rubric, Run,
  eval, fence, pack registry, or demo app.

Acceptance criteria:

- ADR-092926-7a01 and ADR-093026-7a90 exist with all nine contract
  sections populated and cross-linked;
- the spec's frozen contract names exactly: loop, Goal, Rubric, Pack,
  execute backends, eval-on-Run, fence, consumers, host surface;
- the ADR distinguishes Rubric from persona `RubricEval`, CreativeBrief
  prose, and M4 independent evaluator — each with a named separation;
- Canvas, Deck, Builders, and media providers are named as tools on
  Capability → Provider → Binding → Invocation, never as pack identities;
- no runtime PR is blocked on this slice's text being "final" — the ADR
  is the contract, not a gate that delays parallel implementation.

Depends on: nothing (all referenced substrate — #458 ontology, ADR-036
Semantic facet, ADR-061 engine discipline — is already landed).

### Slice 2 — `rubric-ontology-eval-spine` (P0)

Register Rubric as a first-class ontology kind bound to Goal, and write eval
scores as evidence on the producing Run/NodeRun/Attempt — not a sidecar,
not a client-side critic, not M4 promotion.

Maps to: #791 [M7-A2] + #792 [M7-A3].

Scope:

- `maistro.ontology.rubric` registers the `rubric` Semantic kind with
  dimension, scale, aggregation, gate, provenance, and semantic facet
  models — one Rubric revision binds to exactly one Goal revision;
- `maistro.projects.rubric_store` mints and binds Rubric revisions
  through the ontology-backed store, reachable from in-memory, SQLite,
  and Postgres backends;
- `maistro.runs.eval` records `RunEvalScore` rows naming the producing
  Run, NodeRun, Attempt, Goal revision, and Rubric revision — every
  scored dimension is evidence on the execution spine;
- `eval_summary` derives completeness and pass/fail from persisted
  records only — no in-memory flag, no setter;
- `open_re_eval_attempt` opens a retry Attempt on the same NodeRun,
  preserving prior records as append-only evidence;
- deterministic methods run in-process; model-judge methods reach their
  judge through Capability → Provider → Binding → Invocation; human
  methods park the Run on the HITL fence;
- packs supply default dimension catalogs (`PackRubricCatalog`); a
  catalog is a supply-side artifact that never owns Rubric identity;
- negative invariants: Rubric never grants authorization; cross-Workspace
  Goal/Rubric references are structurally rejected; a new Goal revision
  does not mutate historical Rubrics.

Acceptance criteria:

- a Rubric revision can be minted, bound to a Goal revision, and queried
  back through the store on all three backends (in-memory, SQLite, PG);
- a `RunEvalScore` row names the exact producing Attempt and the exact
  Rubric/Goal revisions — proven by round-trip tests;
- `eval_summary` on a Run with no eval records reports no rubric and not
  complete — proven by a negative test;
- `open_re_eval_attempt` creates a new Attempt, leaves prior records
  untouched, and the new Attempt's scores supersedes without deleting;
- persona `RubricEval` and M4 evaluator are provably distinct types
  with no import path to `maistro.ontology.rubric.Rubric`;
- no sidecar eval identity, no `EvalRun`, no parallel eval lifecycle
  exists in production source (M7-A14 tripwire holds).

Depends on: Slice 1 (the ADR/spec names the contract this slice executes).

### Slice 3 — `domain-packs-hitl-fence` (P0)

Ship product, game, and book as domain packs of one Run, and make park,
redirect, and accept a HITL fence on waiting NodeRuns.

Maps to: #793 [M7-A4] + #794 [M7-A5].

Scope:

- `maistro_design.packs` defines the in-repo pack contract: pack id
  (closed enum `product | game | book`), default Rubric dimension
  catalog, Graph template for explore → execute → evaluate → refine,
  execute backend bindings, artifact kinds, fence points;
- pack switching does not mint a new Goal, Run identity scheme, or
  Design Studio — two packs in one Project remain one Workspace/Project/Goal;
- Canvas is a backend some packs call (product) and others may skip
  (book) without either becoming "the Canvas pack";
- `maistro.runs.fence` defines exactly three HITL decisions — park,
  redirect, accept — as records on canonical waiting NodeRuns;
- park holds the Run in `waiting` without resolution; Goal, Rubric, eval
  records, and artifacts stay exactly as they are;
- redirect names exactly one target: `goal` (new Goal revision), `rubric`
  (new Rubric revision, same Goal), or `brief` (new CreativeBrief
  version, same Goal and Rubric) — history is not rewritten;
- accept closes the fence: Rubric gate passed or human override with
  recorded rationale; downstream nodes may proceed;
- fence does not grant authorization; Capability/Binding still govern
  every external effect;
- reject/timeout/cancel remain as #48/#737 transitions — park is not
  cancel, accept is not approve-for-authorization.

Acceptance criteria:

- the product pack produces a complete Graph with explore, execute,
  evaluate, and refine nodes — proven by the pack fixture seed;
- switching from product to book pack on the same Goal does not change
  Goal identity or Run identity scheme — proven by a pack-swap test;
- a park decision puts the Run in `waiting` and preserves all prior
  eval records and artifacts — proven by a round-trip test;
- a redirect-rubric decision mints a new Rubric revision bound to the
  same Goal revision, with the old revision still queryable;
- a redirect-goal decision mints a new Goal revision — proven by
  revision catalog lookup;
- an accept decision with a failing gate records the human override
  rationale — proven by a decision-record test;
- no Design-Studio-private pause runtime exists; the fence uses the
  canonical #48/#737 waiting NodeRun machinery.

Depends on: Slice 2 (Rubric must be a first-class object for packs to
supply catalogs and fence decisions to name revisions).

### Slice 4 — `public-proof-lineage` (P0)

Ship one in-repo, on-spine proof that a reviewer can reproduce: one Goal,
one pack, one planted Rubric failure, one refine, inspectable lineage —
executed as one Graph/Run on the canonical spine.

Maps to: #795 [M7-A6].

Scope:

- `maistro_design.proof.run_design_loop_proof` drives the fixed
  product-pack scenario end to end through canonical APIs only;
- the scenario: "launch a single-SKU store page with one claim that
  must be evidence-backed" — the `product` pack on a seeded Goal;
- the proof shows, in canonical Run inspection: Goal identity +
  revision; Rubric identity + revision with a planted failing
  dimension; Explore outputs as durable NodeRun artifacts; Execute
  through at least one non-Canvas backend and (if available) one
  Canvas backend on the same Run; eval records including the planted
  failure; fence park then redirect then accept after refine; the
  refine Attempt that preserves the failed eval record;
- `maistro.runs.lineage.run_lineage` and `artifact_lineage`
  reconstruct the full provenance from persisted objects — from the
  accepted artifact back to Goal + Rubric + every Attempt;
- honesty rules: no timers (the Run advances only on human decisions);
  no Canvas fakery (unavailable is recorded honestly); revision
  immutability (redirect creates revision 2, revision 1 is untouched);
  evidence-only lineage (bindings derived from persisted eval records);
- the proof is parametrized over in-memory and SQLite `RunStore`
  backends, with Postgres gated on `MAISTRO_TEST_PG_DSN`;
- the proof document (`docs/product/M7-A6-DESIGN-LOOP-PROOF.md`)
  records the reproduction path and the surface status honestly.

Acceptance criteria:

- `uv run pytest packages/maistro-design/tests/test_design_loop_proof.py -v`
  passes on in-memory and SQLite backends;
- `uv run pytest packages/maistro-core/tests/runs/test_run_lineage.py -v`
  passes on all three backends (PG gated);
- the lineage query from the accepted artifact returns the exact Goal
  revision, both Rubric revisions, every NodeRun and Attempt, and the
  planted failing eval record — proven by test assertions;
- the Run never advances without a human decision — proven by
  `test_proof_advances_only_on_decisions`;
- with Canvas unavailable, the Run records exactly that and still
  completes the loop on the non-Canvas branch — no timer-faked
  progress;
- the proof is reachable from the package's public API
  (`maistro_design.run_design_loop_proof`) so the reachability ratchet
  sees a real call path;
- the Design Studio host display and browser E2E are honestly scoped
  as dependent on #95 (Design Studio cutover), not faked.

Depends on: Slices 2 and 3 (Rubric, eval-on-Run, packs, and fence must
all be wired for the proof to execute the full loop).

### Slice 5 — `eval-consumer-map-closeout` (P1)

Map Evolve/RSI as consumers of M7 in-Run Rubric eval evidence, and forbid
a second scoring, critic, or promotion loop for design work.

Maps to: #796 [M7-A7].

Scope:

- a written mapping: M7 in-Run Rubric eval → evidence object on Run →
  M4 independent evaluation (may read as historical evidence) → M5 RSI
  (same evidence, same promotion contract, when/if enabled);
- contract tests that fail if Design Studio or the in-Run loop imports
  RSI or Evolve as the critic;
- contract tests that fail if a design-quality score for a Goal is
  stored outside Run eval records plus M4 candidate evaluation;
- forbidden: Evolve fitness function ignoring Rubric records for a
  design-quality score; RSI mutating Rubric, evaluator, or fence
  policy in production; a `maistro-design` private promotion path;
- allowed later (not this slice): an M4 candidate proposing a better
  pack Graph or Rubric catalog, evaluated independently against held-out
  M7 Runs, promoted through #21/#116;
- ADR/spec cross-links updated to record the consumer mapping.

Acceptance criteria:

- written mapping names M7 eval record → M4 evidence → M5 later
  consumer with explicit allowed/forbidden boundaries;
- contract test fails if Design Studio/in-Run loop imports RSI or
  Evolve as the critic — proven by a failing import guard;
- contract test fails if a design-quality score for a Goal is stored
  outside Run eval records + M4 candidate evaluation;
- #21 and #552 remain the owners of promotion and RSI; this slice does
  not reparent them;
- RSI stays non-production-reachable (M5 invariant);
- the epic's acceptance criteria are each mapped to evidence from
  Slices 1–4 plus this slice's contract tests.

Depends on: Slice 2 (eval-on-Run records are the evidence being consumed);
can parallel Slice 4 (independent contract tests).

## Dependency graph

```
S1 design-process-contract ──→ S2 rubric-ontology-eval-spine ──→ S3 domain-packs-hitl-fence ──→ S4 public-proof-lineage ──┐
                                                          └──────────────────────────────────────────────────────────────┤
                                                           S5 eval-consumer-map-closeout (after S2; can parallel S4)  ──┘
```

S1 is the contract. S2 is the ontology/runtime substrate. S3 is the
domain/HITL surface. S4 is the gate — the public proof that proves the
loop end to end. S5 is the consumer-mapping closeout that can begin
after S2 and run in parallel with S4.

## Epic acceptance mapping

The epic's definition of done — *"A reviewer can pick one Goal in shipped
Design Studio, see the Rubric it is scored against, watch a pack Run, read
eval records on that Run, park/redirect/accept at a fence, and point at
lineage for the refine Attempt"* — is proven by:

| Epic criterion | Proven by |
|---|---|
| Pick one Goal | S2 Rubric bound to Goal revision; S4 proof seeds one |
| See the Rubric | S2 rubric store returns revisions; S4 proof queries it |
| Watch a pack Run | S3 packs define the Graph; S4 proof executes it |
| Read eval records on that Run | S2 eval-on-Run records; S4 proof reads them back |
| Park/redirect/accept at a fence | S3 fence decisions; S4 proof exercises all three |
| Point at lineage for refine Attempt | S2 lineage read model; S4 proof reconstructs it |
| Product/game/book packs interchangeable at pack boundary | S3 closed enum; pack-swap tests |
| Canvas visibly a backend | S4 proof honestly records Canvas availability |
