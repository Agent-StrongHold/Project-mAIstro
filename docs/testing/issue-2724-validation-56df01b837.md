# Issue #2724: independent verifier/writer round at 56df01b837

## Frozen scope and provenance

- Assigned issue only: #2724. Starting HEAD `56df01b837faf0dbe8f5b6a925baab17ace9fb48`; supplied develop base `c1ebe17811a90545f90de14710878cd3246d88a4` (already an ancestor; no sync needed).
- Job directory `/home/dev/maistro/jobs/fbf0319680ce4b3699db9583666f8da7` again contains **no `check-*.log` files** (dispatch-context.json, manifest, events only) — driver checks unavailable for the 7th consecutive round, so every result below was executed in-lane at the exact recorded SHA. Nothing is inferred from prior rounds' logs.
- `git diff --stat ce8300af25..56df01b837`: only `ATTEMPT-RETRO.md` and `docs/testing/issue-2724-validation-ce8300af25.md` changed after the last validated tree; no product/test code drifted. All validation below was nonetheless re-executed fresh at this head rather than trusted from `ce8300af25`.
- New evidence available this round that prior rounds lacked: the frozen dispatch snapshot carries the **hosted CI check-runs at draft PR #2751's head `fc8b692a57433c34296d4b37be81f0875d85a360`**, read below.

## Hosted CI evidence read from the frozen dispatch (read-only)

- PR #2751 head `fc8b692a5743` **is an ancestor of this lane head** (`git merge-base --is-ancestor` exit 0), so its hosted runs are genuine branch history, recorded 2026-12-11T12:50–13:14Z.
- 9 checks `failure` at that head: `Coverage gate (publish-set floor + diff coverage)`, `Quality gate (Pillars 1–4, 7, 8)`, `Quality / Ruff`, `Quality / Route permissions`, `Quality / Enumeration coverage`, `coverage (root gates tree)`, `test`, `lint-and-type-check`, `exact-debt-ledger`. Check-run output summaries are empty in the snapshot, so failure causes are not readable there.
- Locally at `56df01b837` the CI-exact equivalents of five of those nine now pass (see battery below: Ruff, exact-debt-ledger/vulture, Enumeration coverage, Route permissions, mypy for lint-and-type-check). `Coverage gate`, `Quality gate`, `test` and `coverage (root gates tree)` were not reproduced in this focused round. Conclusion: the hosted redness is stale relative to this head for every gate reproduced locally, but **no hosted CI run exists at the current candidate SHA** — the lane may not push — so AC4 keeps its unmet CI half.

## Static and certification battery executed at 56df01b837 (all `uv run`)

| Command | Result |
| --- | --- |
| `ruff check .` | exit 0, `All checks passed!` |
| `ruff format --check .` | exit 0 |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (CI-exact) | exit 0, base `c1ebe17811a9` / candidate `56df01b837fa`, **1196 reviewed identities -> 1196 findings**; no unbanked identity, no ledger amendment warranted |
| `python scripts/check_enumerations.py` | exit 0, `no new enumeration gaps` |
| `python scripts/check-route-permissions.py` | exit 0, 43 declared, 0 tolerated undeclared |
| `mypy packages/{maistro-core,maistro-server,maistro-turing,maistro-canvas,maistro-bootstrap,maistro-registry,maistro-ext-sdk}/src` | exit 0, `Success: no issues found in 1039 source files` |
| `python scripts/check-suite-inventory.py` | exit 0, 21/21 suites match (no test changes this round, no inventory delta) |
| `python scripts/check-promotion-surface.py` | exit 0, ok |
| `python scripts/check-merge-markers.py` | exit 0, ok |
| `python scripts/check-external-interaction-certification.py` | exit 0, **ADMISSIBLE at 56df01b837faf0dbe8f5b6a925baab17ace9fb48: landed=9/9 missing=none** |
| same, `--require-admissible` | exit 0 |
| same, `--gate` | **exit 1** (fail-closed by design; ledger `exit_ready: false`, `candidate_sha: null`, `claims: {}`) |

## Meaningful tests executed at 56df01b837

| Pack | Result |
| --- | --- |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **188 passed, 1 xfailed** (strict xfail = in-memory reference-store reconstruction, `tests/test_external_interaction_production_vectors_2724.py:895-954`; documents the reference limitation, not the shipped path) |
| `pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py -q` | **52 passed, 1 skipped** (the skip is the PG OIDC-door leg, covered unskipped in the real-PG pack below) |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **90 passed** (AC3 internal HITL regression) |

## Real PostgreSQL legs (container `maistro-2724-fe241628-pg`, data retained)

- Restarted the retained PG18 container (was Exited(0), port mapping observed at `127.0.0.1:55551`; note prior rounds recorded 55550 — the mapping moved, creds read from container env, no data discarded). `pg_isready` confirmed, then `DATABASE_URL=postgresql://postgres:...@127.0.0.1:55551/cert2724 uv run alembic current` → **`077 (head)`**, `upgrade head` no-op.
- With `MAISTRO_TEST_PG_DSN` (plain `postgresql://`), `MAISTRO_TEST_DATABASE_URL` and `MAISTRO_REQUIRE_PG_LEGS=1`:
  - `pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q` → **31 passed, 0 skipped** (restart reconstruction, one-use race, revocation, both human-branch progress parameters, digest-only at-rest).
  - `pytest packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py -q` → **10 passed, 0 skipped** (HTTP continuation/cancel through the shipped router, shipped-verify OIDC door over real loopback JWKS on durable PG).
- Container stopped afterward; data retained. These prove the durable composition locally; they remain **not** a deployed-process restart or provider UAT.

## Acceptance disposition at this SHA

| Criterion | Evidence / limit |
| --- | --- |
| AC1 no-account, independent branches, restart/replay/race, revoked/forwarded links fail safe | Vector pack (188+1x) + real-PG packs (31+10, 0 skipped) re-executed green: reconstruction, one-use race, revocation, human-branch progress, HTTP continuation. **Deployed-process restart, delivered email and Entra/Google whole path remain UNVERIFIED** (AC4 evidence class, not a local test gap). |
| AC2 cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Same packs cover the negatives incl. shipped-verify wrong-subject/tampered-token/weak-factor refusals and HTTP cancel refusal. **Deployed provider negatives remain UNVERIFIED** pending AC4. |
| AC3 internal HITL regression preserved | **90 passed** (`hive-conductor/backend/tests -k hitl`) plus vectors' internal-boundary nodes; no product code changed this round. |
| AC4 exact SHA and CI/UAT evidence | Exact tested SHA `56df01b837faf0dbe8f5b6a925baab17ace9fb48` published here and in `issue-2724-current-attempt.md`. **UNVERIFIED / BLOCKED**: no hosted CI at this SHA (lane may not push; PR #2751 head CI is red at an older ancestor and stale for the five gates re-passed locally); no deployed Entra AND Google whole-path UAT anywhere in the evidence; ledger honestly retains `exit_ready: false`, `candidate_sha: null`, `claims: {}` so the gate stays fail-closed (exit 1) — by design, not defect. |
| DOD merged certifiable production path | Prerequisite surfaces ADMISSIBLE 9/9 at this SHA; canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; certification claim requires AC4 evidence from an authorized release operator. |

## Disposition

**BLOCKED on AC4 only** — unchanged from the prior rounds' consensus, now with fresh in-lane execution at the exact head and the first read of the PR-head hosted CI state. No product, test, ledger or grant edits are justified: every locally executable check passes, vulture shows no unbanked identity, and the strict gate's exit 1 is the designed fail-closed behavior while the closure claim is absent. Owner action remains: pin a candidate, obtain hosted CI at that exact SHA and deployed whole-path Entra AND Google UAT (delivered email, scoped UI, policy-required exact-payload signing, restart/replay/race, security negatives, cancellation), then let the gate verify the claim. No GitHub mutations performed.
