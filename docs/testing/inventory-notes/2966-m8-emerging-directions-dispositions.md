---
inventory-delta:
  tests/: +15
---
# 2966-m8-emerging-directions-dispositions (+15)

<!-- Say what moved and why, not just how much. The count alone hides
     compensating changes; that is the case these notes exist for. -->

Issue #2966 (slice `m8-emerging-directions-disposition` of epic #878) drives
the M8-G through M8-M emerging-direction family notes to terminal
dispositions. The four notes that only carried an epic-level WATCH —
908 (M8-I), 909 (M8-J), 910 (M8-K), 911 (M8-L) — gained per-direction
disposition tables, and the `docs/research/README.md` index labels moved from
`WATCH (epic)`/`WATCH` to the per-direction granularities.

The 15 new cases in `tests/test_m8_emerging_direction_dispositions.py` are
structural contract tests over those disposition ledgers (docs-only change;
no product code, no fixture, no parametrized expansion):

- 7 cases (one per note 906–912) parse each note's own candidate enumeration
  (per-candidate `###` headings for 906, bold letter bullets for 908/909/911,
  the candidate-leaf table for 910, and the disposition table itself for
  907/912) and require every enumerated candidate to appear exactly once in
  the note's disposition table carrying exactly one terminal keyword
  (GRADUATE/INCUBATE/REJECT/WATCH), with row counts pinned.
- 7 cases pin the `docs/research/README.md` index label for each note to the
  granularity the note actually carries, so a note gaining a per-direction
  table can no longer stay labelled `WATCH (epic)`.
- 1 case re-counts the index's leaf-level GRADUATE/INCUBATE/REJECT rows and
  holds the README prose's summary sentence ("two leaves ... seven are
  INCUBATE ... no leaf holds a REJECT disposition") to those numbers,
  excluding family-level `(family)`/`(epic)` rows the sentence does not count.

Verified to fail against the pre-change tree (8 failures: the four
undispositioned notes and their stale index labels) and to catch a deleted
disposition row (910 mutation check).
