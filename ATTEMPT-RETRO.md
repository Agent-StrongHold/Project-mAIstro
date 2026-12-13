## What I tried
- Froze #2724 at `3c48f3cec307235ae6355c592668d89aa6f8862a` (exact assigned head); verified tree clean, supplied base `b51b303cfa` = `origin/develop` and an ancestor — no develop drift.
- Inspected the job dir: **no driver `check-*.log` exists** (17th consecutive round; manifest `checks: []`), so driver verification stays UNVERIFIED; the battery remains lane-executed.
- Scanned dispatch-context.json (79 sources, 573 issue comments, captured 2026-12-13T01:43Z): only lane progress/retro markers and unrelated review summaries — **no owner-supplied hosted-CI or UAT artifacts**.
- Proved the delta from full-battery SHA `9cb219c44b` to this head is docs-only (`git diff --name-only 9cb219c44b..HEAD` = 3 docs files; zero non-docs files), so the recorded green battery (147 core real-PG + 50 server real-PG incl. the `cancel` parametrize, 188+1x vectors, 90 HITL, zero skips) still applies byte-for-byte.
- Re-executed focused instruments fresh instead of trusting prior claims: ruff check/format, CI-exact vulture, certification preflight `--json`, strict gate `--gate`, vector/certification pytest, suite inventory, `git diff --check`. Spot-verified AC1/AC2 vector names (`test_no_account_required_*`, `test_cross_tenant_*`, `test_weak_factor_*`, `test_payload_change_*`, `test_wrong_identity_*`, `test_scanner_get_*`, `test_malicious_input_*`, replay/restart/revoked/forwarded fail-closed) and cancellation coverage in `test_pg_external_continuation_2724.py:132`.
- Updated `docs/testing/issue-2724-current-attempt.md` with this round's evidence table. No source/test/ledger/grant edits; no inventory delta (no tests added/removed).

## What worked
- `ruff check .` exit 0; `ruff format --check .` exit 0 (8056 files).
- CI-exact vulture exits 0: 1196 reviewed identities = 1196 findings, unclassified 0 — no justified ledger amendment.
- Preflight exit 0: `ADMISSIBLE`, `{absent:0, landed:9, partial:0}`, `certified:false`, sha pinned to `3c48f3cec3`. All AC1–AC4+DOD rows `EXECUTABLE`.
- Vector/certification pytest: **188 passed, 1 xfailed** (the documented strict in-memory-reconstruction xfail).
- Suite inventory exit 0: 21 suites match, 0 duplicate identities. `git diff --check` clean.

## What didn't
- Strict gate exits 1 as designed: `#2724 ADMISSIBLE at 3c48f3cec3...: landed=9/9 missing=none` but `certified=False`; ledger retains `exit_ready:false`, `candidate_sha:null`, `claims:{}`. Flipping it would be a false closure claim — hosted CI at an exact candidate SHA and deployed email/Entra AND Google/UI/policy-required-signing UAT are release-owner artifacts that a no-push lane cannot produce, and none arrived this round.
- Driver verification remains absent: no `check-*.log` in the job dir for the 17th consecutive round.

## What might work next
- Release owner: run hosted CI and complete deployed whole-path UAT (email delivery, Entra AND Google verification, scoped UI, exact-effect policy-required signing, positive/negative outcomes) at an exact candidate SHA.
- Then populate the existing ledger (`docs/testing/issue-2724-certification-evidence.json`) and require `uv run python scripts/check-external-interaction-certification.py --gate` exit 0 at that candidate; rerun the real-PG/restart legs at that SHA.
- Do not redispatch identical local scans without new owner artifacts or a concrete new failure; source here is byte-identical to the validated `9cb219c44b`.
