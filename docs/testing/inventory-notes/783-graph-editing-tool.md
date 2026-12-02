---
inventory-delta:
  packages/maistro-core/tests: +40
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

Three deltas beyond the original +23: two tests pin the per-request incumbent
scope resolution (a Workspace edit never inherits a Goal's tactical version;
only tactical versions means no incumbent at all — landed in 481c3d61c, whose
delta was never recorded), and the zero-authorization pair replaces the old
"no declared authorization skips the fence" test: an empty authorized set is
now a real fact (deny), and unrestricted editing requires the explicit
`unrestricted_bindings=True` opt-out — the self-approval door test also pins
that the fence fires on the original principal, not the editor-prefixed
provenance string.

A further +14 (9b253d2a6 and its test commit) close the branch-arc gaps the
diff-coverage gate measured on the changed lines: op-level refusals and
field-level updates in direct mode (duplicate node/edge, missing node/edge,
rename-without-patch, an op outside the edit vocabulary), the request
validation pair (blank author, goal_id on a Workspace request), the
operation-bound expansion contract (raise-only, in place, non-positive
refused), the shared search-mode fence (unknown Graph / missing producer for
both evolve and hill-climb), evolve refusing an empty candidate population
and a byte-identical candidate that scored strictly higher, and the promotion
door's base search (the filing version is refused for want of a base; a
tactical GOAL version between reusable versions is skipped as base).
