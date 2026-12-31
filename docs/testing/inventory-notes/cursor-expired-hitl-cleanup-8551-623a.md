---
inventory-delta:
  packages/maistro-core/tests: +10
  packages/maistro-server/tests: +7
---
# cursor-expired-hitl-cleanup-8551-623a

Coverage for Cleanup worker expiry branches the diff-coverage gate
measures: foreign system-scope rejection, membership deny, a missing
graph store, a non-positive limit, a due candidate whose deadline has
not elapsed, a lost timeout, pending-announcement paging, a pending
announcement behind older timed-out rows, a vanished record after emit,
a lost pending marker, and the server cadence stop and restart paths.
