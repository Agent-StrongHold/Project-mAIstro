# Issue #2724 — verifier/writer round at `c7d49bfe34`

**BLOCKED, not certified.** Owner-side AC4 evidence (hosted CI at a pinned
candidate SHA; deployed email → Entra AND Google → scoped UI → exact-effect
signing UAT) remains absent; nothing in this round claims certification.

Tested candidate: `c7d49bfe34586b2eba67f1fb79b1a347454e32ee` (exact lane head,
verified with `git rev-parse HEAD`). Base `c8580af36f82d78cbc152863e49daeb70638d924`
is an ancestor (`git merge-base --is-ancestor` → true), so the head is a clean
develop sync of the certification tree; every acceptance check below is the
first recorded at this merged head. Starting tree clean; no salvage patch
needed. Job directory contains **no `check-*.log`** (tenth consecutive round):
driver verification claims unavailable, not assumed true — the battery below
was executed fresh by this writer.

## Executed battery (all from the worktree root, `uv run`)

| Command | Actual result |
| --- | --- |
| `ruff check .` | exit 0, "All checks passed!" |
| `ruff format --check .` | exit 0, 8124 files already formatted |
| CI-exact `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0, **1195 reviewed identities = 1195 findings**, unclassified 0 (develop's own ledger moved 1196 → 1195; balanced, no amendment) |
| `python scripts/check-suite-inventory.py` | exit 0, 21 suites match |
| `python scripts/check-external-interaction-certification.py --json` | exit 0: `admissible=True`, `certified=False`, sha `c7d49bfe34…`, `missing=[]` |
| Same script, `--require-admissible` | exit 0 |
| Same script, `--gate` (strict) | **exit 1** — required fail-closed refusal while the ledger claims nothing (`exit_ready=false`, `candidate_sha=null`, `claims={}`) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **262 passed, 1 xfailed** (62.1s) |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=no` | **1 failed, 34 passed** — exactly the documented reference-store boundary (`TestInviteReconstructionBoundary`); its fixture builds the in-memory reference store by construction, while the shipped durable restart is proven at `test_pg_invite_store.py` and the real-SIGKILL `test_process_restart_2724.py` |
| Real-PG core legs: `pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q` with `MAISTRO_REQUIRE_PG_LEGS=1` + `MAISTRO_TEST_PG_DSN`/`DATABASE_URL` at a **fresh** database | **31 passed, 0 skipped, 0 xfailed** (21.5s) |
| Real-PG server door legs: `pytest packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_process_restart_2724.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` with the same fail-loud env | **50 passed, 0 skipped** (21.7s) |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5381 deselected** |
| `check-{durable-table-inventory,doc-links,merge-markers,backlog-consistency,test-duplicates,contract-markers}.py` (each separately) | all six exit 0 |
| `git diff --check` | exit 0 |
| `git diff --numstat c8580af36f HEAD -- quality/` | exactly one file: `quality/durable-table-retention.json` +24/-0 — the required durable-table disclosure rows for the branch-owned alembic 077 tables (`interaction_invites`, `interaction_settlements`); no debt-banking or ratchet amendment |

## Real-PG environment

Fresh PostgreSQL 18 database `cert2724_c7d49` created in the retained
pgvector/pg18 container `maistro-2724-fe241628-pg` (`127.0.0.1:55560`);
`uv run alembic upgrade head` migrated it to **`077 (head)`** (exit 0). A
missing DSN would fail loudly under `MAISTRO_REQUIRE_PG_LEGS=1`, so the 81
real-PG passes cannot be silent skips.

## New finding: stale at-rest prose in the durable-table retention ledger (recorded, not edited)

`quality/durable-table-retention.json` → `interaction_invites` note still
states *"this door persists the raw bearer credential at rest (token TEXT NOT
NULL + unique index, alembic 077)"*. Schema-verified false at this head:

- `alembic/versions/077_interaction_invites.py` declares
  `token_hash TEXT NOT NULL` (unique index `idx_interaction_invites_token` on
  `token_hash`); the migration docstring states only the one-way SHA-256
  digest is stored.
- `packages/maistro-core/src/maistro/interactions/pg_store.py` reads/writes
  `token_hash` only.
- Live schema inspected on the real PG18 database:
  `\d interaction_invites` → `token_hash text not null`, **no `token` column**.

The digest-at-rest repair was recorded CLOSED in
`docs/testing/issue-2724-certification-evidence.json` (DOD note, repair round
at job `4a0e163f67e4464085ce5b8dbf98d663`), but this retention note was never
reconciled. The URL-carriage half of the note remains accurate (routes take
`token` as a query parameter). **Not edited**: quality-ledger edits are
prohibited in ordinary rounds (only the vulture per-identity ledger may be
amended in an explicit CI-repair round); the `check-durable-table-inventory.py`
gate validates identity fields, not prose, and passes. Owner should reconcile
the note prose before any closure claim.

## AC-by-AC disposition (unchanged, re-proven at this SHA)

| Criterion | Executed evidence and remaining gap |
| --- | --- |
| AC1 no account required; independent branches progress; restart/replay/race; revoked/forwarded links fail safely | Local no-account/replay/race/revocation/forwarded-refusal vectors pass (262-pack); fresh-DB real-PG invite-store restart/cross-replica/audit legs and multi-hop independent-progress pass (31); shipped-door OIDC/continuation/restart legs pass (50). Whole deployed lifecycle **UNVERIFIED** (owner-side). |
| AC2 cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Local vectors + shipped-OIDC-verifier door legs pass; real-PG cancellation refusal passes. Deployed Entra AND Google positive/negative UAT **UNVERIFIED** (owner-side). |
| AC3 preserve internal HITL regression | 39 core + 169 hive HITL/interaction nodes pass at the exact SHA. Locally proven. |
| AC4 exact SHA and CI/UAT evidence | Exact SHA `c7d49bfe34586b2eba67f1fb79b1a347454e32ee` published here and in the battery. Hosted CI at this SHA and deployed UAT **UNVERIFIED** — the lane may not push and has no deployed provider test bed. |
| DoD merged production path; no parallel authority | **UNVERIFIED** as a whole-path certification claim; strict gate refuses while nothing is claimed. Canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; no scheduler/event/authorization authority touched; per-identity ledgers untouched. |

Repository instructions and accepted ADRs re-read; the develop sync merged at
this head (3261bc9163 docs, c8580af36f security) introduced no certification
surface change. No tests added or changed → no inventory delta claimed.

**Re-entry condition (unchanged):** owner supplies green hosted CI pinned to a
candidate SHA plus deployed email → Entra AND Google → scoped UI → exact-effect
signing UAT (positive and negative); only then flip the ledger claim and run
the strict gate. Retrying an unchanged candidate cannot lift the hold.

Progress: checked 1 issue; certified 0; skipped 0; unexpected validation
errors 0. New recorded finding: stale at-rest prose in
`quality/durable-table-retention.json` (schema-verified, left for the owner).
