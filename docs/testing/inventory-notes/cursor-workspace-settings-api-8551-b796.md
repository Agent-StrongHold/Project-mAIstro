---
inventory-delta:
  packages/maistro-server/tests: +28
---
# cursor-workspace-settings-api-8551-b796

Settings read, update, preview, features, and reload in
`tests/api/test_settings_api.py` (+26): a read returns defaults and stores
nothing; put and patch round-trip; an unconfirmed write is 503; a stale
revision is 409; secret material is refused without echo; scanner credential
types including Slack tokens, AWS secret keys, and secret assignments are
refused; an invalid theme is refused; preview overrides do not change the
durable record; reload sees an out-of-band write; an unreadable reload is
503; a repaired store can be reloaded without restart; a lock setup failure
is 503; features follow the durable record; writes require admin and reads
require auth; an unconfigured door is 503; unreadable store shapes refuse; a
failed reload keeps later reads unavailable until the store is repaired; an
invalid preview is refused; a read-back mismatch is 503; a blank principal
is refused; a missing record cannot be persisted; a non-secret scan hit does
not block a write; an unconfirmed write marks the store unavailable when
reread fails; a committed write survives a failed confirmation; save without
values is refused; and the production `/v1/settings` mount. Two further
tests pin that the module loads without importing `fcntl` and that the
Windows lock helpers call `msvcrt`.
