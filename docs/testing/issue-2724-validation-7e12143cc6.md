# Issue #2724 — validation at 7e12143cc6 (develop sync + blocker re-verification round)

## Context

The previous round (5f9a201bc5) ended BLOCKED with the re-admission condition
"re-admit only at a candidate with `check-external-interaction-certification.py
--require-admissible` exit 0". This round was dispatched to resolve that block.
The block is external, not a sync conflict or a lane defect: A10 is
certification-only per [the slice plan](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3069), and all
nine owning issues (#2705, #2706, #2707, #2712, #2713, #2719, #2720, #2721,
#2722) were still open in the dispatch snapshot captured
2026-12-08T14:41:22Z — the same snapshot also carries zero merged prerequisite
PRs (`linked_pr_heads` is empty). What this round can and must do: sync the lane
onto the moved develop base, re-execute every gate and independent probe at the
new SHA, and record the result.

## Develop sync (block-resolution step)

`origin/develop` had advanced two commits past the previous base:
`eba7d05afd` (#2733 referral-credits ADR) and `8bd310b5b6` (#2741 M7/B1 external
principal progressive account conversion). Merged `origin/develop` into the lane
as 7e12143cc6 — **ort strategy, zero conflicts**. The merged work is M7 scope:
`/oauth/{provider}/convert`, OAuth account linking, `quality/shipped-surface-truth.json`
+1 surface, new `packages/hive-conductor/backend/tests/test_external_principal_conversion.py`.
It is **not** any of the nine M3 A1–A9 interaction slices, and the post-merge gate
confirms the blocker is unchanged.

## Blocker re-verified at 7e12143cc639 (all evidence executed this round)

- Dispatch snapshot (2026-12-08T14:41Z): all nine prerequisite issues **open**;
  no linked merged PR heads; epic #2703 open; #2724 open.
- `scripts/check-external-interaction-certification.py` (CI's exact invocation,
  [.github/workflows/quality.yml:2565](../../.github/workflows/quality.yml)):
  exit 0 with verdict **BLOCKED**, admissible=False, certified=False,
  **landed=0/9 missing=A1..A9** — an honest non-closure record, which is what
  keeps the CI step green.
- `scripts/check-external-interaction-certification.py --require-admissible`:
  **exit 1** — the re-admission condition is not met; the lane stays blocked.
- Independent OpenAPI probe (importing both product apps directly, not the
  gate's detectors): **149 maistro-server paths + 283 hive-conductor paths**
  (the +1 vs. the previous round's 282 is `/oauth/{provider}/convert` from
  #2741); **zero paths name an interaction**; the only invitation route is
  `/v1/auth/registration/invitations` (member account registration).
- Independent non-test source grep for the A1 contract vocabulary
  (`external[_ -]?interaction`, `interaction[_ -]?(token|recipient|principal|
  policy|invitation|surface|settlement|resolution|assurance|schema)`) over
  `packages/*/src` + hive-conductor backend: **7 matches, all in
  `packages/maistro-core/src/maistro/adoption/`** — the M7 adoption slice's
  prose *waiting on* a future settled external interaction. That directory is
  on the gate's deliberate adjacent-source exclusion list
  (`external_interaction_certification.py:79`, regression tests from 2878e952),
  and zero interaction routes exist anywhere — so the matches are the known
  false-positive class, not an A1 implementation.
- AC3 regression preserved at the merged head (the merge touched hive-conductor
  auth, so this was a live risk): durable_runs **858 passed, 76 skipped,
  4 xfailed**; `durable_runs + hive-conductor/backend/tests -k hitl`
  **218 passed, 8 skipped**; #2405 durable HITL approval pin
  (`packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py`)
  **13 passed** — identical or better than the recorded 5f9a201bc5 evidence.

## Executed validation

All commands `uv run`, executed locally at final SHA 7e12143cc6; none inherited.

| Command | Result |
| --- | --- |
| `uv sync --locked --extra dev` | ok (worktree venv had base deps only) |
| `ruff check .` | PASS (all checks passed) |
| `ruff format --check .` | PASS (7809 files already formatted) |
| `pytest tests/test_external_interaction_certification.py -q` | **85 passed** in 27.58s |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **139 passed** (CI-obligation fixture hash for the A10 gate step intact) |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **858 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/hive-conductor/backend/tests -k hitl -q` | **218 passed, 8 skipped** |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py -q` | **13 passed** |
| `python scripts/check-external-interaction-certification.py` (CI exact) | exit 0; verdict **BLOCKED**, 0/9 landed |
| `python scripts/check-external-interaction-certification.py --require-admissible` | **exit 1** (expected; re-admission condition unmet) |
| `python scripts/check-suite-inventory.py` | PASS, 21 suites match, 40016 identities |
| `python scripts/check-reachability.py` | PASS, 1586 production modules, 75 unreachable (pre-existing) |
| `python scripts/check-reachability-dispositions.py` | PASS, 28 groups cover all 75 |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (CI's exact arguments) | PASS, 1201 reviewed identities → 1201 findings, base `8bd310b5b6cc` |
| `python scripts/check-merge-markers.py` | PASS, no conflict markers |

## AC status at this SHA

| Criterion | Status |
| --- | --- |
| AC1 (no account, independent branches, restart/replay/race, revoked/forwarded links) | **BLOCKED** — gate: requires A1/A2/A4/A5/A6/A8, 0/9 landed; no interaction route in 432 probed paths |
| AC2 (cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation) | **BLOCKED** — no production target to attack |
| AC3 (preserve internal HITL regression) | **VERIFIED** — 858 + 218 + 13 executed fresh at this SHA |
| AC4 (publish exact SHA + CI/UAT evidence) | **BLOCKED** — exact SHA published here with the local gate record; hosted CI/UAT and provider/live certification UNVERIFIED from this lane (no GitHub mutations permitted) |
| Definition of done (merged production path) | **BLOCKED** — 0/9 prerequisite slices merged; every owning issue open upstream |

## Reconciliation and boundaries

Accepted ADRs (081426-1f7c, 082826-d9f5, 083026-6c72, 090726-9a4e, 120326-b51e,
120826-d3e5) were treated as governing: A10 is certification-only, so this round
does not implement A1–A9 despite the blocker — that would be M1/slice-plan scope
expansion and a competing implementation of other lanes' issues. Documentation
changed only (ledger AC3 re-run note, this file): no new scheduler, store,
ticket, approval, identity or authorization authority; `Goal -> Graph -> Run ->
NodeRun -> Attempt` unchanged. No test was added or removed, so no inventory
delta is needed (`check-suite-inventory.py` passes with the recorded 21
suites). No quality ratchet ledger, grant or workflow edit was made.

## Verdict

BLOCKED, unchanged from 5f9a201bc5, now re-proven at the newest develop base.
Re-admit only at a candidate where
`check-external-interaction-certification.py --require-admissible` exits 0
(i.e. after the nine prerequisite slices land upstream).
