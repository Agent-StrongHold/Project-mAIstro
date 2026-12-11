# ATTEMPT-RETRO — lane L946, job `d693b20bba614b0195d06e1e47a6a540` (epic decomposition)

## What I tried
- Read the dispatch context: epic #946 body (6 acceptance bullets), 113 comments, timeline, the
  three children (#976/#977/#978) and their comments, the linked PRs (#2151, #2576, #2593).
- Found the previous decomposition already landed (PR #2576, baseline `4cbbf425fa`) at
  `docs/planning/epic-946-slices.{md,json}`; its Slice 1 landed as PR #2593 and #976 closed.
- Re-derived the state at the assigned head `47fe63e702` from the tree: `container.py`,
  `extensions/{health,metering,sqlite_health_store}.py`, `capabilities/governed_invocation.py`,
  `capabilities/invocation.py`, `extensions/tool_skill/*`, `a2a/*`, `connectors/*`,
  `maistro_server/api/extensions.py`, the seven M9-I test modules, `quality/durable-table-retention.json`.
- Rewrote both docs as a *remaining-work* decomposition: 6 slices (2 new P0, 3 kept slugs, 1 new P2).
- Commands: targeted `uv run pytest` (7 M9-I test files); a probe of
  `_wire_extension_health_store(db_pool=None)`; `git grep` for production callers of the metering
  and health recording APIs; a reference-resolution + JSON-schema check over the two docs.

## What worked
- `uv run pytest …test_attribution.py …test_tool_skill_attribution.py
  …test_epic_m9i_attribution_proof.py …test_metering.py …test_health.py
  …test_health_store_conformance.py …test_container_wiring.py` → `156 passed in 9.05s`.
- Probe printed `db_pool=None (the PostgreSQL branch) selects: InMemoryExtensionHealthStore`;
  selector signature `(*, db_pool: 'Any')` — no `pg_pool` parameter (`container.py:3769-3789`).
- `git grep` found zero production constructors/callers for `ExtensionMeter(`,
  `ExtensionQuotaLedger(`, `.record_observation(`, `ExtensionUsageEvent(` outside the defining
  modules and `_vulture_whitelist.py` — the basis for the two new P0 slices.
- Doc validation: JSON = 6 items, each exactly `{slug,title,p}`, kebab slugs unique; MD `### N.`
  headings mirror the JSON in order; all 54 `path:line` references resolve inside file bounds.

## What didn't
- Nothing failed in the lane itself. The prior attempt (`50a95414e4fc…`) died before any work:
  `provider error (nvidia/nemotron-3-ultra-550b-a55b): 429 {"status":429,"title":"Too Many Requests"}`.
- First draft used abbreviated file names (`health.py`, `tool_skill/…`) that were ambiguous under
  the stated path convention; my own checker flagged 20 unresolved refs — fixed by expanding to
  `extensions/…`, `capabilities/…`, `maistro_server/api/extensions.py`.
- Not done (by design): no product code, no GitHub mutation, no backlog edit. Slice slugs are not
  in `BACKLOG.md` (no sibling epic's slugs are either; seeding is the supervisor's step).

## What might work next
- Supervisor: validate `docs/planning/epic-946-slices.json` and seed the 6 slices; note
  `m9i1-extension-attribution-seams` is intentionally dropped (landed, PR #2593).
- Start with `m9i-host-evidence-seam` (P0): recorder at the terminal Invocation seam
  (`governed_invocation.py:743-790`), container wiring, truthful `unwired`/`ephemeral` disposition.
- `m9i3-extension-health-postgres-durability` can run in parallel: copy the
  `quota/pg_invocation_quota.py` pattern, add `pg_pool` to `_wire_extension_health_store`, PG legs
  under `MAISTRO_TEST_DATABASE_URL` + `MAISTRO_REQUIRE_PG_LEGS`, retention entries for new tables.
- Owner decision needed on A2 (slice 4 vs. reopening #976) and on A1 (the "1/1 criteria" audit).
