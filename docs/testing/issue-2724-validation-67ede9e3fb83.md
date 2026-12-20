# Issue #2724 bounded validation — job 3e06a992eecf480ab5ff8ba89fed5d54

## Frozen scope
- Sole item: issue #2724 at starting HEAD `67ede9e3fb834c5c3a4af61d21d545d797b13583`, develop base `45850601b46e9afdbef7790ebf71b769ce264179` (verified an ancestor via `git merge-base --is-ancestor`).
- Inputs: supplied dispatch-context.json, certification ledger, shipped OIDC/canonical-settlement/invite-store production surfaces, adjacent certification tests.
- Deliverable files: this evidence note, a current-attempt round entry, ATTEMPT-RETRO.md. No production, test or quality-ledger edits.
- Initial `git log --oneline -20` / `git status --short` / `git diff --stat`: clean tree, no salvage patch needed; prior rounds' work already committed.
- Job directory contains **no `check-*.log`** (ninth consecutive round): driver verification claims unavailable, not assumed true. All acceptance validation re-executed in-lane.

## Executed battery (all commands `uv run` from the repo root)

| Command | Result |
| --- | --- |
| `ruff check .` | exit 0, "All checks passed!" |
| `ruff format --check .` | exit 0, 8080 files already formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (CI-exact) | exit 0: **1196 reviewed identities = 1196 findings**, unclassified/never_allowlist 0 — balanced, no amendment justified |
| `python scripts/check-suite-inventory.py` | exit 0, **21 suites match** the recorded inventory |
| `python scripts/check-external-interaction-certification.py --json` (CI's default invocation) | exit 0; `admissible=True`, `certified=False`, `claims=[]`, sha `67ede9e3fb83…` |
| Same script, `--require-admissible` | exit 0: **ADMISSIBLE, landed=9/9, missing=none** |
| Same script, `--gate` (strict) | **exit 1** with `ADMISSIBLE … landed=9/9 missing=none` and `certified=False` — required fail-closed refusal while the ledger claims nothing |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | **262 passed, 1 xfailed** (48.6s) |
| Real-PG core legs: `pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_process_restart_2724.py -q` with `MAISTRO_REQUIRE_PG_LEGS=1` | **40 passed, 0 skipped** (31.3s) |
| Real-PG server pack: `pytest …test_external_oidc_door_2724.py …test_pg_external_continuation_2724.py …test_interaction_invite_store_composition.py …test_interactions_gateway_2719.py …test_process_restart_2724.py -q` with `MAISTRO_REQUIRE_PG_LEGS=1` | **50 passed, 0 skipped** (19.2s) — matches the documented required server pack |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | **39 passed** |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **90 passed, 5459 deselected** |

## Real-PG environment
Retained PG18 container `maistro-2724-fe241628-pg` (image env `POSTGRES_DB=cert2724`, `POSTGRES_PASSWORD=local-certification-only`) was still up with its port mapping moved to `127.0.0.1:55560`. `uv run alembic current` → **`077 (head)`**; `uv run alembic upgrade head` → exit 0 no-op. Both leg packs ran with `MAISTRO_TEST_PG_DSN`/`DATABASE_URL` pointed at that instance and `MAISTRO_REQUIRE_PG_LEGS=1`, so a missing DSN would have errored loudly instead of silently skipping. These are local PostgreSQL legs of the shipped composition, **not** deployed Entra/Google UAT.

## Ledger honesty
`docs/testing/issue-2724-certification-evidence.json` re-read at this head: `exit_ready=false`, `candidate_sha=null`, `claims={}` — nothing is claimed while AC4 evidence is absent, and the strict gate's exit 1 is the gate refusing a non-claim, not a defect.

## Acceptance disposition
- **AC1** (no account required, independent branches progress, restart/replay/race, revoked/forwarded links fail safely): local vectors + real-PG durable legs green as above (including the real-SIGKILL uvicorn restart leg). Whole deployed lifecycle **UNVERIFIED** (owner-side).
- **AC2** (cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation): local vectors + shipped-OIDC-verifier door leg green. Deployed Entra AND Google positive/negative UAT **UNVERIFIED** (owner-side).
- **AC3** (preserve internal HITL regression): 39 core + 90 product HITL regression nodes pass at the exact SHA. **Locally proven.**
- **AC4** (publish exact SHA and CI/UAT evidence): exact SHA `67ede9e3fb834c5c3a4af61d21d545d797b13583` published here and in the ledger history. Hosted CI at this SHA and deployed UAT **UNVERIFIED** — the lane may not push and has no deployed provider test bed.
- **DOD** (merged production path, AC-by-AC evidence at candidate SHA, executable negatives, no parallel authority): **UNVERIFIED** as a whole-path certification claim; canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; per-identity quality ledgers untouched (CI-exact vulture 1196=1196).

## Verdict
**BLOCKED owner-side, unchanged.** Every locally-executable acceptance check passes at the exact candidate SHA; the only unmet criteria (AC4 hosted CI at a pinned candidate SHA, deployed email/Entra/Google/scoped-UI/exact-effect-signing UAT) require release-owner artifacts this lane cannot produce. No gate weakening, no ledger amendment, no loopback-as-deployed misrepresentation.
