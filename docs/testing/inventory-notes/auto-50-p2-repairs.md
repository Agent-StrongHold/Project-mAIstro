---
inventory-delta:
  packages/maistro-rsi/tests: +2
---
# auto-50-p2-repairs — production wiring and provenance-scoping repairs (#50)

Repairs for the Codex review findings on PR #2643 (P1, P2-b, P2-c, P2-d; P2-a
was salvaged separately — see auto-50-cutover-collision.md), each with a test
(+2 in the maistro-rsi suite; the P2-c test extends an existing case and the
P2-d path is covered by the wiring suite's existing failure-free happy path
plus an exception path exercised through the CLI test):

- **P1 — production reachability**: `maistro-rsi-autorun` gains
  `--workspace/--actor/--state-db/--backlog-md`; with `--workspace`,
  `main` builds the adapters through `wire_canonical_rsi` (the one shared
  factory) and closes them after the run. Test
  `test_main_with_workspace_wires_canonical_runs_and_claims_work` runs the
  shipped CLI entry point end-to-end and reads the canonical Run (with the
  claimed item's id) back from the durable state db.
- **P2-b — per-lineage binding**: `wrap_executor` accepts a `bind_if`
  predicate and `run_autonomous` derives the claimed-lineage predicate from
  the tree, so the claimed item's id and Goal binding ride only on Runs in
  the claimed lineage — configured seeds, the root hypothesis and
  stall-review reseeds are no longer filed as durable evidence attributed
  to work the item never produced. Test
  `test_claimed_binding_scopes_to_the_claimed_lineage` executes a seed plus
  the claimed item in one campaign and asserts the binding appears on
  claimed-lineage Runs only (fails against the pre-fix code: the seed Run
  carried `rsi_work_item_id`).
- **P2-c — context delivery**: `run_cycle` now forwards the
  `context_factory` result to a one-argument cycle callable (zero-argument
  cycles unchanged); the existing context test asserts the cycle receives
  exactly the factory's materialized context.
- **P2-d — no leaked connections**: `wire_canonical_rsi` registers each
  SQLite connection as it opens and closes everything on any initialization
  failure, transferring ownership to the adapter only on success.
