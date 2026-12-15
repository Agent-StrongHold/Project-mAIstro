## What I tried
- Froze issue #2864 scope at assigned head `4dc9cf0061c8235fd2bf63e6852e6bcd85f86e56`; initial worktree clean and origin/develop matches assigned base.
- Read repository instructions, ADR-032, supplied dispatch issue body and check-0 through check-4 logs, production service/widget code, CLI tests, inventory note, and exact-debt workflow.
- Ran package pytest, repository Ruff lint/format, inventory, exact-debt job gates, and execution-lifecycle gate with long timeouts.
- Added `REPAIR-2864-THIS-ROUND.md`; changed no production source, tests, grants, or ledgers because no actual Vulture defect reproduced.

## What worked
- `uv run pytest packages/commerce/tests -x -q`: 128 passed, 1 warning.
- `uv run ruff check .` and `uv run ruff format --check .`: pass.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`: 128 unique identities; inventory matches, no delta needed.
- With `RATCHET_BASE_REV=origin/develop`, all exact-debt job gates pass: check-ratchet-provenance.py; check-shipped-surface-truth.py --require-clean; check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'.
- Vulture reports 1190 findings, 0 unclassified, commerce-unused-function 0; historical named failure is not reproducible.

## What didn't
- `uv run python scripts/check-execution-lifecycles.py` fails: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- ADR-032 requires prior trusted-base authorization; this lane cannot self-authorize the lifecycle.
- Live finalized BookMaker export to Lulu sandbox remains UNVERIFIED; CLI suite uses generated PDFs and stubbed HTTP, as the inventory note explicitly states.
- Server-side widget action reauthorization remains UNVERIFIED; inspected widget surface returns action metadata, not an invoked governed server path.

## What might work next
- Authorized policy owner lands OrderStatus lifecycle authorization on trusted develop separately; rerun lifecycle gate unchanged.
- Validate widget action binding through the canonical server authorization path with allowed/denied tests and an inventory delta if tests are added.
- Run shell DoD using approved sandbox credentials and actual finalized BookMaker PDFs; capture provider acceptance evidence without secrets.
- Do not amend Vulture ledgers or weaken scanners to address a historical failure that currently passes.
