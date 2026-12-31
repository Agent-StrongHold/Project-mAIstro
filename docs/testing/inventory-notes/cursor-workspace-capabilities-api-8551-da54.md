---
inventory-delta:
  packages/maistro-core/tests: +1
  packages/maistro-server/tests: +19
---
# cursor-workspace-capabilities-api-8551-da54

Capability slot reads and writes in `tests/api/test_capabilities_api.py` (+19):
the canonical slot list and inbox health, a disable that survives restore from
the same file, unknown-slot and uninstalled-provider refusals, a non-admin
refusal, discover without activation, the self-repair door before and after a
provider is registered, persist-failure rollback, missing container and
registry answers, the production `/v1/capabilities` mount, an unreadable state
file plus a failed healthcheck, a missing principal, restore of known and
unknown slot records, activation plus an unconfigured persist path, a disabled
self-repair slot, a failed first activation that restores an unset provider,
overlapping patches, a self-repair cycle returned without cached state, and an
unhealthy self-repair provider that is not run, and restore that skips a
container with no capability registry.

`tests/capabilities/test_registry.py` (+1) covers clearing an explicit provider
selection back to unset.
