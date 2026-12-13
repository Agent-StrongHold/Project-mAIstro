# ATTEMPT-RETRO — issue #2865 (CI repair round 2)

## What I tried
- Read driver check logs (`/home/dev/maistro/jobs/7fe98c651136487dac7d87d33f973abf/check-{0..5}.log`): all deterministic driver checks green at head `783ea8c4`.
- Reproduced the hosted `Coverage gate` failure locally with CI's exact arguments (`uv run python scripts/check-diff-coverage.py coverage.xml --base 48254f8d`, coverage from the canvas + server suites with `--branch`, mirrors `quality.yml` producers): `FAIL ... asset_tool.py: 78.6% of 14 changed lines (need 90%); uncovered 295, 310, 311` — exact match to hosted run 49151044501/job/151207288866.
- Added 2 tests to `packages/maistro-canvas/tests/test_asset_executor_and_tool.py` covering exactly those lines: tool-level rig-binding/conditioning round trip (dispatcher `_deser_rig_binding` binding-present return + `_deser_lora_stack` weight default) and the fail-closed `TypeError` for a non-str/non-dict `definition`.
- Updated `docs/testing/inventory-notes/2865-canvas-layered-page-character-rig.md` (+59 -> +61, added repair-delta section); verified `check-suite-inventory.py` for canvas (745) and server (909).
- Ran `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (CI args): exit 0, no ledger change needed.
- Chased the lane brief's "integration-scope: failure" via read-only gh API: captured check-runs + `gh run list` show integration-scope SUCCESS at this head (run 49151044304 / check-run 151197750997) and all six required legs green; ran `check-integration-scope.py` locally to confirm the required set resolves to those legs.

## What worked
- Local diff-coverage gate flipped to `ok: every measured file this change touches is at or above 90% lines / 80% branch arcs` (exit 0) after the 2 tests — the only failing hosted check is repaired with evidence.
- Full suites green: canvas 686 passed/79 skipped (40s), server 889 passed/20 skipped (2.5m); ruff check + format clean; vulture ledger exit 0; inventory ok.
- The 2 new tests pass and cover the named lines/degenerate path (TypeError message asserted verbatim).

## What didn't
- The lane brief's flagged `integration-scope: failure` is not reproducible from any reachable artifact: at head `783ea8c4` integration-scope concluded success (19:36:55Z) and its required set (`docker-build`, `hive-conductor-e2e`, `hive-conductor-e2e-ui`, `postgres (pg17)/(pg18)`, `wheel-imports`) all succeeded. Recorded as UNRESOLVED; the only failing hosted check remains the Coverage gate. The publish-set 87% aggregate floor was not locally re-run (needs core/evolve/rsi/bootstrap producers); a test-only delta cannot lower source coverage.
- Prior retro's "diff coverage OK" claim was false — my repro showed the failure; don't trust earlier verification claims.

## What might work next
- Re-run hosted merge-queue CI against this commit; expect the Coverage gate to pass.
- If integration-scope still fails there, pull that run's log first: a failure with all required legs green is the workflow's documented evidence-wait timeout (queue starvation), not a code defect.
- After #2861 lands `ExtensionManifest.ui` + `WidgetRegistry`, contribute the layer panel, storyboard, composite viewport, and refine panel widgets (issue criterion 4, deferred per ADR-121326-2865).
