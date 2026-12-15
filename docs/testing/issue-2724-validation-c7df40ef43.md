# Issue #2724 — verifier/writer round at `c7df40ef43`

**BLOCKED, not certified.** Owner-side AC4 evidence (hosted CI at a pinned
candidate SHA; deployed email → Entra AND Google → scoped UI → exact-effect
signing UAT) remains absent; nothing in this round claims certification.

Tested candidate: `c7df40ef43f41c18791299ed28c347235009e5d3` (exact lane head,
verified with `git rev-parse HEAD`; assigned base `2d35c37280` is the merge
parent from `e91cbd3100`). The delta from the previously validated
`e91cbd3100` is documentation only (`git diff --stat e91cbd3100..HEAD`:
ATTEMPT-RETRO.md and the two `issue-2724-*` docs), so source behavior is
byte-identical to the prior round's tree — but the battery below was
re-executed fresh at this exact SHA rather than inherited. Job directory
contains **no `check-*.log`** (thirteenth consecutive round): driver
verification claims unavailable, not assumed true.

## Executed battery (all from the worktree root, `uv run`)

| Command | Actual result |
| --- | --- |
| `ruff check .` | exit 0, "All checks passed!" |
| `ruff format --check .` | exit 0, 8158 files already formatted |
| CI-exact `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0, **1195 reviewed identities = 1195 findings**, base `2d35c37280b8` vs candidate `c7df40ef43f4` |
| `python scripts/check-suite-inventory.py` | exit 0, 21 suites match |
| `python scripts/check-durable-table-inventory.py` | exit 0, 138 durable tables, each with a declared retention |
| `python scripts/check-doc-links.py` | exit 0, every relative markdown link resolves |
| `python scripts/check-external-interaction-certification.py --json` | exit 0: `admissible=true`, `certified=false`, sha `c7df40ef43…`, `missing=[]`, landed=9/9 |
| Same script, `--gate` (strict) | **exit 1** — required fail-closed refusal while the ledger claims nothing (`exit_ready=false`, `candidate_sha=null`, `claims={}`) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **188 passed, 1 xfailed** (51.7s) |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=no` | **1 failed, 34 passed** — exactly the documented reference-store boundary (`TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`); the durable restart is proven at this SHA by the real-PG and real-SIGKILL legs below |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5381 deselected** (28.1s) |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** |
| Real-PG core legs: `pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q` | **31 passed, 0 skipped, 0 xfailed** (28.6s) |
| Real-PG server door legs: `pytest packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_process_restart_2724.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **50 passed, 0 skipped** (22.0s) |
| `git diff --check` | exit 0 |
| `git diff --numstat 2d35c37280..HEAD -- quality/` | two files, both reconciliation rows from the preserved develop-base sync (`quality/reachability-baseline.json`, `quality/stale-baseline-inventory.json`, 1 line each) — no debt-banking or ratchet amendment; vulture stays 1195=1195 |

## Real-PG environment

Fresh PostgreSQL 18 database `cert2724_c7df40e` created in the retained
pgvector/pg18 container `maistro-2724-5b1336-pg` (`127.0.0.1:55562`);
`uv run alembic upgrade head` migrated it zero → **`077 (head)`** — the A10
#2724 migration — exit 0. `MAISTRO_REQUIRE_PG_LEGS=1` with
`MAISTRO_TEST_PG_DSN` (plain asyncpg form) and `DATABASE_URL`
(`postgresql+asyncpg://` form for the app-composed server legs); a missing or
invalid DSN fails loudly (verified first-hand: a `postgresql+asyncpg://`
`MAISTRO_TEST_PG_DSN` errored 31 setups with `invalid DSN: scheme is expected
to be either "postgresql" or "postgres"` before the corrected forms ran green),
so the 81 real-PG passes cannot be silent skips.

## Divergence ledger re-check (previous round's finding already reconciled)

The c7d49bfe round recorded stale at-rest prose in
`quality/durable-table-retention.json` (`interaction_invites` claiming a raw
bearer token column). At this head the note is reconciled: it states the
one-way SHA-256 digest posture (`token_hash TEXT NOT NULL`, unique index on
`token_hash`), matching `alembic/versions/077_interaction_invites.py:54` and
the `TestTokenDigestAtRest` anti-vacuity pins that just passed on real PG; the
remaining URL-carriage divergence is recorded as owned by #325. No ledger edit
was made or needed this round.

## AC-by-AC disposition (re-proven at this SHA)

| Criterion | Executed evidence and remaining gap |
| --- | --- |
| AC1 no account required; independent branches progress; restart/replay/race; revoked/forwarded links fail safely | Local no-account/replay/race/revocation/forwarded-refusal vectors pass (188-pack); fresh-DB real-PG invite-store restart/cross-replica/audit legs and multi-hop independent-progress pass (31); shipped-door OIDC/continuation/SIGKILL-restart legs pass (50). Whole deployed lifecycle **UNVERIFIED** (owner-side). |
| AC2 cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Local vectors + shipped-OIDC-verifier door legs pass; real-PG cancellation refusal passes. Deployed Entra AND Google positive/negative UAT **UNVERIFIED** (owner-side). |
| AC3 preserve internal HITL regression | 39 core + 169 hive HITL/interaction tests pass at the exact SHA. Locally proven. |
| AC4 exact SHA and CI/UAT evidence | Exact SHA `c7df40ef43f41c18791299ed28c347235009e5d3` published here. Hosted CI at this SHA and deployed UAT **UNVERIFIED** — the lane may not push (PR #2751 is the owner's vehicle) and has no deployed provider test bed; the newest captured comments (through 2026-12-15T12:06Z) are other lanes' retros (#2888/#2889), no owner artifact. |
| DoD merged production path; no parallel authority | **UNVERIFIED** as a whole-path certification claim; strict gate refuses while nothing is claimed. Canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; no scheduler/event/authorization authority touched; per-identity ledgers untouched (vulture 1195=1195). |

Repository instructions and accepted ADRs re-read; ADR-081226-69ee governs the
composition; ADR-120826-b7f4 remains Proposed (not an accepted override). No
source, test or quality-ledger change this round: suite inventory unchanged
(21 ok), so no `inventory-notes` delta is required. No GitHub mutations; no
network calls beyond the local container's PostgreSQL.
