# ATTEMPT RETRO — issue #2861 (Workshop core protocols), lane L2861

## What I tried
- Read dispatch context + deps (#2551/#2552/#2554, epic #2860); mapped the four AC bullets to concrete deliverables before writing code.
- New core package `packages/maistro-core/src/maistro/workshop/` (model, registry, stores, runtime, importer, exporter, sqlite_store, pg_store) + `protocols/workshop.py` (6 `runtime_checkable` protocols) re-exported from `maistro.protocols`.
- `ExtensionManifest.ui` optional contribution in `extensions/types.py` + `extensions/manifest.py` (closed `WIDGET_HOST_SURFACES` vocabulary, bytes-only pipeline unchanged).
- Conformance suite: `_workshop_contract.py` (29 checks), Workshop legs in `_legs.py` (memory/sqlite/pg bundles incl. restart), `test_workshop_conformance.py`, consumer suite `tests/workshop/test_workshop_consumer.py`, 9 manifest-ui tests, hive vocabulary pin test.
- Gates reconciled: vulture whitelist additions; 1 stale vulture row pruned; 3 tables registered in durable-table-retention; ADR-121326-2861 + ADR-INDEX row; inventory note; evidence doc section.

## What worked
- Full maistro-core suite: 19520 passed / 1449 skipped / 9 xfailed (run twice, before+after final fixes).
- Full hive backend suite: 5425 passed / 125 skipped.
- PG legs real: `MAISTRO_TEST_DATABASE_URL=postgresql://maistro:maistro@127.0.0.1:15944/maistro` (reused running pgvector:pg18 container) → 89/89 conformance nodes pass, 0 skips.
- Gates green: vulture (1196→1195, exact CI args), reachability (0 newly unreachable — fixed by re-exporting durable twins from `workshop/__init__`, no baseline edit), suite inventory (+116 core / +1 hive recorded), durable tables (139 ok), ADR index + status language, doc links, citations, cross-package imports, test duplicates, m3e exit, ruff check/format full-tree, mypy maistro-core (927 files).

## What didn't
- vulture name-matching bit twice: whitelisting `save_template`/`run_graph` made pre-existing baseline rows stale (gate fails both directions). Fixed by not whitelisting `save_template` (importer genuinely uses it) and renaming the field to `run_graph_document`.
- The importer originally validated without a host filter while the runtime validates per-host; consumer round-trip test caught the mismatch (manifest declared widget on `project`, import materializes on `home`). Fixed by declaring the widget on `home` in the test — import→Home materialization is the documented contract.
- First PG run failed with KeyError (host=None resolve query omitted `widget_id`) — caught only by the real-server run; the honest-skip legs alone would have hidden it.

## What might work next
- #2862 (shell/host split): implement `core.shell` against these protocols; re-export site is `maistro.workshop.__init__`; wire a Container/host seam when a real consumer exists (container-field wiring-reads gate requires a reader).
- Add a PG service container to the conformance CI job so the 29 PostgreSQL nodes stop skipping on PRs (already noted in the evidence doc).
- #2866 pattern schema: extend `WorkspaceTemplate` (package availability, host-version compat, graph replay) rather than replacing it; canonical byte form is `canonical_document_bytes`.
- If the vulture two-merge rule bites a future change: whitelist only names with no existing baseline identity (`grep "'<name>'" quality/vulture-baseline.json` first).
