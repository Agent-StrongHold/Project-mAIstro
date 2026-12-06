---
id: ADR-113026-c5ef
title: "maistro-server's OIDC session-cookie surface carries the header-based CSRF defense"
repo: maistro-engine
kind: adr
status: Implemented
created: 2026-11-30
accepted: 2026-11-30
implemented: 2026-11-30
substrate:
  - maistro-engine#ADR-077
implements:
  - maistro-engine#ADR-077
related:
  - maistro-engine#ADR-070426-e9da
  - maistro-engine#ADR-068
supersedes: []
superseded-by: []
blocks: []
blocked-by: []
contracts:
  - boundary
  - behavioral
tests:
  - packages/maistro-server/tests/api/test_cookie_csrf_2315.py
  - packages/maistro-server/tests/api/test_auth_selector_2315.py
ac-modules:
  AC-1: maistro_server.api.auth
  AC-2: maistro_server.api.auth
  AC-3: maistro_server.api.auth
  AC-4: maistro_server.api.auth
  AC-5: maistro_server.api.auth
  AC-6: maistro_server.api.auth
layer: Governance
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Accepted
    date: 2026-11-30
    reason: "#2315 adopted an OIDC cookie surface on maistro-server; ADR-077 defers OIDC to a separate ADR and mandates CSRF on session-authenticated mutations, so the adoption cannot land without this record and its gate."
  - status: Implemented
    date: 2026-11-30
    reason: "The gate ships in the same change that documents it: verify_api_key enforces the header on cookie-riding mutations, with executed refusal and passthrough probes."
---

# ADR-113026-c5ef: maistro-server's OIDC session-cookie surface carries the header-based CSRF defense

## Context

ADR-077 fixes the web-edge session contract: sessions are opaque and
server-side, CSRF tokens are mandatory on state-changing session-authenticated
routes, and — in its own words — "Federated / external IdP login flows (OIDC,
SSO)" are out of scope, "a separate ADR if adopted".

#2315 adopted the deferred thing: `maistro-server` gained a live OIDC backend
selector (`build_auth_providers`) whose optional HttpOnly session-cookie
wrapper (`auth_session_cookie`) serves BFF deployments. The cookie rides on
every request a browser aims at the server, including ones a foreign page
scripted. An executed probe demonstrated the gap concretely: a `POST`
carrying only `Cookie: maistro_session=<jwt>` and `Origin:
https://evil.example` authenticated as the cookie's principal (an admin) and
executed — no origin check, no CSRF check, on any REST route. Only the
WebSocket handshake checked origins.

That adoption also made one premise of ADR-070426-e9da stale: its Neutral
consequence reads "No change to `maistro-server`, which has no cookie-based
auth surface and therefore no CSRF attack surface to defend", and its
non-goals call the server "bearer-only and out of scope". True at its
writing; no longer true now. This ADR is the "separate ADR" ADR-077 demands,
and it records the amendment of that premise rather than silently editing a
document whose own decision (for hive-conductor) stands unchanged.

## Decision

maistro-server's session-cookie surface ports ADR-070426-e9da's chosen
defense-in-depth variant: **on a state-changing method (`POST`/`PUT`/
`PATCH`/`DELETE`), a request whose only credential is the session cookie must
carry the `X-Maistro-Request` header.** Absent header → `403`, before any
authority resolution runs (ADR-077: "The CSRF check is independent of the
authority resolution and runs before it").

The gate lives in `verify_api_key` (`maistro_server/api/auth.py::_check_cookie_csrf`) —
the one dependency every REST route authenticates through — so a route cannot
forget it. It fires only on the attackable shape:

- `auth_session_cookie` is configured (a bearer-only deployment has no
  ambient credential, hence no gate — the gate is invisible to deployments
  that did not opt into the session surface);
- the request carries that cookie;
- no bearer credential was presented. The gate asks the parsed `HTTPBearer`
  scheme whether it saw a bearer, not whether an `Authorization` header
  happens to exist: `Authorization: Basic …` names a credential this server
  does not read, so the cookie is still the effective credential and the
  request stays gated (AC-6, and e9da's reason for rejecting blanket
  enforcement);
- the method mutates (safe methods carry nothing to forge);
- `X-Maistro-Request` is absent.

Why a static custom header and not a token: same reasoning as ADR-070426-e9da —
a cross-origin form or `fetch` cannot attach a custom header without
surviving the server's CORS preflight, and the preflight fails for origins
outside `cors_origins`. Presence is the same-origin proof; there is no secret
to mint, rotate, or synchronize. `X-Maistro-Request` is added to the CORS
`allow_headers` list so a *trusted* cross-origin client can preflight it —
untrusted origins still fail the allow-origins check, so this grants nobody a
bypass.

Where this differs from ADR-077's letter, deliberately: ADR-077's opaque
`hive_session` store remains the hive-conductor web edge's session model, and
its double-submit/synchroniser-token language stays satisfied there. The
maistro-server BFF cookie wraps an issuer-signed OIDC JWT rather than a
server-side session record — that is the federation flow ADR-077 explicitly
carved out — and the CSRF property is enforced by the header gate above
instead of a per-session token. The dynamic-authority concern that makes
ADR-077 reject self-contained tokens does not arise here: the cookie carries
no authority claims of this system's own; every request's authority is
resolved through the canonical `Principal` from the issuer's validated
claims, and this ADR adds no second authorization path.

## Alternatives considered

**Origin/Referer allowlist on mutating requests.** Rejected as the sole
defense: browsers set `Origin` truthfully, but the check degrades on
proxies that strip it, and e9da already rejected the analogous
browser-compliance-only posture (SameSite alone) for the same reason —
an application-level gate that does not depend on which headers a proxy
forwards is stronger. (The WebSocket handshake keeps its origin check; WS
cannot carry custom headers.)

**Double-submit cookie.** Rejected for the same reason e9da rejected it:
a second cookie plus SPA echo wiring for the same guarantee.

**Per-route Depends() token checks.** Rejected: per-route opt-in is
exactly the "a route can forget it" shape. The gate sits in the shared
auth dependency, ahead of every provider.

**Do nothing; document the risk.** Rejected: the executed probe showed
admin-level state-changing reachability from a foreign page. This is the
gap ADR-077 exists to close.

## Consequences

- A BFF SPA (or any cookie-authenticated client) must attach
  `X-Maistro-Request` to every mutating call — one line in the shared
  fetch/axios wrapper, the same cost e9da priced for hive-conductor.
- Bearer callers (the `maistro` CLI, service integrations, CI webhooks) are
  unaffected: their credentials arrive in `Authorization`/signatures, and
  the gate never fires for them.
- A client that sends both a bearer and the ambient cookie is answered by the
  bearer alone. A BFF client that keeps a stale token beside a live session
  now gets `401` instead of the session's identity — the stricter reading of
  "the credential you presented is the credential we judged", and the reason
  the cookie surface exists is that such clients should not hold a bearer at
  all.
- The auth-disabled sentinel (dev principal) is unchanged; deployments with
  `auth_session_cookie` unset see no behavioral difference anywhere.
- ADR-070426-e9da's "no cookie-based auth surface" premise about
  maistro-server is amended by this record: the surface now exists, and it
  carries e9da's own chosen defense. e9da's hive-conductor decision is
  untouched.

## Verification

- `packages/maistro-server/tests/api/test_cookie_csrf_2315.py` — the
  executed-probe shape (cookie-only POST, hostile Origin) refused 403
  through the real `verify_api_key` dependency *and* through a mounted ASGI
  app; header-carrying, safe-method, bearer-caller, and bearer-only-deploy
  passthrough; the refusal fires before provider resolution.
- `packages/maistro-server/tests/api/test_auth_selector_2315.py` — the
  cookie-selection matrix keeps passing with the gate in place (safe-method
  direct calls are ungated), and AC-6's precedence is pinned there: a live
  session cookie beside a valid bearer answers the bearer's identity,
  beside a rejected bearer answers no identity, and a caller that names no
  bearer still authenticates through the cookie (the BFF surface is not
  disabled by the fix).
- Same-change fixture rule (e9da's prerequisite, applied to itself): every
  cookie-riding mutating test in the server suite carries the header; no
  follow-up is deferred.

## Acceptance criteria

- [x] **AC-1** A mutating request whose only credential is the session
      cookie is refused with `403` naming `X-Maistro-Request`, before any
      auth provider runs — at the `verify_api_key` dependency itself and
      through a mounted ASGI app.
- [x] **AC-2** The same cookie-riding mutation carrying
      `X-Maistro-Request` authenticates as the cookie's principal through
      the real dependency wiring.
- [x] **AC-3** The gate is invisible outside the attackable shape: safe
      methods pass, callers presenting their own bearer credential are
      never gated, and a deployment with no configured cookie has no gate.
- [x] **AC-4** The production selector is configuration-driven: no OIDC
      configuration selects no backend, JWT configuration selects the JWT
      backend, a configured cookie name wraps it for BFF deployments, no
      `Settings` shape ever selects the demo cookie backend, and
      `auth_enabled` covers every production backend.
- [x] **AC-5** Issuer-vouched identities map onto the canonical
      `Principal` and fail closed: index keys still resolve beside a live
      issuer, issuer-rejected credentials answer `401` or no identity, and
      a configured issuer means auth is on — the auth-disabled sentinel
      never yields the dev principal.
- [x] **AC-6** A presented bearer is the only credential judged for that
      request: the ambient session cookie backend is not consulted, so
      neither a valid bearer belonging to someone else nor a forged one
      resolves to the cookie's principal (the executed probe answers `401`,
      through `verify_api_key` and through a mounted ASGI app), the CSRF
      gate stands down only for a *parsed* bearer, and a caller presenting
      no bearer still authenticates through the cookie.

## Amendment (2026-12-02): a presented bearer is judged on its own (#2315 review round)

The gate's premise — "a caller presenting its own credential is not riding
the cookie" — is only true if resolution honors it. It did not at first:
`build_auth_providers` returns `[CookieAuthProvider, JWTAuthProvider]`, and
`CookieAuthProvider.authenticate` ignores its `authorization` argument (it
must: the point of the BFF surface is that the browser holds a token
JavaScript cannot read). A request presenting a bearer therefore reached the
cookie backend first and got the cookie's identity, whatever the bearer said —
including when the bearer was garbage. Any throwaway `Authorization` header
also stepped the CSRF gate down, so the shadowing and the gate bypass were
one shape.

The decision is that a request has exactly one presented credential, and the
ambient cookie counts as presented only when the caller named no bearer. A
bearer is classified by the key index and then by the issuer; if both refuse
it, the request fails. `CookieAuthProvider` is not consulted, so an
issuer-rejected credential cannot come back as somebody else's admin identity,
and the gate's stand-down now describes what resolution actually does.

