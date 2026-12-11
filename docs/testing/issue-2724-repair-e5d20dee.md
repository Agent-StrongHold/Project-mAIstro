# Issue #2724 repair at e5d20deeaf24124ef72085a23a4afe5ae367a5d6

## Frozen scope

- One item: issue #2724; assigned branch/worktree only. Starting tree is clean.
- Source snapshot: `/home/dev/maistro/jobs/931aee7b55684a61afa4c53161c9fe16/dispatch-context.json`; no GitHub refresh or mutations.
- Inspect existing OIDC verifier/settings, external HTTP door, canonical settlement and their adjacent tests; relevant accepted external-interaction/canonical-execution ADRs; certification evidence/checker and CI exact debt gate.
- Edit only evidenced defects in those surfaces, associated tests/inventory notes, this report and `ATTEMPT-RETRO.md`; amend vulture ledger only if exact scan proves a retained identity needs banking.
- Ambiguity: prompt contains verifier and writer instructions; assigned repair and mandatory local commit select writer behavior.
- Prior attempt salvage: existing OIDC implementation is committed at starting HEAD, with no uncommitted diff. Prior rounds stopped at production certification/UAT limits, not necessarily CI defects. Do not equate green preflight with certification or manufacture a code change.
- Driver `check-*.log` files absent in supplied job directory listing; additional checks will be run locally.

## Results

- Exact CI vulture command passed: 1196 reviewed identities / 1196 findings, zero unclassified or never-allowlist findings. No ledger amendment is justified.
- Inspection found two concrete verifier risks to reproduce: `_subject` strips the signed subject before constructing the binding (distinct signed subjects can collapse), and `_email_policy` applies `bool()` to `email_verified` (e.g. signed JSON string `"false"` becomes verified). Focus this round on these small claim-validation defects instead of repeating broad unclaimable UAT attempts.
- `ADR-059` and `ADR-120826-b7f4` are Proposed, not accepted authority; read them as context only. Canonical settlement remains untouched. Existing `canonical_binding` preserves subject bytes and documents injectivity.
- Prior inventory note guessed from its feature name was not found; skipped. Actual note `2724-a10-oidc-verifier-core-tests.md` establishes the existing delta format.
- Read Accepted ADR-077: this repair does not mint sessions, freeze member authority or change the CSRF boundary. Proposed federation/asynchronous-interaction ADRs remain context only.
- Regression-before command: `uv run pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py -q -k 'opaque_identity_key or non_boolean_email or distinct_signed_subject'` -> **10 failed, 1 passed**. HTTP tests returned 200/201 for distinct signed subjects (`assert 200 == 201`, expected both 404); five malformed email booleans became True; all three subject variants collapsed. Integer zero already behaved safely (positive control).
- Repair: preserve the exact nonblank signed subject, and require `email_verified is True`; no changes to canonical settlement, membership, scheduling, routes or ledgers. Inventory note adds core +9 and server +2.
- Focused post-repair interactions + OIDC door: **102 passed, 18 skipped** (PG DSN unset). Initial root Ruff lint passed; format check found two test formatting hunks, now corrected with targeted edits.
- Docker initially had no running containers in this job environment; prior report's running PG was not assumed. Created `maistro-2724-931aee-pg` (`pgvector/pgvector:pg18`, loopback port 55540), waited for readiness, and ran `DATABASE_URL=<local scratch DSN> uv run alembic upgrade head` from empty through 077.
- With `MAISTRO_TEST_PG_DSN`, `MAISTRO_TEST_DATABASE_URL` and `MAISTRO_REQUIRE_PG_LEGS=1`, executed `uv run pytest packages/maistro-core/tests/interactions packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py -x -q`: **136 passed, zero skipped**. Covers real-OIDC/HTTP/PG continuation, reconstruction, independent branches, replica race, cancellation and invite refusals; not deployed provider/browser UAT.
- Root Ruff lint and format now pass (8028 files); exact Vulture 1196/1196 and Radon 124/124 pass, no ledger edits. Suite inventory passes all 21 suites with +11 test cases, no duplicate evidence; doc links pass (4063 markdown files, zero broken links).
- Certification checker no-arg CI preflight exits 0, ADMISSIBLE 9/9; `--gate` exits 1, still ADMISSIBLE, not CERTIFIED. `exit_ready` stays false. Local logs: `/tmp/2724-{regression-before,focused,migration,pg,gates}.log` (ephemeral, summaries preserved here).
- Broader regression command `uv run pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-server/tests/api tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q`: **1984 passed, 93 skipped, 5 xfailed**. DB legs skip in this command only (separately executed above); reference-store reconstruction remains an explicit expected failure, not certification evidence.
- Hive invitation lifecycle `uv run pytest packages/hive-conductor/backend/tests/test_interaction_invitation_lifecycle.py -x -q`: **43 passed**.
- Narrow two-package mypy invocation failed with seven dependency-discovery errors, including `Cannot find implementation or library stub for module named "maistro_bootstrap.cli"` and `Skipping analyzing "maistro_canvas.protocols": module is installed, but missing library stubs or py.typed marker`. The documented complete command `uv run mypy packages/maistro-core/src packages/maistro-server/src packages/maistro-turing/src packages/maistro-canvas/src packages/maistro-bootstrap/src packages/maistro-registry/src packages/maistro-ext-sdk/src` **passed, 1038 source files**, without weakened flags.
- Reviewed the final source/test diff; `git diff --check` passes. Stopped the issue-specific Docker service after PG validation; its disposable data is retained (no shared containers changed).

## Acceptance disposition

| Criterion | Executed evidence and limits |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | 136-test real-PG/OIDC/HTTP pack above covers canonical continuation, independent branch progression, fresh-pool reconstruction, cross-replica races and invite refusal. Broader vectors cover no-session access and replay. New signed-subject tests reproduce and close an actual forwarded-link identity collision. Full deployed lifecycle/process-restart UAT remains **UNVERIFIED**. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | 1984-test regression pack includes shipped-app adversarial vectors; 136-test PG pack executes cancellation and real-OIDC weak-factor/wrong-identity behavior. New malformed-claim and opaque-subject negatives pass after failing before repair. End-to-end provider/browser/signing coverage remains **UNVERIFIED**. |
| AC3: preserve internal HITL | Canonical durable-runs suite and internal-HITL external-boundary vector included in 1984-test passing regression pack; Hive invitation lifecycle 43 passed. No internal HITL production code changed. |
| AC4: exact SHA, CI/UAT | Starting SHA recorded above; implementation candidate SHA to be pinned after local commit. Hosted CI at repaired candidate and deployed email -> Entra/Google -> scoped UI -> policy-required signing -> real-PG UAT are **UNVERIFIED**; lane cannot push and no deployed provider/browser environment is supplied. |
| DOD: merged production path, executable tests, canonical authority | Focused local repair only; canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` and existing settlement authority are untouched. No new route, session, membership, scheduler, ledger or grant. Merge/deployment and whole-path certification are **UNVERIFIED**. |

Disposition: **BLOCKED** for issue certification, despite the completed claim-integrity repair. Do not flip `exit_ready`, cite expected failures as coverage, or repeat scanner-only repair rounds when the exact debt gate already passes. Next: authorized owner runs hosted CI and deployed/provider-test-environment whole-path certification at the pinned repaired candidate.

Progress: checked=1 issue; done=1 focused repair; skipped=0 issues; errors=0 unresolved repair errors; next=external certification evidence. Prior historical reports remain in git and are not treated as fresh verification.
