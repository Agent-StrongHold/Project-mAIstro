# #2724: bounded production-certification handoff at `47fe7b76bc`

**BLOCKED — not certification or integration approval.** Exact tested commit:
`47fe7b76bc922004e25a5a9cacb49bebc0e90c33`. Job:
`52e8c47e78754277bbd4e34c03ae2cf5`. This round changes only this evidence note;
all existing implementation and tests are preserved. The incoming worktree was
clean. The supplied prior result completed BLOCKED, rather than failing in a
sync conflict. The assigned develop base `47fe63e702418cf271e00f80511f27ace619173c`
is the local merge base (0 behind, 101 ahead); no merge or remote refresh was
needed to validate this frozen candidate.

## Scope and diagnosis

Read repository instructions and accepted ADR-081426-1f7c (runtime mechanics),
ADR-082826-d9f5 (canonical Run projection), ADR-083026-6c72 (serialized
answer/timeout/cancel), and ADR-090726-9a4e (verified actor and crypto-bound
approval). ADR-120826-b7f4 is **Proposed**, not overriding authority. These
contracts prohibit working around missing integration with another scheduler,
identity authority or interaction lifecycle. This certification lane does not
implement prerequisite identity or persistence features.

The supplied dispatch snapshot contains the full #2724 acceptance criteria,
open prerequisites #2706 and #2721, and no linked PR heads. No GitHub list was
re-fetched. The job directory supplied **no `check-*.log` files**. Prior pass
counts were not assumed true: commands below were independently executed.
Earlier no-artifact history and repeated blocker notes are not certification
evidence; the independently reproduced production behavior is decisive.

## Reachable behavior and test limits

- `packages/maistro-server/src/maistro_server/api/interactions.py:361,404`
  assigns `identity = x_external_identity`. Existing impersonation probes with
  `--runxfail` fail twice at test line 856: a forwarded-token holder copying the
  recipient header gets **GET 200 / POST 201**, with no verified provider
  identity. Forged-token controls return 404 before the attack. A changed-header
  refusal does **not** establish forwarded-link safety.
- `packages/maistro-server/src/maistro_server/main.py:798` composes
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())`. The
  reconstruction probe fails at test line 796: an old invite returns **404**
  after replacing the store while a fresh-invite control returns **200**.
- `packages/maistro-core/src/maistro/interactions/gateway.py` `settle` resolves,
  increments use, marks exhaustion, then appends an invite settlement. It does
  not answer or resume a canonical NodeRun. Its use-budget check and writes are
  separate awaits. The suspending-store probe fails at test line 735 with
  **eight settlements for one one-use invite**. This is a seam requirement for
  A8, not proof that eight writes occur with the shipped dictionary store.
- The HTTP probes use the shipped application/router/middleware, but explicitly
  configure the reference gateway; ASGITransport does not run startup. Store
  reconstruction is not an actual process restart. Real-PG tests below use
  independent pools at the canonical library seam, **not** the external
  HTTP-to-graph lifecycle. These limits prevent claiming the deployed scope.

## Fresh executed validation

All Python/test commands below use `uv run`. Raw output and exact argument
arrays are retained in this job's `validation/` logs (steps 01 through 17) and
`validation/outcomes.jsonl` (outside the repository).

| Command | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0, ADMISSIBLE 9/9, `certified=false`, exact tested SHA above |
| same script, `--gate` | **exit 1**, certification refused |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **310 passed, 4 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary tests/test_external_interaction_production_vectors_2724.py::TestInviteReconstructionBoundary tests/test_external_interaction_production_vectors_2724.py::TestAC1DurableStoreRaceRequirement --runxfail -q` | **exit 1, 4 failed** for the exact behaviors above, not collection/setup failures |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | **1074 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -x -q -rs` with both PG variables below | **12 passed, zero skipped** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | both exit 0 |
| `python scripts/check-suite-inventory.py` | exit 0, 21 suites match, zero duplicate evidence |
| `python scripts/check-doc-links.py` / `check-merge-markers.py` / `check-backlog-consistency.py` / `check-test-duplicates.py` / `check-contract-markers.py` | each exit 0 |
| `git diff --check` | exit 0 |

PG prerequisites were resolved before execution: container
`maistro-test-2721-pg`, database `maistro_test_2721`, queried Alembic version
**076**. The test process set `MAISTRO_REQUIRE_PG_LEGS=1` **and**
`MAISTRO_TEST_PG_DSN` to that local migrated test database on port 5434. The DSN
is required; a skipped run cannot count as PG proof. Test fixtures truncate
scratch test tables, not production data.

## Acceptance disposition

1. **AC1 PARTIAL / BLOCKED:** no-account, replay, revocation and single-process
   race checks execute, but copied-header forwarding is unsafe and store
   reconstruction loses invites. Deployed independent-branch progress, real
   restart and external-door cross-replica safety remain **UNVERIFIED**.
2. **AC2 PARTIAL / BLOCKED:** local cross-tenant, wrong-contact, scanner GET,
   malformed-input and CSRF checks execute. The payload-change test refuses
   interaction-ID retargeting; it does **not** prove exact-payload signing.
   Verified wrong-identity, weak-factor enforcement, signing and cancellation
   through the deployed door remain **UNVERIFIED**.
3. **AC3 locally verified for the selected regressions:** fresh core/server and
   Hive results above. Skips and xfails do not count as passes; no hosted CI
   claim is made.
4. **AC4 PARTIAL:** exact tested SHA and local commands are published here.
   Candidate hosted CI and deployed email -> Entra/Google -> scoped UI ->
   policy signing -> canonical continuation UAT remain **UNVERIFIED**. No
   deployed provider environment or hosted evidence was supplied to this round.
5. **DoD NOT MET:** surface preflight ADMISSIBLE is not a merged, certified
   lifecycle. The strict gate exits 1; the certification ledger retains
   `exit_ready=false`, `candidate_sha=null`, and empty `claims`.

No tests changed, so no inventory delta is required. No production code,
quality ledger, grant, execution authority or authorization path changed.
`git diff --numstat` against the assigned develop base for `quality/` is empty.

**Next:** re-admit certification after #2706 verified-identity integration and
#2721 durable invite/canonical-continuation composition materially change,
then run deployed-provider and hosted CI/UAT evidence. Repeating unchanged-head
certification cannot repair these prerequisites. Checked 1 issue; certified 0;
skipped 0 issues; unexpected validation failures 0.
