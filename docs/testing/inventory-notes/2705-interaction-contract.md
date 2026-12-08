---
inventory-delta:
  packages/maistro-core/tests: +86
---
# Inventory note — #2705 canonical asynchronous interaction contract

Eighty-two node IDs added to `packages/maistro-core/tests`, all in one new
file, `tests/graph/durable_runs/test_interaction_contract.py`; no test
removed or renamed. The production surface is the new module
`src/maistro/graph/durable_runs/interaction.py` (the typed interaction
contract over canonical durable HITL pauses), exported through
`durable_runs/__init__.py`, plus the pause-classification seam it depends on in
`src/maistro/graph/nodes/base.py` (`register_pause_reason`, and the two derived
reason views becoming live reads of the tables). No existing test moved.

Coverage by issue acceptance criterion (#2705):

- **Internal/external humans + callback seams** — derivation for all five
  canonical human pause reasons, external-human recipients with explicitly
  declared assurance (never defaulted), agent-callback derivation from the
  remote-delegation pause, and a registered system-callback seam bound
  through `register_callback_reason` with its refusal rules (canonical
  shadowing, human kinds, unclassified reasons, poll pauses, duplicates,
  settlement-gated schemas, rebinding a kind that already has a reason).
  The seam is also *executed*, not only derived:
  `test_extension_callback_seam_round_trips_through_the_real_executor`
  classifies a reason, binds it, pauses a real node through
  `run_durable_graph`, checks the durable record says `hitl` and the Run
  parked PAUSED, then settles through the contract and resumes to
  `COMPLETED`; two companions prove an unclassified reason and a
  system-owned-but-answer-gated one park `WAITING` and are refused, and that a
  node cannot relabel its own pause from carried metadata
  (`test_the_runtime_owns_the_pause_classification`).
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
  recipients, naive durable deadlines). A declared payload is frozen in depth
  (`test_a_declared_payload_is_frozen_in_depth`): reads keep the plain JSON
  meaning and equality, writes refuse at every nesting level, and the copy is
  independent of the mapping it was built from.
- **No second lifecycle or store authority** — byte-identical records from
  settling through the contract vs. the canonical store on both the
  in-memory and SQLite backends, plus a structural check that the contract
  module exports no store or status vocabulary and its kinds/audiences are
  disjoint from `RunStatus`. That structural check now reads the *shipped*
  surface: it parses the module for every public name it declares and requires
  `__all__` and the package re-export to agree, and it requires the only
  `store.<verb>` the module touches to be `submit_hitl_answer`. The bypass it
  guards is also tested positively: a governed capability approval produced by
  the real `invoke_capability_effect` adapter refuses the plain answer path and
  leaves the pause live, so the shipped resolve-then-answer ordering (#55,
  #1192) cannot be stepped around through the contract.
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

## Repair note (determinism, same SHA lineage)

`test_settlement_gated_fence_resolution_routes_to_canonical_verbs` built its
fixture against the module's fixed `_T0`/`_DEADLINE` instants but left its two
store writes (`submit_hitl_answer`, `redirect_fence`) on the wall-clock
default, so every run past `_DEADLINE` raised `HitlDeadlineElapsed`. Both
writes now stamp `at=_T0` (the parity test's idiom), pinning the settlement
clock to the fixture. Test count unchanged (still +82; suite-inventory green).

## Repair note (diff-coverage gate, +4 tests)

The hosted coverage gate failed not on the 87% publish-set floor but on the
per-file diff gate: `graph/nodes/base.py` measured 83.9% of its 31 changed
lines (floor 90), with `_ClassifiedPauseReasons.__len__`/`__repr__` and three
`register_pause_reason` guards (blank reason, unknown owner, unnamed waker)
uncovered. Four tests pin those behaviors in the contract file:

- `test_register_pause_reason_refuses_a_blank_reason` — blank refuses and the
classification tables stay untouched;
- `test_register_pause_reason_refuses_an_unknown_owner` — the owner vocabulary
is closed (human/system), refusal writes nothing;
- `test_register_pause_reason_refuses_an_unnamed_waker` — a classification must
name its resume condition, refusal writes nothing;
- `test_classification_views_are_live_reads_of_the_table` — after registering a
human-owned reason, `len(HUMAN_PAUSE_REASONS)` equals the table's human-owned
count, the new reason appears in `in` and in `repr`, and the canonical human
reasons stay listed — the live-read promise behind the derived views, proved
for the two readers the registration seam had not exercised.

Delta moves +82 → +86; suite-inventory green. After the addition the diff gate
passes locally at the candidate (`check-diff-coverage.py` against the develop
base: "ok: every measured file this change touches is at or above 90% lines /
80% branch arcs"), and the publish-set floor re-measures at 92.95% (unit legs
only — a lower bound on the gate's unit+archive combine).
