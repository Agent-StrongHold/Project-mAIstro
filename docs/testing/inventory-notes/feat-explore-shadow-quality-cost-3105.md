---
inventory-delta:
  packages/maistro-core/tests: +37
---
# Shadow-mode quality/cost proof for Explore selection (#3105)

One delta, an addition; no test was removed or renamed.

`packages/maistro-core/tests` (+37): `tests/runs/test_shadow_evaluation.py` —
the test module for the new shadow-evaluation harness
(`packages/maistro-core/src/maistro/runs/shadow_evaluation.py`). Coverage of
the harness is 98% of lines; the 12 uncovered lines are defensive raises and
guard breaks (KeyError paths, workload-contract violations, empty-pick
breaks).

The 37 cases pin the four behaviors #3105 names:

- the shadow boundary: a static AST tripwire proves the harness never
  references `Run`/`NodeRun`/`Attempt`/`RunStore` (with a tmp_path negative
  control so a green run is a real scan, not a vacuous one), plus the
  provenance note carried on every report;
- equal limits and denominators: identical batch shape for every policy,
  byte-for-byte reproducibility under fixed seeds, episode independence (a
  regression guard for the RNG seed omitting the episode index), inconclusive
  episodes never leaving a denominator, and fully loaded cost/time
  reconciling exactly against attempt + verdict + coordination counters;
- the comparison: the incumbent buys the no-valid-direction trap and pays in
  false conclusions, time and cost; the prerequisite-lookahead realizes the
  cross-run discovery; verdicts recompute exactly from holdout metrics under
  the pre-registered bounds, with each verdict branch (benefit, three
  regressions, both inconclusive shapes) reachable from synthetic metrics;
- holdout hygiene and broader use: duplicated observations counted by content
  digest (re-stamped artifact digests change the batch digest but never
  manufacture independence), steering burns a holdout for its claim family
  *by content* — a final batch that extends, re-envelopes or re-stamps a
  steered batch is refused even under a new batch digest — identical
  exploration and holdout seeds are refused (they would replay the same
  episodes), the comparison refuses to finalize on a steered holdout, and no
  shadow report ever authorizes broader use;
- the concurrency experiment: one-lane never coordinates, complementary lanes
  sync, competing lanes collide; the lane count reaches the episodes; and a
  regression guard that competing-mode arbitration is charged only over
  lanes that actually attempt — when the attempt budget truncates a round,
  `coordination_events` must equal `duplicate_attempts` for every policy and
  episode (the pre-fix harness charged 12 events over 9 duplicate attempts
  for the incumbent at 5 lanes, inflating the fully loaded cost).

Three cases are deliberately seeded to today's deterministic draws — the
incumbent's trap loss, the lookahead's benefit confirmation, and Thompson's
REGRESSION at the 40-episode batch (the docstring records that the same
configuration lands INCONCLUSIVE at 200 episodes). A calibration change to
the harness shows up as a test failure, not as a silently different proof.
