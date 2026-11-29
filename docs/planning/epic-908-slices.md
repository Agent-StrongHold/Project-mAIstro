# EPIC M8-I (#908) decomposition — slice plan

Epic: [#908](https://github.com/Agent-StrongHold/Project-mAIstro/issues/908) —
"Explore persistent Agent self-models and learned capability awareness"
(milestone M8, priority P3, area turing, parent initiative #879).

This plan was produced at base `4d549283c66` by reading the epic, its landed
research note ([`docs/research/908-…](../research/908-persistent-agent-self-models-and-learned-capability-awareness.md),
merged via PR #1969), and the reachable code at that head. It does not
implement the epic's research; it decomposes the epic's own contract and exit
criteria — evidence-grounded self-model facts, the eight leaf families, and a
documented terminal disposition per leaf — into sequenced slices the backlog
can carry.

## State at the decomposition base (evidence, not assumptions)

Re-verified at `4d549283c66` (the research note's probes were run at
`31d891a561`; every absence still holds):

- **No capability profile exists.** `maistro.capabilities.profile` is
  unresolvable anywhere under `packages/` (verified by find/grep at this
  head). SPEC-278 and ADR-070426-c4b2 are both still **Proposed** — the
  `CapabilityProfile` schema, EMA updater, and surfacing rules are acceptance
  criteria, not shipped code.
- **The turing self-model is value types only.**
  `packages/maistro-turing/src/maistro_turing/self_model/` contains exactly
  `__init__.py` + `types.py` (HEXACO traits, node kinds, contributor origins
  ported from the turing sketches): no repo, no activation graph, no store.
  `maistro.integrations.turing` emits self-model *events* to an external
  runtime over HTTP; nothing persists them.
- **No calibration in the core.** Zero files matching "calibrat" under
  `packages/maistro-core/src/`. The adjacent machinery lives elsewhere:
  `maistro_evolve.benchmarks.calibration` calibrates benchmark judges, and
  the M8-E sibling merged its uncertainty/calibration research harness
  (`packages/maistro-rsi/tests/test_m8e_uncertainty_calibration_research.py`,
  ECE / Brier / reliability curves, Beta-smoothed per-context rates) — the
  harness any self-model confidence leaf must reuse rather than fork.
- **The evidence substrate is real and guarded.** `Outcome` accounting with
  per-task-class empirical completion rates
  (`packages/maistro-core/src/maistro/memory/outcomes.py`), Thompson-sampled
  per-variant specialist success learning
  (`agents/spawner/variant_selector.py`, ADR-007), the
  `OutcomeEvidenceGauntlet` producer-Run requirement
  (`memory/learnings/gauntlet.py`), the learnings lifecycle dynamics engine
  (reinforcement / decay / contradiction / supersession,
  `memory/learnings/lifecycle.py`, SPEC-283), the ADR-057 / SPEC-249
  exposure-mode write-authority gate that fails closed
  (`memory/exposure.py`), and centralized promotion authority
  (`governance/promotion.py`).
- **The self-write guardrails are not landed.** ADR-070426-9f47 (autonoetic
  self-model threat model and guardrail invariants) is still **Proposed**;
  its audit found the sketch's self-write path unwired to Warden (ADR-072/073).
  No self-model persistence may land before those invariants are executed
  checks.

Epic-level disposition today: WATCH — the eight leaf families (A–H in the
research note) end individually in GRADUATE / INCUBATE / REJECT / WATCH, and
the epic is done only when every leaf carries a documented disposition.

## Slices (dependency order)

### Slice 1 — `self-write-guardrail-invariants` (P1)

Make the self-write contract executable before anything persists: land
ADR-070426-9f47's guardrail invariants as executed checks at the shipped
seams.

Scope:

- resolve the exposure-mode question the research note names: what an
  agent-actor self-write means under ADR-057 / SPEC-249 when the writer and
  the subject are the same agent, and which mode a self-model store would use
  — recorded as an ADR decision, fail-closed by default;
- wire the sketch's self-write path to Warden (ADR-072/073) or exclude it
  explicitly, per the 9f47 audit findings;
- executed checks that a self-model write cannot redefine Persona (no
  `persona_hints` writes outside the user-model revision path), authorization
  (mode + actor + block tag only), Goal truth (no writes to Goals, Runs, or
  NodeRuns), or memory ownership (scope rule unchanged);
- the check set runs in CI against the shipped stores, not a parallel harness.

Acceptance criteria:

- ADR-070426-9f47 front matter moves from Proposed to a landed status with
  every G-invariant mapped to an executed check or an explicit deferral;
- a self-write attempt without declared write authority fails closed with
  the existing `MemoryWriteDenied` / undeclared-mode errors, proven by tests;
- Persona / Goal-truth / memory-ownership non-redesign pins hold under an
  attempted self-write (negative tests exist);
- no new store, flag, or product surface ships in this slice beyond the
  guardrail checks themselves.

Depends on: nothing (all substrate seams are landed).

### Slice 2 — `capability-profile-experiment` (P1)

The evidence engine for research families **A** (empirical capability
estimates by task class) and **B** (specialist/tool success-rate learning):
prototype a per-`(agent, capability, intent_class)` profile on the canonical
outcome seam and measure whether it beats the shipped baselines.

Scope:

- build the profile strictly as research instrumentation over existing
  evidence: `Outcome` rows via `get_task_completion_rate(task_type=…)`,
  `VariantSelector` per-variant success rates, `Run.success_rate()` and
  `NodePerformanceMetrics` per-role signals — SPEC-278's schema as the
  experiment vehicle, clearly separated from shipped product code;
- run the leaf experiment on a canonical seam/workload with the declared
  baseline: completion-rate-blind routing; metrics: delegation
  precision/recall at matched Run budget, plus cold-start starvation checks
  for thin task classes;
- decide whether a specialist-level success model adds signal beyond
  variant-level and gauntlet-level signals or is a second bookkeeping of the
  same evidence;
- the leaf ends in a documented GRADUATE / INCUBATE / REJECT / WATCH with all
  six comparison dimensions (planning/delegation improvement, calibration
  quality, stale-belief risk, poisoning risk, storage cost, explainability).

Acceptance criteria:

- the experiment's artifacts are reproducible in-process against
  `packages/maistro-core/src` with no services required;
- results are reported against the no-profile baseline with concrete
  precision/recall numbers, not assertions;
- negative findings are recorded as first-class results (initiative
  guardrail 3);
- the leaf's disposition is written into the research note, and any GRADUATE
  routes production adoption to SPEC-278 / the persistent-Agent and memory
  owners — it does not itself land a profile store.

Depends on: Slice 1 (guardrail invariants must be executable before any
self-model-shaped evidence persists).

### Slice 3 — `self-facts-dynamics-separation` (P2)

Research families **F** (self-model decay and contradiction handling) and
**H** (separating self-model facts from Persona and Workspace memory): prove
or refute that the shipped dynamics engine transfers to self-facts, and
settle the ownership question.

Scope:

- parameter-transfer experiment: run self-fact-shaped records through the
  existing learnings lifecycle (`maistro.memory.learnings.lifecycle`,
  SPEC-283 — reinforcement, hourly decay with floor and retirement,
  contradiction records with unresolved-pair review, supersession and
  consolidation) and measure whether institutional-knowledge confidence and
  decay parameters produce sane self-fact dynamics or need their own;
- ownership decision experiment: model self-facts as (a) a store with its own
  identity beside Persona / user model / learnings, or (b) a scope/kind
  inside the existing memory substrate (ADR-080 tiers) — compare on
  explainability, storage cost, and governance fit; record the choice;
- enforce the separation pins: self-facts are not a second Persona (one per
  Workspace holds), are not user-model facts (cross-user promotion refusal
  untouched), and are not org-scoped learnings surfaced in system prompts;
- leaf disposition GRADUATE / INCUBATE / REJECT / WATCH documented.

Acceptance criteria:

- the dynamics experiment reports concrete decay/contradiction behavior on
  self-fact fixtures against the shipped lifecycle engine — no second
  dynamics engine is proposed unless the transfer measurably fails;
- the ownership decision is recorded with an evidence-backed comparison, and
  whichever shape is chosen keeps scope filtering as the one rule compiled
  twice (`maistro.memory.scopes`, ADR-013);
- negative or WATCH findings name the concrete risk (stale-belief,
  contradiction handling) rather than a generic disclaimer.

Depends on: Slice 1; consumes Slice 2's evidence shape for realistic
self-fact fixtures (soft dependency — may proceed in parallel with degraded
fixture realism).

### Slice 4 — `self-model-calibration-reuse` (P2)

Research family **D** (confidence calibration from historical Runs): calibrate
the agent's own "can I do X" confidence against realized Run outcomes by
reusing the M8-E sibling harness — no second calibration harness may be
forked.

Scope:

- share the M8-E merged harness (`packages/maistro-rsi/tests/
  test_m8e_uncertainty_calibration_research.py`: ECE, Brier score,
  reliability curves, Beta-smoothed per-context success rates) as the
  calibration engine; extend it only with a capability-confidence input
  source, never a parallel implementation;
- the experiment: declared confidence priors per capability class scored on
  realized `Outcome`/Run evidence — does calibrated confidence reduce both
  overconfident self-execution and underconfident delegation versus
  uncalibrated self-assessment;
- report calibration quality per the epic contract (vs declared priors,
  scored on realized outcomes), plus stale-belief risk when outcomes drift;
- leaf disposition GRADUATE / INCUBATE / REJECT / WATCH documented.

Acceptance criteria:

- zero new calibration modules under `packages/maistro-core/src/` — the M8-E
  harness is the engine, extended in place;
- ECE / Brier numbers on canonical-seam workloads are reported with the
  comparison baseline, and fixture-only numbers are labeled as machinery
  validation, not evidence (the M8-E note's own honesty rule);
- the leaf's disposition is written into the research note; GRADUATE routes
  to the M8-E / uncertainty owners, not to a new authority.

Depends on: Slice 2 (per-class empirical rates are the priors being
calibrated); independent of Slice 3.

### Slice 5 — `strategy-preference-governed` (P2)

Research family **E** (learned Graph/strategy preferences): test whether
persistent strategy preferences ("for this intent class, Graph shape B won")
improve Graph selection beyond shipped signals, without becoming an
ungoverned second promotion path.

Scope:

- prototype strategy-preference records that persist across Runs only by
  riding `maistro.governance.promotion` (ADR-100126-a9c4) — a preference that
  cannot pass promotion is not a preference, it is a bypass and must fail;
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

Acceptance criteria:

- the experiment reports strategy-preference benefit (or its absence) against
  the GraphOptimizer/VariantSelector baseline with concrete metrics;
- every preference write in the prototype traverses the governed promotion
  path — proven by a negative test that an ungoverned write is refused;
- stale-preference behavior (an outdated preference losing to fresh
  optimizer signals) is characterized, not hand-waved;
- the leaf's disposition is written into the research note; GRADUATE routes
  to the governance / graph owners.

Depends on: Slice 1; benefits from Slice 2's per-class rates (soft
dependency, may proceed in parallel).

### Slice 6 — `epic-disposition-closeout` (P3)

**Epic exit**: every leaf family A–H ends with a documented terminal
disposition, and the epic's closeout evidence is reconciled with whatever the
experiments actually found.

Scope:

- reconcile `docs/research/908-…` with the executed slice outcomes: each of
  the eight leaf families carries GRADUATE / INCUBATE / REJECT / WATCH with
  the artifact that proves it;
- state remaining limits truthfully: absent families that stayed unprobed,
  WATCH families with their revisit conditions, and any live defect found —
  defects against M0–M7 invariants route to the earliest owning milestone
  per initiative guardrail 4, not to M8;
- production adoption routing is explicit per GRADUATE leaf: persistent-Agent,
  memory, and governance owners; through `maistro.governance.promotion` for
  anything promotion-shaped; only after Slice 1's guardrails for anything
  self-write-shaped;
- the epic-level WATCH disposition is updated (confirmed, or replaced if the
  leaves collectively justify it).

Acceptance criteria:

- zero un-dispositioned leaves: all eight families (A–H) have a terminal
  disposition with a reproducible artifact link;
- the research note's honest-boundary text matches reachable behavior at the
  closeout head (doc-links gate passes; no stale absence claims);
- every GRADUATE names its production owner and the ADR/spec vehicle
  (e.g. SPEC-278) it routes to — adoption is never executed inside M8;
- the epic tracker's own acceptance criteria (research question answered,
  contract upheld, exit condition met) are each mapped to evidence.

Depends on: Slices 1–5 (it reconciles their outcomes into the epic record).

## Dependency graph

```
S1 self-write-guardrail-invariants ──→ S2 capability-profile-experiment ──┬─→ S4 self-model-calibration-reuse ─┐
                                   └──→ S3 self-facts-dynamics-separation ├─→ S5 strategy-preference-governed ─┼─→ S6 epic-disposition-closeout
                                                                          └───────────────────────────────────┘
```

S1 is the hard prerequisite for everything (guardrails before persistence).
S2 unblocks S4 (calibration priors) and softly informs S3/S5; S3 and S5 are
mutually independent. S6 is the sequential closeout. The epic remains WATCH
until S6 records per-leaf dispositions.
