# Attempt retrospective — lane L2982 (issue #2982, capability attenuation delegation)

## What I tried
- Recovered the slice scope from git history: `docs/planning/epic-906-slices.md` was retired in `72cb96dd27`; read it via `git show 574e7ddd04:...` and implemented Slice 2 `capability_attenuation_delegation` exactly per its 4 acceptance criteria.
- New wrapper `packages/maistro-core/src/maistro/security/sentinel/attenuation.py`: `AttenuatingDelegationAuthority` (wraps any `DelegationAuthority`, sync or async inner; refuses when the effective envelope exceeds the caller's own actions; pass-through refusals verbatim; fail-closed on unresolvable caller envelope) + `permission_table_caller_actions` reference resolver using shipped `AuthContext.can_use_tool` semantics.
- Exported the three names from `sentinel/__init__.py`; no changes to `delegation.py`, `delegation_durable.py`, `Agent`, `Sentinel`, or `A2ABroker` (wrapper sits under existing consultation points, covering both `Agent._delegate` and the remote broker path).
- New tests `packages/maistro-core/tests/security/test_delegation_attenuation.py` (21 tests) + inventory note `docs/testing/inventory-notes/2982-capability-attenuation-delegation.md` (+21).
- Validation: targeted pytest, full security+a2a suites (1919 passed), ruff check/format, canonical mypy (1286 files), `check-suite-inventory.py`, `check-doc-links.py`, `check-backlog-consistency.py`. Mutation check: disabled the escalation check — exactly the 5 escalation tests failed; restored.

## What worked
- One-shot context extraction from `dispatch-context.json` + `git show` of the retired slice plan; zero GitHub API calls.
- First-run test pass; the deliberate mutation proved the 5 escalation tests detect the regression (5 failed, 16 passed with the check off).

## What didn't
- `check-suite-inventory.py` exits 1 locally: 6 pre-existing environment-gated collection errors (`extensions/reference-*`, `maistro-ext-harness`); not caused by this diff (`packages/maistro-core/tests` row printed ok at 22563 with the +21 delta aggregated). CI runs the gate with services up.
- First broker test draft asserted `result.task.metadata` but `DelegationResult` carries no task; fixed by capturing `A2ATask` in the invoker. First in-process resolver test had a grant wider than the caller envelope (would refuse); corrected the grant to `read_file`.

## What might work next
- If a GRADUATE decision is taken, wire `AttenuatingDelegationAuthority` around `_wire_delegation_authority` in `container.py` (one-line wrap) and route through the Sentinel/ADR-068 owners; production wiring is intentionally NOT in this slice.
- Reviewer: re-run `uv run pytest packages/maistro-core/tests/security/test_delegation_attenuation.py packages/maistro-core/tests/a2a/test_broker.py -q` and confirm the shipped delegation types are untouched (`git diff origin/develop -- packages/maistro-core/src/maistro/security/sentinel/delegation.py` is empty).
