# Issue #2724: verification/repair round at merged head 6af71460e7 (develop sync c1ebe17811)

## Frozen scope

- One item: issue #2724, branch `auto-2724-2724-certify-external-interaction-production`, starting SHA `b3112c71bed736df2a623f8729305267290ac598`, supplied develop base `c1ebe17811a90545f90de14710878cd3246d88a4`.
- Job directory `/home/dev/maistro/jobs/48cfe7cf13aa47119b413b2c3d866853` contains **no `check-*.log` files** (only dispatch-context, events, manifest, prompt, state) — "not found; skipped"; no driver pass was inferred. All evidence below was executed in this lane, at the exact recorded SHAs.
- Roles: verifier + writer. No push, no GitHub mutations, no ledger/grant edits outside the CI-repair exception (not triggered: vulture scan clean).

## What this round actually changed

`origin/develop` had advanced by exactly one commit, `c1ebe17811` (#2804, "Pin deferred RSI activation and containment contract"), which is the develop base named by the dispatch; the branch predated it (`git rev-list --count origin/develop ^HEAD` = 1). Per the lane's established sync pattern and the dispatch's sync instruction, this round:

- Merged `origin/develop` into the branch (merge commit `6af71460e7`). The only conflict was the shared root `ATTEMPT-RETRO.md` (ours = #2724 lane retro at `b3112c71be`, theirs = lane L552 retro at `c1ebe17811`); resolved to the lane's own retro per prior-round precedent — both sides' text remains in git history at those commits, so nothing was discarded.
- Verified the quality ledgers survived the merge intact: `git diff --numstat origin/develop -- quality/` → `24 0 quality/durable-table-retention.json` (24 rows added by this lane's history, **0 lost**; develop's new commit touches no `quality/` file).
- Re-ran the full locally executable battery at the merged head; no product or test code was modified by this round beyond the merge itself.

## Battery at merged head `6af71460e7203c3ac3eb079f4a1a30c40ffae7a2`

| Check | Command | Result |
| --- | --- | --- |
| Lint | `uv run ruff check .` | All checks passed |
| Format | `uv run ruff format --check .` | 8041 files already formatted |
| Promotion surface (RSI boundary) | `uv run python scripts/check-promotion-surface.py` | `promotion surface: ok` — the OIDC-settings repair (`2f555c98d8`) still keeps `maistro.interactions` off the RSI promotion closure after develop's `maistro_rsi` changes |
| Vulture (CI-exact args) | `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | 1196 reviewed identities → 1196 findings, `unclassified: 0`, exit 0; gate reports base `c1ebe17811a9` / candidate `6af71460e720`. No unbanked identity exists; no ledger amendment justified |
| Suite inventory | `uv run python scripts/check-suite-inventory.py` | 21 suites / 41339 unique nodes, 0 duplicates, exit 0 (develop's 48 new RSI nodes carry their own inventory note) |
| Merge hygiene | `uv run python scripts/check-merge-markers.py` | `ok: no conflict markers in any tracked file` |
| mypy battery | `uv run mypy packages/maistro-core/src packages/maistro-server/src packages/maistro-turing/src packages/maistro-canvas/src packages/maistro-bootstrap/src packages/maistro-registry/src packages/maistro-ext-sdk/src` | Success: no issues found in 1039 source files |
| Certification preflight | `uv run python scripts/check-external-interaction-certification.py --json` | exit 0; `admissible: true`, `certified: false`, surfaces landed=9 / partial=0 / absent=0 |
| Certification gate (strict) | `uv run python scripts/check-external-interaction-certification.py --gate` | **exit 1** — `#2724 ADMISSIBLE at 6af71460e7203c3ac3eb079f4a1a30c40ffae7a2: landed=9/9 missing=none`. Fail-closed because the evidence ledger honestly retains `exit_ready: false`, `candidate_sha: null`; AC4 (hosted CI at a pinned candidate + deployed Entra/Google UAT) remains unmet and unclaimable by a lane that may not push |

## Test packs at merged head `6af71460e7`

| Pack | Command | Result |
| --- | --- | --- |
| Core OIDC verifier / principal seam / canonical settlement | `uv run pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_principal_seam_2724.py -x -q` | 50 passed |
| Server composition + gateway | `uv run pytest packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 39 passed |
| Certification + adversarial production vectors | `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | 188 passed, 1 xfailed (the strict xfail at `tests/test_external_interaction_production_vectors_2724.py:907` builds the in-memory reference store; it documents the reference implementation's limitation, not the shipped path — durable restart coverage is the PG pack below) |
| Internal HITL regression | `uv run pytest packages/hive-conductor/backend/tests -k hitl -q` | 90 passed, 0 skipped |
| Real-PG core pack (mandatory legs) | with `MAISTRO_REQUIRE_PG_LEGS=1` and a live PG18: `uv run pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -x -q` | 31 passed, **zero skipped** |
| Real-PG server pack (HTTP door + OIDC door + continuation) | `uv run pytest packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py -x -q` | 10 passed, **zero skipped** (the OIDC door leg uses the shipped verifier over real loopback JWKS/HTTP, not a double) |
| Develop's new RSI contract (merge insurance) | `uv run pytest packages/hive-conductor/backend/tests/test_rsi_activation_contract.py -q` | 29 passed |

Focused total this round: **437 passed, 1 xfailed, 0 failed, 0 skipped**.

### Real-PG environment provenance

- Reused the prior lane's stopped container `maistro-2724-fe241628-pg` (started, port `127.0.0.1:55550`), credentials read from the container's own environment (`postgres` / db `cert2724`). No container or volume was deleted or recreated.
- `uv run alembic current` → `077 (head)`; `uv run alembic upgrade head` → no-op at head.
- DSN note for future rounds: `MAISTRO_TEST_PG_DSN` is consumed by raw asyncpg (`packages/maistro-core/src/maistro/testing/postgres.py:18`), so it must be a plain `postgresql://` DSN; `MAISTRO_TEST_DATABASE_URL`/`DATABASE_URL` accept the SQLAlchemy `postgresql+asyncpg://` form. The first attempt with `+asyncpg` in `MAISTRO_TEST_PG_DSN` errored with `asyncpg.exceptions._base.ClientConfigurationError: invalid DSN: scheme is expected to be either "postgresql" or "postgres", got 'postgresql+asyncpg'` and is not a product defect.
- Container stopped after the runs; data retained.

## Architecture reconciliation

Develop's #2804 commit touches `packages/maistro-rsi` (promotion gate, quarantine, selfbranch, sensitive paths) and `hive-conductor` RSI routes/services — none of the interaction/OIDC/graph-canonical modules this issue's production path is composed from. The interaction path still resolves through the canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` model: `maistro.interactions.canonical_settlement.settle_interaction` forwards to the Container's durable run store, and the server composes gateway + OIDC verifier at startup. No competing scheduler, authority, or M1 scope expansion exists on either side of the merge.

## Acceptance disposition (unchanged in kind, re-proven at the new head)

| Criterion | Executed evidence at `6af71460e7` | Remaining limit |
| --- | --- | --- |
| AC1 no-account / independent branches / restart-replay-race / revoked-forwarded fail-safe | Vectors pack + real-PG invite-store reconstruction/one-use race/revocation, settlement replicas, both parameters of the human-branch progress pack, HTTP/PG continuation, real-RSA/JWKS OIDC door | Pool/container reconstruction is not a deployed-process restart; delivered email and provider browser flows remain owner-side |
| AC2 cross-tenant / weak factor / payload change / wrong identity / scanner GET / malicious input / cancellation | `TestAC2AdversarialMatrix`, `TestAC2WeakFactorBoundary` through the shipped app; wrong-identity refusal parity against the durable PG store; cancellation refusal on real PG through the shipped router | Local loopback issuer is not Entra/Google UAT; deployed scoped UI and policy-required exact-payload signing remain unproven |
| AC3 internal HITL regression | 90 passed `-k hitl`, plus `TestAC3InternalHitlBoundary` in the vectors pack | Focused-scope claim only, per ledger note |
| AC4 exact SHA + CI/UAT evidence | Exact tested SHA and every command recorded here and in `ATTEMPT-RETRO.md`; preflight sees all 9 prerequisite surfaces | **Hosted CI at this candidate and deployed Entra AND Google UAT remain UNVERIFIED — owner-side actions; the strict gate stays fail-closed and the ledger stays `exit_ready: false`** |
| DOD merged production path, executable tests, canonical authority | All composition seams exercised on real PG with zero skips; canonical forwarding intact across the merge | Merge/integration approval and whole-path production certification remain unproven |

## Disposition

**BLOCKED** (worker-requested, evidence-bound), same verdict class as the prior three rounds: every locally executable acceptance probe passes at the merged head, and the only unmet criterion (AC4) requires an authorized release operator to obtain hosted CI at a pinned candidate and deployed Entra/Google UAT (email delivery, scoped UI, policy-required exact-payload signing, graph continuation, adversarial/restart/cancellation cases). Fabricating that evidence locally or flipping the ledger would be a false closure claim and is refused by the gate's own design. URL-token carriage and invite-retention risks remain unchanged for owner assessment.

Progress: checked=1, done=1 (develop sync + full revalidation), skipped=0, errors=0 repairable defects reproduced (the strict certification gate is intentionally fail-closed); next=owner-hosted CI/UAT evidence at a pinned candidate.
