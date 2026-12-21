---
inventory-delta:
  packages/hive-conductor/backend/tests: +17
---
# Chat tool census and contribution door (#3133)

Seventeen cases in `test_chat_tool_registry.py` enforce the #3133 census
contract. The census artifact
(`docs/architecture/provider-independence/chat-tool-census.json`) is compared
against the live dispatch registry, the gate's policy table, the visible
schemas and the scope lists, so the three host tables cannot drift apart or
from the artifact; its handler column must name the operation behind every
canonical tool, so the artifact's `distinct_handlers` count is reproducible
from the artifact itself. The retired alias (`get_jira_issue`) must have no row in
any table; the retained compatibility aliases (`fetch_program_state`,
`scan_risks`, `detect_blockers` — the last has consumers in maistro-core's
persona policy) must share their canonical handler and policy class. The
registration door
(`register_chat_tool` / `unregister_chat_tool` on the chat surface,
`register_dag_tool` / `unregister_dag_tool` on the DAG surface) is exercised
for the contribute → dispatch → remove cycle, its refusal paths (collision,
weaker effect class, bad schema, retired disposition), the guarantee that a
refused contribution leaves no half-registered tool (checked before any
test cleanup), the guarantee that unregistering a contribution leaves every
unrelated tool dispatchable, and the rule that shipped door registrations
(`hill_climb`, `mutate_workflow`) refuse unregistration. The
shipped dispatch contract strings of `services.tool_executor.dispatch_tool`
are asserted unchanged. No production behavior was weakened; the gate's
policy version moved from `chat-gate/3` to `chat-gate/4` because tool
classification changed shape (persona classification, alias retirement, the
registration door).
