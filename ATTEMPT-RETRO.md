# Attempt retrospective — #2862 core.host / core.shell split (develop-sync + post-merge verification round)

## What I tried
- Resolved the preserved origin/develop sync (16 commits) — only overlaps were this file and the `@vitejs/plugin-react` 6.3.1 bump; merged as f013ed1d2e with both retros preserved (L2826 round in the appendix).
- Re-verified every AC at the merge head against production behavior, myself (no driver check-*.log files existed): boundary gate live probe (shell→package import ⇒ exit 1 with named violation, clean ⇒ exit 0, tree restored); `npm run build` (gate + tsc + vite; DesignStudio 78.69 kB / DeckBuilder 31.48 kB as separate lazy chunks); `npm run lint`; `node --test tests/ci/shell-boundary.test.cjs` 5/5; `uv sync --locked --all-extras` then CI-exact gates: ruff check/format, mypy --strict core (918 files), suite inventory 21/21, retirement ledger 89 entries, typed-client (13 raw_fetch/46 hand-typed, none new), doc-links, promotion-surface, reachability, backlog, layout, a11y, bee-theme; backend `pytest packages/hive-conductor/backend/tests` 5430 passed/124 skipped (8:58); Playwright package-mount e2e 3/3.

### Develop lineage (48254f8d24, #2867/#2869 cohort round — preserved from the merge conflict)
- Salvaged the mid-merge state left by the rate-limited prior attempt (MERGE_HEAD 78980f73d2 = origin/develop ancestor, staged auto-merges intact): resolved the single conflicted file (`ATTEMPT-RETRO.md`, per-lane scratch) and committed the merge as 09ff216ab1. No reset/clean/restore.
- Reproduced the CI failure: `pytest packages/hive-conductor/backend/tests/test_design_packs_route.py` → `test_it_lists_exactly_the_eight_shipped_packs` FAILED (12 packs listed).
- `packages/hive-conductor/backend/tests/test_design_packs_route.py`: updated the pin to the twelve shipped packs (renamed test), module docstring names the M3-E cohort (#2867), and `test_canvas_is_a_binding_not_a_pack` now asserts the cohort's canvas shape (only social_media_workshop binds canvas).
- `packages/maistro-design/src/maistro_design/packs/artifacts.py`: real shell defect found while writing the cohort payload-kind pin — `payload_model()` documented "or `None`" but raised KeyError for a declared kind with no registered schema (caught only ValueError), making `parse_pack_artifact`'s step-3 PackArtifactError fail-closed unreachable for the three new kinds. Fixed: `except (ValueError, KeyError)`.
- `packages/maistro-design/tests/test_packs.py`: two new named pins — `test_m3e_workshop_backends_match_the_issue_contract` (exact backend sets per issue bullets) and `test_m3e_payload_kinds_are_named_and_fail_closed` (schema-less kinds fail closed; the workshop's operations_plan reuses the registered OperationsPlan schema and validates a real emission).
- New inventory note `docs/testing/inventory-notes/2867-m3e-cohort-contract-pin.md` (delta +2) recorded via `check-suite-inventory.py --update`, prose written.
- Gates: full hive backend suite, full maistro-design suite, full-tree suite inventory, ruff check+format, vulture with CI argv, mypy 10-package argv, promotion surface, radon, reachability, shipped-surface truth; snapshot → JSON → `pack_from_snapshot` round-trip executed for all 4 new packs.

## What worked
- Post-merge, nothing regressed: every gate that passed at 70ceaf8f00 passed again at f013ed1d2e; the backend suite count is identical, and the package-mount e2e passes against the bumped vite toolchain.
- AC evidence chain is complete: AC-1 host = backend `main.py` `_include_optional_router` (app.state.optional_routers reporting, degraded events, routes.design/canvas mounting) + shell nav from manifest; AC-2 moves verified (old `src/pages` paths gone, `src/packages/canvas/` holds the UI, live build-error probe); AC-3 `/health` projection → `Requires package {label}` gate, e2e 3/3; AC-4 bee/hive gate OK + "mAIstro's Workshop"/Workshop Agent copy; AC-5 ledger reconciliation section in WORKSPACE-RETIREMENT-DELETE-MAP.md + single mount authority (no duplicated route/store/auth).

### Develop lineage (48254f8d24, #2867/#2869 cohort round — preserved from the merge conflict)
- The merge salvage: `git commit` completed the ort merge cleanly (09ff216ab1).
- Full hive backend suite on the committed head: **5424 passed, 125 skipped, 0 failed** (8:57) — the exact CI `test` job assertion failure is gone.
- Full maistro-design suite: 782 passed, 1 skipped (783 collected = 781+2).
- Full-tree `check-suite-inventory.py`: ok, 21 suites, 41274 unique identities.
- ruff check/format clean (7978 files); vulture CI argv 1196→1196 exit 0; mypy "Success: no issues found in 1204 source files"; promotion surface, radon 124→124, reachability, shipped-surface all exit 0.
- Non-vacuity proofs: the KeyError test failed against the pre-fix shell; the backends pin failed when plant_shop.yaml was mutated to add canvas (manifest then reverted byte-exact; `git diff` clean).

## What didn't
- First mypy run failed on `maistro_bootstrap.cli import-not-found` — an env gap (I had `--extra dev`; CI's quality-mypy uses `--all-extras`), not a code defect; resolved by env parity, no edits.
- `git diff --check` flags a pre-existing blank-line-at-EOF in develop's `2826-validation.md` — cosmetic, another lane's commit, no gate covers it; left untouched.
- Full docker-compose e2e (266 cases) not re-run post-merge; it was 266/0 at 70ceaf8f00 and the merge's only frontend delta is the vite plugin patch bump, re-proven via build/lint/e2e.

### Develop lineage (48254f8d24, #2867/#2869 cohort round — preserved from the merge conflict)
- The prior round's claim "payload_model() returns None and judged emissions fail closed" was false for the new kinds — nothing had actually called it with them. The first version of the payload-kind test caught both the KeyError crash and (after that fix) the wrong assumption that all three new kinds are schema-less: social_media_workshop's judged kind `operations_plan` is registered (OperationsPlan reuse) — the test now names that split.
- `uv run python` at the repo root cannot import maistro_design; needed `uv run --package maistro-design` for the round-trip probe.
- `PackManifestSnapshot` is digest+body (no `model_dump`); the round-trip probe serializes body+sha256 through JSON instead.

## What might work next
- Hosted CI re-run for runner-environment parity; every job this branch touches is proven locally at the merge head.
- Remaining shell scope (pattern picker, import/export, widget registry as product surfaces) stays with epic siblings #2861/#2863/#2864, as the inventory note records.
- `conductor_name` identifier/setting key intentionally kept (API contract); rename later via OpenAPI regen.

### Develop lineage (48254f8d24, #2867/#2869 cohort round — preserved from the merge conflict)
- Optional thickening (deferred by prior rounds, unchanged): payload models for InventorySnapshot/CurriculumOutline/Manuscript + whitelist entries + manifest 2.0.0 bumps — now guarded by `test_m3e_payload_kinds_are_named_and_fail_closed` as a conscious edit.
- When #2866's JSON workspace-pattern importer lands in-tree, these four patterns may need JSON exports alongside the YAML manifests.
- CI noise only: "Event loop is closed" teardown warnings remain documented pre-existing noise (quality.yml:115-117), not failures.

## Historical appendix
- Lane L2826 round (develop tip f5bf1e6b1d): pack-lane spawn-refusal repair in `pack_lanes.py` (CREATED → CANCELLED, refuse dispatch without sandbox); factory suite 101 passed; no production `PackLane(` runner exists yet.
- Lane L2828 prior round: REPAIR-2828-NOTES.md and git history (d9f8fc5cb4).
