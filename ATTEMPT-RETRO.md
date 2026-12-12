## What I tried
- Frozen scope: issue #2724 only; assigned worktree, starting/tested HEAD `ddfe762b6ec60df2345d5b034bbf5682f9b500a3`, supplied base `c1ebe17811a90545f90de14710878cd3246d88a4`.
- Snapshot first: `git log --oneline -20`, `git diff --stat`, `git status` — clean incoming tree; prior commits preserved; prior supplied result (`e8247864317d`) died on `429 insufficient_quota` before any work, so nothing to salvage.
- Read job dir: no driver `check-*.log` (14th round; `manifest.json` has `checks: []`), so driver verification is UNVERIFIED and I executed the acceptance validation in-lane.
- Read-only `git fetch origin develop`: `origin/develop` == supplied base (zero drift). Delta since last fully validated `3aef8546c6` is docs-only.
- Ran the full locally-executable battery (`worker-*.log` in job dir): ruff check/format, CI-exact vulture, suite inventory, certification preflight + strict gate, core/server/vectors/HITL pytest packs.
- New evidence this round: real-PG leg on retained container `maistro-2724-fe241628-pg` (alembic `077 (head)`), the real-process SIGKILL restart node, and the fail-loud no-DSN negative control.
- Updated only `docs/testing/issue-2724-current-attempt.md` (new round section) and this retro. No tests added → no inventory delta; no source, quality-ledger or certification-claim edits.

## What worked
- Fast gates all green at HEAD: ruff/format exit 0 (8048 files); CI-exact vulture exit 0 (1196 reviewed = 1196 findings, no amendment justified); suite inventory exit 0 (21 suites).
- Preflight `--require-admissible` exit 0: ADMISSIBLE at `ddfe762b6ec6`, landed=9/9. Strict `--gate` exit 1 fail-closed with ledger `exit_ready:false`, `candidate_sha:null`, `claims:{}` — the honest state.
- Core 50 passed; server 39 passed; certification/vectors 188 passed + 1 xfailed; HITL 90 passed, 5358 deselected.
- Real PG 14 passed, 0 skipped (race/cancel/independent human-branch progress); SIGKILL restart node 1 passed (uvicorn A killed → uvicorn B settles 201, replay 404, budget+audit in PG, recovery tick completes the Run); fail-loud guard errors 12 without DSN under `MAISTRO_REQUIRE_PG_LEGS=1`.

## What didn't
- No driver `check-*.log` supplied in this job either (`checks: []`); driver verification remains UNVERIFIED — all evidence is worker-executed.
- The SIGKILL restart node first banked `1 skipped` exit 0 because `MAISTRO_TEST_PG_DSN` was unset (skip guard at `packages/maistro-server/tests/api/test_process_restart_2724.py:281`); caught per the "a skip must never be banked as a battery pass" rule and re-run with the DSN to a real pass.
- AC4 remains unmet by construction: exact-SHA hosted CI and whole-path Entra/Google UAT require push/hosted CI/deployment, which are hard-prohibited for workers. The strict gate therefore correctly exits 1; no claim may be recorded in-lane.

## What might work next
- Authorized release owner: obtain hosted CI at pinned candidate `ddfe762b6ec60df2345d5b034bbf5682f9b500a3` (or successor) and execute shipped Entra AND Google whole-path UAT (provider test environments permitted), including delivered email, scoped UI, policy-required exact-payload signing, real-PG continuation/restart/refusals.
- Record claims only with actual evidence in `docs/testing/issue-2724-certification-evidence.json` and require the existing `scripts/check-external-interaction-certification.py --gate` to exit 0.
- Supply missing release artifacts or a concrete new failing command before dispatching another unchanged local repair battery.
- Progress: checked=1, done=1 focused validation, skipped=0 issues, errors=0 unexpected validation failures; BLOCKED on owner-side certification evidence (AC4).
