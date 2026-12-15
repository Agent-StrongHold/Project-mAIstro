## What I tried
- Scope frozen to issue #2864, assigned branch/head af7a3c461b, the preserved merge of develop 330ca84812, and supplied job evidence; no other issue work.
- Backed up staged/unstaged incoming work and all three retrospective versions to ../incoming-2864* before resolving the only conflict, ATTEMPT-RETRO.md.
- Read dispatch-context.json issue acceptance criteria and check-0.log through check-4.log. Read commerce README, accepted ADR-032 and ADR-081226-6b46, and proposed commercial-ownership ADR (not treated as accepted policy).
- Recorded acceptance audit and command outcomes in docs/testing/2864-repair-validation.md; no production changes were warranted by the named exact-debt-ledger check.
- Preserved all incoming develop files unchanged. Historical lane retrospectives remain in merge parents and external backups; this file records only this attempt.
## What worked
- git fetch origin succeeded; origin/develop and initial MERGE_HEAD both resolved to assigned base 330ca84812cf0ec04d6b28044772de45d4030ffd. Merge committed as 85c3b137a9; develop ancestry check exits 0.
- uv run commerce --help exits 0; git diff --check passes. Preserved sync conflict is resolved without discarding incoming work.
- Independent validation at merge 85c3b137a9: all three exact-debt-ledger steps passed against RATCHET_BASE_REV=origin/develop (check-ratchet-provenance.py: 60 consumers; check-shipped-surface-truth.py --require-clean; check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*': 1190 findings, 0 unclassified, commerce-unused-function 0).
- uv run pytest packages/commerce/tests -x -q: 128 passed. uv run ruff check . passed; uv run ruff format --check .: 8059 formatted. check-suite-inventory.py --suite packages/commerce/tests: 128 unique tests, no duplicates; existing +128 note remains accurate. No tests added.
## What didn't
- Initial git status reported "UU ATTEMPT-RETRO.md": a preserved develop merge, not lost production work.
- One ADR lookup returned "ENOENT"; resolve the actual filename before reading it.
- Independent lifecycle gate exited 1: "commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization". ADR-032 prohibits candidate self-authorization; no policy/ledger edit is justified.
- order_table.py:94 exposes status-based action metadata, not server-side reauthorization; services/commerce.py:173 directly calls provider.submit_order. Canonical Binding/Invocation action acceptance is not proven.
- test_cli.py:136 uses synthetic PDFs and StubLuluClient: actual finalized BookMaker export and live Lulu sandbox acceptance remain UNVERIFIED.
## What might work next
- Authorized policy owner must land OrderStatus lifecycle approval on trusted develop first; then rerun the lifecycle gate. Do not rename states or weaken the scanner.
- Implement widget actions through the canonical governed Binding/Invocation boundary with allow/deny tests; do not add another authorization path.
- With approved credentials and a finalized BookMaker export, exercise shell preflight and actual sandbox submission. Local stubbed path is not external acceptance.
