---
inventory-delta:
  packages/maistro-core/tests: +42
  packages/maistro-rsi/tests: +6
  tests/: +17
---
# 2975-realized-invocation-telemetry

Slice 1 (`invocation-replay-telemetry`) of the epic #905 decomposition
(issue #2975): realized Invocation telemetry and the replay-corpus
substrate. 65 tests added, 0 removed — every one new, no suite lost a node.

## `packages/maistro-core/tests` +41

- `capabilities/test_invocation_realized_telemetry.py` (+12): the lifecycle
  stamps `InvocationUsage.duration_ms` onto extracted usage around the
  physical executor — present on a real governed call, growing with
  executor work (structural ordering, no wall-clock ceiling), absent
  (never zero) when no usage record exists, on proven-not-applied failure,
  and when dispatch never started; the measured value survives SQLite
  persistence; the schema rejects negative/non-finite durations while
  accepting 0.0 as a measured duration (the `cost_cents` precedent).
- `capabilities/test_invocation_replay_corpus.py` (+30): the corpus
  extractor turns terminal Invocations into deterministic, sorted fixture
  rows — terminal-only, absent-not-zero fields, model identity falling back
  to the resolved Binding, tool-use read from dict and object request
  payloads, one logical task grouping its model attempts, byte-identical
  JSONL round-trip; row/metric validation rejects blank identities and
  impossible values; `percentile` matches the fleet bench's nearest-rank
  formula with an absent (not zero) empty case; per-model-entry metrics
  aggregate only measured durations, partition outcomes, separate a
  no-usage fallback entry, and report an absent throughput on a degenerate
  window.

## `packages/maistro-rsi/tests` +6

`test_m8f2_caching_batching_research.py` gains `requests_from_replay_corpus`
(stdlib-only; the module's no-maistro-import guard still passes) and
`TestReplayCorpusConsumption`: recorded token/service-time dimensions flow
verbatim into Request fixtures, unmeasured dimensions read as zero without
fabrication, missing required keys and repeated invocation ids refuse the
rows, the corpus stream drives the logical-time dispatch procedure with the
recorded makespan, and the cacheable overlay still requires deterministic
generation.

## `tests/` +17

`test_bench_fleet_routing.py` gains `TestRealizedCorpusLoading`,
`TestRealizedCorpusRefusals`, and `TestSloMsParsing`: the full
pipeline (Invocation records → extractor → JSONL → bench loader → realized
policy run) replaces the deterministic outcome model without touching the
routing seams; the report declares its corpus mode; a missing (task, model)
pair refuses to run rather than simulating; missing/empty corpus files and
rows without measured duration are refused; the final attempt wins per
(task, model) with earlier attempts counted as superseded escalation
evidence; a recorded `failed` outcome is observable and escalates like a
429 while `unknown` is not; declared SLOs drive deadline misses only where
declared; simulated mode still declares itself, the leakage audit keeps its
re-seeded positive control there, and `--corpus`/`--slo-ms` run the CLI
driver end-to-end.
