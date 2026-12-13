# ATTEMPT RETRO — auto-2824 CI-repair verification round (2026-12-13)

## What I tried
- Verification round at head `2e43cdc2ed` (prior repair commit; no code edits needed).
  Re-ran every gate with CI's exact arguments instead of trusting earlier claims:
  `RATCHET_BASE_REV=origin/develop uv run python scripts/check-ratchet-provenance.py`,
  `scripts/check-shipped-surface-truth.py`, and `scripts/check-vulture-baseline.py
  packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (the three steps of
  the failing `exact-debt-ledger` job, `.github/workflows/vulture-ratchet.yml:77-83`).
- Re-ran the previously failing root tests (295 passed, incl. the 4 reachability
  failures), the bootstrap suite (278 passed, 5 skipped), both suite-inventory gates,
  the boundary gate, `check-model-egress.py`, ruff check/format, and reproduced the
  diff-coverage gate from two producers (bootstrap src + scripts).
- Investigated whether the remaining criteria (2: wizard relocation; 3: consumer
  migration; 4: model-egress removal) could be done this round. Read
  `scripts/check-vulture-baseline.py` enforcement mechanics, the baseline rules, and
  `quality/ratchet-authorizations.json` in both the branch and `origin/develop`; grepped
  the tree for the pack-driven lanes seam (`maistro.factory`, `maistro.builders`).

## What worked
- All 7 previously failed CI checks are repaired at `2e43cdc2ed`, proven locally:
  ratchet-provenance EXIT=0 (reachability 75/75, all ratchets green), vulture
  1196/1196 reviewed (0 unclassified), shipped-surface-truth EXIT=0, 295 root tests,
  278+5skip bootstrap tests, `check-diff-coverage.py --base origin/develop` -> "ok:
  every measured file this change touches is at or above 90% lines / 80% branch arcs",
  boundary gate OK (12 install / 8 builders, no cross-imports, wired at
  `.github/workflows/ci.yml:790-791`), model-egress OK (16 callers), suite inventory
  ok for both suites, ruff clean.
- Criterion 5 proven: `git diff origin/develop...HEAD` is empty for every non-builders
  wizard module (install behavior unchanged); criterion 1 proven incl. negative tests
  (`tests/test_check_bootstrap_boundary.py::test_install_importing_builders_fails`,
  `::test_builders_importing_install_fails`).

## What didn't
- Criteria 2-4 remain unmet and are structurally blocked in this lane:
  - Relocation renames >=10 banked vulture identities (`schema.py` x6, `resolver.py`,
    `plan.py`, `delivery.py`, `session.py`). `_enforce_trusted`
    (`scripts/check-vulture-baseline.py:346-371`) classifies the scan against the
    TRUSTED baseline read from the merge base and requires `load_authorizations` from
    the merge base; `origin/develop`'s 104 vulture grants contain no `maistro_bootstrap`
    identity (verified), and `bootstrap-builder-surface`'s path_regex pins
    `packages/maistro-bootstrap/...`. Renamed findings would be unauthorized new debt ->
    exact-debt-ledger fails. A reviewed grant must land on develop FIRST (two-merge
    rule); this lane cannot land it.
  - No lanes seam exists: `maistro.factory` is contracts-only ("no runtime wiring and
    no competing execution authority", `factory/__init__.py`); consumers
    (`cli/_builders_tui.py:192-202`, `maistro_rsi/local_loop.py:815-3029`,
    `__main__.py:561`, `contained_validation.py:87,159`, `examples/builders_swebench_live.py:36-38`)
    still need the multi-turn loop, which #2824's non-goals forbid rebuilding here.
- `uv run mypy packages/maistro-bootstrap/src`: 10 pre-existing errors (stub/no-any-return),
  none in lines touched by this branch; CI's mypy gate only covers `maistro-core/src`.

## What might work next
- Re-run hosted CI on PR #2836: all 7 previously failed checks should pass at this head.
- Slice 2 sequencing (owner/coordinator): (1) land a vulture grant on develop covering
  the wizard identities' post-relocation paths, (2) merge develop into the branch, then
  (3) relocate the wizard to `packages/maistro-install` (SPEC-180 parity tests move with
  it; boundary gate PKG set updated; suite inventory notes for the new suite).
- After the sibling pack-driven lanes issue lands: migrate consumers off
  `maistro_bootstrap.builders`, delete the loop, drop the `builders` extra, prune the
  two `quality/model-egress.json` rows, then re-run `check-model-egress.py` and
  `check-vulture-baseline.py` (builder identities get pruned as fixed debt).
