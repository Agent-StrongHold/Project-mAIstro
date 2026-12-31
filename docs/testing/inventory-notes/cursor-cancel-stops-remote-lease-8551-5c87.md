---
inventory-delta:
  packages/maistro-core/tests: +5
---
# cursor-cancel-stops-remote-lease-8551-5c87

- `tests/test_container_sqlite_backend.py` (+1): a schedule put waits out a writer that holds the SQLite lock longer than the driver default.
- `tests/graph/durable_runs/test_execution_store.py` (+1): a durable Graph lease stops renewing after its Run is cancelled.
- `tests/runs/test_cancelled_run_stops_lease_renewal.py` (+3): renewing a missing Attempt is refused on the memory, SQLite, and PostgreSQL stores.
