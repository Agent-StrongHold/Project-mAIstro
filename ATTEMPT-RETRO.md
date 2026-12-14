## What I tried
- Frozen scope: issue #2724 only, at exact head `c7d49bfe34586b2eba67f1fb79b1a347454e32ee` (develop base `c8580af36f82` verified as ancestor). Prior rounds' implementation preserved untouched; no salvage patch needed (tree clean).
- Diagnosed why prior rounds stalled: all three retros report "No driver check-*.log files exist"; owner-side AC4 artifacts never arrived. Strategy change: record the first validation battery at the NEW merged develop-sync head (prior last-recorded head was `67ede9e3fb83`), plus a fail-loud real-PG leg run on a fresh database, and surface any actual defects found by inspection.
- Executed full battery: ruff check/format (exit 0, 8124 files); CI-exact vulture 1195=1195; suite inventory 21 ok; certification gate `--json`/`--require-admissible` exit 0 (ADMISSIBLE, certified=False, missing=[]) and strict `--gate` exit 1 (fail-closed by design); focused pack 262 passed/1 xfailed; vectors `--runxfail` 1 failed/34 passed (documented reference-store boundary); six doc gates exit 0; `git diff --check` clean.
- Real-PG: created fresh DB `cert2724_c7d49` in pgvector/pg18 container `maistro-2724-fe241628-pg` (port 55560), ran `alembic upgrade head` → `077 (head)`, then core legs (`test_pg_invite_store.py`, `test_pg_external_settlement_replicas.py`, `test_pg_external_human_branch_requirements_2724.py`) 31 passed/0 skipped and server-door legs (`test_external_oidc_door_2724.py`, `test_pg_external_continuation_2724.py`, `test_process_restart_2724.py`, `test_interaction_invite_store_composition.py`, `test_interactions_gateway_2719.py`) 50 passed/0 skipped, all with `MAISTRO_REQUIRE_PG_LEGS=1` so a missing DSN cannot silently skip.
- HITL regression: 39 core + 169 hive-conductor 'hitl or interaction' nodes passed.
- Wrote `docs/testing/issue-2724-validation-c7d49bfe.md`, prepended this round to `docs/testing/issue-2724-current-attempt.md`; no test additions → no inventory delta. No ledger edits (prohibition) — finding recorded instead.

## What worked
- Entire local battery green at the new merged head: 81 real-PG nodes, 0 skips on a fresh database at alembic 077 — the develop sync (3261bc9163, c8580af36f) broke nothing in the certification surface.
- Certification ledger stays honest: `exit_ready=false`, `candidate_sha=null`, `claims={}`; strict gate refuses (exit 1) as required while nothing is claimed.
- `git diff --numstat c8580af36f HEAD -- quality/` shows exactly one file (+24/-0 `quality/durable-table-retention.json`): the required disclosure rows for the new alembic-077 tables, not a debt/ratchet amendment.

## What didn't
- No driver `check-*.log` files exist in the job directory (tenth consecutive round); driver verification unclaimed, battery run fresh instead.
- Owner-side AC4 remains unmet and unproducible in-lane: hosted CI at the pinned candidate SHA and deployed email → Entra AND Google → scoped UI → exact-effect signing UAT. The lane may not push and has no deployed provider test bed.
- NEW defect recorded, not fixed: `quality/durable-table-retention.json` `interaction_invites` note still claims raw-token persistence at rest ("token TEXT NOT NULL, alembic 077"). Schema-verified false at this head (migration 077 and pg_store.py carry only `token_hash`; live `\d interaction_invites` on the PG18 container shows `token_hash text not null`, no token column). The digest-at-rest repair was recorded CLOSED in `docs/testing/issue-2724-certification-evidence.json` but this retention note was never reconciled. Not edited under the no-ledger-edits rule; `check-durable-table-inventory.py` validates identity fields, not prose, so it exits 0.

## What might work next
- Owner: push the synced branch to PR #2751 to obtain green hosted CI pinned to `c7d49bfe34` (or the next candidate), and supply deployed email → Entra AND Google → scoped UI → exact-effect signing UAT (positive and negative) at that SHA; then flip the ledger claim and re-run the strict gate.
- Owner/small repair: reconcile the stale at-rest prose in `quality/durable-table-retention.json` (`interaction_invites` note) with the shipped digest-only schema before any closure claim.
- Do not re-dispatch local-only repair rounds without new failure evidence or owner artifacts; every locally executable check now passes at this exact head.

Progress: checked 1; certified 0; skipped 0; errors 0. Verdict: BLOCKED owner-side (AC4), local evidence complete at `c7d49bfe34`.
