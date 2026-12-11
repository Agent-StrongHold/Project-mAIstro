## What I tried
- Inspected `git log --oneline -20`, `git diff --stat`, status, the supplied dispatch snapshot, prior check logs, current certification script, production verifier composition, and adjacent acceptance tests.
- Read accepted ADR-082826-d9f5 (canonical Run store) and ADR-090726-9a4e (crypto-bound approvals); confirmed ADR-120826-b7f4 is proposed only.
- Executed certification `--gate`, the certification/vector pytest pack, `ruff check`, `ruff format --check`, and the exact CI vulture command at candidate `9ab902c97705e1083e269dc107d07ef920634710`.
- Added `docs/testing/issue-2724-validation-9ab902c977.md`; no product code or tests changed because the live composition/UAT blocker cannot be resolved with local mocks or documentation edits.

## What worked
- The certification/vector tests passed: `188 passed, 1 xfailed`.
- `uv run ruff check .` passed; `uv run ruff format --check .` reported `8020 files already formatted`.
- Exact vulture gate passed with `1196 reviewed identities -> 1196 findings`, `unclassified=0`, `never_allowlist=0`; no quality ledger edit was justified.
- Production source shows `main.py:848` composes the refusing verifier; `principal.py:167-170` raises `ExternalPrincipalUnverified` when no deployment verifier exists. The report records limits per AC.

## What didn't
- `uv run python scripts/check-external-interaction-certification.py --gate` exited 1 with `Verdict: **ADMISSIBLE** (admissible=True, certified=False)`.
- No deployed Entra/Google verifier journey, hosted CI evidence, or provider UAT was available. Therefore AC1, AC2 deployed proof, AC4 CI/UAT, and production DOD remain unverified; AC3's prior-suite results were not rerun this round.
- The supplied earlier `check-1.log` says `C901 'lifespan' is too complex (12 > 10)` at a previous state; current `uv run ruff check .` passed, so that stale finding was not changed.

## What might work next
- Product identity/gateway owner: compose the real Entra/Google verifier at the host seam without a `maistro-server` dependency on hive-conductor; preserve fail-closed defaults and canonical settlement/authorization.
- Authorized operator: run the email -> provider -> scoped UI -> policy signing -> real-PostgreSQL continuation UAT, and publish hosted CI at the same pinned candidate SHA.
- Keep certification blocked until evidence is present; do not fabricate tests, provider claims, or ledger changes.
