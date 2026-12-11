---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
---

# 2713-expired-listing-status

**+1 `packages/hive-conductor/backend/tests`** — one new case in the existing
`test_interaction_invitation_lifecycle.py`
(`test_listing_reports_ttl_expiry_as_expired_not_revoked`); nothing removed or
renamed. It pins the listing-status repair for #2713 raised by the Codex P2
review: `_dead()` is true for TTL expiry as well as revocation, so deriving the
listing status from it alone reported every expired invitation as `revoked`
and left the `expired` status unreachable. `_view` now evaluates expiration
before the revocation marker, so ordinary TTL expiry reads as `expired` and
only an explicit (or unreadable, fail-closed) revocation reads as `revoked`.
The new case fails against the pre-repair ordering, which answers `revoked`.

Display-only: no route or service branches on the `expired` status; redemption
already refuses expired invitations independently of the listing.
