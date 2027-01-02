# Issue #2864 repair checkpoint

Frozen scope: assigned issue #2864, starting HEAD bf459dbaf604d2fb7c560a5d4b51e2aea879c04a, trusted base 330ca84812cf0ec04d6b28044772de45d4030ffd, existing commerce production/tests, supplied job check logs, relevant accepted ADRs, and this attempt's evidence/retrospective. No new issue/PR enumeration. Initial worktree was clean; no salvage needed.

Read supplied check-0..4.log: dependency sync, lint, format, 128 tests and suite inventory pass. Independently reran all three exact-debt-ledger commands with RATCHET_BASE_REV=origin/develop: provenance passes (60 consumers), shipped-surface truth passes, Vulture passes (1190 findings, 0 unclassified; commerce-unused-function 0). Named CI failure is not reproduced; no speculative ledger amendment warranted.

Independently reran check-execution-lifecycles.py with the same trusted base: exit 1, `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`. Accepted ADR-032 requires already-landed authorization; candidate ledger cannot grant itself permission. This remains an external policy-owner blocker. No policy/grant edits permitted in this lane (Vulture exception does not extend to lifecycle policy).

Assumption: this repair round targets the explicitly named exact-debt-ledger failure, not an unbounded redesign of the previously identified authorization gap. Validate and report remaining issue acceptance gaps rather than inventing another authorization path or weakening gates.

## Independent acceptance audit

- Order lifecycle, variables, artifact references and costs: existing test_types.py::TestOrderRecord and test_cli.py::TestSessionPersistence pass; production service confirms, preflights and submits orders. Architecture permission remains blocked by the lifecycle gate above. No payment path added or changed.
- FulfillmentProvider: existing Lulu estimate, address refusal, sandbox default, upload and secret-backend unit tests pass (test_lulu_provider.py). Production provider.py:58-143 resolves logical secret refs lazily and defaults to sandbox. End-to-end secret-backend-only service submission remains UNVERIFIED: services/commerce.py:166 checks is_configured before submission, while provider.py:141 reports only an already-created client. Backend unit tests do not prove this composition.
- Preflight: services/preflight.py:180-210 refuses remote URLs and validates both local PDFs. Existing TestPreflightOrderHonesty tests pass for invalid page count, unknown format, containment and remote URL refusal; test_cli.py:247 exercises shell refusal. Service only transitions to SUBMITTING after passed preflight (services/commerce.py:118-121).
- Widgets: existing table/status rendering tests pass. Governed server-side action reauthorization is NOT proven: widgets/order_table.py:94 returns status-derived action metadata; services/commerce.py:173 directly calls provider.submit_order with no authorized Binding/Invocation boundary. Accepted ADR-081226-6b46 requires that boundary; workspace isolation tests are not permission-decision tests.
- Shell DoD: `uv run commerce --help` passes and TestBookShellPath::test_full_path_reaches_sandbox_order passes. test_cli.py:120-123 generates synthetic PDFs and its context injects a stub Lulu client; actual finalized BookMaker export to live Lulu sandbox remains UNVERIFIED. No approved credentials/artifact were supplied for external validation.
- Non-book without canvas: TestNonBookPattern::test_custom_format_order_lifecycle passes using a custom poster format in the production CLI composition.

## Validation results

- `uv run pytest packages/commerce/tests -x -q`: 128 passed, 1 dependency warning (pytest CallSpec2 deprecation); fixture loop-scope deprecation also emitted.
- `uv run ruff check .`: pass.
- `uv run ruff format --check .`: pass, 8061 files already formatted at validation time.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`: pass, 128 unique identities, no duplicates.
- `uv run commerce --help`: pass; `git diff --check`: pass before final documentation changes.
- All three exact-debt-ledger steps: pass against origin/develop = assigned base. Lifecycle gate: exit 1 as quoted above.

No production/test/ledger changes: named failure is not reproducible, and no grant can be manufactured in this branch. Existing inventory note (+128) matches measured inventory, so no inventory edit or new test note is needed. Changed files this attempt: REPAIR-2864-LATEST.md and ATTEMPT-RETRO.md only. Remaining blockers are explicit, not silently treated as accepted.

Progress: checked 1 assigned issue; done 0 (acceptance incomplete); skipped 0; errors 1 (lifecycle policy gate); next: authorized policy owner lands lifecycle approval separately, implement canonical governed actions, validate real export/sandbox and secret-backend composition. Verdict: BLOCKED.
