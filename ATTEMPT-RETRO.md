## What I tried
- Frozen item #2724, clean starting HEAD `4acf92d0f7bc61e2792879ecc64057b5f9879b1e`, supplied base `c1ebe17811a90545f90de14710878cd3246d88a4`; prior commits preserved, no new GitHub queries or mutations.
- Read repository instructions, Accepted ADR-081226-9944/ADR-082826-b601/ADR-083026-6c72, Proposed ADR-120826-b7f4, certification script/ledger, canonical adapter, server lifespan and adjacent OIDC/PG tests.
- Ran CI-exact vulture, full-tree ruff check/format, suite inventory, certification admissibility/strict gate, scoped core/server/HITL packs, real-PG packs and certification/vector tests with long timeouts.
- Reused retained PG18 container `maistro-2724-fe241628-pg`; migrations at 077, no-op upgrade; stopped container afterward, data preserved.
- Changed only `docs/testing/issue-2724-validation-4acf92d0f7.md` and this retrospective; no fabricated production/test/ledger repair. Detailed commands and AC mapping are in the validation note; worker logs in job `bb56ad464f14426ea6ee8f67ddb793e2`.

## What worked
- Exact-debt vulture exit 0: 1196 reviewed identities -> 1196 findings, unclassified=0. No unbanked identity warrants amendment of `quality/vulture-baseline.json`.
- Ruff check/format pass (8045 files); inventory passes all 21 suites (41339 unique test identities). No tests changed, no inventory delta required.
- Core verifier/settlement/principal 50 passed; server composition/gateway/OIDC 46 passed, 1 PG skip subsequently covered; internal HITL/invitation 107 passed.
- Required real-PG legs: core 31 passed, server 10 passed, zero skips. Includes real JWKS verification, cross-replica races, branch progress and canonical HTTP continuation/cancellation.
- Certification+vectors 188 passed, 1 expected failure (in-memory reference reconstruction, not shipped process restart).
- Preflight `--require-admissible` exit 0: ADMISSIBLE 9/9 at exact starting SHA; strict gate correctly remains fail-closed. Canonical execution authority unchanged.

## What didn't
- `uv run python scripts/check-external-interaction-certification.py --gate` exits 1: `#2724 ADMISSIBLE at 4acf92d0f7bc61e2792879ecc64057b5f9879b1e: landed=9/9 missing=none`. Ledger still has `exit_ready: false`, `candidate_sha: null`, `claims: {}`; admissibility is not certification.
- Initial PG validation wrapper failed before tests with `KeyError: 'POSTGRES_USER'`; retained image omits that variable and uses the official `postgres` default. Retried successfully with that default; no product fix needed.
- Supplied job directory has no driver `check-*.log`; independent local logs are not driver evidence. Frozen dispatch contains zero check records at the tested starting SHA.
- Deployed Entra AND Google whole-path email/UI/signing and actual process restart remain UNVERIFIED; local loopback JWKS and pool reconstruction cannot prove them. Prior rounds stalled on the same release prerequisites, not missing implementation artifacts.

## What might work next
- Authorized release operator: pin/publish candidate SHA, obtain exact-SHA hosted CI and deployed whole-path UAT for both IdPs; repair concrete failures and only then claim certification.
- Driver: supply real `check-*.log` files and exact-candidate CI/UAT evidence before another certification dispatch. Another unchanged local-only repair round cannot discharge AC4.
- Retained PG reuse: inspect current mapped port (this run 55553), default absent POSTGRES_USER to postgres, require TCP readiness; raw asyncpg DSN is postgresql://, SQLAlchemy URL postgresql+asyncpg://.
- Progress: checked=1, done=1 focused assessment, skipped=0 issues, errors=1 corrected validation-wrapper error; verdict BLOCKED, next=owner-side CI/UAT evidence. No product/test/quality-ledger/grant changes and no GitHub mutation.
