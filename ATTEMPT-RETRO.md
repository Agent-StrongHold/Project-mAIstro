# ATTEMPT-RETRO — #2830 CI-gate repair (job 8218abcb)

## What I tried
- Reproduced the CI `test` failure exactly: fresh venv (`/tmp/hc-ci-venv`) + only `packages/hive-conductor/backend/requirements.txt` (fastmcp absent, as CI's system-python step) → same 16 `FAILED` hive-conductor `test_rsi_*` tests as CI run 49063517886.
- Traced the import chain: `routes/rsi.py:396` → `maistro_rsi/__init__.py:84` (new this branch) → `pack_proposal.py:76` (new) → `selfbranch.py:23` (pre-existing, byte-identical on develop) → `maistro.tools.git.server` → `fastmcp`.
- Fix 1: made the selfbranch import lazy inside `produce_pack_proposal` (pack_proposal.py), with a comment documenting the requirements.txt env contract; mirrors the existing precedent in `__main__.py`.
- Reproduced the CI `lint-and-type-check` failure: CI's exact mypy command → 2 errors at `pack_proposal.py:347` (`InvocationUsage | None` narrowing lost across comprehensions).
- Fix 2: restructured `_compute_cost_per_decision` to pair `(inv, cost)` inside one comprehension (identical semantics), so mypy sees the narrowed `float`.
- Validated: full hive backend suite in the CI-like env (5426 passed, 123 skipped, ~9.5 min), CI-exact mypy (0 issues in 1214 files), ruff check/format, vulture CI-exact args (exit 0, 1196/1196 ledger match), model-egress gate (exit 0), suite inventory (`ok: 1938`), maistro-rsi suites (141 passed).

## What worked
- The CI-like venv repro: exact failure parity (same 16 tests), then exact fix proof — no guessing from log excerpts.
- Attributing the new import edge precisely: `selfbranch.py` and `routes/rsi.py` are unchanged vs develop; only `__init__.py:84`/`pack_proposal.py:76` are new, so the regression is squarely this branch's and the fix stays in-branch.
- Develop sync was already resolved (branch 0 behind origin/develop d1564fe1e2; merge 003a461e4c) — no conflict work needed this round.

## What didn't
- Running mypy on a single package (`mypy packages/maistro-rsi/src` alone) reports 153 pre-existing `import-untyped` noise errors — cross-package imports resolve differently without the sibling src dirs on the command line; only CI's exact full command is meaningful.
- The owner walkthrough of `recover-proposals` + promotion gate with a real operator-recorded activation contract file remains outstanding (3/3 retros concur); it needs the owner and cannot be manufactured locally. Issue's "Evidence required" line stays partially unmet on that axis only.

## What might work next
- Enqueue PR #2842 for merge-queue re-evaluation; both named CI gates are fixed with local proof (test, lint-and-type-check); all other check-runs were already success at d5dd4cf8e4.
- Owner walkthrough with a real operator-recorded activation contract file (the durable AC-evidence gap).
- Consider a follow-up: add `fastmcp` absent-import regression proof to hive CI docs or a guard test that `import maistro_rsi` never pulls `maistro.tools.*` at import time.
