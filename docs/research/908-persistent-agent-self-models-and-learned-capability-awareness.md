# M8-I research plan — persistent Agent self-models and learned capability awareness

Epic: #908. Initiative: #879.

## Hypothesis

A persistent Workspace Master Agent that maintains an evidence-grounded model
of its own capabilities, failure modes, specialists, tools, and successful
strategies — held separately from Persona and from user/project memory — can
improve planning and delegation over an agent whose self-knowledge is only
implicit in its prompts. The null hypothesis the epic guards against: any
measured improvement whose mechanism requires the self-model to silently
redefine Persona, authorization, Goal truth, or memory ownership, or whose
"capabilities" are self-asserted claims that no Run evidence can check.

## The contract, operationalized (guardrails mapped to shipped seams)

The issue's contract sentence — "Self-model facts must derive from inspectable
evidence and may not silently redefine Persona, authorization, Goal truth, or
memory ownership" — is already half-built in the shipped tree:

| Contract clause | Shipped guardrail seam |
|---|---|
| Facts derive from inspectable evidence | Producer provenance (#709): `Learning`/`Outcome`/eval-workspace rows carry `run_id`/`node_run_id`/`attempt_id` from the ambient execution context; `eval_workspace` snapshots carry the same triple (`packages/maistro-core/src/maistro/eval_workspace/model.py`). The `OutcomeEvidenceGauntlet` refuses knowledge with no producer Run (`packages/maistro-core/src/maistro/memory/learnings/gauntlet.py`). |
| May not redefine Persona | Persona is the single live taste/style/purpose context for a Workspace — one per Workspace (`packages/maistro-core/src/maistro/personas/store.py`, ADR-060, ADR-081226-e626). A self-model is not a second Persona and must not write `persona_hints` without the user-model's revision path. |
| May not redefine authorization | ADR-057 / SPEC-249: every memory mutation passes `require_write_authority` at the store boundary; undeclared mode fails closed and the decision reads only mode + actor + block tag, never content (`packages/maistro-core/src/maistro/memory/exposure.py`). |
| May not redefine Goal truth | Self-model code may only read the canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` ontology (e.g. `Run.success_rate()`, `packages/maistro-core/src/maistro/graph/run.py`); nothing in a self-model may write Goals, Runs, or NodeRuns. |
| May not redefine memory ownership | Scope filtering is one rule compiled twice (`maistro.memory.scopes`, ADR-013); promotion into the user model refuses cross-user self-consent (`CrossUserPromotionError` in `maistro.memory.user_model.promotion`, SPEC-242 consent) and tombstoned lineages stay dead. |
| Safe self-writes | ADR-070426-9f47 (Proposed) is the autonoetic self-model threat model: its audit found the source design's self-write path unwired to Warden (ADR-072/073) and defines guardrail invariants that must land before any self-model persistence. |

## Canonical seams (verified against the shipped tree at head 31d891a56)

The issue's eight candidate directions, each with status **exists** /
**partial** / **absent**, its seam, and its leaf question. Every leaf ends
GRADUATE / INCUBATE / REJECT / WATCH.

- **A. Empirical capability estimates by task class — partial.**
  `InMemoryOutcomeStore.get_task_completion_rate(task_type=...)` computes an
  empirical completion rate per task class from recorded `Outcome` rows, and
  `get_experience_context` renders failures into future prompts
  (`packages/maistro-core/src/maistro/memory/outcomes.py`). What does not
  exist is a per-`(agent, capability, intent_class)` profile: SPEC-278 and
  ADR-070426-c4b2 are both Proposed, and `maistro.capabilities.profile` does
  not exist anywhere in `packages/` (probe P8). Leaf question: do per-class
  empirical rates measurably improve self-execute/delegate/decline decisions
  over the no-profile baseline, without starving cold-start task classes?
  Baseline: completion-rate-blind routing. Metric: delegation precision/recall
  at matched Run budget.
- **B. Specialist/tool success-rate learning — partial.** `VariantSelector`
  already learns per-variant success rates by Thompson sampling over scored
  spawn outcomes (ADR-007,
  `packages/maistro-core/src/maistro/agents/spawner/variant_selector.py`);
  the learnings gauntlet refuses promoted knowledge whose recorded success
  rate is below 0.6 with fewer than 3 uses; `Run.success_rate()` and
  `NodePerformanceMetrics` give per-role graph signals. No per-tool or
  per-specialist-Agent stats store exists. Leaf question: does a
  specialist-level success model beat variant-level and gauntlet-level
  signals alone on delegation quality, or is it a second bookkeeping of the
  same evidence?
- **C. Recurring failure-pattern detection — partial.** The outcome store
  renders "Recent Failure Patterns" (error type + model) and thumbs-down
  patterns into experience context; `Learning` carries
  `rca_category`/`rca_prevention` fields. Cross-Run clustering of failure
  patterns into named recurring modes is absent. Leaf question: do clustered
  failure modes (vs the flat recent-failures list) change planner behavior on
  the next similar Run?
- **D. Confidence calibration from historical Runs — executed at the
  machinery+seam level (slice #2992); real-corpus evidence still absent.**
  Zero calibration modules in `maistro-core` src (probe P8c — still true: the
  slice lands none). What exists is adjacent, not this:
  `maistro_evolve.benchmarks.calibration` calibrates benchmark judges, and
  hive-conductor's `preference_calibration` is ADR-060 Tier-2 Bradley-Terry
  preference residuals with no wired pairwise data source. The M8-E sibling
  family (#904) is the calibration engine this leaf reuses — slice #2992
  extends that shared harness in place with exactly one thing, the
  capability-confidence input source
  (`CapabilityConfidenceEvidence` + `m8e_capability_confidence_observations`
  in `packages/maistro-rsi/tests/test_m8e_uncertainty_calibration_research.py`),
  and runs the experiment on canonical-seam workloads
  (`packages/maistro-rsi/tests/test_m8i_capability_calibration_canonical_seam.py`):
  declared capability priors scored on realized `Outcome` evidence through the
  ADR-057-gated outcome store. Leaf question: does calibrated capability
  confidence reduce both overconfident self-execution and underconfident
  delegation? Measured answer on the in-process seam workload: yes — unsafe
  actions 7/30 → 1/30 and unnecessary deferrals 14/30 → 8/30 versus declared
  priors used raw, with the honest-priors control unchanged. What is still
  absent: any real agent outcome corpus scored through this machinery, so the
  leaf ends WATCH, not GRADUATE.
- **E. Learned Graph/strategy preferences — partial; executed at the
  machinery level (slice #2993), real-corpus evidence still absent.**
  `GraphOptimizer` extracts `OptimizationSignal`s (per-role success rate,
  run count, bottleneck score) from traces and proposes prompt revisions
  (`packages/maistro-core/src/maistro/graph/optimizer.py`); `VariantSelector`
  prefers prompt variants empirically. No persistent strategy-preference
  memory ("for this intent class, Graph shape B won") exists across Runs.
  Leaf question: does a strategy preference store improve Graph selection
  beyond what graph-level optimization signals already capture, and can it
  avoid becoming a second, ungoverned promotion path (it must ride
  `maistro.governance.promotion`)?

  **Executed experiment — slice #2993, `packages/maistro-core/tests/graph/`
  `test_m8i_strategy_preference_governed.py` (research instrumentation, no
  product code; machinery validation on a deterministic seeded fixture, not
  evidence about real agents).** The prototype persists intent-class →
  strategy preferences through exactly one write path: the producer Run →
  NodeRun → Attempt triple must be complete, the shipped
  `OutcomeEvidenceGauntlet` must accept the evidence (min 6 uses declared
  over the shipped floor of 3, ≥ 0.6 success rate, measured confidence), and
  the record is minted by `PromotionContract.promote` under
  `PromotionScope.ROUTING_CONFIG` — every governed fence applies (evidence,
  own-constitution, self-approval, staleness, no-op, reversal-aware
  resolution), proven by negative tests that each refusal leaves no
  preference and no ledger row. Measured at matched budget (same runs,
  exploration quota, promotion cadence) against the shipped baseline —
  optimization-cycle `OptimizationSignal`s (per-role success rate minus
  bottleneck score) plus `VariantSelector` variant learning, whose chosen
  variant genuinely shifts outcomes:

  - stationary phase: the governed arm beats the baseline on realized
    success (93 vs 91 of 144), selection accuracy against the fixture's true
    best shape (89 vs 62 of 144), and oracle regret (29.75 vs 37.69) — the
    persistent record survives the cycle boundary the baseline re-estimates
    across; the success margin is modest because the exploration quota and
    variant penalty bound it, while the accuracy margin is the real signal;
  - poisoning surface: 27 promotion attempts over a campaign → 4 promotions,
    23 refusals (13 no-op re-declarations, 10 gauntlet refusals) — the
    governed path is a gate, not a rubber stamp, and a preference that
    cannot pass promotion never becomes one;
  - stale-belief risk (drift phase: the best shape of one intent class
    flips): the preference-only arm loses even to the plain baseline (67 vs
    73 of 108) by following its outdated record; the governed arm recovers
    to 74 — fresh optimizer signals contradict the stale record (the
    per-role success rate alone masks the collapse; the bottleneck score is
    what sees it), fresh signals steer under a bounded lease, and the
    governed path re-promotes the challenger once its trailing evidence
    clears the gauntlet. The rigidity cost is real and paid, not hand-waved:
    the governed arm only matches, not beats, the baseline post-drift,
    because a stale preference starves its own challengers' evidence and the
    contradiction check needs the stale shape's samples to stay alive
    (monitored by the exploration quota); an all-time evidence view would
    have locked the stale preference in forever — the trailing application
    window is what keeps the governed path revisable;
  - six-dimension read: planning/delegation improvement — measured above;
    calibration — the gauntlet thresholds plus the declared min-6-uses
    promotion policy gate thin evidence (a 3-use promotion was observed
    steering a wrong shape and was the reason for the stricter floor);
    stale-belief risk — quantified above; poisoning risk — producer triple,
    gauntlet, contract fences, all negative-tested; storage cost — one
    promoted record per intent class (O(#intents) ledger rows, append-only);
    explainability — every live preference resolves to a `PromotionRecord`
    with evidence Run ids, named approval policy and authority, and the
    contract's reversal path.

  Leaf disposition: **INCUBATE.** The mechanism is real, governable, and
  measurably better than the shipped signals alone on fixtures, at a
  characterized stale-belief cost; but no real intent-class outcome corpus
  exists in this repository's deterministic CI, so production adoption is
  not executed here. INCUBATE conditions: (1) a real corpus of intent-class
  → shape outcomes harvested from canonical Runs through the governed path
  (never a parallel store), (2) the fresh-signal override/lease policy
  re-declared against production optimizer cadences by the governance/graph
  owners, (3) adoption lands as a `ROUTING_CONFIG`-family store behind
  `maistro.governance.promotion` (ADR-100126-a9c4) — never as a second
  promotion path. REJECT condition: a real-corpus replication that loses to
  the cycle-signal baseline at matched budget retires the prototype.
- **F. Self-model decay and contradiction handling — exists (for learnings
  and the user model; not for a self-model).** The learnings lifecycle ships
  reinforcement, weakening, contradiction records with unresolved-pair
  review, hourly decay with a floor and retirement threshold, supersession
  and consolidation (`maistro.memory.learnings.lifecycle`, SPEC-283); the
  user model ships corrections and tombstones (P7). A self-model must reuse
  this dynamics engine, not invent a second one. Leaf question: are
  confidence + decay parameters transferable from institutional knowledge to
  self-facts, or do self-facts need different dynamics?
- **G. Safe write/update policies — exists.** ADR-057/SPEC-249 exposure-mode
  gate is enforced at every memory store boundary and fails closed
  (P1, P2); learnings and outcomes stores refuse undeclared modes before any
  state changes; gauntlet validation stands between learning and repertoire;
  promotion authority is centralized (`maistro.governance.promotion`,
  ADR-100126-a9c4). ADR-070426-9f47's guardrail invariants (G1–G18) are the
  remaining, unlanded piece specific to self-writes. Leaf question: which
  exposure mode is correct for a self-model store, and what does an
  agent-actor self-write even mean under ADR-057 when the writer and the
  subject are the same agent?
- **H. Separating self-model facts from Persona and Workspace memory —
  partial.** The separations that exist today are clean: Persona (one per
  Workspace, taste/style/purpose), user model (evidence-grounded per-user
  facts with revision/correction/tombstone lineage, cross-user promotion
  refused and audited — P7b), learnings (org-scoped institutional knowledge
  in system prompts, ADR-015). The self-model has no home:
  `maistro_turing.self_model` ships value types only (probe P8b — no repo,
  activation graph, or store), and `maistro.integrations.turing` emits
  self-model *events* to an external runtime over HTTP. Leaf question: does a
  persistent self-model earn its own store identity, or should its facts be
  modeled as a scope/kind inside the existing memory substrate (ADR-080
  tiers) so ownership stays in one place?

## Executed probe record

Head 31d891a561, 2026-10-05. Procedure: in-process probe, no network —
constructing the shipped stores/lifecycle/gauntlet/selector directly against
`packages/maistro-core/src` and asserting their behavior. All 15 checks
passed:

- undeclared exposure mode fails closed (`MemoryUndeclaredModeError`) and an
  agent write under `SYSTEM_MANAGED` is denied (`MemoryWriteDenied`) — P1, P2;
- `OutcomeEvidenceGauntlet` refuses a 1/4 success rate (`success_rate`) and a
  zero-evidence learning (`min_uses`, `producer`) — P3, P3b;
- the learnings lifecycle records an unresolved contradiction between two
  learnings, and a 48 h decay sweep decays both tracked learnings (standing
  confidence held at the 0.1 floor, nothing retired) — P4, P4b;
- `get_task_completion_rate` returns the empirical 2/3 rate for a task class
  from three recorded outcomes — P5;
- `VariantSelector` cold-starts round-robin (`a,b,a,b`) and then learns
  per-variant success rates (a=1.00, b=0.00) — P6, P6b;
- a user-model fact lineage tombstones cleanly, and promoting another user's
  memory raises `CrossUserPromotionError` and audits exactly one `denied`
  entry — P7, P7b;
- absence scans: `maistro.capabilities.profile` unresolvable (P8);
  `maistro_turing/self_model/` contains only `__init__.py` + `types.py`
  (P8b); zero files matching "calibrat" in `maistro-core` src (P8c);
  `WorkspacePersonaAlreadyExists` enforces one Persona per Workspace (P9).

## Executed experiment record — family D (slice #2992, capability confidence)

Head `a2d6ae9cb1`, 2026-12-20. Procedure: in-process, no network — the
experiment records a deterministic capability workload through the shipped
ADR-057-gated outcome store and feeds it to the shared M8-E engine via the
input source the slice added; three capabilities with declared priors
deliberately miscalibrated against realized rates (summarize-docs under-, sql-
migration over-, unit-tests honest), 20 interleaved rows per class, Beta-
smoothed historical calibration (prior 2) fitted on the earlier temporal
split only, scored on the holdout at threshold 0.6 under asymmetric costs
(wrong self-execution -2, defer -0.2, correct +1):

- the seam is guarded: an undeclared exposure mode refuses to record
  (`MemoryUndeclaredModeError`), and the realized rates the fit consumes are
  read back through the seam's own `get_task_completion_rate`;
- **calibration quality vs declared priors, scored on realized outcomes** —
  holdout ECE 0.300 → 0.033 (aggregate) and 0.500 → 0.067 (worst per-class
  group; the aggregate is the row-weighted mean of the per-class gaps — 0.4,
  0.5, 0.0 — so it understates the worst class, and the worst-group read is
  the honest one); holdout Brier 0.320 → 0.185;
- **the two decision errors the slice names** — overconfident self-
  execution (unsafe actions) 7/30 → 1/30; underconfident delegation
  (unnecessary deferrals) 14/30 → 8/30; holdout utility -0.50 → +0.10, with
  the answer *rate* unchanged (calibration reallocates which decisions are
  answered, not how many);
- **honesty control** — where declared priors already match realized skill,
  calibration leaves every decision identical: the engine is not a
  tautology that always helps;
- **stale-belief risk when outcomes drift** — a 0.9 → 0.3 skill collapse
  leaves the pre-drift fit answering the drifted tail at -1.1 utility per
  decision with unsafe 0.7, where a fit refreshed on the drifted window
  defers at -0.2 and unsafe 0.0; the mirror direction (0.3 → 0.9) leaves
  the stale fit deferring 9/10 would-succeed rows while the refreshed fit
  captures them. Fitted capability beliefs rot with drift in both
  directions; recalibration cadence is the defense, and the stale-vs-
  refreshed gap is the measured cost of skipping it.

**Honesty rule (the M8-E note's, adopted by the slice):** every number above
is measured on a deterministic in-process workload recorded through the
shipped seam — machinery validation of the engine+seam wiring, NOT evidence
about any real agent. No real agent outcome corpus exists in this
repository's deterministic CI (M8 guardrail 3: absent evidence is recorded,
not simulated), and the known seam gap stands: the production `Outcome`
writer stores no prompt-time self-report, so a real experiment must attach
declared confidence priors at the prompt boundary and join them on the Run
(see the M8-E2 note's prerequisite). The slice-contract guard is asserted by
test: the experiment module defines no calibration math of its own — the
engine is the imported M8-E harness, extended in place, and zero new
calibration modules exist under `packages/maistro-core/src/`.

## Comparison dimensions

Every leaf reports all six, per the epic contract: planning/delegation
improvement, calibration quality (vs declared priors, scored on realized Run
outcomes), stale-belief risk (decay/retirement behavior), poisoning risk
(Warden-scanned self-writes per ADR-070426-9f47, ADR-057 write authority,
gauntlet producer requirement), storage cost (rows per agent per capability
class), and explainability (evidence links plus the append-only revision,
conflict, and audit ledgers the shipped dynamics engine already produces).
Negative findings are first-class results (initiative guardrail 3).

Family D (slice #2992) reports its six, honestly scoped to what the
machinery+seam experiment can establish:

- **planning/delegation improvement**: measured as decision reallocation at
  matched answer rate — unsafe self-execution 7/30 → 1/30 and unnecessary
  delegation 14/30 → 8/30 on the seam workload's holdout; not yet measured on
  real Runs;
- **calibration quality**: ECE and Brier versus the declared-prior baseline,
  aggregate and worst-group, on realized-outcome seams (numbers above);
- **stale-belief risk**: characterized concretely, both drift directions,
  with the stale-vs-refreshed utility gap as the cost of skipping
  recalibration;
- **poisoning risk**: bounded by construction — the experiment writes only
  through the ADR-057-gated seam (undeclared mode fails closed, proven by
  test) and every record is frozen evidence; no self-model store, no write
  path, nothing Warden-relevant ships;
- **storage cost**: zero — the machinery stores one Beta-smoothed rate per
  capability class in memory for the length of a measurement; nothing
  persists;
- **explainability**: every fitted rate is the realized outcome history of a
  named capability class read back through the seam; declared priors are
  explicit experiment inputs, and the aggregate-vs-worst-group ECE gap is
  reported rather than hidden.

## Reproducible artifacts

- The probe above is re-runnable in-process against `packages/maistro-core/src`
  at this head; it constructs only shipped classes and needs no services.
- Family D's experiment (slice #2992) is re-runnable in-process, no services:
  the shared engine extension
  (`packages/maistro-rsi/tests/test_m8e_uncertainty_calibration_research.py`,
  `CapabilityConfidenceEvidence` + `m8e_capability_confidence_observations`)
  and the canonical-seam wiring
  (`packages/maistro-rsi/tests/test_m8i_capability_calibration_canonical_seam.py`,
  which constructs the shipped outcome store, records the workload through
  the ADR-057 gate, and drives the engine). Suite-inventory delta recorded in
  `docs/testing/inventory-notes/2992-capability-calibration-m8e.md`.
- Family E's experiment (slice #2993) is re-runnable in-process, no services:
  `packages/maistro-core/tests/graph/test_m8i_strategy_preference_governed.py`
  (deterministic, SEED 20261221; constructs only shipped governance, gauntlet,
  optimizer, and variant-selector classes, no executor or run store). Suite-inventory
  delta recorded in `docs/testing/inventory-notes/2993-strategy-preference-governed.md`.
- SPEC-278 fixes the `CapabilityProfile` schema, EMA updater, and surfacing
  rule as acceptance criteria (Proposed) — the natural vehicle for families
  A/B/D if they graduate toward a profile store.
- ADR-070426-9f47's guardrail invariants are the mandatory preconditions for
  any self-model persistence (family H).
- The learnings lifecycle and gauntlet test suites
  (`packages/maistro-core/tests/memory/learnings/`) are the dynamics
  reference implementation any self-model store would reuse (family F).

## Record

## Record

Two executed experiments at this head, both machinery validation on
deterministic in-process fixtures. Slice #2992 reports family D's
calibration machinery validated end-to-end on canonical-seam workloads —
declared capability priors scored on realized `Outcome` evidence through the
shared M8-E engine, with the comparison baseline, the honest-priors control,
and the drift measurement. Slice #2993 reports family E's governed
strategy-preference prototype measured against the shipped optimizer and
variant signals at matched budget, with the poisoning surface and the
stale-preference cost both quantified. All numbers above are machinery
validation, not evidence about real agents. Still true from the original
record: no self-model, capability profile, or store has been evidenced on
real agent Runs; families A–C and F–H remain unprobed; no product code, flag,
or store ships with either slice, and zero new calibration modules exist
under `packages/maistro-core/src/`.

## Direction dispositions

Every candidate direction A–H from the seam list above carries exactly one
terminal disposition. D (slice #2992) and E (slice #2993) have executed
experiments, both at the machinery+seam level on deterministic in-process
workloads; no direction has evidence from real Runs, so none graduates and
none is rejected. E alone is INCUBATE: its research-only prototype is a kept
module whose single write path is the governed promotion contract, and it
measurably beats the shipped signals at matched budget on the fixture at a
characterized stale-belief cost. D is WATCH rather than INCUBATE — its
machinery lives in the shared M8-E test harness and persists nothing, so no
prototype is kept. The remaining six are WATCH with the next required
evidence named.

| Direction (leaf of #908) | Seam it must ride | Disposition |
|---|---|---|
| A. Empirical capability estimates by task class | `InMemoryOutcomeStore.get_task_completion_rate(task_type=...)` + `get_experience_context` (`memory/outcomes.py`) | **WATCH** — per-class completion rates ship; the per-`(agent, capability, intent_class)` profile is Proposed-only (SPEC-278, ADR-070426-c4b2; probe P8); delegation precision/recall at matched Run budget vs completion-rate-blind routing is unmeasured |
| B. Specialist/tool success-rate learning | `VariantSelector` Thompson sampling (ADR-007) + learnings gauntlet + `Run.success_rate()` | **WATCH** — variant-level learning ships; no per-tool or per-specialist store exists; whether a specialist-level model beats variant- and gauntlet-level signals or merely re-books the same evidence is unmeasured |
| C. Recurring failure-pattern detection | outcome-store "Recent Failure Patterns" rendering + `Learning.rca_category`/`rca_prevention` | **WATCH** — flat recent-failure rendering ships; cross-Run clustering into named recurring modes is absent; its effect on the next similar Run's planner behavior is unmeasured |
| D. Confidence calibration from historical Runs | M8-E uncertainty harness (#904) extended in place with the capability-confidence input source + `InMemoryOutcomeStore.get_task_completion_rate` realized-outcome read (`memory/outcomes.py`) | **WATCH** — zero calibration modules in `maistro-core` (probe P8c, still true after the slice); slice #2992 shares the M8-E harness rather than forking one and measures both named effects on a canonical-seam workload — unsafe actions 7/30 → 1/30, unnecessary deferrals 14/30 → 8/30, holdout ECE 0.300 → 0.033 and Brier 0.320 → 0.185 versus declared priors used raw — but every number is machinery validation on a deterministic fixture; no real-Run outcome corpus has been scored, which is the next required evidence (see the leaf disposition below) |
| E. Learned Graph/strategy preferences | `GraphOptimizer` `OptimizationSignal`s + `maistro.governance.promotion` as the only promotion path | **INCUBATE** — slice #2993 keeps a research-only prototype (`packages/maistro-core/tests/graph/test_m8i_strategy_preference_governed.py`, no product code, no flag, no store) whose only write path is `PromotionContract.promote` under `PromotionScope.ROUTING_CONFIG` behind the producer Run → NodeRun → Attempt requirement and the shipped `OutcomeEvidenceGauntlet`, every refusal negative-tested; at matched budget it beats the cycle-signal baseline on selection accuracy (89 vs 62 of 144) and oracle regret (29.75 vs 37.69) with a modest realized-success margin (93 vs 91 of 144), and after the best shape flips the preference-only arm loses even to the plain baseline (67 vs 73 of 108) while the governed arm recovers to 74; 27 promotion attempts → 4 promotions, 23 refusals. Every number is machinery validation on a deterministic fixture and no real intent-class → shape corpus exists; the kept, governed prototype is what the disposition records, and its conditions are in the leaf disposition below |
| F. Self-model decay and contradiction handling | `maistro.memory.learnings.lifecycle` dynamics (SPEC-283) | **WATCH** — reinforcement, decay, contradiction, and supersession ship for learnings and the user model; whether those dynamics parameters transfer to self-facts is unmeasured |
| G. Safe write/update policies | ADR-057/SPEC-249 exposure-mode gate (fail-closed) | **WATCH** — write safety ships and fails closed; the open pieces are ADR-070426-9f47's guardrail invariants G1–G18 (unlanded) and the undecided semantics of an agent-actor self-write under ADR-057 when writer and subject are the same agent |
| H. Separating self-model facts from Persona and Workspace memory | Persona/user-model/learnings separations; `maistro_turing.self_model` value types (probe P8b) | **WATCH** — the existing separations are clean and the self-model store has no home; whether a persistent self-model earns its own store identity or an ADR-080 scope/kind inside the memory substrate is unresolved |

WATCH, not REJECT: the substrate is real and probed (15/15 checks), so each
direction can be evidenced without new product scaffolding. WATCH, not
INCUBATE, for D: its machinery lives in the shared M8-E harness, no
prototype is kept, and nothing has outperformed anything on real Runs yet
(D's and E's measured gains are both on deterministic fixtures). E is the
one exception: its research-only prototype is kept and governed end to end,
which is exactly what its INCUBATE disposition records — the disposition is
a statement about the prototype, not a claim about real agents. D (sharing
the M8-E harness) was the first leaf to execute its measurement (slice
#2992); E (slice #2993) the second; G (whose safety controls already ship)
is the likely next, because its instrumentation exists and only the
measurement is missing. D's own next required evidence is a real-Run outcome
corpus scored through the same procedure.

## Disposition

## Disposition

WATCH at epic level, with every candidate direction A–H carrying its own
documented disposition in the table above — E INCUBATE (slice #2993), the
other seven WATCH. Any GRADUATE result routes production adoption to the
persistent-Agent, memory, and governance owners — through
`maistro.governance.promotion` for anything promotion-shaped, and only after
ADR-070426-9f47's guardrails land for anything self-write-shaped. A self-model
can never authorize its own activation, and the epic is done when every leaf
carries a documented disposition. INCUBATE is not adoption: E's prototype
stays research instrumentation, no preference store ships, and no preference
resolves anything in production.

Leaf disposition — **D (confidence calibration from historical Runs):**
**WATCH.** The calibration engine exists, is shared with the M8-E family (no
fork), and is validated on canonical-seam workloads with concrete ECE / Brier
and decision-error numbers plus both drift directions. It ends WATCH rather
than GRADUATE because no real agent outcome corpus has been scored through
it: every number is machinery validation of the wiring, and the known seam
prerequisites (a populated capability class per row — the production writer's
`task_type` gap the M8-E2 note names — and declared confidence priors
attached at the prompt boundary and joined on the Run) stand between here and
a real experiment.

- **Move to INCUBATE** when: the outcome seam can supply (capability class,
  realized outcome, declared prior) triples from real Runs at usable volume,
  and the same procedure, run on that corpus, shows calibrated confidence
  beating uncalibrated self-assessment on held-out unsafe-action and
  unnecessary-deferral rates at acceptable recalibration cadence.
- **REJECT** if: real-corpus calibration never beats the declared-prior
  baseline at volume, or per-class rates prove too thin to fit without
  pathological variance the Beta smoothing cannot absorb.
- Any production adoption (calibrated capability confidence informing
  self-execute/delegate/decline choices) is a separate, explicitly owned
  change routed to the M8-E / uncertainty owners and the canonical
  authorization paths — this leaf delivers evidence and machinery only, and
  no calibrated score acts anywhere.

Leaf disposition — **E (learned Graph/strategy preferences):** **INCUBATE.**
The mechanism is real, governable, and measurably better than the shipped
cycle-signal baseline alone on the fixture — selection accuracy 89 vs 62 of
144 and oracle regret 29.75 vs 37.69 in the stationary phase, at a modest
realized-success margin (93 vs 91) — and every preference write traverses
`PromotionContract.promote` under `PromotionScope.ROUTING_CONFIG`, with each
refusal (incomplete producer triple, thin or failing gauntlet evidence,
self-approval, no-op re-declaration, stale base, protected constituent edit,
reversed promotion) proven to leave no preference and no ledger row. The
stale-belief cost is characterized, not hand-waved: after the best shape of
an intent class flips, the preference-only arm loses even to the plain
baseline (67 vs 73 of 108) by following its outdated record, and the
governed arm recovers only to 74 — it matches, not beats, the baseline
post-drift, because a stale preference starves its own challengers' evidence
and the trailing application window is what keeps the path revisable. It ends
INCUBATE rather than GRADUATE because no real intent-class → shape outcome
corpus exists in this repository's deterministic CI, so nothing has been
shown about real agents; it is not WATCH because the prototype is kept and
its single write path is proven governed by negative test.

- **Move to GRADUATE** when: (1) a real corpus of intent-class → shape
  outcomes harvested from canonical Runs through the governed path (never a
  parallel store) replicates the fixture's selection-accuracy and regret
  gains over the cycle-signal baseline at matched budget; (2) the
  fresh-signal override/lease policy is re-declared against production
  optimizer cadences by the governance/graph owners; and (3) adoption lands
  as a `ROUTING_CONFIG`-family store behind `maistro.governance.promotion`
  (ADR-100126-a9c4) — never as a second promotion path. GRADUATE routes to
  the governance / graph owners.
- **REJECT** if: a real-corpus replication loses to the cycle-signal
  baseline at matched budget — that retires the prototype.
- Any production adoption is a separate, explicitly owned change routed to
  the governance / graph owners through the canonical promotion contract —
  this leaf delivers evidence and a research-only prototype, and no
  preference acts anywhere in production.
