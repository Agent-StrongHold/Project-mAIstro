---
inventory-delta:
  tests/: 31
  packages/maistro-core/tests: 1
  packages/hive-conductor/backend/tests: 1
---

# #2671 — orchestra-theme cutover test additions

## What moved

- `tests/test_check_frontend_no_bee_theme.py` (new, **+29**): pins every
  acceptance behavior of the escape-aware bee-theme gate
  (`scripts/check-frontend-no-bee-theme.py`) — each emoji textual form
  (literal, `\uD83D\uDC1D` surrogate pair in both orders, `\u{1F41D}`,
  `\U0001F41D`, both HTML entities), the retired brand words, the
  shape-allowlisted identifier forms recorded out of scope in SPEC-287, the
  generated-artifact exclusions (`types.gen.ts`, `openapi.json`), and that
  the committed frontend passes the gate.
  `test_the_decimal_entity_pattern_is_derived_from_the_codepoint` derives the
  decimal entity from `0x1F41D` instead of typing it: the pattern was first
  committed as `&#128137;` (U+1F489) with the parametrized case asserting the
  same wrong digits, so the suite passed while the real bee entity
  `&#128029;` escaped. Demonstrated against the committed script: it reports
  nothing for `&#128029;` and flags `&#128137;`.
  Two more cover the gate's own CI contract, which the diff-coverage gate
  measures per file (`scripts/` is a measured root, floor 90% lines / 80%
  branches): `test_main_fails_loudly_and_points_at_the_spec` pins exit 1, the
  per-site listing and the pointer to SPEC-287, and
  `test_a_non_utf8_file_is_reported_rather_than_crashing_the_gate` pins that a
  scanned file in another encoding is reported instead of raising. Together
  they take `scripts/check-frontend-no-bee-theme.py` from 86% to 98% lines.
- `packages/maistro-core/tests/config/test_first_run.py` (**+1**):
  `test_conductor_name_default_carries_the_orchestra_vocabulary` pins the
  shared first-run default to `Maistro Conductor` and asserts it carries no
  retired branding. Demonstrated to fail against the pre-cutover tree
  (default `Hive Conductor`) by loading the old module from `git show HEAD`.
- `packages/hive-conductor/backend/tests/test_setup_first_run_questions.py`
  (**+1**): `test_the_served_conductor_name_default_is_the_orchestra_copy`
  pins the served `GET /v1/setup/questions` default over the real HTTP
  boundary — the AC-3 BFF half — as a literal, not via the constant.

## Non-pytest surfaces (no suite-count effect)

- The e2e Playwright specs under `packages/hive-conductor/frontend/e2e/` are
  not part of any inventoried pytest suite; their copy assertions were cut
  over in this change (setup.spec.ts, setup-model-discovery.spec.ts,
  fixtures.ts, app.spec.ts).
