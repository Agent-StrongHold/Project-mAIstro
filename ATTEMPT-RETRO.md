# ATTEMPT-RETRO — #2876 (L2876) round 4: verify + repair the retirement socket-close fallback, committed

## What I tried
- Salvaged the uncommitted `store.py` edit (present at head `506d013ecc`, never committed by
  round 3's rate-limited run). Probed its premise against a live pooled connection
  (`/tmp/probe2876_sockclose_v4.py` on `maistro-2876-pg:5499/issue2876_trace_80d5479b`):
  the committed fallback's `sock.close()` hits `asyncio.trsock.TransportSocket`, which
  *bans* `close()` (`AttributeError`, swallowed) — the descriptor stayed open; asyncpg
  `terminate()` on a dead loop raises before touching the socket, so the fallback was the
  only closer. The salvaged `os.close(fd)` repair closed the fd but left
  `sock._closed=False` → probe-captured `ResourceWarning: unclosed <socket.socket ...>`.
- Repaired the fallback evidence-first (`packages/maistro-core/src/maistro/memory/store.py`):
  unwrap to the raw `socket.socket` (`transport._sock`, else the `_sock` mirrored on the
  wrapper asyncio caches in `transport._extra["socket"]` — probe-verified the cached
  wrapper still wraps the live fd after `_sock` is cleared) and `close()` that; dropped
  `os.close` + the `os` import. Added 2 stub regression tests
  (`packages/maistro-core/tests/memory/test_engine_loop_retirement.py`: raw-socket close +
  re-walk-through-cached-wrapper, asserting `os.fstat`/`_closed`/`transport._sock` — no GC
  or timing); inventory note `+8 → +10` with a round-4 section; `ISSUE-2876-NOTES.md`
  round-4 section added.
- Validated: `uv run ruff check .` / `ruff format --check .` (8026 files) exit 0;
  structural tests `10 passed` with live PG (`9 passed, 1 skipped` without);
  battery neighborhood one process (`PYTHONASYNCIODEBUG=1`, origin depth 25)
  **916 passed, 4 skipped, 45.1s, 0 `Connection._cancel` RuntimeWarnings, 0
  `unclosed socket`, 0 cross-loop errors** (`/tmp/2876-battery-round4.log`);
  memory+tasks live PG **1999 passed, 10 skipped** (`/tmp/2876-mem-tasks-r4.log`);
  suite inventory with CI's exact args (no args) — 21 suites match with the `+10` note;
  vulture `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 1195→1195;
  radon 124→124; promotion surface; reachability 1626 modules; doc links; backlog
  consistency — all exit 0. `mypy packages/maistro-core/src`: only the pre-existing
  `maistro_bootstrap.cli` import gap.

## What worked
- Probing before believing: both the committed code (silent fd leak via banned-close
  wrapper) and the salvage (fd closed but ResourceWarning at GC) were wrong in a
  complementary way; the unwrap-and-`socket.close()` repair fixes both, and the battery
  run is cleaner than round 3 (0 warnings of any observed allocation vs 2/5 rare
  unraisables). The scratch DB and container from prior rounds were reusable as-is.
- Suite-inventory delta flow: note edit → gate passes with CI's exact args.

## What didn't
- The driver's promised `check-*.log` files are again absent from THIS job directory
  (only dispatch-context.json / events.jsonl / manifest.json / prompt.txt / state.json);
  the deterministic checks were re-run locally instead, all green. Prior verify job
  `45430bc0…` does contain its `check-*.log` files (all returncode 0, MERGE-READY).
- First test draft had two structure bugs (fake pool one nesting level short;
  fake `get_extra_info` reading the cleared `_sock`) — fixed after the probes showed
  asyncio caches the wrapper in `_extra` at construction, which the fake now mirrors.

## What might work next
- Develop-sync status (decision recorded): the previous block "develop sync conflict
  preserved in worktree" was already resolved in branch history (merges `5c5cf1359e`,
  `d9f469c09a`; no UU files, no conflict markers). Local `origin/develop` has since
  advanced one commit to `330ca848` (#2898, another lane's WIP stale-baseline gate,
  1511 insertions incl. its own tests/workflow edits). NOT merged here: foreign WIP
  scope, new failure surface unrelated to #2876, and the prior verify driver
  (`45430bc0…`) verified MERGE-READY against `09ad85d61e`. A future lane should
  merge `330ca848` deliberately and re-run its new gate on this branch's content.
- File the upstream issues (cannot from this lane): (a) asyncpg out-of-band cancel
  connection vs loop-shutdown race (`connection.py:1682` traceback in the round-3
  section of `ISSUE-2876-NOTES.md`; still seen once as an unraisable in the memory+tasks
  run, exit 0); (b) SQLAlchemy connect-dispatch cancellation leak (residual section).
- CI "Container scan + SBOM + cosign: in_progress" is a pipeline stage, not a code
  failure; nothing to fix locally.

## Appendix 3 — #2884 implement round 2 (develop sync), merged from develop `330ca848`

### ATTEMPT-RETRO — #2884 implement round 2 (L2884): capture tooling + production inventory + CI wiring

### What I tried
- Resolved the preserved develop-sync conflict first: in-progress merge of `0d811a2355` (#2897) with one conflicted `ATTEMPT-RETRO.md` → ours-primary + L2886 appendix, committed `c9935b944d`; then merged the newer `origin/develop` `09ad85d61e` (#2895), same single-file conflict (L2889 retro) → appendices preserved, committed `08d1d18c98`. `git merge-base --is-ancestor origin/develop HEAD` true; `git diff --numstat origin/develop HEAD -- quality/` empty.
- Root-caused every CI failure at `accae6880b` to ONE cause: `scripts/check-stale-baselines.py` built-but-never-wired → `check-reachability.py` exit 1 → `check-reachability-provenance.py` "NEW unreachable module absent from trusted base" → exact-debt-ledger; plus the 4 red reachability tests and the cascade jobs.
- Implemented the retros' consensus (AC-1..4): `scripts/capture-baseline-provenance.py` (capture = real derivation + frontier-pinned row; verify = re-derivation refusing hand-shaped rows), `quality/stale-baseline-inventory.json` registering the golden manifest (frontier 48ec425421), reachability baseline (frontier 78980f73d2; count re-derived 1302→1628 by the real walk, set byte-identical) and egress list (frontier 82da182405); wired gate + verify into `Quality / Reachability` in quality.yml (which also roots both new scripts in the tooling graph, fixing the ratchet without growing the baseline).
- Registered the inventory as a `generated` branch-independence surface; pinned the 2 new job steps in `tests/fixtures/ci_quality_obligations.json`; added 4 documented candidate-authored exceptions in `check-ratchet-provenance.py` for the adapter's re-derivation reads.
- 37 new tests (`tests/test_capture_baseline_provenance.py`, note `2884-stale-baseline-capture-adapter.md` +37): AC-5 loop on the capture side, every hand-edit class refused, in-process coverage keeping both scripts at 96–99% (diff-coverage floors 90/80), production-tree verify as a test.

### What worked
- Single-root-cause diagnosis: fixing the wiring fixed reachability, reachability-provenance, exact-debt-ledger, the 4 tests, and the cascade jobs at once — no ledger grant needed (the two-merge rule made baselining impossible this round).
- The frontier-pinning design (`derived_from_commit` = recomputed last-touch of the declared derivation inputs) made hand-edit detection re-computable instead of trust-based; negative probes on the real tree refused both a stale pin and a hand-pinned staleness silencer.
- Full battery green at `2fd7ea7b42`: gate `ok: 3 artifact(s)`, verify mode, reachability exit 0 (75/1628), ratchet-provenance exit 0 (60 consumers), vulture 1195→1195 exit 0 (CI argv), shipped-surface-truth, suite-inventory 21 suites, ci-quality-split 96 passed, branch-independence, workflow-inventory, doc-links, test-duplicates, merge markers, ruff check+format, full root `pytest tests/` 7349 passed, acceptance-state gate with real Postgres (alembic + `check-ac-state.py --run-tests --ratchet`) exit 0.

### What didn't
- First capture attempt: `capture()` filtered rows against module `SPECS` instead of the passed specs — synthetic rows silently dropped (StopIteration in tests). Fixed to `key in specs`.
- `_walk_unreachable`/`discover()` fail closed on synthetic roots ("declared standalone Python tree(s) contain no production modules"), so the comparator/rewrite tests monkeypatch at the adapter boundary; the real walk/scan stay covered by their own suites + production-tree tests.
- The quality-obligations fixture and branch-independence registry had to be updated in the same change — both gates fail closed on unregistered additions, as designed.

### What might work next
- Hosted CI re-run on `2fd7ea7b42`: the diff-coverage gate inputs are new (99%/98% lines locally) — if `scripts/check-stale-baselines.py`'s subprocess-only coverage bothers the producer, its in-process tests now cover 76/77 lines (only the `__main__` guard misses).
- AC-1 is a floor, not a finish: register more artifacts (suite inventory baseline, contract-markers baseline, radon) by adding specs to `SPECS` — the tooling and gate are ready.
- The reachability row's frontier (78980f73d2) predates the count re-derivation; if the gate feels too coarse, `derivation_paths` could name `scripts/check-reachability.py`'s config sections — deliberately left minimal to avoid double-owning drift the reachability ratchet already polices.

## Historical appendices (full texts preserved in git history at the cited commits)
- **Round 3** (`506d013ecc`): develop sync resolved (`5c5cf1359e`, `d9f469c09a`),
  fix re-validated at merged head, 8 structural tests + battery 5x.
- **Round 2** (`ac3aae03e0`): allocation fix — loop-aware engine cache in
  `memory/store.py` + cancellation-atomic receipt-write unwind in `tasks/queue.py`;
  8 structural tests + inventory note; battery 74→0 warnings.
- **#2886 round** (`0d811a2355`): run-scoped approval refusal guard + ADR-121426-1c9d.
- **#2889 round** (`09ad85d61e`): epic-#2889 slice plan + salvage repair round 2.
