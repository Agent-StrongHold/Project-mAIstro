# Issue #2724 — independent bounded validation at `1fb562d7f6`

**Verdict: BLOCKED; not integration approval.** Exact tested production/test
candidate: `1fb562d7f6b3fa5b6169029394e316baa73bf894`. This writer round adds
documentation only, preserving all earlier code, tests, gate repairs and notes.

Job: `1028ce992ead4a579cff9297cd524194`. Fresh command logs and exit codes are
under `/home/dev/maistro/jobs/1028ce992ead4a579cff9297cd524194/validation/`
(`01`–`12`). No driver `check-*.log` files were supplied at entry; every
measurement below was executed fresh by the writer at this exact SHA. Prior
measurements were not reused as fresh evidence.

## Scope and previous-block diagnosis

One frozen item: #2724. The incoming worktree was clean at the assigned head;
nothing needed salvaging. The supplied previous result (`90d85c4d7f3247038e…`)
recorded a **provider 404 death at 1s with zero work** (`checks: []`,
`failure_kind: provider_error`, model `nous/meituan/longcat-2.5-preview:free`
"no longer available") — another no-artifact cycle, not evidence either way and
not a sync conflict. `git fetch origin` leaves `origin/develop` at
`47fe63e702418cf271e00f80511f27ace619173c`; merge-base equals the develop tip;
the lane is ahead only (docs/evidence commits). The supplied dispatch snapshot
shows all nine prerequisite issues (#2705, #2706, #2707, #2712, #2713, #2719,
#2720, #2721, #2722) open, 26 open PRs with no A2/A8 PR, and
`linked_pr_heads` empty. Issue state alone is not the blocker evidence: the
executable failures below are.

The smallest bounded deliverable remains a committed independent evidence
record with explicit re-admission conditions. Reimplementing upstream slices
(#2706 verified identity, #2721 durable store) would create parallel authority
against the definition of done.

## Blocker sites re-read first-hand at this SHA

1. `packages/maistro-server/src/maistro_server/api/interactions.py:361,404`
   assigns `identity = x_external_identity` — the external door trusts a
   self-asserted header. No OIDC session, federated exchange or approval
   assertion is required. Failure site:
   `tests/test_external_interaction_production_vectors_2724.py`
   `TestUnverifiedContactBoundary`.
2. `packages/maistro-server/src/maistro_server/main.py:798` composes
   `ExternalInteractionGateway(InMemoryInteractionInviteStore())` — startup's
   reference invite store loses outstanding tokens on reconstruction. Failure
   site: `TestInviteReconstructionBoundary`.

## Executed validation

Every Python command below used `uv run` at the exact candidate above, before
this documentation-only update.

| Command / selector | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; ADMISSIBLE, landed 9/9, `certified=False`, SHA `1fb562d7f6…` |
| same script, `--gate` | **exit 1**, certification refused |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q -rx` | **308 passed, 3 xfailed**; xfails exactly the two impersonation probes (A2/A6) and the reconstruction probe (A8) |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | **exit 1, 2 failed**: `GET /v1/interactions/external/view returned 200` and `POST /v1/interactions/external/settle returned 201` for a forwarded-token holder with only a copied contact header |
| same file, `::TestInviteReconstructionBoundary --runxfail -q` | **exit 1, 1 failed**: "a previously usable invite returned 404 after gateway/store reconstruction, while a fresh invite returned 200" |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -x -q -rs` | **12 passed, 0 skipped** |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | **169 passed, 5250 deselected** |

The real-PG run required `MAISTRO_REQUIRE_PG_LEGS=1` with
`MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724`
(local test credentials only). Container `maistro-test-2721-pg` was confirmed
running (31h) via `DOCKER_HOST=unix:///var/run/docker.sock`; `docker exec …
psql -U maistro -d maistro_test_2724 -Atc 'select version_num from
alembic_version'` returned **076**, matching the tree's
`alembic/versions/076_referral_attribution.py`. Skips and xfails are not
passing evidence.

## Gate results (pre- and post-edit)

`uv run ruff check .` exit 0; `uv run ruff format --check .` exit 0 (7953
files); `uv run python scripts/` `check-suite-inventory.py`,
`check-doc-links.py`, `check-merge-markers.py`, `check-backlog-consistency.py`,
`check-test-duplicates.py` all exit 0. `git diff --numstat origin/develop --
quality/` is empty — no ledger or grant edits, and none are authorized from
this lane.

## AC-by-AC disposition

- **AC1 — BLOCKED.** Local no-account, replay, revoked/expired and
  changed-contact refusal tests pass. Copied-contact forwarding is unsafe
  (GET 200 / POST 201) and reconstruction loses invites (404 vs fresh 200),
  both reproduced live at this SHA. Real PG proves library settlement/races,
  not deployed restart/replay or independent branches through the shipped
  door. Those deployed vectors remain **UNVERIFIED** pending #2706 and #2721.
- **AC2 — BLOCKED.** Local cross-tenant isolation, payload retargeting
  refusal, wrong-contact non-oracle, scanner GET, malicious shapes and CSRF
  checks pass. Wrong-identity impersonation fails live. Deployed weak-factor
  enforcement, exact-payload signing, cancellation and provider security remain
  **UNVERIFIED**.
- **AC3 — locally verified for selected regressions.** Core 1002 passing,
  gateway 31 passing, Hive 169 passing; real-PG settlement 12 passing with no
  skips. No hosted CI claim.
- **AC4 — partial / BLOCKED.** Exact tested SHA and executed commands are
  published here with logs in the job's `validation/` directory; hosted CI/UAT
  and the deployed email → Entra/Google → scoped UI → signing → graph
  continuation path remain **UNVERIFIED**. No deployed provider bed or hosted
  candidate evidence was supplied in this job.
- **Definition of done — BLOCKED.** No merged, certifiable end-to-end path was
  proven; the strict gate exits 1. No quality ledger/grant edits; no tests
  added or changed, so no inventory delta is required.

**Re-admit only after** #2706 verified identity is wired to the external door,
#2721 durable invite/canonical continuation composition is available, and a
deployed provider bed plus hosted CI/UAT evidence can be exercised at a
resolved candidate. An unchanged production candidate cannot resolve these
failures. Checked 1 issue; certified 0; skipped 0; no unexpected execution
errors in the focused acceptance runs. This committed handoff does not close
#2724.
