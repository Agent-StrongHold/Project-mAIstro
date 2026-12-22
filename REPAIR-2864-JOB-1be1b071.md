# Repair #2864 — job 1be1b071

Frozen scope: issue #2864, assigned clean head c1fecc47aa40d33bcd99bd63038afb7419fa0000 and base b186f8b8f5846073278919dffdf5c220fbb86a3e. Process only supplied dispatch evidence/check logs, commerce implementation/tests, relevant ADRs and named CI gates. No GitHub mutations or policy ledger edits beyond explicitly allowed evidence-driven vulture repair.

Initial evidence: check-0..4.log inspected: dependency check, Ruff lint/format, 128 commerce tests and suite inventory pass. Independently rerun acceptance/gates before relying on these. Prior notes are claims, not fresh verification. Existing worktree clean; no salvage patch needed.

Acceptance snapshot: Order lifecycle/data; Lulu estimate/preflight/submit, sandbox default and backend secrets; honest interior/cover validation; widgets with server-side reauthorization; finalized BookMaker artifact to sandbox from shell; non-book orders without canvas. Live acceptance and policy approval must not be inferred from stub tests.

Fresh gate results: with RATCHET_BASE_REV=b186f8b8f5846073278919dffdf5c220fbb86a3e, all three exact-debt-ledger steps PASS: provenance (60 consumers), shipped-surface truth, Vulture (1190 findings, 0 unclassified, commerce-unused-function 0). No vulture edit justified. Resolver reports actual merge-base 2d35c37280b8 (verified by git merge-base), not the supplied develop tip. Lifecycle check FAILS: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`. ADR-032 requires prior authorization; no candidate grant/renaming bypass permitted. The nonexistent path packages/commerce/services/commerce.py was a read typo; production source is under src/commerce.

## Focused validation and acceptance

- `uv run ruff check .`: PASS. `uv run ruff format --check .`: PASS (8070 files).
- `uv run pytest packages/commerce/tests -x -q`: PASS, 128 tests. Existing pytest-asyncio configuration and anyio CallSpec2 deprecation warnings only.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`: PASS, 128 unique identities, no duplicates. Existing +128 inventory note remains correct; no tests or inventory changes needed.
- `git diff --check`: PASS.

| Criterion | Executed evidence and limits |
| --- | --- |
| Order lifecycle, variables, artifact refs, price/cost, no payments | Passing test_types.py:191-250 and test_cli.py serialization/composition tests; domain service inspected. Lifecycle approval remains BLOCKED by gate above. |
| Print-on-demand estimate/preflight/submit, sandbox default, backend secrets | Passing test_lulu_provider.py plus shell composition tests. provider.py:60-148 supports lazy SecretBackend resolution and sandbox default. Backend tests at test_lulu_provider.py:378 call private `_ensure_client`; full secret-only service submission is UNVERIFIED because services/commerce.py:165 checks `is_configured` before provider submission. No external sandbox request made. |
| Interior and cover preflight; honest refusal | Production services/preflight.py:183-227 dispatches both artifacts and merges results; test_cli.py:218,247 and test_services.py refusal cases pass. |
| Order table and fulfillment status; governed actions reauthorized server-side | Presentation tests pass (test_widgets.py:148-250). order_table.py:98 returns status-dependent metadata only; services/commerce.py:172 calls provider directly. Actual authorized Binding/Invocation allow/deny path is UNVERIFIED; presentation/workspace scoping is not authorization proof (ADR-081226-6b46). |
| Finalized BookMaker artifact -> shell -> sandbox order | UNVERIFIED. test_cli.py:136 passes but uses generated PDFs and StubLuluClient (test_cli.py:89-96,122-125), not an actual BookMaker export or live Lulu response. |
| Non-book orders without canvas | Passing test_cli.py:352 custom-format lifecycle through production shell composition with a stub provider boundary. |

## Disposition

BLOCKED, not merge-ready. Exact-debt-ledger is locally green; changing a correct vulture ledger would not repair the demonstrated lifecycle authorization failure. No implementation changes made or guessed scanner findings banked. ADR-032 prior-authorization requirement takes precedence over simply introducing OrderStatus. An authorized owner must land the lifecycle approval separately; revalidate on the resulting trusted integration base. Then wire/test widget actions through the existing canonical authorization path and exercise actual approved BookMaker/sandbox credentials and artifacts. Secret-only submission needs a public-service regression test and focused repair in a subsequent authorized implementation round.

Inherited branch diff also includes non-commerce changes relative to supplied develop; this focused round preserves them and does not certify them. Hosted merge-candidate status remains UNVERIFIED. No fetch, merge, remote mutation, policy edits or new tests.

Checkpoint: checked 1 issue, done 0, skipped 0, errors 1 (lifecycle policy gate). Next: external trusted-base authorization and remaining acceptance work. Deliverables this round: this evidence note and updated ATTEMPT-RETRO.md, committed locally.
