# Issue #2724: focused CI-repair assessment at ce8300af25

## Frozen scope and salvage

- Assigned issue only: #2724. Starting HEAD `ce8300af259ecfb8a91a69ebe3e6d67c2b314b74`; supplied base `c1ebe17811a90545f90de14710878cd3246d88a4`.
- Initial `git log --oneline -20`, `git diff --stat`, and `git status --short`: prior implementation and validation commits retained; clean tree, no uncommitted salvage needed.
- Evidence snapshot: `/home/dev/maistro/jobs/e46aead2407e46528ee7aea0f001228d/dispatch-context.json`. No remote enumeration or mutations.
- Job directory listing contains no `check-*.log`; driver checks are not available and no driver pass is inferred.
- Prior retrospective identifies the unresolved production certification boundary, not a known unbanked vulture identity. Strategy: execute the requested exact-debt scan first; repair only observed failures, preserve fail-closed certification, and record a durable bounded result instead of repeating all prior batteries.
- Planned editable files: this validation note and `ATTEMPT-RETRO.md`; product/ledger changes only if the exact-debt scan demonstrates a defect. No new tests planned, so no inventory delta.

## Results

- Requested CI-exact vulture scan: exit 0, 1196 reviewed identities -> 1196 findings; `unclassified: 0`, `never_allowlist: 0`, base `c1ebe17811a9`, candidate `ce8300af259e`. No identity/ledger repair is justified.
- Historical supplied failure read directly: `/home/dev/maistro/jobs/a4641f06211b470f9a4c360004bd6e03/check-1.log` reports `C901 lifespan is too complex (12 > 10)` at `packages/hive-conductor/backend/main.py:213:11`. Fresh ruff check pending; no guessed fix.
- Read issue body from the frozen dispatch: AC1 lifecycle/adversarial fail-safety; AC2 security negatives/cancellation; AC3 internal HITL; AC4 exact SHA and CI/UAT. Scope explicitly requires deployed email, Entra and Google, scoped UI, policy-required signing, canonical continuation and real PG. Existing `exit_ready: false`, `candidate_sha: null`, `claims: {}` makes no closure claim. Local preflight alone cannot prove that scope.
- Prior result JSON confirms BLOCKED and `checks: []`; it is historical evidence, not validation of this HEAD.

- `uv run ruff check .`: exit 0, `All checks passed!`; historical C901 does not reproduce. `uv run ruff format --check .`: exit 0, 8043 files already formatted.
- `uv run python scripts/check-external-interaction-certification.py --require-admissible`: exit 0, `ADMISSIBLE`, landed=9/9, missing=none. `--gate`: exit 1, same ADMISSIBLE result. Worker output retained in `/tmp/2724-e46aead-preflight.log` and `/tmp/2724-e46aead-strict-gate.log` (not driver evidence).
- `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q`: 188 passed, 1 xfailed. The xfail is explicitly the in-memory reference-store reconstruction case (`tests/test_external_interaction_production_vectors_2724.py:895-954`); it cannot certify restart of the deployed durable service.
- Read Accepted ADR-081226-9944 (hierarchy), ADR-082826-b601 (canonical consumer), ADR-083026-6c72 (serialized HITL/deadline) and Proposed ADR-120826-b7f4 (not overriding authority). `ExternalCanonicalSettlement.continue_settlement` forwards via `settle_interaction` at `packages/maistro-core/src/maistro/interactions/canonical_settlement.py:121`; startup binds the gateway to `container.graph_run_store` and composes the configured verifier at `packages/maistro-server/src/maistro_server/main.py:863-873`. No competing authority or ADR reconciliation needed for this documentation-only assessment.
- Read `packages/maistro-server/tests/api/test_external_oidc_door_2724.py`: meaningful real RSA/JWKS loopback verification, but router-only ASGI app and synthetic issuer; the PG node reconstructs pools, not a deployed process. Neither it nor the vector suite delivers email or exercises Entra AND Google, browser UI or policy-required exact-payload signing. These scope obligations remain UNVERIFIED, not implicitly passed under AC4.
- Supplied develop base is already an ancestor (`git merge-base --is-ancestor c1ebe17811a90545f90de14710878cd3246d88a4 HEAD`, exit 0); no sync needed.

- Server focused regression: `uv run pytest packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py -k 'not test_real_oidc_token_settles_the_canonical_run_on_postgres' -x -q`: 46 passed, 1 deselected. PG deliberately not claimed in this bounded documentation-only round.
- Core command initially included a mistaken, unvalidated path: `ERROR: file or directory not found: packages/maistro-core/tests/interactions/test_external_principal.py` (exit 4; no tests executed). That item is not found; skipped. Rerun will use only individually verified existing files; this was a worker command error, not a product defect.
- `uv run python scripts/check-suite-inventory.py`: 21 suites match, 41339 unique nodes; no test changes or inventory delta. `uv run python scripts/check-promotion-surface.py`: pass. `uv run python scripts/check-merge-markers.py`: pass.

- Core rerun, with file existence validated first: `uv run pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/graph/durable_runs/test_hitl_settlement.py -x -q`: **125 passed**. Crypto verification, canonical forwarding/refusals and internal HITL answer/timeout/cancel regression passed.

## Acceptance and disposition

| Criterion | Fresh executed evidence and remaining limit |
| --- | --- |
| AC1 | Vector pack proves no-account, replay, one-process race, revoked/forwarded-link refusal in its composed reference fixture. Server pack proves real JWKS verification at the shipped router. Independent durable branch progress, cross-replica race and real-PG reconstruction were NOT rerun here; deployed email/process restart and Entra/Google whole path remain **UNVERIFIED**. Historical PG passes are not promoted to fresh evidence. |
| AC2 | Vector pack exercises cross-tenant, weak-factor, payload-change, wrong-identity, scanner-GET and inert/refused malicious inputs. Core canonical/HITL tests exercise cancellation refusal. Server tests verify signed wrong-subject and weak-factor refusal. Real-PG HTTP cancellation, deployed scoped UI and policy-required exact-payload signing remain **UNVERIFIED** in this round. |
| AC3 | `TestAC3InternalHitlBoundary` in the executed vectors pack plus the executed core `test_hitl_settlement.py` regression. Focused local evidence passes; no claim about the full internal product suite. |
| AC4 | Exact tested SHA is `ce8300af259ecfb8a91a69ebe3e6d67c2b314b74`; commands/results above. Hosted CI at that SHA and deployed Entra AND Google UAT remain **UNVERIFIED**. Supplied PR checks refer to other heads; no driver logs exist in this job. |
| DOD | Canonical forwarding inspected and tested; preflight confirms 9/9 prerequisite surfaces. Merged production path and whole-path candidate certification remain **UNVERIFIED**; no integration approval or parallel authority introduced. |

**BLOCKED**, not a reproduced local vulture/lint defect. No product/test/quality-ledger/grant edits are justified. The ledger remains honestly fail-closed. Owner action: pin an authorized release candidate, obtain hosted CI at that exact SHA and deployed whole-path Entra AND Google evidence (email delivery, scoped UI, policy-required exact-payload signing, continuation and adversarial/restart/cancel cases); then repair observed failures before making a certification claim. This worker cannot push, integrate or provision owner credentials.

Changed files: this note and root `ATTEMPT-RETRO.md` only. Progress: checked=1, done=1 (focused assessment recorded), skipped=1 invalid test-path item, errors=1 corrected worker command error; next=authorized release evidence. No issue closure or GitHub mutations.
