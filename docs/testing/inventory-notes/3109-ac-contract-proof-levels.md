---
inventory-delta:
  tests/: +43
---
# 3109-ac-contract-proof-levels

Added `tests/test_ac_state_contracts.py` (+42 tests, 0 removed) covering issue
#3109 — per-criterion acceptance contracts and required proof levels in
`scripts/check_ac_state_impl.py`:

- Contract block parsing (fields, malformed blocks kept and flagged, duplicate
  blocks ambiguous, unquoting) and validation (missing entry point/outcome/
  required each named; kind floors — product/provider/tooling cannot require
  component proof; component kind may).
- Entry-point resolution against the shipped-surface census (`route:` live vs
  production-disabled vs unknown), real workflow doors, `module:`/`cli:`
  doors, test-tree refusals (mock-only-DI masquerade), unknown schemes.
- Proof ladder: unmeasured run caps at `declared`; measured passing evidence +
  bound negatives at a resolved door reach `shipped`; skip recorded and never
  discharged; never-ran evidence named; unbound evidence (mock-only DI fixture)
  and wrong doors cannot reach `shipped`; certification reported unverified,
  never awarded; component proof passes without a door.
- Scope scan (`pytest.mark.scope` decorators + module-level `pytestmark`)
  lifting component to integration.
- Contract mandate: touched criterion without contract refused; untouched
  legacy grandfathered; declared-unproven exemptions honored; weak proof below
  the declared requirement refused; relabeled criterion treated as touched;
  false-complete claim blocked.
- Evidence binding: contract revision moves with the contract (stale-SHA
  fixture) and is whitespace-order-stable; per-node outcome bindings including
  skips; candidate-tree sha recorded; criteria without contracts bind nothing.
- Outcome plugin: per-node outcomes with `skipped` and `error` distinct from
  `failed`; worst phase wins; failed call sinks the criterion once and for all.
- #3109 AC-6 pilot: the real #2703 interaction door resolves against the real
  shipped-surface census without activating deferred functionality; unresolved
  real-provider UAT reads as unverified; the legacy rung computation and the
  ratcheted counter set are unchanged.

Amended `tests/test_ac_outcome_plugin.py` (+1 test): the `_Report` fake models
the report phase (`when`), required by the plugin's new per-node outcome
recording, and one test pins the payload's `claims`/`outcomes` binding
fields.

AC markers on the evidence/negative tests declare SPEC-122126-3109 AC-1..AC-6,
so the measured `--run-tests` session binds each criterion's contract to
executed node outcomes.
