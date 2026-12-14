## What I tried
- Froze scope to issue #2864, assigned head `550fd8838787c6845d557ff2729babed6069bddd`, and supplied base `5fe850ae093d3792725f70eddd3b68a73a65ed61`.
- Found an already-started merge of that exact base; only `ATTEMPT-RETRO.md` conflicted. Preserved all incoming staged changes unchanged.
- Saved unstaged/staged diffs and the conflicted retrospective to `../incoming-2864.patch`, `../incoming-2864-index.patch`, and `../incoming-2864-ATTEMPT-RETRO.md` before resolving this generated retrospective.
- Read supplied check-0..4 logs, issue criteria, Accepted ADR-081226-a66b/6b46, previous evidence, and commerce implementation/adjacent tests.
- Ran CI-exact Vulture/provenance/shipped-surface checks, execution-lifecycle gate, full ruff check/format, 128 commerce tests and suite inventory; recorded evidence in `REPAIR-2864-VALIDATION.md`.

## What worked
- Independently executed all three exact-debt-ledger commands: passed; Vulture reports 1190 findings, 0 unclassified, 0 commerce-unused-function. No ledger edits justified.
- Ruff check/format passed (8043 files); commerce pytest passed 128 tests; suite inventory matched 128 unique identities, so no inventory change needed.
- Committed the preserved develop merge as `89f1f2ede6`. Merge-base now equals supplied base `5fe850ae093d`; post-merge Vulture/provenance/shipped-surface checks all pass again.

## What didn't
- Initial `git status` reports `both modified: ATTEMPT-RETRO.md`; preserved and resolved the generated report instead of discarding incoming work.
- Lifecycle gate exits 1 both before and after the merge: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- Widgets emit status-based actions but do not prove server-side principal authorization. BookMaker/live sandbox DoD remains unverified: tests use blank generated PDFs and stub HTTP.
- Backend resolution tests call a provider private method; service composition first checks synchronous `is_configured`, so backend-only integration is not proven.
- Two assumed ADR filenames returned `ENOENT`; located/read the actual a66b path, skipped the unavailable ADR-068 filename rather than claiming it was read.

## What might work next
- An authorized owner must land missing lifecycle policy separately on the trusted base; post-merge validation confirms this remains blocked, not a stale merge-base artifact.
- Wire widget mutations through existing canonical authorization with allow/deny tests, validate backend-only service submission, and execute finalized BookMaker PDFs against real secret-backed sandbox access.
- Re-run hosted/integration CI; do not change grants or rename domain states to bypass the gate.
