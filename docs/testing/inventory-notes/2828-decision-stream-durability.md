---
inventory-delta:
  packages/maistro-core/tests: +8
---
# 2828 decision stream made durable across processes (+8)

<!-- Say what moved and why, not just how much. The count alone hides
     compensating changes; that is the case these notes exist for. -->

This round closes the two acceptance gaps the prior repair round proved with
real production probes (`REPAIR-2828-NOTES.md`, prior round at 90d8a1d2ab):
the decision stream was process-local memory, so two independently composed
roots (and two real CLI processes) could record contradicting outcomes for
the identical ask, and the batch driver discarded the corrective result a
lane fetched for its next turn.

- `packages/maistro-core/tests/fleet_comms/test_decision_stream.py` (+5): a
  durable store behind the same decide/get/audit protocol
  (`SqliteDecisionStreamStore`, SQLite file, `BEGIN IMMEDIATE` +
  `UNIQUE(kind, subject, revision)`); the registry takes an optional `store`
  and defaults to the extracted `MemoryDecisionStreamStore` (semantics
  unchanged, pinned by a test). Two roots over one store file share one
  outcome — the second decision echoes the first's record and decision id
  (AC-1 across roots); a restarted registry replays the audit trail and
  answers consults from the same rows (AC-4); a revision change recorded by
  one root stamps and ends the approval recorded by another, visible on
  re-read with the shared audit event (AC-3 across roots); a mid-transaction
  failure rolls back cleanly — no partial record, no partial audit event —
  and the store still decides afterwards (degenerate path); and the
  no-store default keeps the pre-existing process-local semantics.
- `packages/maistro-core/tests/fleet_comms/test_cli.py` (+3): the batch
  driver now appends the decision-stream op echoes under `## Decision
  stream` — previously `run_envelope` discarded every handler echo, so the
  real CLI's output was byte-identical with and without the
  `corrective_result` op and the composed correction never reached the
  caller (AC-2 at the reachable boundary). One test pins the corrective
  delivery, one pins that envelopes without stream ops render exactly the
  digest (shape unchanged), and one runs two real `python -m
  maistro.fleet_comms --decision-store` subprocesses against one SQLite
  file: the second process's contradicting decision comes back
  already-decided with the first outcome echoed, and the rejection reason
  reaches the second process verbatim (AC-1 + AC-2 at real process
  boundaries). Markers: the touched suites keep their pre-existing module
  markers (`test_decision_stream.py` behavioral, `test_cli.py` boundary);
  the tests trace issue #2828 criteria, not SPEC-286 ACs, so no `ac` ids
  are claimed.

Other suite counts are unchanged. `DecisionStreamRegistry`'s public API,
the `FleetComms` facade, and the digest shape for envelopes without
decision-stream ops are unchanged.

## Verification limits (this round)

Still unverified, unchanged from the prior round's honest mapping:

- AC-5: keyboard/screen-reader deciding from a worksurface remains unproven
  — no frontend surface composes this stream, and no owner walkthrough
  exists.
- AC-6: the Workspace Attention routes (`packages/hive-conductor/backend/
  routes/attention.py`) still project `services.attention`, not
  `FleetComms`; "no second inbox" is proven only at the FleetComms layer
  (decision events land on the ledger the asks surface on), not as an
  integration with the #1049 Workspace inbox.
- The durable store makes the stream shared across processes that opt in
  (`--decision-store` / an injected store); the module-level global registry
  stays process-local by design. No Workspace/HITL route reads the store
  yet.
