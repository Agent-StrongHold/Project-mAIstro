---
inventory-delta:
  tests/: +32
---
# fleet-benchmark-real-infrastructure

Slice `fleet-benchmark-real-infrastructure` (#2976, epic #905): the real-infrastructure
runner for the #934 fleet benchmark (`scripts/bench_fleet_routing_real.py`) and its
suite `tests/test_bench_fleet_routing_real.py`.

- `tests/` (+32): pins the pre-registered rubric (`capacity_refusal` / `delivered` /
  `failed` / `in_budget` with no tolerance / classification-only exact-match quality
  floor), that the corpus is the frozen bench's own `make_corpus("fleet-bench-v1", 8)`
  rows, that every classification answer is re-derivable from its prompt text alone
  (all three forms, both yes/no branches), the deterministic filler and padding, the
  hardware-snapshot parsers (nvidia-smi CSV, `/proc/<pid>/status`, Prometheus text),
  the cost basis (0.0 cents with the basis stated), the injected-transport end-to-end
  run (48 rows attempted once each, one outage stop/probe/restart recorded, hardware
  snapshots in procedure order), and that the offline path opens no socket — an
  autouse guard fails any real `urlopen` unless a test installs its own fake.
