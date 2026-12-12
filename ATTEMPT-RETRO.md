## What I tried
- Frozen item: #2724 only, assigned worktree/branch, starting/tested HEAD e7678d93fc1836d85dbbc8696501601b3453dfc3; supplied base c1ebe17811a90545f90de14710878cd3246d88a4 resolves and is an ancestor.
- Ran git log --oneline -20, git diff --stat and git status --short first: clean incoming tree; preserved every prior commit, including the real-process restart test.
- Read repository instructions, frozen dispatch ACs, previous result/retrospective, certification script/ledger, accepted ADRs 081426-1f7c, 082826-d9f5, 090726-9a4e, and proposed ADR-120826-b7f4.
- Inspected shipped startup verifier/gateway composition, route assurance checks, canonical forwarding and adjacent OIDC/restart tests. Accepted canonical/Hybrid authority overrides any reading that OIDC alone proves payload signing.
- Changed only docs/testing/issue-2724-current-attempt.md and this retrospective; no product/test/quality/grant edits without a reproduced defect. No test additions, so no inventory delta needed.

## What worked
- uv run ruff check . and uv run ruff format --check .: exit 0; 8048 files formatted.
- CI-exact uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*': exit 0, 1196 reviewed identities = 1196 findings, unclassified 0. No ledger repair warranted.
- Reused retained PG18 container maistro-2724-fe241628-pg on inspected port 55558; alembic current 077 (head). Stopped container afterwards, data preserved.
- Required-PG core invite/settlement-replica/independent-branch pack: 31 passed, zero skipped. Required-PG server OIDC/continuation/composition/gateway/restart pack: 50 passed, zero skipped, including actual SIGKILL/restart and canonical recovery.
- Certification+vectors: 188 passed, 1 xfailed; core OIDC/canonical/principal seams: 50 passed; internal HITL: 90 passed, 5358 deselected. All used uv run pytest explicit scoped paths -x -q.
- uv run python scripts/check-suite-inventory.py: exit 0, 21 suites / 41340 unique identities, zero duplicate evidence.
- Certification --require-admissible: exit 0, 9/9 surfaces; CI-exact default invocation exits 0 (preflight only). git diff --check exits 0. Actual command paths/results are recorded in the evidence document; fresh logs /tmp/2724-ade7-{migration,core-pg,server-pg,vectors,seams,hitl,inventory,preflight,gate,ci-gate}.log.

## What didn't
- Assigned job directory /home/dev/maistro/jobs/ade7d5f533184f368994bd44d552a61e contains no check-*.log; driver verification remains UNVERIFIED, not green.
- Certification --gate exits 1 as designed. Exact output: "- Verdict: **ADMISSIBLE** (admissible=True, certified=False)". Ledger remains exit_ready:false, candidate_sha:null, claims:{}.
- Exact-SHA hosted CI and deployed Entra/Google email/UI/policy-required-signing UAT are absent. A loopback provider test environment is not deployed whole-path UAT. Pushes are prohibited; no release/provider test bed was supplied.
- Prior repeated rounds stalled on this same external evidence gap. No new local failure reproduced; another guessed code or debt edit would not repair it.

## What might work next
- Authorized release operator: publish/pin a candidate SHA, obtain hosted CI there, execute deployed Entra AND Google whole-path UAT with delivered email, scoped UI, required exact-payload signing, process restart, revocation/forwarding and negative probes.
- Supply those artifacts or concrete failing logs before another repair round; repair observed failures, then update admissible ledger claims and rerun --gate. Do not weaken the gate or substitute another unchanged local validation pass for AC4.
- Recorded progress: checked=1, done=1 focused assessment, skipped=0 issues, errors=0 unexpected failures; certification BLOCKED.
