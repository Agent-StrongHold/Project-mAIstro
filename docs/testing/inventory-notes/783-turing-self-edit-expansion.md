---
inventory-delta:
  packages/maistro-turing/tests: +8
---

# 783 — Turing extends the same root Agent's self-edit envelope

`maistro_turing.self_edit.install_turing_self_edit` expands the *same*
Agent's envelope (deeper per-edit graph mutation bound, operator-declared
extra prompt sections) without creating a second authority: the install
re-exports the root Agent's own `GraphEditor`/`SelfEditGate` instances
(asserted by identity, and demonstrated red when the install minted fresh
`object()` boundaries), authorization widens only through the explicit
operator-supplied grant, a capability-less install is refused, and the
Persona-confirmation and Warden-scan gates remain in force under the expanded
envelope. Two further fences close the loop: the expanded graph-edit depth
bound is refused without the SELF_MODIFICATION_EXPANSION capability enabled
(depth cannot silently grow while self-modification stays observational), and
an install records the audit-facing meaning of every enabled capability
(`capability_notes`), so the install record can state what was switched on.

8 node IDs; no canonical authority is duplicated — the module composes over
`maistro.agents.self_edit` and owns no store, loop, or reconciler.
