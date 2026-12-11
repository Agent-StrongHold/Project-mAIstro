---
inventory-delta:
  packages/maistro-core/tests: +1
---
# auto-50-cutover-collision — cross-workspace import collision guard (#50)

One new case in `packages/maistro-core/tests/backlog/test_markdown_migration.py`
(+1 in the maistro-core suite), covering the scope-collision guard in
`maistro.backlog.cutover.import_document` (the seam `maistro_rsi.canonical_wiring`
uses to consume the interim root `BACKLOG.md`).

BacklogItem ids are globally unique (`item_id TEXT PRIMARY KEY` in the SQLite
store; `get_item`/`update_item` are keyed on the id alone and never re-check
workspace scope), so importing a document whose ids are already stored in a
*different* workspace used to fall into the update path and silently rewrite
that other workspace's rows. The guard raises `CutoverError` instead. The test
proves:

- importing the same ids into a second workspace on a shared store raises
  `CutoverError` naming the owning workspace;
- the first workspace's row is untouched (same version, single CREATED event,
  no rows appear under the second workspace).

Same-workspace re-import idempotency is already covered by
`test_reimport_is_a_no_op_when_nothing_changed` and is unchanged by the guard.
