# #2724 — real-PG branch requirement at `920c17c135`

**BLOCKED, not production certification or integration approval.** Exact tested
candidate: `920c17c1354bf809ef98baa5eefe718a34f33972`. The following
publication commit changes documentation only.

## Scope and actual improvement

The assigned worktree entered clean at
`1a54a4065c863e89c7a60c02774caaa1f5357882`. Existing implementation,
probes and historical notes were preserved. The supplied dispatch snapshot
(2026-12-10T00:52:00Z) was frozen; no GitHub or remote-ref mutations occurred.
No driver `check-*.log` files were supplied, so validation below was executed
locally. Repeated documentation-only rounds could not fix the production
blockers; this round adds an independently useful executable requirement.

The frozen #2721 delivery audit (comment 7559067196) identifies a distinction
prior pass counts do not prove: a completed single-hop sibling is **not**
independent multi-hop progress. A new PG probe has two nodes:

- **Single-hop positive control:** while the external-human NodeRun remains
  PAUSED with no answer, an independent-pool peer reads the completed sibling
  from canonical PG state. Typed settlement and recovery finish the original
  Run once, without replacing/replaying that sibling's NodeRun or Attempt.
- **Three-hop requirement:** `independent-2` and `independent-3` must also
  finish before the human answers. On this candidate both are deferred until
  the answer. The test first proves the deferred frontier, then settles on the
  peer and verifies the whole valid branch completes once. Only then it raises
  `_IndependentBranchBlocked`, its narrowly typed strict expected failure.
  Setup, persistence, continuation or identity-preservation failures cannot
  accidentally satisfy that annotation. `--runxfail` exposes the requirement.

This is canonical library-seam evidence with fixture-supplied authorization,
not HTTP/OIDC, signed-assurance, real-process restart or hosted evidence.
The new expected failure is **not citable coverage**. Neither the HTTP pack's
covered-vector table nor any evidence/quality ledger or grant was changed.

### Adjacent regression found and repaired

Initial placement at `7ea52e2b61` failed
`tests/test_external_interaction_certification.py:783`:
`test_real_pg_suite_stays_citable_under_the_body_skip_rule` requires every
positive PG suite definition to remain citable. The strict-xfail parameter
violated that contract. No gate, assertion or policy was weakened. Requirement
node definitions now live in
`packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py`,
reusing the existing suite's real-PG fixture and shared probe. Its original
positive test definitions remain unchanged. The four-file pack is green again.

Accepted ADR-081426-1f7c, ADR-082826-d9f5 and ADR-083026-6c72 retain runtime,
canonical state and settlement authority; the proposed interaction ADR cannot
override them. The change tests those boundaries, adds no scheduler or alternate
execution/authorization path, and leaves `Goal -> Graph -> Run -> NodeRun -> Attempt`
unchanged. Fixing deferred successor scheduling belongs to A8 #2721, not A10.

## Executed evidence at the exact candidate

All commands use `uv run`. PG commands set `MAISTRO_REQUIRE_PG_LEGS=1` and
`MAISTRO_TEST_PG_DSN` to the existing local test database `maistro_test_2721`
on `127.0.0.1:5434`, container `maistro-test-2721-pg`. SQL independently
confirmed `alembic_version=076` before execution. No skip is banked as a pass.
Full logs: job `382c99ac07b140a2b07d12e5c957d651`, `validation/`,
from `39-candidate-pg.log` through `54-candidate-gate.log`.

| Command | Observed outcome |
| --- | --- |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -x -q -rs` | **13 passed, 1 xfailed, zero skipped** |
| `pytest packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py --runxfail -q --tb=short` | **1 failed, 1 passed**, exit 1: independent successors completed only after the human answered |
| Out-of-tree plugin forcing production `executor._edge_parallel` to return false, new requirements file `-k single-hop-control -x -q --tb=short` | **1 failed**, exit 1 at completed-sibling assertion (`len(sibling_rows) == 0`); sensitivity control, no tree edits |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -x -q` | **314 passed, 4 xfailed** |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | **1074 passed, 76 skipped, 4 xfailed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | **169 passed**, 5250 deselected |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=line` | **4 failed, 22 passed**: copied-contact GET 200 / POST 201; reconstructed-store outstanding invite 404 while fresh invite 200; suspending-store probe eight settlements for one use |
| `ruff check .` / `ruff format --check .` | both exit 0 |
| `python scripts/check-suite-inventory.py --suite packages/maistro-core/tests` | exit 0; inventory delta **+2** |
| `python scripts/check-doc-links.py`, `check-merge-markers.py`, `check-backlog-consistency.py`, `check-test-duplicates.py`, `check-contract-markers.py` | all exit 0 |
| `python scripts/check-external-interaction-certification.py --gate` | **exit 1**, ADMISSIBLE 9/9 surfaces, **not certified** |
| `git diff --check`; `git diff --numstat 47fe63e702418cf271e00f80511f27ace619173c HEAD -- quality/` | clean diff; no quality-ledger changes |

## Acceptance disposition

| Criterion | Disposition |
| --- | --- |
| AC1 no account; independent progress; restart/replay/race; revoked/forwarded links fail safely | **PARTIAL / FAILED requirements.** Local refusal/positive controls and real-PG canonical seams execute, but three-hop progress demonstrably waits for the human. Forwarded-token impersonation, invite reconstruction and async-store race probes still fail. Deployed end-to-end lifecycle and HTTP cross-replica safety **UNVERIFIED**. |
| AC2 cross-tenant; weak factor; payload change; wrong identity; scanner GET; malicious input; cancellation | **PARTIAL.** Local scoped/input/CSRF checks and canonical PG terminal-state refusals execute. HTTP identity is self-asserted; the payload case only prevents interaction-ID retargeting. Weak-factor, exact-payload signing, hostile rendering and end-to-end cancellation **UNVERIFIED**. |
| AC3 preserve internal HITL regression | Selected local regressions pass as itemized above; **76 skips and 4 xfails are not passes**. No hosted-CI assertion. |
| AC4 exact SHA and CI/UAT | Exact SHA and local evidence published here. Hosted CI/UAT and deployed email → Entra/Google → scoped UI → signing → real graph continuation **UNVERIFIED**. |
| DoD merged production path, AC-by-AC evidence, no parallel authority | **NOT MET.** Strict gate refuses certification. Tests introduce no new authority; missing production integration is not repaired by local seam tests. |

Production evidence: `api/interactions.py:361,404` still obtains identity from
`X-External-Identity`; `main.py:798` still configures the in-memory invite store;
`interactions/gateway.py:199-218` writes a local settlement rather than a
canonical graph response. `graph/durable_runs/authoritative_fold.py:500-549,609-636`
parks runnable independent successors with the human pause, reproduced above.

**Next:** A2/A6 verified-identity integration, A6/A8 durable invitation and
canonical settlement composition, and A8 multi-hop independent progress must
materially change before production certification can succeed. Then obtain
mandatory hosted CI and deployed provider/UAT evidence. Do not repeat an
unchanged-head documentation-only certification loop.

Checked 1 assigned issue; focused evidence addition committed; certification
0; skipped issues 0; unexpected validation regressions remaining 0. Known
production requirement failures remain explicitly blocked.
