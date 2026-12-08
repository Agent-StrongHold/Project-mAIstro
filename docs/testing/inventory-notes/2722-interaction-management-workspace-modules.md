---
inventory-delta:
  packages/hive-conductor/backend/tests: +23
  packages/maistro-core/tests: +9
---

# 2722 — interaction management through Workspace modules and Attention

Issue #2722 (epic #2703 A9): expose pending/answered interaction management
through the Workspace module registry and the Attention projection, over the
canonical durable-HITL pause state.

## packages/maistro-core/tests: +9

`tests/graph/durable_runs/test_hitl_reassign.py` — nine node IDs for the new
canonical `reassign_hitl` seam:

- reviewer rebinding recorded in pause metadata (binding, epoch, prior
  reviewer, decided by/at), across the in-memory and SQLite backends
  (parametrized ×2), with pause, deadline, frontier, and lifecycle untouched;
- a second reassignment bumps the epoch and records the new previous binding,
  so anything minted under the old binding generation is stale by
  construction;
- an unbound pause records no prior reviewer;
- refusals: blank reviewer, unchanged reviewer ("reassigns nothing"), elapsed
  deadline (`HitlDeadlineElapsed`), explicit non-human pause kind, and a Run
  outside the authorized Workspace (`KeyError` from the store boundary);
- the spine-backed `CanonicalDurableRunStore` rebinds a real
  `human.ask_question` pause (admitted through `run_durable_graph`), the
  canonical pending predicate still names the node afterwards, and a foreign
  Workspace authorization is refused before any write.

## packages/hive-conductor/backend/tests: +19

`tests/test_interactions.py` (13) — the project-scoped interaction projection,
the idempotent reminder evidence, and stale-binding revocation, driven over
HTTP against the app's own durable store with both store accessors bound to
one store (the shared-state property):

- pending interactions are project-scoped and derived from the canonical
  walk; delivery honestly reports `not_stated` when no canonical pause
  metadata states it;
- delivery status and reviewer binding are derived from pause metadata only;
- reminders are idempotent inside the dedupe window (same generation,
  collapsed occurrences) and genuinely new outside it;
- reminders refuse settled/foreign targets by re-reading canonical state
  (404, no existence oracle);
- reminders refuse a Run living in another Workspace even for a member of
  the path Workspace (404, no evidence row written under either Workspace's
  key; the owning Workspace's door still reminds — repair regression for the
  cross-Workspace fail-open found in verification);
- an audit-kept malformed verdict submission (200, pause persists) is
  projected exactly once as pending — never also as answered with inflated
  counts — and only a consuming verdict moves it to answered (repair
  regression for the duplicate projection found in verification);
- reassignment revokes the stale reviewer in the same durable write (previous
  reviewer refused at the answer door, new reviewer admitted and settling);
- reassignment requires management authority (`hitl.cancel`), refuses blank
  reviewers, and refuses settled pauses (409);
- an external response moves Attention and the projection without a duplicate
  store: deleting the durable record removes the answered interaction from
  the projection, and the only persisted slice state is reminder evidence;
- anonymous and non-member callers are refused;
- the selector-less list walk discloses exactly the Project set
  `authorize_project` admits — a Project whose membership explicitly denies
  `hitl.inspect` is withheld even though Workspace membership alone permits
  inspection elsewhere (repair regression for the selector-omission
  disclosure bypass found in PR review);
- the reminder door authorizes the pause's canonical Project before writing
  evidence when the selector is omitted (a denied member writes no row), and
  a selector naming a different Project is refused as a 404 with no evidence
  row, so reminders can never be misattributed (repair regressions for the
  reminder authorization gaps found in PR review).

`tests/test_attention_projection.py` (27, +1) — Attention is a read-time
projection over canonical sources; the added node proves a frozen `delivery`
block (durable state freezes nested mappings, and the pending walk
shallow-copies them) is still disclosed with its delivery status and as a
plain JSON dict — repair regression for the Attention projection silently
dropping frozen delivery metadata found in PR review.

`tests/test_interactions_module_contract.py` (9) — the `core.interactions`
first-party module contract: registered and project-scoped only (no Home
region host, so no new primary subsystem tab); all four governed actions
resolve to canonical seams with re-authorization; every seam path is served
by the live routers (walked through the include-prefix wrapper); the SPA lib
rides the shared doors only (no localStorage/indexedDB/private authority) and
App.tsx gains no `/interactions` route; anonymous, foreign-Workspace, and
foreign-interaction calls fail closed.
