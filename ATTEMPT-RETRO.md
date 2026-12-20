## What I tried
- Froze scope to issue #2864, its supplied dispatch snapshot/check-0.log through check-4.log, and exact-debt-ledger repair; made no GitHub calls.
- Found a pending merge of the supplied develop base eebe672ba4ef with only ATTEMPT-RETRO.md conflicted. Retained all staged develop changes unchanged.
- Preserved incoming unstaged/staged diffs at ../incoming-2864.patch and ../incoming-2864-index.patch and all three retrospective stages at ../incoming-2864-retro-{base,ours,theirs}.md.
- Read accepted ADR-032 and ADR-121326-2861, commerce orchestration, and existing inventory evidence. Resolved this retrospective to the current attempt without changing product code or ledgers.
- Ran exact vulture command and execution-lifecycle gate; remaining validation results are recorded below before commit.

## What worked
- Supplied driver logs show 128 commerce tests and inventory checks passed; these claims are not a substitute for fresh validation.
- Exact vulture scan passed: 1251 findings, unclassified: 0, commerce-unused-function: 0. No ledger amendment is justified by this evidence.
- Pending merge is explainable: MERGE_HEAD is the exact supplied develop base, containing issue #2966 documentation and tests, not a second implementation lane.

## What didn't
- `uv run python scripts/check-execution-lifecycles.py` failed: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- ADR-032 section 7 prohibits candidate-only authorization; no lifecycle ledger/grant edit was made.
- Finalized BookMaker export acceptance by the live Lulu sandbox and widget server-side governed-action reauthorization remain UNVERIFIED; existing tests use generated PDFs/stubbed HTTP and widget metadata.

## What might work next
- Policy owner must land the OrderStatus classification/grant on trusted develop before rerunning the unchanged lifecycle gate.
- Supply a finalized BookMaker export and approved sandbox credentials; capture a real shell submission receipt without recording secrets.
- Implement or demonstrate widget actions through the existing governed server-side boundary with denied-action tests; metadata is insufficient evidence.
