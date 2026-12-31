---
inventory-delta:
  packages/maistro-core/tests: +15
  packages/maistro-server/tests: +4
---
# Subagent graph node and definition API (#3382)

- `packages/maistro-core/tests` (+15): seven Subagent node cases, two Container wiring cases, and six composition cases added because `agent.subagent` is a registered kind.
- `packages/maistro-server/tests` (+4): owner CRUD, stranger refusal, member read without write, and path identity mismatch.
