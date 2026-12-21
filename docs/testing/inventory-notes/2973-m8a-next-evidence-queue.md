---
inventory-delta:
  packages/maistro-rsi/tests: +44
---
# 2973-m8a-next-evidence-queue

Forty-four test cases added to `packages/maistro-rsi/tests/test_m8a_next_evidence_queue.py`,
a new research harness for slice 6 of epic #880 (issue #2973): the ranked, deduplicated
next-evidence queue for the fifteen non-GRADUATE M8-A records. The module is a test file
only — it imports nothing from `maistro` and no product code changed — so the count is
the whole delta; nothing was removed or renamed elsewhere in the suite.

- 17 parametrized `test_leaf_dispositions_match_their_records` cases (one per record,
  including the two GRADUATE ones): the disposition the queue reads is parsed from each
  record's own `## Disposition` section, so a record edit that changes a verdict fails
  here before it can re-order the queue silently.
- 5 parametrized `test_entry_requires_a_written_trigger_and_cost_note` cases: a blank
  trigger, cost note, graduate/reject condition or reassessment event is refused at
  construction.
- 22 single cases covering the slice's four acceptance criteria and the harness contract:
  every non-GRADUATE leaf maps to exactly one entry (and an uncovered leaf, a leaf queued
  twice, a duplicate entry id, or a GRADUATE leaf are each rejected), the #884/#918 and
  #883/#888 merges are recorded and named, only merged entries carry a merge record, the
  closure / follow-up proposals partition the leaves, `adoption` is structurally `None`,
  ranking is deterministic and follows the stated key, every cited artifact and source
  path resolves, each entry's sources are exactly its leaves' records, and the published
  `docs/research/880-next-evidence-queue.md` section equals `render_queue` output with the
  epic note and research index linking it.

Red/green was shown for each acceptance test by breaking the queue data (dropping #918,
splitting the #884/#918 merge, closing every leaf, constructing an entry with
`adoption="nightly gate"`, and hand-swapping two rows of the published table); every
break produced the named failure and the restored data passes.
