---
inventory-delta:
  packages/maistro-core/tests: +71
---
# Inventory note — #2705 canonical asynchronous interaction contract

Seventy-one node IDs added to `packages/maistro-core/tests`, all in one new
file, `tests/graph/durable_runs/test_interaction_contract.py`; no test
removed or renamed. The production surface is a new module,
`src/maistro/graph/durable_runs/interaction.py` (the typed interaction
contract over canonical durable HITL pauses), exported through
`durable_runs/__init__.py`; no existing test moved.

Coverage by issue acceptance criterion (#2705):

- **Internal/external humans + callback seams** — derivation for all five
  canonical human pause reasons, external-human recipients with explicitly
  declared assurance (never defaulted), agent-callback derivation from the
  remote-delegation pause, and a registered system-callback seam bound
  through `register_callback_reason` with its refusal rules (canonical
  shadowing, human kinds, unclassified reasons, poll pauses, duplicates,
  settlement-gated schemas).
- **Existing human node kinds round-trip** — the four plain kinds run
  through the real durable executor (pause → typed request → typed
  resolution → canonical settlement → resume → typed node output); the
  fence decision kind proves the plain answer path cannot settle it and
  the canonical `redirect_fence` verb does.
- **Invalid schemas rejected** — construction-level refusals (naive
  deadlines, kind/audience mismatches, runtime-owned payload keys, blank
  identifiers), resolution-level refusals (missing keys, unknown verdicts,
  non-mapping payloads), and derivation-level refusals (unclassified
  reasons, machine-wait pauses, consumed pauses, cross-Workspace
  recipients, naive durable deadlines).
- **No second lifecycle or store authority** — byte-identical records from
  settling through the contract vs. the canonical store on both the
  in-memory and SQLite backends, plus a structural check that the contract
  module exports no store or status vocabulary and its kinds/audiences are
  disjoint from `RunStatus`.
- **Branch independence and timeout/cancel** — a real two-branch fan-out
  answered one branch at a time until the Run queued and completed;
  canonical timeout via `expire_hitl_pauses` with the late resolution
  refused; cancel with the late resolution refused; and the deterministic
  deadline race where cancel at the deadline settles as a timeout. Both
  halves are then re-proven restart-safe on the SQLite durable backend with a
  fresh store instance over the same file: both branch interactions re-derive
  with deadlines equal to their persisted pause entries, one settles after the
  restart while the sibling stays live and the resumed run completes, and the
  canonical expiry tick settles the re-derived interaction and refuses any
  later read of it.
