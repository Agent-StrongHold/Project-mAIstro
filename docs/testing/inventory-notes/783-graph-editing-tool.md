---
inventory-delta:
  packages/maistro-core/tests: +23
---

# 783 — the canonical Graph editing tool

M4 #783's native Graph-editing capability for the root Agent: one versioned
Graph authority (`maistro.graph.editing.GraphEditor` over an append-only
`GraphVersionStore`) with three modes sharing one mutation boundary — bounded
direct/manual edits, Evolve candidate generation/evaluation, and hill-climb
iterative improvement from measured evidence.

The 23 node IDs cover, and were shown to fail against, the regressions they
name: direct-edit bounds and no-op refusal (hash equality), malformed-op
rejection through Graph re-validation, the implicit-authorization fence (a
Node edit introducing a binding outside the authorized set is refused),
pessimistic missing-evidence handling in evolve/hill-climb (an unevaluated
candidate can never be selected over an incumbent), one addressable version
per accepted hill-climb step, local-optimum termination keeping the incumbent,
append-only store history (no rewrite, no skipped version), Goal-scoped
tactical versions that never resolve as reusable workspace material, and the
#116 promotion door (evidence fence, self-approval fence, Goal-scope
exclusion). The historical-provenance test was demonstrated red against a
"version bytes follow latest state" mutation and green on the shipped code;
the GraphSnapshot round-trip through `InMemoryRunStore` proves a Run admitted
before two mutations still materializes its exact original definition.
