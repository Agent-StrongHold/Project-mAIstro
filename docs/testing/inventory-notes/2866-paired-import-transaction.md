---
inventory-delta:
  packages/hive-conductor/backend/tests: +8
  packages/maistro-core/tests: +5
---

# #2866 — paired composition and import provenance

Seven inherited backend tests cover template failure before layout mutation,
actual SQLite statement faults on either layout or record, fresh-store reload
and export, preflight clash rejection, backend incompatibility, and in-memory
batch writes. One additional authenticated HTTP test injects a real SQLite
record-write fault, verifies the existing pinned layout survives both in cache
and after reopening the database, then retries and exports canonical bytes.

Five core tests cover batch upsert/overwrite, rollback of an earlier overwrite
when a later statement fails, fresh-reader visibility after acknowledgment,
empty batches, and closed-writer refusal. The rollback tests use SQLite
triggers, not mocked acknowledgments.

## Limits

Template persistence remains a separate transaction and can leave an
unreferenced template after a later failure. Template fixtures are in-memory.
Fresh SQLite stores are not a full process restart or two PostgreSQL-backed
nodes. These tests do not prove full #2866 atomic installation, nested pin
portability, native YAML/JSON equivalence, or the BookMaker PDF workflow.
