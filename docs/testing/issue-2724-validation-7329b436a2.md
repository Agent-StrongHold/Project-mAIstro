# Issue #2724 — independent bounded validation at `7329b436a2`

**Verdict: BLOCKED; not integration approval.** Exact tested production/test
candidate: `7329b436a27877d66a5eb38601e52a6e77d010ca`. This writer round changes
documentation only, preserving all earlier code, tests, gate repairs and notes.

Job: `7a018ab80183437b9c563f244b1f62d9`. Fresh command logs and exit codes are
under `/home/dev/maistro/jobs/7a018ab80183437b9c563f244b1f62d9/validation/`
(`01`–`11`, then post-edit checks; `outcomes.jsonl` contains exact commands).
No driver `check-*.log` files were supplied at entry. Prior measurements were
not used as fresh evidence.

## Scope and previous-block diagnosis

One frozen item: #2724. Initial worktree was clean; no uncommitted work needed
salvaging. The supplied previous result records normal BLOCKED completion,
not a sync conflict. Local merge-base with the supplied immutable develop base
is `47fe63e702418cf271e00f80511f27ace619173c`; no remote refresh, merge or
GitHub mutation was needed. The supplied dispatch snapshot has all nine
prerequisite issues open and no linked PR heads. Issue state alone is not the
blocker evidence: the executable failures below are.

Earlier no-artifact cycles do not justify inventing another scanner repair or
reimplementing upstream slices. The smallest bounded deliverable here is a
committed independent evidence record with explicit re-admission conditions.

Accepted ADR-081426-1f7c separates mechanics from domain lifecycle;
ADR-082826-d9f5 preserves canonical Run storage; ADR-083026-6c72 serializes
answer/timeout/cancel through the canonical write; ADR-090726-9a4e requires
verified approval evidence; ADR-120326-b51e forbids a competing UI/domain
authority. ADR-120826-b7f4 is **Proposed**, not overriding authority. No
replacement authentication, invite store, scheduler, Goal store, event or
settlement authority was introduced. `Goal -> Graph -> Run -> NodeRun ->
Attempt` remains unchanged.

## Independently reproduced production blockers

1. `packages/maistro-server/src/maistro_server/api/interactions.py:361,404`
   assigns `identity = x_external_identity`. The existing adversarial probes
   with `--runxfail` fail **twice**: a forwarded-token holder copying the
   recipient contact obtains GET **200** and POST **201**, without OIDC proof
   or an approval assertion. Forged-token controls return **404** with no
   settlement before the attack. Failure site:
   `tests/test_external_interaction_production_vectors_2724.py:573`.
2. `packages/maistro-server/src/maistro_server/main.py:798` composes
   `InMemoryInteractionInviteStore()`. The reconstruction probe with
   `--runxfail` fails **once**: an outstanding invite becomes **404**, while a
   newly minted control invite is **200**. Failure site: vector test line
   **513**. This is store reconstruction, not a real process restart.

The ASGI probes use the shipped app/router/middleware, but explicitly install
startup's reference gateway; ASGITransport does not run startup. The real-PG
suite below exercises canonical library settlement with independent pools,
not HTTP-to-NodeRun continuation. Neither proves deployed lifecycle acceptance.

## Executed validation

Every Python command below used `uv run`; dependency setup was
`uv sync --locked --extra dev` (exit 0). All listed commands were run at the
exact candidate above, before this documentation-only update.

| Command / selector | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; ADMISSIBLE, 9/9 surfaces, `certified=False`, exact candidate SHA |
| same script, `--gate` | **exit 1**, certification refused |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q -rx` | **308 passed, 3 xfailed**; xfails exactly the two impersonation probes and reconstruction probe |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` | **exit 1, 2 failed**, GET 200 / POST 201 as above |
| same file, `::TestInviteReconstructionBoundary --runxfail -q` | **exit 1, 1 failed**, old invite 404 / fresh 200 |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -x -q -rs` | **12 passed, 0 skipped**, required PG configuration below |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | **169 passed, 5250 deselected** |

PG was required with `MAISTRO_REQUIRE_PG_LEGS=1` and
`MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724`
(local test credentials only). The existing container `maistro-test-2721-pg`
was confirmed running before use. With
`DOCKER_HOST=unix:///var/run/docker.sock`, `docker exec maistro-test-2721-pg
psql -U maistro -d maistro_test_2724 -Atc 'select version_num from
alembic_version'` returned **076**. Skips and xfails are not passing evidence.

Post-edit validation (`12`–`19`) also passed: `uv run ruff check .`,
`uv run ruff format --check .` (7953 files), and `uv run python scripts/`
`check-suite-inventory.py` (21 suites match), `check-doc-links.py`,
`check-merge-markers.py`, `check-backlog-consistency.py`,
`check-test-duplicates.py`; `git diff --check` passed. Each named gate was
invoked as its own `uv run python scripts/<name>` command.

## AC-by-AC disposition

- **AC1 — BLOCKED.** Local no-account, replay, revoked/expired and changed-contact
  refusal tests pass. Copied-contact forwarding is unsafe; reconstruction loses
  invites. PG proves library recovery/races and branch continuation, not
  independent branches, restart or replica races through the deployed door.
  Those deployed vectors remain **UNVERIFIED**.
- **AC2 — BLOCKED.** Local cross-tenant isolation, payload retargeting refusal,
  wrong-contact non-oracle, scanner GET, malicious shapes and CSRF checks pass.
  Copied-contact impersonation fails. Payload retargeting is not exact-payload
  signing. Deployed weak-factor enforcement, signing, cancellation and provider
  security remain **UNVERIFIED**.
- **AC3 — locally verified for selected regressions.** Core 1002 passing,
  gateway 31 passing and Hive 169 passing; separate real-PG settlement run
  12 passing, no skips. No hosted CI claim.
- **AC4 — partial / BLOCKED.** Exact tested SHA and executed commands published
  here; hosted CI/UAT and deployed email → Entra/Google → scoped UI → signing →
  graph continuation remain **UNVERIFIED**. No deployed provider bed or hosted
  candidate evidence was supplied in this job.
- **Definition of done — BLOCKED.** No merged, certifiable end-to-end path was
  proven; strict gate exits 1. Evidence ledger remains `exit_ready=false`,
  `candidate_sha=null`, `claims={}`. No quality ledger/grant edits; no tests
  added or changed, so no inventory delta is needed.

**Re-admit only after** #2706 verified identity is wired to the external door,
#2721 durable invite/canonical continuation composition is available, and a
deployed provider bed plus hosted CI/UAT evidence can be exercised at a resolved
candidate. An unchanged production candidate cannot resolve these failures.
Checked 1 issue; certified 0; skipped 0 issues; no unexpected execution errors
in the focused acceptance runs. This committed handoff does not close #2724.
