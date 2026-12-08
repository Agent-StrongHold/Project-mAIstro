---
inventory-delta:
  packages/hive-conductor/backend/tests: +42
---

# 2713-interaction-invitations

**+42 `packages/hive-conductor/backend/tests`** — one new file,
`test_interaction_invitation_lifecycle.py`, covering the one-time external
interaction invitation lifecycle (#2713, epic #2703 A4). Nothing was removed or
renamed, so the delta is purely additive; `test_foundation.py` gained assertions
inside existing cases (production wiring for the new ledger family), which move
no node id.

## What the cases prove

Service layer (canonical `DurableRunStore` + the invitation ledger):

- issuance binds the *live* pause (run/node/node-run/request-version/tenant)
  and the stored rows contain no usable token — only its SHA-256 digest is the
  key;
- `request_version` tracks the paused request rather than the Run's optimistic
  record version, so an independent branch advancing does not expire a valid
  invitation while a re-paused request does;
- inspection is a pure read: five previews, then the same token still redeems,
  and a foreign or malformed token previews as `unavailable` without disclosure;
- a forwarded link (different verified identity) is refused *without* spending
  the invitation, so the real recipient can still use it;
- one token yields exactly one redemption record: eight barrier-released
  threads share one `receipt_id` and exactly one reports `replayed is False`;
- a same-recipient retry returns the original receipt and does not re-stamp the
  decision time (safe retry, not a second grant);
- expiry, explicit revocation, reissue, an answered/re-paused interaction and an
  elapsed pause deadline each refuse an outstanding invitation, and revocation is
  idempotent;
- redemption and revocation survive a real `maistro.state` restart (a spent
  token stays spent, a revoked one stays revoked).

A damaged-ledger tier proves the fail-closed reads: an unreadable or
foreign-schema invitation resolves to nothing, a spend marker that cannot be read
is never treated as "unspent", a revocation marker that cannot be read is never
treated as "not revoked" (listing reports the invitation ended), and a spend
marker that contradicts its invitation raises `InvitationReplayRefused` rather
than handing out its receipt — over HTTP that refusal is a 409 naming nothing.

Durable-ledger cases run against the shipped store shape rather than only the
in-memory test store:

- the ledger offers no unconditional write at all: neither store implementation
  nor the store protocol exposes `put`, so a spent, revoked or expired row cannot
  be edited back to life (see also the insert-only idempotence cases);
- `list_invitations` reads back through `list_all_raw` and reports
  `pending` → `redeemed`, while no stored row or key contains the token;
- a store that refuses a write raises the typed `InvitationStateConflict`
  (routes → 503) instead of reporting an issued or spent token that is not
  durable, and the same token still redeems exactly once after the writer
  recovers;
- the refusal is witnessed by the `interaction_invitations` persistence-health
  family `/health` reports (`ok` → `write-failed` → `recovered`) — verified
  non-vacuous by disabling the witness, which fails the case;
- the concurrency race is decided by real SQLite (`maistro.state` +
  `PersistedStore`), not by the test double's lock: six threads, one receipt,
  one redemption row.

HTTP layer (real `main.app`, real canonical-store seam, real sessions):

- issuing needs `dags.write` *and* live Project/HITL answer authority, and
  returns the token once with `Cache-Control: no-store` /
  `Referrer-Policy: no-referrer`;
- GET preview never consumes (three previews, then redemption), an
  unauthenticated scanner gets 401 and spends nothing, and GET is not a
  redemption verb;
- every read verb leaves the ledger byte-comparable — the whole key set and the
  canonical record's optimistic version are identical before and after, so a GET
  that wrote a spend marker, regenerated a token, or settled the pause would fail
  here rather than only showing a friendlier status;
- redemption settles nothing and grants nothing: the record is unchanged, and the
  invitee is still refused on `/v1/hitl/{run}/{node}/answer`, `/cancel` and the
  invitation listing, while the issuer's canonical answer door still resumes the
  Run in the same case;
- redemption requires the session's verified federated identity link — an email
  or a password-only session is refused;
- a forwarded link gets 403 over HTTP and the invitation remains redeemable by
  its real recipient;
- an invitation id is not a bearer credential: an authenticated principal
  without answer authority is refused list/revoke/reissue, and the refusal
  leaves the ledger untouched (no new token minted);
- revoke/reissue/listing over HTTP, plus a retried redemption returning the same
  receipt;
- no route accepts the invitation token as a URL path parameter, and the whole
  interaction-invitation route surface is pinned to four identities, so a new
  token-bearing URL fails rather than goes unreviewed; the invitee door itself
  mounts under the reviewed `/v1/auth` identity surface
  (`/v1/auth/interaction-access/{preview,redeem}`) rather than minting a new
  top-level `/v1/{segment}` prefix, because a brand-new authenticated-only
  prefix needs a route-permission exemption whose grant must land before the
  prefix ships (#53 AC-P2) and invitees hold no platform permission by design.
- the audit trail names the `invitation_id` only: neither the token nor its
  SHA-256 digest appears in any `interaction_invitation_*` audit entry.

## Negative-path sanity

Checked non-vacuous against the regressions each names:

- the concurrency cases fail against a check-then-write redemption (all racers
  land a marker / differing receipt ids);
- the forwarded-link cases fail against a redemption that spends before
  comparing the recipient binding;
- route refusals stay distinct: an unwired canonical spine is 503 on preview,
  redeem and issue alike; a band-violating ttl or an unknown request field is 422;
  an unknown invitation id is 404; an interaction that has moved on is 409 on
  reissue, whose `ttl_seconds` is validated *before* the predecessor is revoked;
- an invitation bound to an ambiguous pause (two PAUSED NodeRuns for one node) is
  refused rather than resolved by row ordering;
- `identities_for_user` (the reverse of the canonical OIDC resolver) skips
  non-dict, wrong-shape, non-string and invalid-provider links instead of
  raising, so a damaged link yields no verified identity and every redemption
  fails closed;
- the health-witness case fails when the durable write leaves the
  `persistence_health.writing` seam (`ok` where `write-failed` is required);
- the foundation wiring cases fail when `configure_invitations(...)` is absent
  from `_init_state` (verified by patching it out) and the ledger would otherwise
  report durability it does not have after a failed initialization.
