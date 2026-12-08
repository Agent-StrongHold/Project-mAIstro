---
inventory-delta:
  packages/maistro-core/tests: +36
  packages/maistro-server/tests: +29
---
# 2719 — External interaction gateway: scoped non-member access

Two new test files. Neither removes, renames or re-parametrizes anything
existing, so each suite's movement is exactly its new file's node-ID count:
`+36` from `packages/maistro-core/tests/interactions/test_gateway_2719.py` and
`+29` from `packages/maistro-server/tests/api/test_interactions_gateway_2719.py`.

Both are recorded against the gated suite path, not the subdirectory the file
lives in. `check-suite-inventory.py` gates a fixed set of collection recipes and
`packages/maistro-core/tests/interactions/` is not one of them, so a count
recorded there is a number nothing will ever collect — the gate rejects it
outright rather than pretending to check it. The new files sit inside suites that
*are* recipes, so the parent path is both the gated identity and the honest one.

Tests for the external interaction gateway (issue #2719): a minimal,
interaction-specific surface for non-members. No global listing and no general
workspace authorization; the invite, the external identity, the policy and the
exact payload are all validated before reveal and before settlement.

**Core gateway tests** (`.../tests/interactions/test_gateway_2719.py`, 36):
- AC-1 — an authorized non-member sees only the assigned interaction: scoped
  resolve, workspace-scoped listing, no membership or session on the result
- AC-2 — forged, revoked, settled, exhausted and expired credentials all fail
  closed with one uniform message; a forwarded token stays bound to its own
  tenant and cannot settle another interaction; and a foreign invite id is
  byte-for-byte the same refusal as an absent one, so ids (8 hex chars,
  enumerable) stay unprobeable
- AC-4 — the gateway grants nothing beyond the interaction it names
- Settlement — payload/interaction_id binding, token-hash-only records, multi-use
  invites, exhaustion
- Token security — the documented generator is the one that runs; entropy,
  uniqueness, URL-safe encoding
- Derived expiry — a naive `expires_at` (valid JSON) is normalized instead of
  raising `TypeError` inside the comparison, and `effective_status` reports
  `EXPIRED` without rewriting the stored row

**Server API tests** (`.../tests/api/test_interactions_gateway_2719.py`, 29):
- AC-2/AC-3 — external view and settle: forged, wrong identity, expired, revoked
  and empty tokens all answer 404 with the same body
- AC-3 CSRF — `X-External-Request` is required to settle and is the parameter the
  route actually reads, so the header the schema advertises is the header the
  code enforces
- AC-3 rate limiting — a forged-token spray is throttled by the canonical
  `RateLimitMiddleware` on this router, not only in `test_rate_limit.py`
- AC-3 token leakage — the raw token appears in no response body, and the
  settlement audit record carries the digest rather than the credential
- AC-4 session fixation — no response on the surface sets a cookie, and a
  successful view grants nothing replayable
- Member half — create returns the token once, listings omit it, an expired
  invite lists as `expired`, revoke closes the token, another workspace's invite
  id answers as unknown, and a non-member can neither mint nor enumerate
- Registration shape — the member routes carry `RequireAuth` as the annotation
  rather than `Depends(RequireAuth)` (which introspects the alias into required
  `args`/`kwargs` query params and makes every call a 422), the settle route
  documents the header it enforces, and every `@router` handler is declared in
  `__all__` so a live handler cannot re-enter the `fastapi-route-handler`
  Vulture ledger as unbanked debt
- Gateway-not-configured answers 503
