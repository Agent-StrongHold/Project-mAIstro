# #3105 — Prove Explore selection quality and cost in shadow mode

Issue: [#3105](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3105) ·
Parent: [#3097](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3097) ·
Harness: `packages/maistro-core/src/maistro/runs/shadow_evaluation.py` ·
Tests: `packages/maistro-core/tests/runs/test_shadow_evaluation.py`

**Disposition: INCUBATE.** The shadow proof is executed and recorded below;
broader use remains gated on an independent real-traffic holdout, the
PostgreSQL replay/scope/budget proof, and a separate approval decision — none
of which a shadow run can supply, and none of which this document grants.

## What was built

A deterministic, offline shadow harness that compares Explore selection
policies at equal limits on a bounded synthetic workload, and reports the
metrics #3105 names. It never touches the execution spine: no
`Run`/`NodeRun`/`Attempt` is created (a static tripwire with a negative
control enforces the import boundary), and every report carries the
provenance note that shadow logging warrants no counterfactual claims.

The workload carries the three cases #3105 requires: every task has multiple
plausible answers (exactly one survives hidden validation), one *specious*
family has no valid direction (every conclusion there is a false conclusion),
and one low-apparent-value task (`index-shared`) is the shared prerequisite of
two high-value tasks — the known cross-run discovery, resumable only from its
verified artifact.

## Pre-registered bounds (fixed before any episode)

`PreRegisteredBounds` is a frozen module constant; its digest
`6ec48dbcee9ee93598fb6144b00b171dee4604b6677a00ed57010bdd1db48f5a` is recorded
on every report so later edits cannot silently re-read old evidence:

- minimum benefit: challenger verified-decision rate ≥ incumbent + 0.10;
- regression bounds: false-conclusion rate may exceed the incumbent's by at
  most 0.05; verified decisions per dollar must stay ≥ 0.9× the incumbent's;
  duplicate attempts ≤ 1.25× the incumbent's.

Either side having zero surviving decisions is inconclusive, not a benefit.
Verdicts are computed on the final holdout batch only, after
`HoldoutLedger.assert_fresh_final_batch` proves the batch is fresh for the
claim family `explore-selection-quality-cost`. A holdout used to steer a
revision is burned per claim family **by content**: `HoldoutLedger` records
every burned observation's content digest, and `assert_fresh_final_batch`
refuses a final batch that reuses any of them — whether it is the burned
batch itself, an extension of it with more episodes, or the same evidence
re-stamped under fresh artifact digests (a different batch digest launders
nothing). `run_shadow_comparison(..., revision_steered_on=...)` therefore
refuses to finalize a claim on a batch that steered its own revision, refuses
identical exploration and holdout seeds (they would replay the same episodes,
so the holdout could not be independent of steering), and duplicated
observations are counted by content digest — re-stamping a duplicate with a
new artifact digest changes the batch digest without ever manufacturing a
second independent observation.

## Executed run

`workload seed 20261218` (digest `947027721e6c…`), exploration batch seed
`explore-20261218-a`, final holdout batch seed `holdout-20261218-final`,
200 episodes per policy per batch, one lane, equal limits
(12 attempts, verifier capacity 5) and the fixed cost model
(attempt $0.02/30 s, verdict $0.05/20 s, coordination $0.01/5 s). Full report
digests: holdout batch `055a8b060034`, 800 independent observations, 0
steered batches, `broader_use_authorized=False`.

Final holdout batch (verdicts are computed here, against the incumbent):

| policy | verified rate | false rate | decisive / Run | decisive / $ | verified / $ | median time to surviving decision | verifier coverage |
|---|---|---|---|---|---|---|---|
| best-branch-first (incumbent) | 0.285 | 0.943 | 5.000 | 10.948 | 0.624 | 280 s | 0.619 |
| uniform-eligible-random | 0.665 | 0.765 | 3.305 | 11.024 | 2.218 | 150 s | 0.720 |
| prerequisite-lookahead | 1.000 | 0.424 | 2.475 | 9.114 | 3.683 | 210 s | 1.000 |
| contextual-thompson | 0.440 | 0.899 | 4.420 | 11.171 | 1.112 | 250 s | 0.636 |

Verdicts vs the incumbent under the pre-registered bounds:
`contextual-thompson=benefit-confirmed prerequisite-lookahead=benefit-confirmed
uniform-eligible-random=benefit-confirmed` — all three clear the +0.10
verified-rate bar on this holdout draw, none trips a regression bound.

Exploration batch (same seeds, where steering would happen; recorded for
transparency, never used for the verdicts): incumbent 0.255, uniform 0.675,
lookahead 0.995, thompson 0.370 verified rate — batch variance between the
two batches is visible and is exactly why the verdict uses one designated
final batch.

Concurrency experiment (separate, 100 episodes per policy per mode, 2 lanes):

| policy / mode | verified rate | duplicate attempts | coordination events | cost |
|---|---|---|---|---|
| best-branch-first / one-lane | 0.380 | 0 | 0 | $44.56 |
| best-branch-first / competing | 0.110 | 571 | 571 | $53.55 |
| best-branch-first / complementary | 0.360 | 0 | 503 | $50.00 |
| prerequisite-lookahead / one-lane | 0.990 | 0 | 0 | $27.37 |
| prerequisite-lookahead / competing | 0.910 | 350 | 350 | $36.20 |
| prerequisite-lookahead / complementary | 0.410 | 0 | 478 | $47.10 |
| uniform-eligible-random / competing | 0.630 | 43 | 43 | $32.12 |
| contextual-thompson / competing | 0.410 | 172 | 172 | $39.81 |

## Findings

Coordination cost is charged only over lanes that actually attempt: when the
attempt budget runs out mid-round, the lanes beyond the remaining budget
never attempt, so their collisions are not arbitration events (a regression
guard pins `coordination_events == duplicate_attempts` across every policy
and episode in competing mode; the pre-fix harness charged 12 events over 9
duplicate attempts for the incumbent at 5 lanes). The run recorded above was
re-executed after that fix and reproduces the same tables byte for byte —
its 2-lane arrangement never truncates a round.

1. **The incumbent loses to everything on this workload.** Best-branch-first
   buys the specious family first (apparent 0.90), converts most of its
   verifier capacity into false conclusions (false rate 0.943), and reaches a
   surviving decision latest (median 280 s) at the highest cost. A selector
   with no mechanism against plausible-but-directionless branches fails the
   no-valid-direction case #3105 planted.
2. **The cross-run discovery is worth the detour.** The deterministic
   prerequisite-lookahead verifies in 100% of holdout episodes at the lowest
   fully loaded cost by unlocking `index-shared` first and realizing the
   unlock investment before chasing apparent value — the only policy whose
   verifier coverage reaches 1.0 (its decisions are worth validating).
3. **Uncoordinated lanes are the expensive shape.** Competing lanes collide
   on the same highest-apparent branch (571 duplicate attempts for the
   deterministic incumbent, each paying coordination arbitration), which
   drops its verified rate from 0.380 to 0.110. Complementary lanes pay claim
   sync but never duplicate — except that partitioning starves the critical
   prerequisite path for the lookahead policy (0.990 → 0.410 verified), so
   lane arrangement interacts with the dependency structure rather than being
   uniformly good.
4. **Verdicts are batch-scoped.** At a 40-episode batch with the test seeds,
   contextual-thompson lands REGRESSION (verified per dollar dips below the
   incumbent's floor); at this 200-episode holdout it lands
   benefit-confirmed. Both are recorded; neither authorizes anything, and a
   claim family that steered a revision must re-run on a fresh final batch —
   which is the hygiene rule the ledger enforces mechanically.

## What this proof does not establish

Shadow evidence on a synthetic workload cannot establish broader use. Per
#3105, broader use requires an independent real-traffic holdout, the
PostgreSQL replay/scope/budget proof, and a separate approval decision; the
harness reports `broader_use_authorized=False` unconditionally, and the
external items of `BroaderUseRequirements` are `False` in every report it can
produce. The selection-policy verdicts above decide only whether a strategy
has earned a real-traffic pilot — not the pilot itself.

## Reproduction

```
uv run python - <<'PY'
from maistro.runs.shadow_evaluation import (
    DEFAULT_COST_MODEL, DEFAULT_LIMITS, bounded_synthetic_workload,
    run_shadow_comparison, run_concurrency_experiment,
)
workload = bounded_synthetic_workload(20261218)
report = run_shadow_comparison(
    workload, DEFAULT_COST_MODEL, DEFAULT_LIMITS,
    exploration_seed="explore-20261218-a",
    holdout_seed="holdout-20261218-final", episodes=200,
)
print(report)
lanes = run_concurrency_experiment(
    workload, DEFAULT_COST_MODEL, DEFAULT_LIMITS,
    seed="lanes-20261218", episodes=100, lanes=2,
)
print(lanes)
PY
```

Deterministic: the same seeds rebuild the same reports byte for byte
(`test_comparison_is_reproducible_under_fixed_seeds`).
