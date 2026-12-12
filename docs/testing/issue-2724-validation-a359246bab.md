# Issue #2724 verification round at `a359246bab366c60679cb79c349f4081218a7555`

## Frozen scope

- One assigned item: issue #2724 (verifier+writer round). No product code was
  changed in this round; the round's only tree change is this record,
  `ATTEMPT-RETRO.md`, and the develop-sync merge commit `a359246bab` (which
  resolves the recurring `ATTEMPT-RETRO.md` cross-lane conflict by writing back
  this lane's committed retro and lands sibling-lane planning docs only — zero
  product-code delta from the develop base `f53fbc96120b`).
- The supplied job directory again contained **no `check-*.log` files** (only
  `dispatch-context.json`, `events.jsonl`, `manifest.json`, `prompt.txt`,
  `state.json`), so no driver-run deterministic checks existed to inspect.
  Every check below was executed locally at this head. Prior attempt claims
  were reproduced from scratch, not trusted.
- Product code at this head is identical to the validated implementation
  candidate `93d4985fad5f950d40346afd5857c87e28e1504f`; the diff since that SHA
  is docs-only (`docs/planning/epic-{20,552}-slices.{md,json}`, retro files).

## Executed evidence (all at `a359246bab`)

- `uv run ruff check .` — All checks passed.
- `uv run ruff format --check .` — 8030 files already formatted.
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` — 1196 reviewed identities /
  1196 findings, unclassified=0, never_allowlist=0. No ledger amendment made.
- `uv run mypy packages/maistro-core/src packages/maistro-server/src
  packages/maistro-turing/src packages/maistro-canvas/src
  packages/maistro-bootstrap/src packages/maistro-registry/src
  packages/maistro-ext-sdk/src` — Success: no issues found in 1038 source files.
- Fresh `pgvector/pgvector:pg18` container `maistro-2724-1c7016b9-pg` on
  loopback 55571; `DATABASE_URL=…asyncpg… uv run alembic upgrade head` migrated
  empty → 077 (83 steps; head migration is the A10 external-interaction schema).
- Lifecycle pack `MAISTRO_TEST_PG_DSN=… MAISTRO_TEST_DATABASE_URL=…
  MAISTRO_REQUIRE_PG_LEGS=1 uv run pytest packages/maistro-core/tests/interactions
  packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py
  packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py
  packages/maistro-server/tests/api/test_pg_external_continuation_2724.py
  packages/maistro-server/tests/api/test_external_oidc_door_2724.py -x -q` —
  **136 passed, 0 skipped** with real RSA/JWKS over loopback HTTP and real PG.
- Focused OIDC suites without PG env: 37 passed, 1 skipped (PG leg).
- `uv run pytest tests/test_external_interaction_certification.py -q` — 154 passed.
- Broad regression `uv run pytest packages/maistro-core/tests/graph/durable_runs
  packages/maistro-server/tests/api tests/test_external_interaction_certification.py
  tests/test_external_interaction_production_vectors_2724.py -q` —
  **1984 passed, 93 skipped, 5 xfailed** (PG legs separately executed above).
- `uv run pytest packages/hive-conductor/backend/tests/
  test_interaction_invitation_lifecycle.py -x -q` — **43 passed** (internal HITL).
- `uv run python scripts/check-suite-inventory.py` — ok: 21 suite(s) match the
  recorded inventory (develop merge added no tests; no inventory note needed).
- `uv run python scripts/check-external-interaction-certification.py` (default) —
  exit 0: **ADMISSIBLE at a359246bab…, landed=9/9, missing=none**; every AC is
  EXECUTABLE. `--gate` — exit **1** with the same verdict: the report is
  ADMISSIBLE, not CERTIFIED, by design until real certification evidence lands.
- `docs/testing/issue-2724-certification-evidence.json` still honestly records
  `exit_ready: false`, `candidate_sha: null`, 5 `waiting_on` rows.
- Source spot-check of the claim-integrity fix:
  `packages/maistro-core/src/maistro/interactions/oidc.py:336-342` returns the
  raw signed `sub` (no normalization; whitespace-distinct subjects stay
  distinct), and `:352` requires `claims.get("email_verified") is True` —
  non-boolean/string `"false"` claims can never become verified metadata.
  Backing regressions: `docs/testing/inventory-notes/2724-a10-oidc-claim-integrity.md`.

## Acceptance disposition (unchanged, now reproduced at this head)

| Criterion | Evidence and limits |
| --- | --- |
| AC1 no account / independent branches / restart-replay-race / revoked-forwarded links | 136/0 real-PG-OIDC-HTTP pack covers canonical continuation, independent branch progression, fresh-pool reconstruction, cross-replica races and invite refusal; signed-subject collision regressions pass. Deployed process-restart/lifecycle UAT **UNVERIFIED**. |
| AC2 cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Vectors present in `tests/test_external_interaction_production_vectors_2724.py` (grep: cross-tenant, weak_factor, payload ×23, wrong_identity, scanner_get, malicious, cancel) and executed in the 1984-test pack; real-OIDC weak-factor/wrong-identity legs in the 136/0 pack. Provider/browser UAT **UNVERIFIED**. |
| AC3 internal HITL preserved | Canonical durable-runs + server API pack green (1984 passed); Hive invitation lifecycle 43 passed; no internal HITL production code changed. |
| AC4 exact SHA, CI/UAT | Candidate implementation SHA `93d4985fad…` recorded; this round's head `a359246bab…`. Hosted CI at the candidate and deployed email → Entra/Google → scoped UI → policy-required signing → real-PG UAT remain **UNVERIFIED** — the lane cannot push and no deployed provider environment exists here. |
| DOD merged production path, executable tests, canonical authority | Composition preflight ADMISSIBLE 9/9; canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` and settlement authority untouched; executable positive/negative tests land with the branch. Merge/deployment **UNVERIFIED**. |

Disposition: local implementation and every locally executable check are
verified green at `a359246bab…`; the strict gate stays exit 1 (ADMISSIBLE, not
CERTIFIED) because hosted CI and deployed/provider-test-environment whole-path
certification can only be produced by the authorized owner at this pinned SHA.

Progress: checked=1 issue; done=1 verification round; skipped=0; errors=0;
next=owner-executed hosted CI + deployed UAT at the pinned candidate.

## Independent follow-up at `cf1cf20b03a3dbf4d75efb3de13b2f516e48f22f`

Job `c119ea404b3a4319ad9c4aa50b79b76f`, assigned issue #2724 only. Starting
worktree clean; existing repairs preserved. This follow-up changes only this
record and `ATTEMPT-RETRO.md`. No implementation, test, grant, quality ledger,
or certification claim was changed. The job directory contained no
`check-*.log` files; the checks below were executed here, not inherited from
previous verification. Local logs use prefix `/tmp/2724-c119-`.

### Executed commands and outcomes

- `uv run ruff check .`: exit 0, all checks passed (`ruff.log`).
- `uv run ruff format --check .`: exit 0, 8031 files formatted (`format.log`).
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1196 reviewed
  identities / 1196 findings, unclassified=0 (`vulture.log`). The requested
  exact-debt-ledger repair has no current violation to address; no amendment.
- Fresh isolated `pgvector/pgvector:pg18` container
  `maistro-2724-c119ea40-pg`, loopback port 55543; `DATABASE_URL` set to that
  scratch database, `uv run alembic upgrade head`: exit 0, empty to revision
  077 (`migration.log`). Stopped only this container afterwards; data retained.
- With scratch `MAISTRO_TEST_PG_DSN`, `MAISTRO_TEST_DATABASE_URL` and
  `MAISTRO_REQUIRE_PG_LEGS=1`, `uv run pytest` followed by the paths below and
  `-x -q`: **136 passed, 0 skipped**, exit 0 (`pg-pack.log`):
  - `packages/maistro-core/tests/interactions`
  - `packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`
  - `packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py`
  - `packages/maistro-server/tests/api/test_pg_external_continuation_2724.py`
  - `packages/maistro-server/tests/api/test_external_oidc_door_2724.py`
- Without PG environment, `uv run pytest` followed by the paths below and
  `-x -q`: **1984 passed, 93 skipped, 5 xfailed**, exit 0 (`regression.log`):
  - `packages/maistro-core/tests/graph/durable_runs`
  - `packages/maistro-server/tests/api`
  - `tests/test_external_interaction_certification.py`
  - `tests/test_external_interaction_production_vectors_2724.py`
  Skips/xfails are not certification evidence; required PG legs ran separately.
- `uv run pytest` followed by the paths below and `-x -q`: **137 passed**,
  exit 0 (`hitl-assurance.log`):
  - `packages/hive-conductor/backend/tests/test_interaction_invitation_lifecycle.py`
  - `packages/hive-conductor/backend/tests/test_hitl_door.py`
  - `packages/maistro-core/tests/capabilities/test_interaction_assurance_policy.py`
- `uv run python scripts/check-suite-inventory.py`: exit 0, 21 suites match,
  41268 unique identities, zero duplicate evidence (`inventory.log`). No test
  additions/removals, so no new inventory delta note is needed.
- `uv run python scripts/check-external-interaction-certification.py`: exit 0,
  **ADMISSIBLE**, landed=9/9 (`preflight.log`). Same command with `--gate`:
  **exit 1**, `certified=False` (`certification.log`). This is a refusal to
  certify, not a failing Vulture ledger or an implementation regression.

### Acceptance and authority review

| Requirement | Fresh evidence and remaining limit |
| --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | 136-test real-PG/JWKS/HTTP pack plus regression vectors pass. Pool reconstruction is **not** a full process restart. Deployed lifecycle **UNVERIFIED**. |
| AC2: cross-tenant, weak factor, changed payload, wrong identity, scanner GET, malicious input, cancellation | Executed vectors, real-OIDC and PG cancellation packs pass. Weak-factor test manually composes the floor (`test_external_oidc_door_2724.py:314-321`); it does not prove deployed policy/signing composition. Complete browser/provider/signing lifecycle **UNVERIFIED**. |
| AC3: internal HITL regression | Durable-runs/server regression passes; HITL door, invitation and assurance pack 137 passed. |
| AC4: exact SHA and CI/UAT evidence | Tested SHA above and commands published here. Hosted CI and full deployed/provider-test-environment UAT at that SHA **UNVERIFIED**. Frozen dispatch linked PR head differs from this candidate; no GitHub mutation or re-enumeration performed. |
| DOD: merged production path, positive/negative tests, canonical authority | Positive/negative local packs pass; merge/deployment and complete production-path certification **UNVERIFIED**. |

Reachability inspected, not inferred from preflight: server startup composes the
verifier at `main.py:722-740,858-868`; the settlement adapter calls canonical
`settle_interaction` (`canonical_settlement.py:121`) before gateway audit write
(`gateway.py:250-252`). The real-OIDC test uses a router test app
(`test_external_oidc_door_2724.py:183`) and manually binds the verifier at
`:471-473`; it neither exercises email delivery nor demonstrates scoped browser
UI, exact-payload signing, or a whole-process restart. No claim that only AC4
paperwork remains is justified: the **whole lifecycle scope** still needs UAT.

Accepted ADR-077 does not permit replacing opaque browser sessions with JWTs;
OIDC identity verification is a separate concern, explicitly outside its scope.
Accepted ADR-090726-9a4e requires exact-payload presence/approval evidence where
policy demands it; an ID-token signature or `amr=mfa` is not that evidence.
Proposed ADR-120826-b7f4 provides contract context, not overriding authority.
The existing canonical execution and approval authorities remain unchanged.

Disposition: **BLOCKED**, not a speculative repair. Owner must supply hosted CI
and a whole-path deployed/provider-test-environment run at a pinned candidate:
email delivery, both provider flows, scoped UI, policy-required exact-payload
signing, real process restart, and real-PG graph continuation with negative
vectors. Preserve `exit_ready: false`, `candidate_sha: null`, and empty claims
until executed evidence supports them. Existing URL-token carriage and retention
divergences remain recorded, not certified by these passing local tests.

Progress: checked=1 issue, done=1 local validation, skipped=0 issues, errors=0
unexpected validation failures; next=owner-supplied whole-path certification.

## Follow-up certification gate at `2be46a974ed9d1558864511671e18f4448cfe632`

The assigned job directory contains no `check-*.log` files. Re-ran the
repository certification checks at the exact assigned head:

- `uv run python scripts/check-external-interaction-certification.py` — exit 0,
  ADMISSIBLE, landed=9/9, missing=none. Its output explicitly limits evidence to
  source/composition preflight, not deployed-system, real-PostgreSQL or live-
  provider certification.
- `uv run python scripts/check-external-interaction-certification.py --gate` —
  exit 1, ADMISSIBLE but `certified=False`. This is the deliberate refusal to
  certify without evidence, not a newly discovered code defect.
- `docs/testing/issue-2724-certification-evidence.json` remains fail-closed:
  `exit_ready: false`, `candidate_sha: null`, `claims: {}`. Preserved unchanged.

Acceptance remains bounded by the reproduced prior local packs documented above:
AC1/AC2 have local real-PG/OIDC/vector evidence but no complete deployed email,
provider, browser, signing and process-restart lifecycle; AC3 local regression
is green; AC4 hosted CI and deployed UAT are unverified; DOD merge/production
certification is unverified. Read accepted ADR-077 and ADR-090726-9a4e: sessions
remain opaque/server-side and required approval is bound to exact payload; OIDC
identity proof and `amr=mfa` do not substitute for presence/signing evidence.
No implementation repair or test change is justified by current evidence.

## Independent re-verification at `02d719976b96731377f274a6b8f278f7633a1990`

Verifier+writer round, job `f1a23a73571240dbb6785e0524a00769`, issue #2724
only. The assigned job directory again contained **no `check-*.log` files**
(only `dispatch-context-receipt.json`, `dispatch-context.json`, `events.jsonl`,
`manifest.json`, `prompt.txt`, `state.json`) — the driver claim that
"deterministic checks were executed" is false for the third consecutive round;
nothing below is inherited. `git diff cf1cf20b03..02d719976b` is docs-only
(this record and `ATTEMPT-RETRO.md`), so product code is byte-identical to the
validated candidate `93d4985fad`; the checks re-execute the battery at the
exact assigned head rather than trusting ancestry:

- `uv run ruff check .` — All checks passed; `ruff format --check .` — 8031
  files already formatted.
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` — exit 0, base
  `f53fbc96120b`, candidate `02d719976b96`, **1196 reviewed identities = 1196
  findings**; no unbanked identity, no ledger amendment made or needed.
- `uv run python scripts/check-external-interaction-certification.py` — exit 0,
  **ADMISSIBLE at 02d719976b…, landed=9/9 missing=none**, every AC EXECUTABLE;
  its own output restates the limit: composition-and-source preflight, not a
  deployed-system, real-PostgreSQL or live-provider certification run. Same
  command with `--gate` — **exit 1**, the deliberate fail-closed refusal while
  no certification evidence exists.
- Fresh `pgvector/pgvector:pg18` container `maistro-2724-02d7199-pg` on
  loopback 55561 (stopped after the run); `DATABASE_URL=…asyncpg…55561…
  uv run alembic upgrade head` migrated empty → **077** (head migration is the
  A10 external-interaction schema).
- `MAISTRO_TEST_PG_DSN` / `MAISTRO_TEST_DATABASE_URL` / `MAISTRO_REQUIRE_PG_LEGS=1
  uv run pytest packages/maistro-core/tests/interactions
  packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py
  packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py
  packages/maistro-server/tests/api/test_pg_external_continuation_2724.py
  packages/maistro-server/tests/api/test_external_oidc_door_2724.py -x -q` —
  **136 passed, 0 skipped** in 61s: the shipped OIDC consumer over real loopback
  JWKS HTTP, durable PG invite store, canonical settlement continuation across
  pool reconstruction, cross-replica races, revocation and cancellation refusals.
- `uv run pytest tests/test_external_interaction_certification.py
  tests/test_external_interaction_production_vectors_2724.py -q` — **188 passed,
  1 xfailed** (the vectors file's documented strict xfail).
- Internal HITL regression (AC3): `uv run pytest
  packages/hive-conductor/backend/tests/test_interaction_invitation_lifecycle.py
  packages/hive-conductor/backend/tests/test_hitl_door.py
  packages/maistro-core/tests/capabilities/test_interaction_assurance_policy.py
  -x -q` — **137 passed**.
- `uv run python scripts/check-suite-inventory.py` — ok: **21 suites match** the
  recorded inventory; no test was added or removed this round, so no inventory
  delta note is required.
- `docs/testing/issue-2724-certification-evidence.json` re-read, unchanged and
  fail-closed: `exit_ready: false`, `candidate_sha: null`, `claims: {}`.

Every locally executable check is green at the assigned head, reproducing the
`a359246bab`/`cf1cf20b03` rounds exactly. The blocking evidence remains
external to this lane: hosted CI at a pinned candidate SHA and a whole-path
deployed/provider-test-environment certification run (email delivery, Entra and
Google flows, scoped browser UI, policy-required exact-payload signing, real
process restart, real-PG graph continuation, negative vectors). The lane may not
push and has no deployed provider test bed, so no in-leaf action can produce
that evidence; the fail-closed ledger is preserved and no speculative repair is
made. Owner next step unchanged: run hosted CI and the deployed whole-path UAT
at an exact pinned candidate SHA, then flip `exit_ready` / pin `candidate_sha`
with claims the gate verifies.

## Focused repair verification at `b1a1d54824541e985fffdb0b5a9c566013d8d2c9`

Job `17329dae07914541b6399184c473be8c`; frozen scope: #2724 only, assigned
branch/worktree. Starting tree was clean. The supplied base
`7375160644a66d5c269c60251504119f13f06aef` resolves locally; the Vulture gate
reports its merge-base as `f53fbc96120b`. No conflict was present and no merge,
GitHub mutation, implementation rewrite, grant or ledger edit was performed.
The diff from implementation commit `93d4985fad` to this tested HEAD contains
only documentation. Existing fixes are preserved, not replaced.

The assigned job directory contains no `check-*.log` files. Driver results
therefore cannot be inspected; this does not establish whether checks ran
elsewhere. The results below were executed independently, with logs under
`/tmp/2724-17329-*.log` (local artifacts, not hosted CI evidence).

### Commands executed

- `uv run ruff check .`: exit 0; `uv run ruff format --check .`: exit 0,
  8031 files already formatted (`ruff.log`, `format.log`).
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'`: exit 0, **1196 reviewed
  identities / 1196 findings**, unclassified=0, never_allowlist=0
  (`vulture.log`). No unbanked identity exists to justify the requested
  exact-debt-ledger amendment.
- Fresh isolated `pgvector/pgvector:pg18` container `maistro-2724-17329-pg`,
  loopback port 55544; scratch `DATABASE_URL` with asyncpg driver,
  `uv run alembic upgrade head`: exit 0, empty database to **077**
  (`migration.log`). Only this attempt's container was stopped afterwards;
  its data was retained.
- With scratch `MAISTRO_TEST_PG_DSN`, `MAISTRO_TEST_DATABASE_URL`, and
  `MAISTRO_REQUIRE_PG_LEGS=1`, `uv run pytest` plus the following paths and
  `-x -q`: exit 0, **136 passed, no skips** (`pg-pack.log`):
  - `packages/maistro-core/tests/interactions`
  - `packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`
  - `packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py`
  - `packages/maistro-server/tests/api/test_pg_external_continuation_2724.py`
  - `packages/maistro-server/tests/api/test_external_oidc_door_2724.py`
- `uv run pytest tests/test_external_interaction_certification.py
  tests/test_external_interaction_production_vectors_2724.py -x -q`: exit 0,
  **188 passed, 1 xfailed** (`vectors.log`). The xfail is the explicit
  in-memory reconstruction limitation, not passing production evidence.
- `uv run pytest` plus the following paths and `-x -q`: exit 0,
  **137 passed** (`hitl.log`):
  - `packages/hive-conductor/backend/tests/test_interaction_invitation_lifecycle.py`
  - `packages/hive-conductor/backend/tests/test_hitl_door.py`
  - `packages/maistro-core/tests/capabilities/test_interaction_assurance_policy.py`
- `uv run python scripts/check-suite-inventory.py`: exit 0; 21 suites match,
  41268 unique identities (`inventory.log`). No tests changed; no new inventory
  delta note is needed.
- `uv run python scripts/check-external-interaction-certification.py`: exit 0,
  ADMISSIBLE, 9/9 surfaces landed (`preflight.log`). With `--gate`: **exit 1**,
  `Verdict: **ADMISSIBLE** (admissible=True, certified=False)` (`gate.log`).
  This is a fail-closed certification refusal, not reproduced Vulture debt.

### Acceptance evidence and limits

| Requirement | Executed evidence at the exact SHA above; remaining limit |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | 136-test PG/OIDC pack plus vectors pass: canonical recovery, independent three-hop branch, cross-replica serialization and invite refusal. Pool reconstruction is not a whole-process restart. Complete deployed email/provider/UI lifecycle **UNVERIFIED**. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | Vectors and real-PG/OIDC legs pass. Scanner tests assert unchanged invite state and a subsequent successful POST, not just a denial. Wrong-subject OIDC tokens fail while the legitimate token still works. The payload-change vector proves retargeting refusal, **not** exact-payload signature binding. Deployed browser/provider/signing lifecycle **UNVERIFIED**. |
| AC3: internal HITL regression | 137-test internal HITL/invitation/assurance pack passed; no production code changed this round. |
| AC4: publish exact SHA and CI/UAT | Exact tested SHA and commands recorded here. Hosted CI and whole-path deployed/provider-test-environment UAT at that candidate **UNVERIFIED**. |
| DOD: merged production path, executable positive/negative tests, canonical authority | Positive/negative local packs pass. Startup binds the shipped verifier and gateway (`main.py:858-868`); gateway forwards before audit (`gateway.py:251-252`), through canonical `settle_interaction` (`canonical_settlement.py:121`). No competing authority added. Merge and complete production certification **UNVERIFIED**. |

Accepted ADR-077, ADR-083026-6c72 and ADR-090726-9a4e were read directly.
Opaque sessions, canonical serialized answer/timeout/cancel and policy-required
exact-payload approval remain authoritative. An OIDC signature or `amr=mfa`
does not prove exact-payload approval. Test verifier/floor injection
(`test_external_oidc_door_2724.py:314-321`) and a router-only test app (`:183`)
do not establish deployed policy composition or complete browser UAT.

Disposition: **BLOCKED**. No concrete implementation or ledger failure was
reproduced, so no speculative repair or certification claim was made.
`issue-2724-certification-evidence.json` remains unchanged (`exit_ready: false`,
`candidate_sha: null`, `claims: {}`). Next: an authorized owner must run and
publish whole-path evidence at an exact pinned candidate: email delivery,
Entra and Google, scoped UI, policy-required exact-payload signing, real process
restart, canonical PG continuation and negative vectors, plus hosted CI. Any
failures found there require repair and revalidation before claims change.
Repeated local-only rechecks cannot establish these missing acceptance facts.

Progress: checked=1 issue, done=1 focused validation round, skipped=0 issues,
errors=0 unexpected validation failures; next=owner-provided CI/UAT evidence.

## Independent verification round at `571e491ccac704ce517ee16d7360323d1f12618b`

Job `c1d842aab5b44fe18497839e2fb8c2d5`, assigned issue #2724 only, verifier+writer
role. Starting head was the clean `d21dac3329`; `origin/develop` had advanced one
docs-only commit (`7375160644a`, epic #878 slice plans), so it was merged as
`571e491cca` (ATTEMPT-RETRO.md cross-lane conflict resolved by writing back this
lane's committed retro). Product diff `93d4985fad..571e491cca` over `packages/`,
`alembic/`, `scripts/`, `.github/` and all tests is **empty** — byte-identical to
the validated implementation candidate. The assigned job directory again
contained **no `check-*.log` files** (fourth consecutive round); every check below
was executed locally at this head, not inherited. Local logs: `/tmp/2724-c1d8/`.

### Executed commands and outcomes

- `git fetch origin` + `git rev-list --count origin/develop ^HEAD` — 1; merged as
  above; `git status` clean afterwards.
- `uv run ruff check .` — exit 0, all checks passed.
- `uv run ruff format --check .` — exit 0, 8032 files already formatted.
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence
  60 --exclude '*/third_party/*'` — exit 0; 1196 reviewed identities = 1196
  findings, unclassified=0. No unbanked identity; no ledger amendment made.
- `uv run mypy packages/maistro-core/src … packages/maistro-ext-sdk/src` — exit 0,
  no issues in 1038 source files.
- `uv run python scripts/check-suite-inventory.py` — exit 0; 21 suites match.
- `uv run python scripts/check-backlog-consistency.py` — exit 0.
- Fresh `pgvector/pgvector:pg18` container `maistro-2724-c1d8-pg` on loopback
  55561; `uv run alembic upgrade head` — exit 0, empty → `077` (A10 schema).
- Real-PG pack `MAISTRO_REQUIRE_PG_LEGS=1 uv run pytest
  packages/maistro-core/tests/interactions
  packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py
  packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py
  packages/maistro-server/tests/api/test_pg_external_continuation_2724.py
  packages/maistro-server/tests/api/test_external_oidc_door_2724.py -x -q` —
  **136 passed, 0 skipped** in 43.6s.
- `uv run pytest tests/test_external_interaction_certification.py
  tests/test_external_interaction_production_vectors_2724.py -q` — **188 passed,
  1 xfailed** in 35.5s.
- `uv run pytest packages/hive-conductor/backend/tests/
  test_interaction_invitation_lifecycle.py -x -q` — **43 passed** (internal HITL).
- `uv run python scripts/check-external-interaction-certification.py` — exit 0,
  ADMISSIBLE at `571e491cca…`, landed=9/9, missing=none. `--gate` — **exit 1**:
  `Verdict: **ADMISSIBLE** (admissible=True, certified=False)`. Fail-closed by
  design; not a gate regression and not vulture debt.
- Claim-integrity seam re-read at this head: `oidc.py::_subject` returns the raw
  signed `sub` (no normalization) and `_email_policy` requires
  `claims.get("email_verified") is True` — string/numeric `"false"` can never
  become verified-contact evidence.

### Acceptance disposition at this head (unchanged limits, re-executed)

| Criterion | Evidence and limit |
| --- | --- |
| AC1 no account / independent branches / restart-replay-race / revoked-forwarded links | 136/0 real-PG-OIDC-HTTP pack green at this head. Deployed provider/browser lifecycle and real process restart **UNVERIFIED** (owner environment). |
| AC2 cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Vectors present and executed in the 188-test pack (named tests for each). Exact-payload signature binding and deployed UAT **UNVERIFIED** (owner environment). |
| AC3 internal HITL preserved | 43-test invitation lifecycle pack green; durable-admission pin included in the certification pack. |
| AC4 exact SHA and CI/UAT evidence | Exact SHAs published here (`93d4985fad` candidate, `571e491cca` head). Hosted CI at the candidate and whole-path deployed UAT **UNVERIFIED** — this lane cannot push or deploy. |
| DOD merged production path, executable tests, canonical authority | Composition preflight ADMISSIBLE 9/9; canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` untouched; executable positive/negative tests land with the branch. Merge/deployment certification **UNVERIFIED**. |

Disposition: **BLOCKED**, unchanged. No concrete implementation, test or ledger
failure was reproduced at this head, so no repair was warranted (speculative or
cosmetic changes are prohibited). `issue-2724-certification-evidence.json`
remains honestly fail-closed (`exit_ready: false`, `candidate_sha: null`). Four
consecutive verification rounds now reproduce the identical result; the missing
acceptance facts (hosted CI run + whole-path deployed/provider-test-environment
certification at a pinned candidate) can only be produced by the authorized
owner.

Progress: checked=1 issue, done=1 verification round (+1 develop docs sync
merge), skipped=0, errors=0 unexpected validation failures; next=owner-provided
hosted CI + deployed UAT evidence at the pinned candidate.
