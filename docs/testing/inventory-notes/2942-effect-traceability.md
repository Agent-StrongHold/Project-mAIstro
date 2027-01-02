---
inventory-delta:
  packages/maistro-core/tests: +16
---
# 2942-effect-traceability

Sixteen node IDs added to
`packages/maistro-core/tests/memory/learnings/test_effect_traceability.py`
when the learning family adopted the canonical promotion ledger
(ADR-100126-a9c4, as amended for #2942). Nothing was removed or moved between
suites; the other learnings suites are unchanged.

The new suite pins the slice's one property — measured effect on later Runs,
traceable in the contract's shape — with a scenario per acceptance criterion:

- `TestRepertoireCommitMapsOntoTheCanonicalRecord` (three node IDs) pins that a
  Gauntlet-accepted repertoire commit mints exactly one `LEARNING`-scope
  record whose evidence is the verdict's validation Run ids verbatim, that the
  mapping can never mint a self-approved record (fixed `author="learning"`,
  SYSTEM authority), and that a verdict citing no trial Runs is refused at
  minting.
- `TestLaterRunOutcomesAreTraceableByRecordId` (five node IDs) pins the
  end-to-end trace `record id -> validation Run ids -> effect Run ids`, that
  the same Run reporting twice records one measurement (idempotent attach),
  that a turn outside any Run records no effect (no fabricated ids), and that
  unpromoted learnings attach nothing.
- `TestTheReadSurfaceIsOrgIsolatedAndGrantsNoAuthority` (three node IDs) pins
  that another org's record is indistinguishable from an absent one (no
  existence oracle), that `None` effectiveness stays distinguishable from a
  measured-neutral `0.0`, and that reads move no stage, status, counter or
  ledger row.
- `TestDegradationWithoutALedger` (one node ID) pins the honest degradation of
  a composition with no contract wired: row provenance remains the audit
  trail, the report still reads counters.
- `TestTheTurnPathNamesTheCanonicalRun` (two node IDs) pins the shipped turn
  path: a later Run bound under a canonical id yields an effect measurement
  citing exactly that id, and a Run-less turn still moves counters while
  citing nothing.
- `TestLedgerRefusalIsContained` (one node ID) pins that a refused record
  (verdict naming no evaluator) never breaks the promotion or mints a
  fabricated record — the row's own provenance is the fallback audit trail.

The Gauntlet harness mirrors `test_gauntlet.py`'s trial-store pattern so every
validation Run in the trace resolves to a completed, provenance-bound
canonical Run; the ledger under test is one the test owns and passes into the
promoter, so assertions never reach into the promoter's private state except
in `TestLedgerRefusalIsContained`, where the containment seam itself is the
subject. A mutation check was run against the org boundary: removing the org
comparison from `promotion_trace` fails
`test_records_of_another_org_are_indistinguishable_from_absent`, so the
isolation assertion bites rather than passing on structure.
