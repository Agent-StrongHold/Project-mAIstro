---
inventory-delta:
  packages/maistro-core/tests: +6
  packages/maistro-server/tests: +7
  packages/hive-conductor/backend/tests: +1
---

# #2315 — round 11: the ambient cookie stops shadowing the bearer, and the parked controls get decisions

Repair round at `e2de69002` (develop base `9989b6de0`) against the verify
round's findings. The develop sync that was the queue blocker merged clean
here (`1f92ed14a`), so this note covers only the six findings.

Each added test names a finding and was run against the pre-fix code to prove
it fails there ("negative-before", per test below).

## Finding 1 — an ambient session cookie shadowed an explicit bearer (+7, `packages/maistro-server/tests`)

`verify_api_key` gated on the *existence* of an `Authorization` header and then
ran the chain `[CookieAuthProvider, JWTAuthProvider]`; `CookieAuthProvider`
ignores its `authorization` argument, so the cookie answered whoever presented
any header. Executed probe, reproduced as a test: `POST` + `Bearer <alice jwt>`
+ the victim's admin cookie, no `X-Maistro-Request` → authenticated as carol;
`Bearer garbage` → carol again, issuer never consulted.

- `test_cookie_csrf_2315.py` (+4): the garbage-bearer probe answers `401`
  instead of the cookie's admin identity; a valid bearer belonging to someone
  else resolves to *that* principal; `Authorization: Basic` no longer opens the
  CSRF gate (403 still, because the cookie is still the effective credential);
  and the same probe through a mounted ASGI app never reaches the route.
  **Negative-before:** all four fail at the pre-fix `auth.py` (verified by
  reverting the two logic lines and re-running: `4 failed, 22 passed`).
- `test_auth_selector_2315.py` (+3): the same precedence through
  `resolve_principal` (the resolver the WS handshake and the rate-limit bucket
  share), plus the guard that the BFF surface still works for a caller that
  names no bearer — the fix suppresses the cookie backend, it does not delete
  it. **Negative-before:** 2 of 3 fail pre-fix; the third is the
  unchanged-behavior guard.

Recorded as **AC-6** of ADR-113026-c5ef, with a dated amendment section
(`## Amendment (2026-12-02)`). The ADR's own history keeps one `Implemented`
entry because ADR-097 requires it to match `implemented:`; the amendment is
body prose, per the ADR-073 convention.

## Finding 3 — the task-acceptance gate could not deny in a deployed process (+4 in `packages/maistro-core/tests`)

`deny_agent` had no production caller, so `queue.py`'s check always answered
"allow": a gate in shape only. The denial is now configuration:
`TASK_POLICY_DENIED_PAIRS` (`user:agent` entries) is validated at the Settings
boundary by the same parser the policy uses, and
`apply_configured_denials` installs it on the one policy instance the
Container hands the queue.

- `security/test_unenforced_controls_wire_2315.py` (+2): Settings entry →
  policy → `TaskQueue.submit` refusal, including "only the named pair is
  denied"; and the syntax/fail-closed contract (`parse_denied_pair` rejects
  half-named entries, `Settings` refuses to boot on one,
  `apply_configured_denials` raises rather than dropping it).
- `test_container_security_wiring.py` (+2): `create_container()` installs the
  configured denial, and an unparsable list never reaches a policy.
  **Negative-before:** both fail without the container wiring.
- `test_security_unenforced_park_2315.py` (+1 of the 6 below): asserts the
  ledger claims the configuration surface *and* walks it, so the CONNECT claim
  cannot rot back into a hollow one.

## Findings 2 + 5 — the two open parks became recorded decisions (+2, `packages/maistro-core/tests/test_security_unenforced_park_2315.py`, 3 tests → 5)

The file's old shape asserted a group named `security-unenforced-controls` was
CONNECT and that `trust_boundary` sat in a `_CONNECTED` set. That overclaimed:
`check-reachability.py` counts trust_boundary reachable because
`maistro.tools.sandbox.server` imports it, and that module's only production
import is the server's shutdown cleanup — an import edge, not a product path
(round 6 said so in prose while the test said otherwise).

- `test_flag_response_is_retired_with_a_named_successor`: the group is now
  **RETIRE**, and `replaced_by` names what discharges the duty
  (`Sentinel.process_output`'s containment plus its `post_call` audit row).
  The issue's own alternative to wiring is retiring; the conflict test below is
  the evidence, not a parking note.
- `test_trust_boundary_is_not_claimed_as_a_seeded_product_path`: pins that the
  rationale still says the sidecar is unseeded (#29) and that the seed — not a
  invented Conduit mount — is the follow-up.
- `test_auth_backends_split_live_selector_from_retired_legacy_backends`: the
  live-selector group keeps only `auth_composite` as a CONNECT park, and
  `auth_static` / `auth_demo_cookie` move to a new RETIRE group
  (`security-legacy-auth-backends`) naming the per-principal key index and
  `build_auth_providers` as their successors. "Quarantined because nothing
  constructs it" was not the acceptance criterion; a recorded decision is.
- `test_task_policy_denies_by_configuration_not_only_by_object_holding` walks the Settings → policy → refusal chain from the ledger side, so a CONNECT claim cannot rot back into a hollow one.
- The unchanged `test_flagged_tool_result_is_contained_not_warned_and_shown`
  remains the behavioral basis for the retirement.

## Finding 4 — the demo gate was a fresh object per property access (+1, `packages/hive-conductor/backend/tests`)

`EngineService.task_acceptance_policy` built a new
`InMemoryTaskAcceptancePolicy` on every access, so a denial written through one
access never reached the queue the next one fed. The property now memoizes the
instance on the engine (same pattern as `capabilities`) and installs
`TASK_POLICY_DENIED_PAIRS` on it, so the stub path is not structurally hollow.

- `test_task_acceptance_policy_2315.py` (+1): two accesses of one engine are
  the same object, and a denial made through the property refuses the next
  submission on the backend built the way `EngineService` builds it
  (`LocalTaskBackend(executor=…, acceptance_policy=self.task_acceptance_policy)`).
  The pre-existing cross-engine assertion is kept — the old test only ever
  compared two *engines*, which is exactly why it passed against the bug.

## Finding 6 — ledger serialization noise (0 tests)

`quality/reachability-dispositions.json` is rewritten with
`ensure_ascii=True`, restoring develop's `\u2014` escapes. `git diff --numstat
origin/develop -- quality/reachability-dispositions.json` is now 17/12 lines,
all inside the two security groups named above; the five unrelated groups that
previously re-serialized are back to byte-identical.

## Validation run this round

- `uv run pytest packages/maistro-server/tests/api -q` → 744 passed, 14 skipped
- `uv run pytest packages/maistro-core/tests packages/hive-conductor/backend/tests`-scoped
  targets below, plus the repo gates (`check-reachability`,
  `check-reachability-dispositions`, `check-security-inventory`,
  `check-convergence-matrix`, `check-adr-index`, `check-ac-state`,
  `check-vulture-baseline`, `check-wiring-reads`, `check-suite-inventory`,
  ruff check/format, mypy on the changed packages).
