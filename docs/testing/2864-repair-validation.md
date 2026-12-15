# #2864 repair validation — 2026-12-15

## Scope and salvage

Frozen assignment: issue #2864; starting head `af7a3c461b694aa8c79df55b2844d2d0ca824a90`;
trusted develop `330ca84812cf0ec04d6b28044772de45d4030ffd`.
The worktree contained a preserved merge of that develop commit, with only
`ATTEMPT-RETRO.md` conflicted. Staged and unstaged diffs and retrospective
versions were backed up outside the worktree to `../incoming-2864*`.
`git fetch origin` succeeded and resolved to the same develop commit.
Merge `85c3b137a9` preserves all incoming develop changes unchanged and resolves
the retrospective. `git merge-base --is-ancestor origin/develop HEAD` exits 0.
No production code, tests, quality ledger, grant, or gate was edited this round.

## Independently executed validation

Commands below ran with long (1000-second) timeouts, not inferred from prior logs.
All three steps of `.github/workflows/vulture-ratchet.yml`'s `exact-debt-ledger`
job passed with `RATCHET_BASE_REV=origin/develop`:

- `uv run python scripts/check-ratchet-provenance.py`: exit 0, 60 consumers.
- `uv run python scripts/check-shipped-surface-truth.py --require-clean`: exit 0.
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`:
  exit 0, 1190 findings, zero unclassified, `commerce-unused-function: 0`.
  No speculative ledger repair was warranted.

Additional checks:

- `uv run ruff check .`: pass.
- `uv run ruff format --check .`: 8059 files already formatted.
- `uv run pytest packages/commerce/tests -x -q`: 128 passed; dependency deprecation warnings only.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`:
  128 unique tests, no duplicate evidence, recorded inventory matches.
- `uv run commerce --help`: exit 0; installed shell entry point resolves.
- `git diff --check`: pass.
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-execution-lifecycles.py`:
  **exit 1**, `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.

The supplied job's `check-0.log` through `check-4.log` were inspected as well;
their lint, format, test, and inventory successes agree with the independent checks.
No tests were added; the existing +128 inventory note requires no change.

## Acceptance audit

| Issue criterion | Evidence and limit |
| --- | --- |
| Order lifecycle, variables, artifact references, price/cost, no payment processing | `types.py` and passing `test_types.py`, `test_services.py`, and CLI persistence tests exercise these fields and transitions. Lifecycle authorization gate still blocks integration. No payment settlement was added. |
| Print-on-demand cost estimate, preflight, submission; sandbox default; secret backend | Passing `test_lulu_provider.py` tests sandbox default, estimates, SecretBackend resolution, and upload containment; `test_cli.py::TestBookShellPath::test_full_path_reaches_sandbox_order` exercises submission through StubLuluClient. Live provider acceptance is UNVERIFIED. |
| Preflight validates both artifacts and refuses honestly | `services/preflight.py:180` runs both local validations; CLI and service tests pass for actual generated PDFs and refusals of remote URLs, missing/unknown artifacts and containment violations. |
| Order table and fulfillment status widgets; governed actions reauthorized server-side | Presentation tests in `test_widgets.py` pass. `widgets/order_table.py:94` returns status-dependent action metadata; it is not an authorization handler. `services/commerce.py:173` calls the provider directly. Canonical governed action execution and server-side allow/deny acceptance are UNVERIFIED. |
| Finalized BookMaker artifact passes preflight and reaches sandbox order from shell | Console entry point is reachable and generated-PDF/stub-client CLI path passes. Actual finalized BookMaker export and live sandbox order are UNVERIFIED, not established by the stub. |
| Non-book pattern takes orders without canvas | Passing `test_cli.py::TestNonBookPattern::test_custom_format_order_lifecycle` exercises shell format registration, creation, and generic preflight without canvas. |

## Policy reconciliation and handoff

Accepted ADR-032 requires prior trusted-base authorization for candidate-only
lifecycle identities. Do not rename OrderStatus to evade detection, change the
gate, or self-authorize it in this branch. The authorized policy owner must land
the approval separately, then the lifecycle gate must be rerun.
Accepted ADR-081226-6b46 requires authorized Binding/Invocation fulfillment;
widget confirmation metadata is not evidence of that boundary. Any future
widget execution repair must use the existing governed seam and meaningful
allow/deny tests, not a parallel authorization mechanism.

Result: named exact-debt-ledger failure no longer reproduces after preserved
sync, but the issue remains BLOCKED by lifecycle policy and incomplete acceptance.
Hosted CI was not queried and is UNVERIFIED. No GitHub mutations were performed.
