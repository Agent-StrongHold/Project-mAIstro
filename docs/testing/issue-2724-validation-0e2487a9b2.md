# #2724 — full-battery re-verification at `0e2487a9b2`

**BLOCKED, not production certification or integration approval.** Exact tested
candidate: `0e2487a9b2aa8f33ec5f044cd0934e2354bbec44` (docs-only increment over
`920c17c135`, which added the real-PG multi-hop requirement; this head published
that evidence and the production hold). The commit recording this round changes
documentation only.

## Scope and what this round adds

The worktree entered clean at the exact lane head. Prior implementations, probes
and historical notes were preserved; no tree reset, no GitHub or remote-ref
mutations. The dispatch snapshot (frozen 2026-12-10T01:28:16Z) shows issue
#2724 **open**, all nine prerequisite issues **open** (A2 #2706, A8 #2721 among
them), **no A2/A8 PR** among the 26 open PRs, and `linked_pr_heads` empty. No
driver `check-*.log` files shipped in job
`0047e55600f04d30a8df1b11ceb61a06` (verified by directory listing), so the
entire battery below was executed fresh by the writer at this exact SHA.

The incoming BLOCKED was re-diagnosed live as the **standing
upstream-dependency hold, not a sync conflict**: `origin/develop` re-fetched and
still `47fe63e702418cf271e00f80511f27ace619173c`; lane **117 ahead / 0 behind**;
merge-base equals the develop tip.

Blocker sites re-read first-hand at this head:

- `packages/maistro-server/src/maistro_server/api/interactions.py:361,404` —
  both `external_view` and `external_settle` take identity from the
  self-asserted `X-External-Identity` header and pass it to
  `gateway.resolve(token, identity)`; no verified-principal step.
- `packages/maistro-server/src/maistro_server/main.py:798` — startup composes
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())`, still the only
  `InteractionInviteStore` implementation.
- `packages/maistro-core/src/maistro/graph/durable_runs/authoritative_fold.py:500-549`
  (`_commit_parked_frontier`) — its own docstring states routed successors are
  "deferred until the pause settles", which the three-hop PG requirement
  reproduces below.
- `authenticate_external_principal` has **zero references** in
  `packages/*/src` (grep) — A2's verified identity is defined but unconsumed.
- `packages/maistro-core/src/maistro/interactions/gateway.py:199-218` —
  settlement is recorded in the invite store; no canonical NodeRun settlement
  through the door.

## Executed evidence at the exact candidate

All commands `uv run` from the worktree root. PG commands set
`MAISTRO_REQUIRE_PG_LEGS=1` and `MAISTRO_TEST_PG_DSN` to
`postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2721` (container
`maistro-test-2721-pg`); SQL confirmed `alembic_version = 076`, 90 public
tables, matching tree migration `alembic/versions/076_referral_attribution.py`.
No skip is banked as a pass.

| Command | Observed outcome |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` | exit 0; **ADMISSIBLE** 9/9 surfaces, `certified=False` |
| `python scripts/check-external-interaction-certification.py --gate` | **exit 1** (honest `exit_ready: false`, claims empty) |
| `ruff check .` / `ruff format --check .` | both exit 0 |
| `python scripts/check-suite-inventory.py` | exit 0; 21 suites match the recorded inventory |
| `python scripts/check-doc-links.py` | exit 0; 0 broken relative links |
| `python scripts/check-merge-markers.py` | exit 0; no conflict markers |
| `python scripts/check-backlog-consistency.py` | exit 0; 167 backlog items resolve |
| `python scripts/check-test-duplicates.py` | exit 0; 1994 unique, 0 duplicate groups |
| `python scripts/check-contract-markers.py` | exit 0 |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **314 passed, 4 xfailed**, exit 0 |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=line` | **4 failed, 22 passed**, exit 1 — exactly `TestUnverifiedContactBoundary::test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]` and `[settlement]`, `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`, `TestAC1DurableStoreRaceRequirement::test_concurrent_settles_race_stays_single_winner_on_a_suspending_store` |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q -rs` | **13 passed, 1 xfailed, zero skipped**, exit 0 |
| `pytest packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py --runxfail -q --tb=short` | **1 failed, 1 passed**, exit 1 — typed `_IndependentBranchBlocked: ['independent-2', 'independent-3'] completed only after the human answered; ready independent successors were deferred while the external-human request was unanswered`; single-hop control passes |
| `pytest packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q` with `MAISTRO_REQUIRE_PG_LEGS=1` and no DSN | **2 errors, exit 1** — fail-loud guard holds for the requirement file (settlement suite alone reports 12 errors, as recorded) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **1074 passed, 76 skipped, 4 xfailed**, exit 0 |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed**, 5250 deselected, exit 0 |
| `git diff --check` | clean |
| `git diff --numstat 47fe63e702418cf271e00f80511f27ace619173c HEAD -- quality/` | empty — quality ledgers untouched |

No prior-claim drift: every figure matches the `920c17c135` round exactly
(76-skip and 4-xfail counts are reported as skips/xfails, never as passes).

## Acceptance disposition

| Criterion | Disposition |
| --- | --- |
| AC1 no account; independent progress; restart/replay/race; revoked/forwarded links fail safely | **PARTIAL / FAILED requirements.** Local positive controls and real-PG canonical seams execute (no_account, replay, race vector on the shipped app, revoked/expired links, single-hop peer visibility). Live failures reproduced under `--runxfail`: forwarded-token holder with only the copied recipient contact gets GET 200 / POST 201; store reconstruction loses the outstanding invite; a suspending store settles a one-use invite once per concurrent request; independent three-hop branch waits for the human. Deployed end-to-end lifecycle and HTTP cross-replica safety **UNVERIFIED**. |
| AC2 cross-tenant; weak factor; payload change; wrong identity; scanner GET; malicious input; cancellation | **PARTIAL.** cross_tenant, payload_change, scanner_get, malicious_input, CSRF refusal, wrong_identity execute and pass on the shipped composition. weak_factor needs A3 assurance over an A2 verified principal (door still accepts a self-asserted header); end-to-end cancellation through the door needs A8 canonical settlement (typed refusal proven only on real PG). **UNVERIFIED** end-to-end. |
| AC3 preserve internal HITL regression | Selected local regressions green: **1074 passed / 76 skipped / 4 xfailed**; hive **169 passed**; gateway suite inside that count. Skips/xfails are not passes; no hosted-CI assertion. |
| AC4 exact SHA and CI/UAT | Exact tested SHA `0e2487a9b2aa8f33ec5f044cd0934e2354bbec44` and the itemized local battery published here and in `docs/testing/issue-2724-current-attempt.md`. Hosted CI results and UAT on a deployed environment remain **UNVERIFIED** from this lane (no GitHub mutation permitted; no deployed Entra/Google test bed reachable). |
| DoD merged production path, AC-by-AC evidence, no parallel authority | **NOT MET.** Strict gate refuses certification (`--gate` exit 1). The gate reports ADMISSIBLE 9/9 landed surfaces, but #2706 verified identity is unconsumed and #2721's durable store backs neither the door nor multi-hop progress. Implementing them here would breach the no-parallel-authority boundary. Canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; `quality/` untouched. |

**Next:** A2/A6 verified-identity integration, A6/A8 durable invitation and
canonical settlement composition, and A8 multi-hop independent progress must
materially change (upstream, with implementing PRs — none exist per the frozen
snapshot). Then obtain mandatory hosted CI and deployed provider/UAT evidence.
An unchanged-head documentation-only certification loop cannot lift this hold.

Checked 1 assigned issue; this round is re-verification only; certification 0;
skipped issues 0; unexpected validation regressions remaining 0. Known
production requirement failures remain explicitly blocked.
