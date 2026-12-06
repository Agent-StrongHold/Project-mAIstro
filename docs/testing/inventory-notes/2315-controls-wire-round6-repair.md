---
inventory-delta:
  packages/maistro-core/tests: +1
  packages/maistro-server/tests: +11
  packages/hive-conductor/backend/tests: +6
---

# #2315 — repair round: CSRF gate on the cookie surface, admission gate in every backend shape

Repair round at `b0d7e2d24e21` (base `f4579ae07bbf`) addressing the prior
verify round's NEEDS-REPAIR findings. Eighteen tests added, each pinning a
concrete finding:

## What the tests pin

**CSRF on the OIDC cookie surface (+7, `packages/maistro-server/tests/api/test_cookie_csrf_2315.py`, new file).**
The prior round executed a probe: a `POST` carrying only
`Cookie: maistro_session=<jwt>` and `Origin: https://evil.example`
authenticated as an admin principal. The fix ports ADR-070426-e9da's
defense-in-depth header gate to the new surface (ADR-077's CSRF mandate;
reconciled in the new `docs/adr/ADR-113026-c5ef-maistro-server-cookie-csrf.md`):
`verify_api_key` refuses a cookie-riding mutating request without
`X-Maistro-Request` (403) before any provider runs. The tests pin the exact
probe shape through both the direct dependency and a mounted ASGI app, plus
the four shapes that must stay ungated (safe method, bearer caller,
bearer-only deployment, header-carrying cookie client). Same-change fixture
rule (e9da's own prerequisite): no existing cookie-riding mutating REST test
needed a header — the gate is invisible to every deployment and test that
did not opt into the session surface.

**Webhook policy refusals answer 403 (+4, `test_webhooks.py::TestWebhookTaskPolicyDenial`).**
The three webhook submits (`pull_request`, `issues`, `ci`) call
`queue.submit` with no `TaskPolicyDenied` mapping, so a wired policy's
refusal surfaced as 500 from the catch-all. They now share
`_submit_or_403`; the fourth test asserts the refusal happened before any
receipt was minted (`queue._tasks == {}`).

**Admission gate in every backend shape (+6, `packages/hive-conductor/backend/tests/test_task_acceptance_policy_2315.py`, new file).**
Demo mode's `LocalTaskBackend` built its `TaskQueue` without
`acceptance_policy`, silently bypassing the gate maistro-server enforces.
The engine now supplies the Container's policy instance (bridge path) or a
local `InMemoryTaskAcceptancePolicy` (stub path) — no shape submits without
a gate — and the missions route maps `TaskPolicyDenied` to 403 instead of
500. Tests pin refusal-before-mint on the backend, policy identity
passthrough, both engine policy resolution paths, and the route mapping.

**Sandbox grant denial without a foreign grant (+1, `packages/maistro-core/tests/tools/sandbox/test_server.py`).**
Every prior denial test installed a foreign grant; this one expires the
*shipped* grant shape and asserts the fail-closed `permission_denied` denial
— and that the denied operation never touched the container.

## Doc drift fixed in the same round

- `packages/maistro-server/src/maistro_server/api/auth.py` — the
  `verify_api_key` docstring claimed issuer-first resolution; the
  implemented (and documented) contract is index-first. Docstring only.
- `docs/testing/inventory-notes/2315-controls-wire-round5-verification.md` —
  cited `sentinel/delegation.py` for the `check_permission` name split;
  delegation.py documents grant_ref vs grant_id. The split is between
  `security/sentinel/policy.py` and `security/trust_boundary.py`.

## Residual (recorded, not repaired here)

`trust_boundary` enforcement remains reachable only through the sandbox MCP
tool ops, which no shipped catalog seeds (`mcp_defaults.platform_mcp_catalog`
seeds Atlassian Rovo only; the filesystem sidecar is explicitly unshipped).
The enforcement mechanism, its grant lifecycle, and now its time-based
denial are tested at the module level; wiring the sandbox sidecar into a
shipped catalog is a product decision beyond this repair round's scope.
The reachability-ledger treatment of `maistro.security.trust_boundary`
(import-edge) is unchanged by this round.
