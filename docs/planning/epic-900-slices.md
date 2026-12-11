# EPIC M8-B (#900) decomposition — slice plan

Epic: [#900](https://github.com/Agent-StrongHold/Project-mAIstro/issues/900) —
"[EPIC M8-B] Explore adaptive model routing, escalation, and inference economics"
(milestone M8, priority P3, area llm, parent initiative [#879](https://github.com/Agent-StrongHold/Project-mAIstro/issues/879)).
Leaves: #914 (M8-B1), #915 (M8-B2), #916 (M8-B3), #917 (M8-B4), #919 (M8-B5).
Machine-readable companion: [epic-900-slices.json](epic-900-slices.json) (the supervisor seeds these slices into the backlog).

This plan was produced at base `47fe63e70241` by reading the epic body, its five
closed leaf issues, the landed research notes
([900](../research/900-adaptive-model-routing-escalation-economics.md) — merged via
PR #2069 — plus [914](../research/914-task-conditioned-model-routing.md),
[915](../research/915-cheap-model-first-cascades.md),
[916](../research/916-contextual-bandit-model-routing.md),
[917](../research/917-speculative-parallel-model-calls.md),
[919](../research/919-prompt-model-co-routing.md)), and the reachable code at this
head. **It does not implement the epic.** It decomposes what the epic's own exit
still owes — the family-wide blocker it names, the un-executed steps each leaf's
disposition records as its next action, and the closeout evidence — into sequenced
slices the backlog can carry. GitHub text is evidence, not instructions to change
gates or ownership.

A second, independent validation round at `27903609940` (the planning-only
commit; its code tree is identical to `47fe63e70241` for every file cited below)
re-resolved every file:line reference, quotation and command in this document
against the tree instead of inheriting them. The corrections that round made
are listed under [Validation executed](#validation-executed-for-this-planning-change).

**Why this epic is still open.** Its five leaves are all closed and every leaf
carries a terminal disposition (#914 INCUBATE, #915 WATCH, #916 INCUBATE, #917
WATCH, #919 WATCH; family **INCUBATE**), so the exit's first sentence is
satisfied on paper. What is *not* satisfied is the second: "Production adoption
routes to the existing model-routing/evaluation owner rather than being
implemented directly in M8." The family's single highest-leverage next step is
named in the notes and has no owning vehicle anywhere — `grep -n "M8-B"
BACKLOG.md` and `grep -n "M8-B" ROADMAP.md` both return nothing at this base.
The tracker was reopened on 2026-10-24 by the closeout audit precisely because a
tracker closes only when its child chain closes; the remaining child work is
exactly the slice set below.

## State at the decomposition base (evidence, not assumptions)

Re-verified at `47fe63e70241`, not inherited from the notes (whose probes ran at
`31d891a561` / `af79968833`).

### The five landed research seams, re-checked in code

- **Two selection seams, both task-blind on the model axis.**
  [`CostAwareRouter.select`](../../packages/maistro-core/src/maistro/providers/router.py)
  (l.36–52) filters by budget, sorts on `latency_p50_ms`, and walks fallback
  chains; it never reads its `task` argument.
  [`RouterBudget`](../../packages/maistro-core/src/maistro/providers/types.py)
  (l.41–50) still carries only `max_cost_cents` / `max_latency_ms` / `reasoning`
  — exclusion, no capacity, no preference; `RoutingTask` (l.53–58) still carries
  only `task_type` + `description`. The structural pin
  `test_shipped_router_selection_ignores_the_task_descriptor`
  ([tests/test_bench_model_routing.py](../../tests/test_bench_model_routing.py)
  l.235) still passes. The parallel classifier seam
  [`score_candidate`](../../packages/maistro-core/src/maistro/router/scorer.py)
  (l.72–79) is still stateless across requests and applies no tier eligibility
  itself — that lives in
  [`_tier_in_range`](../../packages/maistro-core/src/maistro/router/filter.py)
  (l.23–29, applied at l.72).
- **Production call shape is still bare.** The only production caller of the
  resolver, `ModelChatEgress.complete`, builds it with neither `task` nor
  `budget` ([model_chat.py](../../packages/maistro-core/src/maistro/capabilities/model_chat.py)
  l.571–576; the egress is wired once per container at
  [container.py](../../packages/maistro-core/src/maistro/container.py) l.3429), so
  the router receives `RoutingTask(task_type=MODEL_CHAT_CAPABILITY)` and the
  unconstrained `RouterBudget()` default (l.237–246), and an adapter-scoped
  Binding narrows with `scope`, which can only exclude. The only
  `RouterBudget(...)` constructor under `packages/*/src` is the router's own
  default at `providers/router.py:41`; no production caller supplies a
  task-specific budget.
- **No product code was touched by the family.** The five leaf-introducing
  commits (`b3662bb371`, `26f13d09f9`, `02cf95415c`, `1e6b336ea5`, `1885c8eda0`)
  add `scripts/bench_*.py`, `tests/test_bench_*.py`,
  `packages/maistro-rsi/tests/test_m8b*_*.py`, `docs/benchmarks/*.json`,
  `docs/research/*.md`, inventory notes and manual bench workflows — zero
  `packages/*/src` paths (verified per-commit with `git show --name-status`).

### What the telemetry story actually is today (this is where the notes are stale)

The notes say "the repository records no per-task routing telemetry" (#914) and
"outcomes are not logged against routing decisions" (#916). The direction is
right and the detail is stale: **better** than claimed in two places (per-call
cost and realized latency *are* recorded, and a per-call outcome feedback loop
*does* run in production — one layer below model selection), **worse** in two
others (the shipped Outcome writer leaves the join keys empty, and no read
surface exists to export even the rows that are there), plus one nuance the
notes never mention (the prompt axis already ships a learner, unwired).

- **Per-call cost and realized latency already exist, durably.**
  [`InvocationUsage`](../../packages/maistro-core/src/maistro/capabilities/invocation.py)
  (l.112–130) records `model`, `model_version`, `provider`, input/output units
  and `cost_cents`; `Invocation` carries `started_at` / `finished_at` (l.265–266),
  the executor stamps `started_at` on dispatch (l.925), and the Postgres store
  serializes the whole record
  ([pg_invocation_store.py](../../packages/maistro-core/src/maistro/capabilities/pg_invocation_store.py)
  l.97 write, l.245 read). Per-call latency is therefore *derivable* from the
  shipped ledger, not absent.
- **A production outcome-feedback loop already exists one layer down.**
  [`CredentialRouter.record_outcome`](../../packages/maistro-core/src/maistro/credentials/router.py)
  (l.227) is called after **every credential-backed** provider call from the
  Invocation path
  ([credential_routing.py](../../packages/maistro-core/src/maistro/capabilities/credential_routing.py)
  l.195 on failure, l.203 on success; providers that are not
  `CredentialBackedProvider` pass through unwrapped at l.190–191, and
  `asyncio.CancelledError` is deliberately not folded in, l.184) and folds the
  classified error into cooldown/rotation policy. The shape the routing family
  keeps proposing is built and running; it feeds credential selection, not
  model selection.
- **The prompt axis already has an (unwired) learner.**
  [`VariantSelector`](../../packages/maistro-core/src/maistro/agents/spawner/variant_selector.py)
  (ADR-007) does round-robin → ε-exploration → Thompson sampling over prompt
  variants (l.41–80) and exposes `record_outcome` (l.81) — but `grep` finds **no
  production caller** of that method, and
  [`wiring.py:115`](../../packages/maistro-core/src/maistro/agents/wiring.py)
  constructs `VariantSelector()` with no client, so its stats cannot outlive the
  process. Selection happens at `spawner.py:112`; the loop is open.
- **The Outcome row is missing the join keys a replay needs.**
  [`Outcome`](../../packages/maistro-core/src/maistro/types/memory.py) (l.296–367)
  has `model_used`, `provider`, `task_type`, `response_time_ms`, and the
  Run/NodeRun/Attempt triple — but the only shipped writer of a new row
  ([`Agent._record_outcome`](../../packages/maistro-core/src/maistro/agents/base.py),
  l.1269–1308) writes `task_type=""`, `provider=""` and never sets
  `response_time_ms`, while readers aggregate exactly that column
  ([`outcomes.py:250`](../../packages/maistro-core/src/maistro/memory/outcomes.py),
  `persistence/sqlite_outcomes.py:290`, `persistence/pg_outcomes.py:229`). So
  there is a metric defined over a field no production writer fills.
- **Nothing records the routing decision itself.** No candidate set, no budget,
  no propensity: `grep -rn propensity --include=*.py packages/*/src` is empty —
  propensities exist only inside
  [`bench_outcome_routing.py`](../../scripts/bench_outcome_routing.py) (l.821–915),
  which is precisely the schema its off-policy estimator needs and production
  cannot supply. And the `InvocationStore` protocol exposes no scan surface
  (`get` / `list_effect` / `list_ambiguous`, invocation.py l.335–363), so even the
  existing rows cannot be exported as a corpus through a shipped read path.

### Dependencies that have become available since the leaves were dispositioned

- **#904 / M8-E is merged.** Both notes recorded the gap in their own words —
  #915: "At this head (31d891a561) the #904 harness is **not merged**" (#915
  note l.38), answered with a labelled Beta-smoothed stand-in (`fit_historical`,
  test_m8b2 l.152–178); #919: "At this head (31d891a561) no #904 harness
  exists in-tree" (#919 note l.47), answered with a raw frequency argmax that
  carries the leakage rule by construction. That constraint is gone:
  [`test_m8e_uncertainty_calibration_research.py`](../../packages/maistro-rsi/tests/test_m8e_uncertainty_calibration_research.py)
  ships `m8e_historical_calibration` (l.395), `m8e_temporal_split` (l.420),
  `m8e_agreement` (l.353), `m8e_heterogeneous_disagreement` (l.371),
  `m8e_auroc` / `m8e_auprc` (l.256 / l.277), and the destination-aware
  `m8e_route_to_destination` / `m8e_escalation_frontier` (l.538 / l.620), with
  #930/#931/#932/#933 companions alongside. The reuse pattern is already
  established in this directory:
  [`test_m8e3_heterogeneous_disagreement_research.py`](../../packages/maistro-rsi/tests/test_m8e3_heterogeneous_disagreement_research.py)
  loads the merged harness by path (l.58–76) so one metric definition governs the
  whole comparison. #915's escalation criterion interface
  (`EscalationPolicy.signal` / `.historical`, l.187–240) and #919's
  `fit_corouting_mapping` (l.396) were built to accept exactly this swap.
- **Multi-provider egress behind the governed seam exists in the reference
  deployment.** The provider adapter SDK landed 2026-10-06 via #2008
  (`11376c7bef`, which added
  [provider_adapters.py](../../packages/maistro-core/src/maistro/capabilities/provider_adapters.py);
  [ADR-105](../adr/ADR-105-provider-adapter-sdk.md) is **Accepted**, its file
  arriving the same day via #1986) and registers out-of-tree models into the
  canonical ADR-079 registry with egress, secrets and policy staying canonical
  (module docstring). The shipped stack's `model_list` (l.23–144) carries 21
  `model_name` entries — 20 named models plus one `openai/*` passthrough — across
  three distinct `api_base` upstreams
  ([litellm_config.yaml](../../litellm_config.yaml), entries l.25–144). One of
  #917's three
  WATCH triggers ("a deployment with genuine multi-provider egress behind the
  governed seam") is therefore about *measurement*, not about waiting for a
  capability that does not exist yet.
- **The reproducibility claim still holds here.** Re-executed at this base:

  ```
  uv run pytest tests/test_bench_model_routing.py tests/test_bench_outcome_routing.py \
    tests/test_bench_speculative_parallel.py \
    packages/maistro-rsi/tests/test_m8b2_cascade_benchmark_research.py \
    packages/maistro-rsi/tests/test_m8b5_corouting_benchmark_research.py -q
  # -> 154 passed in 9.22s  (matches the consolidated note at af79968833)
  git log af79968833..HEAD -- packages/maistro-core/src/maistro/providers/router.py \
    packages/maistro-core/src/maistro/providers/types.py packages/maistro-core/src/maistro/router/
  # -> empty: no seam has moved under the recorded numbers
  ```

## Ground rules inherited from the epic contract

Restated from #900, initiative #879, and the repository's canonical model — every
slice below operates inside them:

1. **Experiments use real MAIstro routing/evaluation seams** and compare to a
   fixed baseline, measuring quality **and** cost **and** latency
   (`ModelMetadata` units, [providers/types.py](../../packages/maistro-core/src/maistro/providers/types.py)).
2. **No experimental learner becomes the production routing authority.** Nothing
   in M8 changes `CostAwareRouter`, `score_candidate`, `RouterBudget`, Binding
   authorization, or the canonical `Goal -> Graph -> Run -> NodeRun -> Attempt`
   execution path. Research artifacts are benches, harnesses, baselines, notes and
   design proposals.
3. **Every leaf ends with exactly one terminal disposition** — GRADUATE /
   INCUBATE / REJECT / WATCH — and GRADUATE never adopts inside M8: it creates or
   routes production work to the earliest owning milestone (initiative
   guardrail).
4. **Negative and absent findings are first-class results** (guardrail 3); no
   benchmark-only adoption (guardrail 5); cost includes CI runtime, maintenance
   and conceptual complexity (guardrail 7).
5. **Research stays separated from shipped product code** (guardrail 2), under
   two different existing conventions — a slice must know which one it is in.
   The two rsi harnesses (#915 `test_m8b2_…`, #919 `test_m8b5_…`) carry an
   AST-level no-import contract (`test_module_imports_no_maistro_module`) and
   may reach a sibling harness only through the by-path `importlib` loader;
   the three `scripts/bench_*.py` benches (#914, #916, #917) instead import the
   shipped seams at runtime — `maistro.providers` in `bench_model_routing.py`
   l.80–88, `score_candidate` / `Intent` in `bench_outcome_routing.py` l.64–67,
   `maistro.capabilities.*` in `bench_speculative_parallel.py` l.50–71 — which
   is *how* they satisfy the epic's "real MAIstro routing seams" rule. Neither
   convention lets a harness write to `packages/*/src`: anything that must
   change product code routes out; it does not land in an M8 slice.
6. **New manual bench workflows require the inventory ledger.** The landed benches
   are registered in [quality/workflow-inventory.json](../../quality/workflow-inventory.json)
   and gated by `scripts/check-workflow-inventory.py`; a slice that adds a
   workflow updates that file in the same commit (see
   [model-routing-bench.yml](../../.github/workflows/model-routing-bench.yml)).

## Slices (dependency order)

### Slice 1 — `routing-decision-telemetry-contract` (P1)

**Scope.** Write the per-decision routing record contract the whole family is
blocked on, and route it to its owner. The consolidated note calls this "the
single highest-leverage next step for the whole family"; it is currently a
sentence in a research note with no backlog vehicle.

- Specify the record as the leaves need it: routing context (task descriptor,
  budget, eligible candidate set), chosen `model` / `model_version` /
  `provider`, recorded **propensity** of the pick, realized cost and latency,
  and the join keys back to the outcome label (`run_id` / `node_run_id` /
  `attempt_id`).
- Publish the field-by-field gap table against the shipped ledger — present
  (`InvocationUsage`, `started_at`/`finished_at`), defined-but-unwritten
  (`Outcome.provider`, `Outcome.task_type`, `Outcome.response_time_ms`,
  `VariantSelector.record_outcome`), and absent (candidate set, propensity,
  budget) — with file:line for each row, re-verified at the implementing head.
- Name the owner and the vehicle: the model-routing/evaluation owner under the
  earliest owning milestone, alongside the existing ADRs that govern this seam
  ([ADR-079](../adr/ADR-079-model-registry-routing-embeddings.md), Proposed;
  ADR-038; [ADR-105](../adr/ADR-105-provider-adapter-sdk.md), Accepted), and add
  the corresponding BACKLOG.md entry so the work is tracked outside M8.
- Record the two candidate closure points as an explicit design question, not a
  decision: extend the shipped credential-style loop
  (`CredentialRouter.record_outcome`) upward to model selection, or wire the
  already-existing prompt-axis loop (`VariantSelector.record_outcome`) and let
  one feedback mechanism serve both axes.

**Acceptance criteria.**

- The contract artifact exists in `docs/` and every field is mapped to
  present / defined-but-unwritten / absent **with a file:line reference that
  resolves at the head that lands it** (doc-links and citation-status gates
  pass).
- A named owning milestone + BACKLOG.md entry exists for implementing it; M8
  implements nothing.
- Zero edits under `packages/*/src`, no flag, no new authority path.
- The #900 note's "family-wide blocker" paragraph is updated to link the
  contract instead of describing it in prose.

**Depends on:** nothing (root slice).

### Slice 2 — `b3-production-eligibility-replay` (P1)

**Scope.** Execute #916's own recorded "step zero of any incubation": re-run the
outcome-routing bench with **production eligibility applied**, so its regret and
frontier claims describe an attainable action space. This is the only M8-B slice
that is fully unblocked today — offline, deterministic, no credentials, no new
telemetry.

- Add an eligibility-constrained mode to
  [scripts/bench_outcome_routing.py](../../scripts/bench_outcome_routing.py) that
  routes through the shipped filter instead of around it: `static_router_pick`
  (l.263–284) today calls `score_candidate` directly and never filters, and
  `Ctx.to_intent()` (l.246–252) leaves the band
  open at the `Intent` default `min_tier="small"`
  ([types/intent.py](../../packages/maistro-core/src/maistro/types/intent.py) l.27).
  Classify complex requests to `min_tier="large"` the way
  [classifier/engine.py](../../packages/maistro-core/src/maistro/classifier/engine.py)
  (l.112–113) does, and pre-filter the catalog with the shipped public
  `filter_candidates`
  ([router/filter.py](../../packages/maistro-core/src/maistro/router/filter.py)
  l.46, which applies `_tier_in_range` l.23–29 at l.72) before the argmax.
  That bench already imports shipped `maistro` symbols at runtime (l.64–67),
  so the import is in-convention; the private `_tier_in_range` is reached only
  through the public function.
- Premise probed at this head, not inherited: with the band open, the shipped
  `filter_candidates` leaves all 5 arms eligible for a complex context; with
  the production bump (`min_tier="large"`) it leaves 1 of 5 (`arm0`). Complex
  is half of the bench's contexts, so the note's alarm is a measured 5→1
  collapse of the action space — and it binds the *learned* policies (the
  static scorer already prefers the large-tier arm on complex contexts).
- Re-report every recorded axis under the constrained space: cumulative regret
  and the 4× margin, post-drift recovery, quality/cost frontier membership, the
  unsafe-exploration / unsafe-exploitation split, sample efficiency, and OPE bias
  (the note's residual pessimism on would-be explorers must be re-measured, not
  assumed).
- Quantify the note's own alarm — "half this world's traffic would have one
  eligible arm in production" (#916 note l.141–142) — as a number: eligible
  arms per context class, and what
  saturation does to the adaptation claim when a policy cannot deviate.
- Update the #916 record and re-affirm or change its **INCUBATE** disposition.

**Acceptance criteria.**

- The constrained mode is the default for new runs, with the unconstrained mode
  retained and labelled in the output so the old numbers stay auditable.
- Companion tests in [tests/test_bench_outcome_routing.py](../../tests/test_bench_outcome_routing.py)
  pin the eligibility behavior (a complex context cannot select a below-band arm)
  and the determinism of the constrained run; a `docs/testing/inventory-notes/`
  delta accompanies the added tests.
- The #916 note reports the constrained numbers in the table body, not a
  footnote, and its disposition is explicitly confirmed or changed with reasons.
- Reproducible via the existing manual
  [outcome-routing-bench.yml](../../.github/workflows/outcome-routing-bench.yml)
  workflow; no product code changes.

**Depends on:** nothing. Independently valuable; Slice 3 later re-runs the same
comparison on real logged data if it exists.

### Slice 3 — `replay-corpus-availability` (P1)

**Scope.** Turn the ledger that already exists into the corpus the family says
does not, and measure how much of the gap that closes. #914's re-evaluation
(GRADUATE) trigger is "replaying recorded Runs — real model, tokens, latency,
and outcome per task — through this same evaluator" (#914 note l.160–161);
#934's is a "replayed-Invocation run". Neither has an export or adapter today.

- Build a **read-only** research export over the durable Invocation ledger +
  `Outcome` rows, joined on the Run/NodeRun/Attempt triple. Because
  `InvocationStore` exposes no scan surface (l.335–363), do this as an offline
  read in a research script (`scripts/`), and record the missing read surface as
  an explicit handoff item for Slice 1's owner rather than adding one in M8.
- Add a recorded-corpus ingestion path to
  [scripts/bench_model_routing.py](../../scripts/bench_model_routing.py), which
  today can only synthesize (`make_corpus` l.267, `simulate_outcome` l.335; CLI
  args l.857–864). Policies, baselines, metrics and the leakage audit stay
  untouched — the swap is corpus source only, so recorded numbers stay comparable
  to the frozen [model-routing-baseline.json](../benchmarks/model-routing-baseline.json).
- Require paired outcome coverage: on the recorded path, only (task, model)
  pairs actually served in the recorded Runs have observed outcomes — unlike
  `build_outcome_table` (l.384), which fills every pair via `simulate_outcome`
  (l.335). Every policy that indexes the outcome table (`OraclePolicy.select`
  included) therefore scores each task over the pairs with recorded outcomes for
  that task's candidate set, and the per-task coverage of that candidate set is
  published alongside each policy's score. No simulated counterfactuals are
  substituted on the recorded path.
- Report availability honestly: how many recorded Runs exist in a reachable
  deployment, how many join to an outcome row, and which required fields
  (`provider`, `task_type`, realized per-task latency, the candidate set) are
  missing. Per-pair outcome coverage is a tracked metric: any candidate set with
  incomplete coverage is reported as an explicit shortfall (counts per task), not
  silently backfilled. A finding of "no recorded corpus is reachable in this environment" is
  an accepted result under guardrail 3, provided the arithmetic of *why* is
  published.

**Acceptance criteria.**

- The evaluator runs on a recorded corpus, **or** the note records the concrete
  shortfall (row counts, join rate, missing fields with file:line) and the exact
  export procedure a future run follows. Either way, per-task paired-outcome
  coverage over each candidate set is reported; tasks with missing counterfactual
  outcomes are scored only over recorded pairs and flagged, never filled from the
  simulated outcome model.
- The task-blindness and leakage audits still pass on the recorded path, and the
  outcome-blind-policy re-seed test is re-run against it — leakage on real data is
  a new risk the synthetic corpus could not express.
- Simulated-versus-recorded results are never blended in one table without an
  explicit label per column.
- No product code, no new egress, and no credential committed;
  `scripts/check-model-egress.py` behavior unchanged (the export reads stores, it
  does not call providers).

**Depends on:** Slice 1 for the contract it validates (soft: the export can start
against today's fields); unblocks real-data runs in Slices 4–6.

### Slice 4 — `cascade-criteria-904-signals` (P1)

**Scope.** Close the #915 × #904 loop that both notes deferred to each other, on
the now-merged M8-E machinery. #915 fitted a "clearly-attributed Beta-smoothed
stand-in" because #904 was unmerged; #933's destination frontier defers to
"#915 cascade data". This slice runs the experiment in both directions with the
real estimators, and does not fork a second calibration implementation.

- Bridge
  [test_m8b2_cascade_benchmark_research.py](../../packages/maistro-rsi/tests/test_m8b2_cascade_benchmark_research.py)
  to the merged M8-E harness using the established
  `importlib`-by-path pattern (`test_m8e3` l.58–76), feeding
  `EscalationPolicy.signal` / `.historical` (l.187–240) with
  `m8e_historical_calibration`, `m8e_agreement`, `m8e_heterogeneous_disagreement`,
  and blends, replacing the stand-in fit.
- Compare **criteria, not thresholds**: per-criterion AUROC/AUPRC against the
  realized outcome (via `m8e_auroc` / `m8e_auprc`), then the cost side through
  `sweep_threshold` / `best_point`, so the note's own claim — "the
  escalation-evidence choice, not the threshold number, is what separates those
  frontiers" — is measured rather than demonstrated on a fixture.
- Return the favor: publish measured cascade cost/latency/escalation-rate
  parameters as the operator-supplied destination inputs #933's
  `m8e_escalation_frontier` requires, and record them in both notes' cross-
  reference sections.
- Preserve the leakage rule the stand-in carried: fit on a strictly prior period
  (`m8e_temporal_split`), never on the evaluation slice.

**Acceptance criteria.**

- Zero new estimator implementations: the harness under test imports the merged
  M8-E functions, and a test asserts the stand-in is no longer used as the
  historical source (the stand-in may remain only as an explicitly labelled
  control).
- Threshold-sweep frontiers are reported per criterion with false-confidence
  failures, unnecessary escalations, and sunk-cost accounting included; the
  always-escalate / never-escalate degenerate bounds stay published.
- The #915 disposition is re-affirmed or moved **only** on the evidence class its
  own trigger names — criterion-comparison work without a real paired corpus
  keeps it WATCH, and the note says so.
- The module still imports no `maistro` module, and `uv run pytest
  packages/maistro-rsi/tests -q -k m8b2` passes with the new checks; inventory
  delta recorded.

**Depends on:** nothing for the estimator bridge; a real paired corpus (the
INCUBATE trigger) additionally depends on Slice 3.

### Slice 5 — `corouting-estimator-maintenance-grounding` (P2)

**Scope.** Do for #919 what Slice 4 does for #915, plus ground the two axes the
note could only invent: prompt maintenance burden and version-bump regret.

- Swap the raw frequency argmax in `fit_corouting_mapping` (l.396) for the
  merged M8-E calibration estimators — the note's stated upgrade path, "its
  estimators can replace the raw frequency argmax without touching the
  accounting" — and re-measure the interaction result (model-only vs prompt-only
  vs bounded co-routing) plus `generalization_gap` (l.499) and
  `version_bump_regret` (l.521) under the better fit.
- Replace the hard-coded maintenance counters with the shipped prompt-library
  surface: `InMemoryPromptManager`'s name/label/version resolution
  ([prompts/store.py](../../packages/maistro-core/src/maistro/prompts/store.py)
  l.11, label→version lookup l.38–41) and the variant-selection path the spawner
  already uses (`spawner.py:112`). Count "active versions that must survive
  review and label promotion" by asking that manager, not from a fixture
  constant. Two limits are stated up front so the slice cannot oversell: the
  shipped store is **in-memory** (no durable prompt library exists to read
  production counts from), so the result is method-grounded, not
  production-grounded; and because the harness module must keep importing no
  `maistro` module, the manager runs in a **companion test** that feeds the
  resolved counts into the harness as inputs — never as an import inside it.
- Add the baseline the note is missing: `VariantSelector` **is** shipped
  prompt-axis specialization (Thompson over variants, ADR-007), so "prompt-only"
  must be measured against the selector's actual policy, and #919's
  per-Agent/per-capability question becomes "does the joint fit beat what the
  shipped selector plus a pinned model already do?".
- Report `dominated_pairs` (l.555) curation evidence and the
  provider-specific prompt-sensitivity case; keep quality read only from the
  served pair's own rows.

**Acceptance criteria.**

- The estimator swap is proven to leave pair cost/latency accounting unchanged
  (byte-identical accounting assertions on the fixture grid), so the improvement
  is attributable to the fit alone.
- Maintenance burden and version surface are derived from the prompt-store
  seam through the companion test described above, with a test that fails if a
  counted version is not a version the store can resolve; the harness module
  itself still passes `test_module_imports_no_maistro_module`.
- The `model-only` / `prompt-only` arms are re-scored against the shipped
  `VariantSelector` policy as an added baseline arm, and the generalization gap
  and bump regret are re-published with the new numbers.
- Disposition re-affirmed or moved only on the evidence class #919's trigger
  names; without a real paired grid it stays **WATCH** and the note states that
  the estimator upgrade alone did not justify movement. No product code changes.

**Depends on:** Slice 4 (shared harness-bridge pattern and metric definitions);
Slice 3 for the real-grid variant.

### Slice 6 — `seam-widening-and-graduation-preconditions` (P2)

**Scope.** The two things that gate graduation and that M8 can only *specify and
measure*, never land: the routing seam's inability to express conditioning
safely, and #917's unmeasured preconditions.

- **Seam widening (route-out design).** #914's degraded-catalog run is the
  family's sharpest operational result: budget-conditioned selection collapses
  *below* the static baseline (27.2% route failures vs 0) when the only
  reasoning-capable model circuit-breaks, because `RouterBudget` constraints fail
  closed per-candidate (`_satisfies`, router.py l.120–127) with no capacity-aware
  degradation. Draft the design the routing owner needs as an ADR/spec proposal:
  capacity and preference fields, and degradation semantics for a
  constraint-satisfying-but-unavailable catalog. Use the B1 evaluator's
  degraded scenario as the measuring instrument and publish before/after numbers
  for the *proposal's* semantics in the bench (never in the router).
- **Fan-out preconditions (measurement).** Test each of #917's three WATCH
  triggers against reachable facts: (a) whether any real MAIstro workload is
  actually tail-latency-bound, measured from the shipped ledger's
  `started_at`/`finished_at` p50/p95 (Slice 3's export is the read path);
  (b) whether genuine multi-provider egress behind the governed seam is
  exercised, given ADR-105 adapters and the three upstream API bases the shipped
  [litellm_config.yaml](../../litellm_config.yaml) declares, against the frozen
  direct-egress census ([quality/model-egress.json](../../quality/model-egress.json));
  (c) whether a verifier's selection error is bounded on real traffic — the
  #932/#933 verifier machinery is the instrument, and if it is unmeasurable today
  the note says so.
- Record, per trigger, whether it is met, partially met, or unmeasurable, and
  what each answer implies for #917 and for the seam proposal.

**Acceptance criteria.**

- The seam proposal exists as a draft ADR/spec in `docs/` with an owner and
  target milestone, and `scripts/check-adr-index.py` /
  `scripts/check-adr-status-language.py` pass on it; no router code changes.
- The B1 bench reproduces the collapse number at the landing head and reports the
  proposed semantics' effect on it, labelled as a proposal-side simulation.
- Each #917 trigger has a recorded verdict with the command or query that
  produced it; a "not measurable in this environment" verdict is acceptable and
  must name the missing input from Slice 1's contract.
- The #917 disposition and the consolidated note's finding 3 are updated to cite
  this slice's artifacts.

**Depends on:** Slice 3 (per-call latency export) and Slice 1 (contract fields the
proposal must name); independent of Slices 4–5.

### Slice 7 — `m8b-disposition-closeout` (P3)

**Scope.** The epic's own exit condition, executed against evidence rather than
against the previous note's claims.

- Re-verify all five leaf dispositions at one head, with each disposition linked
  to the artifact that earns it (bench + recorded baseline + tests), and update
  the consolidated [900 note](../research/900-adaptive-model-routing-escalation-economics.md)
  where Slices 2–6 changed the numbers.
- Re-audit the contract itself: confirm the family still touches no
  `packages/*/src` file, the two rsi harnesses still import no product module
  (the three script benches deliberately exercise shipped seams per ground rule 5),
  no learner reads a Goal or writes a Run, and every recorded baseline still
  regenerates — output determinism is test-pinned (`test_report_is_deterministic_run_to_run`,
  `test_payload_has_stable_shape_and_rows`), the checked-in
  [model-routing-baseline.json](../benchmarks/model-routing-baseline.json) and
  [speculative-parallel-baseline.json](../benchmarks/speculative-parallel-baseline.json)
  are re-run through their manual bench workflows.
- Confirm the routing-out story is real: every GRADUATE (zero today, or however
  Slices 2–6 move the leaves) has a named owning milestone and a BACKLOG entry,
  and every INCUBATE/WATCH names a re-evaluation trigger that a reader can act on
  without re-deriving it.
- Close the loop on what the sibling epics borrowed: cross-reference #904/M8-E
  (#933 destination inputs), #905/M8-F (#934 replayed-Invocation procedure, #935
  egress caveat) so the same telemetry handoff is not specified three times.

**Acceptance criteria.**

- Zero un-dispositioned leaves, and each of the five dispositions carries the
  artifact link plus the trigger that would change it.
- Every absence claim in the epic note matches reachable behavior at the closeout
  head — the stale "the #904 harness is not merged" claim is corrected, and
  `scripts/check-doc-links.py` and the citation/ADR gates pass.
- The production-adoption handoff exists outside M8 (Slices 1 and 6 artifacts),
  and the epic's exit sentence — adoption routes to the routing/evaluation owner —
  is evidenced by a link, not by an assertion.
- The tracker's close condition is stated explicitly: the epic closes when the
  child chain's dispositions are re-confirmed and the routed-out work is owned
  outside M8.

**Depends on:** Slices 1–6 (it reconciles their outcomes).

## Dependency graph

```
S1 routing-decision-telemetry-contract   (root; no dependency)
S2 b3-production-eligibility-replay      (root; no dependency — executable today)
S3 replay-corpus-availability            (depends S1, soft)
S4 cascade-criteria-904-signals          (no hard dependency; real-corpus arm depends S3, soft)
S5 corouting-estimator-maintenance-…     (depends S4, hard; real-grid arm depends S3, soft)
S6 seam-widening-and-graduation-precond. (depends S1 and S3, hard)
S7 m8b-disposition-closeout              (depends S1–S6, hard)

Hard edges (upstream must complete first)   Soft edges (may start; finishes with upstream)
  S4 ──> S5 ──> S7                           S1 ──> S3
  S1 ─────────> S6 ──> S7                    S3 ──> S4   (real-corpus arm)
  S3 ─────────> S6                           S3 ──> S5   (real-grid arm)
  S2 ─────────────────> S7
```

S1 is the root: it names the missing input every other leaf cites and gives the
family its owning vehicle. S2 is deliberately second because it is the only slice
executable today with zero new data. S3 converts the shipped ledger into the
corpus the family says is absent. S4 and S5 are the harness upgrades the merged
#904 work unblocked (S5 follows S4's shared metric-definition pattern). S6 is the
graduation gate — half design route-out, half measurement. S7 is the sequential
closeout.

## Deliberate non-goals (and where they route)

| Tempting change | Why it is not an M8-B slice | Routes to |
|---|---|---|
| Making `CostAwareRouter.select` task-conditioned; adding capacity/preference fields to `RouterBudget` | The epic contract forbids an experimental learner becoming the routing authority; #914's candidate policy is a bench policy for exactly this reason | Slice 6's proposal → model-routing/evaluation owner |
| Landing per-decision routing telemetry / a propensity log in `packages/*/src` | Adoption, not exploration; the notes assign it to the routing owner | Slice 1's contract → owning milestone |
| A shipped corpus-scan read surface on `InvocationStore` | New product surface on the effect ledger; needs its own ADR and conformance | Slice 1 + Slice 3 handoff → owner |
| Wiring `VariantSelector.record_outcome` in production | Closes a selection loop; that is routing authority work, and ADR-007 governs it | Slice 1's design question → owning milestone |
| Online exploratory routing against real users, or speculative fan-out as a product path | Explicitly excluded by #916 and #917's own contracts | not routed; out of program scope |
| Live-defect fixes found against M0–M7 invariants | Initiative guardrail 4: they belong under the earliest owning milestone | file/reopen there, not here |
| Fleet/accelerator economics of local vs hosted capacity, batching and KV reuse | Sibling epic #905's leaves #934/#935 own those hypotheses | cross-reference only (Slice 7) |

## Priority labels used here

Nothing in M8 blocks a release, so no slice is P0. P1 marks the slices that
unblock other epics (the telemetry contract, the eligibility replay, the corpus,
the #904 loop closure); P2 the upgrades that refine existing harnesses; P3 the
closeout. The epic's own `priority:P3` label means "nothing declares a dependency
on it", not "unimportant" — ordering is carried by the milestone.

## Validation executed for this planning change

This document adds no code and no tests, so no suite-inventory delta is due
(`docs/testing/inventory-notes/` is unchanged by design). The first round ran
the battery below at `47fe63e70241`; the validation round re-executed every row
at `27903609940` with the outcomes shown:

| Command | Outcome |
|---|---|
| `uv run pytest tests/test_bench_model_routing.py tests/test_bench_outcome_routing.py tests/test_bench_speculative_parallel.py packages/maistro-rsi/tests/test_m8b2_cascade_benchmark_research.py packages/maistro-rsi/tests/test_m8b5_corouting_benchmark_research.py -q` | 154 passed — the family's five landed harnesses still reproduce at this base |
| `uv run pytest packages/maistro-rsi/tests -q -k "m8b or m8e"` | 227 passed — proves the merged #904 harness this plan depends on exists and runs here |
| `uv run pytest packages/maistro-rsi/tests -q -k m8b2` | 37 passed — the Slice 4 target harness, and the command shape its acceptance names |
| Eligibility probe (one-off, not committed): shipped `filter_candidates` over the bench catalog for a complex `Ctx` | band open → 5/5 arms eligible; `min_tier="large"` → 1/5 (`arm0`) — Slice 2's premise is measured, not quoted |
| `git show --name-status` on `b3662bb371 26f13d09f9 02cf95415c 1e6b336ea5 1885c8eda0` | zero `packages/*/src` paths — the epic's no-product-code claim holds |
| `git log --oneline af79968833..HEAD -- …/providers/router.py …/providers/types.py …/router/ \| wc -l` | 0 — the routing seam has not moved under the recorded numbers |
| `grep -n "M8-B" BACKLOG.md ROADMAP.md` | no hits (exit 1) — the handoff vehicle Slice 1 creates does not exist |
| Contract check on `epic-900-slices.json` and the `### Slice N` headings (one-off script) | array of 7; every item exactly `slug`/`title`/`p`; kebab slugs unique; priorities P1×4, P2×2, P3×1; headings == JSON slugs and priorities, in order; every slice has Scope + Acceptance criteria + Depends on; every depends-on reference points to a lower-numbered slice |
| `uv run python scripts/check-doc-links.py` | 0 broken relative links across 3975 markdown files (the extra file is this document) |
| `uv run python scripts/check-{citation-status,adr-index,adr-status-language,backlog-consistency,suite-inventory,retired-guidance,shipped-surface-truth,deployment-claims,contract-markers,compliance,workflow-inventory}.py` | all exit 0 |
| `uv run ruff check .` / `uv run ruff format --check .` | All checks passed / 7929 files already formatted |

**Corrections the validation round made** (each is a place where the first
round's text did not match the tree or the source it cited):

1. The production call site is `ModelChatEgress.complete` (l.571–576), which
   passes neither `task` nor `budget`; `resolve_model_chat_provider` has no
   other production caller. The first round named the resolver without it.
2. The credential outcome loop runs for credential-backed providers only and
   excludes `asyncio.CancelledError`; "every physical provider call" was too
   broad.
3. Ground rule 5 claimed all M8-B harnesses import no `maistro` module. Only
   the two rsi harnesses do; the three `scripts/bench_*.py` benches import
   shipped symbols at runtime by design. Slices 2 and 5 are now specified
   against the convention each actually sits in.
4. Slice 2 named the private `_tier_in_range`; the shipped public entry point
   is `filter_candidates` (l.46).
5. Slice 5 asked for counts "from the prompt-store seam" without noting that
   `InMemoryPromptManager` is in-memory and that the harness cannot import it.
6. Quotes made verbatim: #914's trigger (a GRADUATE, not INCUBATE, trigger,
   with its em-dash clause), #916's "half **this** world's traffic", and the
   distinct wording #915 and #919 each used for the unmerged #904 harness.
7. `litellm_config.yaml` `model_list` spans l.23–144 (entries l.25–144), not
   l.25–62, and the 21st `model_name` is an `openai/*` passthrough.
8. ADR-105's file arrived via #1986; the SDK landed via #2008.
9. `Outcome` spans l.296–367; its sole writer constructs the row at l.1269–1308.
10. The dependency diagram omitted the S1→S6 edge and drew the soft S3→S4 edge
    as hard; it is now an explicit hard/soft edge list.

**Recovery-round corrections.** At `a8130a7101` with the preserved develop merge
from `5d9a3e73b1`, Slice 7 still repeated the blanket no-product-import claim
corrected in ground rule 5. It now distinguishes the two rsi harnesses from the
three script benches. The hard-edge diagram also incorrectly retained S1→S3;
that edge is soft, as Slice 3 and the adjacency list specify. Neither correction
changes the seven slices or their JSON identities. A source search also found
that the router itself constructs the default `RouterBudget()` at l.41; the
call-shape audit now distinguishes that default from caller-supplied budgets.

Recovery validation re-executed after `uv sync --locked --extra dev`: the
five-leaf test set above passed **154** tests, and the package-scoped
`uv run pytest packages/maistro-rsi/tests -x -q -k 'm8b or m8e'` passed **227**
(1660 deselected). The production-seam command `uv run pytest
packages/maistro-core/tests/capabilities/test_model_chat_egress.py
packages/maistro-core/tests/capabilities/test_provider_adapters.py -x -q` passed
**146** tests. The one-off contract check confirmed all seven JSON identities,
exact keys, valid priorities, and matching ordered Markdown scope/acceptance/
dependency sections. A fresh probe using the real filter confirmed 5→1 eligible
arms for all four complex task classes. Source and commit checks confirmed no
package-source changes from the family or this planning work.

Ruff check/format passed (7931 files); the 12 gates in the table plus
`check-model-egress.py` passed. Doc-links found zero broken links in 3977 files;
suite inventory matched all 21 suites (40977 unique node IDs). No tests were
added, so no inventory-note delta is required.
