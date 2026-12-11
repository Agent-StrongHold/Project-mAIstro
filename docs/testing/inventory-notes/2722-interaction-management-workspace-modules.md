---
inventory-delta:
  packages/hive-conductor/backend/tests: +37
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

`tests/test_interactions.py` (26) — the project-scoped interaction projection,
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

`tests/test_interactions.py` (+14, this round) — the refusal and degradation
faces the diff-coverage gate named at candidate `5febd78`, each driven
through its production door rather than by calling private helpers where a
route exists:

- both doors demand the coarse `dags.write` permission before any data is
  touched (403 for a signed-in, non-elevated principal);
- membership revoked between the route's precheck and the projection's own
  re-check answers the same 404 as a missing Workspace, and a caller who was
  never a member gets None at the service boundary;
- a remind selector the caller holds no `hitl.inspect` on is authorized, not
  trusted: 404, no evidence row (with an authorized-caller control);
- without the canonical graph spine, reminders answer 503 and the read page
  answers an honest empty 200 — Attention's unavailable-source posture;
- reassignment of an interaction whose deadline has elapsed is the store's
  refusal mapped to 409, leaving the binding untouched;
- a reassignment that loses a concurrent settlement race (the pause consumed
  between the route's pre-read and the store's write) maps to the one
  missing-run 404, not a 500;
- a cancelled interaction projects the delivery evidence and reviewer
  binding its settled pause retained (with the reassignment provenance the
  deadlock escape wrote), every action href None;
- a delivery block without a stated outcome reads `recorded`, never an
  invented success;
- the selector-less walk halts at the projection ceiling: the page stays
  bounded at 200 while the counts disclose exactly one Project's scan of
  the two authorized ones (order-independent, both past the ceiling);
- a pause whose persisted deadline is not an ISO timestamp still lists, its
  deadline degraded to None — a corrupt field must not hide pending work;
- reminding an unpaused node of a genuinely paused run names nothing (404,
  no evidence row);
- corrupt durable shapes degrade field-by-field instead of raising: missing
  or non-mapping pause projections disclose no metadata, and blank or
  unparseable reminder stamps parse as None;
- the resolved history contributes nothing from a store without the
  recent-Runs projection or whose projection fails, never crosses Workspaces,
  and a reminder for an unreadable run names nothing.

`tests/test_attention_projection.py` (28, +1 this round) — Attention is a read-time
projection over canonical sources; one added node proves a frozen `delivery`
block (durable state freezes nested mappings, and the pending walk
shallow-copies them) is still disclosed with its delivery status and as a
plain JSON dict — repair regression for the Attention projection silently
dropping frozen delivery metadata found in PR review — and a second added
node proves the pause's reviewer binding is disclosed as `recipient`
evidence while an unbound pause invents none (the interaction-management
disclosure #2722 reads from the same canonical metadata).

`tests/test_interactions_module_contract.py` (9) — the `core.interactions`
first-party module contract: registered and project-scoped only (no Home
region host, so no new primary subsystem tab); all four governed actions
resolve to canonical seams with re-authorization; every seam path is served
by the live routers (walked through the include-prefix wrapper); the SPA lib
rides the shared doors only (no localStorage/indexedDB/private authority) and
App.tsx gains no `/interactions` route; anonymous, foreign-Workspace, and
foreign-interaction calls fail closed.
