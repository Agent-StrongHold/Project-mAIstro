---
inventory-delta:
  packages/hive-conductor/backend/tests: +36
  packages/maistro-core/tests: +6
---
# 3091-sign-in-event-loop-and-login-budget

Adds 36 collected tests in `packages/hive-conductor/backend/tests` and 6 in `packages/maistro-core/tests`.

Fourteen in the new `test_postgres_async_boundaries.py` cover work that has to stay off the event loop when the stores are backed by PostgreSQL: the helper that moves a store call onto a worker thread (and leaves it in place on the single-node tier); the first-run setup check (the wizard is reachable on an empty database, closed once an account exists or setup is recorded, and closed and logged when the state cannot be read); the voice device credential (it signs a device in, is limited to the voice routes, and a failing check answers 401 rather than 500); the WebSocket handshake (a live session is accepted, the permission of a live session is checked, an unknown session is refused, and the activity touch happens only after the handshake passes); the workflow-run socket (a missing workflow is reported, a found one runs); and deleting a mission, which revokes the elevation granted for it.

Eight in `test_auth_shared_rate_limit.py` and `test_postgres_session_auth.py` cover the shared sign-in budgets: an attempt is charged to the caller's address, then the account, then the cluster-wide bucket, so one that an address or account has used up never spends the shared one; ordinary successful sign-ins and verified elevations give their cluster-wide attempt back, and failed ones do not; and a store that cannot clear one counter or give an attempt back does not fail the sign-in or leave the others charged.

Six in `maistro-core/tests/security/test_rate_limiter.py` cover the new `refund` operation on each limiter backend: the in-memory limiter gives back the newest attempts and forgets an emptied bucket; the PostgreSQL limiter lowers the current window's row for every pod and stops at zero, leaving an ended window alone; the Redis limiter's guarded decrement stops at zero; every backend rejects a non-positive window or count; and a disabled in-memory limiter ignores it.

Five in `test_foundation.py` cover startup: a PostgreSQL start that fails after the stores are wired (while loading them, and after the run history is bound) puts every binding back, hands the pool back, and reports the failed initialization on `/health`; a later successful start clears that report; and a fanout that cannot start falls back to in-process fanout, logs it at error level and turns the session principal cache off, while one that starts leaves the cache alone.

Nine in `test_postgres_session_auth.py` cover what a pod does about its own changes: after it assigns permissions or revokes an elevation it stops serving the old state at once, whether or not the notice could be published, and its observers hear each published notice exactly once for either fanout; and when recording a session's activity matches nothing, the row is read again, so a session a peer pod ended is refused (and not cached, including when it ends between the read and the write) and activity a peer recorded is what the request is served.
