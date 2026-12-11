# EPIC M8-I (#908) decomposition — slice plan

Epic: [#908](https://github.com/Agent-StrongHold/Project-mAIstro/issues/908) —
"Explore persistent Agent self-models and learned capability awareness"
(milestone M8, priority P3, area turing, parent initiative #879).

This plan was produced by reading the epic, its research note
([`docs/research/908-persistent-agent-self-models-and-learned-capability-awareness.md`](../research/908-persistent-agent-self-models-and-learned-capability-awareness.md)),
and the reachable code at `42056cb79fdc4331c6a8be3fdf22f7b0b56a69f9`.
The frozen dispatch snapshot reports no native sub-issues; A–H below are research
families from the note, not existing child issues. This plan preserves the prior
six slice IDs and fills their coverage gaps. No product code changes.

## State at decomposition base (evidence, not assumptions)

- **No capability profile exists.** `maistro.capabilities.profile` is unresolvable
  anywhere under `packages/` (probe P8). SPEC-278 and ADR-070426-c4b2 are both
  **Proposed** — the `CapabilityProfile` schema, EMA updater, and surfacing rules
  are acceptance criteria, not shipped code.
- **The turing self-model is value types only.** `packages/maistro-turing/src/maistro_turing/self_model/`
  contains exactly `__init__.py` + `types.py` (HEXACO traits, node kinds, contributor
  origins ported from the turing sketches): no repo, no activation graph, no store.
  `maistro.integrations.turing.TuringIntegration` sends chat/trigger requests to
  an external runtime over HTTP and emits mood/writing events on the existing
  event bus; it implements no local self-model persistence. External-runtime
  persistence is outside this repository's evidence.
- **No calibration in the core.** Zero files matching "calibrat" under
  `packages/maistro-core/src/`. The adjacent machinery lives elsewhere:
  `maistro_evolve.benchmarks.calibration` calibrates benchmark judges, and the M8-E
  sibling merged its uncertainty/calibration research harness — any self-model
  confidence leaf must reuse rather than fork.
- **The evidence substrate is real and guarded.** `Outcome` accounting with per-task-class
  empirical completion rates (`packages/maistro-core/src/maistro/memory/outcomes.py`),
  Thompson-sampled per-variant specialist success learning
  (`agents/spawner/variant_selector.py`, ADR-007), the `OutcomeEvidenceGauntlet`
  producer-Run requirement (`memory/learnings/gauntlet.py`), the learnings lifecycle
  dynamics engine (reinforcement / decay / contradiction / supersession,
  `memory/learnings/lifecycle.py`, SPEC-283), the ADR-057 / SPEC-249 exposure-mode
  write-authority gate that fails closed (`memory/exposure.py`), and centralized
  promotion decision contract (`governance/promotion.py`). Per accepted
  ADR-100126-a9c4, this contract gates and records decisions; activation remains
  with the existing family stores. It is not a new execution or event authority.
- **The self-write guardrails are not landed.** ADR-070426-9f47 (autonoetic self-model
  threat model and guardrail invariants) is still **Proposed**; its audit found the
  sketch's self-write path unwired to Warden (ADR-072/073). No self-model persistence
  may land before those invariants are executed checks.
- **Epic-level disposition today: WATCH.** The eight leaf families (A–H) end
  individually in GRADUATE / INCUBATE / REJECT / WATCH, and the epic is done only
  when every leaf carries a documented disposition.

## Shared research acceptance contract

Every family A–H must record its hypothesis, canonical seam and representative
workload, baseline, predeclared success/failure threshold, reproducible command
and artifact, and one disposition: GRADUATE / INCUBATE / REJECT / WATCH.
Report all six epic dimensions: planning/delegation improvement, calibration,
stale-belief risk, poisoning risk, storage cost, and explainability. Include
CI/runtime overhead, maintenance burden, and trust-boundary implications;
justify any non-applicable metric rather than silently omitting it. Fixture-only
results validate machinery, not product benefit. Use temporally held-out Runs
and retain producer Run / NodeRun / Attempt links; missing evidence is not a
successful observation. Report negative results and reassessment triggers.

The canonical model remains `Goal -> Graph -> Run -> NodeRun -> Attempt`.
Experiments may read evidence and propose Graph choices, never schedule work,
rewrite Goal truth, grant permissions, activate themselves, or introduce a
parallel Goal store, event authority, or memory ownership rule. Research code
stays in existing test/research seams. Any production adoption, including
self-write guardrail wiring or ADR status changes, is separately routed to the
persistent-Agent/memory/governance owners, not performed by these M8 slices.
Proposed ADR-070426-9f47 and SPEC-278 are research inputs, not accepted authority.
Accepted ADR-057, ADR-013 and ADR-100126-a9c4 govern any conflicting proposal.

| Research family | Accountable slice | Required comparison |
|---|---|---|
| A — task-class capability estimates | S2 | no-profile routing |
| B — specialist/tool success learning | S2 | variant/gauntlet signals alone; tool and specialist results separate |
| C — recurring failure patterns | S2 | flat recent-failures context vs clustered modes |
| D — historical confidence calibration | S4 | uncalibrated assessment, temporally held-out outcomes |
| E — learned Graph/strategy preferences | S5 | GraphOptimizer/VariantSelector signals alone |
| F — decay/contradiction handling | S3 | existing learnings lifecycle parameters |
| G — safe write/update policy | S1 | existing exposure/ownership boundaries; absent self-write APIs excluded |
| H — Persona/Workspace separation | S3 | existing memory scope/kind vs separate identity |

S6 reconciles eight separate dispositions, even when multiple families share a
slice. A WATCH result names a concrete reassessment trigger; INCUBATE names the
missing evidence; GRADUATE identifies the production owner and ADR/spec vehicle.

## Slices (dependency order)

### Slice 1 — `self-write-guardrail-invariants` (P1)

Evaluate safe write/update policy (family G) against accepted memory boundaries
and proposed ADR-070426-9f47 invariants before any self-model persistence is
considered. This research slice does not land the absent self-write runtime.

**Scope:**

- resolve the exposure-mode question the research note names: what an
  agent-actor self-write means under ADR-057 / SPEC-249 when the writer and the
  subject are the same agent, and which mode a self-model store would use —
  recorded as a recommendation for the owning ADR review, fail-closed meanwhile;
- map G1–G18 to reachable seams and explicit exclusions: the sketch's self-write
  APIs do not exist here, so Warden wiring, budgets, and self-runtime tests must
  remain blocked owner work, not checks against invented production APIs;
- executed checks that a self-model write cannot redefine Persona (no
  `persona_hints` writes outside the user-model revision path), authorization
  (mode + actor + block tag only), Goal truth (no writes to Goals, Runs, or
  NodeRuns), or memory ownership (scope rule unchanged);
- the check set runs in CI against the shipped stores, not a parallel harness.

**Acceptance criteria:**

- a G1–G18 matrix names the executed command and production seam for each
  applicable invariant, or its absent prerequisite and owning follow-up; no
  deferred invariant is called enforced and no ADR status is advanced here;
- an agent-authored self-fact fixture written through an existing store without
  authority fails closed with `MemoryWriteDenied` / `MemoryUndeclaredModeError`,
  proven by negative tests that also assert unchanged state;
- Persona / Goal-truth / memory-ownership non-redesign pins hold under an
  attempted self-write (negative tests exist);
- family G has its own disposition and poisoning/ownership risk record; no new
  store, write API, flag, or product surface ships. Any proposed persistence
  remains blocked until its corresponding guardrails land under the owners.

**Depends on:** nothing (existing substrate only; absent self-runtime excluded).

### Slice 2 — `capability-profile-experiment` (P1)

Prototype a per-`(agent, capability, intent_class)` profile on the canonical
outcome seam and measure whether it beats the shipped baselines, covering leaf
families A (empirical capability estimates by task class) and B
(specialist/tool success-rate learning), plus C (recurring failure patterns).

**Scope:**

- build the profile strictly as research instrumentation over existing
  evidence: `Outcome` rows via `get_task_completion_rate(task_type=…)`,
  `VariantSelector` per-variant success rates, `Run.success_rate()` and
  `NodePerformanceMetrics` per-role signals — SPEC-278's schema as the
  experiment vehicle, clearly separated from shipped product code;
- run the experiment on a canonical seam/workload with the declared baseline:
  completion-rate-blind routing; metrics: delegation precision/recall at
  matched Run budget, plus cold-start starvation checks for thin task classes;
- compare specialist-level and per-tool estimates separately against variant
  and gauntlet signals; do not treat prompt-variant success as tool competence;
- for C, cluster recurring failures from scoped `Outcome` evidence (error type,
  model/tool and producer links) and available `Learning.rca_category` /
  `rca_prevention` fields. Compare next-similar-Run recurrence and planner
  decisions against `get_experience_context`'s flat recent-failures list at
  matched context/Run budgets; test sparse, contradictory, and poisoned inputs;
- each of A, B and C ends in a documented GRADUATE / INCUBATE / REJECT / WATCH with
  all six comparison dimensions (planning/delegation improvement, calibration
  quality, stale-belief risk, poisoning risk, storage cost, explainability).

**Acceptance criteria:**

- the experiment's artifacts are reproducible in-process against
  `packages/maistro-core/src` with no services required;
- A/B results report precision/recall and cold-start behavior against declared
  baselines; C separately reports recurrence rate and next-Run plan changes on
  held-out evidence. No-signal and misleading-cluster cases are retained;
- negative findings are recorded as first-class results (initiative
  guardrail 3);
- A, B and C each have a separate disposition and artifact; any GRADUATE routes
  adoption to the persistent-Agent/memory owners (SPEC-278 for profile-shaped
  work, an owner-approved vehicle for failure modes). No profile store lands.

**Depends on:** Slice 1's boundary decision and applicable checks. Evidence stays
in the existing scoped research substrate; this dependency does not authorize
new persistence or deem unimplemented G-invariants satisfied.

### Slice 3 — `self-facts-dynamics-separation` (P2)

Prove or refute that the shipped learnings dynamics engine transfers to
self-facts, and settle the ownership question, covering leaf families F
(self-model decay and contradiction handling) and H
(separating self-model facts from Persona and Workspace memory).

**Scope:**

- parameter-transfer experiment: run self-fact-shaped records through the
  existing learnings lifecycle
  (`maistro.memory.learnings.lifecycle`, SPEC-283 — reinforcement, hourly decay
  with floor and retirement, contradiction records with unresolved-pair review,
  supersession and consolidation) and measure whether institutional-knowledge
  confidence and decay parameters produce sane self-fact dynamics or need their
  own;
- ownership decision experiment: model self-facts as (a) a store with its own
  identity beside Persona / user model / learnings, or (b) a scope/kind inside
  the existing memory substrate (ADR-080 tiers) — compare on explainability,
  storage cost, and governance fit; record the choice;
- enforce the separation pins: self-facts are not a second Persona (one per
  Workspace holds), are not user-model facts (cross-user promotion refusal
  untouched), and are not org-scoped learnings surfaced in system prompts;
- leaf disposition GRADUATE / INCUBATE / REJECT / WATCH documented.

**Acceptance criteria:**

- the dynamics experiment reports concrete decay/contradiction behavior on
  self-fact fixtures against the shipped lifecycle engine — no second
  dynamics engine is proposed unless the transfer measurably fails;
- the ownership decision is recorded with an evidence-backed comparison, and
  whichever shape is chosen keeps scope filtering as the one rule compiled
  twice (`maistro.memory.scopes`, ADR-013);
- negative or WATCH findings name the concrete risk (stale-belief,
  contradiction handling) rather than a generic disclaimer.

**Depends on:** Slice 1; consumes Slice 2's evidence shape for realistic
self-fact fixtures (soft dependency — may proceed in parallel with degraded
fixture realism).

### Slice 4 — `self-model-calibration-reuse` (P2)

Calibrate the agent's own "can I do X" confidence against realized Run outcomes
by reusing the M8-E sibling harness — no second calibration harness may be forked,
covering leaf family D (confidence calibration from historical Runs).

**Scope:**

- reuse the existing M8-E research harness
  (`packages/maistro-rsi/tests/test_m8e_uncertainty_calibration_research.py`:
  ECE, Brier score, reliability curves, Beta-smoothed per-context success rates)
  as the calibration engine; extend it only with a capability-confidence input
  source, never a parallel implementation;
- the experiment: declared confidence priors per capability class scored on
  realized `Outcome`/Run evidence — does calibrated confidence reduce both
  overconfident self-execution and underconfident delegation versus
  uncalibrated self-assessment;
- fit priors only on temporally earlier outcomes and evaluate on held-out Runs
  (`m8e_temporal_split`); report ECE/Brier versus declared priors and stale-belief
  risk when outcomes drift, without training/evaluation leakage;
- leaf disposition GRADUATE / INCUBATE / REJECT / WATCH documented.

**Acceptance criteria:**

- zero new calibration modules under `packages/maistro-core/src/` — the M8-E
  harness is the engine, extended in place;
- ECE / Brier numbers on canonical-seam workloads are reported with the
  comparison baseline, and fixture-only numbers are labeled as machinery
  validation, not evidence (the M8-E note's own honesty rule);
- the leaf's disposition is written into the research note; GRADUATE routes
  to the M8-E / uncertainty owners, not to a new authority.

**Depends on:** Slice 2 (per-class empirical rates are the priors being
calibrated); independent of Slice 3.

### Slice 5 — `strategy-preference-governed` (P2)

Test whether persistent strategy preferences ("for this intent class, Graph shape B
won") improve Graph selection beyond shipped signals, without becoming an
ungoverned second promotion path, covering leaf family E (learned Graph/strategy
preferences).

**Scope:**

- prototype inactive strategy-preference candidates in the research seam.
  Reusable routing changes map to `PromotionScope.ROUTING_CONFIG` and the shared
  `maistro.governance.promotion` decision contract (ADR-100126-a9c4); activation
  remains with the owning family's sanctioned transition, not this experiment;
- baseline: `GraphOptimizer` extraction of `OptimizationSignal`s (per-role
  success rate, run count, bottleneck score) and `VariantSelector`'s
  empirical prompt-variant preference, i.e. what graph-level optimization
  already captures;
- measure whether persistent intent-class → strategy preferences beat those
  signals alone on next-Run Graph selection quality at matched budget;
- check the poisoning surface: a strategy preference is producer-tagged
  evidence (Run → NodeRun → Attempt triple) and passes the
  `OutcomeEvidenceGauntlet` producer requirement like any promoted knowledge;
- leaf disposition GRADUATE / INCUBATE / REJECT / WATCH documented.

**Acceptance criteria:**

- the experiment reports strategy-preference benefit (or its absence) against
  the GraphOptimizer/VariantSelector baseline with concrete metrics;
- inactive candidate recording is distinct from activation: negative tests show
  missing evidence, self-approval and stale bases are refused by the existing
  contract, and refused candidates cannot affect the selected Graph. A shared
  decision record alone is not evidence of production activation wiring;
- stale-preference behavior (an outdated preference losing to fresh
  optimizer signals) is characterized, not hand-waved;
- the leaf's disposition is written into the research note; GRADUATE routes
  to the governance / graph owners.

**Depends on:** Slice 1; benefits from Slice 2's per-class rates (soft
dependency, may proceed in parallel).

### Slice 6 — `epic-disposition-closeout` (P3)

**Epic exit:** every leaf family A–H ends with a documented terminal disposition,
and the epic's closeout evidence is reconciled with whatever the experiments actually found.

**Scope:**

- reconcile `docs/research/908-…` with the executed slice outcomes: each of
  the eight leaf families carries GRADUATE / INCUBATE / REJECT / WATCH with
  the artifact that proves it;
- state remaining limits truthfully: absent families that stayed unprobed,
  WATCH families with their revisit conditions, and any live defect found —
  defects against M0–M7 invariants route to the earliest owning milestone
  per initiative guardrail 4, not to M8;
- production adoption routing is explicit per GRADUATE leaf: persistent-Agent,
  memory, and governance owners; use the shared promotion decision contract and
  the owning family's activation path for reusable changes. Self-write-shaped
  adoption stays blocked until all corresponding guardrails actually land;
- the epic-level WATCH disposition is updated (confirmed, or replaced if the
  leaves collectively justify it).

**Acceptance criteria:**

- zero un-dispositioned leaves: all eight families (A–H) have a terminal
  disposition with a reproducible artifact link;
- the research note's honest-boundary text matches reachable behavior at the
  closeout head (doc-links gate passes; no stale absence claims);
- every GRADUATE names its production owner and the ADR/spec vehicle
  (e.g. SPEC-278) it routes to — adoption is never executed inside M8;
- the epic tracker's own acceptance criteria (research question answered,
  contract upheld, exit condition met) are each mapped to evidence.

**Depends on:** Slices 1–5 (it reconciles their outcomes into the epic record).

## Dependency graph

| Slice | Hard prerequisites | Soft inputs |
|---|---|---|
| S1 | none | existing boundary tests |
| S2 | S1 | none |
| S3 | S1 | S2 evidence shape |
| S4 | S2 (transitively S1) | none |
| S5 | S1 | S2 per-class rates |
| S6 | S1–S5 dispositions | none |

S3 and S5 may proceed after S1 with explicit fixture limitations while S2 runs;
S4 requires S2's priors. S6 is the sequential closeout, not production adoption.
The epic remains WATCH until S6 records per-family dispositions. Missing
self-write guardrails remain adoption blockers regardless of slice completion.

## Validation of this decomposition (not epic completion)

Rechecked at the starting head above, rather than trusting the historical probe
record. `uv sync --locked --extra dev`, `uv run ruff check .`,
`uv run ruff format --check .`, and
`uv run python scripts/check-doc-links.py` passed. The JSON has six unique
kebab-case slugs, exact `slug`/`title`/`p` keys, valid priorities, and the same
order as the Markdown slices.

The existing core suites `tests/memory/test_exposure_mode.py`,
`tests/memory/test_outcome_store.py`, `tests/memory/learnings/test_gauntlet.py`,
`tests/memory/learnings/test_lifecycle.py`, and
`tests/governance/test_promotion_contract.py` under `packages/maistro-core/`
passed together (205 tests). `packages/maistro-core/tests/memory/test_outcomes_store.py`
also passed (38 tests), including the flat failure-context baseline. The reused
M8-E harness suite under
`packages/maistro-rsi/tests/test_m8e_uncertainty_calibration_research.py` passed
(42 tests). These establish that the cited substrate and research machinery are
usable, not that a persistent self-model improves delegation. The experiments
and their eight terminal dispositions remain future work. No tests were added,
so there is no suite-inventory delta.