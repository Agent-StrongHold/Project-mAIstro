---
inventory-delta:
  packages/maistro-core/tests: +71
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
(initially 20 passed; after route/header hardening 31 passed; after the
binding-authority repair and coverage repair 71 passed, module statement
coverage 100%).
Additional executed validation on the salvaged implementation plus route/header
hardening and validation-helper refactoring:

- `uv run pytest packages/maistro-core/tests/extensions -x -q`:
  1399 passed, 5 unrelated skips; no skips in the 31 HTTP-operation cases.
- `uv run pytest packages/maistro-core/tests/extensions/test_tool_skill_http_operation.py --cov=maistro.extensions.tool_skill.http_operation --cov-report=term-missing -q`:
  31 passed, module statement coverage 91% (below the 95% target).
  After the repair round: 71 passed, module statement coverage 100%.
- `uv run ruff check .` and `uv run ruff format --check .`: passed.
- `uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests`:
  passed, 22573 collected nodes, no duplicate evidence.
- CI-exact `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`:
  passed, 1256 identities, no added ledger entries.
- `check-radon-baseline.py`: initially four unbaselined C blocks; after extracting
  shared status validation, query-pair validation, secret-header validation and
  scalar conversion helpers, passed with 122 blocks and zero new debt.
- `check-security-inventory.py`, `check-promotion-surface.py` and
  `check-reachability.py`: passed. Security census updated to 39 pooled modules.

Unresolved authority questions also prevent release: `compile_http_operation`
does not itself verify a signed installation or negotiate an operation artifact
version. Caller-supplied effect correlation is not proof of an existing physical
Attempt. Production chat dispatch (`hive-conductor/backend/services/
chat_completion.py::_execute_tool` over `_TOOL_HANDLERS`) has no extension
catalog integration and no Run/Attempt correlation flowing into chat tool
calls, so "invoke from chat" remains UNVERIFIED at the production surface; the
name-based `ExtensionToolRunner` parity is core-level evidence only. The host
must close these integration gaps through existing owners, not a parallel
authority.

Repair round (same lane, later attempt): the handler previously captured the
compiled descriptor without revalidating the dispatch Binding. The registration
now carries a `validate_binding` authority contract that the canonical dispatch
seam (`invoke_extension_tool`) enforces on every entry point: a Binding whose
`config["http_operation"]` fragment is missing, narrowed, edited, or extended
beyond the compiled authority raises `BindingAuthorityError` before policy,
ledger, or transport. 11 refusal cases (altered origin/method/path, narrowed
secret reference, flipped json expectation, narrowed query mapping, widened
statuses, undeclared key, removed/replaced fragment) plus the runner-path case
and the serialization round-trip positive control cover it. The remaining
coverage gap (91% -> 100%) was closed with real behavioral cases: every
descriptor-contract edge refusal, every structured-conversion refusal and its
accepted forms, omitted-section defaults, `EnvSecretSource`, text-body
responses, and the URL-builder origin defense-in-depth guard.

Exact commit revisions and logs are in the lane job's handoff and final report;
no issue or parent closure claimed.
