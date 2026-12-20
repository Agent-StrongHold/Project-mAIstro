# Issue #2724 — validation at 2da93f98 (post-develop merge)

## Context

Third implementation cycle on lane #2724 ([M3][A10] certify external interaction
production lifecycle and adversarial security). Prior cycles correctly built the
certification harness, wired it into CI, and recorded the honest BLOCKED verdict.
The prerequisites (A1–A9) remain unmerged, so the verdict cannot change. This
round re-validates the harness after merging `origin/develop` (commit
`82810ee544`, vitest 5.1.2 bump #2692) and re-executes every gate to confirm the
tree is still consistent.

## Merge

- `origin/develop` merged cleanly (no conflicts); merge commit `2da93f98`.
- The develop commit (`Build(deps-dev): bump vitest from 5.1.1 to 5.1.2`) touches
  `packages/maistro-canvas/frontend` package files and `scripts/js_dependency_gate.py`
  — none of which overlap with the certification harness.

## Executed validation

All Python commands used `uv run`. Each command was executed locally; none are
inherited from prior rounds.

| Command | Result |
| --- | --- |
| `ruff check .` | PASS (all checks passed) |
| `ruff format --check .` | PASS (7791 files already formatted) |
| `pytest tests/test_external_interaction_certification.py -x -q` | **85 passed** in 26.72s |
| `pytest packages/maistro-core/tests/graph/durable_runs -x -q` | **858 passed, 76 skipped, 4 xfailed** in 51.42s |
| `pytest packages/hive-conductor/backend/tests -k hitl -x -q` | **74 passed**, 5075 deselected in 10.87s |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` | **39 passed** in 2.09s |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; verdict **BLOCKED**, 0/9 landed, 0 partial, 9 absent |
| Same script, `--require-admissible` | exit 1 (expected) |
| Same script, `--gate` | exit 1 (expected) |
| `python scripts/check-suite-inventory.py --suite tests/` | PASS, 7437 unique test identities, 0 duplicates |
| `python scripts/check-reachability.py` | PASS, 1579 production modules, 75 unreachable (pre-existing) |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | PASS, 1201 → 1201 (unchanged) |

## Acceptance criteria disposition

| Criterion | Status | Evidence |
| --- | --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | **BLOCKED** | No external interaction production path exists at this SHA. The prerequisite surfaces (A1 #2705, A2 #2706, A4 #2713, A5 #2707, A6 #2719, A8 #2721) have not merged. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | **BLOCKED** | Same missing prerequisites (A1, A2, A3 #2712, A6, A7 #2720, A8). No adversarial target to exercise. |
| AC3: preserve internal HITL regression | **VERIFIED** | 858 durable-run + 74 HITL + 39 approval/verdict tests pass. No product execution or auth code changed. |
| AC4: publish exact SHA and CI/UAT evidence | **PARTIAL** | SHA `2da93f98` published; CI gate wired in `.github/workflows/quality.yml`; local execution evidence recorded above. Hosted CI/UAT and deployed/provider certification UNVERIFIED. |
| Definition of done: merged production path, AC-by-AC evidence, executable tests | **BLOCKED** | The prerequisite production wiring (A3, A5, A6, A7, A8, A9 #2722) is absent. The certification harness itself adds no scheduler, store, ticket, approval, identity or authorization authority. |

## Ledger state

`docs/testing/issue-2724-certification-evidence.json`:
- `exit_ready: false` (honest — nothing claimed)
- `candidate_sha: null`
- `claims: {}` (no closure claims)
- `waiting_on`: one row per criterion naming the prerequisite issue(s)

The gate (`scripts/check-external-interaction-certification.py`) passes CI
(exit 0) when the ledger honestly records `exit_ready: false`. It will fail CI
(exit 1) if anyone flips `exit_ready` to `true` without the required evidence.

## Residual risks

1. Source/route markers are a heuristic preflight, not a behavioral proof.
2. No live email, Entra/Google, real-PG external lifecycle or hosted UAT was
   certified.
3. The certification must be re-admitted after the prerequisite PRs merge.
4. The 75 unreachable modules reported by `check-reachability.py` are pre-existing
   and unrelated to this lane.

## Next action

Upstream prerequisite wiring (A1–A9), then real-PG/provider certification.
Re-admit A10 only after the actual prerequisite production composition is
available at a candidate SHA.
