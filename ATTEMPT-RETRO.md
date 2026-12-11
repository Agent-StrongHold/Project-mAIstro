# ATTEMPT-RETRO — issue #104 epic decomposition (lane L104)

## What I tried
- Froze the snapshot once from `dispatch-context.json` (29 API paths): epic #104 body, child #852, parent #450, milestone #8, PR #2528 (+files/reviews), #2651, #854. Never re-fetched.
- Established all 68 issue comments are automated `maistro-progress` markers (68 unique bodies, none substantive) — so epic body + merged PR #2528 are the authoritative scope, not the thread.
- Found PR #2528 was **merged** (2026-11-27, 33 files), so the epic is *partially built*, not greenfield; pivoted from "implement the epic" to "wire and run the landed instruments".
- Verified every residual claim against the tree at `47fe63e7` instead of trusting the inventory note: `.py`-scoped `harness_runner` grep, `build_lift_report` caller grep, `RefusedDiff` producer grep, `_CORPUS_DIR` existence, `_publish_evidence` call args, tree-wide fresh-workspace grep.
- Wrote `docs/planning/epic-104-slices.md` (7 dependency-ordered slices) + `epic-104-slices.json` (7 items) in the existing `epic-944-slices.*` house format.

## What worked
- Reading the merged PR's file list first was the highest-value step: it showed which epic bullets already have instruments (`eval_metering`, `lift_matrix`, `evidence_manifest`, `arc_agi`, `verdict_probes`) and reframed the work as unwiring, not building.
- Grepping for **callers/producers** rather than module existence caught the two decisive gaps: `build_lift_report` and `RefusedDiff` exist and are tested but have zero production callers (`grep -rn ... | grep -v tests` → exit 1). "Built but unwired" is this package's own documented failure mode, and it is literally true here.
- ADR-101 / SPEC-208 resolved the epic's vague "canonical harness adapter" to a concrete seam (`resolve_harness_runner`, `HarnessSessionManager`), making Slice 1 actionable rather than aspirational.
- Validated the JSON contract programmatically (keys/kebab/priority/slug↔md cross-reference), not by eye: 7 items, 0 errors.

## What didn't
- My first grep was unscoped: `grep -rn "harness_runner" packages/maistro-evolve/` matched, briefly contradicting the "zero references" claim. Cause: the hit is in `benchmarks/corpora/repo_history_tasks.json` — historical issue text used as benchmark *data*. Re-ran with `--include=*.py` → exit 1. Lesson: corpus JSONs here embed source as strings, so negative-existence claims must be language-scoped.
- `scripts/check-suite-inventory.py` fails on the full tree: `ModuleNotFoundError: No module named 'reference_greeter'` plus 9 collection errors under `packages/maistro-ext-harness/tests`. Pre-existing and environmental (extension packages not installed in this venv), matching the lane brief's "~34 collection errors without all services up"; not caused by a docs-only diff (`git status --porcelain` shows only the two new files).

## What might work next
- Slice 1 (`m4g-harness-runner-eval-seam`, P0) unblocks the rest. Concretely: thread a `HarnessSessionManager` into `EvalHarness.evaluate_genome` alongside `llm_call`, record harness provider/version in `EvalResult.metadata`, and map a typed `Unavailable` onto the existing `EvalHarness.unavailable_real` skip path.
- Slice 4 is cheap and high-signal even before real harness runs: add a `lift_reports=` producer at `cycle.py:507` plus a pinned `BASELINE_GENOME` artifact (SPEC-281 §1a). The matrix validation rules are already enforced.
- Slice 3 needs an owner/licence ruling before code: the ARC README requires provenance (URL/version/date/licence) and permits an out-of-tree `corpus_dir=` instead of vendoring. Do not commit corpus files without that ruling.
- For future decomposition lanes: read the linked PR's merge state and file list *before* the issue thread — an epic whose child is closed and whose PR is merged needs a gap analysis, not a build plan.
