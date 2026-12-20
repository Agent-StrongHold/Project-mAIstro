# Attempt retrospective — lane L3032 (issue #3032, slice harness-family-plugins-m9e)

## What I tried
- Recovered the retired slice ledger `docs/planning/epic-942-slices.{json,md}` from git history (3c2b4194c9 / 358e845776) to get the slice's real scope prose: ship production `register_family` plug-ins bridging the M9-E platform-side suites (`run_adapter_conformance`, `run_connector_conformance`, `tool_skill`) into harness cases; only `tool` had pinned cases.
- Mapped families→suites via the gallery (`gallery-model-adapter` = capability-provider/provider-adapter; connector/tool = `tool` family; tool/Skill = `tool`+`skill`), honoring the closed family vocabulary (no "connector" family) and the harness's stdlib-only runtime.
- New `packages/maistro-ext-harness/src/maistro_ext_harness/platform_families.py`: opt-in bridge (dataclass bridges → `ConformanceCase`s), `platform` extra in pyproject, function-local maistro imports behind a fail-closed `PlatformSuitesUnavailable`, `--platform-families` CLI flag (exit 2 without the product). Import-hygiene fence extended to a second fenced file (same pattern as signing.py/cryptography).
- 20 new tests (`test_platform_families.py` +19, `test_import_hygiene.py` +1) + inventory note `docs/testing/inventory-notes/3032-harness-family-plugins-m9e.md` (+20, recorded via `check-suite-inventory.py --update`).

## What worked
- All gates green: harness suite 302/302; ruff check+format clean (whole tree); mypy 1286 files clean; vulture/radon/reachability/promotion-surface/model-egress/foreign-harness-egress all exit 0 with CI's exact arguments; scaffold gate (5 families end-to-end); doc links; shipped-surface truth; monorepo layout; reference-gallery + branch-policy tests.
- Real-subject proof: `uv run maistro-ext-harness run --path extensions/reference-gallery/packages/gallery-model-adapter --platform-families` → 14 passed (7 shared + 7 provider cases), exit 0 — acceptance 1 against the actual in-repo external-style package.
- Slice 1 (report provenance) has NOT landed on develop; my cases do not depend on its fields — the harness report's own `contract_version` covers provenance. Reconciled in the module docstring.

## What didn't
- First cut: `ConnectorSource` runtime_checkable isinstance refused honest LIST-only connectors (protocol requires all members) → replaced with capability-aware structural check.
- Tool/Skill case IDs had to be family-scoped (`toolskill/*` vs `skill/*`) because `builtin_cases()` pins registry-wide unique ids.
- Real bug caught late: the engine's lazy `_ensure_builtins` clobbered plug-ins registered before the first `family_plugin` call — the CLI's exact path ran only 7 shared cases over the gallery package. Fixed by forcing built-ins first inside `install_platform_families()`; regression test added.

## What might work next
- Slice 3 (real-backend legs) can add `requires_backend` cases to these plug-ins; the backend/waiver plumbing already flows through `_execute_case`.
- Slice 1 landing lets the bridge assert platform-report provenance fields.
- Slice 4 (scaffold templates) can emit the shapes my cases consume (PLUGIN spec+handlers, build_connector); the stale scaffold blurbs were deliberately untouched here.
