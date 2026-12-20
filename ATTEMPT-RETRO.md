## What I tried
- Driver checks at start head 62b9fbdcf7d8: all 5 green (ruff, format, 45 catalog tests, suite inventory) — see /home/dev/maistro/jobs/f0bc09bbe9304bc9a10f780097a2f97a/check-*.log.
- Develop sync repair (the "develop sync conflict preserved" block): fetched origin; origin/develop moved b186f8b8f5 -> 0857318467 (40 commits). Merged into branch, resolved 6 conflicts: uv.lock (4 pyobjc marker-churn blocks -> develop side; catalog entries intact), docs/testing/inventory/baseline.json (develop compacted counts 21404-core etc. + re-added `packages/maistro-catalog/tests: 0`; our note slugs NOT folded), quality/reachability-baseline.json + stale-baseline-inventory.json (develop side, then re-derived), tests/fixtures/ci_quality_obligations.json (xenon step digest recomputed from MERGED quality.yml: caecfdf1…), ATTEMPT-RETRO.md (kept lane file; develop deleted it). Merge commit bacb99929b.
- Sanctioned capture on merged tree: `uv run python scripts/capture-baseline-provenance.py --mode capture` -> 1698 production modules (develop 1693 + 5 catalog), ZERO unreachable rows added/lost vs origin/develop; commit 57534214d3. `--mode verify` reproduces.
- Full gate battery on merged tree (details in What worked).
- Simulated freeze: `check-m1-convergence-freeze.py --base 0857318467` rc=1 (needs label); `--exception` rc=1 (missing 4 body markers — read from GITHUB_EVENT_PATH/M1_CONVERGENCE_EXCEPTION_PLAN); with markers via env -> rc=0 "no unapproved new architecture island".

## What worked
- Merge resolution first-pass clean: `uv lock --check` OK (467 pkgs); `uv sync --locked --extra dev` OK; `ruff check .` + `ruff format --check .` clean; catalog 45/45.
- Ledgers green post-merge: vulture 1256=1256 (CI-exact args), radon 122=122, xenon blocks 122<=122 / modules 0 / average 0 (after `uv pip install xenon` — not in venv by default), reachability 1698/78, stale drift + capture-verify OK, dependency-namespaces OK.
- `check-suite-inventory.py` full tree: 22 suites match merged baseline (catalog 45 via notes deltas; formal/: 738).
- tests/test_ci_quality_split.py + test_complexity_gate_scope.py: 101 passed (obligations fixture matches merged quality.yml).
- Formal conformance locally: oracle-independence rc=0 vs base 0857318467; fresh pg18 db maistro_test_v14 (alembic head 080) -> `pytest formal/models/ --timeout=300 --hypothesis-seed=0` = 738 passed in 99.89s; extension_lifecycle_proof.py 13/13 stages, 62/62 checks, rc=0.
- Wheel gate: 13 wheels built, verify-wheel-imports.py --dist --python 3.12 all import clean.
- Catalog package byte-identical across merge (`git diff 62b9fbdcf7d8..HEAD -- packages/maistro-catalog` empty).

## What didn't
- `uv sync --locked --extra dev` uninstalls maistro-evolve/maistro-formal-models (develop changed workspace membership) -> formal/models collection died `ModuleNotFoundError: No module named 'maistro_evolve'`; fixed by mirroring CI: `uv pip install -e formal/ -e packages/maistro-evolve`. formal/ ships no importable module by design (deps-only distribution).
- Local maistro-postgres uses a different password than CI's maistro/maistro — read POSTGRES_PASSWORD from `docker inspect`.
- formal-conformance on PR #2873 still fails at the "Enforce M1 convergence freeze" step: exit 1 without the `m1-convergence-exception` label, and exit 1 with it until the PR body carries the 4 markers (Architecture rationale / Canonical owner / Disposition owner / Retirement/convergence path). GitHub-side state; workers cannot mutate it.

## What might work next
- Supervisor (GitHub-only): add label `m1-convergence-exception` to PR #2873 AND append the 4 markers to the PR body. Verified in-tree that this yields exit 0 (simulated via M1_CONVERGENCE_EXCEPTION_PLAN + --exception).
- All other formal-conformance steps re-proven green on merged head; merge-queue re-evaluation should pass once the freeze clears.
- Cross-package wiring still owned by open #2861 (ext-sdk CAPABILITIES has no catalog.* refs); shell rendering by #2862. Catalog refs pinned exact-dict in packages/maistro-catalog/tests/test_catalog.py.
