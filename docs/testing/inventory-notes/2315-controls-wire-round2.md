---
inventory-delta:
  packages/maistro-core/tests: +12
  packages/maistro-server/tests: +15
---
# #2315 — security-unenforced-controls round 2: task_policy, trust_boundary, auth selector

Task admission policy gate (+5: denial leaves nothing behind, allow-pairs,
unwired-unchanged, idempotent-replay precedence, request-user fallback),
sandbox PermissionGrant enforcement (+6: live-grant minting, expired-grant
fail-closed denial, execute-authority-as-grant-decision, command allowlist,
container-recreation grant rotation, check_permission expiry/scoping contract)
plus the revised disposition pin (+1: park reduced to flag_response, auth
group names the live selector and the demo-cookie quarantine);
maistro-server OIDC auth selector (+13: selection matrix, demo-cookie
quarantine pin, provider cache, auth_enabled, canonical-Principal mapping,
index-first resolution, 401 on issuer-rejected credentials, cookie BFF path,
JWT-only deployment) and /tasks 403 mapping (+2).
