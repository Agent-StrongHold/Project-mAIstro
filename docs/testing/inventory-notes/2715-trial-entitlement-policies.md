---
inventory-delta:
  packages/maistro-core/tests: +40
---

# Trial & promotional entitlement policies (#2715)

Implements the mechanism half of issue #2715: durable, idempotent trial and
promotional entitlement allocation with independent authorization, over the
authoritative quota/coin contracts — with the commercial values themselves
left to the owner-ratified decision (#2708), which this change does not guess.

## What moved

`packages/maistro-core/tests` gains 40 node IDs, all in
`packages/maistro-core/tests/quota/`:

- `test_entitlements.py` (+33): one test per acceptance-criterion face —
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
- `test_sqlite_entitlements_concurrency.py` (+3): the concurrent-signup race
  on one shared SQLite file — two live store instances in one event loop,
  six subjects in parallel, and a two-OS-process signup race (spawn context,
  barrier-aligned) proving exactly one `created=True` receipt and one grant
  row per subject.
- `test_lazy_exports.py` (+1 test, +4 node IDs): a new branch test pinning
  that the three entitlement names `maistro.quota` now advertises resolve to
  the entitlement modules by identity; the existing `__all__`-parametrized
  resolution test widens by three parameters because `__all__` itself grew by
  those three names. The accounting-names test now excludes the entitlement
  names explicitly rather than silently asserting every non-sqlite export
  comes from `invocation_quota`.

No count moved anywhere else: no test was deleted or weakened, and the
pre-existing lazy-export assertions are retained and extended, not relaxed.
