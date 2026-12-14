# ATTEMPT-RETRO — merge resolution (develop sync 5fe850ae09 into L2863 at df6ba403cf)

> Per-lane scratch. Both sides of the conflict preserved below; full texts in
> git history at `df6ba403cf` (L2863 salvage round) and `5fe850ae09`
> (develop, #2888 decomposition lane).

## L2863 (HEAD side) — salvage round (catalog wheel assets + wizard render validation) at ab0609ac21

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

## develop side (5fe850ae09) — #2888 decomposition lane (auto-2888-2888-decomposition)

## What I tried
- Read the full dispatch context (`/home/dev/maistro/jobs/0a835340778a43bb9025566bc9653729/dispatch-context.json`): issue #2888 body + its one comment (children #2889/#2890 dependency note) + the relevant #2882 owner-decision thread (three-chains model, "no Lightning derivation path yet").
- Grounded the plan in reachable evidence: `docs/adr/ADR-021-conductor-seed.md`, `ADR-023-agent-crypto-ops.md:87-98`, `ADR-025-electrum-server.md` (Deferred, `:54`), `ADR-027-lightning-federation.md` (Deferred, `:6`), `docs/specs/SPEC-018-lightning-federation.md` (Proposed, `:6`), `packages/maistro-core/src/maistro/identity/_crypto.py` (`_SECP256K1_COIN_TYPES:34`, `_PATHS:50-58`, `derive_named:95`, import guard `:20-24`), `protocols/coins.py:67` (CoinLedger one-method boundary), `docker-compose.yml` (no Lightning service), bootstrap `plan.py` (no Lightning answer), and a repo-wide grep proving no `lnd|keysend|lightning|bip322|lnrpc` runtime code exists (one unrelated string literal hit).
- Matched the house format of prior decompositions (`docs/planning/epic-2703-slices.md`, `epic-948-slices.md`, JSON item schema).
- Wrote `docs/planning/epic-2888-slices.md` (7 slices, dependency order, per-slice scope + acceptance criteria, verified-state section, reconciliation notes) and `docs/planning/epic-2888-slices.json` (7 items, exact `{slug,title,p}` schema).
- Validated: JSON schema assertion script (7 items, kebab slugs, P0–P3), `uv run python scripts/check-doc-links.py` → 0 broken relative links (4017 files), `uv run ruff check .` → passed, `uv run ruff format --check .` → 8011 files already formatted.

## What worked
- Evidence-first decomposition: every gap claim in the MD is a verified file:line (e.g. no Lightning path in `_PATHS` at `_crypto.py:50-58`; ADR-027 `status: Deferred` at `:6`), so slices cite real state, not issue-text assumptions.
- Prior-epic format conventions made the JSON contract trivially satisfiable on the first schema check.

## What didn't
- First draft cited "the import guard at `:26`" in `_crypto.py`; the raise is at `:20-24`. Caught it by re-checking line numbers before committing and fixed via edit.

## What might work next
- Supervisor validates `epic-2888-slices.json` and seeds the 7 slices into the backlog; the epic owner reviews scope boundaries (slice 5 must not grow CoinLedger balances — that stays #2889).
- When slice 1 (ADR reactivation) lands first, slices 2–6 can proceed in order; none of this plan touches product code, ledgers, or gates.
