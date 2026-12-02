---
inventory-delta:
  packages/maistro-turing/tests: +12
---

# 783 — Turing extends the same root Agent's self-edit envelope

`maistro_turing.self_edit.install_turing_self_edit` expands the *same*
Agent's envelope (deeper per-edit graph mutation bound, operator-declared
extra prompt sections) without creating a second authority: the install binds
the root Agent's own `GraphEditor`/`SelfEditGate` instances (asserted by
identity), authorization widens only through the explicit operator-supplied
grant, a capability-less install is refused, and the Persona-confirmation and
Warden-scan gates remain in force under the expanded envelope. Two further
fences close the loop: the expanded graph-edit depth bound is refused without
the SELF_MODIFICATION_EXPANSION capability enabled (depth cannot silently grow
while self-modification stays observational), and an install records the
audit-facing meaning of every enabled capability (`capability_notes`), so the
install record can state what was switched on.

Four deltas beyond the original +8 pin the install-activation regression the
Codex review of #2644 raised: installation must *reconfigure the same
instances* (`SelfEditGate.configure`, `GraphEditor.expand_operation_bound`) —
a gate that still held the base envelope would refuse the expanded prompt
sections and operator-granted bindings, and an editor still at the base op
bound would refuse the depth the install advertises. The tests show the exact
boundary instance refusing before install and accepting after, plus the
counter-fence that a non-expanding install leaves the editor's bound
untouched. No canonical authority is duplicated — the module composes over
`maistro.agents.self_edit` and owns no store, loop, or reconciler.
