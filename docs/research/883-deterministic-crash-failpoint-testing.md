# M8-A3 research note — deterministic crash/failpoint testing (pointer record)

Epic: #880. Leaf: #883 (M8-A3). Initiative: #879. Milestone tracker: #878.

This is a **pointer-only record**. The leaf's authoritative experiment record
stays beside the suite it certifies, under [`docs/testing/`](../testing/), and
nothing here restates or re-scores its evidence. This note exists so the leaf is
discoverable from the [research index](README.md), which it was not before the
16-leaf ledger was consolidated (`#2968`, slice `m8a-leaf-evidence-ledger`).

## Where the record lives

- Experiment record (authoritative):
  [`docs/testing/failpoint-matrix-evidence.md`](../testing/failpoint-matrix-evidence.md).
- Prototype: `packages/maistro-core/tests/failpoints/` — a test-tree failpoint
  lab (`_failpoints.py`) plus two deterministic matrices (execution spine,
  external effects) and the machinery guards; 22 node IDs.
- Inventory delta: folded into `docs/testing/inventory/baseline.json`
  (`folded` entry `883-crash-failpoint-matrix`, +22).

## Disposition

**INCUBATE** — quoted verbatim from the record's disposition section
(`docs/testing/failpoint-matrix-evidence.md:140`, `## Disposition: INCUBATE`).
The record's own reasons apply: no new production defect at the tested seams,
the layering boundary (at-least-once *work*, exactly-once *external effects*)
is the finding worth keeping, the machinery is already load-bearing regression
coverage for #1114/#849/#1194, and promotion into `maistro.testing` is blocked
on the vulture/reachability banking path (two-merge rule).

The one recorded gap — an in-memory-tier receipt gap for a Run parked WAITING by
attempt recovery — is existing known behaviour that durable tiers repair at
recovery time (#849); it is pinned per cell, not routed as a defect.

## Trust boundary

Unchanged from the record: the machinery lives entirely under `tests/`, cannot
ship (`test_no_production_module_imports_the_failpoint_lab` holds that boundary
executable), and no disposition here authorizes production adoption inside M8.
