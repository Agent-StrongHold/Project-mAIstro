# EPIC M8 (#878) decomposition — slice plan

Epic: [#878](https://github.com/Agent-StrongHold/Project-mAIstro/issues/878) —
"[MILESTONE M8] Exploratory research, prototyping, and evidence-driven technology bets"
(milestone M8, priority P3, area architecture, parent program #453,
steering initiative #879).

This plan was produced at base `47fe63e702418` by reading the milestone tracker,
its steering initiative (#879), the research README (`docs/research/README.md`),
every reachable research note and its disposition, the research contract in the
README, the BACKLOG, and the ROADMAP. It does **not** implement any research;
it decomposes the milestone's own contract — disciplined exploratory research
with documented terminal dispositions per leaf — into sequenced slices the
backlog can carry.

## State at the decomposition base (evidence, not assumptions)

Re-verified at `47fe63e702418`:

- **Thirteen research families exist** under M8, filed as M8-A through M8-M.
  M8-A (advanced verification, #880) is the initial and largest family with
  16 leaves. M8-B through M8-M cover model routing (#900), memory/retrieval
  (#901), planning/graph synthesis (#903), uncertainty/calibration (#904),
  inference systems (#905), information-flow security (#906), autonomous SWE
  (#907), self-models (#908), generative UI (#909), knowledge acquisition
  (#910), optimization (#911), and multi-agent delegation (#912).
- **Dispositions are mixed.** Per `docs/research/README.md` at this head:
  2 leaves hold GRADUATE (#882 invocation effect/idempotency, #893 stateful
  API workflows); 7 are INCUBATE (#881, #894, #896, #914, #916, #928, #929);
  the rest are WATCH; none are REJECT. Several families (M8-G through M8-M)
  have research notes at the family/epic level with per-leaf WATCH but no
  individual leaf notes yet exist for many of their children.
- **The research contract is defined** in `docs/research/README.md` with 8
  required elements per leaf: hypothesis, real MAIstro seam, comparison
  baseline, success/failure metrics, cost estimate, trust-boundary
  implications, reproducible artifacts, and one terminal disposition.
- **The research infrastructure is real.** `formal/` ships a Hypothesis
  conformance suite (I1–I29, PR-gated plus nightly profile);
  `packages/maistro-rsi/tests/test_m8*_research.py` provides harness-only
  test artifacts; several leaves have their own harnesses or experiments.
- **Production adoption routing is explicit.** A GRADUATE result does not
  authorize production adoption inside M8; it routes to the earliest owning
  milestone/initiative and passes normal architecture/evidence gates.
- **The milestone closes when its child chain closes.** Per the reopen
  comment (2026-10-23): "epic/milestone/initiative trackers close only when
  their child chain closes." The initiative #879 is not complete because
  child issues include open items.

## Slices (dependency order)

### Slice 1 — `m8-research-contract-compliance-audit` (P1)

Audit every research note in `docs/research/` against the 8-point research
contract and record compliance gaps.

Scope:

- enumerate every research note listed in the README index table;
- for each note, check whether it documents: (1) concrete hypothesis,
  (2) real MAIstro seam/workload, (3) comparison baseline, (4) success/failure
  metrics, (5) implementation/operational cost estimate, (6) trust-boundary
  implications, (7) reproducible artifacts or benchmark procedure, (8) one
  terminal disposition from {GRADUATE, INCUBATE, REJECT, WATCH};
- record each gap as a finding with the note path and missing element;
- do not fix gaps (that is per-family work in slices 2–5); this slice
  produces the audit artifact only;
- verify the README index table is complete: every note file in
  `docs/research/` matching the M8 leaf numbering (880–935, 2121) appears in
  the index, and no stale entries reference removed files.

Acceptance criteria:

- an audit report exists (as a planning doc or research note addendum) with
  a row per research note and a column per contract element, scored as
  present/partial/absent;
- the README index completeness check passes (no orphaned notes, no stale
  entries);
- no production code changes; no new research notes are created.

Depends on: nothing (purely a read-only audit of existing artifacts).

### Slice 2 — `m8-verification-assurance-closeout` (P1)

Drive the M8-A advanced verification and assurance family (#880, leaves
#881–#897 + #918) to documented terminal dispositions per leaf.

Scope:

- use the contract-compliance audit (Slice 1) to identify gaps in M8-A leaf
  notes; fill the gaps or record explicit deferrals with reasons;
- for each leaf that remains INCUBATE, record the concrete next-evidence
  requirement that would move it to GRADUATE or REJECT;
- for each leaf that remains WATCH, record the reassessment trigger
  (external technology readiness, CI capacity, dependency availability);
- for GRADUATE leaves (#882, #893), verify that production adoption routing
  is explicit: which milestone/initiative owns the production change, and
  what ADR/spec vehicle carries it;
- reconcile the M8-A epic note (`docs/research/880-advanced-verification-assurance.md`)
  with current leaf states: the baseline audit's freshness disclaimer, the
  mutation-testing and contract-fuzzing gaps it names, and the canonical
  seams table;
- ensure no leaf disposition contradicts the research note's evidence
  (e.g., a GRADUATE disposition on a note whose own evidence is incomplete).

Acceptance criteria:

- every M8-A leaf (#881–#897, #918) carries one of {GRADUATE, INCUBATE,
  REJECT, WATCH} with an artifact link in the research README index;
- GRADUATE leaves name their production owner and routing vehicle;
- INCUBATE leaves name their next required evidence;
- WATCH leaves name their reassessment trigger;
- the M8-A epic note's freshness section reflects the current tree state.

Depends on: Slice 1 (audit identifies gaps to fill).

### Slice 3 — `m8-routing-inference-closeout` (P2)

Drive the M8-B adaptive model routing (#900, leaves #914–#919) and M8-F
inference systems (#905, leaves #934–#935, #2121) families to terminal
dispositions. These families are closely related: both concern model
selection, routing economics, and inference infrastructure.

Scope:

- M8-B leaves: task-conditioned routing (#914, INCUBATE), cheap-model
  cascades (#915, WATCH), contextual-bandit routing (#916, INCUBATE),
  speculative parallel calls (#917, WATCH), prompt-model co-routing
  (#919, WATCH) — fill contract gaps, record next-evidence or triggers;
- M8-F leaves: heterogeneous fleet benchmark (#934, WATCH), cross-agent
  batching/KV reuse (#935, WATCH), GPU-rental arbitrage (#2121, WATCH/no-go)
  — fill contract gaps, record reassessment triggers;
- check whether any M8-B or M8-F leaf's evidence overlaps with or
  contradicts the other family; record cross-references;
- verify that no leaf proposes a second scheduling authority or routing
  path that bypasses the canonical `Goal -> Graph -> Run -> NodeRun ->
  Attempt` execution model.

Acceptance criteria:

- every M8-B and M8-F leaf carries a terminal disposition with artifact
  link in the research README index;
- INCUBATE leaves name their next required evidence;
- WATCH leaves name their reassessment trigger;
- cross-family overlap or contradiction is recorded if found.

Depends on: Slice 1 (audit); independent of Slice 2.

### Slice 4 — `m8-cognition-families-closeout` (P2)

Drive the M8-C memory/retrieval (#901, leaves #920–#924), M8-D planning/
graph synthesis (#903, leaves #925–#929), and M8-E uncertainty/calibration
(#904, leaves #930–#933) families to terminal dispositions.

Scope:

- M8-C leaves: hybrid vector+graph retrieval (#920), reranking/query
  rewriting (#921), adaptive context budgeting (#922), episodic
  consolidation (#923), provenance/trust memory selection (#924) — all
  WATCH; fill contract gaps, record reassessment triggers;
- M8-D leaves: planning strategy benchmark (#925), graph synthesis from
  Goals (#926), observation-driven replanning (#927), bounded plan search
  (#928, INCUBATE), graph pattern induction (#929, INCUBATE) — fill gaps,
  record next-evidence for INCUBATE leaves;
- M8-E leaves: answer-variation uncertainty signals (#930, WATCH),
  historical outcome calibration (#931, WATCH), plus any remaining leaves
  (#932, #933) — fill contract gaps;
- verify memory-family leaves do not propose changes to the canonical
  memory scope model (`maistro.memory.scopes`, ADR-013/080) without
  explicit routing to the memory-owning milestone.

Acceptance criteria:

- every M8-C, M8-D, M8-E leaf carries a terminal disposition with artifact
  link;
- INCUBATE leaves name their next required evidence;
- WATCH leaves name their reassessment trigger;
- no leaf redefines canonical memory or planning authority.

Depends on: Slice 1 (audit); independent of Slices 2–3.

### Slice 5 — `m8-emerging-directions-disposition` (P2)

Drive the M8-G through M8-M families — information-flow security (#906),
autonomous SWE (#907), self-models (#908), generative UI (#909), knowledge
acquisition (#910), optimization (#911), multi-agent delegation (#912) —
to terminal dispositions at the family/epic level and per-leaf where notes
exist.

Scope:

- these families are largely at WATCH with family-level notes; verify each
  family note documents the research question, the candidate directions
  investigated, and the WATCH trigger for reassessment;
- M8-I (#908) already has its own decomposition (`docs/planning/epic-908-slices.md`);
  verify its slices are consistent with this milestone-level plan and that
  its per-leaf dispositions feed back into the research README index;
- for families with no leaf-level notes yet, record whether the family note
  is sufficient for WATCH or whether leaf-level investigation is needed
  before the family can be dispositioned;
- verify guardrail compliance: no research prototype has become a canonical
  authority by accident (guardrail 1), and no benchmark-only adoption has
  occurred (guardrail 5).

Acceptance criteria:

- every M8-G through M8-M family note documents its WATCH trigger or
  records a more specific disposition;
- M8-I's own slice plan is reconciled with this milestone decomposition;
- no family introduces a competing execution, memory, or security authority;
- guardrail compliance is verified (no accidental canonical authority).

Depends on: Slice 1 (audit); independent of Slices 2–4.

### Slice 6 — `m8-milestone-reconciliation-closeout` (P3)

**Milestone exit**: reconcile all family dispositions, route GRADUATE
leaves, update the research README, and produce the milestone closeout
evidence.

Scope:

- reconcile `docs/research/README.md` with the executed slice outcomes:
  every leaf and family carries a terminal disposition; the index table
  matches the files on disk; the disposition summary paragraph is current;
- for every GRADUATE leaf across all families, verify production adoption
  routing is explicit: the owning milestone/initiative, the ADR/spec
  vehicle, and the acceptance criteria that must be met;
- state remaining limits truthfully: families that stayed at WATCH with
  their reassessment triggers, INCUBATE families with their next-evidence
  requirements, and any defects discovered during research that route to
  M0–M7 milestones per guardrail 4;
- verify the milestone tracker's own acceptance criteria are satisfied:
  research question answered (per leaf), contract upheld (8-point audit
  clean or gaps recorded), exit condition met (all leaves dispositioned);
- produce a closeout summary that the initiative #879 can reference.

Acceptance criteria:

- zero un-dispositioned leaves across all 13 families;
- the research README index is complete and current (doc-links gate passes;
  no stale absence claims);
- every GRADUATE names its production owner and ADR/spec vehicle;
- the milestone tracker's acceptance criteria are each mapped to evidence;
- initiative #879's closeout can reference this summary.

Depends on: Slices 1–5 (it reconciles their outcomes into the milestone
record).

## Dependency graph

```
S1 contract-compliance-audit ──→ S2 verification-assurance-closeout ──┐
                             ├─→ S3 routing-inference-closeout ─────┤
                             ├─→ S4 cognition-families-closeout ────┼─→ S6 milestone-reconciliation
                             └─→ S5 emerging-directions-disposition ┘
```

S1 is the hard prerequisite (audit before remediation). S2–S5 are mutually
independent and may proceed in parallel. S6 is the sequential closeout that
reconciles all prior slices. The milestone remains open until S6 records
per-leaf dispositions across all 13 families.
