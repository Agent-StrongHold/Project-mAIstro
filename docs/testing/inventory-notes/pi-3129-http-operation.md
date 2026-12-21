---
inventory-delta:
  packages/maistro-core/tests: +31
---
# PI-3 HTTP operation — partial implementation

Salvages the existing compiler and fixture from previous interrupted attempts.
The 20 existing cases plus 11 route/header regression cases exercise the core
registration, canonical Attempt, core runner, policy, invocation ledger,
cancellation and guarded-client seams. The route/header cases all failed with
`DID NOT RAISE HttpOperationError` before the hardening and pass afterwards.

This is **not** proof of issue #3129 completion. The runner parity test is
explicitly named as such: it fabricates chat correlation and does not invoke
`hive-conductor/backend/services/chat_completion.py::_execute_tool`. Graph
execution uses an injected Attempt executor, not installed graph-node routing.
Invocation persistence uses the canonical in-memory store, not PostgreSQL.
Installation is via the public compiler API, not signed package installation.
These required integration cases remain UNVERIFIED, not skipped successes.

Accepted ADR-104 and ADR-081226-6b46 retain execution/effect ownership. This
slice adds no scheduler, Goal store, event authority or authorization service.
ADR-121926-e6f9 is Proposed, not an accepted portable descriptor contract; this
local fixture/compiler must not be represented as that contract's acceptance.

Focused command:
`uv run pytest packages/maistro-core/tests/extensions/test_tool_skill_http_operation.py -x -q`
(initially 20 passed; after route/header hardening 31 passed).
Full validation, exact revision, exclusions and unresolved gates are recorded
in the lane job's handoff and final report; no issue or parent closure claimed.
