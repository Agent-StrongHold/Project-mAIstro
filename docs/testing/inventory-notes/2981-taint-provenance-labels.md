---
inventory-delta:
  packages/maistro-core/tests: +32
---
# 2981-taint-provenance-labels

Added `packages/maistro-core/tests/research/test_m8g1_flow_labels_research.py`
(+32 node IDs, 0 removed) — the executed M8-G experiment for issue #2981
(epic #906 slice `taint-provenance-labels`), plus its instrument
`packages/maistro-core/tests/research/_flow_labels.py` (test-tree module, no
node IDs of its own).

What the 31 nodes cover:

- Label lattice laws (strict total order, meet idempotence/commutativity/
  associativity, identity/absorption, actor floors never rescue tainted
  content, concat/transform propagation, real `wrap_external_content` with
  marker verification, documented escape hatch).
- The slice's named sink policy oracle (clean block, unwrapped-external
  violation, empty block, marker-recheck probe, and the recorded
  open-question that the named rule admits unwrapped `tool_result`).
- Real-seam attachment at `Sentinel.process_output` (containment releases no
  value; clean specializes to `tool_result`; pre-labeled external is not
  laundered by passing the scan; more-trusted inputs downgrade; PII redaction
  evidence; end-to-end seam→concat→sink) and at `InMemoryLearningStore.store`
  (real provenance and write gate untouched; undeclared-mode and
  SYSTEM_MANAGED refusals record no label; the label-downgrade re-quote vector
  with its partial marker-recheck mitigation).
- Bypass resistance required by the slice AC: Base64 and percent-encoding
  evasion (labels survive, textual markers do not — re-verified through the
  real `contains_markers`), concatenation stripping through the instrument,
  and the raw-string escape hatch recorded as a real gap with its partial
  mitigation.
- Matched-workload runtime measurement (structural assertions only — no
  wall-clock bound; measured numbers recorded in
  `docs/research/906-information-flow-provenance-agent-security.md`) plus the
  spy test that pins both benchmark arms to one `Sentinel.process_output`
  configuration (`compress_tool_result`, parametrized over both values: 2
  node IDs). The first version of that check re-implemented the arms in the
  test body and so mirrored the defect it should have caught — each arm kept
  its own `compress_tool_result` default (`True` bare, `False` labeled) and the
  recorded delta was attachment cost minus compression cost.
- Inertness of the research machinery to the production import graph (AST
  scan, the `_fuzzlab` pattern) and the no-production-type-change probe.

No other suite moved; no test was removed or renamed. Research note updated in
the same change (`docs/research/906-...md`: two leaf dispositions WATCH →
INCUBATE with the executed evidence).
