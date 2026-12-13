# ATTEMPT-RETRO — issue #2866 (pattern schema + BookMaker as importable data)

## What I tried
- Validation round on the committed implementation (310ffee06c, merged head 4d10a2067f). No check-*.log files existed in the job directory, so I ran the whole deterministic battery myself instead of trusting the prior retro: read `services/workspace_patterns.py` (1088 lines), `data/patterns/bookmaker.json`, all 27 service tests, the inventory note, and every relevant gate script (`check_enumerations.py`, `check-route-permissions.py`, `check-api-route-contracts.py`, `permission-matrix`, `ratchet provenance` docs).
- Independently re-proved the load-bearing claims: BookMaker seed byte-identical to `packages/maistro-canvas/frontend/server/templates/dragons_new_friend.yaml` (5474==5474 bytes, direct compare); canonical serialization identity on the BookMaker doc; a live import→export→import→export round-trip on a pattern over shipped modules (byte-stable, record_id stable); 27/27 service tests; full backend suite 5451 passed/125 skipped at the incoming head; 9 CI gates green; `quality/` and `docs/testing/inventory/baseline.json` byte-identical to origin/develop.
- Resolved the prior "route-baseline not grantable" blocker claim with evidence: `/v1/workspaces` is a declared permanent prefix in `quality/route-permissions.json` (43 declared, goals.py/home.py precedent), so pattern routes need no grant — the POST resolves `workspaces.write` through the existing middleware table. Implemented the doors: `routes/patterns.py` (POST import, GET list, GET export), mounted in `main.py` under the declared prefix; 7 new route tests (34 total) pinning auth posture (401/403/404), verbatim 422 refusals (BookMaker → `canvas.studio`), byte-stable export over HTTP (response body == canonical bytes), workspace-scoped records, 409 drift.
- Updated `docs/testing/inventory-notes/2866-workspace-patterns.md` (+27→+34) and re-ran: ruff check/format clean repo-wide, `check-suite-inventory.py` (21 suites, 41356 identities, matches), `check_enumerations.py` (no new gaps), `check-route-permissions.py` (43 declared, none new), api-route-contracts (364 handlers, 0 canned), permission-matrix, frontend-typed-client, cross-package-imports, agent-store-writes, compliance, durable-table-inventory, test-duplicates — all ok. Full backend suite 5458 passed/125 skipped (7.5 min).

## What worked
- The committed service layer held up under independent re-verification: every schema refusal (UnknownPackage/IncompatibleHostVersion/UnknownWidget), the authority-preserving import, and the byte-stable verified export are real and tested against the real registry/stores.
- Routes landed with zero ledger edits: prefix already declared, middleware scope table already covers POST /v1/workspaces, permission matrix unchanged (52 API entries).

## What didn't
- The route's own viewer-403 branch is unreachable through the seeded `testuser` (no `workspaces.write` assigned, so middleware answers first) — test pins the middleware posture, mirroring test_home_routes.py exactly.
- AC-4 (shell CSS tokens/geometry from #2859 + visual regression) remains unreachable: #2859 is still an unmerged draft (dispatch-context: pulls/2859 draft=true, merged=false); shell work is outside this lane.
- BookMaker end-to-end import still refuses `UnknownPackage: canvas.studio` until #2863/#2864/#2865 register their modules; DoD PDF journey stays sequenced behind them.

## What might work next
- Land #2859, then derive shell tokens/geometry (AC-4) and visual regression.
- When #2863/#2864/#2865 register `canvas.studio`/`catalog.books`/`commerce.fulfillment` with the widget ids in bookmaker.json, the import door now works over HTTP with no further code.
- Move the seed's durable home from the import record into #2863's ProductTemplate store when it exists.
