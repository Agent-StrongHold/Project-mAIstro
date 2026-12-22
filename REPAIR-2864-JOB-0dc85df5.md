# #2864 bounded CI-repair evidence

Snapshot: issue #2864 only; assigned clean head b2c3a95f7707d7083b8f5730896f82d4503ba454; supplied base b186f8b8f5846073278919dffdf5c220fbb86a3e. No GitHub mutation or list refresh.

Scope: reproduce exact-debt-ledger with CI arguments, inspect commerce acceptance paths and relevant ADRs, run focused validation, and document blockers. Ledger amendments only if actual scanner evidence requires them. No unrelated implementation expansion.

Initial evidence: supplied check-0..4.log show dependency sync, Ruff lint/format, 128 commerce tests, and inventory passing. Starting ATTEMPT-RETRO.md contains committed merge markers; preserve its original content in git history, replace with this attempt's required four-section report after validation. No uncommitted incoming work.

Ambiguity: assignment requests named CI repair despite broader unresolved product acceptance. Proceed with focused CI diagnosis; do not claim complete product acceptance from unit tests.

Checkpoint 1: all three exact-debt-ledger steps PASS with CI-exact argv and RATCHET_BASE_REV=b186f8b8f5846073278919dffdf5c220fbb86a3e: provenance 60 consumers, shipped-surface truth complete, Vulture 1190 findings / 0 unclassified / commerce-unused-function 0. No unbanked identities exist; no ledger amendment justified. Separate execution-lifecycle gate FAILS: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`. This is not repairable via branch-local self-authorization under lane policy.

Checkpoint 2: independently reran `uv run ruff check .` (PASS), `uv run ruff format --check .` (8074 files PASS), `uv run pytest packages/commerce/tests -x -q` (128 PASS), and `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests` (128 unique, zero duplicates, PASS). No tests changed; existing +128 inventory delta is accurate. `uv run python scripts/check-merge-markers.py` FAILS solely on inherited ATTEMPT-RETRO.md; replace that file with the mandatory current retrospective, retaining original in starting-head history.

## Acceptance assessment

- Order fields/lifecycle/artifact refs/price/cost: existing type and service tests pass. This proves local domain behavior, not policy authorization of its new lifecycle; lifecycle gate remains blocking.
- Fulfillment provider estimate/preflight/submission, sandbox default: provider and shell tests pass with fake HTTP. Secret-only public service submission is broken: an independent `uv run python` probe with a valid address, a SUBMITTING order, real LuluFulfillmentProvider, injected SecretBackend and mocked store/registry raises `[FULFILLMENT_PROVIDER_NOT_CONFIGURED] Fulfillment provider lulu not configured; backend calls=0`. `services/commerce.py:167` checks is_configured before the provider's lazy credential-resolution path (`providers/lulu/provider.py:126-144`). The first probe used an incomplete address and failed `TypeError: ShippingAddress.__init__() missing 2 required positional arguments: 'name' and 'street1'`; corrected probe reproduced the actual defect. No credentials or network access used.
- Preflight interior/cover/product validation and honest refusal: passing tests include local real PDFs, wrong page counts, remote URL refusal, containment and unknown formats (`test_services.py:610-695`; `test_cli.py:218,247`).
- Widgets: presentation and action metadata pass (`test_widgets.py`); server-side governed action execution/reauthorization UNVERIFIED. `widgets/order_table.py:97-175` emits action dictionaries, not authorized Binding/Invocation calls.
- DoD BookMaker export to actual sandbox order from shell: UNVERIFIED. `test_cli.py:136` injects StubLuluClient at :99, blank PDFs at :32-60; it proves local dispatch/service reachability only.
- DoD non-book pattern without canvas: passing custom-format lifecycle shell test (`test_cli.py:352`), with the same fake HTTP limitation.

## Architecture reconciliation and disposition

Read accepted ADR-032, ADR-081226-a66b, ADR-081226-6b46, plus the commercial-ownership draft ADR-120826-2711 (not treated as authority). ADR-032 explicitly requires prior authorization for candidate-only lifecycle identities. ADR-081226-6b46 requires authorized Binding/Invocation and just-in-time referenced credentials; metadata and provider registration alone do not prove compliance. No scheduler, Goal store, authorization path, gates or ledgers changed.

Verdict: BLOCKED. The named exact-debt failure is not reproducible at this head. No policy-safe branch-local authorization repair exists. Owner action needed: land lifecycle approval independently on trusted develop; then revalidate integration candidate. Product follow-up needs canonical governed widget execution with allow/deny tests, a public secret-only submission fix with regression coverage/inventory delta, and real BookMaker/Lulu sandbox evidence. No production changes attempted in this bounded named-gate repair.

Progress: checked 1 item, done 0 (full acceptance), skipped 0, errors 1 remaining gate. Concrete repair: remove committed retrospective merge markers; report current evidence. Final validation: merge-marker gate PASS after retrospective replacement; Ruff lint/format PASS again; `git diff --check` PASS. Commit contains only ATTEMPT-RETRO.md and this evidence file; no new test inventory delta needed. Local commit message: `docs: record commerce CI repair evidence and resolve retrospective markers`.
