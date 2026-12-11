## What I tried
- Salvaged first: found an interrupted develop-sync merge (MERGE_HEAD `358e845776`, conflict on
  `ATTEMPT-RETRO.md`, both added). Backed up both conflict stages, the index, and the unmerged diff to
  the job directory (`salvage/`) before touching anything. No reset/restore/checkout/clean/stash.
- Resolved the conflict to this lane's own retro (develop's copy is lane L905's, merged with #2770)
  and committed the merge `1df782c9e1`; then merged the declared base `e9457ee8da` cleanly (`c0866f0bf6`).
  Remote develop was confirmed at that base via `git ls-remote`. After my commit, develop advanced by
  `d24d159c8b` (#2760), which rewrote the root retro again; merged it too (`0e29f98718` is my doc commit),
  resolving the retro to this lane's copy (develop's L948 copy preserved under `salvage/`).
- Independently re-verified every file:line citation in `docs/planning/epic-940-slices.md` with line
  printers, then re-ran every command it claims: ext-sdk tests, six core M9-C suites, import-gate
  tests, `check-extension-imports.py`, `extension_lifecycle_proof.py`, `check-doc-links.py`,
  `check-backlog-consistency.py`, `ruff check`/`format --check`, and a throwaway base-deps venv
  (`UV_PROJECT_ENVIRONMENT=/tmp/...`) for the harness env note.
- Ran an inline JSON/MD contract check (array, 3-10 items, exact keys, kebab slugs, priorities,
  heading order/parity, Scope/Acceptance/Depends per slice, dependencies only on earlier slices).
- Edited only the plan `.md` (17 blocks) where evidence contradicted it; JSON is unchanged.

## What worked
- All executable claims reproduce on the synced tree: 147 / 192 / 45 passed; import gate exit 0;
  `PROVED: 13/13 stages, 62/62 checks` with the exact G5 stage list; doc links 3977 files, zero broken;
  backlog OK (167); ruff clean; base-deps venv `1 failed, 146 passed` at `test_scaffold.py:169`
  (`ModuleNotFoundError: No module named 'maistro_ext_harness'`). Logs: `/tmp/epic940-verify/*.log`.
- JSON contract: 7 items, exact `{slug,title,p}`, unique kebab slugs, P1-P3, md headings match in order.
- Diff vs `origin/develop` is exactly `ATTEMPT-RETRO.md` + the two planning docs; no product code.

## What didn't
- Inherited citations that did not resolve: `_upgrade.py:275` is `_UpgradeError`'s docstring (class
  is `:274`); `preflight()` spans `:346-388`, not `-375`; `test_check_extension_imports.py:393/:442`
  are a signature line and a blank (defs are `:392`/`:444`); `cli/_extensions.py:655` is the
  `extensions compat` command, not "inspect".
- G2 misattributed the dead-code exemption: `resolve_lock`/`materialize_lock` never appear in
  `_vulture_whitelist.py`; they survive via `__all__` (`__init__.py:898/:916`); the list pins
  `LockState` (`:81`) and `LockState.identity_keys` (`:599`). Slice 3 said to remove `:81` for
  `resolve_lock` — corrected.
- Omitted facts: `evaluate_compatibility` has a fourth, model-level caller (`packs.py:1302`,
  `InstallablePackRegistry.install`, itself unwired); `compat.ensure_compatible` (`:759`), the
  fail-fast `negotiate` form, has zero callers — the natural seam for slice 2. The harness carries a
  sixth range grammar (`maistro_ext_harness/manifest.py:71`). All recorded in the plan.
- Earlier rounds died on `"code":"insufficient_quota"`; this round reused the captured evidence
  (`dispatch-context.json`: #955/#956/#957 closed, #937 open) and made no GitHub calls.

## What might work next
- Supervisor validates `epic-940-slices.json` and seeds the seven slices; owner reviews the PR.
  Handoff only — not epic acceptance or closure.
- Implement in printed order: 1 grammar profiles → 2 single authority (wire `ensure_compatible`,
  cover `packs.py:1302`) → 3 install resolution + persisted lock → 4 upgrade preflight → 5 proof
  stages → 7 convergence; slice 6 is independent.
- Do not edit quality ledgers in ordinary work; add inventory-delta notes with every new test.
