## What I tried
- Froze issue #2864 scope at c85b6ca61cef; clean initial worktree; inspected supplied dispatch issue body and check-0..4 logs.
- Read accepted ADR-032 and ADR-081226-6b46, commerce README, service orchestration/preflight, widget actions and adjacent CLI tests.
- Added REPAIR-2864-JOB-72ff906b.md with command results and acceptance audit; updated this retrospective.
- Ran ruff lint/format, commerce tests/inventory/help, exact vulture scan, provenance, shipped-surface and lifecycle gates.
- No product code or ledger was changed: the lifecycle gate requires an already-landed trusted-base authorization, and the remaining acceptance gaps require real server-side authorization/live sandbox evidence, not speculative edits.
## What worked
- `uv run pytest packages/commerce/tests -x -q`: 128 passed.
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: unclassified 0; commerce-unused-function 0.
- Provenance and shipped-surface gates pass with RATCHET_BASE_REV=330ca84812cf0ec04d6b28044772de45d4030ffd; exact-debt-ledger failure does not reproduce.
- Fresh suite inventory check confirms 128 unique tests; no tests added and no delta change needed.
- Ruff lint/format and `commerce --help` pass; `git diff --check` passes.
- `packages/commerce/src/commerce/widgets/order_table.py` only returns action descriptions; no execution/reauthorization boundary is implemented there.
## What didn't
- `RATCHET_BASE_REV=330ca84812cf0ec04d6b28044772de45d4030ffd uv run python scripts/check-execution-lifecycles.py` exits 1: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- Issue DoD says finalized BookMaker artifacts must reach sandbox fulfillment from shell. Tests stub the external Lulu boundary; live finalized-export-to-sandbox acceptance remains unverified.
- Widget server-side action reauthorization remains unverified; action metadata is not proof of governed invocation.
## What might work next
- Have the authorized policy owner land an OrderStatus lifecycle authorization on trusted develop, then rerun the unchanged lifecycle gate.
- Implement/test widget action invocation through existing canonical server-side authorization; do not add a widget-local authorization authority.
- With approved sandbox credentials and an actual finalized BookMaker export, run shell preflight/submission and retain sanitized evidence.
