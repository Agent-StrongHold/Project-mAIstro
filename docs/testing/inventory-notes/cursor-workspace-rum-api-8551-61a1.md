---
inventory-delta:
  packages/maistro-server/tests: +6
---
# cursor-workspace-rum-api-8551-61a1

Adds 6 `maistro-server` tests for the bounded real-user telemetry door:
disabled ingest acknowledges a valid batch and stores nothing; an invalid
batch is refused while ingest is off; enabled ingest stores events and
returns a summary; oversized, foreign-route, and malformed batches are
refused; a non-admin cannot read and a missing credential cannot ingest;
and the ring evicts the oldest observation.
