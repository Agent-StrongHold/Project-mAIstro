---
inventory-delta:
  packages/maistro-server/tests: +23
---
# cursor-workspace-mcp-api-8551-46d8

MCP server registration, scan, discovery, approval, test, and removal in
`tests/api/test_mcp_api.py` (+23): registration stays unapproved and hides
tools; discovery then approval lists only allowlisted tools; Warden scan;
injection text refused at registration; unapproved test refused; delete
cascades tools; user-supplied loopback URL stays off the outbound allowlist;
discovery failure is 502; non-admin write refused; anonymous read refused;
invalid URL refused; unconfigured door and reload from disk; production
`/v1/mcp/servers` mount; store load failures; health and discovery error
paths; partial allowlist and bulk test; persist failure rollback; unexpected
health failure; SSE discovery with session id and pagination; failed HTTP
health is not connected; approval persist failure rolls back; bulk test
snapshots the registry; incomplete protocol replies are refused; discover
persist failure rolls back.
