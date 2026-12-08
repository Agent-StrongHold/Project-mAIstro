---
inventory-delta:
  packages/hive-conductor/backend/tests: +25
---
# 2714 — explicit progressive account conversion for external principals (M7/B1)

Net +25 node IDs in `packages/hive-conductor/backend/tests`, against the
recorded baseline of 5149 (collected 5174 at this head). The branch's first
head (`7a8447fe`) carried +10 (the verifier's check-4 drift); this round
replaced those and added the negative coverage the acceptance criteria ask
for. Nothing was removed from any other module.

## CodeQL repair round (head 269ae62aeb + this delta)

CI's CodeQL check reported one new medium alert, `py/cookie-injection`
(code-scanning #4560) at `backend/routes/auth.py:647`: the conversion-clearing
cookie helper built its cookie *name* from the `provider` path segment, and a
regex-validation-with-fallback is not a sanitizer — the matched slug still
reaches `Set-Cookie` when a syntactically valid but unconfigured provider is
requested. The fix canonicalizes the provider against the configured-provider
allowlist (the same server-held set the auth middleware already admits by), so
the only values that can reach a cookie name or an audit target are configured
keys or the literal `"unknown"`. Configured keys are lowercase URL-safe slugs
by the settings validator, so names stay well-formed; behavior for configured
providers is unchanged.

`tests/test_oauth_product_wiring.py` — +1:
`test_refusal_cookie_names_never_echo_an_unconfigured_provider_slug`. It logs a
real principal in, calls `/oauth/attacker-slug/start` (valid slug, not
configured — reachable only authenticated, since the middleware refuses it
anonymously), and asserts the refusal's Set-Cookie carries no per-slug name —
only the shared `unknown`-suffixed clears — and that the audit record's target
and `detail.provider` are `"unknown"`. Fail-before record: against the pre-fix
normalizer the same test fails on the first cookie-name assertion (the refusal
emitted `__Host-hive_oauth_state_attacker-slug`), reproducing alert #4560.

Unit suites that call the route handlers with hand-built settings stubs needed
the same reality: `test_entra_auth_mode_wiring.py` (3 stubs) and
`test_oauth_account_linking.py` (3 stubs) patched `get_settings` with a
`SimpleNamespace(human_auth_mode=...)` that carried no `oauth_providers`; the
canonicalizer now reads it, so those stubs carry the configured-provider map.
No node counts moved there.

## What moved

`tests/test_external_principal_conversion.py` — rewritten, 10 → 22 nodes.
Every test drives the real `/oauth/{provider}/callback` with an RS256-signed
`id_token` through the fake identity provider shared with
`test_oauth_product_wiring.py`; there is no longer a code path to the
conversion with an identity the server did not verify. The 10 tests it
replaces mocked `convert_external_principal` or asserted on a client-asserted
subject, which is the defect below.

- `TestConversionTicketIsOfferedOnlyForAVerifiedUnlinkedIdentity` (4): the
  unlinked callback offers only an opaque ticket (body + `__Host-` HttpOnly
  cookie, no subject); closed registration offers nothing and leaves no
  pending identity; the ticket expires with the login window (hand-set clock);
  the pending store is bounded, single-use, provider-bound and rejects
  malformed handles.
- `TestConversionRequiresTheServerVerifiedTicket` (4): end-to-end conversion
  (one `role="user"` account, no permissions, one identity link, one isolated
  personal default Workspace through `default_workspace.resolve_default_workspace`,
  one canonical session, reconstructible audit without token material); the
  **pre-hijack regression** (`test_client_asserted_subject_cannot_create_or_pre_link_an_account`);
  browser binding (stolen body handle, mismatched cookie, other-provider
  cookie); single use.
- `TestConversionAdmissionIsTheRegistrationPolicy` (2): the durable policy is
  re-evaluated when the ticket is presented (open → closed refuses, ticket
  spent); an invitation admits once after the policy tightened and is spent
  exactly once.
- `TestConversionIsUniqueAndDeterministicUnderRaces` (5): a taken (case-variant)
  username is a refusal, not a suffixed second account; three concurrent
  presentations of two live tickets for one principal make exactly one account
  and one Workspace; a second device's live ticket resolves to the same
  account; losing the link race adopts the winner's account and rolls the
  loser's back; losing it to an inactive account refuses.
- `TestConversionLeavesNoPartialStateAndNothingGatesOnAdoption` (4): Workspace
  failure rolls back account and link; `unlink` never removes a link another
  account won; opting out (never presenting the ticket) leaves users,
  sessions, claims, links and audit untouched and the next login is offered
  again; the converted account inherits no membership, role or permission.
- `TestConversionBoundary` (3): anonymous attempts are throttled before any
  ticket work without logging the handle; an unconfigured provider is refused
  by the middleware; an unexpected service failure is a sanitized 500.

`tests/test_oauth_product_wiring.py` — +2 parametrized cases in
`test_only_exact_configured_oauth_get_routes_are_public` (`GET` and `PUT` on
`/convert` stay behind the session), and `_assert_no_new_session` is back to
the exact sanitized body it had before the branch (no subject, no ticket).

## Fail-before record

At `7a8447fe`, a scratch test (kept out of the tree) posted
`{"subject": "victim-subject", "display_name": "Mallory"}` to the public
`POST /v1/auth/oauth/test/convert` with no OAuth at all: it received `200`
with a `hive_session`, the identity link `("test", "victim-subject")` was
written to the attacker's new account, and a genuine signed login by the
victim then answered `303 /oauth/complete` with a session for the same
account (`whoami` identical for both clients). The same script against this
head is refused at validation (`422`, no ticket) and creates nothing.
