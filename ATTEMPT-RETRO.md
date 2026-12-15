# ATTEMPT-RETRO — L2863 round 11 (develop-sync b186f8b8f5 merge resolution + full re-verification @ c4b073f7d4)

## What I tried
- Round 10 (head 358bcf4ea6, retro 5b2e8a1484): re-verified from source, not prior claims. Reproduced the
  formal-conformance freeze failure: `check-m1-convergence-freeze.py --base 2d35c37280` → exit 1
  "…require the m1-convergence-exception label: Product catalog". The `--exception` flag only comes from the
  PR label, the plan text only from the PR body (GITHUB_EVENT_PATH) — no in-tree path exists; removing the
  honest matrix row would be gate evasion, not repair. Proved the sanctioned pass path works:
  `--exception` + four required markers via `M1_CONVERGENCE_EXCEPTION_PLAN` → exit 0.
- Repaired at 358bcf4ea6: README Usage example rewritten to the executable surface (the old example raised
  `TypeError: Protocols cannot be instantiated` and passed `trim_size_in=` which the concrete model forbids);
  `ProductTemplate._validate_wizard_step_fields` model validator fails closed on wizard steps naming unknown
  variables (constructor + YAML load both loud); +2 tests + inventory notes (41683 ids, 22 suites match).
- Round 11 (this round): resolved the preserved develop-sync conflict — merge of `origin/develop`
  `b186f8b8f5` (#2901 stacked dependent-Run decisions + #2905 wallet balance) into this branch. Three
  conflicted paths: `ATTEMPT-RETRO.md` (resolved this lane primary, develop-side retros as historical
  appendices), `quality/reachability-baseline.json` + `quality/stale-baseline-inventory.json` (conflicting
  sha256/digest rows) re-derived via the sanctioned `capture-baseline-provenance.py --mode capture` (full,
  never `--only`, never hand-edited). Merge committed `dab74fc490`; quality/ numstat vs develop after =
  `1 1 reachability-baseline.json`, `2 2 stale-baseline-inventory.json` (digest/count rows only, 0 rows lost).
- Strengthened the widget capability test (prior finding "hollow, name claims canonical"):
  `test_cli_widgets_expose_capability_refs` now pins the exact canonical ref set per widget
  (product_form→catalog.product.configure, wizard_step→catalog.template.wizard_step,
  catalog_picker→catalog.browse+catalog.select); count unchanged (45), inventory re-verified 22 suites.
  Committed `c4b073f7d4`.
- Full gate battery with CI argv on merged head `c4b073f7d4`:
  ruff check + format clean (8046 files); catalog pytest 45 ✓; mypy maistro-catalog 5 files ✓;
  check-suite-inventory ok 22 ✓; vulture CI argv (RATCHET_BASE_REV=origin/develop) 1195=1195 ✓;
  check-reachability 1635/75 ✓; check-stale-baselines ok 3 ✓; capture `--mode verify` ok ✓;
  shipped-surface-truth --require-clean ✓; promotion-surface ok ✓; ratchet-provenance OK 60 consumers ✓;
  radon 124=124 ✓; xenon blocks 124=baseline 124, 0 module, 0 average ✓; interrogate catalog 76.7% ≥ 75 ✓;
  doc-links ✓; test-duplicates ✓; backlog ✓; merge-markers ✓.
- Formal-conformance job steps with CI's exact commands: check-formal-oracle-independence --base b186f8b8f5
  ✓; fresh pgvector/pg18 (:54330) → alembic upgrade head → 076; `pytest formal/models/ -q --timeout=300
  --hypothesis-seed=0` → **672 passed** (118s); extension_lifecycle_proof → PROVED 13/13 stages, 62/62
  checks. Freeze PR-path reproduces exit 1 (GitHub-side); sanctioned pass path proven exit 0:
  `--exception` + `M1_CONVERGENCE_EXCEPTION_PLAN` carrying the four required markers.
- Develop-merge interaction tests: test_stacked_run_decisions.py 16 ✓; fleet_comms 90 ✓;
  tests/test_capture_baseline_provenance.py 37 ✓ (baselines were re-derived this round).
- DoD executed on merged tree: README Usage example verbatim → OK; `maistro-catalog template
  dragons-new-friend` renders (6 vars, 4 wizard steps, version 1, compatible products); `--json widgets` →
  3 widgets with the pinned canonical refs; non-book `jungle-coloring-adventure` renders via the same
  package unchanged.

## What worked
- Executing the README example verbatim caught a second latent bug the first fix missed (`trim_size_in` ctor arg).
- The wizard validator is safe for shipped data: all shipped template YAML resolves (checked before editing).
- Formal models needed `uv pip install -e packages/maistro-evolve -e formal/` in a worktree venv (documented trap).
- Develop-sync resolution: capture tool re-derived both conflicted baselines legally on the merged tree;
  `git diff --numstat origin/develop -- quality/` after resolution shows no develop rows lost.

## What didn't
- Cannot clear the freeze in-tree (label + 4 body markers are PR #2873 GitHub state; workers cannot mutate GitHub).
- `maistro_ext_sdk` not importable in the root venv — verified the capability vocabulary from source instead.
- `check-stale-baselines.py` needs `--inventory quality/stale-baseline-inventory.json` (bare call errors).

## What might work next
- Supervisor (GitHub-side, only remaining step): add label `m1-convergence-exception` to PR #2873 AND append
  the four markers to the PR body (`Architecture rationale:` / `Canonical owner:` / `Disposition owner:` /
  `Retirement/convergence path:`). Label alone never authorizes; `validate_exception_plan` fails closed.
  Proven exit 0 locally with the exact sanctioned pass path this round.
- Criteria 3/4 remain package-level only (manifest data structures + static refs, no model egress in package):
  the widget consumption pipeline and capability-ref governance resolution are owned by open #2861/#2862.
  Wiring catalog.* into the ext-sdk closed vocabulary is a cross-package contract change not attempted here.
- Protocol/type duplication (six same-named pairs, cross-isinstance False) is a design smell, not a criterion
  gap; only worth touching alongside the #2861 consumption work.

---
## Historical appendices (full text preserved in git history)
- **L2863 round 11** (dab74fc490 + c4b073f7d4): develop-sync b186f8b8f5 merge resolved (capture re-derivation,
  1635 modules); full battery green incl. 672 formal models on fresh pg18, lifecycle 13/13, vulture 1195=1195,
  xenon 124=124, freeze sanctioned-pass exit 0; widget capability refs pinned by test.
- **L2863 round 10** (358bcf4ea6): executable README example + wizard-field fail-closed validation; all gates
  green at 5b2e8a1484 incl. 672 formal models on pg18, lifecycle 13/13, vulture 1195=1195, inventory 41683;
  freeze remains PR-side label+markers.
- **L2863 round 9** (41d2209c44): develop-sync conflict resolved via merge c6c7681a25 + sanctioned capture
  re-derivation after #2905; all gates green.
- **L2885 stacked dependent-Run decisions** (develop `b186f8b8f5`, #2901): develop-sync + verify round at
  4a3a72bf2b — reachability baseline re-derived via full capture after develop sync; timeout marker for the
  traced coverage producer (b52a6a78d1); ADR-081226-7248 outbox reconciliation (9bf24e1bc5); 5 AC→test
  mappings re-confirmed (AC1 L177, AC2 L207/L245/L281, AC3 L412/L467, AC4 L372 + route 409 + TSX guard,
  AC5 L513 + outage-heal restarts).
- **L2889 wallet-balance-model repair round 3** (develop `2d35c37280`, #2905): re-validated c41c0564ea's fix
  (28fbc3e8bd) with CI argv — ruff I001/format/stale-baseline verify fixed; reachability baseline re-derived
  via full capture; all gates + suites green. Gotcha: `uv sync --locked --extra dev` alone lacks
  `maistro_bootstrap`/pyright/xenon for gate parity — CI installs `--all-extras`.
