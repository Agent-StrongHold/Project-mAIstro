# M8-A12 research note — adapter/store/provider conformance suites (pointer record)

Epic: #880. Leaf: #892 (M8-A12). Initiative: #879. Milestone tracker: #878.

This is a **pointer-only record**. The leaf's authoritative experiment record
stays beside the suite it certifies, under [`docs/testing/`](../testing/), and
nothing here restates or re-scores its evidence. This note exists so the leaf is
discoverable from the [research index](README.md), which it was not before the
16-leaf ledger was consolidated (`#2968`, slice `m8a-leaf-evidence-ledger`).

## Where the record lives

- Experiment record (authoritative):
  [`docs/testing/conformance-suite-evidence.md`](../testing/conformance-suite-evidence.md).
- Prototype: `packages/maistro-core/tests/conformance/` — the contract/leg split
  (`_invocation_contract.py`, `_approval_contract.py`, `_legs.py`), the matrix
  (`test_invocation_store_conformance.py`, `test_approval_store_conformance.py`,
  later `_workshop_contract.py` / `test_workshop_conformance.py`), and the
  executable strictness proof (`test_conformance_teeth.py`).
- Markers: every known cross-implementation divergence is an `xfail` in the
  matrix citing its finding number; `strict=True` markers retire themselves on
  repair.

## Disposition

**INCUBATE** — quoted verbatim from the record's disposition section
(`docs/testing/conformance-suite-evidence.md:176`, `## Disposition: INCUBATE`).
The record's own reasons apply: six cross-implementation divergences (F1–F6)
were invisible to the per-implementation suites and found by one shared matrix
in its first run; F1 and F4 were repaired upstream at the M1-B2 merge (#1326)
and their markers retired; the pattern is already half-adopted and the
contract/leg split adds reusable check bodies, teeth, and finding-numbered
xfail discipline.

## Findings and their owners (as recorded, not re-routed here)

- F3 (in-memory claim never refuses) and F6 (in-memory history ignores the
  `created_at, invocation_id` tiebreak) — capability/invocation maintenance.
- F2 (duplicate `invocation_id` error mapping) — capability/invocation
  maintenance; F5 (duplicate `request_id` error mapping) — durable-approval
  maintenance.
- F1 and F4 — retired upstream (#1326).

The owner routing ledger for the whole epic is slice `m8a-finding-owner-routing`;
this pointer records where the findings are written down, nothing more.

## Trust boundary

Unchanged from the record: no production code, no services beyond an optional
PostgreSQL URL, and no disposition here authorizes production adoption inside
M8 or retires an existing test.
