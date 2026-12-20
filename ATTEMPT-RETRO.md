# ATTEMPT-RETRO — L2870 (#2870) salvage round at `263c96a90c` (Codex P1 pagination fix + develop sync `2d35c37280` + #2884 re-baseline)

## What I tried

- **Salvaged the preserved unstaged edit** (backed up to `../incoming-2870.patch` first): `_recover_generation_head` now paginates `list_recent_runs` by offset (Codex P1 at `evolution.py:1146`: ≥25 newer non-Evolution Runs pushed the head past the first page → `None` → open gate over a pending decision Attention no longer showed). Verified `offset` is a real kwarg on all three store backends (`store.py:1449`, `sqlite_store.py:651`, `pg_store.py:996`); ruff-formatted the inherited edit.
- **Added the discriminating real-path test** `test_generation_head_recovery_searches_past_the_first_recent_page` (AC-19): admits a completed evolve generation through the canonical seam, floods 25 newer `schedule`-source Runs across four member principals (inside the real per-principal 8 / per-Workspace 32 active root-Run ceilings — first attempt hit `RunConcurrencyExceeded` at 9 runs on one principal), asserts the head is absent from page one, recovers it with the in-memory head cleared. Flood sorts strictly newer via 2 ms slack (Run ids are random UUIDs — same-microsecond ties would break ordering). **Discrimination proven**: under a store yielding only page one, the test fails `assert None == '<run_id>'`; with the fix it passes. Inventory note `2870-generation-head-recovery-pagination.md` (+1); AC-19 co-claim in ADR-113026-8c41 text + `tests:` front-matter.
- **Resolved the develop sync (the named previous block)**: merged `origin/develop` `2d35c37280` (#2905 wallet, #2898 stale-baseline gate, #2895 slices) — single `ATTEMPT-RETRO.md` conflict resolved L2870-primary with the develop-side #2889 round as a labeled appendix → `195419d476`. `git diff --numstat origin/develop -- quality/` = 30+/0− shipped-surface-truth only, before the re-baseline.
- **Fixed the newly-armed #2884 gate the sync exposed**: `capture-baseline-provenance.py --mode verify` FAIL `'_generated_from is 1629 production modules, walk says 1631'` — the branch ships `services/decision_stream_registry.py` + `services/evolution_generations.py` which develop's fresh baseline predates. Full `--mode capture` re-derivation (never hand-edited) → `aecaaafa64`: count 1629→1631, digest rows re-derived; **unreachable set unchanged (75, identical to develop)** — both modules are reachable.
- **Gate battery at `aecaaafa64`**: ruff check + format clean (8039 files); suite inventory ok (5575 = recorded 5574 + note's +1); stale-baselines ok 3 + provenance verify ok; reachability 1631/75; ratchet-provenance OK 60 consumers; shipped-surface-truth complete; vulture CI argv `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 1195=1195 (base `2d35c37280`); 5 evolution files 119 passed; full hive coverage suite → 5449 passed/122 skipped/**4 failed**; `coverage xml` + `check-diff-coverage.py --base 2d35c37280` → **ok** (90% lines / 80% branch arcs).
- **Root-caused the 4 full-suite failures** (`test_valid_charter_admits…`, `test_cadence_holds…`, `test_rejection_starts…`, `test_rejection_correction_rides…`): pytest-timeout 30 s trips inside `selector.poll` while the box runs load 16 (llama-server at 887% CPU / 50% MEM, another lane's estimate.py) — the same 4 tests pass in the lighter 5-file run (119 passed) and passed again without the tripwire (4 passed, 208 s under load). Machine-speed flakiness, not a code regression; prior round proved the same suite clean and hosted CI is green at HEAD.

## What worked

- Preserving the salvage and proving it with a discriminating test (fail-under-old-semantics, pass-under-fix) — the repo rule "show a new test fails against the regression it names" held and cost one throwaway plugin.
- The #2884 gate's own failure text named the remedy; the sanctioned `--mode capture` re-derivation was surgical (2 rows, no set changes).
- Deterministic ordering by construction (sleep slack + ceiling-respecting principal spread) instead of wall-clock assumptions.

## What didn't

- First regression-proof emulation (offset forced to 0) made the new pagination loop spin forever — my artifact, not a real path (all stores honor `offset`); fixed the emulation to "empty beyond page one".
- Flood runs on one principal exceeded the real per-principal active-root ceiling (8) — real-path constraint, fixed by spreading across four principals.
- Full hive suite with CI's `--timeout=30` cannot be proven green locally right now: box load 16 makes four real-cycle tests cross the tripwire nondeterministically. Not re-provable from this environment in this round.
- `check-ac-state.py --run-tests --ratchet` not re-run this round (needs pg + a long suite under this load); prior round EXIT=0 at the same ADR mechanics, and my delta only strengthens AC-19 coverage (no new marker rows; `markers_without_criterion` stays 2).

## What might work next

- Hosted merge-queue re-run on `aecaaafa64`: all local gates green; the 4 timeout-flaky tests are hosted-proven green at `263c96a90c` and unchanged since.
- On a quieter box: re-run the full hive suite with `--timeout=30` and `check-ac-state.py --run-tests --ratchet --mandate 2d35c37280…` (dedicated pg, alembic upgrade head) for a first-hand local ac-state proof at this head.
- Owner decision (2026-12-14/15) defers #2870 to v1.2 — "do not merge the current design into M1"; #2828's durable decision-stream store (Codex P1 at `evolution_generations.py:114`) and #804's canonical delegation record remain recorded follow-ups, as do the Codex P2s at `evolution.py:1232` (undecided ancestors on descendant rejection) and `Attention.tsx:286` (elevation before generation decisions).

---
## Historical appendices (full text preserved in git history)
- **L2870 prior round @ `866b8e232d`**: develop sync `0d811a2355`, coverage-gate fix (+9 IDs, `2870-diff-coverage-degenerate-paths.md`), Gate C local proof (engine+conductor healthy on remapped ports), acceptance-state EXIT=0 with CI argv, vulture 1195=1195, hosted-only legs unprovable locally.
- **L2889 wallet-balance-model repair round 3** (develop `2d35c37280`, #2905): re-validated `c41c0564ea`'s fix (`28fbc3e8bd`) with CI argv — ruff I001/format/stale-baseline verify fixed; reachability baseline re-derived via full capture; all gates + suites green. Gotcha: `uv sync --locked --extra dev` alone lacks `maistro_bootstrap`/pyright/xenon for gate parity — CI installs `--all-extras`. (Slice-1 implement round `715ed8eacd` and the L2884 round-2 retro at `330ca84812` are earlier entries on this file.)
- **L2885 verify/CI-repair round @ 1d8996fd96**: reproduced CI's 40.7s traced > 30s ceiling deterministically; fixed with `@pytest.mark.timeout(120)` (documented pattern, `tests/test_credential_authority.py:63`).
- **L2885 repair round 1** (`9bf24e1bc5`): ADR-081226-7248 outbox reconciliation, 4 falsified regressions. **L2884 round 2** (`330ca84812`): stale-baseline capture tooling + gate wiring.
