## What I tried
- Frozen scope: issue #2724 only; assigned worktree, starting/tested HEAD `3aef8546c6823e64cf0d5c487a3d14659d82e245`, supplied base `c1ebe17811a90545f90de14710878cd3246d88a4`.
- Initial `git log --oneline -20`, `git diff --stat`, `git status --short`: prior commits preserved, clean incoming tree; nothing uncommitted to salvage.
- Read frozen dispatch issue/latest comments, supplied previous result, repository instructions, accepted ADRs 081426-1f7c/082826-d9f5/090726-9a4e and proposed 120826-b7f4.
- Inspected startup, router, canonical settlement and adjacent tests. Canonical forwarding still calls `settle_interaction`; OIDC authentication is not exact-payload signing.
- Ran `uv run ruff check .`, `uv run ruff format --check .`, CI-exact vulture, suite inventory, certification preflight and strict gate; raw output/exits saved as `worker-*.log` in assigned job directory.
- Ran focused pytest packs (all `uv run`, `-x -q`): core OIDC/canonical/principal, server composition/gateway, root certification/vectors, Hive backend `-k hitl`.
- Updated only `docs/testing/issue-2724-current-attempt.md` and this retro. No tests added, no inventory delta needed; no source, quality/grant or certification claim edits.

## What worked
- Fresh ruff/format exit 0 (8048 files); inventory exit 0 (21 suites, 41340 unique identities, no duplicates).
- Mandated `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exits 0: 1196 reviewed = 1196 findings, unclassified 0. No ledger amendment justified.
- Core 50 passed; server 39 passed; certification/vectors 188 passed + 1 xfailed; internal HITL 90 passed, 5358 deselected.
- Preflight `--require-admissible` exits 0: 9/9 surfaces, ADMISSIBLE, certified=False. Prior implementation remains intact; no alternate authority introduced.
- Scope clarification: issue and helper allow provider test environments; deployed live-provider UAT is not the only permitted evidence class.

## What didn't
- No driver `check-*.log` supplied in this job. Previous result has `checks: []`; driver verification remains UNVERIFIED.
- Historical supplied log says "C901 `lifespan` is too complex (12 > 10)" at `packages/hive-conductor/backend/main.py:213`; fresh ruff does not reproduce it.
- Strict `--gate` exits 1: "Verdict: **ADMISSIBLE** (admissible=True, certified=False)". Ledger has `exit_ready:false`, `candidate_sha:null`, `claims:{}`; this is fail-closed, not a scanner defect.
- No exact-candidate hosted CI/whole-path UAT evidence supplied. Real-PG restart/race/independent-progress not re-executed here; historical passes are not fresh proof. Email/UI/policy-required signing whole path remains UNVERIFIED.
- Repeated previous rounds stopped at the same evidence dependency; no concrete new defect justifies speculative implementation or ledger changes.

## What might work next
- Authorized release owner: provide CI at the pinned candidate and execute shipped Entra/Google whole-path UAT (provider test environments permitted), including delivered email, scoped UI, policy-required exact-payload signing and real-PG continuation/restart/refusals.
- Record claims only with actual evidence and require existing certification `--gate` to exit 0. No worker push, PR, merge or GitHub mutation performed.
- Supply missing release artifacts or a concrete new failing command before dispatching another unchanged local repair battery.
- Progress: checked=1, done=1 assessment, skipped=0 issues, errors=0 unexpected validation failures; BLOCKED on certification evidence.
