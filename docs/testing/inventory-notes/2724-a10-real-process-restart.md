---
inventory-delta:
  packages/maistro-server/tests: +1
---
# 2724 real process restart (AC1 restart vector, shipped composition)

Adds
`packages/maistro-server/tests/api/test_process_restart_2724.py`
(+1 node in `packages/maistro-server/tests`).

## Why

The certification ledger for #2724 recorded a specific evidence limit on the
AC1 restart vector: the durable HTTP/PG evidence reconstructed asyncpg pools
inside the test process, and the ledger says so explicitly — "pool
reconstruction is not a full process restart or provider UAT". Every prior
restart proof (fresh-pool reconstruction, third-pool recovery, two-replica
races) kept the OS process that served the external door alive.

This node closes exactly that gap in the evidence class the issue scope
names: shipped composition, real PostgreSQL, provider test environment.

## What the node drives

- **Server A** is a real uvicorn subprocess over `maistro_server.main.app`
  with `DATABASE_URL` on a migrated PG18 spine and the shipped OIDC verifier
  composed from `EXTERNAL_OIDC_PROVIDERS` (explicit issuer/audience/jwks_url,
  `require_email_verified: true`). An external recipient reveals an
  outstanding invite over a real TCP socket; the verifier fetches the loopback
  issuer's JWKS over real HTTP inside the server process — no doubles.
- **SIGKILL** — no graceful shutdown, no pool disposal, no lifespan cleanup.
- **Server B**, a brand-new process against the same database, settles the
  same invite with a freshly minted ID token (201), refuses the replay with
  the uniform 404, and the one-use budget (`uses = 1`) plus the settlement
  audit row are read from PostgreSQL afterwards.
- The ordinary operator recovery tick (`recover_queued_graph_runs`) resumes
  the canonical Run to `COMPLETED` (second tick a no-op), driven the way
  ADR-019 requires an operator to drive it — the server never self-starts
  scheduled work.

## Anti-vacuity

The assertions are the restart evidence: a process-local invite store (the
pre-`2b58edd67e` composition) cannot survive a SIGKILL, so server B's settle
would answer the uniform 404 and the node would fail at the settle assert.
The replay refusal additionally pins that the one-use budget crossed the
process boundary. Skipped without `MAISTRO_TEST_PG_DSN`; fails under
`MAISTRO_REQUIRE_PG_LEGS` with no DSN, matching the required-PG-leg
convention of the sibling #2724 suites.

## Gates re-run after the change

`ruff check` / `ruff format --check` clean; the node passed on a real
migrated PG18 (alembic 077) in ~10 s; certification gate and CI-exact
vulture re-run unchanged (see `docs/testing/issue-2724-current-attempt.md`,
this round's entry, for the executed numbers).
