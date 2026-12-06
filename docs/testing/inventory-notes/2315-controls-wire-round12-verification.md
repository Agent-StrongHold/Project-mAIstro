---
inventory-delta:
  packages/maistro-core/tests: 0
  packages/maistro-server/tests: 0
  packages/hive-conductor/backend/tests: 0
---

# #2315 — round 12: independent recert at the develop-tip merge head

Verification-only round at `6e287f873` (develop base `930283964`). No test
added, no production edit; every acceptance criterion re-proven from
reachable behavior rather than inherited claims. The job directory carried
no `check-*.log` files, so the deterministic gates were all re-run here.

## Develop sync (the #2590 queue blocker)

`git merge-base --is-ancestor origin/develop HEAD` passes at
`9302839646a6` and `git merge-tree $(git merge-base origin/develop HEAD)
origin/develop HEAD` is clean — the merge recorded in `6e287f873` keeps the
branch conflict-free against the tip it is queued behind.

## Executed probes against the live auth code (finding 1 recert)

Beyond the suite (`test_cookie_csrf_2315.py` + `test_auth_selector_2315.py`:
27 passed), an out-of-suite probe ran real `resolve_principal` /
`_authenticate_via_providers` with a self-issued RSA keypair and a victim
admin cookie: a garbage bearer resolves to `None` (the pre-fix code answered
carol/admin), and a key-index bearer wins over the cookie. The cookie-only
BFF surface is covered by `test_cookie_post_with_csrf_header_authenticates`
through a served JWKS fixture (my standalone probe's unreachable JWKS timed
out by construction — that is the documented recognized-but-rejected
contract, not a regression).

## Gates re-run with CI's exact arguments

- `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'` → exit 0, 1210 → 1204 reviewed identities (deny_agent
  row correctly pruned by round 11's config-driven caller).
- `check-reachability.py` → exit 0, 75 unreachable, every module
  dispositioned (29 CONNECT / 20 LIBRARY / 26 RETIRE).
- `check-reachability-dispositions.py` → exit 0, 28 groups.
- `check-suite-inventory.py` → exit 0, 21 suites match (this note's
  zero-delta keeps them matching).
- CI's full mypy battery (all ten `packages/*/src` targets, ci.yml:117) →
  "Success: no issues found in 1163 source files". A narrower two-target
  run reports 7 import-untyped/not-found errors on `maistro_canvas` /
  `maistro_bootstrap` — an artifact of checking canvas as an import target
  only, not of this branch's diff.
- `ruff check .` / `ruff format --check .` → clean.
- `check-merge-markers`, `check-adr-index`, `check-adr-status-language`,
  `check-convergence-matrix`, `check-ac-state`, `check-backlog-consistency`,
  `check-doc-links`, `check-security-inventory`, `check-wiring-reads` → all
  exit 0.

## Suites re-run

- `pytest packages/maistro-server/tests/api -q` → 744 passed, 14 skipped.
- `pytest packages/maistro-core/tests/security
  packages/maistro-core/tests/test_container_security_wiring.py
  packages/maistro-core/tests/test_security_unenforced_park_2315.py
  packages/maistro-core/tests/tools/sandbox packages/maistro-core/tests/tasks
  -q` → 2437 passed, 47 skipped.
- `pytest packages/hive-conductor/backend/tests -q -x` → 4781 passed,
  120 skipped.

## Acceptance criteria, criterion by criterion

1. *Named controls on the Workspace Agent path*: `guardrail` — one
   `ToolGuardrail` per strategy execution in `agents/base.py:893`, threaded
   through `_authorize_and_invoke`; `strike_recovery` — production reader
   `maistro_server/api/strikes.py` over `Container.strike_recovery`;
   `task_policy` — `TaskQueue.submit` consults the wired policy
   (`queue.py:742`) with denials supplied by `TASK_POLICY_DENIED_PAIRS` at
   Settings validation and `apply_configured_denials` at Container
   composition (and on the hive engine's memoized stub-path policy);
   `trust_boundary` — `check_permission` gates every sandbox tool op
   (`tools/sandbox/server.py:102`), with the unseeded sidecar (#29) recorded
   as the named follow-up instead of an invented mount; `warden.flag_response`
   — RETIRE with the conflict test proving warn-and-show contradicts
   fail-closed containment.
2. *Prod auth backends selected and wired; demo backends retired*:
   `build_auth_providers` constructs the chain only from issuer+cookie
   configuration and deliberately cannot construct
   `DemoCookieAuthProvider`; `auth_static`/`auth_demo_cookie` carry a RETIRE
   decision (`security-legacy-auth-backends`, deletion waits on #35 parity).
   Precedence probes above.
3. *Dispositions pruned; reachability gates green*: gate evidence above;
   `git diff --numstat origin/develop -- quality/` shows only the security
   rows and the ledger prunes (17/12 dispositions, 0/4 baseline, 0/6
   vulture).
4. *No duplicate scanners (#1202)*: the branch's 51-file diff adds no
   scanner module; tool-result scanning remains Sentinel/Warden on the
   canonical Agent path.

Residual, recorded rather than hidden: the round-11 note's negative-before
replay (tests failing on pre-fix code) was not re-executed in this round —
re-verifying would require reverting production lines. It is compensated
here by fresh positive probes against the live functions, which fail in the
exploit direction the original finding described.
