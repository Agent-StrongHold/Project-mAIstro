---
inventory-delta:
  packages/maistro-rsi/tests: +12
---
# 2952-rsi-canonical-restart-fencing

Twelve node IDs added across the four #2952 evidence suites, all composing the
same two properties on the **durable** profile instead of the in-memory driver
fixtures the suites already used: a restart admits no duplicate physical work,
and lease loss fences launch and completion.

- `tests/test_canonical_wiring.py` (three node IDs), class
  `TestDurableRestartAdmitsNoDuplicateWork`: re-admitting a campaign/cycle on a
  re-wired state database resolves the same Run (exactly one RSI Run on the
  durable spine); a terminal cycle refuses re-execution after restart with its
  NodeRun/Attempt trail untouched; a live claim survives the re-wire so a
  restarted delivery claims nothing.
- `tests/test_canonical_provenance.py` (four node IDs), class
  `TestDurableFencing`, all on `SqliteRunStore`: a non-holder cannot complete a
  leased Attempt (`StaleExecutionFence`) while the holder's own token is
  accepted; after a lapsed lease is reclaimed (`CANCELLED`/`RECOVERED`), the
  lost holder's token is fenced out of the replacement Attempt; a lapsed lease
  cannot be renewed back into existence and a foreign token cannot renew at
  all; RSI's `record_completed_cycle` receipt carries the lease token the
  fence accepts, and a foreign token cannot rewrite the durable evidence.
- `tests/test_work_source.py` (four node IDs), class `TestDurableClaimFencing`,
  on `SqliteBacklogStore`: duplicate delivery while a lease is live claims
  nothing; a deterministically lapsed lease (claim granted in the past) frees
  the item to the next claimant and the stale holder's closure refuses; a
  claim never moves the item's Goal linkage; a claim outside the actor's
  Workspace refuses.
- `tests/test_canonical_convergence_wiring.py` (one node ID), class
  `TestDurableProfileRestart`: the autorun campaign runs through
  `wire_canonical_rsi` on a state database, the wiring is closed and re-wired
  (the restart), and the canonical trail (completed RSI Runs carrying the
  claimed item's id), the settled closure, and claimability of new work all
  survive it — closed work is never re-claimed.

Nothing moved between suites and nothing was removed. The #102 cutover state
is honored unchanged: imports still go through `maistro.backlog.cutover` and
never flip authority.
