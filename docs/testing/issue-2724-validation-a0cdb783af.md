# Issue #2724 — bounded repair validation at a0cdb783af

## Frozen scope and starting evidence

- One assigned item: #2724; branch `auto-2724-2724-certify-external-interaction-production`; starting HEAD `a0cdb783afaadb426af2c51c0d7430735c25237b`; supplied base `d1564fe1e275096b32e45b025d86ffc549932d8f`.
- Starting `git log --oneline -20`, `git diff --stat`, and `git status --short` show preserved implementation/merge history and a clean tree. No salvage patch is needed for an empty diff.
- Snapshot: supplied `dispatch-context.json`, original issue body with four acceptance criteria, existing certification script/ledger, relevant accepted ADRs, adjacent certification tests, and CI-exact vulture check. No GitHub queries or mutations.
- Job `/home/dev/maistro/jobs/e558c67fbe494c6ebfd910098bcdd195` contains no `check-*.log`; driver verification is unavailable, not a pass.
- Read supplied prior result `/home/dev/maistro/jobs/1e06cc31788c4120ada53b8041e618dd/result.json`: verdict BLOCKED, checks empty; its earlier validation claims were not treated as fresh evidence. Prior attempts exhausted local validation without deployed evidence. This round will check the actual certification boundary and focused tests, not repeat the full battery or manufacture owner artifacts. Role ambiguity resolved as writer: focused validation and a local documentation commit, no speculative production repair.

## Results

- Both pinned commits resolve; `git merge-base --is-ancestor d1564fe1e275096b32e45b025d86ffc549932d8f HEAD` exits 0. No develop-sync conflict exists.
- Current ledger (`issue-2724-certification-evidence.json:6-7,46`) records `exit_ready: false`, `candidate_sha: null`, `claims: {}`. This is an explicit non-claim, not certification.
- `quality.yml:2601` runs the default certification check, which deliberately permits an honest non-claim; `--gate` is required to establish certification.

- Read accepted ADRs 081426-1f7c (Attempt runtime mechanics only), 082826-d9f5 (canonical Run store authority), and 090726-9a4e (crypto-bound exact-effect approvals). ADR-120826-b7f4 is Proposed, not accepted authority. OIDC MFA alone is not policy-required approval signing.
- Inspected `canonical_settlement.py`: forwards to `settle_interaction` / canonical durable settlement; governed approval/fence paths are refused rather than bypassed. Read adjacent HTTP/PG and real-OIDC tests: loopback issuer and pool reconstruction do not prove delivered email, deployed provider/UI, or signature ceremony.

- CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1196 reviewed = 1196 findings, unclassified 0. No dead-code repair or ledger amendment is justified.
- `uv run python scripts/check-external-interaction-certification.py --gate`: exit 1, `Verdict: **ADMISSIBLE** (admissible=True, certified=False)`, 9/9 prerequisite surfaces. This independently reproduces the certification blocker at the exact starting SHA.
- `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q`: 188 passed, 1 xfailed. The xfail is not certification evidence. Warnings are pytest/AnyIO/Starlette deprecations.

- Validated running issue-owned `maistro-2724-fe241628-pg` by Docker inspect, loopback-only published port, direct asyncpg query: PostgreSQL 18.6, alembic 077. No shared stack database, service restart, migration, or schema reset. Credentials passed only in subprocess environment and not recorded.
- With `MAISTRO_REQUIRE_PG_LEGS=1` and the inspected container DSN, `uv run pytest packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_process_restart_2724.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q -rs`: **50 passed, 0 skipped**. Covers real loopback OIDC/JWKS, durable HTTP answer/cancel, independent branch progress, SIGKILL/new-process continuation, gateway/startup composition. This remains local provider-test evidence, not deployed Entra/Google or email/UI/signing UAT.

- Required-PG core selection: `uv run pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q -rs`: **97 passed, 0 skipped**, same inspected DSN and `MAISTRO_REQUIRE_PG_LEGS=1`.
- `uv run pytest packages/hive-conductor/backend/tests -k hitl -x -q`: **90 passed**, 5459 deselected. Together with the internal-door vector and fail-closed human-verdict tests, this is fresh scoped AC3 regression evidence.
- `uv run ruff check .`: exit 0; `uv run ruff format --check .`: exit 0, 8064 files formatted; `uv run python scripts/check-suite-inventory.py`: exit 0, 21 suites match, no duplicate evidence. `git diff --check`: exit 0. No tests added/removed, so no inventory delta note is required.

## Acceptance disposition

| Criterion | Fresh executed evidence | Limit |
| --- | --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | 188-pass vector/certification pack; 50-pass server pack with real PG and actual SIGKILL; 97-pass core pack with PG replicas/invite durability | Local behavior proven at starting SHA; deployed lifecycle UNVERIFIED |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | Vector pack plus real OIDC/JWKS tests, durable HTTP cancellation, core settlement races | Local behavior proven; deployed Entra/Google and policy-required signature ceremony UNVERIFIED |
| AC3: internal HITL preserved | 90 backend HITL tests, fail-closed core human verdict tests, shipped-app internal-door vector all pass | Scoped regression evidence, not full-system certification |
| AC4: exact SHA and CI/UAT | Exact local tested SHA published above; strict gate exit 1 | Hosted CI at this candidate and deployed email → Entra/Google → scoped UI → required signing → canonical continuation positive/negative UAT UNVERIFIED |
| DOD: merged production path, executable tests, canonical authority | Existing adapter inspected and local positive/negative packs executed; no production changes this round | Whole-path certification not established; no closure claim |

## Handoff

BLOCKED on certification artifacts, not a reproduced vulture defect. Leave `exit_ready: false`, null candidate, and empty claims unchanged. Release owner must provide whole-path UAT for both providers (including email delivery, scoped UI, policy-required exact-effect signing and adversarial refusals) and hosted CI at an exact candidate SHA. Populate the existing ledger only from those artifacts, then require strict `--gate` exit 0. Do not change gates or bank speculative debt. Checked=1, done=0 certified, skipped=0, errors=0 unexpected; next=owner evidence.
