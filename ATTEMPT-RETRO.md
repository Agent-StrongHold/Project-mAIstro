## What I tried
- Snapshot: issue #3151 only, starting at 0857318467063b6aff2433620cc0b0e6d7afc84a.
- Inspected Workshop importer, library codec, models, stores and consumer tests; bounded repair to strict template JSON parsing in importer.py and adjacent tests.
- Read accepted ADR-121326-2861 (existing core importer/store authority) and proposed ADR-121926-b398 (not an accepted override). No execution/storage authority changes.
- Changed importer.py, added test_template_document.py and docs/testing/inventory-notes/3151-strict-template-json.md; ran uv sync --locked --extra dev.
- Prior result.json confirms checks=[] and agent_exit=1; there is no earlier validation to trust.
## What worked
- Initial git log and diff show a clean tree with no prior implementation to salvage.
- Workshop tests: 72 passed; importer coverage 97%. Inventory: 22,565 expected/collected; +23 cases documented.
- `uv run ruff check .` / `uv run ruff format --check .` passed.
- check-suite-inventory.py --suite packages/maistro-core/tests, check-test-duplicates.py, check-contract-markers.py, check-radon-baseline.py and check-reachability.py passed.
- CI-scope check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*' passed: 1,256 identities, no new debt.
- `uv run mypy packages/maistro-core/src/maistro/workshop/importer.py --follow-imports=silent` passed; git diff --check passed.
## What didn't
- Prior attempts ended with provider errors/rate limits and no implementation commit.
- Supplied job directory contains no check-*.log files; driver validation evidence unavailable.
- Red regression reproduced: `Failed: DID NOT RAISE TemplateRejected` for duplicate schema_version; fixed.
- Initial lint: `C901 _check_document_bounds is too complex (11 > 10)`; reduced branching, lint now passes.
- Incorrect default-scope Vulture invocation reported `Unreachable-code findings must be fixed` in an unchanged design test; corrected CI-scope rerun passed. No ledger changes made.
- Full issue remains incomplete: atomic Project installation, authorized alias remapping, unified YAML envelope and two-host PG acceptance are not implemented.
## What might work next
- Preserve this strict-JSON commit; do not treat it as issue completion (NEEDS-REPAIR).
- Extend the existing importer/protocol/store transaction boundary for catalog-only preview or explicit authorized Project target; avoid compensating writes that overwrite concurrent state.
- Define manifest-backed aliases/assets and canonical graph validation before writes; add shared fault/retry/restart and two PG-host tests.
- Finish all five issue acceptance bullets; remaining scope is listed in the inventory note. Checked: 1 issue, done: 0 full issues, skipped: 0, errors: 0 unresolved validation errors.
