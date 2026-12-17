---
inventory-delta:
  packages/hive-conductor/backend/tests: +15
  packages/maistro-core/tests: +125
---
# 2923-workshop-builder

One hundred and forty tests for the Builder: the agent that does the coding work
the Workshop admits, and the worker that runs it. All are new files; nothing was
removed or moved between suites.

`packages/maistro-core/tests` gains one hundred and twenty-five, in
`tests/builders/`:

- `test_vcs_git.py`, twenty-four: the version-control protocol's git backend.
- `test_folder_sandbox.py`, fourteen: file tools confined to one folder.
- `test_builder_loop.py`, forty-six: the loop, its tools, subagents and graphs,
  and its limits.
- `test_builder_authority.py`, twenty-four: the signed grant and the host key.
- `test_builder_run.py`, seventeen: one Builder Attempt, from grant to evidence.

`packages/hive-conductor/backend/tests` gains fifteen, in
`test_workshop_builder.py`: the worker claiming and running an admitted Workshop
Run against the real run store, event bus, backlog, grant and git.
