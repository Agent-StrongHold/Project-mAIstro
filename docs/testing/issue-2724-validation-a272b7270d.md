# Issue #2724 — independent verify round at `a272b7270d08` (job `2db0ed4b9577419d9bc2d752017eb150`)

Round type: **verification only** (no code, ledger, gate, workflow or test-count change; no
inventory delta). Scope: the prior repair job (`46d3036fafda4cf592646b0c782744dc`) exited
nonzero before executing any check (`result.json`: `agent_exit: 1`, `checks: []`, ~1 s
runtime), so the digest-at-rest repair commit `a272b7270d` ("persist only a one-way token
digest in the durable invite store") had **no executed verification record**. Every decisive
claim below was re-executed at this exact head, not trusted from the repair round's own note.

## Environment

- Worktree `/home/dev/Git/wt/auto-2724-2724-certify-external-interaction-production`,
  HEAD `a272b7270d088c211cbad794471a13795d25875e`, clean before this round's docs commit.
- Fresh scratch database `maistro_verify_2724_a272b727` on the pg18 container at
  `127.0.0.1:5433` (dedicated lane role `lane_verify_2724`; credentials in the job
  environment only). `uv sync --locked --all-extras` (CI quality-job argv) before any gate.
- `MAISTRO_TEST_DATABASE_URL` + `MAISTRO_TEST_PG_DSN` + `MAISTRO_REQUIRE_PG_LEGS=1` for PG
  legs; alembic `upgrade head` applied 074→075→076→**077**.

## Executed battery

| Check | Result |
|---|---|
| `pytest tests/test_external_interaction_production_vectors_2724.py -q` | **31 passed / 3 xfailed** |
| same, `--runxfail` | **3 failed / 31 passed** — exactly `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite` and `TestUnverifiedContactBoundary::test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]` + `[settlement]` |
| alembic `upgrade head` on the fresh scratch DB | `alembic_version` = **077**; `information_schema` on `interaction_invites`: only **`token_hash text NOT NULL`** — no raw `token` column exists |
| `pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py -q` (real PG) | **17 passed**, incl. both `TestTokenDigestAtRest` nodes |
| driver CI argv pack (`test_gateway_2719.py`, `test_pg_invite_store.py`, `test_pg_external_human_branch_requirements_2724.py`, `test_pg_external_settlement_replicas.py`, server `test_interaction_invite_store_composition.py`) | **82 passed / 1 xfailed** (the multi-hop A8 xfail; +2 vs the pre-digest 80 = the new TokenDigestAtRest nodes) |
| `pytest tests/test_external_interaction_certification.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **184 passed** |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py tests/test_unit_suite_execution_partition.py -q` | **145 passed** |
| migration pins on real PG (`tests/migrations/test_goal_installed_base_upgrade.py`, `test_legacy_principal_ownership_live.py`, `test_capability_invocation_effect_index_migration.py`) | **13 passed** |
| `pytest packages/maistro-core/tests/runs/test_human_pause_reasons.py -q` | **21 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed / 5250 deselected** (AC3 preserved) |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q` (real PG) | **12 passed** |
| multi-hop requirement on real PG, `--runxfail` | **1 failed / 1 passed** — `_IndependentBranchBlocked: ['independent-2', 'independent-3'] completed only after the human answered` at `packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py:653` (A8 #2721 blocker reproduces) |
| `python scripts/check-external-interaction-certification.py --json --gate` | exit **0**, `admissible: true`, `certified: false`, landed **9/9**, `sha: a272b7270d088c211cbad794471a13795d25875e` |
| `ruff check .` / `ruff format --check .` | clean / **7997 files already formatted** |
| CI-exact vulture `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | **1196 = 1196** (base `47fe63e702` → candidate `a272b7270d`), exit 0 |
| suite inventory root / `packages/maistro-core/tests` / `packages/maistro-server/tests` | ok × 3 (21 suites) |
| `mypy packages/maistro-core/src/maistro/interactions/` | clean |

## Wiring gaps re-derived from source (not trusted)

- `authenticate_external_principal` (`packages/hive-conductor/backend/services/oauth_login.py`)
  still has **zero production callers** (grep: only hive-conductor tests).
- `settle_interaction` still has **zero production callers** (grep: only tests); `gateway.py`
  settle writes the invite store only — no canonical NodeRun continuation.
- The door binds the principal from the **self-asserted** `X-External-Identity` header
  (`packages/maistro-server/src/maistro_server/api/interactions.py:353,361` view;
  `:391,404` settle) — the impersonation xfails reproduce it.

## Acceptance status at this head

- **AC1** partial: restart / cross-replica / collision-refusal invite evidence on real PG
  (17 passed); revoked/forwarded refusal vectors pass; **independent branches progress**
  unmet (A8 #2721 xfail reproduces above); forwarded-link impersonation hole open
  (A2 #2706 slice-owned); in-file reconstruction probe xfail by construction (waits on A8).
- **AC2** partial: executable vectors pass; `weak_factor` and `cancellation` remain in
  `BLOCKED_VECTORS` (`tests/test_external_interaction_production_vectors_2724.py:169-176`),
  no executable node exists — slice-owned (A3 #2712 / A2 #2706 / A1-A8).
- **AC3** met on the reachable surface: HITL regression 169 passed + human pause reasons
  21 passed.
- **AC4** unmet: gate records the exact SHA and is admissible, but `certified=false`,
  `exit_ready=false`, claims empty (honest ledger); hosted CI/UAT at this head was
  IN_PROGRESS/pending in the frozen dispatch snapshot and is **UNVERIFIED** from the
  worktree; the ancestor commits `74cd849000`/`0ac8059f44`/`f7a85c6ee8`/`d33ea55dd6`
  still carry matcher-matching `close #2724` substrings in their messages (history rewrite
  prohibited) — merge must use a merge commit with the refs-only PR #2751 body.

Verdict **NEEDS-REPAIR stands** at issue level; remaining blockers are slice-owned
(#2705/#2706/#2712/#2719/#2721) plus hosted CI/UAT. This round is doc-only.
