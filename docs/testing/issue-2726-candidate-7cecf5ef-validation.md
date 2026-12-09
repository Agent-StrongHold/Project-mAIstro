# Issue #2726 candidate validation

## Frozen scope

- Issue: #2726 only; supplied dispatch snapshot dated 2026-12-08.
- Candidate: `7cecf5ef12b7c9e910b39174a2fdec3195e0ac72`.
- Base: `1e8e74cefdccf5459adc4d85d4a4c2ec5a9ca664`.
- Existing implementation and certification tests are salvage, not disposable.
- Scope: the five acceptance criteria, existing certification tests in
  `packages/maistro-core/tests/fitness/` and
  `packages/maistro-server/tests/api/test_adoption_b8_certification.py`,
  their reachable adoption/referral production paths, related ADRs, and
  certification evidence in `docs/testing/`. No other issue implementation,
  quality ledger edits, GitHub mutation, or moving-base refresh.
- Initial worktree: clean; prior history already contains certification commits.
- Prior result reports BLOCKED on settlement idempotency, cancellation semantics,
  and readiness dependencies. These are hypotheses to reproduce, not proof.
- Strategy change from artifactless attempts: bounded candidate validation and a
  committed evidence report, rather than expanding into upstream ownership.
- Driver logs: the supplied job directory contains no `check-*.log` files.
  Validation must therefore be executed locally; no driver success is assumed.
- Role ambiguity: dispatch assigns implement/writer, so follow writer validation
  and commit instructions rather than the verifier-only no-edit instruction.

## Results

- `uv sync --locked --extra dev`: passed (465 resolved, 215 checked).
- `uv run pytest packages/maistro-core/tests/fitness packages/maistro-core/tests/adoption packages/maistro-core/tests/referral packages/maistro-core/tests/workspaces/referral_attribution -x -q`:
  **200 passed, 8 skipped, 5 xfailed**. PostgreSQL-backed attribution tests are
  skipped without a test DSN; this is not durable PostgreSQL acceptance evidence.
- Source inspection found the HTTP test manually creates billing history and
  calls the evaluator in test code, with a fake account provisioner. Therefore
  its passing result is component composition, not proof of a production
  billing-to-credit path. AC1's prior blanket PASS needs correction.
- `get_adoption_service` wires no conversion sink and the default provisioner
  is `None`; check actual wiring before claiming measured funnel completion.
- A search operand `scripts/check-graph-runtime-imports.py` was not found;
  skipped. No command will execute that nonexistent gate; use the existing
  commercial-purity fitness tests instead.

- Server baseline: `uv run pytest packages/maistro-server/tests/api/test_adoption_b8_certification.py packages/maistro-server/tests/api/test_adoption_api.py -x -q`:
  **18 passed**.
- Production-reference search in `packages/*/src` and
  `packages/hive-conductor/backend` finds no evaluator consumer beyond its
  definition/export, no provisioner deployment override, and no instantiated
  `LoggingConversionEventSink`. Thus this checkout does not prove ledger
  settlement or complete measured conversion.
- Focused repair selected: wire the existing `LoggingConversionEventSink` in
  `packages/maistro-server/src/maistro_server/api/adoption.py`; extend the
  existing HTTP certification module with privacy-safe reporting assertions.
  This closes a directly inspected B8 observability gap without creating a
  store, policy, scheduler, ledger adapter or execution authority. Trial-to-paid
  reporting and settlement remain explicitly unverified.
- ADRs inspected: Accepted ADR-081226-a66b (lifecycle), Accepted
  ADR-100826-c0e1 (billing identity), Proposed ADR-120826-5aba (economics).
  The proposed cancellation text is not authority to override the evaluator;
  record its disagreement, do not alter either policy in this lane.

## Executed regression and repair

- New HTTP reporting cases were run **before** production changes:
  `uv run pytest packages/maistro-server/tests/api/test_adoption_b8_certification.py -k emits_only_privacy_safe_conversion_facts -q --tb=short`
  -> **2 failed**, both with `facts == []`. This proves the missing production
  sink, rather than a guessed scanner finding.
- Wired the existing logging sink in the HTTP service factory. Re-running both
  server adoption modules with `-x -q` -> **20 passed**. The added two cases use
  the production sink and exact privacy allowlist, cover opt-in and opt-out,
  and ensure sequential decision replay produces no extra conversion fact.
- `uv run ruff check .` -> passed.
- `uv run ruff format --check .` -> passed (7811 files).
- `uv run pytest packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py packages/maistro-core/tests/fitness/test_m7_certification_readiness.py --runxfail -q --tb=short`
  -> **5 failed, 25 passed**. Reproduced all three duplicate-provisioning
  failures (8 calls; two worker accounts; two crash/retry accounts), the
  `terminated_before_month_completed` cancellation divergence, and the six
  readiness gaps. These failures are not hidden by the passing normal run.

## CI gates

- `uv run python scripts/check-suite-inventory.py` -> passed, all 21 suites;
  server suite count 875, including the `+2` inventory note.
- `uv run python scripts/check-contract-markers.py` -> passed (existing
  declared-kind debt remains ledgered; no ledger edited).
- `uv run python scripts/check-reachability.py` -> exit 0 (1584 modules,
  75 unreachable as already recorded by that gate).
- `uv run python scripts/check-test-duplicates.py` -> passed, zero duplicate
  content groups among 1962 gated test files.
- `uv run python scripts/check-merge-markers.py` -> passed.
- Initial server-only `uv run mypy packages/maistro-server/src` -> failed,
  161 errors / 31 files, predominantly `import-untyped` for workspace source
  packages not passed to mypy. This is not a successful typecheck. Re-run the
  documented workspace command rather than adding suppressions or markers.

- Documented workspace typecheck:
  `uv run mypy packages/maistro-core/src packages/maistro-server/src packages/maistro-turing/src packages/maistro-canvas/src packages/maistro-bootstrap/src packages/maistro-registry/src packages/maistro-ext-sdk/src`
  -> **passed, 1013 source files**. Explicit workspace roots resolve the
  server-only command's import discovery failure without suppressions.
- Final combined post-repair regression:
  `uv run pytest packages/maistro-core/tests/fitness packages/maistro-core/tests/adoption packages/maistro-core/tests/referral packages/maistro-core/tests/workspaces/referral_attribution packages/maistro-server/tests/api/test_adoption_b8_certification.py packages/maistro-server/tests/api/test_adoption_api.py -x -q`
  -> **220 passed, 8 skipped, 5 xfailed**. Includes both graph purity probes
  (AST and fresh-interpreter import closure) and their detector controls.
- Final `uv run ruff check .`, `uv run ruff format --check .`, and
  `git diff --check` -> passed.

## Acceptance mapping (after focused repair)

The initial candidate is the exact SHA above; post-repair evidence applies to
that candidate plus the source/test diff in the commit containing this report.
No later production changes were made after the final regression run.

| Criterion | Executed evidence | Acceptance boundary |
| --- | --- | --- |
| AC1: production E2E, no reward before a full paid month | Fitness tests cover offer, trial, paid activation, second before end and exact boundary; HTTP component test passes | **UNVERIFIED end to end.** `packages/maistro-server/tests/api/test_adoption_b8_certification.py:136-158` constructs provider history and calls the evaluator itself. Production-source search finds only evaluator definition/export, not a billing-to-credit consumer. The default provisioner (`packages/maistro-server/src/maistro_server/api/adoption.py:164-171`) is unwired and the test overrides it. No reward-ledger write was observed. |
| AC2: concurrent and replayed events have no duplicates | Billing reorder/replay and attribution concurrency pass. New HTTP sequential decision replay passes. `--runxfail` reproduces failures at `packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py:446,500,555` | **FAIL.** Eight provisioner calls for one acceptance; two accounts across workers sharing the canonical event adapter; two after provision-then-crash replay. Read/provision/save remains at `packages/maistro-core/src/maistro/adoption/service.py:361,482,389`. Logging repair does not fix duplicate events under concurrency. Reward-credit idempotency remains **UNVERIFIED**. |
| AC3: self-referral, refunds, chargebacks, early cancellation | Attribution authority refuses self-referral on in-memory/SQLite stores; both reversal types tested before/after vesting; cancellation divergence reproduced at fitness test `:901` | **PARTIAL.** Early termination refuses qualification today, while Proposed ADR-120826-5aba:171-173 says non-refunded cancellation still counts. Those may represent immediate termination vs cancel-at-period-end; owner reconciliation is needed, not an unauthorized policy rewrite. Actual invoice credit/debit reversal remains **UNVERIFIED**. |
| AC4: tenant opt-out respected | HTTP `off` returns 204/no promotion, 403 on acceptance, no provision; decline remains possible. New production-sink case emits only `trial_declined` | **PASS enforcement seam; UNVERIFIED tenant authority.** The mode is supplied in registration, not resolved from a tenant policy in this checkout (`packages/maistro-server/src/maistro_server/api/adoption.py:62-85`). |
| AC5: exact evidence/economics, no graph-runtime commercial dependency | Eligibility-only schema and discount-boundary cases pass; graph AST and fresh-interpreter import-closure tests pass. New HTTP reporting cases certify privacy allowlist on actual logging output | **PASS structural independence; UNVERIFIED realized cost.** Proposed policy is one settled referrer month with duration cap, net exposure = effective referrer price minus actual referred settled revenue. No settled referral credit, pricing calculation, exposure report or authoritative commercial-ledger integration was executed. Recording a policy formula is not measuring realized economics. |

## Scope limitations and handoff

- The scope's invitation -> resolution -> trial -> paid -> full-month rates
  cannot be reported from this checkout. `ConversionStage` currently contains
  only `offer_shown`, `trial_accepted`, `trial_declined`; the repair makes those
  stages observable through the production HTTP factory but creates neither a
  reporting authority nor missing milestone consumers.
- The readiness test's six textual gaps are diagnostic, not independently
  sufficient proof of absent behavior. The production-source call-site review
  and the explicit failing behavior tests supply the decisive evidence.
- No PostgreSQL services were started: eight PG attribution cases skipped.
  SQLite/in-memory results are not claimed as PG production certification.
- Deprecation warnings from pytest-asyncio/anyio/Starlette remain; they did not
  cause failures. No full-tree suite or deployed external billing was tested.
- Accepted lifecycle and billing identity ADRs are preserved. The repair only
  wires an existing event sink; it introduces no Goal store, scheduler, event
  authority, authorization path or alternate commercial ledger. No quality
  grant/ledger edits, discarded work, remote actions or issue closure.
- Prior artifactless attempts are addressed with a minimal independently
  regression-proven repair and a local commit, not another upstream rebuild.

**Verdict: BLOCKED for full #2726 acceptance.** Next: upstream provision/claim
idempotency and settlement wiring, cancellation-policy reconciliation, tenant
policy integration, then production-ledger E2E and realized-cost certification.
One assigned item checked; one bounded reporting repair completed; zero assigned
items skipped; the unresolved acceptance failures are explicitly recorded above.

