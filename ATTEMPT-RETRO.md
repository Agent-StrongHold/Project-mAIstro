## What I tried
- Frozen scope: issue #2724 only; starting HEAD `c701b735f9d7964e2941ee91e82be8eb1f06f464`, base `7375160644a66d5c269c60251504119f13f06aef`, supplied dispatch snapshot in job `1a2c249bc380415d8023d1e56225fdf1`. No live re-enumeration or GitHub mutation.
- Initial `git log --oneline -20`, `git diff --stat`, `git status --short`: existing repairs committed, worktree clean; no uncommitted salvage needed.
- Read repository instructions, prior retrospective, certification ledger/gate and dispatch metadata. Prior rounds produced commits but could not establish hosted/deployed acceptance; repeating the entire local battery cannot supply that evidence.
- Job directory contains no supplied `check-*.log` files. Assumption: writer role; independently validate the exact-debt gate and relevant acceptance seams, without inventing scanner findings or certification claims.

## What worked
- Existing implementation and honest `exit_ready: false`, `candidate_sha: null`, `claims: {}` preserved.
- Fresh `uv run ruff check .` and `uv run ruff format --check .`: both exit 0. CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1196 reviewed identities = 1196 findings, unclassified=0. No ledger amendment warranted.
- Fresh strict certification gate at the exact starting SHA: surfaces landed=9/9; logs saved as `worker-*.log` in the supplied job directory.
- `git diff --quiet 93d4985fad c701b735f9d7964e2941ee91e82be8eb1f06f464 -- packages/ alembic/ scripts/ .github/ tests/`: exit 0 (product unchanged since existing claim-integrity repair).
- Read accepted ADR-081226-9944 (canonical hierarchy), ADR-083026-6c72 (canonical serialized HITL settlement), and interaction assurance policy; ADR-120826-b7f4 is Proposed, not overriding authority.
- Isolated PG18 container `maistro-2724-1a2c249b-pg`, loopback port 55545; `uv run alembic upgrade head`: empty database -> 077, exit 0.
- With `MAISTRO_TEST_PG_DSN` and `MAISTRO_REQUIRE_PG_LEGS=1`, core interactions + real-PG settlement/branch + mixed-frontier/park guards + HITL settlement: **228 passed, 0 skipped**; server OIDC door + real-PG HTTP continuation + invite composition + gateway: **49 passed, 0 skipped**. Real RSA/JWKS fetch and canonical third-pool recovery, not deployed-provider/browser certification.
- Certification/vector pack: **188 passed, 1 xfailed**; internal HITL/invitation pack: **107 passed**. Exact commands and AC-by-AC evidence recorded in `docs/testing/issue-2724-current-attempt.md` (only other changed file).
- `check-suite-inventory.py`: 21/21 match (no test edits, no delta note); `check-route-permissions.py`: 43 declared, 0 undeclared; `check_enumerations.py`: no new gaps. All exit 0. `git diff --check`: exit 0.
- Stopped this attempt's PG container after validation, retaining its data; no shared service modified.

## What didn't
- Supplied driver evidence: `check-*.log` not found; skipped. A mistyped worker-log read returned `ENOENT` and was corrected to the supplied job directory.
- `uv run python scripts/check-external-interaction-certification.py --gate`: exit 1, `Verdict: **ADMISSIBLE** (admissible=True, certified=False)`. Not a vulture failure; hosted CI/UAT evidence is not established by this attempt.
- Supplied dispatch has hosted checks at PR head `fc8b692a57433c34296d4b37be81f0875d85a360` (75 success, 9 failure, 1 skipped), NOT this tested head. PR #2751 is draft/open/unmerged in the frozen snapshot. These cannot prove candidate CI or merged-path acceptance.
- Deliberate `--runxfail` liveness probe: 1 failed, `_OutstandingInviteLost: a previously usable invite returned 404 after gateway/store reconstruction, while a fresh invite returned 200` at vectors file line 954. Expected reference-store limitation, not durable production evidence.
- No reproduced product defect or unbanked identity warrants a repair. AC1/AC2 whole deployed lifecycle and AC4 CI/UAT remain UNVERIFIED; local success must not flip certification.

## What might work next
- Authorized owner: pin this candidate or a successor; supply hosted CI at that exact SHA and whole-path deployed/provider-test-environment evidence for email, Entra AND Google, scoped UI, policy-required exact-payload signing, process restart and canonical Run continuation.
- Repair only failures exposed by that evidence. Preserve the fail-closed ledger until then; do not repeat unchanged local validation expecting it to establish hosted/deployed facts.
- checked=1 issue, done=1 focused assessment, skipped=0 issues (driver logs absent), errors=0 unexpected validation failures; next=owner-provided certification evidence. Verdict BLOCKED; no GitHub mutations or integration approval.
