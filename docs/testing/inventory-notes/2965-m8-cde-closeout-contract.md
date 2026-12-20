---
inventory-delta:
  packages/maistro-rsi/tests: +89
---
# 2965-m8-cde-closeout-contract

Added `packages/maistro-rsi/tests/test_m8cde_closeout_contract.py` (+89 collected
node IDs, 0 removed) for issue #2965 (epic #878 slice 4, `m8-cognition-families-closeout`).

The slice drives the M8-C memory/retrieval (#920–#924), M8-D planning (#925–#929),
and M8-E uncertainty/calibration (#930–#933) research families to terminal
dispositions. The new module pins that closeout structurally so it cannot
silently regress:

- per-leaf terminal disposition resolution (GRADUATE/INCUBATE/REJECT/WATCH),
  stated explicitly in each note (12 cases + 12 stated-form cases);
- WATCH leaves name their reassessment trigger (9 run, 3 skip for INCUBATE
  leaves); INCUBATE leaves (#925/#928/#929) name the next required evidence;
- every in-scope note (14 files: leaves + the #903/#904 family epics) links a
  reproducible artifact that exists on disk;
- the research README index lists every in-scope note (no orphans) and its
  disposition cell agrees with the owning leaf note (the README rule: leaf
  notes own dispositions);
- the #903 epic's per-leaf block agrees with leaves #925–#929, and the #904
  epic's rows agree with #930/#931 while carrying WATCH + trigger for the two
  leaves without own notes (#932/#933).

Fail-first evidence: against the pre-repair tree the module failed exactly on
the named gaps — README index orphans `903-planning-goal-decomposition-graph-synthesis.md`
and `925-planning-strategy-benchmark.md`, the #903 epic's stale WATCH rows for
D1/D4/D5 (leaf notes hold INCUBATE), the missing #925 index cell, and #933's
WATCH row without an explicit trigger (7 failed, 79 passed, 3 skipped). After
the doc repairs: 86 passed, 3 skipped.

The module imports nothing from `maistro` (documentation contract gate, no
canonical authority reachable). No existing tests were removed or weakened.
