---
inventory-delta:
  packages/maistro-core/tests: +26
  packages/maistro-server/tests: +6
---
# Subagent graph node and definition API (#3382)

- `packages/maistro-core/tests` (+26): fourteen Subagent node cases, four definition-store cases, two Container wiring cases, and six composition cases added because `agent.subagent` is a registered kind. The last two node cases install `AgentEffectGate` and prove an approved tool loop succeeds while ungranted model and tool effects refuse.
- `packages/maistro-server/tests` (+6): owner CRUD, stranger refusal, member read without write, path identity mismatch, missing-store and missing-delete refusals, and lifespan install and clear.
