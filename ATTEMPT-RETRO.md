# ATTEMPT-RETRO — L2870 (#2870) repair round at `866b8e232d` (develop sync `0d811a2355` + coverage-gate fix + Gate C local proof)

## What I tried

- **Resolved the preserved develop-sync conflict (the named previous block)**: merged `origin/develop` `0d811a2355` (#2897 run-scoped approval decision: `governed_invocation.py` guard, ADR-121426-1c9d, +4 maistro-core tests) — single `ATTEMPT-RETRO.md` conflict resolved L2870-primary with the develop-side #2886 round as a labeled appendix → `6749bd23b3`. `git diff --numstat origin/develop -- quality/` = 30+/0− (only the branch's shipped-surface-truth classifications); suite-inventory baselines identical to develop (maistro-core/tests 11524 incl. its +4; hive 2937).
- **Pulled the hosted failure logs for both failing legs** (read-only `gh api .../actions/jobs/<id>/logs`):
  - **Coverage gate** (`job 151893149429`): not the producer/floor paths — it failed at `scripts/check-diff-coverage.py coverage.xml --base 5fe850ae09…` with `FAIL: 4 file(s) below the diff-coverage floor`: `routes/evolution.py` 83.7% (uncovered 221, 229, 237-240, 270), `services/attention.py` 85% (127, 128, 134), `services/evolution.py` 75% of 36 changed branch arcs (partial at 48, 1047, 1123, 1142, 1197, 1211, 1240, 1248, 1264), `services/evolution_graph.py` 80% (uncovered 2554).
  - **Gate C** (`job 151879656117`): `install.sh` died ~7 s in at `docker compose up -d --build` with `failed to copy: read tcp 10.0.128.148:60470->185.199.110.154:443: read: connection reset by peer` — a transient runner-side image-pull network reset; `compose ps` showed an empty stack. No code failure; nothing to fix in the diff.
- **Fixed the coverage gap with real-path tests, not ledger edits** (`866b8e232d`, +9 IDs, note `docs/testing/inventory-notes/2870-diff-coverage-degenerate-paths.md`): route failure mapping (snapshot listing, anonymous approve-all 403, unstarted 503 ×2, absent-stack 404), Attention silence on broken reads + foreign-workspace stacks, blank-workspace principal refusal, degraded-owner honest absence (KeyError/[]), workspaceless head recovery, correction-carrying gate reason, and the stacked pack cycle's `post_terminal_child` provenance through production `run_canonical_pack_search_cycle` with `parent_run_id`. All markers reuse declared ADR-113026-8c41 criteria (AC-10/11/14/20/21/22/23); no ledger rows touched.
- **Proved the fixed gate with CI's own argv**: full hive suite `uv run coverage run --append --branch --source=packages/hive-conductor/backend -m pytest packages/hive-conductor/backend/tests --timeout=30 -q` → **5450 passed, 124 skipped** (was 5441); `uv run coverage xml` + `uv run python scripts/check-diff-coverage.py <xml> --base 0d811a2355…` → **ok, exit 0** ("every measured file this change touches is at or above 90% lines / 80% branch arcs"). Against the old base `5fe850ae09` the only remaining name is `governed_invocation.py` — it is develop's own commit, absent from the hive producer's roots and from the diff vs `0d811a2355`.
- **Proved Gate C locally on this head** (host ports free this round; the 3-day stack now binds 18000/18105): sanctioned `docker-compose.override.yml` (#405 mechanism, later removed) renaming containers + `!override` port remaps; `MAISTRO_PORT=18001 HIVE_PORT=18106 ./install.sh --skip-wizard --no-cli --no-open` → full documented install path, engine **healthy**, conductor **healthy**; Gate C's own assertions on the mapped ports: `/health/live` ok, engine `/health/ready` ok, hive `/health/ready` ok, `alembic_version` = `076` (pattern-checked); digest recorded (`sha256:9f70afa05d…`); `docker compose down -v --remove-orphans` teardown rc=0.
- **Acceptance-state with CI's exact argv** (dedicated pg `maistro-2870-pg2` :5488, `alembic upgrade head`, `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate 0d811a2355…`): **EXIT=0** — criteria mandate "every criterion this change declares is proven", chain mandate clean, decision mandate "closed with owned evidence: 1"; ratchet passed.
- **Battery**: ruff check + format clean (8026 files); vulture CI argv `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` = 1195 findings = 1195 reviewed identities, `check-vulture-baseline.py` exit 0; driver's 5 evolution files 118 passed; post-merge maistro-core capabilities 947 passed/10 skipped.

## What worked

- Reading the hosted job logs via the read-only API turned "unknown failure" into two exact root causes; only one of them was a code gap.
- The coverage fix is degenerate-path pinning of shipped branches — exactly what the diff gate demands — and the two truly unreachable arcs (1047, 1264) are documented in the inventory note instead of faked with mocks.
- The host port conflict that blocked every prior round's e2e/Gate C proof is gone (the other lane's stack remapped to 18000/18105), so Gate C finally got a first-hand local proof on the exact head.

## What didn't

- Arc `services/evolution.py:1047` (blank-workspace principal refusal inside `_resolve_cadence_actor`) is unreachable through real paths: `InMemoryProjectScopeStore.create_root` refuses whitespace ids, so no scope row can exist for a blank workspace; the same for the defensive recheck at `1264`. Forcing them would mean mocking the guarded condition — testing the mock. Documented, not faked.
- Hosted-only legs (`hive-conductor-e2e`, `e2e-ui`, the merge-queue re-run itself) remain unprovable from this environment by definition.

## What might work next

- Hosted merge-queue re-run on `866b8e232d`: the two named failing legs are root-caused and addressed (coverage fixed + proven locally with CI's argv; Gate C was a transient runner network reset, and the identical install path + assertions pass locally on this head). Gate C's only residual risk is another transient runner reset, not the diff.
- #2828's durable decision-stream store and #804's canonical delegation record remain the two recorded follow-ups (no behavior change expected).

---

## Appendix — develop-side rounds (full text in git history)

### #2889 wallet-balance-model repair round 3 (origin/develop `2d35c37280`, lane auto-2889)

**What I tried**

- Snapshot: one item — the lane's branch at `c41c0564ea` (slice 1 + the replay fix), mid-merge with `origin/develop` `330ca84812` (#2898 stale-baseline gate), one conflicted file. Resolved `ATTEMPT-RETRO.md` (this lane primary, L2884 appendix), committed the merge `21ff9fc51a`; `git diff --numstat origin/develop -- quality/` = 0 rows, vulture baseline byte-identical.
- Did not trust the earlier "ruff ✓ / gates ✓" retro: it was written at `715ed8eacd`; the fix commit `c41c0564ea` was never validated. Re-ran every gate with the argv grepped from `quality.yml` / `vulture-ratchet.yml` / `ci.yml`, `RATCHET_BASE_REV=origin/develop`.
- Three real failures, all introduced by `c41c0564ea` or by landing a new production module under the just-merged #2884 gate (fixed in `28fbc3e8bd`): `ruff check .` I001 in `tests/agents/_coin_ledger.py`; `ruff format --check .` on `test_wallet_balance.py:570`; `capture-baseline-provenance.py --mode verify` FAIL `_generated_from is '1628 production modules', walk says '1629'`; `check-suite-inventory.py` DRIFT `expected 21126, collected 21128`.
- Reachability baseline re-derived with `capture-baseline-provenance.py --mode capture` (never by hand). A `--only quality/reachability-baseline.json` capture DROPS the other two inventory rows — caught by row-count diff against `origin/develop`, not taken; the full capture keeps 3 rows and moves one digest.
- Inventory note `2889-wallet-balance-model.md` +31 → +33 (+27 → +29): the fix commit added the overflow-refusal and replay-recovery tests without a note.
- Environment parity mattered: `uv sync --locked --extra dev` leaves `maistro_bootstrap` unimportable (mypy `import-not-found` is environmental) and ships no `pyright`/`xenon`; CI's `--all-extras` + `uv pip install pyright xenon` made the gates real.

**What worked**

- Merge resolution + ledger check: `git merge-base --is-ancestor origin/develop HEAD` true; quality/ numstat vs develop after repair = exactly `1 1 reachability-baseline.json`, `1 1 stale-baseline-inventory.json`.
- Green with CI argv at `28fbc3e8bd`: ruff check/format (8033 files); vulture 1195→1195 exit 0; ratchet-provenance (60 consumers) + shipped-surface-truth exit 0; reachability 1629/75 (unreachable multiset identical to develop); stale-baselines ok 3; capture `--mode verify` ok 3; promotion-surface ok; suite-inventory 21128 ok; radon 124→124; xenon 124 blocks = baseline, 0 module/average; mypy --strict 927 files clean; pyright 22 ≤ baseline 23, 0 in slice files; interrogate 60.9% ≥ 46; diff-coverage ok (`types/wallet.py` 47/47, `protocols/coins.py` 29/29 lines, 0 partial branches); doc-links, test-duplicates, backlog, branch-independence, workflow-inventory, model-egress/direct-effects, merge-markers all exit 0.
- Behavioral acceptance through the public `maistro.protocols` path: `PrincipalBalance` fields exactly the 5 named; allocate carves 5000 of 10000 and debits the parent exactly, cap derives; transfer replay returns the original receipt and moves once; view attenuation, foreign cap and unknown principal each refuse with the documented exception. Suites: slice + fitness 46 passed; `packages/maistro-core/tests` 19687 passed / 1432 skipped / 9 xfailed (19 min); root `tests/` 7377 passed (16 min, includes #2884's production-tree verify test, which the re-capture fixed).

**What didn't**

- `capture-baseline-provenance.py --mode capture --only quality/reachability-baseline.json` → `git diff --stat`: `quality/stale-baseline-inventory.json | 22 +--------------------` (the model-egress and golden-manifest rows vanished). Re-ran the full capture; the inventory then differed from develop by one sha256 only.
- Before the all-extras sync: `uv run mypy --strict packages/maistro-core/src` → `Cannot find implementation or library stub for module named "maistro_bootstrap.cli"`; `uv run pyright` → `Failed to spawn: pyright`; xenon likewise. Not code defects — the local venv lacked what CI installs.
- Not run: `check-ac-state.py --run-tests --ratchet` and the PostgreSQL/MinIO coverage producers (need services); the diff-coverage figure above rests on the maistro-core producer alone, which exercises every touched src file.

**What might work next**

- Slice 2 (`subagent-wallet-spawn`): hand the spawned agent `PrincipalWallet(ledger, child_id)`; keep `maistro.types` a leaf (promotion closure) and add any AgentSpec field without importing from `protocols/*` inside `types/*`.
- Any slice that adds a production module must end with `capture-baseline-provenance.py --mode capture` (full, not `--only`) and a row-count diff of `quality/stale-baseline-inventory.json` against the base — the #2884 verify step fails otherwise.
- Record the inventory-note delta in the same commit as any test change; `c41c0564ea`-style follow-ups are exactly where the +2 slipped.

Appendix — earlier retros on this file, full text in git history: slice-1 implement round (`715ed8eacd`, what the slice built and why `maistro.types` stays a leaf) and the L2884 round-2 retro (on `origin/develop` `330ca84812`).
