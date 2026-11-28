---
inventory-delta:
  tests/: +7
---

# auto-564: develop-sync merge unions both branch-protection suites

The develop sync (merge of `c07d15f31f` into auto-564) touched
`tests/test_check_branch_protection.py` on both sides, and the resolved file
is the union of the two suites:

- develop's #85 half: the recorded live read-back
  (`.github/live-merge-boundary.json`), `--refresh-live`, the drift /
  `known_live_drift` machinery and the fail-closed `--verify`.
- this branch's #564 half: the Rulesets-surface reading tests
  (`_governs` enforcement modes, overlap strictness, queue-posture compare)
  and the `--apply` open-PR freeze-guard tests (newly-required failing or
  never-reported contexts, base-scoped PR listing, `--allow-freeze`
  override, check-run pagination walk).

Against develop's recorded baseline the net effect is +7 collected node IDs:
30 test functions exist only on this branch's side, while develop's side
added or parametrized 23 others the baseline already counted. Every test in
the union passes (`uv run pytest tests/test_check_branch_protection.py` —
126 passed). No test was weakened or deleted by the resolution; the shared
classes (`TestTheThreeOfflineRules`, `TestTheShippedRuleset`,
`TestScopeAwareRequirability`, `TestLiveVerification`, `TestGeneratedTables`)
kept the strongest wording wherever the two sides differed.
