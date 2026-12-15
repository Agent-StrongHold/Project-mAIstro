# ATTEMPT-RETRO — #2876 (L2876) round 5: develop sync `330ca848` completed, merged-head re-validation, all evidence re-proven

## What I tried
- Resolved the driver's named previous block for real: the worktree carried an
  in-progress, uncommitted merge of `origin/develop` `330ca848` (#2898/#2884
  stale-baseline gate WIP) with exactly one conflict, `ATTEMPT-RETRO.md` (ours =
  round-4 retro, theirs = #2884 retro). Resolved per house pattern (this lane
  primary, #2884 as appendix 3) and committed `eb5e586bc5`. Fresh `git fetch`:
  origin/develop still `330ca848`, `git merge-base --is-ancestor` true;
  `git diff --numstat origin/develop HEAD -- quality/` empty (no ledger row loss);
  `git diff --name-only 2b7cccd978 HEAD -- packages/` empty (production fix
  byte-identical to round 4).
- Re-ran the full focused battery at the merged head `eb5e586bc5`: ruff check +
  format (8033 files), suite inventory with CI args (21 suites, 41615 identities),
  vulture CI argv (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`,
  1195→1195), reachability (1628 modules / 75 unreachable), the merged-in develop
  gates (`check-stale-baselines.py --inventory quality/stale-baseline-inventory.json`
  — 3 artifacts ok; `capture-baseline-provenance.py --mode verify` — all reproduce),
  56 develop-side tests, structural `test_engine_loop_retirement.py` 7 passed with
  live PG, battery neighborhood ×3, memory+tasks with live PG.
- Battery neighborhood ×3 one process (`PYTHONASYNCIODEBUG=1`, origin depth 25,
  scratch PG `maistro-2876-pg:5499/issue2876_trace_80d5479b`): **916 passed, 4 skipped
  every run; 0 `Connection._cancel` "never awaited" RuntimeWarnings; 0 unclosed
  sockets; 0 cross-loop errors** (`/tmp/2876-battery-round5{,-r2,-r3}.log`).
  Memory+tasks live PG: **1999 passed, 10 skipped, 0 "never awaited", 0 unclosed**
  (`/tmp/2876-mem-tasks-r5.log`) — identical to round 4.

## What worked
- The #2876 store/queue edits sit outside every stale-baseline derivation path, so the
  newly merged develop gate needed no re-baseline — verified by both gate modes, not assumed.
- The merge was conflict-free except the retro file; house-pattern resolution preserved
  both lanes' evidence, and every round-4 result reproduces unchanged at the merged head.
- Two of three battery runs surfaced one unraisable each of the pre-documented upstream
  family (out-of-band cancel connect vs loop shutdown, `connection.py:1682`), now
  GC-attributed to a *third* test across rounds — attribution-not-allocation again.

## What didn't
- The driver's promised `check-*.log` files are absent from THIS job directory too
  (only dispatch-context.json / events.jsonl / manifest.json / prompt.txt / state.json
  / dispatch-context-receipt.json); deterministic checks were re-run locally, all green.
- First live-PG attempt used a guessed DSN (`postgres:postgres`) →
  `asyncpg.exceptions.InvalidPasswordError`; the container env says
  `POSTGRES_USER=maistro`, `POSTGRES_PASSWORD=maistro-test` — corrected, all green.
- CI "Container scan + SBOM + cosign: in_progress" is a hosted pipeline stage, not a
  code failure; nothing actionable in-repo (unchanged from round 4's assessment).

## What might work next
- File the upstream issues (cannot from this lane): (a) asyncpg out-of-band cancel
  connection vs loop-shutdown race — `connection.py:1682` traceback in the round-3
  section of `ISSUE-2876-NOTES.md`, seen again 2/3 battery runs as an unraisable
  (exit 0); (b) SQLAlchemy connect-dispatch cancellation leak (residual section).
- Nothing else blocks: the fix is committed, develop-synced, and re-validated end to end.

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
- **Round 4** (`2b7cccd978`): the retirement fallback's socket close silently failed —
  `TransportSocket.close()` banned; repaired to unwrap the raw `socket.socket`
  (`transport._sock`, else the cached wrapper's `_sock`); 2 stub regression tests;
  battery 916/4, 0 warnings of the fixed allocation.
- **Round 3** (`506d013ecc`): develop sync resolved (`5c5cf1359e`, `d9f469c09a`),
  fix re-validated at merged head, 8 structural tests + battery 5x.
- **Round 2** (`ac3aae03e0`): allocation fix — loop-aware engine cache in
  `memory/store.py` + cancellation-atomic receipt-write unwind in `tasks/queue.py`;
  8 structural tests + inventory note; battery 74→0 warnings.
- **#2886 round** (`0d811a2355`): run-scoped approval refusal guard + ADR-121426-1c9d.
- **#2889 round** (`09ad85d61e`): epic-#2889 slice plan + salvage repair round 2.
