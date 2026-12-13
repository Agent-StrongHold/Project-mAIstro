---
inventory-delta:
  packages/hive-conductor/backend/tests: +0
---

Adds three deterministic Node transport tests outside pytest inventory:
`node --test packages/hive-conductor/frontend/tests/voice-live-transport.test.mjs`.
They transpile the shipped TypeScript transport with the installed TypeScript
compiler and replace only browser I/O boundaries. They drive actual queued
worklet messages and asynchronous permission/module completion, without timing
bounds or a provider credential.

All three fail against the incoming production code: muted capture sends a
second frame (2 !== 1), late permission leaves an unstopped track (false !==
true), and late module completion creates a second context (2 !== 1).
The repair gates the sender while muted and releases/ignores resources that
arrive after End. No execution, admission, authorization or provider policy
changes. These tests do not substitute for AC3 real-browser/provider wire
privacy evidence or AC1/AC2/AC4 owner-run graduation evidence.
