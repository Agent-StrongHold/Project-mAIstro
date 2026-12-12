## What I tried
- Independent verification of all 5 acceptance criteria for #2830 at head c275302c58 (no check-*.log files existed in the job dir, so every check was run here).
- Walked the production paths: pack_proposal.py (promotion gate, contract schema parity vs services/rsi_activation.py, journal/recovery), gateway.py/free_router.py/autorun.py migrations onto `execute_model_chat`, cli.py `recover-proposals` wiring.
- Ran CI-exact gates: `RATCHET_BASE_REV=origin/develop uv run python scripts/check-model-egress.py` (+ merge-base b5f8b725a95f), check-vulture-baseline.py `packages/*/src --min-confidence 60 --exclude '*/third_party/*'`, check-radon-baseline.py, check-reachability.py + provenance/dispositions, check-promotion-surface.py(+provenance), check-suite-inventory.py, check_enumerations.py, check-design-model-egress.py, check-merge-markers.py, check-backlog-consistency.py, ruff check/format.
- Ran `uv run pytest packages/maistro-rsi/tests -q`; verified suite delta vs merge-base via a throwaway worktree (worktree removed, nothing discarded).
- **Repair (evidence-based):** smoke-running `recover-proposals` without `--json` crashed: `KeyError: 'run_id'` — `cli.py:_recover_proposals` reused the RSI-cycle `_print_summary`. Fixed with a recovery-shaped `_print_recovery_report`; added regression test; inventory note corrected +23 → +24.
- Updated ATTEMPT-RETRO.md; committed.

## What worked
- Full suite: **1926 passed, 4 skipped** after the fix (was 1925 before).
- model-egress gate green on both base revs: 13 physical callers, **0 in maistro-rsi**; direct-effect inventory matches (46 sites, 0 rsi).
- vulture 1196→1196, radon 124→124, reachability 75 unchanged, suite-inventory consistent with note delta +24.
- AC-2/3/4/5 proven by TestPromotionContractAndEvalRefusals (6), TestMidRunCrashRecovery (5), TestTelemetryRefineryAndAuditTrail (2), TestDeferredRsiRoadmapDecisionUnchanged (1) — all meaningful (fail-closed refusals, byte-identical target after simulated kill, JSONL chain break detection, AST-pinned conductor default).
- CLI smoke test passes on both output paths after fix.

## What didn't
- First CLI smoke run failed exactly as quoted: `KeyError: 'run_id'` (cli.py `_print_summary`) — the existing CLI test only exercised `--json`, so the crash was invisible to the suite until this round.
- `uv run python -m maistro_rsi` fails in a fresh worktree venv (`No module named maistro_rsi`; cli.py also imports maistro_evolve which CI installs separately) — tests work because root pyproject adds rsi/evolve srcs to pytest pythonpath.
- No `check-*.log` files in job dir despite prompt reference; deterministic checks were absent, so all were executed locally.
- mypy stub gaps in maistro-rsi remain (package is outside the AGENTS.md typecheck target list; not a CI gate).

## What might work next
- Owner walkthrough of `recover-proposals` + promotion gate with a REAL operator-recorded activation contract file (synthetic-contract tests + schema parity test cover the mechanics; real-file walkthrough remains owner-side).
- Retire `local_loop.py` + `maistro_bootstrap.builders` callers onto pack_proposal in a dedicated PR (per running consensus).
- Branch is based on b5f8b725a9; origin/develop gained 5eb6553 (turing dormancy #2819, zero file overlap with this branch) — integrate at merge time, no conflict expected.
