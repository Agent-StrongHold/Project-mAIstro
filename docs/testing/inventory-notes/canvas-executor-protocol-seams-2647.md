---
inventory-delta:
  packages/maistro-canvas/tests: +2
  packages/maistro-server/tests: +5
---
# canvas-executor-protocol-seams-2647

Issue #2647 read `executor.py`'s `scan_prompt`/`is_registered`/
`get_default_draft` as call-it-and-crash dead ends (the #2628 AST sweep
flagged them: plain classes whose bodies raised `NotImplementedError`,
with no overrides). The verified reality
(`docs/issue-2628-dead-ends-inventory.md`, row 4) is that those classes
were never instantiated — they existed only as constructor-parameter
annotations for injected dependencies, and the real implementations ship
in `maistro_server.canvas_runtime` (`GatewayModelRegistry`,
`WardenPromptScan`), wired through `composition.build_canvas_runtime`.

The fix makes the contracts say so formally: both are now
`@runtime_checkable` Protocols with `...` bodies — the repo's pinned
convention (`composition.CanvasModelRegistry`/`CanvasWarden`,
`protocols.py`), which the same #2628 sweep correctly excluded — so the
stub bodies are unreachable documentation and the classes cannot be
constructed at all. `composition.py` drops its `cast(Any, ...)` at the
seam; mypy now checks the structural conformance instead of an `Any`
hiding drift.

The seven new tests pin both halves. `packages/maistro-canvas/tests`
(+2): the contract classes refuse instantiation (the dead-end reading is
impossible, loudly) and an injected object satisfies them structurally.
`packages/maistro-server/tests` (+5): the production `GatewayModelRegistry`
and `WardenPromptScan` conform to the executor's contracts, and an
admission driven by those real objects resolves the default draft from the
gateway list, fails closed for a model not on it, and blocks a prompt the
real Warden detector rejects — all without dispatching generation. The
canvas-side shape tests fail against the pre-change plain classes (red
shown before the fix); the behavioral ones passed before and after,
pinning wiring that was already live — the #2311 E2E
(`test_canvas_scope_postgres.py`) exercises the same seam against real
PostgreSQL.
