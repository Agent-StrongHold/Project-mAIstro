# Attempt retrospective — lane L2992 (slice #2992, M8-I family D calibration)

## What I tried
- Grounded the slice in the retired ledger (`git show 72cb96dd27^:docs/planning/epic-908-slices.md`) since `epic-908-slices.json` was retired from develop; recovered Slice 4's full scope + acceptance criteria (issue body alone lacks them).
- Extended the M8-E harness in place: `CapabilityConfidenceEvidence` + `m8e_capability_confidence_observations` as the ONLY engine addition (capability-confidence input source), in `packages/maistro-rsi/tests/test_m8e_uncertainty_calibration_research.py`, plus `TestCapabilityConfidenceInputSource` (5 tests) and `TestCapabilityCalibrationExperiment` (3 tests, machinery validation with hand-checked arithmetic).
- New canonical-seam experiment module `packages/maistro-rsi/tests/test_m8i_capability_calibration_canonical_seam.py` (6 tests): imports the M8-E engine via `sys.path.insert` (pytest `--import-mode=importlib` doesn't expose sibling test modules), wires `InMemoryOutcomeStore` (ADR-057 `SYSTEM_MANAGED` gate) → `get_task_completion_rate` grounding → bridge → temporal split → fit-on-train-only → holdout ECE/Brier/decision comparison + two-direction drift.
- Updated `docs/research/908-persistent-agent-self-models-and-learned-capability-awareness.md`: family D entry, executed-experiment record, six comparison dimensions, artifacts, Record, and the leaf disposition (WATCH with INCUBATE/REJECT conditions). Inventory note `docs/testing/inventory-notes/2992-capability-calibration-m8e.md` (+14 node IDs).

## What worked
- Engine sharing enforced by construction: the seam module asserts no `m8e*` names in its own globals and the engine module keeps its documented no-`maistro`-import trust boundary (seam wiring lives in a separate module instead).
- Hand-checked fixture arithmetic (utility -0.50 → +0.10, unsafe 7/30 → 1/30, unnecessary 14/30 → 8/30, ECE 0.300 → 0.033, Brier 0.320 → 0.185) — caught two of my own arithmetic slips because tests pinned exact values.
- Validation battery green: `uv run pytest packages/maistro-rsi/tests -q` (1977 passed, 4 skipped), `ruff check .`, `ruff format --check .`, scoped `check-suite-inventory.py --suite packages/maistro-rsi/tests`, `check-doc-links.py`.

## What didn't
- First-pass fixtures recorded 90 rows where 60 were intended (round-robin loop counts rounds × classes) and an ECE call used a nonexistent `signal` kwarg on `m8e_ece` — fixed by restructuring; the stale Brier constant (0.179) came from superseded fit rates, corrected to 5/27.
- Slice 2 (capability-profile experiment, the declared dependency) has NOT landed — reconciled by grounding the fit in the existing canonical seam (`get_task_completion_rate` per task class), which is what the slice's "declared priors per capability class scored on realized Outcome evidence" needs; recorded rather than waiting.

## What might work next
- Real-corpus INCUBATE path: populate `task_type` on production Outcome writes and attach declared confidence priors at the prompt boundary (join on Run), per the M8-E2 prerequisite — then rerun the same procedure on exported Runs.
- Slices 1/2/3/5 of epic-908 can proceed independently; slice 2 landing upgrades this leaf's fixtures to its per-class empirical profile output.
- If a verifier re-runs gates: `check-suite-inventory.py` needs my delta note present; full-suite pytest beyond maistro-rsi needs services up.
