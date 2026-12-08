---
inventory-delta:
  packages/maistro-core/tests: +5
  packages/maistro-server/tests: +2
---
# auto-2719 — #2719 gate repair: store error paths and the CORS boundary

Repair round on top of `2719-external-interaction-gateway.md` (+36 core, +29
server). Adds 5 core and 2 server cases; nothing existing is removed, renamed or
re-parametrized, so each suite moves by exactly its new-case count.

## `packages/maistro-core/tests` +5 — `tests/interactions/test_gateway_2719.py`

Five store cases the original file did not have:

- `test_get_by_id_not_found` — `get_by_id` raises `InteractionInviteNotFound`
- `test_revoke_not_found` — same for `revoke`
- `test_record_use_not_found` — same for `record_use`
- `test_mark_settled_not_found` — same for `mark_settled`
- `test_duplicate_token_rejected` — `create` refuses a token collision with
  `InteractionInviteStoreError`, so a duplicated mint cannot silently overwrite
  the invite that owns the token and hand its access to a second identity

These are the negative half of AC-2 at the storage layer. They are also what the
`Coverage gate (publish-set floor + diff coverage)` job was red for: measured at
`c17ee8d2e8` with CI's own recipe, the changed lines of `maistro/interactions/store.py`
covered **71.4% of 14 branch arcs** against an 80% floor — the four
`if invite is None: raise` guards had every caller-side test on the truthy side
only. The same measurement with these five cases runs is 100% lines / 100% arcs
on that file, and the gate passes.

## `packages/maistro-server/tests` +2 — `tests/api/test_interactions_gateway_2719.py`

`TestCorsBoundary`, against the production app rather than the bare router the
rest of the file mounts:

- `test_external_headers_are_on_the_cors_allow_list` — `X-External-Identity` and
  `X-External-Request` are in `CORSMiddleware.allow_headers`
- `test_a_browsers_settle_preflight_is_answered` — a real `OPTIONS` preflight
  through the real middleware stack returns 200 with both headers in
  `Access-Control-Allow-Headers`

Both fail against `c17ee8d2e8` (verified by deleting the two allow-list entries:
`2 failed`) and pass with them. This is the review finding on PR #2734 that the
surface was mounted, green, and unreachable from the browser it exists for: the
`settle` route refuses without `X-External-Request`, so an un-preflightable
header means AC-1 and AC-3 hold only for non-browser clients.

## Residual (no test delta)

The startup wiring keeps the in-memory invite store. Invite/settlement state
across restart and replicas is owned by the canonical-settlement slice (#2721,
epic #2703 slice 5) and proven in #2724 (slice 7) — see the coverage table in
`docs/planning/epic-2703-slices.md`. A lost invite answers the same uniform 404 a
forgery does, so the interim behavior is fail-closed; the limitation is now
documented at the wiring site in `maistro_server/main.py`.
