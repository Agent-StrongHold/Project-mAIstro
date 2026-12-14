# Issue #2864 repair snapshot

- Assigned worktree: auto-2864-2864-commerce-package-order-fulfillmentprovider.
- Frozen head: 40de3ae2cbc7c3877bf236aabddd0b0497ec02b3; base: 09ad85d61ee53730151f1b757bcb3cb027c3f643.
- Scope: this issue only; inspect existing commerce production/tests, relevant ADRs, supplied check-0..4.log, and run exact-debt-ledger plus focused acceptance validation. No GitHub operations or grant edits.
- Initial worktree clean. Existing implementation retained.
- Ambiguity: dispatch includes writer/verifier instructions; assigned repair lane and mandatory local commit mean writer mode. No speculative production changes.
- Acceptance snapshot: Order domain lifecycle/data; sandbox fulfillment with secret backend; honest artifact preflight; widgets with server reauthorization; shell finalized BookMaker sandbox order; non-book orders without canvas.

## Reproduced gate results
- Supplied check-0..4.log: sync, Ruff check/format, 128 commerce tests, inventory pass (driver evidence).
- Independently executed CI-exact Vulture command with RATCHET_BASE_REV=09ad85d61ee53730151f1b757bcb3cb027c3f643: exit 0; 1190 findings, 0 unclassified, commerce-unused-function 0. No evidence warrants a ledger amendment.
- Independently executed execution-lifecycle gate with same trusted base: exit 1, `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- origin/develop resolves to the assigned base and is the merge base. ADR-032 explicitly requires a previously landed authorization; no in-branch grant or state renaming is permitted as repair.
- Exact-debt-ledger's other two workflow commands independently pass: `uv run python scripts/check-ratchet-provenance.py` and `uv run python scripts/check-shipped-surface-truth.py --require-clean`, same trusted base.
- `uv run ruff check .` and `uv run ruff format --check .`: pass.
- `uv run pytest packages/commerce/tests -x -q`: 128 passed; dependency deprecation warnings only.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`: pass, 128 unique identities. No test changes; existing inventory delta remains correct.

## Acceptance and residual risk
- Order data/lifecycle: existing type/service tests pass; production OrderRecord and transitions retain variables/artifacts/price/cost, with no payment processing. Lifecycle policy approval is still blocked.
- Fulfillment: existing provider tests exercise estimation/preflight/submission and sandbox default. Provider supports SecretBackend injection, but end-to-end secret-only service submission is UNVERIFIED: provider `is_configured` requires an initialized client, while service checks it before calling async submission; lazy secret resolution occurs inside provider async paths. No speculative repair outside the named gate was made.
- Preflight: generated local PDF success and remote-URL refusal tests pass; service normal submission requires SUBMITTING, reached after successful preflight (`services/commerce.py:118-121,146-150`).
- Widgets: table/status tests pass, but action metadata is status-derived (`widgets/order_table.py:97-175`) and permission strings are registry metadata (`widgets/registry.py:54,62`), not executed server authorization. Mutation APIs accept workspace IDs without principal/policy. Server reauthorization remains UNVERIFIED, not satisfied by workspace isolation tests. ADR-081226-6b46 requires an authorized Binding/Invocation boundary.
- Shell DoD: `tests/test_cli.py:136-216` passes through production command/service composition but injects StubLuluClient (`:61-75,94-99`) and blank generated PDFs (`:36-57`). Finalized BookMaker artifact -> actual sandbox provider order remains UNVERIFIED; no supplied artifacts or approved sandbox credentials were used.
- Non-book without Canvas: passing `TestNonBookPattern.test_custom_format_order_lifecycle` exercises custom-format orders independently of Canvas.

## Disposition
BLOCKED. Checked 1 issue; done 1 bounded repair evaluation; skipped 0; errors 1 lifecycle policy gate. No production/tests/ledger/grant changes justified by the named failure. Next: authorized owner lands lifecycle approval on trusted base; canonical governed widget integration and meaningful allow/deny tests; approved live artifact/sandbox validation. This documentation-only checkpoint preserves evidence rather than repeating an unsupported repair.
