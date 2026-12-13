## What I tried
- Reproduced execution after sandbox spawn refusal in `packages/maistro-core/tests/factory/test_pack_lanes.py`. The regression calls `execute()` after catching the admission exception.
- In `packages/maistro-core/src/maistro/factory/pack_lanes.py`, cancel the created Run on spawn refusal and refuse dispatch without an active sandbox. CREATED → CANCELLED is a direct canonical transition; the child never ran.
- Updated the branch's existing `docs/testing/inventory-notes/auto-2826-2826-pack-driven-lanes-a-child-run-d821.md`.

## What worked
- `uv run pytest packages/maistro-core/tests/factory -x -q`: 101 passed; the regression now asserts the stored reason, sole transition, and zero runner requests.
- `uv run ruff check .` and `uv run ruff format --check .` passed. Scoped suite inventory matched 20912.
- CI-argument vulture scan: 1196 reviewed identities → 1196 findings, zero unclassified. No ledger edit justified.
- `node --test tests/ci/integration-scope.test.cjs`: 14 passed; this tests the checker, not the hosted head-SHA evidence.

## What didn't
- Before repair: `Failed: DID NOT RAISE PackLaneError`; the runner reported `termination_reason='pack execution completed'` despite spawn refusal.
- `rg -n 'PackLane\(' packages -g '!**/tests/**'` returned no matches. This repair does not provide a production runner or bind successful tool/model execution to a sandbox.
- The dispatch reports `integration-scope: in_progress`, not a failed specialized check. No successful hosted result or owner walkthrough supplied.

## What might work next
- Wire the governed child Attempt runner at the builders execution root to the selected sandbox backend, reusing the existing execution authority and ADR-093 mode floors.
- Prove streamed Invocation usage and SIGKILL recovery with a real pack/repo fixture, then run it through each named consumer and UI/Agent/API entry point.
