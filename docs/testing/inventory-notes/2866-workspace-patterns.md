---
inventory-delta:
  packages/hive-conductor/backend/tests: +34
---

# 2866 — Workspace patterns: the versioned pattern contract and the BookMaker document

Adds `packages/hive-conductor/backend/services/workspace_patterns.py` (the
versioned pattern-document schema, validation, import and verified byte-stable
export) with `packages/hive-conductor/backend/data/patterns/bookmaker.json`
(the BookMaker pattern as importable data, the POC's StoryTemplate YAML
embedded verbatim as its seed), plus
`packages/hive-conductor/backend/tests/test_workspace_patterns.py`: 34 node
IDs, all new, no test removed or renamed.

## What the tests pin

- **Schema refusals the issue names**, against the real module registry (no
  fixture copy): unknown packages (`UnknownPackage` naming the missing
  module), incompatible host versions (unknown document envelopes refuse at
  parse; unsatisfiable module version ranges refuse as
  `IncompatibleHostVersion` through the module registry's own
  same-major rule — asserted equal to `_version_compatible`, not re-derived),
  and unknown widget ids (`UnknownWidget`).
- **Graph hostility**: an HITL gate that names an `agent` node, an unknown
  node type outside the canonical `maistro.graph.node_types` vocabulary, a
  cycle, a dangling edge endpoint, and an unreachable node each refuse.
- **Import through the existing authorities only**: widgets instantiate via
  `module_registry.instantiate`; the composition writes via
  `services.home_layouts.save_composition` (the durable rows carry the
  hosted composition identity — `design-surface`/`compact`, not the catalog
  id — derived through `composition_modules.DEFAULT_MODULE_BY_KIND`, the
  same bridge the layout store applies to kind-only rows); the graph files
  as a canonical `GraphTemplate` in the host's template store, idempotent on
  re-import. Import replaces only rows it owns (matched by the
  `pattern:` reason prefix) and keeps user rows.
- **Export is a verified round-trip**: `import → export` reproduces the
  canonical input bytes and `export → import → export` is the identity; a
  pattern region the user unpinned or removed, and a template that changed
  under a held version, refuse with `PatternStateDrift` instead of exporting
  a document the import would not reproduce.
- **The HTTP doors (#2866)**: `POST /v1/workspaces/{id}/patterns/import`,
  `GET …/patterns` and `GET …/patterns/{record_id}/export`
  (`routes/patterns.py`, mounted under the already-declared `/v1/workspaces`
  prefix, middleware resolving `workspaces.write` on the POST) — anonymous
  401, non-member reads 404 (no existence oracle), unelevated writes 403,
  viewer members 403, the service's typed refusals carried verbatim as 422,
  export emitting the canonical bytes un-re-serialized (byte-stable over
  HTTP), records scoped to their Workspace (404 otherwise), and durable drift
  refusing 409.
- **BookMaker**: schema-valid; five `human` gates in the issue's step order
  (Story → Style → Character → Storyboard → Pages); seed carries the POC
  YAML byte-for-byte against
  `packages/maistro-canvas/frontend/server/templates/dragons_new_friend.yaml`;
  importing it refuses honestly (`UnknownPackage` for `canvas.studio`) until
  #2865/#2863/#2864 register the packages and widgets it names.

## Evidence

`python3 scripts/check-suite-inventory.py --suite
packages/hive-conductor/backend/tests`: collected 5583 = expected
5549 + this note's +34. Adjacent suites re-run green at this head:
`test_module_registry.py`, `test_home_layout_service.py`,
`test_composition_runtime.py`, `test_project_composition*.py`,
`test_home_routes.py` (224 passed) and `packages/maistro-core/tests/graph`
template/definitions selection (212 passed, 65 skipped).

## Scope note (reconciliation with the issue)

The issue's remaining checkboxes are sequenced behind unmerged work and are
not satisfied by this delta: the shell CSS tokens/geometry derive from
#2859 (still draft) and the catalog/commerce/canvas packages (#2863/#2864/#2865)
have not registered the widgets BookMaker names — the pattern ships as
importable data whose import refuses honestly until then, which is the
schema's own "rejects unknown packages" behavior exercised for real.
