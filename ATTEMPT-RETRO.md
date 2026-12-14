# ATTEMPT-RETRO — #2882 verification + develop-sync round (L2882)

## What I tried
- Resolved the preserved develop-sync conflict first: merged `origin/develop` `5fe850ae09` (#2894 epic-2888 slices docs, #2883 parity oracle v2) — single unmerged file `ATTEMPT-RETRO.md` resolved in place (L2882 retro primary, #2888 decomposition round as labeled appendix), committed as `b5112f60c5`; zero conflict markers remain.
- Ledger integrity after the merge: `git diff --numstat origin/develop -- quality/` = 14+/0− (only this branch's `durable-table-retention.json` rows), `git diff 1b6bd1a9bf HEAD -- quality/` empty, `canonical_workshop_agent_grants` row (#2882, bounded_by_parent, alembic 077 + ensure_schema) present.
- Re-verified #2882 first-hand instead of trusting the prior handoff: read `model.py`, `store.py`, `store_boundary.py`, `attempt_executor.py:222-237`, `alembic/versions/077`; mapped all 13 test names to the issue's acceptance checklist.
- Full battery: `ruff check` pass; `ruff format --check` 8023 files; mypy 1051 files clean; delegation conformance 38 passed (36 node IDs + 2 schema parity) with PG leg active (`MAISTRO_REQUIRE_PG_LEGS=1`, `maistro-2882-pg` :5482, no skips); `test_recovery_wakeup.py` 53 passed; `tests/migrations` 174 passed; `durable_runs` 1039 passed + 4 xfailed; `runs`+`workspaces` 2730 passed / 12 pre-existing skips; develop-side `cross_product_parity` + `test_m1_golden_baselines.py` 54 passed; `check-suite-inventory.py` ok (21 suites, no note update needed); vulture CI argv exit 0 (1195 identities); radon 124→124; alembic `upgrade head` idempotent at 077; durable-table-inventory, principal-identity, agent-store-writes, contract-markers, owned-store-access, security-inventory, reachability, cross-package-imports, promotion-surface, `check_direct_effects.py`, compliance all exit 0.

## What worked
- The develop sync was already staged with exactly one conflict; the house appendix style resolved it without losing either side, and the quality ledgers survived the merge bit-exact (multiset rule checked against origin/develop).
- The committed #2882 implementation holds up under independent re-execution: every acceptance behavior (grant→admit→actor+scope+audit, absent/revoked/foreign/stale refusals with zero Run rows, two-Workspace isolation, demotion, revocation blocking resumption while the admitted Run stays intact, task-service principal refused in model and boundary, manual actors unchanged) is asserted by reachable tests that pass on memory, SQLite and real PostgreSQL.
- Suite inventory needed no new note: develop's own baseline already recorded its #2883 test deltas, so the merged tree matches 21/21 suites.

## What didn't
- No `check-*.log` verifier files existed in the job directory despite the prompt referencing them — deterministic-check evidence was absent, so all acceptance validation was re-run manually (which the results confirm was the right call to make).
- `check-direct-effects` under its hyphenated name does not exist; the real script is `scripts/check_direct_effects.py` (exit 0) — the prompt's gate list was name-stale, not a failure.
- Hosted CI has not run on `b5112f60c5` (no push/PR actions are permitted from this lane), and `maistro_server/main.py:772` still constructs `RunStoreBoundary` without a `grant_store`, so HTTP-level delegated admission stays fail-closed ("no grant store configured") until consumer #2870 wires it — the documented intended default for this authority-only slice.

## What might work next
- Consumer slice #2870 wires the grant store into `RunStoreBoundary` at `maistro_server/main.py:772` and hive-conductor's construction sites; until then the boundary-level conformance (all three stores) is the proof of "canonical admission accepts".
- Flip #2870's `Depends on` from #804 to #2882 on GitHub (metadata-only, outside this lane's write scope).
- Hosted CI run on `b5112f60c5` to confirm integration-scope jobs (docker-build, hive-conductor-e2e, wheel-imports) that cannot run locally; all local gates are green with CI's own argv.
- Prior rounds' full retros are preserved in git history (merge `b5112f60c5`, implementation commit `1b6bd1a9bf`).
