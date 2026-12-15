## What I tried
- Checked clean assigned head `fe07b2a6a4def0dadb72f259869edf599474901f`; froze scope to #2864 and supplied dispatch/check logs. Read repository instructions, ADR-032, ADR-081226-6b46, issue body, adjacent commerce implementation/tests and inventory note.
- Reproduced the exact-debt-ledger workflow's three commands against explicit assigned base `09ad85d61ee53730151f1b757bcb3cb027c3f643`; verified origin/develop resolves to that base.
- Ran lifecycle gate, Ruff lint/format, commerce pytest and suite inventory with long timeouts.
- Updated `REPAIR-2864-CURRENT.md` with independent validation and criterion-by-criterion acceptance limits. No implementation, test or ledger changes without a reproduced Vulture defect.

## What worked
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: PASS, 1190 findings, 0 unclassified, commerce-unused-function 0; rerun with explicit trusted base also passes.
- `check-ratchet-provenance.py` and `check-shipped-surface-truth.py --require-clean` pass with explicit trusted base; all three exact-debt-ledger steps are green locally.
- `uv run ruff check .` and `uv run ruff format --check .` pass (8052 files).
- `uv run pytest packages/commerce/tests -x -q`: 128 passed; `check-suite-inventory.py --suite packages/commerce/tests`: 128 unique identities, no duplicates. Existing inventory note needs no delta.
- Production local preflight refusal and custom non-book order paths are exercised by executed tests.

## What didn't
- `uv run python scripts/check-execution-lifecycles.py` fails: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- ADR-032 forbids candidate self-authorization. Branch-side ledger edits cannot resolve the trusted-base approval blocker.
- Governed server-side widget actions remain UNVERIFIED: order_table.py:98 returns metadata, not authorized dispatch; commerce.py:165 calls provider directly without canonical Binding/Invocation integration.
- Live shell DoD remains UNVERIFIED: test_cli.py:136 uses generated blank PDFs and StubLuluClient, not finalized BookMaker output/live sandbox. Full secret-only service submission also remains UNVERIFIED.

## What might work next
- Authorized policy owner separately lands OrderStatus approval on trusted develop; then sync and rerun lifecycle gate without changing policy.
- Integrate governed widget actions through existing canonical Binding/Invocation authorization and add server-side allow/deny tests with an inventory note.
- Supply approved finalized BookMaker artifacts and secret-backend sandbox credentials; execute real shell submission and retain sanitized provider evidence.
- Keep Vulture ledger unchanged unless an exact CI scan produces a genuine new identity; reported exact-debt-ledger failure was not reproducible at this head/base.
