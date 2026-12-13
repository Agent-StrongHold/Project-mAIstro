---
inventory-delta:
  packages/maistro-core/tests: +24
  tests/: +17
---
# Issue #2832 — Factory quality practice: fuzzers, boundary lint, promotion evidence

Implements the #2832 acceptance criteria on branch `auto-2832-2832-factory-quality-practice-and-promotion`.

## What moved

- `packages/maistro-core/tests/factory/test_promotion.py` (+12): named tests for the new
  `maistro.factory.promotion` evidence gate — a promoted pack without an evidence bundle is
  refused (criterion 3), a `preferred` promotion without a recorded multi-model adversarial
  review is refused (criterion 4), plus the passing shapes and tier-vocabulary fences.
- `packages/maistro-core/tests/factory_quality/` (+12): bounded Hypothesis fuzzers with
  shrinking for the three named surfaces (criterion 1) — pack-manifest schema parsing
  (`inspect_pack_manifest`), the ReAct tool-call decoders (`_model_message`,
  `_parse_tool_args`, `_raw_arguments_error`, `_truncate_tool_result`), and the SSE stream
  normalizer (`_responses_event_to_chunk`, `_stream_usage`, `_StreamSummary`,
  `_stream_body`). Budget: `max_examples=50` per property, `deadline=None`, replayable
  failures via Hypothesis's example database; the module runs in ~3–5 s and is wired as a
  step in the `quality-hypothesis` job (`--timeout=120`) inside its 20-minute cap.
- `tests/` (+15): `tests/test_check_package_boundaries.py` proves the new
  `scripts/check-package-boundaries.py` gate in both directions — the deliberate-violation
  test the criterion names (a synthetic tree where evolve imports a dotted rsi submodule is
  flagged and the gate exits 1), the internal/public line (bare package face allowed,
  `from pkg import submodule` refused), the sealed lanes module, and the bank's
  multiset/shrink-only ratchet semantics (criterion 2).

## Criterion → named test map (criterion 5)

| Acceptance criterion | Named test that fails on regression |
| --- | --- |
| Fuzzers exist for the three named surfaces and run in CI within budget | `tests/factory_quality/test_pack_manifest_fuzz.py::test_arbitrary_bytes_never_escape_the_typed_rejection`, `test_react_tool_call_fuzz.py::test_parse_tool_args_contract_on_arbitrary_strings`, `test_stream_normalizer_fuzz.py::test_stream_body_delivers_exactly_what_it_records` (CI: `Quality / Hypothesis` job, "Factory surface fuzzers" step) |
| Boundary lint is enforced in CI and fails on a deliberate violation | `tests/test_check_package_boundaries.py::test_deliberate_violation_is_flagged` + `::test_deliberate_violation_fails_the_gate_exit_code` (CI: `Quality / Package boundaries` job) |
| A promoted pack without an evidence bundle is refused | `packages/maistro-core/tests/factory/test_promotion.py::test_promoted_pack_without_evidence_bundle_is_refused` |
| An adversarial review is recorded for every `preferred` promotion | `packages/maistro-core/tests/factory/test_promotion.py::test_preferred_promotion_without_a_recorded_review_is_refused` (plus failed/anonymous-review refusals) |
| Each criterion maps to a named test | this table; every named test asserts the documented contract, not a fixture-pinned constant |

## Boundary-gate rule and banked reality

The gate forbids internal imports among install (`maistro_bootstrap`), lanes
(`maistro.tasks.lanes`), evolve (`maistro_evolve`) and RSI (`maistro_rsi`). The rule is a
ratchet from measured reality: RSI's 65 pre-existing internal edges into evolve/install are
banked verbatim in the script as a multiset (duplicates intentional — never pass its rows
through `set()`); new edges fail CI and banked rows that stop scanning fail until pruned.
The lanes module is sealed on both sides (no banked rows existed). This reconciles the
criterion with the current tree honestly: full four-way enforcement today would have
required refactoring RSI's documented consumption of Evolve machinery (53 sites), which is
architecture work outside this issue's scope.
