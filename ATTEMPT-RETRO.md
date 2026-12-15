# ATTEMPT-RETRO — #2889 wallet-balance-model slice (auto-2889-2889-wallet-balance-model-1 @ 09ad85d61ee5)

## What I tried
- Read the epic + all 21 comments from dispatch-context.json; ADR-100826-c0e1 (CoinLedger), ADR-120826-2711 (commercial ownership — the binding constraint), ADR-027/023; the decomposition slice plan (`docs/planning/epic-2889-slices.md`, slice 1 = mine).
- Implemented slice 1 (`wallet-balance-model`, P0): new `maistro/types/wallet.py` (`PrincipalBalance` with the 5 acceptance fields, `WalletAllocation`, shared guards, `is_derived_cap_ref` chain predicate); extended `CoinLedger` in `protocols/coins.py` with `get_balance`/`transfer`/`allocate` + a scoped `PrincipalWallet` view; extended the conformance suite with the 3 named rules (`balance-nonnegative`, `transfer-atomic`, `allocation-subset-of-parent`) + 4 deliberately-broken adapters that fail named; new `test_wallet_balance.py` (arithmetic, concurrency by exact success counts, chain integrity, facade attenuation). Reference adapter + wallet fixture moved to `tests/agents/_coin_ledger.py` (the `_harness.py` pattern).
- Reverse-engineered four gates before designing: vulture (identity ratchet, new findings unbankable → zero-new-findings design), promotion-surface (new closure members fail), reachability, diff-coverage (protocol `...` bodies are coverage-free — verified empirically).
- Validation: ruff check/format ✓; mypy strict (only the pre-existing `maistro_bootstrap.cli` stub miss); vulture gate with CI args ✓ 1195→1195; promotion-surface + provenance ✓ 467=base closure; reachability ✓ 75 unchanged; radon ✓ 124→124; xenon (CI scope) ✓ no new blocks; pyright ✓ 24 pre-existing errors, none in my files; full `packages/maistro-core/tests` 19,666 passed (one environmental failure: `reference_greeter` editable missing — fixed by `uv pip install -e extensions/reference-greeter`, 23/23 then); suite-inventory note `2889-wallet-balance-model.md` delta +31, gate ✓.

## What worked
- Empirical gate mechanics beat guessing: I tested vulture's name-matching (global across the scan; `__all__`, attribute loads, dunder whitelists) and coverage's treatment of `...` stubs in scratch dirs before writing code — the design landed with zero new vulture findings on the first real scan.
- ADR-120826-2711 read carefully: engine owns the seam + conformance; the durable ledger and the deposit/root-creation seam stay Stronghold's, so the reference adapter stayed in tests and `open_principal` was deliberately NOT added to the protocol; roots come from the suite's fixture convention.
- The promotion-surface closure explosion (types/__init__ → wallet → TYPE_CHECKING coins → protocols/__init__ → 328 modules) was diagnosed by BFS-parent tracing and fixed by keeping `maistro.types` a leaf layer: wallet exports reverted out of `types/__init__.py`, facade moved beside the protocol in `coins.py`, re-exported via `protocols/__init__.py` (not closure-reached).

## What didn't
- The driver's promised `check-*.log` files are absent from the job directory (only dispatch-context.json / events.jsonl / manifest.json / state.json) — all deterministic checks were re-run locally with CI's exact arguments instead (grep'd the workflows; the checker defaults scan the wrong scope — AGENTS.md's warning was load-bearing).
- The slice plan's file `types/wallet.py` holding the in-memory adapter and my first placement of `PrincipalWallet` there both failed gates; the plan also never mentions the vulture/promotion constraints. Deviations are documented in module docstrings and the inventory note.

## What might work next
- Slice 2 (`subagent-wallet-spawn`) wires `PrincipalWallet` into the spawner/factory and adds `wallet_allocation` to AgentSpec — the view already loads cleanly and its attenuation refusals are pinned; it must keep `maistro.types` a leaf and avoid importing new modules from closure-reached files (protocols/*, agents/* are outside the promotion closure; types/* is inside it).
- Slice 3 wires the charge path to the subagent principal (charge→balance debit) and adds the pre-admission gate OUTSIDE `runs/admission.py` per the fitness gate; `check_commercial_ownership_boundary` will verify.
- When landed, re-run `check-promotion-surface.py` and the vulture gate at the merge base — both ratchets read the trusted base, and a rebase across other wallet slices could surface cross-lane closure edges.

---

# Appendix — other lanes' retros preserved from the develop merge (330ca84812, L2884 round 2)

# ATTEMPT-RETRO — #2884 implement round 2 (L2884): capture tooling + production inventory + CI wiring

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
