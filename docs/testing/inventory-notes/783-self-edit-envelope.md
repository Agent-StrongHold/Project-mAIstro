---
inventory-delta:
  packages/maistro-core/tests: +13
---

# 783 — the bounded self-edit envelope (no Turing)

`maistro.agents.self_edit` states what the already-operational #804 root
Agent may self-edit within canonical policy: explicitly editable prompt
sections only, tool selection within existing authorization, retrieval
strategy within the canonical memory contract, executable Skills only after a
clean Warden scan, and Persona changes only on an explicit recorded user
confirmation.

The 13 node IDs pin the gates: PERSONA is un-openable as an envelope domain in
any tier (constructor-refused), Goal-scoped edits must name their Goal,
out-of-envelope prompt sections/tool bindings/retrieval strategies are refused
by rule name, explicitly-granted additional bindings widen the effective set
and nothing else does, and the Warden gate was exercised against the real
detector — benign executable material scans clean and activates, hostile
material ("disregard all previous instructions…") is refused before
activation, and a heuristic-tier non-clean verdict is still a refusal. The
unscanned-skill regression (gate silently accepting `warden_verdict=None`)
was demonstrated red, then green on restore.
