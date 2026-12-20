## What I tried
- Read issue #2864 from the supplied dispatch snapshot, ADR-032, ADR-081226-6b46, commerce production code, tests, inventory note, and check-0..4.log; did not re-fetch remote state.
- Fixed lazy Lulu credential admission in `packages/commerce/src/commerce/providers/lulu/provider.py`: injected SecretBackend plus both required refs now counts as configured before async resolution. Updated the existing regression in `packages/commerce/tests/test_lulu_provider.py`.
- Ran commerce pytest, root Ruff lint/format, exact Vulture, ratchet provenance, shipped-surface truth, suite inventory, and execution-lifecycle gate.

## What worked
- `uv run pytest packages/commerce/tests -x -q`: 128 passed (one dependency deprecation warning).
- `uv run ruff check .` and `uv run ruff format --check .`: pass; 8074 files formatted.
- CI-exact Vulture: 1190 findings, 0 unclassified, `commerce-unused-function: 0`; provenance and shipped-surface gates pass. No ledger edit is warranted.
- Scoped suite inventory: 128 unique identities, no duplicate evidence, baseline matches; test count did not change.
- New behavior is asserted before `_ensure_client()` in the existing SecretBackend resolution test, covering the service's pre-invocation `is_configured` admission check.

## What didn't
- `uv run python scripts/check-execution-lifecycles.py` exits 1: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- Issue acceptance remains incomplete: widget actions are presentation metadata, not server-authorized Binding/Invocation calls (`packages/commerce/src/commerce/widgets/order_table.py:97-175`); live finalized BookMaker-to-Lulu sandbox fulfillment is not proven by the stubbed suite.

## What might work next
- Have the authorized policy owner land OrderStatus lifecycle approval on trusted develop, then rerun the unchanged lifecycle gate.
- Route widget actions through the canonical authorized Binding/Invocation path and add allow/deny behavior tests with an inventory delta.
- Validate a real finalized BookMaker artifact through shell preflight and an approved Lulu sandbox; retain explicit secret-only admission/refusal coverage.
