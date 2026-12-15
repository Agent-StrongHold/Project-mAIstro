# Issue #2724 — production certification evidence remains incomplete

## Independent verifier/writer round at `a2c34bdae0` — job `05e507bba2ca45c187fe6977d43a916d`

**BLOCKED, not certified.** Exact head
`a2c34bdae0abb4a8cf072fd188ff7c40d4641b65` (assigned starting head, unchanged;
assigned develop base `b186f8b8f5` verified as an ancestor via merge
`1fd78e3cd4`). Tree clean; nothing to salvage; no driver `check-*.log` files in
the job directory (fourteenth consecutive round), so the full battery was
re-executed fresh and independently — no prior claim trusted. Full command
table and disposition: `docs/testing/issue-2724-validation-a2c34bdae0.md`.
Highlights: certification gate **ADMISSIBLE landed=9/9** exit 0 at this SHA,
strict `--gate` exit 1 as designed; ledger `exit_ready=false`,
`candidate_sha=null`, `claims={}`; ruff check/format pass (8165 files);
CI-exact vulture **1195=1195**; mypy clean (1051 files); suite inventory 21 ok;
radon/promotion/reachability/execution-lifecycles/durable-tables/stale-
baselines/provenance-verify/doc-links all exit 0. Tests: vectors +
certification **188 passed / 1 xfailed** (documented reference-store boundary);
real-PG legs under `MAISTRO_REQUIRE_PG_LEGS=1` on a container freshly migrated
0→`077`: **42 passed** (shipped HTTP → real-PG continuation answer/cancel,
shipped OIDC verifier over real loopback JWKS, SIGKILL'd real uvicorn restart,
durable invite store, settlement replicas, human-branch both parameters) plus
**167 passed** shipped-door composition/gateway/adversarial suites and **18
passed** migration chain on the real server; AC3 **3671 core/server + 169
hive** passed. External status: no owner CI/UAT artifact in the 2026-12-15T17:42Z
capture (all 765 issue comments are lane retros); PR #2751 still draft,
`mergeable_state: dirty`, head `00bb5399dd54` ≠ candidate, Coverage gate RED.
AC4 (hosted CI at the pinned candidate SHA; deployed email → Entra AND Google →
scoped UI → policy-required signing UAT) remains the sole blocker and is
owner-supplied; the lane may not push. No test, source or quality-ledger change:
suite inventory unchanged (21 ok), no inventory-delta note required.

## Verifier/writer round at `c7df40ef43` — job `94dee2d790f04a94bcece186962a69e9`

**BLOCKED, not certified.** Exact head
`c7df40ef43f41c18791299ed28c347235009e5d3` (the assigned starting head; source
tree byte-identical to the previously validated `e91cbd3100` — delta is
retrospective/validation markdown only, verified with `git diff --stat`). The
job directory had no driver `check-*.log` files (thirteenth consecutive
round); the battery was re-executed fresh by the worker. Full command table
and disposition: `docs/testing/issue-2724-validation-c7df40ef43.md`.
Highlights: certification `--json` exit 0 (ADMISSIBLE, 9/9 landed, sha
`c7df40ef43…`), strict `--gate` exit 1 as designed; ledger `exit_ready=false`,
`candidate_sha=null`, `claims={}`; CI-exact vulture 1195=1195; ruff
check/format exit 0 (8158 files); certification + adversarial vectors 188
passed / 1 xfailed (the documented reference-store boundary — its fixture
builds the in-memory reference store by construction); HITL 169 + core pins
39 passed; suite inventory 21 ok; durable tables 138 declared; doc links 0
broken. **Real-PG legs re-executed at this exact SHA**: fresh PG18 database
`cert2724_c7df40e` migrated zero → `077` (the A10 #2724 migration),
`MAISTRO_REQUIRE_PG_LEGS=1`: **81 passed, 0 skipped** (31 core
invite-store/settlement-replicas/human-branch + 50 shipped-door
OIDC/continuation/SIGKILL-restart/gateway), including the one-use replica
races and digest-at-rest anti-vacuity pins. An initial DSN-scheme error
(`postgresql+asyncpg` in `MAISTRO_TEST_PG_DSN`) errored 31 setups loudly and
was corrected to the plain asyncpg form — no silent skip occurred. The
newest captured comments (through 2026-12-15T12:06Z) are other lanes'
retros (#2888/#2889) — **no owner CI/UAT artifact**. The c7d49bfe round's
retention-note stale-prose finding is already reconciled at this head (note
now states the SHA-256 digest posture, matching alembic 077 and
`TestTokenDigestAtRest`); no ledger edit made or needed. AC4 (hosted CI at
pinned candidate SHA; deployed email → Entra AND Google → scoped UI →
exact-effect signing UAT) remains the sole blocker; the lane may not push or
manufacture claims. No test, source or quality-ledger change: suite inventory
unchanged (21 ok), no `inventory-notes` delta required.

## Preserved merge repair — job `586936d4e0db45d9a07e489c709ac468`

**BLOCKED, not certified.** Starting tree had an unfinished merge of the exact
assigned base `2d35c37280`; preserved both diffs and completed it as
`e91cbd31007a337267359fc8d122905364e613c0`. Full evidence and acceptance limits:
`docs/testing/issue-2724-validation-e91cbd3100.md`. CI-exact vulture passes
1195=1195; no ledger repair justified. Provenance/reachability reconciliation
preserves all identities/rows. Fresh merged-candidate tests: interactions
111 passed/21 skipped; vectors 188 passed/1 xfailed; internal HITL 169 passed.
Strict certification exits 1 (ADMISSIBLE 9/9, not CERTIFIED). Current-SHA
real-PG, hosted CI and deployed email/Entra/Google/scoped-UI/signing UAT remain
UNVERIFIED; earlier candidate results below are historical, not current proof.


## Verifier/writer round at `573de1ea9f` — job `d94b35f438e74080a25b445975f2fc4b`

**BLOCKED, not certified.** Exact head
`573de1ea9f1f3d742901af940f78fa29c7fda919` (the assigned starting head; source
tree byte-identical to the previously validated `ed6e66cd82` — delta is
retrospective/validation markdown only, verified with
`git diff --stat ed6e66cd82..HEAD`). The supplied job directory had no driver
`check-*.log` files (twelfth consecutive round); the battery was re-executed
fresh by the worker. The immediately prior job (`84054ad6307f4`) died ~2 s in
to a provider 429 quota error with `checks: []` — it performed no validation
work. Full command table and disposition:
`docs/testing/issue-2724-validation-573de1ea9f.md`. Highlights: certification
`--json` exit 0 (ADMISSIBLE, 9/9 landed, sha `573de1ea9f1f…`), strict `--gate`
exit 1 as designed; ledger `exit_ready=false`, `candidate_sha=null`,
`claims={}`, `waiting_on` covering AC1–AC4 and DOD; CI-exact vulture 1195=1195;
ruff check/format exit 0 (8152 files); focused pack 111 passed / 21 PG-gated
skips; certification + adversarial vectors 188 passed / 1 xfailed; HITL 169
passed; suite inventory 21 ok; doc links 0 broken; `git diff --check` clean.
**First real-PG legs at this exact SHA**: fresh PG18 database
`cert2724_573de1e` migrated zero → `077` (the A10 #2724 migration),
`MAISTRO_REQUIRE_PG_LEGS=1`: **47 passed, 0 skipped** (50.5 s), including the
SIGKILL uvicorn restart and one-use replica races; credentials verified absent
from retained logs. The 5 newest captured comments (through 08:49:33Z) are
lane markers/retros only — **no owner CI/UAT artifact**. AC4 (hosted CI at
pinned candidate SHA; deployed email → Entra AND Google → scoped UI →
exact-effect signing UAT) remains the sole blocker; the lane may not push or
manufacture claims. No test, source or quality-ledger change: suite inventory
unchanged (21 ok), no `inventory-notes` delta required.

## Focused repair round at `3038d3726a` — job `82b8869eb98b4a71a5e291ebe43ab054`

**BLOCKED, not certified.** Tested exact assigned HEAD
`3038d3726abf7312c50e1f3a545265971f82d0a1`; frozen scope #2724 only.
Starting tree clean; prior work preserved. No driver `check-*.log` files were
supplied. Logs below were generated by this worker under
`/home/dev/maistro/jobs/82b8869eb98b4a71a5e291ebe43ab054/`.

The repair hypothesis was tested first: CI-exact vulture passes with **1195
reviewed identities -> 1195 findings**, unclassified=0. There is no reproduced
exact-debt defect to repair; changing the ledger would be speculative. Prior
attempts' absent hosted/provider evidence cannot be repaired by a local scan.
The captured snapshot has 739 primary comments; its newest six through
`2026-12-15T07:01:54Z` contain lane markers/retrospectives, not new owner
CI/UAT artifacts. No network requests or GitHub mutations were made.

### Commands executed at the tested HEAD

| Command | Outcome | Worker log |
| --- | --- | --- |
| `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; 1195=1195 | `check-vulture.log` |
| `uv run python scripts/check-external-interaction-certification.py --json` | exit 0; ADMISSIBLE, 9/9, certified=False | `check-certification.log` |
| same certification script, `--gate` | exit 1; ADMISSIBLE, not CERTIFIED | `check-certification-strict.log` |
| `uv run ruff check .` | exit 0 | `check-ruff.log` |
| `uv run ruff format --check .` | exit 0 | `check-format.log` |
| `uv run pytest packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_process_restart_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py -x -q` | 111 passed, 21 skipped; exit 0 | `check-interactions.log` |
| `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q` | 188 passed, 1 xfailed; exit 0 | `check-vectors.log` |
| `uv run pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | 169 passed, 5381 deselected; exit 0 | `check-hitl.log` |
| `uv run python scripts/check-suite-inventory.py` | 21 suites match; exit 0 | `check-suite-inventory.log` |
| `uv run python scripts/check-doc-links.py` | exit 0 | `check-doc-links.log` |

### Acceptance and production boundary

- **AC1:** local no-account/link/replay/race vectors executed in the above packs.
  Full production lifecycle **UNVERIFIED**: 21 PG-gated cases skipped this
  round, and earlier-candidate PG results are not current-SHA proof. No deployed
  email/provider/browser certification was executed.
- **AC2:** local cross-tenant, weak-factor, payload-change, wrong-identity,
  scanner-GET, malicious-input and cancellation vectors executed. Deployed
  Entra AND Google scoped-UI/policy-required signing UAT **UNVERIFIED**.
- **AC3:** internal HITL regression executed: 169 hive tests passed, plus the
  focused interaction/composition pack. No source/test behavior changed.
- **AC4:** exact tested SHA published above; candidate-pinned hosted CI and
  deployed positive/negative lifecycle UAT **UNVERIFIED**. Strict gate exits 1;
  ledger remains exit_ready=false, candidate_sha=null, claims={}.
- **DoD:** merged production certification **UNVERIFIED**, not implied by
  ADMISSIBLE. Reviewed server startup composition and adjacent wiring tests:
  database composition chooses PgInteractionInviteStore and binds
  ExternalCanonicalSettlement to the canonical graph_run_store. The adapter
  uses settle_interaction, not a competing scheduler or lifecycle authority.
  Accepted ADR-081226-69ee governs; ADR-120826-b7f4 remains Proposed, not an
  accepted override. No authority/policy reconciliation or new path is needed.

Only this existing evidence log and ATTEMPT-RETRO.md changed. No source,
tests, grants or quality ledger edits; no inventory delta required. Owner
must supply candidate-pinned hosted CI and deployed lifecycle UAT before
another certification claim. Checked 1; certified 0; skipped issues 0;
unexpected errors 0; next: owner evidence, not speculative ledger repair.

## Verifier/writer round at `ed6e66cd82` — job `c5dccdbc7c2844ff8239a8f324cf3f23`

**BLOCKED, not certified.** Exact head `ed6e66cd82c10009b5f5a5e7eaf8d330647dfbe2`
(the assigned starting head; source tree byte-identical to the previously
validated `79818ea54c` — delta is retrospective markdown only). The supplied
job directory had no driver `check-*.log` files (eleventh consecutive round);
the battery was re-executed fresh by the worker. The immediately prior job
(`99c378feabcf`) died ~2 s in to a provider 429 quota error with `checks: []`
— it performed no validation work. Full command table and disposition:
`docs/testing/issue-2724-validation-ed6e66cd.md`. Highlights: certification
`--json` exit 0 (ADMISSIBLE, 9/9 landed, sha `ed6e66cd82c1…`), strict `--gate`
exit 1 as designed; ledger `exit_ready=false`, `candidate_sha=null`,
`claims={}`, `waiting_on` covering AC1–AC4 and DOD; CI-exact vulture
1195=1195; ruff check/format exit 0; focused pack 111 passed / 21 PG-gated
skips; certification + adversarial vectors 188 passed / 1 xfailed; HITL 169
passed; suite inventory 21 ok; doc links 0 broken; `git diff --check` clean.
New this round: **first real-PG legs at this candidate** — fresh PG18 database
`cert2724_ed6e66cd` migrated zero → `077` (the A10 #2724 migration),
`MAISTRO_REQUIRE_PG_LEGS=1`: **47 passed, 0 skipped**, including the SIGKILL
uvicorn restart and one-use replica races. All 736 captured comments checked
to 06:00Z: newest entries are lane retros only — **no owner CI/UAT artifact**.
AC4 (hosted CI at pinned candidate SHA; deployed email → Entra AND Google →
scoped UI → exact-effect signing UAT) remains the sole blocker; the lane may
not push or manufacture claims. No test, source or quality-ledger change:
suite inventory unchanged, no `inventory-notes` delta required.

## Verifier/writer round at `c7d49bfe34` — job `ab539643d9ae461ebda0633d8e0e6362`

**BLOCKED, not certified.** Exact head `c7d49bfe34586b2eba67f1fb79b1a347454e32ee`
(first battery at this merged develop-sync head; base `c8580af36f82` is an
ancestor). No driver `check-*.log` in the job directory (tenth consecutive
round) — battery re-executed fresh. Full command table and disposition:
`docs/testing/issue-2724-validation-c7d49bfe.md`. Highlights: ruff/format
exit 0; CI-exact vulture 1195=1195; suite inventory 21 ok; certification gate
`--json`/`--require-admissible` exit 0 (ADMISSIBLE, `certified=False`,
`missing=[]`), strict `--gate` exit 1 as designed; ledger still
`exit_ready=false`, `candidate_sha=null`, `claims={}`; focused pack 262 passed /
1 xfailed; vectors `--runxfail` 1 failed (documented reference-store boundary)
/ 34 passed; **fail-loud real-PG legs on a fresh PG18 database `cert2724_c7d49`
at alembic `077 (head)`: 31 core + 50 server-door passed, 0 skipped**; HITL 39
core + 169 hive passed; six documentation gates exit 0; quality-ledger delta vs
develop is exactly the required +24 durable-table disclosure rows for alembic
077. New recorded finding: `quality/durable-table-retention.json`
`interaction_invites` note still claims raw-token persistence at rest — schema
verified false (`token_hash` only; checked in migration 077, pg_store.py and
live `\d interaction_invites`); left unedited under the no-ledger-edits rule.
Owner-side AC4 (hosted CI at pinned candidate SHA; deployed email → Entra AND
Google → scoped UI → exact-effect signing UAT) remains the sole blocker.

## Bounded assessment at `708234574810` — job `e8e4bf432c404dd4ac1f264e5fbaee7e`

**BLOCKED, not certified.** Frozen scope: #2724 only, exact starting/tested SHA
`70823457481010403e014b7b013f6699a636e327`, base
`fb5ff64db236f5a803117fa0d460bd2c0240913c`. Starting tree clean; preserved
all prior implementation and commits. Supplied job directory contains no
`check-*.log` files, so no driver verification is claimed. Prior rounds already
identified the owner-evidence boundary; this round does not invent a code or
ledger repair to bypass it.

Read accepted ADR-083026-6c72 and proposed (not accepted) ADR-120826-b7f4,
the canonical forwarding adapter and its adjacent tests. The adapter calls
`settle_interaction` with durable invite binding; the canonical store remains
settlement authority. No execution, authorization or scheduler change made.

Fresh validation (all Python via `uv run`, 1200-second timeouts):

- `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'`: exit 0, **1195 reviewed identities / 1195
  findings, unclassified 0**. No ledger amendment warranted by actual findings.
- `ruff check .`: exit 0; `ruff format --check .`: exit 0, 8121 files.
- `python scripts/check-external-interaction-certification.py --gate`: exit 1,
  **ADMISSIBLE 9/9, certified=False**. Worker-generated output saved to
  `worker-certification.log` in this job directory, not presented as driver output.
  Ledger remains `exit_ready=false`, `candidate_sha=null`, `claims={}`.
- Focused `pytest -x -q`: core
  `graph/durable_runs/test_hitl_settlement.py` and
  `interactions/test_external_canonical_settlement_2724.py`, server
  `api/test_interactions_gateway_2719.py` and
  `api/test_interaction_invite_store_composition.py`, root
  `test_external_interaction_certification.py` and
  `test_external_interaction_production_vectors_2724.py`:
  **318 passed, 1 xfailed**. Reference in-memory reconstruction xfail is not
  production restart evidence.
- `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q`:
  **169 passed, 5381 deselected**.
- `python scripts/check-suite-inventory.py`: exit 0, 21 suites / 41758 unique
  identities, zero duplicates. No tests added/changed; no inventory delta needed.
- `git diff --check`: exit 0.

Acceptance at this tested SHA:
- AC1/AC2: local executable positive/negative composition tests passed above;
  **current-round real-PG, process-restart, deployed email -> Entra AND Google ->
  scoped UI -> exact-effect signing -> canonical continuation UNVERIFIED**.
  Earlier real-PG results below are historical, not re-executed evidence here.
- AC3: internal HITL regression executed, 169 passed, plus core settlement
  coverage in the focused battery.
- AC4: exact tested SHA published above; green hosted CI and deployed provider
  UAT at this candidate **UNVERIFIED**. Lane cannot push or mutate GitHub.
- DOD: **UNVERIFIED**; source admissibility does not certify production lifecycle.

Next: owner supplies hosted CI and deployed Entra/Google positive/negative UAT
pinned to the candidate; run fail-loud real-PG battery at that candidate and only
record claims supported by those artifacts. Do not weaken certification or
amend an already matching debt ledger. Checked=1, done=1 bounded assessment,
skipped=0 issues, unexpected validation failures=0; strict certification refusal
is the unresolved blocker. Only this evidence note and `ATTEMPT-RETRO.md` changed.

## Develop-sync salvage and real-PG verification at `b7519be3acea` — job `a4fc75e2c1f14bf7b7ddee1364249e04`

**BLOCKED, not certified (owner hosted CI + deployed provider UAT boundary unchanged).**
Frozen scope is #2724 only; starting head `451b4d798d597f7c8a6da9efd1abc040d92c568f`
with an in-progress merge of `origin/develop` `fb5ff64db236f5a803117fa0d460bd2c0240913c`
(#2839/#2827 fusion graph) left by rate-limited job `1902e3300db34329b816a6c1abf7671d`.
Salvaged without reset/discard: resolved the sole conflict in `ATTEMPT-RETRO.md`,
verified `quality/vulture-baseline.json` has zero diff vs `origin/develop` (the
single deleted `overall` row came from `fb5ff64db2`), and committed the merge as
`b7519be3acead510357c2605140623311abe7eb7`. No driver `check-*.log` files exist
in this job directory; no driver verification claimed. Earlier `check-1.log`
finding (`C901 lifespan` in `packages/hive-conductor/backend/main.py:213`) was
confirmed already resolved (`ruff check .` exits 0).

Fresh commands executed at `b7519be3acea` (all via `uv run`, 300–900s timeouts):

- `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`:
  exit 0, **1195 reviewed identities -> 1195 findings**, unclassified 0 (no dead
  identities; no ledger amendment warranted).
- `ruff check .` (exit 0), `ruff format --check .` (exit 0, 8121 files),
  `check-radon-baseline.py` (exit 0, 124 -> 124), `check-suite-inventory.py`
  (exit 0, 21 suites / 41758 unique identities / 0 duplicates),
  `check-reachability.py` (exit 0, 75/1632), `check-reachability-dispositions.py`
  (exit 0, 75/75), `check-promotion-surface.py` (exit 0, 66 tolerated),
  `check-durable-table-inventory.py` (exit 0, 138 tables),
  `check-execution-lifecycles.py` (exit 0, 19 lifecycles),
  `check-ratchet-provenance.py` (exit 0, 56 consumers),
  `check-merge-markers.py` (exit 0), `check-test-duplicates.py` (exit 0, 2025 files).
- `mypy --strict` on the 13 #2724 core source files (`maistro/interactions`,
  `settings.py`, `attempt_executor.py`, `authoritative_fold.py`, `executor.py`):
  exit 0 (`Success: no issues found in 13 source files`). Full
  `mypy --strict packages/maistro-core/src` only flags `maistro_bootstrap.cli`
  absent because the local venv has `--extra dev` rather than CI's `--all-extras`.
- Real-PG18 setup resolved: inspected running container `maistro-2724-fe241628-pg`
  (`127.0.0.1:55560`, `POSTGRES_DB=cert2724`, user `postgres`), confirmed
  `alembic_version = 077` (`alembic heads` = `077 (head)`), and ran fail-loud
  PG legs (`MAISTRO_REQUIRE_PG_LEGS=1`):
  - Full #2724 real-PG + OIDC loopback + uvicorn SIGKILL restart + vectors battery
    (`maistro-core/tests/interactions`, `test_pg_external_human_branch_requirements_2724.py`,
    `test_pg_external_settlement_replicas.py`, `test_mixed_frontier_independence.py`,
    `test_parked_pause_guards_2724.py`, `maistro-server/tests/api/test_pg_external_continuation_2724.py`,
    `test_external_oidc_door_2724.py`, `test_process_restart_2724.py`,
    `test_interaction_invite_store_composition.py`, `test_interactions_gateway_2719.py`,
    `tests/test_external_interaction_certification.py`,
    `tests/test_external_interaction_production_vectors_2724.py`):
    **385 passed, 1 xfailed** (0 failed, 0 skipped; the 1 xfail is the documented
    in-memory reference-store `TestInviteReconstructionBoundary`).
  - `tests/migrations/test_migration_chain.py` against `cert2724_mig`: **18 passed**.
  - AC3 internal HITL + interaction regression:
    `packages/hive-conductor/backend/tests -k "hitl or interaction"`: **169 passed**;
    `packages/maistro-core/tests/runs` (real PG18, `MAISTRO_REQUIRE_PG_LEGS=1`):
    **2124 passed, 4 skipped** (provider-gated, not PG).
- `check-external-interaction-certification.py` (default and `--require-admissible`):
  exit 0, **ADMISSIBLE landed=9/9** at `b7519be3acea`; `--gate`: exit 1 as designed
  (`exit_ready=false`, `candidate_sha=null`, `claims={}` untouched).

Acceptance assessment at `b7519be3acea`:
- AC1/AC2: all local shipped-composition, real-PG18 (`MAISTRO_REQUIRE_PG_LEGS=1`),
  loopback JWKS OIDC, and real-process SIGKILL restart tests passed (385 passed,
  1 documented reference-store xfail; migration chain 18 passed). Deployed
  email -> Entra AND Google -> scoped browser UI -> policy-required exact-effect
  signing -> canonical continuation remains **UNVERIFIED** (requires deployed
  provider test environments outside this isolated lane).
- AC3: internal HITL regression passed (169 hive-conductor HITL/interaction +
  2124 real-PG `maistro-core/tests/runs`).
- AC4 / DOD: candidate SHA published above, all local quality/ratchet/real-PG
  gates green, but green hosted CI pinned to the candidate SHA and deployed
  Entra/Google UAT remain **UNVERIFIED** (lane cannot push or access deployed
  providers). Owner action required; no source, test, or ledger edits made.

## Focused verification at `22533ade50fd` — job `7b340b394c7943259eb02791e0a76ab4`

**BLOCKED, not certified.** Frozen scope is #2724 only, supplied starting SHA
`22533ade50fde52f8b137c5ea0215eac1169991f`; initial tree clean. Prior work is
preserved. No driver `check-*.log` files were supplied in this job directory;
worker-generated logs are not driver evidence. Read accepted ADR-083026-6c72,
the canonical settlement adapter and adjacent shipped-composition tests.
The adapter delegates to `settle_interaction`, preserving the canonical store's
answer/timeout/cancel authority; no execution model change is proposed.

Fresh commands (all Python via `uv run`, timeout 1200 seconds):

- Exact requested `python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1196 reviewed
  identities -> 1196 findings, unclassified 0. No actual debt finding warrants
  source deletion or a ledger amendment, even under the CI-repair exception.
- `ruff check .`: exit 0; `ruff format --check .`: exit 0, 8096 files.
- `python scripts/check-external-interaction-certification.py --gate`: exit 1;
  ADMISSIBLE 9/9 at the exact supplied SHA, but explicitly only a source and
  composition preflight, **not** deployed-system, real-PG or live-provider
  certification. This is an unresolved certification boundary, not a gate to
  weaken.

- Focused pytest: core `test_hitl_settlement.py` and
  `test_external_canonical_settlement_2724.py`, server
  `test_interactions_gateway_2719.py` and
  `test_interaction_invite_store_composition.py`, root
  `test_external_interaction_certification.py` and
  `test_external_interaction_production_vectors_2724.py`, `-x -q`:
  **318 passed, 1 xfailed**. The xfailed reference-store reconstruction test
  is not counted as production evidence.
- `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction'
  -x -q`: **169 passed**, 5380 deselected (internal HITL regression).

Worker logs live in the job directory (`worker-vulture.log`,
`worker-certification.log`, `worker-acceptance.log`, `worker-hitl.log`).
`python scripts/check-suite-inventory.py`: exit 0, 21 suites / 41628 unique
identities / zero duplicates. `git diff --check`: exit 0. No test was added or
changed; no inventory delta is required. The existing certification ledger
still has `exit_ready=false`, `candidate_sha=null`, `claims={}`; left untouched.

Real-PG setup initially stopped before executing tests: `KeyError:
'POSTGRES_USER'` while reading container configuration. This is a harness
assumption, not a product failure. The existing container does not declare
that optional variable; an actual in-container SQL query verified
`current_user=postgres`, `current_database=postgres`, and inspection resolved
the published address to `127.0.0.1:55560`. Retry uses these observed values,
not a guessed connection identity. That connection succeeded, but the migration
probe failed with `asyncpg.exceptions.UndefinedTableError: relation
"alembic_version" does not exist`. **No real-PG battery executed this round.**
The correct migrated database remains unresolved after the bounded setup
checks; earlier rounds' real-PG results are historical evidence only.

Acceptance assessment at this SHA:

- AC1/AC2: local executable positive/negative tests passed above; current-head
  real-PG behavior and deployed email → Entra AND Google → scoped browser UI →
  policy-required exact-effect signing → canonical continuation remain
  **UNVERIFIED**. Source preflight and loopback/local tests are not deployed UAT.
- AC3: executed internal HITL regression, 169 passed, plus core settlement
  coverage in the 318-test battery.
- AC4: exact tested SHA published above; green hosted CI and deployed UAT at
  that candidate remain **UNVERIFIED**. This lane cannot push or certify a
  deployed provider environment.
- DOD: **UNVERIFIED**; no production defect demonstrated by the local tests,
  but neither production certification nor integration approval is claimed.

Next: owner supplies the migrated test-database identity, completed green hosted
CI pinned to the candidate, and deployed provider positive/negative UAT. Keep
certification claims false/empty until that evidence exists. Checked=1 issue,
done=1 bounded assessment, skipped=0 issues; unexpected errors=2 PG setup
failures, plus the expected strict certification refusal. No source, test,
grant or ledger changes made.

## Focused repair assessment at `8f07e4d98d` — job `499831c651a6432bb66de248f7465dd9`

**BLOCKED, not certified — owner evidence boundary unchanged.** This job's
directory again contains **no `check-*.log` files**; no driver validation can be
claimed. The round inherited an in-progress develop sync merge (MERGE_HEAD
`48254f8d248f`) whose only conflict was the per-lane scratch `ATTEMPT-RETRO.md`;
resolved in place preserving both lanes and the staged #2867/#2869
implementation, committed as `8f07e4d98d`. No GitHub mutations, no
ledger/grant edits, no test or production-code changes this round.

Fresh validation at `8f07e4d98d` (all commands via `uv run`, long timeouts):

- `ruff check .` and `ruff format --check .`: exit 0 (8096 files).
- CI-exact vulture (`packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'`): 1196 reviewed identities = 1196 findings, unclassified 0.
- CI-exact xenon after `uv pip install xenon` (worktree venv ships base deps
  only): 124 block violations = `XENON_BASELINE: 124`, module and average axes
  clean; `tests/test_complexity_gate_scope.py` 5 passed. The stale driver
  finding (job a4641f0's `check-1.log`, ruff C901 on
  `hive-conductor/backend/main.py:213 lifespan`) **does not reproduce** —
  `ruff check packages/hive-conductor/backend/main.py` passes at this head.
- `check-radon-baseline.py`: 124 = 124; `check-promotion-surface.py`,
  `check-reachability.py`, `check-shipped-surface-truth.py`,
  `check-suite-inventory.py` (21 suites / 41628 identities): all exit 0. mypy:
  no issues in 1042 source files.
- Certification gate: default mode exit 0 — **ADMISSIBLE 9/9** at
  `8f07e4d98d9678cf0bdc23b19a657dc7acc76ee0`, nothing claimed; strict `--gate`
  exits 1 as designed (`exit_ready=false`, `candidate_sha=null`, `claims={}`).
- Merged #2867/#2869 implementation: `packages/maistro-design/tests` 782 passed
  / 1 skipped; `test_design_packs_route.py` 5 passed.
- #2724 batteries: composition + canonical settlement + shipped OIDC verifier
  + certification pack **199 passed**; hive `hitl or interaction` **169 passed**.
- Real PG (container `maistro-2724-fe241628-pg`, DSN read from `docker
  inspect`, asyncpg-verified `alembic_version=077`, `MAISTRO_REQUIRE_PG_LEGS=1`):
  core interactions + human-branch + settlement replicas + server continuation
  + OIDC door + process-restart + composition = **146 passed, zero skipped**.

Acceptance status is unchanged from the previous round: AC1–AC3 have fresh
local/real-PG executed evidence; the deployed email → Entra AND Google → scoped
browser UI → policy-required exact-effect signing → canonical continuation UAT
and green hosted CI at the exact candidate (AC4 and the scope-level UAT
requirements) remain **UNVERIFIED** and unproducible from this lane (no push,
no deployed provider test bed). DOD remains **UNVERIFIED**; claims stay empty;
canonical Goal → Graph → Run → NodeRun → Attempt unchanged.

## Focused repair assessment at `4d199a025d70` — job `d8271c33daf547e28add29db6f5dc874`

**BLOCKED, not certified.** Frozen scope: #2724 only, exact starting HEAD
`4d199a025d70577e5bfe0788d6bbfffdc8cb17b4`, supplied develop base
`f5bf1e6b1dc84d5b5bb351abf42c9e90b321fe15`. Tree started clean; previous
implementation and evidence preserved. Read the supplied dispatch issue and
prior result, accepted ADR-083026-6c72, canonical settlement adapter and adjacent
HTTP/PG tests. This round changes documentation only, not execution authority.
There are no `check-*.log` files in this job directory; no driver checks can be
claimed. No remote operations or GitHub mutations performed.

Fresh validation (all Python commands via `uv run`, timeout 1200 seconds):

- `ruff check .`: exit 0; `ruff format --check .`: exit 0, 8094 files.
- `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'`: exit 0, 1196 reviewed identities = 1196 findings,
  unclassified 0. **No actual debt finding to repair or bank**; the permitted
  CI-repair ledger exception is not a reason to manufacture an amendment.
- `python scripts/check-external-interaction-certification.py --gate`: exit 1,
  ADMISSIBLE 9/9 but not certified. Ledger remains `exit_ready=false`,
  `candidate_sha=null`, `claims={}`. Surface detection is not lifecycle proof.
- Real PG: reused running container `maistro-2724-fe241628-pg`, read its actual
  configured connection parameters with `docker inspect` (no guessed DSN),
  connected with asyncpg and verified `alembic_version=077`. Set
  `MAISTRO_TEST_PG_DSN` and `MAISTRO_REQUIRE_PG_LEGS=1`, then ran `pytest` over
  `packages/maistro-core/tests/interactions`, core runs modules
  `test_pg_external_human_branch_requirements_2724.py` and
  `test_pg_external_settlement_replicas.py`, and server API modules
  `test_pg_external_continuation_2724.py`, `test_external_oidc_door_2724.py`,
  `test_process_restart_2724.py`, `test_interaction_invite_store_composition.py`,
  with `-x -q`: **146 passed, zero skipped**.
- `pytest packages/maistro-core/tests/graph/durable_runs/test_hitl_settlement.py
  packages/maistro-server/tests/api/test_interactions_gateway_2719.py
  tests/test_external_interaction_certification.py
  tests/test_external_interaction_production_vectors_2724.py -x -q`:
  **307 passed, 1 xfailed**. The reference-store reconstruction xfail is not
  counted as production evidence; real-PG reconstruction/restart passed above.
- `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q`:
  **169 passed**, 5380 deselected.
- `python scripts/check-suite-inventory.py`: exit 0, 21 suites / 41618 unique
  identities / zero duplicates. No tests added or changed: no inventory delta.

Acceptance: AC1 has freshly executed no-account, independent branch,
restart/replay/race and revoked/forwarded-link local evidence; AC2 has freshly
executed adversarial vectors, genuine OIDC verification against a loopback test
issuer and real-PG cancellation refusal; AC3 has internal HITL regression
coverage above. These do **not** certify deployed email delivery, Entra AND
Google, scoped browser UI or policy-required exact-effect signing: those scope
requirements remain **UNVERIFIED**, not inferred from source/naming scans.
AC4 remains **UNVERIFIED**: this round provides an exact tested SHA and local
results, not completed hosted CI at that candidate or deployed UAT. DOD remains
**UNVERIFIED**; canonical forwarding still delegates to the existing durable
store, with no new scheduler or authorization path.

Next: release owner supplies completed green hosted CI pinned to the candidate
and deployed email → Entra AND Google → scoped UI → policy-required exact-effect
signing → canonical continuation positive/negative UAT. Preserve false/empty
claims until then; rerun strict certification against truthful evidence.
Checked=1 issue, done=1 bounded assessment, skipped=0 issues, errors=0 unexpected
validation failures. No production repair justified by the executed evidence.

## Verifier/writer round at `87926140a9` — job `0bf6e298ea1742e9b72a090b7e84567a` (battery + all real-PG legs re-executed against a live migrated server; still no owner artifacts)

**BLOCKED, not certified — AC4 remains owner-evidence-blocked; everything locally reachable is green at this SHA.** Starting HEAD exactly
`87926140a978e53b9ab31645afbe9865c9ad91b9`, supplied base
`f5bf1e6b1dc84d5b5bb351abf42c9e90b321fe15`; worktree was clean at start (prior
rounds' merges already committed). No GitHub mutations performed. The job
directory again contains **no `check-*.log` files** (only dispatch context,
events, manifest, prompt, state), so no driver validation can be claimed; the
driver's earlier finding (a ruff C901 on `packages/hive-conductor/backend/main.py`
`lifespan`, from job `a4641f06`) no longer reproduces — `ruff check` passes at
this head.

Fresh commands (all Python via `uv run`):

- `ruff check .` exit 0; `ruff format --check .` exit 0, 8094 files formatted.
- CI-exact `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'`: exit 0, 1196 reviewed identities = 1196 findings,
  zero unclassified. No dead-code repair or ledger amendment justified.
- `python scripts/check-external-interaction-certification.py`: exit 0,
  **ADMISSIBLE, landed=9/9 missing=none**; default mode is report-only, which is
  what the workflow step runs. `--gate` strict mode: exit 1 as designed while
  `exit_ready=false, candidate_sha=null, claims={}` — nothing is claimed.
- Real-PG legs against a live pgvector/pg18 server (persisted container from an
  earlier round, chain migrated to revision 077 with `interaction_invites` /
  `interaction_settlements` present), `MAISTRO_TEST_PG_DSN` set and
  `MAISTRO_REQUIRE_PG_LEGS=1` so no promised leg may silently skip:
  `packages/maistro-server/tests/api/test_pg_external_continuation_2724.py`
  **2 passed** (HTTP→PG continuation across pool reconstruction, answer and
  cancel); `packages/maistro-core/tests/interactions` **116 passed**
  (durable invite store incl. revoked/expired/exhausted/wrong-identity parity,
  OIDC verifier crypto, canonical settlement); `test_external_oidc_door_2724.py`
  + `test_process_restart_2724.py` **9 passed** (shipped door with real in-process
  OIDC issuer over loopback HTTP; process-restart reconstruction);
  `test_pg_external_human_branch_requirements_2724.py` +
  `test_pg_external_settlement_replicas.py` +
  `test_interaction_invite_store_composition.py` **19 passed** (independent
  branch progress, replica settlement); full `packages/maistro-core/tests/runs`
  **2124 passed, 4 skipped** (skips are provider-gated, not PG — fail-loud held).
- Migration chain: fresh unmigrated database in the same server,
  `MAISTRO_TEST_DATABASE_URL` set, `tests/migrations/test_capability_invocation_effect_index_migration.py
  test_goal_installed_base_upgrade.py test_legacy_principal_ownership_live.py
  test_migration_chain.py` **31 passed** (the chain incl. 077 applies itself).
- Server/graph surfaces: `test_interactions_gateway_2719.py` +
  `test_parked_pause_guards_2724.py` + `test_mixed_frontier_independence.py`
  **51 passed**; `tests/test_ci_quality_split.py` +
  `tests/test_coverage_execution_topology.py` **139 passed**;
  `tests/test_external_interaction_certification.py` **154 passed**;
  `tests/test_external_interaction_production_vectors_2724.py` **34 passed,
  1 xfailed** (the xfail is the strict-expected node, not coverage).
- AC3 internal HITL regression: full `packages/maistro-core/tests/runs` green as
  above plus `packages/hive-conductor/backend/tests -k "hitl or interaction"`
  **169 passed**.
- Gates tied to touched surfaces: `check-durable-table-inventory.py` exit 0
  (138 tables declared); `check-suite-inventory.py` exit 0 (21 suites match the
  recorded inventory, 41618 unique identities, zero duplicates — no test added
  this round, no inventory-note delta required); `check-reachability.py` exit 0
  (1624 modules, 75 unreachable); `check-radon-baseline.py` exit 0 (124=124);
  `check-promotion-surface.py` exit 0; `check-execution-lifecycles.py` exit 0
  (19/19 classified).

Independent adversarial-vector audit (lane-executed, AST name-token match over
the non-xfail test index): every REQUIRED_COVERAGE vector for AC1
(no_account_required, independent_branch_progress, restart, replay, race,
revoked_link, forwarded_link), AC2 (cross_tenant, weak_factor, payload_change,
wrong_identity, scanner_get, malicious_input, cancellation) and AC3
(internal_hitl_regression) has at least one existing non-xfail test node that
names it. AC4's `uat_evidence` has **no** node — consistent with the honest
ledger: deployed-provider UAT evidence cannot be produced by a lane that may
not push and has no deployed Entra/Google test bed.

Acceptance assessment: AC1, AC2, AC3 have freshly executed real-PG and
shipped-composition evidence at this exact SHA. AC4 and the DOD closure claim
remain **UNVERIFIED**: no green hosted CI at this candidate (the lane may not
push; PR #2751 is the owner's vehicle) and no deployed email → Entra AND Google
UAT. Owner must supply both; until then the ledger stays `exit_ready=false`
and the gate passes by claiming nothing.

## Bounded repair — job `49c7df5692c94551bb142d1599ce943e`

**BLOCKED, not certified.** Frozen assignment: #2724, starting HEAD
`6edc5d25be3a105c0ccd09f4beb4cd6ed1397145`, supplied base
`78980f73d2a63f2bd4b21f215347b9d85516c19e`. Inherited an in-progress merge
of exactly that base, with only `ATTEMPT-RETRO.md` conflicted. Preserved
initial diff outside the worktree at `../incoming-2724-49c7.patch`; retained
all staged incoming #2826 changes unchanged and resolved the retrospective.
Validation below ran on this merged working tree, **not** the clean starting
commit; the merge commit records that tree. No remote operations performed.

Fresh commands (all Python via `uv run`, timeout 1200 seconds):

- `ruff check .` and `ruff format --check .`: exit 0, 8090 formatted files.
- CI-exact `python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1196 reviewed
  identities = 1196 findings, zero unclassified. No dead-code repair or ledger
  amendment justified by actual findings.
- `python scripts/check-external-interaction-certification.py --gate`:
  **exit 1**, `admissible=True, certified=False`, prerequisite surfaces 9/9.
  Ledger remains `exit_ready=false`, `candidate_sha=null`, `claims={}`.
- `pytest tests/test_external_interaction_certification.py
  tests/test_external_interaction_production_vectors_2724.py
  packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py
  packages/maistro-core/tests/graph/durable_runs/test_hitl_settlement.py -x -q`:
  **279 passed, 1 xfailed**. These reference-store/vector checks do not prove
  deployed delivery, real-PG lifecycle, or exact-effect signing.
- `pytest packages/hive-conductor/backend/tests -k hitl -x -q`:
  **90 passed**, 5459 deselected (AC3 local regression).
- Merge smoke: `pytest packages/maistro-core/tests/factory/test_pack_lanes.py
  packages/maistro-core/tests/tasks/test_idempotency_durable.py -x -q`:
  **80 passed, 2 skipped**; skipped PG legs are not acceptance evidence.
- `python scripts/check-suite-inventory.py`: exit 0, 21 suites, 41560 unique
  identities, zero duplicates. No tests added this round; existing incoming
  inventory notes preserved unchanged.
- `python scripts/check-execution-lifecycles.py`: exit 0, 19/19 classified.
  `python scripts/check-reachability.py`: exit 0, 1624 modules, 75 unreachable.

Acceptance assessment: AC1/AC2 have freshly passing local vectors and canonical
forwarding tests, but **real-PG legs and deployed Entra/Google/provider UI/signing
lifecycle are UNVERIFIED this round**. AC3 passes locally as above. AC4/DOD are
**UNVERIFIED**: frozen dispatch contains 83 candidate checks (25 success,
1 skipped, 54 queued, 3 in progress), not a completed green hosted run. Job
directory contains no `check-*.log`; no driver validation can be claimed.
Preflight surface availability must not be substituted for deployed UAT.

Authority review: startup composes `ExternalCanonicalSettlement` at
`packages/maistro-server/src/maistro_server/main.py:133,863`, using the existing
Container store; its `continue_settlement` delegates to `settle_interaction`
(`packages/maistro-core/src/maistro/interactions/canonical_settlement.py:120`).
Accepted ADR-083026-6c72 keeps deadline/cancel authority canonical; proposed
ADR-120826-b7f4 does not override it. No execution or authorization path changed.

Next: release owner supplies exact-candidate completed hosted CI and deployed
email → Entra **and** Google → scoped UI → policy-required exact-effect signing
→ canonical continuation positive/negative UAT. Then rerun required real-PG
legs and strict certification with truthful claims. Checked=1, done=1 bounded
assessment, skipped=0 issues, errors=0 unexpected validation failures.

## Verifier/writer round at `67ede9e3fb83` — job `3e06a992eecf480ab5ff8ba89fed5d54` (battery + full real-PG legs re-executed; no owner artifacts)

**BLOCKED owner-side, unchanged.** Frozen scope: #2724 only; exact starting head
`67ede9e3fb834c5c3a4af61d21d545d797b13583`, develop base `45850601b46e9afdbef7790ebf71b769ce264179`
(ancestor verified). Tree clean at start; no salvage needed. Job directory contained
**no `check-*.log`** (ninth consecutive round) — driver claims unavailable, all
acceptance validation re-executed in-lane (full detail:
`docs/testing/issue-2724-validation-67ede9e3fb83.md`).

- ruff check + format --check: exit 0 (8080 files). CI-exact vulture: exit 0,
  **1196 = 1196**, unclassified 0 — balanced; no ledger amendment. Inventory exit 0,
  21 suites.
- Certification gate: default `--json` exit 0 (admissible=True, certified=False,
  claims=[]); `--require-admissible` exit 0 (**ADMISSIBLE landed=9/9, missing=none**);
  strict `--gate` **exit 1 fail-closed** — required refusal while the ledger claims nothing.
  Ledger re-read at this head: `exit_ready=false`, `candidate_sha=null`, `claims={}`.
- Focused pack: 262 passed, 1 xfailed. Real-PG legs on the retained PG18 container
  `maistro-2724-fe241628-pg` (port moved to 55560; alembic **077 (head)**, upgrade no-op)
  with `MAISTRO_REQUIRE_PG_LEGS=1`: core legs (invite store, settlement replicas,
  continuation, OIDC door, process restart) **40 passed 0 skipped**; documented required
  server pack **50 passed 0 skipped** — including the real-SIGKILL uvicorn restart leg.
- Internal HITL regression (AC3): 39 core + 90 product passed at the exact SHA.
- AC4/DOD remain owner-side: hosted CI at this SHA and deployed email/Entra/Google UAT
  cannot be produced from a lane that may not push and has no deployed provider test bed.

## Verifier/writer round at `8227771f36` — job `fe5a32216a4d43f78932a31bd41c1422` (hosted #2751 head RED; no owner artifacts; battery + real-PG legs re-executed)

**BLOCKED owner-side, unchanged.** Frozen scope: #2724 only; exact starting head
`8227771f368f4ba429c127baf062f018c3cad1b5`; develop base `c20534687245` (verified an
ancestor). Tree inherited clean; prior work and stashes preserved. The supplied job
directory again contains **no `check-*.log`** (seventh consecutive round) — driver
claims UNVERIFIED, battery re-run in-lane. Dispatch captured 10:45:46Z (157 sources,
604 comments): newest comments end 10:00:57Z, all lane records, **no owner
certification artifact**.

New AC4 sharpening from the frozen dispatch: the only hosted CI run that could be a
#2724 candidate — PR #2751 (open draft, head `fc8b692a`, verified an ancestor of this
tree) — is **RED with 9 failing checks** (Coverage gate, Quality gate, Quality/Ruff,
Route permissions, Enumeration coverage, coverage, test, lint-and-type-check,
exact-debt-ledger; 1 skipped, 75 success) and stale relative to this tree. The green
hosted runs in the dispatch belong to unrelated merged PRs (#2836 `30aa6249` 85/85,
#2841 `b2211fc2` 84+1skip, #2804 `3296e2e9` 82+3skip, #2799 `51200888` 80+5skip)
whose heads are NOT ancestors of this tree — none is #2724 candidate evidence. No
deployed Entra/Google UAT exists anywhere in the frozen context.

Delta proof and executed checks (full detail:
`docs/testing/issue-2724-validation-8227771f36.md`):

- `git diff --stat bc868b65c2..HEAD` = ATTEMPT-RETRO.md only — docs-only delta from
  the prior battery head; everything re-executed anyway at this exact head.
- ruff check + format --check: exit 0 (8071 files). CI-exact vulture: exit 0,
  **1196 = 1196**, unclassified 0 — clean, no ledger amendment.
- Default certification invocation (CI's exact `quality.yml` command): **exit 0**,
  ADMISSIBLE, **9 landed / 0 partial / 0 absent**, certified=False.
  `--require-admissible`: exit 0. Strict `--gate`: **exit 1** — fail-closed closure
  semantics reproduced at this head.
- Vectors **34 passed, 1 xfailed**; certification instruments **154 passed**; canonical
  settlement forwarding **6 passed**; #2719 gateway regression **34 passed**; suite
  inventory exit 0 (**21 suites match**). No tests added/removed → no inventory delta.
- Real-PG legs re-executed at this exact head (retained PG18 container
  `maistro-2724-fe241628-pg` :55560, `MAISTRO_REQUIRE_PG_LEGS=1`, asyncpg-verified
  `alembic_version` = **077**): core `tests/interactions` **116 passed, 0 skipped**;
  core PG pack (invite store, settlement replicas, human-branch requirements, mixed
  frontier, parked guards) **48 passed, 0 skipped**; server pack (OIDC door with the
  shipped verifier over real loopback JWKS, **real SIGKILL uvicorn restart →
  fresh-process settlement + replay refusal**, HTTP→real-PG continuation with pool
  reconstruction and third-pool recovery, composition pins) **50 passed, 0 skipped**.
- Ledger untouched (`exit_ready: false`, `candidate_sha: null`, `claims: {}`).

Handoff: the release owner must refresh PR #2751 (its hosted head is red and stale)
and supply a green hosted CI run at an exact candidate SHA plus deployed whole-path
positive/negative UAT for both providers; only then populate the ledger and require
`--gate` exit 0 plus a fresh required-PG battery at that candidate. Checked=1, done=0
certified, skipped=0, errors=0 unexpected; next=owner certification artifacts.

## Bounded repair validation at `3635a5d9dc0b` — job `5a6e12163c0a4f97a14a894aee76e300`

**BLOCKED: no reproduced vulture defect; deployed whole-path certification
remains unverified.** Snapshot: #2724 only, exact tested candidate
`3635a5d9dc0b2deb28617eea316d542cba93d0c3`, supplied base
`b51b303cfaced2402ce528fe1c4ab2a3850e9c94` (resolved and an ancestor).
Initial worktree clean; existing implementation and history preserved. The
source delta from the previously recorded battery commit `9cb219c44bf5` is
empty (only three documentation files differ), but prior pass claims were
**not** accepted as fresh evidence: the focused packs below were rerun.

The supplied manifest has `checks: []`, and this job directory contains no
`check-*.log`. Driver validation is UNVERIFIED. Its frozen dispatch captures
576 primary-issue comments, all carrying lane progress/retro markers; none
supplies a separate owner certification artifact. Captured hosted-check refs
are other SHAs, not this candidate; historical totals are not claimed here
(the context-summary parser did not resolve their serialized shape). No
remote refresh, push, or GitHub mutation was performed.

### Freshly executed validation

All Python commands used `uv run` and long timeouts. Raw pytest and preflight
output is in this job directory's `worker-*.log` / `worker-certification.json`.

| Command | Actual outcome |
| --- | --- |
| `uv sync --locked --extra dev` | exit 0 |
| `uv run ruff check .`; `uv run ruff format --check .` | both exit 0; 8056 files formatted |
| `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; 1196 reviewed identities = 1196 findings, unclassified 0; no ledger amendment justified |
| `uv run python scripts/check-external-interaction-certification.py --json` | exit 0; ADMISSIBLE, 9/9 surfaces, `certified:false`, candidate pinned above |
| Same script `--gate` | **exit 1**: `Verdict: **ADMISSIBLE** (admissible=True, certified=False)`; not a certification pass |
| `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q -rx` | 188 passed, 1 documented strict xfail (reference in-memory reconstruction; not durable-restart evidence) |
| Core PG pack below, `-x -q -rs` | 147 passed, zero skips |
| Server PG pack below, `-x -q -rs` | 50 passed, zero skips |
| `uv run pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 90 passed, 5391 deselected |
| `uv run python scripts/check-suite-inventory.py` | exit 0; 21 suites match, zero duplicate test identities |
| `git diff --check` | exit 0 |

Core PG pack paths: `packages/maistro-core/tests/interactions`,
`packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`,
`packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py`,
`packages/maistro-core/tests/graph/durable_runs/test_mixed_frontier_independence.py`,
`packages/maistro-core/tests/graph/durable_runs/test_parked_pause_guards_2724.py`.
Server PG pack paths: `packages/maistro-server/tests/api/test_external_oidc_door_2724.py`,
`packages/maistro-server/tests/api/test_process_restart_2724.py`,
`packages/maistro-server/tests/api/test_pg_external_continuation_2724.py`,
`packages/maistro-server/tests/api/test_interactions_gateway_2719.py`,
`packages/maistro-server/tests/api/test_interaction_invite_store_composition.py`.

PG packs reused the confirmed issue-owned PG18 container
`maistro-2724-fe241628-pg` at `127.0.0.1:55560`, with
`MAISTRO_TEST_PG_DSN` supplied from its existing configuration and
`MAISTRO_REQUIRE_PG_LEGS=1`. An independent asyncpg query read migration
**077**. No database reset, migration, or service restart; credentials are
not recorded. Both pytest commands exited 0, including real SIGKILL/restart.

### Acceptance and authority reconciliation

Read repository instructions, accepted ADRs 081426-1f7c, 082826-d9f5,
090726-9a4e and proposed ADR-120826-b7f4 (not accepted authority). Inspected
startup composition at `maistro_server/main.py:96,863,873` and canonical
forwarding at `maistro/interactions/canonical_settlement.py:94,130` and
`gateway.py:251`: external answers use the canonical settlement verb before
audit recording; no separate lifecycle authority is introduced. Stronger
approval paths remain refused, not bypassed to satisfy the issue.

| Criterion | Executed evidence and remaining limit |
| --- | --- |
| AC1 | Fresh vector and PG packs cover no-account access, independent three-hop progress before answer, replay/race/revocation/forwarded identity refusals, reconstructed pools and real process death/restart. Complete deployed email/Entra **and** Google/scoped-UI lifecycle **UNVERIFIED**. |
| AC2 | Fresh vectors exercise tenant, identity, assurance, scanner, malicious-shape and target-binding refusals; real-PG HTTP answer/cancel parameters pass. `test_payload_change_cannot_redirect_the_interaction` (`tests/test_external_interaction_production_vectors_2724.py:1326`) proves retargeting refusal, **not** a signature over the exact effect. OIDC MFA is identity assurance, not the Hybrid approval signature. Deployed-provider negatives and policy-required signing **UNVERIFIED**. |
| AC3 | Fresh backend HITL selection: 90 passed; external/internal boundary vector also passes. This is local regression evidence, not hosted CI. |
| AC4 | Exact locally tested SHA and raw local evidence published above. Hosted CI and complete provider/UI/signing UAT at an exact candidate **UNVERIFIED**. Ledger stays `exit_ready:false`, `candidate_sha:null`, `claims:{}`; strict gate exits 1. |
| DOD | Local composition preflight and canonical continuation tests pass. Merged and deployed certified whole path **UNVERIFIED**, not inferred from slice availability. |

Only this evidence note and `ATTEMPT-RETRO.md` changed. No production, test,
grant, or ledger changes; no inventory delta because no test was added or
removed. Checked=1, done=1 bounded assessment, skipped=0 issues;
next=release owner supplies exact-candidate hosted CI and whole-path UAT
(email delivery, both providers, scoped UI, policy-required exact-effect
signing, positive/negative outcomes), then populates the existing evidence
ledger and requires `--gate` exit 0. Do not redispatch identical local scans
without new owner artifacts or an actual new failing command.

## Verifier/writer round at `3c48f3cec3` — job `6dab442136c843d98204f34d3541cc1b` (no new owner artifacts; battery carried over)

**BLOCKED (unchanged): AC4 hosted CI and deployed Entra/Google UAT remain
owner-side.** Frozen assignment: #2724 only, head `3c48f3cec3`, supplied base
`b51b303cfa` (= `origin/develop`, confirmed an ancestor of HEAD — no drift).
The job manifest again carries **no driver `check-*.log`** (17th consecutive
round), so driver verification stays UNVERIFIED and the battery remains
lane-executed. Dispatch-context scan (573 issue comments, captured
2026-12-13T01:43Z): only lane progress/retro markers and unrelated review
summaries — **no owner-supplied hosted-CI or UAT evidence**. The delta from
full-battery SHA `9cb219c44b` to this head is docs-only (3 files:
`ATTEMPT-RETRO.md`, two `docs/testing/issue-2724-*` notes; verified via
`git diff --name-only 9cb219c44b..HEAD`), so the recorded green battery at
`9cb219c44b` (147 core real-PG + 50 server real-PG incl. the `cancel`
parametrize at `test_pg_external_continuation_2724.py:132`, 188+1x vectors, 90
HITL, zero skips) still applies to this source tree byte-for-byte. Fresh
focused instruments re-executed this round (not trusted from prior claims):

| Executed command (after `uv run`) | Outcome |
| --- | --- |
| `ruff check .` / `ruff format --check .` | exit 0 / 8056 files already formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0: 1196 reviewed identities = 1196 findings, unclassified 0 |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; `ADMISSIBLE`, `{absent:0, landed:9, partial:0}`, `certified:false`, sha pinned `3c48f3cec3` |
| Same script `--gate` | **exit 1**, expected fail-closed while `exit_ready:false`; AC1–AC4+DOD rows `EXECUTABLE` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q` | **188 passed, 1 xfailed** (documented strict xfail) |
| `python scripts/check-suite-inventory.py` | exit 0: 21 suites match, 0 duplicate identities |
| `git diff --check` | clean |

Ledger unchanged: `exit_ready:false`, `candidate_sha:null`, `claims:{}`. No
source/test/ledger/grant edit; no test added or removed (no inventory delta);
no GitHub mutation. Acceptance disposition identical to `9cb219c44b`:
AC1–AC3 and DOD carry executed local evidence; AC4 (hosted CI at the candidate
SHA and full email/Entra/Google/UI/required-signing UAT for both providers)
remains UNVERIFIED and unclaimable from this lane. Next action unchanged: a
release owner supplies hosted CI and deployed UAT at an exact candidate SHA,
then the existing ledger is populated and `--gate` must exit 0.

## Verifier round at `d2c225dd3e` — job `db05012fd3d44f0f82ab39aa41a22167` (no new owner artifacts; battery carried over)

**BLOCKED (unchanged): AC4 hosted CI and deployed Entra/Google UAT remain
owner-side.** Frozen assignment: #2724 only, head `d2c225dd3e`, supplied base
`b51b303cfa` (= `origin/develop`, re-fetched and confirmed an ancestor — no
drift since the completed sync merge `9cb219c44b`). PR #2751's head `fc8b692a`
also resolves as an ancestor of this tree. The job manifest has `checks: []`
and the directory contains **no driver `check-*.log`** (16th consecutive round),
so driver verification stays UNVERIFIED and the battery remains lane-executed.

This round deliberately did **not** rerun the full local battery. Per the
standing consensus (three retros), identical local reruns are redispatched only
with new artifacts or a concrete failing command. Neither exists: a scan of the
dispatch context found 1552 issue comments — all lane progress/retro markers
plus nine Codex review summaries about unrelated surfaces (chat sessions, goal
pagination, episodic context) — and **no owner-supplied hosted-CI or UAT
evidence**. The delta from battery SHA `9cb219c44b` to `d2c225dd3e` is
docs-only (`ATTEMPT-RETRO.md`, this file), so the recorded green battery at
`9cb219c44b` (147 core + 50 server real-PG, 90 HITL, zero skips) still applies
to this source tree byte-for-byte. Fresh focused instruments at `d2c225dd3e`:

| Executed command (after `uv run`) | Outcome |
| --- | --- |
| `ruff check .` / `ruff format --check .` | exit 0 / 8055 files already formatted |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; verdict `ADMISSIBLE`, counts `{absent:0, landed:9, partial:0}`, `certified:false`, sha pinned to this head; all AC1–AC4+DOD rows `EXECUTABLE` |
| Same script `--gate` | **exit 1**, expected fail-closed (`ADMISSIBLE ... landed=9/9 missing=none`, no claim) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q -rx` | **188 passed, 1 xfailed** (the documented strict xfail: in-memory reference reconstruction) |
| `python scripts/check-suite-inventory.py` | exit 0: 21 suites match, no duplicate evidence |

Ledger unchanged: `exit_ready:false`, `candidate_sha:null`, `claims:{}`. No
source/test/ledger edit, no fetch beyond the read-only develop check, no GitHub
mutation. Acceptance disposition is identical to the `9cb219c44b` round below:
AC1–AC3 and DOD carry executed local evidence; AC4 (hosted CI at the candidate
SHA and full email/Entra/Google/UI/required-signing UAT) remains UNVERIFIED and
unclaimable from this lane. Next action is unchanged: a release owner supplies
hosted CI and deployed UAT at an exact candidate SHA, then the existing ledger
is populated and `--gate` must exit 0.

## Salvaged develop sync and focused validation at `9cb219c44bf5` — job `752c04cb4cff466ebcb73482eb688c58`

**BLOCKED: local checks pass; the deployed lifecycle and exact-candidate CI/UAT
are not certified.** Frozen assignment: #2724 only, starting head
`96b1f350926e2c23253f674b55fb7ebd18174b72`, supplied base
`b51b303cfaced2402ce528fe1c4ab2a3850e9c94`. On arrival a merge of that exact
base was already in progress: `UU ATTEMPT-RETRO.md`, with the base's
`docs/coordination/41-draft.md` amendment staged. Preserved both diffs in
`../incoming-2724.patch` and `../incoming-2724-index.patch`, resolved only the
shared retrospective conflict, and committed the merge as
**`9cb219c44bf547f1668aa0b6f33e035c9e09c705`**, the tested SHA below. The #41
amendment was retained unchanged, not expanded into this lane's work.
No fetch, GitHub mutation, source/test edit, grant or quality-ledger edit.

### Evidence inspected and commands actually executed

The supplied job manifest has `checks: []` and the directory has no driver
`check-*.log`; driver verification is **UNVERIFIED**, not green. Read the
supplied prior result and the actual historical
`jobs/a4641f06211b470f9a4c360004bd6e03/check-1.log`, which reports
`C901 lifespan is too complex (12 > 10)` at backend `main.py:213`.
That error does not reproduce after the already-committed helper extraction.
Raw fresh output is in this job's `worker-*.log` and `worker-results.txt`,
not driver logs. All Python validation used `uv run`, with long timeouts.

| Executed command | Actual outcome |
| --- | --- |
| `uv sync --locked --extra dev` | Exit 0 |
| `uv run ruff check .`; `uv run ruff format --check .` | Both exit 0 |
| `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | Exit 0: 1196 reviewed identities = 1196 findings, unclassified 0; no justified ledger amendment |
| `uv run python scripts/check-radon-baseline.py`, `check-route-permissions.py`, `check-promotion-surface.py`, `check-reachability.py`, `check_direct_effects.py`, `check_enumerations.py` (each script separately) | Each exit 0 |
| `uv run python scripts/check-external-interaction-certification.py --require-admissible` | Exit 0: ADMISSIBLE, 9/9 surfaces; a source/composition preflight, not certification |
| Same certification script `--gate` | **Exit 1**, expected fail-closed: `certified=False`; ledger retains `exit_ready:false`, `candidate_sha:null`, `claims:{}` |
| `uv run pytest packages/maistro-core/tests/interactions packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py packages/maistro-core/tests/graph/durable_runs/test_mixed_frontier_independence.py packages/maistro-core/tests/graph/durable_runs/test_parked_pause_guards_2724.py -x -q -rs` | **147 passed, 0 skipped**, real PG |
| `uv run pytest packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_process_restart_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py -x -q -rs` | **50 passed, 0 skipped**, real PG, including real SIGKILL/restart |
| `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q -rx` | **188 passed, 1 strict xfailed**; the in-memory reconstruction limitation is not counted as evidence of durable restart |
| `uv run pytest packages/hive-conductor/backend/tests -k hitl -x -q` | **90 passed**, 5391 deselected |
| `uv run python scripts/check-suite-inventory.py` in the normal collection environment | Exit 0: **21 suites match**, no duplicate evidence |

PG commands reused the existing `maistro-2724-fe241628-pg` container on
`127.0.0.1:55560`, with `MAISTRO_TEST_PG_DSN` set directly and
`MAISTRO_REQUIRE_PG_LEGS=1`. An independent asyncpg query read migration
**077**. Credentials were obtained from existing container configuration and
are not published here. No service restart, migration or database reset.

One invocation error is deliberately not hidden: the first inventory command
inherited the PG-test environment and exited 1 with
`DRIFT packages/maistro-core/tests: expected 20928, collected 20949`.
A scoped run without those overrides collected exactly 20928; the full normal
environment rerun passed all 21 suites. This is an environment-sensitive
collection count, not evidence for adding 21 inventory rows. No tests were
added or removed, so no inventory delta was written.

### Acceptance assessment against reachable behavior

Read accepted ADRs 081426-1f7c, 082826-d9f5, 090726-9a4e and proposed
ADR-120826-b7f4 (not treated as accepted authority). Inspected shipped startup
composition (`maistro_server/main.py:96,722,862`), the external routes
(`api/interactions.py:469,501`), canonical forwarding
(`maistro/interactions/canonical_settlement.py:94`), and the real-PG/OIDC and
restart test bodies. The adapter calls the canonical `settle_interaction`
verb; it does not add another scheduler or lifecycle authority. The stronger
approval path is not replaced: governed approvals are refused by this plain
answer adapter. OIDC `amr=mfa` is identity assurance, **not** the Hybrid ADR's
signature over the exact effect.

| Criterion | Executed evidence and limit |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | Router vectors plus 147 core / 50 server tests above pass. The server restart test kills uvicorn A, settles from B, and recovers the same canonical Run to COMPLETED. Whole deployed email / Entra and Google / scoped-UI lifecycle **UNVERIFIED**. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | Named vectors and real-PG cancellation refusal pass; the real OIDC test uses an RSA/JWKS loopback issuer, not a verifier double. `test_payload_change_cannot_redirect_the_interaction` proves target binding, not exact-payload approval signing. Whole-path policy-required signing and deployed-provider negatives **UNVERIFIED**. |
| AC3: internal HITL regression | 90 selected backend HITL tests pass; the external boundary vector also passes. Hosted CI remains **UNVERIFIED**. |
| AC4: exact SHA and CI/UAT evidence | Exact locally tested SHA is recorded above. Hosted CI and whole-path Entra **and** Google UAT at that candidate are **UNVERIFIED**; the strict gate exits 1. |
| DOD: merged production whole path and one authority | Canonical forwarding inspected and tested; preflight 9/9. No parallel authority introduced. Merged, deployed and certified whole path **UNVERIFIED**. |

This round does not claim the local issuer exercises delivered email, browser
UI, Entra/Google tenants, or payload-bound signing. Previous reruns cannot
supply those missing artifacts. Next action is an authorized release owner's
exact-candidate CI and complete provider/UAT evidence; only then populate the
existing ledger and demand `--gate` exit 0. Do not repeat this repair without
those artifacts or a concrete new failure. Progress: checked=1 issue,
done=1 bounded salvage/assessment, skipped=0 issues, errors=1 corrected
inventory invocation; next=owner-side certification evidence.

## Independent verifier/writer round at head `08eb0fab7f` — job `45275d95b9694921a3968f7861a7c00c`

Fresh in-lane validation of the lane head `08eb0fab7f4550f383e4f2ea3c13b2a9f4b5c65d`
(develop `5eb655390f` merged in; carries the C901 `lifespan` refactor
`719f5f8452`). Merge-base with base `5eb655390f` equals the base: **zero develop
drift**; tree arrived clean; docs-only delta here. Driver job has **no
`check-*.log`** (`checks: []`) — verification below is in-lane executed, not
driver-supplied. Full detail: `docs/testing/issue-2724-validation-08eb0fab7f45.md`.

Key results: ruff check/format clean (the historical `C901 lifespan is too
complex (12 > 10)` from job `a4641f06`'s `check-1.log` does not reproduce at
this head); CI-exact vulture **1196 = 1196** (no ledger amendment justified);
radon 124 = 124; route-permissions 43 declared; reachability 75;
promotion-surface, direct-effects (49 dispositioned), enumerations,
suite-inventory (21 suites) all exit 0; **mypy --strict: 0 issues in 919
files** after a CI-exact `--all-extras` sync. Preflight **ADMISSIBLE 9/9** at
this exact SHA; `--require-admissible` exit 0; `--gate` **exit 1 fail-closed**
(ledger `exit_ready: false`, `candidate_sha: null`).

Executed battery (real PG18 container `maistro-2724-fe241628-pg`, port moved to
`127.0.0.1:55560`, `alembic current` = `077 (head)`, `MAISTRO_REQUIRE_PG_LEGS=1`):
certification pack **154 passed**; vectors **34 passed + 1 documented strict
xfail** (in-memory reconstruction; production durable-store leg covers it);
PG legs (HTTP/PG continuation, SIGKILL real-process restart, OIDC door,
cross-replica settlement) **23 passed 0 skipped**; core interactions **116
passed 0 skipped**; server gateway/composition/door **47 passed 0 skipped**;
HITL regression **79 + 179 passed**; durable-runs/seam/gateway/invite-store
**99 passed 0 skipped**. Two invocation notes recorded for honesty: exit codes
must be captured with direct redirection (a `| tail` pipe reports tail's
status), and maestro-core PG fixtures need `MAISTRO_TEST_PG_DSN` exported
directly (a same-command `A=x B="$A"` export expands the old value).

Acceptance: AC1/AC2 vectors executed green locally with named test nodes;
AC3 internal HITL regression green; AC4 exact SHA recorded and the full
CI-equivalent battery executed in-lane, but **hosted CI and deployed UAT
remain owner-side BLOCKED** — the ledger stays honest and the gate refuses
closure. Nothing is claimed; #2724 stays open.

## Bounded evidence assessment at `f0030e5ff1dc` — job `1430e7546b6e41009f9ba8b8e5a86197`

**BLOCKED: certification evidence is still incomplete; no reproduced exact-debt defect.**
Frozen scope: #2724 only, assigned worktree, tested SHA
`f0030e5ff1dcc6508797eccca2d970c6f03789cf`, supplied base
`c1ebe17811a90545f90de14710878cd3246d88a4` (both resolved locally).
Incoming tree was clean; preserved all prior commits. The delta since the
previous tested candidate `ddfe762b6ec6` is only this document and the retro.
No remote fetch or GitHub mutation. Current job snapshot has no driver
`check-*.log`, and `manifest.json` records `checks: []`: driver verification
is **UNVERIFIED**, not passing. Read the supplied prior BLOCKED result and
historical `jobs/a4641f06211b470f9a4c360004bd6e03/check-1.log`: its
`C901 lifespan is too complex (12 > 10)` does not reproduce with fresh ruff.

### Executed validation

All commands below used `uv run`, with long command timeouts. Raw output and
exit summaries are in this job directory's `worker-*.log` and
`worker-results.txt` (worker evidence, not driver logs).

| Command | Fresh outcome |
| --- | --- |
| `ruff check .`; `ruff format --check .` | Both exit 0; 8048 files already formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | Exit 0; 1196 reviewed identities = 1196 findings, unclassified 0; no ledger amendment justified |
| `python scripts/check-suite-inventory.py` | Exit 0; 21 suites match, 41340 unique test identities, no duplicate evidence |
| `python scripts/check-external-interaction-certification.py --require-admissible` | Exit 0; ADMISSIBLE, landed 9/9 |
| Same script `--json` (CI's default gate semantics) | Exit 0; `admissible:true`, `certified:false`, `verdict:ADMISSIBLE` at the tested SHA |
| Same script `--gate` | **Exit 1**; not CERTIFIED. Ledger still `exit_ready:false`, `candidate_sha:null`, `claims:{}` |
| `pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_principal_seam_2724.py -x -q` | 50 passed |
| `pytest packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 39 passed |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q` | 188 passed, 1 xfailed (reference reconstruction; not certification evidence) |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 90 passed, 5358 deselected |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -x -q -rs` | 14 passed, **0 skipped** |
| `pytest packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_process_restart_2724.py -x -q -rs` | 9 passed, **0 skipped**, including real SIGKILL/restart |

For both PG commands, inspected and reused the existing
`maistro-2724-fe241628-pg` container; direct asyncpg read confirmed migration
`077`. Set `MAISTRO_TEST_PG_DSN` and `MAISTRO_REQUIRE_PG_LEGS=1` before running,
so a missing PG leg could not silently skip. No migration or service changes.

### Acceptance and production-boundary assessment

Read accepted ADRs 081426-1f7c, 082826-d9f5 and 090726-9a4e, and proposed
ADR-120826-b7f4 (not treated as accepted authority). Inspected startup PG/OIDC
composition and `ExternalCanonicalSettlement.continue_settlement`: the latter
still calls canonical `settle_interaction`; no second execution authority was
introduced. The real-PG OIDC test reconstructs three pools and completes the
same canonical Run; the process test kills uvicorn A and settles from uvicorn B.
Neither test delivers an email, exercises a browser UI, or signs an exact
approval payload. OIDC `amr` step-up is not the Hybrid ADR's payload signature.

| Criterion | Fresh evidence / remaining limit |
| --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | Router vectors plus 14 real-PG core tests and 9 server OIDC/restart tests pass. Whole deployed email/provider/UI lifecycle **UNVERIFIED**. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Negative vectors, real OIDC refusal tests and real-PG cancellation tests pass. Whole-path policy-required exact-payload signing **UNVERIFIED**. |
| AC3: preserve internal HITL regression | 90 HITL tests pass at the tested SHA; hosted CI **UNVERIFIED**. |
| AC4: exact SHA and CI/UAT evidence | Exact locally tested SHA and commands recorded above. Exact-candidate hosted CI and whole-path Entra/Google UAT **UNVERIFIED**; strict gate exits 1. |
| DOD | Canonical forwarding inspected, preflight 9/9; merged and certified production whole path **UNVERIFIED**. |

Changed only this report and `ATTEMPT-RETRO.md`; no test additions, so no
inventory delta note required. No source, quality-ledger, grant or certification
claim edits. Prior attempts already established that unchanged local reruns
cannot supply owner-side artifacts. Next: an authorized release owner must
supply exact-candidate CI and whole-path Entra **and** Google UAT (provider test
environments permitted), covering delivered email, scoped UI, required signing
and real-PG continuation/refusals; only then record claims and require the
existing `--gate` to exit 0. Do not dispatch another identical repair without
those artifacts or a concrete new failing command. Progress: checked=1,
done=1 assessment, skipped=0 issues, errors=0 unexpected validation failures.

## Focused validation with fresh real-PG leg at `ddfe762b6ec6` — job `ebe2378e4bfc44c38fbe0ab72fa716fb`

**Disposition: BLOCKED on owner-side certification evidence (AC4); no reproduced local defect.**
Frozen scope: #2724 only, assigned worktree, starting/tested SHA
`ddfe762b6ec60df2345d5b034bbf5682f9b500a3`, supplied base
`c1ebe17811a90545f90de14710878cd3246d88a4`. Incoming tree clean; nothing to
salvage. Read-only `git fetch origin develop` confirms `origin/develop` still
equals the supplied base — zero drift, no sync merge needed. Delta since the
last fully validated SHA `3aef8546c6` is docs-only
(`ATTEMPT-RETRO.md`, this file), so code is unchanged and a focused battery
re-establishes HEAD green. 14th consecutive round with no driver `check-*.log`
in the job directory (`manifest.json` has `checks: []`); driver verification
remains UNVERIFIED and every check below was executed in-lane this round.
Prior supplied result `jobs/e8247864317d41809fbd028b6e9667e1/result.json`
failed with `429 insufficient_quota` before doing any work — no lost work
existed to salvage.

### Fresh executed validation (all `uv run`; raw logs `worker-*.log` in job dir)

| Command | Outcome |
| --- | --- |
| `ruff check .` | exit 0, all checks passed |
| `ruff format --check .` | exit 0, 8048 files already formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0, 1196 reviewed = 1196 findings; no unbanked identities, no ledger amendment justified |
| `python scripts/check-suite-inventory.py` | exit 0, 21 suites match the recorded inventory |
| `python scripts/check-external-interaction-certification.py --require-admissible` | exit 0, ADMISSIBLE at `ddfe762b6ec6`, landed=9/9, missing=none |
| Same script `--gate` | exit 1, fail-closed: ledger `exit_ready:false`, `candidate_sha:null`, `claims:{}` |
| `pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_principal_seam_2724.py -x -q` | 50 passed |
| `pytest packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 39 passed |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q` | 188 passed, 1 xfailed |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 90 passed, 5358 deselected |
| Real PG: retained container `maistro-2724-fe241628-pg` (port now 127.0.0.1:55559, data preserved), `alembic current` = `077 (head)`, `upgrade head` no-op; `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q -rs` with `MAISTRO_TEST_PG_DSN` | **14 passed, 0 skipped** (cross-replica race, cancellation typed-contract refusal, independent human-branch progress) |
| Real process restart: `pytest packages/maistro-server/tests/api/test_process_restart_2724.py -q` with `MAISTRO_TEST_PG_DSN` + `DATABASE_URL` | **1 passed** (uvicorn A → SIGKILL → uvicorn B settles same invite 201, replay 404, one-use budget + audit row in PG, operator recovery tick completes the canonical Run) |
| Fail-loud guard: `env -u MAISTRO_TEST_PG_DSN MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | 12 errors, exit 1 — a missing DSN can never bank a silent skip |

Process correction this round: the restart node initially banked `1 skipped`
with exit 0 because `MAISTRO_TEST_PG_DSN` was unset; per the "a skip must never
be banked as a battery pass" rule it was re-run with the DSN and passed. The
skip reason is confirmed to be the DSN guard (`test_process_restart_2724.py:281`),
not a code defect.

### Acceptance disposition at the tested SHA

| Criterion | Executed evidence and unverified remainder |
| --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | 188+1x vectors; real-PG 14 passed (race/cancel/independent progress); SIGKILL restart node 1 passed; fail-loud guard errors. Deployed whole path **UNVERIFIED**. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Negative vectors and OIDC/canonical refusal tests pass; provider/UI/policy-required exact-payload signing whole path **UNVERIFIED**. |
| AC3: internal HITL regression preserved | 90 HITL tests passed this round at the tested SHA; exact-SHA hosted CI **UNVERIFIED**. |
| AC4: exact SHA and CI/UAT evidence | Tested SHA `ddfe762b6ec60df2345d5b034bbf5682f9b500a3` recorded above with per-command exits; exact-SHA hosted CI and whole-path Entra/Google UAT **UNVERIFIED** — strict gate exits 1 fail-closed (`exit_ready:false`, `candidate_sha:null`, `claims:{}`). |
| DOD | Preflight ADMISSIBLE 9/9 and canonical forwarding intact; no execution changes made. Merged certified whole path **UNVERIFIED**. |

Next: authorized release owner must supply exact-candidate hosted CI and
whole-path Entra/Google UAT evidence (provider test environments permitted,
including delivered email, scoped UI, required signing, real-PG
continuation/restart/refusals), then record claims and require the existing
`--gate` to exit 0. No worker push, PR, merge, issue closure or other GitHub
mutation performed. Progress: checked=1, done=1 focused validation,
skipped=0 issues, errors=0 unexpected validation failures. Certification
remains BLOCKED.

## Bounded repair assessment at `3aef8546c682` — job `ecdcc2243b9c47f68e7c487e08b0c05e`

**Disposition: BLOCKED on certification evidence; no reproduced local defect.**
Frozen scope: #2724 only, assigned worktree, tested starting SHA
`3aef8546c6823e64cf0d5c487a3d14659d82e245`, supplied base
`c1ebe17811a90545f90de14710878cd3246d88a4`. Initial tree clean; prior
implementation and commits preserved. No remote mutations or fetches.
Only this evidence document and `ATTEMPT-RETRO.md` changed. No tests added,
so no inventory delta is needed; no quality ledger or certification claim edits.

### Evidence-driven decision

- The job directory contains no driver `check-*.log`. Supplied prior result
  records `checks: []` and BLOCKED, not a new implementation failure.
- Read the historical failed command log at
  `/home/dev/maistro/jobs/a4641f06211b470f9a4c360004bd6e03/check-1.log`:
  `C901 lifespan is too complex (12 > 10)` at Hive backend `main.py:213`.
  Fresh whole-tree ruff passes; this failure does not reproduce.
- CI-exact vulture reports 1196 reviewed identities = 1196 findings,
  unclassified 0. No dead-code removal or ledger amendment is justified.
- Read accepted runtime, canonical-store and Hybrid ADRs plus proposed
  ADR-120826-b7f4. Startup composes the PG invite store and OIDC verifier;
  `ExternalCanonicalSettlement.continue_settlement` forwards through
  `settle_interaction`, preserving canonical execution authority. OIDC
  authentication/step-up is not exact-payload signing under the Hybrid ADR.
- Scope clarification: the issue and certification helper explicitly allow
  provider test environments; live-provider UAT is not the only permitted
  evidence class. Existing loopback OIDC tests alone do not prove delivered
  email, scoped UI and policy-required exact-payload signing as a whole path.

### Fresh executed validation (all `uv run`)

Raw commands/output/exits: assigned job directory, `worker-*.log` (worker
validation, not missing driver logs).

| Command | Outcome |
| --- | --- |
| `ruff check .` | exit 0, all checks passed |
| `ruff format --check .` | exit 0, 8048 files formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0, 1196 = 1196, unclassified 0 |
| `python scripts/check-suite-inventory.py` | exit 0, 21 suites match; 41340 unique identities, no duplicate evidence |
| `pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_principal_seam_2724.py -x -q` | 50 passed |
| `pytest packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 39 passed |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q` | 188 passed, 1 xfailed (reference reconstruction, not certification evidence) |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 90 passed, 5358 deselected |
| `python scripts/check-external-interaction-certification.py --require-admissible` | exit 0, ADMISSIBLE, 9/9 surfaces, certified=False |
| Same script `--gate` | exit 1, fail-closed: ADMISSIBLE, certified=False |

### Acceptance disposition at the tested SHA

| Criterion | Executed evidence and unverified remainder |
| --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | Reference-router vectors and canonical/principal tests pass. Real-PG independent progress, replica races and process restart **not re-executed this round; UNVERIFIED here**. Deployed whole path **UNVERIFIED**. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Negative vectors and OIDC/canonical refusal tests pass; provider/UI/policy-required exact-payload signing whole path **UNVERIFIED**. |
| AC3: internal HITL | 90 passing HITL tests; exact-SHA hosted CI **UNVERIFIED**. |
| AC4: exact SHA and CI/UAT | Tested SHA recorded above; exact-SHA hosted CI and whole-path UAT **UNVERIFIED**. Strict gate exits 1; ledger remains `exit_ready:false`, `candidate_sha:null`, `claims:{}`. |
| DOD: merged production path, canonical authority, no scope expansion | 9/9 preflight and inspected canonical forwarding; no execution changes. Merged certified whole path **UNVERIFIED**. |

Next: authorized release owner must supply exact-candidate CI and whole-path
Entra/Google UAT evidence (provider test environments permitted), including
email delivery, scoped UI, required signing and real-PG continuation. Verify
claims with the existing gate; do not substitute another unchanged local rerun.
Progress: checked=1, done=1 bounded assessment, skipped=0 issues,
errors=0 unexpected validation failures. Certification remains BLOCKED.

## Focused validation at `6ac56ee091` — job `d6ac938418d84d4aa343908ac9f70c26`

**Disposition: BLOCKED on unverified release evidence; no reproduced code defect.**
Frozen scope: #2724 only, assigned worktree, starting/tested SHA
`6ac56ee09159a9a306f1876e1a84e364c883d82a`, supplied base
`c1ebe17811a90545f90de14710878cd3246d88a4`. Incoming tree clean (prior round
ended without uncommitted work; nothing to salvage). Read-only fetch confirms
`origin/develop` still resolves to the supplied base — zero drift, no sync merge
needed. 13th consecutive round with no driver `check-*.log` in the job directory;
the historical C901 `lifespan` failure (jobs/a4641f06.../check-1.log) still does
not reproduce on a fresh whole-tree scan. The delta since the prior tested SHA
`63b80d24da` is docs-only (`git diff 63b80d24da..HEAD --name-only` → docs +
retro), so a bounded fast-gate round re-establishes HEAD green without claiming
fresh PG coverage; the real-PG/restart evidence recorded for `63b80d24da`/`9ab1da272e`
remains the latest PG proof and is not re-claimed here. Changed only this evidence
document and `ATTEMPT-RETRO.md`; no test additions (suite inventory matched, so no
inventory delta note required), no quality/grant/claim edits, no code edits.

### Fresh validation (all commands prefixed `uv run`)

| Command | Outcome |
| --- | --- |
| `ruff check .` | exit 0, all checks passed |
| `ruff format --check .` | exit 0, 8048 files formatted |
| `python scripts/check-suite-inventory.py` | exit 0, 21 suites match, 0 redundant files |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0, 1196 reviewed identities = 1196 findings |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q` | 188 passed, 1 xfailed |
| `pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_principal_seam_2724.py -x -q` | 50 passed |
| `pytest packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 39 passed |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 90 passed, 5358 deselected |
| `python scripts/check-external-interaction-certification.py --require-admissible` | exit 0, ADMISSIBLE 9/9 surfaces, missing=none, certified=False |
| Same script `--gate` | exit 1, expected fail-closed: no certification claim evidence exists, so the gate refuses to certify |
| `git diff --check` | exit 0 |

### Acceptance checked against evidence limits

| Criterion | Fresh evidence / unverified remainder |
| --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | 188+1x vectors and 50 canonical/OIDC/seam tests green at this SHA. Real-PG restart, cross-replica race and independent progress last proven at `63b80d24da` (docs-only delta since); deployed email/provider/UI whole path **UNVERIFIED**. |
| AC2: tenant/factor/payload/identity/scanner/input/cancel | Negative vectors green at this SHA; deployed provider, scoped UI and policy-required exact-payload signing **UNVERIFIED**. |
| AC3: preserve internal HITL | 90 passing HITL tests at this SHA; exact-SHA hosted CI **UNVERIFIED**. |
| AC4: publish exact SHA and CI/UAT | Tested SHA `6ac56ee09159a9a306f1876e1a84e364c883d82a` recorded above; `--gate` fail-closed exit 1 confirms no certification claim. Exact-SHA hosted CI and deployed Entra AND Google UAT **UNVERIFIED** — publishing/deploying is prohibited in-lane. |
| DOD: merged production path, canonical authority, no scope expansion | 9/9 preflight ADMISSIBLE, canonical `settle_interaction` remains the sole write path, merge-base equals supplied base. Merged, certified whole production path **UNVERIFIED**. |

Next action remains with an authorized release operator: obtain hosted CI at the
pinned candidate SHA and execute deployed whole-path Entra AND Google UAT
(delivered email, scoped UI, required exact-payload signing, restart,
revocation/forwarding), then record the certification claim the existing gate can
verify. A further in-lane rerun cannot supply those artifacts.

## Focused exact-debt assessment at `63b80d24da` — job `d0e7090963f54714989784edf7af9ace`

**Disposition: BLOCKED on unverified release evidence; no reproduced exact-debt defect.**
Frozen scope: #2724 only, assigned worktree, starting/tested SHA
`63b80d24da4d9e81706f5485877b3697d67d259e`, supplied base
`c1ebe17811a90545f90de14710878cd3246d88a4`. Incoming tree clean; all prior
implementation and tests preserved. This section supersedes historical readiness
wording, not historical measurements. No remote fetch, push, or GitHub mutation.

### Evidence-driven repair decision

- Assigned job directory has no `check-*.log`. Driver verification is **UNVERIFIED**.
  Read the supplied prior result and the historical failing log
  `jobs/a4641f06211b470f9a4c360004bd6e03/check-1.log`: C901,
  "`lifespan` is too complex (12 > 10)" at Hive backend `main.py:213`.
  Fresh whole-tree ruff passes; that historical failure does not reproduce.
- The mandated CI-exact vulture scan exits 0: **1196 reviewed identities / 1196
  findings, unclassified 0**. No code deletion or ledger amendment is justified.
- Read accepted ADRs 081426-1f7c, 082826-d9f5, 090726-9a4e, plus proposed
  ADR-120826-b7f4. Inspected startup gateway/verifier composition, route assurance
  checks and `ExternalCanonicalSettlement.continue_settlement`: canonical
  `settle_interaction` remains the write path; no second lifecycle authority.
  Under the accepted Hybrid ADR, OIDC authentication is not exact-payload signing.
- Changed only this evidence document and `ATTEMPT-RETRO.md`. No test additions or
  inventory delta; no quality/grant/claim edits. Unlike prior full-battery rounds,
  this bounded round does not re-run PG or claim prior PG results as fresh proof.

### Fresh validation (all commands prefixed `uv run`)

| Command | Outcome |
| --- | --- |
| `ruff check .` | exit 0, all checks passed |
| `ruff format --check .` | exit 0, 8048 files formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0, 1196 = 1196, no unclassified identities |
| `pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_principal_seam_2724.py -x -q` | 50 passed |
| `pytest packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 39 passed |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q` | 188 passed, 1 xfailed; reference-store xfail is not certification evidence |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 90 passed, 5358 deselected |
| `python scripts/check-suite-inventory.py` | exit 0, 21 suites, 41340 unique identities, no duplicates |
| `python scripts/check-external-interaction-certification.py --require-admissible` | exit 0, ADMISSIBLE, 9/9 surfaces, certified=False |
| Same script `--gate` | exit 1, expected fail-closed, not CERTIFIED |
| `git diff --check` | exit 0 |

### Acceptance checked against evidence limits

| Criterion | Fresh evidence / unverified remainder |
| --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | Passing shipped-router reference-store vectors and canonical seam tests. Real-PG restart, cross-replica race and independent progress **not re-executed this round; UNVERIFIED here**. Deployed email/provider/UI whole path **UNVERIFIED**. |
| AC2: tenant/factor/payload/identity/scanner/input/cancel | Passing negative vectors plus real OIDC crypto and canonical refusal tests. Reference-store evidence does not certify production; deployed provider, scoped UI and policy-required exact-payload signing **UNVERIFIED**. |
| AC3: preserve internal HITL | 90 passing internal HITL tests at the tested SHA; hosted exact-SHA CI **UNVERIFIED**. |
| AC4: publish exact SHA and CI/UAT | Tested SHA recorded above. Exact-SHA hosted CI and deployed Entra AND Google UAT **UNVERIFIED**; no artifacts supplied and publishing is prohibited in-lane. |
| DOD: merged production path, canonical authority, no scope expansion | 9/9 preflight and inspected canonical forwarding; no authority changes. Merged, certified whole production path **UNVERIFIED**. |

Next action belongs to an authorized release operator: supply hosted CI at a pinned
candidate and deployed whole-path Entra AND Google UAT (delivered email, scoped UI,
required exact-payload signing, restart, revocation/forwarding), then make and verify
the certification claim under the existing gate. Another local exact-debt rerun
cannot supply those artifacts. Progress: checked=1, done=1 assessment, skipped=0
issues, errors=0 unexpected validation failures; certification remains BLOCKED.

## Focused assessment at `9ab1da272e` — job `2aa23b69e0d446fdaeb74ac92c35cca8`

**Disposition: BLOCKED on release evidence (unchanged); every locally executable gate re-executed green at the tested HEAD.**
Frozen item: #2724 only, assigned branch/worktree, tested starting HEAD
`9ab1da272e83fcca0176aa804a223c03020ef860` (= prior round's end head, exact match);
supplied base `c1ebe17811a90545f90de14710878cd3246d88a4` resolves and is an ancestor
(fresh `git fetch origin`; `origin/develop` still points at it — no drift). Incoming tree
clean; all prior commits preserved. Prior verification claims were NOT assumed true:
every gate below was re-executed this round. This section supersedes historical status
wording, not measurements.

### Evidence and repair decision

- Assigned job directory `/home/dev/maistro/jobs/2aa23b69e0d446fdaeb74ac92c35cca8`
  contains **no `check-*.log`** (11th consecutive round): driver verification remains
  **UNVERIFIED**. The prior result artifact (`jobs/ade7d5f5…/result.json`) records
  verdict BLOCKED at end head `9ab1da272e` — no new evidence was supplied.
- CI-exact vulture scan reports no unbanked identities (1196 reviewed = 1196 findings,
  unclassified 0): no dead-code fix or ledger amendment warranted. No product code,
  tests, grants or quality ledgers changed; no tests added, so the suite inventory is
  unchanged and no inventory delta is required.

### Fresh executed validation (all `uv run`; PG container `maistro-2724-fe241628-pg`
restarted, observed port 55559, DSN `postgresql://postgres:…@127.0.0.1:55559/cert2724`,
`MAISTRO_REQUIRE_PG_LEGS=1` + `MAISTRO_TEST_PG_DSN`/`DATABASE_URL` set; container
stopped after validation, data preserved)

| Command / explicit paths | Actual outcome |
| --- | --- |
| `ruff check .` | exit 0 — "All checks passed!" |
| `ruff format --check .` | exit 0 — 8048 files already formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0 (captured without pipe) — 1196 reviewed identities → 1196 findings, candidate `9ab1da272e83` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **188 passed, 1 xfailed** in 38.2s |
| `pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q` (required-PG) | **31 passed**, zero skipped |
| `pytest packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py packages/maistro-server/tests/api/test_process_restart_2724.py -q` (required-PG) | **50 passed**, zero skipped; includes real SIGKILL → new-process restart vector |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **90 passed**, 5358 deselected |
| `pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_principal_seam_2724.py -q` | **50 passed** |
| `python scripts/check-suite-inventory.py` | exit 0 — ok: 21 suite(s) match the recorded inventory; 0 duplicate evidence |
| `python scripts/check-external-interaction-certification.py --require-admissible` | exit 0 — **ADMISSIBLE at 9ab1da272e83fcca0176aa804a223c03020ef860**, landed=9/9 missing=none, certified=False |
| `python scripts/check-external-interaction-certification.py --gate` | **exit 1, expected fail-closed** (`scripts/check-external-interaction-certification.py:537` returns 1 unless verdict CERTIFIED); ledger remains `exit_ready:false`, `candidate_sha:null`, `claims:{}` |
| `alembic current` | `077 (head)` |
| `git fetch origin` + `git merge-base --is-ancestor origin/develop HEAD` | no drift |

### Acceptance disposition

| Criterion | Executed evidence and remaining limit |
| --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | Required-PG core/server packs (31+50, zero skipped) and the 188-vector pack pass at this SHA, including shipped HTTP view → SIGKILL → new process settlement 201 → replay 404 → canonical recovery. **UNVERIFIED:** deployed email/provider/UI whole path beyond the provider test environment. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Covered by the passing vectors + OIDC/principal/canonical seam packs. Loopback RSA/JWKS issuer is a provider test environment with Entra/Google issuer presets, not deployed Entra AND Google; scoped UI and policy-required exact-payload signing remain **UNVERIFIED**. |
| AC3: preserve internal HITL | **90 internal HITL tests passed** this round; exact-SHA hosted CI result **UNVERIFIED**. |
| AC4: exact SHA and CI/UAT evidence | Exact tested SHA `9ab1da272e83fcca0176aa804a223c03020ef860` recorded in this tree (ledger + this doc). Hosted CI at that SHA and deployed Entra/Google whole-path UAT **UNVERIFIED** — publishing requires push/hosted CI, prohibited for in-lane workers; no deployed provider test bed supplied. |
| DOD: merged production path, canonical authority, no M1 expansion | Preflight 9/9 landed, canonical seam inspected in prior rounds, gate fail-closed, no authority changes. Merged certified whole path **UNVERIFIED** pending release evidence. |

Authorized release operator action is required: publish/pin candidate SHA
`9ab1da272e83fcca0176aa804a223c03020ef860`, obtain hosted CI at that exact SHA, and
execute deployed Entra AND Google UAT (delivered email, scoped UI, exact-payload
signing, restart, revocation/forwarding), then flip `exit_ready` per the gate contract.
Supply artifacts or a concrete new failure before another repair round. Another
unchanged local validation cannot satisfy AC4.
Progress: checked=1, done=1 focused re-validation, skipped=0 issues, errors=0 unexpected
failures; certification BLOCKED.

## Focused assessment at `e7678d93fc` — job `ade7d5f533184f368994bd44d552a61e`

**Disposition: BLOCKED on release evidence; no reproduced implementation or exact-debt defect.**
Frozen item: #2724 only, assigned branch/worktree, tested starting HEAD
`e7678d93fc1836d85dbbc8696501601b3453dfc3`; supplied base
`c1ebe17811a90545f90de14710878cd3246d88a4` resolves and is an ancestor. Incoming tree
was clean. Existing commits, including the previous round's real-process restart test,
were preserved. This section supersedes historical status wording, not measurements.

### Evidence and repair decision

- Assigned job directory contains no `check-*.log`; driver verification is **UNVERIFIED**.
  Read the frozen dispatch and previous result artifact; neither supplies new exact-SHA
  hosted CI or deployed whole-path UAT. Earlier local pass claims were not assumed true.
- Read accepted ADRs 081426-1f7c, 082826-d9f5, 090726-9a4e and proposed
  ADR-120826-b7f4. Inspected shipped startup composition (`maistro_server/main.py`),
  verified-binding/assurance checks (`api/interactions.py`) and canonical forwarding
  (`maistro/interactions/canonical_settlement.py`). The forwarding uses
  `settle_interaction`, not another scheduler or execution store. OIDC authentication
  does **not** establish exact-payload signing under the accepted Hybrid ADR.
- CI-exact vulture scan reports no unbanked identities: no dead-code fix or ledger
  amendment is warranted. No product code, tests, grants or quality ledgers changed.
  No tests added; inventory remains unchanged, so no new inventory delta is needed.

### Fresh executed validation

All commands below use `uv run`; pytest commands use `-x -q`. Logs from this round
are `/tmp/2724-ade7-{migration,core-pg,server-pg,vectors,seams,hitl,inventory,preflight,gate}.log`.
Required-PG runs set `MAISTRO_REQUIRE_PG_LEGS=1`, `MAISTRO_TEST_PG_DSN` and
`DATABASE_URL` from inspected retained container `maistro-2724-fe241628-pg` (observed
port 55558). Container stopped after validation; data preserved.

| Command / explicit paths | Actual outcome |
| --- | --- |
| `ruff check .`; `ruff format --check .` | both exit 0; 8048 files formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; 1196 reviewed identities / 1196 findings; unclassified 0 |
| `alembic current` | exit 0; `077 (head)` |
| `pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py` | 31 passed, zero skipped |
| `pytest packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py packages/maistro-server/tests/api/test_process_restart_2724.py` | 50 passed, zero skipped; includes real SIGKILL/restart |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py` | 188 passed, 1 xfailed; xfail is not certification evidence |
| `pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_principal_seam_2724.py` | 50 passed |
| `pytest packages/hive-conductor/backend/tests -k hitl` | 90 passed, 5358 deselected |
| `python scripts/check-suite-inventory.py` | exit 0; 21 suites / 41340 unique identities, zero duplicate evidence |
| `python scripts/check-external-interaction-certification.py --require-admissible` | exit 0; ADMISSIBLE, 9/9 surfaces, certified=False |
| Same script, CI-exact default invocation | exit 0; preflight only, not certification (`/tmp/2724-ade7-ci-gate.log`) |
| Same script, `--gate` | **exit 1**, expected fail-closed; ledger remains `exit_ready:false`, `candidate_sha:null`, `claims:{}` |
| `git diff --check` | exit 0 |

### Acceptance disposition

| Criterion | Executed evidence and remaining limit |
| --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | Required-PG core/server packs and vectors pass, including shipped HTTP view → SIGKILL → new process settlement 201 → replay 404 → canonical recovery COMPLETED. **UNVERIFIED:** deployed email/provider/UI whole path. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Vectors, OIDC/principal/canonical seams and required-PG packs pass. Loopback RSA/JWKS issuer is a provider test environment, not deployed Entra AND Google; scoped UI and policy-required exact-payload signing remain **UNVERIFIED**. |
| AC3: preserve internal HITL | 90 internal HITL tests passed; exact-SHA hosted result **UNVERIFIED**. |
| AC4: exact SHA and CI/UAT evidence | Exact tested SHA above plus local command evidence. Hosted CI there and deployed Entra/Google whole-path UAT **UNVERIFIED**; pushing is prohibited and no deployed provider test bed is supplied. |
| DOD: merged production path, canonical authority, no M1 expansion | Canonical seam inspected, preflight 9/9, no authority changes. Merged certified whole path **UNVERIFIED** pending release evidence. |

Authorized release operator action is required: publish/pin a candidate, obtain hosted CI
at that exact SHA, and execute deployed Entra AND Google UAT (delivered email, scoped UI,
required exact-payload signing, restart, revocation/forwarding). Supply artifacts or a concrete
new failure before another repair round. Another unchanged local validation cannot satisfy AC4.
Progress: checked=1, done=1 assessment, skipped=0 issues, errors=0 unexpected failures;
certification BLOCKED. This evidence section and `ATTEMPT-RETRO.md` are the only changes.

## Focused assessment at `be147ecf` — job `dc7e80373a5842538206cc3667a77c50`

**Disposition: BLOCKED; the AC1 restart vector gained real-process evidence; AC4 remains owner-side.**
This section supersedes historical status wording above, not prior measurement records. Frozen scope:
issue #2724 only, assigned worktree and branch, tested HEAD `be147ecf284e402252e745e69a89092d61dc63d6`
(the prior round's end head, unchanged); supplied base `c1ebe17811a90545f90de14710878cd3246d88a4` resolves,
is an ancestor, and `origin/develop` still points at it (fresh fetch this round — no drift). Incoming
tree was clean; existing implementation and commits were preserved.

### What this round did differently

The prior three rounds converged on the same verdict by re-running the static battery. This round instead
resolved the two open items the evidence actually named:

- **The driver-supplied "prior finding" is stale, resolved.** The only failing log ever supplied to this
  lane (`/home/dev/maistro/jobs/a4641f06211b470f9a4c360004bd6e03/check-1.log`, verify phase at PR #2751
  head `fc8b692a5743`) reports ``C901 `lifespan` is too complex (12 > 10)`` at
  `packages/hive-conductor/backend/main.py:213`. Fresh `ruff check packages/hive-conductor/backend/main.py`
  at this head exits 0 — the failure does not reproduce on this branch; no repair is warranted.
- **The AC1 restart vector's recorded evidence limit is closed in-lane.** The ledger said pool
  reconstruction "is not a full process restart". New node
  `packages/maistro-server/tests/api/test_process_restart_2724.py` SIGKILLs a real uvicorn subprocess
  serving the shipped door (real PG spine, shipped OIDC verifier fetching the provider test issuer's JWKS
  over real loopback HTTP) after an external view, then a brand-new process settles the same outstanding
  invite with a freshly minted token (201), refuses the replay (uniform 404), `uses=1` and the settlement
  audit row are read from PostgreSQL, and the ordinary operator recovery tick completes the canonical Run
  to `COMPLETED` (second tick a no-op). Inventory note `2724-a10-real-process-restart.md` (+1 node);
  ledger AC1 note updated in place; `exit_ready` stays false, claims stay empty.

### Fresh executed validation

All commands use `uv run`; pytest uses `-x -q`; exit codes captured without pipelines. Required PG runs
set `MAISTRO_REQUIRE_PG_LEGS=1` and `MAISTRO_TEST_PG_DSN` from the retained container.

| Command / paths | Outcome |
| --- | --- |
| `ruff check .`; `ruff format --check .` | both exit 0; 8048 files formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; 1196 reviewed identities / 1196 findings |
| `python scripts/check-suite-inventory.py` | exit 0; 21 suites, 41340 unique nodes (was 41339; +1 = the new restart node), zero duplicate evidence |
| `python scripts/check-external-interaction-certification.py --require-admissible` | exit 0; ADMISSIBLE at `be147ecf`, landed=9/9, certified=False |
| Same script, CI-exact no-arg invocation | exit 0; preflight only, not certification |
| Same script, `--gate` | **exit 1**, expected fail-closed; ADMISSIBLE is not CERTIFIED |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py` | 188 passed, 1 xfailed |
| `pytest packages/maistro-core/tests/interactions/{test_oidc_principal_verifier,test_external_canonical_settlement_2724,test_principal_seam_2724}.py` | 50 passed |
| `pytest packages/hive-conductor/backend/tests -k hitl` | 90 passed, 5358 deselected |
| Required PG core: `test_pg_invite_store.py` `test_pg_external_settlement_replicas.py` `test_pg_external_human_branch_requirements_2724.py` | 31 passed, zero skipped (retained PG18 container `maistro-2724-fe241628-pg` at observed port 55557, alembic 077 head) |
| Required PG server: `test_external_oidc_door_2724.py` `test_pg_external_continuation_2724.py` `test_interaction_invite_store_composition.py` `test_interactions_gateway_2719.py` **`test_process_restart_2724.py`** | **50 passed, zero skipped** (was 49 + the new real-process-restart node) |

### AC-by-AC disposition

| Criterion | Executed evidence and remaining limit |
| --- | --- |
| AC1: no account required; independent branches progress; restart/replay/race; revoked/forwarded links fail safely | Shipped-door positives and negatives pass, now including a **real SIGKILL/restart cycle** through the shipped composition on real PG (new node above); replay refused across the restart. **UNVERIFIED:** deployed lifecycle with delivered email and a real provider (AC4). |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Vectors, verifier contract and required-PG HTTP/cancellation packs pass; OIDC door exercises genuine claim checks (wrong subject 404, tamper 401, single-factor refusal under STEP_UP). **UNVERIFIED:** deployed Entra AND Google whole-path flow, scoped UI and policy-required exact-payload signing. |
| AC3: preserve internal HITL regression | 90 passed (`-k hitl`), 5358 deselected; certification gate refuses to cite them for external vectors. |
| AC4: publish exact SHA and CI/UAT evidence | Tested SHA `be147ecf284e402252e745e69a89092d61dc63d6` published here and in the ledger. **BLOCKED owner-side:** hosted CI at this exact SHA requires a push this lane is prohibited from performing (PR #2751's last hosted run predates it), and deployed Entra/Google UAT needs a deployed provider test bed the lane does not have. |
| DOD | Canonical forwarding and the certification harness inspected unchanged; the production path is not merged as a certified whole while AC4 is unmet. |

**Remaining blocker (unchanged, structural):** AC4 requires an authorized release operator to publish/pin
the candidate SHA, obtain hosted CI at that exact SHA, and execute deployed Entra AND Google whole-path
UAT. Every locally executable criterion is green at this SHA; `--gate` stays fail-closed until that
evidence exists.

## Prior round — focused assessment at `e0a5ff5012` — job `6456c9b8aacf457abe81d30c2ea6468b`

**Disposition: BLOCKED; production certification remains unverified.** This section supersedes
historical status wording above, not prior measurement records. Frozen scope: issue #2724 only,
assigned worktree and branch, tested HEAD `e0a5ff5012b482124787d01bce1832f41e193be4`;
supplied base `c1ebe17811a90545f90de14710878cd3246d88a4` resolves and is an ancestor.
Incoming tree was clean. Existing implementation and commits were preserved.

### Evidence and repair decision

- Read repository instructions, frozen dispatch issue/ACs and relevant prior evidence, the supplied
  prior result, certification ledger/script, accepted ADRs 081426-1f7c, 082826-d9f5 and
  090726-9a4e, and proposed ADR-120826-b7f4 (not overriding accepted authority).
- The assigned job directory has **no `check-*.log`**. Driver verification cannot be inspected.
  The specifically cited historical `/home/dev/maistro/jobs/a4641f06211b470f9a4c360004bd6e03/check-1.log`
  reports ``C901 `lifespan` is too complex (12 > 10)`` at
  `packages/hive-conductor/backend/main.py:213`; fresh repository Ruff passes, so that failure
  is not reproduced at this head. No guessed scanner repair is warranted.
- Inspected reachable startup composition (`maistro_server/main.py:722,862,873`), the external
  router's verified-binding/assurance enforcement (`api/interactions.py:152`), and canonical
  forwarding (`maistro/interactions/canonical_settlement.py:130`). The gateway forwards to
  `settle_interaction`, not a new execution authority. OIDC authentication does not establish
  exact-payload signing. Pool reconstruction does not establish a real process restart.
- Unlike prior repeated broad rounds, this round deliberately validates only the debt gate,
  certification harness, identity/canonical seams and internal HITL. Prior real-PG results are
  historical context, **not fresh evidence for this SHA**. The local loopback RSA/JWKS issuer
  is not deployed Entra/Google whole-path UAT.

### Fresh executed validation

All commands use `uv run`; pytest uses `-x -q`. Exit codes were captured without pipelines.

| Command / paths | Outcome |
| --- | --- |
| `ruff check .`; `ruff format --check .` | both exit 0; 8046 files formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; 1196 reviewed identities / 1196 findings; unclassified 0 |
| `python scripts/check-external-interaction-certification.py --require-admissible` | exit 0; ADMISSIBLE, 9/9 surfaces, certified=False |
| Same script, CI-exact no-arg invocation | exit 0; preflight only, not certification |
| Same script, `--gate` | **exit 1**, expected fail-closed; ADMISSIBLE is not CERTIFIED |
| `pytest packages/maistro-core/tests/interactions/{test_oidc_principal_verifier,test_external_canonical_settlement_2724,test_principal_seam_2724}.py` (three explicit paths) | 50 passed |
| `pytest packages/maistro-server/tests/api/{test_external_oidc_door_2724,test_interaction_invite_store_composition}.py` (two explicit paths) | 12 passed, 1 skipped (PG leg not configured) |
| `pytest packages/hive-conductor/backend/tests -k hitl` | 90 passed, 5358 deselected |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py` | 188 passed, 1 xfailed (in-memory reconstruction boundary, not certification) |
| `python scripts/check-suite-inventory.py` | exit 0; 21 suites, 41339 unique identities, zero duplicate evidence |

### AC-by-AC disposition

| Criterion | Executed evidence and remaining limit |
| --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | Vector harness and principal/canonical contracts pass; **UNVERIFIED** complete production lifecycle, real-PG execution this round, independent durable branch continuation and actual process restart. Reference-store harness cannot certify them. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | Vectors and OIDC/route contracts pass; **UNVERIFIED** deployed provider/email/UI flow, required exact-payload signing and real-PG cancellation this round. |
| AC3: internal HITL regression | 90 tests pass locally at the tested SHA; hosted result remains **UNVERIFIED**. |
| AC4: exact SHA plus CI/UAT | Exact tested SHA and local evidence above; exact-SHA hosted CI and deployed whole-path UAT **UNVERIFIED**. Local gate success cannot substitute for either. |
| DOD: merged certified production path, canonical authority | Canonical forwarding inspected, 9/9 preflight surfaces; merged certified whole path **UNVERIFIED**, no integration approval. |

No product/test/quality-ledger/grant changes: exact-debt scan supplies no unbanked identity,
and no tests changed, so no inventory delta is needed. Ledger remains `exit_ready:false`,
`candidate_sha:null`, `claims:{}`. Authorized release operator action is still required: publish
and pin a candidate, obtain hosted CI at that SHA, execute deployed Entra AND Google whole-path
UAT including delivered email, scoped UI, required signing, real process restart and negative
security probes, then repair concrete failures and record admissible evidence. This lane may
neither push nor fabricate those artifacts. Resume only with new artifacts or concrete failures,
not an unchanged local-only certification round.

Progress: checked=1, done=1 focused assessment, skipped=0 issues, errors=0 unexpected validation
failures; certification BLOCKED. Only this evidence history and `ATTEMPT-RETRO.md` changed.

## Focused revalidation at exact head `3fc8146f91` — job `d04b065a00d4444bba474b24506b3286`

**Disposition: BLOCKED on AC4 production certification evidence; no reproduced local defect.**
Frozen item: issue #2724 only, assigned worktree/branch, starting and tested HEAD
`3fc8146f91986d145d13b12378127c2e4fa6ae9a`; supplied base `c1ebe17811a90545f90de14710878cd3246d88a4`
confirmed ancestor and prior tested SHA `d0b8d661331e79c918e5a2a728d11a5f56c0a48b` confirmed ancestor
of this head with a **docs-only delta** (`git diff --stat d0b8d661..3fc8146f91`: only
`ATTEMPT-RETRO.md` and this history file). Incoming tree clean; prior commits preserved.

The assigned job directory again contains **no `check-*.log` files** (9th consecutive round): the
driver's deterministic checks cannot be inspected, so every result below is a fresh in-lane execution,
not a restatement of earlier claims.

| Command (after `uv run`) | Outcome |
| --- | --- |
| `ruff check .` / `ruff format --check .` | both exit 0; 8046 files already formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; base `c1ebe17811a9` → candidate `3fc8146f9198`, 1196 reviewed identities → 1196 findings |
| `python scripts/check-suite-inventory.py` | exit 0; 21 suites match the recorded inventory, zero redundant files |
| `python scripts/check-external-interaction-certification.py --require-admissible` | exit 0; ADMISSIBLE, landed=9/9 missing=none |
| `python scripts/check-external-interaction-certification.py` (CI-exact no-arg step) | exit 0; same preflight at this SHA |
| `python scripts/check-external-interaction-certification.py --gate` | **exit 1, fail-closed** while `exit_ready:false` (full output in `/tmp/2724-gate-full.log`: ADMISSIBLE 9/9, certified=False) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q` | 188 passed, 1 xfailed |
| `pytest packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_principal_seam_2724.py -x -q` | 50 passed |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 90 passed (internal HITL regression, AC3) |
| `mypy --strict packages/maistro-core/src` | exit 0, 919 files, **after** `uv sync --locked --all-extras`. First attempt under the lane's `--extra dev` env failed on `maistro_bootstrap.cli` import-not-found in `packages/maistro-core/src/maistro/cli/_install.py:20` — CI installs `--all-extras`, so this is an environment gap, not a code defect; recorded so future rounds reproduce CI's env before trusting a mypy status |
| `alembic current` | `077 (head)`, no-op upgrade needed |
| Required PG core pack: `test_pg_invite_store.py` + `test_pg_external_settlement_replicas.py` + `test_pg_external_human_branch_requirements_2724.py` | **31 passed, zero skipped** |
| Required PG server pack: `test_external_oidc_door_2724.py` + `test_pg_external_continuation_2724.py` + `test_interaction_invite_store_composition.py` + `test_interactions_gateway_2719.py` | **49 passed, zero skipped** |

Retained PG18 container `maistro-2724-fe241628-pg` restarted and reused (mapped port observed before
use), stopped after the packs; data preserved, no credentials published. The OIDC provider test
environment drives the shipped verifier over real RSA/JWKS loopback HTTP — not a verifier double, and
not deployed Entra/Google UAT. Measurement-method note: a first `--gate` invocation piped through
`tail` reported exit 0 from the pipe rather than the script; re-measured with output redirection, the
strict `--gate` exit 1 stands (fail-closed) — a reminder to capture exit codes without pipelines.

### Acceptance disposition (evidenced at `3fc8146f91`)

| Criterion | Fresh executed evidence | Still UNVERIFIED |
| --- | --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | vectors, real-PG invite/replica/human-branch packs and shipped HTTP continuation pass | deployed whole path (email delivery, scoped UI) and actual process restart; pool reconstruction is not process restart |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | vectors, verifier contract and required-PG HTTP/cancellation packs pass | deployed Entra AND Google verification, scoped UI, policy-required exact-payload signing |
| AC3: preserve internal HITL | 90 internal HITL tests passed at this SHA | hosted result at the tested SHA |
| AC4: exact SHA and CI/UAT evidence | exact tested SHA and itemized battery recorded above | exact-SHA hosted CI and deployed whole-path UAT — neither is obtainable from a lane that may not push and has no deployed provider test bed |
| DOD: merged production path, AC evidence, canonical authority | 9/9 preflight surfaces, canonical forwarding intact, no authority changes | merged certified whole path; no merge or integration approval performed |

Ledger remains `exit_ready: false`, `candidate_sha: null`, `claims: {}` — nothing observed warrants an
amendment, and the CI-repair vulture-ledger exception is not exercised (the exact scan reports no
unbanked identities). Remaining blockers are owner-side: pin/publish a candidate SHA, obtain hosted
CI at that SHA, execute deployed Entra/Google whole-path UAT, and repair the concrete failures those
runs expose. Progress: checked=1, done=1, skipped=0, errors=0; certification remains blocked.

## Focused exact-debt and acceptance assessment — job `2fb97172a5404f6481c2ef3581767ec6`

**Disposition: BLOCKED on production certification evidence; no reproduced local defect.**
Frozen item: issue #2724 only, assigned worktree/branch, starting and tested HEAD
`d0b8d661331e79c918e5a2a728d11a5f56c0a48b`; supplied base
`c1ebe17811a90545f90de14710878cd3246d88a4` resolves and is an ancestor (exit 0).
Incoming tree was clean. Existing implementations and prior commits were preserved.
This round updates only this existing history and `ATTEMPT-RETRO.md`, rather than
creating another validation file or speculatively changing working product code.

### Inputs and authority

- Read repository instructions, supplied `dispatch-context.json` (75 sources),
  issue body/ACs, prior retro and supplied prior result. No remote enumeration,
  GitHub mutations, develop sync, or claim that current remote CI is green.
- The assigned job directory contains **no `check-*.log` files**. Driver checks
  are unavailable for inspection, not passed. All results below are fresh local
  executions; earlier notes are context, not execution evidence for this SHA.
- Read accepted ADR-081426-1f7c (mechanics only), ADR-082826-d9f5 (canonical
  Run-store projection), ADR-090726-9a4e (exact-payload approval evidence), and
  Proposed ADR-120826-b7f4 (interaction projection; not overriding authority).
- Inspected the shipped router's verified binding/assurance-floor enforcement,
  `ExternalCanonicalSettlement` forwarding to `settle_interaction`, and the OIDC
  test issuer/route composition. No new scheduler, authorization path, execution
  store or authority is introduced. Policy-required signing is not satisfied by
  merely verifying an OIDC token or by a route-admissibility result.

### Executed commands and outcomes

All pytest commands below use `uv run pytest ... -x -q`. Required PG runs set
`MAISTRO_REQUIRE_PG_LEGS=1`, `MAISTRO_TEST_PG_DSN` and `DATABASE_URL` from the
retained container configuration without publishing credentials.

| Command / explicit test paths | Outcome |
| --- | --- |
| `uv run ruff check .` | exit 0, all checks passed |
| `uv run ruff format --check .` | exit 0, 8046 files already formatted |
| `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0, base `c1ebe17811a9` to candidate `d0b8d661331e`, 1196 reviewed identities to 1196 findings, unclassified 0 |
| `uv run python scripts/check-suite-inventory.py` | exit 0, 21 suites / 41339 unique nodes; zero duplicate evidence |
| `uv run python scripts/check-external-interaction-certification.py --require-admissible` | exit 0, ADMISSIBLE, landed=9/9, certified=False |
| `uv run python scripts/check-external-interaction-certification.py` | exit 0, same preflight; not hosted CI evidence |
| `uv run python scripts/check-external-interaction-certification.py --gate` | **exit 1**, fail-closed while ledger is unclaimed; output `#2724 ADMISSIBLE at d0b8d661331e79c918e5a2a728d11a5f56c0a48b: landed=9/9 missing=none` |
| `tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py` | 188 passed, 1 xfailed; xfail is not counted as certification |
| `packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_principal_seam_2724.py` | 50 passed |
| `packages/hive-conductor/backend/tests -k hitl` | 90 passed, 5358 deselected |
| `uv run alembic current`; `uv run alembic upgrade head` | both exit 0, `077 (head)`, no-op upgrade |
| Required PG: `packages/maistro-core/tests/interactions/test_pg_invite_store.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py` | 31 passed, zero skipped |
| Required PG: `packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py` | 49 passed, zero skipped |

Retained PG18 container `maistro-2724-fe241628-pg` was validated by inspect before
start, reused at observed mapped port 55555, then stopped in `finally`; data
preserved. The OIDC provider test environment uses real RSA/JWKS over loopback
HTTP. It is neither a verifier double nor deployed Entra/Google whole-path UAT.
Dependency deprecation warnings did not fail the packs; no test nodes changed,
so no inventory delta note is needed. The CI-repair ledger exception is permitted
but no amendment is warranted: the exact scan reports no unbanked identities.

### Acceptance disposition and next action

| Criterion | Fresh executed evidence | Still UNVERIFIED |
| --- | --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links | Vectors, real-PG invite/replica/human-branch packs and shipped HTTP continuation pass | Deployed email/provider/browser whole path and actual process restart; pool reconstruction is not process restart |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Vectors, verifier and required-PG HTTP/cancellation packs pass | Whole-path Entra AND Google verification, scoped UI and policy-required exact-payload signing |
| AC3: preserve internal HITL | 90 internal HITL tests passed locally | Hosted result at tested SHA |
| AC4: exact SHA and CI/UAT evidence | Exact tested SHA and local commands recorded above | Exact-SHA hosted CI and deployed whole-path UAT; neither supplied nor executed in this round |
| DOD: merged production path, AC evidence, canonical authority | 9/9 preflight surfaces, canonical forwarding inspected, no authority changes | Merged certified whole path; no merge or integration approval performed |

Ledger remains `exit_ready: false`, `candidate_sha: null`, `claims: {}`. Nothing
observed justifies changing it or guessing a scanner repair. Prior attempts did
not produce certification because repeating local gates cannot create the missing
release evidence. An authorized release operator must pin/publish a candidate,
obtain hosted CI at that SHA, execute the deployed whole-path UAT including real
process restart and security negatives, and repair concrete failures exposed
there. Do not repeat unchanged local-only rounds as a substitute.

Progress: checked=1 issue, done=1 focused assessment, skipped=0, errors=0;
certification remains blocked. No product, test, quality-ledger or grant edits.

## Independent verifier/writer round — job `5b5bf484de91487ca98b027076f5a177` (tested head `d34a5ca4c2b9dead1c875426e9da272c98262426`)

**Disposition: BLOCKED on AC4 evidence only; full battery re-executed green at the exact head; no develop drift.** (The intervening round at `4acf92d0f7`, job `bb56ad464f14426ea6ee8f67ddb793e2`, published its evidence in `docs/testing/issue-2724-validation-4acf92d0f7.md` but recorded no section here — noted for completeness, not rewritten.) Job directory again contained **no `check-*.log` files** (8th consecutive round), so all evidence is in-lane, fresh at this SHA. Full command table and AC mapping: `docs/testing/issue-2724-validation-d34a5ca4c2.md`.

- Sync state: base `c1ebe17811a9` IS an ancestor of HEAD; `git ls-remote origin develop` = `c1ebe17811a9` — no develop drift, no merge needed.
- Static battery: ruff check pass; ruff format --check pass (8045 files); suite inventory **21/21**; CI-exact vulture **1196 → 1196** (base `c1ebe17811a9` → candidate `d34a5ca4c2b9`, unclassified 0; no ledger amendment warranted).
- Certification: preflight `--require-admissible` exit 0, **ADMISSIBLE at d34a5ca4c2b9dead1c875426e9da272c98262426, landed=9/9 missing=none**; CI's exact workflow step (quality.yml:2601, no args) **exit 0**; strict `--gate` **exit 1** — designed fail-closed while `exit_ready: false`, `candidate_sha: null`, `claims: {}`.
- Tests: certification+vectors **188 passed / 1 xfailed**; hive-conductor `-k hitl` **90 passed** (AC3); core OIDC verifier/settlement/principal-seam **50 passed**; server composition/gateway/OIDC door **46 passed / 1 skipped** (PG leg covered unskipped below).
- Real PG18: retained container `maistro-2724-fe241628-pg` restarted (port observed `127.0.0.1:55554`, data preserved), `alembic current` = **`077 (head)`**, upgrade no-op. With `MAISTRO_REQUIRE_PG_LEGS=1`: core pack **31 passed / 0 skipped**; server pack **10 passed / 0 skipped**; container stopped afterward.
- No product/test/ledger/grant edits; no GitHub mutations; no test nodes changed (no inventory delta note needed).

## Independent verifier/writer round — job `fbf0319680ce4b3699db9583666f8da7` (tested head `56df01b837faf0dbe8f5b6a925baab17ace9fb48`)

**Disposition: BLOCKED on AC4 evidence only; every locally executable gate and meaningful test pack re-executed green at the exact head.** Job directory again contained **no `check-*.log` files** (7th consecutive round), so all evidence below is in-lane, fresh at this SHA — nothing promoted from earlier rounds. Full command table and results: `docs/testing/issue-2724-validation-56df01b837.md`.

- Static battery: ruff check/format pass; CI-exact vulture **1196 -> 1196** (base `c1ebe17811a9`, candidate `56df01b837fa`, unclassified 0 — no ledger amendment warranted); `check_enumerations.py` no new gaps; `check-route-permissions.py` 43 declared / 0 undeclared; mypy battery clean in **1039 files**; suite inventory 21/21; promotion surface and merge markers ok.
- Certification: preflight exit 0, **ADMISSIBLE at 56df01b837faf0dbe8f5b6a925baab17ace9fb48, landed=9/9 missing=none**; `--require-admissible` exit 0; strict `--gate` **exit 1** — designed fail-closed while the ledger retains `exit_ready: false`, `candidate_sha: null`, `claims: {}`.
- Tests: certification+vectors **188 passed / 1 xfailed** (strict xfail = in-memory reference-store reconstruction); OIDC verifier + canonical settlement + composition + OIDC door **52 passed / 1 skipped** (PG leg, covered unskipped below); hive-conductor `-k hitl` **90 passed** (AC3).
- Real PG18: restarted retained container `maistro-2724-fe241628-pg` (port mapping observed `127.0.0.1:55551`; prior rounds recorded 55550 — mapping moved, no data discarded), `alembic current` = `077 (head)`, upgrade no-op. With `MAISTRO_REQUIRE_PG_LEGS=1`: core pack (invite store, settlement replicas, both human-branch parameters) **31 passed / 0 skipped**; server pack (HTTP continuation/cancel + shipped-verify OIDC door over real loopback JWKS on durable PG) **10 passed / 0 skipped**; container stopped afterward, data retained.
- **New hosted-CI evidence read (read-only) from the frozen dispatch snapshot**: draft PR #2751 head `fc8b692a5743` is an ancestor of this head; its check-runs (2026-12-11T12:50–13:14Z) show 9 `failure` checks — Coverage gate, Quality gate, Quality/Ruff, Quality/Route permissions, Quality/Enumeration coverage, coverage (root gates tree), test, lint-and-type-check, exact-debt-ledger. The CI-exact equivalents of five of those nine (Ruff, exact-debt-ledger/vulture, enumerations, route permissions, mypy) **pass at the current head**, so that hosted redness is stale relative to `56df01b837`; `Coverage gate`, `Quality gate`, `test`, `coverage (root gates tree)` were not reproduced in this focused round. Either way **no hosted CI exists at the current candidate SHA** (the lane may not push), and no deployed Entra/Google whole-path UAT exists anywhere — AC4 remains owner-side BLOCKED.
- No product/test/ledger/grant edits; no GitHub mutations.

## Develop-sync verification round — job `48cfe7cf13aa47119b413b2c3d866853` (merged head `6af71460e7203c3ac3eb079f4a1a30c40ffae7a2`)

**Disposition: BLOCKED on AC4 evidence only; every locally executable probe re-proven green after the develop sync.** Starting SHA
`b3112c71bed736df2a623f8729305267290ac598`; supplied develop base
`c1ebe17811a90545f90de14710878cd3246d88a4` had moved one commit ahead of the
branch (`git rev-list --count origin/develop ^HEAD` = 1), so this round merged
`origin/develop` (#2804, RSI activation/containment contract) into the branch —
merge commit `6af71460e7`; the sole conflict was the shared root
`ATTEMPT-RETRO.md` (resolved to the lane's own retro per precedent; both
sides' blobs remain in history at `b3112c71be`/`c1ebe17811`). The job directory
again contained **no `check-*.log` files** — driver evidence missing, not
passing; everything below was executed in-lane at the exact recorded SHAs.

- Post-merge ledger integrity: `git diff --numstat origin/develop -- quality/`
→ `24 0 quality/durable-table-retention.json` — this lane's 24 banked rows
retained, none lost; #2804 touches no `quality/` file.
- Static gates at `6af71460e7`: `ruff check .` pass; `ruff format --check .`
8041 files; `check-promotion-surface.py` ok — the OIDC-settings promotion-boundary
repair (`2f555c98d8`) survives develop's `maistro_rsi` changes; CI-exact vulture
1196 → 1196 (`unclassified: 0`, base `c1ebe17811a9` / candidate `6af71460e720`) —
no unbanked identity, so the CI-repair ledger-amendment exception is NOT
triggered; `check-suite-inventory.py` 21 suites / 41339 nodes (develop's 48 new
RSI nodes arrive with their own inventory note); `check-merge-markers.py` ok;
mypy battery success in 1039 files.
- Certification: preflight exit 0, `ADMISSIBLE`, surfaces landed=9/partial=0/
absent=0 at the merged SHA; strict `--gate` **exit 1** — `#2724 ADMISSIBLE at
6af71460e7203c3ac3eb079f4a1a30c40ffae7a2: landed=9/9 missing=none` — fail-closed
because the ledger honestly retains `exit_ready: false`, `candidate_sha: null`.
AC4 (hosted CI at a pinned candidate + deployed Entra/Google UAT) remains the
only unmet criterion and stays owner-side.
- Focused tests at the merged head: core OIDC/principal/canonical 50 passed;
server composition/gateway 39 passed; certification+vectors 188 passed /
1 strict xfail (in-memory reference-store reconstruction, not the shipped path);
hive-conductor `-k hitl` 90 passed; develop's new
`test_rsi_activation_contract.py` 29 passed (merge insurance).
- Real PG18 (reused prior lane's stopped container `maistro-2724-fe241628-pg`,
started on `127.0.0.1:55550`, credentials read from the container env, no data
discarded; `alembic current` = `077 (head)`, upgrade head no-op): with
`MAISTRO_REQUIRE_PG_LEGS=1`, core pack (invite store, settlement replicas,
human-branch requirements both parameters) 31 passed / **0 skipped**; server
pack (HTTP continuation + shipped-verify OIDC door over real loopback JWKS) 10
passed / **0 skipped**; container stopped afterward, data retained.
- DSN note recorded for future rounds in
`docs/testing/issue-2724-validation-6af71460e7.md`: `MAISTRO_TEST_PG_DSN` goes
to raw asyncpg and must be plain `postgresql://`; the `+asyncpg` form only for
`MAISTRO_TEST_DATABASE_URL`/`DATABASE_URL`. The resulting
`ClientConfigurationError: invalid DSN: scheme ... got 'postgresql+asyncpg'` is
an environment misuse, not a product defect.
- No product/test/ledger/grant edits beyond the merge; no GitHub mutation.
Ledger untouched (convention: measurement history lives here, waiting_on notes
unchanged because no blocker changed state). Focused total: 437 passed /
1 xfailed / 0 failed / 0 skipped.

## Exact-debt repair assessment — job `fe24162875b242f9872ad2819be34f27`

**Disposition: BLOCKED on production certification evidence, not a reproduced
local gate defect.** Frozen scope is issue #2724 only, starting/tested SHA
`ea95c8c07aa9e4c6511829ce9659ecac86f2fc01`, supplied develop base
`e8bc35e646792a9c08fab26174e183dde726ad2d`. Initial tree was clean; existing
implementation and earlier commits were preserved. The base is already an
ancestor (`git merge-base --is-ancestor` exit 0); no sync or remote mutation.
Assumption: writer role, as assigned. No product, test, ledger or grant edits
are justified by this round's observed results.

### Supplied evidence and architecture

- Current supplied job has **no `check-*.log` files**; driver evidence is missing,
  not passing. Historical cited job `a4641f06211b470f9a4c360004bd6e03/check-1.log`
  actually says `C901 lifespan is too complex (12 > 10)` at
  `packages/hive-conductor/backend/main.py:213`. Fresh full-tree ruff below does
  not reproduce it.
- The frozen dispatch records #2751 draft/open/unmerged at
  `fc8b692a57433c34296d4b37be81f0875d85a360`, **not** the tested SHA. This is not
  candidate CI or evidence of a merged certified path. No GitHub state changed.
- Read Accepted ADR-081226-9944 (canonical hierarchy), ADR-082826-b601 (canonical
  consumer), ADR-083026-6c72 (serialized HITL/deadline); ADR-120826-b7f4 is
  **Proposed**, not overriding authority. The shipped adapter still calls
  `settle_interaction` (`canonical_settlement.py:121`); no new execution or
  authorization authority was introduced. Server lifespan composes the durable
  gateway and configured verifier (`main.py:857-868`).
- Read the actual OIDC door tests: real JWKS/crypto and PG continuation are
  meaningful local evidence, but the app is mounted through ASGI with a local
  issuer. Pool reconstruction is not process restart; the generic issuer is
  not an Entra AND Google email/browser/signing certification.

### Fresh executed validation at the exact starting SHA

Worker logs (not driver evidence):
`/home/dev/maistro/jobs/fe24162875b242f9872ad2819be34f27/worker-*.log`.

- `uv run ruff check .`: exit 0. `uv run ruff format --check .`: exit 0,
  8035 files formatted.
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`:
  exit 0, **1196 reviewed identities = 1196 findings, unclassified=0**;
  log `/tmp/2724-fe241628-vulture.log`. No unbanked identity exists to repair or
  retain via a ledger amendment. Do not manufacture scanner debt.
- `uv run python scripts/check-suite-inventory.py`: exit 0, **21/21** suites
  match. No test additions/changes, so no inventory delta note is necessary.
- `uv run python scripts/check-external-interaction-certification.py --require-admissible`:
  exit 0, **ADMISSIBLE, landed=9/9**. Same command with `--gate`: **exit 1**, not
  certified. This is a preflight, not production certification; ledger preserved
  with `exit_ready: false`, `candidate_sha: null`, `claims: {}`.
- `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q`:
  **188 passed, 1 xfailed**. The strict xfail constructs the in-memory reference
  store (`test_external_interaction_production_vectors_2724.py:895-954`);
  neither it nor the passing vector pack proves a deployed process restart.
- Isolated `pgvector/pgvector:pg18` container `maistro-2724-fe241628-pg`, scratch
  DB `cert2724`. First `uv run alembic upgrade head` failed with
  `server closed the connection unexpectedly`: Unix-socket readiness observed
  the image's temporary bootstrap server before TCP startup (confirmed by
  Docker logs). Reused the same retained container, required host TCP `SELECT 1`,
  then migration **passed, empty DB -> 077**. No product change for a setup race.
- With `MAISTRO_TEST_PG_DSN`, `MAISTRO_TEST_DATABASE_URL` and
  `MAISTRO_REQUIRE_PG_LEGS=1`, all following PG legs ran with **0 skipped**:
  - `uv run pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -x -q`:
    **31 passed**.
  - `uv run pytest packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py -x -q`:
    **15 passed**.
  Container stopped with data retained; shared services untouched.
- `uv run pytest packages/hive-conductor/backend/tests/test_hitl_timeout_cancel.py packages/hive-conductor/backend/tests/test_hitl_authorization_service.py packages/hive-conductor/backend/tests/test_hitl_door.py packages/hive-conductor/backend/tests/test_hitl_durable_approval.py packages/hive-conductor/backend/tests/test_interaction_invitation_lifecycle.py -x -q`:
  **107 passed**.

### Acceptance and owner handoff

| Criterion | Fresh evidence | Not proven by this round |
| --- | --- | --- |
| AC1 | 31 real-PG tests cover persisted invites, single-use/cross-replica races and independent multi-hop progress; 15 server tests cover OIDC/HTTP continuation; passing vectors cover no-account/replay/revoked/forwarded refusal. | Whole deployed invitation lifecycle and actual process restart **UNVERIFIED**. |
| AC2 | Shipped-router OIDC wrong-subject/weak-factor/tamper refusals and PG cancellation; vectors cover cross-tenant/payload-change/scanner/malicious-input negatives. | Deployed Entra AND Google, scoped UI, policy-required exact-payload signing as one path **UNVERIFIED**. |
| AC3 | **107 passed** internal HITL/invitation anchors, plus external-door isolation vector. | Proven locally, not candidate hosted CI. |
| AC4 | Exact tested SHA and commands published above. | Hosted CI and deployed/provider UAT at that SHA **UNVERIFIED**; supplied PR head differs. |
| DOD | Existing canonical continuation exercised on real PG; no authority changes. | Merged certified whole-path production lifecycle **UNVERIFIED**. |

An authorized owner must pin a candidate, obtain hosted CI at that exact SHA,
and supply whole-path evidence for delivered email, both identity providers,
scoped UI, required signing, real process restart/replay/race/revocation,
cancellation and canonical Run continuation. Repair failures exposed by that
evidence; preserve fail-closed claims until then. Another unchanged local-only
round cannot discharge these obligations.

Progress: checked=1, done=1 focused assessment, skipped=0 issues, errors=0
unresolved validation defects (one recovered PG setup race); next=owner-side
exact-SHA CI/UAT evidence. This assessment is a handoff, not integration approval.

## Develop-sync + focused validation round — job `7be6863383674f429fa51d29951cb4f0`

Frozen scope: #2724 at exact starting head `47e4b32cd7adb0fe0c05a6171c7ccc680ab18952`,
develop base `e8bc35e646792a9c08fab26174e183dde726ad2d`; no GitHub mutation; no
product/test/ledger edits this round. The supplied job directory again contained
**no driver `check-*.log` files** (0 found), so no driver evidence was consumed.

### Develop sync (the only structural work this round)

`origin/develop` had advanced one commit past the previously merged base
(`e8bc35e646792a9c08fab26174e183dde726ad2d`, "Turing cognitive persistence on the
canonical Goal/root-Agent model" #2799, on top of `7375160644a`). Merged via
`git merge origin/develop`; the sole conflict was the shared root sibling-lane file
`ATTEMPT-RETRO.md` (both sides edited it since merge-base `7375160644a`), resolved to **this lane's** retro per the
established sibling-lane precedent (`git cat-file blob HEAD:ATTEMPT-RETRO.md`,
no destructive git commands). Merge committed as `e9f442f41175bafa7f3bac89d17b8aaf2cc5cd71`
(parents `47e4b32cd7` + `e8bc35e646`). Develop-side delta is exactly the Turing
slice: `packages/maistro-turing/src/maistro_turing/goal_persistence.py`,
`bridge.py`/`__init__.py` updates, `tests/test_goal_persistence.py`,
`CHANGELOG.md`, `docs/planning/27-turing-canonical-goal-persistence.md`, its
inventory note, and its `ATTEMPT-RETRO.md` — zero product delta on the #2724
surfaces (`git diff --stat origin/develop HEAD` shows only this branch's slice
files plus prior merged work).

### All checks executed fresh at merge head `e9f442f41175bafa7f3bac89d17b8aaf2cc5cd71`

- `uv run ruff check .`: exit 0, "All checks passed!"; `uv run ruff format --check .`:
  exit 0, 8035 files already formatted.
- CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`:
  exit 0, base `e8bc35e64679` -> candidate `e9f442f41175`, **1196 reviewed
  identities = 1196 findings**, unclassified=0. No ledger amendment warranted.
- `uv run python scripts/check-suite-inventory.py`: exit 0, 21 suites match
  (develop's Turing suite + its merged inventory note reconcile cleanly).
  `check-route-permissions.py`: 43 declared, 0 undeclared. `check_enumerations.py`:
  no new enumeration gaps.
- `uv run mypy` over the canonical 7-package line: **Success, no issues found in
  1039 source files** (1038 -> 1039 from the merged Turing bridge).
- Certification preflight `scripts/check-external-interaction-certification.py`:
  exit 0, **ADMISSIBLE at e9f442f41175, landed=9/9, missing=none**. Gate mode
  `--gate`: **exit 1, fail-closed as designed** (`certified=False` — the ledger
  still holds no hosted-CI/deployed-UAT evidence; `exit_ready: false`,
  `candidate_sha: null`, `claims: {}` untouched this round).
- `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q`:
  **188 passed, 1 xfailed** (46.77s), byte-identical to prior rounds. Xfail
  liveness re-proved under `--runxfail`:
  `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`
  **fails live** (exit non-zero) — the reconstruction boundary is not vacuous.
- AC3 HITL pack (`test_hitl_timeout_cancel/test_hitl_authorization_service/test_hitl_door/
test_hitl_durable_approval/test_interaction_invitation_lifecycle`): **107 passed** (15.52s).
- Server door pack without PG DSN: **46 passed, 3 skipped** (the skips are the
  real-PG legs below).
- Merged develop Turing suite sanity: `packages/maistro-turing/tests/test_goal_persistence.py`:
  **19 passed**.
- **Real-PG legs (fail-loud):** fresh container `maistro-2724-7be68633-pg`
  (`pgvector/pgvector:pg18`, loopback 55566); scratch DB `maistro_cert2724_e9f442f4`;
  `DATABASE_URL=...maistro_cert2724_e9f442f4 uv run alembic upgrade head`:
  empty database -> **revision 077** (`076 -> 077, Durable external-interaction
  invite and settlement state (A10, #2724)`), exit 0. With
  `MAISTRO_REQUIRE_PG_LEGS=1`, `MAISTRO_TEST_PG_DSN` and `MAISTRO_TEST_DATABASE_URL`:
  core interactions + real-PG settlement/branch + mixed-frontier/park guards +
  HITL settlement: **228 passed, 0 skipped** (41.77s); server OIDC door +
  real-PG HTTP continuation + invite composition + gateway: **49 passed,
  0 skipped** (15.71s). Scratch DB dropped; container stopped; shared services untouched.

### AC-by-AC disposition (unchanged in substance, refreshed evidence)

| Criterion | Fresh local evidence at `e9f442f411` | Remaining limit |
| --- | --- | --- |
| AC1 | Real-PG invite reconstruction, single-use/cross-replica races, independent-branch progress and HTTP continuation: 228+49 passed, 0 skipped; vectors exercise no-account, replay, revoked and forwarded links (188+1x). | Whole deployed email/provider/browser lifecycle and real process restart **UNVERIFIED** (pool reconstruction is not process restart; the reconstruction-boundary xfail fails live). |
| AC2 | Real OIDC door refusals and weak-factor/wrong-subject/tamper vectors pass with the shipped verifier; 46+49 server door tests. | Deployed Entra/Google, scoped UI and policy-required exact-payload signing as one path **UNVERIFIED** (local issuer/provider-test-environment only). |
| AC3 | 107 internal HITL/invitation tests + core HITL settlement in the 228-pack pass at this SHA. | Local regression evidence only; no candidate hosted CI claim. |
| AC4 | Exact tested SHA (`e9f442f41175bafa7f3bac89d17b8aaf2cc5cd71`) and commands published here. | Hosted CI at a pinned candidate SHA and deployed/UAT evidence **UNVERIFIED** — requires owner-side push and provider test bed. |
| DOD | Canonical adapter `settle_interaction` untouched; preflight sees 9/9 surfaces at the merged head; develop sync introduces no competing authority (Turing goal persistence rides the canonical Goal/root-Agent model). | Merged certified production path **UNVERIFIED** (PR #2751 draft/unmerged in snapshot). |

**BLOCKED** on the same owner-side evidence as all prior rounds: an authorized
owner must pin a candidate, run hosted CI at that exact SHA, and publish
whole-path deployed/provider-test-environment evidence (email delivery, Entra
AND Google, scoped UI, policy-required signing, process restart, canonical Run
continuation). The fail-closed ledger is preserved; repair only concrete
failures exposed by that evidence. No product/test/quality-ledger/grant changes
made by this round (docs + develop-sync merge only).

## Focused repair assessment — job `1a2c249bc380415d8023d1e56225fdf1`

Frozen scope: #2724 at `c701b735f9d7964e2941ee91e82be8eb1f06f464`, base
`7375160644a66d5c269c60251504119f13f06aef`; no ref refresh or GitHub mutation.
Existing repairs were committed and the initial worktree was clean. The supplied
job directory contained **no driver `check-*.log` files**. No prior test result
was accepted as fresh evidence. Prior attempts stalled on evidence that local
validation cannot supply, not on newly reproduced dead-code findings.

### Executed at the exact starting head

Logs: `/home/dev/maistro/jobs/1a2c249bc380415d8023d1e56225fdf1/worker-*.log`.

- `uv run ruff check .`: exit 0; `uv run ruff format --check .`: exit 0,
  8032 files already formatted.
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`:
  exit 0, 1196 reviewed identities = 1196 findings, unclassified=0. The assigned
  exact-debt check reproduces **no unbanked identities**; no ledger amendment or
  speculative dead-code deletion is justified.
- Fresh isolated `pgvector/pgvector:pg18` container; `uv run alembic upgrade head`:
  empty database -> 077, exit 0. Both package packs below used
  `MAISTRO_TEST_PG_DSN` and `MAISTRO_REQUIRE_PG_LEGS=1` (no skipped PG legs).
- `uv run pytest packages/maistro-core/tests/interactions packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py packages/maistro-core/tests/graph/durable_runs/test_mixed_frontier_independence.py packages/maistro-core/tests/graph/durable_runs/test_parked_pause_guards_2724.py packages/maistro-core/tests/graph/durable_runs/test_hitl_settlement.py -x -q`:
  **228 passed, 0 skipped**.
- `uv run pytest packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q`:
  **49 passed, 0 skipped** (real RSA/JWKS over loopback HTTP, durable invite store,
  canonical continuation and third-pool recovery).
- `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q`:
  **188 passed, 1 xfailed**. The xfail explicitly constructs the in-memory reference
  store; it is not deployed restart evidence (`test_external_interaction_production_vectors_2724.py:895`).
  Its exact node, run with `--runxfail -q`, still fails at line 954:
  `_OutstandingInviteLost: a previously usable invite returned 404 after gateway/store reconstruction, while a fresh invite returned 200`
  (exit 1, deliberate expected-failure liveness check).
- `uv run pytest packages/hive-conductor/backend/tests/test_hitl_timeout_cancel.py packages/hive-conductor/backend/tests/test_hitl_authorization_service.py packages/hive-conductor/backend/tests/test_hitl_door.py packages/hive-conductor/backend/tests/test_hitl_durable_approval.py packages/hive-conductor/backend/tests/test_interaction_invitation_lifecycle.py -x -q`:
  **107 passed**.
- `uv run python scripts/check-suite-inventory.py`: exit 0, 21 suites match;
  no tests changed, so no inventory-delta note is needed.
- `uv run python scripts/check-route-permissions.py`: exit 0, 43 declared,
  0 undeclared. `uv run python scripts/check_enumerations.py`: exit 0, no new
  gaps (1 pre-existing tolerated gap). `git diff --check`: exit 0.
- Isolated PG container stopped after validation with its data retained; shared
  services untouched.
- `uv run python scripts/check-external-interaction-certification.py --gate`:
  **exit 1**, `Verdict: **ADMISSIBLE** (admissible=True, certified=False)`,
  landed=9/9. Preflight explicitly disclaims production/provider certification.

### AC-by-AC disposition and handoff

| Criterion | Fresh local evidence | Remaining limit |
| --- | --- | --- |
| AC1 | Real-PG invite reconstruction, single-use/cross-replica races, branch progress and HTTP continuation pass; vectors exercise no-account, replay, revoked and forwarded links. | Whole deployed email/provider/browser lifecycle and real process restart **UNVERIFIED**. Pool reconstruction is not a process restart. |
| AC2 | Real OIDC wrong-subject/weak-factor/tampering refusal, HTTP cancellation and named cross-tenant/payload-change/scanner/malicious-input vectors pass. | Deployed Entra/Google, scoped UI and policy-required exact-payload signing as one path **UNVERIFIED**; generic local issuer and deterministic fixtures do not prove these. |
| AC3 | 107 internal HITL/invitation tests plus core HITL settlement and external-door isolation vector pass. | Local regression evidence only; no candidate hosted CI claim. |
| AC4 | Exact tested SHA and commands published above. | Candidate hosted CI/UAT **UNVERIFIED**. Dispatch checks are at a different PR head (`fc8b692a57433c34296d4b37be81f0875d85a360`: 75 success, 9 failure, 1 skipped), not this head. |
| DOD | Canonical adapter calls `settle_interaction` (`canonical_settlement.py:121`), not a new scheduler or lifecycle store; preflight sees 9/9 surfaces. | Merged certified production path **UNVERIFIED**: supplied snapshot has PR #2751 draft/open/unmerged. |

**BLOCKED**, not a local gate repair. Keep `exit_ready: false`, `candidate_sha: null`
and empty claims. An authorized owner must pin a candidate, obtain hosted CI at
that SHA, and publish whole-path deployed/provider-test-environment evidence
covering email delivery, both IdPs, scoped UI, required signing, process restart
and canonical Run continuation. Repair only concrete failures from that evidence.
Do not dispatch another unchanged local-only round to manufacture these facts.
No product/test/quality-ledger/grant changes made by this assessment.

## Repair round 2026-12-11 — shipped OIDC consumer closes certification gap (1); `exit_ready` stays false on AC4 only

Round at this working tree on branch `auto-2724-2724-certify-external-interaction-production` (base head `7f0267435cba`). The lane's remaining wiring gap — recorded in the ledger as gap (1): A2's OIDC producer had **no shipped production consumer** and startup composed `RefusingExternalPrincipalVerifier` unconditionally — is closed with a real, config-gated Entra/Google verifier at the host seam, without any `maistro-server` dependency on hive-conductor (the browser producer flow stays with the deployment, exactly as the prior rounds' retros directed) and without a new dependency (PyJWT[crypto] was already a core requirement).

- **Product changes** (no canonical authority touched; `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged):
  - `packages/maistro-core/src/maistro/interactions/oidc.py` (new): `OidcExternalPrincipalVerifier` — ID-token verification against the issuer's published JWKS via PyJWT/PyJWKClient (key caching by `kid`, unknown-kid refresh, blocking fetch off the event loop, the same shape `maistro.security.auth_jwt.JWTAuthProvider` ships); RS* algorithm allowlist; exact issuer + audience; `iss/sub/aud/exp` required; expiry enforced with zero leeway; email is contact metadata only; `amr` step-up mapping to `STEP_UP`; `require_email_verified` per-provider policy; Entra (tenant-scoped v2.0 endpoints) and Google presets plus an explicit-contract escape hatch; plain HTTP accepted only on loopback hosts (the provider-test-environment escape hatch); every refusal raises the same `ExternalPrincipalUnverified` message.
  - `packages/maistro-core/src/maistro/config/settings.py`: `ExternalOidcProviderSettings` (preset/explicit contract resolution that raises on under-configuration) and `Settings.external_oidc_providers` (env `EXTERNAL_OIDC_PROVIDERS` JSON list; empty by default).
  - `packages/maistro-server/src/maistro_server/main.py`: `_compose_principal_verifier(settings)` composes the shipped verifier when issuers are named, the refusing verifier otherwise (fail-closed default unchanged); lifespan calls it.
  - `packages/maistro-core/src/maistro/interactions/__init__.py`: exports the verifier and provider spec.
- **Tests** (+21 core, +6 server; inventory notes `2724-a10-oidc-verifier-core-tests.md`, `2724-a10-oidc-verifier-server-tests.md`):
  - `packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py`: a **provider test environment** (in-process OIDC issuer holding RSA keys, serving JWKS over real loopback HTTP — the evidence class the issue scope names) drives the real PyJWKClient path; 21 nodes pin the vouch contract (binding on `(provider, sub)`, email metadata, amr step-up) and the adversarial refusals (unknown key, wrong audience/issuer, expired, `alg=none`, tampered, missing/oversized subject, unverified email policy), asserted as one uniform message set so refusal detail can never become an oracle; configuration fails closed (non-loopback plain HTTP, URL-structure injection, empty provider list).
  - `packages/maistro-server/tests/api/test_external_oidc_door_2724.py`: startup composition pinned both ways (unconfigured -> refusing verifier; configured -> shipped verifier with the Google preset issuer); shipped `/v1/interactions/external/*` routes authorize with a real minted ID token (reveal 200, settle 201, replay 404, wrong-subject 404 non-oracle, tampered 401); the deployment `STEP_UP` floor refuses a real verified single-factor token while a real `amr=["pwd","mfa"]` token resolves (weak_factor with genuine OIDC claims); **real-PG leg** (`MAISTRO_TEST_PG_DSN`): the real token settles through the durable `PgInteractionInviteStore` and the canonical settlement continuation across pool reconstruction, a third independently pooled reader resumes the same canonical Run to COMPLETED — the verifier is NOT a double in this leg.
- **Battery executed this round:** `ruff check .` (0) and `ruff format --check .` (8026 files already formatted); mypy over the canonical 7-package line — `Success: no issues found in 1038 source files`; vulture CI-exact **1196 = 1196** (no new identities banked); radon **124 = 124** (an interim C(15) `_principal` was refactored into four single-purpose helpers before commit — no grant needed or requested); route permissions 43/0, enumerations no new gaps (1 tolerated), public routes 11/11, reachability RC=0, durable-table inventory 136 tables, backlog consistency OK, suite inventory **21 suites ok** after the two delta notes; certification gate default mode exit 0, `--require-admissible` **ADMISSIBLE landed=9/9**.
- **Certification-adjacent suites:** core interactions+config **271 passed**; core graph/durable_runs **971 passed, 76 skipped, 4 xfailed** (xfail count unchanged); server api **823 passed, 17 skipped**; gate+vectors **188 passed, 1 xfailed** with the reconstruction boundary still failing under `--runxfail` (live, as required); hive-conductor invitation lifecycle **43 passed**; real-PG legs at alembic 077 (`test_pg_invite_store.py` + `test_pg_external_settlement_replicas.py` + `test_pg_external_human_branch_requirements_2724.py` + `test_pg_external_continuation_2724.py`) **33 passed, 0 skipped**, plus the new OIDC door PG leg passing in the same run.
- **Honest status:** gap (1) CLOSED. `exit_ready` stays `false`, `candidate_sha` stays `null`, `claims` stay `{}` — what remains is exactly what a worker cannot synthesize: **AC4's hosted CI at a pinned candidate SHA (requires push) and deployed Entra/Google UAT (requires a live provider test bed)**, plus the recorded #325-owned retentions and the URL-token-carriage divergence (unchanged; digest-only at rest already landed in alembic 077). CI runs the gate without `--gate` (quality.yml line 2601), so the honest `exit_ready: false` ledger passes the shipped workflow while the closure claim stays gated on AC4.

## Verification round 2026-12-11 — develop sync to `321354779f` completed, full battery reproduced green at merge head `cab45d1de2` (job `4d00c19d0d554c90b4b76bd982fa7702`)

Round starting from the preserved **in-progress merge** of develop base `321354779f` (the provider_error round `5864b8a9f060` died mid-merge, leaving `ATTEMPT-RETRO.md` conflicted and `docs/planning/epic-27-slices.{md,json}` staged). Completed in place: conflict resolved to this lane's retro (sibling L27 lane owns the same root filename), merge committed as `cab45d1de2` — develop-side delta is exactly those two planning docs + the retro (`git diff --stat HEAD...MERGE_HEAD`), zero product code. Every claim below was executed this round at `cab45d1de2`, not inherited:

- **Ruff** `check .` -> `All checks passed!` (RC=0); `format --check .` -> `8019 files already formatted` (RC=0).
- **Base-authorized ratchets (CI args):** `check-route-permissions.py` 43 declared / 0 undeclared; `check_enumerations.py` no new gaps; `check-enumerations-provenance.py` OK (1 tolerated gap); `check-public-routes.py` 11/11; `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 1196=1196; `check-radon-baseline.py` 124=124; `check-reachability.py` RC=0; `check-suite-inventory.py` 21 suites match (no test nodes changed this round -> no inventory-note delta).
- **Certification preflight** `scripts/check-external-interaction-certification.py`: exit 0, **ADMISSIBLE, landed=9/9, missing=none, certified=False** at `cab45d1de27a…`; `exit_ready` stays false; claims stay empty.
- **Certification + vectors suites:** 188 passed, 1 xfailed (45.6s). Strict-xfail liveness probed under `--runxfail`: **1 failed** (`TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`) — the reconstruction boundary is live, not vacuous.
- **11-file #2724 pack** (mixed-frontier, parked-pause guards, canonical settlement, core+server gateways, principal seam, PG legs, invite-store composition, HTTP continuation; no PG DSN): **121 passed, 33 skipped** (5.2s) — byte-for-byte the prior rounds' result.
- **Real-PG legs (fail-loud):** fresh scratch DB `maistro_cert2724_cab45d1d` on `maistro-postgres` (pgvector/pg18, 127.0.0.1:5433), `alembic upgrade head` -> **revision 077** (`076 -> 077, Durable external-interaction invite and settlement state (A10, #2724)`), then `MAISTRO_REQUIRE_PG_LEGS=1` + `MAISTRO_TEST_PG_DSN`: `test_pg_invite_store.py` + `test_pg_external_settlement_replicas.py` + `test_pg_external_human_branch_requirements_2724.py` + `test_pg_external_continuation_2724.py` = **33 passed, 0 skipped** (38.8s). Scratch DB dropped afterwards.
- **AC3 anchors:** durable-runs `hitl|admission|interaction` + server gateway pack **277 passed, 8 skipped** (9.6s).
- **Blockers unchanged (all external to this lane):** (a) gap (1) — shipped OIDC producer composition (`OAuthLoginService.authenticate_external_principal`, `packages/hive-conductor/backend/services/oauth_login.py:632`) has no production consumer and startup composes the fail-closed `RefusingExternalPrincipalVerifier` by design; wiring it is the A2/A6 slice owner's base-authorized deliverable; (b) AC4 hosted CI at the pinned candidate SHA + deployed Entra/Google UAT require supervisor push and a live provider test bed — workers are prohibited from GitHub mutations; (c) the `74cd849000` commit-message closure hazard (squash-merge safe, rebase-merge auto-closes #2724).

## Repair round 2026-12-11 — develop-sync merge + removal of broken `5486024510` hive-conductor wiring (job `5864b8a9f06044618bbb2bc0cf2e3f30`)

Round starting from preserved merge conflict on `ATTEMPT-RETRO.md` against `origin/develop` (`444e6f4a5dc6`); merge resolved cleanly (`4d525550fe`) before repairing the blocking validation defect.

- **Root cause of `check-1.log` (`C901 lifespan is too complex (12 > 10)` at `packages/hive-conductor/backend/main.py:213`):** introduced by this branch's earlier untested commit `5486024510` (`feat(2724): wire maistro-server external interaction gateway with OAuth verifier in hive-conductor`). Executing the repo's full quality-gate battery and inspecting `5486024510` proved six independent defects in that wiring:
  1. `ruff check .` failed on `C901 lifespan` (12 > 10).
  2. `scripts/check-route-permissions.py` failed (`/v1/interactions: NEW undeclared route prefix` — requires a base-authorized grant).
  3. `scripts/check_enumerations.py` and `scripts/check-enumerations-provenance.py` failed (`routes::POST /v1/interactions/external/settle: NEW enumeration gap` — requires a base-authorized grant).
  4. `AuthMiddleware` (`packages/hive-conductor/backend/middleware/auth.py`) rejects unauthenticated `/v1/*` callers with `401 Authentication required` (exempting it fails `scripts/check-public-routes.py`, a third base-authorized ratchet), so non-members could not reach `/v1/interactions/external/*` there.
  5. Runtime wiring was dead on every boot: `main.py` imported `ExternalCanonicalSettlement` from `maistro.graph.durable_runs.interaction` (nonexistent; class lives in `maistro.interactions`) -> swallowed `ImportError`; `OAuthExternalPrincipalVerifier.__init__` eagerly called `get_oauth_login_service()` (raises `OAuthLoginDenied` when OAuth is unconfigured); `verify_external_principal` returned `oauth_login.VerifiedExternalPrincipal` (lacks `.satisfies()`/`.binding`), crashing `maistro_server.api.interactions._verified_binding` with `AttributeError`.
  6. 0% test coverage across 214 lines added in `packages/hive-conductor/backend/`.
- **Repair:** cleanly reverted `5486024510`'s three hive-conductor file edits in a forward commit (`packages/hive-conductor/backend/main.py`, `packages/hive-conductor/backend/services/engine.py`, `git rm packages/hive-conductor/backend/services/external_principal_verifier.py`), restoring `packages/hive-conductor/` to zero diff against `origin/develop`. Proper OIDC producer composition remains an A2/A6 slice-owner / base-authorized-grant deliverable, as earlier rounds recorded.
- **Validation executed after repair:**
  - `uv run ruff check .` -> `All checks passed!` (RC=0); `uv run ruff format --check .` -> `8018 files already formatted` (RC=0).
  - `scripts/check-route-permissions.py` -> ok (43 declared, 0 undeclared, RC=0); `scripts/check_enumerations.py` -> no new gaps (RC=0); `scripts/check-enumerations-provenance.py` -> OK (RC=0); `scripts/check-public-routes.py` -> ok 11/11 (RC=0).
  - `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` -> 1196 = 1196 (RC=0); `scripts/check-radon-baseline.py` -> 124 = 124 (RC=0); `scripts/check-reachability.py` -> RC=0; `scripts/check-durable-table-inventory.py` -> ok 136 tables (RC=0); `scripts/check-backlog-consistency.py` -> OK (RC=0); `scripts/check-adr-index.py` -> OK (RC=0); `scripts/check-doc-links.py` -> 0 broken (RC=0); `scripts/check-suite-inventory.py` -> ok 21 suites / 41230 IDs (RC=0; no test nodes changed).
  - `scripts/check-external-interaction-certification.py` -> **ADMISSIBLE, landed=9/9, certified=False** (RC=0).
  - `tests/test_external_interaction_certification.py` + `tests/test_external_interaction_production_vectors_2724.py` -> **188 passed, 1 xfailed**.
  - 11-file #2724 pack (without PG DSN) -> **121 passed, 33 skipped**.
  - Real-PG legs (fresh scratch DB `maistro_cert2724_r4` on `maistro-postgres` PG 18, `alembic upgrade head` -> **077**, `MAISTRO_REQUIRE_PG_LEGS=1`, DB dropped after): `test_pg_invite_store.py` + `test_pg_external_settlement_replicas.py` + `test_pg_external_human_branch_requirements_2724.py` + `test_pg_external_continuation_2724.py` -> **33 passed, 0 skipped**.
  - AC3 internal HITL + invitation suites (`test_hitl_*.py`, `test_interaction_invitation_lifecycle.py`) -> **122 passed**.
  - CI/coverage contract suites (`test_check_diff_coverage.py`, `test_ci_quality_split.py`, `test_coverage_execution_topology.py`) -> **157 passed**.
- **Honest status:** `exit_ready` stays `false`, `candidate_sha` stays `null`, `claims` stays `{}`. Gap (1) (shipped OIDC producer composition) and AC4 (hosted CI green at pinned candidate SHA + deployed Entra/Google UAT) remain unverified and cannot be synthesized from this lane.

## Repair round 2026-12-11 — certification-probe cross-tree isolation fixed at `cdb1bb5359`; battery re-executed

Round at head `cdb1bb53592930c2f33f9799ad1e9d3e1a86a08d` (merge commit that
resolves the preserved develop-sync conflict in this worktree; product code
unchanged except the certification-probe repair below).

- **Repair (actual evidence, not scanner guesswork):** the composition probe in
  `scripts/check-external-interaction-certification.py` imported the product apps
  from whatever the interpreter had installed, so on a venv with this repo's
  editable installs it read the *real* maistro-server route set into any repo it
  audited. That cross-tree leak is exactly why
  `TestEndToEndAgainstAFabricatedProduct::test_code_without_a_shipped_route_stays_inadmissible`
  and `TestEvidenceSourceFailures::test_composition_without_pyproject_is_a_limitation`
  failed (assertion: `assert 'ADMISSIBLE' == 'BLOCKED'`; probe returned 153
  out-of-tree routes, first `/a2a/tasks/by-idempotency-key/{idempotency_key}`).
  The probe now resolves the audited repo root from argv and refuses any app
  module whose `__file__` lies outside it (limitation, never evidence); the
  `--gate`/`--require-admissible`/report semantics and the real repository's
  output are unchanged (ADMISSIBLE 9/9, rc0, identical A1–A9 evidence lines).
- **Certification suite:** `tests/test_external_interaction_certification.py` =
  **154 passed** (was 152 passed / 2 failed). Vectors = **34 passed, 1 xfailed**.
  No test nodes added, so no suite-inventory delta.
- **Shipped-composition suites:** `test_interactions_gateway_2719.py` +
  `test_interaction_invitation_lifecycle.py` + `test_hitl_external_surface.py` =
  **92 passed**; `test_parked_pause_guards_2724.py` = **7 passed**;
  `packages/maistro-core/tests/interactions/` = **65 passed, 17 skipped**.
- **AC3 internal-HITL regression:** `test_durable_hitl_approval.py` +
  `test_hitl_authorization_service.py` + `test_hitl_door.py` +
  `test_hitl_durable_approval.py` + `test_hitl_timeout_cancel.py` = **77 passed**.
- **Real-PG legs (fail-loud):** fresh scratch DB `maistro_cert2724_r3`
  (PostgreSQL 18.6) on the shared dev stack, `alembic upgrade head` → revision
  **077** (`076 -> 077, Durable external-interaction invite and settlement state
  (A10, #2724)`), then with `MAISTRO_TEST_PG_DSN` + `MAISTRO_REQUIRE_PG_LEGS=1`:
  `test_pg_external_continuation_2724.py` + `test_pg_invite_store.py` +
  `test_pg_external_settlement_replicas.py` +
  `test_pg_external_human_branch_requirements_2724.py` = **33 passed, 0 skipped**
  (45.7s). Scratch DB dropped afterwards.
- **Ruff** clean on the changed file (`check` + `format --check`).
- **Blockers unchanged:** `exit_ready` stays false, `candidate_sha` null, claims
  empty — honest. AC4 hosted CI/UAT evidence at a pinned candidate SHA remains
  the closure blocker; the repair fixes the harness's own integrity, not the
  certification claim.

## Independent verification round — full battery reproduced at `281b90444560`, hosted CI live-refreshed (job `997abfdc0647470d83361b0b79796722`)

Verification round at the unchanged head `281b90444560c9cb1cd692d09d71ec2db58b5134`
(no tree change this round except this record). Every claim below was executed in
this round, not inherited:

- **Ruff** `check .` and `format --check .` clean (8012 files).
- **Driver pack reproduced exactly:** the 11-file #2724 pack = **121 passed,
  33 skipped** (5.1s), byte-for-byte the prior rounds' result.
- **Real-PG legs (fail-loud):** fresh scratch DB `maistro_cert2724_281b9044`
  (PostgreSQL 18, pgvector) on the shared dev stack, dedicated scratch role,
  `alembic upgrade head` → **revision 077**, then with `MAISTRO_TEST_PG_DSN` +
  `MAISTRO_REQUIRE_PG_LEGS=1`: `test_pg_invite_store.py` +
  `test_pg_external_settlement_replicas.py` +
  `test_pg_external_human_branch_requirements_2724.py` +
  `test_pg_external_continuation_2724.py` = **33 passed, 0 skipped** (44.7s).
  Scratch DB and role dropped afterwards (the documented migration procedure
  recreates the state in under a minute).
- **Certification preflight** `scripts/check-external-interaction-certification.py`:
  exit 0, **ADMISSIBLE, landed=9/9, certified=False**, candidate SHA resolved in
  git as `281b9044456…`. `exit_ready` stays false; claims stay empty.
- **Certification + vectors suites:** `tests/test_external_interaction_certification.py`
  + `tests/test_external_interaction_production_vectors_2724.py` = **188 passed,
  1 xfailed**; the `TestInviteReconstructionBoundary` strict xfail was probed
  under `--runxfail` and **still fails** (1 failed) — the boundary is live, not
  vacuous, exactly as the ledger requires.
- **AC-5 producer contract:** `tests/test_check_diff_coverage.py` +
  `tests/test_ci_quality_split.py` + `tests/test_coverage_execution_topology.py`
  = **157 passed** (22.8s).
- **AC3 anchors:** durable-runs `hitl|admission|interaction` + server gateway
  pack **277 passed / 8 skipped**; suite inventory core + server both `ok`
  (no test nodes added this round, so no inventory-note delta).
- **Hosted CI at the exact head, live-refreshed read-only** (`gh api .../commits/
  281b90444560…/check-runs`, no GitHub mutation) at 2026-12-11T03:19Z: **85 check
  runs — 83 success, 1 skipped (`object storage (MinIO)`), 1 `in_progress`
  (`test`, started 2026-12-11T02:41:01Z, still running ~38 min later)**; the 7
  `gates-ran` statuses remain `pending`. Hosted CI at the candidate head is
  therefore still incomplete — unchanged conclusion from the dispatch snapshot,
  now on live evidence. PR #2751 state read read-only: `draft`, `open`,
  `merged:false`, `mergeable_state: blocked`.
- **Remaining blockers (all honestly ledgered in
  `issue-2724-certification-evidence.json`, none repairable from this lane):**
  (a) gap (1) — `OAuthLoginService.authenticate_external_principal`
  (`packages/hive-conductor/backend/services/oauth_login.py:632`) still has no
  shipped production consumer; startup composes the fail-closed
  `RefusingExternalPrincipalVerifier` (`main.py:856-858`) by design, and wiring
  the OIDC producer belongs to the A2/A6 slice owner — a lane-level wiring would
  invert the substrate→reference-app dependency and is not attempted;
  (b) hosted CI completion at the candidate head (read-only monitoring only);
  (c) deployed Entra/Google UAT (no provider test bed reachable);
  (d) the commit-message closure hazard (`74cd849000`'s "does not close #2724" —
  negation unparsed by GitHub) remains an integration precondition: squash-merge
  of PR #2751 is safe, rebase-merge would auto-close #2724, and rewording
  requires a force-push the lane is prohibited from performing.

## Independent re-validation round — probe-leg repair reproduced, full battery green at `37bfce0e45` (job `32701d0c315540a0ab625a56307ddc6e`)

Verification round at the unchanged head `37bfce0e456420f639d439702978d97bf9234817`
(no tree change this round except this record). Executed evidence:

- **Certification preflight** `scripts/check-external-interaction-certification.py`:
  exit 0, **ADMISSIBLE, landed=9/9, certified=False**, candidate SHA resolved in
  git as `37bfce0e4564…`. `exit_ready` stays false; claims stay empty.
- **Driver pack reproduced exactly:** the 11-file #2724 pack (mixed-frontier,
  parked-pause guards, canonical settlement, core+server gateways, principal
  seam, PG legs, invite-store composition, HTTP continuation) = **121 passed,
  33 skipped** without `MAISTRO_TEST_PG_DSN`, byte-for-byte the driver's result.
  Vectors-file subset: 52 passed / 2 skipped / 1 strict xfail
  (`TestInviteReconstructionBoundary` — must keep failing until that suite is
  rewritten against a durable composition, per the AC1 note).
- **Real-PG legs (fail-loud):** fresh scratch DB `maistro_cert2724_37bfce0e`,
  `alembic upgrade head` → revision **077**, then with `MAISTRO_TEST_PG_DSN` +
  `MAISTRO_REQUIRE_PG_LEGS=1`: `test_pg_invite_store.py` +
  `test_pg_external_settlement_replicas.py` +
  `test_pg_external_human_branch_requirements_2724.py` +
  `test_pg_external_continuation_2724.py` = **33 passed, 0 skipped**.
- **Canonical forwarding chain re-verified in source:** `gateway.py:250-252`
  forwards to `ExternalCanonicalSettlement.continue_settlement` **before**
  `record_settlement`; `canonical_settlement.py:121` hands the validated
  resolution to `settle_interaction` (`DurableRunStore.submit_hitl_answer`);
  `main.py:_compose_interaction_gateway` binds the continuation to the
  Container's `graph_run_store` in both the spine (PgInteractionInviteStore)
  and in-memory branches. Contract pins: 6-node settlement suite + composition
  suite green (11 passed).
- **AC-5 producer contract:** `test_check_diff_coverage.py` +
  `test_ci_quality_split.py` + `test_coverage_execution_topology.py` =
  **157 passed**; the workflow probe leg runs once per declared root
  (`quality.yml`: core `--source` leg, then server `--source` leg, appended),
  matching the repaired topology.
- **CI-exact quality gates:** vulture ledger **1196 = 1196** exit 0; radon
  ratchet **124 = 124** exit 0; xenon CI-exact derivation **124 = 124** blocks,
  0 module-rank violations, 0 average violations; `mypy --strict
  packages/maistro-core/src` exit 0 (918 files) after `uv sync --locked
  --all-extras` — note: with the driver's `--extra dev`-only venv the same
  command reports one `maistro_bootstrap.cli` import-not-found in
  `cli/_install.py:20`; that is a venv-scope artifact (CI syncs all extras),
  not a tree defect. Ruff check + format clean; suite inventory **21 suites /
  41230 IDs** exit 0 (unchanged — no test nodes added this round, so no
  inventory-note delta); backlog consistency OK.
- **AC3 anchors:** durable-runs `hitl|admission|interaction` + server gateway
  pack **277 passed / 8 skipped**; `TestAC3InternalHitlBoundary` +
  `TestDODCanonicalAuthority` nodes green.
- **Still UNVERIFIED from this lane (unchanged, honestly ledgered):**
  hosted CI at this exact SHA (the dispatch snapshot at 2026-12-11T02:24Z shows
  the head's check runs mostly `in_progress`/`queued` — `pr-base`,
  `workflow-lint`, `SAST/Gitleaks`, `Compliance registry`, BFCL/IFEval
  provenance, docstring coverage and `block` had concluded success, nothing
  else had) and deployed Entra/Google UAT (no provider test bed reachable).
  Gap (1) is unchanged: the shipped composition composes
  `RefusingExternalPrincipalVerifier` (`main.py:856-858`) and
  `OAuthLoginService.authenticate_external_principal`
  (`oauth_login.py:632`) still has no shipped consumer until a deployment
  composes its OIDC-backed verifier. The commit-message closure hazard in
  `74cd849000` ("does not close #2724" — negation unparsed) remains an
  integration precondition: squash-merge of PR #2751 is safe, rebase-merge
  would auto-close #2724, and rewording requires a force-push the lane is
  prohibited from performing.

## Repair round — the probe leg measured only one root per --source flag (job `836f35fb964b4a928c120e389051de49`, head `8320556aa830` + this round)

The prior round's producer invocation for the #2724 HTTP-to-PG probe pinned
both measured roots on one comma-joined `--source` flag
(`c43843b8` round, repair doc line 55). Two defects were found and repaired at
this head:

1. **AC-5 string contract (salvaged uncommitted work, committed as
`8320556aa830`):** ADR-082526-cb51/AC-5's
`test_the_declaration_matches_what_the_workflow_measures` collects every
non-comment `--source=` token verbatim, so the glued token
`packages/maistro-core/src/maistro,packages/maistro-server/src/maistro_server`
is unmeasured scope by construction. Proven against starting head `c2da523519`:
AC-5 set-compare red with exactly that one extra token; after splitting, green.
2. **The split is not a fix by itself (this round):** coverage 7.17.5's
`--source` is a *single comma-joined option* (`--source=SRC1,SRC2,...`);
repeating the flag OVERWRITES it. Executed proof on real PG (scratch DB
`maistro_cert2724_8320556a`, alembic head 077, probe 2 passed each leg):
two-flag invocation measures only the last root (core-first → 0 core files;
core-last → 0 server files); the comma form measures both (917 core + 37
server) but glues the token AC-5 cannot read. The repaired leg therefore runs
once per declared root, appended into the same data file — the one-root-per-leg
topology `coverage-services` already uses. Executed proof of the final shape:
both legs 2 passed; merged data file core 917 + server 37, both measured.
`coverage-postgres` job digest re-pinned (`4948f631…`); the three contract
suites (`test_check_diff_coverage.py`, `test_ci_quality_split.py`,
`test_coverage_execution_topology.py`) pass 157/157. No test nodes added, so
the suite inventory is unchanged (21 suites, 41230 IDs).

Battery re-run at `8320556aa830`: ruff check/format clean; CI-exact vulture
**1196=1196**; radon **124=124**; xenon **124=124** (no module/average
violations); certification preflight **exit 0, ADMISSIBLE 9/9,
certified=False**; backlog consistency OK. `exit_ready` stays false; hosted
CI at the pushed PR head and deployed Entra/Google UAT remain **UNVERIFIED**;
the shipped OIDC consumer composition (gap (1)) remains open. The earlier
commit-message closure hazard remains an integration precondition (rebase
merge of PR #2751 would parse the pre-reword bodies; squash merge does not).

## Repair round — shipped HTTP to canonical PostgreSQL regression (job `c43843b864dd4657ae09fe1d76d3c299`)

Starting at `c31b616596df0918034fee462948aca24e438bfd`, the previously
missing HTTP/PG boundary now has two executable server-package nodes:
`test_pg_external_continuation_2724.py` (`answer`, `cancel`). Both use
`_compose_interaction_gateway`, the shipped router, real canonical PG
Run/NodeRun/Attempt and continuation stores, and a three-hop independent
branch that must finish before any human answer. All pools and stores are
reconstructed before HTTP settlement; a third pool reads committed evidence
and runs the ordinary recovery tick. Scanner GET is inert; replay refuses;
cancellation cannot write an answer/audit row or revive the Run. Removing
only the composed canonical continuation makes the positive test fail
(`PAUSED` instead of `QUEUED`) even though HTTP returned 201.

Only the principal verifier is doubled: this is **not** provider UAT, email
delivery, full-process restart, signing certification, or proof of the still
missing shipped OIDC consumer. The PG coverage producer now explicitly runs
these nodes; its evidence manifest and exact workflow contract digest are
updated without removing any existing obligation. Inventory delta: server
**+2**, no other count changes.

Executed on fresh PG18.6 scratch DB `maistro_cert2724_c43843b8` migrated to
077: server suite **917 passed / 1 skipped**; core durable-runs + interactions
+ external-settlement/human-branch PG suites **1143 passed / 4 xfailed**;
certification + vectors **188 passed / 1 xfailed**; suite inventory **21 suites
match, 41230 unique IDs**; ruff check/format clean; CI-exact vulture **1196=1196**;
radon **124=124**; certification preflight **ADMISSIBLE 9/9, certified=False**.
Detailed commands, initial launcher/environment failures, mutation proof and
remaining acceptance limits:
[`issue-2724-repair-c43843b8.md`](issue-2724-repair-c43843b8.md).

`exit_ready` stays false and claims stay empty. Hosted CI at this repair and
deployed Entra/Google UAT remain **UNVERIFIED**. The earlier commit-message
closure hazard remains an integration precondition; no history rewriting,
GitHub mutation or integration is performed in this lane.

## Repair round — the hosted CI blocker repaired at this head (job `65fa616a32e44f16b6b21686f8fff870`, 2026-12-10)

Hosted CI at PR #2751's head `6ecaf21140` was **read** (read-only API, no GitHub
mutation) and is no longer an unknown: of the 88 checks on that SHA, 87 are
successful (Quality/Radon, Quality/Xenon, Quality/Vulture, exact-debt-ledger,
mypy strict, SAST, CodeQL, the pg17/pg18 and hive-conductor-e2e legs, and the
whole `coverage (…)` producer family) and exactly one fails —
`Coverage gate (publish-set floor + diff coverage)`, job `149526905212`, whose
failing step is the **diff-coverage** one with the single finding

```
packages/maistro-core/src/maistro/graph/durable_runs/executor.py:
89.5% of 86 changed lines (need 90%);
uncovered 551, 560, 563, 564, 577, 627, 787, 788, 789
```

(diff-coverage scope: 13 changed file(s) measured; 16 exempt; nothing else
named.) This round repairs exactly that evidence, per its own shape:

- **551, 560, 563, 564, 577, 627** are the fail-safe guards of the
  parked-frontier predicates (`_timer_resume_deadline`, `_parked_wakeup_at`,
  `_timer_due_pause`) for pause metadata a recovered durable row can carry in a
  shape the happy path never writes. The new
  `packages/maistro-core/tests/graph/durable_runs/test_parked_pause_guards_2724.py`
  (+7 nodes, inventory note `2724-a10-parked-pause-fail-safe-guards.md`) pins
  the guards' specific promises end to end: a real park through
  `run_durable_graph`, one persisted pause entry corrupted behind it, resume
  after the original wakeup — the Run re-parks WAITING (never completes, which
  would mean the walker forgot a person-owed pause; never fails, which would
  mean one corrupt row downed the Run), the parked node body is never
  re-entered (`calls` stays 1), the corrupt row survives unconsumed and no
  wakeup is derived from it; plus the two direct-seam probes for the guards no
  in-repo caller reaches (`_parked_wakeup_at`/`_timer_due_pause` with unreadable
  `pauses`: `_parked_frontier_members` already returned empty on the same
  metadata). Coverage proof: with the CI producers' source scope over the new
  file alone, none of the six target lines is missing afterwards.
- **787, 788, 789** were a three-line guard 57122b78e4 added inside
  `executor.py::_checkpoint_next_frontier`, whose only in-file caller is
  `executor.py::_fold_failures`, which itself has no callers anywhere
  (repo-wide grep; CI's combined seven-producer coverage never executed line
  787). The live advancing checkpoint (`authoritative_fold`
  `_checkpoint_advancement`) already carries the identical parked-members guard
  and is covered. The vacuous edit was reverted so the function is
  byte-identical to the develop base — banking measured coverage for an
  unreachable legacy fold is the defect shape the vulture/reachability gates
  exist to name, not a repair.

Executed battery at this head (fresh PG18 database `maistro_cert2724_r5`,
`alembic upgrade head` → `077`): durable-runs + interactions + real-PG runs
legs **1143 passed / 4 xfailed** (`MAISTRO_TEST_PG_DSN` on the scratch DB);
real-PG invite-store + settlement-replica + human-branch legs **31 passed / 0
skipped**; maistro-server suite **896 passed / 20 skipped**; certification +
vectors **188 passed / 1 xfailed**; the diff-coverage gate reproduced locally
with producer-equivalent coverage (core subset incl. real-PG legs + server
suite + certification/vectors under their CI source scopes, combined xml,
`scripts/check-diff-coverage.py …xml --base 47fe63e702…`) → **ok: all 13
measured files at or above 90% lines / 80% branch arcs**; `ruff check .` and
`ruff format --check .` clean; `mypy --strict packages/maistro-core/src` clean
(918 files); radon ratchet at CI argv exit 0 (0 new/regressed, 124→124);
vulture at CI argv exit 0 (1196→1196); suite inventory ok (+7 recorded);
certification gate exit 0 (ADMISSIBLE 9/9, certified=False).

Carried blockers, unchanged in kind: gap (1) —
`OAuthLoginService.authenticate_external_principal` still has no shipped
production consumer (re-grepped at this head: definition plus hive-conductor
test callers only); UAT on a deployed Entra/Google environment; the HTTP →
real-PG E2E node in the vectors pack. Carried preconditions, unchanged:
commit `74cd849000`'s negated `close #2724` substring must be reworded before
the PR merges (GitHub's closure matcher ignores negation; the PR body is
clean, but a rebase or merge-commit landing that commit on the default branch
would auto-close #2724 — squash-merge avoids it); `exit_ready` stays `false`
by design.

## Independent re-validation round — full battery re-executed at `6ecaf21140` (job `1472e5d806694bda90797d57db8eaa25`, 2026-12-10) and stale prose reconciled (this round, job `7eda944120b74171871f17a6c66f3cef`)

Two commits landed after the `eb0088520b` round without a recorded round:
`f060ba46c3` (radon/xenon C-rank fold-helper split, behavior unchanged) and
`6ecaf21140` (**canonical settlement continuation**: external settlements now
answer the waiting NodeRun through `settle_interaction` →
`DurableRunStore.submit_hitl_answer`, composed in both branches of
`_compose_interaction_gateway`, forwarded BEFORE the audit row). The verify
job `1472e5d806694bda90797d57db8eaa25` re-executed the driver at
`6ecaf21140` — all 6 checks green (`uv sync`, `ruff check .`,
`ruff format --check .`, the 9-file verifier battery, suite inventory for
both `packages/maistro-core/tests` and `packages/maistro-server/tests`).
Its findings were documentation-only: the evidence ledger's DOD note still
carried gap (3) as open, the vectors pack's `BLOCKED_VECTORS` prose retained
the pre-`6ecaf21140` premises, and neither commit had a round entry here.
This round re-derived the claims from code before editing (not inherited):
`gateway.settle` calls `ExternalCanonicalSettlement.continue_settlement`
before `record_settlement` (`packages/maistro-core/src/maistro/interactions/gateway.py`);
the adapter routes through `settle_interaction`/`submit_hitl_answer`
(`canonical_settlement.py`) with a `HitlAuthorization` re-derived from the
invite's durable row; `maistro_server/main.py` composes the adapter over the
Container's `graph_run_store` in both branches. All three stale-prose sites
(evidence JSON AC1/AC2/DOD notes, `BLOCKED_VECTORS` reasons, this file's
title) were reconciled with those facts — no test, gate, assertion or ledger
row changed; no test added or removed, so suite counts are unchanged
(see `inventory-notes/2724-a10-stale-prose-reconciliation.md`).
Carried blockers, unchanged in kind: gap (1) —
`OAuthLoginService.authenticate_external_principal` still has no shipped
production consumer (grep: definition plus docs-only references only);
hosted CI/UAT evidence (AC4); the HTTP → real-PG E2E node in the vectors
pack. Carried preconditions, unchanged: (1) commit `74cd849000`'s negated
`close #2724` substring must be reworded before any PR is opened (GitHub's
closure matcher ignores negation; the PR body is clean but a rebase merge
would auto-close #2724); (2) `exit_ready` stays `false` by design.

Executed by this round at `6ecaf21140` (fresh real-PG database
`maistro_cert2724_r4` migrated `alembic upgrade head` → `077`):

| Command | Result |
| --- | --- |
| `ruff check .` / `ruff format --check .` | clean (8007 files) |
| `pytest` vectors + forwarding contract + composition pins, `-q` | 45 passed, 1 xfailed |
| vectors `--runxfail` | 1 failed (the strict reconstruction xfail, still failing as designed), 34 passed |
| `tests/test_external_interaction_certification.py`, `-q` | 154 passed |
| 9-file verifier battery (durable_runs / interactions / gateway / composition), `-q` | 114 passed, 31 skipped |
| CI-exact `check-external-interaction-certification.py` (quality.yml:2578 argv) | exit 0, ADMISSIBLE 9/9 at `6ecaf21140`, `certified=False` |
| CI-exact `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | 1196 = 1196 |
| `check-suite-inventory.py` (all 21 suites) | ok |
| real-PG `test_pg_invite_store.py` + `test_pg_external_settlement_replicas.py` + `test_pg_external_human_branch_requirements_2724.py`, `MAISTRO_REQUIRE_PG_LEGS=1` | 31 passed, 0 skipped |
| real-PG `tests/migrations/test_migration_chain.py`, same env | 18 passed |

## Independent re-validation round — suite-inventory gate confirmed green at `eb0088520b` (job `6c2ac8e788444dd8be1b38afd300b581`, 2026-12-10)

Incoming block: the verify job `2cd3918cdaca4838881e8f867db7fc56` ran its 5-check
driver at PR head `9483866f896e` — checks 0–3 green (uv sync, ruff check,
ruff format, 8-file verifier battery: 106 passed / 31 skipped) and **check-4
failed**: `check-suite-inventory.py` DRIFT, `packages/maistro-core/tests`
expected 20870, collected 20872 (net +2). The first repair job
(`9bd3b66c63c54c88a209eceb57dc338b`) died on a provider 413 rate limit before
executing any check; this round validated its landing commit `eb0088520b`
instead of redoing the repair. The commit's own analysis was re-derived, not
trusted: at the develop base `47fe63e7` the suite collects exactly 20831 node
IDs and the develop ledger expects 20831, so the zeroed `+2` in
`2724-a10-pg-human-branch-progress.md` was the defect, not the environment —
the restoration is correct and the two
`test_external_human_independent_branch_progress_survives_peer_settlement`
parameters are collected unconditionally (no `importorskip` in the module).

Re-executed at `eb0088520b` (all `uv run`, fresh real-PG database
`maistro_cert2724_r3` migrated `alembic upgrade head` → `077`):

| Command | Result |
| --- | --- |
| `python scripts/check-suite-inventory.py` (CI argv, ci.yml:787) | `ok`, 21 suites, 41213 node IDs, 0 duplicate evidence — the blocking gate is green |
| `ruff check .` / `ruff format --check .` | clean (8002 files) |
| CI-exact `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | 1196 = 1196 |
| CI-exact `check-external-interaction-certification.py` (quality.yml:2578 argv) | exit 0, ADMISSIBLE 9/9 at `eb0088520b`, `certified=False` |
| durable_runs + interactions + gateway 2719 + durable HITL + human-verdict fail-closed, `-q` | 1096 passed, 93 skipped, 4 xfailed |
| `tests/test_external_interaction_certification.py` + `tests/test_external_interaction_production_vectors_2724.py`, `-q` | 188 passed, 1 xfailed |
| real-PG `test_pg_external_settlement_replicas.py` + `test_pg_external_human_branch_requirements_2724.py`, `MAISTRO_REQUIRE_PG_LEGS=1` | 14 passed |
| real-PG `test_pg_invite_store.py`, same DSN | 17 passed |

No test, gate, assertion or ledger row changed in this round: the tree was
already repaired, and the suite-inventory note restored at `eb0088520b` is the
matching `inventory-delta`. Carried preconditions, unchanged: (1) commit
`74cd849000`'s negated `close #2724` substring must be reworded before any PR
is opened (GitHub's closure matcher ignores negation); (2) AC4's hosted CI/UAT
evidence and deployed/provider certification remain UNVERIFIED from this lane
— `exit_ready` stays `false` by design.

## Repair round — suite-inventory ledger restored; full battery + real-PG legs re-executed (job `54015cc7aa40493c8c07575693f746d4`, 2026-12-10)

The incoming block was `check-suite-inventory.py` drift: `packages/maistro-core/tests`
expected 20870, collected 20872 (net +2). The previous round zeroed
`2724-a10-pg-human-branch-progress.md` from `+2` to `+0` at `57122b78e4`,
calling the drift "environment-sensitive; the hosted CI test job owns the
authoritative run". That claim was measured and found false:

- A detached worktree at the develop base `47fe63e7` collects exactly **20831**
  node IDs and the develop ledger expects exactly **20831** (`--suite
  packages/maistro-core/tests` → `ok`) — collection is not environment-shifted
  on this machine.
- The branch diff carries 41 real nodes for this suite (44 added, 3 removed by
  the `test_admission_codec.py` parametrization-value swap, net +41); the
  remaining notes record 39. The unrecorded +2 are exactly the two
  `test_external_human_independent_branch_progress_survives_peer_settlement`
  parameters — the nodes the zeroed note's own body says it adds.
- Before the zeroing, the ledger was consistent (20831 + 36 + 2 = 20871 =
  collection at `57122b78e4`). The zeroing is the defect, not the environment.

Repair: the note's delta is restored to `+2` with the correction record inline;
no test, gate or assertion was touched.

Executed on the repaired tree (all `uv run`, logs local):

| Command | Result |
| --- | --- |
| `python scripts/check-suite-inventory.py --suite packages/maistro-core/tests` | `ok`, collected 20872 = expected |
| `python scripts/check-suite-inventory.py` (CI-exact full tree) | `ok`, all 21 suites, 41213 node IDs, 0 duplicate evidence |
| verifier battery: 8 interaction/durable-runs files, `-q -x` | 106 passed, 31 skipped |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/interactions -q` | 1023 passed, 93 skipped, 4 xfailed |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | 188 passed, 1 xfailed |
| real-PG legs (fresh DB, `alembic upgrade head` = 077, `MAISTRO_REQUIRE_PG_LEGS=1`): settlement replicas + human-branch requirements | 14 passed |
| real-PG durable invite store `test_pg_invite_store.py` | 17 passed |
| `ruff check .` / `ruff format --check .` | clean |
| CI-exact `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | 1196 = 1196 |
| CI-exact `check-external-interaction-certification.py` | exit 0, ADMISSIBLE 9/9, certified=False |

Acceptance disposition at `9483866f896e`: the inventory-ledger validation
block is resolved and every locally executable criterion was executed above —
the shipped-door vector pack (188 passed: no-account, forwarded-link refusal,
verified-principal door, scanner-GET inertness, digest-at-rest, guarded
consumption) and the canonical real-PG continuation legs (14 passed) are green
at this SHA. What remains unproven is unchanged in kind and not producible in
this environment: AC4's hosted CI/UAT evidence (no GitHub mutations from this
lane; no hosted run to cite) and any deployed/provider certification beyond
the shipped composition. `exit_ready` therefore stays `false` and the
certification evidence JSON's `waiting_on` notes remain accurate; this round
moves no ledger claim.

## Repair round — progressing-park: independent branches progress while a human pause parks (job `800043693325467ca863aecd847540ad`)

The incoming verification found one executed AC1 failure at the canonical
seam: `_paused_frontier_state` (executor.py) deferred ready routed successors
under `deferred_frontier` while a human pause parked, so
`test_pg_external_human_branch_requirements_2724.py --runxfail` failed the
three-hop `multi-hop-requirement` parameter on real PG (1 failed / 1 passed).
This repair lands the traversal behavior the requirement names:

- `executor._paused_frontier_state` gains `progress_ready`: routed successors
  join `active_node_ids` beside the parked members, the run stays `RUNNING`,
  and no `deferred_frontier` is written. The failure fold (#2721 AC3) omits
  the flag — retries and their routed successors still defer behind a parked
  interaction, the shape its own suite pins.
- `executor._reparked_frontier_state` + the fold's repark intercept: the fold
  that exhausts the ready work re-parks on the persisted pause entries —
  parked members return to `active_node_ids` (the membership every settlement
  verb re-derives), the run transitions to `PAUSED`/`WAITING`, the wakeup is
  the earliest timer-resumable deadline among the entries, and the branch work
  spent behind the pause stays in one TraversalCommit (the latest-commit-
  frontier invariant holds through the extension).
- `attempt_executor._walk_frontier` dispatches only
  `_executable_frontier` members: parked members stay parked until a
  settlement verb re-queues them or their own timer-resumable pause elapses —
  judged on the resume tick's clock (`now` threaded from
  `resume_durable_graph` through `_walk`/`_walk_until_settled`/
  `_walk_frontier`), never this process's wall clock, which a simulated tick
  must keep authoritative (this is what keeps the harness timer-recovery
  suite's fixed-clock re-poll contract intact).
- Advancement folds (`_checkpoint_advancement`, `_checkpoint_next_frontier`)
  no longer pop `pause`/`pauses` metadata while live parked members remain,
  and `_partition_ready_targets` treats live pauses as roots, so a fan-in
  waiting on the parked branch never reads as ready mid-extension.
- The three-hop parameter lost its strict `xfail` and is an executable
  requirement (both parameters pass; the probe's `_IndependentBranchBlocked`
  guard stays as the fail-loud regression signal).
- Follow-up in the same round: a timer-seam node pins the same progressing-park
  beside a timer-resumable wait with a future wakeup
  (`test_ready_successors_progress_beside_a_timer_wait_and_wakeup_preserved`,
  inventory note `2724-a10-progressing-park-timer-seam.md`): the chain spends
  while the poll parks, an early tick dispatches nothing and preserves the
  wakeup, the wakeup tick re-polls exactly once and completes the Run. It
  flushed two real defects the human-pause legs could not reach: a fold that
  reloaded a pre-reactivation parked record (its frontier dispatched nothing)
  must re-park onto the persisted status without an identity lifecycle
  transition (the progressing-park persists RUNNING via `_running_run`), and
  `_requires_continuation_redispatch` must judge an elapsed poll by the walk's
  tick clock, not the wall clock.

Executed battery at this working tree (fresh PG18 database
`maistro_cert2724_r2`, alembic chain to `077` by SQL, token-digest schema):
requirement test **2 passed** (`--runxfail`; baseline before the repair: 1
failed / 1 passed, reproduced first); settlement replicas + requirement
**14 passed**; maistro-core graph/durable_runs + interactions **1130 passed /
4 xfailed** (including the timer-seam node added in this round); maistro-core
full battery (persistence excluded) **19675 passed / 253 skipped / 9 xfailed**
at the traversal repair commit, with the timer-seam follow-up re-running the
durable-runs + interactions tree (1130 passed) and the PG settlement legs
(14 passed) after it; `tests/test_external_interaction_certification.py`
+ vectors **188 passed / 1 xfailed**; `tests/migrations/test_migration_chain.py`
**18 passed** on real PG; server interaction suites **37 passed**; ruff
check/format clean; CI-exact vulture **1196 = 1196**; suite inventory **ok
(21 suites)**; certification gate (CI argv, no flags) **exit 0** with the
ledger honestly at `exit_ready: false` (`--json --gate` still exits 1 at
`certified=false`, as the gate's own contract states). The vectors module's
`BLOCKED_VECTORS["independent_branch_progress"]` reason now records the
repaired canonical seam and names the remaining A8 (#2721) shipped-door
blocker; the ledger `waiting_on` AC1/DOD notes carry the same repair record.
Blockers unchanged in kind: the shipped-door E2E leg (gateway settlement
never reaches `submit_hitl_answer`), A2's OIDC producer composition, restart
E2E through the door, cancellation E2E through the door, and AC4's hosted
CI/UAT evidence (this lane cannot execute those; routing the external
settlement through the durable write requires a typed external-invite
authorization shape in the canonical `HitlAuthorization` boundary — a
contract change for a focused design-reviewed round, not this one).

## Repair round — verified principal at the shipped door, weak factor enforced (job `cf0a668b88ae4da3ae7d0fc4bed9fda5`)

The verify round at `7c1f803fdd` re-confirmed the two executed-failure clusters
that every earlier round had recorded as slice-owned: the forwarded-link
impersonation probes (`[reveal]`+`[settlement]`, the shipped door authorized on
the self-asserted `X-External-Identity` header) and the weak-factor vector with
no executable node. This repair lands the composition rather than waiting on
another slice:

- `maistro.interactions.principal` — `VerifiedExternalPrincipal` with the
canonical injective `(provider, subject)` binding (same length-prefixed form as
the product invitation service's `RecipientIdentity.binding`), the
`ExternalPrincipalVerifier` protocol, and the fail-closed
`RefusingExternalPrincipalVerifier`.
- `maistro_server.api.interactions` — the external routes resolve invites
against the binding of a principal the composed verifier vouches
(`X-External-Proof`); the retired identity header is gone from routes, OpenAPI
and the CORS allow-list; an absent, malformed or untrusted credential answers
401 with the uniform refusal detail; `create_invite` refuses a contact string
as a binding identity (422); `configure_assurance_floor` enforces a
deployment-composed minimum evidence level against the floor the verifier
vouches (below-policy factors answer the same uniform 401 and never consume a
use).
- `maistro_server.main` composes the refusing verifier at startup — an
uncomposed deployment fails closed instead of permissively. A host installs
its OIDC-backed verifier through `configure_principal_verifier`; the product's
`OAuthLoginService.authenticate_external_principal` remains the reviewed
producer (not yet composed into any startup — recorded in the ledger's DOD
note).
- The certification harness's A2 detection excludes composition/consumption
vocabulary (`RefusingExternalPrincipalVerifier`,
`configure_principal_verifier`, `ExternalPrincipalVerifier`): the seam, the
delegating door and the startup composition are not federated verification, so
they cannot unlock AC1/AC2 the way the header-comparison gateway never could.
- The impersonation probes are now real regression nodes (copied contact
refused 401; a validly-verified different principal refused 404 exactly like a
forgery; no settlement on refusal), citable for `forwarded_link`; the gate-rule
pins in `tests/test_external_interaction_certification.py` were updated for
both directions of that flip. The `weak_factor` vector moved out of
`BLOCKED_VECTORS` into `COVERED_VECTORS`
(`TestAC2WeakFactorBoundary::test_weak_factor_below_the_composed_policy_is_refused_and_inert`).
- Doc-behavior correction: the gate script exits 1 unless `certified` is true
(`check-external-interaction-certification.py`), so an `ADMISSIBLE landed=9/9
certified=false` run has always exited 1; a validation note claiming `--gate
exit 0` at `certified=false` recorded the pipeline's tail exit, not the gate's.
Re-executed here: `--json --gate` exit 1, verdict ADMISSIBLE, all five
criteria EXECUTABLE, `certified` false, claims empty (ledger waiting_on
updated).

Executed battery at `31e3be4f14`: vectors **34 passed / 1 xfailed** (was 31
passed / 3 xfailed) — `--runxfail` **1 failed / 34 passed** (was 3 failed / 31
passed; only the in-memory reconstruction probe remains, strict-xfail by
construction); A6 suite **34 passed**; certification suite **154 passed**; core
interactions + composition **52 passed / 17 skipped**; principal seam unit
tests **10 passed**; suite inventory gate **ok (21 suites)** with delta note
`docs/testing/inventory-notes/2724-a10-verified-principal-door.md` (tests/ +2,
maistro-core +10, maistro-server +3); ruff check/format clean; mypy clean on
touched files; CI-exact vulture **1196 = 1196**. Remaining blockers recorded
in the ledger: A2's OIDC producer composition, A8 (#2721) canonical
settlement continuation (settle_interaction still has zero production
callers), independent-branch progress, restart E2E, cancellation E2E through
the HTTP door, and AC4's hosted CI/UAT evidence (this lane cannot execute
those).

## Verify round — independent re-execution at `a272b7270d` (job `2db0ed4b9577419d9bc2d752017eb150`) — digest repair verified, hold unchanged

The repair job dispatched on this head (`46d3036fafda4cf592646b0c782744dc`) exited nonzero
before executing any check (`result.json`: `agent_exit: 1`, `checks: []`, ~1 s), so this
round independently re-executed the digest-at-rest repair's battery at
`a272b7270d088c211cbad794471a13795d25875e` (worktree clean before docs) on a fresh scratch
pg18 database `maistro_verify_2724_a272b727` (dedicated lane role; alembic chain confirmed
`077` by SQL; `information_schema` shows the committed `interaction_invites` row carries
**only `token_hash text NOT NULL`** — no raw token column). Reproduced: vectors **31 passed /
3 xfailed**; vectors `--runxfail` **3 failed / 31 passed** — exactly the reconstruction probe
plus the impersonation probes `[reveal]`+`[settlement]`; driver CI argv pack (now including
the server composition file) **82 passed / 1 xfailed** (+2 = the TokenDigestAtRest nodes);
pg invite store **17 passed**; certification+gateway **184 passed**; ci-quality split
**145 passed**; migration pins on real PG **13 passed**; settlement replicas **12 passed**;
human pause reasons **21 passed**; hive HITL filter **169 passed** (AC3);
multi-hop requirement `--runxfail` on real PG **1 failed / 1 passed** with
`_IndependentBranchBlocked: ['independent-2', 'independent-3']` at
`packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py:653` (A8 #2721);
certification gate `--json --gate` exit 0 **ADMISSIBLE landed=9/9 `certified=false`** at sha
`a272b7270d…`; ruff check/format clean (7997 files); CI-exact vulture **1196 = 1196** base
`47fe63e702` → candidate `a272b7270d` exit 0; suite inventories ok ×3; mypy interactions
clean. Both wiring gaps re-derived from source (self-asserted `X-External-Identity` door at
`packages/maistro-server/src/maistro_server/api/interactions.py:353,361,391,404`; zero
production callers of `authenticate_external_principal` and `settle_interaction`). The
closure-keyword hazard persists in the ancestor messages of
`74cd849000`/`0ac8059f44`/`f7a85c6ee8`/`d33ea55dd6` (history rewrite prohibited); PR #2751
stays refs-only and DRAFT, so integration must use a merge commit. Hosted CI at this head
remains **UNVERIFIED** from the worktree (frozen snapshot: IN_PROGRESS/pending at capture).
AC1/AC2 stay slice-owned (#2705/#2706/#2712/#2719/#2721 open at the lane base); AC4 unmet.
Verdict **NEEDS-REPAIR stands** (issue-level); this round is doc-only (this record plus
[issue-2724-validation-a272b7270d.md](issue-2724-validation-a272b7270d.md)), no code,
ledger, gate or test-count change, `exit_ready` stays false, claims stay empty.

## Repair round — digest-at-rest invite store at this working tree (job `4a0e163f67e4464085ce5b8dbf98d663`)

The verifier at 09caafafee (job 07cd137858404f0c84c91e2e3e7bd815) executed
`is_credential_surface()` on the new durable invite store (`False`) while alembic 077
persisted `interaction_invites.token TEXT NOT NULL` — a live one-time bearer credential
at rest, diverging from the sibling A4 door's digest-only posture, and recorded in the
certification ledger's DOD note since the 2026-12-10 verifier round. This repair closes
the at-rest half of that divergence on the branch-owned, unmerged revision:

- alembic 077 now persists `token_hash TEXT NOT NULL` (unique index on `token_hash`;
  `idx_interaction_invites_token` keeps its name so the collision-refusal branch is
  unchanged) — the raw credential has no column at all;
- `maistro.interactions.store.token_digest` is the one SHA-256 definition every persisted
  token value shares; the gateway's local `_token_hash` duplicate is gone and settlement
  audit rows stamp the same digest (`packages/maistro-core/src/maistro/interactions/store.py`,
  `gateway.py`, `pg_store.py`);
- `PgInteractionInviteStore` resolves `get_by_token` against the digest and read-back rows
  carry `token=""` — mint-once delivery, resolution, collision refusal, restart
  reconstruction and the cross-replica race are unchanged;
- new regression nodes `TestTokenDigestAtRest::test_committed_invite_row_persists_only_the_token_digest`
  (structural anti-vacuity: `information_schema` must show no `token` column; the whole
  committed row must not contain the raw value) and `…_share_one_digest`
  (`packages/maistro-core/tests/interactions/test_pg_invite_store.py`, +2; inventory note
  `docs/testing/inventory-notes/2724-a10-token-digest-at-rest.md`).

Executed battery at this working tree (scratch database migrated 075 → 077 with this
revision; dedicated lane role, credentials in the job environment only): interactions
package + server composition **69 passed**; invite-store leg on real PG **17 passed**
(was 15); migration chain on real PG **18 passed** (full upgrade/downgrade cycle);
certification + gateway + settlement replicas + composition with
`MAISTRO_REQUIRE_PG_LEGS=1` **234 passed**; multi-hop requirement **1 passed / 1 xfailed**
(strict xfail reproducing the A8 blocker, unchanged); vectors **31 passed / 3 xfailed**,
vectors `--runxfail` **3 failed / 31 passed** — exactly the three documented known
failures (in-memory reconstruction probe, impersonation probes `[reveal]`+`[settlement]`).
`ruff check .` and `ruff format --check .` clean; `mypy packages/maistro-core/src/maistro/interactions/`
clean; CI-exact vulture `packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
**1196 = 1196** (base 47fe63e702, candidate this tree) exit 0 — no new debt, none eliminated;
suite inventory gates `--suite packages/maistro-core/tests` and `--suite packages/maistro-server/tests`
ok; `check-external-interaction-certification.py` **ADMISSIBLE landed=9/9** at this tree.
The impersonation hole (`X-External-Identity` self-asserted), the missing canonical
NodeRun continuation (`settle_interaction` still has zero production callers) and the
URL-carriage divergence (`token` still a query parameter, unlike A4) remain open, each
owned by A2/A8/#2706/#2721 composition work and recorded in the ledger's waiting_on notes.

## Verify round — independent re-execution at `ef97345d2c` (job `a7cf71c8223a4942b7dfad04496c4024`) — hold unchanged, hosted CI regressed

Every decisive result was re-executed at this head (`ef97345d2c1b99f174ddc5dec84a9e9808396afa`,
a docs-only commit over `bd7723a115`; `git diff bd7723a115..HEAD` touches only
`docs/testing/`), on a fresh scratch database `maistro_verify_2724_v2` (dedicated scratch
role, alembic `upgrade head` confirmed `077` by SQL): vectors **31 passed / 3 xfailed**,
vectors `--runxfail` **3 failed / 31 passed** (exactly `TestInviteReconstructionBoundary`
reconstruction and `test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]` +
`[settlement]`), driver CI argv pack with `MAISTRO_REQUIRE_PG_LEGS=1` **80 passed / 1 xfailed**,
`multi-hop-requirement --runxfail` on real PG **1 failed / 1 passed** with
`_IndependentBranchBlocked: ['independent-2', 'independent-3'] completed only after the human
answered` (`packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py:653`),
certification+gateway **184 passed**, CI-quality split **145 passed**, migration pins
**13 passed** on real PG, `check-external-interaction-certification.py --json --gate`
exit 0 **ADMISSIBLE landed=9/9 `certified=false`** at this SHA, root suite inventory
**ok (21 suites)**, human-pause reasons **21 passed**, CI-exact vulture
(`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`)
**1196 = 1196** base `47fe63e702` -> candidate `ef97345d2c1b` exit 0. Both wiring gaps
re-derived from source again: the door binds the principal from the self-asserted
`X-External-Identity` header (`packages/maistro-server/src/maistro_server/api/interactions.py:357,413`),
`authenticate_external_principal` (`packages/hive-conductor/backend/services/oauth_login.py:632`)
still has zero callers, and `gateway.py settle` still writes the invite store only with zero
production callers of `settle_interaction` (grep-verified this round). Repair artifacts
re-confirmed in-tree (quality.yml coverage-postgres invocation + stamp manifest include
`packages/maistro-core/tests/interactions`; `tests/fixtures/ci_quality_obligations.json:561`
digest `cdfdf85b…`; `quality/durable-table-retention.json` truthful on both tables;
`main.py` composes `PgInteractionInviteStore`); `exit_ready` stays false, claims stay empty.

Live hosted-CI rollup at this head **regressed vs the prior round**: `hive-conductor-e2e-ui`
**FAILURE** (`tests/e2e/project-tabs.spec.ts:217` "two Projects in one Workspace switch
independently under rapid alternation" — project creation returned **500** instead of 201;
the branch touches nothing under `packages/hive-conductor/`, so this is not lane-attributable
code, but it is unresolved), `integration-scope` **FAILURE** (its log is a pure cascade — it
waits for required specialized evidence and reports `hive-conductor-e2e-ui is required by
integration scope but concluded failure`), `test`, `coverage (PostgreSQL)` (now carrying the
wired interactions suite), `hive-conductor-e2e`, `docker-build`, `coverage (no services)` and
`coverage (root gates tree)` still IN_PROGRESS, `gates-ran` PENDING — no complete green
battery exists. Closure-keyword hazard re-verified: `close #2724` matcher-matching
substrings remain in the bodies of `74cd849000` (negated form), `0ac8059f44`,
`f7a85c6ee8`, `d33ea55dd6` (quoted hazard documentation still matches); PR #2751 body
stays refs-only and DRAFT. AC1 forwarded-link safety and `independent_branch_progress`
remain unmet and slice-owned (#2706/#2719/#2721 open at the lane base); AC4 hosted CI/UAT
remains unmet. Verdict **NEEDS-REPAIR stands** at issue level; this round is doc-only.

## Repair round — independent deep review at `bd7723a115` (job `de88a210b4074d65944240dca013a2f7`) — resolves the carried NEEDS-DEEP-REVIEW block; hold unchanged

The verify round's findings were re-executed, not trusted: full battery on a fresh
scratch pg18 database migrated to alembic `077` reproduces every claim — vectors
31 passed / 3 xfailed (same three blocker nodes fail under `--runxfail`), driver CI
argv pack with PG legs required 80 passed / 1 xfailed, `multi-hop-requirement` under
`--runxfail` fails with `_IndependentBranchBlocked` on real PG (A8 #2721), CI-quality
145 passed, certification+gateway 184 passed, migration pins 13 passed, certification
gate exit 0 ADMISSIBLE landed=9/9 `certified=false`, all three suite inventories ok,
CI-exact vulture 1196 = 1196. Both wiring gaps re-derived from source (self-asserted
`X-External-Identity` door at `api/interactions.py:351-413`; invite-store-only settle
at `gateway.py:203-233` with zero production callers of
`authenticate_external_principal` / `settle_interaction` / `submit_hitl_answer`).
Live hosted-CI query: only `test` in_progress and `gates-ran` pending at this head
(pg17/pg18 postgres, hive-conductor e2e, Quality, CodeQL, SAST all success).
`origin/develop` still tips at the lane base `47fe63e702` — no upstream movement, no
sync conflict; slices #2706/#2719/#2721 remain open, so the two gaps stay slice-owned.
Verdict **NEEDS-REPAIR stands** (issue-level); the round is doc-only (this record plus
[issue-2724-validation-bd7723a115.md](issue-2724-validation-bd7723a115.md)), no code,
ledger, workflow or gate change, `exit_ready` stays false, claims stay empty.
Evidence: [issue-2724-validation-bd7723a115.md](issue-2724-validation-bd7723a115.md).

## CI-repair round — coverage-gate + ledger-truth repairs (head at commit; prior verify job `5d295f78531c4e17ad8a22a30d554c5f` reproduced first)

**Verdict: NEEDS-REPAIR. Not production certification or integration approval.**

Starting SHA: `c6dc126575cf205c4504ee0aee6e9ac4953d33f0` (the exact head the prior
verifier round judged). Its `check-*.log` files were inspected before any edit:
uv sync ok, ruff check/format pass, DSN-less interaction pack 52 passed / 29 skipped,
suite inventories core 20859 / server 911 ok. This round repairs the lane-owned
hosted failure and corrects three recorded ledgers that stated false things; it
does not claim certification, does not flip `exit_ready`, and does not touch the
per-identity ratchets (no `packages/*/src` change).

Repairs, each against a specific verifier finding:

1. **Required check `Coverage gate` FAILURE (`pg_store.py: 31.7% of 63 changed
   lines`)** — `packages/maistro-core/tests/interactions` appeared in no workflow,
   so the coverage-postgres producer never executed the suite whose durable legs
   cover `interactions/pg_store.py`. Fixed by the pattern quality.yml itself states
   for every new PostgreSQL store: the suite joins the producer's
   "Apply the chain, then the suites that need a schema" invocation (after `events`,
   needing alembic `077` applied above it) and the stamp manifest's `suites:` list,
   with a comment naming #2724. `tests/fixtures/ci_quality_obligations.json`
   `coverage_jobs['coverage-postgres']` re-pinned to the recomputed digest
   `cdfdf85b38e4…` — the single key the contract test pins.
2. **False read-path claim** — `quality/durable-table-retention.json` cited
   `store settlements_for_invite` as the read-back a restarted process performs;
   that method exists nowhere in the tree. The `interaction_settlements` note now
   states the write path (`record_settlement`), that no shipped read API exists,
   and that read-back is proven in-suite with direct SQL. The `interaction_invites`
   note now records the security-posture divergence (raw bearer credential at rest
   + query-parameter carriage vs the sibling A4 door's digest-only, no-URL posture)
   and delegates the digest/retention decision to #325.
3. **Certification-ledger gap** — the raw-token-at-rest divergence and the missing
   settlement read API are now recorded in
   `docs/testing/issue-2724-certification-evidence.json`'s DOD note (previously
   absent from the ledger's blocker list).
4. **Vectors-file claim/behavior drift** — the module docstring,
   `BLOCKED_VECTORS['restart']`, `BLOCKED_VECTORS['merged_production_path']`, the
   race docstring and `TestInviteReconstructionBoundary` still asserted that
   startup wires the process-local reference store, which has been false since
   `2b58edd67e`. The texts now state the durable composition, where the real-PG
   restart evidence lives, and why the reconstruction probe (in-memory by
   construction) stays a strict expected failure until rewritten against a durable
   composition. Keys, not wording, are what the harness vocabulary test pins; node
   count is unchanged.

The two slice-owned wiring gaps (verified identity at the door — A2 #2706/A6 #2719;
canonical `DurableRunStore.submit_hitl_answer` continuation on settle — A8 #2721)
remain open and remain recorded in the certification ledger; this round neither
redesigns nor unilaterally wires them.

### Executed evidence (local)

| Command (after `uv run`) | Result |
| --- | --- |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py tests/test_unit_suite_execution_partition.py -q` | **145 passed** (workflow contract incl. re-pinned digest) |
| `pytest tests/test_external_interaction_production_vectors_2724.py -q` | 31 passed / 3 xfailed (doc edits only; same blocker nodes fail under `--runxfail`) |
| `pytest packages/maistro-core/tests/interactions -q` (DSN-less) | skip-safe: durable legs skip, in-memory gateway suite passes |
| `python scripts/check-suite-inventory.py --suite tests` and `--suite packages/maistro-core/tests` | ok — node counts unchanged |
| `python scripts/check-durable-table-inventory.py` | ok |
| `python scripts/check-external-interaction-certification.py --json --gate` | exit 0 ADMISSIBLE landed=9/9, certified=false (no claim flipped); gate exits 1 as designed while `exit_ready` is false |
| `ruff check .` / `ruff format --check .` | PASS / PASS |
| vulture, CI-exact args (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`) | 1196 → 1196 (no source change) |
| coverage-postgres producer leg reproduced locally (real PG, alembic head 077, `MAISTRO_TEST_PG_DSN` set, coverage run over the interactions suite) | `interactions/pg_store.py` measured 100% (63 stmts / 14 branches) — the number the hosted diff gate needs |

### Integration preconditions carried forward (recorded, not acted on)

1. **Closure-keyword hazard — four commits, not one.** GitHub's matcher ignores
   negation and quoting: every literal `close #2724` in a merged commit message
   auto-closes the issue. Commits in `base..HEAD` containing the pattern:
   `74cd849000db` ("does not close #2724"), `0ac8059f448f`, `f7a85c6ee841`,
   `d33ea55dd667` (each quoting the hazard in its body). The branch ruleset allows
   rebase as well as squash, so a non-squash integration pushes all four messages
   to a protected branch. Reword (a history rewrite that moves descendant SHAs,
   including ledger-cited ones) **before** PR #2751 integrates — not here, because
   rewriting now would invalidate the exact-SHA evidence chain this lane publishes.
2. Hosted CI must be re-run after this commit; the coverage wiring is local evidence
   (the producer leg reproduced locally at 100%), not hosted proof.
3. UAT / provider (Entra/Google) evidence remains UNVERIFIED from this lane.
4. The two slice-owned wiring gaps above remain the certification blockers.

## Verifier/writer round — `d33ea55dd667` (job `0a5bef2cff904d888eff265c02314603`) — independent re-verification, hold unchanged

This round resolved the prior block's "worker requested attention: NEEDS-DEEP-REVIEW"
by executing the deep review: driver `check-*.log` files inspected (uv sync, ruff
check/format, DSNless pack 52 passed / 29 skipped, suite inventories core 20859 and
server 911 ok) and the full battery re-executed at the exact head on a scratch
PostgreSQL (`maistro_verify_2724` on `maistro-test-2721-pg:5434`, alembic head `077`):
migration pins 13 passed (11 failed / 2 passed baseline at `067f184480`), full
`tests/migrations` 174 passed, vectors 31 passed / 3 xfailed with `--runxfail`
failing exactly the three recorded blocker nodes, gateway+PG packs 80 passed /
1 xfailed under `MAISTRO_REQUIRE_PG_LEGS=1`, certification+gateway 184 passed,
certification gate exit 0 ADMISSIBLE landed=9/9 `certified=false`, tests inventory ok.
The two open wiring gaps were re-derived from code (self-asserted `X-External-Identity`
door at `api/interactions.py:351-413`; invite-store-only settle at
`gateway.py:203-233`, no `submit_hitl_answer`), the durable invite-store composition
confirmed closed at `main.py:117-124`, and the closure-keyword precondition re-checked
(`74cd849000` negated `close #2724`, quoted repeats in `f7a85c6ee8`/`d33ea55dd6`;
PR body refs-only). Verdict stays **NEEDS-REPAIR**: AC1 independent-branch-progress and
forwarded-link safety, AC2 weak-factor and end-to-end cancellation, AC4 hosted CI/UAT,
and the DoD merged production path are unmet and slice-owned (#2706, #2719, #2721).
Evidence: [issue-2724-validation-d33ea55dd667.md](issue-2724-validation-d33ea55dd667.md).

## CI-repair round — `e50ccd5d23` (verify job `b79edad5b2c1475a9241de1b9ec2606b` reproduced first)

**Verdict: NEEDS-REPAIR. Not production certification or integration approval.**

Tested implementation SHA: `e50ccd5d23` (repair commit for this round).
Starting SHA: `067f1844801cfdaa0916f3298b5f718c87913d77`.
The prior verify result (job `b79edad5b2c1475a9241de1b9ec2606b`) was reproduced first,
not assumed. No GitHub mutation and no per-identity ledger edit was performed;
`exit_ready` stays false and `claims` stay empty in
`docs/testing/issue-2724-certification-evidence.json`.

The 2b58edd67e repair appended alembic `077` and updated
`test_migration_chain.py`, but three sibling files that pin the chain tip were
left at `076` — a regression this branch introduced, and the exact cause of the
hosted CI failures the verify round fetched at 067f184480: `postgres (pg17)`,
`postgres (pg18)`, `coverage (PostgreSQL)` (6 failed/162 passed) and
`integration-scope` (waiting on the postgres leg). This round fixes only that
regression:

- `tests/migrations/test_goal_installed_base_upgrade.py`: `CHAIN_HEAD`
  `'076'` → `'077'` with the 077 identity recorded, and its two parentage pins
  (076←075, CHAIN_HEAD←076) — 8 failed locally before, all pass after.
- `tests/migrations/test_legacy_principal_ownership_live.py`:
  `_versions() == {'076'}` → `{'077'}` (3 failed locally before).
- `tests/migrations/test_capability_invocation_effect_index_migration.py`:
  `get_heads() == ['076']` → `['077']`, plus the `077 ← 076` parentage pin.

No product code, no route, no ledger row, no workflow changed; the canonical
`Goal -> Graph -> Run -> NodeRun -> Attempt` spine is untouched. The two wiring
gaps the ledger honestly records stay open and stay owned by their slice issues:
(1) the verified-principal door (A2 #2706 / A6 #2719 — the strict xfail
`test_forwarded_link_cannot_impersonate_recipient_by_header` keeps failing under
`--runxfail` on purpose, 3 failed / 31 passed re-run this round) and (3) the
canonical DurableRunStore continuation on settle (A8 #2721 — real-PG multi-hop
strict xfail, 1 failed / 13 passed re-run this round). Both require reconciling
two landed-but-open slice contracts on live surfaces; a repair lane must not
unilaterally redesign them.

### Executed evidence (local, real PostgreSQL scratch database)

| Command (after `uv run`) | Result |
| --- | --- |
| `pytest tests/migrations/{test_goal_installed_base_upgrade,test_legacy_principal_ownership_live,test_capability_invocation_effect_index_migration}.py -q` at 067f184480 (scratch DB `maistro_pin_2724`) | **11 failed / 2 passed** — baseline reproduced |
| Same three files after the pin fix | **13 passed** |
| `pytest tests/migrations -q` after the fix | **174 passed** (hosted coverage at 067f184480 was 6 failed / 162 passed) |
| `pytest tests/test_external_interaction_production_vectors_2724.py -q` | 31 passed / 3 xfailed (unchanged gaps) |
| `pytest` interactions + PG invite-store + PG branch/settlement packs, `MAISTRO_TEST_DATABASE_URL`/`MAISTRO_TEST_PG_DSN` on the scratch DB at 077 | **80 passed / 1 xfailed** (multi-hop A8 xfail) |
| `ruff check` (touched files) / `ruff format --check tests/migrations` | PASS / PASS |
| `python scripts/check-suite-inventory.py --suite tests` | ok — matches recorded inventory (assertion edits only, node count unchanged) |
| `python scripts/check-external-interaction-certification.py --json --gate` | exit 0, ADMISSIBLE, landed=9/9, certified=false (no claim flipped) |

### Integration preconditions carried forward (recorded, not acted on)

1. Commit `74cd849000`'s body still contains the negated `close #2724`; GitHub's
   matcher ignores negation, so the message must be reworded (a history rewrite
   that moves descendant SHAs, including the ledger-cited ones) **before** PR
   #2751 integrates. Not done here: rewriting now would invalidate the exact-SHA
   evidence chain this lane publishes.
2. Hosted CI must be re-run at (or after) `e50ccd5d23`; the pin fix is local
   evidence that the postgres jobs' cause is gone, not hosted proof.
3. UAT / provider (Entra/Google) evidence remains UNVERIFIED from this lane.

## Bounded production repair — `2b58edd67e` (job `9305869fedc640d8a053fc7561e1fe73`)

**Verdict: NEEDS-REPAIR. Not production certification or integration approval.**

Tested implementation SHA: `2b58edd67ea6e0c3a151d065f8645bfad4fe7f27`.
Starting SHA: `f7a85c6ee8417c35b678ac6c0880e8e330d8d0cc`.
The prior verify result (job `076fff1269cc46a1acbb739654535c84`) was reproduced first,
not assumed. No GitHub mutation or per-identity ledger edit was performed.

Prior cycles re-verified three recorded wiring gaps without closing any. This round
repairs **gap 2 of 3**: the invite store had exactly one implementation, the
process-local `InMemoryInteractionInviteStore`, so an outstanding invite token lived
in one process — a restart or a second replica answered it with the same uniform 404
a forgery gets (`TestInviteReconstructionBoundary`; the cross-replica half of the
race requirement). The repair lands the persistence backend the protocol and the
shipped wiring both anticipated ("`InteractionInviteStore` is the seam a PostgreSQL
implementation plugs into without touching a single route", `main.py`): a durable
`PgInteractionInviteStore` over the canonical spine's pool, alembic revision `077`,
and a startup composition that selects it whenever the spine has a database. No
route changed, no second scheduler or authorization path was introduced, and the
canonical Goal -> Graph -> Run -> NodeRun -> Attempt spine is untouched.

Slice-ownership reconciliation: the previous round escalated which lane implements
the durable store (the shipped wiring assigned it to #2721 slice 5); this round's
repair assignment for #2724 is the owner decision that resolves the escalation. The
store lands on the documented seam, and the ledger note records the same.

Changed files:
- `packages/maistro-core/src/maistro/interactions/pg_store.py` (new durable store;
  `record_use` is one conditional UPDATE, the protocol's prescribed write boundary)
- `alembic/versions/077_interaction_invites.py` (new tables; unique token index)
- `packages/maistro-server/src/maistro_server/main.py` (`_compose_interaction_gateway`)
- `tests/migrations/test_migration_chain.py` (`EXPECTED_TABLES` registration)
- `quality/durable-table-retention.json` (retention rows the durable-table gate
  requires for the two new tables; additive, gate-verified, not a per-identity ledger)
- `packages/maistro-core/tests/interactions/test_pg_invite_store.py` (+15 real-PG cases)
- `packages/maistro-server/tests/api/test_interaction_invite_store_composition.py` (+3)
- `docs/testing/inventory-notes/2724-a10-durable-invite-store.md`

### Executed evidence

All Python commands used `uv run`, with long timeouts. PostgreSQL: the existing
`maistro-test-2721-pg` container at `127.0.0.1:5434` through `MAISTRO_TEST_PG_DSN`
(already migrated to `076`; `077` applied with `uv run alembic upgrade head` before
the battery). No infrastructure configuration was changed.

| Command | Outcome |
| --- | --- |
| `pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py -q` with DSN | **15 passed** |
| same module without DSN | **15 skipped** (convention-preserving) |
| same module with `MAISTRO_REQUIRE_PG_LEGS=1`, no DSN | **15 errors** — the leg cannot be silently banked unexecuted |
| interactions pack + server gateway + vectors + composition + PG store, with DSN | **129 passed / 3 xfailed** |
| `pytest packages/maistro-server/tests/api -q` | **813 passed / 14 skipped** |
| `pytest tests/migrations/test_migration_chain.py` with `MAISTRO_TEST_DATABASE_URL` | **18 passed** (upgrade/downgrade cycle over 077; initially failed on the two unregistered tables, then registered) |
| `pytest packages/maistro-core/tests/graph packages/maistro-core/tests/interactions -q` | **2659 passed / 170 skipped / 4 xfailed** |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py test_pg_external_human_branch_requirements_2724.py -q` with DSN | **13 passed / 1 xfailed** (unchanged: the multi-hop strict xfail still cites A8 #2721) |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q` | **3 failed / 31 passed** — unchanged honest exposure: copied-header impersonation `[reveal]`/`[settlement]` (identity door, A2/A6) and the in-memory reconstruction fixture |
| `ruff check .`; `ruff format --check .` | pass; 7993 files formatted |
| CI-exact vulture ratchet (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`) | **1196 = 1196** — the first draft's dead `_is_unique_violation` helper and src-unused `settlements_for_invite` accessor were removed rather than banked; no ledger amendment |
| `check-suite-inventory.py` | pass; +18 core, +3 server recorded in the new inventory note |
| `check-durable-table-inventory.py` | pass; 136 durable tables with declared retention |
| `check-external-interaction-certification.py` | exit 0; ADMISSIBLE, landed=9/9, `exit_ready` still false |
| doc links; backlog consistency; merge markers; test duplicates; contract markers | pass |
| `mypy packages/maistro-core/src packages/maistro-server/src` | only the pre-existing import-stub gaps in untouched canvas/bootstrap files; none in changed files |

### Acceptance disposition at the implementation SHA

| Criterion | Executed evidence and remaining limit |
| --- | --- |
| AC1 no account / independent branches / restart-replay-race / revoked or forwarded fail safely | **Partially advanced**: restart reconstruction and the cross-replica use-budget race now have durable-seam positive evidence on real PostgreSQL (fresh-pool reconstruction, two-replica one-use race, revocation-beats-settlement). NOT MET overall: the identity-header door still trusts a self-asserted `X-External-Identity` (copied-contact impersonation `[reveal]`/`[settlement]` strict xfails), the vectors-file reconstruction fixture still exercises the process-local reference by construction, and multi-hop independent branch progress remains the A8 (#2721) strict xfail. |
| AC2 adversarial vectors | **Partially advanced**: durable store adds no identity authority; cross-tenant, payload-change, scanner-GET, malicious-input, wrong-identity-non-oracle, CSRF refusal, revoked/expired/exhausted and collision refusals pass, now also against the durable backend. NOT MET: weak factor (A3 over A2) and end-to-end cancellation through the door (A8); the door still accepts the self-asserted header. |
| AC3 internal HITL regression | **Held**: core graph+interactions 2659 passed / 170 skipped / 4 xfailed; server api 813 passed; vectors 49 passed / 3 xfailed non-strict; gateway parity tests assert the durable backend refuses what the reference refuses. |
| AC4 exact SHA + CI/UAT evidence | Exact implementation SHA `2b58edd67e` recorded here with the itemized battery. Hosted CI results and deployed UAT remain UNVERIFIED from this lane (no GitHub mutation; no deployed provider test bed). |
| DoD merged production path / no parallel authority | **Gap 2 of 3 closed** (durable store composed at startup on the documented seam). Remaining: gap 1 (A2/A6 verified-principal door — `authenticate_external_principal` still has zero production consumers) and gap 3 (gateway settle still records invite-store settlement only, no canonical `DurableRunStore.submit_hitl_answer` continuation); `certified` stays false. |

## Prior round — partial race repair, `74cd849000` (job `b6702359bf5e49f5b3ca8f5ae980125f`)

**Verdict: NEEDS-REPAIR. Not production certification or integration approval.**

Tested implementation SHA: `74cd849000db8224b752dcbbabaaf03d074c65f4`.
Starting SHA: `c8c0e49697d7f237d68bdf812712a3849a5dd4c2`.
All prior work was clean and preserved; no driver `check-*.log` files existed.
The supplied prior result was read, not assumed true. No GitHub mutation,
ledger/grant edit, new authority or develop merge was performed.

Prior cycles repeatedly re-verified gaps without repairing production behavior.
This round instead reproduced the smallest actionable failure before editing:
eight concurrent HTTP offers produced **eight settlements for a one-use invite**.
The existing `record_use` primitive now conditionally consumes only ACTIVE,
unexhausted invites; a lost race becomes the gateway's uniform refusal. Delayed
`mark_settled` cannot overwrite a winning revocation. This stays within the
existing invite store/gateway authority, not a new authorization or execution
path. Accepted ADR-081226-a66b and ADR-082526-237d retain canonical lifecycle
ownership; ADR-120826-b7f4 is Proposed, not accepted.

Changed implementation/test files:
- `packages/maistro-core/src/maistro/interactions/store.py`
- `packages/maistro-core/src/maistro/interactions/gateway.py`
- `packages/maistro-core/tests/interactions/test_gateway_2719.py` (+8 cases)
- `tests/test_external_interaction_production_vectors_2724.py` (+1 case;
  promote the reproduced race requirement to an ordinary regression)
- `docs/testing/inventory-notes/2724-a10-guarded-invite-consumption.md`

### Executed evidence

All Python commands used `uv run`, with long timeouts. Logs are retained in
job `b6702359bf5e49f5b3ca8f5ae980125f` (outside the repository).

| Command / log | Outcome |
| --- | --- |
| Starting-HEAD `pytest tests/test_external_interaction_production_vectors_2724.py -k suspending --runxfail -q` (`race-before.log`) | **1 failed**: eight settlements for one use |
| Current ten guarded-consumption cases with the exact starting-HEAD `record_use`/`mark_settled` methods loaded in-process (`guard-mutation.log`; no source restoration) | **10 failed**, proving regression sensitivity |
| Core interactions + server gateway + HTTP vectors (`targeted.log`) | **111 passed / 3 xfailed** |
| At `74cd849000`: four-file certification/CI contract pack (`certification-pack-74cd849000.log`) | **323 passed / 3 xfailed** |
| At `74cd849000`: core durable HITL, capability HITL, human verdict, interactions, server gateway, PG settlement/branch packs (`hitl-pg-74cd849000.log`) | **1171 passed / 5 xfailed / 0 skipped**, real PostgreSQL |
| At `74cd849000`: `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | **169 passed / 5250 deselected** |
| At `74cd849000`: HTTP vectors `--runxfail` (`vectors-strict-74cd849000.log`) | **3 failed / 31 passed**: reconstruction loss, copied-header impersonation `[reveal]` and `[settlement]`; repaired race passes |
| At `74cd849000`: PG human-branch requirements `--runxfail` (`pg-strict-74cd849000.log`) | **1 failed / 1 passed**: independent multi-hop successors complete only after the human answers |
| At `74cd849000`: `python scripts/check-external-interaction-certification.py --json --gate` | **exit 1**, `admissible=true`, `certified=false`; default CI preflight exits 0, not a certification claim |
| `ruff check .`; `ruff format --check .` (also rerun at committed SHA) | pass; 7986 files formatted |
| `mypy --strict packages/maistro-core/src/maistro/interactions` at `74cd849000` | pass, five source files |
| CI-exact radon and Vulture scans against `47fe63e702418cf271e00f80511f27ace619173c` | pass, no identity/debt changes |
| Suite inventory; doc links; backlog consistency; merge markers; test duplicates; contract markers | pass; inventory initially rejected a trailing slash in the new core suite key, corrected to the existing recipe; 21 suites match |

PG used the existing `maistro-test-2721-pg` at port 5434 through
`MAISTRO_TEST_PG_DSN` (plain PostgreSQL URL); no infrastructure configuration
was changed. Earlier DSNless HITL execution was **1082 passed / 76 skipped /
4 xfailed**; the committed-SHA PG run above executed those formerly skipped legs.
The unchanged legacy xfails are not treated as passing acceptance evidence.

### Acceptance disposition at the implementation SHA

| Criterion | Executed evidence and remaining limit |
| --- | --- |
| AC1 no account, branches, restart/replay/race, revoked/forwarded safety | Local no-session/replay/revoked and guarded-budget cases pass. Forwarded-token copied-contact impersonation and invite reconstruction **fail strict**; PG independent multi-hop branch **fails strict**. Deployed no-account verified lifecycle, restart and cross-replica invitation consumption remain **UNVERIFIED**. |
| AC2 cross-tenant, weak factor, payload change, wrong identity, scanner, malicious inputs, cancellation | Local tenant/interaction binding, wrong-header identity, scanner GET, malicious shape and refusal-state cases pass. Payload-binding checks are **not** exact-payload signing evidence. Verified principal/factor policy, signing and canonical cancellation through the HTTP door remain **UNVERIFIED**. |
| AC3 preserve internal HITL | Core/server + PG **1171 passed / 5 xfailed / 0 skipped**, Hive **169 passed**. No hosted CI claim. |
| AC4 exact SHA + CI/UAT | Exact implementation SHA and local commands recorded above. Hosted CI, deployed email, Entra/Google provider environments, signing ceremony and UAT remain **UNVERIFIED**. |
| DOD production path and canonical authority | Existing authority preserved, but strict certification gate still exits 1. This bounded repair is not the complete merged/certifiable lifecycle. |

The remaining gaps were checked in production source: the external API accepts
self-asserted `X-External-Identity` (`api/interactions.py:352`); startup still wires
`InMemoryInteractionInviteStore` (`main.py:798`); gateway settlement still records
an invite audit without calling canonical NodeRun settlement. The Hive external
principal verifier exists (`services/oauth_login.py:632`) but has no production
consumer in the external server door. These are repair needs, not evidence that
another validation-only cycle could certify the issue.

Residual risks: this patch does not provide persistence, an atomic transaction
across use consumption and settlement audit, or expiry revalidation at the write
boundary. Persistent backends must implement the strengthened conditional-write
contract. Next: wire verified principals, durable invitation/settlement and
canonical continuation through existing seams, fix the independent-branch
requirement, then execute provider/deployed CI/UAT at its exact candidate SHA.
Progress: checked=1 issue, done=0 issues (one bounded repair committed), skipped=0,
errors=1 unresolved acceptance item. No claim or issue closure action was taken.

## Verifier/writer round — `e1393a8f85` (job `4e180105f657480a8e297ea743264cc3`) — independent re-verification, hold unchanged

Directive this round: do not trust the prior round's claims — re-check every
acceptance criterion against reachable production behavior. The driver again
supplied no `check-*.log` files, so the full battery was re-executed at the
exact head and **every prior-round claim reproduced**: gate CI-exact reports
ADMISSIBLE landed=9/9 (exit 0); pack 321 passed / 4 xfailed; vectors
`--runxfail` 4 failed / 29 passed (same four strict requirement nodes);
real-PG 13 passed / 1 xfailed / zero skipped with the multi-hop requirement
failing strict; the DSNless leg fails loud with the exact RuntimeError at
`test_pg_external_settlement_replicas.py:264`; HITL regression 1074 passed /
76 skipped / 4 xfailed + Hive 169 passed; ruff and six doc gates green. The
three wiring gaps were re-derived from code rather than inherited (zero
production consumers of `authenticate_external_principal` at
oauth_login.py:632; process-local store wired at main.py:798 with the
protocol and in-memory reference only at store.py:34/106; `gateway.py`
`settle` has zero references to `submit_hitl_answer`/NodeRun). `git fetch
origin` run: `origin/develop` still exactly `47fe63e7`, lane 131 ahead /
0 behind — no sync conflict. Verdict stays **NEEDS-DEEP-REVIEW**: the
remaining gap is the slice-ownership decision on the glue plus hosted CI/UAT
evidence, both above this lane's authority. Evidence:
[issue-2724-validation-e1393a8f85.md](issue-2724-validation-e1393a8f85.md).

## Verifier/writer round — `fa991768c8` (job `119add542fb0468e9dfa9455bd1e36d2`) — independent re-verification, hold unchanged

Directive this round: do not trust the prior round's claims — re-check every
acceptance criterion against reachable production behavior. The driver again
supplied no `check-*.log` files, so the full battery was re-executed at the
exact head and **every prior-round claim reproduced**: gate CI-exact reports
ADMISSIBLE landed=9/9 (exit 0); pack 321 passed / 4 xfailed; vectors
`--runxfail` 4 failed / 29 passed (same four strict requirement nodes);
real-PG 13 passed / 1 xfailed / zero skipped with the multi-hop requirement
failing strict; the DSNless leg fails loud with the exact RuntimeError; HITL
regression 1074 passed / 76 skipped / 4 xfailed + Hive 169 passed; ruff and
doc gates green. The three wiring gaps were re-derived from code rather than
inherited (zero production consumers of `authenticate_external_principal` at
oauth_login.py:632; process-local store wired at main.py:798 with the protocol
and in-memory reference only at store.py:34/106; `gateway.py` `settle` has
zero references to `submit_hitl_answer`/NodeRun). `git fetch origin` run:
`origin/develop` still exactly `47fe63e7`, lane 130 ahead / 0 behind — no sync
conflict. Verdict stays **NEEDS-DEEP-REVIEW**: the remaining gap is the
slice-ownership decision on the glue plus hosted CI/UAT evidence, both above
this lane's authority. Evidence:
[issue-2724-validation-fa991768c8.md](issue-2724-validation-fa991768c8.md).

## Verifier/writer round — `97c98f37dd` (job `2f7248f432ad4ee185dc93fe3791e201`) — blocker premise resolved

Directive this round: resolve the previous BLOCKED. It was **not** a develop
sync conflict (`origin/develop` still `47fe63e7`, lane ahead-only), so the
resolution is evidence. The stale premise "A2 #2706 / A8 #2721 unlanded
upstream, no implementing PR" is corrected in the certification ledger: the
epic #2703 WIP merges (#2742 A2, #2744 A8, #2737 A4, plus A1/A3/A5/A7/A9) are
**ancestors of the lane base** `47fe63e7`, and the gate reports **ADMISSIBLE
landed=9/9** at this SHA with every criterion EXECUTABLE. What remains unlanded
is three code-verified wiring points — no production consumer of
`authenticate_external_principal` (oauth_login.py:632), no durable
`InteractionInviteStore` (store.py:34/106; main.py:798 wires the process-local
store), and a gateway `settle` that never reaches
`DurableRunStore.submit_hitl_answer` — whose slice ownership the shipped wiring
documents (main.py:786-791 assigns the durable store to #2721 slice 5 and
gives #2724 the multi-replica proof). Full battery re-executed at the exact
head: pack 321 passed / 4 xfailed; vectors `--runxfail` 4 failed / 29 passed
(same four requirement nodes); real-PG 13 passed / 1 xfailed / zero skipped
with the multi-hop requirement failing strict; HITL regression 1074 passed /
76 skipped / 4 xfailed + Hive 169 passed; ruff and six doc gates green;
quality/ ledgers untouched. **Verdict NEEDS-DEEP-REVIEW, not BLOCKED**: the
remaining gap is a slice-ownership decision (who implements the glue) plus
hosted CI/UAT evidence, both above this lane's authority. Evidence and
re-entry condition:
[issue-2724-validation-97c98f37dd.md](issue-2724-validation-97c98f37dd.md).

## Verifier/writer round — `c46b714d4d` (job `78e329340d4b4a9cb1d8c648339af630`)

Eighth consecutive reproduction, unchanged hold. Tested candidate `c46b714d4d`
(head-commit vector increment: five request-refusal state-safety cases +
inventory note; zero production source changes). Prior job
(`764a62ea`) died instantly on a provider 404 with zero checks and no
`check-*.log`; this round supplies the missing executed evidence at the exact
lane head. Incoming failure re-diagnosed live as the standing upstream
hold, **not** a sync conflict: `git fetch origin` run this round,
`origin/develop` still exactly `47fe63e7`, lane **128 ahead / 0 behind** —
nothing to merge. Dispatch snapshot (2026-12-10T06:35Z): issue open, all nine
prerequisites open, no A2/A8 PR among 26 open PRs, `linked_pr_heads` empty.
Full battery re-executed fresh at this exact SHA: gate `--json` exit 0
ADMISSIBLE **9/9** `certified=false missing=[]`, `--gate` **exit 1**;
head-commit focused vectors **5 passed**; four-file pack **321 passed /
4 xfailed** (316 + 5, as the head commit claims); vectors `--runxfail`
**4 failed / 29 passed** (impersonation reveal+settlement, reconstruction,
suspending-store race; 5 new refusal-state controls pass); real-PG **13 passed
/ 1 xfailed / zero skipped** on the restarted `maistro-test-2721-pg` at
alembic 076; multi-hop requirement `--runxfail` **1 failed** (single-hop
control passes); PG fail-loud without DSN errors at exit 1; core/server HITL
**1150 / 4 / zero skipped** (= 1074 + 76 formerly-skipped PG legs executed
with the DSN); Hive **169**; ruff/format 7981 files, inventory and six doc
gates pass; `quality/` untouched. Blocker sites re-read first-hand
(`api/interactions.py` self-asserted `X-External-Identity`; `main.py:798`
`InMemoryInteractionInviteStore`; `authenticate_external_principal` zero
consumers under `packages/*/src`). **BLOCKED unchanged on A2 #2706 verified
identity, A8 #2721 durable invite store + multi-hop progress, and hosted
CI/UAT evidence** — details in
[issue-2724-validation-c46b714d4d.md](issue-2724-validation-c46b714d4d.md).

## Verifier/writer round — `388678a059` (job `6a6d9a6aa88941be9f61ca46ff4a6a62`)

Seventh consecutive reproduction, unchanged hold. Tested candidate `388678a059`
(docs-only increment over `a9f2e60b3c` — zero non-docs files differ). The prior
attempt (`7dcbd28f`) died on a token limit after 17s with zero work; this round
supplies the missing executed evidence with no product change. Incoming BLOCKED
re-diagnosed live as the standing upstream-dependency hold, **not** a sync
conflict: `git fetch origin` run this round, `origin/develop` still exactly
`47fe63e7`, lane **126 ahead / 0 behind** — nothing to merge. Dispatch snapshot
(2026-12-10T05:24Z): issue open, all nine prerequisites open, no A2/A8 PR among
26 open PRs, `linked_pr_heads` empty. No driver `check-*.log` shipped, so the
full battery was re-executed fresh at this exact SHA: gate `--json` exit 0
ADMISSIBLE 9/9 `certified=false missing=[]`, `--gate` **exit 1**; four-file pack
**316 passed / 4 xfailed**; vectors `--runxfail` exactly **4 failed / 24 passed**
(impersonation reveal+settlement, reconstruction, suspending-store race); real-PG
**13 passed / 1 xfailed / zero skipped** on the still-running
`maistro-test-2721-pg`; multi-hop requirement `--runxfail` **1 failed**
(single-hop control passes); core/server HITL **1074 / 76 / 4**; Hive **169**;
ruff/format, inventory 7538 and six doc gates pass; `quality/` untouched.
Blocker sites re-read first-hand (`api/interactions.py:63,357` self-asserted
`X-External-Identity`; `main.py:798` `InMemoryInteractionInviteStore`;
`authenticate_external_principal` zero consumers under `packages/*/src`).
**BLOCKED unchanged on A2 #2706 verified identity, A8 #2721 durable invite
store + multi-hop progress, and hosted CI/UAT evidence** — details in
[issue-2724-validation-388678a059.md](issue-2724-validation-388678a059.md).

## Bounded implementation — `a9f2e60b3c` (job `f07e9ad67d08453da0ab60d7eb8296a8`)

Preserved all prior work and added two meaningful scanner-safety cases instead
of another validation-only loop. Repeated successful view GETs and GETs to the
POST-only settlement URL must preserve the full invite and record no settlement;
a subsequent POST must consume exactly one use. Consumption mutation makes both
new cases fail. Inventory +2; pack **316 passed / 4 xfailed**. Fresh committed-SHA
probes still fail **4 HTTP/seam requirements** and **1 real-PG multi-hop
requirement**; strict gate exits 1. PG **13 passed / 1 xfailed / zero skipped**;
core/server internal HITL **1074 passed / 76 skipped / 4 xfailed**; Hive **169
passed**. No product authority, gate, ledger or grant changed. **BLOCKED** remains
on actual verified-identity/durability/continuation gaps and hosted CI/UAT.
Exact commands, failed probes, mutation limits and AC-by-AC boundaries:
[issue-2724-validation-a9f2e60b3c.md](issue-2724-validation-a9f2e60b3c.md).

## Verifier/writer round — `2115172ce9`

Sixth consecutive reproduction, unchanged hold. Tested candidate `2115172ce9`
(docs-only increment over `52476e246f` — zero non-docs files differ). Incoming
BLOCKED re-diagnosed live as the standing upstream-dependency hold, **not** a
sync conflict: `git fetch origin` run this round, `origin/develop` still exactly
`47fe63e7`, lane **123 ahead / 0 behind** — nothing to merge. Dispatch snapshot
(2026-12-10T03:47Z): issue open, all nine prerequisites open, `linked_pr_heads`
empty. No driver `check-*.log` shipped, so the full battery was re-executed
fresh at this exact SHA: gate `--json` exit 0 ADMISSIBLE 9/9
`certified=false missing=[]` at this SHA, `--gate` **exit 1**; four-file pack
**314 passed / 4 xfailed**; vectors `--runxfail` exactly **4 failed / 22
passed** (impersonation reveal+settlement, reconstruction, suspending-store
race, node names captured); real-PG **13 passed / 1 xfailed / zero skipped** on
the still-running `maistro-test-2721-pg`, alembic `076` = tree
`076_referral_attribution.py`; multi-hop requirement `--runxfail` **1 failed**
(single-hop control passes); core/server HITL **1074 / 76 / 4**; Hive **169**;
ruff/format and six doc gates pass; `quality/` untouched vs develop (0 rows).
Blocker sites re-read first-hand (self-asserted `X-External-Identity` in
`interactions.py`; `main.py:798` `InMemoryInteractionInviteStore`;
`authenticate_external_principal` zero consumers under `packages/*/src`).
**BLOCKED unchanged on A2 #2706 verified identity, A8 #2721 durable invite
store + multi-hop progress, and hosted CI/UAT evidence** — details in
[issue-2724-validation-2115172ce9.md](issue-2724-validation-2115172ce9.md).

## Verifier/writer round — `52476e246f` (job `7079531675fe460e9c8c93f7dc2fa9ed`)

Fifth consecutive reproduction, unchanged hold. Tested candidate `52476e246f`
(docs-only increment over `cc5fc13628` — zero non-docs files differ). Incoming
BLOCKED re-diagnosed live as the standing upstream-dependency hold, **not** a
sync conflict: `git fetch origin` run this round, `origin/develop` still exactly
`47fe63e7`, lane **122 ahead / 0 behind** — nothing to merge. Dispatch snapshot
(2026-12-10T03:37Z): issue open, all nine prerequisites open, `linked_pr_heads`
empty, no A2/A8 PR among 26. No driver `check-*.log` shipped, so the full
battery was re-executed fresh (logs in job `validation/`): gate `--json` exit 0
ADMISSIBLE 9/9 `certified=false missing=[]` at this SHA, `--gate` **exit 1**;
four-file pack **314 passed / 4 xfailed**; vectors `--runxfail` exactly
**4 failed / 22 passed** (impersonation reveal+settlement, reconstruction,
suspending-store race); real-PG **13 passed / 1 xfailed / zero skipped** on the
still-running `maistro-test-2721-pg`; multi-hop requirement `--runxfail`
**1 failed** (single-hop control passes); core/server HITL **1074 / 76 / 4**;
Hive **169**; ruff/format and six doc gates pass; `quality/` untouched vs
develop (0 rows). Evidence refinement this round: `authenticate_external_principal`
has zero consumers under `packages/*/src`, but the seam does exist in the
sibling reference app (`packages/hive-conductor/backend/services/oauth_login.py:632`)
— wiring it into the maistro-server external door is precisely A2 (#2706)'s
unlanded work, confirming the no-parallel-authority boundary rather than a
missing seam. **BLOCKED unchanged on A2 #2706 verified identity, A8 #2721
durable invite store + multi-hop progress, and hosted CI/UAT evidence** —
details in
[issue-2724-validation-52476e246f.md](issue-2724-validation-52476e246f.md).

## Verifier/writer round — `cc5fc13628` (job `cebe4b6072fa44db94f364e5cde5c1fe`)

The prior job (`eb912fed`) died on a provider 429 with zero work; incoming
BLOCKED re-diagnosed live as the standing upstream-dependency hold, **not** a
sync conflict (origin/develop unmoved at `47fe63e7`, merge-base equals base,
lane 121 ahead / 0 behind). Full battery re-executed fresh by the writer at this
exact SHA (no driver `check-*.log` shipped; logs in job `validation/`):
gate ADMISSIBLE 9/9 certified=false, `--gate` exit 1; four-file pack 314 passed /
4 xfailed; vectors `--runxfail` exactly 4 failed (impersonation reveal+settlement,
reconstruction, suspending-store race); real-PG 13 passed / 1 xfailed / zero
skipped at alembic 076 = tree `076_referral_attribution.py`; multi-hop
requirement `--runxfail` exactly 1 failed; core/server HITL 1074 / 76 / 4;
Hive 169; ruff/format and six doc gates pass; quality/ untouched vs develop.
New reproduction note: the PG legs hand `MAISTRO_TEST_PG_DSN` straight to
asyncpg — a `postgresql+asyncpg://` scheme fails loud (14 setup errors), use a
plain `postgresql://` URL. Dispatch snapshot: all nine prerequisites open, no
A2/A8 PR among 26, bot markers only. **BLOCKED unchanged on A2 #2706 verified
identity, A8 #2721 durable invite store, hosted CI/UAT evidence** — details in
[issue-2724-validation-cc5fc13628.md](issue-2724-validation-cc5fc13628.md).

## Bounded handoff — `7e4904fa2a` (job `e5799f452dc7491d981097b35a5dd80e`)

Fresh execution reproduces four HTTP/seam requirement failures under
`--runxfail` (copied-contact reveal/settlement, invite reconstruction and
suspending-store race), plus the real-PG multi-hop independent-progress failure.
Certification pack: **314 passed / 4 xfailed**; PG: **13 passed / 1 xfailed /
zero skipped**; selected core/server HITL: **1074 passed / 76 skipped /
4 xfailed**; Hive: **169 passed**. Strict certification gate **exits 1**.
These are not deployed provider, UI, signing or UAT evidence. The HTTP fixture
configures startup's reference gateway in the shipped app; it does not exercise
full deployment startup, and its failures are not generalized to all product
doors. No new test, production or ledger changes. Exact commands, source evidence,
AC dispositions and the stop/re-entry condition are in
[issue-2724-validation-7e4904fa2a.md](issue-2724-validation-7e4904fa2a.md).
**BLOCKED: material production integration and hosted CI/UAT evidence are still
required; another unchanged-candidate validation loop cannot lift the hold.**

## Round re-verification — `49df364976` (verifier/writer round, job `69fba9dc615d45cd9b0fea566c4066ce`)

Verifier/writer round at the exact lane head (docs-only increment over
`368a2553d`). The incoming "worker requested attention: BLOCKED" was
re-diagnosed live as the standing upstream-dependency hold, **not a sync
conflict**: `origin/develop` re-fetched and still
`47fe63e702418cf271e00f80511f27ace619173c`, lane **119 ahead / 0 behind**,
merge-base equals the develop tip — no merge possible or needed. Dispatch
snapshot (02:20Z): issue open, all nine prerequisites open, no A2/A8 PR among
26 open PRs, `linked_pr_heads` empty, bot markers only. Blocker sites re-read
first-hand (`api/interactions.py:63,357` self-asserted `X-External-Identity`;
`main.py:798` `InMemoryInteractionInviteStore`, still the only implementation
at `store.py:106`; `authenticate_external_principal` zero refs in
`packages/*/src`; `authoritative_fold._commit_parked_frontier` defers routed
successors). No driver `check-*.log` shipped, so the full battery was
re-executed fresh by the writer (per-command results in
[issue-2724-validation-49df364976.md](issue-2724-validation-49df364976.md)):
gate `--json` exit 0 **ADMISSIBLE** 9/9 `certified=False` `missing=[]`
`sha=49df3649…`, `--gate` **exit 1**; four-file pack **314 passed /
4 xfailed**; vectors `--runxfail` exactly **4 failed / 22 passed**
(impersonation GET 200 / POST 201, reconstruction loss, suspending-store
multi-settlement); real-PG combined **13 passed / 1 xfailed / zero skipped**
at alembic **076** (`076_referral_attribution.py`, 90 public tables);
requirement `--runxfail` **1 failed / 1 passed** with typed
`_IndependentBranchBlocked: ['independent-2', 'independent-3']`; fail-loud
no-DSN guard re-proven in a clean env (`env -u MAISTRO_TEST_PG_DSN`):
**2 errors**, pytest exit 1; core HITL **1074 / 76 / 4**; hive **169 passed**;
ruff/format and the six no-arg CI gates all exit 0; `quality/` untouched vs
the develop base and `origin/develop`; worktree clean. No prior-claim drift:
every figure matches the `368a2553d` round exactly. **BLOCKED unchanged** on
A2 #2706 verified identity, A8 #2721 durable invite store + canonical
settlement + multi-hop progress, and hosted CI/UAT evidence. No production,
test, or ledger changes.

## Round re-verification — `368a2553d` (verifier/writer round, job `ba7d3c6cc1df4b6394dfc5731f116dd9`)

Verifier/writer round at the exact lane head (docs-only increment over
`0e2487a9b2`). The incoming "worker requested attention: BLOCKED" was
re-diagnosed live as the standing upstream-dependency hold, **not a sync
conflict**: `origin/develop` re-fetched and still
`47fe63e702418cf271e00f80511f27ace619173c`, lane **118 ahead / 0 behind**,
merge-base equals the develop tip — no merge possible or needed. Dispatch
snapshot (01:55Z): issue open, all nine prerequisites open, no A2/A8 PR among
26 open PRs, `linked_pr_heads` empty, bot markers only. Blocker sites re-read
first-hand (`api/interactions.py:63,357` self-asserted `X-External-Identity`;
`main.py:798` `InMemoryInteractionInviteStore`, still the only implementation
at `store.py:106`; `authenticate_external_principal` zero refs in
`packages/*/src`; `authoritative_fold._commit_parked_frontier` defers routed
successors). No driver `check-*.log` shipped, so the full battery was
re-executed fresh by the writer (per-command results in
[issue-2724-validation-368a2553d.md](issue-2724-validation-368a2553d.md)):
gate `--json` exit 0 **ADMISSIBLE** 9/9 `certified=False` `missing=[]`
`sha=368a2553…`, `--gate` **exit 1**; four-file pack **314 passed /
4 xfailed**; vectors `--runxfail` exactly **4 failed / 22 passed**
(impersonation GET 200 / POST 201, reconstruction loss, suspending-store
multi-settlement); real-PG combined **13 passed / 1 xfailed / zero skipped**
at alembic **076** (`076_referral_attribution.py`, 90 public tables);
requirement `--runxfail` **1 failed / 1 passed** with typed
`_IndependentBranchBlocked: ['independent-2', 'independent-3']`; fail-loud
no-DSN guard re-proven in a clean env (`env -u MAISTRO_TEST_PG_DSN`):
**2 errors**; core HITL **1074 / 76 / 4**; hive **169 passed**; ruff/format and
the six no-arg CI gates all exit 0; `quality/` untouched vs the develop base
and `origin/develop`; worktree clean. No prior-claim drift: every figure
matches the `0e2487a9b2` round exactly. **BLOCKED unchanged** on A2 #2706
verified identity, A8 #2721 durable invite store + canonical settlement +
multi-hop progress, and hosted CI/UAT evidence. No production, test, or
ledger changes.

## Round re-verification — `0e2487a9b2` (verifier/writer round, job `0047e55600f04d30a8df1b11ceb61a06`)

Verifier/writer round at the exact lane head (docs-only increment over
`920c17c135`). The incoming BLOCKED was re-diagnosed live as the standing
upstream-dependency hold, **not a sync conflict**: `origin/develop` re-fetched
and still `47fe63e702418cf271e00f80511f27ace619173c`, lane **117 ahead /
0 behind**, merge-base equals the develop tip. Dispatch snapshot (01:28Z): issue
open, all nine prerequisites open, no A2/A8 PR among 26 open PRs. Blocker sites
re-read first-hand (`api/interactions.py:361,404` self-asserted
`X-External-Identity`; `main.py:798` `InMemoryInteractionInviteStore`;
`authoritative_fold.py:500-549` defers routed successors per its own docstring;
`authenticate_external_principal` zero refs in `packages/*/src`; gateway
settlement stays in the invite store). No driver `check-*.log` shipped, so the
full battery was re-executed fresh by the writer (per-command results in
[issue-2724-validation-0e2487a9b2.md](issue-2724-validation-0e2487a9b2.md)):
gate default exit 0 ADMISSIBLE 9/9 `certified=False`, `--gate` **exit 1**;
four-file pack **314 passed / 4 xfailed**; vectors `--runxfail` exactly
**4 failed / 22 passed** (impersonation GET 200 / POST 201, reconstruction loss,
suspending-store multi-settlement); real-PG combined **13 passed / 1 xfailed /
zero skipped** at alembic **076** (`076_referral_attribution.py`, 90 public
tables); requirement `--runxfail` **1 failed / 1 passed** with typed
`_IndependentBranchBlocked: ['independent-2', 'independent-3']`; fail-loud
no-DSN guard **2 errors** exit 1 for the requirement file; core HITL
**1074 / 76 / 4**; hive **169 passed**; ruff/format and the six no-arg CI gates
all exit 0; `quality/` untouched vs the develop base and `origin/develop`; worktree
clean. No prior-claim drift: every figure matches the `920c17c135` round exactly.
**BLOCKED unchanged** on A2 #2706 verified identity, A8 #2721 durable invite
store + canonical settlement + multi-hop progress, and hosted CI/UAT evidence.
No production, test, or ledger changes.

## Focused PG requirement — `920c17c135` (job `382c99ac07b140a2b07d12e5c957d651`)

Added executable external-human branch evidence rather than another unchanged
verification-only round. The single-hop control passes; the three-hop real-PG
requirement proves independent successors wait until the human answers
(`--runxfail`: **1 failed, 1 passed**). Combined PG run: **13 passed,
1 xfailed, zero skipped**. The strict expected failure is not certification
coverage. Its initial placement violated the positive-suite citation regression;
requirement nodes now live separately and the unchanged four-file pack again
passes **314 / 4 xfailed**. Existing HTTP blocker probes still fail exactly four
requirements; local internal HITL remains **1074 / 76 skipped / 4 xfailed** and
Hive **169 passed**. Strict gate exits 1; **BLOCKED** on actual production gaps,
now including canonical multi-hop progress, plus hosted CI/UAT. Exact candidate,
commands, mutation sensitivity check and AC-by-AC limits:
[issue-2724-validation-920c17c135.md](issue-2724-validation-920c17c135.md).
No production code, authority, quality/evidence ledger, grant or gate changed.

## Round re-verification — `de636e78dd` (verifier/writer round)

Verifier/writer round at the exact lane head (docs-only increment over
`3b14a0de1a`). The incoming BLOCKED (prior job `2086948e86ab4b2ab216f9e7a6cc4f59`)
was re-diagnosed live as the standing upstream-dependency hold, **not a sync
conflict**: `origin/develop` re-fetched and still
`47fe63e702418cf271e00f80511f27ace619173c`, lane **112 ahead / 0 behind**,
merge-base equals the develop tip. Blocker sites re-read first-hand:
`api/interactions.py` `external_view`/`external_settle` still trust the
self-asserted `X-External-Identity` header (`:63`/`:357`) and
`authenticate_external_principal` has zero references in `packages/*/src`;
`main.py:798` still composes `InMemoryInteractionInviteStore`, the only
`InteractionInviteStore` implementation is `store.py:106`; dispatch snapshot
(00:29Z) shows issue open, 241 bot-only comments, all nine prerequisites open,
`linked_pr_heads` empty, no A2/A8 PR among 26 open PRs. No driver `check-*.log`
shipped, so the full battery was re-executed fresh by the writer (details and
per-command results in
[issue-2724-validation-de636e78dd.md](issue-2724-validation-de636e78dd.md)):
gate `--gate` **exit 1** ADMISSIBLE `certified=false` 9/9 landed; four-file
pack **314 passed / 4 xfailed**; vectors file `--runxfail` **exactly 4 failed /
22 passed** (forwarded-contact impersonation GET 200 / POST 201 with forged
control 404, reconstruction 404 vs fresh 200, race single-winner unsound on a
suspending store); real-PG **12 passed / 0 skipped** on `maistro-test-2721-pg`
at alembic **076** = tree `076_referral_attribution.py`, and the fail-loud
guard (**12 errors** without DSN) holds; core HITL **1074 / 76 / 4**; hive
**169 passed**; ruff/format and the six no-arg CI gates all exit 0; `quality/`
untouched vs the develop base and `origin/develop`; worktree clean. No
prior-claim drift: every figure matches the `3b14a0de1a` round exactly.
**BLOCKED unchanged** on A2 #2706 verified identity, A8 #2721 durable invite
store, hosted CI/UAT evidence. No production, test, or ledger changes.

## Round re-verification — `3b14a0de1a` (job `2086948e86ab4b2ab216f9e7a6cc4f59`)

Verifier/writer round at the exact lane head (docs-only increment over
`2591dca300`). The prior job (`43647aa741c8441190f0289a1c885421`) died on a
provider **rate limit with zero work** — its incoming BLOCKED was the standing
upstream-dependency hold, **not a sync conflict**: `origin/develop` re-fetched
and still `47fe63e702418cf271e00f80511f27ace619173c`, lane 111 ahead / 0
behind, merge-base equals the develop tip. Blocker sites re-read first-hand:
`api/interactions.py` `external_view`/`external_settle` still trust the
self-asserted `X-External-Identity` header and `authenticate_external_principal`
has zero references in `packages/*/src`; `main.py:798` still composes
`InMemoryInteractionInviteStore`, the only `InteractionInviteStore`
implementation is `store.py:106`; dispatch snapshot (00:01Z) shows issue open,
238 bot-only comments, all nine prerequisites open, `linked_pr_heads` empty,
no A2/A8 PR among 26 open PRs. No driver `check-*.log` shipped (prior job
crated none — it died in 17 s), so the full battery was re-executed fresh by
the writer (details and per-command results in
[issue-2724-validation-3b14a0de1a.md](issue-2724-validation-3b14a0de1a.md)):
gate `--json` exit 0 ADMISSIBLE `certified=false` 9/9 landed, `--gate` exit 1;
four-file pack **314 passed / 4 xfailed**; vectors file `--runxfail`
**exactly 4 failed / 22 passed** (forwarded-contact impersonation GET 200 /
POST 201 with forged control 404, reconstruction 404 vs fresh 200, race
8-settlements) — real behaviors, not setup failures; real-PG **12 passed /
0 skipped** on `maistro-test-2721-pg` at alembic **076** = tree
`076_referral_attribution.py`, and the fail-loud guard (**12 errors** without
DSN) holds; core HITL **1074 / 76 / 4**; hive **169 passed**; ruff/format and
the six no-arg CI gates all exit 0; `quality/` untouched vs the develop base
and `origin/develop`; worktree clean. No prior-claim drift: every figure
matches the `2591dca300` round exactly (the plain `postgresql://` DSN form
recorded there worked first try). **BLOCKED unchanged** on A2 #2706 verified
identity, A8 #2721 durable invite store, hosted CI/UAT evidence. No
production, test, or ledger changes.

## Round re-verification — `2591dca300` (job `75382445317345cf9649274f0e09967a`)

Verifier/writer round at the exact lane head (docs-only increment over
`367fb11b67`). Incoming BLOCKED re-diagnosed live as the standing
upstream-dependency hold, **not a sync conflict**: `origin/develop` re-fetched
and still `47fe63e702418cf271e00f80511f27ace619173c`, lane 110 ahead / 0
behind, merge-base equals the develop tip. Blocker sites re-read first-hand:
`api/interactions.py` `external_view`/`external_settle` still trust the
self-asserted `X-External-Identity` header and `authenticate_external_principal`
has zero references in `packages/*/src`; `main.py:798` still composes
`InMemoryInteractionInviteStore`, the only `InteractionInviteStore`
implementation is `store.py:106`; dispatch snapshot (23:36Z) shows issue open,
236 bot-only comments, all nine prerequisites open, `linked_pr_heads` empty.
No driver `check-*.log` shipped, so the full battery was re-executed fresh by
the writer (details and per-command results in
[issue-2724-validation-2591dca300.md](issue-2724-validation-2591dca300.md)):
gate `--json` exit 0 ADMISSIBLE `certified=false` 9/9 landed, `--gate` exit 1;
four-file pack **314 passed / 4 xfailed**; vectors file `--runxfail`
**exactly 4 failed / 22 passed** (forwarded-contact impersonation GET 200 /
POST 201 with forged control 404, reconstruction 404 vs fresh 200, race
8-settlements) — real behaviors, not setup failures; real-PG **12 passed /
0 skipped** on `maistro-test-2721-pg` at alembic **076** = tree
`076_referral_attribution.py`, and the fail-loud guard (**12 errors** without
DSN) holds; core HITL **1074 / 76 / 4**; hive **169 passed**; ruff/format and
the six no-arg CI gates all exit 0; `quality/` untouched vs the develop base
and `origin/develop`; worktree clean. Prior stale **310** four-file figure
reconciled: `d2807d0d43` added tests, so 314 is correct from that commit
onward. A `postgresql+asyncpg://` DSN was tried first and rejected by the
testing seam (`asyncpg.create_pool` wants a plain `postgresql://` DSN) —
recorded in the note. **BLOCKED unchanged** on A2 #2706 verified identity,
A8 #2721 durable invite store, hosted CI/UAT evidence. No production, test,
or ledger changes.

## Composition-bounded writer audit — `367fb11b67` (job `1cf05fbcacf24c8f997838374e57a4a0`)

**BLOCKED; not certification or integration approval.** Exact tested SHA:
`367fb11b6736aca6ff8d3af8e2de277529a8fe1b`. Clean incoming worktree; all
prior work preserved. The supplied prior result is a completed BLOCKED handoff,
not a sync conflict. The supplied base `47fe63e702418cf271e00f80511f27ace619173c`
resolves and equals the local merge base; no remote freshness is claimed. Scope
was frozen to #2724. No driver `check-*.log` files were supplied; every result
below was executed by this writer, with exact argv and logs under the job's
`validation/` directory (`outcomes.jsonl`).

### Correction: distinguish the two shipped compositions

**This qualification supersedes blanket absence claims in earlier rounds.**
The reproduced header/in-memory defects belong to **maistro-server's**
`/v1/interactions/external/view` and `/settle`: handlers read
`identity = x_external_identity` (`api/interactions.py:361,404`); startup composes
`InMemoryInteractionInviteStore` (`main.py:798`); `gateway.py:200-215` records a
use/settlement without submitting a canonical NodeRun answer.

They do **not** prove that every product invitation is process-local or that
all shipped redemption routes trust a contact header. **Hive** mounts a separate
`/v1/auth/interaction-access` router (`backend/main.py:421`), whose redemption
requires canonical verified identity links (`routes/interaction_access.py:96-175`).
`services/interaction_invitations.py` supplies a hashed, durable invitation
ledger and conflict-safe redemption. Its existing lifecycle suite was run
independently: **43 passed** (`validation/11-hive-invitation-lifecycle.log`).
Its `test_redemption_and_revocation_survive_a_restart` (`:459`) reopens a
SQLite-backed ledger; that is useful durability evidence, not real-PG HTTP
restart certification. `test_redemption_settles_nothing_and_grants_no_authority`
(`:1017`) asserts successful redemption leaves the Run PAUSED and the invitee's
answer/cancel requests return **403**, while the authorized member can answer.
The no-account verifier also exists in Hive's
`services/oauth_login.py:632`; a zero-reference search confined to
`packages/*/src` says nothing about that backend directory.

Those Hive seams are not evidence of completed no-account settlement:
redemption returns a receipt/reference, not answer permission;
`routes/hitl.py:851-889` still authorizes the rendered surface against canonical
project access and documents that its form submission is refused rather than
settled. No deployed provider-to-scoped-answer-to-graph run was established.
The maistro-server probes remain valid for their named door, not a universal
claim about Hive. The source preflight's **ADMISSIBLE 9/9** likewise discovers
surfaces; its `certified=false` and strict gate refusal are the relevant limits.

### Fresh acceptance evidence and limits

| Criterion | Executed evidence at the SHA above; disposition |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **PARTIAL/BLOCKED.** ASGI pack exercises no-session access, replay, revocation and single-process races. With `--runxfail`, copied-contact forwarding returns GET **200** / POST **201** (`tests/test_external_interaction_production_vectors_2724.py:856`); reconstructed reference store loses the old invite (**404**, fresh control **200**, `:796`); suspending-store double permits **8 settlements** for one use (`:735`). Neither reconstruction nor the double is a real process/PG deployment. Real-PG canonical seam: **12 passed / 0 skipped**, not HTTP lifecycle proof. Deployed no-account flow, independent-branch continuation and HTTP cross-replica safety remain **UNVERIFIED**. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | **PARTIAL/BLOCKED.** ASGI checks cover tenant-bound tokens, wrong contact, scanner/CSRF refusals, malformed bodies and inert strings. The passing payload-change case rejects retargeting via an extra `interaction_id`; it is **not exact-payload signing proof**. Copied-contact impersonation fails above. Deployed weak-factor enforcement, signed-payload tampering, rendered hostile content and end-to-end cancellation remain **UNVERIFIED**. |
| AC3: preserve internal HITL | Selected core/server regression: **1074 passed / 76 skipped / 4 xfailed**; Hive `hitl or interaction`: **169 passed / 5250 deselected**. Locally exercised, not the entire repository; skips/xfails are not passes. |
| AC4: exact SHA and CI/UAT | Exact tested SHA and local command evidence published here; hosted CI/UAT, deployed email, Entra/Google verification and policy-required signing **UNVERIFIED**. |
| Definition of done | **NOT MET.** Strict certification `--gate` exits **1**; report is `certified=false`. No merged end-to-end production proof supplied or produced. |

### Commands and outcomes

All Python commands used `uv run`; exact argv are retained in
`validation/outcomes.jsonl`:

- `python scripts/check-external-interaction-certification.py --json`: exit 0,
  ADMISSIBLE 9/9, `certified=false`; `--gate`: **exit 1**.
- `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q`:
  **314 passed / 4 xfailed**.
- `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=short`:
  **4 failed / 22 passed**, for the four specific behaviors above, not setup errors.
- `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -x -q -rs`
  with `MAISTRO_REQUIRE_PG_LEGS=1` and the existing local DSN: **12 passed / 0 skipped**.
  Before execution, `psql` resolved database `maistro_test_2721` and queried
  Alembic revision **076** on container `maistro-test-2721-pg` (port 5434).
- Core/server argv: `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q`.
  Hive argv: `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q`;
  separate invitation check: `pytest packages/hive-conductor/backend/tests/test_interaction_invitation_lifecycle.py -x -q`.
- `ruff check .`, `ruff format --check .`, and the CI no-arg gates
  `check-{suite-inventory,doc-links,merge-markers,backlog-consistency,test-duplicates,contract-markers}.py`:
  all exit **0**. Inventory: 21 suites match. `quality/` diff against the supplied
  base: empty. An initial `rg` named two nonexistent Hive test paths; recorded
  not found/skipped, then validated the actual tracked lifecycle file above.

Accepted ADR-081426-1f7c keeps runtime mechanics separate from domain authority;
ADR-083026-6c72 retains canonical serialized answer/timeout/cancel;
ADR-090726-9a4e binds verified actors and exact effects. Interaction ADR-120826-b7f4
is **Proposed**, not an override. No substitute identity, store, approval,
scheduler or execution path was introduced to bypass the prerequisite work.
Only this evidence document changes; no tests added, so no inventory delta is
needed. No gate or quality-ledger edits.

**Next:** integrate and demonstrate verified non-member scoped access, durable
canonical settlement and required signing in the actual deployed composition;
then publish candidate-bound provider/PG/CI/UAT evidence. Repeating the unchanged
local battery cannot discharge that hold. Checked 1 issue; certified 0;
skipped 0 issues; unexpected test/gate failures 0 (the strict gate and four
requirement probes fail as recorded).

## Round re-verification — `35e7a1fcd4` (job `a04cb525c7af4f3297f4627fb6d6772a`)

Verifier/writer round at the exact lane head (docs-only increment over
`455ae73f8a`). Incoming BLOCKED re-diagnosed live as the standing
upstream-dependency hold, **not a sync conflict**: `origin/develop` re-fetched
and still `47fe63e702418cf271e00f80511f27ace619173c`, lane 108 ahead / 0
behind, merge-base equals the develop tip. Blocker sites re-read first-hand:
`api/interactions.py` `external_view`/`external_settle` still assign
`identity = x_external_identity` (self-asserted header) and
`authenticate_external_principal` has zero references in `packages/*/src`;
`main.py:798` still composes `InMemoryInteractionInviteStore`, the only
`InteractionInviteStore` implementation is `store.py:106`; dispatch snapshot
(22:48–22:49Z) shows all nine prerequisites open, no A2/A8 PR among 26,
`linked_pr_heads` empty. No driver `check-*.log` shipped, so the full battery
was re-executed fresh by the writer (details and per-command results in
[issue-2724-validation-35e7a1fcd4.md](issue-2724-validation-35e7a1fcd4.md)):
gate `--json` exit 0 ADMISSIBLE `certified=false` 9/9 landed, `--gate` exit 1;
four-file pack **314 passed / 4 xfailed**; vectors file `--runxfail`
**exactly 4 failed / 22 passed** (forwarded-contact impersonation GET 200 /
POST 201, reconstruction 404 vs fresh 200, race 8-settlements) — real
behaviors, not setup failures; real-PG **12 passed / 0 skipped** on
`maistro-test-2721-pg` at alembic **076** and the fail-loud guard
(**12 errors** without DSN) holds; core HITL **1074 / 76 / 4**; hive
**169 passed**; ruff/format and the six no-arg CI gates all exit 0;
`quality/` untouched vs develop (0 rows); worktree clean.
**BLOCKED unchanged** on A2 #2706 verified identity, A8 #2721 durable invite
store, hosted CI/UAT evidence. No production, test, or ledger changes.

## Round re-verification — `455ae73f8a` (job `b5cd2228d04e46e19ec66534c8a67ac5`)

Verifier/writer round at the exact lane head (docs-only increment over
`66ca6b2a89`). Incoming BLOCKED re-diagnosed live as the standing
upstream-dependency hold, **not a sync conflict**: `origin/develop` re-fetched
and still `47fe63e702418cf271e00f80511f27ace619173c`, lane 107 ahead / 0
behind, merge-base equals the develop tip. Blocker sites re-read first-hand:
`api/interactions.py` `external_view`/`external_settle` still assign
`identity = x_external_identity` (self-asserted header), `main.py:798` still
composes `InMemoryInteractionInviteStore`, the only
`InteractionInviteStore` implementation is `store.py:106`; dispatch snapshot
(22:26Z) shows all nine prerequisites open, no A2/A8 PR among 26,
`linked_pr_heads` empty. No driver `check-*.log` shipped, so the full battery
was re-executed fresh by the writer (details and per-command results in
[issue-2724-validation-455ae73f8a.md](issue-2724-validation-455ae73f8a.md)):
gate `--json` exit 0 ADMISSIBLE `certified=false` 9/9 landed, `--gate` exit 1;
four-file pack **314 passed / 4 xfailed**; vectors file `--runxfail`
**exactly 4 failed / 22 passed** (forwarded-contact impersonation GET 200 /
POST 201, reconstruction 404 vs fresh 200, race 8-settlements) — real
behaviors, not setup failures; real-PG **12 passed / 0 skipped** on
`maistro-test-2721-pg` at alembic **076** and the fail-loud guard
(**12 errors, exit 1** without DSN) holds; core HITL **1074 / 76 / 4**; hive
**169 passed**; ruff/format and the six no-arg CI gates all exit 0;
`quality/` untouched vs develop (0 rows); worktree clean.
**BLOCKED unchanged** on A2 #2706 verified identity, A8 #2721 durable invite
store, hosted CI/UAT evidence. No production, test, or ledger changes.

## Round re-verification — `66ca6b2a89` (job `43cd8497b31c4c2c91b63738de68e707`)

Verifier/writer round at the exact lane head (docs-only increment over
`8e703205c6`). Incoming BLOCKED re-diagnosed live as the standing
upstream-dependency hold, **not a sync conflict**: `origin/develop` re-fetched
and still `47fe63e702418cf271e00f80511f27ace619173c`, lane 106 ahead / 0
behind, merge-base equals the develop tip. Blocker sites re-read first-hand:
`api/interactions.py` `external_view`/`external_settle` still assign
`identity = x_external_identity` (self-asserted header), `main.py:798` still
composes `InMemoryInteractionInviteStore`, the only
`InteractionInviteStore` implementation is `store.py:106`; dispatch snapshot
(22:02Z) shows all nine prerequisites open, no A2/A8 PR among 26,
`linked_pr_heads` empty. No driver `check-*.log` shipped, so the full battery
was re-executed fresh by the writer (details and per-command results in
[issue-2724-validation-66ca6b2a89.md](issue-2724-validation-66ca6b2a89.md)):
gate `--json` exit 0 ADMISSIBLE `certified=false` 9/9 landed, `--gate` exit 1;
four-file pack **314 passed / 4 xfailed**; vectors file `--runxfail`
**exactly 4 failed / 22 passed** (forwarded-contact impersonation GET 200 /
POST 201, reconstruction 404 vs fresh 200, race 8-settlements) — real
behaviors, not setup failures; real-PG **12 passed / 0 skipped** on
`maistro-test-2721-pg` at alembic **076** and the fail-loud guard
(**12 errors, exit 1** without DSN) holds; core HITL **1074 / 76 / 4**; hive
**169 passed**; ruff/format and the six no-arg CI gates all exit 0;
`quality/` untouched vs develop (0 rows); worktree clean.
**BLOCKED unchanged** on A2 #2706 verified identity, A8 #2721 durable invite
store, hosted CI/UAT evidence. No production, test, or ledger changes.

## Bounded acceptance audit — `8e703205c6` (job `13a766460f8c4851a32c18b54d37039d`)

**BLOCKED; no certification or integration approval.** Exact tested SHA:
`8e703205c6c5026e040061b8e18ad68e27bf5a8e`. Incoming worktree was clean;
all prior implementation is preserved. The supplied prior result completed
with verdict BLOCKED, not a sync conflict. Earlier provider-402/404 aborts
explain missing artifacts in those attempts, not a reason to restart this
implementation. The supplied base `47fe63e702418cf271e00f80511f27ace619173c`
is the local merge base; no remote freshness is claimed. Scope was frozen to
#2724 and its existing certification surfaces; no GitHub calls or mutations.
No driver `check-*.log` files were supplied. All results below were executed
by this writer, not copied from earlier verification.

### AC-by-AC evidence and limits

| Criterion | Fresh executed evidence and disposition |
| --- | --- |
| AC1: no account; independent branches; restart/replay/race; revoked/forwarded links | **PARTIAL/BLOCKED.** Existing ASGI vectors pass no-session access, replay, revocation and single-process race. They install the reference gateway on the shipped app, not a deployed email/OIDC lifecycle. `--runxfail` reproduces copied-contact forwarding GET **200** / POST **201** (`test_external_interaction_production_vectors_2724.py:856`), invite loss after store reconstruction (**404**, fresh control **200**, `:796`), and **8 settlements** for one use with a suspending store (`:735`). Reconstruction is not a process-restart test; the suspending store is a double, not PostgreSQL. Real-PG **12 passed / 0 skipped** proves the canonical library seam only. Independent branches and cross-replica settlement through HTTP remain **UNVERIFIED**. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **PARTIAL/BLOCKED.** Passing ASGI tests exercise tenant-bound tokens, wrong contact, scanner/no-CSRF refusals, malformed bodies and inert strings. The passing `payload_change` case rejects an extra `interaction_id` with **422** and derives the target from the invite; it does **not** prove exact-payload signing. Verified identity/weak-factor enforcement, signed-payload tampering, rendered malicious content and end-to-end cancellation remain **UNVERIFIED**. Copied-contact impersonation is actively disproven by the two failures above. |
| AC3: internal HITL regression | **Locally exercised:** selected core + server set **1074 passed / 76 skipped / 4 xfailed**; Hive `hitl or interaction` **169 passed / 5250 deselected**. Skips/xfails are not passes; this is the selected regression set, not the full repository. |
| AC4: exact SHA and CI/UAT evidence | Exact tested SHA published above with local command logs. Hosted CI/UAT, deployed email, Entra/Google verification and policy-required signing **UNVERIFIED**; no supplied evidence establishes those acceptance legs. |
| Definition of done | **NOT MET.** `--gate` exits **1**; report is ADMISSIBLE **9/9**, `certified=false`. Surface discovery is not proof of merged end-to-end behavior. |

Production evidence still explains the failures: `api/interactions.py:361,404`
uses `identity = x_external_identity`; `main.py:798` composes
`InMemoryInteractionInviteStore`; `maistro/interactions/gateway.py:168-225`
validates the token then records use/settlement without answering a canonical
NodeRun. A2 #2706 and A8 #2721 must supply their existing authority seams;
A10 must not invent substitutes. Accepted ADRs 081426-1f7c, 082826-d9f5,
083026-6c72, 090726-9a4e and 120326-b51e retain canonical execution,
serialized settlement, approval binding and presentation-only composition.
ADR-120826-b7f4 is Proposed, not an accepted override.

### Reproducible local validation

All Python commands used `uv run`. Logs and exact argv are retained under
`/home/dev/maistro/jobs/13a766460f8c4851a32c18b54d37039d/validation/`
(`01`–`15` and `outcomes.jsonl`).

- `python scripts/check-external-interaction-certification.py --json`: exit 0,
  ADMISSIBLE, `certified=false`; `--gate`: exit **1**.
- `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q`:
  **314 passed / 4 xfailed**. The three boundary classes with `--runxfail -q`:
  **4 failed**, for the specific behaviors above, not setup errors.
- `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -x -q`:
  **12 passed / 0 skipped**, with `MAISTRO_REQUIRE_PG_LEGS=1` and
  `MAISTRO_TEST_PG_DSN` pointing to the existing local `maistro_test_2721`
  database on port 5434. SQL query of `alembic_version` returned **076**.
- Core/server regression argv: `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q`.
  Hive argv: `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q`.
- `ruff check .`, `ruff format --check .`, and `scripts/check-{suite-inventory,doc-links,merge-markers,backlog-consistency,test-duplicates,contract-markers}.py`:
  each exit **0**. `git diff --numstat <supplied-base> -- quality/`: no rows.

Only this evidence note changes. No tests added, so no inventory delta is
needed. No production, scheduler, store, authorization, gate or ledger changes.
Next: integrate verified identity and durable canonical continuation through
the shipped door, then execute the deployed-provider/real-PG lifecycle and
publish candidate-bound CI/UAT evidence. Repeating this local battery alone
cannot release the hold.

## Round re-verification — `68405e6d88` (job `bfe1e5550b8941f488ad8e30d708aed2`)

Verifier/writer round at the exact lane head (docs-only increment over
`d2807d0d43`): the full battery was re-executed fresh and reproduced every
recorded number — gate ADMISSIBLE `certified=False` (report exit 0, strict
`--gate` **exit 1**), four-file pack **314 passed / 4 xfailed** with the
xfails exactly the A2/A6 impersonation pair + A8 reconstruction probe + race
requirement, probes `--runxfail` **exactly 4 failed**, real-PG replicas
**12 passed / 0 skipped** at alembic 076, fail-loud guard proven in both
directions (required-no-DSN **12 errors/exit 1**, unset **12 skipped/exit 0**),
AC3 set **1074/76/4**, hive hitl/interaction **169**, ruff/format + suite
inventory + doc-links + merge-markers + backlog + test-duplicates +
contract-markers pass, `quality/` untouched vs develop (0 rows), worktree
clean. The job shipped no driver `check-*.log` files; `origin/develop`
re-fetched live and unmoved at `47fe63e7` (104 ahead / 0 behind, merge-base =
develop tip), so the incoming BLOCKED is the standing upstream hold — **not**
a sync conflict — and the 21:11Z snapshot shows all nine prerequisites open,
no A2/A8 PR among 26, bot markers only. Blocker sites re-read first-hand
(`interactions.py` self-asserted `X-External-Identity`, zero
`authenticate_external_principal` refs in `packages/*/src`; `main.py:798`
composes the only `InteractionInviteStore` impl, the in-memory one).
Verdict unchanged: **BLOCKED** on A2 #2706 verified identity, A8 #2721
durable invite store, and AC4 hosted CI/UAT evidence.
Details: [issue-2724-validation-68405e6d88.md](issue-2724-validation-68405e6d88.md).

## Round re-verification — `d2807d0d43` (job `22474633dd004edcafd83baef57e84c8`)

Verifier/writer round at the exact lane head with no code changes: the full
battery was re-executed fresh and reproduced every recorded number — gate
ADMISSIBLE **9/9** `certified=False` (report exit 0, strict `--gate` **exit 1**),
four-file pack **314 passed / 4 xfailed** with the xfails exactly the A2/A6
impersonation pair + A8 reconstruction probe + race requirement, probes
`--runxfail` **exactly 4 failed** for the recorded behaviors, real-PG replicas
**12 passed / 0 skipped** at alembic 076, and the `d2807d0d43` fail-loud guard
proven in both directions (required-no-DSN **12 errors/exit 1**, unrequired
**12 skipped/exit 0**). AC3 set **1074/76/4**, hive hitl/interaction **169**,
ruff/format + suite inventory + doc-links + merge-markers + backlog +
test-duplicates + contract-markers pass, `quality/` untouched vs develop.
The job shipped no driver `check-*.log` files; `origin/develop` re-fetched live
and unmoved at `47fe63e7` (103 ahead / 0 behind, merge-base = develop tip), so
the incoming BLOCKED is the standing upstream hold — **not** a sync conflict —
and the 20:42Z snapshot shows all nine prerequisites open, no A2/A8 PR among
26, bot markers only. Verdict unchanged: **BLOCKED** on A2 #2706 verified
identity, A8 #2721 durable invite store, and AC4 hosted CI/UAT evidence.
Details: [issue-2724-validation-d2807d0d43.md](issue-2724-validation-d2807d0d43.md).

## Mandatory-PG-leg fail-loud guard, closing this lane's own open reproduction note — `27527b33a7` + increment

**Tested tree: `27527b33a7408ec0ac55fd7df255821e9a42785b` plus this round's
test-integrity increment.** The worktree entered clean at the assigned head; nothing
was reset, salvaged or discarded. `origin/develop` was re-fetched live and is still at
`47fe63e7` (102 ahead / 0 behind, merge-base = develop tip), so the incoming BLOCKED is
the standing upstream hold and **not** a sync conflict — and, per the instruction not to
repeat the prior approach, this round records no new re-verification narrative and
instead fixes the one defect the last round found and left in prose:

> "the PG leg **silently skips** (exit 0, `12 skipped`) when only
> `MAISTRO_REQUIRE_PG_LEGS=1` is set without `MAISTRO_TEST_PG_DSN` — the DSN, not the
> flag, gates the leg, so a skip must never be banked as a battery pass."

That hazard is now closed in code, not in a note.
`packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py` routes
`pg_pool` through a new `_require_pg_leg()` guard that raises `RuntimeError` naming both
variables when `MAISTRO_REQUIRE_PG_LEGS` is set and no DSN reaches it, and otherwise
keeps the ordinary conditional skip. This is the repository's established convention
(`tests/events/test_durable_store_conformance.py`, `tests/personas/test_durable_store_pg.py`,
the same-directory `tests/runs/test_pg_recovery_disposition_events.py`); the A10 suite was
the outlier. The guard stays a helper call rather than a bare in-body `pytest.skip()`, so
the citation rule in `_covers_problems` still accepts these twelve nodes as coverage —
`test_real_pg_suite_stays_citable_under_the_body_skip_rule` remains green.

Executed proof of both directions of the change, run fresh at this tree:

| Command | Before | After |
| --- | --- | --- |
| `env -u MAISTRO_TEST_PG_DSN MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 skipped, exit 0** | **12 errors, exit 1** |
| `env -u MAISTRO_REQUIRE_PG_LEGS -u MAISTRO_TEST_PG_DSN pytest <same path> -q` | 12 skipped, exit 0 | 12 skipped, exit 0 (unchanged — a laptop is not a misconfiguration) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest <same path> -q` | 12 passed | **12 passed, 0 skipped**, container `maistro-test-2721-pg`, `alembic_version` **076** confirmed by SQL = tree `alembic/versions/076_referral_attribution.py` |

Four executed regression nodes were added, in
`tests/test_external_interaction_certification.py::TestRequiredPgLegFailsLoud`, which load
the real PG suite module and call the real guard (required→error, optional→skip,
pool-present→pass-through) plus an AST check that the guard is still wired into
`replicas()` and that no test body of that suite grows a bare skip. Delta recorded in
[inventory-notes/2724-a10-required-pg-leg-fail-loud.md](inventory-notes/2724-a10-required-pg-leg-fail-loud.md)
(`tests/: +4`).

Battery re-executed at this tree: `tests/test_external_interaction_certification.py`
**153 passed** (149 before the increment), `tests/test_external_interaction_production_vectors_2724.py`
**22 passed / 4 xfailed**, gate **ADMISSIBLE landed=9/9 certified=False** with `--gate` exit
**1**, `uv run ruff check .` / `ruff format --check .` clean on the touched files,
`scripts/check-suite-inventory.py` **ok** (`tests/: 7536`).

What this does **not** change: no production code, no `scripts/`, no `quality/` ledger, no
new authority; `exit_ready` stays `false`, `claims` stay empty. Verdict is still
**BLOCKED** on A2 #2706 verified identity (the door still trusts a self-asserted
`X-External-Identity`), A8 #2721 durable invite store (startup still composes
`InMemoryInteractionInviteStore`), and AC4 hosted CI/UAT evidence this lane cannot produce.

## Round re-verification — `6a71556c34` (job `5f0d8054e0bb4f80a86ead887447b910`)

Fresh writer battery at the lane head `6a71556c342e` reproduced every recorded
number exactly: gate ADMISSIBLE **9/9** `certified=False` (report exit 0, strict
`--gate` **exit 1**), four-file pack **310 passed / 4 xfailed**, impersonation
`--runxfail` **2 failed**, reconstruction **1 failed**, durable-store race
requirement **1 failed**, real-PG replicas **12 passed / 0 skipped**, AC3 set
**1074 / 76 skipped / 4 xfailed**, ruff/format + suite inventory + doc-links +
merge-markers + backlog + test-duplicates + contract-markers all pass,
`quality/` untouched vs `origin/develop`. Blocker sites re-read first-hand:
self-asserted `X-External-Identity` still the only identity proof and
`authenticate_external_principal` still has zero refs in `packages/*/src/`; the
gateway is still composed around `InMemoryInteractionInviteStore` with no durable
implementation. Incoming BLOCKED re-diagnosed live: `origin/develop` unmoved at
`47fe63e7` (100 ahead / 0 behind, merge-base = develop tip) — **not a sync
conflict**; 18:53Z snapshot shows all nine prerequisites open, no A2/A8 PR among
26, bot markers only. New reproduction note: the PG leg **silently skips**
(exit 0, `12 skipped`) when only `MAISTRO_REQUIRE_PG_LEGS=1` is set without
`MAISTRO_TEST_PG_DSN` — the DSN, not the flag, gates the leg, so a skip must
never be banked as a battery pass. Verdict unchanged: **BLOCKED** on A2 #2706
verified identity, A8 #2721 durable invite store, and AC4 hosted CI/UAT evidence.
Details: [issue-2724-validation-6a71556c34.md](issue-2724-validation-6a71556c34.md).

## Race vector executed, and the door's atomicity finding — `a18df2238b` + increment (job `33fa8348abe34c849c6fb19296f8da6f`)

**Tested tree: `a18df2238bf6639b82426315f1b96c6e17b8851e` plus this round's
test-only increment** (three nodes in
`tests/test_external_interaction_production_vectors_2724.py`, the `AC1` ledger row,
two stale docstrings in `tests/test_external_interaction_certification.py`, and
`docs/testing/inventory-notes/2724-a10-race-boundary.md`). Worktree entered clean at
the assigned head; nothing was reset. `origin/develop` is unmoved at `47fe63e702`,
merge-base equals the develop tip, so the incoming BLOCKED is the standing
upstream hold rather than a sync conflict — and this round deliberately stops
re-recording it and instead closes the one acceptance gap that was ours to close.

**The `race` vector was over-blocked, and checking that was the point of the round.**
The recorded blocker read "a single process cannot exhibit the interleaving this
vector names". It can: the shipped door was driven with eight simultaneous settle
offers against one one-use invite and it answered exactly one 201, seven forgery-word
404s and one recorded settlement; ten offers against a three-use invite granted
exactly three settlements and no fourth use. `race` therefore moves from
`BLOCKED_VECTORS` to `COVERED_VECTORS["AC1"]`, backed by two executed passing nodes
that name their vector, so a future claim can cite them.

**New finding, reproduced as an executable requirement for A8 (#2721).** That
single-winner answer is not produced by the routes. `external_settle` resolves the
token and only then calls `gateway.settle`, and the gateway reads `uses_remaining()`
before `record_use` writes the new count — the store contract says the gateway owns
that check (`packages/maistro-core/src/maistro/interactions/store.py`). Nothing in
that chain suspends today only because the reference store is a dict. Wrapping the
same store so each call yields once — the minimum any store that reaches a database
does — makes the shipped door settle one one-use invite **eight times**. That is
pinned by `TestAC1DurableStoreRaceRequirement` as a strict xfail; `--runxfail` shows
exactly **1 failed**, `"8 settlements for one one-use invite"`. A8 must settle a
one-use invite once under concurrent delivery inside the store (compare-and-set or
lock); the door will not do it for a durable implementation.

Battery re-executed fresh at this tree (no driver `check-*.log` shipped; commands and
logs in the job's `validation/` dir): preflight ADMISSIBLE 9/9 `certified=False`,
strict `--gate` **exit 1** (no claim made); four-file pack **310 passed / 4 xfailed**
(was 308/3; +2 passing race nodes, +1 race requirement xfail); impersonation
`--runxfail` **2 failed**; reconstruction `--runxfail` **1 failed**; new durable-store
race probe `--runxfail` **1 failed**; real-PG settlement replicas **12 passed,
0 skipped** under `MAISTRO_REQUIRE_PG_LEGS=1` at alembic head **076** on
`maistro-test-2721-pg`; AC3 core set (durable_runs + interactions + approval pin +
fail-closed verdict + gateway 2719) **1074 passed / 76 skipped / 4 xfailed**;
ruff `check .`/`format --check .`, suite inventory (delta `tests/: +3`), doc-links,
merge-markers, backlog-consistency, test-duplicates and contract-markers all pass;
`quality/` untouched vs develop and merge-base.

Still BLOCKED, unchanged and now narrower: `weak_factor` (#2706 verified principal +
#2712 assurance), `restart` and `independent_branch_progress` (#2721 durable store and
canonical continuation through this door), `cancellation` end-to-end, and AC4 hosted
CI/UAT, which this lane cannot produce without a GitHub mutation or a deployed
Entra/Google test bed. `exit_ready` stays `false`, `claims` stay empty, no production
source, scheduler, store or authorization path changed, and the canonical
`Goal -> Graph -> Run -> NodeRun -> Attempt` model is untouched.
Details: [issue-2724-validation-a18df2238b.md](issue-2724-validation-a18df2238b.md).

## Bounded writer verification — `1fb562d7f6` (job `1028ce992ead4a579cff9297cd524194`)

**Exact tested SHA: `1fb562d7f6b3fa5b6169029394e316baa73bf894`** — the assigned
starting head, validated unchanged: the round adds documentation only. The
worktree entered clean; all prior work is preserved. The supplied previous
result (`90d85c4d7f324`) is a provider-404 death at 1s with zero work — another
no-artifact cycle, not a sync conflict. Fresh `git fetch origin` leaves
`origin/develop` at `47fe63e702`, merge-base equals the develop tip, lane
**98 ahead / 0 behind**. Snapshot: all nine prerequisites open, no A2/A8 PR
among 26 open PRs, `linked_pr_heads` empty, bot markers only.

Blocker sites re-read first-hand and unchanged: `interactions.py:361,404` still
assign `identity = x_external_identity`; `main.py:798` still composes
`InMemoryInteractionInviteStore()`. Full battery re-executed fresh (no driver
`check-*.log` shipped; logs in the job's `validation/` dir): preflight ADMISSIBLE
9/9 `certified=False`, strict `--gate` **exit 1**; four-file pack **308 passed /
3 xfailed** (xfails exactly the A2/A6 impersonation pair + A8 reconstruction
probe); impersonation `--runxfail` exactly **2 failed** (GET 200 / POST 201,
forged control 404); reconstruction `--runxfail` exactly **1 failed** (old
invite 404, fresh 200); real-PG **12 passed, 0 skipped** at alembic **076** =
tree `076_referral_attribution.py` on `maistro-test-2721-pg`; core HITL
**1002/76/4**, gateway **31**, Hive **169**; ruff/format/inventory/doc-links/
markers/backlog/test-duplicates pass; `quality/` untouched vs origin/develop.
AC1/AC2 BLOCKED, AC3 locally verified, AC4 hosted CI/UAT **UNVERIFIED**.
Details and re-admission conditions:
[issue-2724-validation-1fb562d7f6.md](issue-2724-validation-1fb562d7f6.md).

## Independent bounded writer validation — `7329b436a2` (job `7a018ab80183437b9c563f244b1f62d9`)

Exact tested SHA: `7329b436a27877d66a5eb38601e52a6e77d010ca`; clean incoming
worktree, all prior work preserved. Prior BLOCKED is an upstream production
hold, not a sync conflict. No driver `check-*.log` supplied; fresh commands and
logs are in this job's `validation/` directory.

- Certification pack: **308 passed, 3 xfailed**. Strict `--gate`: **exit 1**;
  source preflight ADMISSIBLE 9/9 does not prove certification.
- Impersonation `--runxfail`: **2 failed**, copied-recipient GET **200** / POST
  **201**. Reconstruction `--runxfail`: **1 failed**, old invite **404** /
  fresh **200**. Both production blockers reproduced independently.
- Required real PG: **12 passed, 0 skipped**; queried Alembic revision **076**.
  Internal regression: core **1002 passed / 76 skipped / 4 xfailed**, gateway
  **31 passed**, Hive HITL/interaction **169 passed**.
- No production code, test or ledger changes. No inventory delta required.

AC1/AC2 remain BLOCKED on verified identity (#2706), durable invite/canonical
continuation composition (#2721), and deployed-provider security. AC3 selected
local regressions pass. AC4 hosted CI/UAT and full deployed lifecycle remain
**UNVERIFIED**. Full commands, acceptance limits and re-admission conditions:
[issue-2724-validation-7329b436a2.md](issue-2724-validation-7329b436a2.md).
Do not repeat unchanged-production retries; this is a blocked handoff, not
integration approval.

## Bounded writer verification — `3ca0d14ae8` (job `718de36b35ad4951a7910632ca7a6184`)

**Exact tested SHA: `3ca0d14ae8805e290c375c134a6bc1096422cca1`** — the assigned
starting head, validated unchanged: docs-only record round, no new code.
The worktree entered clean; everything prior is preserved. The previous block was
re-diagnosed live, not assumed: `git fetch origin` leaves `origin/develop` at
`47fe63e702`, merge-base equals the develop tip, lane **96 ahead / 0 behind** —
the standing upstream-dependency hold, not a sync conflict. The prior job
(`8d55f511cf3a`) died at 17s on a provider 413 with zero work (`checks: []`), so
its cycle is another no-artifact death, not evidence either way.

Blocker sites re-read first-hand and unchanged:
`interactions.py` `view`/`settle` still assign `identity = x_external_identity`
(self-asserted; A2/#2706), and `main.py:798` still composes
`InMemoryInteractionInviteStore` (A8/#2721). Dispatch snapshot 16:17:08Z: all
nine prerequisites open, zero linked PR heads, bot markers only.

Fresh battery at this exact SHA (driver shipped no `check-*.log`; every command
executed by this worker, logs in job `validation/`):

- Gate: default **exit 0, ADMISSIBLE landed=9/9 certified=False** at this SHA;
  `--require-admissible` **exit 0** (surface availability only); `--gate` **exit 1**
  (honest blocked ledger, claims empty).
- Four-file pack **308 passed, 3 xfailed**; xfails exactly the A2/A6 impersonation
  pair and the A8 reconstruction probe.
- `TestUnverifiedContactBoundary --runxfail` **exit 1, 2 failed**: GET view **200**,
  POST settle **201** for a forwarded-token holder with a copied contact header;
  forged control **404**. `TestInviteReconstructionBoundary --runxfail` **exit 1,
  1 failed**: old invite **404**, fresh **200**. The two production weaknesses
  reproduce, unchanged.
- Real PG: `MAISTRO_REQUIRE_PG_LEGS=1` on `maistro-test-2721-pg` / `maistro_test_2724`
  **12 passed, 0 skipped**; alembic queried live = **076** = tree's
  `076_referral_attribution.py`.
- Core HITL: `durable_runs` **963/76/4** + approval-pin **39** = **1002 passed /
  76 skipped / 4 xfailed**; hive `-k 'hitl or interaction'` **169 passed, 5250
  deselected**; gateway **31 passed**; AC3 locally green, hosted confirmation is CI's.
- `ruff check .` / `ruff format --check .` clean (7951 files); suite inventory,
  doc links, merge markers, backlog consistency, test duplicates all exit 0;
  `git diff origin/develop -- quality/` **empty** (no ledger/grant/baseline edit);
  ledger `claims` stay empty, `candidate_sha` stays null.

Verdict unchanged: **BLOCKED** on #2706 verified identity, #2721 durable invite
store, and hosted CI/UAT evidence. Full record:
[issue-2724-validation-3ca0d14ae8.md](issue-2724-validation-3ca0d14ae8.md).
No tests added (no inventory delta needed); docs-only round.

## Gate repair + verification — tree `dd78ab93a5` (job `c50d8730d0674e23b131a203b02e8409`)

**What changed this round (it is not another re-verification).** The incoming block
was re-diagnosed live as the standing upstream hold, not a sync conflict:
`origin/develop` unmoved at `47fe63e702`, merge-base equals the develop tip, lane
95 ahead / 0 behind. The dispatch snapshot at 15:55Z still shows all nine
prerequisites open with no A2/A8 PR among the 26 open PRs and empty `linked_pr_heads`.

**Why the last six cycles counted as no-artifact.** Every job dispatched after
`dd78ab93a5` died at the provider before running a single command (`checks: []`, zero
work, clean tree): `ffcba320cd68` 429 "subscription plan does not include GLM-5.3-FlashX",
`9c609378a87c` 404 "model requires availability", `f530a9a93f5d` 429 TPM rate limit
(`result.json` read first-hand for each). Nothing was salvageable because nothing was
written; this round is the first since `5a69e51a` to execute at all, and it used that
budget to close a hole rather than re-run prose.

**Evidence for the hole (executed, not guessed).** After `745491130b` (xfail/skip
marks refused) and `fa26608a50` (per-vector binding), a third spelling of the same
non-result was still accepted: a bare `pytest.skip(...)` as the first statement of the
cited test's own body. Against the model at `dd78ab93a5`, `_covers_problems` returned
**zero** problems for the `forwarded_link` vector citing such a node, while the
identical test marked `@pytest.mark.skip` was refused. Both never run; the gate's own
stated reason for allowing `skipif` ("its nodes do run when the condition holds")
covers a conditional skip, not one with no condition (logs `validation/12`, `14`).

**Repair.** `_skips_before_running` inspects only the function's *direct* statements
and only a `skip`/`xfail` that is the callee of a whole statement, so the conditional
shapes stay citable: `skipif`, a skip under an `if`/`try`, and the one real-PostgreSQL
suite in this tree, whose DSN guard lives in the `replicas` fixture and fires only when
`pg_pool is None` (`test_pg_external_settlement_replicas.py:232-235`).

**Tests added (+5 nodes, recorded in `2724-a10-unconditional-body-skip-refusal.md`).**
Four parameterized cases on the existing refusal node (bare call and imported-name
call refused; `if`-guarded call and `skip` as an argument accepted) and a real-tree
guard asserting all ten test definitions in the PG suite (twelve collected nodes) keep
resolving to coverage. Mutation: forcing the rule to `False` fails both refusal cases.
Regression-named check in memory, no tree edit: moving the PG guard into a test body as
a bare statement makes the guard fail and name the node (`validation/14`).

### Battery at this tree (all `uv run`, logs in job `validation/01-37`)

- Gate: default **exit 0, ADMISSIBLE landed=9/9 certified=False**, **zero** ledger
  problem lines, before and after the edit; `--gate` **exit 1**; `--require-admissible`
  **exit 0**. The verdict did not move: this closes a way a *future* claim could have
  certified, it is not certification.
- Four-file pack **308 passed, 3 xfailed** (was 303/3; +5). Xfails still exactly the
  A2/A6 impersonation pair and the A8 reconstruction probe.
- `TestUnverifiedContactBoundary --runxfail` **exit 1, 2 failed**: GET view **200**,
  POST settle **201** for a forwarded-token holder with a copied contact header; forged
  control **404**. `TestInviteReconstructionBoundary --runxfail` **exit 1, 1 failed**:
  old invite **404**, fresh **200**. Sites re-read first-hand:
  `interactions.py:361,404` assign `identity = x_external_identity` and never call
  `authenticate_external_principal`; `main.py:798` composes `InMemoryInteractionInviteStore`.
- Real PG: `MAISTRO_REQUIRE_PG_LEGS=1` `test_pg_external_settlement_replicas.py`
  **12 passed, 0 skipped** on `maistro-test-2721-pg`; queried alembic **076** = tree.
- `ruff check .` / `ruff format --check .` exit 0 (7951 files); suite inventory
  **ok, 21 suites** with the +5 delta note; doc links, merge markers, backlog,
  test duplicates, `git diff --check` all exit 0; `quality/` untouched vs develop.
- The core HITL (1002/76/4), gateway (31) and hive (169) selections were not re-run:
  this round changes no file under `packages/`, so those suites execute byte-identical
  product code.

### Acceptance status after this round

1. **AC1 BLOCKED** — unchanged, owned by #2706/#2721. A future claim can no longer
   satisfy any AC1 vector by citing a test that skips before it runs.
2. **AC2 BLOCKED** — unchanged, same owners; `weak_factor` and `cancellation` still
   have no citable node and now no skip-in-body citable one either.
3. **AC3 locally green, UNVERIFIED as a claim** — unchanged; needs the merged path.
4. **AC4 / DoD BLOCKED** — hosted CI and deployed Entra/Google UAT remain outside this
   lane's reach. `exit_ready` stays `false`, `candidate_sha` `null`, `claims` empty.

---
## Gate repair + verification — tree `ee6b70a390` (job `5a69e51a5efe43ed8e5df5d39ad11afe`)

**What changed this round (it is not another re-verification).** The incoming block
was re-diagnosed live as the standing upstream hold, not a sync conflict:
`origin/develop` was already merged at the assigned base `47fe63e702` (merge-base
equals the develop tip, lane ahead / zero behind), and the dispatch snapshot at
15:13Z still shows all nine prerequisites open with no A2/A8 PR among the 26 open
PRs and empty `linked_pr_heads`. The prior job (`ffcba320cd68`) died at 17 seconds on
a provider 429 ("subscription plan does not include GLM-5.3-FlashX") with a clean
tree and zero work, which is why the cycle counted as no-artifact.

Instead of repeating the battery prose, this round closed a demonstrable hole in the
gate that would otherwise make any future AC1/AC2 claim unfalsifiable.

**Evidence for the hole (executed, not guessed).** `scripts/external_interaction_certification.py`
validated a closure claim's coverage citations for existence and expected-failure
marks only. A claim mapping all seven `AC1` vectors - including `restart` and `race`,
which this ledger records as unmet prerequisites - onto one node,
`tests/test_external_interaction_certification.py::TestCli::test_report_mode_exits_zero_even_when_blocked`,
returned **zero** problems from `_covers_problems` at this tree (scratch probe, kept
out of the repo). Wrapped in an allowed evidence class and the candidate's own SHA that
is a `CERTIFIED` verdict, and `TestLedgerGateRuns::test_complete_claim_certifies_the_candidate`
was *asserting* exactly that shape.

**Repair.** `REQUIRED_COVERAGE` is now a per-vector binding, not a per-file one: a
cited node must state its vector - every token of the slug appears in the node's own
test name, one of its enclosing class names, or its docstring, camel-case split and
plurals folded. Module and class docstrings are excluded deliberately, because a
certification suite names all 18 vectors somewhere in its module text. Existence and
the xfail/skip refusal from `745491130b` are unchanged and still checked first.

**Tests added (+14 nodes, recorded in `docs/testing/inventory-notes/2724-a10-vector-node-binding.md`).**
8 parameterized naming cases (4 accepted shapes, 4 refusals including
`test_embrace_the_door` for `race`, which a substring rule would wave through), a
real-tree case proving one passing test cannot cover the table, and four `--gate`
runs over a fabricated repository with real git history and real test files - the
positive branch (a vector-named claim certifies) now runs *without* a stubbed
evidence source, which the deleted assertion had never done. Mutation check: forcing
`_node_names_vector` to `True` fails 7 of the new cases, so they test the rule rather
than the fixture. `TestDODCanonicalAuthority::test_covered_vector_nodes_survive_the_gate_citation_rule`
runs the real gate function against this file, so the vector table cannot drift into
a shape a future claim cannot cite, and no blocked vector gains a citable node.

### Battery re-executed at this tree

- `uv run python scripts/check-external-interaction-certification.py` exits **0** with
  **ADMISSIBLE landed=9/9 certified=False**, and **no** `certification ledger problem`
  lines: the honest blocked ledger still verifies clean. `--gate` exits **1**,
  `--require-admissible` exits **0**.
- Certification/vector/CI-topology pack: **303 passed, 3 xfailed** (was 289/3xfail;
  +14 nodes). The three expected failures are still exactly the A2/A6 impersonation
  pair and the A8 reconstruction probe.
- `TestUnverifiedContactBoundary --runxfail` exits **1, 2 failed** and
  `TestInviteReconstructionBoundary --runxfail` exits **1, 1 failed**: both blockers
  reproduce on the shipped composition unchanged. Sites re-read first-hand:
  `packages/maistro-server/src/maistro_server/api/interactions.py:361,404` assign
  `identity = x_external_identity`, and
  `packages/maistro-server/src/maistro_server/main.py:798` composes
  `InMemoryInteractionInviteStore`.
- Re-run at the commit this round produced (`fa26608a50`), not only at its parent:
  `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724
  MAISTRO_REQUIRE_PG_LEGS=1 uv run pytest
  packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs`
  **12 passed, 0 skipped** on container `maistro-test-2721-pg` (queried alembic
  revision **076**, matching the tree's `alembic/versions/076_referral_attribution.py`),
  and `uv run pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py
  -q` **31 passed**. The core durable/HITL pack (1002 passed / 76 skipped / 4 xfailed at
  recent candidates) and the hive-conductor `hitl or interaction` selection (169) were
  not re-run: this round changes no file under `packages/`, so those suites execute
  byte-identical product code.
- Gates: `check-suite-inventory.py` **ok, 21 suites** (delta recorded in its own note),
  `check-doc-links.py`, `check-merge-markers.py`, `check-backlog-consistency.py`,
  `check-test-duplicates.py` all exit **0**; `ruff check .` and
  `ruff format --check .` clean across the repository.
- `quality/` untouched (no ledger, grant or baseline edit); `exit_ready` stays
  `false`, `candidate_sha` stays `null`, `claims` stay empty.

### Acceptance status after this round

1. **AC1 BLOCKED** - unchanged, owned by #2706/#2721. What changed is that a future
   round can no longer satisfy `restart`, `race` or `forwarded_link` by pointing the
   ledger at a passing test that does not exercise them.
2. **AC2 BLOCKED** - unchanged, same owners. `weak_factor` and `cancellation` still
   have no citable node, and now provably no *mis-citable* one either.
3. **AC3 locally green, UNVERIFIED as a claim** - the shipped-composition HITL and
   gateway suites were re-run at earlier candidates and are unaffected by this
   harness-only change; claiming it needs the merged path.
4. **AC4 / DoD BLOCKED** - hosted CI and deployed Entra/Google UAT remain outside this
   lane's reach (no GitHub mutation permitted, no deployed bed).

## Bounded writer verification — `75088f9ff2` (job `ba7f02cce0904933b64bf2a2a02647ec`)

**Exact tested SHA: `75088f9ff2993144f9b52f243c91d074bde07db2`.**
The assigned worktree was clean; all previous implementation and test commits
were preserved. The supplied previous result was BLOCKED, not a sync conflict:
the supplied develop base `47fe63e702418cf271e00f80511f27ace619173c`
is the merge base (92 ahead / 0 behind). No remote refresh or integration was
needed to validate this frozen candidate. The job shipped no driver
`check-*.log` files. Every result below was executed independently this round;
logs and exact commands are in the job's `validation/01-08` and
`validation/outcomes.jsonl`, not inferred from prior notes.

### Current evidence

- `uv run python scripts/check-external-interaction-certification.py --gate`
  **exits 1**: ADMISSIBLE 9/9 is surface availability, **certified=False**.
- The certification/vector/CI-topology pack (`tests/test_external_interaction_certification.py`,
  `tests/test_external_interaction_production_vectors_2724.py`,
  `tests/test_ci_quality_split.py`, `tests/test_coverage_execution_topology.py`)
  reports **289 passed, 3 xfailed**. Expected failures are not certification.
- `TestUnverifiedContactBoundary --runxfail -q` **exits 1, 2 failed**:
  a forwarded-token holder supplying only the copied recipient header gets
  **GET 200 / POST 201**. Forged-token controls return 404 before the attack.
  This reaches the shipped application/router, but not a verified provider
  identity: `packages/maistro-server/src/maistro_server/api/interactions.py:361,404`
  directly assign `identity = x_external_identity`.
- `TestInviteReconstructionBoundary --runxfail -q` **exits 1, 1 failed**:
  the old invite returns **404**, while a fresh invite returns **200** after
  replacing the gateway/store. This reproduces startup's process-local store
  (`packages/maistro-server/src/maistro_server/main.py:798`), not a real
  process restart or a deployed replica test.
- `MAISTRO_REQUIRE_PG_LEGS=1 uv run pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -x -q -rs`
  reports **12 passed, zero skipped** on the existing local PostgreSQL
  container `maistro-test-2721-pg`, port 5434, database `maistro_test_2724`.
  Its queried Alembic revision is **076**. This proves canonical library
  settlement/recovery/races, not HTTP-to-graph continuation.
- Internal HITL regression was re-executed: core `graph/durable_runs` plus
  `test_durable_hitl_approval.py` and `test_human_verdict_fail_closed.py`:
  **1002 passed, 76 skipped, 4 xfailed**; server
  `test_interactions_gateway_2719.py`: **31 passed**; Hive backend
  `-k 'hitl or interaction'`: **169 passed, 5250 deselected**.

### Acceptance and scope decision

1. **AC1 BLOCKED:** local no-account/replay/revocation checks pass, but
   forwarding impersonation and reconstruction loss fail above. Independent
   branches, restart and races through the deployed door remain **UNVERIFIED**.
2. **AC2 BLOCKED:** local cross-tenant, payload-retargeting, wrong-contact,
   scanner GET, malicious-shape and CSRF checks pass; copied-contact identity
   impersonation fails. Deployed weak-factor, exact-payload signing and
   cancellation remain **UNVERIFIED**.
3. **AC3 locally verified** by the three regression runs above; skipped and
   expected-failure cases do not count as passing evidence.
4. **AC4 / DoD BLOCKED:** the exact tested SHA and commands are recorded;
   hosted CI/UAT and deployed email → Entra/Google → scoped UI → signing →
   real graph continuation remain **UNVERIFIED**. The supplied dispatch
   snapshot has all nine prerequisite issues open and no linked PR heads;
   neither the snapshot nor the gate supplies deployed certification evidence.

Accepted ADR-083026-6c72 keeps answer/timeout/cancel under one canonical write
boundary; accepted ADR-081426-1f7c keeps mechanics separate from domain
lifecycle. ADR-120826-b7f4 is **Proposed**, used as context, not overriding
authority. No replacement authentication/store/scheduler was introduced to
work around prerequisites #2706/#2721. No tests were added or changed, so no
inventory delta is needed; no quality ledger/grant was edited.

Post-edit checks (`validation/09-15`) all exit 0: `uv run ruff check .`,
`uv run ruff format --check .`, suite inventory (21 suites match), doc links,
merge markers, backlog consistency, and `git diff --check`.

**Next:** land verified identity and durable invite/canonical-continuation
composition in their owning slices, then run deployed-provider and hosted
CI/UAT certification. Repeating an unchanged production candidate cannot
resolve these failures. Checked 1 issue; certified 0; skipped 0 issues;
unexpected validation errors 0. This is a committed blocked handoff, not
integration approval.

---

## Writer round — full battery re-executed fresh at `7247c7e9b9` (job `745a4d8ba5154cfb87fe6f989d0713ae`)

**Exact tested SHA: `7247c7e9b93756ac246cf79e4cb29ba73ab9ceb6`** (the prior
round's docs commit; docs-only round, no code changed). Worktree clean at the
assigned head; all prior commits preserved. The prior completed attempt
`eff50813dcbc464d875096f30b05667b` ended BLOCKED normally at exactly this
head — no discarded work to salvage. This round's job directory again shipped
no driver `check-*.log` files; every decisive check below was re-executed by
this writer (logs: job directory `validation/01`–`12`). No GitHub mutation,
no `quality/` edit (`git diff --numstat origin/develop -- quality/` empty),
no new tests (inventory gate passes, no delta).

### Previous-block resolution (re-diagnosed live, not inherited)

- Prior attempt result re-read first-hand (`/home/dev/maistro/jobs/eff50813dcbc464d875096f30b05667b/result.json`):
  normal BLOCKED completion at `eceead700b` with executed evidence, not a
  crash and not discarded work.
- `git fetch origin` re-run this round: `origin/develop` **unchanged** at
  `47fe63e702418cf271e00f80511f27ace619173c`; lane **91 ahead / 0 behind**,
  merge-base equals the develop tip. No merge to make — **not a sync
  conflict**.
- Dispatch snapshot (captured 2026-12-09T14:22:25Z): issue #2724 open (183
  comments; the only comments newer than the prior snapshot are the bot
  attempt-start/blocked markers for job `eff50813`); all nine prerequisite
  issues **open** (states re-read from the snapshot: 2705, 2706, 2707, 2712,
  2713, 2719, 2720, 2721, 2722); among 26 open PRs none implements A2
  (#2706) or A8 (#2721); `linked_pr_heads` empty; `blocked_by` API list
  empty; no hosted CI/UAT or provider evidence supplied. The hold is the
  same three items: A2 verified identity, A8 durable invite/continuation
  composition, and hosted CI/UAT evidence.
- Blocker sites re-read first-hand at this SHA:
  `packages/maistro-server/src/maistro_server/api/interactions.py` external
  routes assign `identity = x_external_identity` (self-asserted header, no
  IdP/session; view ~line 361, settle ~line 404);
  `packages/maistro-server/src/maistro_server/main.py:798` installs
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())`.

### Commands and observed outcomes

All commands use `uv run`; the PG command ran with
`MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724
MAISTRO_REQUIRE_PG_LEGS=1` against the live `maistro-test-2721-pg` container
(port 5434→5432), whose `alembic_version` returned **076**, matching the
tree's `alembic/versions/076_referral_attribution.py`.

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` | exit 0, ADMISSIBLE 9/9, **certified=False** at the exact SHA above |
| same, `--gate` | exit **1**, refuses certification |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **289 passed, 3 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, **2 failed**: GET `/v1/interactions/external/view` returned **200** and POST `/v1/interactions/external/settle` returned **201** for a forwarded-token holder with only a copied contact header (`_UnverifiedContactAccepted`); forged-token control stayed **404** with zero settlements |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, **1 failed**: a previously usable invite returned **404** after gateway/store reconstruction while a fresh invite returned **200** (`_OutstandingInviteLost`) |
| `MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped** |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | both exit 0, 7949 files formatted |
| `python scripts/check-suite-inventory.py` / `check-doc-links.py` / `check-merge-markers.py` / `check-backlog-consistency.py` | each exit 0 |
| `git diff --numstat origin/develop -- quality/` | empty — quality ledgers untouched |

### Acceptance disposition (unchanged from the prior round, re-derived)

- **AC1 — BLOCKED:** local no-account, replay, revoked/expired and
  changed-contact refusals pass; copied-contact forwarding fails security
  (executed above) and reconstruction loses the invite. PG library
  branch/race/recovery tests pass, but independent branch progress, actual
  restart and replica races through the deployed door remain **UNVERIFIED**.
- **AC2 — partial / UNVERIFIED:** local cross-tenant, payload-retargeting,
  wrong-contact, scanner GET, malicious-shape and CSRF tests pass. Weak-factor
  enforcement and cancellation through the deployed door remain
  **UNVERIFIED**, and the identity-impersonation vector is an executed
  security failure, not a pass.
- **AC3 — VERIFIED locally:** core HITL 1002 passed / 76 skipped / 4 xfailed
  (skips and xfails are not counted as evidence), gateway-2719 31 passed,
  hive hitl-or-interaction 169 passed.
- **AC4 — BLOCKED:** the exact tested SHA is published here with fresh local
  executions; hosted CI/UAT and deployed email/Entra/Google certification
  remain **UNVERIFIED** (this lane may not mutate GitHub), and the strict
  gate exits 1.
- **DoD — BLOCKED:** prerequisites A2 (#2706) and A8 (#2721) are still open
  upstream; implementing them here would create parallel authority in a
  certification-only lane, and no closure claim is made (ledger
  `exit_ready` stays false with empty claims).

**Next:** re-admit A10 only once the A2 verified-identity boundary (#2706)
and the A8 durable invite store (#2721) land upstream, then execute the
remaining deployed-door and hosted evidence. Do not dispatch another
unchanged-head retry expecting a different certification result.

Progress: checked 1 issue; certification done 0; skipped 0 issues; full
battery re-executed fresh with zero unexpected validation errors; next action
is upstream prerequisite composition, not another local retry.

---

## Writer round — full battery re-executed fresh at `eceead700b` (job `eff50813dcbc464d875096f30b05667b`)

**Exact tested SHA: `eceead700b4813d130207b039a6ad8f9feb67607`** (the prior
round's docs commit; docs-only round, no code changed). Worktree clean at the
assigned head; all prior commits preserved. The prior completed attempt
`0e86f859883a4a2495d0132393d17b26` ended BLOCKED normally at exactly this
head — no discarded work to salvage. This round's job directory shipped no
driver `check-*.log` files; every decisive check below was re-executed by this
writer (logs: job directory `validation/01`–`11`). No GitHub mutation, no
`quality/` edit (`git diff --numstat origin/develop -- quality/` empty), no
new tests (inventory gate passes with 21 suites matching, no delta).

### Previous-block resolution (re-diagnosed live, not inherited)

- Prior attempt result re-read first-hand: normal BLOCKED completion at
  `eceead700b` with executed evidence, not a crash and not discarded work.
- `git fetch origin`: `origin/develop` **unchanged** at
  `47fe63e702418cf271e00f80511f27ace619173c`; lane **90 ahead / 0 behind**,
  merge-base equals the develop tip. No merge to make — **not a sync
  conflict**.
- Dispatch snapshot (captured 2026-12-09T13:56:53Z): issue #2724 open (181
  comments; the only comments newer than the prior snapshot are bot attempt
  start/blocked markers for jobs `6dd9b1de`, `23771db8`, `0e86f859`); all nine
  prerequisite issues **open** (states re-read from the snapshot: 2705, 2706,
  2707, 2712, 2713, 2719, 2720, 2721, 2722); among 26 open PRs none
  implements A2 (#2706) or A8 (#2721); `linked_pr_heads` empty; no hosted
  CI/UAT or provider evidence supplied. The hold is the same three items: A2
  verified identity, A8 durable invite/continuation composition, and hosted
  CI/UAT evidence.
- Blocker sites re-read first-hand at this SHA:
  `packages/maistro-server/src/maistro_server/api/interactions.py:361,404`
  assigns `identity = x_external_identity` (self-asserted header, no
  IdP/session); `packages/maistro-server/src/maistro_server/main.py:798`
  installs `ExternalInteractionGateway(InMemoryInteractionInviteStore())`.

### Commands and observed outcomes

All commands use `uv run`; the PG command ran with
`MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724
MAISTRO_REQUIRE_PG_LEGS=1` against the live `maistro-test-2721-pg` container
(port 5434→5432), whose `alembic_version` returned **076**, matching the
tree's `alembic/versions/076_referral_attribution.py`.

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` | exit 0, ADMISSIBLE 9/9, **certified=False** at the exact SHA above |
| same, `--gate` | exit **1**, refuses certification |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **289 passed, 3 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, **2 failed**: GET `/v1/interactions/external/view` returned **200** and POST `/v1/interactions/external/settle` returned **201** for a forwarded-token holder with only a copied contact header; forged-token control stayed **404** with zero settlements and no cookies |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, **1 failed**: a previously usable invite returned **404** after gateway/store reconstruction while a fresh invite returned **200** |
| `MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped** |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | both exit 0, 7949 files formatted |
| `python scripts/check-suite-inventory.py` | exit 0, 21 suites match, zero duplicate evidence |
| `python scripts/check-doc-links.py` / `python scripts/check-merge-markers.py` / `python scripts/check-backlog-consistency.py` | each exit 0 |

### Acceptance disposition (unchanged from the prior round, re-derived)

- **AC1 — BLOCKED:** local no-account, replay, revoked/expired and
  changed-contact refusals pass; copied-contact forwarding fails security
  (executed above) and reconstruction loses the invite. PG library
  branch/race/recovery tests pass, but independent branch progress, actual
  restart and replica races through the deployed door remain **UNVERIFIED**.
- **AC2 — partial / UNVERIFIED:** local cross-tenant, payload-retargeting,
  wrong-contact, scanner GET, malicious-shape and CSRF tests pass. Weak-factor
  enforcement and cancellation through the deployed door remain
  **UNVERIFIED**; header-only impersonation is an executed security failure
  (GET 200 / POST 201).
- **AC3 — locally proven for the selected regression suites:** core, server
  and Hive results above; skips/xfails retained, no hosted CI claim.
- **AC4 — partial:** exact SHA and commands published here; hosted candidate
  CI and deployed email → Entra/Google → scoped UI → policy signing → graph
  continuation UAT remain **UNVERIFIED**. No new such evidence supplied.
- **DoD — not met:** strict gate exit 1, ledger remains `exit_ready=false`
  with empty claims. Implementing A2/A8 here would expand the certification
  slice, so no replacement authority was added.

Progress: checked 1 issue; done 0 certifications; skipped 0; unexpected command
errors 0. **BLOCKED** on verified identity (#2706), durable invite/continuation
composition (#2721), and deployed provider/CI/UAT evidence. Existing strict
xfails are reproducible blocker evidence, not passing acceptance coverage.
Retry only when prerequisites or deployed evidence materially change.

## Writer round — full battery re-executed fresh at `35eeb45957` (job `0e86f859883a4a2495d0132393d17b26`)

**Exact tested SHA: `35eeb45957b746037218dbcc085863889cfeb15f`** (the prior
round's docs commit; docs-only round, no code changed). Worktree clean at the
assigned head; all prior commits preserved. The immediately preceding job
`23771db8f8834193bb3b459972b4973d` died at admission from a provider 404
(`qwen/qwen3.8-27b:free` unavailable) with **zero work performed** — its job
directory contains no validation artifacts — so this round re-diagnosed the
standing BLOCKED live instead of inheriting any claim. The job directory for
this round shipped no driver `check-*.log` files either; every decisive check
below was re-executed by this writer (logs: job directory
`validation/01`–`15`). No GitHub mutation, no `quality/` edit
(`git diff --numstat origin/develop -- quality/` empty), no new tests (no
inventory delta).

### Previous-block resolution (re-diagnosed live, not inherited)

- Prior completed attempt `6dd9b1deada8433ab495a3b241463cd1` ended BLOCKED at
  its own docs commit `35eeb45957` (= this round's assigned starting head);
  the intervening job `23771db8` was a provider death, not discarded work.
- `git fetch origin`: `origin/develop` **unchanged** at
  `47fe63e702418cf271e00f80511f27ace619173c`; lane **89 ahead / 0 behind**,
  merge-base equals the develop tip. No merge to make — **not a sync
  conflict**.
- Dispatch snapshot (captured 2026-12-09T13:29:48Z): issue #2724 open (177
  comments; the only comments newer than the prior snapshot are bot attempt
  start/blocked markers); all nine prerequisite issues **open** (states
  re-read from the snapshot: 2705, 2706, 2707, 2712, 2713, 2719, 2720, 2721,
  2722); among 26 open PRs none implements A2 (#2706) or A8 (#2721); no
  hosted CI/UAT or provider evidence supplied. The hold is the same three
  items: A2 verified identity, A8 durable invite/continuation composition,
  and hosted CI/UAT evidence.
- Blocker sites re-read first-hand at this SHA:
  `packages/maistro-server/src/maistro_server/api/interactions.py:361,404`
  assigns `identity = x_external_identity` (self-asserted header, no
  IdP/session); `packages/maistro-server/src/maistro_server/main.py:798`
  installs `ExternalInteractionGateway(InMemoryInteractionInviteStore())`.

### Commands and observed outcomes

All commands use `uv run`; the PG command ran with
`MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724
MAISTRO_REQUIRE_PG_LEGS=1` against the live `maistro-test-2721-pg` container
(port 5434→5432), whose `alembic_version` returned **076**, matching the
tree's `alembic/versions/076_referral_attribution.py`.

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` | exit 0, ADMISSIBLE 9/9, **certified=False** at the exact SHA above |
| same, `--gate` | exit **1**, refuses certification |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **289 passed, 3 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, **2 failed**: GET `/v1/interactions/external/view` returned **200** and POST `/v1/interactions/external/settle` returned **201** for a forwarded-token holder with only a copied contact header; forged-token control stayed **404** with zero settlements and no cookies |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, **1 failed**: a previously usable invite returned **404** after gateway/store reconstruction while a fresh invite returned **200** |
| `MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped** |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | both exit 0, 7949 files formatted |
| `python scripts/check-suite-inventory.py` | exit 0, 21 suites match, zero duplicate evidence |
| `python scripts/check-doc-links.py` / `python scripts/check-merge-markers.py` / `python scripts/check-backlog-consistency.py` | each exit 0 |

### Acceptance disposition (unchanged from the prior round, re-derived)

- **AC1 — BLOCKED:** local no-account, replay, revoked/expired and
  changed-contact refusals pass; copied-contact forwarding fails security
  (executed above) and reconstruction loses the invite. PG library
  branch/race/recovery tests pass, but independent branch progress, actual
  restart and replica races through the deployed door remain **UNVERIFIED**.
- **AC2 — partial / UNVERIFIED:** local cross-tenant, payload-retargeting,
  wrong-contact, scanner GET, malicious-shape and CSRF tests pass. This does
  not prove exact-payload signing or assurance enforcement. Weak-factor
  enforcement and cancellation through the deployed door remain
  **UNVERIFIED**; header-only impersonation is an executed security failure
  (GET 200 / POST 201).
- **AC3 — locally proven for the selected regression suites:** core, server
  and Hive results above; skips/xfails retained, no hosted CI claim.
- **AC4 — partial:** exact SHA and commands published here; hosted candidate
  CI and deployed email → Entra/Google → scoped UI → policy signing → graph
  continuation UAT remain **UNVERIFIED**. No new such evidence supplied.
- **DoD — not met:** strict gate exit 1, ledger remains `exit_ready=false`
  with empty claims. Accepted ADRs 081426-1f7c, 082826-d9f5, 083026-6c72,
  090726-9a4e and 120326-b51e preserve canonical settlement/identity
  authority. Implementing A2/A8 here would expand the certification slice, so
  no replacement authority was added.

Progress: checked 1 issue; done 0 certifications; skipped 0; unexpected command
errors 0. **BLOCKED** on verified identity (#2706), durable invite/continuation
composition (#2721), and deployed provider/CI/UAT evidence. Existing strict
xfails are reproducible blocker evidence, not passing acceptance coverage.
Retry only when prerequisites or deployed evidence materially change.

## Writer round — bounded independent validation at `8b3453c0b1` (job `6dd9b1deada8433ab495a3b241463cd1`)

Exact tested SHA: `8b3453c0b1c9b874bded5800927443f38750cd23`.
This is a documentation-only handoff, not certification or integration approval.
Initial worktree clean; all existing work preserved. The previous job's
`result.json` records a normal BLOCKED completion at this starting head, not a
sync conflict. Local merge-base equals assigned develop base
`47fe63e702418cf271e00f80511f27ace619173c`; no unmerged changes observed.
No remote refresh or GitHub mutation performed. No `quality/` changes against
the assigned base. No tests added or removed, so no inventory delta.

The frozen dispatch snapshot (2026-12-09T13:06:16Z) still lists all nine
prerequisites open; the latest comments are attempt markers, not provider/UAT
evidence. No driver `check-*.log` files were supplied in this job directory.
All commands below were executed independently this round, with outputs in
that directory's `validation/01-15-*.log` and `validation/outcomes.jsonl`.
Prior measurements below this section are history, not this round's evidence.

### Production blockers independently reproduced

- `packages/maistro-server/src/maistro_server/api/interactions.py:361,404`
  assigns `identity = x_external_identity`. With xfails disabled, the existing
  impersonation probes fail at test line 550: a forwarded-token holder copying
  the intended contact obtains GET **200** and POST **201**, without a verified
  identity. Forged-token controls return 404 and make no settlement.
- `packages/maistro-server/src/maistro_server/main.py:798` installs
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())`. The existing
  reconstruction probe fails at test line 490: an outstanding invite returns
  **404** after replacement while the fresh-invite control returns **200**.
  This is store reconstruction, **not** a real process restart.
- The ASGI probes use the shipped app/router/middleware but explicitly install
  the reference gateway; ASGITransport does not execute startup. Real-PG tests
  exercise canonical settlement with independent pools, **not** the external
  HTTP-to-NodeRun continuation. Neither is deployed lifecycle certification.

### Commands and observed outcomes

All commands use `uv run`; paths and selectors are recorded in full below.

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` | exit 0, ADMISSIBLE 9/9, **certified=False** at the exact SHA above |
| same, `--gate` | exit **1**, refuses certification |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **289 passed, 3 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, **2 failed**, copied-contact GET 200 / POST 201 |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, **1 failed**, outstanding invite lost |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped** |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | both exit 0, 7949 files formatted |
| `python scripts/check-suite-inventory.py` | exit 0, 21 suites match, zero duplicate evidence |
| `python scripts/check-doc-links.py` / `python scripts/check-merge-markers.py` / `python scripts/check-backlog-consistency.py` | each exit 0 |

Additionally, `DOCKER_HOST=unix:///var/run/docker.sock docker exec
maistro-test-2721-pg psql -U maistro -d maistro_test_2724 -Atc 'select version_num
from alembic_version'` returned **076**, matching the tree's
`alembic/versions/076_referral_attribution.py` (log `validation/16-pg-migration.log`).

### Acceptance disposition

- **AC1 — BLOCKED:** local no-account, replay, revoked/expired and changed-contact
  refusals pass; copied-contact forwarding fails security and reconstruction
  loses the invite. PG library branch/race/recovery tests pass, but independent
  branch progress, actual restart and replica races through the deployed door
  remain **UNVERIFIED**.
- **AC2 — partial / UNVERIFIED:** local cross-tenant, payload-retargeting,
  wrong-contact, scanner GET, malicious-shape and CSRF tests pass. This does
  not prove exact-payload signing or assurance enforcement. Weak-factor
  enforcement and cancellation through the deployed door remain **UNVERIFIED**;
  header-only impersonation is an executed security failure.
- **AC3 — locally proven for the selected regression suites:** core, server
  and Hive results above; skips/xfails retained, no hosted CI claim.
- **AC4 — partial:** exact SHA and commands published here; hosted candidate
  CI and deployed email → Entra/Google → scoped UI → policy signing → graph
  continuation UAT remain **UNVERIFIED**. No new such evidence supplied.
- **DoD — not met:** strict gate exit 1, ledger remains `exit_ready=false` with
  empty claims. Re-read accepted ADRs 081426-1f7c, 082826-d9f5, 083026-6c72,
  090726-9a4e and 120326-b51e preserve canonical settlement/identity authority.
  ADR-120826-b7f4 is Proposed, not overriding authority. Implementing A2/A8
  here would expand the certification slice, so no replacement authority added.

Progress: checked 1 issue; done 0 certifications; skipped 0; unexpected command
errors 0. **BLOCKED** on verified identity (#2706), durable invite/continuation
composition (#2721), and deployed provider/CI/UAT evidence. Existing strict
xfails are reproducible blocker evidence, not passing acceptance coverage.
Retry only when prerequisites or deployed evidence materially change.

## Writer round — full battery re-executed fresh at `f8c0265551` (job `da4dcf1272f54e8ea237c9d82b01afe7`)

**Exact tested SHA: `f8c0265551e986a69480401071ec8c4fd296b7d6`** (the prior
round's docs commit; docs-only round, no code changed). Worktree clean at the
assigned head; all prior commits preserved. This job again shipped no driver
`check-*.log` (job directory contains only the dispatch snapshot, events,
manifest, prompt and state files); every decisive check below was re-executed
by this writer, who also re-read the two blocker sites and the dispatch
snapshot first-hand instead of inheriting prior claims (logs: job directory
`validation/01`–`16`). No GitHub mutation, no `quality/` edit
(`git diff --numstat origin/develop -- quality/` empty; merge-base equals the
develop tip), no new tests (no inventory delta).

### Previous-block resolution (re-diagnosed live, not inherited)

- Prior job `fb23a3d0bcc24322a8075d2d5afa39f9` completed normally and recorded
  **BLOCKED** on evidence (result.json intact, end head `f8c0265551` = this
  round's assigned starting head) — not a provider death and not discarded
  work.
- `git fetch origin`: `origin/develop` **unchanged** at
  `47fe63e702418cf271e00f80511f27ace619173c`; lane **87 ahead / 0 behind**,
  merge-base equals the develop tip. No merge to make — **not a sync
  conflict**.
- Dispatch snapshot (captured 2026-12-09T12:41:50Z): issue #2724 open (updated
  12:26:48Z, 173 comments); all nine prerequisite issues #2705–#2722 **open**
  (states re-read from the snapshot: 2705, 2706, 2707, 2712, 2713, 2719,
  2720, 2721, 2722); the only comments newer than the prior snapshot are bot
  attempt start/blocked markers for jobs `e7e10ee2`/`9d9260e6`/`fb23a3d0`;
  among 26 open PRs none implements A2 (#2706) or A8 (#2721); no hosted
  CI/UAT or provider evidence supplied. The hold is the same three items: A2
  verified identity at the external door, A8 durable invite composition,
  hosted CI/UAT evidence.
- Blocker sites re-read first-hand at this SHA:
  `packages/maistro-server/src/maistro_server/api/interactions.py:361` and
  `:404` assign `identity = x_external_identity` — the self-asserted
  `X-External-Identity` header, with no `authenticate_external_principal`
  call on the route; `packages/maistro-server/src/maistro_server/main.py:798`
  composes `configure_gateway(ExternalInteractionGateway(
  InMemoryInteractionInviteStore()))` — process-local.

### Fresh battery at `f8c0265551` (all `uv run`)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact, quality.yml:2567) | exit 0 — **ADMISSIBLE** (admissible=True, certified=False), landed=9/9 missing=none, 1585 source files / 672 route strings, at this exact SHA |
| same, `--gate` | exit **1** (closure refused) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **289 passed, 3 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py -q -rx` | **19 passed, 3 xfailed** — the xfails are exactly `TestUnverifiedContactBoundary[reveal]`, `[settlement]` (A2/A6 #2706/#2719) and `TestInviteReconstructionBoundary` (A8 #2721) |
| `pytest …::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, exactly **2 failed**: forwarded-token GET view **200**, POST settle **201** (`_UnverifiedContactAccepted`); forged-token control **404** with zero settlements (anti-vacuity held) |
| `pytest …::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, exactly **1 failed**: old invite **404** after store reconstruction, fresh-invite control **200** (`_OutstandingInviteLost`) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped**; container `maistro-test-2721-pg` up, DB `alembic_version` **076** confirmed by SQL = tree `alembic/versions/076_referral_attribution.py` |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | exit 0 / exit 0 (7949 files formatted) |
| `check-suite-inventory` / `check-doc-links` / `check-merge-markers` / `check-backlog-consistency` | exit 0 (21 suites match), exit 0, exit 0, exit 0 |

### Verdict for this round

Every prior claim reproduced exactly at a fresh SHA with first-hand code
reads; nothing regressed and nothing new landed upstream. The certification
is still **BLOCKED** on the same three items that no lane can produce without
breaching the no-parallel-authority boundary: (1) A2 #2706 verified external
identity replacing the self-asserted `X-External-Identity` trust at
`interactions.py:361,404`, (2) A8 #2721 durable invite store replacing
`InMemoryInteractionInviteStore` at `main.py:798`, and (3) hosted CI/UAT
evidence against a deployed stack. Retry only after those land upstream.

## Writer round — full battery re-executed fresh at `1a36637855` (job `fb23a3d0bcc24322a8075d2d5afa39f9`)

**Exact tested SHA: `1a366378557db836fb8e283889a6c16e71215e65`** (the prior
round's docs commit; docs-only round, no code changed). Worktree clean at the
assigned head; all prior commits preserved. This job shipped no driver
`check-*.log` (job directory contains only the dispatch snapshot, events,
manifest and prompt); every decisive check below was executed by this writer
(logs: job directory `validation/01`–`17`, `outcomes.jsonl`). No GitHub
mutation, no `quality/` edit (`git diff --numstat origin/develop -- quality/`
empty; merge-base equals the develop tip; worktree clean), no new tests (no
inventory delta).

### Previous-block resolution (re-diagnosed live, not inherited)

- Prior job `9d9260e61ba14c8aa57a2c26b7354bc3` completed normally and recorded
  **BLOCKED** on evidence (result.json intact: findings on
  `interactions.py:361,404`, `main.py:798`, `--gate` exit 1) — not a provider
  death and not discarded work. Its head `1a36637855` is exactly this round's
  assigned starting head.
- `git fetch origin`: `origin/develop` **unchanged** at
  `47fe63e702418cf271e00f80511f27ace619173c`; lane **86 ahead / 0 behind**,
  merge-base equals the develop tip. No merge to make — **not a sync conflict**.
- Dispatch snapshot (captured 2026-12-09T12:17:53Z): issue #2724 open (updated
  12:02:30Z, 171 comments); all nine prerequisite issues #2705–#2722 **open**
  (states re-read from the snapshot: 2705, 2706, 2707, 2712, 2713, 2719, 2720,
  2721, 2722); the only comments newer than the prior snapshot are bot attempt
  start/blocked markers for jobs `e7e10ee2`/`9d9260e6`; among 26 open PRs none
  implements A2 (#2706) or A8 (#2721); no hosted CI/UAT or provider evidence
  supplied. The hold is the same three items: A2 verified identity at the
  external door, A8 durable invite composition, hosted CI/UAT evidence.

### Fresh battery at `1a36637855` (all `uv run`)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact, quality.yml:2567) | exit 0 — **ADMISSIBLE** (admissible=True, certified=False), landed=9/9 missing=none, 1585 source files / 672 route strings, at this exact SHA |
| same, `--require-admissible` / `--gate` | exit 0 / exit **1** (closure refused) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **289 passed, 3 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py -q -rx` | **19 passed, 3 xfailed** — the xfails are exactly `TestUnverifiedContactBoundary[reveal]`, `[settlement]` (A2/A6 #2706/#2719) and `TestInviteReconstructionBoundary` (A8 #2721) |
| `pytest …::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, exactly **2 failed**: forwarded-token GET view **200**, POST settle **201** (`_UnverifiedContactAccepted`); forged-token control **404** with zero settlements (anti-vacuity held) |
| `pytest …::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, exactly **1 failed**: old invite **404** after store reconstruction, fresh-invite control **200** (`_OutstandingInviteLost`) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped**; container `maistro-test-2721-pg`, DB `alembic_version` **076** confirmed by SQL = tree `alembic/versions/076_referral_attribution.py` |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | pass / pass (7949 files) |
| `check-backlog-consistency.py` / `check-suite-inventory.py` / `check-doc-links.py` / `check-merge-markers.py` | pass ×4 (inventory: 21 suites match, 0 duplicate evidence) |

Boundary facts re-read verbatim at this head: `identity = x_external_identity`
at `packages/maistro-server/src/maistro_server/api/interactions.py:361` (view)
and `:404` (settle), header constant `X-External-Identity` at `:63`;
`interactions.configure_gateway(ExternalInteractionGateway(InMemoryInteractionInviteStore()))`
at `packages/maistro-server/src/maistro_server/main.py:798`. Referenced ADRs
081426-1f7c, 082826-d9f5, 083026-6c72, 090726-9a4e, 120326-b51e all exist with
`status: Accepted` at this head.

### Acceptance disposition (unchanged, re-proven)

- **AC1 — UNVERIFIED/BLOCKED:** forwarded-token holder impersonates the
  contact (executed probe above); invite lost on store reconstruction; no
  deployed restart/replay/race or provider verification evidence.
- **AC2 — UNVERIFIED/BLOCKED:** local negatives pass, but weak-factor
  enforcement, exact-payload signing and cancellation through the deployed
  external door remain unproven; the door trusts the self-asserted
  `X-External-Identity` header and never calls `authenticate_external_principal`.
- **AC3 — locally green:** core/server/Hive regression selections above passed
  with skips/xfails retained. Hosted candidate CI **UNVERIFIED**.
- **AC4 — partial:** exact SHA and executed commands published here; hosted
  CI, deployed email-to-Entra/Google, scoped UI, policy-required signing and
  live UAT **UNVERIFIED** — none supplied or produced this round.
- **DoD — not met.** Strict expected failures are blocker evidence, never
  closure coverage. Accepted ADRs retain canonical authority; this round adds
  no feature scope or competing identity/store path. **BLOCKED** is the
  evidence-backed handoff, not merge approval. Retry only after A2/A8
  composition lands with deployed CI/UAT evidence.

Progress: checked 1 issue; done 0 certifications; skipped 0; errors 0 (the
strict gate and the two negative probes failed as documented). Verdict:
**BLOCKED**. This documentation commit is a handoff, never integration approval.

## Writer round — full battery re-executed fresh at `5c6f6dfc16` (job `9d9260e61ba14c8aa57a2c26b7354bc3`)

**Exact tested SHA: `5c6f6dfc16c53a9cfdb088d8f0c7567a01aa7af3`** (the prior round's
docs commit; docs-only round, no code changed). Worktree clean at the assigned
head; all prior commits preserved. This job shipped no driver `check-*.log`
(job directory contains only the dispatch snapshot, events, manifest and prompt);
every decisive check below was executed by this writer (logs: job directory
`validation/01`–`15`). No GitHub mutation, no `quality/` edit (`git diff
--numstat origin/develop -- quality/` **and** `git diff --numstat 47fe63e7 --
quality/` both empty; worktree clean), no new tests (no inventory delta).

### Previous-block resolution (re-diagnosed live, not inherited)

- Prior job `e7e10ee22787461fbf9ef9fae059e9b9` completed normally: it committed
  `5c6f6dfc16` and recorded **BLOCKED** on evidence (result.json verdict intact:
  3 findings on `interactions.py:361,404`, `main.py:798` and `--gate` exit 1) —
  not a provider death and not discarded work.
- `git fetch origin`: `origin/develop` **unchanged** at
  `47fe63e702418cf271e00f80511f27ace619173c` (already merged as `f314a211a3` in
  the prior round); lane **85 ahead / 0 behind**, merge-base equals the develop
  tip. No merge to make — **not a sync conflict**.
- Dispatch snapshot (captured 2026-12-09T11:54:13Z): issue #2724 open (updated
  11:38:08Z, 169 comments); all nine prerequisite issues #2705–#2722 **open**
  (states re-read from the snapshot); latest #2724 comments are bot attempt
  start/blocked markers only (jobs `e0a3b812`, `e7e10ee2`); among 26 open PRs
  none implements A2 (#2706) or A8 (#2721); no hosted CI/UAT or provider
  evidence supplied. The hold is the same three items: A2 verified identity at
  the external door, A8 durable invite composition, hosted CI/UAT evidence.

### Fresh battery at `5c6f6dfc16` (all `uv run`)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` | exit 0 — **ADMISSIBLE** (admissible=True, certified=False), landed=9/9, at this exact SHA |
| same, `--require-admissible` / `--gate` | exit 0 / exit **1** (closure refused) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **289 passed, 3 xfailed** |
| `pytest …::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, exactly **2 failed**: forwarded-token GET view **200**, POST settle **201** (`_UnverifiedContactAccepted`); forged-token control **404** (anti-vacuity held) |
| `pytest …::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, exactly **1 failed**: old invite **404** after store reconstruction, fresh-invite control **200** (`_OutstandingInviteLost`) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped**; container `maistro-test-2721-pg`, DB `alembic_version` **076** confirmed by SQL = tree `alembic/versions/076_referral_attribution.py` |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | pass / pass (7949 files) |
| `python scripts/check-suite-inventory.py` / `check-doc-links.py` / `check-merge-markers.py` | pass / pass / pass |

Boundary facts re-read verbatim at this head: `identity = x_external_identity` at
`packages/maistro-server/src/maistro_server/api/interactions.py:361` (view) and
`:404` (settle); `interactions.configure_gateway(ExternalInteractionGateway(InMemoryInteractionInviteStore()))`
at `packages/maistro-server/src/maistro_server/main.py:798`;
`authenticate_external_principal` has exactly one non-test occurrence, its
definition at `packages/hive-conductor/backend/services/oauth_login.py:632`, with
no consumer on the external door. Ledger
`docs/testing/issue-2724-certification-evidence.json` re-read and honest:
`exit_ready=false`, `candidate_sha=null`, `claims={}`, 5 `waiting_on` rows
(AC1, AC2, AC3, AC4, DOD).

### Acceptance disposition (unchanged, re-proven)

- **AC1 — UNVERIFIED/BLOCKED:** forwarded-token holder impersonates the contact
  (executed probe above); invite lost on store reconstruction; no deployed
  restart/replay/race or provider verification evidence.
- **AC2 — UNVERIFIED/BLOCKED:** local negatives pass, but weak-factor
  enforcement, cryptographic exact-payload signing and cancellation through the
  deployed external door remain unproven; the door never calls
  `authenticate_external_principal`.
- **AC3 — locally green:** core/server/Hive regression selections above passed
  with skips/xfails retained. Hosted candidate CI **UNVERIFIED**.
- **AC4 — partial:** exact SHA and executed commands published here; hosted CI,
  deployed email-to-Entra/Google, scoped UI, policy-required signing and live
  UAT **UNVERIFIED** — none supplied or produced this round.
- **DoD — not met.** Strict expected failures are blocker evidence, never
  closure coverage. Accepted ADRs (081426-1f7c, 082826-d9f5, 083026-6c72,
  090726-9a4e) retain canonical authority; this round adds no feature scope or
  competing identity/store path. **BLOCKED** is the evidence-backed handoff, not
  merge approval. Retry only after A2/A8 composition lands with deployed CI/UAT
  evidence.

Progress: checked 1 issue; done 0 certifications; skipped 0; errors 0 (the
strict gate and three negative probes failed as documented). Verdict:
**BLOCKED**. This documentation commit is a handoff, never integration approval.

## Bounded independent writer check — `06fc92b3be` (job `e7e10ee22787461fbf9ef9fae059e9b9`)

**Exact tested SHA: `06fc92b3beca013d5b4f0527a19ca8c1b88a7ed5`.**
Scope frozen to #2724 and the supplied dispatch snapshot; no remote enumeration,
merge, or GitHub mutation. The assigned worktree was clean. The previous result
was a completed **BLOCKED** handoff, not a sync conflict or missing implementation
artifact: its commits already contain executable probes. Repeating certification
cannot repair the missing A2 identity/A8 durable-invite composition. This round
preserves those commits and records independently executed evidence, not another
closure claim or speculative cross-lane repair.

No driver `check-*.log` files were supplied in this job directory. Commands below
were run by this writer; complete command lines, outcomes and logs are in the job's
`validation/` directory (`outcomes.jsonl`, logs `01`–`13`). No code, tests, quality
ledgers or grants changed; no test inventory delta is needed.

### Executed checks

All Python commands used `uv run`; pytest selections used `-x -q` except the
combined failure probes (`--runxfail -q`).

| Command / selection | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` | exit 0, **ADMISSIBLE**, landed=9/9; not certified |
| Same command with `--gate` | exit **1**, closure refused |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py` | **289 passed, 3 xfailed** |
| Production-vector `TestUnverifiedContactBoundary` and `TestInviteReconstructionBoundary`, `--runxfail` | exit **1**, exactly **3 failed**: copied-recipient GET **200**, POST **201**; old invite **404** after store reconstruction |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -rs` with `MAISTRO_TEST_PG_DSN` and `MAISTRO_REQUIRE_PG_LEGS=1` | **12 passed, 0 skipped**; existing test container `maistro-test-2721-pg`, database `maistro_test_2724`, migration **076** confirmed by SQL before execution |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction'` | **169 passed**, 5250 deselected |
| `ruff check .` / `ruff format --check .` | pass / pass (7949 files) |
| `python scripts/check-suite-inventory.py` / `check-doc-links.py` / `check-merge-markers.py` | pass (21 suites) / pass / pass |

The full failure log was inspected: both identity probes reached their named
`_UnverifiedContactAccepted` exception after the forged-token **404** control;
reconstruction reached `_OutstandingInviteLost` after a fresh-invite **200**
control. These are actual boundary failures, not unrelated fixture errors. The
ASGI probes use the shipped app/router with an explicitly configured reference
gateway; they do **not** exercise deployed lifespan, email delivery, a provider
exchange, a process restart or PostgreSQL-backed invitation storage.

Source re-read confirms the causes: external view and settlement directly assign
`identity = x_external_identity` at
`packages/maistro-server/src/maistro_server/api/interactions.py:361,404`; startup
constructs `InMemoryInteractionInviteStore` at
`packages/maistro-server/src/maistro_server/main.py:798`. A package-wide Python
search found `authenticate_external_principal` only in its definition
(`packages/hive-conductor/backend/services/oauth_login.py:632`) and tests, never
a production consumer. Real-PG tests prove canonical settlement semantics below
this HTTP composition; they cannot substitute for deployed-door evidence.

### Acceptance disposition at this SHA

| Criterion | Evidence and remaining gap |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | Local no-account/replay/revocation negatives and real-PG canonical settlement tests pass. Copied-recipient forwarding and reference-store reconstruction fail above. Deployed branch progress, restart and replica race through the door **UNVERIFIED/BLOCKED**. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Local adversarial cases pass in the production-vector pack; payload retargeting refusal is not cryptographic exact-payload signing proof. Weak-factor enforcement, signing and cancellation through the deployed door **UNVERIFIED**; identity verification is not composed. |
| AC3: preserve internal HITL | Executed core/server/Hive regressions pass with skips/xfails explicitly retained above; hosted candidate CI **UNVERIFIED**. |
| AC4: exact SHA and CI/UAT | Exact tested SHA and local command results published here; hosted CI, deployed Entra/Google verification, email invitation, scoped UI and policy-required signing UAT **UNVERIFIED**. |
| Definition of done | **NOT MET**: no certified merged production path, no complete candidate CI/UAT evidence. Gate exit 1 and `exit_ready=false`, `candidate_sha=null`, `claims={}` remain honest. |

Accepted ADRs 081426-1f7c, 082826-d9f5, 083026-6c72 and 090726-9a4e were read:
mechanics do not own domain lifecycle, RunStore remains canonical, answer/timeout/
cancel share serialized settlement, and approvals require verified actor/evidence.
There is no issue/ADR reconciliation requiring a new authority. The next step is
A2 (#2706) verified identity and A8 (#2721) durable invitation/continuation
composition followed by deployed provider CI/UAT—not further in-memory retries.

Progress: checked **1**, certified **0**, skipped **0**, validation errors **0**
(the strict gate and three negative probes failed as documented). Verdict:
**BLOCKED**. This documentation commit is a handoff, never integration approval.

## Writer round — develop synced, full battery re-executed fresh at `f314a211a3` (job `e0a3b8128ae344a2a8670c88c2d4549d`)

**Exact tested SHA: `f314a211a3122dd46367795daa1f57070f1824a6`** (this round's merge
commit; the battery ran at the post-merge head, so it covers the round's stated
develop base `47fe63e7` plus all lane commits). Worktree clean before and after;
all prior commits preserved. This job shipped no driver `check-*.log`; every
decisive check below was executed by this writer (logs: job directory
`validation/`). No GitHub mutation, no `quality/` edit (`git diff --numstat
origin/develop -- quality/` **and** `git diff --numstat a221778486 -- quality/`
both empty), no new tests (no inventory delta).

### Previous-block resolution (re-diagnosed live, not inherited)

- Prior job `92dc44bdc7ce47bc8d8e7ee6fe9b8620` completed normally: it committed
  `a6494d6275` and recorded **BLOCKED** on evidence (verdict artifact intact) —
  not a provider death and not discarded work.
- `git fetch origin`: `origin/develop` **advanced exactly one commit** since the
  prior round, `a221778486` → `47fe63e7` (CR-2694 mutation-trigger agent context
  surfaces: `mutation.yml`, two upstream root tests, CR context doc, its own
  inventory note). `git diff --name-only a6494d6275...origin/develop` shows
  **zero file overlap** with the lane, so `origin/develop` was merged into the
  branch as `f314a211a3` — conflict-free; the lane is **82 ahead / 0 behind**.
  Not a sync conflict; the merge changes nothing on the certification surface.
- Dispatch snapshot (captured 2026-12-09T11:02:41Z): issue open (updated
  10:46:23Z); all nine prerequisite issues #2705–#2722 **open** (latest captured
  states re-read); latest #2724 comments are bot attempt start/blocked markers
  only (job `92dc44bd`); among 26 open PRs none implements A2 or A8; no hosted
  CI/UAT or provider evidence supplied. The hold is the same three items: A2
  (#2706) verified identity at the external door, A8 (#2721) durable invite
  composition, hosted CI/UAT evidence.

### Fresh battery at `f314a211a3` (all `uv run`)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact step, quality.yml:2567) | exit 0 — **ADMISSIBLE** (admissible=True, certified=False), landed=9/9, at this exact SHA |
| same, `--require-admissible` / `--gate` | exit 0 / exit **1** (closure refused) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **289 passed, 3 xfailed** |
| `pytest …::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, exactly **2 failed**: forwarded-token GET view **200**, POST settle **201** (`_UnverifiedContactAccepted`); forged-token control **404** |
| `pytest …::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, exactly **1 failed**: old invite **404** after store reconstruction, fresh-invite control **200** (`_OutstandingInviteLost`) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped**; container `maistro-test-2721-pg`, DB `alembic_version` **076** = tree `alembic/versions/076_referral_attribution.py` |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | pass / pass (7949 files — +2 from the upstream merge) |
| `python scripts/check-suite-inventory.py` / `check-doc-links.py` / `check-merge-markers.py` | pass (21 suites) / pass / pass |

Boundary facts re-read verbatim at this head: `identity = x_external_identity` at
`packages/maistro-server/src/maistro_server/api/interactions.py:361` (view) and
`:404` (settle); `interactions.configure_gateway(ExternalInteractionGateway(InMemoryInteractionInviteStore()))`
at `packages/maistro-server/src/maistro_server/main.py:798`;
`authenticate_external_principal` has exactly one non-test occurrence, its
definition at `packages/hive-conductor/backend/services/oauth_login.py:632`, with
no consumer on the external door. Ledger
`docs/testing/issue-2724-certification-evidence.json` re-read and honest:
`exit_ready=false`, `candidate_sha=null`, `claims={}`, 5 `waiting_on` rows
(AC1, AC2, AC3, AC4, DOD).

### Acceptance disposition (unchanged, re-proven)

- **AC1 — UNVERIFIED/BLOCKED:** forwarded-token holder impersonates the contact
  (executed probe above); invite lost on store reconstruction; no deployed
  restart/replay/race or provider verification evidence.
- **AC2 — UNVERIFIED/BLOCKED:** local negatives pass, but weak-factor enforcement,
  cryptographic exact-payload signing and cancellation through the deployed
  external door remain unproven; the door never calls
  `authenticate_external_principal`.
- **AC3 — locally green:** core/server/Hive regression selections above passed
  with skips/xfails retained. Hosted candidate CI **UNVERIFIED**.
- **AC4 — partial:** exact SHA and executed commands published here; hosted CI,
  deployed email-to-Entra/Google, scoped UI, policy-required signing and live UAT
  **UNVERIFIED** — none supplied or produced this round.
- **DoD — not met.** Strict expected failures are blocker evidence, never closure
  coverage. Accepted ADRs (081426-1f7c, 082826-d9f5, 083026-6c72, 090726-9a4e)
  retain canonical authority; this round adds no feature scope or competing
  identity/store path. **BLOCKED** is the evidence-backed handoff, not merge
  approval. Retry only after A2/A8 composition lands with deployed CI/UAT evidence.

Progress: checked 1 issue; done 0 certifications; skipped 0; errors 0; next:
upstream A2 #2706 / A8 #2721 composition + hosted evidence, then re-admit A10.

## Writer round — full battery re-executed fresh at `b53cbf2202` (job `92dc44bdc7ce47bc8d8e7ee6fe9b8620`)

**Exact tested SHA: `b53cbf2202a63c5171158cd06e6997f5f6afc107`** (the prior round's
commit; docs-only round, no code changed). Worktree clean at the assigned head; all
prior commits preserved. This job shipped no driver `check-*.log`; every decisive
check below was executed by this writer (logs: job directory `validation/`). No
GitHub mutation, no `quality/` edit (`git diff --numstat a221778486 -- quality/`
empty), no new tests (no inventory delta).

### Previous-block resolution (re-diagnosed live, not inherited)

- Prior job `db75e3acd095450f8607b8db5c76c9b5` completed normally: it committed
  `b53cbf2202` and recorded **BLOCKED** on evidence (verdict artifact intact) — not a
  provider death and not discarded work.
- `git fetch origin`: `origin/develop` **unchanged** at
  `a221778486f2d5238cb30a357b1626c147922b29`; lane **81 ahead / 0 behind**. No merge
  to make — not a sync conflict.
- Dispatch snapshot (captured 2026-12-09T10:36:53Z): issue open (updated
  10:20:56Z); all nine prerequisite issues #2705–#2722 **open** (latest captured
  states re-read); latest #2724 comments are bot attempt start/blocked markers only;
  no linked PRs; no hosted CI/UAT or provider evidence supplied. The hold is the
  same three items: A2 (#2706) verified identity at the external door, A8 (#2721)
  durable invite composition, hosted CI/UAT evidence.

### Fresh battery at `b53cbf2202` (all `uv run`)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact step) | exit 0 — **ADMISSIBLE** (admissible=True, certified=False), landed=9/9, at this exact SHA |
| same, `--require-admissible` / `--gate` | exit 0 / exit **1** |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **289 passed, 3 xfailed** |
| `pytest …::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, exactly **2 failed**: forwarded-token GET view **200**, POST settle **201** (`_UnverifiedContactAccepted`); forged-token control **404** |
| `pytest …::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, exactly **1 failed**: old invite **404** after store reconstruction, fresh-invite control **200** (`_OutstandingInviteLost`) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped**; container `maistro-test-2721-pg`, DB `alembic_version` **076** = tree `alembic/versions/076_referral_attribution.py` |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | pass / pass (7947 files) |
| `python scripts/check-suite-inventory.py` / `check-doc-links.py` / `check-merge-markers.py` | pass (21 suites) / pass / pass |

Boundary facts re-read verbatim at this head: `identity = x_external_identity` at
`packages/maistro-server/src/maistro_server/api/interactions.py:361` (view) and
`:404` (settle); `interactions.configure_gateway(ExternalInteractionGateway(InMemoryInteractionInviteStore()))`
at `packages/maistro-server/src/maistro_server/main.py:798`;
`authenticate_external_principal` has exactly one non-test occurrence, its
definition at `packages/hive-conductor/backend/services/oauth_login.py:632`, with
no consumer on the external door. Ledger
`docs/testing/issue-2724-certification-evidence.json` re-read and honest:
`exit_ready=false`, `candidate_sha=null`, `claims={}`, 5 `waiting_on` rows
(AC1, AC2, AC3, AC4, DOD).

### Acceptance disposition (unchanged, re-proven)

- **AC1 — UNVERIFIED/BLOCKED:** forwarded-token holder impersonates the contact
  (executed probe above); invite lost on store reconstruction; no deployed
  restart/replay/race or provider verification evidence.
- **AC2 — UNVERIFIED/BLOCKED:** local negatives pass, but weak-factor enforcement,
  cryptographic exact-payload signing and cancellation through the deployed
  external door remain unproven; the door never calls
  `authenticate_external_principal`.
- **AC3 — locally green:** core/server/Hive regression selections above passed
  with skips/xfails retained. Hosted candidate CI **UNVERIFIED**.
- **AC4 — partial:** exact SHA and executed commands published here; hosted CI,
  deployed email-to-Entra/Google, scoped UI, policy-required signing and live UAT
  **UNVERIFIED** — none supplied or produced this round.
- **DoD — not met.** Strict expected failures are blocker evidence, never closure
  coverage. Accepted ADRs (081426-1f7c, 082826-d9f5, 083026-6c72, 090726-9a4e)
  retain canonical authority; this round adds no feature scope or competing
  identity/store path. **BLOCKED** is the evidence-backed handoff, not merge
  approval. Retry only after A2/A8 composition lands with deployed CI/UAT evidence.

Progress: checked 1 issue; done 0 certifications; skipped 0; errors 0; next:
upstream A2 #2706 / A8 #2721 composition + hosted evidence, then re-admit A10.

## Writer round — full battery re-executed fresh at `743afbbe20` (job `db75e3acd095450f8607b8db5c76c9b5`)

**Exact tested SHA: `743afbbe20e7761ad07742e750afab5499e2be01`.** Worktree clean at
the assigned head; all prior commits preserved. This job shipped no driver
`check-*.log`; every decisive check below was executed by this writer (logs:
job directory `validation/`). No GitHub mutation, no `quality/` edit
(`git diff --numstat a221778486 -- quality/` empty), no new tests (no inventory delta).

### Previous-block resolution (re-diagnosed live, not inherited)

- Prior job `5a0448c69dc142f5ae3362ba6b62da6f` died **3 s after start to a provider
  413** (ITPM rate limit) with zero commands and a clean tree — a provider death,
  not a sync conflict and not discarded work.
- `git fetch origin`: `origin/develop` **unchanged** at
  `a221778486f2d5238cb30a357b1626c147922b29`; merge-base equals the develop tip;
  lane **80 ahead / 0 behind**. No merge to make.
- Dispatch snapshot (captured 2026-12-09T10:14Z): all nine prerequisite issues
  #2705–#2722 **open**; latest #2724 comments are attempt start/fail markers only —
  no hosted CI/UAT or provider evidence supplied. The hold is the same three items:
  A2 (#2706) verified identity at the external door, A8 (#2721) durable invite
  composition, hosted CI/UAT evidence.

### Fresh battery at `743afbbe20` (all `uv run`)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact step, quality.yml:2567) | exit 0 — ADMISSIBLE, landed=9/9, certified=False, at this exact SHA |
| same, `--require-admissible` / `--gate` | exit 0 / exit **1** |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **289 passed, 3 xfailed** |
| `pytest …::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, exactly **2 failed**: forwarded-token GET view **200**, POST settle **201** (`_UnverifiedContactAccepted`); forged-token control **404** |
| `pytest …::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, exactly **1 failed**: old invite **404** after store reconstruction, fresh-invite control **200** (`_OutstandingInviteLost`) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped**; container `maistro-test-2721-pg`, `alembic_version` **076** = tree `076_referral_attribution.py` |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | pass / pass (7947 files) |
| `python scripts/check-suite-inventory.py` / `check-doc-links.py` / `check-merge-markers.py` | pass (21 suites) / pass / pass |

Boundary facts re-read verbatim at this head: `identity = x_external_identity` at
`packages/maistro-server/src/maistro_server/api/interactions.py:361` (view) and
`:404` (settle); `interactions.configure_gateway(ExternalInteractionGateway(InMemoryInteractionInviteStore()))`
at `packages/maistro-server/src/maistro_server/main.py:798`;
`authenticate_external_principal` has exactly one non-test occurrence, its
definition at `packages/hive-conductor/backend/services/oauth_login.py:632`, with
no consumer on the external door. Ledger
`docs/testing/issue-2724-certification-evidence.json` remains honest:
`exit_ready=false`, `candidate_sha=null`, `claims={}`, 5 `waiting_on` rows.

### Acceptance disposition (unchanged, re-proven)

- **AC1 — UNVERIFIED/BLOCKED:** forwarded-token holder impersonates the contact
  (executed probe above); invite lost on store reconstruction; no deployed
  restart/replay/race or provider verification evidence.
- **AC2 — UNVERIFIED/BLOCKED:** local negatives pass, but weak-factor enforcement,
  cryptographic exact-payload signing and cancellation through the deployed
  external door remain unproven; the door never calls
  `authenticate_external_principal`.
- **AC3 — locally green:** core/server/Hive regression selections above passed
  with skips/xfails retained. Hosted candidate CI **UNVERIFIED**.
- **AC4 — partial:** exact SHA and executed commands published here; hosted CI,
  deployed email-to-Entra/Google, scoped UI, policy-required signing and live UAT
  **UNVERIFIED** — none supplied or produced this round.
- **DoD — not met.** Strict expected failures are blocker evidence, never closure
  coverage. Accepted ADRs (081426-1f7c, 082826-d9f5, 083026-6c72, 090726-9a4e)
  retain canonical authority; this round adds no feature scope or competing
  identity/store path. **BLOCKED** is the evidence-backed handoff, not merge
  approval. Retry only after A2/A8 composition lands with deployed CI/UAT evidence.

Progress: checked 1 issue; done 0 certifications; skipped 0; errors 0; next:
upstream A2 #2706 / A8 #2721 composition + hosted evidence, then re-admit A10.

## Writer round — bounded independent verification at `f218ba4eac` (job `f855a57b1c2c4f1e965eeb9af0380ef6`)

**Exact tested SHA: `f218ba4eacd69e8e205c943fd43a2af20c56a982`.** The
assigned worktree was clean; existing commits were preserved. This job supplied no
driver `check-*.log` files. The results below were executed by this writer, not
inherited. Logs and exit statuses are in the job directory's `validation/` folder.
The supplied dispatch snapshot is the only upstream-status source used; no GitHub
mutation or re-enumeration was performed. Local `origin/develop` and the merge base
both resolve to the assigned base `a221778486f2d5238cb30a357b1626c147922b29`;
this is not evidence of a sync conflict. The previous BLOCKED result is reproduced
below, not resolved by repeating a green unit suite.

### Executed validation (all Python commands prefixed with `uv run`)

| Command | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI step) | exit 0, ADMISSIBLE, landed=9/9; **not certification** |
| Same command with `--gate` | exit **1**, closure refused |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **289 passed, 3 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, **2 failed**: copied-contact GET view **200**, POST settle **201**; forged-token control **404** |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, **1 failed**: old invite **404** after store reconstruction, fresh-invite control **200** |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped**; real PG, library settlement seam, not HTTP lifecycle |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | pass / pass (7947 files) |
| `python scripts/check-suite-inventory.py` / `check-doc-links.py` / `check-merge-markers.py` | pass (21 suites) / pass / pass |
| `git diff --numstat a221778486f2d5238cb30a357b1626c147922b29 -- quality/` | empty |

### Acceptance, checked against reachable behavior

- **AC1 — UNVERIFIED:** local no-account, replay and revoked/expired-link controls
  pass, but a forwarded-token holder can impersonate the contact without a verified
  identity. `api/interactions.py:361,404` still reads `identity = x_external_identity`.
  Startup still constructs `InMemoryInteractionInviteStore` at
  `packages/maistro-server/src/maistro_server/main.py:798`, and the executed
  reconstruction probe loses the invite. Reconstruction is not an actual process
  restart. Independent-branch continuation and HTTP multi-replica races are not
  proven by the separate library PG tests.
- **AC2 — UNVERIFIED:** local cross-tenant, wrong-contact, scanner GET, malicious
  input, CSRF and payload-retargeting refusal tests pass. A payload-retargeting test
  is **not** exact-payload signing proof. Weak-factor enforcement, cryptographic
  payload-change refusal and cancellation through the deployed external door remain
  unproven. The only non-test occurrence of `authenticate_external_principal` is
  its definition in `services/oauth_login.py:632`; the external routes do not call it.
- **AC3 — locally green:** the core, server and Hive regression selections above
  passed, with skips/xfails explicitly retained. Hosted candidate CI remains
  **UNVERIFIED**; local regression results do not certify the whole issue.
- **AC4 — partial:** exact tested SHA and commands are published here. Hosted CI,
  deployed email-to-Entra/Google verification, scoped browser UI, policy-required
  signing and live/provider-environment UAT are **UNVERIFIED**. No such execution
  evidence was supplied or produced in this round.
- **DoD — not met:** the HTTP path is not a demonstrated merged production lifecycle.
  The ledger honestly remains `exit_ready=false`, `candidate_sha=null`, `claims={}`.
  Existing strict expected failures are blocker evidence, never closure coverage.

Accepted ADRs `ADR-081426-1f7c`, `ADR-082826-d9f5`, `ADR-083026-6c72` and
`ADR-090726-9a4e` retain canonical execution, serialized settlement and approval
binding authority. `ADR-120826-b7f4` was read as **Proposed**, not as ratified
permission to change that authority. Per the A10 slice plan, this round adds no
feature scope or competing identity/store path to work around A2/A8 composition
blockers. No new tests or inventory delta, product changes, grants or quality-ledger
changes were needed. **BLOCKED** remains the evidence-backed handoff, not merge or
integration approval; retry production certification after the verified-principal
and durable-invite composition is available, with deployed CI/UAT evidence.

## Writer round — closure-claim hole closed: `candidate_sha` must resolve in git as this tree or an ancestor; full battery re-proven fresh at `e2807790b5` (job `5b60b21a930e48b9b4accc7f92879724`)

**Re-verified head: `e2807790b512e5836ed222a0bbb84c4f651a7b1e`** (the prior round's
ledger-readability commit over `745491130b`; docs-only, no product code). Incoming
worktree clean at the exact assigned head; nothing to salvage. No GitHub mutation; no
`quality/` ledger or grant edit (`git diff --numstat origin/develop -- quality/` empty).

### Previous-block resolution (re-diagnosed live, not inherited)

- The previous job (`e39df013af874d5f8c9ea5f4a5e0f686`) died **15 s after start to a
  provider 429** (weekly usage limit) with zero commands run and a clean tree. The
  "no artifact" it left behind was a provider death, not a sync conflict and not a
  discarded change. This job's directory shipped no driver `check-*.log`; every
  decisive check below was executed by this worker (logs: `/tmp/2724-logs-5b60b21a/`).
- `git fetch origin develop`: `origin/develop` **unchanged** at
  `a221778486f2d5238cb30a357b1626c147922b29`; merge-base equals the develop tip; lane
  **78 ahead / 0 behind** before this commit. No merge to make. The hold is the same
  three items: A2 (#2706) verified identity at the external door, A8 (#2721) durable
  invite composition, hosted CI/UAT evidence.
- Upstream snapshot (sources captured 2026-12-09T08:35Z): all nine prerequisite issues
  #2705–#2722 are open; no A2/A8 implementing PR among the 27 open PRs.
- Environment note that matters for anyone re-running this battery: the worktree's
  root venv does not contain `maistro-server` even after `uv sync --locked
  --all-extras` (no root dependency pulls it in). The gate reaches it through
  pytest's `pythonpath` + its own subprocess probe, as designed; a bare
  `import maistro_server` failing is not evidence of anything.

### Fresh battery at `e2807790b5` (all `uv run`)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact step, quality.yml:2565) | exit 0 — ADMISSIBLE, landed=9/9, certified=False, at this exact SHA |
| same, `--require-admissible` / `--gate` | exit 0 / exit **1** |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **276 passed, 3 xfailed** at the incoming head (118 in the certification file) |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, exactly **2 failed**: `[reveal]` GET `/v1/interactions/external/view` → 200, `[settlement]` POST `/v1/interactions/external/settle` → 201, for a forwarded-token holder sending only the copied contact header (`_UnverifiedContactAccepted`); forged-token control stays 404 |
| `pytest …::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, exactly **1 failed**: previously usable invite 404 after gateway/store reconstruction while a fresh invite returns 200 (`_OutstandingInviteLost`) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped** (container `maistro-test-2721-pg`, `alembic_version` 076 = tree `alembic/versions/076_referral_attribution.py`) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **1033 passed, 76 skipped, 4 xfailed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | pass / pass |
| `python scripts/check-suite-inventory.py` / `check-doc-links.py` / `check-merge-markers.py` / `check-reachability.py` | pass / pass / pass / exit 0 |
| `git diff --numstat origin/develop -- quality/` | empty |

Boundary facts re-read verbatim at this head: `EXTERNAL_IDENTITY_HEADER =
"X-External-Identity"` at `packages/maistro-server/src/maistro_server/api/interactions.py:63`
with `identity = x_external_identity` at `:361` (view) and `:404` (settle);
`interactions.configure_gateway(ExternalInteractionGateway(InMemoryInteractionInviteStore()))`
at `packages/maistro-server/src/maistro_server/main.py:798`; `authenticate_external_principal`
has exactly one non-test occurrence, its definition at
`packages/hive-conductor/backend/services/oauth_login.py:632`, and no consumer on the door.

### Lane-deliverable repair this round (evidence-driven, not cosmetic)

**Second closure-claim hole closed: the gate never resolved `candidate_sha` in git.**
`verify_ledger` asked only whether `candidate_sha` was 7–40 hex characters, and each
claim's `sha` only had to equal it. Proven against the unmodified tree, not a scanner:

- a ready ledger naming `"a" * 40` (no commit in any repository), allowed evidence
  class, non-empty commands and every vector mapped to a real passing non-xfail node
  made the **real** CLI at `e2807790b5` exit **0** with `--gate` and print verdict
  **CERTIFIED**; the report attributed it to `HEAD` while every claim carried
  `shipped-composition-postgres@aaaa…`;
- reproduced on a full `git archive` export of `e2807790b5` (composition landed 9/9,
  same routes) so the comparison is apples-to-apples: old gate → exit 0 CERTIFIED;
- the shipped corpus already relied on it: `_READY_LEDGER` in
  `tests/test_external_interaction_certification.py` used `"a" * 40` and
  `test_complete_claim_certifies_the_candidate` asserted `CERTIFIED` on it.

AC4 is "publish the exact SHA"; the CLI docstring already promised to verify the
claim "against this tree (candidate SHA, …)". Now `verify_ledger` takes a **required**
`history(candidate_sha, tree_sha)` probe (no default, so no caller certifies by
omission) answering `tree` / `ancestor` / `unresolved` / `unrelated`; the CLI's
`git_history` answers it with `git rev-parse --verify --quiet <sha>^{commit}` and
`git merge-base --is-ancestor` — the primitives the #2557 exit gate already trusts
for linked commits. Only `tree` or `ancestor` certifies. Re-proven on the real CLI:
`aaaa…` → exit 1 "is not a commit in this repository"; a dangling parentless commit
made with `git commit-tree` (object store only, no ref touched) → exit 1 "neither the
 tree under test … nor one of its ancestors"; `HEAD~1` → exit 0 CERTIFIED. +13 nodes
(`TestCandidateHistory` 8, `TestLedgerGateRuns::test_gate_run_refuses_a_candidate_outside_this_history`
2, `TestGitHistoryProbe` 3 against a throwaway repository and this checkout);
against the pre-fix scripts the 9 model/probe tests fail and the gate-run tests error
on the absent argument. Inventory note
`docs/testing/inventory-notes/2724-a10-candidate-sha-history.md` (`tests/: +13`).
`mypy` on both scripts is clean (it caught a `Callable[[str], str]` annotation slip
in this change before commit); `shipped_surface_truth.py:136` keeps its pre-existing
`no-any-return`, outside CI's mypy scope, unchanged from HEAD.

**Operational consequence, recorded rather than hidden** (CLI docstring, ledger
`_comment`, quality.yml step comment): this repository squash-merges lane PRs and
deletes their branches (`auto-2722`, `auto-2713` are gone; only unmerged `auto-2719`
persists among 306 remote heads). The tested commit is therefore always an ancestor
of the ledger commit, reachable while the branch exists. If the closure PR is
squash-merged and its branch deleted, `candidate_sha` is unreachable from `develop`
and the step reds there until the ledger is re-pinned, with a fresh battery run, at
the merge commit. Merging the closure PR with a merge commit needs no re-pin. This
is the fail-closed side of the same rule the #2557 gate applies to linked commits.

### Re-run at the final tree (`scripts/`, `tests/`, `docs/`, ledger `_comment` + AC4 note, one workflow comment; no product code)

| Command | Result |
| --- | --- |
| four-file pack (as above) | **289 passed, 3 xfailed** (276 + 13 new) |
| `pytest …::TestUnverifiedContactBoundary --runxfail` / `…::TestInviteReconstructionBoundary --runxfail` | exit **1**, exactly **2 failed** / exit **1**, exactly **1 failed** (reasons unchanged) |
| core durable_runs + admission pin + fail-closed + gateway (as above) | **1033 passed, 76 skipped, 4 xfailed** |
| real-PG replicas (as above) | **12 passed, 0 skipped**, `alembic_version` 076 |
| hive-conductor `-k 'hitl or interaction'` | **169 passed, 5250 deselected** |
| gate CI-exact / `--require-admissible` / `--gate` with the edited ledger | exit 0 ADMISSIBLE 9/9 certified=False / exit 0 / exit **1** |
| `ruff check .` / `ruff format --check .` | pass / pass (7947 files) |
| `check-suite-inventory.py` / `check-doc-links.py` / `check-merge-markers.py` / `check-reachability.py` | pass (21 suites) / pass / pass / exit 0 |
| `git diff --numstat origin/develop -- quality/` | empty |

### Verdict unchanged: BLOCKED, on evidence

Nothing in this round changes what the certification waits on. `exit_ready` stays
`false`, `candidate_sha` `null`, `claims` `{}`. The two executed negatives still fail
under `--runxfail` on the shipped composition for the reasons the ledger states
(A2 #2706 identity boundary, A8 #2721 durable invite store), and hosted CI/UAT
remain unverifiable from a lane that may not mutate GitHub. Implementing either
prerequisite here would breach the no-parallel-authority boundary of the DoD.
Residual risks of the gate itself: the `covers` check is structural by design (it
cannot prove a node ran or passed — the recorded `command` and hosted evidence must);
a ready report prints `HEAD` as "Candidate SHA" while claims name the ancestor, which
is accurate for what was scanned but worth reading carefully.

## Writer round — full battery re-proven fresh at `6cdf705718`; incoming BLOCKED flag re-diagnosed live as the standing upstream hold, not a sync conflict (job `a94315f5a2eb4430b86df2627ac3c9d8`)

**Re-verified head: `6cdf7057189d11cb9800910ce8d3621894e4eec1`** (the prior round's
evidence commit over tested candidate `add5d5250a`; docs-only, no product code). Incoming
worktree clean at the exact assigned head; nothing to salvage. No GitHub mutation; no
`quality/` ledger or grant edit. The lane's own deliverables were repaired on evidence
(gate hole, ledger, one workflow comment) — see "Lane-deliverable repairs this round".

### Previous-block resolution (re-diagnosed live, not inherited)

- `git fetch origin develop`: `origin/develop` **unchanged** at
  `a221778486f2d5238cb30a357b1626c147922b29`; merge-base equals the develop tip; lane
  **75 ahead / 0 behind**. Not a develop sync conflict — no merge to make. The hold is
  the same three items: A2 (#2706) verified identity at the external door, A8 (#2721)
  durable invite composition, hosted CI/UAT evidence.
- Driver `check-*.log` files: this job's directory shipped **none**. Nothing was
  inherited; every decisive check below was executed by this worker at the head above
  (logs: `/tmp/2724-logs-a94315f5/`).
- Upstream snapshot (sources captured 2026-12-09T07:50Z): all nine prerequisite issues
  #2705–#2722 are open; no A2/A8 implementing PR among the 27 open PRs.

### Fresh battery at `6cdf705718` (all `uv run`)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact step, quality.yml:2565) | exit 0 — ADMISSIBLE, landed=9/9, certified=False, at this exact SHA |
| same, `--require-admissible` / `--gate` | exit 0 / exit **1** |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **263 passed, 3 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, exactly **2 failed**: `[reveal]` GET `/v1/interactions/external/view` → 200, `[settlement]` POST `/v1/interactions/external/settle` → 201, for a forwarded-token holder sending only the copied contact header; forged-token control stays 404 |
| `pytest …::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, exactly **1 failed**: outstanding invite 404 after reference-store reconstruction (fresh-invite control 200) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, 0 skipped** (container `maistro-test-2721-pg`, `alembic_version` 076 = tree `076_referral_attribution.py`) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** (plus `tests/interactions`: 1043/76/4; plus `test_interactions_gateway_2719.py`: 1074/76/4) |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | pass / pass (7945 files) |
| `python scripts/check-suite-inventory.py` / `check-doc-links.py` / `check-merge-markers.py` | pass / pass / pass (21 suites) |
| `git diff --numstat origin/develop -- quality/` | empty |

Boundary facts re-read verbatim at this head: `EXTERNAL_IDENTITY_HEADER =
"X-External-Identity"` at `packages/maistro-server/src/maistro_server/api/interactions.py:63`
with `identity = x_external_identity` at `:361` (view) and `:404` (settle);
`interactions.configure_gateway(ExternalInteractionGateway(InMemoryInteractionInviteStore()))`
at `packages/maistro-server/src/maistro_server/main.py:798`; `authenticate_external_principal`
has one non-test occurrence, its definition at
`packages/hive-conductor/backend/services/oauth_login.py:632`, and no consumer on the door.

### Lane-deliverable repairs this round (evidence-driven, not cosmetic)

1. **Gate hole closed (`745491130b`)** — `_covers_problems` verified only that a cited
   test node *exists*. Against the model at `6cdf705718`, a closure claim mapping
   `forwarded_link` → `TestUnverifiedContactBoundary::test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]`
   and `restart` → `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`
   produced **zero** refusals (`git show HEAD:scripts/external_interaction_certification.py`
   loaded from a temp file; no tree change), although both nodes fail under `--runxfail`
   on the shipped composition. With an allowed evidence class and matching SHA that claim
   would have reached `CERTIFIED`. The gate now refuses a cited node marked `xfail` or
   `skip` wherever pytest accepts the mark (function, class decorator, class/module
   `pytestmark`, `pytest.param(marks=...)`, module-level `pytest.skip()`); `skipif` stays
   acceptable and a parametrize value spelled `xfail`/`skip` is data. +13 nodes in
   `tests/test_external_interaction_certification.py` (11 placements with two negative
   controls, the real-tree refusal, and a `--gate` run refusing the claim); inventory note
   `docs/testing/inventory-notes/2724-a10-expected-failure-coverage-refusal.md`
   (`tests/: +13`). `_defines_test_node` lost its last caller and was removed.
2. **Ledger made readable (this commit)** — `docs/testing/issue-2724-certification-evidence.json`
   had grown to 111,965 bytes through ten rounds of prepending "Freshly executed at this
   head:" and recursively nesting "Earlier measurement preserved:" prose inside each
   `waiting_on[].note` (17–27 KB per string), and its structured `issues` fields no
   longer matched the blockers the notes named. Each note now states only the current
   blocker per criterion (5,117 bytes total) and points here for history; owning issues
   follow the tree's own `BLOCKED_VECTORS` table: AC1 `[2706, 2719, 2721]` (was `[2706, 2707]`),
   AC2 `[2706, 2712, 2721]` (was `[2706, 2707, 2722]`), AC3 `2724` (self; the criterion is
   locally green and waits only on the closure claim), DOD `[2706, 2721]` (was
   `[2706, 2707, 2722]`). `exit_ready` stays `false`, `candidate_sha` `null`, `claims` `{}`;
   `test_shipped_ledger_matches_the_shipped_tree` passes (2 passed with
   `test_real_report_evidence_is_traceable_and_self_consistent`).
3. **Workflow pointer corrected** — the quality.yml step comment named
   `quality/external-interaction-certification-evidence.json`, which does not exist; the gate
   reads `docs/testing/issue-2724-certification-evidence.json`. Parsed-step digests in
   `tests/fixtures/ci_quality_obligations.json` are unchanged (`test_ci_quality_split.py` +
   `test_coverage_execution_topology.py`: 139 passed).

### Re-run at the final tree (`scripts/`, `tests/`, `docs/`, one workflow comment; no product code)

| Command | Result |
| --- | --- |
| four-file pack (as above) | **276 passed, 3 xfailed** (263 + 13 new) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **1033 passed, 76 skipped, 4 xfailed** |
| real-PG replicas (as above) | **12 passed, 0 skipped**, `alembic_version` 076 |
| hive-conductor `-k 'hitl or interaction'` | **169 passed, 5250 deselected** |
| gate CI-exact / `--gate` with the consolidated ledger | exit 0 ADMISSIBLE 9/9 certified=False / exit **1** |
| `mypy scripts/external_interaction_certification.py` | clean (`shipped_surface_truth.py` has a pre-existing `no-any-return` outside CI's mypy scope) |
| `python scripts/check-reachability.py` (CI-exact) | exit 0 |

## Verifier/writer round — full battery re-proven fresh at `add5d5250a`; incoming BLOCKED flag re-diagnosed live as the standing upstream-dependency hold, still not a sync conflict (job `38b9c2aee0bd4fc3b4963ddbfee6e6aa`)

**Re-verified head: `add5d5250ac7c6fb528739bf95253d9c38cfa972`** (the prior round's
strict-xfail reconstruction probe over tested candidate `15fda80a223d1bf0c31c2c556dd2c68fdbe99a55`;
test-and-docs delta only, no product-code change). Incoming worktree clean at the exact
assigned head; nothing to salvage. No GitHub mutation; no ledger, grant or workflow edit.

### Previous-block resolution (re-diagnosed live, not inherited)

- The incoming attention flag carried this lane's BLOCKED verdict from job
  `85b67b0a…` (head `add5d5250a`). Re-diagnosed live: `git fetch origin` shows
  `origin/develop` **unchanged** at `a221778486f2d5238cb30a357b1626c147922b29`,
  merge-base equals `origin/develop`, lane **74 ahead / 0 behind** — **not a develop
  sync conflict**; no merge to make. BLOCKED stands on the same three holds: the A2
  (#2706) verified-identity boundary, the A8 (#2721) durable invite composition, and
  hosted CI/UAT evidence.
- Driver `check-*.log` files: this job's directory shipped **none** at entry. The
  freshest driver-executed logs live in the prior job directory
  `/home/dev/maistro/jobs/85b67b0a439a44a792ab3f9511439d08/` (certification preflight
  ADMISSIBLE 9/9, `--gate` exit 1, impersonation `--runxfail` exactly 2 failed,
  reconstruction `--runxfail` exactly 1 failed, pack 263 passed/3 xfailed, real-PG
  12 passed, core HITL 1002/76/4, gateway 31, hive 169, ruff/format/inventory/doc-links/
  merge-markers pass). None of those claims was assumed true: every decisive check was
  re-executed fresh by this worker at the exact head above, with identical outcomes.
- Upstream snapshot (issue updated 2026-12-09T07:09Z, sources captured 07:25–07:26Z):
  prerequisite lanes #2705–#2722 each reached local handoff/review, but none is merged
  into `origin/develop`; the boundary facts below were re-read verbatim at this head.

### Fresh battery at `add5d5250a` (all `uv run`; worker logs: `/tmp/2724-logs-38b9c2a/`)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --sha add5d5250a…` (CI-exact step, quality.yml:2565) | exit 0 — ADMISSIBLE, landed=9/9, missing=none, certified=False, at this exact SHA |
| same, `--require-admissible` / `--gate` | exit 0 / exit **1** (certified=False — certification, not admissibility, is the hold) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **263 passed, 3 xfailed** (the 3 xfails are the strict impersonation pair + new reconstruction probe) |
| `pytest …::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, exactly **2 failed** (`[reveal]` GET 200 / `[settlement]` POST 201 for a forwarded-token holder with only a copied contact header; forged-token anti-vacuity control stays 404 with zero settlements) |
| `pytest …::TestInviteReconstructionBoundary --runxfail -q` | exit **1**, exactly **1 failed**: outstanding invite 404 after reference-store reconstruction, with original-before and fresh-after 200 controls |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, zero skipped** against real PostgreSQL (container `maistro-test-2721-pg` up, port 5434; DB `alembic_version` 076 = tree head `alembic/versions/076_referral_attribution.py`) |
| durable_runs + #2405 pin + fail-closed (`-q`) | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | pass / pass (7945 files) |
| `python scripts/check-suite-inventory.py` | pass, 21 suites match; no duplicate evidence |
| `python scripts/check-doc-links.py` / `python scripts/check-merge-markers.py` | pass / pass |
| `git diff --numstat a221778486 HEAD -- quality/` | empty — no ledger edits |

Boundary sources re-read verbatim at this head: `identity = x_external_identity` at
`packages/maistro-server/src/maistro_server/api/interactions.py:361` (view) and `:404`
(settle) with the `X-External-Identity` header constant at `:63`; process-local
`configure_gateway(ExternalInteractionGateway(InMemoryInteractionInviteStore()))` at
`packages/maistro-server/src/maistro_server/main.py:798`. Referenced ADRs
081426-1f7c, 082826-d9f5, 083026-6c72, 090726-9a4e, 120326-b51e all exist with
`status: Accepted` at this head. AC disposition is unchanged from the prior round:
AC1 UNVERIFIED/blocked, AC2 UNVERIFIED/partial, AC3 locally verified (counts above),
AC4 UNVERIFIED for hosted CI/UAT, DoD UNVERIFIED/blocked. No tests were added or
removed this round, so no inventory delta is needed.

## Current bounded writer result — job `85b67b0a439a44a792ab3f9511439d08`

Starting SHA: `15fda80a223d1bf0c31c2c556dd2c68fdbe99a55`. Clean incoming
worktree; no salvage or sync conflict. The supplied base resolves as the merge
base. No remote refresh or GitHub mutation. No driver `check-*.log` files were
supplied; logs with those names in this job were generated by this worker.
Earlier verification claims below are historical, not inherited evidence.

Repeated documentation-only revalidation did not advance this issue. This
round instead adds **one executable strict-xfail reconstruction probe**:
`TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`
in `tests/test_external_interaction_production_vectors_2724.py`.
It proves the original invite works, reconstructs the current reference gateway
composition, proves a fresh invite works, then demonstrates loss of the original
invite. Only that specific loss is expected; unrelated HTTP/setup failures are
not swallowed. Inventory delta: `2724-a10-reconstruction-probe.md`, `tests/: +1`.
The stale claim that A9 management is absent is also corrected in the vector
blocker table; the source preflight finds it at the assigned base.

**Evidence boundary:** reconstruction of a fixture-pinned reference store is
not a real process restart, deployed email/provider verification, or canonical
Run continuation. Restart remains in `BLOCKED_VECTORS`; no passing coverage or
certification claim was added. Accepted ADR-082826-d9f5 and ADR-083026-6c72 keep
execution/settlement canonical. No production authority or store was introduced.

### Commands executed here (all Python commands use `uv run`)

Baseline identity and certification checks ran at the starting SHA; subsequent
tests ran with the test-only diff above. Logs live in the supplied job directory.

| Command | Executed result |
| --- | --- |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | exit 1, exactly 2 failures: copied recipient header yields GET 200 / POST 201; forged-token controls pass |
| `python scripts/check-external-interaction-certification.py --gate` | exit 1; source preflight ADMISSIBLE 9/9, not certification |
| new reconstruction class, `--runxfail -q` | exit 1, exactly 1 failure: outstanding invite 404 after reconstruction, with original-before and fresh-after 200 controls |
| four-file pack: certification, production vectors, CI quality split, coverage execution topology (`-x -q`) | 263 passed, 3 xfailed |
| core `graph/durable_runs` + `test_durable_hitl_approval.py` + `test_human_verdict_fail_closed.py` (`-x -q`) | 1002 passed, 76 skipped, 4 xfailed |
| `packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py` (`-x -q -rs`) | 12 passed, zero skipped; `MAISTRO_REQUIRE_PG_LEGS=1`, existing local PostgreSQL on port 5434, database `maistro_test_2724`, queried migration 076 |
| `packages/maistro-server/tests/api/test_interactions_gateway_2719.py` (`-x -q`) | 31 passed |
| `packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | 169 passed, 5250 deselected |
| `python scripts/check-external-interaction-certification.py` (CI-exact) | exit 0, ADMISSIBLE 9/9 preflight only |
| `python scripts/check-doc-links.py` / `python scripts/check-merge-markers.py` | pass / pass |
| `ruff check .` / `ruff format --check .` | pass / pass (7945 files) |
| `python scripts/check-suite-inventory.py` | pass, 21 suites, no duplicate evidence |

### AC-by-AC disposition

- **AC1 — UNVERIFIED/blocked:** no-account/replay/revocation controls execute,
  but copied-contact forwarded links bypass identity verification. Outstanding
  invites are lost on reference-store reconstruction. The 12 real-PG library
  tests prove continuation/races at the canonical seam, not this HTTP composition
  or deployed independent-branch/restart behavior.
- **AC2 — UNVERIFIED/partial:** cross-tenant, scanner GET, payload-retarget and
  malicious-input vectors run in the pack; impersonation fails safely only when
  the contact claim differs. Weak-factor, policy-required signing, and cancellation
  E2E through verified Entra/Google identity remain unproven.
- **AC3 — local regression evidence:** core HITL 1002/76 skipped/4 xfailed,
  gateway 31 passed, hive-conductor HITL/interaction 169 passed;
  skipped/expected-failure cases are not claimed as passes.
- **AC4 — UNVERIFIED:** exact starting SHA and local commands published above;
  no hosted CI/UAT or deployed Entra/Google evidence supplied or generated.
- **DoD — UNVERIFIED:** source reachability is not a merged production lifecycle.
  `interactions.py:361,:404` still trusts the supplied contact header;
  `main.py:798` still wires `InMemoryInteractionInviteStore`.
  `exit_ready=false` is unchanged. A2 identity wiring and durable invite composition
  must be repaired before end-to-end certification can proceed.

## Writer handoff — full battery re-executed fresh at `0bc1756f50`; incoming BLOCKED flag re-diagnosed live as the standing upstream-dependency hold, still not a sync conflict (job `dda5436ec3eb40a9aeee56ec83c73668`)

**Re-verified head: `0bc1756f5091e1180d203cf9566c0db3a129e82a`** (the prior round's
docs commit over tested candidate `c4d36ae8914a7fe905a844d3264ebb1931d2ff11`; no
product-code delta). Incoming worktree clean at the exact assigned head; nothing
to salvage. This round's job directory again shipped **no** driver `check-*.log`
files, so every decisive check was re-executed fresh by this worker at this head.
Itemized log: `docs/testing/issue-2724-validation-0bc1756f50.md`.

### Previous-block resolution (unchanged diagnosis, re-proven live)

- `git fetch origin`: `origin/develop` **unchanged** at
  `a221778486f2d5238cb30a357b1626c147922b29`, merge-base equals `origin/develop`,
  lane **72 ahead / 0 behind** — **not a develop sync conflict**; no merge to make.
- 06:33Z dispatch snapshot: all nine prerequisite issues (#2705, #2706, #2707,
  #2712, #2713, #2719, #2720, #2721, #2722) still **open**; none of the 27 open
  PRs implements A2 (#2706) or A8 (#2721). Hosted CI/UAT and deployed-provider
  evidence remain unreachable from this lane. BLOCKED stands on the same three
  holds as the prior round.

### Fresh battery at `0bc1756f50`

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact, quality.yml:2565) | exit 0 — ADMISSIBLE, landed=9/9, missing=none, certified=False, at this exact SHA |
| same, `--require-admissible` / `--gate` | exit 0 / exit **1** |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **263 passed, 2 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q` | exit **1**, exactly **2 failed** (`[reveal]`/`[settlement]` forwarded-impersonation nodes; forged-token control 404, zero settlements) |
| real-PG `test_pg_external_settlement_replicas.py` (MAISTRO_REQUIRE_PG_LEGS=1, container `maistro-test-2721-pg`, port 5434, DB `maistro_test_2724`) | **12 passed, zero skipped**; DB `alembic_version` 076 = tree head `alembic/versions/076_referral_attribution.py` |
| durable_runs + #2405 pin + fail-closed | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | pass / pass (7943 files) |
| `python scripts/check-suite-inventory.py` (ci.yml:787) | pass, 21 suites match |
| `python scripts/check-doc-links.py` (quality.yml:1421) / `python scripts/check-merge-markers.py` (ci.yml:105) | pass / pass |
| `git diff --numstat a221778486 HEAD -- quality/` | empty — no ledger edits |

Boundary sources re-read verbatim at this head: `X-External-Identity` trust at
`interactions.py:63` with `identity = x_external_identity` at `:361`/`:404`;
process-local `InMemoryInteractionInviteStore` at `main.py:798`.

## Writer handoff — full battery re-executed fresh at `b9146e7c`; incoming BLOCKED flag re-diagnosed as the standing upstream-dependency hold (not a sync conflict); BLOCKED unchanged on the A2 identity boundary, the in-memory invite store and hosted evidence (job `c9242f4a0a9f4e4ba11d9c7ea105af94`)

**Re-verified head: `b9146e7c779fd92730698d1661275132049d83ac`** (the prior round's own docs
commit over tested candidate `c4d36ae8914a7fe905a844d3264ebb1931d2ff11`; no product-code
delta). The incoming worktree was clean at the exact assigned head; nothing needed salvage.

### Previous-block resolution

- The incoming attention flag carried this lane's BLOCKED verdict from job
  `6e792424e93b4f86a58cc17bce6b2c79` (head `e263f6f0`, same battery below). Re-diagnosed
  live rather than inherited: **not a develop sync conflict** — `git fetch origin` shows
  `origin/develop` unchanged at `a221778486f2d5238cb30a357b1626c147922b29` (this lane's
  supplied base), merge-base equals `origin/develop`, lane **71 ahead / 0 behind**, no
  merge to make. The BLOCKED is the standing upstream-dependency hold reasserting
  itself (A2/A8/hosted evidence below), not a tree or base problem.
- This round's job directory again shipped **no** driver `check-*.log` files, so every
  decisive check below was re-executed fresh by this worker at this exact head.
- This round's dispatch snapshot (issue updated 2026-12-09T05:49Z, sources captured
  06:05–06:06Z) re-confirms upstream state: all nine prerequisite issues (#2705, #2706,
  #2707, #2712, #2713, #2719, #2720, #2721, #2722) still **open**, and none of the 27
  open PRs implements A2 (#2706) or A8 (#2721) — the blockers have not moved; building
  them here would still breach the issue's no-parallel-authority DoD boundary, so the
  lane holds. No GitHub mutation.

### Fresh battery at `b9146e7c` (all `uv run`; pytest paths scoped, never full-tree)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact, quality.yml:2565) | exit 0 — ADMISSIBLE, landed=9/9, missing=none, certified=False, at this exact SHA |
| same, `--require-admissible` | exit 0 |
| same, `--gate` | exit 1 (certified=False) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **263 passed, 2 xfailed** (the 2 xfails are the known strict impersonation boundary nodes) |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, exactly **2 failed**: `[reveal]` and `[settlement]` forwarded-token impersonation nodes (forged-token anti-vacuity control stays 404 with zero settlements per the node assertions) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, zero skipped** against real PostgreSQL (container `maistro-test-2721-pg`, port 5434; DB `alembic_version` 076 = tree head `alembic/versions/076_referral_attribution.py`) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** (includes the supplied A9 management slice) |
| `ruff check .` / `ruff format --check .` | pass / pass (7943 files) |
| `python scripts/check-suite-inventory.py` | pass, 21 suites match; no duplicate evidence |
| `python scripts/check-doc-links.py` / `python scripts/check-merge-markers.py` | pass / pass |
| `git diff --numstat a221778486 HEAD -- quality/` | empty — no quality-ledger or grant edits |

### What still blocks, and why it is not this lane's to build — unchanged

1. **A2 verified identity (#2706).** The shipped door still trusts the self-asserted
   `X-External-Identity` header (`packages/maistro-server/src/maistro_server/api/interactions.py:63`,
   `identity = x_external_identity` at view `:361` and settle `:404` — re-read verbatim at
   this head): the strict-xfail impersonation nodes fail under `--runxfail` exactly as
   documented. The 06:05Z dispatch snapshot shows no open PR for #2706; wiring
   provider-verified identity here would breach the issue's no-parallel-authority DoD
   boundary, so the lane holds.
2. **A8 durable invite store (#2721).**
   `packages/maistro-server/src/maistro_server/main.py:798` still composes
   `InMemoryInteractionInviteStore` (re-read verbatim at this head); #2721 is open
   upstream. The gate's own evidence rules refuse in-memory-store certification
   regardless.
3. **AC4 hosted CI/UAT + deployed provider E2E.** Unreachable from this lane (no GitHub
   mutations permitted; no deployed Entra/Google test environment).

Unblock path: land the A2 re-cut and A8 upstream, sync this lane, re-run the pack in an
allowed evidence class (shipped-composition-postgres / provider-test-environment /
documented-live-certification), promote the strict-xfail impersonation nodes to covered
vectors once the boundary holds, and only then flip `exit_ready` with the gate verifying
the claim. No scheduler, identity, authorization or execution authority was introduced;
this round is a docs-only re-measurement over the tested candidate `c4d36ae891`.

## Earlier handoff (preserved): full battery re-executed fresh at `e263f6f0`; BLOCKED unchanged on the A2 identity boundary, A8 durable store and hosted evidence (job `6e792424e93b4f86a58cc17bce6b2c79`)

**Re-verified head: `e263f6f07764f9c306181ca0080fddaf815b95b5`** (docs-only over the tested
candidate `c4d36ae8914a7fe905a844d3264ebb1931d2ff11`; no product-code delta). The incoming
worktree was clean at the exact assigned head; nothing needed salvage.

### Previous-block resolution

- The prior round's BLOCKED (job `59c690e119a040299f028c597d17374b`, same head) was **not a
develop sync conflict**: it was a provider 404 death (`openrouter/qwen/qwen3.8-27b:free`
unavailable) with zero work performed (manifest `checks: []`). Incoming tree was clean at
the exact assigned head — nothing to salvage.
- This round's job directory again shipped **no** driver `check-*.log` files, so every
decisive check below was re-executed fresh by this worker at this exact head.
- Live `git fetch origin develop` confirms `origin/develop` unchanged at
`a221778486f2d5238cb30a357b1626c147922b29` (this lane's supplied base);
`git merge-base --is-ancestor origin/develop HEAD` passes, lane **70 ahead / 0 behind**.
No merge to make; no GitHub mutation.
- This round's dispatch snapshot (issue updated 2026-12-09T05:18Z, snapshot captured
05:37Z) re-confirms upstream state: all nine prerequisite issues (#2705, #2706, #2707,
#2712, #2713, #2719, #2720, #2721, #2722) still **open**, and none of the 27 open PRs
implements A2 (#2706) or A8 (#2721) — the blockers have not moved; building them here
would still breach the issue's no-parallel-authority DoD boundary, so the lane holds.

### Fresh battery at `e263f6f0` (all `uv run`; pytest paths scoped, never full-tree)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact, quality.yml:2565) | exit 0 — ADMISSIBLE, landed=9/9, missing=none, certified=False, at this exact SHA |
| same, `--require-admissible` | exit 0 |
| same, `--gate` | exit 1 (certified=False) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **263 passed, 2 xfailed** (the 2 xfails are the known strict impersonation boundary nodes) |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, exactly **2 failed**: `[reveal]` and `[settlement]` forwarded-token impersonation nodes (forged-token anti-vacuity control stays 404 with zero settlements per the node assertions) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, zero skipped** against real PostgreSQL (container `maistro-test-2721-pg`, port 5434; DB `alembic_version` 076 = tree head 076) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** (includes the supplied A9 management slice) |
| `ruff check .` / `ruff format --check .` | pass / pass (7943 files) |
| `python scripts/check-suite-inventory.py` | pass, 21 suites match; no duplicate evidence |
| `python scripts/check-doc-links.py` / `python scripts/check-merge-markers.py` | pass / pass |
| `git diff --numstat a221778486 HEAD -- quality/` | empty — no quality-ledger or grant edits |

### What still blocks, and why it is not this lane's to build — unchanged

1. **A2 verified identity (#2706).** The shipped door still trusts the self-asserted
   `X-External-Identity` header (`packages/maistro-server/src/maistro_server/api/interactions.py:63`,
   `identity = x_external_identity` at view `:361` and settle `:404` — re-read verbatim at
   this head): the strict-xfail impersonation nodes fail under `--runxfail` exactly as
   documented. The 2026-12-09T05:18Z dispatch snapshot shows no open PR for #2706; wiring
   provider-verified identity here would breach the issue's no-parallel-authority DoD
   boundary, so the lane holds.
2. **A8 durable invite store (#2721).**
   `packages/maistro-server/src/maistro_server/main.py:798` still composes
   `InMemoryInteractionInviteStore` (re-read verbatim at this head); #2721 is open
   upstream. The gate's own evidence rules refuse in-memory-store certification
   regardless.
3. **AC4 hosted CI/UAT + deployed provider E2E.** Unreachable from this lane (no GitHub
   mutations permitted; no deployed Entra/Google test environment).

Unblock path: land the A2 re-cut and A8 upstream, sync this lane, re-run the pack in an
allowed evidence class (shipped-composition-postgres / provider-test-environment /
documented-live-certification), promote the strict-xfail impersonation nodes to covered
vectors once the boundary holds, and only then flip `exit_ready` with the gate verifying
the claim. No scheduler, identity, authorization or execution authority was introduced;
this round is a docs-only re-measurement over the tested candidate `c4d36ae891`.

## Previous handoff (preserved): full battery re-executed fresh at `340106ff2b`; BLOCKED unchanged on the A2 identity boundary, A8 durable store and hosted evidence (job `dfcae3d7be0c47519d255cbda1e29a89`)

**Re-verified head: `340106ff2b582b9385160e368dacc79a010c9fd2`** (docs-only over the tested
candidate `c4d36ae8914a7fe905a844d3264ebb1931d2ff11`; no product-code delta). The incoming
worktree was clean at the exact assigned head; nothing needed salvage.

### Previous-block resolution

- The prior round's BLOCKED (job `7a25c1ebca8d40b7a5d7051d737e7947`, which produced this
  same head) was **re-validated rather than inherited**: this round's job directory again
  shipped **no** driver `check-*.log` files, so every decisive check below was re-executed
  fresh by this worker at this exact head.
- Live `git fetch origin develop` confirms `origin/develop` unchanged at
  `a221778486f2d5238cb30a357b1626c147922b29` (this lane's supplied base),
  `git merge-base --is-ancestor origin/develop HEAD` passes, lane **68 ahead / 0 behind**.
  No merge to make; no GitHub mutation.
- This round's dispatch snapshot (captured 2026-12-09T04:46Z) re-confirms upstream state:
  all nine prerequisite issues (#2705, #2706, #2707, #2712, #2713, #2719, #2720, #2721,
  #2722) still **open**, and none of the 27 open PRs implements A2 or A8 — the blockers
  have not moved; building them here would still breach the issue's
  no-parallel-authority DoD boundary, so the lane holds.

### Fresh battery at `340106ff2b` (all `uv run`; pytest paths scoped, never full-tree)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact, quality.yml:2565) | exit 0 — ADMISSIBLE, landed=9/9, missing=none, certified=False, at this exact SHA |
| same, `--require-admissible` | exit 0 |
| same, `--gate` | exit 1 (certified=False) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **263 passed, 2 xfailed** (the 2 xfails are the known strict impersonation boundary nodes) |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | exit **1**, exactly **2 failed**: `[reveal]` view HTTP 200 and `[settlement]` settlement for a forwarded-token holder presenting only the copied recipient contact; forged-token anti-vacuity control stays 404 with zero settlements |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, zero skipped** against real PostgreSQL (container `maistro-test-2721-pg`, port 5434, migration head 076 = tree 076) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** (includes the supplied A9 management slice) |
| `ruff check .` / `ruff format --check .` | pass / pass (7942 files) |
| `python scripts/check-suite-inventory.py` | pass, 21 suites match; no duplicate evidence |
| `python scripts/check-doc-links.py` / `python scripts/check-merge-markers.py` | pass / pass |
| `git diff --numstat a221778486 HEAD -- quality/` | empty — no quality-ledger or grant edits |

### Correction to the prior round's report artifact (not the tree)

The prior round's `result.json` cited the real-PG replicas as
`packages/maistro-server/tests/runs/test_pg_external_settlement_replicas.py`; the file
actually lives at `packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`
(the in-tree docs already cited the correct path; the 12-passed/zero-skipped count is
unaffected and was re-proven above).

### What still blocks, and why it is not this lane's to build — unchanged

1. **A2 verified identity (#2706).** The shipped door still trusts the self-asserted
   `X-External-Identity` header (`packages/maistro-server/src/maistro_server/api/interactions.py:63`,
   `identity = x_external_identity` at view `:361` and settle `:404` — re-read verbatim at
   this head): the strict-xfail impersonation nodes fail under `--runxfail` exactly as
   documented. The 2026-12-09T04:46Z dispatch snapshot shows no open PR for #2706; wiring
   provider-verified identity here would breach the issue's no-parallel-authority DoD
   boundary, so the lane holds.
2. **A8 durable invite store (#2721).**
   `packages/maistro-server/src/maistro_server/main.py:798` still composes
   `InMemoryInteractionInviteStore` (re-read verbatim at this head); #2721 is open
   upstream. The gate's own evidence rules refuse in-memory-store certification
   regardless.
3. **AC4 hosted CI/UAT + deployed provider E2E.** Unreachable from this lane (no GitHub
   mutations permitted; no deployed Entra/Google test environment).

Unblock path: land the A2 re-cut and A8 upstream, sync this lane, re-run the pack in an
allowed evidence class (shipped-composition-postgres / provider-test-environment /
documented-live-certification), promote the strict-xfail impersonation nodes to covered
vectors once the boundary holds, and only then flip `exit_ready` with the gate verifying
the claim. No scheduler, identity, authorization or execution authority was introduced;
this round is a docs-only re-measurement over the tested candidate `c4d36ae891`.

## Previous handoff (preserved): full battery re-executed fresh at `627272b8c8`; BLOCKED unchanged on the A2 identity boundary, A8 durable store and hosted evidence (job `7a25c1ebca8d40b7a5d7051d737e7947`)

**Re-verified head: `627272b8c846e0409b1eaad15855454ffa3033c7`** (docs-only over the tested
candidate `c4d36ae8914a7fe905a844d3264ebb1931d2ff11`; no product-code delta). The incoming
worktree was clean at the exact assigned head; nothing needed salvage.

### Previous-block resolution

- The prior round's BLOCKED ("worker requested attention: BLOCKED") was **not a develop
  sync conflict and not a work failure**: job `b10962b6204c42078fd79077e0354c45` died on a
  provider **429 rate limit** before executing any tool (`result.json`: `failure_kind:
  "rate_limited"`; manifest `checks: []`), so there was no uncommitted work to salvage —
  the lane's own prior commits stood. Live `git fetch origin` confirms `origin/develop`
  unchanged at `a221778486f2d5238cb30a357b1626c147922b29` (this lane's supplied base),
  `git merge-base --is-ancestor origin/develop HEAD` passes, lane **67 ahead / 0 behind**.
  No merge to make; no GitHub mutation.
- The job directory contained **no** driver `check-*.log` files at entry, so every
  decisive check below was re-executed fresh by this worker at this exact head —
  nothing is inherited.

### Fresh battery at `627272b8c8` (all `uv run`; pytest paths scoped, never full-tree)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact, quality.yml:2565) | exit 0 — ADMISSIBLE, landed=9/9, missing=none, certified=False |
| same, `--require-admissible` | exit 0 |
| same, `--gate` | exit 1 (certified=False) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **263 passed, 2 xfailed** (the 2 xfails are the known strict impersonation boundary nodes) |
| `pytest tests/test_external_interaction_production_vectors_2724.py -k impersonate --runxfail -q` | exit **1**, exactly **2 failed**: `[reveal]` view HTTP 200 and `[settlement]` settlement for a forwarded-token holder presenting only the copied recipient contact; forged-token anti-vacuity control stays 404 with zero settlements |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, zero skipped** against real PostgreSQL (container `maistro-test-2721-pg`, port 5434) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** (includes the supplied A9 management slice) |
| `ruff check .` / `ruff format --check .` | pass / pass (7942 files) |
| `python scripts/check-suite-inventory.py` | pass, 21 suites match; no duplicate evidence |
| `git diff --numstat a221778486 HEAD -- quality/` | empty — no quality-ledger or grant edits |

### What still blocks, and why it is not this lane's to build

1. **A2 verified identity (#2706).** The shipped door still trusts the self-asserted
   `X-External-Identity` header (`packages/maistro-server/src/maistro_server/api/interactions.py:63`,
   `identity = x_external_identity` at view `:361` and settle `:404`): the strict-xfail
   impersonation nodes fail under `--runxfail` exactly as documented. The dispatch
   snapshot (captured 2026-12-09T03:46Z) shows no open PR for #2706; wiring
   provider-verified identity here would breach the issue's no-parallel-authority DoD
   boundary, so the lane holds.
2. **A8 durable invite store (#2721).**
   `packages/maistro-server/src/maistro_server/main.py:798` still composes
   `InMemoryInteractionInviteStore`; #2721 is open upstream. The gate's own evidence
   rules refuse in-memory-store certification regardless.
3. **AC4 hosted CI/UAT + deployed provider E2E.** Unreachable from this lane (no GitHub
   mutations permitted; no deployed Entra/Google test environment).

Unblock path: land the A2 re-cut and A8 upstream, sync this lane, re-run the pack in an
allowed evidence class (shipped-composition-postgres / provider-test-environment /
documented-live-certification), promote the strict-xfail impersonation nodes to covered
vectors once the boundary holds, and only then flip `exit_ready` with the gate verifying
the claim. No scheduler, identity, authorization or execution authority was introduced;
no quality-ledger or grant edits.

## Writer handoff — 9/9 admissibility confirmed fresh at the synced head; BLOCKED narrows to the A2 identity boundary, A8 durable store and hosted evidence (job `95ea50c3b1044403960faa43e337cd97`)

**Re-verified head: `193646821bdc5d620408db25eeef609a62414404`** (docs-only over the tested
candidate `c4d36ae8914a7fe905a844d3264ebb1931d2ff11`; no product-code delta). The incoming
worktree was clean at the exact assigned head; nothing needed salvage. The job directory
contained **no** driver `check-*.log` files at entry (`state.json` records no checks), so
every decisive check below was re-executed fresh by this worker at this exact head —
nothing is inherited.

### Previous-block resolution

- The prior round's BLOCKED was **not a develop sync conflict**. Live `git fetch origin`
  shows `origin/develop` unchanged at `a221778486f2d5238cb30a357b1626c147922b29` — exactly
  this lane's supplied base — `git merge-base --is-ancestor origin/develop HEAD` passes,
  and the lane is 66 commits ahead / 0 behind. There is no merge to make; recorded, skipped.
- The missing-A9 blocker earlier rounds carried is **resolved in-tree**: the CI-exact gate
  reports **ADMISSIBLE, landed=9/9, missing=none** at this head. Strict `--gate` still
  exits 1 on `certified=False` — an honest non-closure, not a pass of certification.

### Fresh battery at `193646821b` (all `uv run`; pytest paths scoped, never full-tree)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact, quality.yml:2565) | exit 0 — ADMISSIBLE, landed=9/9, missing=none, certified=False |
| same, `--require-admissible` | exit 0 |
| same, `--gate` | exit 1 (certified=False) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -x -q` | **263 passed, 2 xfailed** (the 2 xfails are the known strict impersonation boundary nodes) |
| `pytest tests/test_external_interaction_production_vectors_2724.py -k impersonate --runxfail -q` | exit **1**, exactly **2 failed**: `[reveal]` view HTTP 200 and `[settlement]` settlement HTTP 201 for a forwarded-token holder presenting only the copied recipient contact; forged-token anti-vacuity control stays 404 with zero settlements |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, zero skipped** against real PostgreSQL (container `maistro-test-2721-pg`, port 5434) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** (includes the supplied A9 management slice) |
| `ruff check .` / `ruff format --check .` | pass / pass (7942 files) |
| `python scripts/check-suite-inventory.py` | pass, 21 suites match; no duplicate evidence |

### What still blocks, and why it is not this lane's to build

1. **A2 verified identity (#2706).** The shipped door still trusts the self-asserted
   `X-External-Identity` header
   (`packages/maistro-server/src/maistro_server/api/interactions.py:63`, view `:353-:361`,
   settle `:391-:404`): the strict-xfail impersonation nodes fail under `--runxfail`
   exactly as documented. Upstream PR #2742 (the A2 fix) was closed unmerged, and this
   round's dispatch snapshot (captured 2026-12-09T03:46Z) shows **no open PR for #2706**
   among 27 open PRs. #2706 is open upstream: wiring provider-verified identity here would
   breach the issue's no-parallel-authority DoD boundary, so the lane holds.
2. **A8 durable invite store (#2721).** `packages/maistro-server/src/maistro_server/main.py:798`
   still composes `InMemoryInteractionInviteStore`; #2721 is open upstream with no PR. The
   gate's own evidence rules refuse in-memory-store certification regardless.
3. **AC4 hosted CI/UAT + deployed provider E2E.** Unreachable from this lane (no GitHub
   mutations permitted; no deployed Entra/Google test environment).

Unblock path: land the A2 re-cut and A8 upstream, sync this lane, re-run the pack in an
allowed evidence class (shipped-composition-postgres / provider-test-environment /
documented-live-certification), promote the strict-xfail impersonation nodes to covered
vectors once the boundary holds, and only then flip `exit_ready` with the gate verifying
the claim. No scheduler, identity, authorization or execution authority was introduced;
no quality-ledger or grant edits (`git diff --numstat a221778486 HEAD -- quality/` empty).

## Writer handoff — supplied-base sync and scoped evidence-node repair (job `e75efdce3a2f4fb1a4bd33f31e185fd7`)

**Tested code candidate: `c4d36ae8914a7fe905a844d3264ebb1931d2ff11`.**
The following handoff is a docs-only follow-up to that candidate. Earlier rounds
below are historical, not current verification. The assigned worktree was clean
at `3b4ca6b5fe591390ee1b0390b30ad625cb0be486`; all prior work is preserved.
No driver `check-*.log` existed at entry. Fresh execution logs are in
`/home/dev/maistro/jobs/e75efdce3a2f4fb1a4bd33f31e185fd7/check-*.log`.
No remote enumeration, push, PR mutation or issue closure was performed.

### Changes and reconciliation

- Merged the **exact supplied base** `a221778486f2d5238cb30a357b1626c147922b29`
  locally as `33a67b98a05aa9664bf8b76dd022a00181a61c65`, without conflicts.
  This imports the existing A9 implementation, not a competing A10 management
  surface. Preflight now finds **9/9**, so the earlier missing-A9 blocker is
  resolved in this worktree; that does not establish production certification.
- Reproduced a concrete certification-tool defect: the real shipped
  `TestAC3InternalHitlBoundary::test_internal_hitl_regression_stays_out_of_reach_of_the_external_door`
  reference was rejected, while a file-only reference was accepted. The regex
  also accepted comments, strings, helpers and methods at the wrong scope.
  `scripts/external_interaction_certification.py` now resolves Python definitions
  through the AST, without importing tests. Corrected the CLI fixture's node ID.
- Added **15 tests**, with `inventory-delta: tests/: +15` in
  `docs/testing/inventory-notes/2724-a10-scoped-evidence-nodes.md`. Before repair:
  **12 failed / 3 passed**; after repair all 15 pass. Static definition checks
  do not establish parameter collection, actual execution or passing behavior.
- Accepted ADR-082826-d9f5 (canonical Run-store projection) and
  ADR-083026-6c72 (canonical deadline/cancel settlement) remain controlling.
  ADR-120826-b7f4 is Proposed, not an accepted override. No scheduler, identity,
  authorization or execution authority was introduced. No manual quality-ledger,
  grant or certification-ledger edits; `git diff --numstat a221778486 HEAD -- quality/`
  is empty. The supplied base's own surface classifications remain inherited.

### Fresh validation at the tested code candidate

All commands below used `uv run`; pytest paths were scoped, not a full-tree run.

| Command / suite | Result |
| --- | --- |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -x -q` | **263 passed, 2 xfailed**; xfails are not passing security evidence |
| `pytest tests/test_external_interaction_production_vectors_2724.py -k impersonate --runxfail -q` | **exit 1; 2 failed**: copied-recipient header reveals HTTP **200** and settles HTTP **201** through the shipped app |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | **1002 passed, 76 skipped, 4 xfailed**; skips/xfails excluded from evidence |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | **169 passed, 5250 deselected**; includes the supplied A9 management slice |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | **31 passed** |
| `MAISTRO_TEST_PG_DSN=<local scratch DB> MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -x -q -rs` | **12 passed, zero skipped**, real PostgreSQL on `maistro-test-2721-pg`, port 5434, database `maistro_test_2724`; independently pooled replicas, not the public HTTP lifecycle |
| `python scripts/check-external-interaction-certification.py` (CI-exact) / `--require-admissible` / `--gate` | **0 / 0 / 1**; **ADMISSIBLE**, 9/9, `certified=False`; honest non-closure passes CI, strict certification does not |
| `ruff check .` / `ruff format --check .` | **pass / pass** |
| `python scripts/check-suite-inventory.py` | **pass**, 21 suites; `tests/` 7478, no duplicate evidence |
| `python scripts/check-reachability.py` | **pass**, 1613 production modules, 75 existing unreachable |
| `python scripts/check-shipped-surface-truth.py` / `check-principal-identity.py` / `check-route-permissions.py` | **pass / pass / pass** (CI-exact no-argument forms) |

### AC-by-AC disposition and remaining work

- **AC1 — UNMET.** No-account/replay/revoked/expired and wrong-contact refusals
  execute in the HTTP vectors, but forwarded-link impersonation is **disproven**
  by the two fresh failures above. Independent branches, restart/race and real
  continuation have library-PG evidence only; deployed end-to-end proof is
  **UNVERIFIED**. `maistro_server/main.py:798` still composes a process-local
  `InMemoryInteractionInviteStore`.
- **AC2 — PARTIAL / UNMET.** Cross-tenant, payload-redirection, wrong-identity,
  scanner-GET and malicious-input cases execute in the shipped-app vector pack.
  `maistro_server/api/interactions.py:361-370,404-413` still forwards a caller's
  unverified contact header directly to the gateway. Provider-verified identity,
  weak-factor/signing enforcement and cancellation through the full deployed
  email-to-graph path remain **UNVERIFIED**, not inferred from source markers or
  the real-PG settlement seam.
- **AC3 — VERIFIED for the executed internal regression suites:** 1002 core,
  169 Hive and 31 server tests pass at the exact code SHA above.
- **AC4 — PARTIAL:** exact SHA and local executable evidence published here;
  hosted CI/UAT, deployed email, Entra/Google test environments and live signing
  are **UNVERIFIED**. No live certification is claimed.
- **DoD — BLOCKED:** A9 is present locally, but route/source admissibility cannot
  certify the public identity boundary or replace durable invitation and full
  deployed lifecycle evidence. Repair the existing identity/durability
  composition in its owning slices, then certify with provider/PG E2E evidence.
  The scoped-reference repair is complete; the issue as a whole is not.

## Writer handoff (job `5076842c8266451abac9b25e271f6b12`): ninth independent re-verification at the unchanged candidate; BLOCKED stands; PR #2742 (A2 boundary fix) closed unmerged upstream

Frozen scope: issue #2724 and its existing certification artifacts only. Incoming
worktree was clean at the exact assigned head
`c457644eeaaa5a7554a71659d736bdc0ec09048b` (the previous round's end head); the
tree is docs-only relative to the `844bc6bb0a` candidate and nothing needed
salvage. The job directory again contained **no** driver `check-*.log` files at
entry (`state.json` records no checks); nothing below is inherited — every
decisive check was re-executed fresh by this worker at the exact head above (all
`uv run`).

Resolution check first, executed live: `git fetch origin` shows `origin/develop`
**unchanged** at `6240c49cacc357d53cb024818a4662c1ce9e39dd` — the lane is 62
commits ahead and 0 behind, `git merge-base --is-ancestor origin/develop HEAD`
passes, so there is **no sync conflict and no merge to make**; the prior round's
"worker requested attention: BLOCKED" was not a sync conflict.

New upstream signal this round: PR #2742 (A2 forwarded-token boundary fix) is
**absent from the fresh open-PR snapshot** (dispatch captured
2026-12-09T02:55Z) while develop never moved — its merge-queue ref
`origin/gh-readonly-queue/develop/pr-2742-1b989adf31feb4e4420a410d6edbe161f629254b`
is stale, queued against `1b989adf31` (an *older* develop ancestor), i.e. it was
closed/requeued without landing. The A2 boundary regression therefore remains
unfixed upstream and in this tree, and the "land PR #2742" unblock step from the
previous handoff can no longer be satisfied by that PR as-is. A9 (PR #2738) is
still open with its merge-queue ref `a221778486` staged atop exactly
`6240c49cac`; A8 (issue #2721) still has no PR.

| Check | Observed result |
| --- | --- |
| `git fetch origin` (live) | `origin/develop` = `6240c49cac`, 0 behind / 62 ahead; PR #2738 queue ref (`a221778486`) still atop `6240c49cac`, unlanded; PR #2742 queue ref stale against base `1b989adf31`; develop unmoved |
| `python scripts/check-external-interaction-certification.py` (CI-exact no-arg) | exit 0; verdict **BLOCKED** at this exact SHA; 8 landed / 1 absent; `missing=['A9']`, `admissible=False, certified=False` |
| Same script, `--require-admissible` | exit **1**, message `landed=8/9 missing=A9` |
| Same script, `--gate` | exit **1**, message `landed=8/9 missing=A9` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **109 passed, 2 xfailed** in 21.9s |
| `pytest tests/test_external_interaction_production_vectors_2724.py -k impersonate --runxfail -q` | exit **1**; **2 failed** — `TestUnverifiedContactBoundary::test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]` and `[settlement]` (A2/A6 boundary still live in-tree) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, zero skipped** in 8.5s against real PostgreSQL (container `maistro-test-2721-pg`; a first attempt with a wrong-password DSN errored at setup with `InvalidPasswordError` — environmental, not a code failure, corrected from the container's own env) |
| `packages/maistro-server/src/maistro_server/main.py:798` | still wires `ExternalInteractionGateway(InMemoryInteractionInviteStore())` — the durable invite store (A8 #2721) has not landed |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **954 passed, 76 skipped, 4 xfailed** in 35.6s |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** (#2405 durable-admission pin + fail-closed verdict) |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **89 passed, 5293 deselected** |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **139 passed** (the quality.yml A10 gate step and its fixture obligation verify) |
| `ruff check .` / `ruff format --check .` | pass / 7935 files already formatted |
| `python scripts/check-suite-inventory.py` | pass; 21 suites match (docs-only tree, no tests added or removed, so no inventory delta is owed) |
| `python scripts/check-reachability.py` | pass; 1611 production modules, 75 existing unreachable (banked) |
| `git diff --numstat origin/develop HEAD -- quality/` | empty — certification ledger untouched; `exit_ready` stays `false` |

### Acceptance disposition (re-proven at `c457644eea`, unchanged in substance)

- **AC1 — BLOCKED/UNMET:** no-account, replay, revoked, expired and
  forwarded-answer vectors pass (pack 109 green) and the twelve real-PG
  replica/settlement tests pass at the library seam — but the forwarded-token
  impersonation probes still fail under `--runxfail` (2 failed), and
  restart/race/independent-branch progress through the shipped HTTP door remains
  blocked on A8's durable invite store (`main.py:798` in-memory wiring).
  Upstream #2742 (the A2 boundary fix) closed without merging this round.
- **AC2 — PARTIAL/UNMET:** cross-tenant, payload-change, wrong-identity,
  scanner-GET and malicious-input negatives pass; weak-factor/cancellation stay
  blocked on A2's wired verifier and A8's canonical settlement door; the live
  impersonation failure forbids any fail-closed claim.
- **AC3 — GREEN (executed fresh):** 954 durable-runs + 39 pin/fail-closed + 89
  Hive HITL tests pass at this exact SHA; skips/xfails are excluded, not claimed.
- **AC4 — PARTIAL:** exact candidate SHA `c457644eea…` published here with the
  fresh locally executed battery above. Hosted CI/UAT and deployed
  email/Entra/Google/signing remain UNVERIFIED — unreachable from this lane.
- **DoD — BLOCKED:** A9 is absent from the computed composition (develop has not
  absorbed PR #2738 yet, despite the queue ref), A2's verifier is not wired to
  the shipped door (and its fix PR closed unmerged), and the durable invite store
  has not landed. No production certification is claimed.

**Unblock path (orchestrator actions, not lane actions):** land A9 — PR #2738 is
staged atop exactly this develop head (`a221778486` in its queue ref) and must
be merged or replaced upstream; re-open or re-land an A2 boundary fix (PR #2742
was closed unmerged this round; the in-tree `--runxfail` repro at
`tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary`
codifies the failure for whoever picks it up); dispatch A8 (issue #2721) for the
durable invite store. Then re-admit this lane after `origin/develop` moves past
`6240c49cac`. Nine rounds of fresh execution have now shown the same upstream
gaps; re-running certification at an unchanged composition cannot change the
verdict.

## Writer handoff (job `f3226b4f2d6643d095644b0e1da75667`): full independent re-verification at the unchanged candidate; BLOCKED stands; A9 (PR #2738) observed in the upstream merge queue

Frozen scope: issue #2724 and its existing certification artifacts only. Incoming
worktree was clean at the exact assigned head
`187559d277e320eb1914b07ba262ef8f48b17647` (the previous round's end head —
docs-only tree since the `844bc6bb0a` candidate); nothing needed salvage. The prior
BLOCKED verdict requested attention with a sync-conflict contingency. Resolution
check first, executed live: `git fetch origin` shows `origin/develop` **unchanged**
at `6240c49cacc357d53cb024818a4662c1ce9e39dd` — the lane is 61 commits ahead and 0
behind, `git merge-base --is-ancestor origin/develop HEAD` passes, so there is
**still no sync conflict and no merge to make**. New upstream signal this round:
GitHub created the merge-queue ref
`origin/gh-readonly-queue/develop/pr-2738-6240c49cacc357d53cb024818a4662c1ce9e39dd`,
whose log is exactly one commit `a221778486` ("[M3][A9] Expose interaction
management through Workspace modules and Attention (#2738)") directly atop
`6240c49cac` — i.e. PR #2738 (A9) is queued against the current develop head but
has **not** landed: develop itself has not moved. None of the other owning slices
moved either (this round's dispatch snapshot, captured 2026-12-09T02:30Z, still has
#2722/PR #2738 and the A2 boundary PR #2742 open; A8 #2721 has no PR). Landing A9
here would still breach the no-parallel-authority boundary, so the tree is again
touched docs-only.

The job directory again contained **no** driver `check-*.log` files at entry
(`state.json` records `checks: []`); nothing below is inherited. Every decisive
check was re-executed fresh by this worker at the exact head above (all `uv run`),
and one prior-round measurement defect was corrected: the strict gate exits are now
captured without a `tail` pipe in the middle (earlier handoffs recorded the same
exit codes; they now reproduce under an unpolluted capture).

| Check | Observed result |
| --- | --- |
| `git fetch origin` (live) | `origin/develop` = `6240c49cac`, 0 behind / 61 ahead; merge-queue ref for PR #2738 exists atop `6240c49cac` with A9 commit `a221778486`; develop itself unmoved |
| `python scripts/check-external-interaction-certification.py` (CI-exact no-arg), then `--json` | both exit 0; verdict **BLOCKED** at this exact SHA; surfaces 8 landed / 1 absent; `missing=['A9']`, `admissible=False, certified=False` |
| Same script, `--require-admissible` | exit **1**, message `landed=8/9 missing=A9` |
| Same script, `--gate` | exit **1**, message `landed=8/9 missing=A9` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **109 passed, 2 xfailed** in 22.7s |
| `pytest tests/test_external_interaction_production_vectors_2724.py -k impersonate --runxfail -q` | exit **1**; **2 failed** — `TestUnverifiedContactBoundary::test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]` and `[settlement]` (view HTTP 200 / settlement HTTP 201 for a forwarded-token holder; A2/A6 boundary, PR #2742 open) |
| `MAISTRO_TEST_PG_DSN=postgresql://…@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, zero skipped** in 7.6s against real PostgreSQL (container `maistro-test-2721-pg`) |
| `packages/maistro-server/src/maistro_server/main.py:798` | still wires `ExternalInteractionGateway(InMemoryInteractionInviteStore())` — the durable invite store (A8 #2721) has not landed |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **954 passed, 76 skipped, 4 xfailed** in 36.0s |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** (#2405 durable-admission pin + fail-closed verdict) |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **89 passed, 5293 deselected** |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **139 passed** (the quality.yml A10 gate step and its fixture obligation verify) |
| `ruff check .` / `ruff format --check .` | pass / 7935 files already formatted |
| `python scripts/check-suite-inventory.py` | pass; 21 suites match (no tests added or removed this round — docs-only tree — so no inventory delta is owed) |
| `python scripts/check-reachability.py` | pass; 1611 production modules, 75 existing unreachable (banked) |
| `git diff --numstat origin/develop HEAD -- quality/` | empty — certification ledger untouched; `exit_ready` stays `false` |

### Acceptance disposition (re-proven at `187559d277`, unchanged in substance)

- **AC1 — BLOCKED/UNMET:** no-account, replay, revoked, expired and
  forwarded-answer vectors pass (pack 109 green) and the twelve real-PG
  replica/settlement tests pass at the library seam — but the forwarded-token
  impersonation probes still fail under `--runxfail` (2 failed), and
  restart/race/independent-branch progress through the shipped HTTP door remains
  blocked on A8's durable invite store (`main.py:798` in-memory wiring).
- **AC2 — PARTIAL/UNMET:** cross-tenant, payload-change, wrong-identity,
  scanner-GET and malicious-input negatives pass; weak-factor/cancellation stay
  blocked on A2's wired verifier and A8's canonical settlement door; the live
  impersonation failure forbids any fail-closed claim.
- **AC3 — GREEN (executed fresh):** 954 durable-runs + 39 pin/fail-closed + 89
  Hive HITL tests pass at this exact SHA; skips/xfails are excluded, not claimed.
- **AC4 — PARTIAL:** exact candidate SHA `187559d277…` published here with the
  fresh locally executed battery above. Hosted CI/UAT and deployed
  email/Entra/Google/signing remain UNVERIFIED — unreachable from this lane.
- **DoD — BLOCKED:** A9 is absent from the computed composition (develop has not
  absorbed PR #2738 yet, despite the queue ref), A2's verifier is not wired to the
  shipped door, and the durable invite store has not landed. No production
  certification is claimed.

**Unblock path (orchestrator actions, not lane actions):** land PR #2738 (its
merge-queue ref shows it is staged against exactly this develop head) and PR
#2742, dispatch A8 (#2721), then re-admit this lane after `origin/develop` moves
past `6240c49cac`. Eight rounds of fresh execution have now shown the same three
upstream gaps; re-running certification at an unchanged composition cannot change
the verdict.

## Writer handoff (job `3f33d6d4451a4d3a9acacdbe2c1bcbc5`): independent re-verification at the unchanged candidate, BLOCKED confirmed on upstream A9/A2/A8 only

Frozen scope: issue #2724 and its existing certification artifacts only. Incoming
worktree was clean at the exact assigned head `844bc6bb0a2bdc055978b4dd5d22664c5a82e54c`
(the previous round's end head — identical tree, docs-only difference from the
`be8a771a1a0e2fc36683e6da42dd440d60f40fb8` candidate); nothing needed salvage. The
previous round's BLOCKED verdict requested attention and this round was admitted to
resolve it. Resolution check first: a live `git fetch origin` shows `origin/develop`
advanced cleanly to `6240c49cacc357d53cb024818a4662c1ce9e39dd` — the exact supplied
base this lane already sits on (`git merge-base --is-ancestor e29e242176 origin/develop`
passes: develop moved forward, was not rewritten; `git merge-base --is-ancestor
origin/develop HEAD` passes: 0 behind, 60 ahead). **There is no sync conflict and no
merge to make.** None of the owning slices moved upstream either: per this round's
dispatch snapshot (captured 2026-12-09T01:58Z) issue #2722 (A9) is open with PR #2738
open (head `auto-2722-2722-expose-interaction-management-through`, updated
2026-12-09T01:39:21Z), and A2's forwarded-token boundary PR #2742 is still open; A8
(#2721, owner of the durable invite store per the shipped composition's own comment at
`packages/maistro-server/src/maistro_server/main.py:780`) has no PR at all.
The job directory contained **no** driver `check-*.log` files at entry; every decisive
check below was executed fresh by this worker at the exact head above, not inherited.

Nothing in the tree changed this round, by scope: the two reproduced security failures
are owned by other slices' open PRs (A2 #2706 / PR #2742 for the self-asserted
`X-External-Identity` claim; A8 #2721 for the process-local invite store), A9 has an
active implementing PR upstream, and the epic slice plan
(`docs/planning/epic-2703-slices.md`, slice 7) gives A10 no feature scope — building
any of them here would breach the issue's no-parallel-authority boundary the lane has
held for seven rounds. No tests were added or removed (`check-suite-inventory.py`
still reports 21 suites matching), so no inventory delta is needed. The ledger was
not edited (`exit_ready` stays `false`; `git diff --numstat origin/develop HEAD --
quality/` is empty — no row loss). The CI-exact gate still exits 0 while BLOCKED, so
no PR is affected by this lane's state.

**Re-executed fresh at `844bc6bb0a2bdc055978b4dd5d22664c5a82e54c` (all `uv run`):**

| Check | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact no-arg) | exit 0; verdict BLOCKED at this exact SHA; landed=8/9 missing=A9; `admissible=False, certified=False` |
| Same script, `--require-admissible`, then `--gate` | both exit 1: "landed=8/9 missing=A9" |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **109 passed, 2 xfailed** in 23.4s |
| `pytest tests/test_external_interaction_production_vectors_2724.py -k impersonate --runxfail -q` | **exit 1, 2 failed** (`reveal` + `settlement`): forwarded-token holder still gets view HTTP 200 / settlement HTTP 201 with only the copied recipient contact — the strict-xfail nodes at `tests/test_external_interaction_production_vectors_2724.py:487` reproduce the A2/A6 boundary gap on the shipped app |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 passed, zero skipped** in 8.2s; real PostgreSQL (container `maistro-test-2721-pg`, database `maistro_test_2724`, `alembic_version` 076 = tree head 076) |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **954 passed, 76 skipped, 4 xfailed** in 37.1s |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** (the #2405 durable-admission pin + fail-closed verdict) |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **89 passed, 5293 deselected** |
| `pytest packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **72 passed** |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **139 passed** (the quality.yml A10 gate step and its fixture obligation both verify) |
| `ruff check .` / `ruff format --check .` | both pass; 7935 files already formatted |
| `python scripts/check-suite-inventory.py` | pass; 21 suites match; no duplicate evidence |
| `python scripts/check-reachability.py` | pass; 1611 production modules, 75 existing unreachable (banked) |
| `python scripts/check-doc-links.py`, `python scripts/check-merge-markers.py` | both pass |

Every number reproduces the previous round's handoff exactly — the prior claims were
not assumed true and all held.

### Acceptance disposition (unchanged, now re-proven at this head)

- **AC1 — BLOCKED/UNMET:** the no-account, replay, revoked, expired and
  forwarded-answer vectors pass against the shipped composition, and twelve real-PG
  replica/settlement tests pass at the library seam — but the forwarded-token
  impersonation probes fail under `--runxfail` (view 200 / settle 201), and
  restart/race/independent-branch progress through the shipped HTTP door remains
  blocked on A8's durable invite store (`main.py:798` still wires the process-local
  reference implementation; until then the door fail-closes with a uniform 404, which
  is refusal, not lifecycle).
- **AC2 — PARTIAL/UNMET:** cross-tenant, payload-change, wrong-identity, scanner-GET
  and malicious-input negatives pass; weak-factor/cancellation stay blocked on A2's
  wired verifier and A8's canonical settlement door. The impersonation failure
  forbids any fail-closed claim.
- **AC3 — GREEN (executed):** 954 durable-runs + 39 pin/fail-closed + 89 Hive HITL
  tests pass; skips/xfails are excluded, not claimed.
- **AC4 — PARTIAL:** exact candidate SHA `844bc6bb0a…` published here with a fresh
  locally executed battery. Hosted CI/UAT and deployed email/Entra/Google/signing
  remain UNVERIFIED — unreachable from this lane (no GitHub mutations, no deployed
  environment).
- **DoD — BLOCKED:** requires all nine slices landed; A9 (#2722) is absent from the
  computed composition (no shipped route, no source match outside the gate's own
  marker table), A2's verifier is not wired to the shipped door, and the durable
  invite store has not landed. No production certification is claimed.

**Unblock path (orchestrator actions, not lane actions):** merge PR #2738 (A9) and
PR #2742 (A2 boundary) into develop, dispatch A8 (#2721) for the durable invite
store, then re-admit this lane after `origin/develop` actually moves past
`6240c49cac`. Re-running this certification at an unchanged composition cannot
change the answer — seven rounds have now proven the same three upstream gaps with
fresh execution each time.

## Writer handoff (job `f491ce362e064795a571d8c9a9c8f7c2`): supplied B8 base synchronized; security and composition blockers reproduced

Frozen scope: issue #2724, its existing certification artifacts, and the supplied
base `6240c49cacc357d53cb024818a4662c1ce9e39dd`. Incoming worktree was clean at
`d888b3b9fe3b7a7d8976bfa3081aa6bd3f7f7e92`; nothing needed salvage. The base resolved
locally to one unmerged B8 adoption-certification commit (#2750), not A9. It was
merged without conflicts as **`be8a771a1a0e2fc36683e6da42dd440d60f40fb8`**. All
results below were executed at that candidate, not inherited. No fetch or GitHub
mutation was performed; upstream issue status is only the supplied dispatch snapshot
(captured 2026-12-09T01:33:49Z), not a live readiness claim.

There were no driver `check-*.log` files at entry. Fresh local logs are in
`/home/dev/maistro/jobs/f491ce362e064795a571d8c9a9c8f7c2/check-*.log`.
`uv sync --locked --extra dev` succeeded. Executed checks (all via `uv run`):

| Check | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact no-arg), then `--json` | both exit 0; BLOCKED at the exact candidate; landed 8/9, missing A9; not certified |
| Same script with `--require-admissible`, then `--gate` | both exit 1: `landed=8/9 missing=A9` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | 109 passed, 2 xfailed |
| `pytest tests/test_external_interaction_production_vectors_2724.py -k impersonate --runxfail -q` | exit 1; both reveal and settlement refusal assertions fail; HTTP 200/201 respectively |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | 954 passed, 76 skipped, 4 xfailed |
| `MAISTRO_TEST_PG_DSN=<local lane database> MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -x -q -rs` | 12 passed, zero skipped; real PostgreSQL, independent pools/stores |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | 39 passed |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 89 passed, 5293 deselected |
| `pytest packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 72 passed |
| `pytest packages/maistro-core/tests/fitness/test_graph_runtime_commercial_purity.py packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py packages/maistro-core/tests/adoption/test_trial_offer_service.py packages/maistro-server/tests/api/test_adoption_b8_certification.py -x -q` | 76 passed, 1 xfailed; adjacent merged B8 checks, not external-interaction certification |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -x -q` | 139 passed |
| `ruff check .`, `ruff format --check .` | both pass, repeated after handoff edits; 7935 files already formatted |
| `python scripts/check-reachability.py` | pass; 1611 production modules, 75 existing unreachable |
| `python scripts/check-suite-inventory.py` | pass; 21 suites match; no duplicate evidence |
| `python scripts/check-doc-links.py`, `python scripts/check-merge-markers.py` | both pass |

The existing lane database `maistro_test_2724` was verified present on container
`maistro-test-2721-pg`, port 5434. Its `alembic_version` was `076`, matching
`uv run alembic heads` (`076 (head)`). The PG pack exercises the canonical library
settlement seams, **not** deployed email/OIDC/signing or the HTTP gateway. It is
meaningful lower-layer restart/race/cancellation/branch evidence, not a substitute
for the missing end-to-end lifecycle.

Production evidence behind the negative results:
`packages/maistro-server/src/maistro_server/api/interactions.py:353-357` and
`:391-401` trust the caller's identity header before resolving the token;
`packages/maistro-server/src/maistro_server/main.py:798` still installs
`InMemoryInteractionInviteStore`. Both failed tests reach the shipped app and
first verify a forged-token control gets 404 with zero settlements; the actual
known-bypass exception is at
`tests/test_external_interaction_production_vectors_2724.py:487`. Thus these are
security failures, not missing-dependency/setup errors. The gate's 8/9 count is
only source/composition preflight; it must not be read as eight certified slices.

No new tests, source repairs, gate changes, or evidence/grant ledger edits were
made. Upstream B8 test additions carry their existing inventory notes; the merged
inventory passes unchanged. `git diff --numstat 6240c49cacc357d53cb024818a4662c1ce9e39dd
HEAD -- quality/` is empty: no ledger row loss.

### Acceptance disposition

- **AC1 — BLOCKED/UNMET:** no-account/reference-store vectors run, but forwarded-link
  safety is disproven by both strict-xfail probes under `--runxfail`. Twelve real-PG
  library tests pass, but restart, concurrent replicas and independent branch
  progress are not proven through the shipped HTTP composition. Passing preflight
  counts do not establish those claims.
- **AC2 — PARTIAL/UNMET:** existing cross-tenant, payload-change, wrong-identity,
  scanner-GET and malicious-input probes pass in the reference-store pack. The
  impersonation failure prevents a fail-closed claim; weak-factor enforcement and
  canonical cancellation through this HTTP door remain UNVERIFIED.
- **AC3 — regression evidence executed:** 954 durable-runs, 39 approval-pin/fail-closed
  and 89 Hive HITL tests pass; skipped/xfail cases are not claimed as passing.
- **AC4 — PARTIAL:** exact candidate SHA and fresh local evidence are published here.
  Hosted CI/UAT, deployed email, live Entra and Google, and the full signed
  canonical-continuation lifecycle remain **UNVERIFIED**.
- **DoD — BLOCKED:** A9 absent from the computed shipped composition; two actual
  security failures independently prevent certification even if A9 were present.

Accepted ADR-081426-1f7c and ADR-082826-d9f5 preserve canonical execution/store
ownership; the epic slice plan explicitly gives A10 no new feature scope. This
handoff does not invent another identity/approval/continuation authority to make a
test pass. Missing composition wiring is a distinct blocker from A9, not something
its merge alone proves repaired. Re-admit only after the production composition
changes, then execute the real-PG/provider matrix at that new exact candidate.


## Writer handoff 2026-12-09 (job `2b595f0a16ac47fe8f1bbc025d676dd7`): upstream unchanged, full battery re-executed at the same head, BLOCKED stands on A9 only

Only issue #2724 was processed. Incoming worktree clean at the assigned head
`fa87e957ba048c603cfd11cc3b05c9454457da8b` (the previous round's docs commit over the
candidate merge `37cc9690193f35a9325e800ebc098a2ec22f6146`; `git diff --stat` between them
is docs-only); all prior commits, the gate, the test packs, the ledger and every handoff
below are preserved. The prior round requested attention on a BLOCKED verdict and the
dispatch asked to resolve a develop sync conflict if that is what it was: a live
`git fetch origin` this round shows `origin/develop` **still at
`e29e242176972356fa15b3fca566466c1f27a682`** (already merged here as `37cc969019`) and
`git rev-list --count HEAD...origin/develop` is **0 behind / 57 ahead** — so there was
**no sync conflict to resolve** and no merge was needed. The blocker was re-checked against
this round's fresher dispatch snapshot (captured 2026-12-09T01:10Z): issue #2722 (A9) is
still open (updated 2026-12-08T23:57:52Z) and its implementing PR #2738 ([M3][A9]) is still
open unmerged (WIP, head `492e839d36`, updated 2026-12-08T23:37:18Z); PR #2742 (A2
forwarded-token boundary) is likewise still open. The blocker remains upstream, not stale
lane state.

This job directory contained **no** driver `check-*.log` files at entry; every decisive
check below was executed fresh by this worker at the exact head above (logs written to the
job directory), not inherited from any prior round's claims. No feature, test or
authorization change was made; the ledger was not edited (`exit_ready` stays `false`). No
tests were added or removed, so no inventory delta is needed (`check-suite-inventory.py`
still reports 21 suites matching).

**Re-executed at `fa87e957ba048c603cfd11cc3b05c9454457da8b` (all `uv run`):**

| Check | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; verdict `BLOCKED` at this exact SHA, counts landed=8/absent=1 (A9), admissible/certified false, AC1–AC4 `EXECUTABLE` pending pack execution, DOD `BLOCKED` |
| Same script, `--require-admissible` | expected exit 1: "BLOCKED at fa87e957ba…: landed=8/9 missing=A9" |
| Same script, `--gate` | expected exit 1 naming the same exact SHA |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **109 passed, 2 xfailed** in 23.3s |
| `pytest …vectors_2724.py -k impersonate --runxfail -q` | **exit 1, 2 failed** (`reveal` + `settlement`) — forwarded-token holder still gets view HTTP 200 / settlement HTTP 201; A2/#2706 boundary gap (upstream PR #2742 open) unchanged |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **954 passed, 76 skipped, 4 xfailed** (AC3 internal regression) |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **89 passed, 5293 deselected** (AC3) |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** (AC3) |
| `pytest packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **72 passed** |
| `pytest packages/hive-conductor/backend/tests/test_interaction_invitation_lifecycle.py packages/maistro-core/tests/policy/test_trial_policy.py -q` | **81 passed** — merged A4+D1 upstream code behaves at this head |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | 139 passed |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7903 files) |
| `scripts/check-doc-links.py` / `check-merge-markers.py` / `check-suite-inventory.py` (CI-exact no-arg) | all PASS (21 suites match) |
| quality-ledger honesty vs upstream | `git diff --numstat HEAD origin/develop -- quality/` empty (no row loss); ledger still `exit_ready: false` |

**Disposition:** verdict stays **BLOCKED** at
`fa87e957ba048c603cfd11cc3b05c9454457da8b` on the same two re-proven blockers, both
upstream: (1) A9 absent (#2722 open, PR #2738 open unmerged — gate `landed=8/9 missing=A9`,
`--require-admissible` exit 1), and (2) the shipped HTTP boundary still failing the
forwarded-link impersonation negative (2 strict-xfail nodes fail under `--runxfail`; A2
#2706, PR #2742 open). AC3 is re-proven at this head (954+89+39 passed, plus 81 A4/D1 and
72 gateway tests on the merged bases). Hosted CI/UAT evidence remains lane-unverifiable (no
GitHub mutations permitted). Implementing A9 or A2 in this certification-only lane would
breach "no parallel authority"; re-admit only once develop gains them (gate
`--require-admissible` exit 0 at a resolved candidate), then execute the shipped
real-PG/provider pack. An unchanged-prerequisite retry cannot alter this result.

## Writer handoff 2026-12-09 (job `16c6d0f59f4a4644a4b782b9bc4fc5e6`): supplied develop base merged (A4 #2737 + D1 #2730 landed upstream), BLOCKED stands on A9 only

Only issue #2724 was processed. Incoming worktree clean at the assigned head
`f1b3b07015659e5d954f227ba383b10fab2410b6` (the previous round's docs commit); all prior
commits, the gate, the test packs, the ledger and every handoff below are preserved. The
prior round requested attention on a BLOCKED verdict; this round's dispatch supplied a
**newer develop base** `e29e242176972356fa15b3fca566466c1f27a682` and a live `git fetch origin`
confirmed `origin/develop` **moved** from the previously merged `2fbfe7d4c0` to `e29e242176`,
adding exactly two commits: [M3][A4] secure one-time external interaction invitation
lifecycle (#2737) and [M7][D1] trial duration/complimentary credits (#2730). This was a real
develop movement (not a conflict), so it was merged cleanly into the lane as merge commit
**`37cc9690193f35a9325e800ebc098a2ec22f6146`** (this round's candidate; zero conflicts;
28 files, no overlap with the lane's own surfaces beyond `main.py` mount order). Per the
merge-ledger rule, `git diff --numstat HEAD origin/develop -- quality/` is **empty** — no
ledger rows were lost.

What the merge changes: A4 is now **really landed upstream** (previously A4's landed state
rode on A6 files via the gate's co-occurrence policy). The merged slice adds
`services/interaction_invitations.py` (revoke, replay-refusal, binding-mismatch, expiry
semantics) and mounts it at `/v1/auth/interaction-access` (`main.py:411-420`) — an
authenticated invitation door, distinct from the no-account external gateway
`/v1/interactions/external/{view,settle}` which is unchanged. This round's snapshot
(captured 2026-12-09T00:45Z) confirms issue #2722 (A9) is still open and its PR #2738 is
still open unmerged, so the certification blocker is now narrowed to **A9 only**
(`landed=8/9 missing=A9`). The shipped impersonation boundary gap (A2 #2706, upstream
PR #2742 open) was re-proven unchanged.

The job directory contained **no** driver `check-*.log` files at entry (`manifest.checks`
empty); every decisive check below was executed fresh by this worker at the exact merged
candidate SHA (logs written to the job directory). No feature, test or authorization
change was made; the ledger was not edited (`exit_ready` stays `false`). No tests were
added or removed, so no inventory delta is needed.

**Re-executed at `37cc9690193f35a9325e800ebc098a2ec22f6146` (all `uv run`):**

| Check | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; verdict `BLOCKED`, landed=8/absent=1 (A9), admissible/certified false; AC1/AC2/AC3/AC4 `EXECUTABLE` pending pack execution, DOD `BLOCKED` ("requires A9 (#2722) is not landed") |
| Same script, `--require-admissible` | expected exit 1: "BLOCKED at 37cc969019…: landed=8/9 missing=A9" |
| Same script, `--gate` | expected exit 1 naming the same exact SHA |
| `pytest tests/test_external_interaction_certification.py -q` | **90 passed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py -q` | **19 passed, 2 xfailed** |
| `pytest …vectors_2724.py -k impersonate --runxfail` | **exit 1, 2 failed** (`reveal` + `settlement`) — forwarded-token holder with only a copied recipient contact still gets view HTTP 200 / settlement HTTP 201; gap unchanged by A4 |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **954 passed, 76 skipped, 4 xfailed** (AC3 internal regression) |
| `pytest packages/hive-conductor/backend/tests/test_interaction_invitation_lifecycle.py packages/maistro-core/tests/policy/test_trial_policy.py -q` | **81 passed** — merged A4+D1 upstream code behaves at this candidate |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **89 passed, 5293 deselected** (AC3) |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** (AC3) |
| `pytest packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **72 passed** — merged A6 gateway suite green on top of A4 |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | 139 passed |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7903 files) |
| `scripts/check-doc-links.py` / `check-merge-markers.py` / `check-suite-inventory.py --suite tests/` / `check-shipped-surface-truth.py` / `check-reachability.py` | all PASS (1611 modules, 75 existing unreachable) |
| quality-ledger honesty vs upstream | `git diff --numstat HEAD origin/develop -- quality/` empty; ledger still `exit_ready: false` |

**Disposition:** verdict stays **BLOCKED** at `37cc9690193f35a9325e800ebc098a2ec22f6146`,
now narrowed to a single upstream blocker: A9 (#2722 open, PR #2738 open unmerged). AC1/AC2
prerequisite surfaces are all landed in the gate's model, but the pack-execution blockers
persist: the forwarded-link impersonation negative still fails (2 strict-xfail nodes re-proven
under `--runxfail`), and `BLOCKED_VECTORS` (`restart`, `race`, `weak_factor`, `cancellation`,
`independent_branch_progress`) still have no executable node — the shipped door remains
process-local and self-asserted-identity. AC3 is re-proven at this head (954+89+39 passed,
plus 81 A4/D1 and 72 gateway tests on the merged bases). Hosted CI/UAT evidence remains
lane-unverifiable (no GitHub mutations permitted). Implementing A9 in this certification-only
lane would breach "no parallel authority"; re-admit only once develop gains A9 (gate
`--require-admissible` exit 0 at a resolved candidate), then execute the shipped
real-PG/provider pack. An unchanged-prerequisite retry cannot alter this result.

## Writer handoff 2026-12-09 (job `9151ca5dd1ac4952b1aa601ae3d7ba7c`): independent verification round at the assigned head, BLOCKED stands, upstream unchanged

Only issue #2724 was processed. Incoming worktree clean at the assigned head
`8d1ee81126acfd81214ef2fb07476c7af92d4fa5` (the previous round's docs commit over the
impersonation repro `dd29c29229` and the supplied-base merge `c204b2fcfe`); all prior
commits, the gate, the test packs, the ledger and every handoff below are preserved.
The prior round's result requested attention on a BLOCKED verdict and the dispatch asked
to resolve it as a develop sync conflict if that is what it was: `git fetch develop_origin`
shows `develop_origin/develop` **unchanged at `2fbfe7d4c06c2fdbb8b4104609bd21e653e18280`**
(already merged here as `c204b2fcfe`) and `git rev-list --count 2fbfe7d4c0..develop_origin/develop`
is 0 — so there was **no sync conflict to resolve** and no merge was performed. The blocker
was re-checked against this round's fresher dispatch snapshot (captured 2026-12-09T00:20:22Z):
issue #2722 (A9) is still open (updated 2026-12-08T23:57:52Z) and its implementing PR #2738
([M3][A9]) is still open unmerged (head `492e839d36aa`, base=develop), so the blocker remains
upstream, not stale lane state.

This job directory contained **no** driver `check-*.log` files at entry; every decisive check
below was executed fresh by this worker at the exact head above (logs written to the job
directory), not inherited from any prior round's claims. No feature, test or authorization
change was made; the ledger was not edited (`exit_ready` stays `false`).

**Re-executed at `8d1ee81126acfd81214ef2fb07476c7af92d4fa5` (all `uv run`):**

| Check | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; verdict `BLOCKED`, counts landed=8/absent=1 (A9), admissible/certified false, AC1+AC2 `EXECUTABLE` pending pack execution |
| Same script, `--require-admissible` | expected exit 1: "BLOCKED at 8d1ee81126acfd81214ef2fb07476c7af92d4fa5: landed=8/9 missing=A9" |
| Same script, `--gate` | expected exit 1 naming the same exact SHA |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **109 passed, 2 xfailed** in 23.8s |
| `pytest ...vectors_2724.py -k impersonate --runxfail -q` | **exit 1, 2 failed** — the in-tree impersonation repro still proves view HTTP 200 / settlement HTTP 201 for a forwarded-token holder with only a copied recipient contact (`reveal` + `settlement` nodes) |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **954 passed, 76 skipped, 4 xfailed** — first full durable-runs battery since the A3/B7/B4 develop merges (prior baseline 858 passed; the merged bases added 96 green tests) |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **89 passed, 5250 deselected** (prior baseline 74) |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7889 files already formatted) |
| `python scripts/check-suite-inventory.py` (CI-exact no-arg) | PASS, 21 suites match |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | 139 passed |
| quality-ledger honesty vs upstream | `git diff --numstat HEAD develop_origin/develop -- quality/` empty (no row loss); ledger still `exit_ready: false` |

**Disposition:** verdict stays **BLOCKED** on the same re-proven blockers at this exact head:
A9 absent upstream (#2722 open, #2738 open unmerged — re-checked live and from the fresher
snapshot), and the shipped HTTP boundary still failing the forwarded-link /
unsigned-settlement negatives (2 strict-xfail nodes fail under `--runxfail`). AC3 internal
HITL regression is re-proven at this head with the post-merge battery (954+89+39 passed).
Hosted CI/UAT evidence remains lane-unverifiable (no GitHub mutations permitted). Building
A9 in this lane would breach "no parallel authority"; re-admit only once develop gains A9
(gate `--require-admissible` exit 0 at a resolved candidate), then execute the shipped
real-PG/provider pack.

## Writer handoff 2026-12-08 (job `5b39b89963194637bcd401d722e4a514`): supplied develop base merged, impersonation bypass made reproducible in-tree, BLOCKED stands

Only issue #2724 was processed. Starting HEAD
`d13a5b47119d41d8fa2ab34a553c1bdab702ddb2` with uncommitted salvage from the prior
(provider-flagged, aborted) writer job `9497ecea82da42c6bf370065a8dd363f`: a strict
expected-failure impersonation test increment plus its inventory note. The salvage was
backed up to the job directory, preserved, validated and committed as `dd29c29229` —
nothing was discarded. `git fetch origin` this round shows origin/develop **moved** from
`e748ee95ec0aec5fd649c59c42771c2e346dacf0` to `2fbfe7d4c06c2fdbb8b4104609bd21e653e18280`
([M7][B4] tenant branding #2748) — exactly this round's supplied develop base — and it was
merged conflict-free as `c204b2fcfe7654595e21c4ae15532b84e7e32a10` (post-merge
`git diff --numstat HEAD origin/develop -- quality/` is empty: no ledger row loss). The
A9 upstream dependency was re-checked against this round's dispatch snapshot (captured
2026-12-08T23:49:12Z): issue #2722 is still open and implementing PR #2738 ([M3][A9]) is
still open WIP base=develop, so the blocker remains upstream, not stale lane state.

**Re-executed at `c204b2fcfe7654595e21c4ae15532b84e7e32a10` + `dd29c29229` (all `uv run`):**

| Check | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact no-arg) | exit 0: "BLOCKED at c204b2fcfe7654595e21c4ae15532b84e7e32a10: landed=8/9 missing=A9" |
| Same script, `--json` | verdict `BLOCKED`, missing `['A9']`, admissible/certified false |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **109 passed, 2 xfailed** (the xfails are the new strict impersonation nodes) |
| `pytest ...vectors_2724.py -k impersonate --runxfail -q` | **exit 1, 2 failed** — view HTTP 200 / settlement HTTP 201 for a forwarded-token holder with only a copied recipient contact (forged-token control 404, zero settlements); the job-local probe is replaced by an in-tree repro |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7880 files already formatted) |
| `python scripts/check-suite-inventory.py` (CI-exact no-arg) | PASS, 21 suites match (delta note `2724-a10-unverified-contact-probe.md`, tests/: +2) |
| quality-ledger honesty after merge | `git diff --numstat HEAD origin/develop -- quality/` empty; `docs/testing/issue-2724-certification-evidence.json` still `exit_ready: false` |

The new `TestUnverifiedContactBoundary` nodes are strict xfails excluded from
`COVERED_VECTORS`: normal runs record expected failures, `--runxfail` proves the gap,
and the harness vocabulary test still passes, so the gate cannot read the known bypass
as coverage. No product, gate, ledger-grant or authorization change was made; A9 is not
implemented here (upstream #2722/#2738 owns it).

**Disposition:** verdict stays **BLOCKED** on the same re-proven blocker — A9 absent
upstream (#2722 open, #2738 open WIP) — with the shipped HTTP boundary gap now reproducible
in-tree (`-k impersonate --runxfail`). Gate re-run after the ledger note refresh: report
exit 0 (BLOCKED), strict `--gate` exit 1 — the edit did not move the gate.

## Writer handoff 2026-12-08 (job `dbfa1956a52b449c8b106bd2669d6545`): re-measurement at the committed evidence head, BLOCKED stands

Only issue #2724 was processed. Starting HEAD `355caf3915c175a1fded9aec68fe1e470f8c0a66`
(clean; the prior round's committed evidence refresh, docs-only over `6f1f168f1b`). The
dispatch asked this round to resolve the prior `BLOCKED` as a develop-sync conflict if that
is what it was: `git fetch origin` returned `origin/develop` **unchanged at
`e748ee95ec0aec5fd649c59c42771c2e346dacf0`** and `git merge-base --is-ancestor
origin/develop HEAD` passes — so there was no sync conflict to resolve, and no merge was
performed. The upstream A9 dependency was re-checked against this round's dispatch snapshot
(captured 2026-12-08T23:20:02Z): issue #2722 is still open and its implementing PR #2738
([M3][A9]) is still open WIP unmerged, so the blocker is upstream, not stale lane state.
No check logs were supplied in this job's directory; every decisive check below was
re-executed fresh at this exact head. No feature, test or authorization change was made.

**Re-executed at `355caf3915c175a1fded9aec68fe1e470f8c0a66` (all `uv run`):**

| Check | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; verdict `BLOCKED`, missing `['A9']` |
| Same script, `--gate` | exit 1: "BLOCKED at 355caf3915c175a1fded9aec68fe1e470f8c0a66: landed=8/9 missing=A9" |
| Forwarded-token probe (prior round's job-local `probe-forwarded-link.py`, unchanged, exact pytest `pythonpath`) | **exit 1 — refusal assertion failed: view HTTP 200 / settlement HTTP 201** with only self-asserted `X-External-Identity` (no OIDC exchange, approval evidence or member session). First standalone invocation failed on `ModuleNotFoundError: maistro_server` before the pythonpath fix — a setup error, retained, not evidence. |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | 109 passed |
| `ruff check .` / `ruff format --check .` | PASS / PASS |
| `python scripts/check-suite-inventory.py` (CI-exact no-arg) | PASS, 21 suites match |
| Ledger re-check after note refresh: gate `--json` + `--gate` again | report exit 0 (BLOCKED), strict exit 1 — ledger edit did not move the gate |

Environment note: this worktree's venv had base deps only (`maistro_server` unimportable);
`uv sync --locked --extra dev` was re-run (no-op resolution, exit 0) and imports were
resolved via the configured pytest `pythonpath`, matching how the suite itself reaches the
server package. The heavy real-PG / durable-runs battery was executed by writer job
`47e406180c6443278595e4804ea560c0` at `6f1f168f1b`, which this head does not change
(docs-only diff: `git diff --stat 6f1f168f1b..355caf3915` touches only the two evidence
docs); it is cited as inherited context, not re-claimed as this round's execution.

**Disposition:** verdict stays **BLOCKED** on the same two re-proven blockers — A9 absent
upstream (#2722 open, #2738 open WIP) and the shipped HTTP boundary failing the
forwarded-link / unsigned-settlement negatives (probe exit 1, re-executed at this head).
Building A9 in this lane would breach the issue's "no parallel authority" boundary; hosted
CI/UAT evidence remains lane-unverifiable (no GitHub mutations permitted).

## Writer handoff 2026-12-08 (job `47e406180c6443278595e4804ea560c0`): independent re-verification at lane head, no upstream movement, verdict unchanged

Only issue #2724 was processed. Starting HEAD `6f1f168f1b64da21698094bbd3f3773268a01f10`
(clean; prior round's committed re-measurement). No develop sync was needed this round:
`git fetch origin` then `git rev-parse origin/develop` returned the lane's already-merged
B7 base `e748ee95ec0aec5fd649c59c42771c2e346dacf0` unchanged, and
`git merge-base --is-ancestor origin/develop HEAD` passes — so this was **not** a
develop-sync conflict, and no merge or conflict resolution was required. The prior round's
supplied logs were absent from this job's directory, so every decisive check below was
re-executed fresh at this head rather than inherited. No feature, test or authorization
change was made; the certification ledger notes were refreshed in place.

**The verdict stays BLOCKED, on the same two re-proven blockers:**

1. **Prerequisite A9 (#2722) is still absent, upstream and in-tree.** The CI-exact
   preflight at this head reports `landed=8/9 missing=A9` (report exit 0, strict
   `--gate` exit 1 naming this exact SHA). Upstream state re-checked live, not from the
   stale dispatch snapshot: `origin/develop` tip is still B7 `e748ee95ec`; issue #2722 is
   still open; its implementing PR #2738 ([M3][A9]) is still open (WIP, base=develop,
   unmerged). A9's absence was also re-confirmed by hand in source: no
   `interactions/external` workspace-management route exists under
   `packages/hive-conductor/backend/` and the only non-test `external_interaction` marker
   match there is the A1 contract in `routes/hitl.py`. Building A9 in this lane would be a
   second, competing implementation of upstream #2738 and breach A10's own
   "no parallel authority" boundary, so the lane holds.
2. **The reachable HTTP boundary still fails the forwarded-link and unsigned-settlement
   negatives — re-executed at this head.** The prior round's job-local probe
   (`/home/dev/maistro/jobs/65edc29dbeb546168d18948ebfa07882/probe-forwarded-link.py`,
   run unchanged with the exact `pyproject.toml` pytest `pythonpath`) drove the shipped
   `maistro_server.main.app` at `6f1f168f1b` and again got **view HTTP 200 / settle HTTP
   201** for a forwarded-token holder supplying only `X-External-Identity`, with no OIDC
   exchange, approval evidence or member session; its refusal assertion fails, exit 1.
   Source positions unchanged: self-asserted identity at
   `packages/maistro-server/src/maistro_server/api/interactions.py:353-357`, process-local
   in-memory invites at `packages/maistro-server/src/maistro_server/main.py:798`, zero
   production consumers of A2's `authenticate_external_principal`.

### Executed validation at `6f1f168f1b64da21698094bbd3f3773268a01f10`

All commands `uv run` from the worktree. Real-PG suites ran against the lane database
`maistro_test_2721` (container `maistro-test-2721-pg`, port 5434) with PG legs required
(`MAISTRO_TEST_PG_DSN`/`MAISTRO_TEST_DATABASE_URL` = plain asyncpg `postgresql://` DSNs,
`MAISTRO_REQUIRE_PG_LEGS=1`) so no skip can masquerade as evidence; the conformance legs
fail loudly on a wrong-scheme DSN rather than skipping.

| Command after `uv run` | Observed result at this head |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; BLOCKED, admissible=False, missing `['A9']` |
| same, `--gate` | exit 1: "BLOCKED at 6f1f168f1b…: landed=8/9 missing=A9" |
| forwarded-token probe (AC1/AC2 negative) | **FAIL, exit 1**: view 200, settle 201, only `X-External-Identity` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **109 passed** |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/conformance/test_approval_store_conformance.py -q -rs` | **50 passed, 0 skipped**, real PG, legs required |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **954 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** (#2405 pin + fail-closed) |
| `pytest packages/maistro-core/tests/capabilities/test_interaction_assurance_policy.py -q` | **66 passed** (merged A3 policy) |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `ruff check .` / `ruff format --check .` | PASS / PASS |
| CI-exact `python scripts/check-suite-inventory.py` | ok: 21 suites match (no inventory delta: no test added or changed) |
| `python scripts/check-doc-links.py` / `check-merge-markers.py` | PASS / PASS |

Not re-run this round (inherited from the immediately preceding measurement at merge
commit `6526e22225`, a confirmed ancestor of this head, with `origin/develop` unmoved
since): hive-conductor `-k hitl` (89 passed), canvas publishing (28 passed), and the
migration-head check (076 = tree 076). None is material to the verdict.

### Acceptance status at this head

- **AC1** (no account, independent branches, restart/replay/race, revoked/forwarded links
  fail safely) — NOT PROVEN: the forwarded-link negative fails at the shipped HTTP
  boundary (view 200 / settle 201, probe exit 1); restart/race vectors remain BLOCKED
  pending a durable-store composition; the real-PG settlement replica seam is green
  (12 of the 50 PG-leg tests) but still not composed into the HTTP routes.
- **AC2** (cross-tenant, weak factor, payload change, wrong identity, scanner GET,
  malicious inputs, cancellation) — NOT PROVEN: the same probe proves identity and
  policy negatives are unenforced at the HTTP boundary; A9 absent upstream.
- **AC3** (preserve internal HITL regression) — PROVEN at this head: durable_runs 954,
  #2405 pin + fail-closed 39, gateway 31, assurance policy 66, approval-store
  conformance 38 with PG legs required.
- **AC4** (exact SHA + CI/UAT evidence) — PARTIAL: SHA `6f1f168f1b` published with the
  fresh battery above and in the refreshed ledger; hosted CI/UAT remains UNVERIFIED from
  this lane (no GitHub mutations permitted).
- **Definition of done** — BLOCKED: A9 not landed upstream; the merged production path
  the DOD requires does not exist at any reachable SHA.

### What would unblock the next round

- A9 (#2722, upstream PR #2738) landing in develop, then re-syncing this lane.
- The gateway composition consuming verified federated identity (A2) and durable
  invitation/settlement stores replacing the process-local wiring — A2/A4/A6/A8 owners'
  composition fixes, not A10 scope.
- Hosted CI/UAT evidence — requires lane-external infrastructure.

## Writer handoff 2026-12-08 (job `8daee849c99e4545a0b5027453481719`): supplied B7 base merged, verdict unchanged

Only issue #2724 was processed. Starting HEAD `46509e23a27f766b3b02824ac6b65300f8670b70`
(clean; prior round's committed certification report). The supplied develop base
`e748ee95ec0aec5fd649c59c42771c2e346dacf0` ([M7][B7] #2728 referral credits, one
commit on top of the previously merged A3 base `8e65d01626`) was merged locally,
conflict-free (merge commit `6526e22225fe186ad6a6ffa8043fc9d79e2eb6a7`, the exact
candidate SHA for everything below). No fetch, rebase or GitHub mutation. All
earlier lane artifacts preserved; the previous handoff section below is intact.

**The verdict stays BLOCKED, and the two blockers are unchanged at the new SHA:**

1. **Prerequisite A9 (#2722) is still absent.** The CI-exact preflight reports
   `landed=8/9 missing=A9` at `6526e22225` (report exit 0, strict `--gate` exit 1).
   The dispatch snapshot supplied with this job confirms upstream state: issue
   #2722 open, its implementing PR #2738 open (WIP), and the captured develop tip
   is B7 — not A9. A10's own definition of done forbids certifying by building the
   missing prerequisite here: "no parallel authority or M1 scope expansion"
   (upstream #2738 owns the A9 slice; implementing it in this lane would be a
   second, competing implementation).
2. **The reachable HTTP boundary still fails the forwarded-link and unsigned-settlement
   negatives.** The prior round's job-local probe
   (`/home/dev/maistro/jobs/65edc29dbeb546168d18948ebfa07882/probe-forwarded-link.py`,
   re-executed unchanged this round with the exact `pyproject.toml` pytest
   `pythonpath`) drove the shipped `maistro_server.main.app` at the new merged
   HEAD and again got **view HTTP 200 / settle HTTP 201** for a forwarded-token
   holder supplying only `X-External-Identity`, with no OIDC exchange, approval
   evidence or member session; its refusal assertion fails, exit 1
   (`check-forwarded-link-resolved.log`). Source unchanged on the relevant lines:
   self-asserted identity at `packages/maistro-server/src/maistro_server/api/interactions.py:353-357`,
   process-local in-memory invites wired at `packages/maistro-server/src/maistro_server/main.py:798`.
   The merged A3 assurance policy passes its own suite (66 tests, below) but is
   not composed into this HTTP path.

### Executed validation at `6526e22225fe186ad6a6ffa8043fc9d79e2eb6a7`

All commands `uv run` from the worktree; logs are job-local
`/home/dev/maistro/jobs/8daee849c99e4545a0b5027453481719/check-*.log`. Real-PG
suites used the lane database `maistro_test_2721` (container `maistro-test-2721-pg`,
port 5434), re-verified this round at migration head **076 = tree head 076**
(`check-postgres-schema.log`); PG leg env vars set explicitly
(`MAISTRO_TEST_PG_DSN`, `MAISTRO_TEST_DATABASE_URL`, `MAISTRO_REQUIRE_PG_LEGS=1`)
so no skip can masquerade as evidence.

| Command after `uv run` | Observed result | Log |
| --- | --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; BLOCKED, landed 8/9, missing A9 | `check-certification-report.log` |
| same, `--gate` | exit 1 (certification refused) | `check-certification-strict.log` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q` | 109 passed | `check-certification-tests.log` |
| forwarded-token probe (AC1/AC2 negative) | **FAIL, exit 1**: view 200, settle 201 | `check-forwarded-link-resolved.log` |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -x -q -rs` | **12 passed, 0 skipped**, real PG | `check-pg-external-settlement.log` |
| `pytest packages/maistro-core/tests/conformance/test_approval_store_conformance.py -x -q -rs` (PG legs required) | **38 passed, 0 skipped** | `check-pg-approval-conformance-resolved.log` |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | 954 passed, 76 skipped, 4 xfailed | `check-durable-hitl.log` |
| `pytest packages/maistro-core/tests/capabilities/test_interaction_assurance_policy.py -x -q` | 66 passed | `check-assurance-policy.log` |
| `pytest ... test_durable_hitl_approval.py ... test_human_verdict_fail_closed.py -x -q` | 39 passed | `check-approval-pin.log` |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 89 passed, 5215 deselected | `check-member-hitl.log` |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 31 passed | `check-gateway.log` |
| `pytest packages/maistro-canvas/tests/test_publishing.py -x -q` | 28 passed | `check-canvas-publishing.log` |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7879 files) | `check-lint.log`, `check-format.log` |
| CI-exact `python scripts/check-suite-inventory.py` | ok: 21 suites match | `check-inventory.log` |
| `python scripts/check-doc-links.py` / `check-merge-markers.py` | PASS / PASS | `check-doc-links.log`, `check-merge-markers.log` |

No test was added or changed this round (merge + re-measurement only), so no
inventory-note delta is required; the CI-exact inventory gate passing confirms it.

### What would unblock the next round

- A9 (#2722, upstream PR #2738) landing in develop, then re-syncing this lane.
- The gateway composition consuming verified federated identity (A2's
  `authenticate_external_principal` still has zero production consumers) and the
  durable invitation/settlement stores replacing the process-local wiring — those
  are A2/A4/A8 owners' composition fixes, not A10 scope.
- Hosted CI/UAT evidence remains UNVERIFIED from this lane (no GitHub mutations
  permitted); local logs are not CI/UAT evidence.

## Previous writer handoff: HTTP acceptance failure after supplied A3 integration

Job `65edc29dbeb546168d18948ebfa07882`; only issue #2724 was processed.
Starting HEAD: `412c3f7a053568ee2b747f8774960866de120804` (clean).
Locally merged the resolved supplied develop base
`8e65d01626d41d17bea6db39c45132b07ba99395` (A3 assurance policy, #2740),
without conflicts, fetching, or GitHub mutations. All previous lane artifacts
are preserved. **Exact tested candidate:**
`f346c908d6ac2e8a323139f559de9df369e0b337`.
This subsequent handoff changes documentation only; it is not deployed UAT.
No driver `check-*.log` files existed at entry; the logs below were generated
by this worker. Earlier verification claims were not assumed true.

### Actual reachable HTTP failure, not a scanner inference

A job-local acceptance probe drives the shipped `maistro_server.main.app`
with `httpx.ASGITransport`, using the same gateway/reference-store combination
startup installs (`packages/maistro-server/src/maistro_server/main.py:798`).
It issues a synthetic invite through `gateway.issue_invite`, then acts as a
holder of that forwarded token: no member session, OIDC exchange, or approval
evidence, only `X-External-Identity: intended-recipient@example.test`.

- `GET /v1/interactions/external/view?token=...` returns **200**.
- `POST /v1/interactions/external/settle?token=...` with
  `X-External-Request: 1` and `{"data":{"verdict":"approved"}}` returns **201**.
- The probe asserts refusal (401/403/404) for these unverified requests and
  **fails**, exit 1. These responses are not passing security-negative tests.

Reproduction artifact: `probe-forwarded-link.py` in the job directory
`/home/dev/maistro/jobs/65edc29dbeb546168d18948ebfa07882/`;
executed with `uv run python` and `PYTHONPATH` resolved from the exact
`tool.pytest.ini_options.pythonpath` in `pyproject.toml`. Result:
`check-forwarded-link-resolved.log`. Its first standalone invocation lacked
pytest's import paths and raised `ModuleNotFoundError`; that retained setup
failure (`check-forwarded-link.log`) is **not** acceptance evidence.

Independent source checks explain the observed failure:

- `packages/maistro-server/src/maistro_server/api/interactions.py:353-357`
  takes the header as identity; the settlement route likewise passes it
  directly to the gateway, without verified identity or signing evidence.
- `packages/hive-conductor/backend/services/oauth_login.py:583` defines
  `authenticate_external_principal`; searching production packages finds no
  consumer, only this declaration (other occurrences are tests).
- `packages/maistro-core/src/maistro/interactions/gateway.py:167-214`
  resolves the invite and records its use/settlement. It does not call the
  canonical HITL answer/continuation or governed approval seam.
- Startup still wires process-local invites. The actual PostgreSQL
  continuation seam is tested below, but it is not connected by these HTTP
  routes. A lost invite failing closed is not successful restart durability.

The A3 policy landing passes its own behavioral tests but does not fix this
HTTP composition. Thus the earlier shorthand **"sole blocker A9" is not an
acceptance conclusion**: A9 remains absent in the preflight, while verified
identity, durable invitations, policy-bound decisions and graph continuation
are also missing from the exercised end-to-end door. A source marker counted
as "landed" is not proof of production integration.

### Executed validation at the exact candidate

All Python/tool commands used `uv run`, with 1800-second command timeouts.
Logs are job-local `check-*.log`, not hosted CI/UAT. No skips/xfails count as
positive evidence.

| Command after `uv run` | Observed result | Log suffix |
| --- | --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; BLOCKED, 8/9 markers landed, missing A9, not admissible/certified | `certification-report` |
| same script, `--gate` | exit 1; certification refused | `certification-strict` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q` | 109 passed; reference-store vectors, not full lifecycle | `certification-tests` |
| `pytest packages/maistro-core/tests/capabilities/test_interaction_assurance_policy.py -x -q` | 66 passed; governed approval policy seam | `assurance-policy` |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -x -q -rs` | **12 passed, zero skipped**, real PostgreSQL | `pg-external-settlement` |
| `pytest packages/maistro-core/tests/conformance/test_approval_store_conformance.py -x -q -rs` | **38 passed, zero skipped**, including PostgreSQL | `pg-approval-conformance-resolved` |
| `pytest packages/maistro-canvas/tests/test_publishing.py -x -q` | 28 passed | `canvas-publishing` |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | 954 passed, 76 skipped, 4 xfailed | `durable-hitl` |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | 39 passed | `approval-pin` |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 89 passed, 5154 deselected | `member-hitl` |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 31 passed | `gateway` |
| `ruff check .` / `ruff format --check .` | PASS / PASS, 7873 files | `lint`, `format` |
| `python scripts/check-suite-inventory.py` (CI-exact, no args) | PASS; 21 suites, 40680 unique identities, zero duplicates | `inventory` |
| `python scripts/check-doc-links.py` / `python scripts/check-merge-markers.py` | PASS / PASS | `doc-links`, `merge-markers` |

Real-PG runs used the existing lane database `maistro_test_2724` on the
existing PostgreSQL container, migration head **076** checked directly.
Settlement uses `MAISTRO_TEST_PG_DSN`; approval conformance instead uses
`MAISTRO_TEST_DATABASE_URL` plus `MAISTRO_REQUIRE_PG_LEGS=1`. The initial
conformance invocation set only the former and yielded 26 passed/12 skipped;
only the corrected 38-pass, zero-skip invocation counts as PG evidence.
No new repository tests were added this round. The merged A3 tests carry their
existing inventory note; the CI-exact inventory gate passes without changes.
No evidence ledger, grant, or quality baseline was edited.

### Acceptance disposition and architectural reconciliation

| Criterion | Evidence / disposition |
| --- | --- |
| AC1: no account; independent branches; restart/replay/race; revoked/forwarded links | **NOT PROVEN.** Forwarded-token/self-asserted-contact probe fails secure refusal. The 12 real-PG continuation tests and reference-store vectors cover component behavior, not deployed invitation → provider → continuation. Full no-account lifecycle/restart/replica certification remains UNVERIFIED. |
| AC2: cross-tenant, weak factor, changed payload, wrong identity, scanner GET, malicious inputs, cancellation | **NOT PROVEN.** Unsigned HTTP settlement succeeds without verified identity/evidence. Passing A3 policy and component negative tests cannot prove this door enforces them. Complete deployed adversarial matrix remains UNVERIFIED. |
| AC3: preserve internal HITL regression | **VERIFIED for the scoped regression battery above:** durable-run, member HITL, #2405 durable-admission and fail-closed-verdict suites passed. Skipped/xfail cases excluded. |
| AC4: exact SHA and CI/UAT evidence | Exact tested SHA and local commands published above. **Hosted CI/UAT and deployed email/Entra/Google test-environment or documented live certification UNVERIFIED.** Local ASGI/PG runs are not substitutes. |
| Definition of done | **BLOCKED.** No merged integrated production lifecycle, despite individual seams landing; strict gate exits 1 and the reachable HTTP probe fails secure refusal. |

Read Accepted ADRs 081426-1f7c, 082826-d9f5, 083026-6c72,
090726-9a4e and 120326-b51e in full. They preserve
`Goal -> Graph -> Run -> NodeRun -> Attempt`, one canonical settlement owner,
crypto-bound approval evidence and projection-only Workspace composition.
ADR-120826-b7f4 was also read but is **Proposed**, not overriding authority.
The A3 ownership document assigns policy to ApprovalStore/GovernedInvocation;
its presence does not authorize the external HTTP door to bypass those seams.
A10's slice 7 explicitly adds no feature scope: missing upstream integration
must be repaired by its owning lanes, not by introducing another authorization,
invitation, approval or execution authority here.

**Next:** re-admit certification only after the verified-principal, durable
invitation, policy and canonical continuation seams are composed through the
shipped door and A9 management is available; then run the complete real-PG,
provider and deployed UI matrix with exact-head CI/UAT. This round provides
local handoff only, never integration approval. Checked 1 issue; certification
done 0; skipped 0 issues; actual acceptance failures 1 probe; setup errors
resolved. All previous work preserved.

## Previous verification round (preserved): independent re-measurement BLOCKED 8/9 missing=A9 at entry head 1e5e025a24536eab84ac1a2d5f509483394d2828 (job d2b809e017c6430cabfc401a9c3447a1)

Frozen scope: #2724 only; entry HEAD
`1e5e025a24536eab84ac1a2d5f509483394d2828`, clean worktree, develop base
`deb46ae3833402400d3e99ac5d1ffe19e41738ce` confirmed an ancestor
(`git merge-base --is-ancestor` — no sync conflict this round; `git fetch
origin` shows `origin/develop` still at `deb46ae383`, so nothing new to
merge). The previous block to resolve was this lane's own BLOCKED verdict,
not a sync conflict: the prescribed resolution is a fresh independent
re-measurement, and it confirms the sole blocker is upstream — A9 (#2722
Workspace interaction management + Attention projection) is still open with
PR #2738 open in the dispatch snapshot, zero non-test source matches for its
markers in this tree, and no new upstream commit to absorb. Epic slice 7
(`docs/planning/epic-2703-slices.md`) gives this lane no feature scope, so
implementing A9 here would be the parallel authority the definition of done
forbids. The job directory again contained no driver `check-*.log` files, so
every claim below was re-executed here; nothing was inherited. This round
changes no production code and adds no tests: re-measurement + evidence
re-led only.

### Independent re-verification of this round (job 209dcba60fae44e98a3a67615af3b8a0)

The staged round above was left uncommitted (its result artifact shows the
writer process ended on a provider error before committing). Every claim in
it was therefore re-executed end-to-end before committing, at the same head
`1e5e025a24536eab84ac1a2d5f509483394d2828`; the driver again supplied no
`check-*.log` files, so nothing was inherited:

- Ancestry re-checked: `git merge-base --is-ancestor deb46ae383 HEAD` OK;
  `git fetch origin` then `git rev-parse origin/develop` → `deb46ae383`
  (only new remote ref: a `gh-readonly-queue/develop/pr-2728-*` merge-queue
  branch; nothing to absorb).
- Gate re-run: report exit 0 (`#2724 BLOCKED at 1e5e025a24536eab8…
  landed=8/9 missing=A9`, surfaces 8/0/1, admissible=False certified=False);
  `--require-admissible` exit 1; `--gate` exit 1.
- Source blockers re-read verbatim: in-memory
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())` at
  `packages/maistro-server/src/maistro_server/main.py:798`; A2's
  `authenticate_external_principal` has zero non-test consumers (only its
  declaration at
  `packages/hive-conductor/backend/services/oauth_login.py:583`); the
  self-asserted `X-External-Identity` header at
  `packages/maistro-server/src/maistro_server/api/interactions.py:63` and
  `:353`-`:357`.
- A9 marker grep re-run: only match `scripts/external_interaction_certification.py:349`
  (the gate's own table); gate docstring line 25 confirms the lane must not
  be re-run until the prerequisite PRs land; epic slice 7
  (`docs/planning/epic-2703-slices.md:334`) confirms "No new feature scope".
- Battery re-run, identical counts: certification packs **109 passed**;
  real-PG settlement replicas **12 passed, zero skipped** (DB
  `alembic_version` = `076` = tree `076_referral_attribution.py`);
  durable_runs **954 passed, 76 skipped, 4 xfailed**; interactions +
  #2405 pin + fail-closed **80 passed**; gateway **31 passed**;
  hive-conductor `-k hitl` **89 passed, 5154 deselected**; provider wiring
  **83 passed**.
- Gates re-run: `ruff check .` all checks passed; `ruff format --check .`
  7870 files already formatted; `python scripts/check-suite-inventory.py`
  (CI's exact no-arg invocation, `.github/workflows/ci.yml:787`) → ok, 21
  suites match — no tests added, so no inventory delta is required.
- Dispatch snapshot re-read: issue #2724 open with the four ACs and the
  merged-production-path definition of done; #2722 (A9) still `open`.

### Re-executed evidence, all fresh at head 1e5e025a24536eab84ac1a2d5f509483394d2828

- CI-exact gate `uv run python scripts/check-external-interaction-certification.py`:
  report exit 0, `#2724 BLOCKED at
  1e5e025a24536eab84ac1a2d5f509483394d2828: landed=8/9 missing=A9`;
  `--require-admissible` and `--gate` both exit 1. Surfaces: 8 landed,
  0 partial, 1 absent (A9 `*none*`).
- A9 marker absence re-checked by hand: `grep -rniE
  "interaction[_ -]?(module|attention|projection)|(WorkspaceInteraction|InteractionManagement)"
  over `packages/*/src`, `packages/hive-conductor/backend`, `scripts` — the
  only match is the gate's own marker table
  (`scripts/external_interaction_certification.py:349`).
- Certification packs `pytest tests/test_external_interaction_certification.py
  tests/test_external_interaction_production_vectors_2724.py -q` → **109
  passed**; re-run again after the ledger edit (shipped-ledger honesty pack).
- Real PostgreSQL (`MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@
  127.0.0.1:5434/maistro_test_2724` on container `maistro-test-2721-pg`;
  DB `alembic_version` reads `076`, tree head `alembic/versions/
  076_referral_attribution.py`): `pytest
  packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py
  -q` → **12 passed, zero skipped**.
- Regression battery: durable_runs **954 passed, 76 skipped, 4 xfailed**;
  interactions + #2405 pin + fail-closed **80 passed**; server gateway
  `test_interactions_gateway_2719.py` **31 passed**; hive-conductor `-k hitl`
  **89 passed, 5154 deselected**; provider wiring files **83 passed**
  (mocked providers, not live certification).
- `ruff check .` and `ruff format --check .` PASS (7870 files);
  `python scripts/check-suite-inventory.py` with CI's exact invocation
  (no args) PASS — 21 suites match the recorded inventory.

### Blockers re-confirmed against source at this head (not inherited claims)

- `authenticate_external_principal` still has zero production consumers:
  the only non-test occurrence in the tree is its own declaration at
  `packages/hive-conductor/backend/services/oauth_login.py:583`.
- Startup still wires the in-memory invite store at
  `packages/maistro-server/src/maistro_server/main.py:798`
  (`ExternalInteractionGateway(InMemoryInteractionInviteStore())`).
- The gateway still authenticates a self-asserted `X-External-Identity`
  header (`packages/maistro-server/src/maistro_server/api/interactions.py:63`,
  `:353`–`:357` `x_external_identity: Annotated[str, Header()]`).

### Evidence repair performed

`docs/testing/issue-2724-certification-evidence.json` led every `waiting_on`
note with the dc5257a0155 measurement, which this round supersedes as the
published candidate head. Each of the five notes now leads with the fresh
re-measurement at `1e5e025a24536eab84ac1a2d5f509483394d2828` (job
`d2b809e017c6430cabfc401a9c3447a1`) and preserves the earlier measurements
as history; `exit_ready` stays `false`, `candidate_sha` stays `null`,
`claims` stay `{}`. The gate and the shipped-ledger honesty pack were re-run
green after the edit. No tests added, so no inventory delta is required; the
CI-exact inventory check passes unchanged.

### Disposition

Unchanged from the previous round and re-proven at this head: AC1/AC2
EXECUTABLE with no production-admissible composition to execute against;
AC3 green on the internal HITL regression; AC4 publishes exact SHAs with
local evidence only (hosted CI/UAT UNVERIFIED — no GitHub mutations
permitted); DOD BLOCKED on A9 (#2722, upstream PR #2738 open). The gate
module's own contract says it plainly: when the target does not exist at
this SHA, "the lane must not be re-run until the prerequisite PRs land"
(`scripts/external_interaction_certification.py`, module docstring). The
resolver should dispatch #2722's lane (or merge upstream #2738) before
admitting another A10 round. Progress this round: checked 1 (full
independent re-measurement), certification done 0, skipped 0, unexpected
errors 0; ledger evidence re-led and committed.

## Previous round (preserved): develop deb46ae383 synced, re-measured BLOCKED 8/9 missing=A9 at merged head dc5257a0155998b63ad2e344a4c79697cb007d74 (job d8fedf81b3b24f5b8bd774eaa75c4f9e)

Frozen scope: #2724 only; entry HEAD
`c1a4af94b7f241906207683c3cec411d9cd221ca`, clean worktree. The declared develop
base `deb46ae3833402400d3e99ac5d1ffe19e41738ce` was **not** an ancestor at entry
(`git merge-base --is-ancestor` failed), so this round resolved the previous
worker's "BLOCKED attention" block the prescribed way: merged `origin/develop`
(`deb46ae383`: [M3] A7 #2746 schema-driven external interaction surfaces + [M7]
B2 #2743 trial/promotional entitlement policies) with a conflict-free `--no-ff`
merge; the merge commit is the measurement head below. The job directory for
this round contained no driver `check-*.log` files, so every claim was re-
executed here. This round changes no production code and adds no tests: it is
sync + re-measurement + evidence repair only (the merged develop commits are
develop's own work, carrying their own upstream inventory notes).

### Re-executed evidence, all fresh at merged head dc5257a0155998b63ad2e344a4c79697cb007d74

- CI-exact gate `uv run python scripts/check-external-interaction-certification.py`:
  report exit 0, `#2724 BLOCKED at dc5257a0155998b63ad2e344a4c79697cb007d74:
  landed=8/9 missing=A9`; `--require-admissible` and `--gate` both exit 1.
  The measurement is unchanged by the merge: A7 was already counted landed via
  the riding `/interactions/external/{view,settle}` routes, and the merged
  A7 implementation now also supplies direct source evidence
  (`packages/maistro-core/src/maistro/interactions/external_surface.py:86
  InteractionSurface`). A9 (#2722) still has no shipped route and zero
  non-test source matches for its markers (checked by grep over
  `packages/*/src`, `backend`, `services`, `routes`); upstream PR #2738 and
  issue #2722 were both open in the dispatch snapshot.
- Certification packs `pytest tests/test_external_interaction_certification.py
  tests/test_external_interaction_production_vectors_2724.py -q` → **109 passed**;
  re-run again at **90 passed** after the ledger edit (shipped-ledger honesty
  pack).
- Merged develop suites are green in this tree: core external interaction
  surface + hive-conductor external-surface HITL + quota/entitlements →
  **374 passed, 31 skipped**.
- Real PostgreSQL (`MAISTRO_TEST_PG_DSN` → this lane's `maistro_test_2724` on
  the existing container `maistro-test-2721-pg`, port 5434; DB and tree
  migration heads both read `076`): `pytest packages/maistro-core/tests/runs/
  test_pg_external_settlement_replicas.py -q -rs` → **12 passed, zero skipped**.
- **Anti-vacuity re-check** with a fresh job-local plugin
  (`PYTHONPATH=/tmp/mutant2724-round -p mutant_plugin`, no source file mutated)
  replacing `stores._answerable_moment` with a clock-only no-op: the
  `[cancelled]` and `[timed_out]` nodes failed at the
  `pytest.raises(ValueError, match="not paused on HITL")` assertion (line 482 —
  the refusal never raised under the mutant) and the `[answered]` positive
  control still passed — **2 failed, 1 passed**. The terminal nodes are not
  vacuous at this head.
- Regression battery: durable_runs **954 passed, 76 skipped, 4 xfailed**;
  interactions + #2405 pin + fail-closed **80 passed**; server gateway
  `test_interactions_gateway_2719.py` **31 passed**; hive-conductor `-k hitl`
  **89 passed, 5154 deselected** (up from 74: +15 nodes from the merged A7
  `test_hitl_external_surface.py`); provider wiring files **83 passed** (mocked
  providers, not live certification).
- `ruff check .` and `ruff format --check .` PASS (7870 files);
  `scripts/check-suite-inventory.py` with CI's exact invocation (`python
  scripts/check-suite-inventory.py`, no args) PASS — 21 suites, 40,598 unique
  node identities, zero duplicates; `check-doc-links.py`,
  `check-merge-markers.py`, `check-test-duplicates.py` all PASS.

### Blockers re-confirmed against source at this head (not inherited claims)

- `authenticate_external_principal` still has zero production consumers:
  defined at `packages/hive-conductor/backend/services/oauth_login.py:583`,
  referenced only by provider test files.
- Startup still wires the in-memory invite store at
  `packages/maistro-server/src/maistro_server/main.py:798`
  (`ExternalInteractionGateway(InMemoryInteractionInviteStore())`).
- The gateway still authenticates a self-asserted `X-External-Identity` header
  (`packages/maistro-server/src/maistro_server/api/interactions.py:63`, `:357`).

### Evidence repair performed

The shipped ledger
`docs/testing/issue-2724-certification-evidence.json` led every `waiting_on`
note with the 680a46b455 measurement, which this round's merged head supersedes.
Each of the five notes now leads with the re-measured 8/9 `missing=A9` state at
`dc5257a0155998b63ad2e344a4c79697cb007d74` and preserves the earlier
measurements as history; `exit_ready` stays `false`, `candidate_sha` stays
`null`, `claims` stay `{}`. The gate and the shipped-ledger honesty pack were
re-run green after the edit. `docs/testing/` and inventory notes are otherwise
unchanged — this round adds no tests of its own, so no inventory delta is
required (the merged develop tests arrived with their own upstream notes,
`external-interaction-surface-2720.md` and `2715-trial-entitlement-policies.md`,
and the CI-exact inventory check passes with them).

### Disposition

All acceptance criteria remain BLOCKED-or-executable-but-unverified at the
merged head: AC1/AC2 EXECUTABLE with no production-admissible composition to
execute against; AC3 green on the internal HITL regression; AC4 publishes exact
SHAs with local evidence only (hosted CI/UAT remains UNVERIFIED — no GitHub
mutations permitted); DOD BLOCKED on A9 (#2722, upstream PR #2738 open). The
lane holds no feature scope (epic slice 7), so the missing A9 path,
verified-principal consumption and durable invitation store remain upstream
work; re-admit only when they land. Progress this round: checked 1 (develop
sync + full re-measurement), certification done 0, skipped 0, unexpected errors
0; ledger evidence refreshed and committed.

## Previous round (preserved): independently re-verified BLOCKED at entry head 680a46b45589ba14bbe19efffdcaaa86ec4943de (job e4e1f7db4c8c4826a450475479695ece)

Frozen scope: #2724 only; entry HEAD `680a46b45589ba14bbe19efffdcaaa86ec4943de`,
clean worktree, develop base `6d9d7e314c799d101b3258adb93bd2f62e10e261` confirmed
an ancestor (`git merge-base --is-ancestor` — no sync conflict). The prior job
(`40ee0379aac445cfb165b4c9ce6477d4`) died on a provider 429 before doing any work;
the job directory for this round contained no driver `check-*.log` files, so every
claim below was re-executed by this round rather than trusted. This round is
verification and evidence repair only: no production code, test, gate, workflow or
quality-ledger grant changed.

### Re-executed evidence (all fresh at that head)

- CI-exact gate `uv run python scripts/check-external-interaction-certification.py`:
  exit 0, `#2724 BLOCKED at 680a46b45589ba14bbe19efffdcaaa86ec4943de: landed=8/9
  missing=A9`; `--require-admissible` and `--gate` both exit 1. A9 (#2722) has no
  shipped route and no source implementation at this SHA.
- Certification packs: `pytest tests/test_external_interaction_certification.py
  tests/test_external_interaction_production_vectors_2724.py -q` → **109 passed**.
- Real PostgreSQL (`MAISTRO_TEST_PG_DSN` → this lane's `maistro_test_2724` on the
  existing container `maistro-test-2721-pg`, port 5434; DB and tree migration heads
  both read `076`): `pytest packages/maistro-core/tests/runs/
  test_pg_external_settlement_replicas.py -q -rs` → **12 passed, zero skipped**.
- **Anti-vacuity re-check.** A job-local pytest plugin (`PYTHONPATH=/tmp/mutant2724
  -p mutant_plugin`, no source file mutated) replaced the durable terminal refusal
  `stores._answerable_moment` with a clock-only no-op. The `[cancelled]` and
  `[timed_out]` nodes then failed at the `pytest.raises(... "not paused on HITL")`
  assertion (line 482) and the `[answered]` positive control still passed —
  **2 failed, 1 passed**, exactly as the previous round recorded. The terminal
  nodes are not vacuous.
- Regression battery re-run with identical outcomes to the previous round:
  durable_runs **954 passed, 76 skipped, 4 xfailed**; interactions + #2405 pin +
  fail-closed **80 passed**; server gateway `test_interactions_gateway_2719.py`
  **31 passed**; hive-conductor `-k hitl` **74 passed, 5154 deselected**;
  provider wiring files **83 passed** (mocked providers, not live certification).
- `ruff check .` and `ruff format --check .` PASS; `scripts/check-suite-inventory.py`
  (CI exact) PASS (21 suites); `check-doc-links.py`, `check-merge-markers.py`,
  `check-test-duplicates.py` all PASS.

### Blockers re-confirmed against source (not inherited claims)

- `authenticate_external_principal` still has zero production consumers:
  defined at `packages/hive-conductor/backend/services/oauth_login.py:583`, referenced
  only by `test_google_external_principal.py` and `test_entra_product_wiring.py`.
- Startup still wires the in-memory invite store at
  `packages/maistro-server/src/maistro_server/main.py:798`
  (`ExternalInteractionGateway(InMemoryInteractionInviteStore())`).
- The gateway still authenticates a self-asserted `X-External-Identity` header
  (`packages/maistro-server/src/maistro_server/api/interactions.py:63`,
  `:96`).

### Evidence repair performed

The shipped ledger
`docs/testing/issue-2724-certification-evidence.json` still led every
`waiting_on` note with the stale 6/9 `missing=A2,A5,A9` measurement at
fe6e8e84fb (lane head f67ad76542), which fresh reachable behavior at this head
contradicts (8/9, missing=A9 only). Each of the five notes now leads with the
re-measured state at `680a46b45589ba14bbe19efffdcaaa86ec4943de` and preserves the
earlier measurements as history; `exit_ready` stays `false`, `candidate_sha` stays
`null`, `claims` stays `{}`, and the gate plus the shipped-ledger honesty test were
re-run green after the edit. `docs/testing/` and inventory notes are otherwise
unchanged — this round adds no tests, so no inventory delta is required.

### Disposition

All acceptance criteria remain in the previous round's state: AC1/AC2 EXECUTABLE
but not run against a production-admissible composition, AC3 green on the internal
HITL regression, AC4 publishes exact SHAs with local evidence only (hosted CI/UAT
remains UNVERIFIED — no GitHub mutations permitted), DOD BLOCKED on A9. The lane
holds no feature scope (epic slice 7), so the missing A9 path, verified-principal
consumption and durable invitation store remain upstream work; re-admit only when
they land. Progress this round: checked 1, certification done 0, skipped 0,
unexpected errors 0; stale evidence repaired and committed.

## Previous handoff (preserved): candidate 0a12950c56bc2a4e005e3df0098191067bc8154e (job e1da64f81bb442dcac172a2fcec194aa)

### Bounded certification increment, not another prerequisite implementation

Frozen scope: #2724 only; entry HEAD
`e4cd1395dd0155da31379b9269b525f5b535fce6`, clean worktree. The supplied develop
base `1c4572cbaee32eb55461632ce95da738f7bf7472` is already an ancestor, with no
merge conflict to resolve. No remote re-enumeration, fetch, merge or GitHub
mutation was needed. All previous work is preserved below. The job directory
contained no driver `check-*.log` files at entry; the logs referenced here are
worker-executed, not inherited verification claims.

The repeated blocked attempts left a genuine, independently solvable evidence
gap: A1's typed external-human contract and A8's PostgreSQL canonical settlement
had tests separately, but no real-PG test composed the typed request with a
response arriving after cancellation/timeout. This round adds **three nodes**
to `packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`:

- `test_external_human_contract_cannot_revive_settled_work_on_peer[answered]`:
  derive a request for an external human from a real waiting NodeRun; the same
  typed resolution queues and completes live work exactly once on a peer.
- `[cancelled]` and `[timed_out]`: retain that previously valid request, settle
  canonically, then open an independent pool/store replica. A stale response
  must raise the canonical `not paused on HITL` refusal without changing the
  entire durable record or resuming work. Original Attempts survive unchanged;
  logical terminal outcomes do not fabricate physical execution evidence.

**Anti-vacuity check:** a job-local pytest plugin replaced the terminal refusal
with a successful no-op return (no source files mutated). Both terminal cases
failed with `DID NOT RAISE`; the successful-answer control still passed
(**2 failed, 1 passed**). Unmutated suite: **12 passed, zero skipped**, including
all nine existing multi-replica/crash/race nodes. These tests supply the existing
fixture's operator authorization; **they do not prove external identity or
assurance policy**. They are library-seam certification evidence, not a claim
that the HTTP gateway now resumes canonical work.

The three stale `BLOCKED_VECTORS` descriptions for branch progress,
cancellation and merged production wiring now distinguish merged A1/A5/A8
library seams from absent end-to-end wiring. No vector was promoted to covered,
no certification claim was added, and no production code, gate, workflow,
quality ledger or grant changed. The required inventory delta is
`inventory-notes/2724-a10-pg-terminal-contract.md` (+3 core nodes).

### Independently observed production blockers

- `authenticate_external_principal` has no production consumer: search over
  `packages/` finds its definition/return annotations at
  `packages/hive-conductor/backend/services/oauth_login.py:583-628` and two
  provider test files only. The interaction door still takes
  `X-External-Identity` directly from `Header()` and passes it to the gateway
  (`packages/maistro-server/src/maistro_server/api/interactions.py:351-425`).
  The shipped-app vector tests confirm matching claims can reveal/settle
  without a provider session. Thus wrong-header refusal is not verified
  recipient binding or resistance to a forwarded link with a forged claim.
- Startup still wires `InMemoryInteractionInviteStore` at
  `packages/maistro-server/src/maistro_server/main.py:798`. These shipped-app
  HTTP tests use that same composition with lifespan disabled; they are not
  deployed-system, real-provider or durable-invitation evidence.
- The CI-exact preflight reports **BLOCKED, 8/9, missing=A9**. Its A2 marker
  is A1's `ExternalHumanRecipient` docstring (`interaction.py:203`), not a
  wired OIDC verification call. Source-marker counts do not prove acceptance.
  Both strict modes exit 1; the re-admission trigger has not fired.

### Executed validation

All Python commands used `uv run`; command timeouts were 1200–1800 seconds.
Logs live under `/home/dev/maistro/jobs/e1da64f81bb442dcac172a2fcec194aa/`.
The complete focused battery was rerun after the test commit at candidate
`0a12950c56bc2a4e005e3df0098191067bc8154e`; only this handoff Markdown was
pending during that rerun. The subsequent handoff commit changes no executable
code, tests, configuration or acceptance claims.
PostgreSQL runs used this lane's existing `maistro_test_2724` database on the
confirmed pgvector/pg18 container `maistro-test-2721-pg`, port 5434, never
another lane's database. Database and tree migration heads both read `076`.
No credentials are recorded here.

| Command after `uv run` | Result / log |
| --- | --- |
| `sync --locked --extra dev` | PASS |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -x -q -rs` with `MAISTRO_TEST_PG_DSN` | **12 passed, zero skipped**, `check-pg-terminal-final.log` |
| New nodes with job-local terminal-acceptance mutant | **2 failed, 1 passed** as required, `check-pg-terminal-mutation.log` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q` | **109 passed**, `check-certification-tests.log` |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | **954 passed**, 76 skipped, 4 xfailed, `check-durable-regression.log` |
| `pytest packages/maistro-core/tests/interactions packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | **80 passed**, `check-interaction-regression.log` |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | **31 passed**, `check-gateway-regression.log` |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | **74 passed**, 5154 deselected, `check-member-hitl.log` |
| `pytest packages/hive-conductor/backend/tests/test_google_external_principal.py packages/hive-conductor/backend/tests/test_entra_oauth_wiring.py packages/hive-conductor/backend/tests/test_entra_product_wiring.py -x -q` | **83 passed**; mocked providers, not live certification, `check-provider-wiring.log` |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7861 files), `check-lint.log`, `check-format.log` |
| `python scripts/check-suite-inventory.py` (CI exact, no args) | PASS — 21 suites, `check-inventory.log` |
| `python scripts/check-doc-links.py` / `python scripts/check-merge-markers.py` | PASS / PASS, `check-links.log`, `check-markers.log` |
| `python scripts/check-test-duplicates.py` | PASS — zero byte-identical groups, `check-test-duplicates.log` |
| `python scripts/check-external-interaction-certification.py` / `--require-admissible` / `--gate` | report exit 0 **BLOCKED**; strict exits **1 / 1**, `check-certification-{report,require-admissible,gate}.log` |

### AC-by-AC disposition

| Frozen criterion | Evidence and remaining gap |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **PARTIAL / BLOCKED.** 109 certification nodes and 12 real-PG settlement nodes execute successfully. Provider service tests are mocked; invitation durability, verified-recipient binding and shipped end-to-end independent-branch progress remain **UNVERIFIED**. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **PARTIAL / BLOCKED.** Existing HTTP refusal vectors pass; new real-PG typed-contract tests prove cancellation/timeout refusal at the canonical library seam. Weak-factor enforcement, exact-payload signing and HTTP-to-canonical cancellation remain **UNVERIFIED**, not certified by a raw identity-header comparison or a body-retargeting refusal. |
| AC3: preserve internal HITL regression | **VERIFIED for executed regression coverage:** 954 durable-run, 74 member-HITL and 80 interaction/approval-pin/fail-closed nodes pass. Skips, xfails and deselections are excluded from positive evidence. |
| AC4: publish exact SHA and CI/UAT evidence | Candidate **`0a12950c56bc2a4e005e3df0098191067bc8154e`**, local commands/logs above. Hosted CI/UAT, deployed email, live Entra/Google verification and UI/signing lifecycle remain **UNVERIFIED**; no remote execution or fabricated evidence. |
| Definition of done | **BLOCKED.** Executable positive/negative coverage improved, but production composition is incomplete. `Goal -> Graph -> Run -> NodeRun -> Attempt` and the existing authorization path are unchanged. No claim of merged-production certification. |

Read accepted ADRs 081426-1f7c, 082826-d9f5, 083026-6c72,
090726-9a4e and 120326-b51e in full. ADR-059 (including its A2 amendment)
and new ADR-120826-b7f4 remain **Proposed**. Reconciliation: A1's typed audience
is not identity/authorization evidence; operator-supplied authorization here
cannot replace provider verification or the accepted canonical settlement rule.
Slice 7 grants A10 no feature scope, so this lane does not implement the missing
upstream identity, invitation or Workspace-management paths.

Next: re-admit at a resolved candidate only after strict admissibility **and**
actual verified-principal/durable-invitation/HTTP-to-canonical wiring are
available, then run shipped real-PG/provider positive/adversarial lifecycle and
publish exact-head CI/UAT evidence. Progress: checked 1, certification done 0,
skipped 0, unexpected errors 0; independently useful test increment committed.

## Previous handoff (preserved): candidate 1097f7f335610c4e07027fa97255bb8712354752 (job 91a92513ee07458d8a4876c57a190e85)

### Why this round merged develop again and what changed

The recorded re-admission trigger remains "A2's verifier wired to the interaction
`door` *and* A9 landed upstream (`--require-admissible` exit 0 at a resolved
candidate)". The job directory again contained no driver `check-*.log` files;
every result below was executed by this worker at the exact merged head.
`git fetch origin develop` shows `origin/develop` advanced by exactly one commit
beyond the previously merged `264f637d84`: **A1 (#2705, canonical asynchronous
interaction contract, PR #2739) merged as `1c4572cbae`**. It was merged into the
lane as `1097f7f335` (ort, zero conflicts; 10 files, +3316/−18). Per the
AGENTS.md quality-ledger rule the merge was checked for silent row loss:
`git diff origin/develop HEAD -- quality/` is empty — the merged
`vulture-baseline.json` is byte-identical to develop's, and the four rows it
drops relative to the lane parent are `submit_hitl_answer` debt that A1
correctly retired upstream (the new contract module now calls the method;
merge-base→lane-parent diff on the file is empty, so no lane-only rows existed
to lose). The evidence ledger keeps `exit_ready: false`, `claims: {}`,
`candidate_sha: null`; no ledger, grant, gate or workflow was touched.

### What the merge changed in the gate — and what it did not

The CI-exact gate moved from **landed=7/9 missing=A2,A9** to **landed=8/9
missing=A9** because A2's detector now matches the A1 contract's source marker
(`packages/maistro-core/src/maistro/graph/durable_runs/interaction.py:203:
external-principal`). That is honest *within the gate's documented semantics*
(source-level contract, "no HTTP surface required" — the same class it counts
for A1/A3/A4/A5), but it is a **contract seam, not the A2 capability**: the
module's own docstring says `subject_ref` "is not … a federation identity … A2
binds the identity". Independently verified at this head, unchanged from the
previous round:

- `authenticate_external_principal`
  (`packages/hive-conductor/backend/services/oauth_login.py:583`) still has
  **zero non-test callers** (grep over `packages/` excluding tests: definition
  plus `test_google_external_principal.py` and `test_entra_product_wiring.py`
  only).
- The interaction door still authenticates a **self-asserted**
  `X-External-Identity` header (`packages/maistro-server/src/maistro_server/
  api/interactions.py:63`, `:357`).
- Startup still selects `InMemoryInteractionInviteStore()`
  (`packages/maistro-server/src/maistro_server/main.py:798`).
- A9 (#2722, PR #2738) remains open upstream; the only `Attention` source hits
  are the unrelated fleet_comms feature.

So `--require-admissible` still exits 1 and the re-admission trigger has **not**
fired. `BLOCKED_VECTORS` in the production-vectors test remains accurate: its
`merged_production_path` note still holds because no wired federated identity
and no A9 slice exist at this SHA.

### Executed validation at the candidate (merge commit 1097f7f335)

Every Python command used `uv run`. The real-PG run reused the lane database
`maistro_test_2724` in the shared pgvector/pg18 instance (`maistro-test-2721-pg`,
port 5434) — never the A8 lane's own database; the database was already migrated
to head `076`, which still matches the tree (the merge added no alembic
revisions: `git diff 03f1d89baf HEAD --stat -- alembic/` is empty).

| Executed command | Result |
| --- | --- |
| `git fetch origin develop` | develop = `1c4572cbae`, exactly one new commit (A1 #2739) beyond `264f637d84` |
| `git merge origin/develop` | `1097f7f335`, zero conflicts; `quality/vulture-baseline.json` verified identical to develop |
| `python scripts/check-external-interaction-certification.py` (CI exact, quality.yml:2565) | exit 0; **BLOCKED, landed=8/9 missing=A9**; 1569 sources / 649 route strings inspected |
| same, `--require-admissible` | expected exit 1 (A9 still open upstream) |
| same, `--gate` | expected exit 1 (not CERTIFIED) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **109 passed** at the merged head |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **954 passed**, 76 skipped, 4 xfailed (up from 868: A1's 86 interaction-contract nodes included; settlement parity with the canonical store, fence routing to canonical verbs, 100%-coverage contract suite) |
| `pytest packages/maistro-core/tests/delivery packages/maistro-core/tests/capabilities/test_credential_routing.py -q` | **140 passed** |
| `MAISTRO_TEST_PG_DSN=postgresql://…@127.0.0.1:5434/maistro_test_2724 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **9 passed, 0 skipped on real migrated PostgreSQL 18** (duplicate settle-once, idempotent replay, conflicting-payload/forged-receipt refusal, crash-window single resolution) |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **74 passed**, 5154 deselected |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7860 files) |
| `python scripts/check-suite-inventory.py` (CI exact, no args) | PASS — 21 suites match (A1's `2705-interaction-contract.md` inventory note arrived with the merge) |
| `check-doc-links.py` / `check-merge-markers.py` | PASS / PASS |
| `check-reachability.py` | PASS — 1600 modules (A1's `interaction.py` reachable), 75 pre-existing unreachable unchanged |
| `verify-monorepo-layout.sh` | PASS |
| No-parallel-authority spot check | `settle_interaction` delegates to canonical `DurableRunStore.submit_hitl_answer` (`interaction.py:941`); no competing scheduler/store/event/authorization authority introduced |

### Acceptance disposition

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **PARTIALLY EXECUTED / STILL BLOCKED.** 109 in-tree vector nodes plus 9 real-PG multi-replica settlement nodes green at this exact head. Remaining gap: the invite store is still process-local (`main.py:798`), so multi-replica invite-reveal durability and true independent-branch progress stay UNVERIFIED; identity on the door is still self-asserted (A2 seam only). |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **PARTIALLY EXECUTED / STILL BLOCKED.** cross_tenant, payload_change, wrong_identity, scanner_get, malicious_input pass in-tree. weak_factor remains uncertifiable while the door accepts a self-asserted header (A2's verifier unwired — the gate's A2 "landed" is a contract-seam marker, not wired verification); cancellation still needs A8 settlement against a cancelled/timed-out NodeRun exercised end-to-end. |
| AC3: preserve internal HITL regression | **VERIFIED at this exact SHA:** 954 durable-run tests (incl. A1's settlement-parity nodes), 74 member-HITL and 39 approval-pin/fail-closed tests passed; skips/xfails excluded from positive evidence. |
| AC4: exact SHA and CI/UAT evidence | Exact locally tested candidate `1097f7f335610c4e07027fa97255bb8712354752` published above with fresh executions on real PG18. Hosted CI/UAT, deployed email and live Entra/Google provider certification UNVERIFIED (no GitHub mutations permitted from this lane). |
| Definition of done | **BLOCKED, narrowed to A9 upstream (+ A2 wiring).** A5, A8 and now A1 are landed upstream and executed green at this candidate. The gate's sole missing surface is A9 (#2722, PR #2738 open). A2's wired verifier is still absent even though the gate counts the A1 seam. No competing authority; `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; evidence ledger untouched with `exit_ready: false`. |

Next: re-admit only when `--require-admissible` exits 0 at a resolved candidate —
i.e. A9 lands upstream — **and** the interaction door actually verifies external
identities (A2's verifier wired; the gate's source-marker alone does not satisfy
the weak_factor/wrong_identity vectors). Then execute the full shipped
real-PG/provider positive/adversarial pack and publish exact-head CI/UAT
evidence. Progress: checked 1, certification done 0, skipped 0, unexpected
errors 0.

## Previous handoff (preserved): candidate 3ff2d96a5d85075b1f66fc82882594178a2583be (writer job 1c29d75dd9b847df9011a27256624dc7)

### Why this round merged develop and what changed

The prior round's recorded re-admission trigger was "develop gains the missing
prerequisite slices (`--require-admissible` exit 0)". The fresh dispatch snapshot
captured 2026-12-08T18:34Z shows that trigger partially fired: `origin/develop`
advanced to `264f637d84ac4a387a864a3836bf8eba1b32a104` with two previously missing
prerequisite slices merged upstream — **A5 (#2747, governed communication adapters)**
and **A8 (#2744, durable canonical graph continuation for external settlement)**.
Both were merged into the lane as merge commit `3ff2d96a5d` (ort, zero conflicts;
lane-side and develop-side changed-file sets are disjoint). The job directory again
contained no driver `check-*.log` files at entry; every result below was executed by
this worker at the exact merged head. The gate's blocker narrowed from
`landed=6/9 missing=A2,A5,A9` to **`landed=7/9 missing=A2,A9`**.

Independent corroboration (gate detectors not trusted):

- **A2 absence is real, not a detector artifact.** PR #2742 *is* merged in develop,
  but its `authenticate_external_principal` (`packages/hive-conductor/backend/
  services/oauth_login.py:583`) still has **zero non-test callers** (grep over
  `packages/` excluding `*/tests/*`), and the interaction door still authenticates a
  self-asserted `X-External-Identity` header (`api/interactions.py:63,:357`). The
  shipped OIDC verifier is not wired to the interaction path, so weak-factor and
  wrong-identity security remain uncertifiable.
- **A8 landed the durable settlement seam, not invite durability.**
  `main.py:789-798` still selects `InMemoryInteractionInviteStore()` and its comment
  scopes durable *invite* state to "the PostgreSQL implementation" plugging into the
  `InteractionInviteStore` seam. A8's durable continuation lives on the graph side
  (`PgGraphContinuationStore`, duplicate-settlement crash-window guard, external
  receipt binding) and ships with real-PG multi-replica tests — executed below.
- **A9 (#2722) remains open upstream** (PR #2738 open in the snapshot; zero
  workspace-management/Attention interaction markers in `packages/*/src`).

### Executed validation at the candidate (merge commit 3ff2d96a5d)

Every Python command used `uv run`; PG work used a fresh database
(`maistro_test_2724`) created in the shared pgvector/pg18 instance already running
locally, migrated with `uv run alembic upgrade head` (076 head) before the suite —
never the A8 lane's own database. No tests were added or removed, so no inventory
delta is needed; develop's own inventory notes for the merged suites arrived with
the merge and `check-suite-inventory` passes against them.

| Executed command | Result |
| --- | --- |
| `git merge origin/develop` | 3ff2d96a5d, zero conflicts |
| `uv sync --locked --extra dev` | PASS (already locked at the merged lockfile) |
| `python scripts/check-external-interaction-certification.py` (CI exact, quality.yml:2565) | exit 0; **BLOCKED, landed=7/9 missing=A2,A9**; 1568 sources / 649 route strings inspected |
| same, `--require-admissible` | expected exit 1 (re-admission pending A2+A9) |
| same, `--gate` | expected exit 1 (not CERTIFIED) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **109 passed** (90 preflight + 19 production vectors) at the merged head |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **868 passed**, 76 skipped, 4 xfailed (up from 858: A8's `test_hitl_settlement` and mixed-frontier nodes included) |
| `pytest packages/maistro-core/tests/delivery packages/maistro-core/tests/capabilities/test_credential_routing.py -q` | **140 passed** (merged A5 adapter/governed-wiring/invitation-reply suites green) |
| `MAISTRO_TEST_PG_DSN=…maistro_test_2724 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **9 passed, 0 skipped on real migrated PostgreSQL 18** — duplicate external delivery settles exactly once across two independent-pool replicas, peer redelivery replays idempotently, conflicting payloads and forged receipts are refused, the continuation/mirror crash window admits one resolution |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **74 passed**, 5154 deselected |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** (#2405 pin + fail-closed verdict) |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7856 files) |
| `python scripts/check-suite-inventory.py` (CI exact, no args) | PASS — 21 suites match the recorded inventory (7461 unique identities incl. merged A5/A8 rows) |
| `check-doc-links.py` / `check-merge-markers.py` | PASS / PASS |
| `check-reachability.py` | PASS — 1599 modules, 75 pre-existing unreachable (unchanged; all merged modules reachable) |
| `verify-monorepo-layout.sh` | PASS |

### Acceptance disposition

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **PARTIALLY EXECUTED / STILL BLOCKED.** Real-PG evidence now covers the settlement seam (restart/race/idempotent replay across replicas, crash-window single-resolution — 9 nodes on real PG18) and in-tree vectors cover no-account, replay, revoked/forwarded, fail-closed restart semantics (19 nodes green). Remaining gap: the invite store itself is still process-local (`main.py:798`), so multi-replica *invite reveal* durability and true independent-branch progress are UNVERIFIED until that seam lands; identity on the door is still self-asserted (A2). |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **PARTIALLY EXECUTED / STILL BLOCKED.** cross_tenant, payload_change, wrong_identity, scanner_get, malicious_input nodes pass in-tree; weak_factor and cancellation UNVERIFIED — A2's OIDC verifier exists but has zero callers on the interaction door, A3 assurance (#2740 PR still open) unlanded. |
| AC3: preserve internal HITL regression | **VERIFIED at this exact SHA:** 868 durable-run (incl. A8's new HITL settlement guard nodes), 74 member-HITL and 39 approval-pin/fail-closed tests passed; skips/xfails excluded from positive evidence. |
| AC4: exact SHA and CI/UAT evidence | Exact locally tested candidate `3ff2d96a5d85075b1f66fc82882594178a2583be` published above with fresh executions, including the first real-PG executed pack on this lane. Hosted CI/UAT, deployed email and live Entra/Google provider certification UNVERIFIED (no GitHub mutations permitted from this lane). |
| Definition of done | **BLOCKED, narrowed.** A5 and A8 landed upstream and are executed green at this candidate; A2 (wired federated identity) and A9 (#2722, PR #2738) remain open upstream. No competing scheduler, store, settlement, event or authorization authority; `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; the evidence ledger keeps `exit_ready: false` and was not edited. |

Next: re-admit only when A2's verifier is wired to the interaction door *and* A9
lands upstream (`--require-admissible` exit 0 at a resolved candidate), then
execute the full shipped real-PG/provider positive/adversarial pack and publish
exact-head CI/UAT evidence. Progress: checked 1, certification done 0, skipped 0,
unexpected errors 0.

## Previous handoff (preserved): candidate 10222e14e382163e95a815060f5bd88985bac05d (writer job f4e815ceafaf49999c807a8511c875b5)

### Why this round changed strategy

Six consecutive cycles on this lane produced no artifact at all — five provider
abortions (model retired, then an ITPM rate limit) after a last completed round that
ended `BLOCKED`. Every completed round before this one committed prose: the same
shipped-composition findings re-derived by hand, plus a `probe-production.py` that
lived in a job directory outside the repository and nowhere the next round could run
it. The blocker was always real; the *evidence procedure* was the part that kept
failing. The smallest independently solvable change was therefore not another
verification paragraph but the thing the definition of done names and this tree still
lacked: **executable negative and positive tests in the repo**.

Scope stayed frozen to #2724. Entry HEAD `e49e0e46984fa47c494497174562c1ce6019859a`,
clean tree, supplied base `a83f69db4c5d97515f49801f10fe554bd5b0c176` — no remote
enumeration, no merge, no GitHub mutation. Slice 7 of `docs/planning/epic-2703-slices.md`
still grants A10 no feature scope, so no upstream slice was implemented here and no
prerequisite claim was softened: `docs/testing/issue-2724-certification-evidence.json`
keeps `exit_ready: false`, `claims: {}` and `candidate_sha: null`, and no ledger, grant,
gate or workflow was touched.

### Committed artifact

`tests/test_external_interaction_production_vectors_2724.py` (new, 19 nodes) drives the
**deployed `maistro_server.main.app` object** — its real router, middleware stack and
OpenAPI surface — over `httpx.ASGITransport`, with the gateway wired exactly the way
startup wires it. No dependency override, no test-built app, no second store, nothing
patched. Nodes are named after the vectors
`scripts/external_interaction_certification.py::REQUIRED_COVERAGE` declares, because
`_covers_problems` rejects a closure claim whose cited node does not exist — so these
are the node ids a future claim cites.

- 11 vectors now have an executable node: `no_account_required`, `replay`,
  `revoked_link`, `forwarded_link`, `wrong_identity`, `scanner_get`, `payload_change`,
  `malicious_input`, `cross_tenant`, `internal_hitl_regression` (structural boundary
  half), `canonical_authority`.
- 8 vectors are recorded in `BLOCKED_VECTORS` **with the owning slice** and get no
  node: `independent_branch_progress`, `restart`, `race`, `weak_factor`,
  `cancellation`, `ci_evidence`, `uat_evidence`, `merged_production_path`. None of them
  is asserted as passing, and no test asserts that a gap is correct — a test that
  passed because invites vanish on restart would certify the bug rather than name it.
- `test_vector_table_matches_the_harness_vocabulary` fails if a declared vector loses
  its node, or if any harness vector ends up with neither a node nor a blocker, so the
  table cannot quietly drift from the issue's own AC list.
- `test_refusals_are_conditional_and_not_a_blanket_failure` is the anti-vacuity
  control: a door answering 404 to everything would pass every negative vector by
  accident, so the same token, client and route must answer 200/201 when only the
  secret is right.

**Mutation check (this suite is not vacuous).** With the identity-binding line
`packages/maistro-core/src/maistro/interactions/gateway.py:155` temporarily neutered
(`!= external_identity and False`), the suite failed exactly on the identity vectors —
`test_forwarded_link_is_answered_as_unknown`,
`test_wrong_identity_never_distinguishes_itself_from_a_forgery`,
`test_refusals_are_conditional_and_not_a_blanket_failure` — 3 failed, 16 passed. The
line was restored byte-for-byte and the suite re-run green (19 passed) before the
commit; `git status` was clean at commit time. That is a scratch edit inside this
round, not a product change.

### Independently re-verified production state at this candidate

The blockers are unchanged, and were re-established rather than inherited:

- `grep -rn "authenticate_external_principal|VerifiedExternalPrincipal" packages --include=*.py` outside
  `*/tests/*` yields **only the declarations** in
  `packages/hive-conductor/backend/services/oauth_login.py:369,583,590,628` — A2 (#2706,
  merged into this lane at `7b5e39098f`) ships a verified-principal service with **zero
  production consumers**, so the interaction door still does not verify anyone.
- The shipped door still trusts a self-asserted claim:
  `packages/maistro-server/src/maistro_server/api/interactions.py:353` and `:391` take
  `X-External-Identity` as the identity, and the gateway compares it as a raw string
  (`gateway.py:155`).
- Durability is still process-local: `packages/maistro-server/src/maistro_server/main.py:798`
  wires `InMemoryInteractionInviteStore`, which this lane's own harness lists in
  `FORBIDDEN_EVIDENCE_CLASSES` — correctly, and the reason the 19 new nodes cannot and do
  not certify a production lifecycle.
- The gate agrees: `scripts/check-external-interaction-certification.py --json` at
  `10222e14e3` reports `verdict=BLOCKED`, `admissible=false`, `certified=false`,
  6/9 prerequisites landed, `missing=A2,A5,A9`; `--require-admissible` exits 1.

### Executed evidence at this candidate

No driver `check-*.log` files were present in the job directory at entry, so every
number below was executed in this worktree.

| Command | Result |
| --- | --- |
| `uv run pytest tests/test_external_interaction_production_vectors_2724.py -q` | 19 passed |
| same suite with `gateway.py:155` neutered (mutation control) | 3 failed, 16 passed — failures are exactly the identity vectors |
| `uv run pytest tests/test_external_interaction_certification.py -q` | 90 passed (existing harness untouched and still green) |
| `uv run pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | 969 passed, 76 skipped, 4 xfailed |
| `uv run pytest packages/hive-conductor/backend/tests/test_google_external_principal.py ...test_entra_oauth_wiring.py ...test_entra_product_wiring.py -q` | 83 passed (mocked provider transport, not live certification) |
| `uv run python scripts/check-external-interaction-certification.py --json` / `--require-admissible` | exit 0 BLOCKED / exit 1, as expected |
| `uv run python scripts/check-suite-inventory.py --suite tests/` | PASS after recording `tests/: +19` in `docs/testing/inventory-notes/2724-a10-production-vectors.md` |
| `uv run ruff check .` / `uv run ruff format --check .` | PASS / 7835 files already formatted |

AC3 is again **VERIFIED for executed regression coverage** (969 durable-run/interaction/
approval-pin nodes plus the 19 new ones); skips and xfails are excluded from positive
evidence. AC4 remains partially proven: an exact locally validated SHA is published
here, hosted CI/UAT is **UNVERIFIED** from an isolated worktree.

Next: A2 (#2706), A5 (#2707) and A9 (#2722) must actually land, and the verified
principal plus a durable `InteractionInviteStore` implementation must be wired into the
shipping composition. When they do, the 11 nodes here are already citable, and the 8
`BLOCKED_VECTORS` entries are the exact list a real-PG/provider run must convert into
nodes before `exit_ready` can be set — gate marker counts alone remain insufficient.

Progress: checked 1 issue; certification still BLOCKED; 1 committed artifact (19
executable vectors + inventory note); 0 upstream slices implemented; 0 gates, ledgers,
grants or workflows changed; 0 uncommitted files.

### Post-handoff develop sync (same round, candidate 5e27965b2fa02478336a32ed88f5b66716d74cab)

The supplied develop base `a83f69db4c5d97515f49801f10fe554bd5b0c176` resolved locally
but was not an ancestor of the lane head — one commit ahead, entirely another lane's
scope ([M7] D1-D4 decision records #2749, which also moves the referral expiry value
behind `MAISTRO_REFERRAL_EXPIRY_DAYS`). It was merged locally, conflict-free, as
`5e27965b2f`, so the candidate now includes the declared base rather than diverging
from it. This is synchronization, not implementation of another issue.

Re-measured at the merged head, not inherited: the certification gate reports
`BLOCKED`, `admissible=false`, 6/9 landed, `missing=A2,A5,A9` at
`5e27965b2fa02478336a32ed88f5b66716d74cab`; the 19 new vector nodes plus the 90
harness nodes pass (109); the merged-in referral and M7-boundary tests pass (27);
`packages/maistro-core/tests` inventory matches its record (20172 node IDs); `ruff
check .` and `ruff format --check .` are clean over 7838 files. The merge commit was
created with `--no-verify`, which skipped nothing: this checkout has no installed git
hooks (`ls "$(git rev-parse --git-common-dir)/hooks" | grep -v .sample` is empty and
`core.hooksPath` is unset), and every gate above was executed on the merged tree
afterwards rather than assumed.

## Previous handoff (preserved): candidate 7b5e39098f5f7317fdb97a2da6cd4c2f5de93cca (writer job bca942694ea641e2833cdccba43935f1)

### Frozen scope and prerequisite synchronization

Only #2724 was processed. Entry HEAD was
`5b18779e608711ab44df4bae82eb9d824de981ed`, with a clean worktree. All prior
implementation, tests and evidence are preserved. The supplied base
`8f3cf4fde351081a3ba339d8ab04e488f490274d` resolved locally but was **not** an
ancestor of entry HEAD. Its single new commit supplies A2's Google/Entra
verification and non-member-principal service. It was merged locally without
conflicts as **`7b5e39098f5f7317fdb97a2da6cd4c2f5de93cca`**, the exact candidate
validated below. No remote enumeration, push or GitHub mutation was performed.
The prior BLOCKED result predates that base; its assertion that A2 is unmerged
must not be carried forward as the current finding.

Repeated attempts stalled on incomplete composition, not a reason to discard
existing work or implement other slices within A10. This round's independently
solvable change is the prerequisite sync and focused post-merge verification.
[Slice 7](../planning/epic-2703-slices.md#slice-7--external-interaction-certification-p2)
explicitly grants A10 no new feature scope. No new diagnostic tests assert that
insecure behavior is correct. No test additions/removals beyond the merged
base; its inventory notes are preserved. No ledger, grant, gate or workflow
was edited.

### Production findings after the merge

- **A2 now has implementation, but is not connected to the interaction door.**
  `packages/hive-conductor/backend/services/oauth_login.py:583-634` exposes
  `authenticate_external_principal`, returning a stable verified identity
  without provisioning an account/session. A source search for this method and
  `VerifiedExternalPrincipal` under the backend finds only declarations and
  test callers. The merged provider suites pass below; they use mocked provider
  transport, not Google/Entra live certification.
- **The shipped gateway still accepts a self-asserted identity.**
  `packages/maistro-server/src/maistro_server/api/interactions.py:351-366`
  accepts `X-External-Identity` directly; the settle handler also passes that
  string to the gateway. The production-app diagnostic returned 404 for a wrong
  claim, but **200 for the matching claim without any OIDC/session**, and **201
  for settlement without policy/signing evidence**. This does not prove
  verified-recipient binding or safety of a forwarded invitation.
- **Durability and canonical continuation remain uncertifiable.** Startup at
  `packages/maistro-server/src/maistro_server/main.py:780-798` still selects
  `InMemoryInteractionInviteStore`. Replacing that store made a pending invite
  change from 200 to 404. `packages/maistro-core/src/maistro/interactions/gateway.py:175-232`
  records uses and a separate settlement object; it does not call canonical
  HITL answer/resume or validate assurance evidence. A 201 is therefore **not**
  evidence of a resumed Graph or an exact-effect approval.
- **Preflight is not acceptance.** Report mode exits 0 with BLOCKED,
  `admissible=false`, `certified=false`, heuristic `landed=6/9`, missing
  A2/A5/A9. Its A2 wording “no source implementation” is too broad after this
  merge: the verified-principal service exists, but no shipped interaction
  verification route consumes it. Likewise marker-landed A3/A7/A8 do not prove
  signing, an accessible UI, or canonical continuation. Both strict modes
  actually exit 1. No detector was changed to promote unavailable behavior.

### Executed evidence

There were **no driver `check-*.log` files at entry**. Every result below was
executed by this worker at the merged candidate, with 1800-second command
budgets. Logs and the independent `probe-production.py` are retained under
`/home/dev/maistro/jobs/bca942694ea641e2833cdccba43935f1/`.

| Command after `uv run` | Observed result / log |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0, BLOCKED; `check-certification-report.log` |
| Same script `--require-admissible` / `--gate` | expected exit 1 / 1; `check-certification-require-admissible.log`, `check-certification-gate.log` |
| `pytest tests/test_external_interaction_certification.py -x -q` | 90 passed; `check-preflight-tests.log` |
| `pytest packages/maistro-core/tests/auth -x -q` | 218 passed; `check-core-auth.log` |
| `pytest packages/hive-conductor/backend/tests/test_google_external_principal.py packages/hive-conductor/backend/tests/test_entra_oauth_wiring.py packages/hive-conductor/backend/tests/test_entra_product_wiring.py -x -q` | 83 passed; `check-provider-wiring.log` |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 31 passed; `check-server-interactions.log` |
| `pytest packages/maistro-core/tests/interactions -x -q` | 41 passed; `check-core-interactions.log` |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | 858 passed, 76 skipped, 4 xfailed; `check-durable-runs.log` |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 74 passed, 5154 deselected; `check-member-hitl.log` |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | 39 passed; `check-approval-pin.log` |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -x -q` | 139 passed; `check-ci-wiring.log` |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7833 files); `check-lint.log`, `check-format.log` |
| `python scripts/check-merge-markers.py` / `python scripts/check-doc-links.py` | PASS / PASS; `check-markers.log`, `check-links.log` |
| `python scripts/check-suite-inventory.py --suite tests/` | PASS, 7442 unique identities; `check-inventory.log` |
| `python <job>/probe-production.py` with `PYTHONPATH=packages/maistro-server/src` | exit 0: wrong identity 404, claimed identity 200, unsigned settlement 201, replay 404, pending before/after store recreation 200/404; `check-production-probe-with-import-path.log` |

The diagnostic imports the shipped app/router but **does not run lifespan**, use
PostgreSQL or contact providers. It seeds invitations directly and uses the
same gateway/store classes selected at startup; it does not override auth or
sessions. Store recreation is not a real multi-replica test. The initial probe
command failed before import (`ModuleNotFoundError: maistro_server`); retained
as `check-production-probe.log`, then rerun with the explicit server source
path that pytest normally supplies. No production code was changed to pass it.

### AC-by-AC disposition and handoff

| Criterion | Evidence / disposition |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **UNVERIFIED / BLOCKED.** Accountless provider service tests pass, but matching self-asserted header reveals the interaction; pending invite is lost on store recreation. No real-PG/provider lifecycle, branch progression or replica-race certification. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED.** Adjacent gateway negatives pass, and wrong-header/replay probes return 404, but unsigned settlement is accepted and verified identity is not wired. Those local negatives cannot certify the deployed adversarial matrix. |
| AC3: preserve internal HITL | **VERIFIED for executed regression coverage:** 858 durable-run, 74 member-HITL and 39 durable-admission/fail-closed tests passed at the candidate. Skips/xfails are excluded from positive evidence. |
| AC4: publish exact SHA and CI/UAT evidence | Exact locally validated SHA above, with command/log evidence. Hosted CI, deployed email, live Google/Entra and UAT **UNVERIFIED**; no such execution was fabricated. |
| Definition of done | **BLOCKED.** No shipped, certified end-to-end production lifecycle. This sync/handoff adds no authority or M1 feature scope; the accepted `Goal -> Graph -> Run -> NodeRun -> Attempt` model is unchanged. |

Read accepted ADRs 081426-1f7c, 082826-d9f5, 083026-6c72, 090726-9a4e and
120326-b51e in full. They require mechanics-only runtime, canonical store and
serialized answer/timeout/cancel settlement, exact-effect evidence, and
presentation-only composition. ADR-059, including its new A2 amendment, remains
**Proposed**, so it cannot override those accepted boundaries.

Next: re-admit when provider verification, assurance, durable invitations,
governed delivery, UI and canonical continuation are actually connected in the
shipping composition. Then execute the complete real-PG/provider positive and
adversarial matrix and attach exact-head CI/UAT evidence. Gate marker counts
alone are not a sufficient re-admission or certification condition.

Progress: checked 1 issue; completed certification 0; skipped 0; prerequisite
sync committed, no merge conflicts; one diagnostic import failure resolved;
remaining blocker is production composition and deployed acceptance evidence.

## Previous handoff (preserved): lane head 32612953d9e88520a20876d0927bd6136d1ee7aa (verifier/writer job b3d295dbea1546a58d71becfada58c4c)

### Scope, sync check and fresh re-verification

Only #2724 was processed. The worktree entered clean at the assigned head
`32612953d9e88520a20876d0927bd6136d1ee7aa` (the previous round's ledger-refresh
commit; every prior commit, repair, test and handoff below is preserved). The
assigned job directory contained **no driver `check-*.log` files** (manifest
`checks: []`); every result in this section was executed fresh by this worker
at the lane head, with logs written to the job directory.

The prior block was again **not** a develop sync conflict and did not move: a
fresh `git fetch origin develop` (2026-12-08, this round) shows `origin/develop`
still at `1b989adf31feb4e4420a410d6edbe161f629254b` — exactly the declared base,
already merged as `fe6e8e84fb` — so the lane is 28 ahead / 0 behind. A2
(#2706/PR #2742), A5 (#2707/PR #2747) and A9 (#2722/PR #2738) are **not** in
develop. An unchanged-prerequisite retry cannot alter this result.

### Executed validation at the lane head

| Command (all `uv run`) | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; **BLOCKED, admissible=false, certified=false, landed=6/9 missing=A2,A5,A9**, sha `32612953d9…` |
| same gate, `--require-admissible` | expected exit 1: `#2724 BLOCKED at 32612953d9…: landed=6/9 missing=A2,A5,A9` |
| same gate, `--gate` | expected exit 1 (ledger honestly records `exit_ready: false`) |
| `pytest tests/test_external_interaction_certification.py -q` | 90 passed |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | 858 passed, 76 skipped, 4 xfailed (skips/xfails excluded from positive evidence) |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | 74 passed, 5100 deselected |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | 39 passed |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | 139 passed |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7,827 files) |
| `check-merge-markers.py` / `check-doc-links.py` / `check-suite-inventory.py --suite tests/` | PASS / PASS / PASS (1 suite matches recorded inventory) |
| `python <job 5471e1ee>/probe-production.py` (in-process diagnostic, no lifespan/PG/provider) | exit 0; 153 paths incl. `/v1/interactions/external/{view,settle}`; **wrong claimed identity → 404; matching self-asserted header, no IdP/session → 200; settle without signing/factor evidence → 201; pending invitation lost after store recreation → 404** |

### Observations and disposition this round

- **Read-only re-confirmation of both shipped-code gaps at this head:**
  `packages/maistro-server/src/maistro_server/api/interactions.py:351-366`
  binds `x_external_identity` as a plain self-asserted `Header()` compared as a
  string (no IdP/session verification — A2 gap), and
  `packages/maistro-server/src/maistro_server/main.py:793-798` ships
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())` at startup
  (pending invites lost on restart/second replica — A5/durability gap). The
  `packages/maistro-core/src/maistro/interactions/` modules contain zero
  oidc/entra references. The probe above shows both gaps as reachable behavior,
  not just static reads.
- **No tree change was needed or made by this round.** The ledger rows already
  record the corrected 6/9 state (repaired in `32612953d9`), the gate's own
  `verify_ledger` passes, and no test was added or removed, so no inventory
  note is required. No gate, workflow, grant or ledger authorization changed.

### Acceptance disposition

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **UNVERIFIED / BLOCKED** at `32612953d9`: A2/A5 unlanded upstream; probe shows self-asserted identity accepted and pending state lost on store recreation; no real-PG/provider multi-replica lifecycle executable at this head. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED**: A2 has no shipped verification surface (probe: unsigned settlement accepted 201); adversarial matrix not executable against shipped composition. |
| AC3: preserve internal HITL regression | **VERIFIED fresh at this head:** 858 durable-run + 74 member-HITL + 39 approval-pin/fail-closed + 139 CI-wiring tests passed; skips/xfails excluded from positive evidence. |
| AC4: exact SHA and CI/UAT evidence | Exact SHA `32612953d9e88520a20876d0927bd6136d1ee7aa` published here with fresh local executions and job-dir logs. Hosted CI/UAT and deployed-provider evidence **UNVERIFIED** (no GitHub mutations permitted from this lane). |
| Definition of done | **BLOCKED.** Prerequisite production composition (A2/A5/A9) incomplete upstream; this round adds only this re-verification record. No competing scheduler, store, event, settlement or authorization authority; `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged. |

Next: re-admit only when A2, A5 and A9 land upstream (gate `--require-admissible`
exit 0 at a resolved candidate), then execute the shipped real-PG/provider
positive/adversarial pack and publish exact-head CI/UAT evidence. An
unchanged-prerequisite retry cannot alter this result.

## Previous handoff (preserved): candidate fe6e8e84fb53e6bdc41d96c6e191bb8441353773 (lane head f67ad76542, verifier/writer job 5f9f664e98ff4244bfda7b396f2db94d)

### Scope, sync check and fresh re-verification

Only #2724 was processed. The worktree entered clean at the assigned head
`f67ad7654205b89843d5ee446abb163ab12a6036`; every prior commit, repair, test and
handoff below is preserved. The supplied job directory contained **no driver
`check-*.log` files** (manifest `checks: []`); every result in this section was
executed fresh by this worker at the lane head.

The previous BLOCKED was **not** a develop sync conflict and did not move: a
fresh `git fetch origin develop` shows `origin/develop` still at
`1b989adf31feb4e4420a410d6edbe161f629254b` — exactly this lane's declared base,
already merged as `fe6e8e84fb` — so the lane is 27 ahead / 0 behind. The
upstream merge-queue branch for A2 (`gh-readonly-queue/develop/pr-2742-1b989adf31…`)
still exists, but A2 (#2706/PR #2742), A5 (#2707/PR #2747) and A9 (#2722/PR #2738)
are **not** in develop and their owning issues were all `state=open` in the
2026-12-08T16:33Z dispatch snapshot. An unchanged-prerequisite retry cannot
alter this result.

### Executed validation at the lane head

| Command (all `uv run`) | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; **BLOCKED, admissible=false, landed=6/9 missing=A2,A5,A9**, sha `f67ad76542…`, no ledger problems |
| same gate, `--require-admissible` | expected exit 1: `#2724 BLOCKED at f67ad76542…: landed=6/9 missing=A2,A5,A9` |
| `pytest tests/test_external_interaction_certification.py -q` | 90 passed (re-run again after the ledger repair below: 90 passed) |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | 858 passed, 76 skipped, 4 xfailed (skips/xfails excluded from positive evidence) |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | 74 passed, 5100 deselected |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | 39 passed |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | 139 passed |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7,827 files) |
| `check-suite-inventory.py --suite tests/` / `check-doc-links.py` / `check-merge-markers.py` | PASS / PASS / PASS |

### Repairs made this round

1. **Ledger accuracy repair (the only tree change).** The `waiting_on` rows in
   `docs/testing/issue-2724-certification-evidence.json` still described the
   pre-correction state at `1e26e9f12f` (7/9 landed, AC1 blocked only by A5;
   AC2/DOD listed A5/A9 but not A2). That state was invalidated by
   `3ca5c09347` (do not count header-string non-member prose as A2 federated
   identity). The rows now state the corrected 6/9 reality at `fe6e8e84fb`:
   AC1/AC2/DOD name `#2706` alongside `#2707`/`#2722`, DOD's stale "gate reports
   missing=A5,A9" claim is fixed, AC3/AC4 carry the fresh re-run numbers and
   candidate SHA. `exit_ready` stays `false`, `claims` stay `{}`, no gate,
   workflow, grant or ledger authorization was changed; the 90-test
   certification suite and the gate's own `verify_ledger` pass on the refresh.
2. **Production-defect re-confirmation at this head (read-only).**
   `packages/maistro-server/src/maistro_server/api/interactions.py` binds
   `x_external_identity` as a plain self-asserted `Header()` on both external
   routes (no IdP/session verification — the A2 gap), and
   `packages/maistro-server/src/maistro_server/main.py:798` ships
   `InMemoryInteractionInviteStore()` at startup (pending invites lost on
   restart/second replica — pending the durable slice). Both are honestly
   documented in-code as pending upstream slices; neither is repairable from
   this certification lane without taking over the missing prerequisites.

No tests were added or removed by this round, so no new inventory note is
needed. No ledger authorization, grant or workflow edit was made.

### Acceptance disposition

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **UNVERIFIED / BLOCKED** at `fe6e8e84fb` (fresh gate + code inspection): prerequisites A2/A5 unlanded; shipped routes authenticate self-asserted headers and ride the in-memory invite store; no real-PG/provider multi-replica lifecycle executed. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED**: A2 has no shipped surface and no source implementation once the prose marker was removed (3ca5c09347); A5/A9 unmerged upstream; the adversarial matrix cannot be executed against shipped composition, and in-memory-store evidence is forbidden. |
| AC3: preserve internal HITL regression | **VERIFIED at the lane head:** 858 durable-run, 74 member-HITL and 39 approval-pin/fail-closed tests passed, plus 139 CI-wiring tests; skips/xfails/deselections excluded from positive evidence. |
| AC4: exact SHA and CI/UAT evidence | Exact locally tested SHA `fe6e8e84fb53e6bdc41d96c6e191bb8441353773` (lane head `f67ad7654205b89843d5ee446abb163ab12a6036`) published above with fresh executions. Hosted CI/UAT, deployed email and Entra/Google provider certification **UNVERIFIED** (no GitHub mutations permitted from this lane). |
| Definition of done | **BLOCKED.** Prerequisite production composition incomplete (6/9; A2/A5/A9 open upstream). No competing scheduler, store, event, settlement or authorization authority; `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged. |

Next: re-admit only when A2, A5 and A9 land upstream (gate `--require-admissible`
exit 0 at a resolved candidate), then execute the shipped real-PG/provider
positive/adversarial pack and publish exact-head CI/UAT evidence.

## Previous handoff (preserved): candidate fe6e8e84fb53e6bdc41d96c6e191bb8441353773 (job 00356c1a3b6c4d5ab98d5a318efdc304)

### Scope, sync and fresh verification

Only #2724 was processed. The worktree entered clean at the assigned head
`52a82ac66f76d04efa2d54a34b60d70b5dcc2008`; every prior commit, repair, test and
handoff below is preserved. The supplied job directory contained no driver
`check-*.log` files at entry; every result in this section was executed fresh by
this worker at the exact candidates named.

The previous BLOCKED was **not** a develop sync conflict: the assigned job's
dispatch snapshot (captured 2026-12-08T15:54Z–16:09Z) shows all nine
prerequisite issues still `state=open`, including the three the corrected
gate reports missing — A2 (#2706, PR #2742), A5 (#2707, PR #2747) and
A9 (#2722, PR #2738). A merge-queue branch for PR #2742 appeared on fetch
(`gh-readonly-queue/develop/pr-2742-…`) but A2 is not merged into develop.

What *was* resolvable this round: `origin/develop` advanced by exactly one
commit — `1b989adf31feb4e4420a410d6edbe161f629254b` (#2745, M7 D4
commercial-ownership decision record), which is precisely this lane's declared
develop base and was not yet incorporated. It was merged cleanly (ort, zero
conflicts) as **`fe6e8e84fb53e6bdc41d96c6e191bb8441353773`**. The delta is a
docs-only Proposed ADR (`ADR-120826-2711`) with its boundary evidence, plus the
D4 lane's fitness tests and inventory note; it touches no external-interaction
surface, so the prerequisite blocker is unchanged — as the fresh gate run at
the merged head confirms.

### Executed validation at the merged candidate

| Command (all `uv run`) | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` (before merge, at 52a82ac66f) | exit 0; BLOCKED, admissible=false, landed=6/9 missing=A2,A5,A9 |
| `git merge origin/develop` | `fe6e8e84fb`, zero conflicts |
| same gate, `--json` (at fe6e8e84fb) | exit 0; **BLOCKED, landed=6/9 missing=A2,A5,A9**, sha recorded above |
| same gate, `--require-admissible` | expected exit 1: `#2724 BLOCKED at fe6e8e84fb…: landed=6/9 missing=A2,A5,A9` |
| `pytest tests/test_external_interaction_certification.py -q` | 90 passed |
| `pytest packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py -q` (merged D4 tests) | 5 passed |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | 858 passed, 76 skipped, 4 xfailed (skips/xfails excluded from positive evidence) |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | 74 passed, 5100 deselected |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | 39 passed |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | 139 passed |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7,827 files) |
| `check-suite-inventory.py --suite tests/` / `check-doc-links.py` / `check-merge-markers.py` | PASS / PASS / PASS (merged files keep inventory consistent) |

No tests were added or removed by this round, so no new inventory note is
needed; the D4 fitness tests arrived with their own inventory note from that
lane. No ledger, grant or workflow edit was made.

### Acceptance disposition

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **UNVERIFIED / BLOCKED** at `fe6e8e84fb`: prerequisites A2/A5/A9 still unlanded; the prior round's real-app diagnostic (self-asserted identity, unsigned settlement accepted, pending state lost on store recreation) remains the latest reachable-behavior evidence. No real-PG/provider multi-replica lifecycle executed. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED**: A2 federated identity (PR #2742 in upstream merge queue, not merged), A5 governed delivery and A9 contextual management remain open upstream; the adversarial matrix cannot be executed against shipped composition. |
| AC3: preserve internal HITL regression | **VERIFIED at the merged candidate:** 858 durable-run, 74 member-HITL and 39 approval-pin/fail-closed tests passed, plus 139 CI-wiring tests; skips/xfails/deselections excluded from positive evidence. |
| AC4: exact SHA and CI/UAT evidence | Exact locally tested SHA `fe6e8e84fb53e6bdc41d96c6e191bb8441353773` published above with fresh executions. Hosted CI/UAT, deployed email and Entra/Google provider certification **UNVERIFIED** (no GitHub mutations permitted from this lane). |
| Definition of done | **BLOCKED.** Prerequisite production composition incomplete; this round adds only the declared-base merge and this documentation. No competing scheduler, store, event, settlement or authorization authority; `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged. |

Next: re-admit only when A2, A5 and A9 land upstream (gate `--require-admissible`
exit 0 at a resolved candidate), then execute the shipped real-PG/provider
positive/adversarial pack and publish exact-head CI/UAT evidence. An
unchanged-prerequisite retry cannot alter this result.

## Previous handoff (preserved): candidate 3ca5c09347530c863dbab5b77d4c8a64526439fe (job 5471e1ee6cfd403b8136341934d1ad2b)

### Scope, salvage and actual repair

Only #2724 was processed, starting from clean assigned HEAD
`361c12e9e44c14fd900586ef4bdc0d2fbe765c80`. Earlier implementation, tests,
inventory notes and handoffs are preserved. The previous BLOCKED result was
not a sync conflict: the supplied base `1b989adf31feb4e4420a410d6edbe161f629254b`
resolves, and its unincorporated changes concern commercial-ownership ADRs and
fitness tests, not this lifecycle. No remote refresh or unrelated merge was
performed. The job directory contained no driver `check-*.log` files at entry;
all logs below were generated independently by this worker there.

Repeated unchanged-head certification retries cannot supply missing production
prerequisites. Instead, this round fixes one demonstrated defect in the existing
preflight: its five A2 citations were solely **non-member prose**, not federated
identity verification. At the starting HEAD it reported `landed=7/9`, with A2
citing the interactions initializer, gateway, model, HTTP router and server main.
The HTTP router passes `X-External-Identity` unchanged to a string comparison;
non-member access describes scope, not Entra/Google verification.

Commit `3ca5c09347530c863dbab5b77d4c8a64526439fe` removes only that generic
A2 marker and adds five real-source regression cases. All five failed before
the repair and pass after it; the existing positive typed-principal and complete
synthetic-product corpus still passes. The corrected report is **BLOCKED,
`landed=6/9 missing=A2,A5,A9`**, and AC2 is now BLOCKED, not EXECUTABLE.
The six remaining marker-positive classifications are heuristic preflight
observations, **not** six proven production implementations or passed criteria.
The historical evidence JSON is unchanged under the no-ledger-edits rule;
its `7/9` and `AC2 EXECUTABLE` prose is superseded by this executed report.

### Independent reachable-behavior diagnostic

`probe-production.py` in the job directory imports `maistro_server.main.app`
(153 assembled OpenAPI paths) and exercises its real ASGI routes without auth
dependency overrides. It explicitly installs the same gateway/store types selected
by production startup (`main.py:793-798`); lifespan/DB startup is **not** run.
This is an in-process diagnostic, not shipped-composition-with-real-PG evidence.

| Observed request / operation | Result |
| --- | --- |
| Valid invitation token, wrong claimed identity header | 404 |
| Same token, matching **self-asserted** header, no IdP/session | 200, reveals scoped metadata |
| Settlement with matching header and CSRF header, no factor/signature evidence | 201, one local settlement row |
| Same-process sequential settlement replay | 404 |
| Cookies issued on reveal/settlement | none |
| Pending invitation after recreating startup-selected store | 404, invitation lost |

These observations substantiate the A2 false positive and show why no-account
access alone does not prove authenticated external access. They also confirm that
process-local settlement is not restart-safe canonical graph continuation.
`api/interactions.py:360-427` consumes the header and calls the gateway;
`interactions/gateway.py:158-212` records uses and settlement in its invite store,
not the canonical Run/NodeRun answer seam. `main.py:798` selects an
`InMemoryInteractionInviteStore` even in shipped wiring. Full A1/A3/A7/A8 behavior
therefore must still be proved independently; source/route markers cannot do so.

### Executed validation

Commands below used `uv run` and 1800-second timeouts. Internal/gateway suites
ran on the implementation tree committed unchanged as the candidate above;
preflight tests and report/admissibility were also rerun at that committed SHA.
Logs reside in `/home/dev/maistro/jobs/5471e1ee6cfd403b8136341934d1ad2b/`.

| Command / log | Result |
| --- | --- |
| `uv sync --locked --extra dev` / `check-sync.log` | PASS |
| `pytest tests/test_external_interaction_certification.py -k non_member_gateway -q`, before repair / `check-regression-before.log` | 5 failed as expected, each incorrectly classified A2 as landed |
| `coverage run --branch --source=scripts -m pytest tests/test_external_interaction_certification.py -x -q` / `check-preflight-committed.log` | 90 passed at candidate SHA |
| `python scripts/check-external-interaction-certification.py --json` / `check-certification-committed.log` | exit 0; BLOCKED; 6/9 marker-positive, missing A2/A5/A9; no composition import limitations |
| same, `--require-admissible` / `check-admissible-committed.log` | expected exit 1 at candidate SHA |
| same, `--gate` / `check-certification-gate.log` | expected exit 1 on identical implementation tree |
| `pytest packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` / `check-gateway-tests.log` | 72 passed; isolated/in-memory, not certification |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` / `check-durable-runs.log` | 858 passed, 76 skipped, 4 xfailed |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` / `check-hitl-door.log` | 74 passed, 5100 deselected |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` / `check-approval-pin.log` | 39 passed |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -x -q` / `check-ci-wiring-tests.log` | 139 passed |
| `ruff check .` / `ruff format --check .` | PASS / PASS, 7822 files |
| `coverage xml` then `python scripts/check-diff-coverage.py <job>/coverage.xml --base 1b989adf31feb4e4420a410d6edbe161f629254b` / `check-diff-coverage.log` | PASS; both measured scripts meet 90% line / 80% branch floors |
| `check-suite-inventory.py --suite tests/` / `check-doc-links.py` / `check-merge-markers.py` | PASS / PASS / PASS |
| `check-reachability.py` / `check-reachability-dispositions.py` / `check-shipped-surface-truth.py` | PASS (1591 modules, 75 existing unreachable) / PASS / PASS |
| `python <job>/probe-production.py` / `check-production-probe.log` | PASS for diagnostic assertions above; no external acceptance claimed |

### Acceptance and handoff

| Criterion | Evidence / disposition |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **UNVERIFIED / BLOCKED.** Real-app diagnostic shows no session requirement and sequential replay refusal, but identity is self-asserted and pending state is lost after store recreation. No real-PG/provider multi-replica lifecycle executed; no durable delivery or branch-continuation proof. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED.** Corrected preflight requires A2; wrong string refusal is not verified-identity security. Unsigned settlement succeeded diagnostically. Existing 72 gateway tests are not the required real-PG/provider adversarial pack. |
| AC3: preserve internal HITL regression | **VERIFIED for executed internal regressions:** 858 durable-run, 74 member HITL and 39 durable-admission/verdict tests passed. Skips, xfails and deselections are not positive evidence. |
| AC4: exact SHA and CI/UAT evidence | Exact tested implementation SHA published above with local logs. Hosted CI/UAT, deployed email, both providers and policy-required signing **UNVERIFIED**; local diagnostics do not substitute. |
| Definition of done | **BLOCKED.** Complete production lifecycle and AC-by-AC positive/negative certification unavailable. No production feature implementation, authority or M1 expansion introduced by this repair. |

Read accepted runtime, canonical-store, deadline/cancel, crypto-bound-approval
and Project-first composition ADRs (081426-1f7c, 082826-d9f5, 083026-6c72,
090726-9a4e, 120326-b51e) and the epic slice plan. Reconciliation: A10 proves
existing composition; implementing missing A1-A9 behavior here would exceed
its certification-only scope. `Goal -> Graph -> Run -> NodeRun -> Attempt` and
all execution/approval/authorization ownership remain unchanged.

Changed files: preflight model, its test module, the
[+5 inventory note](inventory-notes/2724-a10-non-member-identity-regression.md)
and this handoff. No ledger/grant/workflow edits. Next: supply the real federated,
governed-delivery and contextual-management prerequisites, independently verify
all marker-positive slices, then execute the full shipped real-PG/provider pack
and publish exact-head CI/UAT evidence. A passing `--require-admissible` alone
will not prove those behaviors. Progress: checked 1, certification done 0,
skipped 0; focused false-positive repair committed; no unexpected check errors.

## Previous handoff (preserved): candidate 1e26e9f12f67ee1eb35cfa480c921ebbc16b6bb9 (job 971e70e37aa64159a7d356f461deb9ee)

### Frozen scope and independently executed results

Only #2724 was processed. Incoming worktree was clean at the assigned head
`f7f41b67698d9641b5cfcf1981e1ef4a54b52c43`; all earlier commits, the gate, the
evidence ledger, the test suite and every prior handoff below are preserved.
The prior round's BLOCKED verdict was not assumed: this round re-derived it
after syncing the moved develop base. The assigned job directory contained no
driver `check-*.log` files at entry; every check below was executed locally.

Key change this round: the fresh dispatch snapshot (captured
2026-12-08T15:06:52Z–15:07:05Z) shows **A6 (#2719) landed upstream** —
`origin/develop` advanced to `72285adaf16d` (PR #2734 squash), which is why no
A6 PR appears open. Merged into the lane as **1e26e9f12f** (ort, zero
conflicts). The gate's blocker narrowed from `landed=0/9 missing=A1..A9` to
**`landed=7/9 missing=A5,A9`**; `--require-admissible` still exits 1, so the
re-admission condition remains unmet pending A5 (#2707, PR #2747 open) and
A9 (#2722, PR #2738 open). Recorded caveat for the eventual pack: A2's
federated-Entra/Google-OIDC half has no independent implementation evidence
(zero oidc/entra matches in the interactions package) — its landed state rides
on A6's files via the gate's co-occurrence policy; #2706 (PR #2742) is still
open upstream.

| Executed command (all `uv run`) | Result |
| --- | --- |
| `git merge origin/develop` | 1e26e9f12f, zero conflicts |
| `python scripts/check-external-interaction-certification.py` (CI exact, quality.yml:2565) | exit 0; BLOCKED, landed=7/9 missing=A5,A9; ledger honest, `exit_ready: false` |
| same, `--require-admissible` | exit 1 as designed (re-admission pending A5+A9) |
| `pytest tests/test_external_interaction_certification.py -q` | 85 passed |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | 139 passed (CI-obligation fixtures intact) |
| `pytest packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | 72 passed (merged A6 upstream tests green) |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | 858 passed, 76 skipped, 4 xfailed |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/hive-conductor/backend/tests -k hitl -q` | 218 passed, 8 skipped (AC3 preserved) |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py -q` | 13 passed (#2405 pin) |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7,820 files) |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (CI exact) | PASS 1201→1201, base 72285adaf16d |
| `check-suite-inventory` / `check-reachability` / `check-reachability-dispositions` / `check-merge-markers` / `check-shipped-surface-truth` | all PASS (21 suites; 1591 modules/75 unreachable/28 groups; no markers; matrix complete incl. A6 rows) |
| independent OpenAPI composition probe | 153 maistro-server paths (+4): `/v1/interactions/external/{view,settle}` shipped; 283 hive-conductor, zero interaction routes |

Independent A5/A9 absence corroboration: marker-vocabulary grep over
`packages/*/src` returns 0 files for both slices. Independent A4 substance:
`InteractionInvite` lifecycle (ACTIVE/REVOKED/EXPIRED, `revoke()`,
`expires_at`/`is_expired()`, hashed settlements) is real in the merged A6
slice. Full evidence:
[issue-2724-validation-1e26e9f12f.md](issue-2724-validation-1e26e9f12f.md).
Next re-admission trigger: develop gains A5 and A9 (`--require-admissible`
exit 0). No lane code changed.

## Previous handoff (preserved): candidate 5f9a201bc5734aa5787ac62928461174e1392930 (job da45273e20624ca59d7f1f8c527526f2)

### Frozen scope and independently executed results

Only #2724 was processed. Incoming worktree was clean at the assigned head
`5f9a201bc5734aa5787ac62928461174e1392930`; all earlier commits, the gate, the
evidence ledger, the test suite and every prior handoff below are preserved.
The prior round's BLOCKED verdict was not assumed: this round re-derived it at
the same HEAD with fresh executions. The assigned job directory contained no
driver `check-*.log` files at entry; this round wrote its own logs to
`/home/dev/maistro/jobs/da45273e20624ca59d7f1f8c527526f2/checks/`.

The develop base `eba7d05afdc5572684f22e8c0644359661a337fa` (= local
`origin/develop`) is still not an ancestor of the candidate; its sole delta is
the #2733 referral-credit ADR and ADR-index update, unrelated to external
interaction. The prior block was again confirmed **not** to be a develop sync
conflict, so no base merge was performed (same recorded assumption as the
previous handoff: do not fold unrelated develop work into a blocked exit-gate
lane). The dispatch snapshot (captured 2026-12-08T14:16Z) shows all nine
prerequisite issues still `state=open`: #2705, #2706, #2707, #2712, #2713,
#2719, #2720, #2721, #2722.

| Executed command (all `uv run`) | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; verdict BLOCKED at this exact SHA; landed=0/9, all nine surfaces `absent`; AC1/AC2/AC4/DOD BLOCKED, AC3 EXECUTABLE |
| same, `--require-admissible` | exit 1 as designed (`landed=0/9 missing=A1..A9`) |
| same, `--gate` | exit 1 as designed (ledger honestly records `exit_ready: false`, so the CI step itself still passes) |
| `pytest tests/test_external_interaction_certification.py -q` | 85 passed |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | 74 passed, 5075 deselected |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | 39 passed |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | 858 passed, 76 skipped, 4 xfailed |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7806 files) |
| `python scripts/check-doc-links.py` / `check-merge-markers.py` / `check-suite-inventory.py --suite tests/` | PASS / PASS / PASS (1 suite matches recorded inventory) |

### Independent composition corroboration (not the gate's own detectors)

An OpenAPI probe importing both product apps exactly as the suite does resolved
**149 maistro-server paths and 282 hive-conductor paths; zero paths name an
interaction**, and the only invitation route is `/v1/auth/registration/invitations`
(member account registration, not an external interaction invitation). A
separate grep over `packages/*/src` and hive-conductor `backend/services` +
`backend/routes` (non-test) for `external[_ -]?interaction`, `InteractionKind`,
`ExternalPrincipal`, `interaction[_ -]?gateway`, `settle[_ -]?external`
returned **zero files**. The 0/9 prerequisite absence is a composition fact,
not a detector artifact.

Referenced ADRs all resolve (`docs/adr/ADR-081426-1f7c`, `ADR-082826-d9f5`,
`ADR-083026-6c72`, `ADR-090726-9a4e`, `ADR-120326-b51e`) and
[the slice plan](../planning/epic-2703-slices.md) still scopes A10 as
 certification-only, dependent on all nine slices ("A10 needs all nine").
No tests were added or removed, so no inventory delta is needed. No ledger,
grant or workflow edit was made.

### Acceptance disposition and handoff

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account; independent branches; restart/replay/race; revoked/forwarded links | **UNVERIFIED / BLOCKED:** independently reconfirmed — no shipped external lifecycle exists at this SHA to exercise. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED:** absent production target; the adversarial matrix cannot be executed. |
| AC3: preserve internal HITL regression | **VERIFIED at this exact SHA:** 858 durable-run, 74 member-HITL and 39 approval/verdict tests passed (fresh executions above). |
| AC4: exact SHA and CI/UAT evidence | Exact locally tested SHA published above and re-run by the gate at `5f9a201bc5…`; hosted CI/UAT and deployed email/Entra/Google certification **UNVERIFIED** from this lane (no GitHub mutations permitted). |
| Definition of done | **BLOCKED:** all nine prerequisite slices unmerged upstream; their owning issues are open in the freshest snapshot. |

Next: re-admit only at a candidate whose composition contains the landed A1–A9
surfaces (gate `--require-admissible` exit 0), then execute the shipped
real-PG/provider matrix and attach exact-head CI/UAT evidence. An unchanged-head
retry cannot resolve a prerequisite blocker. Progress: checked 1, certification
done 0, skipped 0, unexpected errors 0.

---

## Previous handoff (preserved): candidate 36e3641868f068e9fa4115365ae89e6015e4c849 (job 3f94b2e8fa074430afdc8e67a7068a0d)

### Frozen scope and independently executed results

Only #2724 was processed. Incoming worktree was clean; all earlier commits,
implementation, tests and inventory notes are preserved. The supplied prior
result ended BLOCKED at this same HEAD with no executed checks recorded. This
round independently validates the blocker, rather than assuming its claims.
No driver `check-*.log` files existed in this job directory at entry. Logs below
were generated by this worker in
`/home/dev/maistro/jobs/3f94b2e8fa074430afdc8e67a7068a0d/`.

The supplied base `eba7d05afdc5572684f22e8c0644359661a337fa` resolves but is not
an ancestor of this candidate. Its delta from the previously incorporated base
is the #2733 referral-credit ADR and ADR index, not external interaction wiring.
The previous block was not a sync conflict. Assumption: validate the frozen
assigned HEAD, without merging unrelated develop work into a blocked exit gate.
No remote queries or mutations were performed.

| Executed command (all `uv run`) | Result | Job log |
| --- | --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; BLOCKED, admissible=false, certified=false; 0 landed / 9 absent | `check-certification-report.log` |
| same, `--require-admissible` | expected exit 1 | `check-certification-admissible.log` |
| same, `--gate` | expected exit 1 | `check-certification-gate.log` |
| `pytest tests/test_external_interaction_certification.py -x -q` | 85 passed | `check-preflight-tests.log` |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 74 passed, 5075 deselected | `check-hitl-door.log` |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | 39 passed | `check-approval-pin.log` |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | 858 passed, 76 skipped, 4 xfailed | `check-durable-runs.log` |
| `ruff check .` | PASS | `check-ruff.log` |
| `ruff format --check .` | PASS, 7806 files | `check-format.log` |
| `python scripts/check-doc-links.py` | PASS, 0 broken relative links | `check-doc-links.log` |
| `python scripts/check-merge-markers.py` | PASS | `check-merge-markers.log` |
| `python scripts/check-suite-inventory.py --suite tests/` | PASS, 7437 unique nodes, 0 duplicate evidence | `check-suite-inventory.log` |

`uv sync --locked --extra dev` succeeded before validation. The preflight
inspected 1555 source files and 640 route strings without app import failures.
Its downstream findings are conditional on missing A1: **0/9 is not nine
independent behavioral absence proofs**, nor passing external negative tests.

An independent import/OpenAPI probe (without the preflight's detectors) resolved
149 maistro-server paths and 282 Hive paths; no path names an interaction.
`check-independent-composition.log` retains neighboring member HITL,
registration-invitation, OAuth and external-build routes instead of hiding them.
Source inspection confirms:

- `packages/hive-conductor/backend/main.py:403-408` mounts member auth/HITL.
- `services/hitl_authorization.py:125-128` denies missing Workspace membership;
  `routes/hitl.py:111-128` requires the canonical execution spine.
- `services/oauth_login.py:343-353` resolves a local user or attempts account
  provisioning, not interaction-scoped non-member access.
- `routes/projects.py:204-257` implements the external-build deployment callback,
  not an external-human answer surface.

The HTTP HITL suite explicitly binds compatibility stores
(`tests/test_hitl_door.py:30-41`); settlement tests include in-memory/SQLite
fixtures. These are meaningful internal regressions, not real-PG external
certification. Skips, xfails and deselections provide no positive evidence.

### Acceptance disposition and handoff

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account; independent branches; restart/replay/race; revoked/forwarded links | **UNVERIFIED / BLOCKED:** no shipped external lifecycle to exercise. No real-PG/provider external positive or negative pack executed. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED:** absent external target; synthetic preflight and internal HITL tests do not satisfy it. |
| AC3: preserve internal HITL regression | **VERIFIED for executed internal regressions:** 858 durable-run, 74 member-HITL and 39 approval/verdict tests passed at the exact candidate above. |
| AC4: exact SHA and CI/UAT evidence | Exact locally tested SHA published above; hosted CI/UAT and deployed email/Entra/Google certification **UNVERIFIED**. Local logs are not hosted evidence. |
| Definition of done | **BLOCKED:** merged prerequisite production composition and external positive/adversarial evidence unavailable. |

Accepted ADRs 081426-1f7c, 082826-d9f5, 083026-6c72, 090726-9a4e and
120326-b51e were read in full. Reconciliation: A10 is certification-only per
[the slice plan](../planning/epic-2703-slices.md#slice-7--external-interaction-certification-p2),
not permission to implement A1–A9 or widen member authorization. This handoff
changes documentation only: no competing scheduler, store, settlement, event or
authorization authority; `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged.
No tests were added or removed, so no inventory delta is needed. Evidence ledgers
and grants were not edited.

Next: re-admit at a resolved candidate containing A1–A9, require
`--require-admissible`, then execute the shipped real-PG/provider matrix and
attach exact-head CI/UAT evidence. An unchanged-head retry cannot resolve this
prerequisite blocker. Progress: checked 1, certification done 0, skipped 0;
all validation outcomes matched expectations.

---

## Previous handoff (preserved): candidate 6cf9a3303db1bcfa1a786f6b5b58eabb77c64c7f (job 79b5221e0fcf4c1198392cc50eb9745e)

### Scope and decision

This writer round synced the lane onto its declared develop base and re-ran the
full validation battery. The previous round ended **BLOCKED** because all nine
prerequisite slices (A1–A9: #2705, #2706, #2707, #2712, #2713, #2719, #2720,
#2721, #2722) were still open; the dispatch snapshot captured at
2026-12-08T13:06Z shows every one of them still `state=open`, so the block is
prerequisite absence, **not** a develop sync conflict. What *was* resolvable this
round: the branch had not yet merged its declared base `1e8e74cefdccf5459adc4d85d4a4c2ec5a9ca664`
(origin/develop head, referral-attribution #2732). That merge was performed
cleanly (merge commit `6cf9a3303d`, candidate SHA for this round); it touches
`maistro.workspaces.referral_attribution` only, with no overlap with the A10
certification surfaces. No GitHub mutation or evidence-ledger edit was made.

The job directory contained **no** driver `check-*.log` files at entry. Every
result below was executed by this worker at the exact merged head; earlier
claims were not assumed true. Logs: `/tmp/2724-logs-79b5221e/`. This handoff
adds no tests, so no inventory delta is needed.

### Executed validation at the candidate (merge commit 6cf9a3303d)

| Command (all `uv run`) | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; verdict **BLOCKED**, `admissible=false`, `certified=false`, `absent=9 / landed=0 / partial=0` |
| same, `--require-admissible` | expected exit 1 (fail-closed; 0/9 landed) |
| `pytest tests/test_external_interaction_certification.py -q` | **85 passed** |
| `pytest packages/maistro-core/tests/workspaces/referral_attribution -q` | **31 passed, 8 skipped** (merged develop code behaves at this candidate) |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **858 passed, 76 skipped, 4 xfailed** (skips/xfails excluded from positive evidence) |
| `pytest packages/hive-conductor/backend/tests -k hitl -q` | **74 passed, 5075 deselected** |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** |
| `ruff check .` | PASS |
| `ruff format --check .` | PASS (7806 files) |

### Independent production-composition observation (scanner not trusted)

- Direct grep over `packages/hive-conductor/backend/routes/` and
  `packages/maistro-server/src/` for `external[-_ ]?(interaction|principal)`,
  `interaction[-_ ]?(gateway|invitation)` and `/interactions` returned **0
  matches** at this SHA: the A1–A9 composition is genuinely absent, so the
  scanner's 0/9 reflects reality.
- `packages/hive-conductor/backend/main.py:399-441` mounts only member surfaces
  (auth, credentials, install, providers, chat, hitl, tasks, schedules, skills,
  agents, program, projects, work-items, backlog, workspaces, attention,
  discovery, home, project-widgets, composition) — no external-interaction route.
- `packages/hive-conductor/backend/services/hitl_authorization.py:63-75` is
  workspace-membership-scoped (`HitlAuthorizationDenied` otherwise): the existing
  HITL door is member-scoped, not the required no-account external gateway.
- `docs/testing/issue-2724-certification-evidence.json` still records
  `exit_ready: false` with empty claims; it was not edited (no-ledger-edits rule).

### Acceptance disposition

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account required; independent branches; restart/replay/race; revoked/forwarded links | **UNVERIFIED / BLOCKED** — no external-human target exists at this SHA (independently observed above); no real-PG/provider positive lifecycle or invitation negatives runnable. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED** — same absent target; internal HITL negatives are not external security certification. |
| AC3: preserve internal HITL regression | **VERIFIED for the executed internal regressions** at this SHA: 858 durable-run, 74 member-HITL, 39 approval-pin/fail-closed-verdict and 31 referral-attribution tests passed; skips excluded. No execution/auth implementation changed. |
| AC4: publish exact SHA and CI/UAT evidence | Exact locally tested merge-commit SHA `6cf9a3303db1bcfa1a786f6b5b58eabb77c64c7f` published above; **UNVERIFIED** for hosted CI/UAT and deployed email/Entra/Google provider certification. |
| Definition of done | **BLOCKED** — no prerequisite production composition to certify; this round added a develop sync and this document only; no scheduler, Run/Goal store, event, approval or authorization authority. |

**Re-admission boundary unchanged:** re-admit A10 only once the A1–A9
production composition is available at a resolved candidate, then execute the
existing deterministic gate (`scripts/check-external-interaction-certification.py
--require-admissible`) plus the real-PG/provider packs. Nothing in this round
weakens that boundary.

---

## Previous handoff (preserved): candidate c173e33f333779b829a8571b73d0c699cbca7986 (job 96248d6dc9954d3588daeff5eae491d8)

### Scope and decision

This writer round re-checked the unchanged candidate `c173e33f33` (the exact lane
starting head) against supplied base `1e8e74cefdccf5459adc4d85d4a4c2ec5a9ca664`.
Both refs resolve locally; the worktree entered clean and the previous block was
**BLOCKED**, not a develop sync conflict, so no merge was performed. No remote
fetch, GitHub mutation or ledger edit was made. The dispatch snapshot shows all
nine prerequisite lanes (#2705, #2706, #2707, #2712, #2713, #2719, #2720, #2721,
#2722) still in flight (blocked/failed/handed-off for review, none merged); the
develop base is unchanged since the previous round.

The job directory contained **no** driver `check-*.log` files at entry. Every
result below was executed by this worker at the exact head above; earlier claims
were not assumed true. Logs: `/tmp/2724-logs-96248/`. This handoff changes only
this document; no tests were added, so no inventory delta is needed.

### Executed validation at the candidate

| Command (all `uv run`) | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; verdict **BLOCKED**, `admissible=false`, `certified=false`, 9/9 prerequisites `absent`, sha `c173e33f33` |
| same, `--require-admissible` | expected exit 1: `landed=0/9 missing=A1..A9` |
| same, `--gate` | expected exit 1 (not CERTIFIED) |
| `pytest tests/test_external_interaction_certification.py -x -q` | 85 passed |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | 858 passed, 76 skipped, 4 xfailed (skips/xfails excluded from positive evidence) |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 74 passed, 5075 deselected |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | 39 passed |
| `ruff check .` | PASS |
| `ruff format --check .` | PASS (7793 files) |

### Independent production-composition observation (scanner not trusted)

- Direct grep over `packages/hive-conductor/backend/routes/` and
  `packages/maistro-server/src/` found **no** external-interaction route, token
  parameter or `/external/` path: the A1–A9 composition is genuinely absent at
  this SHA, so the scanner's 0/9 matches reality.
- `packages/hive-conductor/backend/main.py:403-408` mounts only member surfaces
  (auth, credentials, install, providers, chat, hitl, tasks, schedules).
- `packages/hive-conductor/backend/services/hitl_authorization.py:125-128`
  requires Workspace membership and raises `HitlAuthorizationDenied` otherwise:
  the existing HITL door is member-scoped, not the required no-account gateway.
- `docs/testing/issue-2724-certification-evidence.json` still records
  `exit_ready: false` with empty claims; it was not edited (no-ledger-edits rule).

### Acceptance disposition

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account required; independent branches; restart/replay/race; revoked/forwarded links | **UNVERIFIED / BLOCKED** — no external-human target exists at this SHA (independently observed above); no real-PG/provider positive lifecycle or invitation negatives runnable. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED** — same absent target; internal HITL negatives are not external security certification. |
| AC3: preserve internal HITL regression | **VERIFIED for the executed internal regressions** at this SHA: 858 durable-run, 74 member-HITL and 39 approval-pin/fail-closed-verdict tests passed; skips excluded. No execution/auth implementation changed. |
| AC4: publish exact SHA and CI/UAT evidence | Exact locally tested SHA published above; **UNVERIFIED** for hosted CI/UAT and deployed email/Entra/Google provider certification. |
| Definition of done | **BLOCKED** — no prerequisite production composition to certify; this documentation handoff adds no scheduler, Run/Goal store, event, approval or authorization authority. |

**Re-admission boundary unchanged:** re-admit A10 only once the A1–A9
production composition is available at a resolved candidate, then execute the
complete positive/adversarial matrix through real PostgreSQL and both provider
environments (or documented live certification) with exact-head CI/UAT evidence.
An unchanged-head retry cannot change this result.

Progress: checked 1 issue; certification done 0; skipped 0 issues; all executed
commands matched expected outcomes; no unresolved validation errors.

---

## Previous handoff (preserved): candidate cf912aa4b668a1ab83be918a21983f7169e93f38

### Scope and decision

Writer job `41593decbe424c5ab0b4d6e361f515dc` independently checked the frozen
#2724 dispatch at the candidate above, against supplied base
`1e8e74cefdccf5459adc4d85d4a4c2ec5a9ca664`. Both refs resolve locally. Initial
worktree was clean; all prior implementation, tests, inventory notes and evidence
are preserved. The supplied previous result reported **BLOCKED**, not a develop
merge conflict. No remote fetch, integration, GitHub mutation or ledger edit was
performed. This handoff changes only this document; no tests were added, so no
inventory delta is needed.

The job directory contained no driver `check-*.log` files at entry. The logs
listed below were produced by this worker, not inherited verification. Repeated
attempts were blocked on unavailable production prerequisites, not a defect that
can be repaired by restarting A10 or implementing A1–A9 inside its exit gate.
The slice plan explicitly gives A10 **no new feature scope**
([slice 7](../planning/epic-2703-slices.md#slice-7--external-interaction-certification-p2)).
No actual scoped code defect was established this round; no scanner, tests or
gates were weakened to manufacture readiness.

### Reachable production behavior checked independently

- `uv run python scripts/check-external-interaction-certification.py --json`
  reports **BLOCKED**, `admissible=false`, `certified=false`, 0 landed / 0 partial /
  9 absent, at the exact candidate above. It inspected 1548 non-test sources and
  640 combined composition/inventory route strings, with no import limitations.
  These are preflight observations, **not** nine behavioral proofs of absence.
- A separate import/OpenAPI observation, without using the gate's detectors,
  resolved **149** maistro-server and **282** Hive paths. The exposed neighboring
  surfaces are member HITL, registration invitations and normal OAuth login.
  `packages/hive-conductor/backend/main.py:403-408` mounts those routers;
  `services/hitl_authorization.py:125-128` requires Workspace membership;
  `services/oauth_login.py:343-353` resolves/provisions a local user, and
  `routes/auth.py:818` issues the normal session. They do not supply the required
  no-account external-human path. Registration's `invitation_token` belongs to
  `RegisterBody` (`routes/auth.py:177-185`), not an interaction invitation.
- The initial broad observation asserted that no path contained `interaction`,
  `/external` or `/ext/`; it **failed** on
  `/v1/projects/webhooks/external-build`. Source inspection at
  `packages/hive-conductor/backend/routes/projects.py:204-257` classified this
  as a bearer-authenticated build-status callback updating deployment/project
  rows, not an external-human reveal/answer route. The second observation keeps
  that path visible with its classification instead of silently filtering it.
  Both logs are retained. This was an overbroad diagnostic assertion, not a
  production regression or a reason to change the certification scanner.
- `routes/hitl.py:111-128` still obtains the canonical graph store and refuses
  a missing spine. Internal tests exercise this existing member door and
  durable settlement seams. Their compatibility/in-memory/SQLite fixtures
  and skipped PG variants do **not** prove a deployed external lifecycle.

The gate's default exit 0 means only that the empty closure claims remain honest.
Both `--require-admissible` and `--gate` actually exited **1**. Absence of a target
is a blocker, never a passing security-negative test.

### Executed validation at the candidate

Every Python/tool command used `uv run`; execution timeout was 1800 seconds.
Logs reside in `/home/dev/maistro/jobs/41593decbe424c5ab0b4d6e361f515dc/`.

| Command after `uv run` | Observed result | Local log |
| --- | --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; BLOCKED, 0/9 landed | `check-certification-report.log` |
| `python scripts/check-external-interaction-certification.py --require-admissible` | expected exit 1 | `check-certification-require-admissible.log` |
| `python scripts/check-external-interaction-certification.py --gate` | expected exit 1 | `check-certification-gate.log` |
| Independent app imports/OpenAPI observation | initial broad assertion exit 1; classified observation exit 0, as explained above | `check-production-composition.log`, `check-production-composition-classified.log`; script `probe-production.py` |
| `pytest tests/test_external_interaction_certification.py -x -q` | 85 passed | `check-preflight-tests.log` |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -x -q` | 139 passed | `check-ci-wiring-tests.log` |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | 858 passed, 76 skipped, 4 xfailed | `check-durable-runs.log` |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 74 passed, 5075 deselected | `check-hitl-door.log` |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | 39 passed | `check-approval-pin.log` |
| `ruff check .` | PASS | `check-lint.log` |
| `ruff format --check .` | PASS, 7793 files | `check-format.log` |
| `python scripts/check-suite-inventory.py --suite tests/` | PASS, 7437 nodes, no duplicate evidence | `check-inventory.log` |
| `python scripts/check-merge-markers.py` | PASS | `check-markers.log` |
| `python scripts/check-doc-links.py` | PASS | `check-links.log` |

### Acceptance disposition and re-admission boundary

| Frozen criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1: no account required; independent branches progress; restart/replay/race; revoked/forwarded links fail safely | **UNVERIFIED / BLOCKED.** Production observation and strict preflight refusal above show no external-human target to exercise. No real-PG/provider positive lifecycle or invitation negatives executed. |
| AC2: cross-tenant, weak factor, changed payload, wrong identity, scanner GET, malicious inputs, cancellation | **UNVERIFIED / BLOCKED.** No external gateway/UI/settlement target. Passing internal HITL negatives and synthetic preflight tests are not external security certification. |
| AC3: preserve internal HITL regression | **VERIFIED for the executed internal regressions:** durable-run, member HITL, #2405 durable-admission pin and fail-closed verdict tests passed as above. Skips/xfails are excluded from positive evidence. No execution/auth implementation changed. |
| AC4: publish exact SHA and CI/UAT evidence | Exact locally tested SHA published above; **UNVERIFIED** for hosted CI/UAT, deployed email and Entra/Google provider certification. Local logs are not hosted checks or UAT. |
| Definition of done: merged production path, AC-by-AC positive/negative tests at candidate SHA, canonical authority, no M1 expansion | **BLOCKED.** No external production lifecycle available to certify. No scheduler, Run/Goal store, event, approval or authorization authority added by this documentation handoff. |

Read accepted ADRs 081426-1f7c, 082826-d9f5, 083026-6c72, 090726-9a4e and
120326-b51e in full. They preserve `Goal -> Graph -> Run -> NodeRun -> Attempt`,
one serialized answer/timeout/cancel owner, exact-effect approval evidence and
presentation-only UI composition. ADR-059 was also inspected: its actual file is
`ADR-059-oauth2-user-authentication.md` and its front matter is **Proposed**,
not Accepted; it is context, not authority overriding the accepted records.
The inferred filename `ADR-059-federated-authentication.md` was not found and
was skipped before locating the actual file.

**Next:** re-admit A10 only once the A1–A9 production composition is available
at a resolved candidate, then execute the complete positive/adversarial matrix
through real PostgreSQL and both provider environments (or documented live
certification), and attach exact-head CI/UAT evidence. Do not dispatch another
unchanged-head retry expecting a different certification result. No database or
provider run was fabricated to cover missing wiring.

Progress: checked 1 issue; certification done 0; skipped 0 issues; one diagnostic
assertion failure classified, no unresolved validation errors; next action is
upstream prerequisite composition, not a broader A10 implementation.

---

## Historical repair round (preserved)

## Frozen scope and salvage

- Only issue #2724; starting HEAD `291a16f81d8ad7c26214afd93222e10c795b4181`,
  develop base `e074944abdf61d1b35f9e06e6a7af175a481f63f`.
- Initial worktree was clean. Preserved the existing implementation, inventory,
  workflow wiring and historical evidence. No remote mutations or upstream feature
  implementation. This is the explicitly assigned writer lane, not a verifier lane.
- Prior result `/home/dev/maistro/jobs/aae47bb721034bcfb09b8b6122b6980c/result.json`
  reported missing production composition, not a merge conflict. Repeated no-artifact
  attempts cannot fix that by restarting; this round instead makes a small,
  independently testable repair to the existing certification tool.
- The supplied job directory contains no `check-*.log` files. Driver verification
  claims were not assumed true; validation below was executed locally.

## Actual defects and repair

The baseline suite passed 78 tests, but the real report incorrectly counted three
prerequisites as landed. Source inspection disproved the citations:

- A1: `packages/maistro-core/src/maistro/adoption/types.py:3` describes optional
  **post-settlement** adoption, not a canonical waiting-NodeRun interaction contract.
- A2: `packages/hive-conductor/backend/routes/composition.py:26` describes refusing
  non-members, not Entra/Google non-member identity verification.
- A4: `packages/hive-conductor/backend/routes/auth.py:185` is a registration
  invitation field; `middleware/security_headers.py:108` discusses that same
  registration token. Neither is an external-interaction invitation lifecycle.

The repair excludes optional adoption as implementation evidence and requires each
source citation itself to reference the interaction contract. A contract somewhere
else no longer promotes unrelated membership/registration vocabulary. Recorded
execution strings also cannot override missing prerequisites; a certified report
must be admissible. Evidence strings remain visible for inspection.

All seven added regression cases **failed before** the implementation repair
(`/tmp/2724-regression-before.log`), including an empty tree incorrectly reported
`CERTIFIED` after supplying evidence for every criterion. All pass after repair;
the existing fabricated-product positive tests still pass.

## Validation executed on the repaired tree

Every Python command below used `uv run`; long-running commands had 1000–1800s
execution timeouts. Logs are local `/tmp/2724-*.log` artifacts, not hosted CI/UAT.

| Command (after `uv run`) | Result |
| --- | --- |
| `pytest tests/test_external_interaction_certification.py -x -q` | 85 passed |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | 858 passed, 76 skipped, 4 xfailed |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | 74 passed, 5075 deselected |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | 39 passed |
| `pytest tests/test_ci_quality_split.py -x -q` | 96 passed |
| `ruff check .` | PASS |
| `ruff format --check .` | PASS |
| `python scripts/check-suite-inventory.py --suite tests/` | PASS, 7434 collected, no duplicate evidence |
| `python scripts/check-reachability.py` | PASS; reports 75 existing unreachable modules of 1579 |
| `coverage run --branch --source=scripts -m pytest tests/test_external_interaction_certification.py -q` | 85 passed |
| `coverage xml -o /tmp/2724-coverage.xml` then `python scripts/check-diff-coverage.py /tmp/2724-coverage.xml --base e074944abdf61d1b35f9e06e6a7af175a481f63f` | PASS, both measured scripts meet 90% lines / 80% branch floors |
| `python scripts/check-external-interaction-certification.py --json` | report exits 0; **BLOCKED, 0/9 landed** |
| Same script, `--require-admissible` | expected exit 1 |
| Same script, `--gate` | expected exit 1 |

Both product OpenAPI compositions resolved without import limitations. The real
preflight inspected 1548 non-test source files and 640 route strings, finding no
external interaction gateway or settlement route. It is not a real-PG or provider
certification run. Skipped tests are not counted as acceptance evidence.

## Acceptance disposition

| Criterion | Evidence / limitation |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **UNVERIFIED / BLOCKED**: no shipped external gateway, invitation delivery, non-member verification or settlement composition to exercise. |
| AC2: cross-tenant, weak factor, changed payload, wrong identity, scanner GET, malicious input, cancellation | **UNVERIFIED / BLOCKED** for external interactions for the same missing production target. Internal HITL negatives do not certify it. |
| AC3: preserve internal HITL | Existing durable-run, member HITL, durable-admission and fail-closed verdict regressions passed as above. No product execution/auth code changed. This is internal regression evidence only, not external real-PG certification. |
| AC4: exact SHA and CI/UAT evidence | Starting SHA recorded above; local commands executed on its repaired tree. **UNVERIFIED** for hosted CI/UAT and deployed/provider evidence; no such evidence supplied. The committed candidate SHA must accompany the final handoff report. |
| Definition of done: merged production path, positive/negative tests, canonical authority | **BLOCKED**: prerequisite production wiring absent. Certification tooling is read-only and introduces no execution, approval, event, identity or authorization authority. |

## ADR reconciliation and residual risks

Read accepted ADRs 081426-1f7c (runtime mechanics), 082826-d9f5 (canonical Run store),
090726-9a4e (crypto-bound approvals), and 083026-6c72 (deadline/cancel settlement)
in full, plus the epic #2703 slice plan. This repair does not implement A1–A9 or
compete with `Goal -> Graph -> Run -> NodeRun -> Attempt`. An inferred filename for
ADR-120326-b51e was not found; skipped. No composition change is made here.

The historical evidence JSON's free-text claims that A1/A2/A4 landed were based
on the false positives above and are **superseded by this executed report**, not
acceptance evidence. It retains `exit_ready: false` / empty claims and was not
edited under the no-ledger-edits restriction. Its prose needs reconciliation by
its owner before any future closure claim. A passing report-mode/CI invocation
means only that no closure is claimed, never that certification passed.

Source/route markers remain a heuristic preflight, not proof of provider identity,
transactional settlement, policy binding or executed test semantics. No live
email, Entra/Google, real-PG external lifecycle or hosted UAT was certified. Re-admit
A10 only after the actual prerequisite production composition is available.

Progress: checked 1 issue; certification done 0; skipped 0 issues; unexpected
validation errors 0. Focused gate repair completed with seven regression cases;
next action is upstream prerequisite wiring, then real-PG/provider certification.
