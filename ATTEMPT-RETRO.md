## What I tried
- Created fusion graph seed (`packages/maistro-core/src/maistro/graph/seeds/fusion.py`) implementing the 6-stage Best-of-N fusion contract from issue #2827
- Implemented 6 new node types for each fusion stage:
  - `fusion.fan_out` — Spawns N lane child Runs on private git worktrees
  - `fusion.test_run` — Runs tests for each candidate in isolation
  - `fusion.judge` — Blind judge with per-file provenance (anonymized candidate IDs)
  - `fusion.propose` — Creates ranked proposal with diffs and test results
  - `fusion.decide` — HITL node for per-file/hunk accept/reject via Attention
  - `fusion.merge_back` — Applies accepted hunks to target branch as canonical Run
- Registered all nodes in `packages/maistro-core/src/maistro/graph/nodes/__init__.py`
- Added fusion seed to `SEEDS_BY_USE_CASE` under `factory_fusion`
- Added tests for seed validation, node registration, and graph structure
- Fixed linting (ruff) and type checking (mypy) issues across all new files

## What worked
- All 6 fusion nodes register successfully and appear in `list_kinds()`
- Fusion seed validates cleanly through `dag_validator` (0 errors)
- Graph structure is correct: 6 nodes, 5 sequential edges, proper categories and replay semantics
- All existing tests pass (837 node tests, 20 dag_validator tests, 8 idempotent conformance tests)
- New tests pass (11 fusion-specific tests)
- Ruff checks pass with `--fix` applied
- Mypy type checking passes with `--ignore-missing-imports`

## What didn't
- Full end-to-end execution test not implemented (requires durable run store setup and git worktree infrastructure)
- Judge node uses mock LLM response (real `llm_router` integration pending)
- Fan-out node worktree creation uses `subprocess.run` for git commands (could use a proper git library)
- Merge-back node conflict resolution raises exceptions that need proper handling in the graph flow

## What might work next
- Implement integration test with `InMemoryDurableRunStore` to verify full graph execution
- Add real LLM router integration for `fusion.judge` node
- Implement the "pack-driven lanes" prerequisite (#1049, #2807) for proper lane graph loading
- Add per-file provenance tracking from judge through propose to decide/merge-back
- Implement crash recovery tests for mid-fusion process termination
- Add inventory note for new tests per testing guidelines