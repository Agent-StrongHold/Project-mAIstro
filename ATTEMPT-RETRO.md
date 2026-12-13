# Attempt retro — lane L2863, verifier-evidenced repair round at head 172a3ad8f2ab (develop base f5bf1e6b1dc8)

## What I tried
- Read job 8f3e65dfe dispatch context (issue #2863 body + 28 comments, epic #2860), the prior verifier's check logs in job 12d6f57238 (check-0/1/2: uv sync, ruff check OK, `ruff format --check` → "3 files would be reformatted"), and prior result e3b4e301 (provider_error, no work lost).
- Confirmed the prior repair commit df037c0cec (already at HEAD via merge 172a3ad8f2) fixed the format failure: re-ran the full battery at HEAD.
- Battery at HEAD (all with repo-standard argv): `uv sync --locked --extra dev`; `uv run ruff check .` pass; `uv run ruff format --check .` pass ("7988 files already formatted"); `uv run pytest packages/maistro-catalog/tests -q` pass; `uv run mypy packages/maistro-catalog/src` pass; `uv lock --locked` pass; `scripts/check-suite-inventory.py` ok (22 suites); `scripts/check-reachability.py` exit 0 (1623 modules, 75 unreachable — unchanged from base, catalog modules reachable); `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exit 0 (1196 = 1196, 0 unclassified); `scripts/check-cross-package-imports.py` ok; `git diff --numstat origin/develop -- quality/` empty (merge lost no ledger rows).
- Acceptance walk: dragons-new-friend loads from YAML + renders via `uv run maistro-catalog template dragons-new-friend`; jungle-coloring (non-book) loads through the same loader; 4 ProductFormats with trim/bleed/binding/pages/pricing/is_active; 3 widget manifests with `catalog.*` capability refs; validation rejects bad pattern/age/missing fields.
- Closed a real coverage gap: versioning/parent-lineage (issue criterion 1) had zero test coverage — added `test_template_versioning_and_parent_lineage` (concrete model, UUID coercion, version ge=1, both degenerate paths via pytest.raises).
- Fixed stale inventory note `docs/testing/inventory-notes/maistro-catalog-package.md`: front-matter +39→+40, corrected section counts (ProductTemplate 11→12 bullets, ProductFormat heading 8→9), added the CLI Tests (4) section, totals now 35+4+1=40; `check-suite-inventory.py` re-run ok after the edit.

## What worked
- The prior repair's fixes held: ruff format/check, vulture (CI argv), reachability, suite inventory all green at HEAD — the verifier's only recorded failure is resolved.
- Protocol-vs-model split is coherent: top-level `ProductTemplate` is the runtime_checkable protocol; the concrete model lives in `maistro_catalog.types`; loader + CLI + tests all exercise it.
- DoD proven at terminal scope: `uv run maistro-catalog template dragons-new-friend` renders the BookMaker template; `jungle_coloring.yaml` proves a non-book pattern reuses the package unchanged.

## What didn't
- First version of the new test instantiated `ProductTemplate` directly and hit `TypeError: Protocols cannot be instantiated` — the top-level export is the Protocol, not the pydantic model; fixed by importing `ProductTemplate as ConcreteProductTemplate` from `maistro_catalog.types`.
- Owner ambiguity stays unresolved (recorded, not guessed away): whether DoD "renders in the shell" requires hive-conductor UI form/wizard rendering. This round treats terminal scope (CLI + manifest + protocol) as the package-side contract; UI integration is epic-level (#2860) and not this issue's package work.
- "Governed actions resolve canonical capability refs" is proven only at declarative scope: capability refs are static `catalog.*` strings on WidgetManifest (CLI renders them; tests assert them); no model-selected endpoints exist in the package (no LLM code, fixed CLI subcommands). The resolution machinery (WidgetRegistry / governed action plane) is an unlanded epic core protocol.

## What might work next
- A lane with merge authority can land this as-is; the only open call is the owner's on "renders in the shell" (terminal vs hive-conductor UI) — if UI scope is wanted, follow WORKSPACE-CUTOVER-PLAN P0.6 and #2860's widget-registry protocol rather than bolting UI into this package.
- Follow-ups from prior retros stand: SQLModel persistence + maistro-server catalog endpoints; migrating the ~86 `# noqa: vulture -` rationales into quality/vulture-baseline.json needs the two-merge grant dance (grant first, then change).
- If CI re-fails on anything, re-check `quality/` row counts after merges per AGENTS.md (`git diff --numstat origin/develop -- quality/`) — vulture-baseline.json is a multiset.
