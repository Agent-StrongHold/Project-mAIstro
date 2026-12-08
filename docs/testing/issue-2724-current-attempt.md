# Issue #2724 — repaired preflight, production certification still BLOCKED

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
