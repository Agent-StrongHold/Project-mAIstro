## What I tried
- Froze scope to issue #2864 at assigned head `82e323c60e84e602bfa409088e0aca8710eb906a`; verified clean tree and supplied base before running gates.
- Read repository instructions, dispatch issue criteria, driver check-0..4 logs, historical retrospective, relevant ADRs and commerce implementation/adjacent tests.
- Ran all three exact-debt-ledger commands, the execution-lifecycle gate, ruff check/format, commerce pytest and suite inventory with long timeouts.
- Recorded acceptance evidence and limitations in `REPAIR-2864-VALIDATION.md`; no speculative production/test/ledger edits.

## What worked
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1190 findings, 0 unclassified, 0 commerce-unused-function; repeated with explicit supplied RATCHET_BASE_REV.
- `check-ratchet-provenance.py` and `check-shipped-surface-truth.py --require-clean` with supplied base: exit 0. Named exact-debt-ledger failure is not reproduced locally.
- `uv run ruff check .` and `uv run ruff format --check .`: pass.
- `uv run pytest packages/commerce/tests -x -q`: 128 passed; suite inventory: 128 unique identities, matches existing note, no test changes needed.
- Local shell/preflight tests execute production composition with generated PDF fixtures and a stubbed Lulu HTTP boundary, including remote-URL refusal and non-book formats.

## What didn't
- `RATCHET_BASE_REV=5fe850ae093d3792725f70eddd3b68a73a65ed61 uv run python scripts/check-execution-lifecycles.py` exits 1: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- Supplied base resolves but merge-base remains `c8580af36f82d78cbc152863e49daeb70638d924`; candidate changes cannot authorize this policy addition.
- `widgets/order_table.py:97-175` exposes state-based action metadata; server-side governed-action reauthorization remains UNVERIFIED.
- `tests/test_cli.py:35-65,136-215` uses generated blank PDFs and stubbed HTTP, not a finalized BookMaker export and actual sandbox receipt; live DoD remains UNVERIFIED.
- Pytest emits dependency deprecation warnings: `asyncio_default_fixture_loop_scope` unset and `CallSpec2 has been renamed to CallSpec`; no test failures.

## What might work next
- Authorized owner must land lifecycle authorization separately on the trusted base, then re-run the lifecycle gate; do not self-authorize a candidate grant or rename the enum to evade detection.
- Wire governed actions through the existing canonical authorization boundary and prove allow/deny enforcement server-side; do not create another authorization authority.
- Supply a finalized BookMaker PDF pair and secret-backed sandbox credentials, execute shell submission and retain a privacy-safe provider receipt.
- Re-run integration CI after prerequisites are resolved; local exact-debt-ledger already passes and does not justify ledger amendments.
