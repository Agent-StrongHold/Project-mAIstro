---
inventory-delta:
  packages/maistro-core/tests: +3
---

# #2315 — round 15: the sandbox grant stops being vacuous where it is wired

Repair round at `46ef383f8` (develop base `3caeb79dd`) against the verify
round's execution-proven finding on `maistro.security.trust_boundary`.

## The finding, reproduced

`packages/maistro-core/src/maistro/tools/sandbox/server.py` minted the
workspace `PermissionGrant` by hand: `can_execute=True` with
`allowed_commands=[]`. `check_permission` reads that shape as "any command"
(trust_boundary.py:93-99), and every path reaching the READ/WRITE check had
already been normalized by `_safe_path("/workspace", …)` to a `/workspace/…`
prefix that always matches the grant. So of the control's three dimensions
only expiry was live — the round-14 claim "the mechanism is real and
fail-closed" was true for the TTL alone, and the two injected-grant tests
(`allowed_commands=[r"^pytest\b"]`, `can_execute=False`) passed only because
they installed grants production never minted. Meanwhile the allowlist-bearing
factory `create_grant_for_task` sat in `quality/vulture-baseline.json` as
`unused function` — a second, weaker grant authority had grown beside it.

## The repair

- `server.py::_mint_grant` no longer constructs a `PermissionGrant`; it calls
  `create_grant_for_task(grantee="sandbox:<ws>", workspace="/workspace",
  ttl_seconds=<container ttl>, can_execute=True)`. One factory, one allowlist.
  The "deliberately empty allowlist" rationale — the construction-vs-enforcement
  pattern the issue names — is gone from the docstring, which now records why.
- Executed against the production mint (lazy `_workspace_grant` and real
  `_get_or_create`): `make build`, `ls -la`, `echo hello` — all
  `is_dangerous_command → []` — now return `permission_denied` with no
  container call; `pytest -q`, `ruff check src`, `git status`,
  `uv run pytest -q` run. Before the edit all of them ran.
- `quality/vulture-baseline.json`: the `create_grant_for_task` row is pruned
  because the fix eliminated it (the gate names it; 1208 reviewed → 1201).
- `quality/reachability-dispositions.json`: the `security-unenforced-controls`
  rationale now states the mechanism as it is — execute bounded by the factory
  allowlist, read/write scope mirroring the mount and contributing the TTL
  refusal — and keeps every token
  `test_trust_boundary_is_not_claimed_as_a_seeded_product_path` pins
  (`maistro.tools.sandbox.server`, `unseeded`, `#29`, `fail-closed`).

## Tests (+3, maistro-core)

- `tests/tools/sandbox/test_server.py::
  test_production_minted_grant_denies_a_command_the_dangerous_scan_passes`
  — real `_get_or_create`, only `create_sandbox` doubled; asserts
  `is_dangerous_command("make build") == []` for attribution, the minted
  allowlist is non-empty and equals the factory's, the refusal, no container
  call, and the allowlisted twin running.
- `tests/security/test_unenforced_controls_wire_2315.py::
  test_production_minted_grant_refuses_what_the_pattern_scan_passes`
  — same shape for two commands; compares the result to
  `_permission_denied_result(Action.EXECUTE)` structurally.
- `tests/security/test_unenforced_controls_wire_2315.py::
  test_production_grant_comes_from_the_one_factory` — pins single authority:
  minted `allowed_commands`/paths equal `create_grant_for_task`'s.

Against the pre-repair mint (monkeypatched back in a scratch run, tree
untouched) all three fail; `test_sandbox_exec_success` passes under both
shapes as a plumbing test should. The two existing plumbing tests moved from
`echo hello`/`false` to `pytest -q`/`git status` because the production grant
now — correctly — refuses the former.

## Gates (CI-exact arguments, this head + this repair)

- `ruff check .` / `ruff format --check .` → clean (7684 files).
- Driver's 12 test files + the two it omitted (`test_tool_guardrail_connect_2315.py`,
  `test_strikes_admin_2315.py`) + `test_security_unenforced_park_2315.py` +
  `test_trust_boundary.py` → 307 passed. hive-conductor trio → 79 passed.
- `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'` → rc=0, 1208 reviewed → 1201; ledger −7 rows vs
  `origin/develop`, each a prior-round or this-round elimination with a src
  caller (no silent loss).
- `check-reachability.py` 1562/75, `check-reachability-dispositions.py` 28
  groups, `check-convergence-matrix.py` 52 subsystems → all rc=0, counts
  unchanged from round 14.
- `check-suite-inventory.py` maistro-core 19926 (= 19923 + 3), server 838,
  hive 4939 → rc=0.
- `check-ac-state.py --run-tests --ratchet --mandate 3caeb79dd…` → **rc=0 only
  with `MAISTRO_TEST_PG_DSN` set to a migrated PostgreSQL** (CI runs
  `alembic upgrade head` against a `pgvector/pgvector` service first): design
  coverage 45.4467, exactly the banked floor, 6 criteria added/newly claimed,
  0 unproven. Without a DSN the same command reports 40.7978 and fails — every
  `ac`-marked skip is `set MAISTRO_TEST_PG_DSN`, so the number is an
  undercount, not a regression. A verifier without Postgres should expect that.

## Residual (unchanged, out of this round's scope)

The sandbox sidecar is still not seeded into any shipped MCP catalog (#29);
the round-14 scope ruling ("mechanism shipped, entry point awaits #29, or
direct RETIRE") stands and is an owner decision. What changed is that the
mechanism is now actually enforcing where it runs, instead of being a grant
that could only deny by clock. Read/write grant checks remain TTL-only by
construction (the grant mirrors the container mount); narrowing them would
require per-task scopes the sandbox tools do not receive.
