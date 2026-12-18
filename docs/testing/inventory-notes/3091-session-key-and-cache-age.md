---
inventory-delta:
  packages/hive-conductor/backend/tests: +43
---
# 3091-session-key-and-cache-age

Adds 43 collected tests in `packages/hive-conductor/backend/tests`.

Fifteen in `test_session_principal_cache.py` cover the age and the guarding of principal cache entries: writing back an entry that was served from the cache keeps its age; an entry that has gone, or was replaced by a newer database read, is not put back over; a request that was running when an eviction or flush landed stores nothing; a stored read ages from the moment the request began; a new database read starts the age again; and a TTL of zero turns the cache off and empties it.

Twenty-eight in `test_postgres_session_auth.py` cover how a session key becomes a row key (every plain string is hashed, only a key listed from the table is used as it stands, and no operation on a session, sync or async, accepts a row key in place of the session key), how long a busy session can outlive its row, requests that are still running when an account is demoted or logged out, that elevation attempts reach the shared rate limiter and the audit log under a hash of the session rather than the session id, and purging every session: the principal cache is emptied and each owner notified once, including when clearing the store fails part-way.
