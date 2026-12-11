# EPIC M8-F (#905) decomposition — slice plan

Epic: [#905](https://github.com/Agent-StrongHold/Project-mAIstro/issues/905) —
"Explore inference systems, open-model fleets, caching, batching, and
specialization" (milestone M8, priority P3, parent initiative #879).

This plan was produced at base `dd522528d265` by reading the epic, its
research leaves (#934 M8-F1, #935 M8-F2, #2121 GPU-arbitrage follow-up — all
**closed** via merged PRs #2083/#2084/#2569 lineage), the landed research
notes, and the reachable code at that head. It does not re-open closed leaf
scope; it decomposes the **epic's own remaining contract** — the real-workload
measurement its contract demands and the candidate directions that still have
no dispositioned leaf — into sequenced slices the backlog can carry. Per the
lane brief this plan ships as two planning docs only; it adds no product code.

## State at the decomposition base (evidence, not assumptions)

What is landed and dispositioned at `dd522528d265`:

- **Research plan** (`docs/research/905-inference-systems-open-model-fleets-caching-batching-specialization.md`,
  PR #1967): maps the epic's ten candidate directions (A–J) onto shipped
  seams with a measurement contract (six epic metrics → canonical stores).
- **Leaf #934 — heterogeneous fleet benchmark: WATCH.**
  `scripts/bench_fleet_routing.py` is a real-router replay evaluator (reads
  `quality/model-egress.json` to prove zero added egress), but outcomes come
  from a fixed deterministic outcome model — "no real fleet experiment
  exists". Its INCUBATE trigger requires a replayed-Invocation run on real
  infrastructure with hardware-utilization numbers.
- **Leaf #935 — cross-Agent batching / prefix-KV / semantic caching: WATCH.**
  `packages/maistro-rsi/tests/test_m8f2_caching_batching_research.py` (40
  checks) validates the identity/isolation arithmetic (zero cross-Workspace
  serves, zero stale serves as INCUBATE gates) — synthetic only. Its
  benchmark procedure (steps 1–6 in the note) is written but unexecuted on
  the governed seam.
- **Leaf #2121 — GPU rental arbitrage: WATCH, NO-GO.**
  `scripts/bench_gpu_rental_arbitrage.py` implements the offer/capability
  schema, risk-adjusted ranking, and capped idempotent execution — "zero
  cells are hardware-measured". Its AC3 requires ≥3 real GPU classes;
  its AC7 asks explicitly whether #934 can move WATCH → INCUBATE.
- **Adjacent routing leaves** (different epic chain, reusable machinery):
  #914 task-conditioned routing **INCUBATE** with the named gap "per-task
  realized latency and outcome capture does not [exist]"; #915 cheap-first
  cascades **WATCH**.

What the tree itself declares still open at this base:

1. **No realized-latency telemetry on the canonical path.**
   `maistro.capabilities.invocation.InvocationUsage`
   (`packages/maistro-core/src/maistro/capabilities/invocation.py:112`)
   records units, cost, model, provider — no duration/latency field. The
   epic's tail-latency metric therefore cannot yet be read from canonical
   Invocation records, and every existing bench fills the hole with a
   simulated outcome table.
2. **Three of the epic's contract metrics are simulation-only.** Quality,
   throughput, tail latency, memory/accelerator, and portability evidence for
   directions A/B/C/D is synthetic or structural; the epic contract says
   "Measure real MAIstro workloads".
3. **Five candidate directions have no leaf at all** — E (speculative
   decoding), F (quantization trade-offs), G (LoRA/domain specialization),
   I (provisioned-throughput saturation/admission), J (small-model routers /
   tool classifiers) — so the epic exit "each leaf ends GRADUATE / INCUBATE /
   REJECT / WATCH" is not yet satisfiable for them. (H, MoE routing, collapses
   into the fleet matrix per the research note.)
4. **Fleet primitives partially joined.** `RateLimitCoordinator` now has a
   gateway consumer (`maistro.capabilities.providers.llm_gateway.py:62`
   records/clears provider rate limits) — but header-grounded pacing
   (`docs/model-rate-limit-headers.md`) still has no cross-Workspace
   saturation consumer; ADR-079 remains **Proposed** while
   `CostAwareRouter` ships as its implementation; `ModelMetadata`
   (`providers/types.py:12`) has no quantization/precision field.
5. **ADR-079 disposition pressure.** Any fleet experiment producing adoption
   pressure must accept ADR-079 first or record why Proposed status does not
   block it (per the 905 note's named gaps).

## Slices (dependency order)

### Slice 1 — `invocation-replay-telemetry` (P1)

The shared measurement substrate every later slice consumes: make the epic's
six metrics reportable from canonical records instead of simulator tables.

Scope:

- add realized-latency/outcome capture as a **measurement layer** over the
  governed Binding → Invocation path — per-Invocation duration and terminal
  outcome recorded beside `InvocationUsage`, without changing routing
  authority or the Invocation contract semantics (schema addition routes
  through the model/provider owner per the epic exit rule);
- a workload-corpus extractor that turns recorded Invocations into the
  replay fixtures the #934/#935 procedures name (task class, model, tokens,
  outcome) — replay only; no live selection changes;
- per-model-entry metric reporting (throughput, p50/p95/p99, cost) keyed on
  the registry entry, per the 905 measurement contract;
- egress-cleanliness pins carried over from the existing benches (read
  `quality/model-egress.json`, never write it).

Acceptance criteria:

- canonical Invocation records expose realized duration + outcome for
  governed egress; the field is populated on real calls and absent (not
  zero) when unmeasured, matching the `cost_cents` precedent;
- the corpus extractor reproducibly regenerates fixtures from recorded
  Invocations, and the replay path opens no new model-egress row
  (`scripts/check-model-egress.py` green, two-way ratchet intact);
- the #934/#935 benches can consume the real corpus in place of the
  deterministic outcome model without changing their seam usage;
- suite-inventory delta recorded per `docs/testing/inventory-notes/`.

Depends on: nothing (all prerequisites landed).

### Slice 2 — `fleet-benchmark-real-infrastructure` (P1)

Execute #934's INCUBATE trigger: the replayed-Invocation heterogeneous-fleet
experiment on **real** local + hosted capacity, converting the fleet
disposition from simulation-only evidence.

Scope:

- run `scripts/bench_fleet_routing.py`'s procedure against the Slice 1
  corpus on at least one real local/open-weight endpoint (Ollama or
  equivalent behind the OpenAI-compat seam) and the hosted fleet, with
  outage/capacity-pressure injection as the note specifies;
- collect hardware-utilization and memory numbers with a recorded collection
  procedure (the infra capability slot is the sanctioned probe surface);
- measure quality regression on fixed pre-registered rubrics
  (`RunEvalScore`), cost and tail latency per fleet entry;
- update `docs/research/934-heterogeneous-fleet-benchmark.md`'s disposition
  with real numbers, naming the exact INCUBATE/REJECT trigger outcome; route
  any adoption recommendation to the routing owner (ADR-038 semantics,
  Binding-pin refusal rule, ADR-079 acceptance or a recorded rationale).

Acceptance criteria:

- the 934 disposition carries measured (not simulated) cost/quality/latency
  deltas for local-first vs hosted-only on the same workload, with raw data
  and exact cost basis, or documents access limitations without claiming
  measured results (the #2121 AC3 honesty rule);
- hardware/memory evidence includes the collection procedure;
- no product routing change ships in this slice — a fleet policy adoption is
  a separate owner-routed change after the disposition;
- ADR-079 status is either Accepted or the Proposed-status rationale is
  recorded in the note.

Depends on: Slice 1 (corpus + telemetry).

### Slice 3 — `caching-batching-governed-experiment` (P1)

Execute #935's benchmark procedure (steps 1–6) on the governed seam:
real numbers for cross-Agent batching, provider prefix/KV reuse, and bounded
semantic caching.

Scope:

- instrument the Binding → Invocation → gateway path as a measurement layer
  reproducing the identity semantics proven in
  `test_m8f2_caching_batching_research.py` (key construction, hit/stale/
  refusal counters, epoch scoping) with no serving behavior change;
- enable the shipped opt-in provider prefix-cache pattern
  (`maistro_bootstrap.builders.responses_callable.prompt_cache`) for a
  Workspace-scoped cohort; measure real cached-input billing and latency
  deltas against the same cohort without it;
- batch only where a provider offers a batch surface behind the same seam;
  dependency-aware admission and identity-keyed demux are preconditions;
- semantic-cache admission restricted to read-only + deterministic
  Invocations, epoch-scoped per Workspace; stale-result rate and
  cross-Workspace serve count are first-class metrics — both must be
  identically zero for an INCUBATE recommendation;
- explicitly scope in or out the direct-egress callers listed in
  `quality/model-egress.json` (16 rows at this base), per the 935 note;
- update the 935 disposition with real numbers.

Acceptance criteria:

- measured throughput/p95/cache-hit/Δcost on representative concurrent
  workloads through the governed seam, distinguishable in the note from the
  synthetic arithmetic (which must never be quoted as provider evidence);
- zero cross-Workspace serves and zero stale serves under the full-identity
  construction on the real cohort — any nonzero count is an automatic
  REJECT trigger for that mechanism;
- no new model-egress row, no second cache layer outside the seam, no
  serving behavior change beyond the documented experiment flag;
- the 935 disposition states INCUBATE/REJECT per its own trigger text.

Depends on: Slice 1 (corpus + telemetry); experimentally independent of
Slices 2/4/5.

### Slice 4 — `gpu-marketplace-hardware-validation` (P2)

Close #2121's open acceptance criteria (AC3/AC5/AC7): the real-hardware
validation its disposition names as the only honest path out of WATCH/NO-GO.

Scope:

- execute the `scripts/bench_gpu_rental_arbitrage.py` procedure against
  **≥3 distinct real GPU classes** with pinned workloads and an identical
  acceptance rubric; publish raw data and exact costs;
- honor the trust controls the leaf fixed: approved-host allow-list, minimal
  credentials, isolated workloads, explicit operator approval before any
  rental, no unattended top-up, billing cap fails closed;
- run the failure-injection suite (preemption, stale offer, unavailable host,
  OOM, model mismatch, invalid price, billing cap) on real or faithfully
  reproduced conditions without duplicate work or authority widening;
- answer AC7 explicitly: whether #934/#2121 move WATCH → INCUBATE on this
  evidence, with 22–24h/day annual TCO and confidence intervals,
  simulation vs observation distinguished.

Acceptance criteria:

- measured cells for ≥3 GPU classes at pinned workloads (or documented
  access limitations without claiming measured results, per AC3's honesty
  rule — this is the fallback the AC itself defines);
- go/no-go recommendation published with the disposition updates; no
  automatic production adoption, no provisioning/spending without recorded
  operator approval;
- the offer/capability schemas and AST-pinned no-network property remain
  intact (`check-foreign-harness-egress.py` and the leaf's structural tests
  green).

Depends on: Slice 1 (workload replay); coordinates with Slice 2 on shared
hardware, but is decision-independent of it.

### Slice 5 — `unleafed-directions-disposition` (P2)

Leaf and disposition the epic candidate directions that have no leaf at all
(E, F, G, I, J; H explicitly folds into Slice 2's matrix), so the epic exit —
"each leaf ends GRADUATE / INCUBATE / REJECT / WATCH" — becomes complete.

Scope:

- **E — speculative decoding**: first answer the 905 note's framing question
  (can a gateway-side speculative engine deliver gains behind the unchanged
  OpenAI-compat seam?) with a small experiment or a reasoned REJECT if it
  couples to engine internals;
- **F — quantization**: benchmark quantized variants as distinct registry
  entries (no `ModelMetadata` schema change required) on tool-call validity
  and quality per the 905 note's leaf question;
- **G — LoRA/domain specialization**: route any specialized variant through
  the Binding pin + registry entry (never a parallel model path); disposition
  on measured specialization benefit vs operational cost, or REJECT/WATCH
  with the coupling risk recorded;
- **I — provisioned-throughput saturation/admission**: the join-the-primitives
  question — header-grounded cross-Workspace pacing
  (`docs/model-rate-limit-headers.md` contract + gateway
  `RateLimitCoordinator` signals + `resilience.fallback` endpoints) vs
  today's P1 retry behavior under saturation; pacing may delay egress, never
  decide run/node lifecycle;
- **J — small-model routers/tool classifiers**: does a small local classifier
  replace the `maistro.classifier` LLM fallback within the same escalation
  path (ambiguous → LLM → human) at lower latency/cost, measured on recorded
  traffic via the Slice 1 corpus;
- one research note per direction ending in an explicit disposition; each
  rides the canonical seams and the measurement contract.

Acceptance criteria:

- every epic candidate direction (A–J) has a dispositioned leaf note — A–D
  via Slices 2/3, H via Slice 2's matrix, E/F/G/I/J via this slice;
- each new note states its measurement sources per metric or declares the
  direction REJECT/WATCH with the reason (structural, e.g. "no seam surface
  without engine coupling");
- no direction opens a second model-serving path; model-egress gate green
  after all notes' procedures.

Depends on: Slice 1 for any direction that measures (I, J); E/F/G can
proceed from the base state with reasoned dispositions.

### Slice 6 — `epic-905-closeout-rollup` (P3)

**Epic closeout evidence**: roll every leaf disposition into the epic's exit
record so #905 can close on the child-closure standard with an accurate
evidence chain.

Scope:

- reconcile `docs/research/905-inference-systems-open-model-fleets-
  caching-batching-specialization.md` with the post-slice reality (the
  "zero consumers" fleet-primitive claim is already stale at base — the
  gateway consumes `RateLimitCoordinator`; ADR-079 status; the dispositioned
  A–J table);
- map each epic contract sentence (measure real workloads; seam rule; exit
  dispositions; owner routing) to the executed evidence from Slices 1–5;
- route every INCUBATE/GRADUATE outcome to the model/provider/infrastructure
  owners as recorded handoffs, not shipped adoption;
- verify the child-closure audit passes (no open referenced children remain).

Acceptance criteria:

- the 905 research note's Record/Disposition sections match reachable
  behavior at the closeout head (no stale claims);
- every epic candidate direction carries a final disposition with an
  evidence link to a real measurement or a reasoned REJECT/WATCH;
- backlog/doc-links consistency gates pass; no authority or gate changed by
  the rollup itself.

Depends on: Slices 1–5.

## Dependency graph

```
S1 invocation-replay-telemetry ──┬─→ S2 fleet-benchmark-real-infrastructure ──┐
                                 ├─→ S3 caching-batching-governed-experiment ┤
                                 ├─→ S4 gpu-marketplace-hardware-validation ─┼─→ S6 epic-905-closeout-rollup
                                 └─→ S5 unleafed-directions-disposition ─────┘
```

S1 is the keystone: the epic's "Measure real MAIstro workloads" contract is
unreadable without realized telemetry, which is why it is the only P1
prerequisite. S2–S5 are mutually independent once S1 lands and may proceed in
parallel; S6 is the sequential closeout. Priorities: P1 = evidence slices the
epic contract directly demands (S1–S3), P2 = the hardware validation and the
never-leafed directions (S4–S5), P3 = closeout (S6).
