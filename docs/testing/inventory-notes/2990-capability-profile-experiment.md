---
inventory-delta:
  packages/maistro-core/tests: +31
---
# 2990-capability-profile-experiment

Added `packages/maistro-core/tests/research/test_m8i_capability_profile_experiment_research.py`
(+31 tests, 0 removed) — the M8-I slice-2 research harness for issue #2990
(per-(agent, capability, intent_class) empirical profile experiment vs the
no-profile baseline, epic #908):

- Trust-boundary pins: `ADVISORY_ONLY` marker, `maistro.capabilities.profile`
  asserted unshipped, AST self-inspection showing no persistence imports and no
  store class, agent-actor self-write under `SYSTEM_MANAGED` fails closed with
  `MemoryWriteDenied` (state unchanged), undeclared exposure mode fails closed.
- SPEC-278 vehicle pins: BLOCKED entries hidden by `visible_entries()`, EMA
  convergence (hand-checked `8 - 3·0.8^12`), zero-outcome prior preservation.
- Family A: profile vs round-robin / static / pooled-completion-rate baselines
  at a matched 22-Run budget (hand-pinned precision/recall/achieved-success),
  thin-class cold-start starvation, training-window leakage guard, held-out
  Runs scored through real `GraphRun.success_rate()`, drift/stale-belief,
  bounded poisoning distortion, zero-signal prior fallback, evidence links
  resolving to recorded Outcome rows.
- Family B: variant-vs-tool-competence divergence inverting the conflated
  ranking, separated specialist/per-tool estimates, delegation precision
  (conflated 0 vs separated 1) and zero-sample variant cold-start, real
  `OutcomeEvidenceGauntlet` refusing the tool-incompetent specialist,
  moderate-fabrication poisoning tolerance.
- Family C: flat `get_experience_context` budget losing the dominant failure
  mode, clustered context cutting held-out recurrence at matched budget,
  sparse no-signal, contradictory-evidence abstention, poisoned learning
  displacement caught by producer-link verification, stale-cluster flag.
- Three `*_artifact()` records each carrying a disposition (WATCH), all six
  comparison dimensions, negative findings, and a reassessment trigger.

Numbers are deterministic fixture machinery validation, not experimental
evidence; procedure and dispositions live in
`docs/research/908-capability-profile-experiment.md`.
