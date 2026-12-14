## What I tried
- Frozen scope: issue #2864 at 3af253e582b3ac92a6976724bb51613478cea5e6 in the assigned worktree; no GitHub requests or other issues processed.
- Confirmed clean starting tree and matching HEAD; preserved all existing implementation.
- Read captured issue body, supplied check-0 through check-4 logs, commerce README, production service/provider/widget/CLI paths and adjacent tests.
- Read Accepted ADR-081226-a66b and ADR-068; kept domain orders distinct from universal execution and introduced no authorization path. Proposed commercial-ownership ADR is context, not authority.
- Corrected docs/testing/inventory-notes/auto-2864-commerce-package-order-fulfillmentprovider.md: HTTP-boundary stubs do not prove live sandbox or actual BookMaker export acceptance. No test-count delta or production changes.
## What worked
- All exact-debt-ledger workflow checks independently passed using immutable RATCHET_BASE_REV=c8580af36f82d78cbc152863e49daeb70638d924: check-ratchet-provenance.py, check-shipped-surface-truth.py --require-clean, check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'.
- Vulture: 1190 findings, unclassified=0, commerce-unused-function=0; no ledger amendment justified. Output: /tmp/2864-vulture.log.
- `uv run pytest packages/commerce/tests -x -q`: 128 passed; `uv run ruff check .`: passed; `uv run ruff format --check .`: 8037 formatted.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`: 128 unique identities, no duplicates, inventory matches.
- `uv run commerce --help`: exit 0, installed console entry point resolves.
- Tests exercise lifecycle/pricing, secret-backend resolution, real generated PDF validation, refusals, custom non-book format and shell composition with stubbed HTTP.
## What didn't
- Initial ADR filename lookup: `ls: cannot access 'docs/adr/*commerce*': No such file or directory`; resolved through exact ADR filenames.
- `RATCHET_BASE_REV=c8580af36f82d78cbc152863e49daeb70638d924 uv run python scripts/check-execution-lifecycles.py` exits 1: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`. Output: /tmp/2864-lifecycles.log.
- No authorized branch-local repair for trusted-base policy; no grants/ledgers changed or gates weakened.
- Live sandbox acceptance and actual finalized BookMaker export remain UNVERIFIED: test_cli.py generates blank PDFs and replaces LuluClient with StubLuluClient.
- Governed widget actions reauthorized server-side remain UNVERIFIED: widgets expose presentation/action metadata; workspace isolation tests do not prove canonical action authorization.
## What might work next
- Authorized owner must resolve the lifecycle trusted-base approval separately before rerunning the lifecycle gate; candidate approval cannot authorize itself.
- Run a secret-backed sandbox submission with an actual finalized BookMaker PDF pair and retain provider receipt; do not count stub receipt as live evidence.
- Identify the widget host's canonical governed-action handler and demonstrate allowed/denied server-side policy decisions before claiming that criterion complete.
- Named exact-debt-ledger failure is not reproducible at the assigned head; inspect immutable hosted failing revision/logs before altering code or ledger.
- Progress: checked=1, done=0, skipped=0, errors=1; handoff BLOCKED on lifecycle policy plus acceptance evidence gaps.
