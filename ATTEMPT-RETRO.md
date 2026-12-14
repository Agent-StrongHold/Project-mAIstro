## What I tried
- Froze scope to #2876 at c8580af36f; inspected dispatch evidence, workspace submission tests, LocalTaskBackend, TaskQueue, PG fixtures, and accepted runtime-contract ADR-081426-1f7c.
- Added ISSUE-2876-NOTES.md with executed results, replay command, and acceptance gaps. No production code or tests changed; no inventory delta.
- Ran `uv sync --locked --extra dev`, named-file tracing, bounded full-hive tracing, and combined named-test/live-PG tracing with asyncio debug, tracemalloc depth 25, coroutine-origin depth 25, and runtime/unraisable warnings as errors.
- Ran `uv run ruff check .` and `uv run ruff format --check .`.
- Replaced this pre-existing, unrelated #2827 retrospective; original preserved in starting commit c8580af36f:ATTEMPT-RETRO.md.

## What worked
- Named workspace submission file: 19 passed in 83.38s; /tmp/2876-named-trace.log.
- Dedicated scratch DB issue2876_trace_80d5479b on maistro-2876-pg:5499 migrated through 076; combined foreign-task + two live-PG admission suites: 6 passed in 42.57s, no skips; /tmp/2876-pg-trace.log.
- Ruff check and format check both exit 0 (8011 files formatted); /tmp/2876-ruff.log and /tmp/2876-format.log.
- Preserved the no-speculative-asyncpg-change constraint; targeted runs did not reproduce Connection._cancel.

## What didn't
- Full hive tracing did not finish: 900-second timeout with kill escalation returned 137. Summary: "4 failed, 487 passed, 22 warnings in 872.83s (0:14:32)"; /tmp/2876-full-hive-trace.log.
- Two unrelated failures captured "RuntimeWarning: coroutine 'Agent._deny_unauthorizable_tool' was never awaited" at agents/base.py:1011. Other failures: scan HTTP "assert 503 == 413" after time-budget expiry, and million-row fixture writer timeout. Not repaired outside scope.
- No Connection._cancel allocation traceback captured; therefore no justified production repair or new regression test.
- No check-*.log files supplied in the job directory. Supplied historical retros concern fusion #2827, not this issue; their verification claims are not acceptance evidence.

## What might work next
- Run full hive with the documented tracing command and a much larger budget on an idle runner; 25-frame allocation tracing is expensive even for the named file.
- Obtain the exact original #41 battery order and shutdown conditions rather than guessing from test names.
- If necessary, locate the failing neighborhood with cheaper allocation tracing, then replay it with 25 frames; never filter away the warning or modify production asyncpg paths without its trace.
- Preserve scratch DB and logs for follow-up. Verdict BLOCKED: reproduction and allocation-level fix remain unverified.
