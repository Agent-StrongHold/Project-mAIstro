# ATTEMPT-RETRO — #2884 stale-baseline drift primitive (L2884)

## What I tried
- Froze scope to #2884: scripts/check-stale-baselines.py, tests/test_check_stale_baselines.py, its inventory note, this retrospective, and docs/testing/2884-stale-baseline-handoff.md.
- Inspected git log --oneline -20 and git diff --stat at assigned HEAD c8580af36f; no incoming diff to salvage.
- Read repository instructions, dispatch issue body, adjacent gate/tests, golden manifest, ADR-083126-5e62 and ADR-082526-547c.
- Implemented explicit-input source-drift checks, not a fabricated provenance capture or competing authority.

## What worked
- uv sync --locked --extra dev passed.
- uv run pytest tests/test_check_stale_baselines.py -x -q: 19 passed; CLI runs against tiny real repositories, not monorepo worktree fan-out.
- uv run pytest tests/test_check_stale_baselines.py tests/test_check_suite_inventory.py -x -q: 107 passed after dev sync.
- uv run ruff check . and uv run ruff format --check . passed on the repaired files/tree.
- uv run python scripts/check-suite-inventory.py --show parsed the +19 delta; no full collection claim.
- Preserved quality ledgers, grants, workflows, and execution model unchanged.

## What didn't
- Initial format check: "1 file would be reformatted, 8012 files already formatted"; fixed the two reported long lines.
- Capture-tool lookup: "rg: scripts/*golden*: No such file or directory (os error 2)"; did not guess a tool path or invent a capture.
- No check-*.log files exist in the assigned job directory.
- Supplied prior retrospectives describe #2827 fusion, not #2884; their claims cannot establish acceptance here.
- Full inventory, capture authentication, first-three registration and PR CI integration remain unimplemented. Candidate hashes alone do not authenticate capture.

## What might work next
- Continue from this committed primitive; use docs/testing/2884-stale-baseline-handoff.md as the explicit acceptance ledger.
- Inventory current production consumers/capture tools, resolve golden v2 availability, and review transitive derivation scopes.
- Add trusted-base registry and independently replayable real capture adapters before wiring required PR CI; do not hand-repin v1 or weaken grants.

## Historical appendices (full text preserved in git history)
- **#2827 repair round 7 (L2827)**: preserved at `c8580af36f`.
- **#2888 decomposition lane (auto-2888-2888-decomposition)**: preserved at `5fe850ae09`; its product (epic-2888 slices docs) merged into this branch by the develop sync.
