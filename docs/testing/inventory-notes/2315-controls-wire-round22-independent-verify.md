---
inventory-delta:
  packages/maistro-core/tests: 0
  packages/maistro-server/tests: 0
  packages/hive-conductor/backend/tests: 0
---

# #2315 — round 22: independent verification at e95475a4cd (verify lane)

No test added, no production edit, zero suite delta. This round re-derives the
issue acceptance from production code at the shipped head and re-executes the
gates, rather than trusting any earlier round's claims.

## Executed evidence (all at e95475a4cd, base origin/develop a8d0eb89c566)

- CI-exact acceptance gate (`quality.yml` quality-acceptance shape):
  `RATCHET_BASE_REV=origin/develop`, pgvector:pg18 service DSN,
  `alembic upgrade head`, `--all-extras` venv + maistro-evolve +
  pytest-timeout, `check-ac-state.py --run-tests --ratchet --mandate
  a8d0eb89c566f3e...` -> RC=0, reproduced twice. Ratchet half: "10 debt
  counters sit exactly on their ceilings and 1 progress counter sits exactly
  on its floor (folded from 58 notes at a8d0eb89c566)" — the progress counter
  is `design_coverage`, banked == measured 46.1598
  (`quality/ac-state-notes/auto-2315-...json`, `measured_with_tests: true`)
  vs floor 45.8412. Mandate halves (criteria/chain/decision) all OK.
- Targeted #2315 suites, run by this lane: core
  `test_unenforced_controls_wire_2315` + `test_tool_guardrail_connect_2315` +
  `test_security_unenforced_park_2315` + `test_container_security_wiring`
  62 passed; hive `test_task_acceptance_policy_2315` 7 passed; server
  `test_auth_selector_2315` + `test_cookie_csrf_2315` +
  `test_task_policy_admission_2315` + `test_strikes_admin_2315` 41 passed
  (PG service DSN). 110 total, 0 failures.
- Static battery (CI args): vulture `packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` RC=0 (1208 -> 1201); reachability RC=0 (1572
  modules, 75 unreachable); reachability-dispositions RC=0 (28 groups cover
  all 75); ratchet-provenance RC=0 (RATCHET_BASE_REV=origin/develop, 0
  lifecycle violations, 56 consumers); promotion-surface RC=0;
  shipped-surface-truth RC=0; security-inventory RC=0 (66 paths, 26 rows, 2
  claims); suite-inventory RC=0 (21 suites); `ruff check .` clean; `mypy
  --strict packages/maistro-core/src` RC=0 (882 files).

## Acceptance trace (re-derived from the issue body, not prior summaries)

- guardrail: one `ToolGuardrail` per strategy execution in
  `agents/base.py` (`_tool_executor` closure -> `_authorize_and_invoke`
  precheck deny + outcome record) — the effect boundary every strategy's tool
  call passes through.
- strike_recovery: `Container` wires `StrikeRecoveryService`
  (`_wire_strike_recovery`), read in production by
  `maistro_server/api/strikes.py` `/v1/admin/strikes/*` (admin-gated).
- task_policy: `tasks/queue.py` raises `TaskPolicyDenied` inside
  `TaskQueue.submit` before any claim/receipt/Run exists (queue.py:787);
  denials come from configuration (`TASK_POLICY_DENIED_PAIRS` ->
  `apply_configured_denials` in `container.py`), so the shipped gate can
  refuse without a caller holding the object.
- trust_boundary: `MicroVMSandbox` mints its grant through the one factory
  `create_grant_for_task` at construction (microvm.py:164) and
  `check_permission(..., Action.EXECUTE)` fails closed on every exec
  (microvm.py:191); the MCP sandbox server mints through the same factory
  (server.py:66) and checks every op (server.py:122).
- warden.flag_response: RETIRE decision, not a park — the conflict test in
  `test_security_unenforced_park_2315.py` runs one Warden-flagged result
  through both contracts and shows warn-and-show is mutually exclusive with
  the shipped fail-closed tool_result blocking; the disposition group holds
  only this module.
- auth: `maistro_server/api/auth.py::build_auth_providers` is the live
  selector — OIDC `JWTAuthProvider` from configuration, wrapped in
  `CookieAuthProvider` for BFF; `DemoCookieAuthProvider` has no construction
  path there (pinned by test), and `auth_static`/demo sit in the
  `security-legacy-auth-backends` quarantine group (static keys are judged by
  the server key index over `settings.api_keys`/`admin_api_keys`).
- Disposition groups pruned: `security-unenforced-controls` retains only
  `maistro.security.warden.flag_response`; the four wired controls left the
  group; reachability gate green over the pruned set.
- No duplicate scanner vs #1202: `git diff --stat origin/develop...HEAD --
  packages/maistro-core/src/maistro/security/` touches only task_policy.py
  (+75), trust_boundary.py (+38), auth_jwt.py (+11) — the scanner surface
  (`gate.py`, `request_analyzer.py`) is untouched; trust_boundary is
  grant/allowlist enforcement layered over the existing dangerous-pattern
  scan, not a second scanner.

## PR hygiene

No `fixes/closes/resolves #2315` in the PR body ("Refs #2315" only) or in any
commit on the branch (scanned `origin/develop..HEAD` subject+body).
