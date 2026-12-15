# ATTEMPT-RETRO — #2882 verification + develop-sync round (L2882)

## What I tried
- Resolved the preserved develop-sync conflict first: merged `origin/develop` `5fe850ae09` (#2894 epic-2888 slices docs, #2883 parity oracle v2) — single unmerged file `ATTEMPT-RETRO.md` resolved in place (L2882 retro primary, #2888 decomposition round as labeled appendix), committed as `b5112f60c5`; zero conflict markers remain.
- Ledger integrity after the merge: `git diff --numstat origin/develop -- quality/` = 14+/0− (only this branch's `durable-table-retention.json` rows), `git diff 1b6bd1a9bf HEAD -- quality/` empty, `canonical_workshop_agent_grants` row (#2882, bounded_by_parent, alembic 077 + ensure_schema) present.
- Re-verified #2882 first-hand instead of trusting the prior handoff: read `model.py`, `store.py`, `store_boundary.py`, `attempt_executor.py:222-237`, `alembic/versions/077`; mapped all 13 test names to the issue's acceptance checklist.
- Full battery: `ruff check` pass; `ruff format --check` 8023 files; mypy 1051 files clean; delegation conformance 38 passed (36 node IDs + 2 schema parity) with PG leg active (`MAISTRO_REQUIRE_PG_LEGS=1`, `maistro-2882-pg` :5482, no skips); `test_recovery_wakeup.py` 53 passed; `tests/migrations` 174 passed; `durable_runs` 1039 passed + 4 xfailed; `runs`+`workspaces` 2730 passed / 12 pre-existing skips; develop-side `cross_product_parity` + `test_m1_golden_baselines.py` 54 passed; `check-suite-inventory.py` ok (21 suites, no note update needed); vulture CI argv exit 0 (1195 identities); radon 124→124; alembic `upgrade head` idempotent at 077; durable-table-inventory, principal-identity, agent-store-writes, contract-markers, owned-store-access, security-inventory, reachability, cross-package-imports, promotion-surface, `check_direct_effects.py`, compliance all exit 0.
- This round (sync to `330ca84812`): preserved the uncommitted envelope-scheduling salvage in `pg_store.py`/`sqlite_store.py` (committed `5abf715502`), then merged `origin/develop` `330ca84812` (#2898 stale-baseline gate + capture tooling, #2895/#2897 planning) — single unmerged file `ATTEMPT-RETRO.md` again resolved in place (L2882 primary, #2884 round-2 retro as labeled appendix).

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
- Hosted CI run on this branch to confirm integration-scope jobs (docker-build, hive-conductor-e2e, wheel-imports) that cannot run locally; all local gates are green with CI's own argv.
- Prior rounds' full retros are preserved in git history (merges `b5112f60c5`, `1b6bd1a9bf`, salvage `5abf715502`).

---

# APPENDIX (upstream develop side, preserved verbatim on merge of 330ca84812) — ATTEMPT-RETRO — #2884 implement round 2 (L2884): capture tooling + production inventory + CI wiring

## What I tried
- Resolved the preserved develop-sync conflict first: in-progress merge of `0d811a2355` (#2897) with one conflicted `ATTEMPT-RETRO.md` → ours-primary + L2886 appendix, committed `c9935b944d`; then merged the newer `origin/develop` `09ad85d61e` (#2895), same single-file conflict (L2889 retro) → appendices preserved, committed `08d1d18c98`. `git merge-base --is-ancestor origin/develop HEAD` true; `git diff --numstat origin/develop HEAD -- quality/` empty.
- Root-caused every CI failure at `accae6880b` to ONE cause: `scripts/check-stale-baselines.py` built-but-never-wired → `check-reachability.py` exit 1 → `check-reachability-provenance.py` "NEW unreachable module absent from trusted base" → exact-debt-ledger; plus the 4 red reachability tests and the cascade jobs.
- Implemented the retros' consensus (AC-1..4): `scripts/capture-baseline-provenance.py` (capture = real derivation + frontier-pinned row; verify = re-derivation refusing hand-shaped rows), `quality/stale-baseline-inventory.json` registering the golden manifest (frontier 48ec425421), reachability baseline (frontier 78980f73d2; count re-derived 1302→1628 by the real walk, set byte-identical) and egress list (frontier 82da182405); wired gate + verify into `Quality / Reachability` in quality.yml (which also roots both new scripts in the tooling graph, fixing the ratchet without growing the baseline).
- Registered the inventory as a `generated` branch-independence surface; pinned the 2 new job steps in `tests/fixtures/ci_quality_obligations.json`; added 4 documented candidate-authored exceptions in `check-ratchet-provenance.py` for the adapter's re-derivation reads.
- 37 new tests (`tests/test_capture_baseline_provenance.py`, note `2884-stale-baseline-capture-adapter.md` +37): AC-5 loop on the capture side, every hand-edit class refused, in-process coverage keeping both scripts at 96–99% (diff-coverage floors 90/80), production-tree verify as a test.

## What worked
- Single-root-cause diagnosis: fixing the wiring fixed reachability, reachability-provenance, exact-debt-ledger, the 4 tests, and the cascade jobs at once — no ledger grant needed (the two-merge rule made baselining impossible this round).
- The frontier-pinning design (`derived_from_commit` = recomputed last-touch of the declared derivation inputs) made hand-edit detection re-computable instead of trust-based; negative probes on the real tree refused both a stale pin and a hand-pinned staleness silencer.
- Full battery green at `2fd7ea7b42`: gate `ok: 3 artifact(s)`, verify mode, reachability exit 0 (75/1628), ratchet-provenance exit 0 (60 consumers), vulture 1195→1195 exit 0 (CI argv), shipped-surface-truth, suite-inventory 21 suites, ci-quality-split 96 passed, branch-independence, workflow-inventory, doc-links, test-duplicates, merge markers, ruff check+format, full root `pytest tests/` 7349 passed, acceptance-state gate with real Postgres (alembic + `check-ac-state.py --run-tests --ratchet`) exit 0.

## What didn't
- First capture attempt: `capture()` filtered rows against module `SPECS` instead of the passed specs — synthetic rows silently dropped (StopIteration in tests). Fixed to `key in specs`.
- `_walk_unreachable`/`discover()` fail closed on synthetic roots ("declared standalone Python tree(s) contain no production modules"), so the comparator/rewrite tests monkeypatch at the adapter boundary; the real walk/scan stay covered by their own suites + production-tree tests.
- The quality-obligations fixture and branch-independence registry had to be updated in the same change — both gates fail closed on unregistered additions, as designed.

## What might work next
- Hosted CI re-run on `2fd7ea7b42`: the diff-coverage gate inputs are new (99%/98% lines locally) — if `scripts/check-stale-baselines.py`'s subprocess-only coverage bothers the producer, its in-process tests now cover 76/77 lines (only the `__main__` guard misses).
- AC-1 is a floor, not a finish: register more artifacts (suite inventory baseline, contract-markers baseline, radon) by adding specs to `SPECS` — the tooling and gate are ready.
- The reachability row's frontier (78980f73d2) predates the count re-derivation; if the gate feels too coarse, `derivation_paths` could name `scripts/check-reachability.py`'s config sections — deliberately left minimal to avoid double-owning drift the reachability ratchet already polices.
