---
inventory-delta:
  packages/maistro-rsi/tests: +6
---

# 783 — the containment surface widens to cover the self-edit machinery

The M4-E modules joined the promotion-path import closure through the
`maistro.agents` / `maistro.graph` initializer re-exports, so
`scripts/check-promotion-surface.py` (CI `ci.yml` "Every module the promotion
path reaches escalates") correctly refused them as reachable-and-unprotected.
The remedy in-branch is escalation, not a baseline tolerance: `maistro/graph/
editing.py` is the versioned Graph mutation authority (direct/manual, Evolve,
hill-climb) and `maistro/agents/self_edit.py` is the no-Turing self-edit
envelope — both decide what the agent may modify about itself, which is the
definition of the containment surface.

The +6 node IDs pin the widening in `test_sensitive_paths.py`: the two new
file patterns escalate (and were demonstrated red against the pre-widening
classifier), whole-segment matching keeps lookalike neighbours
(`editing_helpers.py`, `self_edit_history.py`) outside, and
`SENSITIVE_PATH_POLICY_VERSION` advances to `rsi-sensitive-paths-v2` — pinned
deliberately, because the next widening of the pattern list must consciously
move the pin: approvals minted under the older policy reviewed a narrower
escalation surface and must not verify against this one.
