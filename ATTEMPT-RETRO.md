# ATTEMPT-RETRO — L2863 salvage round (catalog wheel assets + wizard render validation) at ab0609ac21

## What I tried
- Salvaged the uncommitted state inherited at ab0609ac21 (staged renames of `packages/maistro-catalog/{formats,templates}/*.yaml` into `src/maistro_catalog/`, plus loader.py `_PACKAGE_ROOT` → package dir and a `render_wizard_step` edit wiring per-field validation into `FieldRender`).
- The radon gate failed on the salvaged edit: `types.py render_wizard_step -> C (16)` unbaselined. Refactored instead of banking a grant: extracted `_step_variables`, `_required_fields_filled`, `_render_field` (all ≤ B), preserving exact semantics including `data.get(f)` (no default) in the required-fields check.
- Added 3 tests pinning the render-validation contract (field pattern error blocks step; missing-required label error; optional-field select error blocks an all-optional step); recorded delta via `check-suite-inventory.py --update --note 2863-catalog-wizard-render-validation` and wrote the note prose.
- Completed the relocation's intent: registered `maistro-catalog` in `scripts/verify-wheel-imports.py` PACKAGES with `data_files` for all 6 YAMLs — the gate previously built the catalog wheel but verified nothing (in neither PACKAGES nor SKIPPED_DISTS).
- Proved the wheel: `uv build` bundles the 6 YAMLs; clean venv at `/` loads all templates/formats, renders validation errors, and `maistro-catalog templates|formats|widgets` works from the installed wheel.

## What worked
- `uv run pytest packages/maistro-catalog/tests -q`: 43 passed; `uvx interrogate -f 75 packages/maistro-catalog/src`: 76.5% (new helpers docstringed); mypy 5 files clean; ruff check+format clean (8019 files).
- Full root `tests/` tree: **7300 passed, 142 skipped, 0 failed** (969s) — 7300+142 = 7442 = recorded inventory.
- All gates with CI argv: radon 124=124 (0 unbaselined), dependency-namespaces, extension-imports ×2, promotion-surface, reachability, convergence-matrix, suite-inventory 22/22, ratchet-provenance, shipped-surface-truth `--require-clean`, plus `tests/test_verify_wheel_imports.py` 23 passed and the five meta-scope suites (220 passed).
- Wheel gate with CI argv (`--dist dist/ --python 3.12`): maistro-catalog bare 7 checks / all 11 checks passed; full-tree run "All wheels import from a clean venv".

## What didn't
- First pass skipped running the gates before refactoring assumptions — the radon C(16) was only found by running `check-radon-baseline.py` on the salvaged state; run gates first, always.
- `uv run interrogate` fails to spawn in the locked dev venv (rsi-fitness extra only); used `uvx interrogate` — same finding as the prior round's xenon.

## What might work next
- Hosted CI re-run on this head: pip-audit remains the only locally-unprovable job (registry outage per its own log; local `check-dependency-namespaces` + promotion-surface green). wheel-imports is now locally proven (was unproven in all prior rounds).
- Follow-ups unchanged: SQLModel persistence + maistro-server catalog endpoints; "renders in the shell" UI-scope owner decision (#2860/#2862).
- When #2866's JSON workspace-pattern importer lands in-tree, catalog patterns may need JSON exports; the wheel data_files list would need those files added.
