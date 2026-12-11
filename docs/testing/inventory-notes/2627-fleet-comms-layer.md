---
inventory-delta:
  packages/maistro-core/tests: +67
---
# 2627-fleet-comms-layer

The fleet communication layer (SPEC-286, fleet-comms issue #2627) adds 67
maistro-core node IDs, all under `tests/fleet_comms/`, with no removals — a
pure addition.

Seven files cover the layer's contracts, one per acceptance criterion:

- `test_escalation.py` (10) — the escalation contract: which lane conditions
  page the owner vs self-heal, the bounded self-heal budget, and the
  one-poll-cycle page delivery guarantee. Parametrized over the immediate-page
  conditions (`needs-deep-review`, `blocked`), so the rule table itself is
  pinned case by case.
- `test_attention.py` (8) — the noise policy: 57 identical emissions collapse
  into one `occurrences == 57` entry (the live fleet's "surface overlap"
  incident, pinned as a regression), per-lane and total caps with a visible
  suppressed count, dedupe-window expiry, and malformed-stamp rejection.
- `test_decision_relay.py` (19) — the decision relay protocol: scope → verdict
  classification parametrized over every documented scope (10 cases), relay provenance
  completeness, `RelayProhibited` for owner-must-post scopes, idempotent
  relays, and the tamper, anonymous-relay, and unknown-ruling rejections.
- `test_handoffs.py` (8) — the agent-to-agent contract: handoff
  publish/consume with per-lane privacy, dependency declaration plus producer
  announcement reaching `ready_for` with no human in the loop, one
  announcement unblocking all waiters, cert-evidence publication, and the
  digest activity cursor.
- `test_digest.py` (8) — the single daily digest: same-day builds return the
  same object without re-draining, sections carry the day's delta across a
  cursor, owner-must-post rulings and outbound relays surface, and the
  suppressed-attention count is visible in the render.
- `test_cli.py` (11) — the production entry point (`python -m
  maistro.fleet_comms`): a full-envelope end-to-end covering every channel,
  plus each degenerate path (unknown op, unknown condition, bad day,
  non-object envelope, missing fields, prohibited relay, invalid JSON) exiting
  2.
- `test_public_surface.py` (3) — export resolution, error family, and the
  facade's surface completeness.

Two of the guarantees are mutation-checked: breaking `poll()`'s drain fails
`test_one_poll_cycle_delivers_every_pending_page`, and demoting
`needs-deep-review` to self-heal fails three escalation tests.
