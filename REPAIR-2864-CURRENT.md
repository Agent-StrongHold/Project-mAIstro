# Issue #2864 repair checkpoint

- Frozen scope: issue #2864 only; assigned head `fe07b2a6a4def0dadb72f259869edf599474901f`, base `09ad85d61ee53730151f1b757bcb3cb027c3f643`; supplied dispatch-context.json and check-0..4.log only. No remote enumeration or GitHub mutation.
- Starting worktree clean. Existing implementation and previous notes preserved.
- Assignment is writer repair (not read-only verifier); focus is evidence-driven exact-debt-ledger validation. Existing notes describe lifecycle authorization and live-acceptance blockers; these claims require independent checks.
- Exact requested Vulture gate independently PASSED: 1190 findings, 0 unclassified, commerce-unused-function 0; no ledger amendment justified.
- Lifecycle gate independently FAILED: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization` (base 09ad85d61ee5). ADR-032 requires already-landed authorization; branch-side self-authorization is prohibited.
- Ruff lint/format pass; commerce pytest 128 passed; suite inventory 128 unique identities, no duplicates. Supplied check-0..4.log inspected and consistent with these results.
- Widgets inspected: order_table.py exposes status-dependent action metadata only, not an authorized action handler. services/commerce.py calls a registry provider directly. ADR-081226-6b46 requires authorized Binding/Invocation; compliance is not proven by widget metadata tests.
- Shell test_cli.py:136 uses generated blank PDFs and StubLuluClient, not finalized BookMaker output/live Lulu sandbox. Live DoD remains UNVERIFIED.
- Exact-debt-ledger's three steps from `.github/workflows/vulture-ratchet.yml` rerun with explicit `RATCHET_BASE_REV=09ad85d61ee53730151f1b757bcb3cb027c3f643`: provenance PASS (56 consumers), shipped-surface truth PASS, Vulture PASS. `origin/develop` and merge-base both resolve to that assigned base. No fetch/sync needed or performed.
- No implementation/ledger edits justified for the named exact-debt-ledger repair. External policy blocker prevents completion; commit focused acceptance evidence and retrospective without bypassing it.

## Acceptance review

All commands below were executed locally, not inferred from prior reports.

| Criterion | Evidence / limit |
| --- | --- |
| Order lifecycle, variables, artifact refs, price/cost; no payments | `uv run pytest packages/commerce/tests -x -q`: 128 passed, including test_types.py:150-246 and test_cli.py:624 round-trip tests. Lifecycle gate still rejects unapproved OrderStatus; acceptance blocked by trusted-base policy. |
| Print-on-demand estimate, preflight, submit; sandbox default; backend secrets | Same run covers test_lulu_provider.py:133,184,378-425 and test_cli.py:136. Production provider supports SecretBackend and sandbox default (provider.py:60-128). Full secret-only service submission/live sandbox acceptance UNVERIFIED; generated PDFs and stub client do not prove it. |
| Interior/cover preflight against format, honest refusal | Same run covers test_cli.py:218,247 and test_services.py:610-709; preflight.py:183-227 validates local artifacts and refuses remote URLs. |
| Order table and fulfillment status; governed actions reauthorized server-side | Widget tests pass presentation/metadata only (test_widgets.py:148-206). order_table.py:98 has no executable authorized action handler; services/commerce.py:165 invokes provider directly. Server-side Binding/Invocation allow/deny acceptance UNVERIFIED, not fulfilled by workspace isolation alone. |
| Finalized BookMaker artifact -> preflight -> sandbox order from shell | UNVERIFIED: test_cli.py:136 uses generated blank PDFs and StubLuluClient. No actual BookMaker export or live sandbox call performed. |
| Non-book orders without canvas | test_cli.py:352 custom-format lifecycle passed through production composition with stubbed HTTP boundary. |

## Disposition

BLOCKED: exact-debt-ledger failure is not reproducible; all three local CI-exact checks pass. Do not edit a correct ledger or evade ADR-032 by renaming the lifecycle. Authorized policy owner must separately land the lifecycle approval on trusted develop. Governed widget actions need canonical authorization integration and allow/deny tests (not a new authorization path); live DoD needs approved artifacts/credentials. No tests added; existing +128 inventory note verified, no inventory edit needed.

Checkpoint: checked 1, done 0, skipped 0, errors 1 (lifecycle gate); next: trusted-base authorization, then remaining action/live acceptance work. This round changes documentation only and preserves all inherited code and quality ledgers.
