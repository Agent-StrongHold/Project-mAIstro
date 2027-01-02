---
inventory-delta:
  packages/maistro-core/tests: +6
---
# 3374-agent-hold-lifecycle

Added six tests: an agent hold does not become an invocation admission
policy, completed model usage reduces the quota budget, narrowing a budget
keeps recorded spend, a child hold counts against the parent ceiling,
replaying a completed spend does not charge again, and a denied policy
releases the agent hold.
