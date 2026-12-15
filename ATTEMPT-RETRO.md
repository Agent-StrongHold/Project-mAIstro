# ATTEMPT-RETRO — #2810 develop-sync + merge-queue repair round (auto-2810 @ 91d1be9511 + e42b7c83ee)

## What I tried
- Salvaged the inherited mid-merge state: worktree arrived with an in-progress merge of `origin/develop` `330ca84812` (#2898 stale-baseline gate) and one conflicted `ATTEMPT-RETRO.md`; resolved ours-primary + L2884 appendix and committed `91d1be9511`. `git merge-base --is-ancestor origin/develop HEAD` now true; quality row diff vs develop = 60 added / 0 lost (`shipped-surface-truth`), no ledger deletions.
- Proved the named CI gates on the merged tree: vulture CI-argv (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`) 1195/1195, unclassified 0; ruff check + `format --check` RC 0; targeted pytest `test_voice_live_sessions.py + test_csp.py` 66 passed; `check-suite-inventory.py` 21 suites (5591 backend identities); `check-reachability.py` (1630 modules, 75 unreachable); `check-stale-baselines.py`; `check-ratchet-provenance.py` (60 consumers); `check_enumerations.py` (1 tolerated gap); `check-frontend-typed-client.py`; `check-security-inventory.py` — all exit 0.
- Node transport tests 7/7 (incl. the interruption-latency regression "two stop requests take 6ms, regardless of the 5s-old reply" now passing); Playwright `voice-live.config.ts` 6/6 Chromium (2.6m).
- Acceptance-state gate with real Postgres (standalone `pgvector/pgvector:pg18` on 127.0.0.1:55599, `alembic upgrade head`, `check-ac-state.py --run-tests --ratchet --mandate 330ca84812cf`): exit 0 with a byte-identical `quality/ac-state.json` write (tree stayed clean); the old design_coverage-floor finding is obsolete at the merged base.
- Fixed the one real failure the merge surfaced: `tests/test_capture_baseline_provenance.py` production-verify tests failed with `CaptureError: quality/reachability-baseline.json: _generated_from is '1628 production modules', walk says '1630 production modules'` because #2810's wired `routes/voice_live.py` + `services/voice_live.py` grew the production walk. Re-baselined with the sanctioned producer (`capture-baseline-provenance.py --mode capture`, never hand-edited): count 1628→1630, row sha256 re-pinned, derivation frontier unchanged, unreachable set unchanged at 75 (no new debt). Committed `e42b7c83ee`; 56/56 adapter tests pass, verify mode + `check-stale-baselines` + `check-ratchet-provenance` re-proven green.
- Re-ran CI's exact one-process job with CI's env (`REQUIRE_AUTH=false MAISTRO_DRY_RUN=1`, no `DATABASE_URL`): **13626 passed, 266 skipped, 0 failed** (25m41s). `check-test-duplicates.py` 0 groups; `check-doc-links.py` clean.

## What worked
- The capture tooling did exactly what its docstring promises: minimal re-derivation (metadata + digest only), verify mode reproduces, and the structural gates stayed green.
- The byte-identical `ac-state.json` write proves the merged tree's measured acceptance state equals the recorded one — including the Added `ADR-121226-9f2e`.
- The merge touched no `packages/hive-conductor` path (`git diff 371e2bf..91d1be9 -- packages/hive-conductor` empty), so prior voice-live evidence carries to the merged head and was re-proven fresh (66 backend tests, 7/7 node, 6/6 e2e).

## What didn't
- First big-suite run failed 4 tests — all traced to local env divergence, not tree defects: my exported `DATABASE_URL` flipped the cross-product parity tests into a configured-DB mode expecting a running embedded runtime (`EmbeddedRuntimeUnavailable: a database is configured but the maistro-core Container ... is not running`), and my own gate run wrote the gitignored `quality/ac-state.json`, which branch-independence disk discovery sees but a clean CI checkout never has. Both resolved by matching CI env / removing the generated file; documented here so the next runner doesn't chase ghosts.
- `docker run` with a pre-existing container name printed only CLI help, masking that the first container had been created without a working port map; host 5433 was already owned by `maistro-postgres`, so the first attempt silently authed against the wrong Postgres (password failed) until recreated on a free port.
- AC1–AC4 owner-facing evidence remains open: no real-provider/hardware walkthrough, no paired device/browser measurement report, no owner ratification (`ADR-121226-9f2e` still `status: Proposed`); Gate C remains `in_progress` on the merge queue (infra, not locally reproducible).

## What might work next
- Owner/architect: ratify or amend the #2810 review decision codified inline at `packages/hive-conductor/frontend/src/lib/voiceLiveTransport.ts:200-214` ("The realtime model never converses ... text-to-speech relay" — no second execution path) against canonical transcript admission/readback, then flip `ADR-121226-9f2e` to Accepted.
- Owner evidence rounds: consented real-provider AC1 walkthrough (final SHA), paired AC2 device/browser reports, AC3 hardware privacy/failure matrix.
- Gate C completion occurs on hosted CI once the branch re-enters the merge queue; every deterministic precondition is green locally at `e42b7c83ee`.

## Historical (full texts in git history)
- L2810 prior round: `ATTEMPT-RETRO.md` at `371e2bf1b3` (interruption-latency boundary fix, evidence gaps).
- L2884 round 2 (merged from develop): `ATTEMPT-RETRO.md` at `330ca84812` (stale-baseline capture tooling + CI wiring).
