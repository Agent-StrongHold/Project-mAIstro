---
inventory-delta:
  packages/maistro-server/tests: +24
---
# cursor-workspace-audit-api-8551-c301

Audit read, export, retention, and append in `tests/api/test_audit_api.py`
(+24): an append is stamped with the caller and then listed; a forged actor
is refused; pages stay bounded and a cursor continues; a malformed cursor is
400; export streams NDJSON; retention names the bounds and durability;
settings audit reads the existing settings-change boundaries; non-admin and
anonymous callers are refused; an unconfigured door is 503; a failed append
is 503; export and settings audit walk more than one page; export stops at
the declared cap; an append is 503 when the store returns no row; retention
reports a durable store; a blank principal is refused; an append returns its
own row when a newer sibling write lands first; confirmation walks past a
newer page and returns 503 when those pages run out; reads and export keep
verification evidence, including a Sentinel integrity envelope; settings
audit stops at the requested limit; and the production `/v1/audit` mount.
