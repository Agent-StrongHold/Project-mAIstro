## What I tried
- Froze scope to issue #2864, its supplied dispatch snapshot/check-0.log through check-4.log, and exact-debt-ledger repair; made no GitHub calls.
- Found a pending merge of the supplied develop base eebe672ba4ef with only ATTEMPT-RETRO.md conflicted. Retained all staged develop changes unchanged.
- Preserved incoming unstaged/staged diffs at ../incoming-2864.patch and ../incoming-2864-index.patch and all three retrospective stages at ../incoming-2864-retro-{base,ours,theirs}.md.
- Read accepted ADR-032 and ADR-121326-2861, commerce orchestration, and existing inventory evidence. Resolved this retrospective to the current attempt without changing product code or ledgers.
- Completed the pending supplied-base merge in commit 55542537fb; only ATTEMPT-RETRO.md required conflict resolution. No new tests or inventory changes were authored.
- Ran `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest packages/commerce/tests -x -q`, and `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`.
- Ran CI's three exact-debt-ledger commands with RATCHET_BASE_REV=origin/develop: check-ratchet-provenance.py, check-shipped-surface-truth.py --require-clean, and check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'; also reran check-execution-lifecycles.py with that base.

## What worked
- Fresh validation passed: ruff lint/format, 128 commerce tests, inventory (128 unique identities), and git diff --check. The unchanged incoming develop test also passed: `uv run pytest tests/test_m8_emerging_direction_dispositions.py -x -q` (15 tests).
- All three exact-debt-ledger commands passed after merge against resolved origin/develop=eebe672ba4ef; the named CI failure is not reproduced.
- Exact vulture scan passed: 1251 findings, unclassified: 0, commerce-unused-function: 0. No ledger amendment is justified by this evidence.
- Pending merge is explainable: MERGE_HEAD is the exact supplied develop base, containing issue #2966 documentation and tests, not a second implementation lane.

## What didn't
- `uv run python scripts/check-execution-lifecycles.py` failed: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- The lifecycle failure persists after the merge against trusted base eebe672ba4ef. ADR-032 section 7 prohibits candidate-only authorization; no lifecycle ledger/grant edit was made.
- Validation emitted pytest deprecation warnings; no test failures. Hosted CI and live external acceptance were not executed.
- Finalized BookMaker export acceptance by the live Lulu sandbox and widget server-side governed-action reauthorization remain UNVERIFIED; existing tests use generated PDFs/stubbed HTTP and widget metadata.

## What might work next
- Policy owner must land the OrderStatus classification/grant on trusted develop before rerunning the unchanged lifecycle gate.
- Supply a finalized BookMaker export and approved sandbox credentials; capture a real shell submission receipt without recording secrets.
- Implement or demonstrate widget actions through the existing governed server-side boundary with denied-action tests; metadata is insufficient evidence.
