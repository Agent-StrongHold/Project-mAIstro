## What I tried
- Froze scope to #2724, assigned branch/worktree, starting SHA `b1a1d54824541e985fffdb0b5a9c566013d8d2c9`; supplied base `7375160644a66d5c269c60251504119f13f06aef` resolves locally. Starting tree clean; preserved all implementation commits.
- Read AGENTS.md, supplied dispatch-context.json, prior result/retro, accepted ADR-077, ADR-083026-6c72, ADR-090726-9a4e, production startup/canonical settlement and adjacent tests. Product diff from `93d4985fad` to HEAD is docs-only.
- Inspected assigned job directory: no `check-*.log` files available. Writer role assumed; ran checks directly rather than trusting prior claims.
- Ran `uv run ruff check .`, `uv run ruff format --check .`, CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`.
- Fresh isolated PG18 container `maistro-2724-17329-pg`, port 55544; `uv run alembic upgrade head` then required-PG interactions/replicas/independent-branch/HTTP/OIDC pytest pack. Stopped only this container afterwards; data retained.
- Ran certification/vector pytest pack, internal HITL/invitation/assurance pytest pack, suite inventory, certification preflight and strict `--gate`. Exact paths/commands in `docs/testing/issue-2724-validation-a359246bab.md`.
- Appended evidence/AC limits to that existing validation record; this retrospective is the only other changed file. No production/test/ledger/grant edits or GitHub mutations.

## What worked
- Ruff passes, 8031 files formatted; Vulture passes, 1196 reviewed identities = 1196 findings, unclassified=0. No justified exact-debt-ledger repair.
- Empty PG database migrated to 077; real-PG/OIDC/HTTP pack 136 passed, zero skips. Actual shipped verifier uses real RSA/JWKS over loopback HTTP; canonical Run recovers after pool reconstruction.
- Certification/vectors 188 passed, 1 xfailed; internal HITL/assurance 137 passed; inventory 21 suites match, 41268 unique identities. No test delta.
- Certification preflight exits 0: ADMISSIBLE, landed=9/9. Logs under `/tmp/2724-17329-*.log`; independently executed at assigned HEAD.
- Startup/canonical forwarding preserves Goal -> Graph -> Run -> NodeRun -> Attempt. Certification ledger remains unchanged: exit_ready=false, candidate_sha=null, claims={}.

## What didn't
- `uv run python scripts/check-external-interaction-certification.py --gate` exits 1: `Verdict: **ADMISSIBLE** (admissible=True, certified=False)`.
- AC1/AC2 complete deployed email/provider/browser/signing lifecycle, real process restart, AC4 hosted CI/UAT and DOD merged-production certification remain UNVERIFIED. Local pool reconstruction, injected floor and retargeting refusal do not prove those requirements.
- No driver logs available; cannot inspect claimed driver checks or infer whether checks ran elsewhere.
- One ADR filename lookup returned `ENOENT`; resolved actual path with `find` and read the accepted ADR. No code defect reproduced; speculative changes would not address missing evidence.

## What might work next
- Authorized owner: provide hosted CI and whole-path deployed/provider-test-environment evidence at an exact pinned candidate (email, Entra and Google, scoped UI, policy-required exact-payload signing, actual process restart, canonical PG continuation and negative vectors).
- Repair any actual deployed-path failures and revalidate before updating certification claims. Keep the ledger fail-closed until the full evidence exists.
- Do not dispatch another unchanged local-only validation round expecting it to establish hosted/deployed acceptance facts.
- checked=1 issue, done=1 focused validation round, skipped=0 issues, errors=0 unexpected validation failures; next=owner-provided CI/UAT evidence.
