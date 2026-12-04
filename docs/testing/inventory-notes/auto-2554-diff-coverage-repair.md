---
inventory-delta:
  packages/hive-conductor/backend/tests: +12
---
# auto-2554-diff-coverage-repair — the granular-control refusals and honest widget-data states, proven (#2554)

Twelve new node IDs in `packages/hive-conductor/backend/tests`, all appended
to the two files this branch already owns; no existing test moved, was
removed, or was re-parametrized (full-suite count 4995 → 5007).

This is the CI repair for the hosted `Coverage gate (publish-set floor + diff
coverage)` failure at head `64345416b` (job 144854047165): the per-file diff
gate (lines ≥ 90% / branch arcs ≥ 80%) named four production files below
floor. Every uncovered line is an honest-failure contract point the issue
itself demands ("honest loading/empty/unavailable/denied states"), so the fix
is tests, not exemptions:

`test_project_composition_routes.py` (7) pins the HTTP surface's refusal
mapping and honest data states:

- Home move/resize round-trip over HTTP — insert-at-index reordering with a
  dense ordinal, closed size set, revision-checked (the two controls had no
  Home-host coverage at all);
- Home granular controls refuse out-of-contract writes: stale add/configure
  revision → 409 carrying the stored state, unknown instance on
  configure/move and unknown size on resize → 422, stale remove → 409, and
  nothing half-applied (read-back after all refusals);
- Project granular controls refuse the same way on their four doors, and an
  untouched Project still stores nothing after a refused write;
- home widget-data 404s an unknown instance and reports an unbound instance
  `unsupported` (never dispatches anywhere);
- an unavailable Project scope store answers 503 (fail closed, honestly
  unavailable — never "projects are absent") and a Project the canonical
  tree denies is the same 404 a missing one is;
- the write doors' shared refusal helper maps a module-table refusal
  (`ModuleUnavailable`/`ConfigInvalid`) to the same 422 contract — pinned
  apart from HTTP because the service currently wraps these into
  `LayoutError` itself;
- `widget_data` answers honestly when the canonical read refuses or fails:
  membership checked before any read (a non-member is denied and no reader
  runs), unknown resource type is `unsupported` naming no reader, a missing
  or foreign-Workspace run is `denied`, a refusing reader is `denied`, and
  any other failure is `unavailable` naming the exception kind only.

`test_composition_runtime.py` (5) pins the module table's remaining
fail-closed arcs and the authorization seam:

- a non-object config payload is refused, not truthiness-iterated;
- a module that declares no config model accepts empty and refuses any
  payload (the `additionalProperties: false` shape the catalog advertises);
- a half-bound instance (type without id, or id without type) is refused;
- an unknown kind resolves to no default module;
- `project_scope_store_or_unavailable` returns None when the engine is not
  up or has no scope store wired.

Proof of fix: the CI `coverage-hive` producer command executed verbatim at
this head — `coverage run --branch --source=packages/hive-conductor/backend
-m pytest packages/hive-conductor/backend/tests --timeout=30 -q` → 5007
passed, 120 skipped — then `scripts/check-diff-coverage.py coverage.xml
--base 6d23cdcf` (the new PR base after the develop merge at `85ec3e2d`) →
"ok: every measured file this change touches is at or above 90% lines / 80%
branch arcs". The publish-set floor is untouched by this repair: the phase-1
producers measure only maistro-core/canvas/evolve/rsi/bootstrap source, and
the change adds test files under `packages/hive-conductor/backend/tests`,
outside every measured publish-set tree.

No suite elsewhere gains or loses nodes.
