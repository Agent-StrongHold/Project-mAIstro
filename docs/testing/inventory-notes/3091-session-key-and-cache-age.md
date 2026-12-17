---
inventory-delta:
  packages/hive-conductor/backend/tests: +13
---
# 3091-session-key-and-cache-age

Adds 13 collected tests in `packages/hive-conductor/backend/tests`. Six in `test_session_principal_cache.py` cover the age of a principal cache entry: writing back an entry that was served from the cache keeps its age, an entry that has gone is not put back, a new database read starts the age again, and a TTL of zero turns the cache off. Seven in `test_postgres_session_auth.py` cover how a session key becomes a row key (every plain string is hashed; only a key listed from the table is used as it stands, and listed keys still read, delete and revoke by task), how long a busy session can outlive its row, and that purging every session empties the principal cache and notifies each affected user.
