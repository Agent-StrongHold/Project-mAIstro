---
inventory-delta:
  packages/hive-conductor/backend/tests: +28
  packages/maistro-core/tests: +41
  packages/maistro-rsi/tests: +2
---
# 2923-coverage-tests

Seventy-one tests added by commit `e9ba213e`, which covers the changed lines the
diff-coverage gate reported on pull request 2923. Only tests were added; nothing
was removed, renamed or moved between suites, so no compensating change is
hidden in these numbers.

`packages/hive-conductor/backend/tests` gains twenty-eight, across
`test_attention_projection.py`, `test_backlog_routes.py`,
`test_chat_brief_interview.py`, `test_chat_server_prompt_authority.py`,
`test_hunk_apply_and_seams.py` and `test_workshop_stream_and_evidence.py`.

`packages/maistro-core/tests` gains forty-one, across
`tests/builders/interactive/test_responses_callable.py`,
`tests/builders/test_attempt_retro.py`, `tests/cli/test_builders.py` and
`tests/workshop/test_library_file.py`.

`packages/maistro-rsi/tests` gains two, in `tests/test_local_loop.py`.
