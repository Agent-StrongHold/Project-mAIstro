---
inventory-delta:
  packages/maistro-rsi/tests: +14
---
# 2992-capability-calibration-m8e

Slice #2992 (epic #908 family D): calibrate capability confidence on realized
Run outcomes via the shared M8-E harness. No product code; calibration
machinery only, extended in place — zero new calibration modules under
`packages/maistro-core/src/`.

`packages/maistro-rsi/tests/test_m8e_uncertainty_calibration_research.py`
(+8 tests, 0 removed):

- `TestCapabilityConfidenceInputSource` (5): the capability-confidence input
  source the slice adds to the shared engine — `CapabilityConfidenceEvidence`
  (frozen record mirroring the outcome seam's capability row shape:
  capability class, declared prior, realized success, arrival seq) and its
  bridge into `UncertaintyObservation`s. Covers context/claimed/success
  mapping with hand-checked ECE/Brier on the bridged rows, empty-evidence
  rejection, empty-capability-class rejection (the outcome seam's
  unpopulated-`task_type` collapse must fail loudly, not pool), out-of-range
  declared priors and negative arrival indices, and frozen-record immutability.
- `TestCapabilityCalibrationExperiment` (3): the slice's experiment machinery
  on deterministic fixtures (machinery validation, not real-agent evidence).
  Calibrated confidence (Beta-smoothed historical rates fitted on the train
  split only) reduces both named error classes versus uncalibrated declared
  priors on the holdout: unsafe actions 7/30 → 1/30, unnecessary deferrals
  14/30 → 8/30, utility -0.50 → +0.10 at asymmetric costs, with an
  already-honest-priors control asserting calibration leaves decisions
  identical (not a tautology), and a two-direction outcome-drift experiment
  (0.9→0.3 and 0.3→0.9) measuring stale-belief risk and refreshed-fit
  recovery.

`packages/maistro-rsi/tests/test_m8i_capability_calibration_canonical_seam.py`
(new module, +6 tests, 0 removed) — the canonical-seam half:

- Realized rates grounded in the seam's own read path
  (`InMemoryOutcomeStore.get_task_completion_rate`) before any calibration
  fit; the seam's ADR-057 write-authority gate proven fail-closed without a
  declared exposure mode (evidence cannot be manufactured outside write
  authority).
- The full experiment wired through the shipped seam: temporal split, fit on
  the earlier split only, uncalibrated-vs-calibrated holdout comparison with
  hand-checked ECE (0.300 → 0.033 aggregate; 0.500 → 0.067 worst per-class
  group), Brier (0.320 → 0.185), unsafe-action and unnecessary-deferral
  rates, and utility — plus the stale-belief drift measurement (stale
  pre-drift fit -1.1 utility/decision at unsafe 0.7; refreshed drifted-window
  fit -0.2 at 0.0), a temporal-split leakage guard on seam-recorded rows
  (the pre-drift window fits 19/22 and the drift window 7/22, so a split that
  handed calibration its own future would swap them), and the matched
  answer-rate pin (both policies answer 10/30; calibration reallocates
  which decisions are answered, not how many).
- Slice-contract guards: the engine is the imported M8-E module (shared, not
  forked) and the experiment module defines no `m8e*` calibration math of
  its own.

Validation: `uv run pytest packages/maistro-rsi/tests -q` (1977 passed,
4 skipped, 0 failed), `uv run ruff check .`, `uv run ruff format --check .`,
and `uv run python scripts/check-suite-inventory.py --suite
packages/maistro-rsi/tests` green after this delta.
