# Issue #2724: independent verifier/writer validation at a2c34bdae0

## Frozen scope

Only issue #2724, assigned branch `auto-2724-2724-certify-external-interaction-production`,
exact starting head `a2c34bdae0abb4a8cf072fd188ff7c40d4641b65` (unchanged at end),
assigned develop base `b186f8b8f5846073278919dffdf5c220fbb86a3e` — verified an
ancestor of the head via merge `1fd78e3cd4` (`git merge-base --is-ancestor`; exit 0).
Tree clean at start; no merge state, no unmerged paths, nothing to salvage. No
test, source or quality-ledger change was made: every acceptance item was
re-derived by execution rather than trusted from the 27 prior rounds recorded in
`docs/testing/issue-2724-current-attempt.md`.

Job directory `/home/dev/maistro/jobs/05e507bba2ca45c187fe6977d43a916d` contains
**no driver `check-*.log` files** (dispatch-context.json, events.jsonl,
manifest.json, prompt.txt, state.json, dispatch-context-receipt.json only), so
driver verification was again unavailable and every claim below is this round's
own execution. The dispatch capture (2026-12-15T17:42:16Z, 219 sources) contains
**no owner CI/UAT artifact**: all 765 comments on #2724 are authored by the lane
bot (`BlakeMatthews-dev`), and the 15 after the previous round's 12:06Z cut are
lane progress markers / retros. No GitHub mutations.

## Results (all executed fresh at the exact head)

- `scripts/check-external-interaction-certification.py` (default): **ADMISSIBLE
  landed=9/9** missing=none at SHA `a2c34bdae0…`, exit 0, claiming nothing.
  `--gate` strict: **exit 1** as designed (ADMISSIBLE ≠ CERTIFIED). Ledger stays
  `exit_ready=false`, `candidate_sha=null`, `claims={}` — the honest non-claim.
- `uv run ruff check .` pass; `uv run ruff format --check .` pass (8165 files).
- CI-exact vulture (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`):
  **1195 = 1195**, exit 0. No failing scan exists, so the CI-repair ledger
  amendment is not triggered this round; no ledger edit made.
- `scripts/check-suite-inventory.py`: 21 suites match (0 byte-identical files).
  `check-radon-baseline.py`, `check-promotion-surface.py`, `check-reachability.py`,
  `check-execution-lifecycles.py`, `check-durable-table-inventory.py`,
  `check-stale-baselines.py --inventory quality/stale-baseline-inventory.json`,
  `capture-baseline-provenance.py --mode verify` (CI argv from
  `.github/workflows/quality.yml:2085`) and `check-doc-links.py` all exit 0.
- `uv run mypy` over the seven library src trees per AGENTS.md: **Success, no
  issues in 1051 source files**.
- `uv run pytest tests/test_external_interaction_production_vectors_2724.py
  tests/test_external_interaction_certification.py -q`: **188 passed, 1 xfailed**
  — the xfail is the documented `TestInviteReconstructionBoundary` reference-store
  limitation (its fixture builds the in-memory reference store by construction);
  all AC1/AC2 vectors hold non-xfail naming test nodes (certification suite
  verifies the naming, not just the count).
- **Real-PG legs re-executed this round** (`MAISTRO_REQUIRE_PG_LEGS=1`,
  `MAISTRO_TEST_PG_DSN` plain `postgresql://` form): the pg18 container was
  migrated zero → `077` with `DATABASE_URL=… uv run alembic upgrade head` (the
  A10 #2724 migration, interaction_invites/interaction_settlements):
  - `test_pg_external_continuation_2724.py` + `test_external_oidc_door_2724.py` +
    `test_process_restart_2724.py` + `test_pg_invite_store.py` +
    `test_pg_external_settlement_replicas.py` +
    `test_pg_external_human_branch_requirements_2724.py`: **42 passed, 0 skipped**
    (shipped HTTP → real-PG canonical continuation answer/cancel, shipped OIDC
    verifier fetching the provider-test issuer's JWKS over real loopback HTTP,
    SIGKILL'd real uvicorn process restart settling the same outstanding invite,
    durable invite-store restart reconstruction, two-replica one-use races,
    revocation-beats-late-settle, digest-only at rest, independent branch
    progression while parked, both parameters). An initial DSN-scheme error
    (`postgresql+asyncpg` in `MAISTRO_TEST_PG_DSN` — asyncpg expects the plain
    scheme) errored setups loudly and was corrected; no silent skip occurred.
  - Shipped-door composition/gateway/adversarial suites under the same env:
    `test_interaction_invite_store_composition.py` + `test_interactions_gateway_2719.py`
    + hive-conductor `test_hitl_external_surface.py` +
    `test_interaction_invitation_lifecycle.py` + `test_external_principal_conversion.py`
    + `test_google_external_principal.py` + `test_interactions_module_contract.py`:
    **167 passed**.
  - `tests/migrations/test_migration_chain.py` on the real server
    (`MAISTRO_TEST_DATABASE_URL`): **18 passed**.
- AC3: `uv run pytest packages/maistro-core/tests/graph
  packages/maistro-core/tests/interactions packages/maistro-server/tests/api -q`:
  **3671 passed, 190 skipped, 4 xfailed** (153.75s); hive-conductor
  `-k 'hitl or interaction'`: **169 passed**;
  `test_internal_hitl_regression_stays_out_of_reach_of_the_external_door` green
  inside the vectors pack.

## External evidence status (AC4)

- Hosted CI at the pinned candidate SHA `a2c34bdae0…`: none. The lane may not
  push, and PR #2751 (the owner's vehicle) sits at head `00bb5399dd54` — a
  different commit, still **draft**, `mergeable_state: dirty` (conflicted with
  develop), captured CI 84/85 checks with the **Coverage gate** failing.
- Deployed Entra/Google UAT: no provider test bed reachable from the lane; no
  UAT evidence in the capture.
- Conclusion: AC4 remains owner-supplied and cannot be manufactured here.

## Acceptance disposition

| Criterion | Fresh evidence and limits |
| --- | --- |
| AC1 no account, independent branches, restart/replay/race, revoked/forwarded fail safely | Executed on the shipped composition and real PostgreSQL this round (vector pack + the 42-PG and 167-suite legs above, `MAISTRO_REQUIRE_PG_LEGS=1`). Deployed provider lifecycle (real Entra/Google) **UNVERIFIED**. |
| AC2 cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Executed this round: every vector holds a non-xfail naming node; durable refusal parity, STEP_UP floor, scanner/malicious-input and cancellation refusals passed on real PG. Deployed provider certification **UNVERIFIED**. |
| AC3 preserve internal HITL regression | **3671 core/server + 169 hive + internal-regression pin passed** at the exact head. |
| AC4 publish exact SHA and CI/UAT evidence | Exact SHA `a2c34bdae0abb4a8cf072fd188ff7c40d4641b65` published here with the itemized battery. Hosted CI at this SHA and deployed email → Entra AND Google → scoped UI → policy-required signing UAT **UNVERIFIED** — owner-supplied; the lane may not push (PR #2751 conflicted/draft at a different head) and no deployed environment is reachable. |
| DoD merged production path | **UNVERIFIED by design until AC4 lands**: strict gate exits 1, `exit_ready=false`, no closure claim. Canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; no parallel authority introduced or observed. |

## Disposition

**BLOCKED** on the single remaining criterion (AC4 external certification
evidence), which is owner-supplied and not manufacturable from this lane. All
locally reachable acceptance evidence was re-executed green at the exact head,
including the real-PG legs, the migration chain on a fresh 0→077 database, and
the full local quality-gate battery. No vulture/radon/ledger repair is
warranted — every exact-debt gate is green and no failing scan exists. The
owner must supply candidate-pinned hosted CI and deployed positive/negative UAT
for both providers at a reachable SHA; then set `exit_ready=true` with the exact
`candidate_sha` and let `--gate` verify the claim.

Changed only this validation note, the current-attempt history entry and
`ATTEMPT-RETRO.md`; no tests added, suite inventory unchanged (21 suites), no
inventory-delta note required. No quality-ledger edits. Checked 1; certified 0;
skipped 0; unexpected errors 0; external certification blocked.
