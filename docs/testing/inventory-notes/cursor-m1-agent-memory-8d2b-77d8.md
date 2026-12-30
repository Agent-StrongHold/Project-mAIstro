---
inventory-delta:
  formal/: -5
  packages/maistro-core/tests: +19
---
# cursor-m1-agent-memory-8d2b-77d8

Re-keys episodic memory fixtures and adds the agent-ownership cases: a write without an owner is refused, a read without a resolved owner returns nothing, and project memory stays inside the matching project. The formal scope model drops the old org, user, and team isolation cases and replaces them with owner-and-scope cases, which is the formal decrease. No product test file was removed.
