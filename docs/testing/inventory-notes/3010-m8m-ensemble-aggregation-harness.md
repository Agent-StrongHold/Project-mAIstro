---
inventory-delta:
  packages/maistro-core/tests: +56
---
# 3010-m8m-ensemble-aggregation-harness

Fifty-six node IDs added in the new
`packages/maistro-core/tests/orchestrator/waves/test_m8m_ensemble_aggregation_research.py`, the
M8-M S3 research harness for issue #3010 (slice `m8m-ensemble-aggregation` of epic #912). Nothing
was removed or moved between suites, and no existing test was edited.

The harness executes real canonical `Graph -> Run -> NodeRun -> Attempt` walks through
`run_durable_graph` with the real `WaveOrchestrator` (isolated per-wave contexts, per-wave timeout,
`QualityComparator`, ADR-056 checkpoints and recovery) inside one canonical NodeRun; only the model
is scripted. It enumerates every joint failure pattern at widths 1, 3 and 5 against a single-agent
baseline on two workloads, probes context isolation, the per-wave timeout, four recovery paths
across Run boundaries, and freezes the record in a byte-stable report. The tests are the evidence
contract and the measurements:

- Evidence contract (7): the advisory-only marker, the AST import allowlist, the proof that the
  fold is referenced only by tests and never redefined, the pinned shipped defaults
  (`max_waves`, `timeout_ms`, `max_recovery_attempts`, `Wave.timeout_ms`, three strategies,
  `RUN_TERMINAL_PRECEDENCE`), untouched ADR statuses (ADR-071 Proposed, ADR-056 Accepted), the
  recorded gap that `WaveEnsembleStrategy` is a legacy `NodeStrategy` and not a durable node, and
  the report's determinism across two builds.
- Structure and cost (6): one NodeRun/Attempt at every width, N x the token bill, the durable
  trace (2 checkpoints, 2N+2 events), concurrency (latency does not grow with width), the witness's
  discriminating power against a sequential control, and the earliest-wave tie-break.
- Exact-answer workload (14, parametrized over widths 0/1/3/5): every wrongness pattern
  enumerated, only the unanimous one fails the task, success 1 - 2^-N under independent errors, a
  shared blind spot not reduced by width, and the comparator's missing floor.
- Wave failure and correlated failure (11): only the unanimous crash pattern fails the Run,
  P(Run fails) = p^N under independence with phi = 0 and joint/marginal = 1, common-mode failure
  flooring at q with phi = 0.375 independent of width, and the measure functions checked against
  known constructions.
- Graded workload (7): every quality vector enumerated with E[max] matching the closed form,
  argmax with earliest-on-ties, and success per token falling monotonically with width on both
  workloads.
- Isolated context (2), per-wave timeout (2), checkpoint recovery through canonical Runs (4), and
  single-fold authority (3).
