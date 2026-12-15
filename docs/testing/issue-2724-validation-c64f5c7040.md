# Issue #2724: focused verifier/writer validation at c64f5c7040

## Frozen scope

Only issue #2724, assigned branch `auto-2724-2724-certify-external-interaction-production`, exact starting SHA `c64f5c7040fe9cd0b84f3bc901eb021a1477f3e6`, lane base `2d35c37280b87e0def8cc9729770f84c404cebfb` (merge parent); `origin/develop` has moved one commit ahead (`b186f8b8f5846073278919dffdf5c220fbb86a3e`, the #2901 attention-stack feature merge). Tree clean at start; no sync conflict exists, so the conditional develop-sync instruction did not trigger — the identical base relationship in the prior round (28a700f18f) was likewise processed without a merge, and re-basing a fresh 277-commit battery cannot resolve the external-evidence blocker. Assumption recorded here rather than investigated further.

Job directory `/home/dev/maistro/jobs/9515c23d29524a4f9050fe0416f5e76b` contains **no `check-*.log`** files (dispatch-context.json, events.jsonl, manifest.json, prompt.txt, state.json, dispatch-context-receipt.json only); driver verification was again unavailable, so every claim below is this round's own execution. The newest dispatch (captured 2026-12-15T15:03:23Z, 211 sources, 756 comments) contains no owner-supplied CI/UAT evidence: the latest issue comments are prior attempt retros through 14:35Z. No GitHub mutations.

## Results (all executed fresh at the exact head)

- `scripts/check-external-interaction-certification.py` (default): **ADMISSIBLE landed=9/9** missing=none, exit 0, claiming nothing; `--gate` strict exits 1 as designed (`not CERTIFIED`). Ledger stays `exit_ready=false`, `candidate_sha=null`, `claims={}`.
- `uv run ruff check .` pass; `uv run ruff format --check .` pass (8160 files).
- CI-exact vulture (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`): **1195 = 1195**, exit 0 — no failing scan exists, so the CI-repair ledger amendment is not triggered this round.
- `scripts/check-suite-inventory.py`: 21 suites match. `check-doc-links.py` OK. `check-radon-baseline.py`, `check-promotion-surface.py`, `check-reachability.py`, `check-execution-lifecycles.py`, `check-durable-table-inventory.py`, `check-stale-baselines.py --inventory quality/stale-baseline-inventory.json` and `capture-baseline-provenance.py --mode verify` (CI-exact argv from `.github/workflows/quality.yml:2079-2083`) all exit 0.
- `uv run pytest tests/test_external_interaction_production_vectors_2724.py tests/test_external_interaction_certification.py -q`: **188 passed, 1 xfailed** — the xfail is the documented `TestInviteReconstructionBoundary` reference-store limitation, which must keep failing; all AC1/AC2 vectors hold non-xfail naming nodes.
- **Real-PG legs re-executed this round** (`MAISTRO_REQUIRE_PG_LEGS=1`, fresh database `cert2724_c64f5c7` migrated `alembic upgrade head` to 077 on the pg18 container):
  - `packages/maistro-core/tests/interactions/test_pg_invite_store.py` + `packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`: **29 passed** (restart reconstruction, two-replica one-use race, revocation-beats-late-settle, digest-only at rest, cross-replica answer/cancel races).
  - `packages/maistro-server/tests/api/test_external_oidc_door_2724.py` + `test_pg_external_continuation_2724.py` + `test_process_restart_2724.py`: **11 passed** (shipped OIDC verifier over real loopback JWKS, shipped HTTP → real-PG canonical continuation answer/cancel, SIGKILL'd real uvicorn process restart settling the same outstanding invite).
  - `packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py` + `packages/maistro-server/tests/api/test_interaction_invite_store_composition.py`: **7 passed** (independent branch progression while parked; both composition branches carry the continuation).
- AC3: `uv run pytest packages/maistro-core/tests/graph packages/maistro-core/tests/interactions -q`: **2846 passed, 172 skipped, 4 xfailed** (153.62s); `uv run pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q`: **169 passed** (5381 deselected); `test_internal_hitl_regression_stays_out_of_reach_of_the_external_door` green inside the vectors pack.

## Acceptance disposition

| Criterion | Fresh evidence and limits |
| --- | --- |
| AC1 no account, independent branches, restart/replay/race, revoked/forwarded fail safely | Executed on the shipped composition and real PostgreSQL this round (vector pack + 29 + 11 + 7 legs above, all `MAISTRO_REQUIRE_PG_LEGS=1`). Deployed provider lifecycle (real Entra/Google) **UNVERIFIED** — no reachable provider test bed. |
| AC2 cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Executed this round: every vector holds a non-xfail naming node and the durable-refusal-parity legs passed on real PG. Deployed provider certification **UNVERIFIED**. |
| AC3 preserve internal HITL regression | **2846 core + 169 hive + internal-regression pin passed** at the exact head. |
| AC4 publish exact SHA and CI/UAT evidence | Exact SHA `c64f5c7040fe9cd0b84f3bc901eb021a1477f3e6` published here with the itemized battery. Hosted CI pinned to this candidate and deployed email → Entra AND Google → scoped UI → policy-required signing UAT **UNVERIFIED** — owner-supplied external evidence; the lane may not push (PR #2751 is the owner's vehicle) and no deployed environment is reachable. |
| DoD merged production path | **UNVERIFIED by design until AC4 lands**: strict certification gate exits 1, `exit_ready=false`, no closure claim made. Canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; no parallel authority introduced or observed. |

## Disposition

**BLOCKED** on the single remaining criterion (AC4 external certification evidence), which is owner-supplied and not manufacturable from this lane. Everything locally reachable is now freshly executed green at the exact candidate head, including the real-PG legs the previous round intentionally deferred. No vulture/radon/ledger repair is warranted — every exact-debt gate is green and no failing scan exists. Owner must supply candidate-pinned hosted CI and deployed positive/negative UAT for both providers; then run `MAISTRO_REQUIRE_PG_LEGS=1`, flip `exit_ready` with the exact `candidate_sha`, and let `--gate` verify the claim.

Changed only this validation note and `ATTEMPT-RETRO.md`; no tests added, suite inventory unchanged (21 suites), no inventory-delta note required. No quality-ledger edits. Checked 1; certified 0; skipped 0; unexpected errors 0; external certification blocked.
