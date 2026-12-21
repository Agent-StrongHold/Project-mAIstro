---
inventory-delta:
  packages/maistro-turing/tests: +12
---
# 2989-self-write-guardrail-invariants

Added `packages/maistro-turing/tests/test_self_write_guardrails.py` (+12 tests,
0 removed; suite 268 → 280) — the executed check set for epic #908 slice
`self-write-guardrail-invariants` (ADR-070426-9f47 / ADR-122126-4e97):

- Fail-closed self-write authority at the shipped seams: undeclared exposure
  mode refuses before any state (`MemoryUndeclaredModeError`), agent-actor
  self-write denied under `SYSTEM_MANAGED` with no partial state and the same
  content allowed for the system actor, and the end-to-end path through the
  Turing memory bridge into the shipped episodic store for all three authority
  outcomes.
- Content-blind authorization: benign and injection-shaped self-authored text
  get the identical refusal — the decision reads only mode + actor + block tag.
- Persona non-redesign pin: `persona_hints` ride only the owner's audited
  promotion revision path (foreign actor refused and audited denied, no
  lineage), plus a structural scan pinning that no shipped module outside
  `memory/user_model/` mints persona_hints.
- Goal-truth / ownership pins: no `maistro_turing` module imports durable
  Run/NodeRun persistence, the raw reconciliation model, or the persona /
  user-model stores; the bridge refuses an invented scope and a user-scoped
  self-write stays invisible to other principals.
- `self_model` persistence tripwire: the package must stay value-types-only
  (no async surface, no non-stdlib imports, no store/repo/registry class, no
  SQL/file writes, exported surface unchanged) — the explicit exclusion branch
  of G1's wiring obligation until Phase 3 lands the write path with its
  guardrails in the same PR.

Negative evidence: the structural scans were proven to catch planted
violations (synthetic `SelfNodeStore` with `async def`/`sqlite3` import; a
`persona_hints` hit outside `memory/user_model/`), not merely pass vacuously.
