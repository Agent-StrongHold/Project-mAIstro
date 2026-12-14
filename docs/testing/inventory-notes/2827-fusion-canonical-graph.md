---
inventory-delta:
  packages/maistro-core/tests: +56
---
# 2827-fusion-canonical-graph

Best-of-N fusion as a canonical Graph (#2827): six stages — fan-out, test-run,
blind judge, propose, HITL decide, merge-back — as registered node kinds and a
`factory_fusion` seed. Tests exist before the judge: `fusion.test_run` records
per-candidate results, `fusion.judge` ranks from them (offline fallback
deterministic from test results; governed model completion when a
`binding_id` is declared), and the failing-required-tests rule is enforced
unless the rubric explicitly overrides it, with the applied rule recorded in
the output.

## Suite delta (+56 recorded; +23 of it is this change)

Of the recorded +56, only **+23** are tests this change adds:

- `test_fusion_seed.py` — 8 collected: the seed validates as a DAG, the six
  stage kinds are registered with the right categories and replay semantics,
  edges form the sequential chain.
- `test_fusion_execution.py` — 4 collected: the seed instantiates as a `Graph`
  (6 nodes / 5 edges, content hash stable) and the composite/HITL nodes
  resolve through `get_node`.
- `test_fusion_judge.py` (new) — 8 collected: the judge prompt carries no lane
  identity even when a lane signs its own diff summary (identity scrubbed,
  AC 2); failing-required candidates cannot outrank passing ones and the
  rubric override both works and is recorded (AC 3); stage-2 results reach the
  judge and the proposal (AC 3/4); every proposed hunk carries lane + judge
  provenance (AC 4); the offline fallback reports `fallback_used` instead of
  inventing model scores; judge-response parsing is fail-closed; and a
  subprocess regression test pins that `import maistro.runs.store` no longer
  cycles through the fan-out node's child-run launch path (the top-level
  `graph.durable_runs` import it used to close broke the fitness suite,
  postgres jobs and every coverage job).
- `test_fusion_decide.py` (new) — 4 collected: no answer pauses for Attention;
  a resumed answer parses into per-file/per-hunk accept/reject with reasons
  and roll-up; unanimous accept/reject roll up; a timed-out item is visible
  and undecided (AC 5, first decision wins).

The remaining **+33 is pre-existing drift against `develop`**, not tests this
branch added: collecting `packages/maistro-core/tests` with the four fusion
test files excluded yields 20873 node IDs against a recorded expectation of
20840 (baseline.json is byte-identical to `origin/develop` here). The recorded
expectation on develop is stale; `--update` after a base move is idempotent by
design, so when develop's own fold catches up this note's delta rebalances to
+23 on the next `--update`.
