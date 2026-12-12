## What I tried
- Identified the ruff C901 error: `lifespan` function has cyclomatic complexity 12 > 10
- Extracted the optional background service startup logic into a new `_startup_background_services` function
- The helper function takes `settings` and `log` parameters, handles all try/except blocks for engine, agent roster, design service, scheduler, brief commit recovery, memory decay, and evolution
- Simplified `lifespan` to only handle critical path (foundation, session transport safety) and delegate to the helper
- Ran full validation: ruff check/format, mypy, vulture baseline, radon baseline, promotion surface, reachability, direct effects, route permissions, enumerations
- Ran full hive-conductor backend test suite (5327 passed, 121 skipped)

## What worked
- Ruff C901 error resolved: `uv run ruff check packages/hive-conductor/backend/main.py --select C901` passes
- All lint/format checks pass
- All quality gates pass (vulture 1196=1196, radon 124=124, promotion surface ok, reachability 75=75)
- All 5327 hive-conductor backend tests pass, including 6 lifespan-specific tests
- Mypy strict passes on all 1039 source files

## What didn't
- Nothing failed; the refactoring was straightforward and all validation passed

## What might work next
- The fix addresses the specific C901 complexity error that was blocking the CI gate
- The broader issue #2724 (certify external interaction production lifecycle) has other acceptance criteria that remain UNVERIFIED (hosted CI/UAT evidence, Entra/Google verification, etc.)
- This change only resolves the code quality gate; the release certification criteria AC4 remains owner-side BLOCKED per prior attempts