# 908 slice 2 — `capability-profile-experiment`: per-(agent, capability, intent_class) empirical profile vs no-profile baseline

Part of #908 (epic M8-I, initiative #879); slice issue #2990; slice slug
`capability-profile-experiment` from `docs/planning/epic-908-slices.md` (retired
ledger, recovered from git history at `15d210a18`). Covers leaf families
**A** (empirical capability estimates by task class), **B** (specialist/tool
success-rate learning), and **C** (recurring failure patterns).

## Status

Research instrumentation only. **No profile store lands** — no new module, store,
write API, flag, or product surface ships, and no ADR/spec status advances. The
SPEC-278-shaped `CapabilityProfile` dataclasses live inside the test tree only
(`packages/maistro-core/tests/research/test_m8i_capability_profile_experiment_research.py`);
a boundary test asserts `maistro.capabilities.profile` does not exist in any
shipped package (SPEC-278 and ADR-070426-c4b2 stay **Proposed**; the existing
`maistro.capabilities` package is the unrelated SPEC-184 provider-capability
platform, not this slice's seam).

## Canonical seam and workload

The canonical model is unchanged: `Goal -> Graph -> Run -> NodeRun -> Attempt`.
The experiment reads existing evidence through the shipped read paths and writes
nothing beyond engine-telemetry `Outcome` rows:

- evidence substrate: `InMemoryOutcomeStore` (ADR-057 write gate, `SYSTEM`
  actor), read via `get_task_completion_rate(task_type=...)`, `list_outcomes`,
  and `get_experience_context`;
- variant signal: real `VariantSelector.record_outcome`/`get_stats` (ADR-007);
- run scoring: real `GraphRun.success_rate()` over real `NodeRun` phases;
  per-role summaries via real `NodePerformanceMetrics`;
- promotion-side signal: real `OutcomeEvidenceGauntlet`;
- RCA fields: `Learning.rca_category` / `rca_prevention` / `evidence_run_ids`.

In-process, deterministic, no services required. Reproduce with:

```
uv run pytest packages/maistro-core/tests/research/test_m8i_capability_profile_experiment_research.py
```

Each family's `*_artifact()` function returns the machine-readable experiment
record (metrics, six dimensions, disposition, trigger); the tests pin every
headline number to hand-checked values.

## Fixture honesty

The corpora are deterministic fixtures with ground truth by construction (success
patterns placed by `floor(p * n)`; the thin hotfix class placed adversarially —
alpha's 2 rows succeed, beta's both fail, inverting the true ordering
alpha 0.6 < beta 0.9). They validate the **machinery**; the numbers below are
**not** experimental evidence about real agents or workloads and must never be
quoted as such. The real-experiment procedure is what would move a leaf past
WATCH; each family names its INCUBATE trigger.

## Family A — empirical capability estimates by task class

Declared baseline: **no-profile routing**, in three variants — round-robin,
static default specialist, and the pooled completion-rate winner (read through
the exact declared seam `get_task_completion_rate(task_type="")`, which cannot
see task classes). Evaluation: the same 22 held-out Runs for every policy
(matched Run budget); delegation precision/recall (a decision is correct when
the chosen specialist's true success probability clears 0.7) and analytic
achieved success (mean true probability of the chosen specialists).

| policy | precision | recall | achieved success |
|---|---|---|---|
| round-robin (no profile) | 8/22 = 0.3636 | 0.3636 | 12.5/22 = 0.5682 |
| static default (no profile) | 0/22 = 0.0000 | 0.0000 | 10.8/22 = 0.4909 |
| pooled completion rate (no profile) | 10/22 = 0.4545 | 0.4545 | 12.2/22 = 0.5545 |
| naive empirical profile | 20/22 = 0.9091 | 0.9091 | 18.7/22 = 0.85 |
| empirical profile + declared-prior fallback | 22/22 = 1.0000 | 1.0000 | 19.3/22 = 0.8773 |

Deterministic held-out Runs scored through `GraphRun.success_rate()`: profile
18/22 = 0.8182 vs round-robin 10/22 = 0.4545 at the same budget, with the
leakage guard asserting every training row precedes the held-out split.

**Cold-start starvation check** (thin `hotfix` class, 2 samples each, truth
alpha 0.6 < beta 0.9): the naive profile's 2-sample ordering (alpha 1.0 > beta
0.0) inverts the truth and misroutes both thin-class Runs; the prior-fallback
profile falls back to declared priors (beta 0.6 > alpha 0.5) and routes
correctly. The profile exposes `sample_count` per entry, which is the
starvation-transparency property the pooled rate lacks.

**Six dimensions.** Planning/delegation improvement: precision 1.0 vs
0.4545/0.3636/0.0 at the same budget. Calibration quality: empirical rates equal
world truth on thick classes (max error 0.0); the EMA vehicle converges per the
SPEC-278 AC-8 shape (`8 - 3·0.8^12` after 12 events at 8.0 from a prior of 5).
Stale-belief risk: measured — after beta's migration truth collapses
(0.85 → 0.3), the stale-window profile keeps beta; a recent-window profile
flips to delta (0.6); windowing is the mitigation. Poisoning risk: 10 fabricated
unattributed rows move the estimate 0.90 → 0.933 (+1/30, bounded per row);
blank producer attribution is the marker, `sample_count` the surface. Storage
cost: bounded entries (agents × capabilities × classes) vs 126 outcome rows; no
per-outcome profile storage. Explainability: every entry cites resolving
`run_id`s; thin classes are visible as low `sample_count`.

**Disposition: WATCH.** INCUBATE trigger: a real outcome corpus with populated
`agent_id`/`task_type`/producer provenance showing a precision/recall gain over
no-profile routing at matched budget. GRADUATE would route profile-shaped
adoption to the SPEC-278 owners. Negative findings (first-class): the naive
profile starves thin classes; the pooled rate is structurally task-class-blind.

## Family B — specialist/tool success-rate learning

Declared baseline: **variant success alone** (and the shipped gauntlet as the
promotion-side outcome-evidence check). The corpus diverges by construction:
scribe's prompt variant judges 8.5 (variant success 1.0) while its `web_search`
rows succeed 2/10; factotum's variant judges 5.5 (variant success 0.0) while its
tool rows succeed 17/20 — plus tool-free rows that lift factotum's overall rate
to 27/30, so the specialist-level (0.9) and per-tool (0.85) views measure
different quantities.

Result: the conflated signal (variant success treated as tool competence) ranks
**scribe first — the wrong specialist**; the separated specialist-level and
per-tool estimates both rank factotum first and attribute the failure to
`web_search`. In the delegation-decision framing (route one web_search task;
correct = picked the tool-competent specialist), the conflated signal scores
precision 0 and the separated estimate precision 1; at zero variant samples the
variant signal is empty (round-robin exploration until `min_samples`), while the
separated estimates still read from recorded outcomes. The real `OutcomeEvidenceGauntlet` refuses scribe's capability
claim on outcome evidence (2/10 uses, `success_rate` failed check) and accepts
factotum's — the promotion-side signal does not spend the variant's 1.0.

**Six dimensions.** Improvement: separated ranking correct, conflated inverted.
Calibration quality: variant signal gap 0.8 against tool truth; separated
estimates 0.0 error. Stale-belief risk: `VariantStats` never decays (only
`last_updated` moves) — a stale variant signal persists until fresh records
displace it. Poisoning risk: 5 fabricated rows move scribe 0.2 → 0.467 and the
separation from 0.85 survives; blank producer attribution is the marker.
Storage cost: stats per (prompt, variant) plus bounded profile entries.
Explainability: gauntlet verdicts name failed checks; a BLOCKED capability
entry disappears from `visible_entries()` per the SPEC-278 §5 surfacing rule.

**Disposition: WATCH.** INCUBATE trigger: a real paired variant/tool corpus
measuring how often variant success and tool competence diverge. GRADUATE
routes to the spawner/variant owners and SPEC-278 for profile-shaped adoption.
Negative finding (first-class): variant-as-competence inverts the ranking.

## Family C — recurring failure patterns

Declared baseline: **`get_experience_context`'s flat recent-failures list**.
Corpus (deploy): TimeoutError ×8 (m-fast/bash), RateLimitError ×6, ImportError
×2 (below the 3-occurrence cluster floor). The flat list is recency-ordered:
at its 5-line budget the dominant TimeoutError mode falls out **entirely**,
while the clustered view recovers both modes with verified RCA preventions
(`Learning.rca_category` matched, `evidence_run_ids` resolved against recorded
outcomes) in ≤ the same line budget.

Result at matched context budget: clustered plan applies targeted preventions
(split-bundle / backoff) vs the flat plan's generic mitigations only; held-out
recurrence for the dominant mode drops 6/10 → 1/10; targeted-prevention
coverage 2/2 vs 0/2 (the flat list carries no prevention channel at all).

Retained cases (all asserted):

- **sparse**: a single occurrence yields no mode and no action (no-signal kept);
- **contradictory**: two verified preventions with disagreeing outcome evidence
  withhold the targeted action — recurrence only reaches the generic level
  (3/10, not 1/10). First-class negative finding;
- **poisoned**: a fabricated learning (bogus prevention, non-resolving
  `evidence_run_ids`) displaces the correct prevention when verification is
  off and worsens recurrence 2/10 → 5/10; producer-link verification excludes
  it and the correct prevention applies (1/10);
- **stale-belief**: the training-window cluster stays active after the mode
  stops recurring; the stale flag (recent occurrences == 0) is the consumer's
  guard, not an implicit forever-recommendation.

**Six dimensions.** Improvement: recurrence 6/10 → 1/10 at ≤ flat budget.
Calibration quality: 2 clusters for 2 true modes, 0 spurious. Stale-belief
risk: measured with the flag. Poisoning risk: displacement measured (5/10 vs
1/10) and mitigated by producer-link verification. Storage cost: O(distinct
modes) vs 16 outcome rows. Explainability: every mode cites `run_ids` and its
learning id; unverified preventions are flagged in the rendered context.

**Disposition: WATCH.** INCUBATE trigger: a real failure corpus with
`rca_category`/`rca_prevention` coverage and populated producer provenance.
GRADUATE routes failure-mode adoption to an owner-approved vehicle
(learnings/memory owners) — never executed inside M8.

## Slice-1 dependency status

Slice 1 (`self-write-guardrail-invariants`) has **not** landed: no G1–G18
matrix exists at this head and ADR-070426-9f47 remains Proposed. This slice
honors that dependency without deeming any unimplemented invariant satisfied:
the experiment performs **zero persistence** beyond engine-telemetry `Outcome`
rows through the shipped `SYSTEM`-actor path, and a negative test asserts an
agent-actor self-write under `SYSTEM_MANAGED` fails closed with
`MemoryWriteDenied` leaving the store untouched. No self-model write path is
proposed, exercised, or assumed.

## Boundary recap

- profile vehicle: test-tree only; `maistro.capabilities.profile` asserted absent;
- no store, write API, flag, or product surface; no persistence imports in the
  harness (asserted by AST self-inspection);
- all numbers advisory evidence; routing policies are scoring functions that
  execute nothing;
- dispositions are terminal per leaf (WATCH ×3); the epic-level WATCH
  disposition in `908-persistent-agent-self-models-and-learned-capability-awareness.md`
  is unchanged — per-leaf closeout remains slice 6's job.
