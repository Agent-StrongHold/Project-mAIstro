---
inventory-delta:
  packages/maistro-core/tests: +224
---
# cursor-m1-identity-foundation-8d2b-2378

Adds the user-store, Agent-session, and persistent-Agent conformance and schema tests extracted for the M1 identity foundation, plus the session-store cases that cover owner binding. Nine further cases cover concurrent user writes, a refused SQLite write that must not hang, a rejected insert that must release the shared connection, a focus update that must keep a pause, and the PostgreSQL `produced_runs` owner binding. Later cases cover blank identity fields, a legacy password rehash, a one-field profile update, a session closed between the focus pre-check and the write, and the PostgreSQL session owner and turn paths. No tests were removed.
