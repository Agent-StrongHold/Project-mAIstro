# #2724 — full-battery re-verification at `49df364976`

**BLOCKED, not production certification or integration approval.** Exact tested
candidate: `49df364976193465f61f53c01049da6140d7b61c` (docs-only increment over
`368a2553de66b88de4ad9a190b9c21703033b884`). The commit recording this round
changes documentation only.

## Scope and what this round adds

The worktree entered clean at the exact lane head; nothing was reset, cleaned or
discarded, and no GitHub or remote-ref mutation was performed. The dispatch
snapshot (frozen 2026-12-10T02:20:15Z, 34 API calls) shows issue #2724 **open**
(updated 02:04:15Z), all nine prerequisite issues **open** (A2 #2706, A8 #2721
among them), **no A2/A8 PR** among the 26 open PRs, `linked_pr_heads` empty,
and only bot progress markers in the latest comments (no verbatim instructions).

No driver `check-*.log` files shipped in job
`69fba9dc615d45cd9b0fea566c4066ce` (verified by directory listing), so the
entire battery below was executed fresh by the writer at this exact SHA.

The incoming "worker requested attention: BLOCKED" was re-diagnosed live as the
**standing upstream-dependency hold, not a develop sync conflict**:
`origin/develop` re-fetched and still `47fe63e702418cf271e00f80511f27ace619173c`;
merge-base equals the develop tip; lane **119 ahead / 0 behind**. No merge is
possible or needed.

Blocker sites re-read first-hand at this head:

- `packages/maistro-server/src/maistro_server/api/interactions.py:63,357` —
  `EXTERNAL_IDENTITY_HEADER = "X-External-Identity"`; the external door takes
  identity from the self-asserted header instead of A2's verified principal
  (#2706).
- `packages/maistro-server/src/maistro_server/main.py:798` — startup composes
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())`; the only
  `InteractionInviteStore` implementation remains `InMemoryInteractionInviteStore`
  (`packages/maistro-core/src/maistro/interactions/store.py:106`; the protocol
  at `store.py:34` is the seam, not a durable implementation) — A8 (#2721).
- `authenticate_external_principal` has **zero references** in `packages/*/src`
  (grep) — A2's verified identity is defined but unconsumed.
- `packages/maistro-core/src/maistro/graph/durable_runs/authoritative_fold.py`
  (`_commit_parked_frontier`) — routed successors are deferred until the pause
  settles, which the three-hop PG requirement reproduces below.

## Executed evidence at the exact candidate

All commands `uv run` from the worktree root. PG commands set
`MAISTRO_REQUIRE_PG_LEGS=1` and `MAISTRO_TEST_PG_DSN` to
`postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2721` (container
`maistro-test-2721-pg`); SQL confirmed `alembic_version = 076`, 90 public
tables, matching tree migration `alembic/versions/076_referral_attribution.py`.
No skip is banked as a pass; the no-DSN fail-loud guard was re-proven in a
clean environment (`env -u MAISTRO_TEST_PG_DSN`, pytest exit 1).

| Command | Observed outcome |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; **ADMISSIBLE**, `certified=False`, `counts.landed=9`, `missing=[]`, `sha=49df3649…` |
| `python scripts/check-external-interaction-certification.py --gate` | **exit 1** (honest `exit_ready: false`; certification refused) |
| `ruff check .` / `ruff format --check .` | both exit 0 |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **314 passed, 4 xfailed**, exit 0 |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=line` | **4 failed, 22 passed**, exit 1 — exactly `TestUnverifiedContactBoundary::test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]` and `[settlement]`, `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`, `TestAC1DurableStoreRaceRequirement::test_concurrent_settles_race_stays_single_winner_on_a_suspending_store` |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q -rs` | **13 passed, 1 xfailed, zero skipped**, exit 0 |
| `pytest packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py --runxfail -q --tb=short` | **1 failed, 1 passed**, exit 1 — typed `_IndependentBranchBlocked: ['independent-2', 'independent-3'] completed only after the human answered; ready independent successors were deferred while the external-human request was unanswered`; single-hop control passes |
| `pytest packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q` with `MAISTRO_REQUIRE_PG_LEGS=1`, `env -u MAISTRO_TEST_PG_DSN` | **2 errors**, exit 1 — fail-loud guard holds for the requirement file |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **1074 passed, 76 skipped, 4 xfailed**, exit 0 |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed**, 5250 deselected, exit 0 |
| `python scripts/check-suite-inventory.py` | exit 0 |
| `python scripts/check-doc-links.py` | exit 0 |
| `python scripts/check-merge-markers.py` | exit 0 |
| `python scripts/check-backlog-consistency.py` | exit 0 |
| `python scripts/check-test-duplicates.py` | exit 0 |
| `python scripts/check-contract-markers.py` | exit 0 |
| `git diff --numstat 47fe63e702418cf271e00f80511f27ace619173c HEAD -- quality/` | empty — quality ledgers untouched (also empty vs `origin/develop`) |

No prior-claim drift: every figure matches the `368a2553d` round exactly
(76-skip and 4-xfail counts are reported as skips/xfails, never as passes).

## Acceptance disposition

| Criterion | Disposition |
| --- | --- |
| AC1 no account; independent progress; restart/replay/race; revoked/forwarded links fail safely | **PARTIAL / FAILED requirements.** Local positive controls and real-PG canonical seams execute. Live failures reproduced under `--runxfail`: forwarded-token holder with only the copied recipient contact gets GET 200 / POST 201; store reconstruction loses the outstanding invite; a suspending store settles a one-use invite once per concurrent request; independent three-hop branch waits for the human. Deployed end-to-end lifecycle and HTTP cross-replica safety **UNVERIFIED**. |
| AC2 cross-tenant; weak factor; payload change; wrong identity; scanner GET; malicious input; cancellation | **PARTIAL.** cross_tenant, payload_change, scanner_get, malicious_input, CSRF refusal, wrong_identity execute and pass on the shipped composition (inside the 314-passed pack). weak_factor needs A3 assurance over an A2 verified principal (door still accepts a self-asserted header); end-to-end cancellation through the door needs A8 canonical settlement (typed refusal proven only on real PG). **UNVERIFIED** end-to-end. |
| AC3 preserve internal HITL regression | Selected local regressions green: **1074 passed / 76 skipped / 4 xfailed**; hive **169 passed**; gateway suite inside that count. Skips/xfails are not passes; no hosted-CI assertion. |
| AC4 exact SHA and CI/UAT | Exact tested SHA `49df364976193465f61f53c01049da6140d7b61c` and the itemized local battery published here and in `docs/testing/issue-2724-current-attempt.md`; the gate's ledger pins `sha=49df3649…`. Hosted CI results and UAT on a deployed environment remain **UNVERIFIED** from this lane (no GitHub mutation permitted; no deployed Entra/Google test bed reachable). |
| DoD merged production path, AC-by-AC evidence, no parallel authority | **NOT MET.** Strict gate refuses certification (`--gate` exit 1). The gate reports ADMISSIBLE 9/9 landed surfaces, but #2706 verified identity is unconsumed and #2721's durable store backs neither the door nor multi-hop progress. Implementing them here would breach the no-parallel-authority boundary. Canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; `quality/` untouched. |

**Next:** A2/A6 verified-identity integration, A6/A8 durable invitation and
canonical settlement composition, and A8 multi-hop independent progress must
materially change (upstream, with implementing PRs — none exist per the frozen
snapshot). Then obtain mandatory hosted CI and deployed provider/UAT evidence.
An unchanged-head documentation-only certification loop cannot lift this hold.

Checked 1 assigned issue; this round is re-verification only; certification 0;
skipped issues 0; unexpected validation regressions remaining 0. Known
production requirement failures remain explicitly blocked.
