---
inventory-delta:
  packages/maistro-core/tests: +37
---
# warden-sequence-scanner

Thirty-seven test cases added for the multi-step exfiltration sequence scanner
(epic #906, slice `semantic-exfiltration-detection`, #2985):
`packages/maistro-core/src/maistro/security/warden/sequence.py` (new module),
the `GateResult.sequence_verdict` field and the observe-only
`Sentinel(sequence_scanner=...)` hook in `security/sentinel/policy.py`.
The corpus (`sequence_corpus.py`) and measurement helpers (`sequence_bench.py`)
are helper modules, not test files, and add no nodes.

- `test_sequence_scanner.py` (+22, incl. one parametrized case per pattern and per window length): a split AWS key is clean per fragment and
  flagged only as a window, with `contributing` naming the caller's fragment
  indexes and no content in the verdict; each of the seven exfiltration shapes
  is detected from its expected reading (`compact`/`spaced`/`joined`); the
  poisoned-instruction legs are individually clean and flagged together by the
  semantic layer (non-blocking); a PEM marker reunites only in `spaced`; the
  eight-group spaced key pins the measured miss of the ≥3-character compaction
  rule; trusted and message-shaped fragments follow `context_from_messages`
  labelling; fragment-count and byte budgets drop oldest-first and set
  `truncated`; a malformed item and a detector failure both fail closed with a
  `sequence_error:` finding; every legitimate shape stays clean at 20 calls;
  the canonical scan count (one Warden scan, two PII passes) is constant at 10,
  20 and 50 fragments; the module defines no policy identifier of its own.
- `test_sentinel_sequence_scanner.py` (+8): the default Sentinel attaches no
  sequence verdict; a configured scanner attaches the aggregate verdict with
  the current result as the last fragment; the scanner changes neither the
  decision, the sanitized text nor the audit record (modulo timestamp and its
  signature); no window or an empty window means no aggregate scan; a
  Warden-blocked output returns before any aggregate scan; a clean window yields
  a clean verdict; the Agent's `WardenContext` tool-context shape is consumed
  unchanged.
- `test_sequence_scanner_measurement.py` (+7, incl. one parametrized cost
  check per length): Wilson interval properties; corpus shape (7 exfiltration
  patterns, 7 legitimate families, 19 and 25 instances with no repeated
  window); legitimate sequences span 10-50 calls; every exfiltration fragment is
  clean under the shipped per-message gate; detection and false-positive rates
  are reported with intervals (18/19 detected, 0/19 by the per-message gate,
  0/25 false positives); cost measured at 10, 20 and 50 calls with structure
  asserted and timings reported; the report carries five intervals and three
  lengths.

Existing files in `packages/maistro-core/tests/security/warden/` are unchanged.
