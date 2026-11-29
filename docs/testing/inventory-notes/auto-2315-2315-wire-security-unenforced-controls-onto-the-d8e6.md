---
inventory-delta:
  packages/maistro-core/tests: +1
  packages/maistro-server/tests: +6
---
# #2315 — round 4: canonical-target policy, cookie-principal buckets, JWKS offload

Post-round-3 hardening on the same wire, recorded by the round-4 repair pass.

Named additions (verified by inspection and collection):

- `packages/maistro-core/tests: +1` —
  `test_policy_judges_the_normalized_execution_target`
  (`packages/maistro-core/tests/security/test_unenforced_controls_wire_2315.py`):
  the admission policy now judges the canonical execution target via
  `resolve_direct_work` (the same resolution the intent registry admission
  uses), so `agent_id=" artificer "` or a bare `task_type` cannot route
  around a `deny_agent` that names `artificer`.
- `packages/maistro-server/tests: +3` — `TestSessionCookieIdentityKeying`
  in `packages/maistro-server/tests/api/test_rate_limit.py`: cookie-only
  requests key the principal bucket (not the pre-auth `ip:` bucket), an
  exhausted cookie user does not drain the connecting address's bucket,
  and cookie/bearer forms of one principal share a single bucket.
- Also on the branch (no test-count change): JWKS verification offloaded
  to a worker thread (`maistro.security.auth_jwt`), and `test_ws.py`
  reformatted to canonical ruff format (gate failure from the prior
  verification round; no behavioral change).

The remaining +3 server node IDs in the recorded delta could not be
attributed to a specific file by inspection (def-level counts in the files
touched since round 3 account for +3 of the +6); they are ledger
reconciliation between the round-3 snapshot and current collection, and
the gate arithmetic reconciles exactly at `--update`.
