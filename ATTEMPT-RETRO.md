# ATTEMPT-RETRO — lane L15, issue #15 [EPIC M1-D], decomposition deliverable

## What I tried
- Confirmed job dir `9f0dd10337ac4b3db3a2e5582e6c1453` has `manifest.checks == []` and no
  `check-*.log` files, so there was no named CI failure to reproduce; prior 3 attempts were
  provider/quota deaths with zero tree changes.
- Found the deliverable already existed at HEAD (`cdc81a7057`, PR #2584), baselined 2026-11-29.
  Chose to salvage+refresh it rather than rewrite from scratch.
- Dumped all 107 dispatch-context sources to /tmp/dc; read #15 body/timeline/comments, #55/#56.
- Ran the repo's own gates at this head: `check_direct_effects.py`,
  `RATCHET_BASE_REV=a221778486 check-model-egress.py`, `check-design-model-egress.py`,
  `check-foreign-harness-egress.py`, `check-doc-links.py`, `check-backlog-consistency.py`,
  `ruff check`/`format --check`.
- Verified every issue-state claim the old plan made with read-only `gh api` (#1084, #1088,
  #1082-#1089, #2464, #1161, #1194, #2470, #49, #286, #66, #735, #1867) and by reading code.
- Rewrote `docs/planning/epic-15-slices.md` (revision 2, 7 slices) and
  `docs/planning/epic-15-slices.json`; validated the JSON contract programmatically.

## What worked
- `check-model-egress.py` is now metric v2 and prints authoritative classes: `16 physical model
  callers (9 reachable escape(s), 6 unreachable library/diagnostic, 1 approved Provider
  boundary)`, exit 0. That output, not inference, is the spine of slices 2/3.
- `check_direct_effects.py` exit 0, 49 sites — matched my independent JSON count exactly.
- Line-level tracing of the eval-judge route held up: `main.py:494` → `routes/eval_judge.py:318`
  (no `llm_call=`) → `services/eval_judge.py:333` → `graph_runner.py:33` →
  `legacy_dag_node.py:652/690` raw `client.post`.
- Read-only `gh api` resolved two snapshot gaps without re-enumerating anything.

## What didn't
- First `check-model-egress.py` run failed: "FAIL: the base revision resolves to HEAD itself
  (47fe63e70241) ... the comparison could not fail." Fixed by naming an ancestor rev in
  `RATCHET_BASE_REV`; base==head is expected here since the branch sits at the develop tip.
- An edit failed with "Could not find the exact text" because I paraphrased line wrapping;
  re-read the file region and matched verbatim.
- Misattributed `events/handlers.py:150/153` to `webhook_action`; `awk` over `def` boundaries
  showed they belong to `coinswarm_action` (`webhook_action` is `:58`, raw call at `:85`).
  Corrected in both places.
- Cited `services/evolution_service.py`, which does not exist; the fail-closed pattern lives in
  `services/evolution_graph.py:250-257`. Corrected.

## What might work next
- Implement slice 1 on a real code branch: inject governed egress into
  `services/eval_judge.py::_score_run_once` and add the live-route guard test; show it failing
  at this head first.
- Ask the owner whether #1088's 2026-12-03 "certified and closed" should be reopened given the
  reproducible route above — that is a governance call, not something this lane should settle.
- If RSI/Canvas ownership stays ambiguous, resolve #56-vs-#735 explicitly before slice 3 edits
  `quality/*.json` (two-merge ratchet rule applies).
