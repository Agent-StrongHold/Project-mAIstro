---
inventory-delta:
  tests/: +31
---
# 2884-squash-safe-provenance

Thirty-one tests added to the root `tests/` suite with the change that makes
baseline provenance survive a squash merge. Nothing was moved between suites.

- `tests/test_capture_baseline_provenance.py` goes from 38 collected tests to
  63, a net of twenty-five.
- `tests/test_check_stale_baselines.py` goes from 19 to 25, a net of six.

Three test functions in those files were replaced rather than kept, so the
counts above are net of those removals. The figures are from
`pytest --collect-only -q` on each file at the merge base (`ff388d11`) and at
this branch's head.
