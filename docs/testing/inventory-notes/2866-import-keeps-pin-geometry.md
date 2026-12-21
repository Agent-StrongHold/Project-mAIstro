---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
---

# #2866 — import never displaces kept pin geometry

One new service test, `test_import_never_displaces_kept_geometry_and_reimport_is_stable`,
pins the ordering contract of pattern installation: the pattern's rows append
after the geometry the User and Agent already built (kept rows keep their
exact positions and relative order; the pattern's declared positions order
its rows among themselves as a dense run after the last kept row), and a
re-import reproduces the identical final ordering. It asserts three shapes:
kept pinned rows byte-identical across install and re-import, the dense
declared layout on a composition saved empty, and the append-after order for
a composition with existing rows.

The pre-existing authenticated HTTP transaction test
(`test_pattern_import_route_reports_transaction_failure_and_allows_retry`)
previously carried a comment disclaiming pin geometry; it now asserts the
pinned row's exact pre-failure position on the retry's success instead. No
test was removed or renamed. Regression strength was probed first-hand:
against the old `(position, id)` merge (`regions = kept + built`), both the
new service test and the strengthened HTTP test fail (the pinned row shifted
position 0 → 1, and again on every re-import).
