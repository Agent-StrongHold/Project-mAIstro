---
inventory-delta:
  packages/maistro-core/tests: +41
---

# Trial & promotional entitlement policies (#2715)

Implements the mechanism half of issue #2715: durable, idempotent trial and
promotional entitlement allocation with independent authorization, over the
authoritative quota/coin contracts — with the commercial values themselves
left to the owner-ratified decision (#2708), which this change does not guess.

## What moved

`packages/maistro-core/tests` gains 41 node IDs, all in
`packages/maistro-core/tests/quota/`:

- `test_entitlements.py` (+36): one test per acceptance-criterion face —
  retry/collapse idempotency for trials, per-key idempotency for promotional
  campaigns, read-time expiry that does not depend on the sweeper,
  authorization re-derived from immutable timestamps (expired, superseded,
  cancelled and never-enrolled denials), paid upgrade and cancellation
  positive/idempotent/negative paths, the dormant-until-ratified property
  (an unregistered policy allocates nothing), policy and grant construction
  refusals, policy identity immutability (including a stored definition
  forged underneath its identity), policy read-back, and the seam that
  materializes a grant's elevated limits as canonical `QuotaBudget` rows the
  existing `SqliteInvocationQuota` store accepts and identity-checks.
  The count above includes three post-review regression tests: the expiry
  rewind now lands **inside** the original window (a rewind before
  `starts_at` cannot distinguish the terminal `expired` state from the
  timestamp check), `live_at` denies a sweeper-decided `expired` grant
  mid-window alongside the other terminal states, and the upgrade/cancellation
  readbacks attribute leaves by captured grant IDs, not by a `decided_at`
  stamp two same-second transitions share.
- `test_sqlite_entitlements_concurrency.py` (+3): the concurrent-signup race
  on one shared SQLite file — two live store instances in one event loop,
  six subjects in parallel, and a two-OS-process signup race (spawn context,
  barrier-aligned) proving exactly one `created=True` receipt and one grant
  row per subject.
- `test_lazy_exports.py` (+2 tests, +2 node IDs): the entitlement surface is
  pinned to be reachable **only** by direct module import. One test parses this
  package initializer's AST and refuses any import edge to
  `maistro.quota.entitlements` / `maistro.quota.sqlite_entitlements`, alongside
  the `__all__` assertions — because `scripts/check-promotion-surface.py` walks
  exactly that AST from the promotion roots and `maistro/quota/__init__.py` is
  itself on the closure (`maistro_rsi.autorun -> maistro.quota`). A re-export
  branch here would put both entitlement modules inside the containment closure,
  which a candidate-tree baseline edit cannot authorize. The guard was
  demonstrated red against the re-exporting initializer it replaces, and the
  second test shows the removal costs no availability: the names still import
  from their own modules while `maistro.quota.EntitlementPolicy` raises
  `AttributeError`. The pre-existing `__all__`-parametrized resolution test went
  back to the seven Invocation-accounting names this slice found.

No count moved anywhere else: no test was deleted or weakened, and the
pre-existing lazy-export assertions are retained, not relaxed.
