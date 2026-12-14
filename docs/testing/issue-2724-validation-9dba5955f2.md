# Issue #2724 — focused independent validation at 9dba5955f2

## Frozen scope and salvage

- Assigned issue: #2724 only. Candidate: `9dba5955f28adb202783e9389257a4f97003489d`; supplied develop base: `a221778486f2d5238cb30a357b1626c147922b29`.
- Job snapshot: `/home/dev/maistro/jobs/65dfc8563c554e1d93e097474cd0e7c3/dispatch-context.json`. Do not refresh or enumerate GitHub again.
- Initial `git log --oneline -20`, `git diff --stat`, and `git status --short`: prior certification commits preserved; no uncommitted changes to salvage.
- Prior result read from job `dfcae3d7be0c47519d255cbda1e29a89`. Its claims are not adopted as verification.
- No `check-*.log` files supplied in this job directory; driver results cannot be verified from logs.
- Prior attempts repeatedly re-ran broad batteries without resolving upstream identity/durable-invite prerequisites. This round changes strategy: inspect the existing gate and production boundary, reproduce the decisive blocker, run focused regressions, and commit a bounded evidence report. No new authority, prerequisite implementation, or gate weakening.
- Files in scope: existing certification script/test and production interactions/composition for inspection; this validation report for writing. No test additions planned; no inventory delta is claimed.
- Ambiguity: dispatched as implement/writer, despite generic verifier-only no-edit text. Proceed as writer with evidence-only changes and a local commit.

## Acceptance snapshot

1. No account required, independent branches progress, restart/replay/race and revoked/forwarded links fail safely.
2. Cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs and cancellation tested.
3. Preserve internal HITL regression.
4. Publish exact SHA and CI/UAT evidence.

Definition of done additionally requires deployed shipped composition with real PostgreSQL, Entra/Google provider verification and policy-required signing through canonical response/graph continuation. Local tests alone cannot prove hosted certification.

## Results

### Decisive negative re-executed

`uv run pytest tests/test_external_interaction_production_vectors_2724.py::TestUnverifiedContactBoundary --runxfail -q` exited **1: exactly 2 failed**. At `tests/test_external_interaction_production_vectors_2724.py:487`, the shipped ASGI router returned **200** for reveal and **201** for settlement to a forwarded-token holder with only the copied recipient contact header. Both forged-token controls returned 404 with zero settlements. This is an actual reproduced security failure, not a guessed scan finding. The test configures the same in-memory gateway class as startup; it does not exercise live OIDC, email, PostgreSQL, or application lifespan.

Source inspection confirms `identity = x_external_identity` at `packages/maistro-server/src/maistro_server/api/interactions.py:361,404`, and startup constructs `InMemoryInteractionInviteStore` at `packages/maistro-server/src/maistro_server/main.py:798`. Scope remains certification, not implementing A2/A8 or creating replacement authorities.

### Architecture reconciliation

Read repository instructions and ADR-120826-b7f4 (Proposed), plus ADR-059's proposed #2706 amendment. They describe a projection over canonical pauses and stable provider identity rather than mutable email. Proposed text is context, not accepted authority. Certification cannot treat a header equality check as provider verification, or an invite settlement as proof of canonical graph continuation. Preserve `Goal -> Graph -> Run -> NodeRun -> Attempt` and existing authorization/settlement seams.

Accepted ADR-082826-d9f5 makes the canonical RunStore the system of record; ADR-083026-6c72 serializes answer/timeout/cancel at that store and preserves absolute deadlines. Accepted ADR-090726-9a4e binds approval evidence at existing seams and forbids a second approval path. These take precedence over interpreting this issue as permission to add an execution or identity authority.

### Certification harness regression

- `uv run python scripts/check-external-interaction-certification.py`: **exit 0** (CI-exact command from `.github/workflows/quality.yml:2565`); output captured at `/tmp/2724-certification-9dba5955f2.log`.
- Same with `--gate`: **exit 1**; output captured at `/tmp/2724-certification-strict-9dba5955f2.log`. Strict certification is not passing.
- `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -x -q`: **263 passed, 2 xfailed**. Expected failures are not security passes; the separate `--runxfail` reproduction above is authoritative for the identity gap.

The gate log was read directly: candidate SHA is the exact frozen head, **ADMISSIBLE**, nine surfaces landed, zero partial/absent, **certified=False**. Its source/route matching is preflight only: for example it counts the external settle route as A8, although that route records an invite settlement without invoking a canonical Run-store settlement. A9 is present; old `BLOCKED_VECTORS` prose saying A9 is absent is stale and is not adopted here.

### Focused package regressions and quality checks

All commands below were executed in this round with long timeouts; none are inherited counts.

| Command (all prefixed `uv run`) | Outcome |
| --- | --- |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | 1002 passed, 76 skipped, 4 xfailed |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | 31 passed |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | 169 passed, 5250 deselected |
| `ruff check .` | passed |
| `ruff format --check .` | passed, 7943 files |
| `python scripts/check-suite-inventory.py` | passed, 21 suites, zero duplicate test identities |
| `python scripts/check-doc-links.py` | passed, zero broken relative links |
| `python scripts/check-merge-markers.py` | passed |

No tests were added/removed, so no inventory-delta note or baseline change is needed. Existing test/inventory artifacts are preserved. No quality ledger/grant edits.

### Acceptance disposition (not a closure claim)

1. **AC1 PARTIAL / production UNVERIFIED:** in-tree no-account, replay, revocation and forwarded-link vectors executed, but copied-contact impersonation fails safely in neither reveal nor settlement. Independent-branch, restart and multi-replica production lifecycle is not proven by this round's in-memory gateway tests.
2. **AC2 PARTIAL / production UNVERIFIED:** in-tree cross-tenant, payload-change, wrong-header-identity, scanner-GET and malicious-input tests executed. Header mismatch refusal is not verified-principal binding. Weak-factor/provider verification, policy-required signing and cancellation through the deployed complete path remain UNVERIFIED.
3. **AC3 local regression PROVEN:** internal durable/HITL, fail-closed nodes, gateway and Workspace interaction/HITL selections executed with the counts above. The 76 skips and four existing expected failures are not counted as PostgreSQL evidence.
4. **AC4 PARTIAL:** this report publishes exact tested SHA and commands. No driver logs were supplied; hosted CI/UAT and deployed email/Entra/Google evidence remain UNVERIFIED. Local CI-equivalent commands are not hosted CI execution.

**DoD not met; BLOCKED.** The shipped-maistro-server identity boundary is demonstrably insecure under the test's forwarded-token threat model, and its startup invite store remains process-local. This does not assert every other product door is insecure: library and Conductor paths have their own tests, but no full deployed provider lifecycle has been certified here. No production-code change is attempted in place of the prerequisite composition work. A2/A8 owners must address these seams before this lane can supply complete end-to-end evidence.

Checkpoint: checked 1 assigned item; done 0 acceptance-complete; skipped 0 issues; errors 0 unexpected validation failures (the two deliberate negative failures and strict-gate refusal are recorded evidence). Next: prerequisite production composition and hosted/provider certification, not another unchanged-head certification loop.
