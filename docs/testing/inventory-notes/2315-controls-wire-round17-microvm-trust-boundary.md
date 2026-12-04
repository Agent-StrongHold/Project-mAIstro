---
inventory-delta:
  suites:
    - path: packages/maistro-core/tests
      before: 19928
      after: 19931
      delta: +3
      reason: >
        Round 17 wires trust_boundary onto the MicroVM execution path,
        adding 3 new tests to test_microvm_sandbox.py that verify the
        grant check is enforced: expired grants refuse execution (fail-closed),
        the default grant is minted via create_grant_for_task, and an explicit
        grant with a command allowlist is enforced.
---

# #2315 Round 17 — trust_boundary wired onto MicroVM production path

## What changed

The prior rounds established that trust_boundary was enforced inside the
MCP sandbox server but unreachable from the production harness execution
path (capability providers → microvm.py). Round 17 closes that gap:

- `MicroVMSandbox` now mints a `PermissionGrant` through `create_grant_for_task`
  at construction and checks it on every `exec()` call.
- An expired or workspace-mismatched grant refuses the command (fail-closed)
  before reaching the VMM launcher — the same contract the MCP server applies.
- `create_grant_for_task` accepts an `allowed_commands` parameter (default: the
  existing developer-tool regex list) so harness deployments can pass an open
  allowlist (empty list) since the VMM is the real isolation boundary.

## New tests (3)

| Test | What it pins |
|------|-------------|
| `test_expired_grant_refuses_execution_fail_closed` | Grant expiry denies before launcher call |
| `test_default_grant_is_minted_via_the_factory` | Construction mints through the one factory |
| `test_explicit_grant_with_command_allowlist_is_enforced` | Deployment-provided allowlist is enforced |

## Disposition update

The `security-unenforced-controls` reachability disposition rationale now names
both the MCP server and MicroVM execution paths as enforcement surfaces.
`trust_boundary` moved from `_MECHANISM_AWAITING_SEED` to `_ENFORCED` in the
park test, since it is now on-path for production sandbox workloads.

## Gate evidence

- `uv run ruff check .` — exit 0
- `uv run ruff format --check .` — exit 0
- `uv run pytest packages/maistro-core/tests/security/ packages/maistro-core/tests/test_security_unenforced_park_2315.py packages/maistro-core/tests/tools/test_microvm_sandbox.py packages/maistro-core/tests/tools/sandbox/` — 1587 passed, 25 skipped
- `scripts/check-reachability.py` — 1562 modules, 75 unreachable, 28 groups OK
- `scripts/check-reachability-dispositions.py` — 28 groups OK
- `scripts/check-convergence-matrix.py` — 52 subsystems OK
- `scripts/check-vulture-baseline.py` with CI args — 1208→1201 (no unbanked)
- `scripts/check-backlog-consistency.py` — 167 items OK
