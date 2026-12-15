# ATTEMPT-RETRO — L2863 develop-sync + re-baseline + verification round 6 (catalog package #2863, head b09ff69b51)

## What I tried
- Resolved the preserved develop-sync block: worktree was mid-merge of `origin/develop`
  `330ca84812` (#2898 stale-baseline gate) with one conflicted `ATTEMPT-RETRO.md` →
  ours (L2863 round 5) primary + L2884/L2889/L2888/L2886 as historical appendices,
  committed merge `889d37f4b1`. `git diff --numstat origin/develop HEAD -- quality/`
  = 0 rows before my re-baseline; `uv sync --locked --extra dev` re-run (uv.lock changed).
- Driver battery re-run on the merged tree: ruff check/format clean (8038 files),
  `pytest packages/maistro-catalog/tests` 43 passed, suite inventory `ok: 22 suite(s)`.
- Re-proved the formal-conformance payload (the named red CI workflow) on the merged
  tree: `check-formal-oracle-independence.py --base 330ca84812` rc=0; dedicated
  pgvector/pg18 container `maistro-2863-r6-pg`; `alembic upgrade head` rc=0;
  `pytest formal/models/ -q --hypothesis-seed=0` → **672 passed**;
  `extension_lifecycle_proof.py` → "PROVED: 13/13 stages, 62/62 checks" rc=0.
- Freeze reproduced with CI's base sha: `check-m1-convergence-freeze.py --base
  330ca84812` → rc=1 flagging only "Product catalog" — PR-side label+markers
  (`scripts/check-m1-convergence-freeze.py:420-439`), not clearable in-tree.
- Fixed the one NEW red gate the merge exposed: `check-stale-baselines.py` failed
  "quality/reachability-baseline.json: stale since 78980f73d2: scripts/check-reachability.py"
  — this branch's `df037c0cec` modified a declared derivation path (STATIC_ROOTS +
  `maistro_catalog.cli`) without a re-baseline. Re-baselined via the sanctioned
  `capture-baseline-provenance.py --mode capture` (provenance written by tooling, not
  hand): `_generated_from` 1628→1633, unreachable list byte-identical (75), row
  frontier → df037c0cec + new sha256; committed `b09ff69b51`.
- Re-ran the whole gate chain post-capture: stale gate "ok: 3 artifact(s)", verify mode
  rc=0, reachability 1633/75 rc=0, reachability-provenance "75→75, no expansion" rc=0,
  ratchet-provenance rc=0 (0 violations, 60 consumers), shipped-surface --require-clean
  rc=0, vulture CI argv `packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
  → 1195→1195 rc=0, merge-markers rc=0; 56 stale/capture + 67 reachability tests passed.
- Issue #2863 AC re-verified from production behavior (live script + CLI, not prior
  claims): dragons-new-friend loads via `load_template_from_yaml` (3 typed required +
  3 optional vars, 4 wizard steps, compatible products picture_book/landscape,
  version=1, lineage via UUID parent_template_id per types.py:114-129);
  `validate_input` refuses max_length/pattern/min-max violations and accepts valid
  input; `render_wizard_step('child_info')` renders 2 fields, can_advance;
  picture_book format exposes trim/bleed/binding/paper/page bounds/pricing
  (retail/base/per-page)/is_active; jungle-coloring (non-book) loads via the same
  loader (2 templates, 4 formats total); `maistro-catalog template|formats|widgets`
  renders all three surfaces rc=0; widget manifests carry only canonical
  `catalog.*` capability refs, zero endpoint/http/llm strings in the package.

## What worked
- The capture adapter's re-baseline was exactly the designed remedy for this failure
  class (quality.yml: "fails a PR whose PR changed a derivation path without a
  re-baseline") and produced a 3-line diff — no debt rows changed, so no grant needed.
- Merge resolution preserved every lane's retro as appendices; no code conflicts.
- All 4 issue criteria + DoD proven reachable and test-backed (43 catalog tests).

## What didn't
- Two live-script attempts failed on wrong API guesses (`load_template` doesn't exist —
  `load_template_from_yaml` does; `parent_template_id` requires a UUID, slug strings
  rejected by `_coerce_parent_id`, types.py:121-129) — corrected from source, no tree
  impact; recorded here so the next round doesn't repeat them.

## What might work next
- Supervisor: add `m1-convergence-exception` to PR #2873 and put the four markers
  (Architecture rationale: / Canonical owner: / Disposition owner: /
  Retirement/convergence path:) in the PR body — the freeze is the only remaining red
  step and it is PR-side by design.
- Merge-queue re-evaluation after the label lands.
- Follow-ups unchanged: SQLModel persistence + maistro-server catalog endpoints;
  #2866 importer; JSON exports after it lands.

(Historical appendices: L2863 round 5, L2884 round 2, L2889 rounds, L2888, L2886 —
full texts in git history at `889d37f4b1` and parents.)
