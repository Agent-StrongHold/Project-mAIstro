---
inventory-delta:
  packages/maistro-server/tests: +18
---
# cursor-workspace-credentials-api-8551-d7d8

Per-user credential reads and writes in `tests/api/test_credentials_api.py`
(+18): save, list, and delete without returning the secret; config field
round-trip; unknown, oversized, and missing-provider refusals; isolation
between users; an OpenAI-compatible probe that uses a draft or stored key
without returning it; probe and delete refusals, including a config-only
draft; a disabled flag that survives a later edit and a reload from disk;
an absent principal and an unconfigured store; an empty secret and the
provider catalog; the production `/v1/credentials` mount; an unreadable
config file; OpenAI config validation, a stored oversized organization, a
rejected key, and an empty catalog; malformed config rows and store
failures; persist-failure rollback on save and delete; a config write with
no path; a vault write failure; a user-supplied loopback endpoint that
stays off the outbound allowlist and is refused by the probe; and an
unreadable config log that omits the file contents.
