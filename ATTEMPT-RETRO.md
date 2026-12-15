## What I tried
- Froze scope to issue #2864 at assigned HEAD 7c55903bd4ca; worktree was clean.
- Read repository instructions, ADR-032, captured issue body, supplied check-0.log through check-4.log, commerce service/widget source and adjacent tests.
- Ran all three exact-debt-ledger commands with RATCHET_BASE_REV=origin/develop after resolving it to supplied base 330ca84812cf.
- Ran lifecycle gate, commerce pytest, repository Ruff lint/format, suite inventory, console help and git diff check.
- Wrote REPAIR-2864-JOB-09933548.md; left production/tests/policy unchanged because the named Vulture failure does not reproduce.

## What worked
- Provenance and shipped-surface truth checks passed; CI-exact Vulture scan passed: 1190 findings, 0 unclassified, commerce-unused-function 0.
- `uv run pytest packages/commerce/tests -x -q`: 128 passed; suite inventory confirms 128 unique identities, no duplicates.
- `uv run ruff check .`, `uv run ruff format --check .`, `uv run commerce --help`, and `git diff --check` passed.
- Existing preflight tests exercise real local PDF validation and refusal paths; CLI tests exercise non-book formats without canvas.

## What didn't
- `uv run python scripts/check-execution-lifecycles.py` exits 1: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- ADR-032 section 7 explicitly requires an already-landed grant; candidate ledger changes cannot fix this policy blocker.
- Actual BookMaker artifact-to-live-sandbox acceptance remains UNVERIFIED: CLI test uses generated PDFs and a stub provider.
- Canonical server widget-action reauthorization remains UNVERIFIED: widget tests exercise descriptors, not actor allow/deny decisions.

## What might work next
- Authorized policy owner lands OrderStatus lifecycle authorization on trusted develop separately; rerun unchanged lifecycle gate afterward.
- Host owner binds commerce widget actions through existing canonical server authorization and adds meaningful actor allow/deny tests plus inventory note.
- With approved sandbox credentials and a finalized BookMaker export, run shell preflight/submission and retain sanitized provider acceptance evidence.
