---
inventory-delta:
  tests/: +2
---

Issue #61 CI-repair round: the JS supply-chain gate failed its 2026-12-02
merge-queue evaluation at branch head 49cc66aa on exactly one finding —
`packages/maistro-canvas/frontend: GuardDog could not scan 'express'
({"timeout": "scan exceeded 300.0s"})` (run 46828134105, job
143278224338). The same gate passed on 11 of the 12 surrounding runs,
including the develop base push, and the branch diff touches no JS surface:
the verdict was one transient runner/registry window during a single package
scan.

`scripts/js_guarddog_scan.py` now retries a failed scan attempt a bounded
number of times (`DEFAULT_ATTEMPTS = 2`, `DEFAULT_RETRY_PAUSE_S = 5.0`)
before recording the error — the same treatment security.yml's npm audit
step already applies to registry outages. Retry is not leniency: a failure
on every attempt still lands in the merged report's `errors` entry and the
gate still fails loudly.

Two tests were added to `tests/test_js_dependency_gate.py`
(TestGuardDogScanDriver): one pins the CI regression itself (first attempt
times out, the retry re-runs the identical command with the default pause
and its parseable report is the merged verdict), the other pins the
degenerate path (all attempts fail — exactly `attempts` runs, the last
error recorded, never a silent pass). Three sibling scanner-driver tests
now pass `retry_pause=0.0` and monkeypatch `time.sleep` so the suite stays
deterministic and fast; their assertions are unchanged, so the delta is
the two new identities only.
