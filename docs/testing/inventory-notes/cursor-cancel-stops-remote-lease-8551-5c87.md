---
inventory-delta:
  packages/maistro-core/tests: +1
---
# cursor-cancel-stops-remote-lease-8551-5c87

- `tests/test_container_sqlite_backend.py` (+1): a schedule put waits out a writer that holds the SQLite lock longer than the driver default.
