## What I tried
- Froze issue #2864 at d1078914e33b and supplied base 2d35c37280b8; inspected dispatch-context.json, driver check-0..4.log, inherited architecture/tests, and accepted ADR-032 / ADR-081226-6b46.
- Ran CI-exact vulture command, provenance and shipped-surface gates, lifecycle gate, commerce pytest/inventory, root ruff check/format, commerce --help, and git diff --check with 1000-second timeouts.
- Wrote REPAIR-2864-JOB-d1773dc5.md; preserved all inherited code. No ledger/test/production changes warranted by named CI evidence.

## What worked
- Exact-debt-ledger's three local steps pass: provenance 60 consumers; shipped-surface complete; vulture 1190 findings, zero unclassified, commerce-unused-function 0.
- Commerce suite: 128 passed; inventory: 128 unique tests, no duplicate evidence. Existing inventory note requires no delta because no tests changed.
- Root ruff check and format pass (8069 files); installed commerce entry point resolves; diff whitespace check passes.
- Meaningful generated-PDF refusal, containment, lifecycle, secret resolution and non-book order tests pass; full acceptance limits recorded in repair notes.

## What didn't
- `RATCHET_BASE_REV=2d35c37280b87e0def8cc9729770f84c404cebfb uv run python scripts/check-execution-lifecycles.py` exits 1: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- Widget metadata is not server-side governed execution; canonical allow/deny action acceptance remains UNVERIFIED.
- test_cli.py generates blank PDFs and stubs Lulu HTTP; actual finalized BookMaker export plus live sandbox order remains UNVERIFIED.
- Two initial reads returned `ENOENT: no such file or directory` due to a directory typo and guessed ADR filename; both corrected using supplied/resolved paths.

## What might work next
- Authorized policy owner must land OrderStatus lifecycle authorization on trusted develop separately; rerun the unchanged gate afterward. Do not self-authorize or rename to hide discovery.
- Implement widget invocation through the existing authorized Binding/Invocation seam and meaningful allow/deny tests; never create an alternate execution or authorization authority.
- With approved sandbox credentials and a real finalized BookMaker export, execute shell preflight/submission and retain non-secret order evidence.
- Recheck hosted CI separately; local named gate success does not establish hosted green or integration approval.
