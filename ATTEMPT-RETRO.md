## What I tried
- Froze #2864 scope at head `40de3ae2cbc7c3877bf236aabddd0b0497ec02b3`, base `09ad85d61ee53730151f1b757bcb3cb027c3f643`; initial worktree clean.
- Read repository instructions, supplied dispatch/check-0..4.log, ADR-032 and ADR-081226-6b46; inspected commerce production paths and adjacent tests.
- Ran all three exact-debt-ledger workflow commands with the resolved trusted base, execution-lifecycle gate, Ruff check/format, commerce pytest, inventory, and git diff check.
- Added `REPAIR-2864-CURRENT.md` with independent results and acceptance limits; replaced this retrospective. No production, test, inventory, ledger, or grant edits: no reproduced Vulture defect justifies them.

## What worked
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1190 findings, 0 unclassified, commerce-unused-function 0.
- `uv run python scripts/check-ratchet-provenance.py` and `uv run python scripts/check-shipped-surface-truth.py --require-clean`: exit 0 with RATCHET_BASE_REV set to the assigned base.
- `uv run ruff check .` and `uv run ruff format --check .`: pass.
- `uv run pytest packages/commerce/tests -x -q`: 128 passed. `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`: 128 unique identities, pass; existing +128 note needs no update.
- Production service/CLI reachability is covered by generated local PDFs and a stub Lulu client; non-book order creation/preflight test passes without Canvas.

## What didn't
- `uv run python scripts/check-execution-lifecycles.py`: exit 1, `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- ADR-032 requires prior trusted-base authorization; script line 787 loads grants from that base. Candidate grants or renaming states cannot legitimately repair this.
- Server widget reauthorization remains UNVERIFIED: registry permission strings/action metadata are not an executed authorization boundary (`widgets/registry.py:54,62`, `widgets/order_table.py:97-175`).
- Actual finalized BookMaker artifacts reaching live sandbox fulfillment remain UNVERIFIED: CLI tests generate blank PDFs and inject StubLuluClient (`tests/test_cli.py:36-99`).
- Secret-only service submission remains UNVERIFIED: service checks is_configured before provider submission, but provider initializes backend-only credentials lazily (`services/commerce.py:168`, `providers/lulu/provider.py:125-141`).

## What might work next
- Authorized owner lands OrderStatus lifecycle approval on trusted develop separately; sync and rerun the failing gate without changing its policy.
- Integrate widget actions through canonical authorized Binding/Invocation and add server allow/deny tests with an inventory delta.
- Validate backend-only credentials through the complete service path, not only provider-private secret resolution.
- Supply finalized BookMaker PDFs and approved sandbox credentials for a privacy-safe real shell submission; record actual provider acceptance.
- Checked 1 issue; done 1 bounded repair evaluation; skipped 0; errors 1 lifecycle gate. Named exact-debt-ledger failure was not reproduced; disposition remains BLOCKED.
