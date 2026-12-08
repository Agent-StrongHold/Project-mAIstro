# Issue #2724 — validation at e9c6376062 (ledger reconciliation round)

## Context

Fourth implementation cycle on lane #2724 ([M3][A10] certify external interaction
production lifecycle and adversarial security). Round three (2da93f98) re-ran
every gate after the develop merge but left
`docs/testing/issue-2724-certification-evidence.json` carrying notes from the
pre-fix scanner: they claimed "A1 (#2705), A2 (#2706) and A4 (#2713) are now
landed / merged at this SHA". Commit 2878e952 had already established those were
adjacent-source false positives (adoption prose, member-denial comments,
account-registration invitations) and added seven regression tests against them,
but the ledger prose was never reconciled — so the same HEAD shipped a gate
saying 0/9 landed next to a ledger saying 3 landed. This round repairs that
contradiction and re-executes every gate at the final SHA.

## Ground truth re-established this round

- `git fetch origin develop`: HEAD is 12 ahead / **0 behind** `origin/develop`
  (base `82810ee544`); no develop sync conflict to resolve.
- All nine prerequisite issues remain **open** upstream at dispatch capture
  (#2705, #2706, #2707, #2712, #2713, #2719, #2720, #2721, #2722); the linked
  `blocked_by` and sub-issue graphs are empty, epic #2703 is open.
- `scripts/check-external-interaction-certification.py` at this SHA: verdict
  **BLOCKED**, admissible=False, certified=False, **0 landed / 0 partial /
  9 absent**.

## Ledger repair (docs/testing/issue-2724-certification-evidence.json)

No structural field changed: `schema_version`, `issue`, `epic`,
`exit_ready: false`, `candidate_sha: null` and `claims: {}` are untouched —
nothing is claimed. Only prose and requirement lists were corrected:

- AC1/AC2/DOD `issues` lists now name exactly the prerequisites the gate's
  `Requires` column names (AC1: 2705, 2706, 2713, 2707, 2719, 2721; AC2: 2705,
  2706, 2712, 2719, 2720, 2721; DOD: all nine).
- The four notes claiming A1/A2/A4 landed now state 0/9 landed, cite
  `docs/testing/inventory-notes/2724-a10-adjacent-source-regression.md`, and
  keep every criterion BLOCKED except AC3.
- AC3's note no longer claims "#2705 has landed"; it records this round's
  executed re-run instead.

## Executed validation

All commands `uv run`, executed locally at the final SHA; none inherited.

| Command | Result |
| --- | --- |
| `ruff check .` | PASS (all checks passed) |
| `ruff format --check .` | PASS (7792 files already formatted) |
| `pytest tests/test_external_interaction_certification.py -q` | **85 passed** in 24.91s |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **139 passed** (CI-obligation fixture hash for the A10 gate step intact) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/hive-conductor/backend/tests -k hitl -q` (the ledger's AC3 re-run) | **218 passed, 8 skipped** in 11.89s |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **858 passed, 76 skipped, 4 xfailed** in 43.75s |
| `python scripts/check-external-interaction-certification.py` | exit 0; verdict **BLOCKED**, 0/9 landed, 9 absent |
| `python scripts/check-suite-inventory.py` | PASS, 21 suites match the recorded inventory |
| `python scripts/check-reachability.py` | PASS, 1579 production modules, 75 unreachable (pre-existing) |
| `python scripts/check-reachability-dispositions.py` | PASS, 28 groups cover all 75 unreachable modules |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (CI's exact arguments) | PASS, 1201 reviewed identities → 1201 findings, base `82810ee54471` |
| `python scripts/check-merge-markers.py` | PASS, no conflict markers |
| `python scripts/check-doc-links.py` | PASS, every relative markdown link resolves |
| `python scripts/check-test-duplicates.py` | PASS, 0 byte-identical groups |

Note: running the vulture gate **without** `--exclude '*/third_party/*'` fails on
`packages/maistro-evolve/.../third_party/bfcl/ast_checker.py`; that is a scan
CI never runs, not a regression of this lane. Gate checks must use CI's exact
arguments.

## Acceptance criteria disposition (unchanged by this round, now consistent)

| Criterion | Status | Evidence |
| --- | --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **BLOCKED** | 0/9 prerequisite surfaces landed; no external interaction production path exists at this SHA. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | **BLOCKED** | No adversarial target: A1/A2/A3/A6/A7/A8 all absent per the gate. |
| AC3: preserve internal HITL regression | **VERIFIED** | 218 HITL-selected + 858 durable-run tests pass at this SHA; no product execution or auth code changed on this lane (diff touches only scripts/, docs/testing/, tests/, quality.yml, one fixture). |
| AC4: publish exact SHA and CI/UAT evidence | **BLOCKED** | Requires A1 (#2705), absent at this SHA; hosted CI/UAT remains UNVERIFIED. SHA `e9c6376062` is recorded honestly in the ledger. |
| Definition of done | **BLOCKED** | 0 of 9 prerequisite slices merged; all owning issues open upstream. |

## Residual risks

1. The gate's source/route markers remain a composition preflight, not a
   behavioral proof; the behavioral certification still requires real PG,
   providers or documented live certification after A1–A9 land.
2. Certification must be re-admitted after the prerequisite slices merge; the
   gate will fail CI if `exit_ready` is flipped without evidence.
3. The 75 unreachable modules reported by `check-reachability.py` are
   pre-existing and unrelated to this lane.

## Next action

Upstream A1–A9 implementation lanes, then real-PG/provider certification of the
shipped composition. A10 stays blocked until then; the ledger and the gate now
say the same thing.
