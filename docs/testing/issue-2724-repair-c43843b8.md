# Issue #2724 repair checkpoint (c43843b8)

## Frozen scope

- Assigned issue: #2724; existing PR snapshot: #2751 (evidence only).
- Worktree: `/home/dev/Git/wt/auto-2724-2724-certify-external-interaction-production`.
- Starting HEAD: `c31b616596df0918034fee462948aca24e438bfd`.
- Comparison base: `47fe63e702418cf271e00f80511f27ace619173c`.
- Process only the dispatch snapshot in job `c43843b864dd4657ae09fe1d76d3c299`; no GitHub refresh or mutations.
- Initial inspection: clean worktree; prior canonical-settlement, documentation reconciliation and parked-pause coverage repairs already committed. Preserve all existing work.
- Job directory contains no `check-*.log` files at initial inspection; driver-check claims cannot be independently read there.
- Prior attempts exhausted without artifacts. Strategy: inspect current evidence, run focused acceptance validation, then commit the smallest justified repair or durable blocker report rather than restart implementation.

## Scope interpretation

This is the assigned writer/repair role (local commit required), not the read-only verifier role. Candidate files are existing #2724 production/tests and certification evidence; choose edits only after actual validation. No identity-ledger amendment unless the required exact vulture gate reports evidence requiring one.

## Results

Dispatch issue body re-read: AC1 lifecycle/security + independent branches; AC2 adversarial vectors/cancellation; AC3 internal HITL regression; AC4 exact SHA + CI/UAT. DoD requires merged production path, real PG and shipped composition, no competing authority. Prior result and HEAD show the stale-prose and diff-coverage repairs already exist; repeating them would be cosmetic. Driver logs absent. No acceptance claim is inherited from prior rounds.

Investigate the documented missing HTTP → real-PG canonical-settlement regression as the smallest independently testable remaining gap. Provider UAT and the missing shipped OIDC principal consumer cannot be certified by injecting a test principal; preserve that distinction.

Architecture inspection: `ExternalCanonicalSettlement` projects the durable pause and calls `settle_interaction`; `main._compose_interaction_gateway` composes it with the PG invite store. Existing forwarding tests use only the in-memory store; existing HTTP tests compose no canonical continuation; existing composition tests only inspect types. A real-PG HTTP regression can therefore address a genuine untested boundary without changing authentication policy. The proposed asynchronous-interaction ADR was read in full (status Proposed, not accepted). The guessed canonical-spine ADR filename did not exist: not found; skipped; resolve via repository filenames before any further read.

Validated both exact git refs. Local Docker provides PostgreSQL 18.6, and uv imports asyncpg/httpx successfully. Plan: add a server-package real-PG regression over `_compose_interaction_gateway`, the shipped HTTP router, canonical `PgRunStore` + `PgGraphContinuationStore`, actual graph parking/recovery, and reconstructed pools; explicitly double only the external verifier. Test cancellation refusal as a separate case. Provision a new scratch database (never modify existing databases). Freeze implementation files to the new server test, its inventory note, CI PG producer selection only if necessary, and this validation report; reconcile certification prose only if the new evidence changes an existing claim.

Read accepted ADR-082826-d9f5 (canonical durable projection) and ADR-083026-6c72 (one canonical answer/cancel/timeout write) in full. The test uses those authorities only. Added +2 server nodes and inventory note; CI PG producer explicitly runs them with matching manifest source/suite entries. Initial collection passes (2 nodes). Fresh PostgreSQL 18 database `maistro_cert2724_c43843b8` migrated successfully through 077. Local `.env` had no DB_PASSWORD: resolved the existing container credential internally without logging it. First PG execution reached the successful HTTP view and independent branch assertions, then failed due to the test assuming a nonexistent invite-store `get` method; corrected the assertion to read committed `uses` and audit count directly from PG. This was a test-construction error, not a production defect.

Corrected HTTP/PG probe: **2 passed, 0 skipped**. Repository-wide `uv run ruff check .` and `uv run ruff format --check .` pass (8012 files). Required CI-exact vulture scan passes, **1196 reviewed identities = 1196 findings**, no ledger amendment necessary. First mutation-proof launcher failed before executing pytest (`maistro_server` is on pytest's configured pythonpath, not the plain uv Python import path); retry will supply the known server source path explicitly. This launcher failure is not acceptance evidence. Existing evidence JSON still says no HTTP/PG node exists; reconcile it with the executed probe, without promoting doubled-verifier evidence to provider certification.

Mutation proof executed: in-memory monkeypatch removing only `_compose_interaction_gateway`'s canonical continuation makes the `answer` parameter fail at the committed PG Run state (`PAUSED` instead of `QUEUED`), even though HTTP settlement returned 201. Expected pytest exit 1 observed; no tracked production file changed.

A broad server run with the *migration* `DATABASE_URL` incorrectly left enabled stopped at existing `test_main.py::TestCanvasAbilityWiring::test_the_lifespan_without_a_database_wires_nothing` after 512 passes (closed event-loop pool). This test explicitly expects no deployment database. Correct validation environment separates `MAISTRO_TEST_PG_DSN` (test DB) from `DATABASE_URL` (production startup configuration); re-run with the latter unset. No unrelated lifespan code will be edited.

## Executed validation (working tree over c31b616596)

- Fresh PG18.6 scratch DB `maistro_cert2724_c43843b8`, full `uv run alembic upgrade head`: revision **077**.
- `uv run pytest packages/maistro-server/tests -x -q --tb=short`, `MAISTRO_TEST_PG_DSN` + `MAISTRO_REQUIRE_PG_LEGS=1`, no deployment DATABASE_URL: **917 passed, 1 skipped** (includes both new HTTP/PG nodes). The earlier startup failure disappears with the correct test-only DSN environment.
- `uv run pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/interactions packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -x -q --tb=short`, same PG env: **1143 passed, 4 xfailed**, no skips. Includes internal HITL, parked-pause guards and real-PG restart/race/cancel/invite legs.
- `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q --tb=short`: **188 passed, 1 xfailed**. Existing xfail remains reference-store reconstruction, not production certification.
- `uv run python scripts/check-suite-inventory.py`: **21 suites match; 41230 distinct IDs; server 918 (+2), no duplicates**.
- `uv run python scripts/check-external-interaction-certification.py`: **exit 0, ADMISSIBLE 9/9, certified=False**, candidate is starting HEAD (uncommitted changes are not a SHA claim).
- `uv run python scripts/check-radon-baseline.py`: **124=124**, no new/regressed/stale blocks.
- `git diff --check`: clean.
- Re-derived production blocker by repository search: `oauth_login.py:632` has test callers only; `maistro_server/main.py:846-848` still composes `RefusingExternalPrincipalVerifier`. No provider bed or credentials are used by these tests.
- Inspected actual commit `74cd849000db8224b752dcbbabaaf03d074c65f4`: its body retains a negated issue-closing substring. This lane does not rewrite prior history; integration must avoid unintended auto-closure (no integration performed).

## Acceptance boundary

AC1/AC2 now have local shipped-router/canonical-PG continuation, independent branch, pool reconstruction, scanner GET and cancellation refusal evidence, plus existing adversarial/replay/race suites. This is not email -> Entra/Google -> signing -> scoped UI UAT or a full process restart. AC3's internal HITL regression passes in the executed core/certification suites. AC4 hosted CI at the new commit and deployed-provider UAT remain **UNVERIFIED**. DoD merged production path remains **UNVERIFIED** and production identity consumption remains absent. `exit_ready:false` and empty claims are preserved.

Certification JSON and vectors prose were reconciled only for the newly executed boundary; no suite was promoted into production certification. CI workflow contract validation initially failed exactly on the changed `coverage-postgres` job digest in `tests/test_ci_quality_split.py`; updated only that job's digest in `tests/fixtures/ci_quality_obligations.json` to match the reviewed additive invocation and source/suite manifest entries. No old test command, required environment flag, dependency, or gate was removed or weakened. That fixture is the only additional file beyond the frozen implementation list and evidence reconciliation. The PG producer already has `MAISTRO_REQUIRE_PG_LEGS: 1`.

Final pre-commit validation: `uv run pytest tests/test_ci_quality_split.py -x -q --tb=short` **96 passed**; the new PG producer invocation under `uv run coverage run --branch --source=packages/maistro-core/src/maistro,packages/maistro-server/src/maistro_server -m pytest packages/maistro-server/tests/api/test_pg_external_continuation_2724.py -v --tb=short` **2 passed**, no skips (coverage data isolated in `/tmp/2724-c43843b8-http-pg.coverage`); whole-tree ruff check/format and `git diff --check` pass.

## Changed files and disposition

- `packages/maistro-server/tests/api/test_pg_external_continuation_2724.py`: two real-PG HTTP continuation/cancellation parameters, no production changes.
- `.github/workflows/quality.yml`: additive PG execution plus matching manifest entry/source.
- `tests/fixtures/ci_quality_obligations.json`: exact digest of that reviewed additive producer change only.
- `docs/testing/inventory-notes/2724-a10-http-pg-continuation.md`: server +2 inventory declaration and evidence boundary.
- `tests/test_external_interaction_production_vectors_2724.py`: three prose-only blocked-vector explanations point to separate PG evidence without promoting provider certification.
- `docs/testing/issue-2724-certification-evidence.json`: reconcile the HTTP/PG evidence; preserve exit_ready false, null candidate, empty claims.
- `docs/testing/issue-2724-current-attempt.md`: concise round entry linking this report.
- This report: frozen scope, real command results, residual limitations.

Checkpoint: assigned issue checked=1, partial repair done=1, skipped=0; validation construction/environment errors=3 (missing password source, initial incorrect getter, broad startup environment) plus one mutation-launcher import failure, all recorded and corrected. Regression mutation intentionally fails; workflow digest failure corrected. No new issue or external item started.

## Committed handoff

Implementation commit: **`1faba3d274f030bc76fe0fd6191071e62b8ec40f`** (8 files, production code unchanged). Worktree was clean immediately after commit. Re-executed at that exact SHA:

- New real-PG HTTP probe: **2 passed, 0 skipped**.
- Certification preflight: **ADMISSIBLE 9/9, certified=False**, prints exact candidate `1faba3d274f030bc76fe0fd6191071e62b8ec40f`.
- Whole-tree `ruff check .` / `ruff format --check .`: clean (8012 files).

This final report-only commit records evidence at its implementation ancestor; it does not invent CI/UAT evidence at either SHA. **NEEDS-REPAIR** for full issue acceptance: production still composes the refusing principal verifier, and deployed email/provider/signing/UI UAT and hosted CI at the repair are unverified. No push, PR mutation, merge, issue closure, grant or identity-ledger edit was performed. Preserve the prior commit-message closure hazard as an integration precondition. Next work is explicit production identity integration and deployed certification, not another no-artifact validation loop.
