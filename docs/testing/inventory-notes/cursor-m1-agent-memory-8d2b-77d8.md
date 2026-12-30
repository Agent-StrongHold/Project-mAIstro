---
inventory-delta:
  formal/: -5
  packages/maistro-core/tests: +36
---
# cursor-m1-agent-memory-8d2b-77d8

Re-keys episodic memory fixtures and adds the agent-ownership cases: a write without an owner is refused, a read without a resolved owner returns nothing, and project memory stays inside the matching project. The maintenance paths are covered too: `claim_unowned` assigns only ownerless rows, and `delete_contributions` removes one principal while leaving the record. The durable cases run on SQLite and PostgreSQL. Project scope without a project id is refused, an owner's global memory can be self-promoted, a blank owner hydrates no working-graph memories, and a provenance-only change rehydrates the projection. The formal scope model drops the old org, user, and team isolation cases and replaces them with owner-and-scope cases, which is the formal decrease. No product test file was removed.
