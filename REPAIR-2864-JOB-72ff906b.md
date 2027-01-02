# Issue #2864 repair snapshot

- Assigned head: c85b6ca61cefe0dea3568ffff93a22232b69a8eb; base: 330ca84812cf0ec04d6b28044772de45d4030ffd.
- Initial worktree clean. Scope frozen: issue #2864; supplied job check logs; commerce production/tests, relevant ADRs and gate configuration; this report and mandatory retrospective. No GitHub operations.
- Primary repair target: exact-debt-ledger. Only amend vulture ledger if an actual scan establishes retained unbanked identities; no speculative edits.
- Acceptance snapshot: Order fields/lifecycle; sandbox POD estimates/preflight/submission with secret backend; honest product-format preflight; order/status widgets with server reauthorization; finalized BookMaker shell-to-sandbox demonstration; non-book orders without canvas.
- Assumption: writer lane (explicit assigned repair); verify current evidence before changing code. External sandbox credentials and policy authorizations are not presumed available.

## First checkpoint

- Supplied check-0..4 logs inspected: dependency setup, lint, formatting, 128 tests and inventory passed. Independently executed exact vulture scan: exit 0, 1190 findings, 0 unclassified, commerce-unused-function 0. No ledger edit justified.
- Independently executed provenance and shipped-surface gates with RATCHET_BASE_REV set to the resolved assigned base: both pass (60 consumers; complete matrix).
- Lifecycle gate independently fails: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- Read accepted ADR-032 and ADR-081226-6b46. Candidate lifecycle self-authorization is forbidden; authorized Binding/Invocation is required. No attempt to rename statuses or add a competing execution/authorization mechanism.
- Production services/commerce.py:173 directly calls provider.submit_order; policy integration is not established by workspace scoping.

## Completed validation

All commands used uv and long (1200-second) timeouts; no background work.

- `uv run ruff check .`: exit 0.
- `uv run ruff format --check .`: exit 0, 8064 files already formatted.
- `uv run pytest packages/commerce/tests -x -q`: exit 0, 128 passed; pytest-asyncio unset loop-scope and anyio CallSpec2 dependency deprecations only.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`: exit 0, 128 unique tests, no duplicate evidence. No tests added; existing inventory delta unchanged.
- `uv run commerce --help`: exit 0, installed console entry point exposes order/preflight commands.
- `git diff --check`: exit 0.
- Exact vulture argv: `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0; resolved baseline 330ca84812cf. Other exact-debt job steps used `RATCHET_BASE_REV=330ca84812cf0ec04d6b28044772de45d4030ffd` and passed.

## Acceptance audit and disposition

| Criterion | Executed evidence / limit |
| --- | --- |
| Order lifecycle, variables, artifact references, price/cost; no payments | Passing test_types.py and test_services.py exercise records, costs, transitions. Policy authorization remains BLOCKED by the lifecycle gate. No payment implementation added. |
| POD estimate/preflight/submission, sandbox default, secret backend | Passing test_lulu_provider.py covers estimates, default sandbox, backend resolution and upload containment. Production provider.py:104 resolves backend secrets; client.py:60 defaults sandbox. Submission integration only exercised with StubLuluClient, not live provider. |
| Honest interior/cover format validation | services/preflight.py:180 runs both artifact validations and refuses non-local URLs. Passing test_cli.py:247 checks ARTIFACT_NOT_LOCAL and failed status; generated-PDF validation and refusal cases pass. |
| Order/status widgets and governed server-side actions | test_widgets.py passes presentation/action metadata tests. order_table.py:98 only returns status-based action metadata; services/commerce.py:173 directly calls provider submission. Governed server allow/deny integration remains UNVERIFIED and needs actual canonical Binding/Invocation integration, not widget-local authorization. |
| Finalized BookMaker artifact reaches sandbox order from shell | UNVERIFIED: test_cli.py:136 uses generated PDFs and StubLuluClient (created at :95), not a finalized BookMaker export or live sandbox response. `commerce --help` proves only shell entry-point availability. |
| Non-book orders without canvas | Passing test_cli.py:352 custom-format lifecycle exercises creation and generic preflight with the production CLI dispatch. |

Named failure is not reproducible; no production, test, gate, or ledger edits warranted for it. Hosted CI was not queried and remains UNVERIFIED. This round is BLOCKED: a policy owner must land lifecycle authorization on trusted develop separately; then rerun the unchanged gate. Acceptance gaps must be addressed using the canonical execution and governed invocation seams. No GitHub mutations or destructive git commands performed.
