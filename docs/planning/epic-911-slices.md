# Epic #911 Slice Plan: Optimization, Search, Program Synthesis, and Learned Improvement Methods

**Epic:** #911 — [EPIC M8-L] Explore optimization, search, program synthesis, and learned improvement methods
**Parent Initiative:** #879
**Milestone:** M8 — Exploratory research and graduation
**Status:** Planning (WATCH disposition at epic level per research plan)

---

## Overview

This epic decomposes into **8 research slices** (A–H), each corresponding to a candidate family from the research plan. Each slice is a **bounded research leaf** that must end in one of four dispositions: **GRADUATE**, **INCUBATE**, **REJECT**, or **WATCH**. Per the epic contract, no slice may become a second promotion authority — all candidates flow through `maistro.governance.promotion` (ADR-100126-a9c4).

**Comparison dimensions** (required for every slice):
1. **Improvement yield** — measurable delta vs. manual iteration baseline
2. **Sample efficiency** — evaluations required to reach a quality threshold
3. **Gaming susceptibility** — does the method optimize the proxy or the true objective?
4. **Reproducibility** — fixed seed / fixed budget yields stable ordering
5. **Compute cost** — wall-clock and token spend at matched evaluation budget
6. **Generalization** — performance on held-out task families beyond the optimization set

**Common infrastructure** (shared across slices):
- Evaluation budget accounting via `maistro.eval_workspace` (lineage: `run_id`/`node_run_id`/`attempt_id`)
- Promotion gate: `maistro.governance.promotion.PromotionContract` (evidence, own-constitution, self-approval, staleness, no-op)
- Benchmark harnesses: `maistro_evolve.benchmarks` (proxy: ifeval/bfcl/swebench/terminalbench/tau_bench/gaia)
- Archive/retention: `maistro_evolve.archive` (immutable, historical-regression gate)

---

## Slice A: Evolutionary Graph/Prompt Search

**Priority:** P0 — highest leverage; `maistro-evolve` already evolves pipeline genomes

### Scope
- Extend `maistro-evolve` genome evolution to **Graph/Node templates** (`maistro.graph` lifecycle `"candidate"` → `promote_audited`) and **Prompts** (unlabeled → `production` label)
- Define genome encodings for Graph topology, Node configs, and Prompt templates
- Run evolutionary tournaments (Elo + crossover + mutation + diversity) against the frozen `FitnessTermWeights` (eval 0.65, cost 0.15, latency 0.10, diversity 0.05, Elo 0.05)
- Compare against **manual iteration baseline** at matched evaluation budget

### Dependencies
- None (builds on existing `maistro-evolve` experimental substrate per ADR-088)

### Acceptance Criteria
- [ ] Genome encoding for Graph templates and Prompts implemented and tested
- [ ] Evolutionary tournament executes end-to-end for each family without tripping archive retention gate's historical-regression block
- [ ] Improvement yield, sample efficiency, gaming susceptibility, reproducibility, compute cost, and generalization measured and reported vs. manual baseline
- [ ] Disposition (GRADUATE/INCUBATE/REJECT/WATCH) documented with evidence

### Risk Notes
- Gaming risk: evolutionary search may overfit proxy benchmarks (ifeval/bfcl/swebench) — held-out real benchmarks (terminalbench, tau_bench) are the guardrail
- Archive retention gate blocks promotions that regress prior scenarios unless `GovernanceDecision` changes the objective

---

## Slice B: Bayesian / Black-Box Optimization

**Priority:** P1 — addresses sample efficiency failure mode of naive mutation loops

### Scope
- Introduce Optuna/Skopt/Botorch as a **dependency** (new external-library adoption per ADR-039)
- Plug into `maistro-evolve` fitness evaluation loop as an **alternative search strategy** (replaces random/mutation proposal)
- Benchmark: swebench/terminalbench-class runs are the expensive black-box fitness
- Compare against **random/mutation search baseline** at matched evaluation count

### Dependencies
- ADR-039 external-library adoption review for Optuna (or selected BO library)
- Slice A (genome encoding) for search space definition

### Acceptance Criteria
- [ ] BO library adopted and integrated into evolve fitness evaluation loop
- [ ] Search space defined for at least one family (genomes, templates, or prompts)
- [ ] Quality at matched evaluation count measured and reported vs. random/mutation baseline
- [ ] Sample efficiency gain (or lack thereof) quantified
- [ ] Disposition documented with evidence

### Risk Notes
- BO assumes a smooth(ish) objective; LLM-eval fitness is noisy — may not outperform simple mutation
- Dependency adds supply-chain surface; must pass ADR-039 maintainer-signal gate

---

## Slice C: Program / Prompt Synthesis

**Priority:** P2 — partial (RSI writes code patches via LLM fixer loops; prompt synthesis absent)

### Scope
- **Program synthesis**: systematize RSI LLM fixer loops (`maistro_rsi.local_loop`, `code_fixer`) into a synthesis pipeline that proposes, verifies, and promotes patches under the containment surface (`sensitive_paths`)
- **Prompt synthesis**: new capability — generate prompt candidates from specification/examples, evaluate against proxy benchmarks, promote via `maistro.prompts.store`
- Both must stay under `PromotionContract` fences (evidence Run id, own-constitution, self-approval, staleness, no-op)
- Risk focus: **gaming susceptibility** — synthesized prompts/codes gaming their own proxy judges

### Dependencies
- RSI containment surface (`maistro_rsi.sensitive_paths`, `promotion_review`) — already shipped
- Prompt store (`maistro.prompts.store`) — must accept synthesized candidates as `CandidateChange`

### Acceptance Criteria
- [ ] Program synthesis pipeline produces patches that pass `Scorecard` gates at rate ≥ manual baseline
- [ ] Prompt synthesis generates candidates that improve over manual iteration on held-out benchmarks
- [ ] Gaming susceptibility measured: proxy-judge overfit vs. held-out performance gap quantified
- [ ] Disposition documented with evidence

### Risk Notes
- RSI fixer loops are not systematic synthesis — this slice may require significant refactoring
- Prompt synthesis has no prior art in the repo; high uncertainty

---

## Slice D: RL / Preference Optimization from Run Outcomes

**Priority:** P1 — consumes canonical Run outcomes; RLPHD predictor already shipped

### Scope
- Extend **RLPHD** (`maistro.security.sentinel.rlphd.RlphdModel`) from a *predictor of human approval* to a *preference optimizer* that proposes improvements
- Use canonical Run outcomes (`Goal → Graph → Run → NodeRun → Attempt`) as the reward signal
- Implement **uncertainty band** (currently only in simulation scripts: `rlphd_band_sim.py`, `rlphd_cold_start_sim.py`, `rlphd_two_tier_sim.py`) in the shipped model
- Must stay under **self-approval fence**: RLPHD remains a predictor feeding `PromotionApproval`, never the deciding authority (ADR-100126-a9c4)
- Learnings gauntlet (`maistro.memory.learnings`) promotes on retrieval evidence, not optimization — this slice must not conflate the two

### Dependencies
- RLPHD model and simulation scripts (already shipped)
- `maistro.governance.promotion` contract (ADR-100126-a9c4) — self-approval fence is non-negotiable
- Canonical Run outcome store (ADR-017, ADR-083126-5e62)

### Acceptance Criteria
- [ ] Uncertainty band implemented in shipped RLPHD model (not just simulation)
- [ ] Preference optimization loop consumes Run outcomes and proposes candidates via `PromotionContract`
- [ ] Improvement yield measured vs. RLPHD-as-predictor baseline
- [ ] Self-approval fence verified: no candidate promoted without independent `PromotionApproval`
- [ ] Disposition documented with evidence

### Risk Notes
- RLPHD is explicitly a *predictor* in the current architecture; repurposing it as an optimizer is a significant architectural shift
- Must not create a second promotion path — all candidates must flow through `PromotionContract`

---

## Slice E: Multi-Objective Optimization (Quality / Cost / Latency)

**Priority:** P1 — Pareto vs. scalarized weights is a fundamental architectural question

### Scope
- Current state: `FitnessTermWeights` scalarizes cost/latency into fixed weights; `CostAwareRouter` and `maistro.router` do multi-factor *selection* at inference, not multi-objective *search*
- Implement **Pareto-front machinery** (non-dominated sorting, hypervolume, ε-indicator) for evolve tournaments
- Compare **Pareto-based selection** vs. **scalarized weights** on the quality/cost/latency front at equal evaluation budget
- Candidate seam: evolve's tournament (`EloTournament`, `EvolutionCycle`)

### Dependencies
- Slice A (genome encoding and tournament infrastructure)
- No new dependencies (algorithmic only)

### Acceptance Criteria
- [ ] Pareto-front machinery integrated into `EvolutionCycle` / tournament selection
- [ ] Quality/cost/latency Pareto front computed and visualized for each campaign
- [ ] Pareto selection vs. scalarized weights compared at matched evaluation budget
- [ ] Does Pareto dominate? Quantified answer required
- [ ] Disposition documented with evidence

### Risk Notes
- Multi-objective optimization increases computational overhead per generation
- Decision: if Pareto does not dominate at equal budget, scalarized weights remain justified

---

## Slice F: Search Over Tool / Delegation Policies

**Priority:** P2 — high gaming susceptibility risk

### Scope
- Policy surfaces: `maistro.policy` (engine/gate/rules), router (filter→score→rank), skills catalog
- Define **policy genome** encoding: tool allowlists, delegation rules, router weight profiles, skill enablement
- Search over policy genomes using evolutionary or BO methods (reuse Slice A/B infrastructure)
- **Headline risk**: gaming susceptibility — a delegation policy optimized against a proxy benchmark can learn to route *around* evaluation rather than *through* it

### Dependencies
- Slice A (evolutionary infrastructure) or Slice B (BO infrastructure)
- Policy/routing/skill surfaces must accept `CandidateChange` for policy genomes

### Acceptance Criteria
- [ ] Policy genome encoding defined and tested
- [ ] Search over policy space executes without routing around evaluation (gaming check)
- [ ] Gaming susceptibility measured: proxy benchmark score vs. held-out / adversarial benchmark gap
- [ ] If gaming detected, mitigation documented (e.g., adversarial evaluation, held-out policy validation)
- [ ] Disposition documented with evidence

### Risk Notes
- **Highest gaming risk** of all slices — a policy that routes easy tasks to strong models and hard tasks to weak models will score well on proxy but fail in production
- Must include adversarial evaluation in the comparison dimensions

---

## Slice G: Archive / Novelty Methods

**Priority:** P1 — experimental substrate exists (`maistro_evolve.archive`, `diversity.py`)

### Scope
- `maistro_evolve.archive`: immutable append-only candidate archive with **historical-retention gate** (prior-scenario regression blocks promotion unless `GovernanceDecision` changes objective)
- `diversity.py`: diversity bonus term in `FitnessTermWeights` (0.05)
- Explore: **novelty search** (behavioral characterization → novelty metric), **quality-diversity** (MAP-Elites), **complementarity objectives** (beyond diversity bonus)
- **Missing-evidence credit** is already pessimistic (0.0, per #853) — verify this holds under novelty search

### Dependencies
- Slice A (evolutionary infrastructure)
- Archive and diversity modules already shipped (experimental per ADR-088)

### Acceptance Criteria
- [ ] Novelty search / quality-diversity algorithm integrated into evolve tournament
- [ ] Historical-retention gate verified: no promotion regresses prior scenarios without `GovernanceDecision`
- [ ] Missing-evidence pessimistic credit (0.0) verified under novelty search
- [ ] Improvement yield and generalization measured vs. fitness-only baseline
- [ ] Disposition documented with evidence

### Risk Notes
- Novelty search can drift arbitrarily far from the true objective — historical-retention gate is the primary guardrail
- Archive growth is unbounded; retention policy must be explicit

---

## Slice H: Transfer of Improvements Across Task Families

**Priority:** P2 — generalization beyond optimization set is the deciding metric

### Scope
- Current state: Learnings retrieve across orgs by embedding similarity with gauntlet promotion; **nothing transfers an optimized genome or prompt across task families**
- Define **task family embedding** (benchmark suite → feature vector)
- Implement **transfer protocol**: optimized artifact (genome, prompt, policy) + source family → target family adaptation + evaluation
- Measure **generalization**: performance on held-out task families vs. optimization-set families

### Dependencies
- Slice A (optimized genomes/prompts to transfer)
- Learnings embedding infrastructure (`maistro.memory.learnings` retrieval)
- Benchmark suite taxonomy (to define task families)

### Acceptance Criteria
- [ ] Task family embedding defined and benchmark suites clustered
- [ ] Transfer protocol executes: source artifact → adaptation → target evaluation
- [ ] Generalization measured: held-out family performance vs. optimization-set performance
- [ ] Transfer sample efficiency measured (evaluations on target family to reach threshold)
- [ ] Disposition documented with evidence

### Risk Notes
- Negative findings (transfer fails) are first-class results per initiative guardrail 3
- Requires a diverse benchmark suite taxonomy — may need to extend `maistro_evolve.benchmarks`

---

## Dependency Order

```
Slice A (Evolutionary Graph/Prompt Search)          ← Foundation
    │
    ├─→ Slice B (Bayesian/Black-Box Optimization)   ← Needs search space from A
    ├─→ Slice E (Multi-Objective Optimization)      ← Needs tournament from A
    ├─→ Slice F (Search Over Tool/Delegation Policies) ← Needs A or B
    └─→ Slice G (Archive/Novelty Methods)           ← Needs archive/diversity from A

Slice C (Program/Prompt Synthesis)                  ← Independent (RSI + prompt store)
    │
Slice D (RL/Preference Optimization)                ← Independent (RLPHD + governance)
    │
Slice H (Transfer Across Task Families)             ← Needs optimized artifacts from A/C
```

**Recommended execution order:** A → (B, E, G in parallel) → F → (C, D in parallel) → H

---

## Epic Exit Criteria

The epic is **done** when:
- [ ] All 8 slices (A–H) carry a documented disposition (GRADUATE / INCUBATE / REJECT / WATCH)
- [ ] Every slice reports all 6 comparison dimensions with evidence
- [ ] Any GRADUATE result has a production adoption path through `maistro.governance.promotion` (ADR-100126-a9c4) — **never self-authorized**
- [ ] No slice introduces a second promotion authority, a competing scheduler, or a bypass of the `PromotionContract` fences

---

## Notes

- This is a **research epic** — the deliverable is *evidence*, not product code. Slices that GRADUATE become implementation work in M4 governed-improvement.
- The research plan document (`docs/research/911-optimization-search-synthesis-learned-improvement.md`) is the canonical reference; this slice plan operationalizes it.
- All slices are **WATCH** at epic level until individual dispositions are recorded.
- Negative findings (REJECT) are first-class results and do not indicate failure of the epic.