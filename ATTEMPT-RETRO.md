# ATTEMPT-RETRO — #2882 verify+repair round 3 (L2882): develop sync to 330ca84812, salvage, new-gate re-baseline

## What I tried
- Preserved the incoming uncommitted salvage first (envelope scheduling in `pg_store.py`/`sqlite_store.py`), format-completed it, proved behavior-neutral (delegation 26 passed default-state), committed `5abf715502`.
- Resolved the "previous block": merged `origin/develop` `330ca84812` (#2898 stale-baseline gate + capture tooling, #2895/#2897 planning) — single conflict `ATTEMPT-RETRO.md` resolved in place (L2882 primary, upstream #2884-round-2 retro as appendix, full text preserved in merge `65fe25650e`); `git diff --numstat origin/develop HEAD -- quality/` = 14+/0− (additive `durable-table-retention.json` rows only).
- New develop gate failed with real evidence: `capture-baseline-provenance.py --mode verify` → "FAIL: quality/reachability-baseline.json: _generated_from is '1628 production modules', walk says '1633 production modules'" — my 5 `agent_delegation/` modules grew the walk. Re-baselined via the sanctioned tool (`--mode capture`, not hand edit): count-only change, editorial comment + 75-module debt set untouched, inventory sha re-pinned — committed `b1a0c015db`.
- The salvage had broken mypy (4 × union-attr: narrowing `self._event_store` through a different local); fixed with a same-local store capture, committed `25f5a7a602`.
- Full battery at final HEAD `25f5a7a602`: ruff check/format green (8037 files); mypy 1051 files clean; delegation conformance **36/36, 0 skips** with `MAISTRO_REQUIRE_PG_LEGS=1` on real PG 18 (`maistro-2882-pg` :5482, alembic head 077) + schema parity + recovery wakeup = 91 passed; durable_runs + tests/migrations 1003 passed/0 fail (default env); runs+workspaces **2730 passed/12 pre-existing skips** with PG DSN — identical to the prior round's coverage; develop's new tests (capture-provenance 37, stale-baselines, unattended-effect-refusal) 60 passed; vulture CI argv 1195→1195 exit 0; radon 124→124 exit 0; stale-baselines drift gate + provenance verify + ratchet-provenance (60 consumers) + reachability (75/1633) + suite-inventory (21131 node IDs, note intact) + 14 script gates (durable-table-inventory, principal-identity, agent-store-writes, contract-markers, owned-store-access, security-inventory, cross-package-imports, promotion-surface, compliance, branch-independence, workflow-inventory, doc-links, test-duplicates, merge-markers) + model-egress + check_direct_effects — all exit 0.

## What worked
- Salvage-first discipline: the envelope refactor survived with one mypy fix, no rewrites; the two-merge rule was never tripped (no debt expansion anywhere — vulture/radon/reachability all n→n).
- The #2884 capture tool is exactly the sanctioned re-baseline path it claims: capture rewrote only `_generated_from`, verify then passes byte-exact.
- All six issue criteria re-proven first-hand at final HEAD on all three canonical stores: grant model (ADMINISTER reuse, no new authority class), admission records actor+scope+audit events, absent/revoked/foreign/stale refuse with zero Run rows, revocation blocks resumption while the admitted Run stays intact, two-Workspace isolation, task-service principal refused, manual actors unchanged.

## What didn't
- No `check-*.log` verifier files exist in the job directory (again) — deterministic-check evidence absent, all validation re-run manually.
- My own env mistake cost a false alarm: exporting `MAISTRO_REQUIRE_PG_LEGS=1` without each suite's own DSN var made root `tests/migrations` error out (planner suite demands `MAISTRO_TEST_DATABASE_URL`, pg-wiring test failed against a live DSN) — environmental, not branch defects; default env passes 40/134-skipped, runs+workspaces pass 2730 with the DSN they own.
- Hosted CI still hasn't run on this branch (no push permitted from this lane); `maistro_server/main.py:772` still constructs `RunStoreBoundary` without `grant_store` — HTTP-level delegated admission stays fail-closed by design until consumer #2870 wires it.

## What might work next
- Consumer slice #2870 wires the grant store into `RunStoreBoundary` at `maistro_server/main.py:772` and hive-conductor's construction sites; boundary-level conformance (3 stores) is the current proof of "canonical admission accepts".
- Hosted CI run on `25f5a7a602` to confirm integration-scope jobs (docker-build, hive-conductor-e2e, wheel-imports) that cannot run locally.
- Flip #2870's `Depends on` from #804 to #2882 on GitHub (metadata-only, outside lane write scope).
- Prior rounds' retros: implementation `1b6bd1a9bf`, sync-1 `b5112f60c5`+`47b9fbedd1`, upstream #2884 retro verbatim in `65fe25650e`, salvage/re-baseline `5abf715502`/`b1a0c015db`/`25f5a7a602`.
