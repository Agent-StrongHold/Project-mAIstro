# CR2347 deep-review round 2 — verification note (2026-11-29)

Head verified: 5f558769d786b51d27d794d11575e1c0a3cdf710 (clean worktree, no preserved conflict;
develop merge 6ae9223b00 already committed). Base: 4cbbf425fa == origin/develop.

## Findings re-examined (round 1 findings -> round 2 evidence)

1. integration-scope failure stale -> CONFIRMED RESOLVED: live rollup at head shows
   integration-scope SUCCESS, durable-events SUCCESS; 79 checks COMPLETED, 0 failed.
   Still in flight at capture: `test` (IN_PROGRESS), Coverage gate (IN_PROGRESS), 1 PENDING.
2. Projection-lease flake fix -> CONFIRMED SOUND by production-code read:
   packages/maistro-core/src/maistro/events/pg_stores.py:975-982 — UPSERT WHERE gate is
   `lease_expires_at <= now OR holder = same`. The test's holder-`a` 0.0s self-renewal takes the
   same-holder leg; `b`'s takeover takes the expiry leg across a later `time.time()` read —
   deterministic, no wall-clock sleep, and the production expiry boundary (`<=`) is what is tested.
   Executed: test_canonical_projection_pg.py 7/7 PASSED vs PG17 127.0.0.1:5599 with
   MAISTRO_REQUIRE_PG_LEGS=1 (skips forbidden); flaky test alone 10/10 PASSED.
   NOTE: this round's driver check-3 ran without MAISTRO_TEST_DATABASE_URL -> "7 skipped"
   (vacuous); the live-PG run above supersedes it.
3. Scope resolution -> superseded by integration-scope SUCCESS at head (CI's own job).
4. Ratchet gates -> live CI SUCCESS: Quality/Vulture, Reachability, Xenon, Radon, Mypy strict,
   Pyright, Provenance-class checks. `uv lock --check` rc=0 locally; venv ruff 0.17.2.
   Driver check-4: suite inventory 19480 identities match (count-neutral test edit).
5. No gate weakening -> CONFIRMED: .github delta is devskim.yml only; `ignore-globs` and
   `extra-options` lines are context (byte-identical); delta is comment reorganization only.
   `git diff --numstat origin/develop -- quality/` empty. 0 closure keywords in branch commits
   and PR body (round 1). uv.lock delta = exactly 1 hunk (ruff 0.15.12 -> 0.17.2); no other
   package touched; ruff constraint `>=0.9` in pyproject.toml:65/189 unchanged and satisfied.
6. Lint delta behavior-neutrality -> CONFIRMED by direct read: 9 src files (a2a/guest_peers,
   api_versioning, backlog/pg_store+sqlite_store+store, graph/nodes x3, rsi/harvest_boundary)
   are pure union-reorder (`X | None | object` -> `X | object | None`); formal/models tests =
   import-sort + dict-literal rewrite; docs/CONTRIBUTING = comment reflow; test hunk 1 =
   combined `async with` reformat.

## Verdict

Writer handoff: branch needs no repair. All locally provable acceptance criteria executed and
green. Remaining UNVERIFIED (CI in flight at 2026-11-29T00:59Z): `test` job, Coverage gate
(publish-set floor + diff coverage), 1 PENDING check — integration approval comes from CI
finish, not this note.
