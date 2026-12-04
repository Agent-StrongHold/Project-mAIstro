# Repair notes — issue #2554, develop-sync round (job b99b54df874e48acbfcde377682e1934)

Starting head `d591e7c4d5a1689ad885da2c0546751ed5826f96` (prior round handed off MERGE-READY
at this head against develop base `d1364b9b3`); develop moved to `41a75f853` (#2666, #2667).

## What this round did

1. **Completed the preserved develop sync.** The worktree held an unfinished merge of
   `d1364b9b3` with conflict markers left in `packages/hive-conductor/backend/services/home_layouts.py`
   (the root cause of the 41 collection errors and the ruff/pytest failures in `check-*.log`).
   Resolution keeps BOTH layers at each write door:
   - `save_layout`: HEAD's `resolved = _resolved_layout(layout)` (#2554 module-resolution write
     path) + develop's `_validate_module_kinds(layout.regions)` (#2552 registry governance).
   - `compose_adaptive_scope`: HEAD's `resolved = _resolve_regions(...)` + `scope_key` +
     develop's `_validate_module_kinds(adaptive_regions)`.
   Committed as `94de51a62`.
2. **Merged origin/develop tip `41a75f853`** (conflicts: `main.py` router mounts — kept both;
   `authorization.py` carve-out — adopted develop's test-pinned `_per_member_presentation_carveout`
   helper (PUT/POST-only; #2667 explicitly pins "deletes are never carved"; no test on this
   branch exercises DELETE remove routes, so nothing of ours breaks); `types.gen.ts` —
   regenerated from the merged backend via `scripts/dump-hive-openapi.py` + `npm run gen:api`,
   which is how CI consumes it.

## Central finding (escalated, not silently resolved): two Project-composition authorities

The develop tip carries the #2556 lane (`routes/project_widgets.py` +
`services/project_composition.py`), which overlaps our #2554 `routes/composition.py` on three
Project paths — GET/PUT `{ws}/projects/{p}/composition` and POST `.../regions/{rid}/pin` —
and on the Agent compose (develop: `POST .../composition/adaptive` + chat tool
`_tool_compose_project_adaptive` → `project_composition.compose_adaptive`; ours:
`POST .../composition/adaptive/compose` → `home_layouts.compose_adaptive_scope`).

Differences that cannot be merged by a repair worker without a product contract call:

| Concern | #2554 (`home_layouts` scopes) | #2556 (`project_composition`) |
|---|---|---|
| Durable rows | `home_layouts` store, key `project:{ws}:{pid}` | `project_layouts` store, key `{ws}:{pid}` |
| Untouched default | six default regions (`default_layout()`) | empty ("nothing is presumed for it") |
| Module vocabulary | `composition_modules` registry + `_validate_module_kinds` (#2552) | `PROJECT_MODULES` manifest, `_validate_module_bindings` |
| GET payload | layout only | layout + module manifest + preferences |
| 409 detail | stored composition | `{revision}` |
| Chat parity | (no project chat tool on this branch) | chat tool wired to `project_composition` |

Both sides are test-pinned (ours: `test_project_composition_routes.py`,
`test_composition_runtime.py`; develop: `test_project_composition.py` 944 lines,
`test_project_widget_routes.py` 383 lines, chat parity test, SPEC-120326-b51f).

**Reconciliation chosen this round** (mount order in `main.py`): develop's
`project_widgets.router` is mounted BEFORE our `composition.router`, so develop's
chat-wired, spec-backed surface answers the three duplicated paths; our router keeps the
granular surface develop lacks (Home granular controls; Project add/configure/move/resize/
remove/widget-data; workspace-level `GET /composition/modules`).

**Residual (requires a product decision, recorded for deep review):** the merged tree has
two live Project layout stores (`home_layouts/project:*` rows behind the granular routes,
`project_layouts/{ws}:{pid}` rows behind GET/PUT/pin/adaptive + chat tool). A user who PUTs
the composition and then granular-edits it talks to two stores. Unifying means either
delegating `project_composition`'s layout ops to `home_layouts` scope functions (flipping
develop's pinned empty-default + manifest vocabulary) or re-pointing our granular routes to
`project_composition` (adding granular ops there, duplicating pinned-refusal logic). Both
directions rewrite a delivered lane's pinned contract; issue #2554's "No parallel
authoritative store" criterion is therefore NOT fully proven in the merged tree and is the
round's headline residual.
