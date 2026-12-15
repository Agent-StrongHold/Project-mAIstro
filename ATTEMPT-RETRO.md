## What I tried
- Frozen scope: issue #2866 at 9d5854aef1, base 09ad85d61e; bounded writer acceptance validation only.
- Initial git log/diff/status showed preserved implementation and clean tree; no incoming changes to salvage.
- Read AGENTS.md, accepted ADR-081226-69ee/9944, production pattern service/routes, meaningful adjacent tests and inventory notes.
- Inspected supplied dispatch snapshot; no check-*.log files supplied. No GitHub mutation or remote enumeration.
- Updated VALIDATION-2866.md and this retrospective only; no product repair invented, no inventory delta.

## What worked
- uv sync --locked --extra dev passed.
- uv run pytest on five backend pattern/registry/layout/composition/home route files: 200 passed, 2 warnings in 9.50s.
- uv run ruff check . and uv run ruff format --check . passed (8028 files).
- CI-exact check-suite-inventory.py, check-api-route-contracts.py, check-conductor-permission-matrix.py, check-route-permissions.py and check_enumerations.py passed; git diff --check passed.
- Mounted HTTP tests prove real workspace creation, canonical-store persistence, byte stability, authorization and honest missing-package refusal; no mocked module registration.
- Exact refs resolve; git merge-base shows shell head 9fbbb8cf0e8d absent from assigned base. Branch delta and tracked frontend grep prove no BookMaker-specific shell changes.

## What didn't
- Product DoD remains blocked: the actual BookMaker HTTP test asserts "422" and "canvas.studio" (test_workspace_patterns.py:724–732).
- Worksurface entities are explicitly deferred (workspace_patterns.py:59–68); AC-2 is PARTIAL, despite prior rounds' qualified PASS shorthand.
- AC-4 visual acceptance and finalized-PDF flow remain UNVERIFIED. Snapshot shows #2859 open/draft/unmerged and #2861/#2863/#2864/#2865 open.
- Initial guessed src/hive_conductor path read returned "ENOENT: no such file or directory"; resolved via find to backend/services/workspace_patterns.py, then inspected actual file.
- Prior cycles repeatedly validated unchanged code without supplying missing dependencies; another full battery cannot implement absent integrations.

## What might work next
- Resume when owning lanes land real shell and canvas/catalog/commerce registrations; do not fabricate registration in tests.
- Implement/verify worksurface materialization against the landed shell authority, then test actual BookMaker import, five approvals, finalized PDF and lossless export/re-import.
- Add real canonical-state visual regression against #2859 and obtain end-to-end evidence before claiming all acceptance criteria.

## Historical appendices (full text preserved in git history)
- **#2884 implement round 2** (`330ca84812`, develop side of this merge): stale-baseline capture tooling (`scripts/capture-baseline-provenance.py`), production inventory (`quality/stale-baseline-inventory.json`, 3 artifacts), CI wiring in `Quality / Reachability`, `check-ratchet-provenance.py` exceptions, 37 new tests; full battery green at `2fd7ea7b42` (reachability 75/1628, vulture 1195→1195 CI argv, root tests 7349 passed).
- **Earlier lanes' retros** (#2889 decomposition rounds, #2888 decomposition, L2886 approval guard): preserved in git history at `683040f48a` / `8bb5b86db7` / `08d1d18c98`.
