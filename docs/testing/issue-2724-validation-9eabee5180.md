# Issue #2724 validation — merged head 9eabee5180 (develop sync completed)

## Round purpose

Complete the develop-sync merge the prior attempt left mid-flight (MERGE_HEAD
`d1564fe1e275096b32e45b025d86ffc549932d8f`, the lane-pinned develop base; 17
files already resolved byte-identical to develop's side, `ATTEMPT-RETRO.md`
unmerged), then re-run the focused battery at the merged head. Resolution
committed as `9eabee5180` (merge commit); this file records the validation
executed at exactly that SHA.

## Static and ledger gates (CI-exact invocations)

| Command | Result |
| --- | --- |
| `uv run ruff check .` | exit 0, all checks passed |
| `uv run ruff format --check .` | exit 0, 8062 files already formatted |
| `uv run python scripts/check-external-interaction-certification.py` (quality.yml:2601) | exit 0 — **ADMISSIBLE (admissible=True, certified=False)**, candidate SHA `9eabee5180`, 9/9 prerequisite surfaces landed, 0 partial, 0 absent |
| `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0 — 1196 reviewed identities = 1196 findings, base `d1564fe1`, candidate `9eabee5180` |
| `uv run python scripts/check-shipped-surface-truth.py` | exit 0 — matrix complete |
| `uv run python scripts/check-suite-inventory.py` | exit 0 — 21 suites match the recorded inventory |

The certification gate passes **as designed** while
`docs/testing/issue-2724-certification-evidence.json` honestly records
`exit_ready: false`, `candidate_sha: null`, `claims: {}` (workflow comment at
quality.yml:2593-2600: the step passes until a closure claim needs
verification). Certification remains **BLOCKED on owner artifacts**, not on
any gate.

## Executable packs at candidate SHA 9eabee5180

| Command | Result |
| --- | --- |
| `uv run pytest tests/test_external_interaction_certification.py -q` | **154 passed** |
| `uv run pytest tests/test_external_interaction_production_vectors_2724.py -q` | **34 passed, 1 strict xfailed** (documented: in-memory reference reconstruction is not durable-restart evidence) |
| merged develop pack suites (`test_evolution_pack_search.py`, `test_pack_search_domain.py`, `test_evolution_pack_promotion_routes.py`, `test_evolution_startup_wiring.py`, `test_evolve_domain_store.py`, `test_attention_projection.py`, `test_pause_reason_wakers.py`) `-q -rs` | **154 passed, 5 skipped** — all 5 skips are `MAISTRO_TEST_PG_DSN` / effect-kind environment guards, verified with `-rs` |
| required-PG core pack (`packages/maistro-core/tests/interactions`, `runs/test_pg_external_settlement_replicas.py`, `runs/test_pg_external_human_branch_requirements_2724.py`, `graph/durable_runs/test_mixed_frontier_independence.py`, `graph/durable_runs/test_parked_pause_guards_2724.py`) `-x -q -rs` | **147 passed, 0 skipped** against the issue-owned `maistro-2724-fe241628-pg` (pgvector/pg18) container at alembic version **077** (queried independently) |
| required-PG server pack (`test_external_oidc_door_2724.py`, `test_process_restart_2724.py`, `test_pg_external_continuation_2724.py`, `test_interactions_gateway_2719.py`, `test_interaction_invite_store_composition.py`) `-x -q -rs` | **50 passed, 0 skipped**, including the real SIGKILL/restart recovery leg |
| `uv run pytest packages/hive-conductor/backend/tests -k hitl -x -q` | **90 passed** (AC3 internal HITL regression preserved) |

## Merge-carried-over evidence legitimacy

`git diff e0b8c05d62..9eabee5180 -- <#2724 production surfaces>` is **empty**:
`packages/maistro-core/src/maistro/interactions`,
`packages/maistro-server/src/maistro_server/api/interactions.py`,
`scripts/external_interaction_certification.py`,
`scripts/check-external-interaction-certification.py`,
`docs/testing/issue-2724-certification-evidence.json`,
`packages/maistro-core/src/maistro/capabilities`. The merge (develop #2841
evidence-gated pack search) touched only hive-conductor evolution/pack-search
files, frontend generated types, and quality JSON, so every result above was
executed against the exact shipped #2724 composition.

## Operational note

The first PG attempt failed with
`asyncpg.exceptions.InvalidPasswordError: password authentication failed for
user "dev"` because the container defines `POSTGRES_DB`/`POSTGRES_PASSWORD`
but **no** `POSTGRES_USER`; a userless DSN makes asyncpg fall back to the OS
user. The DSN must pin user `postgres`. Credentials were never written to
notes or logs.

## Remaining blocker (unchanged, owner-side)

AC4 / DOD closure evidence — hosted candidate CI and deployed whole-path
positive/negative UAT for **both Entra and Google** at an exact candidate SHA
(delivered email, scoped UI, policy-required signature over the exact effect)
— cannot be produced in-repo. The gate flips only when the ledger is populated
from those artifacts and `exit_ready: true` verifies against the tree.
