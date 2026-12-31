---
inventory-delta:
  packages/maistro-server/tests: +17
---
# cursor-workspace-audit-api-8551-c301

Audit read, export, retention, and append in `tests/api/test_audit_api.py`
(+17): an append is stamped with the caller and then listed; a forged actor
is refused; pages stay bounded and a cursor continues; a malformed cursor is
400; export streams NDJSON; retention names the bounds and durability;
settings audit reads the same store; non-admin and anonymous callers are
refused; an unconfigured door is 503; a failed append is 503; export and
settings audit walk more than one page; export stops at the declared cap;
an append is 503 when the store returns no row; retention reports a durable
store; a blank principal is refused; and the production `/v1/audit` mount.
