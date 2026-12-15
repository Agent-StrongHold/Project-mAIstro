## What I tried
- Read the #2864 dispatch snapshot and `check-0.log` through `check-4.log`; inspected the commerce widget, orchestration service, tests, and ADR-120826-2711.
- Re-ran the CI-argument vulture scan and execution-lifecycle gate against `origin/develop`.
- Inspected the inherited in-progress develop merge. Backed up the staged diff and all three `ATTEMPT-RETRO.md` merge stages to `../incoming-2864-*` before resolving the conflict.
- Kept all pre-staged develop changes intact; no commerce product code, tests, or ledgers were modified.

## What worked
- `uv run ruff check .`: passed (`check-1.log`); `uv run ruff format --check .`: passed (`check-2.log`).
- `uv run pytest packages/commerce/tests -x -q`: 128 passed (`check-3.log`).
- `uv run python scripts/check-suite-inventory.py packages/commerce/tests`: 128 unique tests match inventory (`check-4.log`).
- CI-argv vulture gate reports `unclassified: 0`, `commerce-unused-function: 0` (1190 findings vs 1195 reviewed identities).
- Existing commerce tests and source show order lifecycle, preflight, Lulu provider, CLI and widget read/action-metadata behavior.

## What didn't
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-execution-lifecycles.py` failed: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- `packages/commerce/src/commerce/widgets/order_table.py` returns action descriptions only; no widget action invocation or server-side reauthorization path was evidenced. The tests assert metadata, not governed invocation.
- No approved sandbox credentials or finalized BookMaker export were available; shell-to-sandbox submission acceptance remains unverified. Tests stub external Lulu calls.
- The inherited worktree had a develop merge in progress with `ATTEMPT-RETRO.md` conflicted and unrelated staged changes; exact stage backups are outside the worktree as `../incoming-2864-*`.

## What might work next
- Have the authorized policy owner land the `OrderStatus` lifecycle authorization on trusted develop, then rerun the unchanged lifecycle gate.
- Implement and test widget action invocation through existing canonical server-side authorization; do not create widget-local authorization.
- With approved sandbox credentials and a real finalized BookMaker export, exercise shell preflight/submission and retain sanitized evidence.
- Treat this commit as a develop-sync merge of the inherited staged changes plus conflict resolution; review its full diff before integration.
