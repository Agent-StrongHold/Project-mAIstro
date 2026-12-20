---
inventory-delta:
  packages/maistro-core/tests: +23
---
# #3151 strict template JSON boundary (partial delivery)

Adds 23 executable cases in `workshop/test_template_document.py` covering duplicate
keys at envelope/template/opaque-seed depth, exact integer schema versions,
nonfinite constants and exponent overflow, unknown fields, malformed UTF-8/JSON,
byte/depth boundaries, escaped structural characters, canonical positive round-trip,
and nonfinite serialization refusal. Invalid imports run through the production
reference importer/runtime/stores and preserve an existing catalog entry and Home
revision. This is not an assembled host or PostgreSQL installation proof.

Before the repair, the duplicate schema-version consumer regression failed with
`Failed: DID NOT RAISE TemplateRejected` on starting SHA
`0857318467063b6aff2433620cc0b0e6d7afc84a`.

Executed validation:
- `uv run pytest packages/maistro-core/tests/workshop -x -q --cov=maistro.workshop.importer --cov-report=term-missing` — 72 passed, importer coverage 97%.
- `uv run ruff check .` and `uv run ruff format --check .` — passed.
- `uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests` — passed, 22,565 collected and expected.
- `uv run python scripts/check-test-duplicates.py` — passed.
- `uv run python scripts/check-contract-markers.py` — passed (existing ledger debt unchanged).
- `uv run python scripts/check-radon-baseline.py` and `uv run python scripts/check-reachability.py` — passed.
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` — passed (1,256 identities, zero new debt). An earlier default-scope invocation was invalid for CI and failed on unrelated test/backend findings; no ledgers were edited.
- `uv run mypy packages/maistro-core/src/maistro/workshop/importer.py --follow-imports=silent` — passed.

## Remaining acceptance / ADR reconciliation

Accepted ADR-121326-2861 keeps the existing importer/store/runtime boundary; this
repair adds no store, scheduler or execution authority. ADR-121926-b398 is Proposed,
not an accepted override. The existing implicit Home install behavior is deliberately
not presented as satisfying the issue's explicit-Project contract.

UNVERIFIED / not implemented here: unified YAML/JSON envelope and semantic digest;
package/graph validation; portable aliases and authorized remapping; catalog-only
preview and explicit Project targets; transactional installation/idempotency/restart;
approval diffs and upgrade CAS; two PG-backed hosts with distinct bindings; all eight
reported observations. No full issue-closure claim is made.
