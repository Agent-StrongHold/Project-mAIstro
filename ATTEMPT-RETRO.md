## What I tried
- Validated issue #2826 only at assigned head d55ddd05c11a, base c20534687245; initial tree clean.
- Read repository instructions, ADR-062 execution decision, ADR-093 isolation decision,
  ADR-081226-a66b lifecycle, pack_lanes.py and adjacent lane tests.
- Inspected supplied check-0..4.log; ran fresh factory pytest, ruff check/format,
  CI-exact vulture, lifecycle, both reachability provenance gates and model-egress.
- Ran integration-scope local path classifier/required-check resolver; no GitHub refresh.
- Changed only 2826-validation.md and this retrospective. No test/ledger edits warranted.

## What worked
- `uv run pytest packages/maistro-core/tests/factory -x -q`: 95 passed.
- `uv run ruff check .` and `uv run ruff format --check .`: exit 0.
- Model-egress exits 0: 16 unchanged callers; this does not prove zero raw HTTP.
- Supplied inventory log: core suite 20884 matches; no tests added this round.
- quality/vulture-baseline.json:171-175,775,1176-1177 already banks all eight findings.
- Recorded reproducible, criterion-by-criterion evidence in 2826-validation.md.

## What didn't
- Vulture exits 1: "New Vulture debt is not authorized by the trusted base."
- Lifecycle exits 1: "NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization".
- Reachability exits 1: "NEW unreachable module absent from trusted base and not previously authorized".
- Dispositions exits 1: "NEW disposition absent from trusted ledger and not covered by an already-landed reachability authorization".
- Earlier claims of proven AC3/AC5 were too strong: mid-turn test injects an exception,
  not usage; reclaim tests do not kill/restart a worker or reconcile the Run.
- No production PackLane construction found outside exports/module; runner payload
  lacks sandbox identity. Sandbox spawning alone does not prove isolated execution.
- integration-scope requires four remote specialized legs; their completion is UNVERIFIED.
- AC1-6 remain unproven at product level; details and source lines in validation note.

## What might work next
- Owner must land trusted-base authorization or approve canonical composition-root work;
  do not repeat unchanged scan-only repair rounds or delete public fields to silence gates.
- Wire canonical Attempt execution, selected sandbox and Invocation accounting together;
  test consumed usage and Attempt identity on interruption, then actual process-death replay.
- Prove real-repository first-party pack execution, Linux deny/no-leak tests and UI/Agent/API parity.
- Identify AC4's install-split consumer list. Preserve ADR-093 autonomous isolation floor.
- Check the required docker-build, hive-conductor-e2e, hive-conductor-e2e-ui and wheel-imports
  evidence when available; do not treat `in_progress` as a failed classifier.
