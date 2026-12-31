---
inventory-delta:
  packages/maistro-server/tests: +2
---
# cursor-interaction-invitation-header-8551-b0fd

Adds 2 `maistro-server` tests that a real invite token in the query string
does not authenticate `GET /v1/interactions/external/view` or
`POST /v1/interactions/external/settle`. The same view succeeds when that
token is sent only in `X-Interaction-Invitation`.
